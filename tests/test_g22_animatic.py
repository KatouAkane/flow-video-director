"""G22 plan/preview contracts. The Linux witness uses real G17, stage and FFmpeg."""
from hashlib import sha256
from io import BytesIO
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import wave

from PIL import Image, ImageDraw
from support import ROOT
from g18_cut_001_fixture import make_fixture
from scripts import anime_compositor as anime, g22_animatic as a, stage_3d_core as stage
from scripts.g18_acceptance_io import EvidenceError
from scripts.universe_core import TIERS

ENTRY = ROOT/"skills/flow-director/scripts/g22_animatic.py"
SOURCE = b"synthetic-body-placeholder-plan-only"
IDS = ("shot_01","shot_02","shot_03","shot_04","shot_05","shot_06")
LENS = (96,13,11,11,17,12)
N = sum(LENS)


def wire(x):
    return json.dumps(x,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()


def sha(x):
    return sha256(x).hexdigest()


def png():
    p = Image.new("RGB",(320,180),(198,169,133))
    d = ImageDraw.Draw(p)
    d.rectangle((72,28,270,160),outline=(51,46,72),width=3)
    d.line(((80,152),(250,37)),fill=(63,78,94),width=4)
    with BytesIO() as f:
        p.save(f,format="PNG")
        return f.getvalue()


def wave_bytes(n=N):
    rate = 24000
    samples = n*(rate//24)
    tone = (round(3300*math.sin(2*math.pi*311*i/rate)) for i in range(samples))
    pcm = b"".join(struct.pack("<hh",x,x) for x in tone)
    with BytesIO() as f:
        with wave.open(f,"wb") as w:
            w.setparams((2,2,rate,samples,"NONE",""))
            w.writeframes(pcm)
        return f.getvalue()


def fixture(tier1=SOURCE, line=SOURCE, sketch=SOURCE):
    path = ("media/local_puppet.mp4","media/stage.png","media/sketch.png")
    kinds = tuple(a.TYPES[x] for x in TIERS)
    source = dict(zip(path,(tier1,line,sketch),strict=True))
    uni,c,d = "universe.json","audio/anime_timing_grid.json","audio/dialogue_mix_manifest.json"
    placements = {sid:dict(kind=kinds[j%3 if j!=3 else 1],path=path[j%3 if j!=3 else 1])
                  for j,sid in enumerate(IDS)}
    # The only actual video proxy is exactly 96 frames; other cuts are review stills.
    tiers = (TIERS[0],TIERS[1],TIERS[2],TIERS[1],TIERS[1],TIERS[2])
    episode = {"schema_version":"1.0","episode_id":"g22_review","fps":24,"engine_revision":"e"*64,
        "cuts":[{"cut_id":sid,"tier":tier,"duration_frames":n,
                 "assets":{"view":sha(source[placements[sid]["path"]])},"recipe":{},"depends_on":{},
                 "axis_warning":"W_AXIS_180_CROSSED" if j==3 else None}
                for j,(sid,n,tier) in enumerate(zip(IDS,LENS,tiers,strict=True))]}
    timing = {"schema_version":"1.0","fps":24,"duration_sec":N/24,"bpm":120.,
              "beat_frames_24fps":list(range(0,N,12)),"recommended_cut_frames_24fps":[0,96],
              "section_markers":[{"label":"intro","sec":0.,"frame_24fps":0},
                                 {"label":"bridge","sec":4.,"frame_24fps":96}]}
    role_track = {"iris":{"mouth_track_24fps":["closed"]*N},"twin":{"mouth_track_24fps":["closed"]*N}}
    role_track["iris"]["mouth_track_24fps"][14:18] = ["open_a_o"]*4
    role_track["twin"]["mouth_track_24fps"][98:103] = ["half_a_e"]*5
    dialogue = {"schema_version":"1.0","fps":24,"mixed_master_wav":"mixed_master.wav",
                "subtitles_ass":"dialogue.ass","subtitles_vtt":"dialogue.vtt","integrated_lufs":-14.,
                "true_peak_dbtp":-3., "tracks":role_track}
    source.update({uni:wire(episode),c:wire(timing),d:wire(dialogue),"audio/mixed_master.wav":wave_bytes(),
                   "audio/dialogue.ass":b"[Script Info]\nTitle: Synthetic two-speaker review\n",
                   "audio/dialogue.vtt":"WEBVTT\n\n00:00:00.583 --> 00:00:00.750\n测试 / test\n".encode()})
    manifest = {"schema_version":"flow-animatic-local/1","universe":uni,"timing":c,"dialogue":d,
                "files":{k:sha(v) for k,v in source.items()},"cuts":placements}
    return manifest,source


class Memory:
    def __init__(self, data):
        self.data = data
    def capture(self,p,cap):
        return self.data[p][:cap+1]


def plan_of(manifest,source):
    packet = wire(manifest)
    return a.build_plan(a.Capture(Memory(source|{"accept.json":packet}),"accept.json",sha(packet)))


class G22LocalAnimatic(unittest.TestCase):
    def test_exact_six_cut_plan_and_no_invented_five_tracks(self):
        manifest,source = fixture()
        got = plan_of(manifest,source)
        self.assertEqual(got["status"],"planned_unrendered")
        self.assertEqual(got["five_track_export"],"blocked_requires_separate_verified_planes_and_stems")
        self.assertEqual(got["duration_frames"],N)
        self.assertEqual([(c["start_frame"],c["end_frame"]) for c in got["cuts"]],
                         [(0,96),(96,109),(109,120),(120,131),(131,148),(148,160)])
        self.assertTrue(got["cuts"][3]["preview_substitution"])
        self.assertEqual(got["cuts"][3]["axis"],"W_AXIS_180_CROSSED")
        self.assertEqual(a.clock_of(97),"00:00:04:01")
        self.assertEqual(got,plan_of(manifest,source))

    def test_reject_wrong_clock_tier_or_capture_before_render(self):
        manifest,source = fixture()
        timing = manifest["timing"]
        doc = json.loads(source[timing]); doc["duration_sec"] += 1/24
        source[timing] = wire(doc); manifest["files"][timing] = sha(source[timing])
        with self.assertRaisesRegex(EvidenceError,"g22_timing_clock"):
            plan_of(manifest,source)
        manifest,source = fixture()
        manifest["cuts"]["shot_01"]["kind"] = a.TYPES[TIERS[1]]
        with self.assertRaisesRegex(EvidenceError,"g22_cut_kind_tier"):
            plan_of(manifest,source)
        manifest,source = fixture()
        source[manifest["universe"]] += b"\n"
        with self.assertRaisesRegex(EvidenceError,"g22_file_changed"):
            plan_of(manifest,source)
        with self.assertRaisesRegex(EvidenceError,"g22_master_clock"):
            a.wav_clock(wave_bytes(N-1),N)

    def test_real_owner_private_preview_with_gpu_and_paid_provider_unused(self):
        # Ubuntu Dot Gate owns the actual positive. Unsupported OS must
        # explicitly refuse publication, not silently adopt an unsafe fallback.
        if sys.platform != "linux":
            from scripts import g18_acceptance_io
            with self.assertRaisesRegex(EvidenceError,"g18_linux_owner_atomic_boundary_required"):
                g18_acceptance_io.platform()
            return
        scene = make_fixture()
        shot = anime.prepare_shot(scene.puppet_json,scene.dialogue_json,scene.captures,
            size=scene.size,background_png=scene.background_png,foreground_png=scene.foreground_png)
        rendered = anime.render_anime(shot)
        self.assertEqual(rendered.frame_count,96)
        guides = stage.render_stage(stage.stage_preset("clubroom"),
                    stage.Camera((2.,-3.,1.65),(0.,4.,1.8))).artifacts()
        manifest,source = fixture(rendered.data,guides["stage_lineart.png"],png())
        with tempfile.TemporaryDirectory(prefix="flow_g22_acceptance_") as tmp:
            owner = Path(tmp).resolve()
            inputs,output = owner/"inputs",owner/"preview"
            inputs.mkdir(mode=0o700)
            for row,data in source.items():
                path = inputs/row
                path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
                path.write_bytes(data)
            blob = wire(manifest)
            (inputs/"g22_animatic_manifest.json").write_bytes(blob)
            cmd = [sys.executable,"-B",str(ENTRY),"preview","--input-root",str(inputs),
                   "--manifest-sha256",sha(blob),"--out",str(output)]
            run = subprocess.run(cmd,cwd=owner,timeout=175,capture_output=True,check=False)
            self.assertEqual(run.returncode,0,run.stderr.decode("utf-8","replace"))
            res = json.loads(run.stdout)
            self.assertEqual(res,json.loads((output/"animatic_report.json").read_bytes()))
            self.assertEqual(res["status"],"measured_local_preview")
            self.assertEqual(res["native_av_status"],"not_run")
            self.assertEqual(res["paid_provider_calls"],0)
            self.assertEqual(res["clock"]["video_frames"],N)
            self.assertEqual(res["clock"]["video_time_base"],"1/24000")
            self.assertEqual(res["clock"]["video_last_pts"],(N-1)*1000)
            self.assertEqual(res["source_pcm_sample_frames"],1000*N)
            self.assertEqual(res["source_master_sha256"],sha(source["audio/mixed_master.wav"]))
            for name in ("mixed_master.wav","dialogue.ass","dialogue.vtt"):
                self.assertEqual((output/name).read_bytes(),source["audio/"+name])
            self.assertEqual({p.name for p in output.iterdir()},
                             {"animatic.mp4","animatic_report.json","mixed_master.wav","dialogue.ass","dialogue.vtt"})
            movie=output/"animatic.mp4"
            probed = a.probe(a.resolve_tool("ffprobe"),movie)
            self.assertEqual(a.mux_clock(probed,N),res["clock"])
            actual = subprocess.run([a.resolve_tool("ffmpeg"),"-v","error","-nostdin","-protocol_whitelist",
                "file","-f","mov","-i",str(movie),"-map","0:a:0","-t","0.1","-f","s16le","pipe:1"],
                capture_output=True,check=True,timeout=15).stdout
            self.assertTrue(len(actual)>0 and max(abs(i) for i, in struct.iter_unpack("<h",actual))>1000)
            second = subprocess.run(cmd,cwd=owner,timeout=15,capture_output=True,check=False)
            self.assertNotEqual(second.returncode,0)
            self.assertEqual(res["media_sha256"]["animatic.mp4"],sha(movie.read_bytes()))


if __name__=="__main__":
    unittest.main()
