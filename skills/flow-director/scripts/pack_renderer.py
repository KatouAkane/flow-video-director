"""Frame-exact local pack rendering with a temporary Chromium profile and CDP."""
import base64
from contextlib import contextmanager, nullcontext
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import tempfile
import time
from typing import Protocol
from urllib.parse import urlsplit

if __package__:
    from . import fast_assembler
    from .quote_gate import output_path
else:
    import fast_assembler
    from quote_gate import output_path


PACKS = Path(__file__).resolve().parents[1] / "packs"
PACK_IDS = ("pack_01_tvc_macro", "pack_02_product_launch", "pack_03_narrative_cinema")


def shot_config(shot):
    config = {**shot.get("typography", {}), **shot.get("pack_config", {})}
    if "accent_hex" in config:
        config.setdefault("accentHex", config["accent_hex"])
    for key, field in (("character_id", "characterName"), ("palette_hex", "paletteHex"),
                       ("subtitle_line", "quoteLine")):
        value = config.get(key, shot.get(key))
        if value:
            config.setdefault(field, value)
    return config


def resolve_browser() -> str | None:
    override = os.environ.get("FLOW_BROWSER_BIN")
    if override:
        path = Path(override)
        if not path.is_file():
            raise FileNotFoundError("Invalid FLOW_BROWSER_BIN")
        return str(path.resolve())
    for exe, vendor in (("msedge", "Microsoft/Edge"), ("chrome", "Google/Chrome")):
        for key in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
            if root := os.environ.get(key):
                path = Path(root) / vendor / "Application" / (exe + ".exe")
                if path.is_file():
                    return str(path)
        if path := shutil.which(exe):
            return path
    return None


class Transport(Protocol):
    """CDP commands return the inner result, with protocol errors raised."""
    def call(self, method: str, params: dict | None = None) -> dict: ...


class _WebSocket:
    """Synchronous CDP transport for a dedicated local browser, RFC 6455."""
    def __init__(self, sock, stream, port, path):
        self.sock, self.stream = sock, stream
        self.seq = 0
        self.session = None
        key = base64.b64encode(os.urandom(16))
        request = (
            f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\n"
            f"Sec-WebSocket-Key: {key.decode()}\r\n\r\n"
        )
        sock.sendall(request.encode("ascii"))
        if stream.readline(4096).split()[1:2] != [b"101"]:
            raise OSError("Browser rejected CDP upgrade")
        headers = {}
        while line := stream.readline(4096).strip():
            name, _, value = line.partition(b":")
            headers[name.lower()] = value.strip()
        digest = hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest()
        if headers.get(b"sec-websocket-accept") != base64.b64encode(digest):
            raise OSError("Invalid CDP handshake")

    def _send(self, payload, opcode=1):
        size = len(payload)
        if size < 126:
            length = bytes([128 + size])
        elif size < 65536:
            length = b"\xfe" + struct.pack("!H", size)
        else:
            length = b"\xff" + struct.pack("!Q", size)
        mask = os.urandom(4)
        data = bytes(c ^ mask[i % 4] for i, c in enumerate(payload))
        self.sock.sendall(bytes([128 + opcode]) + length + mask + data)

    def _read(self, size):
        data = self.stream.read(size)
        if len(data) != size:
            raise OSError("CDP connection closed")
        return data

    def _receive(self):
        message = bytearray()
        while True:
            flags, size = self._read(2)
            opcode = flags & 15
            if size & 128 or flags & 112 or opcode not in (0, 1, 9, 10):
                raise OSError(f"Unexpected CDP frame ({opcode})")
            if size >= 126:
                size = int.from_bytes(self._read(2 if size == 126 else 8), "big")
            if len(message) + size > 256 * 1024 * 1024:
                raise OSError("CDP response too large")
            data = self._read(size)
            if opcode == 9:
                self._send(data, 10)
            elif opcode != 10:
                message.extend(data)
                if flags & 128:
                    return json.loads(message)

    def call(self, method, params=None):
        self.seq += 1
        cmd = {"id": self.seq, "method": method, "params": params or {}}
        if self.session and not method.startswith(("Target.", "Browser.")):
            cmd["sessionId"] = self.session
        self._send(json.dumps(cmd).encode())
        while True:
            response = self._receive()
            if response.get("id") != self.seq:
                continue  # asynchronous CDP event
            if "error" in response:
                raise OSError(f"{method}: {response['error']}")
            return response["result"]


