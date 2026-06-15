"""WebRTC video path (Phase 4).

Pipeline: ffmpeg's ``ddagrab`` filter captures the target monitor on
the GPU via the Desktop Duplication API and pipes raw BGRA frames to
us; aiortc encodes them with libx264 (tune zerolatency) and ships H.264
RTP that Safari decodes in hardware inside a <video> element.

Why no NVENC: ddagrab can hardware-encode, but aiortc cannot pass
pre-encoded H.264 through to its RTP packetizer - it owns the encoder.
Raw frames cross the pipe instead and x264-zerolatency does the encode;
at iPad-class resolutions that is a few ms per frame, and the latency
win over MJPEG comes from the video transport (no per-frame JPEG, tiny
jitter buffer), not the encoder.

ddagrab draws the hardware cursor itself (draw_mouse=1 default), so the
MJPEG path's software cursor overlay is not used here.

Threading: aiortc is asyncio, Flask is sync. A dedicated event loop
runs in a daemon thread; Flask's /offer handler bridges into it with
run_coroutine_threadsafe. Each peer connection gets its own ffmpeg
process, killed when the connection dies. A reader thread drains the
pipe and keeps only the newest frame, so a slow consumer gets fresh
frames instead of a growing backlog (pipe buffering = creeping lag).
"""

import asyncio
import os
import re
import shutil
import subprocess
import threading
from fractions import Fraction
from pathlib import Path

import av
import numpy as np
from aiortc import RTCPeerConnection, RTCSessionDescription
from aiortc.mediastreams import AudioStreamTrack, MediaStreamError, VideoStreamTrack
from aiortc.rtcrtpsender import RTCRtpSender

from . import config
try:
    from .audio_capture import (
        CHANNELS,
        FRAME_SAMPLES,
        SAMPLE_RATE,
        LoopbackStream,
        find_output_device,
    )
    _AUDIO_MODULE_OK = True
except ImportError as _audio_import_err:
    _AUDIO_MODULE_OK = False
    print(f"audio: module import failed: {_audio_import_err}")

_loop: asyncio.AbstractEventLoop | None = None
_pcs: set = set()
_monitor: dict | None = None
_ffmpeg: str | None = None
_output_idx: int | None = None
_loopback: LoopbackStream | None = None  # shared across all peer connections


def _find_ffmpeg() -> str | None:
    p = shutil.which("ffmpeg")
    if p:
        return p
    winget = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/WinGet/Links/ffmpeg.exe"
    if winget.exists():
        return str(winget)
    return None


def _probe_output(ffmpeg: str, idx: int) -> tuple[int, int] | None:
    """Grab one frame from a ddagrab output and return its resolution,
    or None if the output doesn't exist."""
    proc = subprocess.run(
        [
            ffmpeg, "-hide_banner",
            "-filter_complex",
            f"ddagrab=output_idx={idx}:framerate=5,hwdownload,format=bgra",
            "-frames:v", "1", "-f", "null", "-",
        ],
        capture_output=True, text=True, timeout=20,
    )
    if proc.returncode != 0:
        return None
    m = re.search(r"Stream #0:0.*?(\d{2,5})x(\d{2,5})", proc.stderr)
    return (int(m.group(1)), int(m.group(2))) if m else None


def _detect_output_idx(ffmpeg: str, monitor: dict) -> int | None:
    """Find the ddagrab output whose resolution matches the target
    monitor. DXGI output order differs from mss order, so probe."""
    want = (monitor["width"], monitor["height"])
    print("webrtc: probing ddagrab outputs (DXGI order differs from mss)...")
    for idx in range(8):
        size = _probe_output(ffmpeg, idx)
        if size is None:
            break
        print(f"  ddagrab output {idx}: {size[0]}x{size[1]}")
        if size == want:
            return idx
    print(
        f"webrtc: no ddagrab output matches the target monitor {want}; "
        "set DR_DDAGRAB_OUTPUT explicitly"
    )
    return None


