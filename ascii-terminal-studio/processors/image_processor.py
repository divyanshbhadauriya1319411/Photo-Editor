"""Image loading, grading, and terminal-aware grid sizing."""

from __future__ import annotations

from pathlib import Path
from typing import Iterable

import numpy as np
from PIL import Image, ImageFilter, ImageOps, UnidentifiedImageError

from config import (
    SUPPORTED_IMAGE_EXTENSIONS,
    SUPPORTED_VIDEO_EXTENSIONS,
    MediaError,
    parse_hex_color,
)


RESAMPLING = getattr(Image, "Resampling", Image).LANCZOS
BOX = getattr(Image, "Resampling", Image).BOX

MAX_SOURCE_PIXELS = 80_000_000


def detect_media_kind(path: str | Path) -> str:
    """Return 'image' or 'video' based on the file extension."""
    suffix = Path(path).suffix.lower()
    if suffix in SUPPORTED_IMAGE_EXTENSIONS:
        return "image"
    if suffix in SUPPORTED_VIDEO_EXTENSIONS:
        return "video"
    images = ", ".join(sorted(SUPPORTED_IMAGE_EXTENSIONS))
    videos = ", ".join(sorted(SUPPORTED_VIDEO_EXTENSIONS))
    raise MediaError(
        f"unsupported media type '{suffix or 'unknown'}'. "
        f"Images: {images}. Videos: {videos}."
    )


def load_image_rgb(path: str | Path, background: tuple[int, int, int] = (4, 7, 15)) -> np.ndarray:
    """Load an image with EXIF rotation and alpha composited onto black."""
    media_path = Path(path).expanduser()
    if not media_path.exists():
        raise MediaError(f"image not found: {media_path}")
    if not media_path.is_file():
        raise MediaError(f"not a file: {media_path}")
    try:
        with Image.open(media_path) as opened:
            if opened.width * opened.height > MAX_SOURCE_PIXELS:
                raise MediaError(
                    f"image is too large ({opened.width}x{opened.height}); "
                    "maximum is 80 megapixels"
                )
            image = ImageOps.exif_transpose(opened)
            image.load()
            if image.mode in ("RGBA", "LA") or (
                image.mode == "P" and "transparency" in image.info
            ):
                rgba = image.convert("RGBA")
                canvas = Image.new("RGBA", rgba.size, (*background, 255))
                canvas.alpha_composite(rgba)
                image = canvas.convert("RGB")
            else:
                image = image.convert("RGB")
            return np.asarray(image, dtype=np.uint8).copy()
    except MediaError:
        raise
    except UnidentifiedImageError as exc:
        raise MediaError(
            f"could not decode image '{media_path.name}'. The file may be corrupt."
        ) from exc
    except (OSError, ValueError) as exc:
        raise MediaError(f"could not read image '{media_path.name}': {exc}") from exc


_GRADE_CACHE: dict[tuple[float, float], np.ndarray] = {}


def _grade_lut(brightness: float, contrast: float) -> np.ndarray:
    """A 256-entry curve for brightness, contrast and the midtone lift."""
    key = (float(brightness), float(contrast))
    cached = _GRADE_CACHE.get(key)
    if cached is not None:
        return cached
    values = np.arange(256, dtype=np.float32)
    if contrast != 1.0:
        values = (values - 127.5) * float(contrast) + 127.5
    if brightness != 1.0:
        values = values * float(brightness)
    # A tiny lift in the midtones keeps facial detail readable on dark terminals
    # without washing out the original black background.
    values = 255.0 * np.clip(values / 255.0, 0.0, 1.0) ** 0.96
    lut = np.clip(values, 0.0, 255.0).astype(np.uint8)
    if len(_GRADE_CACHE) > 32:
        _GRADE_CACHE.clear()
    _GRADE_CACHE[key] = lut
    return lut


def grade_rgb(
    rgb: np.ndarray,
    brightness: float = 1.0,
    contrast: float = 1.0,
    sharpen: bool = True,
) -> np.ndarray:
    """Apply brightness/contrast and an optional unsharp pass.

    A LUT avoids allocating three float arrays per pixel. Video frames skip
    the full-resolution unsharp pass because they are downsampled to the
    character grid immediately afterwards.
    """
    if rgb.size == 0:
        return rgb
    work = _grade_lut(brightness, contrast)[rgb]

    if sharpen and min(rgb.shape[:2]) >= 32:
        try:
            image = Image.fromarray(work, "RGB").filter(
                ImageFilter.UnsharpMask(radius=1.2, percent=85, threshold=3)
            )
            work = np.asarray(image, dtype=np.uint8)
        except (OSError, ValueError):
            pass
    return work


def prepare_cell_rgb(rgb: np.ndarray, cols: int, rows: int) -> np.ndarray:
    """Resize a source image to exactly one color sample per character cell."""
    cols = max(2, int(cols))
    rows = max(2, int(rows))
    h, w = rgb.shape[:2]
    if w == cols and h == rows:
        return rgb.astype(np.uint8, copy=True)
    image = Image.fromarray(rgb, "RGB")
    downscale = cols < w or rows < h
    resample = RESAMPLING if downscale else Image.Resampling.NEAREST
    image = image.resize((cols, rows), resample)
    return np.asarray(image, dtype=np.uint8).copy()


def fit_grid_dims(
    image_width: int,
    image_height: int,
    terminal_cols: int,
    terminal_rows: int,
    hud_lines: int = 0,
    cell_aspect: float = 0.5,
    width_cap: int = 0,
) -> tuple[int, int]:
    """Fit an image into the terminal while preserving its aspect ratio.

    ``cell_aspect`` is character width divided by character height. The
    returned grid is the number of character columns and rows.
    """
    if image_width <= 0 or image_height <= 0:
        raise MediaError("image has invalid dimensions")
    available_rows = max(3, int(terminal_rows) - max(0, int(hud_lines)))
    cols_cap = max(8, int(terminal_cols))
    if width_cap and width_cap > 0:
        cols_cap = max(8, min(cols_cap, int(width_cap)))

    source_aspect = image_height / image_width
    cols = cols_cap
    rows = max(2, int(round(cols * source_aspect * float(cell_aspect))))
    if rows > available_rows:
        rows = available_rows
        cols = max(8, int(round(rows / max(0.05, source_aspect * float(cell_aspect)))))
        cols = min(cols, cols_cap)
    rows = max(2, min(rows, available_rows))
    return int(cols), int(rows)


def grid_for_export(
    image_width: int,
    image_height: int,
    width: int,
    cell_aspect: float = 0.5,
) -> tuple[int, int]:
    """Grid dimensions for an unconstrained export at a requested width."""
    if image_width <= 0 or image_height <= 0:
        raise MediaError("image has invalid dimensions")
    cols = max(20, min(320, int(width)))
    rows = max(2, int(round(cols * (image_height / image_width) * float(cell_aspect))))
    return cols, rows


def background_rgb(value: str) -> tuple[int, int, int]:
    return parse_hex_color(value, "background")


def iter_image_extensions() -> Iterable[str]:
    return sorted(SUPPORTED_IMAGE_EXTENSIONS)
