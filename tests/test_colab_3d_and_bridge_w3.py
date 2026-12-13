import ast
import base64
import hashlib
import http.client
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

from support import example
from scripts import camera_rig_3d as rig, colab_bridge as bridge, colab_burst as burst
from scripts import quote_gate, studio_server


def request(port, method, path, body=None, headers=None):
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
    try:
        client.request(method, path, body, headers or {})
        response = client.getresponse()
        return response.status, response.read()
    finally:
        client.close()


class Workspace(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.plan = example("colab_3d_v2v")
        self.shot = self.plan["shots"][1]

    def serve(self, server):
        self.enterContext(server)
        thread = threading.Thread(target=server.serve_forever, args=(.03,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        return server.server_port


class Camera(Workspace):
    def test_five_real_videos(self):
        self.assertFalse(quote_gate.validate_project_plan(self.plan))
        self.assertGreater(quote_gate.estimate_quote(self.plan)["estimated_colab_cu"], 0)
        for i, preset in enumerate(("orbit", "dolly_in", "crane_arc", "turntable_macro", "fpv_track")):
            with self.subTest(preset=preset):
                shot = dict(self.shot, duration_sec=.25, camera_rig_3d=dict(
                    preset=preset, scene_source="procedural_blockout"))
                aspect = ("16:9", "9:16", "1:1")[i % 3]
                result = rig.render_local_wireframe_preview(shot, self.root/preset/"demo.mp4", aspect_ratio=aspect)
                self.assertEqual(result["frames"], 6)
                w, h = rig.NATIVE_720P_SIZES[aspect]
                raw = subprocess.check_output([rig.resolve_tool("ffmpeg"), "-v", "error", "-i", result["path"],
                                               "-f", "rawvideo", "-pix_fmt", "gray", "-"])
                self.assertEqual(len(raw), 6*w*h)
                for k, n in (("start", 0), ("mid", 3), ("end", 5)):
                    with Image.open(result["keyframes"][k]) as image:
                        self.assertEqual(image.size, (w, h))
                        frame = np.frombuffer(raw[n*w*h:(n+1)*w*h], np.uint8).reshape(h, w)
                        self.assertLess(np.abs(frame.astype(float)-np.asarray(image.convert("L"))).mean(), 6)

    def test_assets_and_fallback(self):
        path = self.root/"form.glb"
        spec = {"scene_source": "glb_asset", "asset_path": path.name}
        self.assertIn("PLACEHOLDER", rig.geometry(spec, self.root, False)[-1])
        doc = json.dumps({"meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
                          "accessors": [{"min": [-1, 0, 0], "max": [2, 6, 1]}]}).encode()
        doc += b" "*(-len(doc) % 4)
        path.write_bytes(struct.pack("<4sIII4s", b"glTF", 2, len(doc)+20, len(doc), b"JSON")+doc)
        edges, offset, _, label = rig.geometry(spec, self.root, False)
        self.assertEqual(label, path.name)
        np.testing.assert_allclose(np.ptp(edges[offset:], axis=(0, 1)), [1, 1/3, 2])
        self.assertIn("PLACEHOLDER", rig.geometry(spec, self.root, True)[-1])
        path = self.root/"scan.ply"
        for fmt in ("ascii", "binary_little_endian"):
            with path.open("wb") as f:
                f.write((f"ply\nformat {fmt} 1.0\nelement vertex 5001\nproperty uchar red\n"
                         "property float y\nproperty float x\nproperty float z\nend_header\n").encode())
                for i in range(5001):
                    f.write(f"2 1 {i} 0\n".encode() if fmt == "ascii" else struct.pack("<Bfff", 2, 1, i, 0))
            points = rig.ply_points(path)
            self.assertEqual(len(points), 1667)
            np.testing.assert_allclose(points[[0, -1]], [[-1, 0, 0], [1, 0, 0]])

    def test_blender_sources(self):
        for kind, name in (("procedural_blockout", ""), ("glb_asset", "a.glb"), ("ply_pointcloud", "b.ply")):
            self.shot["camera_rig_3d"].update(scene_source=kind, asset_path=name)
            result = rig.compile_blender_rig_bundle(self.shot, self.root)
            text = Path(result["script"]).read_text(encoding="utf-8")
            ast.parse(text)
            for marker in ("import_scene.gltf", "primitive_ico_sphere_add", "sobel", "Depth", "clay_", kind):
                self.assertIn(marker, text)
            self.assertEqual(result, rig.compile_blender_rig_bundle(self.shot, self.root))

    def test_linked_output_rejected(self):
        target = self.root/"original"
        target.write_bytes(b"keep")
        for name in ("clip.mp4", "kf_mid.png"):
            path = self.root/name
            os.link(target, path)
            with self.assertRaisesRegex(ValueError, "REDLINE_VIOLATION"):
                rig.render_local_wireframe_preview(self.shot, self.root/"clip.mp4")
            path.unlink()
            self.assertEqual(target.read_bytes(), b"keep")


class Cloud(Workspace):
    def compile(self, config):
        files = burst.compile_colab_comfy_bundle(config, self.root)
        code = Path(files["runner"]).read_text(encoding="utf-8")
        self.assertNotIn("sha256", code.lower())
        module = ast.parse(code)
        guard = next(item for item in module.body if isinstance(item, ast.Try))
        self.assertEqual(ast.unparse(guard.finalbody[-1]), "runtime.unassign()")
        notebook = json.loads(Path(files["notebook"]).read_text(encoding="utf-8"))
        self.assertEqual(notebook["nbformat"], 4)
        for cell in notebook["cells"]:
            if cell["cell_type"] == "code":
                ast.parse("".join(cell["source"]))
        return files, module, json.loads(Path(files["manifest"]).read_text(encoding="utf-8"))

    def test_catalog_and_deduplicated_cache(self):
        self.plan["colab_workspace"]["preload_pack_ids"] = list(burst.COMFY_SCRATCH_PACK_CATALOG)
        files, _, job = self.compile(self.plan)
        self.assertEqual(len(job["rigs"]), 2)
        self.assertEqual(len(job["catalog"]), 14)
        self.assertEqual(len(job["preload_files"]), 18)
        self.assertEqual(job["catalog"]["krea2_turbo_gguf_q4km"], [
            "models/unet/krea2_turbo_q4_k_m.gguf", "models/clip/qwen3vl_4b_fp8_scaled.safetensors",
            "models/vae/qwen_image_vae.safetensors"])
        self.assertEqual(job["catalog"]["essential_upscale_vae_kit"][-1], "models/vae/sdxl_vae_fp16fix.safetensors")
        self.assertEqual(job["catalog"]["illustrious_xl_v20"], ["models/checkpoints/Illustrious-XL-v2.0.safetensors"])
        self.assertIn("blender_rig_S02.py", Path(files["notebook"]).read_text(encoding="utf-8"))
        with self.assertRaises(ValueError):
            burst.compile_colab_comfy_bundle({"preload_pack_ids": ["bogus"]}, self.root)

    def runtime(self, mode):
        files, module, job = self.compile({"lifecycle_mode": mode})
        self.colab = ModuleType("google.colab")
        self.colab.runtime = Mock()
        self.colab.drive = Mock()
        self.enterContext(patch.dict(sys.modules, {"google.colab": self.colab}))
        job["drive_shared_root"] = str(self.root)
        Path(files["manifest"]).write_text(json.dumps(job), encoding="utf-8")
        (self.root/"output").mkdir()
        (self.root/"output/result").write_bytes(b"test")
        env = {"__file__": files["runner"]}
        # Execute the generated definitions and original guard separately to replace cloud-only I/O.
        guard = module.body.pop()
        exec(compile(module, files["runner"], "exec"), env)
        env.update(prepare=Mock(), wait_ready=lambda p: {"devices": [{"name": "L4"}]},
                   api=lambda path: dict(queue_running=[], queue_pending=[]))
        self.proc = Mock()
        self.proc.poll.return_value = None
        self.enterContext(patch.object(subprocess, "Popen", return_value=self.proc))
        self.sync = self.enterContext(patch.object(os, "sync", create=True))
        self.fsync = self.enterContext(patch.object(os, "fsync"))
        self.env = env
        return lambda: exec(compile(ast.Module([guard], []), files["runner"], "exec"), env)

    def test_batch_and_failure_cleanup(self):
        run = self.runtime("one_shot_batch")
        events = []
        self.env["batch"] = lambda *args: events.append("batch")
        self.colab.runtime.unassign.side_effect = lambda: events.append("release")
        self.sync.side_effect = lambda: events.append("sync")
        run()
        self.assertEqual(events, ["batch", "sync", "release"])
        self.fsync.assert_called_once()
        self.env["batch"] = Mock(side_effect=KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            run()
        self.assertEqual(self.colab.runtime.unassign.call_count, 2)

    def test_weight_size_and_cache(self):
        self.runtime("one_shot_batch")
        src, dest = self.root/"origin", self.root/"cache"/"weight"
        src.write_bytes(b"abcd")
        install = self.env["install_weight"]
        with self.assertRaisesRegex(ValueError, "Size mismatch"):
            install(src, dest, 3)
        self.assertFalse(dest.with_name("weight.part").exists())
        install(src, dest, 4)
        src.unlink()
        install(src, dest, 4)
        self.assertEqual(dest.read_bytes(), b"abcd")

    def test_batch_graph_and_upscale(self):
        self.runtime("one_shot_batch")
        frames = self.root/"input/upscale"
        frames.mkdir(parents=True)
        for i in range(301):
            (frames/f"{i:04}.png").touch()
        job = dict(rigs=[dict(shot_id="cam", stylize_mode="comfy_controlnet", prompt="stone")],
                   workflows=[], upscaler="4x", checkpoint="xl", controlnet="depth", size=[1280, 720])
        (self.root/"output/cam").mkdir()
        for name in ("start", "mid", "end"):
            (self.root/f"output/cam/depth_{name}.png").touch()
        graphs = []
        self.env["prompt"] = lambda p, graph: graphs.append(graph)
        self.env["batch"](self.proc, self.root, job)
        self.assertEqual(len(graphs), 304)
        self.assertEqual(graphs[2]["6"]["class_type"], "ControlNetApplyAdvanced")
        self.assertEqual(graphs[-1]["3"]["class_type"], "ImageUpscaleWithModel")

    def test_persistent_real_guard(self):
        run = self.runtime("persistent_remote_backend")
        ready = threading.Event()
        info = {}
        def announce(_, url, label, token, **kwargs):
            info.update(port=url, token=token)
            ready.set()
        self.env.update(tunnel=lambda port: (self.proc, port), print=announce)
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(run)
            self.assertTrue(ready.wait(4))
            port = info["port"]
            auth = {"Authorization": "Bearer "+info["token"]}
            try:
                self.assertEqual(len(info["token"]), 64)
                for route in ("/prompt", "/__flow__/teardown"):
                    self.assertEqual(request(port, "POST", route)[0], 401)
                self.assertEqual(request(port, "GET", "/ws", headers={"Authorization": "Bearer wrong"})[0], 401)
                status, body = request(port, "GET", "/__flow__/health", headers=auth)
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(body)["gpu"], "L4")
                self.colab.runtime.unassign.assert_not_called()
                self.sync.assert_not_called()
            finally:
                self.assertEqual(request(port, "POST", "/__flow__/teardown", headers=auth)[0], 200)
            future.result(5)
        self.fsync.assert_called()
        self.proc.terminate.assert_called()
        self.colab.runtime.unassign.assert_called_once()


class Upstream(BaseHTTPRequestHandler):
    def log_message(self, *args):
        return

    def handle_api(self):
        auth = self.headers.get("Authorization", "")
        data = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.server.requests.append((self.command, self.path, auth, data))
        if self.path.startswith("/ws?"):
            key = self.headers["Sec-WebSocket-Key"]+"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
            self.send_response(101)
            self.send_header("Connection", "Upgrade")
            self.send_header("Upgrade", "websocket")
            self.send_header("Sec-WebSocket-Accept", base64.b64encode(hashlib.sha1(key.encode()).digest()).decode())
            # Coalesce the first frame with the 101 response, as a fast upstream can.
            self._headers_buffer.append(b"\r\n\x81\x02hi")
            self.flush_headers()
            frame = self.rfile.read(8)
            if frame[:2] == b"\x82\x82":
                self.wfile.write(b"\x82\x02"+bytes(a ^ b for a, b in zip(frame[2:4], frame[6:])))
            return
        if self.path.startswith("/__flow__/"):
            data = json.dumps(dict(drive_synced=True, gpu_tier="colab_l4")).encode()
        elif self.path == "/view":
            data = b"\x00\xff"*70000
        elif self.path == "/echo":
            data = b"x"*65530+auth.encode()
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/view")
        else:
            self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = do_DELETE = do_PUT = handle_api


class Bridge(Workspace):
    def setUp(self):
        super().setUp()
        self.upstream = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
        self.upstream.requests = []
        self.url = f"http://127.0.0.1:{self.serve(self.upstream)}"
        self.token = "test-credential-321"
        self.local = bridge.ColabLoopbackBridge(self.url, self.token, 0, allow_loopback_http=True)
        self.addCleanup(self.local.close)

    def test_http_and_release(self):
        port = self.local.start().port
        body = b"--ref\r\nContent-Disposition: form-data; name=image\r\n\r\n"+os.urandom(410000)+b"\r\n--ref--\r\n"
        for method in ("POST", "PUT", "DELETE"):
            self.assertEqual(request(port, method, "/upload/image", body,
                                      {"Content-Type": "multipart/form-data; boundary=ref",
                                       "Authorization": "fake"}), (200, body))
        self.assertEqual(request(port, "GET", "/view"), (200, b"\x00\xff"*70000))
        self.assertNotIn(self.token.encode(), request(port, "GET", "/echo")[1])
        self.assertEqual(request(port, "GET", "/redirect")[0], 302)
        self.assertEqual(self.upstream.requests[-1][1], "/redirect")
        self.assertEqual(request(port, "GET", "/", headers={"Origin": "https://example.org"})[0], 403)
        self.assertGreaterEqual(self.local.health()["latency_ms"], 0)
        self.assertTrue(self.local.teardown()["drive_synced"])
        self.assertEqual(self.upstream.requests[-1][1], "/__flow__/teardown")
        self.assertTrue(all(x[2] == "Bearer "+self.token for x in self.upstream.requests))
        self.assert_closed(port)

    def assert_closed(self, port):
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", port), .4).close()

    def test_websocket(self):
        port = self.local.start().port
        with socket.create_connection(("127.0.0.1", port), 4) as sock, sock.makefile("rb") as stream:
            key = base64.b64encode(os.urandom(16)).decode()
            sock.sendall((f"GET /ws?clientId=a HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\n"
                          f"Connection: Upgrade\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: {key}\r\n\r\n").encode())
            self.assertIn(b"101", stream.readline())
            headers = http.client.parse_headers(stream)
            self.assertIn("Sec-WebSocket-Accept", headers)
            self.assertEqual(stream.read(4), b"\x81\x02hi")
            sock.sendall(b"\x82\x82abcd"+bytes((97 ^ 9, 98 ^ 10)))
            self.assertEqual(stream.read(4), b"\x82\x02\t\n")
        self.assertEqual(self.upstream.requests[-1][1:3], ("/ws?clientId=a", "Bearer "+self.token))

    def test_url_and_dns(self):
        for url in ("http://example.org", "file:///c:", "https://a:b@t.example", "https://169.254.169.254",
                    "https://[fe80::1]", "https://[::ffff:169.254.169.254]", "https://0.0.0.0", "https://10.0.0.1",
                    "https://example.org\n", "https://metadata.google.internal", "https://127.1", self.url):
            with self.subTest(url=url), self.assertRaises(ValueError):
                bridge.validate_remote_colab_url(url)
        with patch.object(socket, "getaddrinfo", return_value=[(2, 1, 6, "", ("169.254.1.2", 443))]):
            with self.assertRaises(OSError):
                bridge._connect("https://t.example")
        for port in (-1, 80, 65536):
            with self.assertRaises(ValueError):
                bridge.ColabLoopbackBridge("https://t.example", "abc", port)

    def test_studio(self):
        source = self.root/"project.json"
        source.write_text(json.dumps(self.plan), encoding="utf-8")
        server = studio_server.create_server(source, self.root, 0)
        port = self.serve(server)
        headers = {"X-Flow-Token": server.studio.token, "Content-Type": "application/json"}
        def api(path, data=None):
            status, body = request(port, "POST" if data else "GET", "/api/"+path,
                                   json.dumps(data) if data else None, headers)
            self.assertNotIn(self.token.encode(), body)
            self.assertIn(status, (200, 202), body[:300])
            return json.loads(body) if not path.startswith("media") else body
        page = server.studio.page()
        self.assertNotRegex(page, r"https?://|[\U0001f300-\U0001faff]")
        for marker in ("云端显卡 :8188", 'data-job="rig-preview"', "查看线框预演", "收工同步 Drive 并销毁实例"):
            self.assertIn(marker, page)
        self.assertTrue(Path(api("colab", dict(action="export-bundle"))["notebook"]).exists())
        with patch.object(studio_server, "ColabLoopbackBridge", return_value=self.local):
            for action in ("disconnect", "teardown", "close"):
                self.local.port = 0
                result = api("colab", dict(action="connect", remote_url=self.url, token=self.token))
                self.assertTrue(result["connected"])
                self.assertEqual(api("colab"), result)
                local_port = self.local.port
                if action == "close":
                    break
                self.assertFalse(api("colab", dict(action=action))["connected"])
                self.assert_closed(local_port)
        job = api("job", dict(action="rig-preview", shot_id="S02"))
        deadline = time.monotonic()+20
        while job["status"] == "running" and time.monotonic() < deadline:
            time.sleep(.08)
            job = api("job?job_id="+job["job_id"])
        self.assertEqual(job["status"], "succeeded", job)
        self.assertFalse((self.root/"inbox/S02.mp4").exists())
        self.assertEqual(api("media?shot_id=S02&variant=wireframe"),
                         (self.root/"work/wireframe_preview/S02.mp4").read_bytes())
        server.shutdown()
        server.server_close()
        self.assert_closed(local_port)