class DdagrabTrack(VideoStreamTrack):
    """Video track fed by an ffmpeg ddagrab process."""

    def __init__(self, ffmpeg: str, output_idx: int, width: int, height: int):
        super().__init__()
        self._width = width
        self._height = height
        self._frame_bytes = width * height * 4  # BGRA
        self._cond = threading.Condition()
        self._latest: bytes | None = None
        self._seq = 0
        self._consumed = 0
        self._eof = False
        self._proc = subprocess.Popen(
            [
                ffmpeg, "-hide_banner", "-loglevel", "error",
                "-filter_complex",
                f"ddagrab=output_idx={output_idx}:framerate={config.TARGET_FPS},"
                "hwdownload,format=bgra",
                "-f", "rawvideo", "pipe:1",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        threading.Thread(target=self._drain_stdout, daemon=True).start()
        threading.Thread(target=self._drain_stderr, daemon=True).start()

    def _drain_stdout(self) -> None:
        read = self._proc.stdout.read
        while True:
            buf = b""
            while len(buf) < self._frame_bytes:
                chunk = read(self._frame_bytes - len(buf))
                if not chunk:
                    with self._cond:
                        self._eof = True
                        self._cond.notify_all()
                    return
                buf += chunk
            with self._cond:
                self._latest = buf
                self._seq += 1
                self._cond.notify_all()

    def _drain_stderr(self) -> None:
        for line in self._proc.stderr:
            print(f"webrtc ffmpeg: {line.decode(errors='replace').rstrip()}")

    def _next_frame_blocking(self) -> bytes | None:
        with self._cond:
            while self._seq == self._consumed and not self._eof:
                self._cond.wait(timeout=1.0)
            if self._seq == self._consumed:  # EOF with nothing new
                return None
            self._consumed = self._seq
            return self._latest

    async def recv(self) -> av.VideoFrame:
        pts, time_base = await self.next_timestamp()
        data = await asyncio.get_event_loop().run_in_executor(
            None, self._next_frame_blocking
        )
        if data is None:
            raise MediaStreamError("ddagrab capture ended")
        arr = np.frombuffer(data, np.uint8).reshape(self._height, self._width, 4)
        frame = av.VideoFrame.from_ndarray(arr, format="bgra")
        frame.pts = pts
        frame.time_base = time_base
        return frame

    def stop(self) -> None:
        super().stop()
        if self._proc.poll() is None:
            self._proc.kill()


class LoopbackAudioTrack(AudioStreamTrack):
    """Audio track that reads from the shared WASAPI loopback stream."""

    kind = "audio"

    def __init__(self, loopback: LoopbackStream):
        super().__init__()
        self._loopback = loopback
        self._queue = loopback.subscribe()
        self._pts = 0

    async def recv(self) -> av.AudioFrame:
        loop = asyncio.get_event_loop()
        while True:
            try:
                data = await loop.run_in_executor(
                    None, lambda: self._queue.get(timeout=1.0)
                )
                break
            except Exception:
                if self._loopback.stopped:
                    raise MediaStreamError("audio capture ended")

        if data is None:
            raise MediaStreamError("audio capture ended")

        # data: float32 interleaved (FRAME_SAMPLES, CHANNELS)
        # av expects fltp (float32 planar): one plane per channel.
        frame = av.AudioFrame(format="fltp", layout="stereo", samples=FRAME_SAMPLES)
        frame.sample_rate = SAMPLE_RATE
        frame.pts = self._pts
        frame.time_base = Fraction(1, SAMPLE_RATE)
        self._pts += FRAME_SAMPLES
        frame.planes[0].update(np.ascontiguousarray(data[:, 0]).tobytes())
        frame.planes[1].update(np.ascontiguousarray(data[:, 1]).tobytes())
        return frame

    def stop(self) -> None:
        super().stop()
        self._loopback.unsubscribe(self._queue)


async def _offer(sdp: str, type_: str) -> dict:
    pc = RTCPeerConnection()
    _pcs.add(pc)
    video_track = DdagrabTrack(_ffmpeg, _output_idx, _monitor["width"], _monitor["height"])
    pc.addTrack(video_track)

    audio_track: LoopbackAudioTrack | None = None
    if config.AUDIO and _loopback is not None:
        audio_track = LoopbackAudioTrack(_loopback)
        pc.addTrack(audio_track)

    @pc.on("connectionstatechange")
    async def on_state():
        print(f"webrtc: connection {pc.connectionState}")
        if pc.connectionState in ("failed", "closed"):
            video_track.stop()
            if audio_track:
                audio_track.stop()
            await pc.close()
            _pcs.discard(pc)

    await pc.setRemoteDescription(RTCSessionDescription(sdp=sdp, type=type_))
    # Prefer H.264: Safari decodes it in hardware (VP8 is software).
    h264 = [
        c for c in RTCRtpSender.getCapabilities("video").codecs
        if c.mimeType == "video/H264"
    ]
    for t in pc.getTransceivers():
        if t.kind == "video" and h264:
            t.setCodecPreferences(h264)
    answer = await pc.createAnswer()
    # aiortc finishes ICE gathering inside setLocalDescription, so the
    # returned SDP already carries all host candidates (no trickle).
    await pc.setLocalDescription(answer)
    return {
        "sdp": pc.localDescription.sdp,
        "type": pc.localDescription.type,
        "audio": audio_track is not None,
    }


def handle_offer(sdp: str, type_: str) -> dict:
    """Sync bridge for Flask: run the offer/answer exchange on the
    webrtc event loop and wait for the result."""
    fut = asyncio.run_coroutine_threadsafe(_offer(sdp, type_), _loop)
    return fut.result(timeout=30)


def init(monitor: dict) -> bool:
    """Resolve ffmpeg + ddagrab output and start the event loop thread.
    Returns False (caller falls back to MJPEG) if anything is missing."""
    global _loop, _monitor, _ffmpeg, _output_idx, _loopback

    _monitor = monitor
    _ffmpeg = config.FFMPEG or _find_ffmpeg()
    if _ffmpeg is None:
        print("webrtc: ffmpeg not found (install it or set DR_FFMPEG)")
        return False
    print(f"webrtc: using ffmpeg at {_ffmpeg}")

    _output_idx = config.DDAGRAB_OUTPUT
    if _output_idx is None:
        _output_idx = _detect_output_idx(_ffmpeg, monitor)
        if _output_idx is None:
            return False
    print(f"webrtc: capturing ddagrab output {_output_idx}")

    if config.AUDIO:
        if not _AUDIO_MODULE_OK:
            print("audio: skipped (import failed, see above)")
        else:
            result = find_output_device()
            if result:
                dev_idx, dev_name = result
                try:
                    _loopback = LoopbackStream(dev_idx)
                    _loopback.start()
                    print(f"audio: loopback stream started from '{dev_name}'")
                except Exception as exc:
                    print(f"audio: failed to open loopback stream: {exc}")
                    _loopback = None
    else:
        print("audio: disabled (set DR_AUDIO=1 to enable)")

    _loop = asyncio.new_event_loop()
    threading.Thread(target=_loop.run_forever, daemon=True, name="webrtc-loop").start()
    return True