def evaluate(cdp: Transport, expression: str):
    reply = cdp.call("Runtime.evaluate", {
        "expression": expression, "returnByValue": True, "awaitPromise": True,
    })
    if "exceptionDetails" in reply:
        raise ValueError(f"JavaScript failed: {reply['exceptionDetails']}")
    return reply["result"].get("value")


def _endpoint(process, profile):
    active = profile / "DevToolsActivePort"
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise OSError(f"Headless browser exited ({process.returncode})")
        if active.exists():
            lines = active.read_text(encoding="ascii").splitlines()
            if len(lines) >= 2 and lines[1].startswith("/devtools/browser/"):
                return int(lines[0]), lines[1]
        time.sleep(0.05)
    raise TimeoutError("No DevToolsActivePort from local browser")


@contextmanager
def browser_transport(url):
    """Open a local preview page with no access to any existing browser profile."""
    target = urlsplit(url)
    if not ((target.scheme == "file" and not target.netloc)
            or (target.scheme == "http" and target.hostname == "127.0.0.1")):
        raise ValueError("Only local pages are supported")
    browser = resolve_browser()
    if not browser:
        raise FileNotFoundError("Set FLOW_BROWSER_BIN to msedge.exe or chrome.exe")
    with tempfile.TemporaryDirectory(prefix="flow_cdp_") as tmp:
        profile = output_path(tmp)
        command = [
            browser, "--headless=new", "--no-first-run", "--no-default-browser-check",
            "--disable-extensions", "--disable-background-networking", "--disable-sync",
            "--remote-debugging-address=127.0.0.1", "--remote-debugging-port=0",
            f"--user-data-dir={profile}", "about:blank",
        ]
        process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            port, path = _endpoint(process, profile)
            with socket.create_connection(("127.0.0.1", port), timeout=30) as sock, sock.makefile("rb") as stream:
                cdp = _WebSocket(sock, stream, port, path)
                try:
                    tab = cdp.call("Target.createTarget", {"url": "about:blank"})
                    cdp.session = cdp.call("Target.attachToTarget", {**tab, "flatten": True})["sessionId"]
                    nav = cdp.call("Page.navigate", {"url": url})
                    if nav.get("errorText"):
                        raise OSError(nav["errorText"])
                    deadline = time.monotonic() + 20
                    while not evaluate(cdp, "location.href !== 'about:blank' && document.readyState === 'complete'"):
                        if time.monotonic() >= deadline:
                            raise TimeoutError("Preview page did not finish loading")
                        time.sleep(0.025)
                    yield cdp
                finally:
                    if process.poll() is None:
                        cdp.call("Browser.close")
        finally:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def _captures(cdp, pack, config, width, height, fps, start, count):
    cdp.call("Emulation.setDeviceMetricsOverride", {
        "width": width, "height": height, "deviceScaleFactor": 1, "mobile": False,
    })
    options = json.dumps(config, allow_nan=False)
    meta = evaluate(cdp, f"""(async () => {{
        window.__setRenderMode(true);
        window.__configure({options});
        await document.fonts.ready;
        return window.__getTimelineMeta();
    }})()""")
    if meta["packId"] != pack or meta["aspectRatio"] != config["aspectRatio"]:
        raise ValueError("Unexpected pack or aspect ratio")
    for frame in range(start, start + count):
        result = evaluate(cdp, f"window.__seekFrame({frame}, {fps})")
        if result["frame"] != frame or result["fps"] != fps:
            raise ValueError(f"Pack seek failed at frame {frame}")
        response = cdp.call("Page.captureScreenshot", {"format": "png", "fromSurface": True})
        png = base64.b64decode(response["data"], validate=True)
        if not png.startswith(b"\x89PNG\r\n\x1a\n") or png[16:24] != struct.pack("!II", width, height):
            raise ValueError(f"Invalid screenshot at frame {frame}")
        yield png


