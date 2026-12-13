"""Interactive terminal player with keyboard controls and adaptive pacing."""

from __future__ import annotations

import atexit
import ctypes
import os
import queue
import sys
import time
from pathlib import Path
from typing import Callable

import numpy as np

from config import (
    EFFECTS,
    AppConfig,
    MediaError,
    StudioError,
    palette_names,
    palette_spec,
    parse_hex_color,
)
from effects.manager import EffectsManager
from processors.ascii_converter import AsciiConverter, AsciiFrame
from processors.image_processor import (
    detect_media_kind,
    fit_grid_dims,
    grade_rgb,
    load_image_rgb,
    prepare_cell_rgb,
)
from processors.video_processor import VideoStream
from renderer.exporters import save_current_frame
from renderer.terminal_renderer import TerminalRenderer


CONTROLS = (
    " SPACE pause  R restart  S save  +/- density  "
    "C palette  E effect  H hud  ESC exit"
)

EFFECT_CYCLE = list(EFFECTS)
_TIMER_RAISED = False


def enable_precise_timing() -> None:
    """Ask Windows for 1ms timer resolution during playback.

    The default timer granularity is ~15.6ms, so a 33ms sleep overshoots to
    ~47ms (about 21 FPS instead of 30). ``timeBeginPeriod(1)`` fixes pacing
    and is restored automatically at process exit.
    """
    global _TIMER_RAISED
    if _TIMER_RAISED or os.name != "nt":
        return
    _TIMER_RAISED = True
    try:
        winmm = ctypes.WinDLL("winmm")
        if winmm.timeBeginPeriod(1) == 0:
            atexit.register(winmm.timeEndPeriod, 1)
    except (AttributeError, OSError):
        pass


# ---------------------------------------------------------------------------
# Keyboard input
# ---------------------------------------------------------------------------


class KeyReader:
    """Non-blocking single-key reader for Windows and POSIX terminals."""

    def __init__(self, enabled: bool = True):
        self.enabled = bool(enabled)
        self._opened = False
        self._old_termios = None
        self._msvcrt = None
        self._select = None

    def open(self) -> None:
        if self._opened or not self.enabled:
            return
        self._opened = True
        if os.name == "nt":
            try:
                import msvcrt

                self._msvcrt = msvcrt
            except Exception:
                self.enabled = False
                return
        else:
            try:
                import select
                import termios
                import tty

                self._select = select
                self._old_termios = termios.tcgetattr(sys.stdin.fileno())
                tty.setcbreak(sys.stdin.fileno())
            except Exception:
                self.enabled = False

    def read(self) -> str | None:
        if not self.enabled or not self._opened:
            return None
        if os.name == "nt":
            if self._msvcrt is None or not self._msvcrt.kbhit():
                return None
            char = self._msvcrt.getwch()
            if char in ("\x00", "\xe0"):
                try:
                    self._msvcrt.getwch()
                except Exception:
                    pass
                return None
            return char

        if self._select is None:
            return None
        try:
            ready, _, _ = self._select.select([sys.stdin], [], [], 0)
            if not ready:
                return None
            char = sys.stdin.read(1)
            if char == "\x1b":
                # Consume arrow/function-key escape sequences instead of
                # treating them as the quit key.
                try:
                    more, _, _ = self._select.select([sys.stdin], [], [], 0.01)
                except Exception:
                    more = []
                if more:
                    sys.stdin.read(1)
                    try:
                        more, _, _ = self._select.select([sys.stdin], [], [], 0.005)
                    except Exception:
                        more = []
                    if more:
                        sys.stdin.read(1)
                    return None
            return char
        except (OSError, ValueError):
            self.enabled = False
            return None

    def close(self) -> None:
        if not self._opened:
            return
        self._opened = False
        if os.name != "nt" and self._old_termios is not None:
            try:
                import termios

                termios.tcsetattr(
                    sys.stdin.fileno(), termios.TCSADRAIN, self._old_termios
                )
            except Exception:
                pass
            self._old_termios = None


# ---------------------------------------------------------------------------
# Player
# ---------------------------------------------------------------------------


