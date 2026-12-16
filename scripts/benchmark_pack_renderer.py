#!/usr/bin/env python3
"""Same-runner, real Chromium/CDP -> FFmpeg comparison of the public Flow G1 pack.

This is an evidence probe, not a substitute for the portable correctness gate.
The deterministic synthetic fixture and render timing boundary are fixed before
measurement. No screenshots, media, paths, or subprocess diagnostics are logged.
"""
from __future__ import annotations

from fractions import Fraction
import hashlib
from importlib.metadata import version
import json
import math
import os
from pathlib import Path
import platform
import re
import shutil
import statistics
import subprocess
import sys
import tarfile
import tempfile
import time

PROJECT = Path(__file__).resolve().parents[1]
REPOSITORY = "KatouAkane/flow-video-director-dot"
BRANCH = "dot/g4-flow-f0"
WORKFLOW = "Dot Gate (flow-video-director)"
G1 = "d464eac866cca350fe646578b4fe75d4899c15d3"
SKILL = Path("skills/flow-director")
CLI = SKILL / "scripts/director_cli.py"
FIXTURE = {"pack": "pack_02_product_launch", "aspect_ratio": "16:9", "width": 1280,
           "height": 720, "fps": 60, "start_frame": 120, "frames": 60}
CORRECTNESS_CASES = ({**FIXTURE, "aspect_ratio": "9:16", "width": 180, "height": 320,
                      "fps": 50, "frames": 4},
                     {**FIXTURE, "aspect_ratio": "1:1", "width": 192, "height": 192,
                      "fps": 50, "frames": 4})
PAIRS = 3
TARGET_PERCENT = 35
OUTPUT = "FLOW_G4_PACK_BENCHMARK "
CODECS = {"libx264": "h264", "h264_nvenc": "h264", "hevc_nvenc": "hevc"}


class EvidenceUnavailable(RuntimeError):
    pass


class BrokenEvidence(RuntimeError):
    pass


def _run(args, *, cwd=PROJECT, env=None, timeout=30):
    return subprocess.run(args, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=timeout, shell=False)


def _git(*args):
    return _run(["git", *args], env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}, timeout=60)


def _checked(proc, label):
    if proc.returncode:
        raise BrokenEvidence(f"{label} exit {proc.returncode}")
    return proc.stdout


def _read_allowed_ci():
    # Read only the single pinned public commit in the existing authorized gate.
    # Never auto-fetch on desktop, other workflows/refs, forks, or rewritten remotes.
    env = os.environ
    if (env.get("GITHUB_ACTIONS") != "true"
            or env.get("GITHUB_REPOSITORY", "").lower() != REPOSITORY.lower()
            or env.get("GITHUB_SERVER_URL") != "https://github.com"
            or env.get("GITHUB_WORKFLOW") != WORKFLOW
            or env.get("GITHUB_EVENT_NAME") not in {"push", "pull_request", "workflow_dispatch"}
            or (env.get("GITHUB_HEAD_REF") or env.get("GITHUB_REF_NAME")) != BRANCH
            or not env.get("GITHUB_WORKSPACE")
            or Path(env["GITHUB_WORKSPACE"]).resolve() != PROJECT):
        return False
    if env["GITHUB_EVENT_NAME"] == "pull_request":
        if not env.get("GITHUB_EVENT_PATH"):
            return False
        try:
            event = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
            head = event["pull_request"]["head"]
            if head["repo"]["full_name"].lower() != REPOSITORY.lower() or head["ref"] != BRANCH:
                return False
        except (OSError, TypeError, ValueError, KeyError, AttributeError):
            return False
    result = _git("remote", "get-url", "--all", "origin")
    origin = f"https://github.com/{REPOSITORY}".lower().encode("ascii")
    return result.returncode == 0 and result.stdout.strip().lower() in {origin, origin + b".git"}


