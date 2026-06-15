# DesktopRelay

Turn **any device with a browser** — an iPad, an Android tablet, a phone,
another laptop — into a wireless **extended display** for a Windows 11 PC.
Not a mirror: Windows treats it as a real extra monitor. Drag windows onto
it, then click, type, and scroll from the remote device by touch or mouse.

The receiver side is just **a browser pointed at your PC** — no app, no
store account, no install. It works over your local network out of the box,
and over the internet via a VPN or tunnel (see
[Remote access](#remote-access-over-the-internet)).

## Features

- 🖥️ **True extended display** — Windows sees a real additional monitor
  (via an IddCx virtual display driver)
- 🪟 **Share any monitor** — defaults to the virtual display, but the
  in-page picker can switch to any real monitor (or all monitors
  combined) for remote viewing and control
- 🔊 **System audio streaming** — whatever the PC plays is streamed
  alongside the video over WebRTC (Opus codec); start muted, tap 🔇 to
  unmute; disabled when falling back to MJPEG
- ⚡ **Low-latency WebRTC/H.264 video** — GPU capture with ffmpeg `ddagrab`,
  hardware-decoded in the browser; automatic MJPEG fallback when ffmpeg is
  absent
- 👆 **Full touch input** — tap to click, drag to move, long-press to
  right-click, two-finger scroll (mouse/trackpad work too on non-touch
  devices)
- ⌨️ **Keyboard support** — on-screen keyboard, predictive text, and
  hardware-keyboard shortcuts (Ctrl+C, …)
- 🖱️ **Pointer rendering** — see the Windows cursor on the remote device
- 🌐 **Zero-install receiver** — a single static HTML page, vanilla JS;
  runs in Safari, Chrome, Edge, Firefox on any OS
- 🔄 **Auto-reconnect** — after a server restart, Wi-Fi blip, or the
  browser backgrounding the tab, the page recovers by itself; no manual
  refresh needed
- 🔗 **Works anywhere** — same Wi-Fi by default; from anywhere over the
  internet via VPN/tunnel

## How it works

```
[IddCx Virtual Display Driver]  →  Windows renders a real 2nd desktop
        │
        ▼  GPU capture (ffmpeg ddagrab / mss)
   Python server (Flask)
        │
        ▼  WebRTC H.264 (or MJPEG fallback)
   Any browser  <video> / <img>   (iPad, Android, laptop, …)
        ▲
        │  WebSocket: normalized touch/mouse + key events
   SetCursorPos / SendInput injection
```

The virtual monitor sits at an offset inside the Windows virtual desktop;
capture and input injection both use its real geometry, so touches land
exactly where you tap.

## Requirements

- Windows 11 (Windows 10 should work too)
- Python 3.11+
- [Virtual Display Driver (IddCx)](https://github.com/itsmikethetech/Virtual-Display-Driver)
  — see installation below
- ffmpeg (optional, enables the low-latency WebRTC path):
  `winget install Gyan.FFmpeg`
- `sounddevice` Python package — installed automatically via
  `requirements.txt`; audio requires a WASAPI output device (all
  Windows 10/11 machines with speakers/headphones qualify)
- Any device with a modern browser (Safari, Chrome, Edge, Firefox) —
  on the same network, or connected via VPN/tunnel for internet access

## Installation

### 1. Install the virtual display driver (manual, one-time)

This app does **not** create the extra monitor itself:

1. Install the community open-source **Virtual Display Driver (IddCx,
   Windows 10/11)** — the itsmikethetech / MikeTheTech community fork on
   GitHub. Download the **latest signed release** and follow its install
   instructions.
2. Open **Settings → System → Display** and confirm a new monitor appeared.
3. Set it to **Extend these displays** (not Duplicate).
4. Give it a resolution matching the device you'll view it on, e.g.
   **2360×1640** (iPad Air), **1920×1200** (common Android tablets), or
   a 4:3 fallback like 2048×1536.

### 2. Set up the server

```powershell
git clone <this-repo>
cd DesktopRelay
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Usage

Start the server from the project root:

```powershell
.venv\Scripts\python.exe -m server.app
```

The console prints every detected monitor, which one is being captured, the
video mode (webrtc/mjpeg), and the URL to open on the remote device — e.g.
`http://192.168.1.50:8000`. Open it in any browser (Safari, Chrome, Edge,
Firefox) and drag a window onto the extended display.

> **Firewall:** the first run may trigger a Windows Firewall prompt — allow
> access on **private networks** so remote devices can connect. WebRTC also
> uses random UDP ports; if video doesn't start, check Python is allowed for
> UDP.

### Choosing which monitor to share

By default the server shares the **highest-index monitor**, which is
normally the virtual display. Each connected device can switch to a
different monitor — including your real ones — in two ways:

- **In the page:** tap the 🖥️ button (top right) and pick a monitor from
  the list. "All monitors" shares the entire combined desktop.
- **In the URL:** open `http://<windows-ip>:8000/?monitor=2` directly
  (the startup console lists every monitor with its index; `0` is the
  combined desktop).

Touch and keyboard input always target the monitor you are viewing.

> **Note:** sharing a real monitor *mirrors* it (you see the same screen
> in both places), and remote taps move your actual cursor — unlike the
> virtual display, which is an independent extra screen.

To change the *default* (e.g. if auto-selection picks the wrong one):

```powershell
$env:DR_MONITOR_INDEX = "2"
.venv\Scripts\python.exe -m server.app
```

The low-latency WebRTC path is pinned to the default monitor; other
monitors stream over MJPEG automatically.

### Controls (touch devices)

| Gesture | Action |
| --- | --- |
| Tap | Left click |
| Drag | Press–move–release (move windows, select text) |
| Long-press (~500 ms, stationary) | Right click (a blue ring confirms it) |
| Two-finger drag | Scroll wheel (content follows your fingers) |
| ⌨ button (top right) | Toggle the on-screen keyboard |
| 🖥️ button (next to ⌨) | Choose which monitor to share |
| ⤓ button (next to 🖥️) | Pull the active window onto this monitor |
| 🔇 button (next to ⤓) | Unmute / mute system audio (WebRTC only) |

On devices with a mouse or trackpad (e.g. another laptop), click and drag
work the same way through the pointer.

The status dot (top left) shows the input channel: green = connected.

Keyboard input supports normal text (including predictive text), Enter,
Backspace, arrows, and — with a hardware keyboard — modifiers and shortcuts
like Ctrl+C.

## Remote access over the internet

DesktopRelay works from outside your home network too — the receiver is
plain HTTP/WebSocket, so any path that can reach the server works. The
recommended way is a **VPN or tunnel**, which keeps the server off the
public internet:

- **[Tailscale](https://tailscale.com/)** (easiest): install it on the PC
  and the remote device, then open `http://<tailscale-ip>:8000` from
  anywhere. Traffic is end-to-end encrypted by WireGuard.
- **WireGuard / OpenVPN** to your home router, then use the normal LAN URL.
- **Port forwarding** on your router also works, but is **not recommended**
  as-is — see the warning below.

> ⚠️ **Security warning:** the server has **no authentication and no
> encryption (plain HTTP)**. Anyone who can reach the port can watch your
> screen and inject mouse/keyboard input into your PC. Never expose it
> directly to the public internet via port forwarding; always put it behind
> a VPN/tunnel (Tailscale, WireGuard) or, at minimum, an authenticating
> reverse proxy with TLS.

Note for the WebRTC video mode: across NAT/firewalls without a VPN, the
peer connection may fail to establish (no TURN server is configured). Over
a VPN such as Tailscale this is not an issue; otherwise set
`DR_VIDEO_MODE=mjpeg` as a reliable fallback, since MJPEG rides on the same
single HTTP port.

## Configuration

All settings are environment variables (see `server/config.py`):

| Variable | Default | Description |
| --- | --- | --- |
| `DR_MONITOR_INDEX` | auto | Default monitor to share (mss index; clients can override per-session via the picker or `?monitor=N`) |
| `DR_HOST` | `0.0.0.0` | Bind address |
| `DR_PORT` | `8000` | HTTP/WebSocket port |
| `DR_VIDEO_MODE` | `webrtc` | `webrtc` or `mjpeg` |
| `DR_AUDIO` | `1` | Stream system audio alongside WebRTC video (`0` to disable) |
| `DR_FPS` | `30` | Capture frame rate |
| `DR_JPEG_QUALITY` | `70` | MJPEG quality (1–100) |
| `DR_SHOW_CURSOR` | `1` | Draw the pointer into the MJPEG stream |
| `DR_FFMPEG` | auto | Path to `ffmpeg.exe` |
| `DR_DDAGRAB_OUTPUT` | auto | DXGI output index for ddagrab capture |
| `DR_LONG_PRESS_MS` | `500` | Long-press duration for right-click |
| `DR_TAP_MAX_DRIFT_PX` | `12` | Movement that turns a tap into a drag |
| `DR_SCROLL_PX_PER_NOTCH` | `30` | Two-finger travel per wheel notch |

## Project structure

```
DesktopRelay/
├── README.md
├── requirements.txt
├── server/
│   ├── app.py             # Flask app, routes, entrypoint
│   ├── capture.py         # monitor enumeration + frame grab (mss)
│   ├── stream.py          # MJPEG multipart generator
│   ├── webrtc_stream.py   # WebRTC path (ffmpeg ddagrab + aiortc)
│   ├── input_inject.py    # normalized coords → mouse/keyboard events
│   └── config.py          # all tunables
└── web/
    └── index.html         # the browser receiver (single file, no build)
```

## Troubleshooting

- **Video doesn't appear / falls back to MJPEG** — check ffmpeg is installed
  and the Windows Firewall allows Python (TCP *and* UDP, private networks).
- **Wrong monitor is streamed** — set `DR_MONITOR_INDEX` (the console lists
  all monitors with their geometry at startup).
- **Clicks land in the wrong place / nothing happens** — make sure only one
  server instance is running, and always start it with the venv interpreter
  (`.venv\Scripts\python.exe -m server.app`).
- **WebRTC captures the wrong monitor** — DXGI output order differs from mss
  order; auto-detection matches by resolution, so if two monitors share a
  resolution set `DR_DDAGRAB_OUTPUT` explicitly.
- **Apps open on the main screen** — that's Windows placement behavior: new
  windows appear on the app's remembered monitor (often the primary), no
  matter which monitor you're viewing. Tap the **⤓ button** to pull the
  newly opened window onto the shared monitor. Windows also remembers where
  an app was last closed, so after pulling it once and closing it there, it
  reopens there next time.

## Roadmap

- [x] Phase 1 — MJPEG stream of the virtual display
- [x] Phase 2 — touch → click input channel
- [x] Phase 3 — keyboard + gestures (right-click, scroll)
- [x] Phase 4 — WebRTC/H.264 low-latency video via ffmpeg ddagrab
- [ ] PyInstaller single-`.exe` distribution

## License

MIT