class Player:
    def __init__(
        self,
        config: AppConfig,
        media_path: str | Path,
        allow_non_tty: bool = False,
        max_seconds: float = 0.0,
        notice_queue: queue.Queue | None = None,
        background_active: Callable[[], bool] | None = None,
    ):
        self.config = config
        self.path = Path(media_path).expanduser()
        if not self.path.exists():
            raise MediaError(f"media not found: {self.path}")
        self.allow_non_tty = bool(allow_non_tty)
        self.max_seconds = max(0.0, float(max_seconds))
        self.notice_queue = notice_queue
        self.background_active = background_active
        self.renderer = TerminalRenderer()
        self.keys = KeyReader(enabled=False)
        self.kind = ""
        self.video: VideoStream | None = None
        self.source_rgb: np.ndarray | None = None
        self.current_cell_rgb: np.ndarray | None = None
        self.base_frame: AsciiFrame | None = None
        self.current_frame: AsciiFrame | None = None
        self.manager: EffectsManager | None = None
        self.converter: AsciiConverter | None = None
        self.spec: dict = {}
        self.background = (4, 7, 15)
        self.term_size = (100, 40)
        self.grid_cols = 0
        self.grid_rows = 0
        self.hud_lines = 0
        self.left_margin = 0
        self.top_margin = 0
        self.effect_t = 0.0
        self.video_source_time = 0.0
        self.video_ended = False
        self.paused = False
        self.pause_started = 0.0
        self.paused_total = 0.0
        self.started_at = 0.0
        self.last_tick = 0.0
        self.last_draw = 0.0
        self.effective_fps = float(config.fps)
        self.display_fps = float(config.fps)
        self._fps_count = 0
        self._fps_mark = 0.0
        self._cost_ema = 0.0
        self._last_adjust = 0.0
        self.dirty = True
        self.exit_requested = False
        self.notice = ""
        self.notice_until = 0.0
        self.saved_paths: list[Path] = []
        self.export_messages: list[str] = []

    # ------------------------------------------------------------------
    # Media preparation and grid layout
    # ------------------------------------------------------------------

    def run(self) -> None:
        is_tty = self.renderer.is_tty()
        if not is_tty and not self.allow_non_tty:
            raise StudioError(
                "stdout is not an interactive terminal. Run from a terminal, "
                "or use --force-play to render ANSI output to a pipe, "
                "or --export-only to write files."
            )
        enable_precise_timing()
        self._prepare_media()
        self.term_size = self.renderer.size()
        self._rebuild_grid(self.term_size)
        self.renderer.enter()
        self.keys = KeyReader(enabled=sys.stdin.isatty())
        try:
            self.keys.open()
            self._loop()
        finally:
            self.keys.close()
            if self.video is not None:
                self.video.release()
            self.renderer.leave()

    def _prepare_media(self) -> None:
        self.kind = detect_media_kind(self.path)
        self.spec = palette_spec(self.config.palette, self.config.colors or None)
        self.background = parse_hex_color(self.config.background, "background")
        self.converter = AsciiConverter(self.config.ramp, self.config.density)
        if self.kind == "image":
            rgb = load_image_rgb(self.path, self.background)
            self.source_rgb = grade_rgb(
                rgb, self.config.brightness, self.config.contrast
            )
        else:
            self.video = VideoStream(self.path)
            self.video_source_time = 0.0

    @property
    def media_size(self) -> tuple[int, int]:
        if self.kind == "image":
            assert self.source_rgb is not None
            return int(self.source_rgb.shape[1]), int(self.source_rgb.shape[0])
        assert self.video is not None
        return self.video.width, self.video.height

    def _hud_line_count(self, term_rows: int) -> int:
        if not self.config.hud:
            return 0
        if term_rows >= 14:
            return 2
        if term_rows >= 8:
            return 1
        return 0

    def _rebuild_grid(self, term_size: tuple[int, int]) -> None:
        term_cols, term_rows = term_size
        hud_lines = self._hud_line_count(term_rows)
        content_rows = term_rows - hud_lines
        if content_rows < 3:
            raise StudioError(
                f"terminal is too small ({term_cols}x{term_rows}). "
                "Resize it to at least 40x10 and try again."
            )
        media_w, media_h = self.media_size
        cols, rows = fit_grid_dims(
            media_w,
            media_h,
            term_cols,
            term_rows,
            hud_lines,
            self.config.cell_aspect,
            self.config.width,
        )
        if rows > content_rows:
            rows = max(2, content_rows)
        if self.base_frame is not None and (cols, rows) != (self.grid_cols, self.grid_rows):
            # A resize invalidates the cached body only when the grid changed.
            pass
        self.term_size = term_size
        self.hud_lines = hud_lines
        self.grid_cols, self.grid_rows = cols, rows
        self.left_margin = max(0, (term_cols - cols) // 2)
        self.top_margin = max(0, (content_rows - rows) // 2)
        self.converter = AsciiConverter(self.config.ramp, self.config.density)

        if self.kind == "image":
            assert self.source_rgb is not None
            cells = prepare_cell_rgb(self.source_rgb, cols, rows)
            self.current_cell_rgb = cells
            self.base_frame = self.converter.build(
                cells, self.spec, self.background
            )
        else:
            if self.video is None:
                raise StudioError("video source was not opened")
            frame = self.video.read_at_time(self.video_source_time)
            if frame is None:
                frame = self.video.read_at_time(0.0)
            if frame is None:
                raise MediaError(f"could not read a frame from '{self.path.name}'")
            self._set_video_frame(frame)

        self.manager = EffectsManager(
            self.config, rows, cols, self.spec, self.background
        )
        self.current_frame = self.manager.render(
            self.base_frame, self.effect_t
        )
        self.dirty = True

    # ------------------------------------------------------------------
    # Frame building
    # ------------------------------------------------------------------

    def _set_video_frame(self, frame_rgb: np.ndarray) -> None:
        if self.converter is None:
            raise StudioError("converter was not initialized")
        graded = grade_rgb(
            frame_rgb,
            self.config.brightness,
            self.config.contrast,
            sharpen=False,
        )
        cells = prepare_cell_rgb(graded, self.grid_cols, self.grid_rows)
        self.current_cell_rgb = cells
        self.base_frame = self.converter.build(cells, self.spec, self.background)

    def _rebuild_body_from_cells(self) -> None:
        if self.converter is None or self.current_cell_rgb is None:
            return
        self.base_frame = self.converter.build(
            self.current_cell_rgb, self.spec, self.background
        )
        self.manager = EffectsManager(
            self.config, self.grid_rows, self.grid_cols, self.spec, self.background
        )
        self.current_frame = self.manager.render(self.base_frame, self.effect_t)
        self.dirty = True

    # ------------------------------------------------------------------
    # Main loop
    # ------------------------------------------------------------------

    def _loop(self) -> None:
        now = time.monotonic()
        self.started_at = now
        self.paused_total = 0.0
        self.pause_started = 0.0
        self.last_tick = now
        self.last_draw = now
        self._fps_mark = now
        self._last_adjust = now
        self.effect_t = 0.0
        self.dirty = True
        self.exit_requested = False

        while not self.exit_requested:
            loop_start = time.monotonic()
            self._poll_keys()
            if self.exit_requested:
                break
            self._poll_notices()
            if self.max_seconds > 0 and (loop_start - self.started_at) >= self.max_seconds:
                break

            current_size = self.renderer.size()
            if current_size != self.term_size:
                self._rebuild_grid(current_size)
                self.dirty = True

            now = time.monotonic()
            dt = now - self.last_tick
            self.last_tick = now
            if not self.paused:
                self.effect_t += min(0.25, max(0.0, dt))
                if self.kind == "video":
                    self._advance_video(now)
                    if self.video_ended and not self.config.loop:
                        break

            playback_paused = self.paused
            if (
                not playback_paused
                or self.dirty
                or (now - self.last_draw) >= (1.0 / 8.0)
            ):
                self._draw()

            # Pause drains CPU but keeps the HUD clock/notice responsive.
            budget = (1.0 / 8.0) if playback_paused else (1.0 / max(1.0, self.effective_fps))
            # loop_start and the target deadline use monotonic time; mixing
            # monotonic with perf_counter made every sleep budget negative.
            elapsed = time.monotonic() - loop_start
            sleep_for = budget - elapsed
            if sleep_for > 0:
                time.sleep(min(sleep_for, 0.25))

    def _advance_video(self, now: float) -> None:
        if self.video is None:
            return
        playback_seconds = max(
            0.0,
            now - self.started_at - self.paused_total,
        )
        target = playback_seconds * max(0.1, self.config.speed)
        duration = self.video.duration
        if duration > 0 and self.config.loop:
            target = target % duration
        self.video_source_time = target
        frame = self.video.read_at_time(target)
        if frame is None and self.config.loop:
            self.video.rewind()
            self.video_source_time = 0.0
            frame = self.video.read_at_time(0.0)
        if frame is None:
            self.video_ended = True
            return
        self._set_video_frame(frame)

    # ------------------------------------------------------------------
    # Rendering
    # ------------------------------------------------------------------

    def _draw(self) -> None:
        if self.manager is None or self.base_frame is None:
            return
        frame = self.manager.render(self.base_frame, self.effect_t)
        self.current_frame = frame
        left = self.left_margin
        top = self.top_margin
        hud = self._build_hud()
        started = time.perf_counter()
        self.renderer.draw(
            frame.glyphs,
            frame.colors,
            self.background,
            hud,
            left_margin=left,
            top_margin=top,
            term_size=self.term_size,
        )
        cost = time.perf_counter() - started
        self.last_draw = time.monotonic()
        self.dirty = False
        self._update_fps(cost)

    def _build_hud(self) -> list[tuple[str, tuple[int, int, int]]]:
        if self.hud_lines <= 0:
            return []
        accent = self.spec.get("accent", "#ffffff")
        accent_rgb = parse_hex_color(accent, "accent")
        muted = tuple(
            int(round(component * 0.55 + 70 * 0.45)) for component in accent_rgb
        )
        base_accent = parse_hex_color(self.spec.get("accent", "#ffffff"), "accent")
        name = self.path.name
        effect = self.config.effect.replace(",", "+")
        label = str(self.spec.get("label", self.config.palette))
        progress = ""
        if self.kind == "video" and self.video is not None and self.video.duration > 0:
            current = self.video_source_time
            progress = f"  {_clock(current)}/{_clock(self.video.duration)}"
        badge = ""
        if self.background_active is not None:
            try:
                if self.background_active():
                    badge = "  EXPORT"
            except Exception:
                pass
        state = "  PAUSED" if self.paused else ""
        line1 = (
            f" {name}  |  {effect}  |  {label}  |  "
            f"{self.grid_cols}x{self.grid_rows}  |  "
            f"{self.display_fps:.0f}fps{progress}{state}{badge}"
        )
        now = time.monotonic()
        if self.notice and now < self.notice_until:
            line2 = f" * {self.notice}"
        else:
            line2 = CONTROLS
        if self.hud_lines == 1:
            return [(line1, base_accent)]
        return [(line1, base_accent), (line2, muted)]

    def _update_fps(self, cost: float) -> None:
        now = time.monotonic()
        self._fps_count += 1
        if now - self._fps_mark >= 0.6:
            self.display_fps = self._fps_count / max(0.001, now - self._fps_mark)
            self._fps_count = 0
            self._fps_mark = now

        self._cost_ema = (
            cost if self._cost_ema <= 0.0 else self._cost_ema * 0.9 + cost * 0.1
        )
        if self.paused:
            return
        if now - self._last_adjust < 1.2:
            return
        budget = 1.0 / max(1.0, self.effective_fps)
        if self._cost_ema > budget * 0.90 and self.effective_fps > 12:
            self.effective_fps = max(12.0, self.effective_fps - 2.0)
            self._last_adjust = now
        elif (
            self._cost_ema < budget * 0.55
            and self.effective_fps < self.config.fps
            and now - self._last_adjust > 3.0
        ):
            self.effective_fps = min(float(self.config.fps), self.effective_fps + 1.0)
            self._last_adjust = now

    # ------------------------------------------------------------------
    # Keyboard commands
    # ------------------------------------------------------------------

    def _poll_keys(self) -> None:
        key = self.keys.read()
        if not key:
            return
        if key in ("\x1b", "q", "Q", "\x03"):
            self.exit_requested = True
            return
        if key == " ":
            self._toggle_pause()
        elif key in ("r", "R"):
            self._restart()
        elif key in ("s", "S"):
            self._save_frame()
        elif key in ("+", "="):
            self._change_density(0.1)
        elif key in ("-", "_"):
            self._change_density(-0.1)
        elif key in ("c", "C"):
            self._cycle_palette()
        elif key in ("e", "E"):
            self._cycle_effect()
        elif key in ("h", "H"):
            self._toggle_hud()
        elif key == "?":
            self._notice(CONTROLS)

    def _toggle_pause(self) -> None:
        now = time.monotonic()
        if self.paused:
            self.paused_total += now - self.pause_started
            self.paused = False
            self.last_tick = now
            self._notice("Playing")
        else:
            self.paused = True
            self.pause_started = now
            self._notice("Paused")
        self.dirty = True

    def _restart(self) -> None:
        now = time.monotonic()
        self.started_at = now
        self.paused_total = 0.0
        self.pause_started = 0.0
        self.paused = False
        self.effect_t = 0.0
        self.video_source_time = 0.0
        self.video_ended = False
        self.last_tick = now
        if self.video is not None:
            self.video.rewind()
        self.manager = EffectsManager(
            self.config, self.grid_rows, self.grid_cols, self.spec, self.background
        )
        self._notice("Restarted")
        self.dirty = True

    def _change_density(self, delta: float) -> None:
        old = self.config.density
        self.config.density = round(
            min(3.0, max(0.35, self.config.density + delta)), 2
        )
        if self.config.density == old:
            return
        self.converter = AsciiConverter(self.config.ramp, self.config.density)
        self._rebuild_body_from_cells()
        self._notice(f"Density {self.config.density:.2f}")

    def _cycle_palette(self) -> None:
        choices = palette_names()
        current = self.config.palette
        try:
            index = choices.index(current)
        except ValueError:
            index = -1
        self.config.palette = choices[(index + 1) % len(choices)]
        self.config.colors = ""
        self.spec = palette_spec(self.config.palette)
        self._rebuild_body_from_cells()
        self._notice(f"Palette: {self.spec.get('label', self.config.palette)}")

    def _cycle_effect(self) -> None:
        current = self.config.effect
        try:
            index = EFFECT_CYCLE.index(current)
        except ValueError:
            index = -1
        self.config.effect = EFFECT_CYCLE[(index + 1) % len(EFFECT_CYCLE)]
        self.effect_t = 0.0
        self.manager = EffectsManager(
            self.config, self.grid_rows, self.grid_cols, self.spec, self.background
        )
        self._notice(f"Effect: {self.config.effect}")

    def _toggle_hud(self) -> None:
        self.config.hud = not self.config.hud
        self._rebuild_grid(self.term_size)
        self._notice(f"HUD {'on' if self.config.hud else 'off'}")

    def _save_frame(self) -> None:
        if self.current_frame is None:
            return
        try:
            path = save_current_frame(self.current_frame, self.background)
        except StudioError as exc:
            self._notice(f"Save failed: {exc}")
            return
        self.saved_paths.append(path)
        self._notice(f"Saved {path.name}")

    def _notice(self, message: str, seconds: float = 2.8) -> None:
        self.notice = message
        self.notice_until = time.monotonic() + seconds
        self.dirty = True

    def _poll_notices(self) -> None:
        if self.notice_queue is None:
            return
        try:
            kind, payload = self.notice_queue.get_nowait()
        except queue.Empty:
            return
        if kind == "done":
            count = len(payload) if isinstance(payload, (list, tuple)) else 1
            self.export_messages.append(f"Export complete: {count} file(s)")
            self._notice(f"Background export complete ({count} files)", 4.0)
        else:
            self.export_messages.append(f"Export failed: {payload}")
            self._notice(f"Export failed: {payload}", 5.0)


def _clock(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    return f"{total // 60:02d}:{total % 60:02d}"
