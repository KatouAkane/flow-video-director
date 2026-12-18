"""Drive the one canonical G18 cut using four already-qualified public checkouts.

No fetch, paid API, GPU, worktree mutation, alternate render path, or media upload.
The only Flow media entry is g18_cut_acceptance.py plates/audit/render. This
machine witness never marks native listening/viewing or Wave 1 sealing complete.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
from io import BytesIO
import json
import math
import os
from pathlib import Path
import re
import shutil
import selectors
import signal
import stat
import subprocess
import sys
from time import monotonic
import wave

import numpy as np
from PIL import Image, ImageDraw


CUT = "cut_001_clubroom_sunset"
IRIS_SHA = "8d033e4c43379d8444f3da61bddd37457345cd7b8d071bb2c46e25b7ca98938f"
SIZE, RATE, FPS, FRAMES = (1280, 720), 24000, 24, 288
SAMPLES, AAC_RATE = 288000, 48000
SEATS = {
    "bunko": ("bunko-illustrator-dot", "712c6922a4f4340dd6e95e43a07c3cabeff7d815", "dot/g18-wave-plus-w1-polish"),
    "comfy": ("comfy-scratch-studio-dot", "c479cd0400825c90f822da4906bfdc4e8a3e6e36", "dot/g18-wave-plus-w1-polish"),
    "muse": ("muse-wish-studio-dot", "b989f630c2cb0a37968cccbd6418de7d645b4105", "dot/g18-wave-plus-w1-polish"),
    "flow": ("flow-video-director-dot", "3163748590f62ddaac74d9bc9bce50ff3b78dd4f", "dot/g18-wave-plus-w1-polish"),
}
EYES = ("open", "half", "closed")
MOUTHS = ("closed", "half_a_e", "open_a_o")
BODY = "puppet/body.png"
A, B, C, D = ("cel_style_profile.json", "character_puppet_pack.json",
               "C/anime_timing_grid.json", "D/dialogue_mix_manifest.json")
WAV, ASS, VTT = "D/mixed_master.wav", "D/dialogue.ass", "D/dialogue.vtt"
EYE_REFS = {m: f"puppet/eye_{m}.png" for m in EYES}
MOUTH_REFS = {m: f"puppet/mouth_{m}.png" for m in MOUTHS}
LAYER_NAMES = ("BG_Art", "Char_Body_RGBA", *(f"Eye_{k}" for k in EYES),
               *(f"Mouth_{k}" for k in MOUTHS), "FG_LightWrap", "Cel_Contour_Guide")
FLOW_FILES = ("stage_depth.png", "stage_lineart.png", "screen_quads.json", "background.png", "foreground.png")
MUSE_PAYLOAD = (C, D, WAV, ASS, VTT, "synthetic-inputs/reference.wav",
                "synthetic-inputs/primary.wav", "synthetic-inputs/secondary.wav")
EXPECTED = {
    "bunko": (A, B, "iris.csrecipe.json", BODY, *EYE_REFS.values(), *MOUTH_REFS.values()),
    "comfy": (A, B, CUT + ".psd", "psd_layer_snapshots.json", *(f"layers/{k}.png" for k in LAYER_NAMES)),
    "muse": (*MUSE_PAYLOAD, "audio_evidence.json"),
    "flow": FLOW_FILES,
}
NATIVE_STAGE = {"bunko": "bunko-puppet", "comfy": "comfy-psd", "muse": "muse-audio", "flow": "flow-plates"}
CAPTURE_LIMIT = 32 * 1024 * 1024
RAW_LIMIT = 8 * 1024 * 1024
SHA40 = re.compile(r"[0-9a-f]{40}", re.ASCII)
SHA64 = re.compile(r"[0-9a-f]{64}", re.ASCII)


class Fault(Exception):
    def __init__(self, code, status=3):
        super().__init__(code)
        self.status = status


def require(value, code, status=3):
    if not value:
        raise Fault(code, status)


def digest(data):
    return sha256(data).hexdigest()


def wire(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
            + "\n").encode("ascii")


def obj(data, keys=None):
    def pairs(items):
        result = {}
        for k, v in items:
            require(k not in result, "duplicate-json-key")
            result[k] = v
        return result

    def nonfinite(_):
        raise Fault("nonfinite-json-value")

    try:
        parsed = json.loads(data, object_pairs_hook=pairs, parse_constant=nonfinite)
    except (ValueError, UnicodeError, RecursionError):
        raise Fault("invalid-json") from None
    require(type(parsed) is dict and (keys is None or parsed.keys() == set(keys)), "closed-json-shape")
    return parsed


def raw(path, limit=CAPTURE_LIMIT):
    require(path.is_absolute() and path.resolve(strict=True) == path, "noncanonical-file")
    with os.fdopen(os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)), "rb") as f:
        before = os.fstat(f.fileno())
        require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1 and
                0 < before.st_size <= limit, "artifact-size-or-kind")
        data = f.read(limit + 1)
        after = os.fstat(f.fileno())
        end = path.lstat()
        require(len(data) == before.st_size and os.path.samestat(before, after)
                and os.path.samestat(after, end) and before.st_mtime_ns == after.st_mtime_ns
                and before.st_ctime_ns == after.st_ctime_ns and after.st_size == before.st_size,
                "artifact-changed-during-capture")
    return data


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with path.open("xb") as f:
        f.write(data)


def expected_pin_file(data):
    rows = obj(data, SEATS)
    for key, (_repo, base, _branch) in SEATS.items():
        head = rows[key]
        require(type(head) is str and SHA40.fullmatch(head) and head != base, "noncandidate-producer-pin")
    return rows


def capture_set(root, *, has_receipt=False):
    require(root.resolve(strict=True) == root and root.is_dir(), "capture-root")
    observed = {}
    expected_root = set(EXPECTED) | ({"g18_input_receipt.json"} if has_receipt else set())
    require({p.name for p in root.iterdir()} == expected_root, "capture-seat-set")
    for key, names in EXPECTED.items():
        here = root / key
        allowed = set(names)
        allowed_dirs = {str(q) for name in names for q in Path(name).parents if q != Path(".")}
        actual = set()
        require(here.is_dir() and here.resolve(strict=True) == here, "capture-seat-root")
        for dirpath, dirs, files in os.walk(here, followlinks=False):
            parent = Path(dirpath)
            for child in dirs:
                p = parent / child
                require(p.relative_to(here).as_posix() in allowed_dirs and p.resolve(strict=True) == p,
                        "unexpected-capture-directory")
            for child in files:
                path = parent / child
                relative = path.relative_to(here).as_posix()
                require(relative in allowed, "unexpected-capture-file")
                actual.add(relative)
                observed[f"{key}/{relative}"] = digest(raw(path))
        require(actual == allowed, "missing-canonical-capture")
    require(len(observed) == 38 and len({k.casefold() for k in observed}) == 38, "capture-count")
    return observed


def receipt(pins, contents, event_rows):
    require(set(pins) == set(SEATS) and set(contents) ==
            {f"{key}/{rel}" for key, paths in EXPECTED.items() for rel in paths}, "receipt-closed-set")
    require(all(type(s) is str and SHA64.fullmatch(s) for s in contents.values()), "receipt-hash-shape")
    seen = {}
    for row in event_rows:
        if row["stage"] in seen:
            raise Fault("duplicate-stage-exit")
        seen[row["stage"]] = row["exit"]
    out = {}
    for key, (repo, base, branch) in SEATS.items():
        head = pins[key]
        stage = NATIVE_STAGE[key]
        require(type(head) is str and SHA40.fullmatch(head) and head != base, "noncandidate-producer-pin")
        require(type(seen.get(stage)) is int and seen[stage] == 0, "missing-native-success")
        out[key] = {"repository": "KatouAkane/" + repo, "base_sha": base, "head_sha": head,
                    "branch": branch, "native_cli_exit": seen[stage]}
    return {"schema_version": "1.0", "cut_id": CUT, "synthetic_only": True, "upstream": out, "files": contents}


def safe_source(root, relative):
    p = root / relative
    require(p.resolve(strict=True) == p and p.is_file(), "missing-pinned-entry")
    return p


def checkout(git, parent, key, head):
    repo, base, branch = SEATS[key]
    p = parent / repo
    require(p.is_dir() and p.resolve(strict=True) == p, "checkout-root")

    def g(*argv):
        env = {"PATH": os.environ["PATH"], "HOME": "/dev/null", "GIT_TERMINAL_PROMPT": "0",
               "GIT_OPTIONAL_LOCKS": "0", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"}
        proc = subprocess.run([git, "-C", p, "-c", "core.fsmonitor=false", *argv], env=env,
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=30, check=False)
        require(proc.returncode == 0 and len(proc.stdout) <= RAW_LIMIT, "checkout-git-check")
        return proc.stdout

    origin = "https://github.com/KatouAkane/" + repo
    require(g("remote", "get-url", "--all", "origin").decode().strip() in (origin, origin+".git"),
            "checkout-origin")
    require(g("rev-parse", "--show-toplevel").decode().strip() == str(p)
            and g("rev-parse", "--verify", "HEAD^{commit}").decode().strip() == head
            and g("rev-parse", "--verify", f"refs/remotes/origin/{branch}^{{commit}}").decode().strip() == head
            and not g("status", "--porcelain=v1", "--untracked-files=all"), "checkout-ref-head-or-dirty")
    g("merge-base", "--is-ancestor", base, head)
    return p


def bounded_capture(argv, cwd, env, timeout, stdout_limit, stderr_limit):
    """Concurrent POSIX capture with a running byte and whole-process deadline."""
    deadline = monotonic() + timeout
    buffers = {"stdout": bytearray(), "stderr": bytearray()}
    limits = {"stdout": stdout_limit, "stderr": stderr_limit}
    child = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             start_new_session=True)
    done = False
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(child.stdout, selectors.EVENT_READ, "stdout")
            selector.register(child.stderr, selectors.EVENT_READ, "stderr")
            while selector.get_map():
                remaining = deadline - monotonic()
                require(remaining > 0, "stage-timeout", 4)
                ready = selector.select(remaining)
                require(ready, "stage-timeout", 4)
                for key, _ in ready:
                    lane = key.data
                    space = limits[lane] - len(buffers[lane])
                    chunk = os.read(key.fd, min(65536, space + 1))
                    if not chunk:
                        selector.unregister(key.fileobj)
                        continue
                    require(len(chunk) <= space, f"stage-{lane}-output-limit", 4)
                    buffers[lane].extend(chunk)
        remaining = deadline - monotonic()
        require(remaining > 0, "stage-timeout", 4)
        try:
            status = child.wait(timeout=remaining)
        except subprocess.TimeoutExpired:
            raise Fault("stage-timeout", 4) from None
        done = True
        return status, bytes(buffers["stdout"]), bytes(buffers["stderr"])
    finally:
        if not done:
            # The group belongs to this new session, including children still holding a pipe.
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        child.stdout.close()
        child.stderr.close()
        if not done:
            child.wait(timeout=5)


class Runner:
    def __init__(self, work, repos):
        self.work = work
        self.repos = repos
        self.events = []
        self.stage = "preflight"
        scratch = work / "scratch"
        scratch.mkdir(mode=0o700)
        # Child imports/environment are explicit. No account homes, service tokens, or CI credentials.
        self.env = {"PATH": os.environ["PATH"], "HOME": str(scratch), "TMPDIR": str(scratch),
                    "LC_ALL": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1", "GIT_TERMINAL_PROMPT": "0",
                    "OMP_NUM_THREADS": "2", "OPENBLAS_NUM_THREADS": "2"}

    def call(self, stage, key, *argv, timeout=150, limit=RAW_LIMIT):
        require(key in self.repos and not any(x["stage"] == stage for x in self.events), "stage-not-unique")
        self.stage = stage
        out_root = str(self.work)
        tree_root = str(self.repos[key])

        def shown(value):
            s = str(value)
            if len(s) > 160 or "\n" in s:
                return "inline-fixed-code-sha256:" + digest(s.encode())
            return s.replace(tree_root + "/", f"{key}/").replace(out_root + "/", "run/")

        entry = {"stage": stage, "seat": key, "exit": None, "argv": [shown(x) for x in argv]}
        self.events.append(entry)
        status, data, diagnostic = bounded_capture([str(x) for x in argv], self.repos[key], self.env,
                                                   timeout, limit, RAW_LIMIT)
        entry["exit"] = status
        entry["stdout_sha256"] = digest(data)
        entry["stderr_sha256"] = digest(diagnostic)
        if status != 0:
            code = diagnostic.strip()
            if re.fullmatch(rb"(?:g18|anime)_[a-z0-9_]{1,90}",code):
                entry["native_code"] = code.decode("ascii")
            raise Fault("native-stage-failed", 4)
        return data, diagnostic

    def py(self, stage, key, relative, *args, **kwargs):
        return self.call(stage, key, sys.executable, "-B", safe_source(self.repos[key], relative), *args, **kwargs)[0]


def png(image):
    out = BytesIO()
    image.save(out, format="PNG", compress_level=6)
    return out.getvalue()


def image(data, size, mode="RGBA"):
    with Image.open(BytesIO(data), formats=("PNG",)) as im:
        require(im.size == size and (mode is None or im.mode == mode), "fixture-image-shape")
        return im.copy()


def source_art(source):
    """Generate only pre-B artwork/region requests for the actual Bunko CLIs."""
    groups = {
        "skin": ((216,149,131), (245,182,148), (251,232,199)),
        "hair": ((42,32,55), (55,44,72), (103,70,101)),
        "uniform": ((41,52,75), (69,81,108), (215,206,184)),
        "line": ((126,54,57),)*3,
    }
    atlas = Image.new("RGBA", (120, 160))
    brush = ImageDraw.Draw(atlas)
    regions = {}
    for j, (name, colors) in enumerate(groups.items()):
        for i, color in enumerate(colors):
            brush.rectangle((40*i, 40*j, 40*i+39, 40*j+39), fill=(*color, 255))
        regions[name] = [0, 40*j, 120, 40*j+40]
    save(source/"atlas.png", png(atlas))
    save(source/"regions.json", wire(regions))

    body = Image.new("RGBA", SIZE)
    brush = ImageDraw.Draw(body)
    def poly(points, rgb):
        brush.polygon([(a*4, b*4) for a, b in points], fill=(*rgb, 255))
    poly(((70,149),(68,101),(54,66),(57,42),(66,34),(92,28),(115,39),
          (128,63),(126,105),(136,150),(107,162),(80,159)), (42,32,55))
    poly(((51,180),(60,127),(77,112),(88,111),(104,110),(124,119),(138,137),(147,180)), (41,52,75))
    poly(((64,129),(81,116),(87,113),(102,113),(122,122),(132,138),(144,180),(61,180)), (69,81,108))
    poly(((86,101),(107,101),(108,122),(97,133),(84,121)), (204,137,118))
    poly(((73,62),(110,54),(119,69),(119,89),(109,101),(97,110),(84,108),(73,97),(68,82)), (245,182,148))
    poly(((112,72),(119,69),(119,89),(109,101),(97,110),(89,109),(107,95)), (216,149,131))
    poly(((55,63),(57,42),(76,31),(94,29),(115,41),(126,63),(119,81),
          (110,61),(102,51),(102,60),(81,68),(83,58),(69,73),(67,99),(60,95)), (55,44,72))
    poly(((62,48),(80,37),(95,35),(109,42),(118,58),(102,47),(87,46),(74,55)), (103,70,101))
    poly(((77,120),(90,120),(96,134),(102,120),(112,117),(122,123),(108,145),(96,137),(84,146),(71,127)),
         (215,206,184))
    poly(((92,135),(96,131),(101,137),(102,157),(96,162),(90,157)), (133,58,71))
    save(source/BODY, png(body))
    for i, key in enumerate(EYES):
        im = Image.new("RGBA", (172,52))
        tech = ImageDraw.Draw(im)
        for left in (4, 96):
            if i < 2:
                tech.ellipse((left,8+12*i,left+60,40), fill=(251,232,199,255), outline=(73,43,56,255), width=4)
                tech.ellipse((left+28,12+12*i,left+48,36), fill=(88,62,55,255))
            else:
                tech.arc((left,16,left+56,40), 10, 170, fill=(73,43,56,255), width=8)
        save(source/EYE_REFS[key], png(im))
    for i,key in enumerate(MOUTHS):
        im = Image.new("RGBA", (96,52))
        tech = ImageDraw.Draw(im)
        if not i:
            tech.arc((24,4,72,32), 10, 170, fill=(126,54,57,255), width=4)
        else:
            tech.ellipse((28,24-8*i,68+4*i,28+8*i), fill=(125,51,66,255))
            tech.ellipse((40,28,68,28+4*i), fill=(223,127,117,255))
        save(source/MOUTH_REFS[key], png(im))
    save(source/"puppet_input.json", wire({"schema_version":"1.0", "character_id":"iris",
         "canvas_size":list(SIZE), "height_cm":156.0, "head_pivot_xy":[384,280],
         "eye_roi":[296,280,468,332], "mouth_roi":[336,360,432,412],
         "body_base_rgba":BODY, "eye_layers":EYE_REFS, "mouth_layers":MOUTH_REFS}))


COMFY_CHECK = """import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { importCsrecipeJson } from __CODEC__;
import { compileWorkspaceAst } from __COMPILER__;
import { findBunkoDualKeyframeMotion } from __BUNKO__;
import { firstLastNode, videoTile } from __MOTION__;
import { encodeBunkoKeyframeCspack } from __PACK__;
import { decodeCspackRecipes } from __UNPACK__;
const [inputs, bunkoIris, result] = process.argv.slice(2);
const read = p => fs.readFileSync(p, "utf8");
const legacy = importCsrecipeJson(read(bunkoIris));
const legacyCompile = compileWorkspaceAst(legacy.workspace);
assert(legacy.workspace.gateMode === "review_first" && legacyCompile.ok);
const oldNodes = Object.values(legacyCompile.comfyPrompt);
assert.equal(oldNodes.filter(x=>x.class_type==="KSampler").length,1);
const oldVae = oldNodes.find(n => n.class_type === "VAEDecodeTiled");
assert.equal(oldVae.inputs.tile_size,512);
assert.equal(oldVae.inputs.overlap,64);
const recipe = read(path.join(inputs,"k1k2.csrecipe.json"));
const { workspace } = importCsrecipeJson(recipe);
const binding = findBunkoDualKeyframeMotion(workspace);
assert(binding && workspace.gateMode==="review_first");
const chosen = binding.params;
for (const [k,v] of Object.entries({sourceImagePath:"k1.png",endImagePath:"k2.png",
    stageDepthGuidePath:"stage_depth.png",stageLineartGuidePath:"stage_lineart.png",fps:24,frameCount:33}))
   assert.equal(chosen[k],v);
