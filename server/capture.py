"""Monitor enumeration and frame capture via mss.

mss conventions: monitors[0] is the bounding box of the entire virtual
desktop; monitors[1..N] are the physical/virtual displays. monitors[1]
is the primary. A virtual display added by the IddCx driver shows up as
a normal entry here, usually at the highest index.

mss is not thread-safe across threads, so each consumer (each MJPEG
client runs in its own Flask thread) must create its own mss instance —
hence grab_frames() constructs one locally instead of sharing a global.
"""

import time

import mss
from mss.exception import ScreenShotError

from . import config


def enumerate_monitors() -> list[dict]:
    """Return the mss monitor list (index 0 = full virtual desktop)."""
    with mss.mss() as sct:
        return list(sct.monitors)


def print_monitors(monitors: list[dict]) -> None:
    """Print every monitor's index and geometry so the human can identify
    the virtual display."""
    print("Detected monitors (mss indices):")
    for i, m in enumerate(monitors):
        label = "combined virtual desktop" if i == 0 else f"monitor {i}"
        print(
            f"  [{i}] {label}: left={m['left']} top={m['top']} "
            f"width={m['width']} height={m['height']}"
        )


def select_monitor_index(monitors: list[dict]) -> int:
    """Pick the capture target: the configured index if set, otherwise the
    highest non-primary monitor (where the virtual display usually is)."""
    if config.MONITOR_INDEX is not None:
        if not 0 < config.MONITOR_INDEX < len(monitors):
            raise ValueError(
                f"DR_MONITOR_INDEX={config.MONITOR_INDEX} is out of range; "
                f"valid indices are 1..{len(monitors) - 1}"
            )
        return config.MONITOR_INDEX
    if len(monitors) <= 2:
        # Only the primary exists (monitors[0] is the combined desktop).
        # The virtual display driver probably isn't installed/enabled yet.
        print(
            "WARNING: only one monitor detected - capturing the primary. "
            "Install/enable the virtual display driver (see README)."
        )
        return 1
    return len(monitors) - 1


def grab_frames(monitor_index: int):
    """Yield raw mss screenshots of the given monitor, forever.

    Creates its own mss instance (thread safety, see module docstring).

    BitBlt fails whenever the desktop is temporarily uncapturable — the
    lock screen / secure desktop (Win+L, UAC), a display-mode change, or
    a session switch. Instead of letting that kill the stream, rebuild
    the mss handle and retry until capture works again; the browser just
    keeps showing the last frame and resumes when the desktop is back.
    """
    warned = False
    while True:
        try:
            with mss.mss() as sct:
                monitor = sct.monitors[monitor_index]
                while True:
                    shot = sct.grab(monitor)
                    if warned:
                        print(f"capture: monitor {monitor_index} recovered")
                        warned = False
                    yield shot
        except (ScreenShotError, KeyError, IndexError):
            # KeyError/IndexError: display reconfiguration can renumber
            # or remove monitors while we're streaming.
            if not warned:
                print(
                    f"capture: monitor {monitor_index} unavailable "
                    "(lock screen or display change?) - retrying every 1s"
                )
                warned = True
            time.sleep(1.0)
