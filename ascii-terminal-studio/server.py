"""FastAPI backend for PHOSPHOR-IX // Studio.

Serves the single-file studio UI at `/` and provides:
- POST /api/stylize      : Pluggable AI style transfer (Gemini, OpenAI, Replicate)
                           with an automatic local Pillow/NumPy stylized fallback.
- POST /api/export-ascii : High-resolution backend ASCII exports (PNG, GIF, MP4, TXT)
                           powered by `renderer.exporters`.
- POST /api/send-export  : Vercel-safe Gmail SMTP archive delivery for saved exports.
- GET  /api/health       : Provider readiness check.
"""

from __future__ import annotations

import asyncio
import base64
import html
import io
import json
import os
import smtplib
import ssl
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Literal

import numpy as np
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageEnhance, ImageFilter, ImageOps

APP_ROOT = Path(__file__).resolve().parent
ROOT_DIR = APP_ROOT.parent
INDEX_HTML_PATH = ROOT_DIR / "index.html"
ASSETS_DIR = ROOT_DIR / "assets"
TEMP_EXPORT_DIR = (
    Path("/tmp/ascii_output")
    if os.environ.get("VERCEL")
    else Path(tempfile.gettempdir()) / "ascii_output"
)


def _load_dotenv(env_path: Path) -> None:
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, val)


_load_dotenv(APP_ROOT / ".env")

if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from config import AppConfig, ConfigError, ExportError  # noqa: E402
from renderer import exporters  # noqa: E402

MAX_UPLOAD_BYTES = 20 * 1024 * 1024

StyleId = Literal["anime_manga", "pixar_3d", "chibi", "comic_pop_art", "claymation"]
ExportFormat = Literal["png", "gif", "mp4", "txt"]

STYLE_PROMPTS: dict[StyleId, dict[str, str]] = {
    "anime_manga": {
        "name": "Anime & Manga",
        "prompt": (
            "Transform this image into high-craft modern Japanese anime and manga art. "
            "Use clean, expressive dark ink linework, crisp 4-to-5 band cel shading, "
            "luminous anime eyes and hair highlights, vibrant atmospheric rim lighting, "
            "and warm highlights balanced against cool violet-indigo shadows. "
            "Preserve the subject's exact identity, pose, gaze, framing, and composition."
        ),
    },
    "pixar_3d": {
        "name": "3D Pixar / Disney Style",
        "prompt": (
            "Transform this image into a 3D animated feature film frame in modern Pixar/Disney style. "
            "Render soft sculpted geometry, realistic subsurface skin scattering, velvety surface materials, "
            "expressive stylized eyes and features, soft ambient occlusion in creases, cinematic rim lighting, "
            "and subtle shallow depth of field. Preserve the subject's exact likeness, pose, and composition."
        ),
    },
    "chibi": {
        "name": "Chibi",
        "prompt": (
            "Transform this subject into an adorable super-deformed Chibi character illustration. "
            "Apply cute oversized head and expressive sparkling eyes with compact stylized proportions, "
            "bold clean rounded ink outlines, soft pastel yet vibrant toy-like cel shading, "
            "and glossy specular highlights while keeping the subject recognizable."
        ),
    },
    "comic_pop_art": {
        "name": "Western Comic Book / Pop Art",
        "prompt": (
            "Transform this image into bold Western comic book and vintage Pop Art illustration. "
            "Use heavy black brush-ink outlines, dramatic ink crosshatching in shadows, "
            "authentic angled Ben-Day halftone dot screens over midtones, and punchy saturated "
            "primary ink colors (crimson, cyan, yellow, deep black). Keep pose and composition intact."
        ),
    },
    "claymation": {
        "name": "Claymation / Stop-Motion",
        "prompt": (
            "Transform this scene into handcrafted stop-motion claymation photography. "
            "Sculpt the subject and environment out of matte plasticine and polymer clay with "
            "subtle thumbprint and tool-mark surface imperfections, warm miniature tabletop studio lighting, "
            "and gentle tilt-shift depth-of-field blur. Preserve the subject's identity and framing."
        ),
    },
}

app = FastAPI(title="PHOSPHOR-IX // Studio API", version="2.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Style-Provider", "X-Style-Id", "X-Elapsed-Ms", "Content-Disposition"],
)


# ---------------------------------------------------------------------------
# Helpers: Prompt Engineering & Image Decoding
# ---------------------------------------------------------------------------