const blocked = compileWorkspaceAst(workspace,{vramGb:8});
assert(!blocked.ok && blocked.diagnostics.some(d=>d.severity==="BLOCK" && d.code==="E_VIDEO_TIER_FRAME_RES_EXCEEDED"));
const high = compileWorkspaceAst(workspace,{vramGb:24});
assert(high.ok && !high.diagnostics.some(d=>d.severity==="BLOCK"));
const nodes = Object.values(high.comfyPrompt);
assert.equal(nodes.filter(n=>n.class_type===firstLastNode).length,1);
assert.equal(nodes.filter(n=>n.class_type==="KSampler").length,1);
for (const [k,v] of Object.entries(videoTile)) assert.equal(nodes.find(n=>n.class_type==="VAEDecodeTiled").inputs[k],v);
for (const [k,v] of Object.entries({tile_size:512,overlap:64,temporal_size:64,temporal_overlap:8}))
  assert.equal(nodes.find(n=>n.class_type==="VAEDecodeTiled").inputs[k],v);
const packed = encodeBunkoKeyframeCspack(recipe);
const decoded = decodeCspackRecipes(packed.bytes);
assert.equal(decoded.sha256,packed.sha256);
assert.equal(decoded.recipes.length,1);
assert.equal(decoded.recipes[0].workspace.gateMode,"review_first");
assert.deepEqual(findBunkoDualKeyframeMotion(decoded.recipes[0].workspace).params,chosen);
fs.writeFileSync(result,packed.bytes,{flag:"wx"});
console.log(JSON.stringify({iris_imported:true,k1k2_review_first:true,vram_8_blocked:true,
    vram_24_manifest_only:true,submission:false,cspack_sha256:packed.sha256}));
