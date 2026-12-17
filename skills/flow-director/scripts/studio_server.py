"""Local-only Studio. The browser selects actions and shot IDs, never filesystem paths."""
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import numpy as np
from PIL import Image

from . import audio_sync, clean_patch, fast_assembler, frame_qa, narrative_lock, pack_renderer, quote_gate
from .director_board import board_page
from .scene_motion import handle_motion
from .colab_bridge import ColabLoopbackBridge
from . import camera_rig_3d, colab_burst, stage1
from .f1_flow_ingredients_pack import ManualIngredientsPack
from .f1_studio_manual import F1RequestError, ManualRuntime, parse_f1_body
from .pv_project_assets import PvInputError, valid_asset_id
from .pv_studio import BODY_LIMIT as PV_BODY_LIMIT, PvStudioError, StudioPv, parse_request as parse_pv_request

POST_ACTIONS = ("rig-preview", "clean-patch", "close-loop", "extract-tail", "arc-lock", "render-pack", "making-of")
JOBS = POST_ACTIONS + ("qa", "preview", "assemble", "export-draft")


def dump(path, value):
    return quote_gate.atomic_write_text(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


class Studio:
    def __init__(self, plan_path, project_dir, *, f1_source=None, pv_board_plan_id=None, universe=None):
        self.root = quote_gate.output_path(project_dir)
        self.source = self.path(Path(plan_path).absolute())
        if self.source.suffix.lower() != ".json":
            raise ValueError("Studio requires a project JSON file")
        self.token = secrets.token_urlsafe(32)
        self.lock = threading.Lock()
        self.job_guard = threading.Lock()
        self.jobs = {}
        self.plan = self.read_plan()
        self.universe = universe
        self.bridge = None
        self.cloud_lock = threading.Lock()
        self.closed = False
        self.f1_manual = None if f1_source is None else ManualRuntime(self.root, self.source, f1_source)
        self.pv_studio = StudioPv.prepared(self.root, self.source, self.plan)
        self.pv_board_plan_id = (pv_board_plan_id
                                 if self.pv_studio is not None and valid_asset_id(pv_board_plan_id) else None)

    def disconnect(self):
        if self.bridge:
            self.bridge.close()
            self.bridge = None

    def colab(self, data=None):
        workspace = self.plan.get("colab_workspace", {})
        with self.cloud_lock:
            if self.closed:
                raise RuntimeError("Studio closed")
            action = data.get("action") if data is not None else "status"
            info = {}
            if action == "export-bundle":
                return colab_burst.compile_colab_comfy_bundle(self.plan, self.path("work", "colab"))
            if action == "connect":
                if self.bridge:
                    raise ValueError("请先断开已有连接")
                url = data.get("remote_url")
                if not isinstance(url, str):
                    raise ValueError("Missing tunnel host")
                bridge = ColabLoopbackBridge(url if "://" in url else "https://"+url, data.get("token"),
                                             workspace.get("local_bridge_port", 8188))
                info = bridge.health()
                bridge.start()
                self.bridge = bridge
            elif action == "disconnect":
                self.disconnect()
            elif action == "teardown":
                if not self.bridge:
                    raise ValueError("请先连接云端")
                try:
                    info = self.bridge.teardown()
                finally:
                    self.disconnect()
            elif action == "status":
                if self.bridge:
                    info = self.bridge.health()
            else:
                raise ValueError("Invalid cloud action")
            return dict(connected=bool(self.bridge), listen_url=self.bridge.listen_url if self.bridge else None,
                        remote_host=urlsplit(self.bridge.remote_url).hostname if self.bridge else None,
                        gpu_tier=workspace.get("gpu_tier", "colab_l4"),
                        drive_synced=info.get("drive_synced") is True)

    def wireframe(self, sid):
        return self.path("work", "wireframe_preview", sid+".mp4")

    def job(self, job_id=None):
        with self.job_guard:
            if job_id is not None and job_id not in self.jobs:
                raise FileNotFoundError("Unknown job_id")
            if not self.jobs:
                return dict(job_id=None, action=None, status="idle", stage="idle",
                            progress_pct=0, result=None, error=None)
            return self.jobs[job_id or next(reversed(self.jobs))].copy()

    def progress(self, stage, pct):
        with self.job_guard:
            if self.jobs:
                job = self.jobs[next(reversed(self.jobs))]
                if job["status"] == "running":
                    job.update(stage=stage, progress_pct=pct)

    def submit(self, data):
        action = data.get("action")
        if action not in JOBS:
            raise ValueError("Unknown job action")
        return self._queue(action, data)

    def submit_pv(self, request):
        if self.pv_studio is None:
            raise PvStudioError("pv_studio_unavailable", 503)
        return self._queue("pack04", request)

    def _queue(self, action, data):
        job_id = secrets.token_hex(12)
        receipt = dict(job_id=job_id, status="running", action=action)
        with self.job_guard:
            if not self.lock.acquire(blocking=False):
                return None
            try:
                if action == "pack04":
                    data = self.pv_studio.consume(data)
                self.jobs[job_id] = dict(receipt, stage="queued", progress_pct=0, result=None, error=None)
                threading.Thread(target=self._worker, args=(job_id, action, data), daemon=True).start()
            except BaseException:
                self.jobs.pop(job_id, None)
                self.lock.release()
                raise
            if len(self.jobs) > 32:
                self.jobs.pop(next(iter(self.jobs)))
        return receipt

    def _worker(self, job_id, action, data):
        outcome = dict(status="failed", stage="failed", error="Worker interrupted")
        try:
            self.progress(action, 10)
            if action == "pack04":
                result = self.pv_studio.materialize(self.plan, data)
            else:
                result = self.update(action, data)
        except Exception as exc:
            if action == "pack04":
                code = str(exc) if isinstance(exc, PvInputError) else ""
                outcome["error"] = (code if re.fullmatch(r"(?:pv_|invalid_pv_)[a-z0-9_]{1,64}", code, re.ASCII)
                                    else "pv_local_preview_failed")
            else:
                outcome["error"] = str(exc) or type(exc).__name__
        else:
            outcome = dict(status="succeeded", stage="done", progress_pct=100, result=result, error=None)
        finally:
            with self.job_guard:
                self.jobs[job_id].update(outcome)
                self.lock.release()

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
        for shot in self.plan["shots"]:
            if ref := shot.get("clean_base_image") or shot.get("start_ref_image"):
                fast_assembler.readonly_input(self.root, ref, [ref], require_external=False)
        return board_page(self.plan, quote_gate.estimate_quote(self.plan), self.source, self.root, self.token,
                          f1_ui=self.f1_manual is not None, pv_board_plan_id=self.pv_board_plan_id,
                          universe=self.universe)

    def shot(self, sid):
        for shot in self.plan["shots"]:
            if shot["shot_id"] == sid:
                return shot
        raise ValueError("Unknown shot_id")

    def media(self, sid):
        return self.path("inbox", self.shot(sid)["shot_id"] + ".mp4")

    def fresh_processed(self, sid, raw):
        path = self.path("work", "processed", sid + ".mp4")
        if raw.is_file() and path.is_file() and path.stat().st_mtime_ns >= raw.stat().st_mtime_ns:
            return path
        return None

    def preview_media(self, sid, variant):
        raw = self.media(sid)
        if variant == "wireframe":
            if self.shot(sid)["kind"] != "colab_3d_v2v_shot":
                raise ValueError("Expected a 3D shot")
            return self.wireframe(sid)
        if variant == "raw":
            return raw
        if variant not in ("auto", "processed"):
            raise ValueError("Unknown media variant")
        processed = self.fresh_processed(sid, raw)
        if variant == "processed" and not processed:
            raise FileNotFoundError("Processed video missing or stale")
        return processed or raw

    def character(self, shot):
        links = self.plan.get("ecosystem_links", {})
        character = shot.get("character_id") or links.get("bunko_character_id")
        dna = links.get("bunko_visual_dna_json")
        if not dna or not character:
            return character, {}
        try:
            path = fast_assembler.readonly_input(self.root, dna, [dna])
            # Only read the declared DNA file. No need to resolve its image path.
            info = quote_gate.resolve_bunko_visual_dna(path, character, reference_resolver=lambda _, ref: ref)
        except (OSError, ValueError, RecursionError):
            return character, {}
        palette = info["palette_hex"]
        if not isinstance(palette, dict):
            return character, {}
        return character, {k: v for k, v in palette.items()
                           if isinstance(v, str) and re.fullmatch(r"#[a-fA-F0-9]{6}", v)}

    def reports(self, sid):
        return (self.path("qa", sid + ".frames.json"), self.path("qa", sid + ".audio.json"),
                self.path("qa", sid + "_contact_sheet.jpg"))

    def state(self):
        shots = []
        for shot in self.plan["shots"]:
            sid = shot["shot_id"]
            media = self.media(sid)
            processed = self.fresh_processed(sid, media)
            tail = self.path("work", "relays", sid + "_tail.png")
            character, palette = self.character(shot)
            item = dict(shot_id=sid, inbox=media.is_file(), processed=bool(processed),
                        character_id=character, palette_hex=palette,
                        can_patch=bool(shot.get("clean_base_image") and shot.get("watermark_box_norm")),
                        relay_tail=tail.is_file(), arc_anchor_norm=shot.get("arc_anchor_norm"))
            if shot["kind"] == "colab_3d_v2v_shot":
                item["wireframe"] = self.wireframe(sid).is_file()
            if item["inbox"]:
                f, a, sheet = self.reports(sid)
                info = media.stat()
                at = info.st_mtime_ns
                item["media_key"] = f"{at}:{info.st_size}"
                if processed:
                    item["media_key"] += f":{processed.stat().st_mtime_ns}"
                if all(p.is_file() and p.stat().st_mtime_ns >= at for p in (f, a, sheet)):
                    item["qa"] = dict(frames=load(f), audio=load(a))
            shots.append(item)
        return dict(shots=shots, quote=quote_gate.estimate_quote(self.plan), active_job=self.job())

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

    def save_plan(self, plan):
        errors = quote_gate.validate_project_plan(plan)
        if errors:
            raise ValueError("\n".join(errors))
        if self.read_plan() != self.plan:
            raise ValueError("工程单已被外部修改，请重启 Studio 后确认新报价")
        dump(self.path(self.source), plan)
        self.plan = plan

    def reference(self, shot, key):
        value = shot.get(key)
        if not value:
            raise ValueError(f"Missing {key}")
        return fast_assembler.readonly_input(self.root, value, [value])

    def process_video(self, action, shot):
        sid = shot["shot_id"]
        raw = self.media(sid)
        stamp = raw.stat().st_mtime_ns
        dest = self.path("work", "processed", sid + ".mp4")
        fps = self.plan["fps"]
        source = raw
        if action == "close-loop" and dest.is_file() and dest.stat().st_mtime_ns >= stamp:
            source = dest
        self.progress("decode", 20)
        frames = frame_qa.extract_video_frames_ffmpeg(source, fps)
        if not frames:
            raise ValueError("No video frames")
        self.progress(action, 45)
        audio_start = 0.
        if action == "clean-patch":
            with Image.open(self.reference(shot, "clean_base_image")) as image:
                base = np.array(image.convert("RGB"))
            box = shot["watermark_box_norm"]
            for i, frame in enumerate(frames):
                frames[i] = clean_patch.apply_clean_base_patch(frame, base, box)
        else:
            clip, _ = fast_assembler._resolve_clip(self.root, shot)
            first = round(clip["source_start_sec"]*fps)
            stop = first + round(clip["duration_sec"]*fps)
            frames = frames[first:stop]
            frames, report = frame_qa.make_seamless_loop_frames(
                frames, fps, min_loop_sec=min(1.5, (len(frames)-.5)/fps))
            audio_start = (first + report["start_frame"])/fps
        self.progress("encode", 75)
        h, w = frames[0].shape[:2]
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path(dest.parent, ".fvd_" + secrets.token_hex(12) + ".mp4")
        cmd = [fast_assembler.resolve_tool("ffmpeg"), "-v", "error", "-nostdin", "-y",
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-video_size", f"{w}x{h}", "-framerate", str(fps),
               "-i", "pipe:0", "-protocol_whitelist", "file", "-f", "mov", "-ss", str(audio_start),
               "-i", str(source), "-map", "0:v:0", "-map", "1:a?", "-t", str(len(frames)/fps),
               "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(tmp)]
        try:
            with subprocess.Popen(cmd, stdin=subprocess.PIPE) as proc:
                with proc.stdin:
                    for frame in frames:
                        proc.stdin.write(frame.tobytes())
                if proc.wait():
                    raise subprocess.CalledProcessError(proc.returncode, cmd)
            if raw.stat().st_mtime_ns != stamp:
                raise ValueError("Inbox media changed while processing")
            if action == "close-loop":
                dump(self.path(dest.with_suffix(".timing.json")), dict(
                    mtime_ns=tmp.stat().st_mtime_ns, trim_start_sec=0., trim_end_sec=len(frames)/fps))
            os.replace(tmp, self.path(dest))
        finally:
            tmp.unlink(missing_ok=True)
        return dict(path=str(dest), frames=len(frames))

    def making_of(self, data):
        sid = data.get("reference_shot_id") or data.get("shot_id") or self.plan["shots"][0]["shot_id"]
        shot = self.shot(sid)
        before = self.reports(sid)[2]
        if shot.get("clean_base_image") and data.get("reference") != "sheet":
            before = self.reference(shot, "clean_base_image")
        elif not before.is_file():
            before = self.media(sid)
        final = self.path("output", f"master_{self.plan.get('target_resolution', '4k')}.mp4")
        if not final.is_file():
            final = fast_assembler.select_media(self.root, shot)[1]
        dest = self.path("output", "making_of.mp4")
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path(dest.parent, ".fvd_" + secrets.token_hex(12) + ".mp4")
        cmd = fast_assembler.build_making_of_command(before, final, tmp, self.plan["aspect_ratio"])
        try:
            subprocess.run([cmd[0], "-nostdin", "-v", "error", *cmd[1:]], check=True)
            os.replace(tmp, self.path(dest))
        finally:
            tmp.unlink(missing_ok=True)
        return dict(path=str(dest))

    def postprocess(self, action, plan, data):
        if action == "making-of":
            return self.making_of(data)
        sid = data.get("shot_id")
        index = self.plan["shots"].index(self.shot(sid))
        shot = plan["shots"][index]
        fps = plan["fps"]
        if action == "rig-preview":
            if shot["kind"] != "colab_3d_v2v_shot":
                raise ValueError("Expected a 3D shot")
            self.progress("wireframe", 30)
            return camera_rig_3d.render_local_wireframe_preview(
                shot, self.wireframe(sid), project_dir=self.root, fps=fps, aspect_ratio=plan["aspect_ratio"],
                keyframe_dir=self.path("work", "wireframe_preview", sid+"_frames"))
        if action in ("clean-patch", "close-loop"):
            return self.process_video(action, shot)
        if action == "render-pack":
            pack = shot.get("motion_pack") or plan.get("motion_pack")
            if pack not in pack_renderer.PACK_IDS or shot["kind"] != "code_motion_card":
                raise ValueError("Expected a code_motion_card with a supported motion pack")
            rate = fps if fps in (50, 60) else 50
            character, palette = self.character(shot)
            config = pack_renderer.shot_config(dict(shot, character_id=character, palette_hex=palette))
            result = pack_renderer.render_pack(pack, self.media(sid), fps=rate, aspect_ratio=plan["aspect_ratio"],
                                               frames=round(rate*shot["duration_sec"]), config=config)
            return dict(result, path=result["output"])
        if action == "arc-lock":
            size = quote_gate.NATIVE_720P_SIZES[plan["aspect_ratio"]]
            config = plan.get("narrative_arc_lock", {})
            if "arc_anchor_norm" in data:
                anchor = data["arc_anchor_norm"]
            else:
                clip, _ = fast_assembler._resolve_clip(self.root, shot)
                anchor = fast_assembler.detect_media_anchor(clip["path"], fps, size, clip["source_start_sec"],
                                                           clip["duration_sec"])
            shot["arc_anchor_norm"] = anchor
            self.save_plan(plan)
            transform = narrative_lock.compute_arc_lock_transform(
                anchor, config.get("target_anchor_norm", narrative_lock.TARGET), config.get("max_zoom", 1.14), *size)
            return dict(arc_anchor_norm=anchor, arc_transform=transform)

        bind = data.get("bind_next_shot", False)
        if not isinstance(bind, bool):
            raise ValueError("Expected boolean bind_next_shot")
        clip, limit = fast_assembler._resolve_clip(self.root, shot)
        start = clip["source_start_sec"]
        qa = dict(trim_start_sec=start, trim_end_sec=start+limit) if limit != float("inf") else None
        box = shot.get("watermark_box_norm")
        base = self.reference(shot, "clean_base_image") if box and shot.get("clean_base_image") else None
        dest = self.path("work", "relays", sid + "_tail.png")
        narrative_lock.extract_clean_relay_tail(clip["path"], dest, fps=fps, qa_frames_report=qa,
                                                clean_base_image=base, watermark_box_norm=box)
        if bind and index+1 < len(plan["shots"]):
            plan["shots"][index+1]["start_ref_image"] = dest.relative_to(self.root).as_posix()
            self.save_plan(plan)
        return dict(path=str(dest))

    def update(self, action, data):
        plan = self.read_plan()
        if plan != self.plan:
            raise ValueError("工程单已被外部修改，请重启 Studio 后确认新报价")
        if action == "import-storyboard":
            # Accept data, not paths. A fresh destination never replaces the active plan.
            if set(data) - {"storyboard", "project_id", "shots", "timeline", "title", "fps", "aspect_ratio"}:
                raise ValueError("Unexpected import option")
            draft = stage1.storyboard_plan(data.get("storyboard", data), project_id=data.get("project_id"))
            folder = self.path("work", "imports", secrets.token_hex(12))
            path = stage1.write_import(draft, folder)
            return dict(video_project=path.relative_to(self.root).as_posix(),
                        quote=quote_gate.estimate_quote(draft))
        sid = data.get("shot_id")
        if action in POST_ACTIONS:
            return self.postprocess(action, plan, data)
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
            self.save_plan(plan)
            return dict(saved=True, quote=quote_gate.estimate_quote(plan))

        if action not in ("preview", "assemble", "export-draft"):
            raise ValueError("Unknown action")
        timeline = fast_assembler.compile_project_timeline(plan, self.root, sandbox=True)
        if action == "export-draft":
            path = fast_assembler.export_jianying_draft_minimal(
                plan, timeline["clips"], self.path("jianying_draft"), audio_path=timeline["audio_path"],
                beat_grid=timeline.get("beat_grid"))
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

    def headers_for(self, status, mime, length, *, f1_zip=False):
        self._drain_request_body()
        self.close_connection = True
        self.send_response(status)
        self.send_header("Connection", "close")
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(length))
        if f1_zip:
            self.send_header("Content-Disposition", 'attachment; filename="flow_ingredients.zip"')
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

    def log_request(self, code="-", size="-"):
        # Never echo PV query content, cookies, review IDs, or payloads into the access log.
        route = getattr(self, "path", "").partition("?")[0]
        if route in ("/api/pv", "/api/scene-motion"):
            self.log_message('"local %s" %s %s', route, str(code), str(size))
        else:
            super().log_request(code, size)

    def handle_pv(self, studio, host, url):
        if (self.headers.get_all("Origin") != ["http://" + host]
                or self.headers.get_all("Host") != [host]
                or len(self.headers.get_all("X-Flow-Token", [])) != 1):
            return self.send_json({"error": "pv_local_origin_required"}, 403)
        lengths = self.headers.get_all("Content-Length", [])
        if (url.query or self.headers.get_all("Transfer-Encoding") or len(lengths) != 1
                or not re.fullmatch(r"[0-9]{1,4}", lengths[0]) or not 0 < int(lengths[0]) <= PV_BODY_LIMIT
                or self.headers.get_content_type() != "application/json"
                or len(self.headers.get_all("Content-Type", [])) != 1):
            return self.send_json({"error": "pv_bad_request"}, 400)
        if studio.pv_studio is None:
            return self.send_json({"error": "pv_studio_unavailable"}, 503)
        try:
            self.connection.settimeout(5)
            size = int(lengths[0])
            raw = self.rfile.read(size)
            if len(raw) != size:
                raise PvStudioError("pv_bad_request", 400)
            request = parse_pv_request(raw)
            if request.op == "materialize":
                job = studio.submit_pv(request)
                if job is None:
                    return self.send_json({"error": "pv_studio_busy"}, 409)
                return self.send_json(job, 202)
            if not studio.lock.acquire(blocking=False):
                return self.send_json({"error": "pv_studio_busy"}, 409)
            try:
                view = studio.pv_studio.review(studio.plan, request)
            finally:
                studio.lock.release()
        except TimeoutError:
            return self.send_json({"error": "pv_bad_request"}, 400)
        except PvStudioError as exc:
            return self.send_json({"error": exc.code}, exc.status)
        return self.send_json(view)

    def handle_f1_manual(self, studio, host, url):
        if self.headers.get("Origin") != "http://" + host:
            return self.send_json({"error": "Invalid Host or Origin"}, 403)
        if url.query:
            return self.send_json({"error": "f1_bad_request"}, 400)
        if studio.f1_manual is None:
            return self.send_json({"error": "f1_source_unconfigured"}, 503)
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            size = 0
        if not 0 < size <= 8192 or self.headers.get_content_type() != "application/json":
            return self.send_json({"error": "f1_bad_request"}, 400)
        body = self.rfile.read(size)
        self._body_consumed = True
        try:
            if len(body) != size:
                raise F1RequestError("f1_bad_request")
            data = parse_f1_body(body)
            if not studio.lock.acquire(blocking=False):
                return self.send_json({"error": "f1_busy"}, 409)
            try:
                result = studio.f1_manual.handle(studio.plan, data)
            finally:
                studio.lock.release()
        except F1RequestError as exc:
            return self.send_json({"error": exc.code}, exc.status)
        if isinstance(result, ManualIngredientsPack):
            self.headers_for(200, "application/zip", len(result.contents), f1_zip=True)
            self.wfile.write(result.contents)
            return
        return self.send_json(result)

    def handle_request(self):
        # A refused PV request closes without draining an unverified body.
        self._body_consumed = self.path.partition("?")[0] in ("/api/pv", "/api/scene-motion")
        studio = self.server.studio
        host = f"127.0.0.1:{self.server.server_port}"
        if self.headers.get("Host") != host or self.headers.get("Origin", "http://" + host) != "http://" + host:
            return self.send_json({"error": "Invalid Host or Origin"}, 403)
        url = urlsplit(self.path)
        if self.command == "GET" and url.path == "/api/health":
            # Host/Origin checked above. Never expose project, token or local state.
            return self.send_json(dict(ok=True, status="ok", service="flow-video-director",
                                       version="0.3.0", protocols=[stage1.GRID]))
        if self.command == "GET" and url.path in ("/", "/director_board.html"):
            page = studio.page().encode()
            self.headers_for(200, "text/html; charset=utf-8", len(page))
            self.wfile.write(page)
            return
        if not secrets.compare_digest(self.headers.get("X-Flow-Token", "").encode(), studio.token.encode()):
            return self.send_json({"error": "Invalid X-Flow-Token"}, 403)
        if self.command == "PATCH" or (self.command == "POST" and url.path == "/api/scene-motion"):
            return handle_motion(self, studio, host)
        if self.command == "POST" and url.path == "/api/f1/manual":
            return self.handle_f1_manual(studio, host, url)
        if self.command == "POST" and url.path == "/api/pv":
            return self.handle_pv(studio, host, url)
        if self.command == "GET":
            if url.path == "/api/colab":
                return self.send_json(studio.colab())
            if url.path == "/api/job":
                return self.send_json(studio.job(parse_qs(url.query).get("job_id", [None])[0]))
            if url.path == "/api/state":
                return self.send_json(studio.state())
            if url.path in ("/api/media", "/api/sheet", "/api/relay", "/api/preview", "/api/making-of"):
                mime = "video/mp4"
                if url.path in ("/api/preview", "/api/making-of"):
                    path = studio.path("output", "preview.mp4" if url.path == "/api/preview" else "making_of.mp4")
                else:
                    query = parse_qs(url.query, keep_blank_values=True)
                    sid = query.get("shot_id", [""])[0]
                    studio.shot(sid)
                    if url.path == "/api/relay":
                        path, mime = studio.path("work", "relays", sid + "_tail.png"), "image/png"
                    elif url.path == "/api/sheet":
                        path, mime = studio.reports(sid)[2], "image/jpeg"
                    else:
                        path = studio.preview_media(sid, query.get("variant", ["auto"])[0])
                with path.open("rb") as stream:
                    self.headers_for(200, mime, os.fstat(stream.fileno()).st_size)
                    shutil.copyfileobj(stream, self.wfile)
                return
        elif url.path in ("/api/colab", "/api/job", "/api/qa", "/api/watermark", "/api/approve",
                           "/api/preview", "/api/assemble", "/api/export-draft", "/api/import-storyboard"):
            size = int(self.headers.get("Content-Length", "0"))
            limit = 1024 * 1024 if url.path == "/api/import-storyboard" else 8192
            if not 0 < size <= limit or self.headers.get_content_type() != "application/json":
                return self.send_json({"error": f"Expected a JSON object of 1–{limit} bytes"}, 400)
            body = self.rfile.read(size)
            self._body_consumed = True
            data = json.loads(body)
            if url.path == "/api/import-storyboard" and isinstance(data, list):
                data = {"storyboard": data}
            if not isinstance(data, dict):
                raise ValueError("Expected JSON object")
            if url.path == "/api/colab":
                return self.send_json(studio.colab(data))
            if url.path == "/api/job":
                receipt = studio.submit(data)
                if receipt is None:
                    return self.send_json({"error": "已有任务正在执行"}, 409)
                return self.send_json(receipt, 202)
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
    do_PATCH = do_GET


class StudioServer(ThreadingHTTPServer):
    def server_close(self):
        super().server_close()
        if hasattr(self, "studio"):
            with self.studio.cloud_lock:
                self.studio.closed = True
                self.studio.disconnect()


def create_server(plan_path, project_dir, port=8788, *, f1_source=None, pv_board_plan_id=None, universe=None):
    if not 0 <= port <= 65535:
        raise ValueError("Invalid port")
    studio = (Studio(plan_path, project_dir)
              if f1_source is None and pv_board_plan_id is None and universe is None else
              Studio(plan_path, project_dir, f1_source=f1_source, pv_board_plan_id=pv_board_plan_id, universe=universe))
    server = StudioServer(("127.0.0.1", port), StudioHandler)
    server.studio = studio
    return server


def serve(plan_path, project_dir, port=8788, *, universe=None):
    with create_server(plan_path, project_dir, port, universe=universe) as server:
        print(f"Flow Studio · http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return
