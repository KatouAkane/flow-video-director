"""Real five-media FCPXML witness, with optional pinned Apple DTD validation."""
from fractions import Fraction
from hashlib import sha256
from io import BytesIO
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from xml.etree import ElementTree as ET

from PIL import Image, ImageDraw
from support import ROOT
from scripts import g18_acceptance_io as io, g22_animatic as anim, g22_fcpxml as nle
from scripts.universe_core import TIERS

ENTRY = ROOT / "skills/flow-director/scripts/g22_fcpxml.py"
N, RATE = 12, 24000
SIZE = (64, 48)
STARTS = (0, 3, 7, 12)
ROLE_FILES = ["V1_BG.mp4", "V2_Char.mov", "V3_FX.mov", "A1_BGM_Ducked.wav", "A2_Dialogue.wav"]


def wire(doc):
    return json.dumps(doc, sort_keys=True, ensure_ascii=True, allow_nan=False).encode()


def sha(body):
    return sha256(body).hexdigest()


def tone(freq, *, rate=RATE, frames=N, phase=0):
    count = frames * rate // 24
    pcm = bytearray()
    for i in range(count):
        value = round(3800 * math.sin(2 * math.pi * ((i - phase) * freq / rate))) if i >= phase else 0
        pcm.extend(struct.pack("<hh", value, value // 2))
    with BytesIO() as out:
        with wave.open(out, "wb") as w:
            w.setparams((2, 2, rate, count, "NONE", ""))
            w.writeframes(pcm)
        return out.getvalue()


def video(directory, *, name, kind, frames=N):
    image_bytes = bytearray()
    for i in range(frames):
        image = Image.new("RGBA", SIZE, (29, 65, 109, 255) if kind in {"bg", "opaque"} else (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        if kind == "char":
            draw.rectangle((6 + i, 9, 25 + i, 42), fill=(221, 65, 50, 255))
        elif kind == "fx":
            draw.ellipse((41, 3 + i, 58, 18 + i), fill=(43, 232, 74, 180))
        elif kind == "opaque":
            draw.rectangle((15, 7, 41, 31), fill=(32, 99, 8, 255))
        else:
            draw.rectangle((13, 5 + i, 42, 17 + i), fill=(205, 170, 38, 255))
        image_bytes.extend(image.tobytes())
    args = [anim.resolve_tool("ffmpeg"), "-hide_banner", "-v", "error", "-nostdin",
        "-filter_threads", "1", "-f", "rawvideo", "-pix_fmt", "rgba", "-video_size", "64x48",
        "-framerate", "24", "-i", "pipe:0", "-an"]
    if kind == "bg":
        args += ["-c:v", "libx264", "-bf", "0", "-pix_fmt", "yuv420p"]
    else:
        args += ["-c:v", "prores_ks", "-profile:v", "4", "-pix_fmt", "yuva444p10le", "-alpha_bits", "16"]
    target = directory / name
    subprocess.run(args + ["-threads", "1", "-video_track_timescale", "24000", str(target)],
        input=bytes(image_bytes), capture_output=True, check=True, timeout=30)
    return target.read_bytes()


def animatic_inputs(root):
    ids = ("clubroom", "stairs", "roof")
    still = "preview.png"
    with BytesIO() as p:
        Image.new("RGB", SIZE, (91, 91, 91)).save(p, format="PNG")
        still_img = p.getvalue()
    playlist = dict(schema_version="1.0", episode_id="g22_five_track",
        fps=24, engine_revision="a"*64, cuts=[
            dict(cut_id=cut, tier=TIERS[1], duration_frames=STARTS[i+1] - STARTS[i],
                recipe={}, assets={"line": sha(still_img)}, depends_on={}, axis_warning=None)
            for i, cut in enumerate(ids)])
    timing = dict(schema_version="1.0", fps=24, duration_sec=.5, bpm=120.0,
        beat_frames_24fps=[0, 6], section_markers=[{"label": "intro", "sec": 0, "frame_24fps": 0}],
        recommended_cut_frames_24fps=list(STARTS[:-1]))
    dialogue = dict(schema_version="1.0", fps=24, mixed_master_wav="mix.wav",
        subtitles_ass="review.ass", subtitles_vtt="review.vtt", integrated_lufs=-14.0,
        true_peak_dbtp=-3.0, tracks={"iris":{"mouth_track_24fps":["closed"] * N}})
    files = {"universe.json": wire(playlist), "timing.json": wire(timing), "dialogue.json": wire(dialogue),
        "mix.wav": tone(763), "review.ass": b"[Script Info]\nTitle: Generated fixture\n",
        "review.vtt": b"WEBVTT\n\n", still: still_img}
    for name, body in files.items():
        (root / name).write_bytes(body)
    manifest = wire(dict(schema_version="flow-animatic-local/1",
        universe="universe.json", timing="timing.json", dialogue="dialogue.json",
        files={k: sha(v) for k, v in files.items()},
        cuts={cut: {"kind":"tier2_local_stage_lineart", "path":still} for cut in ids}))
    (root / "g22_animatic_manifest.json").write_bytes(manifest)
    return sha(manifest)


def track_manifest(root, animatic_sha, sources, *, alter=None):
    manifest = dict(schema_version="flow-fcpxml-local/1",
        animatic_manifest_sha256=animatic_sha, fps=24, duration_frames=N, stem_stage="pre_master",
        tracks={role: {"path": blob, "sha256": sha((root / blob).read_bytes())}
            for role, blob in sources.items()})
    if alter:
        alter(manifest)
    body = wire(manifest)
    (root / "g22_fcpxml_manifest.json").write_bytes(body)
    return sha(body)


def independent_xml(body):
    return ET.fromstring(body)


def t(value):
    if not value.endswith("s"):
        raise ValueError("no time unit")
    return Fraction(value[:-1])


class G22Fcpxml(unittest.TestCase):
    def run_bundle(self, owner, root, dest, animatic_sha, sources, *, alter=None, dtd_args=()):
        tracks_sha = track_manifest(root, animatic_sha, sources, alter=alter)
        return subprocess.run([sys.executable, "-B", str(ENTRY), "--input-root", str(root),
            "--animatic-manifest-sha256", animatic_sha, "--tracks-manifest-sha256", tracks_sha,
            "--out", str(dest), *dtd_args], cwd=owner, check=False, timeout=100, capture_output=True)

    def test_frame_time_is_exact_at_noninteger_cut(self):
        self.assertEqual([nle.clock(x) for x in (0, 1, 3, 7, 24)], ["0s", "1/24s", "1/8s", "7/24s", "1s"])

    def test_export_real_isolated_tracks_and_fail_closed(self):
        if sys.platform != "linux":
            with self.assertRaisesRegex(io.EvidenceError, "g18_linux_owner_atomic_boundary_required"):
                io.platform()
            return
        with tempfile.TemporaryDirectory(prefix="flow_g22_two_stems_three_planes_") as temp:
            owner = Path(temp).resolve()
            root, dest, gen = owner/"inputs", owner/"editable", owner/"gen"
            root.mkdir(mode=0o700)
            gen.mkdir(mode=0o700)
            animatic_sha = animatic_inputs(root)
            sources = {"V1_BG":"back.mp4", "V2_Char":"actor.mov", "V3_FX":"air.mov",
                "A1_BGM_Ducked":"music.wav", "A2_Dialogue":"speech.wav"}
            files = {"back.mp4": video(gen, name="back.mp4", kind="bg"),
                "actor.mov": video(gen, name="actor.mov", kind="char"),
                "air.mov": video(gen, name="air.mov", kind="fx"),
                "music.wav": tone(149), "speech.wav": tone(387, phase=250)}
            for name, body in files.items():
                (root/name).write_bytes(body)
            dtd_file, dtd_sha = (os.getenv(k) for k in ("FLOW_G22_FCPXML_DTD", "FLOW_G22_FCPXML_DTD_SHA256"))
            self.assertEqual(dtd_file is None, dtd_sha is None, "supply trusted DTD file and SHA together")
            args = ()
            if dtd_file is not None:
                with Path(dtd_file).open("rb") as f:
                    trusted = f.read(nle.MAX_DTD_BYTES+1)
                self.assertLessEqual(len(trusted), nle.MAX_DTD_BYTES)
                self.assertEqual(sha(trusted), dtd_sha)
                (root/"pinned_19.dtd").write_bytes(trusted)
                args = ("--dtd", "pinned_19.dtd", "--dtd-sha256", dtd_sha)
            run = self.run_bundle(owner, root, dest, animatic_sha, sources, dtd_args=args)
            self.assertEqual(run.returncode, 0, run.stderr.decode("utf-8", "replace"))
            report = json.loads(run.stdout)
            self.assertEqual(report, json.loads((dest/"fcpxml_report.json").read_bytes()))
            self.assertEqual(report["native_nle_import"], "not_run")
            self.assertEqual(report["paid_provider_calls"], 0)
            self.assertEqual(report["dtd"], {"status":"caller_pinned_dtd_valid","sha256":dtd_sha,"exit_code":0}
                if args else {"status":"not_run_no_pinned_dtd"})
            self.assertEqual(set(p.name for p in dest.iterdir()),
                             {"edit.fcpxml", "fcpxml_report.json", *ROLE_FILES})
            payload = (dest/"edit.fcpxml").read_bytes()
            self.assertEqual(report["xml_sha256"], sha(payload))
            self.assertIn(b"<!DOCTYPE fcpxml>", payload)
            x = independent_xml(payload)
            self.assertEqual((x.tag, x.get("version")), ("fcpxml", "1.9"))
            resources = {asset.attrib["id"]: asset for asset in x.findall("./resources/asset")}
            self.assertEqual(len(resources), 5)
            seq = x.find("./project/sequence")
            self.assertEqual(t(seq.attrib["duration"]), Fraction(1, 2))
            self.assertEqual(t(x.find("./resources/format").attrib["frameDuration"]), Fraction(1, 24))
            clips = seq.findall("./spine/asset-clip")
            self.assertEqual(len(clips), 3)
            for i, bg in enumerate(clips):
                connected = list(bg)
                self.assertEqual([c.attrib["lane"] for c in connected], ["1", "2", "-1", "-2"])
                self.assertEqual([c.tag for c in connected], ["video", "video", "audio", "audio"])
                self.assertEqual([c.attrib["role"] for c in connected], ["video", "video", "music", "dialogue"])
                self.assertEqual(len({c.attrib["ref"] for c in [bg, *connected]}), 5)
                for c, file in zip([bg, *connected], ROLE_FILES, strict=True):
                    self.assertEqual(t(c.attrib["start"]), Fraction(STARTS[i], 24))
                    self.assertEqual(t(c.attrib["offset"]), Fraction(STARTS[i], 24))
                    self.assertEqual(t(c.attrib["duration"]), Fraction(STARTS[i+1]-STARTS[i], 24))
                    self.assertEqual(resources[c.attrib["ref"]].find("./media-rep").attrib["src"], "./"+file)
            for (role, src), file in zip(sources.items(), ROLE_FILES, strict=True):
                capture = (dest/file).read_bytes()
                self.assertEqual(capture, files[src])
                self.assertEqual(report["tracks"][role]["file_sha256"], sha(capture))
            for role in ("V2_Char", "V3_FX"):
                self.assertTrue(report["tracks"][role]["transparent_pixels_present"])
                self.assertTrue(report["tracks"][role]["visible_alpha_pixels_present"])
                self.assertEqual(report["tracks"][role]["frames"], N)
            self.assertEqual(len({report["tracks"][r]["decoded_rgba_sha256"] for r in tuple(sources)[:3]}), 3)
            for role in ("A1_BGM_Ducked", "A2_Dialogue"):
                track = report["tracks"][role]
                self.assertEqual((track["start_frame"], track["sample_rate"], track["sample_frames"]),
                                 (0, RATE, N*RATE//24))
                self.assertNotEqual(track["pcm_sha256"], report["source_master_pcm_sha256"])
            self.assertNotEqual(report["tracks"]["A1_BGM_Ducked"]["pcm_sha256"],
                                report["tracks"]["A2_Dialogue"]["pcm_sha256"])
            second = self.run_bundle(owner, root, dest, animatic_sha, sources)
            self.assertEqual(second.returncode, 6, second.stderr.decode("utf-8", "replace"))
            self.assertEqual((dest/"edit.fcpxml").read_bytes(), payload)

            fail = owner/"must_not_publish"
            missing = self.run_bundle(owner, root, fail, animatic_sha,
                {k: v for k, v in sources.items() if k != "A2_Dialogue"})
            self.assertNotEqual(missing.returncode, 0)
            self.assertIn(b"g22_fcpxml_five_tracks_required", missing.stderr)
            self.assertFalse(fail.exists())
            wrong_sha = self.run_bundle(owner, root, fail, animatic_sha, sources,
                alter=lambda m: m["tracks"]["V2_Char"].update(sha256="0"*64))
            self.assertNotEqual(wrong_sha.returncode, 0)
            self.assertIn(b"g22_fcpxml_track_changed", wrong_sha.stderr)
            self.assertFalse(fail.exists())
            (root/"music.wav").write_bytes((root/"mix.wav").read_bytes())
            master = self.run_bundle(owner, root, fail, animatic_sha, sources)
            self.assertNotEqual(master.returncode, 0)
            self.assertIn(b"g22_fcpxml_stems_not_independent_same_clock", master.stderr)
            self.assertFalse(fail.exists())
            (root/"music.wav").write_bytes(tone(149, frames=N-1))
            short_wav = self.run_bundle(owner, root, fail, animatic_sha, sources)
            self.assertNotEqual(short_wav.returncode, 0)
            self.assertIn(b"g22_master_clock", short_wav.stderr)
            self.assertFalse(fail.exists())
            (root/"music.wav").write_bytes(files["music.wav"])
            (root/"actor.mov").write_bytes(video(gen, name="flat.mov", kind="opaque"))
            opaque = self.run_bundle(owner, root, fail, animatic_sha, sources)
            self.assertNotEqual(opaque.returncode, 0)
            self.assertIn(opaque.stderr.strip(), {b"g22_fcpxml_no_independent_alpha_content",
                                                b"g22_fcpxml_video_codec_or_alpha"})
            self.assertFalse(fail.exists())
            self.assertEqual({p.name for p in owner.iterdir()}, {"gen", "inputs", "editable"})


if __name__ == "__main__":
    unittest.main()
