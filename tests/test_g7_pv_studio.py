"""Synthetic mounted Studio Pack_04 tests, with a real loopback server and encoder."""
from contextlib import contextmanager
from fractions import Fraction
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
import unittest
from unittest.mock import patch

import support  # Registers the current source or installed scripts tree.
from scripts import pv_studio, studio_server
from scripts.comp_render_driver import resolve_tool
from test_g7_pv_pack import EXPECTED_SRT, digest, encode
from test_g7_pv_pack_cli import EXPECTED, FILES, media, setup_project


@contextmanager
def selected_studio(root, profile="landscape_60", *, ready=True, project_id="synthetic_ink_pv"):
    project = setup_project(root, profile) if ready else None
    if project is None:
        root.mkdir(mode=0o700)
    board = {"project_id": project_id, "mode": "narrative_cut", "provider": "flow_inbox", "aspect_ratio": "16:9",
             "fps": 60, "motion_pack": "pack_03_narrative_cinema",
             "shots": [{"shot_id": "s01", "kind": "code_motion_card", "duration_sec": 3,
                        "typography": {"headline": "Synthetic fixture"}}]}
    selected = root / "selected.json"
    selected.write_bytes(encode(board))
    with studio_server.create_server(selected, root, port=0) as server:
        background = Thread(target=server.serve_forever, kwargs={"poll_interval": .025}, daemon=True)
        background.start()
        try:
            yield server, project, selected
        finally:
            server.shutdown()
            background.join(2)


def request(server, body=None, *, path="/api/pv", method="POST", origin=True, token=True):
    host = f"127.0.0.1:{server.server_port}"
    headers = {}
    if body is not None:
        headers["Content-Type"] = "application/json"
        if type(body) is not bytes:
            body = encode(body)
    if origin is not False:
        headers["Origin"] = "http://" + host if origin is True else origin
    if token is not False:
        headers["X-Flow-Token"] = server.studio.token if token is True else token
    connection = HTTPConnection("127.0.0.1", server.server_port, timeout=6)
    try:
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


_REVIEW = {"op": "review", "plan_id": "anime_book"}


def confirm(review):
    return {"op": "materialize", "plan_id": "anime_book", "review_id": review["review_id"],
            "snapshot_sha256": review["snapshot_sha256"], "confirmation": "materialize-local-pv"}


def checked_review(server):
    status, result = request(server, _REVIEW)
    if status != 200:
        raise AssertionError((status, result))
    return result


def wait_job(server, expected):
    deadline = monotonic() + 50
    while monotonic() < deadline:
        status, state = request(server, path="/api/job", method="GET")
        if status != 200 or state["job_id"] != expected:
            raise AssertionError("Unexpected Studio job state")
        if state["status"] in ("failed", "succeeded"):
            return state
        sleep(.04)
    raise AssertionError("Studio job timeout")