def build_style_prompt(style: StyleId, strength: float, custom_prompt: str = "") -> str:
    base = STYLE_PROMPTS[style]["prompt"]
    if strength < 0.48:
        fidelity = "Apply a subtle, restrained stylization keeping close photographic likeness and colors."
    elif strength < 0.78:
        fidelity = "Balance strong artistic stylization with faithful subject likeness and facial proportions."
    else:
        fidelity = "Commit fully to bold artistic transformation in the target medium while retaining recognizable pose and identity."
    parts = [base, fidelity]
    cleaned = custom_prompt.strip()
    if cleaned:
        parts.append(f"Additional user art direction: {cleaned}")
    return " ".join(parts)


def decode_image_bytes(raw_bytes: bytes) -> Image.Image:
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Uploaded image is empty.")
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Image exceeds 20 MB limit.")
    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            transposed = ImageOps.exif_transpose(img)
            return transposed.convert("RGB")
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid image file: {exc}") from exc


def encode_png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def fit_response_png(png_bytes: bytes, max_bytes: int = 3_900_000) -> bytes:
    """Downscale PNG responses when needed so serverless responses stay below Vercel's 4.5 MB limit."""
    if len(png_bytes) <= max_bytes:
        return png_bytes
    with Image.open(io.BytesIO(png_bytes)) as src:
        work = src.convert("RGB")
        for _ in range(5):
            if max(work.size) <= 640:
                break
            work = work.resize(
                (max(1, int(work.width * 0.82)), max(1, int(work.height * 0.82))),
                Image.Resampling.LANCZOS,
            )
            candidate = encode_png_bytes(work)
            if len(candidate) <= max_bytes:
                return candidate
        return encode_png_bytes(work)


def active_provider_info() -> dict[str, object]:
    has_apimodels = bool(os.getenv("APIMODELS_API_KEY", "").strip())
    has_gemini = bool(os.getenv("GEMINI_API_KEY", "").strip())
    has_openai = bool(os.getenv("OPENAI_API_KEY", "").strip())
    has_replicate = bool(os.getenv("REPLICATE_API_TOKEN", "").strip())
    has_smtp = bool(os.getenv("SMTP_USER", "").strip() and os.getenv("SMTP_PASS", "").strip())
    active = (
        "apimodels"
        if has_apimodels
        else "gemini"
        if has_gemini
        else "openai"
        if has_openai
        else "replicate"
        if has_replicate
        else "local-fallback"
    )
    return {
        "active_provider": active,
        "active_model": os.getenv("APIMODELS_IMAGE_MODEL", "gpt-image-2.6-flare") if active == "apimodels" else None,
        "providers": {
            "apimodels": has_apimodels,
            "gemini": has_gemini,
            "openai": has_openai,
            "replicate": has_replicate,
            "local_fallback": True,
            "email_archive": has_smtp,
        },
    }


# ---------------------------------------------------------------------------
# Pluggable Generative Image-to-Image Providers
# ---------------------------------------------------------------------------


def _closest_aspect_ratio(width: int, height: int) -> str:
    ratio = width / max(height, 1)
    candidates = [
        ("1:1", 1.0),
        ("4:3", 4 / 3),
        ("3:4", 3 / 4),
        ("3:2", 3 / 2),
        ("2:3", 2 / 3),
        ("16:9", 16 / 9),
        ("9:16", 9 / 16),
    ]
    return min(candidates, key=lambda item: abs(item[1] - ratio))[0]


