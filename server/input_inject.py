"""Normalized iPad coordinates -> OS mouse/keyboard events on the
target monitor.

Choice of injection API (spec asks this to be documented):

- Cursor movement uses raw Win32 ``SetCursorPos`` via ctypes. It takes
  absolute virtual-desktop coordinates (including negative ones and
  offsets beyond the primary monitor), so it cannot suffer the
  "cursor clamps to the primary monitor" failure mode that pyautogui
  has and that pynput can hit in some configurations.
- Button press/release, wheel scroll, and keyboard input use pynput,
  which wraps ``SendInput``. None of these take coordinates (they act
  at the current cursor position / focused window), so multi-monitor
  placement doesn't matter for them.

Coordinates arrive as (u, v) in [0,1], normalized against the rendered
image on the iPad. They map to screen pixels using the *target
monitor's* real geometry: x = left + u*width, y = top + v*height. The
monitor's (left, top) offset inside the Windows virtual desktop is the
#1 source of misplaced clicks - never assume (0, 0).
"""

import ctypes
from ctypes import wintypes

from pynput.keyboard import Controller as KeyboardController, Key
from pynput.mouse import Button, Controller as MouseController

_user32 = ctypes.windll.user32

_SWP_NOZORDER = 0x0004
_SW_RESTORE = 9
_SW_MAXIMIZE = 3

_BUTTONS = {
    "left": Button.left,
    "right": Button.right,
    "middle": Button.middle,
}

# JS KeyboardEvent.key names (lowercased) -> pynput special keys.
_SPECIAL_KEYS = {
    "enter": Key.enter,
    "backspace": Key.backspace,
    "tab": Key.tab,
    "escape": Key.esc,
    "delete": Key.delete,
    " ": Key.space,
    "space": Key.space,
    "arrowleft": Key.left,
    "arrowright": Key.right,
    "arrowup": Key.up,
    "arrowdown": Key.down,
    "home": Key.home,
    "end": Key.end,
    "pageup": Key.page_up,
    "pagedown": Key.page_down,
    "shift": Key.shift,
    "control": Key.ctrl,
    "ctrl": Key.ctrl,
    "alt": Key.alt,
    "meta": Key.cmd,  # Windows key
    "capslock": Key.caps_lock,
    **{f"f{i}": getattr(Key, f"f{i}") for i in range(1, 13)},
}


def _resolve_key(name: str):
    """Map a JS key name to something pynput can press."""
    special = _SPECIAL_KEYS.get(name.lower())
    if special is not None:
        return special
    if len(name) == 1:
        return name  # printable character
    raise KeyError(f"unsupported key {name!r}")


class InputInjector:
    def __init__(self, monitor: dict):
        """monitor: mss geometry dict with left/top/width/height."""
        self._left = monitor["left"]
        self._top = monitor["top"]
        self._width = monitor["width"]
        self._height = monitor["height"]
        self._mouse = MouseController()
        self._keyboard = KeyboardController()

    def _to_screen(self, u: float, v: float) -> tuple[int, int]:
        u = min(max(u, 0.0), 1.0)
        v = min(max(v, 0.0), 1.0)
        # -1 keeps u=1.0 / v=1.0 on the monitor's last pixel row/column
        # instead of spilling onto a neighboring monitor.
        x = self._left + min(round(u * self._width), self._width - 1)
        y = self._top + min(round(v * self._height), self._height - 1)
        return x, y

    # ---- mouse ----

    def move(self, u: float, v: float) -> None:
        x, y = self._to_screen(u, v)
        _user32.SetCursorPos(x, y)

    def down(self, u: float, v: float, button: str = "left") -> None:
        self.move(u, v)
        self._mouse.press(_BUTTONS[button])

    def up(self, u: float, v: float, button: str = "left") -> None:
        self.move(u, v)
        self._mouse.release(_BUTTONS[button])

    def tap(self, u: float, v: float, button: str = "left") -> None:
        self.move(u, v)
        self._mouse.click(_BUTTONS[button])

    def scroll(self, u, v, dx: int, dy: int) -> None:
        """Wheel scroll. Moves to (u, v) first (Windows scrolls the
        window under the cursor) when coordinates are given. dy > 0
        scrolls up, one unit = one wheel notch."""
        if u is not None and v is not None:
            self.move(float(u), float(v))
        self._mouse.scroll(int(dx), int(dy))

    # ---- window management ----

    def pull_window(self) -> None:
        """Move the foreground window onto this monitor.

        Windows opens new windows on the app's remembered monitor (often
        the primary), regardless of which monitor is being viewed
        remotely — there's no way to influence that from outside the
        app. So instead we yank the window over after the fact,
        preserving its maximized state and clamping it to fit."""
        hwnd = _user32.GetForegroundWindow()
        if not hwnd or hwnd == _user32.GetShellWindow():
            return  # nothing focused, or it's the desktop itself
        was_zoomed = bool(_user32.IsZoomed(hwnd))
        if was_zoomed:
            # A maximized window ignores SetWindowPos; restore first,
            # then re-maximize on the new monitor.
            _user32.ShowWindow(hwnd, _SW_RESTORE)
        rect = wintypes.RECT()
        _user32.GetWindowRect(hwnd, ctypes.byref(rect))
        w = min(rect.right - rect.left, self._width)
        h = min(rect.bottom - rect.top, self._height)
        x = self._left + (self._width - w) // 2
        y = self._top + (self._height - h) // 2
        _user32.SetWindowPos(hwnd, 0, x, y, w, h, _SWP_NOZORDER)
        if was_zoomed:
            _user32.ShowWindow(hwnd, _SW_MAXIMIZE)

    # ---- keyboard ----

    def key(self, name: str, action: str = "press") -> None:
        k = _resolve_key(name)
        if action == "down":
            self._keyboard.press(k)
        elif action == "up":
            self._keyboard.release(k)
        else:  # "press" = down + up
            self._keyboard.press(k)
            self._keyboard.release(k)

    def text(self, s: str) -> None:
        self._keyboard.type(s)

    # ---- dispatch ----

    def handle(self, msg: dict) -> None:
        """Dispatch a decoded WebSocket message from the iPad."""
        kind = msg.get("type")
        if kind == "scroll":
            self.scroll(
                msg.get("u"), msg.get("v"),
                msg.get("dx", 0), msg.get("dy", 0),
            )
            return
        if kind == "key":
            self.key(str(msg["key"]), msg.get("action", "press"))
            return
        if kind == "text":
            self.text(str(msg.get("text", "")))
            return
        if kind == "pull":
            self.pull_window()
            return

        u, v = float(msg.get("u", 0)), float(msg.get("v", 0))
        button = msg.get("button", "left")
        if kind == "move":
            self.move(u, v)
        elif kind == "down":
            self.down(u, v, button)
        elif kind == "up":
            self.up(u, v, button)
        elif kind == "tap":
            self.tap(u, v, button)
