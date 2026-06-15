"""Runtime configuration for the DesktopRelay server.

All values can be overridden via environment variables so the human can
tweak behavior without editing code, e.g.:

    set DR_MONITOR_INDEX=2 && python server/app.py
"""

import os

# Index into mss().monitors. Index 0 is the combined virtual desktop,
# 1..N are individual monitors. None means auto-select: the highest
# non-primary monitor index, which is where a freshly added virtual
# display usually lands.
_env_monitor = os.environ.get("DR_MONITOR_INDEX")
MONITOR_INDEX: int | None = int(_env_monitor) if _env_monitor else None

# Network
HOST = os.environ.get("DR_HOST", "0.0.0.0")
PORT = int(os.environ.get("DR_PORT", "8000"))

# Stream tuning
JPEG_QUALITY = int(os.environ.get("DR_JPEG_QUALITY", "70"))
TARGET_FPS = int(os.environ.get("DR_FPS", "30"))

# Draw the mouse pointer into the stream (mss captures exclude it).
SHOW_CURSOR = os.environ.get("DR_SHOW_CURSOR", "1").lower() not in ("0", "false")

# Video transport: "webrtc" (Phase 4, low latency, needs ffmpeg) or
# "mjpeg" (Phase 1 fallback). If webrtc init fails at startup the
# server falls back to mjpeg automatically; /stream always serves
# MJPEG either way.
VIDEO_MODE = os.environ.get("DR_VIDEO_MODE", "webrtc").lower()

# Path to ffmpeg.exe; None = auto-detect (PATH, then the winget shim).
FFMPEG = os.environ.get("DR_FFMPEG") or None

# ddagrab output index of the target monitor. DXGI output order does
# NOT match mss monitor order; None = auto-detect by matching the
# monitor's resolution at startup.
_env_ddagrab = os.environ.get("DR_DDAGRAB_OUTPUT")
DDAGRAB_OUTPUT: int | None = int(_env_ddagrab) if _env_ddagrab else None

# Stream system audio to the browser alongside the WebRTC video.
# Requires a WASAPI output device (Windows Vista+, sounddevice >= 0.4.5).
# The browser starts muted; the viewer unmutes with the 🔊 button.
AUDIO = os.environ.get("DR_AUDIO", "1").lower() not in ("0", "false")

# Gesture thresholds (served to the client via /info).
# Stationary touch longer than this -> right-click.
LONG_PRESS_MS = int(os.environ.get("DR_LONG_PRESS_MS", "500"))
# Movement beyond this (CSS px on the iPad) turns a tap into a drag.
TAP_MAX_DRIFT_PX = int(os.environ.get("DR_TAP_MAX_DRIFT_PX", "12"))
# Two-finger travel (CSS px) per mouse wheel notch.
SCROLL_PX_PER_NOTCH = int(os.environ.get("DR_SCROLL_PX_PER_NOTCH", "30"))
