"""Phase 4 smoke test: full WebRTC loopback against the running server.

Posts a real SDP offer to /offer, receives the H.264 track, decodes 30
frames, and reports resolution and effective frame rate.

Run:  .venv\\Scripts\\python.exe test_webrtc.py
Delete this file once Phase 4 is accepted.
"""

import asyncio
import json
import time
import urllib.request

from aiortc import RTCPeerConnection, RTCSessionDescription

N_FRAMES = 30


async def main():
    pc = RTCPeerConnection()
    pc.addTransceiver("video", direction="recvonly")
    done = asyncio.Event()
    frames = []

    @pc.on("track")
    def on_track(track):
        async def consume():
            while len(frames) < N_FRAMES:
                frame = await track.recv()
                frames.append((time.monotonic(), frame.width, frame.height))
            done.set()
        asyncio.ensure_future(consume())

    await pc.setLocalDescription(await pc.createOffer())
    req = urllib.request.Request(
        "http://127.0.0.1:8000/offer",
        data=json.dumps({
            "sdp": pc.localDescription.sdp,
            "type": pc.localDescription.type,
        }).encode(),
        headers={"Content-Type": "application/json"},
    )
    answer = json.loads(urllib.request.urlopen(req, timeout=30).read())
    await pc.setRemoteDescription(RTCSessionDescription(**answer))

    await asyncio.wait_for(done.wait(), timeout=30)
    t0, w, h = frames[0]
    t1 = frames[-1][0]
    fps = (len(frames) - 1) / (t1 - t0)
    print(f"received {len(frames)} frames at {w}x{h}, {fps:.1f} fps")
    print("PASS" if w > 0 and fps > 15 else "FAIL")
    await pc.close()


asyncio.run(main())
