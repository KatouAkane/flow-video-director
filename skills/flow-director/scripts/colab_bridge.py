"""Local ComfyUI bridge and the reciprocal, authenticated cloud gateway."""
import base64
import hashlib
import hmac
import http.client
import ipaddress
import json
import re
import socket
import ssl
import threading
import time
from contextlib import closing, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit


def _public(ip):
    address = ipaddress.ip_address(ip)
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return address.is_global and not (address.is_multicast or address.is_reserved or address.is_link_local)


def validate_remote_colab_url(url, allow_loopback_http=False):
    if not isinstance(url, str) or re.search(r"[^\x21-\x7e]|[@\\%?#]", url):
        raise ValueError("Invalid tunnel URL")
    u = urlsplit(url)
    host = u.hostname
    if not host or u.path not in ("", "/") or u.port == 0 or u.netloc.endswith(":"):
        raise ValueError("Expected a tunnel origin")
    if allow_loopback_http and u.scheme == "http" and host == "127.0.0.1" and u.port:
        return url.rstrip("/")
    if u.scheme != "https":
        raise ValueError("HTTPS tunnel required")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if (not re.fullmatch(r"(?=.{1,253}$)(?:[a-z0-9][a-z0-9-]{0,62}\.)+[a-z][a-z0-9-]*", host)
                or host.endswith((".localhost", ".local", ".internal")) or host.startswith("metadata.")):
            raise ValueError("Invalid public hostname")
    else:
        if not _public(address) or (address.version == 6 and u.netloc != (
                f"[{host}]" + (f":{u.port}" if u.port else ""))):
            raise ValueError("Non-public address")
    return url.rstrip("/")


def _connect(url, timeout=30):
    u = urlsplit(url)
    if u.scheme == "http":
        return socket.create_connection((u.hostname, u.port), timeout)
    # Resolve once, then connect to the checked numeric address, keeping SNI and verification.
    records = socket.getaddrinfo(u.hostname, u.port or 443, type=socket.SOCK_STREAM)
    if not records or not all(_public(addr[0]) for *_, addr in records):
        raise OSError("Blocked non-public tunnel endpoint")
    context = ssl.create_default_context()
    for family, kind, proto, _, addr in records:
        raw = socket.socket(family, kind, proto)
        try:
            raw.settimeout(timeout)
            raw.connect(addr)
            return context.wrap_socket(raw, server_hostname=u.hostname)
        except OSError as error:
            raw.close()
            last_error = error
    raise last_error


def _stop(sock):
    with suppress(OSError):
        sock.shutdown(socket.SHUT_RDWR)


def _relay(client, peer, downstream, upstream):
    client.settimeout(None)
    peer.settimeout(None)

    def pump(reader, source, writer):
        try:
            # The HTTP parser may have prefetched a complete first frame.
            # read1 drains that buffer without waiting for another socket read.
            first = reader.read1(65536)
            if not first:
                return
            writer.sendall(first)
            buf = memoryview(bytearray(65536))
            while n := source.recv_into(buf):
                writer.sendall(buf[:n])
        except OSError:
            pass  # Disconnect on either side wakes the other pump.
        finally:
            _stop(peer)
            _stop(client)

    worker = threading.Thread(target=pump, args=(downstream, client, peer), daemon=True)
    worker.start()
    pump(upstream, peer, client)
    worker.join()


def _redacted(reader, secret):
    # Keep enough bytes to detect even a credential split across HTTP chunks.
    pending = b""
    while chunk := reader.read1(65536):
        data = (pending+chunk).replace(secret, b"*"*len(secret))
        cut = max(0, len(data)-len(secret)+1)
        yield data[:cut]
        pending = data[cut:]
    yield pending


class ProxyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 30

    def log_message(self, *args):
        return

    def reply(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def handle_proxy(self):
        self.close_connection = True
        server = self.server
        if server.management:
            auth = self.headers.get_all("Authorization", [])
            if len(auth) != 1 or not hmac.compare_digest(auth[0].encode(), b"Bearer "+server.secret):
                return self.reply(401, {"error": "Unauthorized"})
            if self.path.startswith("/__flow__/"):
                code, result = server.management(self.command, self.path)
                try:
                    self.reply(code, result)
                finally:
                    if code == 200 and self.path == "/__flow__/teardown":
                        server.shutdown_event.set()
                return
        else:
            host = self.headers.get("Host", "")
            if (host not in (f"127.0.0.1:{server.server_port}", f"localhost:{server.server_port}")
                    or self.headers.get("Origin", "http://"+host) != "http://"+host):
                return self.reply(403, {"error": "Local clients only"})
        lengths = self.headers.get_all("Content-Length", ["0"])
        if ("Transfer-Encoding" in self.headers or len(lengths) != 1 or not re.fullmatch(r"\d{1,18}", lengths[0])
                or not self.path.startswith("/") or re.search(r"[\x00-\x20\x7f]", self.path)):
            return self.reply(400, {"error": "Invalid request framing"})
        upgrade = self.headers.get("Upgrade", "").lower() == "websocket"
        if upgrade and (self.path.split("?")[0] != "/ws" or self.command != "GET"):
            return self.reply(400, {"error": "Expected /ws"})
        try:
            with closing(_connect(server.upstream)) as peer:
                server.track(peer, True)
                try:
                    self.forward(peer, int(lengths[0]), upgrade)
                finally:
                    server.track(peer, False)
        except (OSError, ValueError, http.client.HTTPException):
            if not getattr(self, "_responding", False):
                self.reply(502, {"error": "Upstream unavailable"})

    def forward(self, peer, length, upgrade):
        server = self.server
        lines = [f"{self.command} {self.path} HTTP/1.1", "Host: "+urlsplit(server.upstream).netloc,
                 "Connection: "+("Upgrade" if upgrade else "close"), f"Content-Length: {length}"]
        if not server.management:
            lines.append("Authorization: Bearer "+server.secret.decode())
        if upgrade:
            lines.append("Upgrade: websocket")
        for k, v in self.headers.items():
            if (k.lower() in ("content-type", "accept", "range", "if-none-match", "if-modified-since",
                              "content-disposition", "user-agent", "comfy-user")
                    or (upgrade and k.lower().startswith("sec-websocket-"))):
                if "\r" in v or "\n" in v:
                    raise ValueError("Invalid header")
                lines.append(f"{k}: {v}")
        peer.sendall(("\r\n".join(lines)+"\r\n\r\n").encode("latin1"))
        while length:
            chunk = self.rfile.read(min(65536, length))
            if not chunk:
                raise OSError("Short upload")
            peer.sendall(chunk)
            length -= len(chunk)
        with http.client.HTTPResponse(peer) as response:
            response.begin()
            switched = response.status == 101
            if switched:
                key = self.headers.get("Sec-WebSocket-Key", "")+"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
                accept = base64.b64encode(hashlib.sha1(key.encode()).digest()).decode()
                if (not upgrade or response.getheader("Upgrade", "").lower() != "websocket"
                        or response.getheader("Sec-WebSocket-Accept") != accept):
                    raise OSError("Invalid WebSocket upgrade")
            self._responding = True
            self.send_response(response.status)
            self.send_header("Connection", "Upgrade" if switched else "close")
            allowed = {"content-type", "content-disposition", "content-range", "accept-ranges", "etag"}
            if switched:
                allowed.update(("upgrade", "sec-websocket-accept", "sec-websocket-protocol", "sec-websocket-extensions"))
            elif response.length is not None:
                self.send_header("Content-Length", str(response.length))
            for k, v in response.getheaders():
                if k.lower() in allowed and server.secret not in v.encode("latin1") and not re.search(r"[\r\n]", v):
                    self.send_header(k, v)
            self.end_headers()
            if switched:
                _relay(self.connection, peer, self.rfile, response.fp)
            else:
                for chunk in _redacted(response, server.secret):
                    self.wfile.write(chunk)

    do_GET = do_POST = do_PUT = do_DELETE = handle_proxy


class ProxyServer(ThreadingHTTPServer):
    allow_reuse_address = False

    def __init__(self, port, upstream, token, management=None):
        self.upstream, self.secret, self.management = upstream, token.encode(), management
        self.shutdown_event = threading.Event()
        self.guard, self.connections = threading.Lock(), set()
        super().__init__(("127.0.0.1", port), ProxyHandler)

    def track(self, sock, add):
        with self.guard:
            if add:
                if self.shutdown_event.is_set():
                    _stop(sock)
                self.connections.add(sock)
            else:
                self.connections.discard(sock)

    def process_request_thread(self, request, address):
        self.track(request, True)
        try:
            super().process_request_thread(request, address)
        finally:
            self.track(request, False)

    def server_close(self):
        self.shutdown_event.set()
        with self.guard:
            for sock in self.connections:
                _stop(sock)
        super().server_close()


class ColabLoopbackBridge:
    def __init__(self, remote_url, token, port=8188, *, allow_loopback_http=False):
        self.remote_url = validate_remote_colab_url(remote_url, allow_loopback_http)
        if not isinstance(token, str) or not re.fullmatch(r"[\x21-\x7e]{1,1024}", token):
            raise ValueError("Invalid Bearer credential")
        if type(port) is not int or (port != 0 and not 1024 <= port <= 65535):
            raise ValueError("Invalid bridge port")
        self._token, self.port, self.server = token, port, None

    @property
    def listen_url(self):
        return f"http://127.0.0.1:{self.port}"

    def start(self):
        if self.server is None:
            self.server = ProxyServer(self.port, self.remote_url, self._token)
            self.port = self.server.server_port
            self.thread = threading.Thread(target=self.server.serve_forever, args=(.05,), daemon=True)
            self.thread.start()
        return self

    def close(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join()
            self.server = None

    def _request(self, method, route):
        try:
            with closing(_connect(self.remote_url, 180 if method == "POST" else 10)) as sock:
                sock.sendall((f"{method} /__flow__/{route} HTTP/1.1\r\nHost: {urlsplit(self.remote_url).netloc}\r\n"
                              f"Authorization: Bearer {self._token}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n").encode())
                with http.client.HTTPResponse(sock) as response:
                    response.begin()
                    if response.status != 200:
                        raise RuntimeError(f"Colab HTTP {response.status}")
                    raw = response.read(65537)
                    if len(raw) > 65536 or self._token.encode() in raw:
                        raise RuntimeError("Unsafe server response")
                    data = json.loads(raw)
                    if isinstance(data, dict):
                        return data
        except (ValueError, OSError, http.client.HTTPException) as exc:
            raise RuntimeError("Cannot reach Colab gateway") from exc
        raise RuntimeError("Invalid server response")

    def health(self):
        start = time.monotonic()
        return dict(self._request("GET", "health"), latency_ms=round((time.monotonic()-start)*1000, 2))

    def teardown(self):
        try:
            return self._request("POST", "teardown")
        finally:
            self.close()
