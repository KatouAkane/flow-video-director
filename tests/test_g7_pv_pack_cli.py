"""Synthetic owner CLI integration for Pack_04; fixture outputs are temporary."""
import ctypes
import errno
from fractions import Fraction
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import support  # Registers the current source or installed scripts tree.
from scripts import pack_renderer, pv_project_fs
from scripts.comp_render_driver import resolve_tool
from scripts.pv_project_assets import PvInputError
from test_g7_pv_pack import EXPECTED_SRT, encode, fixture

CLI = Path(__file__).resolve().parents[1] / "skills" / "flow-director" / "scripts" / "director_cli.py"
EXPECTED = {
    "landscape_60": (60, 64, 36, 180, "27996bba01013bb6bfb7546c01100c6ae1541eaee8e118312e15a8ab5acda627",
                     "1eda4f10ef6e6a2693a240d5e3550de638bc9283f8478a51912dcaf32143d779",
                     "703895e6dc2a9e78dc83b6a0bf38135361ffbae2bddc9e2fdd4f58e901e2d6de"),
    "portrait_50": (50, 36, 64, 150, "14bd80488ae93df9f3cb0967d5e0cb647d951b1d9a94e5bc647a13aafaffe873",
                    "b09f37530d9884fd8fcc8040486710ef954e951cc9a003a59af8152c4ff76eb7",
                    "923274de9e5013cc03c66e4b40db3421d2c55cafe40edd853c87b30544b76470"),
}
EXT = {"art_rgba8": "rgba8", "matte_rgba8": "rgba8", "native_grid": "json", "dry_vocal_pcm16": "wav"}
FILES = {"preview.mp4", "lyrics.srt", "preview.json"}


def digest(data):
    return sha256(data).hexdigest()


def setup_project(root, profile="landscape_60", plan_id="anime_book"):
    root.mkdir(mode=0o700)
    project = root / "pv"
    project.mkdir(mode=0o700)
    for folder in ("plans", "approvals", "assets", "output"):
        (project / folder).mkdir(mode=0o700)
    plan, _, approved, captured = fixture(profile)
    document = encode(plan)
    (project / "plans" / (plan_id + ".json")).write_bytes(document)
    manifest = {"schema": "Flow/MusicMvPvAssets/1", "project_id": plan["project_id"],
                "project_revision": plan["project_revision"], "plan_sha256": digest(document),
                "assets": [dict(asset_id=a.asset_id, role=a.role, byte_length=a.byte_length, sha256=a.sha256) for a in approved]}
    (project / "approvals" / (plan_id + ".json")).write_bytes(encode(manifest))
    for item in captured:
        (project / "assets" / f"{item.asset_id}.{EXT[item.role]}").write_bytes(item.data)
    return project


def cli(root, *choice):
    return subprocess.run([sys.executable, "-B", str(CLI), "render-pv", "--project-dir", str(root),
                           "--pv-plan", "anime_book", *choice], timeout=85, capture_output=True)


def media(command, body):
    return subprocess.run(command, input=body, capture_output=True, timeout=25, check=True).stdout


