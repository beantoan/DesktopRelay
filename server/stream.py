"""MJPEG stream generator: grabs the target monitor, JPEG-encodes each
frame, and yields multipart/x-mixed-replace parts.

mss captures do NOT include the mouse cursor, so when enabled we draw a
synthetic arrow at the live cursor position (GetCursorPos) whenever it
is on the captured monitor. Note GetCursorPos returns physical pixels
here because mss makes the process DPI-aware on Windows.
"""

import ctypes
import io
import time

from PIL import Image, ImageDraw

from . import capture, config

MJPEG_MIMETYPE = "multipart/x-mixed-replace; boundary=frame"

_user32 = ctypes.windll.user32


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


# Classic arrow pointer as a polygon, hotspot at (0, 0), ~20px tall.
_CURSOR_POLY = [
    (0, 0), (0, 16), (4, 13), (7, 20), (10, 19), (7, 12), (12, 12),
]


def _draw_cursor(img: Image.Image, monitor: dict) -> None:
    p = _POINT()
    if not _user32.GetCursorPos(ctypes.byref(p)):
        return
    cx = p.x - monitor["left"]
    cy = p.y - monitor["top"]
    if not (0 <= cx < monitor["width"] and 0 <= cy < monitor["height"]):
        return
    draw = ImageDraw.Draw(img)
    poly = [(cx + dx, cy + dy) for dx, dy in _CURSOR_POLY]
    # White fill with black outline stays visible on any background.
    draw.polygon(poly, fill=(255, 255, 255), outline=(0, 0, 0), width=2)


def mjpeg_generator(monitor_index: int):
    """Yield MJPEG multipart chunks for the given monitor, capped at
    config.TARGET_FPS so the capture loop doesn't peg a CPU core."""
    frame_interval = 1.0 / config.TARGET_FPS
    monitor = capture.enumerate_monitors()[monitor_index]
    frames = capture.grab_frames(monitor_index)

    for shot in frames:
        start = time.monotonic()

        # mss returns BGRA; convert to RGB for JPEG.
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        if config.SHOW_CURSOR:
            _draw_cursor(img, monitor)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=config.JPEG_QUALITY)
        jpeg = buf.getvalue()

        yield (
            b"--frame\r\n"
            b"Content-Type: image/jpeg\r\n"
            + f"Content-Length: {len(jpeg)}\r\n\r\n".encode()
            + jpeg
            + b"\r\n"
        )

        elapsed = time.monotonic() - start
        if elapsed < frame_interval:
            time.sleep(frame_interval - elapsed)