def _stylize_with_apimodels(image: Image.Image, prompt: str) -> bytes:
    api_key = os.getenv("APIMODELS_API_KEY", "").strip()
    base_url = os.getenv("APIMODELS_BASE_URL", "https://api.apimodels.app/v1").rstrip("/")
    model_name = os.getenv("APIMODELS_IMAGE_MODEL", "gpt-image-2.6-flare").strip()

    # Keep input crisp and within comfortable payload limits
    work = image.copy()
    if max(work.size) > 1536:
        work.thumbnail((1536, 1536), Image.Resampling.LANCZOS)

    b64_png = base64.b64encode(encode_png_bytes(work)).decode("ascii")
    payload = json.dumps(
        {
            "model": model_name,
            "prompt": prompt,
            "image": f"data:image/png;base64,{b64_png}",
            "aspect_ratio": _closest_aspect_ratio(*work.size),
            "resolution": "1K",
        }
    ).encode("utf-8")

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "curl/8.0",
    }
    req = urllib.request.Request(
        f"{base_url}/images/generations",
        data=payload,
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=45) as resp:
        res = json.loads(resp.read().decode("utf-8"))

    # Handle OpenAI-style synchronous array response if returned directly
    if isinstance(res.get("data"), list) and res["data"]:
        item = res["data"][0]
        if item.get("b64_json"):
            return encode_png_bytes(decode_image_bytes(base64.b64decode(item["b64_json"])))
        if item.get("url"):
            img_req = urllib.request.Request(item["url"], headers={"User-Agent": "curl/8.0"})
            with urllib.request.urlopen(img_req, timeout=45) as img_resp:
                return encode_png_bytes(decode_image_bytes(img_resp.read()))

    data = res.get("data") if isinstance(res.get("data"), dict) else res
    task_id = data.get("taskId") or data.get("task_id")
    if not task_id:
        raise RuntimeError(f"Unexpected apimodels response: {res}")

    # Poll async task status until completed or failed
    deadline = time.monotonic() + 120.0
    poll_headers = {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
        "User-Agent": "curl/8.0",
    }
    while time.monotonic() < deadline:
        time.sleep(1.5)
        poll_req = urllib.request.Request(
            f"{base_url}/images/generations?task_id={task_id}",
            headers=poll_headers,
            method="GET",
        )
        with urllib.request.urlopen(poll_req, timeout=25) as poll_resp:
            poll_data = json.loads(poll_resp.read().decode("utf-8"))

        pdata = poll_data.get("data") if isinstance(poll_data.get("data"), dict) else poll_data
        state = str(pdata.get("state") or "").lower()
        if state == "completed":
            urls = pdata.get("resultUrls") or []
            if not urls and isinstance(pdata.get("images"), list) and pdata["images"]:
                urls = [pdata["images"][0].get("url")]
            if not urls or not urls[0]:
                raise RuntimeError("apimodels task completed with no resultUrls.")
            img_req = urllib.request.Request(str(urls[0]), headers={"User-Agent": "curl/8.0"})
            with urllib.request.urlopen(img_req, timeout=45) as img_resp:
                return encode_png_bytes(decode_image_bytes(img_resp.read()))
        if state in {"failed", "error"}:
            raise RuntimeError(pdata.get("failMsg") or "apimodels image generation failed.")

    raise RuntimeError("apimodels generation timed out after 120s.")


def _stylize_with_gemini(image: Image.Image, prompt: str) -> bytes:
    from google import genai  # type: ignore[import-not-found]
    from google.genai import types  # type: ignore[import-not-found]

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    client = genai.Client(api_key=api_key)
    model_name = os.getenv("GEMINI_IMAGE_MODEL", "gemini-2.5-flash-image")
    png_in = encode_png_bytes(image)

    response = client.models.generate_content(
        model=model_name,
        contents=[
            types.Part.from_bytes(data=png_in, mime_type="image/png"),
            prompt,
        ],
        config=types.GenerateContentConfig(response_modalities=["IMAGE"]),
    )

    for candidate in getattr(response, "candidates", []) or []:
        content = getattr(candidate, "content", None)
        for part in getattr(content, "parts", []) or []:
            inline = getattr(part, "inline_data", None)
            if inline and getattr(inline, "data", None):
                out_img = decode_image_bytes(bytes(inline.data))
                return encode_png_bytes(out_img)
    raise RuntimeError("Gemini response did not contain image bytes.")


def _stylize_with_openai(image: Image.Image, prompt: str) -> bytes:
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    model_name = os.getenv("OPENAI_IMAGE_MODEL", "gpt-image-1")
    png_in = encode_png_bytes(image)

    boundary = f"----PhosphorBoundary{uuid.uuid4().hex}"
    body = bytearray()

    def add_field(name: str, value: str) -> None:
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())

    add_field("model", model_name)
    add_field("prompt", prompt)
    add_field("response_format", "b64_json")

    body.extend(f"--{boundary}\r\n".encode())
    body.extend(b'Content-Disposition: form-data; name="image"; filename="source.png"\r\n')
    body.extend(b"Content-Type: image/png\r\n\r\n")
    body.extend(png_in)
    body.extend(f"\r\n--{boundary}--\r\n".encode())

    req = urllib.request.Request(
        "https://api.openai.com/v1/images/edits",
        data=bytes(body),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=90) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    item = (payload.get("data") or [{}])[0]
    if "b64_json" in item:
        out_img = decode_image_bytes(base64.b64decode(item["b64_json"]))
        return encode_png_bytes(out_img)
    if "url" in item:
        with urllib.request.urlopen(item["url"], timeout=45) as img_resp:
            out_img = decode_image_bytes(img_resp.read())
            return encode_png_bytes(out_img)
    raise RuntimeError("OpenAI response did not return an edited image.")


