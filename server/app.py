"""Flask entrypoint: serves the Safari receiver page, the MJPEG stream,
and the /input WebSocket for touch -> mouse injection.

Run from the project root:

    .venv\\Scripts\\python.exe -m server.app
"""

import json
import socket
from pathlib import Path

from flask import Flask, Response, request, send_file
from flask_sock import Sock

from . import capture, config, stream, webrtc_stream
from .input_inject import InputInjector

WEB_DIR = Path(__file__).resolve().parent.parent / "web"

app = Flask(__name__)
sock = Sock(app)

# Resolved once at startup (monitor layout doesn't change mid-session).
_monitor_index: int | None = None
_injector: InputInjector | None = None
_video_mode: str = "mjpeg"  # effective mode; set in main()


@app.route("/")
def index():
    # no-store: Safari caches aggressively; a stale page means stale JS
    # and "nothing works" with no visible error.
    resp = send_file(WEB_DIR / "index.html")
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/info")
def info():
    """Stream geometry for the client. Safari doesn't reliably report
    naturalWidth/Height for MJPEG <img> streams, and the client needs
    the real aspect ratio to map touches through the letterboxing."""
    m = capture.enumerate_monitors()[_monitor_index]
    return {
        "width": m["width"],
        "height": m["height"],
        "videoMode": _video_mode,
        "longPressMs": config.LONG_PRESS_MS,
        "tapMaxDriftPx": config.TAP_MAX_DRIFT_PX,
        "scrollPxPerNotch": config.SCROLL_PX_PER_NOTCH,
    }


@app.route("/offer", methods=["POST"])
def offer():
    """WebRTC signaling: browser posts an SDP offer, gets the answer."""
    if _video_mode != "webrtc":
        return {"error": "webrtc disabled"}, 503
    params = request.get_json()
    try:
        return webrtc_stream.handle_offer(params["sdp"], params["type"])
    except Exception as exc:  # surface to the client so it can fall back
        print(f"/offer failed: {exc!r}")
        return {"error": str(exc)}, 500


@app.route("/stream")
def mjpeg_stream():
    return Response(
        stream.mjpeg_generator(_monitor_index),
        mimetype=stream.MJPEG_MIMETYPE,
    )


@sock.route("/input")
def input_ws(ws):
    peer = ws.environ.get("REMOTE_ADDR", "?")
    print(f"/input: client connected from {peer}")
    try:
        while True:
            raw = ws.receive()
            if raw is None:
                break
            try:
                msg = json.loads(raw)
                # Log everything except moves (too chatty) so touch
                # problems are diagnosable from the server console.
                if msg.get("type") != "move":
                    print(f"/input: {raw}")
                _injector.handle(msg)
            except (ValueError, KeyError) as exc:
                # Bad message shouldn't kill the connection.
                print(f"/input: ignoring malformed message ({exc}): {raw!r}")
    finally:
        print(f"/input: client {peer} disconnected")


def _lan_ip() -> str:
    """Best-effort LAN IP: open a UDP socket toward a public address (no
    traffic is sent) and read back the local interface address."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def main() -> None:
    global _monitor_index, _injector, _video_mode

    monitors = capture.enumerate_monitors()
    capture.print_monitors(monitors)
    _monitor_index = capture.select_monitor_index(monitors)
    m = monitors[_monitor_index]
    _injector = InputInjector(m)
    print(
        f"Capturing monitor [{_monitor_index}]: "
        f"left={m['left']} top={m['top']} width={m['width']} height={m['height']}"
    )

    if config.VIDEO_MODE == "webrtc":
        if webrtc_stream.init(m):
            _video_mode = "webrtc"
        else:
            print("webrtc: init failed, falling back to MJPEG")
    print(f"Video mode: {_video_mode}")
    print(f"Open on the iPad:  http://{_lan_ip()}:{config.PORT}")

    # threaded=True so the MJPEG stream doesn't block other requests.
    app.run(host=config.HOST, port=config.PORT, threaded=True)


if __name__ == "__main__":
    main()
