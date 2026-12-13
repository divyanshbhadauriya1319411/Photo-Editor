"""Sequential video decoding with frame-accurate sampling."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from config import MediaError, SUPPORTED_VIDEO_EXTENSIONS


@dataclass
class VideoInfo:
    path: Path
    width: int
    height: int
    fps: float
    duration: float
    frame_count: int


class VideoStream:
    """A thin, predictable wrapper around OpenCV's VideoCapture."""

    def __init__(self, path: str | Path):
        try:
            import cv2  # imported lazily so image playback also works without it
        except ImportError as exc:  # pragma: no cover - dependency issue
            raise MediaError(
                "OpenCV is required for video and MP4 exports. "
                "Install it with: pip install opencv-python"
            ) from exc
        self._cv2 = cv2
        self.path = Path(path).expanduser()
        if not self.path.exists():
            raise MediaError(f"video not found: {self.path}")
        if self.path.suffix.lower() not in SUPPORTED_VIDEO_EXTENSIONS:
            raise MediaError(
                f"unsupported video type '{self.path.suffix}'. "
                f"Use: {', '.join(sorted(SUPPORTED_VIDEO_EXTENSIONS))}"
            )
        self.cap = cv2.VideoCapture(str(self.path))
        if not self.cap.isOpened():
            raise MediaError(
                f"could not open video '{self.path.name}'. "
                "The codec may not be supported by OpenCV."
            )
        width = int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        height = int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        fps = float(self.cap.get(cv2.CAP_PROP_FPS) or 0.0)
        frame_count = int(self.cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if width <= 0 or height <= 0:
            self.cap.release()
            raise MediaError(f"could not read video dimensions for '{self.path.name}'")
        if not np.isfinite(fps) or fps <= 0.5 or fps > 240:
            fps = 25.0
        duration = frame_count / fps if frame_count > 0 else 0.0
        self.info = VideoInfo(
            path=self.path,
            width=width,
            height=height,
            fps=fps,
            duration=max(0.0, duration),
            frame_count=max(0, frame_count),
        )
        self._next_index = 0
        self._last_index = -1
        self._last_frame: np.ndarray | None = None
        self._closed = False

    @property
    def width(self) -> int:
        return self.info.width

    @property
    def height(self) -> int:
        return self.info.height

    @property
    def fps(self) -> float:
        return self.info.fps

    @property
    def duration(self) -> float:
        return self.info.duration

    def _decode_next(self) -> np.ndarray | None:
        if self._closed:
            return None
        ok, frame = self.cap.read()
        if not ok or frame is None:
            return None
        rgb = self._cv2.cvtColor(frame, self._cv2.COLOR_BGR2RGB)
        self._last_index = self._next_index
        self._last_frame = rgb
        self._next_index += 1
        return rgb

    def read_next(self) -> np.ndarray | None:
        return self._decode_next()

    def read_at(self, target_index: int) -> np.ndarray | None:
        """Return the frame at a source-frame index, skipping when needed."""
        target = max(0, int(target_index))
        if target == self._last_index and self._last_frame is not None:
            return self._last_frame
        if target < self._next_index:
            self.rewind()

        # Large jumps are faster through the codec's seek. Decoders disagree
        # about exact seeking, so small forward skips still decode every frame.
        if target - self._next_index > 8:
            self.cap.set(self._cv2.CAP_PROP_POS_FRAMES, float(target))
            self._next_index = target
            self._last_index = -1
            self._last_frame = None

        while self._next_index <= target:
            frame = self._decode_next()
            if frame is None:
                return None
        return self._last_frame

    def read_at_time(self, seconds: float) -> np.ndarray | None:
        return self.read_at(int(round(max(0.0, seconds) * self.fps)))

    def rewind(self) -> None:
        if self._closed:
            return
        self.cap.set(self._cv2.CAP_PROP_POS_FRAMES, 0.0)
        self._next_index = 0
        self._last_index = -1
        self._last_frame = None

    def release(self) -> None:
        if not self._closed:
            self._closed = True
            try:
                self.cap.release()
            except Exception:
                pass

    def close(self) -> None:
        self.release()

    def __enter__(self) -> "VideoStream":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()

    def __del__(self) -> None:  # pragma: no cover - best-effort cleanup
        try:
            self.release()
        except Exception:
            pass