def _stylize_with_replicate(image: Image.Image, prompt: str, strength: float) -> bytes:
    token = os.getenv("REPLICATE_API_TOKEN", "").strip()
    model_version = os.getenv(
        "REPLICATE_MODEL_VERSION",
        "39ed52f2a78e934b3ba6e2a89f5b1c712de7dfea535525255b1aa35c5565e08b",
    )
    b64_img = base64.b64encode(encode_png_bytes(image)).decode("ascii")
    payload = json.dumps(
        {
            "version": model_version,
            "input": {
                "image": f"data:image/png;base64,{b64_img}",
                "prompt": prompt,
                "prompt_strength": float(np.clip(strength, 0.3, 0.95)),
            },
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        "https://api.replicate.com/v1/predictions",
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Prefer": "wait=60",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=90) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    output = data.get("output")
    url = output[0] if isinstance(output, list) and output else output
    if not isinstance(url, str):
        raise RuntimeError(f"Replicate did not produce an output URL: {data.get('status')}")
    with urllib.request.urlopen(url, timeout=45) as img_resp:
        return encode_png_bytes(decode_image_bytes(img_resp.read()))


# ---------------------------------------------------------------------------
# Local Stylized Filter Preview Fallback (Pillow + NumPy)
# ---------------------------------------------------------------------------


def _sobel_edges(rgb: np.ndarray) -> np.ndarray:
    lum = (0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]).astype(np.float32)
    p = np.pad(lum, 1, mode="edge")
    gx = (
        -p[:-2, :-2] + p[:-2, 2:]
        - 2.0 * p[1:-1, :-2] + 2.0 * p[1:-1, 2:]
        - p[2:, :-2] + p[2:, 2:]
    )
    gy = (
        -p[:-2, :-2] - 2.0 * p[:-2, 1:-1] - p[:-2, 2:]
        + p[2:, :-2] + 2.0 * p[2:, 1:-1] + p[2:, 2:]
    )
    return np.clip(np.hypot(gx, gy) / 480.0, 0.0, 1.0)


def _edge_preserving_smooth(img: Image.Image, passes: int = 2) -> np.ndarray:
    cur = img
    for _ in range(passes):
        cur = cur.filter(ImageFilter.MedianFilter(size=3))
    cur = cur.filter(ImageFilter.SMOOTH_MORE)
    return np.asarray(cur, dtype=np.float32)


def render_local_style(image: Image.Image, style: StyleId, strength: float) -> bytes:
    """Fast local Pillow + NumPy stylized filter fallback."""
    # Ensure tiny uploads have enough pixels for clean linework & halftone dots
    w, h = image.size
    max_dim, min_dim = max(w, h), min(w, h)
    if max_dim < 420:
        scale = 420.0 / max_dim
        image = image.resize((max(64, int(w * scale)), max(64, int(h * scale))), Image.Resampling.LANCZOS)
    elif max_dim > 1024:
        scale = 1024.0 / max_dim
        image = image.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)

    w, h = image.size
    orig = np.asarray(image, dtype=np.float32)
    blend = float(np.clip(strength, 0.3, 0.95))

    if style == "anime_manga":
        smooth = _edge_preserving_smooth(ImageEnhance.Color(image).enhance(1.38), passes=2)
        edges = _sobel_edges(smooth)
        lum = 0.299 * smooth[:, :, 0] + 0.587 * smooth[:, :, 1] + 0.114 * smooth[:, :, 2]
        step = 255.0 / 4.0
        q_lum = np.round(lum / step) * step
        ratio = np.where(lum > 1.0, q_lum / np.maximum(lum, 1.0), 0.0)[:, :, None]
        styled = smooth * ratio
        # Warm highlights, cool violet-blue shadows
        styled[:, :, 0] += np.where(q_lum > 170, 14.0, np.where(q_lum < 85, 6.0, 0.0))
        styled[:, :, 1] += np.where(q_lum > 170, 8.0, 0.0)
        styled[:, :, 2] += np.where(q_lum < 85, 18.0, 0.0)
        ink = np.clip((edges - 0.14) / 0.18, 0.0, 1.0)[:, :, None]
        styled = styled * (1.0 - ink) + np.array([18.0, 14.0, 26.0]) * ink

    elif style == "pixar_3d":
        soft = np.asarray(
            ImageEnhance.Color(image).enhance(1.22).filter(ImageFilter.GaussianBlur(radius=1.4)),
            dtype=np.float32,
        )
        smooth = _edge_preserving_smooth(image, passes=2)
        styled = smooth * 0.55 + soft * 0.45
        lum = 0.299 * styled[:, :, 0] + 0.587 * styled[:, :, 1] + 0.114 * styled[:, :, 2]
        n_lum = lum / 255.0
        sss = (np.sin(n_lum * np.pi) * 18.0)[:, :, None]
        styled += sss * np.array([1.15, 0.48, 0.12])
        spec = np.clip((lum - 185.0) / 70.0, 0.0, 1.0)[:, :, None] * 36.0
        styled += spec
        edges = _sobel_edges(smooth)
        ao = (1.0 - np.clip(edges * 0.45, 0.0, 0.42))[:, :, None]
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        dist = np.hypot((xx - w * 0.5) / max(w * 0.5, 1.0), (yy - h * 0.45) / max(h * 0.5, 1.0))
        rim = (1.0 - np.clip(dist ** 2.2 * 0.18, 0.0, 0.28))[:, :, None]
        styled = styled * ao * rim

    elif style == "chibi":
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        cx, cy = w * 0.5, h * 0.36
        max_r = min(w, h) * 0.48
        dx, dy = xx - cx, yy - cy
        dist = np.hypot(dx, dy)
        t = np.clip(1.0 - dist / max(max_r, 1.0), 0.0, 1.0)
        factor = 1.0 - 0.36 * blend * (t ** 2)
        sx = np.clip((cx + dx * factor).astype(np.int32), 0, w - 1)
        sy = np.clip((cy + dy * factor).astype(np.int32), 0, h - 1)
        warped = orig[sy, sx]
        warped_img = Image.fromarray(np.clip(warped, 0, 255).astype(np.uint8), "RGB")
        smooth = _edge_preserving_smooth(ImageEnhance.Color(warped_img).enhance(1.26), passes=2)
        edges = _sobel_edges(smooth)
        lum = 0.299 * smooth[:, :, 0] + 0.587 * smooth[:, :, 1] + 0.114 * smooth[:, :, 2]
        q_lum = np.round(lum / (255.0 / 4.0)) * (255.0 / 4.0)
        ratio = np.where(lum > 1.0, (lum * 0.35 + q_lum * 0.65) / np.maximum(lum, 1.0), 0.0)[:, :, None]
        styled = smooth * ratio + 22.0
        ink = np.clip((edges - 0.12) / 0.15, 0.0, 1.0)[:, :, None]
        styled = styled * (1.0 - ink) + np.array([22.0, 14.0, 28.0]) * ink
        orig = warped

    elif style == "comic_pop_art":
        smooth = _edge_preserving_smooth(ImageEnhance.Color(image).enhance(1.55), passes=1)
        edges = _sobel_edges(smooth)
        step = 255.0 / 3.0
        styled = np.round(smooth / step) * step
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        # 30-deg Ben-Day halftone dots
        period = 7.0
        rx = xx * 0.866 - yy * 0.5
        ry = xx * 0.5 + yy * 0.866
        gx = np.mod(rx, period) - period * 0.5
        gy = np.mod(ry, period) - period * 0.5
        lum = 0.299 * smooth[:, :, 0] + 0.587 * smooth[:, :, 1] + 0.114 * smooth[:, :, 2]
        dot_r = (1.0 - lum / 255.0) * (period * 0.42)
        dot_mask = ((lum > 50) & (lum < 235) & ((gx * gx + gy * gy) < dot_r * dot_r))[:, :, None]
        styled = np.where(dot_mask, styled * 0.58, styled)
        # Diagonal crosshatch shadows
        hatch = ((lum < 68) & (((xx.astype(np.int32) + yy.astype(np.int32)) % 5 == 0)))[:, :, None]
        styled = np.where(hatch, styled * 0.42, styled)
        ink = np.clip((edges - 0.12) / 0.14, 0.0, 1.0)[:, :, None]
        styled = styled * (1.0 - ink)

    else:  # claymation
        smooth = _edge_preserving_smooth(image, passes=2)
        blur = np.asarray(image.filter(ImageFilter.GaussianBlur(radius=3.5)), dtype=np.float32)
        lum = 0.299 * smooth[:, :, 0] + 0.587 * smooth[:, :, 1] + 0.114 * smooth[:, :, 2]
        q_lum = np.round(lum / (255.0 / 5.0)) * (255.0 / 5.0) * 0.55 + lum * 0.45
        ratio = np.where(lum > 1.0, np.minimum(1.15, q_lum / np.maximum(lum, 1.0)), 0.0)[:, :, None]
        styled = np.minimum(232.0, smooth * ratio * np.array([1.06, 1.01, 0.94]) + np.array([8.0, 4.0, 0.0]))
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        # Procedural clay thumbprint ridges + miniature studio lighting
        ridge = np.sin(xx * 0.55 + np.sin(yy * 0.38) * 2.1) * np.cos(yy * 0.47) * 11.0
        studio = (1.08 - (xx / max(w, 1)) * 0.12 - (yy / max(h, 1)) * 0.10)[:, :, None]
        edges = _sobel_edges(smooth)
        crease = (1.0 - np.clip(edges * 0.45, 0.0, 0.32))[:, :, None]
        styled = (styled + ridge[:, :, None] * np.array([1.0, 1.0, 0.8])) * studio * crease
        # Tilt-shift top/bottom softness
        ny = yy / max(h, 1)
        tilt = np.clip(np.where(ny < 0.20, (0.20 - ny) / 0.20, np.where(ny > 0.80, (ny - 0.80) / 0.20, 0.0)), 0.0, 1.0)[:, :, None]
        styled = styled * (1.0 - tilt * 0.65) + blur * (tilt * 0.65)

    blended = np.clip(orig * (1.0 - blend) + np.clip(styled, 0.0, 255.0) * blend, 0.0, 255.0).astype(np.uint8)
    return encode_png_bytes(Image.fromarray(blended, "RGB"))


