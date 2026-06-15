"""Flask entrypoint: serves the Safari receiver page, the MJPEG stream,
and the /input WebSocket for touch -> mouse injection.

Run from the project root:

    .venv\\Scripts\\python.exe -m server.app
"""

import json
import socket
from pathlib import Path
from urllib.parse import parse_qs

from flask import Flask, Response, abort, request, send_file
from flask_sock import Sock

from . import capture, config, stream, webrtc_stream
from .input_inject import InputInjector

WEB_DIR = Path(__file__).resolve().parent.parent / "web"

app = Flask(__name__)
sock = Sock(app)

# Resolved once at startup (monitor layout doesn't change mid-session).
_monitor_index: int | None = None   # default share target (usually the virtual display)
_video_mode: str = "mjpeg"          # effective mode; set in main()
_webrtc_monitor: int | None = None  # monitor the WebRTC pipeline captures


@app.route("/")
def index():
    # no-store: Safari caches aggressively; a stale page means stale JS
    # and "nothing works" with no visible error.
    resp = send_file(WEB_DIR / "index.html")
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _resolve_monitor() -> int:
    """Share target for this request: ?monitor=N overrides the default,
    so a client can view a real monitor instead of the virtual display.
    Index 0 is the combined virtual desktop (all monitors at once)."""
    raw = request.args.get("monitor")
    if raw is None:
        return _monitor_index
    try:
        idx = int(raw)
    except ValueError:
        abort(400, "monitor must be an integer mss index")
    if not 0 <= idx < len(capture.enumerate_monitors()):
        abort(400, f"monitor {idx} out of range")
    return idx


@app.route("/info")
def info():
    """Stream geometry for the client. Safari doesn't reliably report
    naturalWidth/Height for MJPEG <img> streams, and the client needs
    the real aspect ratio to map touches through the letterboxing.
    Also lists every monitor so the client can offer a share picker."""
    idx = _resolve_monitor()
    monitors = capture.enumerate_monitors()
    m = monitors[idx]
    return {
        "monitor": idx,
        "defaultMonitor": _monitor_index,
        "monitors": [
            {
                "index": i,
                "label": "All monitors" if i == 0 else f"Monitor {i}",
                "left": mon["left"],
                "top": mon["top"],
                "width": mon["width"],
                "height": mon["height"],
                "primary": i == 1,  # mss convention: monitors[1] is primary
            }
            for i, mon in enumerate(monitors)
        ],
        "width": m["width"],
        "height": m["height"],
        # The WebRTC pipeline captures one fixed monitor; any other
        # share target rides the MJPEG path.
        "videoMode": _video_mode if idx == _webrtc_monitor else "mjpeg",
        # audioEnabled: loopback is running and this monitor uses WebRTC.
        # Audio only flows over WebRTC; MJPEG monitors get no audio.
        "audioEnabled": (
            _video_mode == "webrtc"
            and webrtc_stream._loopback is not None
            and (idx == _webrtc_monitor or _webrtc_monitor is None)
        ),
        # Diagnostic: tells you exactly which condition failed.
        "audioStatus": (
            "ok" if (
                _video_mode == "webrtc"
                and webrtc_stream._loopback is not None
            )
            else "no_loopback" if _video_mode == "webrtc"
            else "mjpeg_mode"
        ),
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
    resp = Response(
        stream.mjpeg_generator(_resolve_monitor()),
        mimetype=stream.MJPEG_MIMETYPE,
    )
    # Safari caches multipart responses by URL and replays the stale
    # stream on revisit, which renders as a blank screen.
    resp.headers["Cache-Control"] = "no-store"
    return resp


@sock.route("/input")
def input_ws(ws):
    peer = ws.environ.get("REMOTE_ADDR", "?")
    # Inject into the same monitor this client is viewing (?monitor=N on
    # the WebSocket URL); a bad value falls back to the default target.
    monitors = capture.enumerate_monitors()
    idx = _monitor_index
    q = parse_qs(ws.environ.get("QUERY_STRING", "")).get("monitor", [None])[0]
    if q is not None:
        try:
            if 0 <= int(q) < len(monitors):
                idx = int(q)
        except ValueError:
            pass
    injector = InputInjector(monitors[idx])
    print(f"/input: client connected from {peer} (monitor {idx})")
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
                injector.handle(msg)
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
    global _monitor_index, _video_mode, _webrtc_monitor

    monitors = capture.enumerate_monitors()
    capture.print_monitors(monitors)
    _monitor_index = capture.select_monitor_index(monitors)
    m = monitors[_monitor_index]
    print(
        f"Default share target [{_monitor_index}]: "
        f"left={m['left']} top={m['top']} width={m['width']} height={m['height']}"
    )
    print("Clients can share any monitor via the on-page picker or ?monitor=N")

    if config.VIDEO_MODE == "webrtc":
        if webrtc_stream.init(m):
            _video_mode = "webrtc"
            _webrtc_monitor = _monitor_index
        else:
            print("webrtc: init failed, falling back to MJPEG")
    print(f"Video mode: {_video_mode}")
    print(f"Open on the iPad:  http://{_lan_ip()}:{config.PORT}")

    # threaded=True so the MJPEG stream doesn't block other requests.
    app.run(host=config.HOST, port=config.PORT, threaded=True)


if __name__ == "__main__":
    main()