def _archive_g1(target):
    if _git("cat-file", "-e", f"{G1}^{{commit}}").returncode:
        if not _read_allowed_ci():
            raise EvidenceUnavailable("pinned G1 object not already present in local checkout")
        _checked(_git("-c", "credential.helper=", "-c", "http.https://github.com/.extraheader=",
                      "fetch", "--no-tags", "--depth=1", "--no-recurse-submodules",
                      "--no-write-fetch-head", "origin", G1), "pinned public G1 fetch")
    if _checked(_git("rev-parse", "--verify", f"{G1}^{{commit}}"), "G1 identity").strip().decode("ascii") != G1:
        raise BrokenEvidence("unexpected G1 commit identity")
    archive = target.parent / "g1.tar"
    with archive.open("wb") as handle:
        proc = subprocess.run(["git", "archive", "--format=tar", G1], cwd=PROJECT,
                              stdin=subprocess.DEVNULL, stdout=handle, stderr=subprocess.PIPE,
                              timeout=45, shell=False)
        _checked(proc, "G1 archive")
    with tarfile.open(archive, "r:") as source:
        for member in source.getmembers():
            if not (member.isfile() or member.isdir()):
                raise BrokenEvidence("G1 archive contains non-regular data")
        source.extractall(target, filter="data")
    if not (target / CLI).is_file():
        raise BrokenEvidence("G1 archive missing real CLI")


def _system_binary(names):
    for name in names:
        if result := shutil.which(name):
            return str(Path(result).absolute())
    return None


def _version(tool, flag, env, cwd):
    data = _checked(_run([tool, flag], cwd=cwd, env=env), "tool version")
    first = data.decode("utf-8", "replace").splitlines()[0]
    return re.sub(r"[^A-Za-z0-9 ._()+-]", "", first)[:120]


_STARTUP_PROBE = """
import sys
import time
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1]) / "skills/flow-director"))
from scripts import pack_renderer
pack, start, fps = sys.argv[2:]
url = (pack_renderer.PACKS / pack / "index.html").as_uri() + f"?render=1&fps={fps}&frame={start}"
started = time.perf_counter_ns()
with pack_renderer.browser_transport(url) as cdp:
    if not pack_renderer.evaluate(cdp, "typeof window.__seekFrame === 'function'"):
        raise RuntimeError("local pack hook missing")
    ready_ms = (time.perf_counter_ns() - started) / 1e6
print(ready_ms)
"""


def _cdp_available(proc, role):
    if proc.returncode and any(line in proc.stderr for line in (
            b"Headless browser exited (", b"No DevToolsActivePort from local browser",
            b"Browser rejected CDP upgrade", b"Invalid CDP handshake")):
        raise EvidenceUnavailable(f"sandboxed Chromium/CDP startup unsuccessful ({role})")


def _startup(role, source, *, cwd, env):
    proc = _run([sys.executable, "-B", "-c", _STARTUP_PROBE, str(source), FIXTURE["pack"],
                 str(FIXTURE["start_frame"]), str(FIXTURE["fps"])], cwd=cwd, env=env, timeout=60)
    _cdp_available(proc, role)
    ready_ms = float(_checked(proc, f"{role} CDP startup"))
    if not math.isfinite(ready_ms) or ready_ms <= 0:
        raise BrokenEvidence(f"{role} invalid CDP startup measurement")
    return round(ready_ms, 3)


def _sample(role, source, output, *, cwd, env, ffmpeg, ffprobe, fixture=FIXTURE):
    options = [part for key, value in fixture.items()
               for part in ("--" + key.replace("_", "-"), str(value))]
    started = time.perf_counter_ns()
    proc = _run([sys.executable, "-B", str(source / CLI), "render-pack", *options,
                 "--out", str(output)], cwd=cwd, env=env, timeout=75)
    wall_ms = (time.perf_counter_ns() - started) / 1e6
    _cdp_available(proc, role)
    result = json.loads(_checked(proc, f"{role} render-pack"))
    inferred = result.get("codec")
    expected = {key: val for key, val in fixture.items() if key != "aspect_ratio"}
    if (inferred not in CODECS or any(result.get(key) != val for key, val in expected.items())
            or result.get("output") != str(output) or not output.is_file() or output.stat().st_size == 0):
        raise BrokenEvidence(f"{role} invalid CLI output")
    video = json.loads(_checked(_run([
        ffprobe, "-v", "error", "-count_frames", "-show_entries",
        "stream=codec_type,codec_name,width,height,avg_frame_rate,nb_read_frames",
        "-of", "json", str(output),
    ], cwd=cwd, env=env), f"{role} ffprobe"))["streams"]
    if (len(video) != 1 or video[0]["codec_type"] != "video"
            or video[0]["codec_name"] != CODECS[inferred]
            or video[0]["width"] != fixture["width"] or video[0]["height"] != fixture["height"]
            or Fraction(video[0]["avg_frame_rate"]) != fixture["fps"]
            or int(video[0]["nb_read_frames"]) != fixture["frames"]):
        raise BrokenEvidence(f"{role} invalid decoded MP4 stream")
    decoded = _checked(_run([
        ffmpeg, "-nostdin", "-v", "error", "-xerror", "-i", str(output), "-map", "0:v:0",
        "-fps_mode", "passthrough", "-c:v", "rawvideo", "-threads:v", "1", "-pix_fmt", "yuv420p",
        "-f", "hash", "-hash", "sha256", "-",
    ], cwd=cwd, env=env), f"{role} decoded ordered frame hash").decode("ascii").strip()
    if not re.fullmatch(r"SHA256=[a-f0-9]{64}", decoded):
        raise BrokenEvidence(f"{role} invalid decoded frame digest")
    with output.open("rb") as handle:
        mp4 = hashlib.file_digest(handle, "sha256").hexdigest()
    output.unlink()
    return {"wall_ms": wall_ms, "encoder": inferred, "codec": video[0]["codec_name"],
            "decoded_yuv420p_sha256": decoded.split("=")[1], "mp4_sha256": mp4}