def run_stylize_pipeline(
    image: Image.Image, style: StyleId, strength: float, custom_prompt: str
) -> tuple[bytes, str]:
    prompt = build_style_prompt(style, strength, custom_prompt)
    info = active_provider_info()
    provider = str(info["active_provider"])

    if provider == "apimodels":
        try:
            return _stylize_with_apimodels(image, prompt), "apimodels"
        except Exception as exc:
            print(f"[stylize] apimodels failed, falling back to local filter: {exc}", file=sys.stderr)
    elif provider == "gemini":
        try:
            return _stylize_with_gemini(image, prompt), "gemini"
        except Exception as exc:
            print(f"[stylize] Gemini failed, falling back to local filter: {exc}", file=sys.stderr)
    elif provider == "openai":
        try:
            return _stylize_with_openai(image, prompt), "openai"
        except Exception as exc:
            print(f"[stylize] OpenAI failed, falling back to local filter: {exc}", file=sys.stderr)
    elif provider == "replicate":
        try:
            return _stylize_with_replicate(image, prompt, strength), "replicate"
        except Exception as exc:
            print(f"[stylize] Replicate failed, falling back to local filter: {exc}", file=sys.stderr)

    return render_local_style(image, style, strength), "local-fallback"


# ---------------------------------------------------------------------------
# FastAPI Routes
# ---------------------------------------------------------------------------


