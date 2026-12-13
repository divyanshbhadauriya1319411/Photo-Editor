"""Combinable animated effects for ASCII frames.

Every effect is a pure-ish transformation of an AsciiFrame for a given
timeline position, which keeps playback, GIF rendering and MP4 rendering in
sync and makes exports reproducible.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from config import AppConfig, normalize_effects
from processors.ascii_converter import AsciiFrame
from processors.color_processor import palette_accent


class EffectsManager:
    """Apply reveal, particles, glitch, floating glyphs, rain and scans."""

    def __init__(
        self,
        config: AppConfig,
        rows: int,
        cols: int,
        palette: dict[str, Any],
        background: tuple[int, int, int],
        seed: int = 20261211,
    ):
        self.config = config
        self.rows = max(2, int(rows))
        self.cols = max(2, int(cols))
        self.components = normalize_effects(config.effect)
        self.accent = np.array(palette_accent(palette), dtype=np.float32)
        self.background = np.array(background, dtype=np.uint8)
        self.seed = int(seed)
        self.duration = max(0.35, float(config.reveal))
        self.intensity = float(np.clip(config.glitch, 0.0, 1.0))
        self.scan_speed = max(2.0, float(config.scan_speed))
        self._rng = np.random.default_rng(self.seed)
        self._init_particles()
        self._init_floaters()
        self._init_matrix()

    # ------------------------------------------------------------------
    # Precomputed animation state
    # ------------------------------------------------------------------

    def _init_particles(self) -> None:
        self.particle_final_y = np.empty(0, dtype=np.int32)
        self.particle_final_x = np.empty(0, dtype=np.int32)
        self.particle_start_y = np.empty(0, dtype=np.float32)
        self.particle_start_x = np.empty(0, dtype=np.float32)
        self.particle_delay = np.empty(0, dtype=np.float32)
        if "particles" not in self.components:
            return
        total = self.rows * self.cols
        configured = max(0, int(self.config.particles))
        if configured == 0:
            return
        # The default particle budget is tuned for terminal-sized grids. For
        # large exports, scale it up so formation still reads clearly.
        count = configured
        if total > 4000:
            count = max(count, int(total * 0.22))
        count = min(total, count, 6000)
        rng = np.random.default_rng(self.seed + 11)
        finals = rng.choice(total, size=count, replace=False)
        self.particle_final_y = (finals // self.cols).astype(np.int32)
        self.particle_final_x = (finals % self.cols).astype(np.int32)

        # Start just outside the frame so glyphs stream inward.
        sides = rng.integers(0, 4, size=count)
        xs = rng.uniform(-0.12 * self.cols, 1.12 * self.cols, size=count)
        ys = rng.uniform(-0.12 * self.rows, 1.12 * self.rows, size=count)
        xs[sides == 0] = -1.0 - rng.random(int(np.sum(sides == 0))) * 2.0
        xs[sides == 1] = self.cols + 1.0 + rng.random(int(np.sum(sides == 1))) * 2.0
        ys[sides == 2] = -1.0 - rng.random(int(np.sum(sides == 2))) * 2.0
        ys[sides == 3] = self.rows + 1.0 + rng.random(int(np.sum(sides == 3))) * 2.0
        self.particle_start_x = xs.astype(np.float32)
        self.particle_start_y = ys.astype(np.float32)
        self.particle_delay = rng.uniform(
            0.0, self.duration * 0.55, size=count
        ).astype(np.float32)
        self.particle_travel = max(0.35, self.duration * 0.55)
        self.particle_glyph_choice = rng.random(count)

    def _init_floaters(self) -> None:
        self.float_x = np.empty(0, dtype=np.int32)
        self.float_y0 = np.empty(0, dtype=np.float32)
        self.float_speed = np.empty(0, dtype=np.float32)
        self.float_phase = np.empty(0, dtype=np.float32)
        self.float_chars: list[str] = []
        if "floating" not in self.components:
            return
        rng = np.random.default_rng(self.seed + 23)
        total = self.rows * self.cols
        count = int(np.clip(total // 55, 12, 90))
        self.float_x = rng.integers(0, self.cols, size=count).astype(np.int32)
        self.float_y0 = rng.uniform(0.0, self.rows, size=count).astype(np.float32)
        self.float_speed = rng.uniform(0.5, 2.1, size=count).astype(np.float32)
        self.float_phase = rng.uniform(0.0, math.tau, size=count).astype(np.float32)
        palette = np.array(list(".:+*'`^~"), dtype="<U1")
        picks = rng.integers(0, palette.size, size=count)
        self.float_chars = [str(palette[i]) for i in picks]

    def _init_matrix(self) -> None:
        self.rain_columns: list[tuple[int, float, float, int, int]] = []
        if "matrix" not in self.components:
            return
        rng = np.random.default_rng(self.seed + 37)
        for col in range(self.cols):
            if rng.random() > 0.33:
                continue
            drops = 1 if rng.random() < 0.8 else 2
            for drop in range(drops):
                offset = float(rng.uniform(0.0, self.rows + 12.0))
                speed = float(rng.uniform(4.0, 13.0))
                length = int(rng.integers(5, 15))
                phase = int(rng.integers(0, 1000))
                self.rain_columns.append((col, offset, speed, length, phase))

    # ------------------------------------------------------------------
    # Render
    # ------------------------------------------------------------------

    def render(self, base: AsciiFrame, t: float) -> AsciiFrame:
        frame = base.clone()
        if frame.rows != self.rows or frame.cols != self.cols:
            return frame
        timeline = max(0.0, float(t))
        has_cinematic = "cinematic" in self.components
        has_scan = "scan" in self.components
        has_particles = "particles" in self.components

        scan_front, scan_alpha = self._scan_state(timeline)

        if has_cinematic:
            self._apply_cinematic_reveal(frame, timeline)
        elif has_scan:
            scan_duration = max(0.65, self.rows / self.scan_speed)
            if timeline <= scan_duration:
                self._apply_scan_reveal(frame, scan_front, scan_alpha)
        elif has_particles and timeline < self.duration:
            frame.glyphs[:, :] = " "
            frame.colors[:, :] = self.background

        if has_scan:
            self._apply_scan_glow(frame, scan_front, scan_alpha)

        if has_particles:
            self._apply_particles(frame, base, timeline)
        if "floating" in self.components:
            self._apply_floaters(frame, base, timeline)
        if "matrix" in self.components:
            self._apply_matrix(frame, base, timeline)
        if self.intensity > 0.0 and "glitch" in self.components:
            self._apply_glitch(frame, timeline)
        return frame

    # ------------------------------------------------------------------
    # Reveal effects
    # ------------------------------------------------------------------

    def _cinematic_alpha(self, t: float) -> tuple[np.ndarray, np.ndarray]:
        rows, cols = self.rows, self.cols
        p = min(1.0, t / self.duration)
        eased = 1.0 - (1.0 - p) ** 2.4
        yy, xx = np.mgrid[0:rows, 0:cols].astype(np.float32)
        nx = (xx + 0.5) / cols
        ny = (yy + 0.5) / rows
        distance = np.sqrt(((nx - 0.5) / 0.74) ** 2 + ((ny - 0.5) / 0.68) ** 2)
        front = -0.10 + eased * 1.30
        alpha = np.clip((front - distance) / 0.11, 0.0, 1.0)
        return alpha, distance

    def _apply_cinematic_reveal(self, frame: AsciiFrame, t: float) -> None:
        alpha, _ = self._cinematic_alpha(t)
        if alpha.min() >= 1.0:
            return
        hidden = alpha <= 0.015
        frame.glyphs[hidden] = " "
        frame.colors[hidden] = self.background
        visible = ~hidden
        edge = visible & (alpha < 0.999)
        if np.any(edge):
            dim = (0.35 + 0.65 * alpha[edge])[:, None]
            frame.colors[edge] = np.clip(
                frame.colors[edge].astype(np.float32) * dim, 0.0, 255.0
            ).astype(np.uint8)

    def _scan_state(self, t: float) -> tuple[float, np.ndarray | None]:
        if "scan" not in self.components:
            return -1.0, None
        duration = max(0.65, self.rows / self.scan_speed)
        if t <= duration:
            front = (t / duration) * (self.rows + 1.0) - 1.0
            alpha = np.full(self.rows, 1.0, dtype=np.float32)
            return float(front), alpha
        # After the reveal, a dim scanline keeps moving down the frame.
        cycle = max(1.2, (self.rows + 6.0) / (self.scan_speed * 0.55))
        phase = (t - duration) / cycle
        front = (phase % 1.0) * (self.rows + 6.0) - 3.0
        return float(front), None

    def _apply_scan_reveal(
        self, frame: AsciiFrame, front: float, alpha: np.ndarray | None
    ) -> None:
        last_visible = int(math.floor(front))
        if last_visible < 0:
            frame.glyphs[:, :] = " "
            frame.colors[:, :] = self.background
        elif last_visible < self.rows - 1:
            frame.glyphs[last_visible + 1 :, :] = " "
            frame.colors[last_visible + 1 :, :] = self.background

    def _apply_scan_glow(
        self, frame: AsciiFrame, front: float, alpha: np.ndarray | None
    ) -> None:
        if front < -1.5 or front > self.rows:
            return
        for offset, strength in ((-1.0, 0.10), (0.0, 0.45), (1.0, 0.16)):
            row = int(round(front + offset))
            if 0 <= row < self.rows:
                current = frame.colors[row].astype(np.float32)
                blended = current + (self.accent[None, :] - current) * strength
                frame.colors[row] = np.clip(blended, 0.0, 255.0).astype(np.uint8)

    # ------------------------------------------------------------------
    # Particle formation
    # ------------------------------------------------------------------

    def _apply_particles(self, frame: AsciiFrame, base: AsciiFrame, t: float) -> None:
        if t >= self.duration * 1.04 or self.particle_final_y.size == 0:
            return
        delay = self.particle_delay
        active = (t - delay) >= 0.0
        if not np.any(active):
            return
        p = np.minimum(1.0, (t - delay[active]) / self.particle_travel)
        index = np.nonzero(active)[0]
        eased = 1.0 - (1.0 - p) ** 3.0
        fx = self.particle_final_x[index]
        fy = self.particle_final_y[index]
        sx = self.particle_start_x[index]
        sy = self.particle_start_y[index]
        x = np.rint(sx + (fx - sx) * eased).astype(np.int32)
        y = np.rint(sy + (fy - sy) * eased).astype(np.int32)
        inside = (x >= 0) & (x < self.cols) & (y >= 0) & (y < self.rows)
        if not np.any(inside):
            return
        index = index[inside]
        p = p[inside]
        eased = eased[inside]
        sx, sy = sx[inside], sy[inside]
        fx, fy, x, y = fx[inside], fy[inside], x[inside], y[inside]

        glyphs = base.glyphs[fy, fx].copy()
        glyphs[glyphs == " "] = "."
        base_color = base.colors[fy, fx].astype(np.float32)
        mixed = base_color * (0.35 + 0.65 * eased)[:, None] + self.accent[
            None, :
        ] * ((1.0 - eased) * 0.65)[:, None]
        frame.glyphs[y, x] = glyphs
        frame.colors[y, x] = np.clip(mixed, 0.0, 255.0).astype(np.uint8)

        tail_mask = (p < 0.82) & (self.particle_glyph_choice[index] > 0.45)
        if not np.any(tail_mask):
            return
        tail_p = np.maximum(0.0, eased[tail_mask] - 0.055)
        txf = sx[tail_mask]
        tyf = sy[tail_mask]
        tfx = fx[tail_mask]
        tfy = fy[tail_mask]
        tx = np.rint(txf + (tfx - txf) * tail_p).astype(np.int32)
        ty = np.rint(tyf + (tfy - tyf) * tail_p).astype(np.int32)
        valid = (
            (tx >= 0)
            & (tx < self.cols)
            & (ty >= 0)
            & (ty < self.rows)
            & ((tx != x[tail_mask]) | (ty != y[tail_mask]))
        )
        if not np.any(valid):
            return
        tx, ty = tx[valid], ty[valid]
        trail = self.accent[None, :] * (
            0.22 + 0.35 * (1.0 - p[tail_mask][valid])
        )[:, None]
        frame.glyphs[ty, tx] = "."
        frame.colors[ty, tx] = np.clip(trail, 0, 255).astype(np.uint8)

    # ------------------------------------------------------------------
    # Ambient overlays
    # ------------------------------------------------------------------

    def _apply_floaters(self, frame: AsciiFrame, base: AsciiFrame, t: float) -> None:
        if self.float_x.size == 0:
            return
        fade = min(1.0, max(0.0, (t - 0.4) / 1.4))
        if fade <= 0.0:
            return
        for i in range(self.float_x.size):
            x = int(self.float_x[i])
            y = int(
                round(
                    (self.float_y0[i] - self.float_speed[i] * t)
                    % (self.rows + 6)
                )
                - 3
            )
            if not (0 <= y < self.rows):
                continue
            if base.glyphs[y, x] != " " and base.lum[y, x] > 0.09:
                continue
            pulse = 0.35 + 0.25 * math.sin(t * 1.8 + self.float_phase[i])
            color = self.accent * (pulse * fade)
            frame.glyphs[y, x] = self.float_chars[i]
            frame.colors[y, x] = np.clip(color, 0, 255).astype(np.uint8)

    def _apply_matrix(self, frame: AsciiFrame, base: AsciiFrame, t: float) -> None:
        if not self.rain_columns:
            return
        chars = "0123456789ABCDEF<>*+=-"
        dark = (base.glyphs == " ") | (base.lum < 0.035)
        for col, offset, speed, length, phase in self.rain_columns:
            head = (offset + t * speed) % (self.rows + length + 4) - length
            head_int = int(math.floor(head))
            for trail in range(length):
                y = head_int - trail
                if not (0 <= y < self.rows):
                    continue
                if not dark[y, col]:
                    continue
                char_index = (col * 7 + (head_int // 2) * 3 + trail + phase) % len(chars)
                fade = 1.0 - trail / max(1, length)
                if trail == 0:
                    color = self.accent * 0.85 + 255.0 * 0.15
                else:
                    color = self.accent * (0.12 + 0.62 * fade * fade)
                frame.glyphs[y, col] = chars[char_index]
                frame.colors[y, col] = np.clip(color, 0, 255).astype(np.uint8)

    # ------------------------------------------------------------------
    # Glitch
    # ------------------------------------------------------------------

    def _apply_glitch(self, frame: AsciiFrame, t: float) -> None:
        bucket = int(t * 10.0)
        chance = 0.06 + 0.62 * self.intensity
        rng = np.random.default_rng(self.seed + 101 + bucket * 7919)
        if rng.random() > chance:
            return
        rows, cols = self.rows, self.cols
        bands = 1 + int(rng.random() * (1.0 + self.intensity * 5.0))
        corrupted = "01<>#%&@+*"
        for _ in range(bands):
            height = max(1, int(rng.integers(1, max(2, int(rows * 0.09 * (0.5 + self.intensity)) + 2))))
            top = int(rng.integers(0, max(1, rows - height + 1)))
            shift = int(rng.integers(-max(1, int(1 + self.intensity * 3)), max(2, int(1 + self.intensity * 3)) + 1))
            if shift == 0:
                shift = 1
            frame.glyphs[top : top + height] = np.roll(
                frame.glyphs[top : top + height], shift, axis=1
            )
            frame.colors[top : top + height] = np.roll(
                frame.colors[top : top + height], shift, axis=1
            )
            if self.intensity > 0.35 and rng.random() < 0.7:
                shifted = np.roll(frame.colors[top : top + height], -shift * 2, axis=1)
                block = frame.colors[top : top + height]
                block[..., 0] = shifted[..., 0]
                block[..., 2] = np.roll(block[..., 2], shift * 2, axis=1)

        spark_count = max(1, int(rows * cols * 0.0025 * (0.4 + self.intensity)))
        idx = rng.integers(0, rows * cols, size=spark_count)
        ys = idx // cols
        xs = idx % cols
        for y, x in zip(ys, xs):
            frame.glyphs[int(y), int(x)] = corrupted[int(rng.integers(0, len(corrupted)))]
            frame.colors[int(y), int(x)] = np.clip(
                self.accent * (0.55 + 0.45 * rng.random()), 0, 255
            ).astype(np.uint8)

        if rng.random() < 0.18 * self.intensity:
            row = int(rng.integers(0, rows))
            frame.glyphs[row, :] = " "
            frame.colors[row, :] = self.background