def _encode(images, dest, fps, width, height):
    ffmpeg = fast_assembler.resolve_tool("ffmpeg")
    probe = [ffmpeg, "-f", "lavfi", "-i", f"color=size={width}x{height}:rate={fps}"]
    codec = fast_assembler._encoder(probe, True, False)
    cmd = [ffmpeg, "-y", "-v", "error", "-f", "image2pipe", "-framerate", str(fps),
           "-c:v", "png", "-i", "pipe:0", "-c:v", codec, "-pix_fmt", "yuv420p", str(dest)]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE) as proc:
        with proc.stdin:
            for image in images:
                proc.stdin.write(image)
        if proc.wait():
            raise subprocess.CalledProcessError(proc.returncode, cmd)
    return codec


def render_pack(pack: str, out: Path, *, fps=None, aspect_ratio=None, width=None, height=None,
                start_frame=0, frames=None, config=None, transport: Transport | None = None):
    if pack not in PACK_IDS:
        raise ValueError(f"Unknown motion pack: {pack}")
    src = PACKS / pack
    meta = json.loads((src / "pack.json").read_text(encoding="utf-8"))
    if config is not None and not isinstance(config, dict):
        raise ValueError("Typography config must be an object")
    config = dict(config or {})
    ratio = aspect_ratio or config.get("aspectRatio", meta["default_aspect_ratio"])
    if ratio not in meta["supported_aspect_ratios"]:
        raise ValueError("Unsupported aspect ratio")
    config["aspectRatio"] = ratio
    if width is None and height is None:
        width, height = fast_assembler.RESOLUTION_TABLE["720p"][ratio]
    if not all(type(n) is int and 0 < n <= 8192 for n in (width, height)):
        raise ValueError("Supply both width and height in 1..8192")
    x, y = map(int, ratio.split(":"))
    if width * y != height * x:
        raise ValueError("Viewport dimensions do not match aspect ratio")
    fps = meta["default_fps"] if fps is None else fps
    if type(fps) is not int or fps not in (50, 60) or type(start_frame) is not int or start_frame < 0:
        raise ValueError("Expected 50/60 fps and a nonnegative start frame")
    total = round(meta["duration_sec"] * fps)
    count = total - start_frame if frames is None else frames
    if type(count) is not int or count <= 0 or start_frame + count > total:
        raise ValueError(f"Invalid frame interval for {total} frames")
    dest = output_path(out)
    movie = dest.suffix.lower() == ".mp4"
    if movie and (width % 2 or height % 2):
        raise ValueError("MP4 dimensions must be even")
    folder = dest.parent if movie else dest
    folder.mkdir(parents=True, exist_ok=True)
    url = (src / "index.html").as_uri() + f"?render=1&fps={fps}&frame={start_frame}"
    session = browser_transport(url) if transport is None else nullcontext(transport)
    codec = "png"
    with session as cdp, tempfile.TemporaryDirectory(dir=folder, prefix=".fvd_pack_") as stage:
        images = _captures(cdp, pack, config, width, height, fps, start_frame, count)
        if movie:
            pending = output_path(Path(stage) / "render.mp4")
            codec = _encode(images, pending, fps, width, height)
            os.replace(pending, output_path(dest))
        else:
            staged = []
            for index, data in enumerate(images, start_frame):
                path = output_path(Path(stage) / f"{index:05d}.png")
                path.write_bytes(data)
                final = output_path(dest / path.name)
                if final.parent != dest or final.is_dir():
                    raise ValueError("Invalid frame output path")
                staged.append((path, final))
            for path, final in staged:
                os.replace(path, output_path(final))
    return {"pack": pack, "output": str(dest), "fps": fps, "start_frame": start_frame,
            "frames": count, "width": width, "height": height, "codec": codec}