def _distribution(samples):
    times = [sample["wall_ms"] for sample in samples]
    return {"samples_ms": [round(t, 3) for t in times], "median_ms": round(statistics.median(times), 3),
            "p95_ms_nearest_rank": round(sorted(times)[math.ceil(0.95 * len(times)) - 1], 3),
            "output_fingerprints": [{k: v for k, v in sample.items() if k != "wall_ms"}
                                    for sample in samples]}


def measure():
    browser = _system_binary(("google-chrome-stable", "google-chrome", "chromium", "chromium-browser",
                              "msedge", "chrome"))
    if not browser:
        raise EvidenceUnavailable("packaged Chromium executable not found")
    ffmpeg = _system_binary(("ffmpeg",))
    ffprobe = _system_binary(("ffprobe",))
    if not ffmpeg or not ffprobe:
        raise EvidenceUnavailable("FFmpeg and ffprobe executables are required")
    candidate = _checked(_git("rev-parse", "--verify", "HEAD^{commit}"), "candidate identity").strip().decode("ascii")
    if not re.fullmatch(r"[a-f0-9]{40}", candidate):
        raise BrokenEvidence("unrecognized candidate identity")
    if _checked(_git("status", "--porcelain", "--untracked-files=normal"), "candidate cleanliness").strip():
        raise EvidenceUnavailable("candidate worktree is not clean")
    with tempfile.TemporaryDirectory(prefix="flow_g4_pack_bench_") as temp:
        scratch = Path(temp).resolve()
        original = scratch / "g1"
        original.mkdir()
        _archive_g1(original)
        pack_tree = (SKILL / "packs" / FIXTURE["pack"]).as_posix()
        identities = [_checked(_git("rev-parse", "--verify", f"{ref}:{pack_tree}"), "fixture tree identity")
                      .strip().decode("ascii") for ref in (G1, candidate)]
        if not re.fullmatch(r"[a-f0-9]{40}", identities[0]) or identities[0] != identities[1]:
            raise BrokenEvidence("fixed synthetic pack assets are not identical")
        home = scratch / "home"
        home.mkdir()
        protected = os.pathsep.join(str(path) for path in (PROJECT, original))
        if local_roots := os.environ.get("FLOW_PROTECTED_ROOTS"):
            protected += os.pathsep + local_roots
        # Don't pass user/browser profiles or GitHub tokens through to Chrome/FFmpeg.
        env = {key: os.environ[key] for key in ("PATH", "OS", "SYSTEMROOT", "WINDIR", "LANG", "LC_ALL")
               if key in os.environ}
        env.update(HOME=str(home), USERPROFILE=str(home), TMPDIR=str(scratch), TMP=str(scratch),
                   TEMP=str(scratch), FLOW_PROTECTED_ROOTS=protected, FLOW_BROWSER_BIN=browser,
                   FLOW_FFMPEG_BIN=ffmpeg, PYTHONDONTWRITEBYTECODE="1")
        versions = {"browser": _version(browser, "--version", env, scratch),
                    "ffmpeg": _version(ffmpeg, "-version", env, scratch),
                    "ffprobe": _version(ffprobe, "-version", env, scratch),
                    "python": platform.python_version(), "numpy": version("numpy"), "pillow": version("pillow"),
                    "system": platform.system(),
                    "machine": platform.machine(), "logical_cpus": os.cpu_count()}
        roots = {"g1": original, "candidate": PROJECT}
        samples = {role: [] for role in roots}
        orders = []
        startup = {role: _startup(role, source, cwd=scratch, env=env) for role, source in roots.items()}
        warmup = {}
        warm_order = ("g1", "candidate")
        for index in range(-1, PAIRS):
            order = warm_order if index % 2 == 0 or index == -1 else tuple(reversed(warm_order))
            if index >= 0:
                orders.append(order)
            for role in order:
                item = _sample(role, roots[role], scratch / f"{role}.mp4", cwd=scratch, env=env,
                               ffmpeg=ffmpeg, ffprobe=ffprobe)
                if index >= 0:
                    samples[role].append(item)
                else:
                    warmup[role] = round(item["wall_ms"], 3)
        correctness = []
        for fixture in CORRECTNESS_CASES:
            item = _sample("candidate", PROJECT, scratch / "correctness.mp4", cwd=scratch,
                           env=env, ffmpeg=ffmpeg, ffprobe=ffprobe, fixture=fixture)
            correctness.append({**fixture, "codec": item["codec"], "encoder": item["encoder"],
                                "decoded_yuv420p_sha256": item["decoded_yuv420p_sha256"]})
    all_samples = samples["g1"] + samples["candidate"]
    same_codec = len({(s["encoder"], s["codec"]) for s in all_samples}) == 1
    same_pixels = len({s["decoded_yuv420p_sha256"] for s in all_samples}) == 1
    same_mp4 = len({s["mp4_sha256"] for s in all_samples}) == 1
    stable = {role: len({s["decoded_yuv420p_sha256"] for s in values}) == 1
              for role, values in samples.items()}
    old = statistics.median([s["wall_ms"] for s in samples["g1"]])
    new = statistics.median([s["wall_ms"] for s in samples["candidate"]])
    improvement = 100 * (old - new) / old if same_codec and same_pixels else None
    status = "measured" if improvement is not None else "not_comparable"
    if same_codec and stable["g1"] and not same_pixels:
        status = "output_mismatch"
    return {"status": status, "g1_commit": G1, "candidate_commit": candidate, "fixture": FIXTURE,
            "fixture_git_tree": identities[0], "environment": versions,
            "wall_boundary": "real render-pack CLI spawn through MP4 publication and normal exit",
            "standalone_cdp_startup_ms_to_pack_hook": startup,
            "warmups_per_role": 1, "warmup_cli_wall_ms": warmup, "measured_order": orders,
            "untimed_alternate_aspect_cases": correctness,
            "same_encoder_and_codec": same_codec, "same_decoded_frames": same_pixels, "same_mp4": same_mp4,
            "decoded_frames_repeatable": stable, "g1": _distribution(samples["g1"]),
            "candidate": _distribution(samples["candidate"]),
            "median_improvement_percent": None if improvement is None else round(improvement, 3),
            "v030_vision_percent": TARGET_PERCENT,
            "v030_vision_met": improvement is not None and improvement >= TARGET_PERCENT}


def main():
    try:
        report = measure()
    except EvidenceUnavailable as exc:
        report = {"status": "unverified", "reason": str(exc), "g1_commit": G1, "fixture": FIXTURE}
    except BrokenEvidence as exc:
        report = {"status": "invalid_evidence", "reason": str(exc), "g1_commit": G1, "fixture": FIXTURE}
    except (ArithmeticError, OSError, ValueError, TypeError, KeyError, IndexError, subprocess.TimeoutExpired,
            tarfile.TarError) as exc:
        # No paths, raw logs, signed URLs or env values in public CI diagnostics.
        report = {"status": "invalid_evidence", "error_type": type(exc).__name__, "g1_commit": G1}
    print(OUTPUT + json.dumps(report, sort_keys=True), flush=True)
    return int(report["status"] in {"invalid_evidence", "output_mismatch"})


if __name__ == "__main__":
    raise SystemExit(main())
