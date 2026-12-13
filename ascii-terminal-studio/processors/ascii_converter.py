"""Map graded image cells to ASCII glyphs and palette colors."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from config import ConfigError, resolve_ramp
from processors.color_processor import ColorProcessor


@dataclass
class AsciiFrame:
    """A grid of glyphs plus the color information used to draw them."""

    glyphs: np.ndarray  # shape (rows, cols), dtype '<U1'
    colors: np.ndarray  # shape (rows, cols, 3), uint8
    lum: np.ndarray  # shape (rows, cols), float32 in [0, 1]
    cell_rgb: np.ndarray  # shape (rows, cols, 3), uint8 source colors

    @property
    def rows(self) -> int:
        return int(self.glyphs.shape[0])

    @property
    def cols(self) -> int:
        return int(self.glyphs.shape[1])

    def clone(self) -> "AsciiFrame":
        return AsciiFrame(
            glyphs=self.glyphs.copy(),
            colors=self.colors.copy(),
            lum=self.lum.copy(),
            cell_rgb=self.cell_rgb.copy(),
        )


class AsciiConverter:
    """Convert cell colors into glyph/color grids."""

    def __init__(
        self,
        ramp: str | None = None,
        density: float = 1.0,
        dither: float = 0.14,
    ):
        self.ramp = resolve_ramp(ramp)
        self.density = float(np.clip(density, 0.35, 3.0))
        self.dither = max(0.0, float(dither))
        self.chars = np.array(list(self.ramp), dtype="<U1")
        if self.chars.size < 2:
            raise ConfigError("ramp needs at least two characters")

    def luminance(self, cell_rgb: np.ndarray) -> np.ndarray:
        rgb = cell_rgb.astype(np.float32) / 255.0
        # Rec. 709 luma, with a slight lift so faces keep readable midtones.
        lum = 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]
        return np.clip(lum, 0.0, 1.0).astype(np.float32)

    def _index_grid(self, lum: np.ndarray) -> np.ndarray:
        rows, cols = lum.shape
        level = np.clip((lum.astype(np.float32) - 0.006) / 0.994, 0.0, 1.0)
        if self.density != 1.0:
            level = np.power(level, 1.0 / self.density)

        yy, xx = np.mgrid[0:rows, 0:cols]
        hashed = np.sin(xx * 12.9898 + yy * 78.233) * 43758.5453
        noise = (hashed - np.floor(hashed)) * 2.0 - 1.0

        last = self.chars.size - 1
        indices = level * last + noise * self.dither
        indices = np.floor(np.clip(indices, 0.0, last) + 0.5).astype(np.int32)
        return indices

    def build(
        self,
        cell_rgb: np.ndarray,
        palette: dict[str, Any],
        background: tuple[int, int, int],
    ) -> AsciiFrame:
        if cell_rgb.ndim != 3 or cell_rgb.shape[2] != 3:
            raise ConfigError("cell colors must have shape (rows, cols, 3)")
        lum = self.luminance(cell_rgb)
        indices = self._index_grid(lum)
        glyphs = self.chars[indices]
        colorizer = ColorProcessor(palette, background)
        colors = colorizer.apply(cell_rgb, lum)
        # Spaces carry no ink; keeping their color equal to the background
        # makes exports and glitch slices clean.
        spaces = glyphs == " "
        if np.any(spaces):
            colors[spaces] = np.array(background, dtype=np.uint8)
        return AsciiFrame(
            glyphs=glyphs,
            colors=colors,
            lum=lum,
            cell_rgb=cell_rgb.astype(np.uint8, copy=True),
        )