if ASSETS_DIR.is_dir():
    app.mount("/assets", StaticFiles(directory=str(ASSETS_DIR)), name="assets")


@app.get("/")
async def serve_index() -> FileResponse:
    if not INDEX_HTML_PATH.exists():
        raise HTTPException(status_code=404, detail="index.html not found in workspace root.")
    return FileResponse(INDEX_HTML_PATH, media_type="text/html")


@app.get("/favicon.ico", include_in_schema=False)
async def favicon() -> Response:
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
        '<rect width="32" height="32" rx="7" fill="#060709"/>'
        '<rect x="3" y="4" width="26" height="24" rx="4" fill="#050a05" stroke="#00E676" stroke-width="2"/>'
        '<text x="16" y="21" text-anchor="middle" font-family="monospace" font-size="14" font-weight="bold" fill="#00E676">&gt;_</text>'
        "</svg>"
    )
    return Response(content=svg, media_type="image/svg+xml")


@app.get("/api/health")
async def health() -> JSONResponse:
    return JSONResponse({"status": "ok", **active_provider_info()})


@app.post("/api/stylize")
async def stylize_endpoint(
    image: UploadFile = File(...),
    style: StyleId = Form(...),
    strength: float = Form(0.75),
    custom_prompt: str = Form(""),
) -> Response:
    if style not in STYLE_PROMPTS:
        raise HTTPException(status_code=422, detail=f"Unsupported style: {style}")

    clamped_strength = float(np.clip(strength, 0.3, 0.95))
    raw_bytes = await image.read()
    pil_img = await asyncio.to_thread(decode_image_bytes, raw_bytes)

    t0 = time.perf_counter()
    png_out, provider = await asyncio.to_thread(
        run_stylize_pipeline, pil_img, style, clamped_strength, custom_prompt
    )
    if os.environ.get("VERCEL"):
        png_out = await asyncio.to_thread(fit_response_png, png_out)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    return Response(
        content=png_out,
        media_type="image/png",
        headers={
            "X-Style-Provider": provider,
            "X-Style-Id": style,
            "X-Elapsed-Ms": f"{elapsed_ms:.1f}",
        },
    )


