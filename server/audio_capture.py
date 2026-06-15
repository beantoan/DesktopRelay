"""WASAPI loopback audio capture via sounddevice.

Opens a WASAPI output device in loopback mode so that whatever the PC is
currently playing is captured and available to WebRTC audio tracks.

sounddevice is an optional dependency: if it is not installed the module
still imports cleanly and find_output_device() returns None so the caller
skips audio gracefully without crashing.
"""

import queue
import threading
from typing import Optional

import numpy as np

try:
    import sounddevice as sd
    _SD_AVAILABLE = True
except ImportError:
    _SD_AVAILABLE = False

SAMPLE_RATE = 48_000   # Hz — Opus native; sounddevice resamples if needed
CHANNELS = 2
FRAME_SAMPLES = 960    # 20 ms at 48 kHz — Opus native frame size
_QUEUE_MAXSIZE = 50    # ~1 s headroom; drop oldest if a reader falls behind


def find_output_device() -> Optional[tuple[int, str]]:
    """Return (device_index, name) of a WASAPI output device suitable for
    loopback capture, or None with a printed reason if unavailable.

    Strategy:
    1. Find the WASAPI host API index (fails gracefully if not present).
    2. Prefer the default output device if it is WASAPI.
    3. Fall back to the first available WASAPI output device.
    """
    if not _SD_AVAILABLE:
        print("audio: sounddevice not installed — run: pip install sounddevice==0.5.1")
        return None

    try:
        apis = sd.query_hostapis()
        devices = sd.query_devices()
    except Exception as exc:
        print(f"audio: failed to query audio devices: {exc}")
        return None

    # Find WASAPI host API index.
    wasapi_idx = next(
        (i for i, h in enumerate(apis) if "WASAPI" in h["name"]), None
    )
    if wasapi_idx is None:
        print("audio: WASAPI host API not found — audio unavailable")
        return None

    # Try the default output device first.
    try:
        default = sd.query_devices(kind="output")
        if default["hostapi"] == wasapi_idx:
            idx = int(default["index"])
            print(f"audio: using default output '{default['name']}' (device {idx}) for loopback")
            return idx, default["name"]
        else:
            print(
                f"audio: default output '{default['name']}' uses "
                f"'{apis[default['hostapi']]['name']}', not WASAPI — searching others"
            )
    except Exception:
        pass

    # Search all devices for a WASAPI output.
    for i, dev in enumerate(devices):
        if dev["hostapi"] == wasapi_idx and dev["max_output_channels"] > 0:
            print(f"audio: found WASAPI output '{dev['name']}' (device {i}) for loopback")
            return i, dev["name"]

    print("audio: no WASAPI output device found — audio unavailable")
    return None


class LoopbackStream:
    """Captures system audio output and fans it out to subscriber queues.

    One sounddevice InputStream runs in the background. Each subscriber
    receives an independent queue so multiple peer connections drain at
    their own rate.
    """

    def __init__(self, device_idx: int):
        self._lock = threading.Lock()
        self._subscribers: list[queue.Queue] = []
        self._stopped = False
        self._stream = sd.InputStream(
            device=device_idx,
            samplerate=SAMPLE_RATE,
            channels=CHANNELS,
            dtype="float32",
            blocksize=FRAME_SAMPLES,
            extra_settings=sd.WasapiSettings(loopback=True),
            callback=self._callback,
        )

    def _callback(self, indata: np.ndarray, frames: int, time_info, status) -> None:
        data = indata.copy()
        with self._lock:
            for q in self._subscribers:
                if q.qsize() >= _QUEUE_MAXSIZE:
                    try:
                        q.get_nowait()  # drop oldest frame to make room
                    except queue.Empty:
                        pass
                q.put_nowait(data)

    def start(self) -> None:
        self._stream.start()

    def stop(self) -> None:
        self._stopped = True
        self._stream.stop()
        self._stream.close()
        with self._lock:
            for q in self._subscribers:
                q.put_nowait(None)  # unblock waiting readers

    def subscribe(self) -> "queue.Queue[Optional[np.ndarray]]":
        q: queue.Queue = queue.Queue()
        with self._lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: "queue.Queue") -> None:
        with self._lock:
            try:
                self._subscribers.remove(q)
            except ValueError:
                pass

    @property
    def stopped(self) -> bool:
        return self._stopped
