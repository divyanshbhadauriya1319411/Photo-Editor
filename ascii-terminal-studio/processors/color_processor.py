"""Palette colorization for ASCII cells."""

from __future__ import annotations

from typing import Any

import numpy as np

from config import ConfigError, parse_hex_color


def palette_accent(spec: dict[str, Any]) -> tuple[int, int, int]:
    return parse_hex_color(spec.get("accent", "#ffffff"), "palette accent")


def _gradient_lut(stops: list[str] | None) -> np.ndarray:
    if not stops:
        raise ConfigError("gradient palette needs at least one color stop")
    colors = np.array([parse_hex_color(stop) for stop in stops], dtype=np.float32)
    if len(colors) == 1:
        return np.repeat(colors, 256, axis=0)
    positions = np.linspace(0.0, 1.0, len(colors), dtype=np.float32)
    levels = np.linspace(0.0, 1.0, 256, dtype=np.float32)
    lut = np.empty((256, 3), dtype=np.float32)
    for channel in range(3):
        lut[:, channel] = np.interp(levels, positions, colors[:, channel])
    return lut


class ColorProcessor:
    """Turn per-cell RGB and luminance into the selected palette."""

    def __init__(self, spec: dict[str, Any], background: tuple[int, int, int]):
        self.spec = spec
        self.background = np.array(background, dtype=np.float32)
        self.accent = palette_accent(spec)
        self.kind = "source" if spec.get("source") else "gradient"
        if spec.get("solid"):
            self.kind = "solid"
            self.solid = np.array(parse_hex_color(spec["solid"]), dtype=np.float32)
            self.lut = None
        elif spec.get("stops"):
            self.lut = _gradient_lut(spec.get("stops"))
        else:
            self.lut = None
        self.source_mix = float(spec.get("source_mix", 0.0))
        self.saturation = float(spec.get("saturation", 1.0))
        self.cinematic = bool(spec.get("cinematic", False))

    def apply(self, cell_rgb: np.ndarray, lum: np.ndarray) -> np.ndarray:
        """Return an RGB uint8 array with the same shape as the cell grid."""
        level = np.clip(lum.astype(np.float32), 0.0, 1.0)
        source = cell_rgb.astype(np.float32)

        if self.kind == "source":
            gray = level[..., None] * 255.0
            color = gray + (source - gray) * self.saturation
            if self.cinematic:
                t = np.power(level, 0.9)[..., None]
                shadows = np.array([0.86, 0.96, 1.14], dtype=np.float32)
                highlights = np.array([1.07, 1.01, 0.93], dtype=np.float32)
                gain = shadows * (1.0 - t) + highlights * t
                color = color * gain
                # A restrained teal/warm split-tone, strongest in the shadows.
                tint = (
                    np.array([22.0, 48.0, 67.0], dtype=np.float32) * (1.0 - t)
                    + np.array([255.0, 219.0, 184.0], dtype=np.float32) * t
                )
                color = color * 0.86 + tint * (0.14 * (0.35 + 0.65 * level[..., None]))
            return np.clip(color, 0.0, 255.0).astype(np.uint8)

        if self.kind == "solid":
            factor = (0.42 + 0.58 * np.sqrt(level))[..., None]
            color = self.solid[None, None, :] * factor
            return np.clip(color, 0.0, 255.0).astype(np.uint8)

        assert self.lut is not None
        indices = np.clip((level * 255.0).round().astype(np.int32), 0, 255)
        color = self.lut[indices]
        if self.source_mix > 0.0:
            color = color * (1.0 - self.source_mix) + source * self.source_mix
        return np.clip(color, 0.0, 255.0).astype(np.uint8)

    def tint_for_lum(self, level: float) -> tuple[int, int, int]:
        """Accent color blended toward the palette's tone at a luminance."""
        value = float(np.clip(level, 0.0, 1.0))
        base = np.array(self.accent, dtype=np.float32)
        if self.lut is not None:
            tone = self.lut[int(round(value * 255.0))]
            mixed = base * 0.7 + tone * 0.3
        else:
            mixed = base * (0.55 + 0.45 * value)
        return tuple(int(round(part)) for part in np.clip(mixed, 0, 255))
