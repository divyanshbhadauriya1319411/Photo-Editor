"""Raster, text, GIF and MP4 exports for ASCII Terminal Studio."""

from __future__ import annotations

import math
import os
import time
from pathlib import Path
from typing import Callable, Iterable

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from config import (
    AppConfig,
    ExportError,
    OUTPUT_DIR,
    palette_spec,
    parse_hex_color,
)
from effects.manager import EffectsManager
from processors.ascii_converter import AsciiConverter, AsciiFrame
from processors.image_processor import (
    grade_rgb,
    grid_for_export,
    load_image_rgb,
    prepare_cell_rgb,
)
from processors.video_processor import VideoStream


Progress = Callable[[float, str], None]


# ---------------------------------------------------------------------------
# Output paths and fonts
# ---------------------------------------------------------------------------


def timestamp() -> str:
    now = time.time()
    rendered = time.strftime("%Y%m%d_%H%M%S", time.localtime(now))
    if int(now * 1000) % 1000 > 500:
        return rendered + "_" + str(int(now * 1000) % 1000).zfill(3)
    return rendered


def resolve_output_base(source: Path, out: str | Path | None = None) -> Path:
    """Return a path without an extension that exports can extend."""
    if out:
        path = Path(out).expanduser()
        if path.exists() and path.is_dir():
            return path / f"{source.stem}_ascii_{timestamp()}"
        if path.suffix.lower() in {".png", ".gif", ".mp4", ".txt"}:
            return path.with_suffix("")
        return path
    return OUTPUT_DIR / f"{source.stem}_ascii_{timestamp()}"


def default_frame_path() -> Path:
    return OUTPUT_DIR / f"frame_{timestamp()}.png"