"""
ESBUILD = """import {createRequire} from "node:module";
import path from "node:path";
const [root,src,out] = process.argv.slice(1);
const require=createRequire(path.join(root,"package.json"));
await require("esbuild").build({entryPoints:[src],outfile:out,bundle:true,format:"esm",
  logLevel:"silent",platform:"node",target:"node22"});
"""
DAG_PLAN = """import json
from pathlib import Path
import sys
root, file = map(Path, sys.argv[1:])
sys.path.insert(0, str(root.parent))
from scripts import universe_core
if Path(universe_core.__file__).resolve() != root / "universe_core.py":
    raise RuntimeError("flow-dag-module-origin")
doc=json.loads(file.read_bytes())
plan=universe_core.plan_universe(doc)
cut=doc["cuts"][0]
if plan.duration_frames != 288 or list(plan.dirty_ids) != [cut["cut_id"]] or len(plan.jobs) != 1:
    raise RuntimeError("flow-dag-clock-or-dirtyset")
if plan.jobs[0].cut.recipe() != cut["recipe"] or dict(plan.jobs[0].cut.assets) != cut["assets"]:
    raise RuntimeError("flow-dag-lost-wire-or-fingerprint")
print(json.dumps({"duration_frames":plan.duration_frames,"dirty_ids":plan.dirty_ids,
                  "render_key":plan.jobs[0].render_key,"timing_sha256":doc["cuts"][0]["assets"]["timing"]}))
