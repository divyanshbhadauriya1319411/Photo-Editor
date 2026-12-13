"""True-color ANSI terminal output with clean alternate-screen handling."""

from __future__ import annotations

import atexit
import os
import shutil
import sys
from typing import Sequence

import numpy as np

ALT_SCREEN_ON = "\x1b[?1049h"
ALT_SCREEN_OFF = "\x1b[?1049l"
CURSOR_HIDE = "\x1b[?25l"
CURSOR_SHOW = "\x1b[?25h"
CLEAR = "\x1b[2J"
HOME = "\x1b[H"
CLEAR_BELOW = "\x1b[0J"
RESET = "\x1b[0m"
# Supported by Windows Terminal, iTerm2, WezTerm and others. Terminals that
# do not understand it simply ignore it.
SYNC_ON = "\x1b[?2026h"
SYNC_OFF = "\x1b[?2026l"


def enable_ansi() -> None:
    """Enable VT sequences on Windows and make Colorama optional."""
    try:
        import colorama

        if hasattr(colorama, "just_fix_windows_console"):
            colorama.just_fix_windows_console()
        else:  # pragma: no cover - older colorama
            colorama.init()
    except Exception:
        pass
    if os.name == "nt":
        try:
            # A no-op command is enough to switch older conhost to VT mode.
            os.system("")
        except Exception:
            pass
    # A filename containing characters the console code page cannot encode
    # should degrade to replacement characters, never crash playback.
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, OSError, ValueError):
        pass


def fg_code(rgb: Sequence[int]) -> str:
    return f"\x1b[38;2;{int(rgb[0])};{int(rgb[1])};{int(rgb[2])}m"


def bg_code(rgb: Sequence[int]) -> str:
    return f"\x1b[48;2;{int(rgb[0])};{int(rgb[1])};{int(rgb[2])}m"


class TerminalRenderer:
    """Compose full frames and write them in a single call."""

    def __init__(self, stream=None):
        self.stream = stream or sys.stdout
        self.entered = False
        self._atexit_registered = False

    def is_tty(self) -> bool:
        try:
            return bool(self.stream.isatty())
        except Exception:
            return False

    def size(self) -> tuple[int, int]:
        fallback = (100, 40)
        try:
            size = shutil.get_terminal_size(fallback=fallback)
            cols = int(size.columns) if size.columns else fallback[0]
            rows = int(size.lines) if size.lines else fallback[1]
        except (OSError, ValueError):
            cols, rows = fallback
        return max(20, min(320, cols)), max(8, min(200, rows))

    def enter(self) -> None:
        if self.entered:
            return
        self.entered = True
        if not self._atexit_registered:
            atexit.register(self.leave)
            self._atexit_registered = True
        try:
            self.stream.write(ALT_SCREEN_ON + CURSOR_HIDE + CLEAR + HOME + RESET)
            self.stream.flush()
        except (BrokenPipeError, OSError):
            pass

    def leave(self) -> None:
        if not self.entered:
            return
        self.entered = False
        try:
            self.stream.write(RESET + CURSOR_SHOW + ALT_SCREEN_OFF)
            self.stream.flush()
        except (BrokenPipeError, OSError, ValueError):
            pass

    def __enter__(self) -> "TerminalRenderer":
        self.enter()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.leave()

    def _image_line(
        self,
        glyphs: np.ndarray,
        colors: np.ndarray,
        row: int,
        left: int,
        cols: int,
    ) -> str:
        grid_cols = int(glyphs.shape[1])
        limit = min(grid_cols, max(0, cols - left))
        if limit <= 0:
            return " " * cols
        parts: list[str] = [" " * max(0, left)]
        current: tuple[int, int, int] | None = None
        for col in range(limit):
            char = str(glyphs[row, col])
            if char == " ":
                parts.append(" ")
                continue
            color = colors[row, col]
            key = (int(color[0]), int(color[1]), int(color[2]))
            if key != current:
                parts.append(fg_code(key))
                current = key
            parts.append(char)
        used = left + limit
        if used < cols:
            parts.append(" " * (cols - used))
        return "".join(parts)

    @staticmethod
    def _text_line(text: str, color: tuple[int, int, int], cols: int) -> str:
        safe = text.replace("\r", " ").replace("\n", " ")[:cols]
        padding = cols - len(safe)
        return fg_code(color) + safe + (" " * max(0, padding))

    def draw(
        self,
        glyphs: np.ndarray,
        colors: np.ndarray,
        background: tuple[int, int, int],
        hud: Sequence[tuple[str, tuple[int, int, int]]] | None = None,
        left_margin: int = 0,
        top_margin: int = 0,
        term_size: tuple[int, int] | None = None,
    ) -> None:
        term_cols, term_rows = term_size or self.size()
        term_cols = max(20, int(term_cols))
        term_rows = max(5, int(term_rows))
        hud_items = list(hud or [])
        grid_rows = int(glyphs.shape[0])
        content_rows = max(1, term_rows - len(hud_items))
        top = max(0, min(int(top_margin), max(0, content_rows - grid_rows)))
        left = max(0, min(int(left_margin), max(0, term_cols - int(glyphs.shape[1]))))

        lines: list[str] = []
        blank = " " * term_cols
        for screen_row in range(content_rows):
            grid_row = screen_row - top
            if 0 <= grid_row < grid_rows:
                lines.append(
                    self._image_line(glyphs, colors, grid_row, left, term_cols)
                )
            else:
                lines.append(blank)
        for text, color in hud_items:
            lines.append(self._text_line(text, color, term_cols))

        frame = (
            SYNC_ON
            + RESET
            + bg_code(background)
            + HOME
            + "\r\n".join(lines)
            + CLEAR_BELOW
            + RESET
            + SYNC_OFF
        )
        try:
            self.stream.write(frame)
            self.stream.flush()
        except (BrokenPipeError, OSError):
            # The terminal or pipe went away; leave cleanup to the caller.
            pass
