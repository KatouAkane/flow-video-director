"""Local-only Studio. The browser selects actions and shot IDs, never filesystem paths."""
import json
import secrets
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import audio_sync, fast_assembler, frame_qa, quote_gate
from .director_board import board_page


def dump(path, value):
    return quote_gate.atomic_write_text(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


class Studio:
    def __init__(self, plan_path, project_dir):
        self.root = quote_gate.output_path(project_dir)
        self.source = self.path(Path(plan_path).absolute())
        if self.source.suffix.lower() != ".json":
            raise ValueError("Studio requires a project JSON file")
        self.token = secrets.token_urlsafe(32)
        self.lock = threading.Lock()
        self.plan = self.read_plan()

    def path(self, *parts):
        raw = self.root.joinpath(*parts)
        dest = quote_gate.output_path(raw)
        if not dest.is_relative_to(self.root) or dest != raw:
            raise ValueError("Studio path outside project or redirected by a link")
        return dest

    def read_plan(self):
        plan = load(self.path(self.source))
        errors = quote_gate.validate_project_plan(plan)
        if errors:
            raise ValueError("\n".join(errors))
        return plan

    def page(self):
        return board_page(self.plan, quote_gate.estimate_quote(self.plan), self.source, self.root, self.token)

    def shot(self, sid):
        for shot in self.plan["shots"]:
            if shot["shot_id"] == sid:
                return shot
        raise ValueError("Unknown shot_id")

    def media(self, sid):
        return self.path("inbox", self.shot(sid)["shot_id"] + ".mp4")

    def reports(self, sid):
        return (self.path("qa", sid + ".frames.json"), self.path("qa", sid + ".audio.json"),
                self.path("qa", sid + "_contact_sheet.jpg"))

    def state(self):
        shots = []
        for shot in self.plan["shots"]:
            sid = shot["shot_id"]
            media = self.media(sid)
            item = dict(shot_id=sid, inbox=media.is_file())
            if item["inbox"]:
                f, a, sheet = self.reports(sid)
                info = media.stat()
                at = info.st_mtime_ns
                item["media_key"] = f"{at}:{info.st_size}"
                if all(p.is_file() and p.stat().st_mtime_ns >= at for p in (f, a, sheet)):
                    item["qa"] = dict(frames=load(f), audio=load(a))
            shots.append(item)
        return dict(shots=shots, quote=quote_gate.estimate_quote(self.plan))

    def audit(self, sid):
        shot = self.shot(sid)
        media = self.media(sid)
        at = media.stat().st_mtime_ns
        f, a, sheet = self.reports(sid)
        fps = self.plan["fps"]
        images = frame_qa.extract_video_frames_ffmpeg(media, fps)
        frames = frame_qa.analyze_frame_sequence(images, fps, shot["duration_sec"], True)
        audio = audio_sync.audit_media_asmr_purity(media)
        if media.stat().st_mtime_ns != at:
            raise ValueError("质检期间素材已更换，请重新质检")
        frame_qa.build_contact_sheet_12(images, fps, sheet)
        dump(f, frames)
        dump(a, audio)
        return dict(frames=frames, audio=audio)

    def update(self, action, data):
        plan = self.read_plan()
        if plan != self.plan:
            raise ValueError("工程单已被外部修改，请重启 Studio 后确认新报价")
        sid = data.get("shot_id")
        if action == "qa":
            return self.audit(sid)
        if action in ("approve", "watermark"):
            if action == "approve":
                high = quote_gate.estimate_quote(plan)["requires_double_confirm"]
                if high and data.get("double_confirmed") is not True:
                    raise ValueError("高额报价需二次确认")
                plan.setdefault("quote_budget", {}).update(approved_by_user=True, double_confirmed=high)
            else:
                self.shot(sid)
                shot = next(s for s in plan["shots"] if s["shot_id"] == sid)
                shot["watermark_box_norm"] = data.get("watermark_box_norm")
            errors = quote_gate.validate_project_plan(plan)
            if errors:
                raise ValueError("\n".join(errors))
            dump(self.path(self.source), plan)
            self.plan = plan
            return dict(saved=True, quote=quote_gate.estimate_quote(plan))

        if action not in ("preview", "assemble", "export-draft"):
            raise ValueError("Unknown action")
        timeline = fast_assembler.compile_project_timeline(plan, self.root, sandbox=True)
        if action == "export-draft":
            path = fast_assembler.export_jianying_draft_minimal(
                plan, timeline["clips"], self.path("jianying_draft"), audio_path=timeline["audio_path"])
        else:
            preview = action == "preview"
            dest = self.path("output", "preview.mp4" if preview else f"master_{plan.get('target_resolution', '4k')}.mp4")
            path = fast_assembler.assemble_timeline(plan, timeline, dest, preview=preview)
        return dict(path=str(path))


class StudioHandler(BaseHTTPRequestHandler):
    def _drain_request_body(self, max_bytes=65536):
        if self._body_consumed or self.command != "POST":
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return
        if 0 < length <= max_bytes:
            self.rfile.read(length)
            self._body_consumed = True

    def headers_for(self, status, mime, length):
        self._drain_request_body()
        self.close_connection = True
        self.send_response(status)
        self.send_header("Connection", "close")
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                         "connect-src 'self'; img-src data: blob:; media-src blob:; frame-ancestors 'none'; "
                         "base-uri 'none'; form-action 'none'")
        self.end_headers()

    def send_json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.headers_for(status, "application/json; charset=utf-8", len(body))
        self.wfile.write(body)

    def handle_request(self):
        self._body_consumed = False
        studio = self.server.studio
        host = f"127.0.0.1:{self.server.server_port}"
        if self.headers.get("Host") != host or self.headers.get("Origin", "http://" + host) != "http://" + host:
            return self.send_json({"error": "Invalid Host or Origin"}, 403)
        url = urlsplit(self.path)
        if self.command == "GET" and url.path in ("/", "/director_board.html"):
            page = studio.page().encode()
            self.headers_for(200, "text/html; charset=utf-8", len(page))
            self.wfile.write(page)
            return
        if not secrets.compare_digest(self.headers.get("X-Flow-Token", "").encode(), studio.token.encode()):
            return self.send_json({"error": "Invalid X-Flow-Token"}, 403)
        if self.command == "GET":
            if url.path == "/api/state":
                return self.send_json(studio.state())
            if url.path in ("/api/media", "/api/sheet", "/api/preview"):
                if url.path == "/api/preview":
                    path = studio.path("output", "preview.mp4")
                else:
                    sid = parse_qs(url.query).get("shot_id", [""])[0]
                    studio.shot(sid)
                    path = studio.media(sid) if url.path == "/api/media" else studio.reports(sid)[2]
                with path.open("rb") as stream:
                    mime = "image/jpeg" if url.path == "/api/sheet" else "video/mp4"
                    self.headers_for(200, mime, path.stat().st_size)
                    shutil.copyfileobj(stream, self.wfile)
                return
        elif url.path in ("/api/qa", "/api/watermark", "/api/approve",
                           "/api/preview", "/api/assemble", "/api/export-draft"):
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 8192 or self.headers.get_content_type() != "application/json":
                return self.send_json({"error": "Expected a JSON object of 1–8192 bytes"}, 400)
            body = self.rfile.read(size)
            self._body_consumed = True
            data = json.loads(body)
            if not isinstance(data, dict):
                raise ValueError("Expected JSON object")
            if not studio.lock.acquire(blocking=False):
                return self.send_json({"error": "已有任务正在执行"}, 409)
            try:
                result = studio.update(url.path.split("/")[-1], data)
            finally:
                studio.lock.release()
            return self.send_json(result)
        self.send_json({"error": "Unknown endpoint"}, 404)

    def do_GET(self):
        try:
            self.handle_request()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
        except FileNotFoundError as exc:
            self.send_json({"error": str(exc)}, 404)
        except (ValueError, KeyError, RecursionError) as exc:
            self.send_json({"error": str(exc)}, 400)
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            self.send_json({"error": str(exc)}, 500)

    do_POST = do_GET


def create_server(plan_path, project_dir, port=8788):
    if not 0 <= port <= 65535:
        raise ValueError("Invalid port")
    studio = Studio(plan_path, project_dir)
    server = ThreadingHTTPServer(("127.0.0.1", port), StudioHandler)
    server.studio = studio
    return server


def serve(plan_path, project_dir, port=8788):
    with create_server(plan_path, project_dir, port) as server:
        print(f"Flow Studio · http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return