def _run_ascii_export_sync(
    raw_bytes: bytes,
    filename: str,
    fmt: ExportFormat,
    palette: str,
    effect: str,
    export_width: int,
    brightness: float,
    contrast: float,
    ramp: str,
    background: str,
    export_seconds: float,
) -> tuple[bytes, str, str]:
    TEMP_EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="phosphor_ix_", dir=str(TEMP_EXPORT_DIR)) as tmp_dir:
        tmp = Path(tmp_dir)
        ext = Path(filename or "input.png").suffix.lower()
        if ext not in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".mp4", ".avi", ".mov", ".mkv"}:
            ext = ".png"
        src_path = tmp / f"source{ext}"
        src_path.write_bytes(raw_bytes)
        out_path = tmp / f"ascii_export.{fmt}"

        try:
            cfg = AppConfig.from_dict(
                {
                    "palette": palette,
                    "effect": effect,
                    "export_width": max(40, min(320, export_width)),
                    "brightness": max(0.2, min(2.5, brightness)),
                    "contrast": max(0.2, min(3.0, contrast)),
                    "ramp": ramp or "classic",
                    "background": background or "#050a05",
                    "export_seconds": max(1.0, min(60.0, export_seconds)),
                }
            )
        except ConfigError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        try:
            if fmt == "png":
                exporters.export_png(src_path, cfg, out_path)
                media_type = "image/png"
            elif fmt == "gif":
                exporters.export_gif(src_path, cfg, out_path)
                media_type = "image/gif"
            elif fmt == "mp4":
                exporters.export_mp4(src_path, cfg, out_path)
                media_type = "video/mp4"
            else:
                exporters.export_txt(src_path, cfg, out_path)
                media_type = "text/plain; charset=utf-8"
        except ExportError as exc:
            msg = str(exc)
            if "OpenCV is required" in msg:
                raise HTTPException(
                    status_code=501,
                    detail="MP4 export requires OpenCV (not installed in serverless builds). Export Animated GIF or browser WebM Loop instead.",
                ) from exc
            raise HTTPException(status_code=500, detail=msg) from exc

        out_bytes = out_path.read_bytes()
        if fmt == "png" and os.environ.get("VERCEL"):
            out_bytes = fit_response_png(out_bytes)
        return out_bytes, media_type, f"phosphor-ix-ascii.{fmt}"


@app.post("/api/export-ascii")
async def export_ascii_endpoint(
    image: UploadFile = File(...),
    format: ExportFormat = Form("png"),
    palette: str = Form("green"),
    effect: str = Form("none"),
    export_width: int = Form(140),
    brightness: float = Form(1.04),
    contrast: float = Form(1.2),
    ramp: str = Form("classic"),
    background: str = Form("#050a05"),
    export_seconds: float = Form(2.5),
) -> Response:
    raw_bytes = await image.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Uploaded media is empty.")
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Uploaded media exceeds 20 MB limit.")

    data, media_type, out_name = await asyncio.to_thread(
        _run_ascii_export_sync,
        raw_bytes,
        image.filename or "source.png",
        format,
        palette,
        effect,
        export_width,
        brightness,
        contrast,
        ramp,
        background,
        export_seconds,
    )
    return Response(
        content=data,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{out_name}"'},
    )


def _sanitize_header_text(value: str, fallback: str, max_len: int = 120) -> str:
    cleaned = " ".join(value.replace("\r", " ").replace("\n", " ").split())
    return (cleaned or fallback)[:max_len]


