"""Root FastAPI entrypoint for Vercel and local `uvicorn app:app` execution."""

from __future__ import annotations

import sys
from pathlib import Path

from fastapi import FastAPI  # noqa: F401

STUDIO_DIR = Path(__file__).resolve().parent / "ascii-terminal-studio"
if str(STUDIO_DIR) not in sys.path:
    sys.path.insert(0, str(STUDIO_DIR))

from server import app  # noqa: E402, F401