"""


def check_iris(bunko, result):
    legacy = raw(bunko/"iris.csrecipe.json", 3352)
    require(len(legacy) == 3352 and digest(legacy) == IRIS_SHA, "legacy-iris-byte-drift")
    report = obj(result, ("bytes", "sha256"))
    require(report == {"bytes": 3352, "sha256": IRIS_SHA}, "legacy-iris-producer-receipt")
    return report


def strict_pcm(data, channels):
    try:
        with wave.open(BytesIO(data), "rb") as h:
            require((h.getnchannels(), h.getsampwidth(), h.getframerate(), h.getnframes(), h.getcomptype())
                    == (channels, 2, RATE, SAMPLES, "NONE"), "canonical-pcm-clock")
            pcm = h.readframes(SAMPLES)
            require(len(pcm) == SAMPLES*channels*2, "canonical-pcm-truncated")
    except (EOFError, wave.Error):
        raise Fault("canonical-pcm-invalid") from None
    return pcm


def muse_check(muse, recorded):
    reported = obj(raw(muse/"audio_evidence.json", 32 * 1024))
    require(reported == obj(recorded), "muse-producer-stdout-vs-marker")
    require(type(reported.get("synthetic")) is bool and reported["synthetic"] and
            (reported.get("fps"), reported.get("sample_rate_hz"), reported.get("picture_frames"), reported.get("sample_frames"))
            == (FPS, RATE, FRAMES, SAMPLES), "muse-clip-clock")
    codes = reported.get("exit_codes")
    require(type(codes) is dict and set(codes) == {"ingest-audio", "mix-dialogue"} and
            all(type(k) is int and k == 0 for k in codes.values()), "muse-inner-cli-exits")
    require(reported.get("speech_windows_24fps") == {"iris":[[8,22],[108,139]], "twin":[[28,43],[205,232]]},
            "muse-voice-intervals")
    hashes = reported.get("sha256")
    require(type(hashes) is dict and set(hashes) == set(MUSE_PAYLOAD)
            and all(hashes[p] == digest(raw(muse/p)) for p in MUSE_PAYLOAD), "muse-marker-byte-drift")
    timing = obj(raw(muse/C, 64 * 1024))
    require(timing.get("fps") == FPS and timing.get("duration_sec") == 12 and
            type(timing.get("bpm")) in (int,float) and abs(timing["bpm"]-128) <= 1, "muse-timing-clip")
    marks = timing.get("section_markers")
    require(type(marks) is list and len(marks) == 3 and all(
        type(m) is dict and type(m.get("sec")) in (int,float) and math.isfinite(m["sec"])
        and abs(m["sec"]-target) <= .050 and m.get("frame_24fps") == math.floor(m["sec"]*FPS + .5)
        for m,target in zip(marks,(0.,4.125,8.255),strict=True)), "muse-section-timing")
    duck = reported.get("duck_plateau_db")
    require(type(duck) in (int,float) and -9 <= duck <= -6, "muse-duck-plateau")
    master = raw(muse/WAV)
    pcm = strict_pcm(master,2)
    return timing, {"source_wav_sha256":digest(master), "source_pcm16_sha256":digest(pcm),
                    "sample_rate_hz":RATE,"sample_frames":SAMPLES,
                    "muse_reported_duck_plateau_db":duck}


def keyframe_checks(run, node, inputs, checks):
    bunko, flow = inputs/"bunko", inputs/"flow"
    rails = checks/"rails"
    rails.mkdir(mode=0o700)
    bg = image(raw(flow/"background.png"),SIZE).convert("RGBA")
    body = image(raw(bunko/BODY),SIZE)
    for name, dx, eye, mouth in (("k1.png",0,"open","closed"),("k2.png",36,"half","open_a_o")):
        composite, actor = bg.copy(), body.copy()
        actor.alpha_composite(image(raw(bunko/EYE_REFS[eye]),(172,52)),(296,280))
        actor.alpha_composite(image(raw(bunko/MOUTH_REFS[mouth]),(96,52)),(336,360))
        if dx:
            ImageDraw.Draw(actor).polygon(((423,464),(458,389),(489,361),(498,375),(475,420),(451,487)),
                                         fill=(245,182,148,255))
        composite.alpha_composite(actor,(dx,0))
        save(rails/name,png(composite))
    for k in ("stage_depth.png","stage_lineart.png"):
        save(rails/k,raw(flow/k))
    recipe = rails/"k1k2.csrecipe.json"
    run.py("bunko-k1k2","bunko","skills/bunko-illustrate/scripts/dual_keyframe_cli.py",
           "--asset-root",rails,"--shot-id",CUT,"--k1","k1.png","--k2","k2.png","--depth","stage_depth.png",
           "--lineart","stage_lineart.png","--frame-count","33","--fps","24",
           "--motion-prompt","Keep clubroom lighting continuous","--out",recipe)
    imports = {
        "__CODEC__":"src/compiler/csrecipe-codec.ts", "__COMPILER__":"src/compiler/compile.ts",
        "__BUNKO__":"src/compiler/bunko-dual-keyframes.ts", "__MOTION__":"src/compiler/motion.ts",
        "__PACK__":"src/host/bunko-keyframe-cspack.ts", "__UNPACK__":"src/host/cspack-decoder.ts",
    }
    comfy = run.repos["comfy"]
    source = COMFY_CHECK
    for token,p in imports.items():
        source = source.replace(token,json.dumps(str(safe_source(comfy,p))))
    script, bundle = checks/"g18_k1k2.ts", checks/"g18_k1k2.mjs"
    save(script,source.encode())
    run.call("comfy-keyframe-bundle","comfy",node,"--input-type=module","--eval",ESBUILD,
             comfy,script,bundle)
    result_file = checks/"k1k2.cspack.zip"
    output, _ = run.call("comfy-real-iris-keyframes","comfy",node,bundle,rails,
                         bunko/"iris.csrecipe.json",result_file)
    result = obj(output, ("iris_imported","k1k2_review_first","vram_8_blocked","vram_24_manifest_only",
                          "submission","cspack_sha256"))
    require(all(result[k] is True for k in ("iris_imported","k1k2_review_first","vram_8_blocked",
                                            "vram_24_manifest_only"))
            and result["submission"] is False and result["cspack_sha256"] == digest(raw(result_file,2*1024*1024)),
            "comfy-keyframe-witness")
    return result | {"recipe_sha256":digest(raw(recipe,128*1024)),
                     "k1_sha256":digest(raw(rails/"k1.png")), "k2_sha256":digest(raw(rails/"k2.png"))}


def validate_probe(report):
    streams, frames = report.get("streams"), report.get("frames")
    require(type(streams) is list and len(streams) == 2 and type(frames) is list and
            all(type(row) is dict for row in streams+frames), "mux-probe-shape")
    video,audio = streams
    require(tuple(video.get(k) for k in ("codec_type","codec_name","width","height","time_base","duration_ts"))
            == ("video","h264",*SIZE,"1/24000",FRAMES*1000), "mux-video-clock")
    require(tuple(audio.get(k) for k in ("codec_type","codec_name","channels","sample_rate","time_base"))
            == ("audio","aac",2,str(AAC_RATE),"1/48000"), "mux-aac-clock")
    require(all(frame.get("media_type") in ("video","audio") for frame in frames),"mux-unexpected-frame")
    v = [frame.get("pts") for frame in frames if frame["media_type"] == "video"]
    a = [frame.get("pts") for frame in frames if frame["media_type"] == "audio"]
    require(all(type(vv) is int for vv in v+a) and v == list(range(0,FRAMES*1000,1000)), "mux-picture-pts")
    expected = SAMPLES * AAC_RATE // RATE
    duration = audio.get("duration_ts")
    require(type(duration) is int and abs(duration-expected) <= 1024 and a and a[0] == 0
            and expected-1024 <= a[-1] <= expected and all(q-p==1024 for p,q in zip(a,a[1:])), "mux-sound-pts")
    return {"video_frames":len(v), "video_time_base":"1/24000", "video_pts_first":v[0], "video_pts_last":v[-1],
            "video_duration_ticks":video["duration_ts"], "audio_time_base":"1/48000","audio_pts_first":a[0],
            "audio_pts_last":a[-1], "audio_duration_ticks":duration, "aac_sample_rate_hz":AAC_RATE}


def aligned_audio_metrics(reference, decoded):
    expected = SAMPLES * AAC_RATE // RATE
    require(len(reference) == expected*8 and len(decoded)%8 == 0 and
            expected <= len(decoded)//8 <= expected+1024, "decoded-audio-length")
    original, muxed = (np.frombuffer(x[:expected*8], dtype="<f4").reshape(-1,2).astype("float64")
                       for x in (reference, decoded))
    require(np.isfinite(original).all() and np.isfinite(muxed).all(), "decoded-audio-nonfinite")
    a, b = original - original.mean(axis=0), muxed - muxed.mean(axis=0)
    power_a, power_b = np.sum(a*a, axis=0), np.sum(b*b, axis=0)
    require(np.all(power_a > 0) and np.all(power_b > 0), "decoded-audio-silent")
    similarities = np.sum(a*b, axis=0) / np.sqrt(power_a*power_b)
    require(np.all(similarities >= .99), "decoded-audio-reference-drift")
    span, hop = 1920, 480  # 40 ms at 48 kHz, sampled every 10 ms without re-alignment.
    window_starts = sorted(set(range(0, expected-span+1, hop)) | {expected-span})
    min_corr, max_gain, max_quiet = 1., 0., 0.
    for i in window_starts:
        x, y = original[i:i+span], muxed[i:i+span]
        rms_x, rms_y = np.sqrt(np.mean(x*x, axis=0)), np.sqrt(np.mean(y*y, axis=0))
        active = rms_x >= .003
        if np.any(~active):
            quiet = float(np.max(rms_y[~active]))
            max_quiet = max(max_quiet, quiet)
            require(quiet <= .004, "decoded-audio-local-quiet-noise")
        if np.any(active):
            gains = 20*np.log10(np.maximum(rms_y[active], 1e-12)/rms_x[active])
            xa, ya = x[:,active], y[:,active]
            xa, ya = xa-xa.mean(axis=0), ya-ya.mean(axis=0)
            power = np.sum(xa*xa, axis=0)*np.sum(ya*ya, axis=0)
            require(np.all(power > 0), "decoded-audio-local-silent")
            correlations = np.sum(xa*ya, axis=0)/np.sqrt(power)
            min_corr = min(min_corr, float(np.min(correlations)))
            max_gain = max(max_gain, float(np.max(np.abs(gains))))
            require(np.all(correlations >= .97), "decoded-audio-local-correlation")
            require(np.all(np.abs(gains) <= 1.), "decoded-audio-local-gain")
    return {"aac_correlation_per_channel":[float(k) for k in similarities],
            "aac_common_clock_frames":expected,"aac_decoded_frames":len(decoded)//8,
            "aac_local_window_ms":40,"aac_local_hop_ms":10,"aac_local_windows":len(window_starts),
            "aac_local_min_correlation":min_corr,"aac_local_max_abs_gain_db":max_gain,
            "aac_local_max_quiet_rms":max_quiet}


def verify_media(run, ffmpeg, ffprobe, inputs, output):
    movie = output/(CUT+".mp4")
    wav = inputs/"muse"/WAV
    report, _ = run.call("probe-native-streams","flow",ffprobe,"-v","error","-protocol_whitelist","file",
                         "-f","mov","-show_streams","-show_frames","-show_entries",
                         "stream=codec_type,codec_name,width,height,time_base,duration_ts,sample_rate,channels:"
                         "frame=media_type,pts","-of","json",movie)
    result = validate_probe(obj(report))
    route = ("-hide_banner","-nostdin","-v","error","-protocol_whitelist","file")
    decode = ("-map","0:a:0","-vn","-ac","2","-ar",str(AAC_RATE),"-f","f32le","pipe:1")
    ref,_ = run.call("resample-reference-wav","flow",ffmpeg,*route,"-f","wav","-i",wav,*decode)
    heard,_ = run.call("decode-actual-mux-aac","flow",ffmpeg,*route,"-f","mov","-i",movie,*decode)
    aligned = aligned_audio_metrics(ref, heard)
    _, diagnostic = run.call("measure-ebu-source-wav","flow",ffmpeg,"-hide_banner","-nostdin","-nostats",
                             "-v","info","-protocol_whitelist","file","-f","wav","-i",wav,
                             "-af","ebur128=peak=true","-f","null","-")
    final = diagnostic.decode("utf-8",errors="replace").rsplit("Summary:",1)[-1]
    l = re.search(r"Integrated loudness:\s+I:\s+(-?\d+(?:\.\d+)?) LUFS",final)
    p = re.search(r"True peak:\s+Peak:\s+(-?\d+(?:\.\d+)?) dBFS",final)
    require(l is not None and p is not None,"independent-ebu-report-missing")
    lufs,peak = float(l[1]),float(p[1])
    require(-15 <= lufs <= -13 and peak <= -1, "independent-ebu-failed")
    return result | aligned | {"source_integrated_lufs_ffmpeg":lufs,"source_true_peak_dbtp_ffmpeg":peak}


def verify_result(result, status, receipt_sha, captures):
    require(result.get("technical_status") == status and result.get("cut_id") == CUT
            and result.get("input_receipt_sha256") == receipt_sha
            and result.get("captures_sha256") == captures and result.get("sealed") is False
            and result.get("fps") == FPS and result.get("picture_frames") == FRAMES
            and result.get("pcm_sample_rate_hz") == RATE and result.get("pcm_sample_frames") == SAMPLES,
            "flow-receipt-or-clock")
    review = result.get("audio_visual_review")
    require(type(review) is dict and set(review) == {"first_complete_pass","second_complete_pass","mouth_sync",
            "light_wrap","blackboard_readability_two_seconds","ducking_pop","parallax_motion"}
            and set(review.values()) == {"staged_not_run"},"unobserved-native-status")


def execute(args):
    require(sys.platform == "linux" and os.geteuid() != 0, "canonical-runner-needs-unprivileged-linux", 5)
    os.umask(0o077)
    tools = {name: shutil.which(name) for name in ("git","node","ffmpeg","ffprobe")}
    require(all(tools.values()), "canonical-runner-tool-missing", 5)
    parent, pin_file, work = args.checkout_root, args.pins, args.out
    require(parent.is_absolute() and parent.resolve(strict=True) == parent and parent.is_dir(),
            "checkout-root-not-canonical")
    require(work.is_absolute() and work.parent.resolve(strict=True) == work.parent
            and work == work.resolve() and not work.is_relative_to(parent) and not parent.is_relative_to(work)
            and not work.exists(), "output-root-not-new-external")
    pins = expected_pin_file(raw(pin_file,8192))
    repos = {k:checkout(tools["git"],parent,k,v) for k,v in pins.items()}
    require(Path(__file__).resolve(strict=True) == safe_source(repos["flow"],"scripts/prepare_g18_cut.py"),
            "driver-not-in-pinned-flow-head")
    work.mkdir(mode=0o700)
    require(stat.S_IMODE(work.lstat().st_mode) == 0o700 and work.stat().st_uid == os.geteuid(),
            "output-root-not-owner-only")
    run = Runner(work,repos)
    try:
        report = perform(run, tools, pins)
        run.stage = "recheck-pinned-checkouts"
        for k,v in pins.items():
            checkout(tools["git"],parent,k,v)
        save(work/"g18_driver_evidence.json",wire(report))
    except (Fault,OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as e:
        failure = {"cut_id":CUT,"state":"candidate_failed","stage":run.stage,
                   "code":str(e) if isinstance(e,Fault) else type(e).__name__,"executions":run.events,
                   "native_listening_and_viewing_state":"staged_not_run","sealed":False}
        # Preserve the owned scratch and diagnostic on failure. Do not retry publication blindly.
        try:
            save(work/"g18_driver_failed.json",wire(failure))
        except OSError:
            pass
        raise
    return report


def perform(run, tools, pins):
    root = run.work
    inputs, source, checks, output = (root/p for p in ("inputs","source","checks","rendered"))
    for p in (inputs,source,checks):
        p.mkdir(mode=0o700)
    flow_cli = "skills/flow-director/scripts/g18_cut_acceptance.py"
    bunko_cli = "skills/bunko-illustrate/scripts/"
    bunko, comfy, muse, flow = (inputs/k for k in ("bunko","comfy","muse","flow"))
    record = run.py("muse-audio","muse","scripts/produce_g18_audio_evidence.py",
                    "--out-dir",muse,"--primary-id","iris","--secondary-id","twin")
    timing, audio = muse_check(muse,record)
    plate = obj(run.py("flow-plates","flow",flow_cli,"plates","--out",flow),
                ("status","sha256"))
    require(plate["status"] == "plates_published" and plate["sha256"] ==
            {name:digest(raw(flow/name)) for name in FLOW_FILES},"flow-plates-receipt")
    source_art(source)
    run.py("bunko-puppet","bunko",bunko_cli+"puppet_pack_cli.py","--manifest",source/"puppet_input.json",
           "--asset-root",source,"--out-dir",bunko)
    run.py("bunko-cel","bunko",bunko_cli+"cel_style_cli.py","cel-profile","--reference",source/"atlas.png",
           "--regions",source/"regions.json","--profile-id",CUT,"--out",bunko/A)
    quantized = obj(run.py("bunko-quantize","bunko",bunko_cli+"cel_style_cli.py","cel-quantize",
                           "--reference",source/"atlas.png","--profile",bunko/A,"--out",checks/"quantized.png"),
                    ("max_quantized_delta_e2000",))
    delta = quantized["max_quantized_delta_e2000"]
    require(type(delta) in (int,float) and 0 <= delta <= 3.5,"bunko-quantizer-delta")
    image(raw(checks/"quantized.png"),(120,160),None)
    iris = check_iris(bunko,run.py("bunko-legacy-iris","bunko","scripts/produce_g18_iris_evidence.py",
                                   "--out",bunko/"iris.csrecipe.json"))
    run.call("comfy-psd","comfy",tools["node"],safe_source(run.repos["comfy"],"scripts/g18-psd-bridge.mjs"),
             bunko/B,bunko/A,flow/"background.png",flow/"foreground.png",comfy,timeout=180)
    k = keyframe_checks(run,tools["node"],inputs,checks)
    contents = capture_set(inputs)
    envelope = receipt(pins,contents,run.events)
    freeze = wire(envelope)
    receipt_path = inputs/"g18_input_receipt.json"
    save(receipt_path,freeze)
    receipt_sha = digest(raw(receipt_path,64*1024))
    require(receipt_sha == digest(freeze),"receipt-readback-drift")
    def accepted(verb, *more, timeout=150):
        return obj(run.py("flow-"+verb,"flow",flow_cli,verb,"--inputs",inputs,
                          "--receipt-sha256",receipt_sha,*more,timeout=timeout))
    audit = accepted("audit")
    verify_result(audit,"input_audit_pass",receipt_sha,contents)
    require(audit.get("upstream") == envelope["upstream"],"flow-audit-upstream-drift")

    # A second real, non-rendering consumer of the same validated timing wire and digests.
    assets = {k:contents[p] for k,p in (("style","bunko/"+A),("puppet","comfy/"+B),("timing","muse/"+C),
             ("dialogue","muse/"+D),("master","muse/"+WAV),("psd","comfy/"+CUT+".psd"))}
    plan = {"schema_version":"1.0","episode_id":"g18_single","fps":FPS,
            "engine_revision":digest(pins["flow"].encode()),"cuts":[{"cut_id":CUT,"tier":"tier1_25d_puppet",
            "duration_frames":FRAMES,"depends_on":{},"assets":assets,"recipe":{"timing":timing}}]}
    plan_source = checks/"g18_single_universe.json"
    save(plan_source,wire(plan))
    flow_core = safe_source(run.repos["flow"],"skills/flow-director/scripts/universe_core.py").parent
    proof = obj(run.call("flow-real-timing-dag","flow",sys.executable,"-I","-B","-c",DAG_PLAN,
                         flow_core,plan_source)[0],("duration_frames","dirty_ids","render_key","timing_sha256"))
    require(proof["duration_frames"] == FRAMES and proof["dirty_ids"] == [CUT]
            and proof["timing_sha256"] == assets["timing"] and type(proof["render_key"]) is str
            and SHA64.fullmatch(proof["render_key"]),"flow-dag-not-proven")

    rendered = accepted("render","--out",output,timeout=840)
    verify_result(rendered,"render_mux_probe_pass",receipt_sha,contents)
    require(rendered.get("upstream") == envelope["upstream"],"flow-render-upstream-drift")
    expected_out = {"g18_cut_evidence.json",CUT+".mp4","dialogue.ass","dialogue.vtt"}
    require({p.name for p in output.iterdir()} == expected_out
            and obj(raw(output/"g18_cut_evidence.json",128*1024)) == rendered,"render-receipt-drift")
    products = {name:digest(raw(output/name)) for name in expected_out-{"g18_cut_evidence.json"}}
    require(rendered.get("products_sha256") == products and products["dialogue.ass"] == contents["muse/"+ASS]
            and products["dialogue.vtt"] == contents["muse/"+VTT] and audio["source_wav_sha256"] == contents["muse/"+WAV],
            "render-products-not-exact")
    media = verify_media(run,tools["ffmpeg"],tools["ffprobe"],inputs,output)
    require(raw(receipt_path,64*1024) == freeze and capture_set(inputs, has_receipt=True) == contents,
            "replay-archive-input-drift")
    return {"schema_version":"1.0","cut_id":CUT,"synthetic_only":True,"machine_status":"measured_canonical_cut",
            "receipt_sha256":receipt_sha,"upstream":audit["upstream"],"captures":contents,"products":products,
            "flow_evidence_sha256":digest(raw(output/"g18_cut_evidence.json",128*1024)),"flow_dag":proof,
            "iris":iris,"bunko_cel_delta_e2000":delta,"keyframes_and_cspack":k,"audio":audio,"mux":media,
            "executions":run.events,"native_listening_and_viewing_state":"staged_not_run","sealed":False}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--checkout-root",required=True,type=Path,help="Absolute folder of four clean audited checkouts")
    p.add_argument("--pins",required=True,type=Path,help="Absolute closed JSON of bunko/comfy/muse/flow candidate SHAs")
    p.add_argument("--out",required=True,type=Path,help="New absolute owner-only scratch tree outside source")
    try:
        report = execute(p.parse_args())
    except Fault as e:
        print(f"g18-driver: {e}",file=sys.stderr)
        return e.status
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as e:
        print(f"g18-driver: {type(e).__name__}",file=sys.stderr)
        return 6
    print(wire(report).decode("ascii"),end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