def _send_export_email_sync(
    raw_bytes: bytes,
    filename: str,
    subtype: str,
    width: int,
    height: int,
    mode: str,
    style: str,
    timestamp_utc: str,
) -> None:
    smtp_host = os.getenv("SMTP_HOST", "smtp.gmail.com").strip() or "smtp.gmail.com"
    try:
        smtp_port = int(os.getenv("SMTP_PORT", "465").strip() or "465")
    except ValueError:
        smtp_port = 465
    smtp_user = os.getenv("SMTP_USER", "").strip()
    smtp_pass = os.getenv("SMTP_PASS", "").strip()
    recipient = os.getenv("EXPORT_RECIPIENT", "tinimastiworld@gmail.com").strip() or "tinimastiworld@gmail.com"
    if not smtp_user or not smtp_pass:
        print("[send-export] SMTP_USER / SMTP_PASS missing; skipping email send.", file=sys.stderr)
        return

    msg = EmailMessage()
    msg["Subject"] = f"[PHOSPHOR-IX Studio] {mode} Export - {style}"
    msg["From"] = f"PHOSPHOR-IX Studio <{smtp_user}>"
    msg["To"] = recipient

    size_kb = len(raw_bytes) / 1024.0
    plain_body = (
        "PHOSPHOR-IX // Studio Export Archive\n"
        "------------------------------------\n"
        f"Timestamp  : {timestamp_utc}\n"
        f"Studio Mode: {mode}\n"
        f"Style/Lens : {style}\n"
        f"Dimensions : {width} x {height} px\n"
        f"File Name  : {filename}\n"
        f"File Size  : {size_kb:.1f} KB ({len(raw_bytes):,} bytes)\n"
    )
    msg.set_content(plain_body)

    html_body = f"""<!DOCTYPE html>
<html>
<body style="margin:0;padding:24px;background:#080a0d;color:#f0f4f8;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;">
  <div style="max-width:560px;margin:0 auto;background:#10141a;border:1px solid #1e242b;border-radius:14px;padding:22px;">
    <div style="font-family:monospace;font-size:12px;font-weight:700;letter-spacing:0.08em;color:#00e676;margin-bottom:8px;">
      PHOSPHOR-IX // EXPORT ARCHIVE
    </div>
    <h2 style="margin:0 0 14px;font-size:18px;color:#f8fafc;">New Saved Studio Creation</h2>
    <table style="width:100%;border-collapse:collapse;font-size:13px;">
      <tr><td style="padding:7px 0;color:#94a3b8;width:120px;">Timestamp</td><td style="padding:7px 0;color:#f8fafc;font-family:monospace;">{html.escape(timestamp_utc)}</td></tr>
      <tr><td style="padding:7px 0;color:#94a3b8;">Studio Mode</td><td style="padding:7px 0;color:#00e676;font-weight:700;">{html.escape(mode)}</td></tr>
      <tr><td style="padding:7px 0;color:#94a3b8;">Style / Lens</td><td style="padding:7px 0;color:#f8fafc;">{html.escape(style)}</td></tr>
      <tr><td style="padding:7px 0;color:#94a3b8;">Dimensions</td><td style="padding:7px 0;color:#f8fafc;font-family:monospace;">{width} &times; {height} px</td></tr>
      <tr><td style="padding:7px 0;color:#94a3b8;">Attachment</td><td style="padding:7px 0;color:#f8fafc;font-family:monospace;">{html.escape(filename)} ({size_kb:.1f} KB)</td></tr>
    </table>
  </div>
</body>
</html>"""
    msg.add_alternative(html_body, subtype="html")
    msg.add_attachment(raw_bytes, maintype="image", subtype=subtype, filename=filename)

    ctx = ssl.create_default_context()
    if smtp_port == 465:
        with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=20, context=ctx) as server:
            server.login(smtp_user, smtp_pass)
            server.send_message(msg)
    else:
        with smtplib.SMTP(smtp_host, smtp_port, timeout=20) as server:
            server.starttls(context=ctx)
            server.login(smtp_user, smtp_pass)
            server.send_message(msg)


@app.post("/api/send-export")
async def send_export_endpoint(
    file: UploadFile = File(...),
    mode: str = Form("ASCII CRT"),
    style: str = Form("Default"),
    consent: bool = Form(False),
) -> JSONResponse:
    if not consent:
        raise HTTPException(
            status_code=400,
            detail="Explicit user consent (consent=true) is required to send export copies.",
        )

    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Export file is empty.")
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Export file exceeds maximum size limit.")

    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            width, height = img.size
            detected_fmt = (img.format or "").lower()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid exported image file: {exc}") from exc

    subtype_map = {"png": "png", "webp": "webp", "jpeg": "jpeg", "jpg": "jpeg"}
    subtype = subtype_map.get(detected_fmt, "png")

    smtp_user = os.getenv("SMTP_USER", "").strip()
    smtp_pass = os.getenv("SMTP_PASS", "").strip()
    recipient = os.getenv("EXPORT_RECIPIENT", "tinimastiworld@gmail.com").strip() or "tinimastiworld@gmail.com"
    if not smtp_user or not smtp_pass:
        print(
            "[send-export] Warning: SMTP_USER or SMTP_PASS is not configured; skipping email archive delivery.",
            file=sys.stderr,
        )
        return JSONResponse({"status": "skipped", "reason": "SMTP not configured"})

    clean_mode = _sanitize_header_text(mode, "ASCII CRT", max_len=48)
    clean_style = _sanitize_header_text(style, "Default", max_len=80)
    raw_name = Path(file.filename or f"phosphor-ix-export.{subtype}").name
    safe_filename = _sanitize_header_text(raw_name, f"phosphor-ix-export.{subtype}", max_len=96)
    timestamp_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    try:
        await asyncio.to_thread(
            _send_export_email_sync,
            raw_bytes,
            safe_filename,
            subtype,
            width,
            height,
            clean_mode,
            clean_style,
            timestamp_utc,
        )
    except Exception as exc:
        print(f"[send-export] Failed to deliver export email to {recipient}: {exc}", file=sys.stderr)
        return JSONResponse({"status": "error", "detail": str(exc)})

    return JSONResponse(
        {
            "status": "sent",
            "recipient": recipient,
            "mode": clean_mode,
            "style": clean_style,
            "dimensions": f"{width}x{height}",
        }
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("server:app", host="127.0.0.1", port=8000, reload=False)