def _find_font_path() -> Path | None:
    candidates = [
        Path(r"C:\Windows\Fonts\consola.ttf"),
        Path(r"C:\Windows\Fonts\CascadiaMono.ttf"),
        Path(r"C:\Windows\Fonts\lucon.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"),
        Path("/usr/share/fonts/truetype/liberation2/LiberationMono-Regular.ttf"),
        Path("/System/Library/Fonts/Menlo.ttc"),
        Path("/System/Library/Fonts/Monaco.ttf"),
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


class GlyphAtlas:
    """Cached glyph masks, composited with NumPy for fast frame export."""

    def __init__(
        self,
        cols: int,
        sample_characters: Iterable[str] = (),
        target_width: int | None = None,
    ):
        path = _find_font_path()
        preferred = int(np.clip(round(2200 / max(20, cols)), 8, 30))
        self.font_size, self.font, self.cell_w, self.cell_h = self._fit_font(
            path, preferred, cols, target_width
        )
        self._cache: dict[str, np.ndarray | None] = {}
        for char in set(sample_characters):
            self.mask(char)

    @staticmethod
    def _load_font(path: Path | None, size: int) -> ImageFont.ImageFont:
        if path is not None:
            try:
                return ImageFont.truetype(str(path), size)
            except (OSError, ValueError):
                pass
        try:
            return ImageFont.load_default(size=size)  # type: ignore[call-arg]
        except TypeError:  # pragma: no cover - old Pillow
            return ImageFont.load_default()

    def _fit_font(
        self,
        path: Path | None,
        preferred: int,
        cols: int,
        target_width: int | None,
    ) -> tuple[int, ImageFont.ImageFont, int, int]:
        """Pick the largest font that keeps the raster within target_width.

        Animated exports are capped in pixels, so shrinking the atlas avoids
        rendering a large frame and then downscaling every single frame.
        """
        smallest = 8
        for size in range(preferred, smallest - 1, -1):
            font = self._load_font(path, size)
            try:
                cell_w = max(6, int(math.ceil(float(font.getlength("M")))) + 1)
                ascent, descent = font.getmetrics()
                cell_h = max(10, int(ascent + descent + 2))
            except (AttributeError, OSError, ValueError):
                cell_w = max(6, size // 2 + 1)
                cell_h = max(10, size + 4)
            if target_width is None or cols * cell_w <= target_width:
                return size, font, cell_w, cell_h
        # Extremely wide grids cannot reach target_width at a readable size;
        # the caller can still downscale the result.
        font = self._load_font(path, smallest)
        try:
            cell_w = max(6, int(math.ceil(float(font.getlength("M")))) + 1)
            ascent, descent = font.getmetrics()
            cell_h = max(10, int(ascent + descent + 2))
        except (AttributeError, OSError, ValueError):
            cell_w = max(6, smallest // 2 + 1)
            cell_h = max(10, smallest + 4)
        return smallest, font, cell_w, cell_h

    def mask(self, char: str) -> np.ndarray | None:
        if char in self._cache:
            return self._cache[char]
        if not char.strip():
            self._cache[char] = None
            return None
        width, height = self.cell_w, self.cell_h
        image = Image.new("L", (width, height), 0)
        draw = ImageDraw.Draw(image)
        try:
            draw.text(
                (width / 2.0, height * 0.76),
                char,
                font=self.font,
                fill=255,
                anchor="ms",
            )
        except (ValueError, OSError):
            draw.text((1, 1), char, font=self.font, fill=255)
        mask = np.asarray(image, dtype=np.uint8)
        result = mask if int(mask.max()) > 0 else None
        self._cache[char] = result
        return result


def rasterize(
    frame: AsciiFrame,
    background: tuple[int, int, int],
    atlas: GlyphAtlas | None = None,
) -> Image.Image:
    """Render an AsciiFrame to a Pillow RGB image.

    Masks are gathered per row and composited with NumPy in one block, which
    is far faster than one Python/NumPy blend per character.
    """
    if atlas is None:
        atlas = GlyphAtlas(frame.cols, "".join(sorted(set(frame.glyphs.ravel().tolist()))))
    elif (atlas.cell_w, atlas.cell_h) == (0, 0):
        raise ExportError("invalid glyph atlas")
    rows, cols = frame.rows, frame.cols
    cw, ch = atlas.cell_w, atlas.cell_h
    height = rows * ch
    width = cols * cw
    canvas = np.empty((height, width, 3), dtype=np.uint8)
    canvas[:, :] = np.array(background, dtype=np.uint8)

    unique, inverse = np.unique(frame.glyphs, return_inverse=True)
    inverse = inverse.reshape(frame.glyphs.shape)
    masks: list[np.ndarray] = []
    empty = np.zeros((ch, cw), dtype=np.uint8)
    for char in unique:
        mask = atlas.mask(str(char))
        masks.append(empty if mask is None else mask)
    if not masks:
        return Image.fromarray(canvas, "RGB")
    mask_atlas = np.stack(masks, axis=0)  # (n_chars, ch, cw)
    bg = np.array(background, dtype=np.float32)
    row_inverse = inverse.reshape(rows, cols)

    for row in range(rows):
        row_indices = row_inverse[row]
        row_masks = mask_atlas[row_indices]  # (cols, ch, cw)
        if int(row_masks.max()) == 0:
            continue
        alpha = (row_masks.astype(np.float32) / 255.0)
        # (ch, cols, cw) -> (ch, cols * cw, 1)
        alpha = np.transpose(alpha, (1, 0, 2)).reshape(ch, cols * cw, 1)
        color_row = np.asarray(frame.colors[row], dtype=np.float32)
        color_cells = np.repeat(color_row[:, None, :], cw, axis=1)  # (cols, cw, 3)
        color_block = np.broadcast_to(
            color_cells[None, :, :, :], (ch, cols, cw, 3)
        ).reshape(ch, cols * cw, 3)
        blended = bg[None, None, :] * (1.0 - alpha) + color_block * alpha
        canvas[row * ch : (row + 1) * ch, :, :] = np.clip(
            blended, 0.0, 255.0
        ).astype(np.uint8)
    return Image.fromarray(canvas, "RGB")


# ---------------------------------------------------------------------------
# Shared frame construction
# ---------------------------------------------------------------------------


def _palette_and_background(config: AppConfig) -> tuple[dict, tuple[int, int, int]]:
    spec = palette_spec(config.palette, config.colors or None)
    return spec, parse_hex_color(config.background, "background")


def _load_still_cells(
    source: Path, cols: int, rows: int, config: AppConfig
) -> np.ndarray:
    rgb = load_image_rgb(source, parse_hex_color(config.background, "background"))
    rgb = grade_rgb(rgb, config.brightness, config.contrast)
    return prepare_cell_rgb(rgb, cols, rows)


def _make_converter(config: AppConfig) -> AsciiConverter:
    return AsciiConverter(config.ramp, config.density)


def _settled_time(config: AppConfig) -> float:
    return max(0.0, config.reveal + 0.75)


def _still_base(
    source: Path, config: AppConfig, kind: str
) -> tuple[AsciiFrame, tuple[int, int, int], dict]:
    spec, background = _palette_and_background(config)
    converter = _make_converter(config)
    if kind == "image":
        # Load once just for the dimensions; cells are prepared at export width.
        rgb = load_image_rgb(source, background)
        cols, rows = grid_for_export(
            rgb.shape[1], rgb.shape[0], config.export_width, config.cell_aspect
        )
        rgb = grade_rgb(rgb, config.brightness, config.contrast)
        cells = prepare_cell_rgb(rgb, cols, rows)
        return converter.build(cells, spec, background), background, spec

    with VideoStream(source) as video:
        cols, rows = grid_for_export(
            video.width, video.height, config.export_width, config.cell_aspect
        )
        frame_rgb = None
        duration = video.duration
        if duration > 0:
            # A video may open or close on a fade. Sample the middle, then
            # fall back to the brightest of three probes if that is black.
            frame_rgb = video.read_at_time(duration * 0.5)
            if frame_rgb is not None and float(frame_rgb.mean()) < 3.0:
                candidates = [frame_rgb]
                for fraction in (0.25, 0.75):
                    sample = video.read_at_time(duration * fraction)
                    if sample is not None:
                        candidates.append(sample)
                frame_rgb = max(candidates, key=lambda item: float(item.mean()))
        if frame_rgb is None:
            frame_rgb = video.read_at(0)
        if frame_rgb is None:
            raise ExportError(f"could not read a frame from '{source.name}'")
        frame_rgb = grade_rgb(frame_rgb, config.brightness, config.contrast)
        cells = prepare_cell_rgb(frame_rgb, cols, rows)
        return converter.build(cells, spec, background), background, spec


# ---------------------------------------------------------------------------
# Static exports
# ---------------------------------------------------------------------------


def export_txt(
    source: Path,
    config: AppConfig,
    path: Path,
    progress: Progress | None = None,
) -> Path:
    if progress:
        progress(0.1, "Building text frame")
    base, background, spec = _still_base(source, config, _kind_for(source))
    lines = ["".join(row).rstrip() for row in base.glyphs]
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except OSError as exc:
        raise ExportError(f"could not write {path}: {exc}") from exc
    if progress:
        progress(1.0, f"Saved {path.name}")
    return path


def export_png(
    source: Path,
    config: AppConfig,
    path: Path,
    progress: Progress | None = None,
) -> Path:
    if progress:
        progress(0.05, "Rendering still frame")
    base, background, spec = _still_base(source, config, _kind_for(source))
    manager = EffectsManager(config, base.rows, base.cols, spec, background)
    frame = manager.render(base, _settled_time(config))
    if progress:
        progress(0.45, "Rasterizing glyphs")
    image = rasterize(frame, background)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        image.save(path, format="PNG", optimize=True)
    except OSError as exc:
        raise ExportError(f"could not write {path}: {exc}") from exc
    if progress:
        progress(1.0, f"Saved {path.name}")
    return path


def save_current_frame(
    frame: AsciiFrame,
    background: tuple[int, int, int],
    path: Path | None = None,
) -> Path:
    target = path or default_frame_path()
    image = rasterize(frame, background)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        image.save(target, format="PNG", optimize=True)
    except OSError as exc:
        raise ExportError(f"could not write {target}: {exc}") from exc
    return target


# ---------------------------------------------------------------------------
# Animated exports
# ---------------------------------------------------------------------------


def _kind_for(source: Path) -> str:
    from processors.image_processor import detect_media_kind

    return detect_media_kind(source)


def _animation_duration(source: Path, config: AppConfig) -> float:
    # ``--export-seconds`` is the animated export duration. It used to be
    # treated as a minimum so a 2s request silently rendered 5.7s instead.
    duration = max(0.5, min(60.0, float(config.export_seconds)))
    if _kind_for(source) == "video":
        try:
            with VideoStream(source) as video:
                source_duration = video.duration
        except Exception:
            source_duration = 0.0
        if source_duration > 0.0:
            duration = min(duration, source_duration / max(0.1, config.speed))
    return max(0.5, min(60.0, duration))


def _iter_animation(
    source: Path,
    config: AppConfig,
    fps: int,
    duration: float,
    progress: Progress | None = None,
    target_width: int | None = None,
) -> Iterable[tuple[Image.Image, float]]:
    kind = _kind_for(source)
    spec, background = _palette_and_background(config)
    converter = _make_converter(config)
    palette_chars = converter.ramp
    manager: EffectsManager | None = None
    total = max(1, int(round(duration * fps)))
    atlas: GlyphAtlas | None = None

    if kind == "image":
        base_rgb = load_image_rgb(source, background)
        cols, rows = grid_for_export(
            base_rgb.shape[1], base_rgb.shape[0], config.export_width, config.cell_aspect
        )
        base_rgb = grade_rgb(base_rgb, config.brightness, config.contrast)
        base = converter.build(prepare_cell_rgb(base_rgb, cols, rows), spec, background)
        manager = EffectsManager(config, base.rows, base.cols, spec, background)
        atlas = GlyphAtlas(base.cols, palette_chars, target_width=target_width)
        for index in range(total):
            t = index / float(fps)
            frame = manager.render(base, t)
            yield rasterize(frame, background, atlas), t
            if progress and (index % max(1, total // 20) == 0 or index == total - 1):
                progress((index + 1) / total, f"Frame {index + 1}/{total}")
        return

    with VideoStream(source) as video:
        cols, rows = grid_for_export(
            video.width, video.height, config.export_width, config.cell_aspect
        )
        manager = EffectsManager(config, rows, cols, spec, background)
        atlas = GlyphAtlas(cols, palette_chars, target_width=target_width)
        previous_source_time = -1.0
        for index in range(total):
            t = index / float(fps)
            source_time = t * max(0.1, config.speed)
            if source_time <= previous_source_time:
                source_time = previous_source_time + 1.0 / max(1, fps)
            frame_rgb = video.read_at_time(source_time)
            if frame_rgb is None:
                break
            previous_source_time = source_time
            frame_rgb = grade_rgb(
                frame_rgb, config.brightness, config.contrast, sharpen=False
            )
            base = converter.build(
                prepare_cell_rgb(frame_rgb, cols, rows), spec, background
            )
            frame = manager.render(base, t)
            yield rasterize(frame, background, atlas), t
            if progress and (index % max(1, total // 20) == 0 or index == total - 1):
                progress((index + 1) / total, f"Frame {index + 1}/{total}")


def export_gif(
    source: Path,
    config: AppConfig,
    path: Path,
    progress: Progress | None = None,
) -> Path:
    fps = int(np.clip(config.gif_fps, 5, 24))
    duration = _animation_duration(source, config)
    target_width = 900
    frames: list[Image.Image] = []
    try:
        for image, _ in _iter_animation(
            source, config, fps, duration, progress, target_width=target_width
        ):
            if image.width > target_width:
                new_height = max(1, round(image.height * (target_width / image.width)))
                image = image.resize(
                    (target_width, new_height), Image.Resampling.LANCZOS
                )
            # FASTOCTREE is ~10x faster than MEDIANCUT here, produces slightly
            # smaller GIFs, and adapts to video scenes instead of one fixed
            # palette sampled from an arbitrary frame.
            frames.append(
                image.quantize(
                    colors=64,
                    method=Image.Quantize.FASTOCTREE,
                    dither=Image.Dither.NONE,
                )
            )
        if not frames:
            raise ExportError(f"no frames were produced for '{source.name}'")
        path.parent.mkdir(parents=True, exist_ok=True)
        delay = max(20, int(round(1000.0 / fps)))
        frames[0].save(
            path,
            format="GIF",
            save_all=True,
            append_images=frames[1:],
            duration=delay,
            loop=0,
            optimize=True,
            disposal=2,
        )
    except ExportError:
        raise
    except (OSError, ValueError, MemoryError) as exc:
        raise ExportError(f"could not write GIF {path}: {exc}") from exc
    finally:
        frames.clear()
    if progress:
        progress(1.0, f"Saved {path.name}")
    return path


def export_mp4(
    source: Path,
    config: AppConfig,
    path: Path,
    progress: Progress | None = None,
) -> Path:
    try:
        import cv2
    except ImportError as exc:  # pragma: no cover - dependency issue
        raise ExportError(
            "OpenCV is required for MP4 export. Install opencv-python."
        ) from exc

    fps = int(np.clip(config.video_fps, 10, 60))
    duration = _animation_duration(source, config)
    target_width = 1080
    writer = None
    wrote = False
    try:
        for image, _ in _iter_animation(
            source, config, fps, duration, progress, target_width=target_width
        ):
            if image.width > target_width:
                new_height = max(1, round(image.height * (target_width / image.width)))
                image = image.resize(
                    (target_width, new_height), Image.Resampling.LANCZOS
                )
            if image.width % 2:
                image = image.crop((0, 0, image.width - 1, image.height))
            if image.height % 2:
                image = image.crop((0, 0, image.width, image.height - 1))
            if writer is None:
                path.parent.mkdir(parents=True, exist_ok=True)
                fourcc = cv2.VideoWriter_fourcc(*"mp4v")
                writer = cv2.VideoWriter(
                    str(path), fourcc, float(fps), (image.width, image.height)
                )
                if not writer.isOpened():
                    raise ExportError(
                        "OpenCV could not start an MP4 writer. Try a different "
                        "codec build or export a GIF instead."
                    )
            bgr = cv2.cvtColor(np.asarray(image, dtype=np.uint8), cv2.COLOR_RGB2BGR)
            writer.write(bgr)
            wrote = True
        if not wrote:
            raise ExportError(f"no frames were produced for '{source.name}'")
    except ExportError:
        raise
    except (OSError, ValueError, cv2.error) as exc:
        raise ExportError(f"could not write MP4 {path}: {exc}") from exc
    finally:
        if writer is not None:
            writer.release()
    if progress:
        progress(1.0, f"Saved {path.name}")
    return path


def export_all(
    source: Path,
    config: AppConfig,
    base_path: Path,
    progress: Progress | None = None,
) -> list[Path]:
    targets = [
        (export_txt, base_path.with_suffix(".txt")),
        (export_png, base_path.with_suffix(".png")),
        (export_gif, base_path.with_suffix(".gif")),
        (export_mp4, base_path.with_suffix(".mp4")),
    ]
    results: list[Path] = []
    total = len(targets)
    for index, (function, path) in enumerate(targets):
        def report(fraction: float, message: str, index=index) -> None:
            if progress:
                progress((index + fraction) / total, message)

        results.append(function(source, config, path, report))
    return results
