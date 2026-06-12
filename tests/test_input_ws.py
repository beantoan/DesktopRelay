"""Phase 2 smoke test: drive /input over a real WebSocket and verify the
cursor lands on exact pixels of the target monitor. Move-only (no
clicks), and the original cursor position is restored afterwards.

Run:  .venv\\Scripts\\python.exe test_input_ws.py
Delete this file once Phase 2 is accepted.
"""

import ctypes
import json
import time

import simple_websocket

user32 = ctypes.windll.user32


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def cursor_pos():
    p = POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


# Geometry of monitor [3] as enumerated at server startup.
LEFT, TOP, W, H = 5760, 0, 800, 600

CASES = [
    ("top-left     u=0   v=0  ", 0.0, 0.0, (LEFT, TOP)),
    ("top-right    u=1   v=0  ", 1.0, 0.0, (LEFT + W - 1, TOP)),
    ("bottom-left  u=0   v=1  ", 0.0, 1.0, (LEFT, TOP + H - 1)),
    ("bottom-right u=1   v=1  ", 1.0, 1.0, (LEFT + W - 1, TOP + H - 1)),
    ("center       u=0.5 v=0.5", 0.5, 0.5, (LEFT + W // 2, TOP + H // 2)),
]

original = cursor_pos()
ws = simple_websocket.Client("ws://127.0.0.1:8000/input")
try:
    failures = 0
    for label, u, v, expected in CASES:
        ws.send(json.dumps({"type": "move", "u": u, "v": v}))
        time.sleep(0.15)  # let the server process the message
        got = cursor_pos()
        ok = got == expected
        failures += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {label}  expected={expected} got={got}")
    print("ALL PASS" if not failures else f"{failures} FAILURE(S)")
finally:
    ws.close()
    user32.SetCursorPos(*original)