class AnimeBookPvCliTests(unittest.TestCase):
    def setUp(self):
        if sys.platform != "linux" or os.geteuid() == 0 or os.getuid() != os.geteuid():
            if os.environ.get("GITHUB_ACTIONS") == "true":
                self.fail("The mandatory local owner CLI gate needs an unprivileged Linux runner")
            self.skipTest("Explicit Linux non-root owner CLI required")

    def test_default_invocation_and_stale_or_wrong_project_review_create_nothing(self):
        with TemporaryDirectory(prefix="synthetic_pack04_") as temp:
            root, other = Path(temp) / "owner_a", Path(temp) / "owner_b"
            a, b = setup_project(root), setup_project(other)
            self.assertNotEqual(cli(root).returncode, 0)
            self.assertEqual(list((a / "output").iterdir()), [])
            reviewed = cli(root, "--review")
            self.assertEqual(reviewed.returncode, 0, reviewed.stderr.decode())
            mark = json.loads(reviewed.stdout)
            self.assertEqual(mark["status"], "review_only")
            self.assertFalse(mark["asset_bytes_verified"])
            self.assertNotIn(str(root).encode(), reviewed.stdout)
            self.assertEqual(list((a / "output").iterdir()), [])
            refused = cli(other, "--approve-snapshot", mark["snapshot_sha256"])
            self.assertEqual((refused.returncode, refused.stderr.strip()), (2, b"pv_review_snapshot_changed"))
            self.assertEqual(list((b / "output").iterdir()), [])
            edited = a / "plans" / "anime_book.json"
            edited.write_bytes(edited.read_bytes() + b"\n")
            stale = cli(root, "--approve-snapshot", mark["snapshot_sha256"])
            self.assertEqual((stale.returncode, stale.stderr.strip()), (2, b"pv_invalid_owner_approval_declaration"))
            self.assertEqual(list((a / "output").iterdir()), [])

    def test_owner_permissions_and_changed_asset_are_refused_without_side_effects(self):
        with TemporaryDirectory(prefix="synthetic_pack04_") as temp:
            root = Path(temp) / "owner"
            project = setup_project(root)
            asset_dir = project / "assets"
            asset_dir.chmod(0o770)
            deny = cli(root, "--review")
            self.assertEqual((deny.returncode, deny.stdout, deny.stderr.strip()), (2, b"", b"pv_owner_or_file_identity_invalid"))
            asset_dir.chmod(0o700)
            reviewed = cli(root, "--review")
            self.assertEqual(reviewed.returncode, 0, reviewed.stderr.decode())
            key = json.loads(reviewed.stdout)["snapshot_sha256"]
            leaf = asset_dir / "id_book_back.rgba8"
            blob = leaf.read_bytes()
            leaf.write_bytes(blob[:-1] + bytes([blob[-1] ^ 1]))
            bad = cli(root, "--approve-snapshot", key)
            self.assertEqual((bad.returncode, bad.stdout, bad.stderr.strip()), (2, b"", b"pv_approved_asset_changed"))
            self.assertEqual(list((project / "output").iterdir()), [])

    def test_native_atomic_publish_failure_removes_private_stage_and_preserves_existing_output(self):
        with TemporaryDirectory(prefix="synthetic_pack04_") as temp:
            root = Path(temp) / "owner"
            paths = setup_project(root)
            out = paths / "output"
            already = out / ("anime_book-" + "a" * 20)
            already.mkdir(mode=0o700)
            (already / "keep").write_bytes(b"synthetic original")
            with pv_project_fs.owner_project(str(root), write=True) as project:
                artifacts = {name: b"synthetic publisher test bytes" for name in FILES}
                with self.assertRaisesRegex(PvInputError, "pv_preview_already_exists"):
                    project.publish(already.name, artifacts)

                def unavailable(*_):
                    ctypes.set_errno(errno.EOPNOTSUPP)
                    return -1

                with patch.object(project, "rename_noreplace", side_effect=unavailable):
                    with self.assertRaisesRegex(PvInputError, "pv_atomic_no_replace_failed"):
                        project.publish("anime_book-" + "b" * 20, artifacts)
                real_open = pv_project_fs._open_dir

                def stage_cannot_open(parent, name):
                    if name.startswith(".pv-stage-"):
                        raise OSError(errno.EMFILE, "synthetic descriptor limit")
                    return real_open(parent, name)

                with patch.object(pv_project_fs, "_open_dir", side_effect=stage_cannot_open):
                    with self.assertRaises(OSError):
                        project.publish("anime_book-" + "c" * 20, artifacts)
            self.assertEqual(list(out.iterdir()), [already])
            self.assertEqual((already / "keep").read_bytes(), b"synthetic original")

    def test_real_owner_cli_publishes_only_exact_mp4_srt_manifest_and_every_frame_pts(self):
        try:
            ffprobe, ffmpeg = resolve_tool("ffprobe"), resolve_tool("ffmpeg")
        except FileNotFoundError:
            if os.environ.get("GITHUB_ACTIONS") == "true":
                self.fail("No real FFmpeg/ffprobe in the mandatory local PV gate")
            self.skipTest("FFmpeg/ffprobe not installed locally")
        self.assertEqual(pack_renderer.PACK_IDS, ("pack_01_tvc_macro", "pack_02_product_launch", "pack_03_narrative_cinema"))
        for profile, (fps, width, height, frames, mp4_sha, json_sha, yuv_sha) in EXPECTED.items():
            with self.subTest(profile=profile), TemporaryDirectory(prefix="synthetic_pack04_") as temp:
                root = Path(temp) / "owner"
                project = setup_project(root, profile)
                review = cli(root, "--review")
                self.assertEqual(review.returncode, 0, review.stderr.decode())
                prepared = json.loads(review.stdout)
                self.assertEqual(list((project / "output").iterdir()), [])
                chosen = cli(root, "--approve-snapshot", prepared["snapshot_sha256"])
                self.assertEqual(chosen.returncode, 0, chosen.stderr.decode())
                receipt = json.loads(chosen.stdout)
                self.assertEqual((receipt["status"], receipt["durability_confirmed"]), ("published", True))
                self.assertEqual(receipt["output_directory"], prepared["output_directory"])
                self.assertNotIn(str(root).encode(), chosen.stdout)
                final = root / receipt["output_directory"]
                self.assertEqual(list((project / "output").iterdir()), [final])
                self.assertEqual({f.name for f in final.iterdir()}, FILES)
                existing = {n: (final / n).read_bytes() for n in FILES}
                self.assertEqual(receipt["artifacts"], {n: digest(body) for n, body in existing.items()})
                self.assertEqual(existing["lyrics.srt"], EXPECTED_SRT)
                self.assertEqual(digest(existing["lyrics.srt"]), "271b62bc6943e681ef8f9fee88c7503dd0ce6a8bf0294ec09a7189abf429e89b")
                self.assertEqual(digest(existing["preview.mp4"]), mp4_sha)
                self.assertEqual(digest(existing["preview.json"]), json_sha)
                manifest = json.loads(existing["preview.json"])
                self.assertFalse(manifest["video"]["audio_muxed"])
                self.assertTrue(manifest["dry_vocal_cues"])
                self.assertEqual(manifest["timeline"]["time_sig"], "6/8")
                repeat = cli(root, "--approve-snapshot", prepared["snapshot_sha256"])
                self.assertEqual((repeat.returncode, repeat.stdout, repeat.stderr.strip()), (2, b"", b"pv_preview_already_exists"))
                self.assertEqual({n: (final / n).read_bytes() for n in FILES}, existing)
                self.assertEqual(list((project / "output").iterdir()), [final])
                probe = json.loads(media([
                    ffprobe, "-v", "error", "-protocol_whitelist", "pipe", "-show_streams", "-show_frames",
                    "-show_entries", "stream=codec_name,codec_type,width,height,pix_fmt,time_base,duration_ts:frame=pts,media_type",
                    "-of", "json", "pipe:0",
                ], existing["preview.mp4"]))
                self.assertEqual(len(probe["streams"]), 1)
                track = probe["streams"][0]
                self.assertEqual((track["codec_name"], track["codec_type"], track["width"], track["height"], track["pix_fmt"]),
                                 ("h264", "video", width, height, "yuv420p"))
                self.assertEqual(Fraction(track["time_base"]), Fraction(1, 60_000))
                self.assertEqual(Fraction(track["duration_ts"], 60_000), Fraction(3))
                pts = [entry["pts"] for entry in probe["frames"]]
                self.assertEqual(pts, [f * (60_000 // fps) for f in range(frames)])
                self.assertEqual([entry["media_type"] for entry in probe["frames"]], ["video"] * frames)
                decoded = media([ffmpeg, "-v", "error", "-nostdin", "-xerror", "-threads", "1", "-protocol_whitelist", "pipe",
                                 "-i", "pipe:0", "-map", "0:v:0", "-fps_mode", "passthrough", "-c:v", "rawvideo", "-threads:v", "1",
                                 "-pix_fmt", "yuv420p", "-f", "rawvideo", "pipe:1"], existing["preview.mp4"])
                self.assertEqual(len(decoded), frames * width * height * 3 // 2)
                self.assertEqual(digest(decoded), yuv_sha)
                print("FLOW_G7_PACK04_OWNER_CLI_REAL " + json.dumps({"profile": profile, "fps": fps, "frames": frames,
                      "pts_first_last": [pts[0], pts[-1]], "time_base": track["time_base"], "video_only": True,
                      "review_gate": True, "no_overwrite": True, "mp4_sha256": mp4_sha, "manifest_sha256": json_sha,
                      "srt_sha256": digest(existing["lyrics.srt"]), "decoded_yuv420p_sha256": yuv_sha}, sort_keys=True), flush=True)


if __name__ == "__main__":
    unittest.main()