class StudioAnimeBookPvTests(unittest.TestCase):
    def setUp(self):
        if sys.platform != "linux" or os.geteuid() == 0 or os.getuid() != os.geteuid():
            if os.environ.get("GITHUB_ACTIONS") == "true":
                self.fail("Prepared Studio PV proof needs an unprivileged Linux runner")
            self.skipTest("No equivalent local owner descriptor capability")

    def test_same_origin_token_and_strict_shape_without_generic_job_dispatch(self):
        with TemporaryDirectory(prefix="flow_studio_pv_synthetic_") as temp, \
                selected_studio(Path(temp) / "owner") as (server, project, _):
            for options in ({"origin": False}, {"origin": "http://127.0.0.1:9"}, {"token": False}, {"token": "synthetic_wrong"}):
                self.assertEqual(request(server, _REVIEW, **options)[0], 403)
            for value in ({**_REVIEW, "project_id": "synthetic_other"}, {**_REVIEW, "approve": True},
                          b'{"op":"review","op":"review","plan_id":"anime_book"}', b" " * 2049):
                self.assertEqual(request(server, value), (400, {"error": "pv_bad_request"}))
            self.assertEqual(request(server, _REVIEW, path="/api/pv?ignored=fixture"), (400, {"error": "pv_bad_request"}))
            self.assertEqual(request(server, path="/api/pv", method="GET")[0], 404)
            self.assertEqual(request(server, {"action": "pack04", **_REVIEW}, path="/api/job")[0], 400)
            self.assertEqual(request(server, {"op": "review"}, path="/api/f1/manual")[0], 503)
            self.assertEqual(list((project / "output").iterdir()), [])
        with TemporaryDirectory(prefix="flow_studio_pv_synthetic_") as temp, \
                selected_studio(Path(temp) / "owner", ready=False) as (server, _, _):
            self.assertEqual(request(server, _REVIEW), (503, {"error": "pv_studio_unavailable"}))
            self.assertEqual(request(server, path="/api/health", method="GET")[0], 200)
            self.assertEqual(request(server, path="/api/job", method="GET")[1]["status"], "idle")

    def test_selected_project_and_board_change_expiry_and_busy_never_publish(self):
        with TemporaryDirectory(prefix="flow_studio_pv_synthetic_") as temp, \
                selected_studio(Path(temp) / "owner", project_id="synthetic_other_project") as (server, project, _):
            self.assertEqual(request(server, _REVIEW), (409, {"error": "pv_studio_project_mismatch"}))
            self.assertEqual(list((project / "output").iterdir()), [])
        with TemporaryDirectory(prefix="flow_studio_pv_synthetic_") as temp, \
                selected_studio(Path(temp) / "owner") as (server, project, selected):
            with patch.object(pv_studio, "_REVIEW_SECONDS", 0):
                expired = checked_review(server)
            self.assertEqual(request(server, confirm(expired)), (409, {"error": "pv_studio_review_required"}))
            view = checked_review(server)
            literal = {**confirm(view), "confirmation": True}
            self.assertEqual(request(server, literal), (400, {"error": "pv_bad_request"}))
            mismatch = {**confirm(view), "snapshot_sha256": "0" * 64}
            self.assertEqual(request(server, mismatch), (409, {"error": "pv_studio_review_mismatch"}))
            with server.studio.lock:
                self.assertEqual(request(server, _REVIEW), (409, {"error": "pv_studio_busy"}))
                self.assertEqual(request(server, confirm(view)), (409, {"error": "pv_studio_busy"}))
            selected.write_bytes(selected.read_bytes() + b"\n")  # same semantic plan, different pinned review bytes
            status, job = request(server, confirm(view))
            self.assertEqual(status, 202)
            done = wait_job(server, job["job_id"])
            self.assertEqual((done["status"], done["error"], done["result"]), ("failed", "pv_studio_board_changed", None))
            self.assertEqual(request(server, confirm(view)), (409, {"error": "pv_studio_review_required"}))
            self.assertEqual(list((project / "output").iterdir()), [])

    def test_real_mounted_pv_materializes_only_reviewed_owner_bytes_with_exact_pts(self):
        try:
            ffprobe, ffmpeg = resolve_tool("ffprobe"), resolve_tool("ffmpeg")
        except FileNotFoundError:
            if os.environ.get("GITHUB_ACTIONS") == "true":
                self.fail("The mounted real Studio proof requires FFmpeg and ffprobe")
            self.skipTest("Host has no FFmpeg/ffprobe")
        for profile, (fps, width, height, frames, mp4_sha, manifest_sha, decoded_sha) in EXPECTED.items():
            with self.subTest(profile=profile), TemporaryDirectory(prefix="flow_studio_pv_synthetic_") as temp, \
                    selected_studio(Path(temp) / "owner", profile) as (server, project, selected):
                self.assertEqual(request(server, {"op": "materialize", "plan_id": "anime_book", "review_id": "0" * 32,
                                                 "snapshot_sha256": "0" * 64, "confirmation": "materialize-local-pv"})[0], 409)
                view = checked_review(server)
                self.assertEqual((view["status"], view["profile"], view["asset_bytes_verified"]), ("review_only", profile, False))
                self.assertEqual(set(view["artifacts"]), FILES)
                self.assertEqual(list((project / "output").iterdir()), [])
                for private in (str(selected), "output_directory", server.studio.token):
                    self.assertNotIn(private, json.dumps(view))
                status, job = request(server, confirm(view))
                self.assertEqual((status, job["action"]), (202, "pack04"))
                completed = wait_job(server, job["job_id"])
                self.assertEqual(completed["status"], "succeeded", completed["error"])
                receipt = completed["result"]
                self.assertEqual(set(receipt), {"status", "pack_id", "durability_confirmed", "artifacts"})
                self.assertEqual((receipt["status"], receipt["durability_confirmed"]), ("published", True))
                self.assertEqual(set(receipt["artifacts"]), FILES)
                for private in (str(selected), "output_directory", server.studio.token, view["review_id"], view["snapshot_sha256"]):
                    self.assertNotIn(private, json.dumps(completed))
                folders = list((project / "output").iterdir())
                self.assertEqual(len(folders), 1)
                previous = {f.name: f.read_bytes() for f in folders[0].iterdir()}
                self.assertEqual(set(previous), FILES)
                self.assertEqual(receipt["artifacts"], {key: digest(value) for key, value in previous.items()})
                self.assertEqual(previous["lyrics.srt"], EXPECTED_SRT)
                self.assertEqual(digest(previous["preview.mp4"]), mp4_sha)
                self.assertEqual(digest(previous["preview.json"]), manifest_sha)
                self.assertEqual(request(server, confirm(view)), (409, {"error": "pv_studio_review_required"}))
                fresh = checked_review(server)
                self.assertNotEqual(fresh["review_id"], view["review_id"])
                status, duplicate = request(server, confirm(fresh))
                self.assertEqual(status, 202)
                self.assertEqual(wait_job(server, duplicate["job_id"])["error"], "pv_preview_already_exists")
                self.assertEqual(list((project / "output").iterdir()), folders)
                self.assertEqual({key: (folders[0] / key).read_bytes() for key in FILES}, previous)
                self.assertEqual(request(server, method="GET", path="/api/preview")[0], 404)
                probe = json.loads(media([ffprobe, "-v", "error", "-protocol_whitelist", "pipe", "-show_streams", "-show_frames",
                           "-show_entries", "stream=codec_name,codec_type,width,height,pix_fmt,time_base,duration_ts:frame=pts,media_type",
                           "-of", "json", "pipe:0"], previous["preview.mp4"]))
                self.assertEqual(len(probe["streams"]), 1)
                track = probe["streams"][0]
                self.assertEqual((track["codec_name"], track["codec_type"], track["width"], track["height"], track["pix_fmt"]),
                                 ("h264", "video", width, height, "yuv420p"))
                self.assertEqual(Fraction(track["time_base"]), Fraction(1, 60_000))
                self.assertEqual(Fraction(track["duration_ts"], 60_000), Fraction(3))
                pts = [frame["pts"] for frame in probe["frames"]]
                self.assertEqual(pts, [f * (60_000 // fps) for f in range(frames)])
                self.assertEqual([frame["media_type"] for frame in probe["frames"]], ["video"] * frames)
                data = media([ffmpeg, "-v", "error", "-nostdin", "-xerror", "-threads", "1", "-protocol_whitelist", "pipe",
                              "-i", "pipe:0", "-map", "0:v:0", "-fps_mode", "passthrough", "-c:v", "rawvideo", "-threads:v", "1",
                              "-pix_fmt", "yuv420p", "-f", "rawvideo", "pipe:1"], previous["preview.mp4"])
                self.assertEqual(len(data), frames * width * height * 3 // 2)
                self.assertEqual(digest(data), decoded_sha)
                print("FLOW_G7_PV_STUDIO_REAL " + json.dumps({"profile": profile, "fps": fps, "frames": frames,
                      "pts_first_last": [pts[0], pts[-1]], "time_base": track["time_base"], "video_only": True,
                      "one_shot": True, "closed_job_receipt": True, "no_overwrite": True, "mp4_sha256": mp4_sha,
                      "manifest_sha256": manifest_sha, "srt_sha256": digest(previous["lyrics.srt"]),
                      "decoded_yuv420p_sha256": decoded_sha}, sort_keys=True), flush=True)


if __name__ == "__main__":
    unittest.main()
