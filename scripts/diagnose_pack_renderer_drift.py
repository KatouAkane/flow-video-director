#!/usr/bin/env python3
"""Untimed, synthetic-only Flow pack capture/encoder drift witness.

The ordinary paired benchmark is unchanged. No images are written or reported;
only the software-encoder control writes two private, temporary MP4s.
"""
from __future__ import annotations

from contextlib import closing
from fractions import Fraction
import hashlib
import io
import json
import os
from pathlib import Path
import re
import signal
import statistics
import subprocess
import sys
import tempfile
import time

import benchmark_pack_renderer as bench

FIXTURE = bench.FIXTURE
TRIALS = 3
MARKER = "FLOW_G4_PACK_DRIFT_DIAGNOSTIC "
WIDTH, HEIGHT, FPS = (FIXTURE[key] for key in ("width", "height", "fps"))
FRAMES, START = (FIXTURE[key] for key in ("frames", "start_frame"))
MAX_PNG_BYTES = 4 * WIDTH * HEIGHT + 65536
ASPECT = FIXTURE["aspect_ratio"]
PACK = FIXTURE["pack"]
SELF = Path(__file__).resolve()
CASES = {
    "g1_unmodified": ("g1", "ordinary"),
    "candidate_unmodified": ("candidate", "ordinary"),
    "g1_with_paint_barrier": ("g1", "paint"),
}


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _ordered_digest(digests):
    return _digest(b"".join(bytes.fromhex(x) for x in digests))


def _record(png):
    from PIL import Image

    if len(png) > MAX_PNG_BYTES:
        raise bench.BrokenEvidence("capture exceeded the fixed diagnostic PNG bound")
    with Image.open(io.BytesIO(png), formats=("PNG",)) as image:
        if image.size != (WIDTH, HEIGHT):
            raise bench.BrokenEvidence("decoded capture geometry diverged")
        rgba = image.convert("RGBA")
        try:
            return {"png": _digest(png), "rgba": _digest(rgba.tobytes())}
        finally:
            rgba.close()


_PAINT = """
(async () => {
    document.documentElement.getBoundingClientRect();
    await new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)));
    return true;
})()
"""


class _PaintBarrier:
    """Diagnostic-only CDP forwarding; the production pack and browser flags stay identical."""

    def __init__(self, cdp, renderer):
        self.cdp = cdp
        self.renderer = renderer

    def call(self, method, params=None):
        if method == "Page.captureScreenshot":
            if self.renderer.evaluate(self.cdp, _PAINT) is not True:
                raise bench.BrokenEvidence("diagnostic paint callback did not complete")
        return self.cdp.call(method, params)


def _capture(renderer, *, paint=False):
    url = (renderer.PACKS / PACK / "index.html").as_uri() + f"?render=1&fps={FPS}&frame={START}"
    with renderer.browser_transport(url) as original:
        cdp = _PaintBarrier(original, renderer) if paint else original
        yield from renderer._captures(cdp, PACK, {"aspectRatio": ASPECT}, WIDTH, HEIGHT, FPS, START, FRAMES)


def _encode_twice(frames, ffmpeg, outputs):
    procs = []
    witnesses = []
    try:
        for output in outputs:
            cmd = [ffmpeg, "-hide_banner", "-nostdin", "-y", "-v", "error", "-xerror",
                   "-f", "image2pipe", "-framerate", str(FPS), "-c:v", "png", "-i", "pipe:0",
                   "-c:v", "libx264", "-pix_fmt", "yuv420p", str(output)]
            procs.append(subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                          stderr=subprocess.DEVNULL, shell=False))
        for png in frames:
            if len(witnesses) >= FRAMES:
                raise bench.BrokenEvidence("duplicate encoder control received excess frames")
            witnesses.append(_record(png))
            # Both receive identical bytes and frame order, with backpressure and no queue.
            for proc in procs:
                if proc.stdin.write(png) != len(png):
                    raise bench.BrokenEvidence("duplicate encoder pipe accepted a partial frame")
        for proc in procs:
            proc.stdin.close()
        if len(witnesses) != FRAMES:
            raise bench.BrokenEvidence("duplicate encoder control received too few frames")
        for proc in procs:
            if proc.wait(timeout=30):
                raise bench.BrokenEvidence("duplicate software encode failed")
        return witnesses
    finally:
        for proc in procs:
            if proc.poll() is None:
                proc.kill()
            if proc.stdin is not None and not proc.stdin.closed:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
            proc.wait(timeout=10)


def _video_probe(ffmpeg, ffprobe, filename):
    info = json.loads(bench._checked(bench._run([
        ffprobe, "-v", "error", "-select_streams", "v:0", "-show_streams", "-show_frames",
        "-show_entries", "stream=codec_name,width,height,avg_frame_rate,time_base,duration_ts:frame=best_effort_timestamp",
        "-of", "json", str(filename),
    ], cwd=Path.cwd()), "diagnostic ffprobe"))
    if len(info["streams"]) != 1 or len(info["frames"]) != FRAMES:
        raise bench.BrokenEvidence("duplicate MP4 has wrong stream or frame count")
    stream = info["streams"][0]
    if (stream["codec_name"], stream["width"], stream["height"], Fraction(stream["avg_frame_rate"])) != (
            "h264", WIDTH, HEIGHT, FPS):
        raise bench.BrokenEvidence("duplicate software video differs in codec or geometry")
    tb = Fraction(stream["time_base"])
    ticks = [int(frame["best_effort_timestamp"]) for frame in info["frames"]]
    pts = [(t - ticks[0]) * tb for t in ticks]
    expected = [Fraction(i, FPS) for i in range(FRAMES)]
    duration = int(stream["duration_ts"]) * tb
    if pts != expected or duration != Fraction(FRAMES, FPS):
        raise bench.BrokenEvidence("duplicate MP4 has unexpected ordered PTS or duration")
    data = bench._checked(bench._run([
        ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-i", str(filename), "-map", "0:v:0",
        "-fps_mode", "passthrough", "-c:v", "rawvideo", "-threads:v", "1", "-pix_fmt", "yuv420p",
        "-f", "framehash", "-hash", "sha256", "-",
    ], cwd=Path.cwd()), "diagnostic decoded SHA-256").decode("ascii")
    hashes = [line.rsplit(",", 1)[-1].strip() for line in data.splitlines() if line and not line.startswith("#")]
    if len(hashes) != FRAMES or any(not re.fullmatch(r"[a-f0-9]{64}", x) for x in hashes):
        raise bench.BrokenEvidence("duplicate software decoded framehash missing")
    with filename.open("rb") as file:
        mp4 = hashlib.file_digest(file, "sha256").hexdigest()
    return {"decoded": hashes, "mp4_sha256": mp4, "frame_count": FRAMES, "first_pts_s": str(ticks[0] * tb),
            "last_normalized_pts_s": str(pts[-1]), "duration_s": str(duration), "ordered_grid_exact": True}


def _worker(role, mode):
    where = Path.cwd().resolve()
    if (os.environ.get("FLOW_G4_DRIFT_INTERNAL") != "1" or where == bench.PROJECT
            or role not in {"g1", "candidate"} or mode not in {"ordinary", "paint", "duplicate"}):
        raise bench.BrokenEvidence("invalid isolated diagnostic worker")
    source = where / "g1" if role == "g1" else bench.PROJECT
    sys.path.insert(0, str(source / "skills" / "flow-director"))
    from scripts import pack_renderer as renderer

    if not Path(renderer.__file__).resolve().is_relative_to(source):
        raise bench.BrokenEvidence("diagnostic imported the wrong renderer")
    t0 = time.perf_counter_ns()
    if mode == "duplicate":
        ffmpeg = os.environ["FLOW_FFMPEG_BIN"]
        ffprobe = os.environ["FLOW_G4_DRIFT_FFPROBE"]
        with tempfile.TemporaryDirectory(prefix="encode_control_", dir=where) as tmp:
            outputs = (Path(tmp) / "A.mp4", Path(tmp) / "B.mp4")
            with closing(_capture(renderer)) as frames:
                samples = _encode_twice(frames, ffmpeg, outputs)
            pair = [_video_probe(ffmpeg, ffprobe, out) for out in outputs]
    else:
        with closing(_capture(renderer, paint=mode == "paint")) as frames:
            samples = [_record(png) for png in frames]
        pair = None
    if len(samples) != FRAMES:
        raise bench.BrokenEvidence("diagnostic raw frame count diverged")
    return {"samples": samples, "pair": pair, "diagnostic_wall_ms": (time.perf_counter_ns() - t0) / 1e6}


def _run_worker(role, mode, cwd, env):
    # A POSIX process group prevents orphan browser/FFmpeg processes on a diagnostic timeout.
    with subprocess.Popen([sys.executable, "-B", str(SELF), "_worker", role, mode], cwd=cwd, env=env,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          start_new_session=True, shell=False) as proc:
        try:
            out, err = proc.communicate(timeout=105)
        except subprocess.TimeoutExpired as exc:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.communicate()
            raise bench.BrokenEvidence(f"{role} {mode} diagnostic timeout") from exc
    result = subprocess.CompletedProcess((), proc.returncode, out, err)
    bench._cdp_available(result, f"{role} {mode}")
    return json.loads(bench._checked(result, f"{role} {mode} diagnostic worker"))


def _differences(ref, next_):
    if len(ref) != FRAMES or len(next_) != FRAMES:
        raise bench.BrokenEvidence("diagnostic digest arrays have different lengths")
    return [START + i for i, (a, b) in enumerate(zip(ref, next_)) if a != b]


def _aggregate(trials):
    report = {}
    for field in ("png", "rgba"):
        groups = [[f[field] for f in trial["samples"]] for trial in trials]
        changes = [_differences(groups[0], g) for g in groups[1:]]
        report[field] = {"repeatable": not any(changes), "ordered_sha256": [_ordered_digest(g) for g in groups],
                         "mismatched_counts_vs_first": [len(x) for x in changes],
                         "first_mismatched_frame_vs_first": [x[0] if x else None for x in changes]}
    ms = [trial["diagnostic_wall_ms"] for trial in trials]
    report["wall_ms_not_performance"] = {"trials": [round(x, 3) for x in ms],
                                         "median": round(statistics.median(ms), 3),
                                         "tail_max_of_three": round(max(ms), 3)}
    return report


def _last_report(trials, duplicate):
    states = {case: _aggregate(values) for case, values in trials.items()}
    g1 = states["g1_unmodified"]["rgba"]["repeatable"]
    candidate = states["candidate_unmodified"]["rgba"]["repeatable"]
    barrier = states["g1_with_paint_barrier"]["rgba"]["repeatable"]
    a, b = duplicate["pair"]
    differences = _differences(a["decoded"], b["decoded"])
    arm_a = [s["rgba"] for s in trials["g1_unmodified"][0]["samples"]]
    arm_b = [s["rgba"] for s in trials["candidate_unmodified"][0]["samples"]]
    if any(not result for result in (g1, candidate)):
        observation = "raw_capture_drift_observed"
        if not g1 and barrier:
            observation = "g1_raw_drift_not_observed_with_diagnostic_paint_barrier"
    else:
        observation = "raw_repeat_drift_not_reproduced"
    cross_arm = _differences(arm_a, arm_b)
    return {"cases": states, "observation": observation, "hypothesis_not_proof": True,
            "first_raw_arm_pair_mismatched_count": len(cross_arm),
            "first_raw_arm_pair_first_mismatch": cross_arm[0] if cross_arm else None,
            "equal_input_two_real_libx264_encodes": {
                "ordered_input_rgba_sha256": _ordered_digest(s["rgba"] for s in duplicate["samples"]),
                "ordered_input_png_sha256": _ordered_digest(s["png"] for s in duplicate["samples"]),
                "decoded_frame_identity": not differences,
                "mismatched_decoded_frames": len(differences),
                "first_mismatched_decoded_frame": differences[0] if differences else None,
                "ordered_decoded_sha256": [_ordered_digest(v["decoded"]) for v in (a, b)],
                "mp4_bytes_identical": a["mp4_sha256"] == b["mp4_sha256"],
                "video_metadata": [{k: v for k, v in video.items() if k != "decoded"} for video in (a, b)],
            }}


def diagnostic():
    if os.name != "posix":
        raise bench.EvidenceUnavailable("diagnostic requires an isolated POSIX worker group")
    browser = bench._system_binary(("google-chrome-stable", "google-chrome", "chromium", "chromium-browser",
                                    "msedge", "chrome"))
    ffmpeg, ffprobe = (bench._system_binary((name,)) for name in ("ffmpeg", "ffprobe"))
    if not (browser and ffmpeg and ffprobe):
        raise bench.EvidenceUnavailable("packaged Chromium, FFmpeg and ffprobe required")
    candidate = bench._checked(bench._git("rev-parse", "--verify", "HEAD^{commit}"),
                               "diagnostic candidate identity").strip().decode("ascii")
    if not re.fullmatch(r"[a-f0-9]{40}", candidate):
        raise bench.BrokenEvidence("invalid diagnostic candidate identity")
    if bench._checked(bench._git("status", "--porcelain", "--untracked-files=normal"),
                      "diagnostic candidate cleanliness").strip():
        raise bench.EvidenceUnavailable("diagnostic requires a clean candidate worktree")
    with tempfile.TemporaryDirectory(prefix="flow_g4_raw_drift_") as tmp:
        cwd = Path(tmp).resolve()
        original = cwd / "g1"
        original.mkdir()
        bench._archive_g1(original)
        tree = (bench.SKILL / "packs" / PACK).as_posix()
        roots = [bench._checked(bench._git("rev-parse", "--verify", f"{rev}:{tree}"),
                                "diagnostic fixture identity").strip().decode("ascii")
                 for rev in (bench.G1, candidate)]
        if len(set(roots)) != 1 or not re.fullmatch(r"[a-f0-9]{40}", roots[0]):
            raise bench.BrokenEvidence("diagnostic fixture differs from the frozen pack")
        home = cwd / "home"
        home.mkdir()
        protected = os.pathsep.join(str(p) for p in (bench.PROJECT, original))
        if old := os.environ.get("FLOW_PROTECTED_ROOTS"):
            protected += os.pathsep + old
        env = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL") if k in os.environ}
        env.update(HOME=str(home), USERPROFILE=str(home), TMPDIR=str(cwd), TMP=str(cwd), TEMP=str(cwd),
                   FLOW_PROTECTED_ROOTS=protected, FLOW_BROWSER_BIN=browser, FLOW_FFMPEG_BIN=ffmpeg,
                   FLOW_G4_DRIFT_FFPROBE=ffprobe, FLOW_G4_DRIFT_INTERNAL="1", PYTHONDONTWRITEBYTECODE="1")
        versions = {"browser": bench._version(browser, "--version", env, cwd),
                    "ffmpeg": bench._version(ffmpeg, "-version", env, cwd),
                    "ffprobe": bench._version(ffprobe, "-version", env, cwd)}
        trials = {case: [] for case in CASES}
        order = list(CASES)
        for attempt in range(TRIALS):
            for index in range(len(order)):
                name = order[(attempt + index) % len(order)]
                role, mode = CASES[name]
                trials[name].append(_run_worker(role, mode, cwd, env))
        duplicate = _run_worker("candidate", "duplicate", cwd, env)
    return {"status": "diagnostic_observed", "fixture": FIXTURE, "fixture_git_tree": roots[0],
            "g1_commit": bench.G1, "candidate_commit": candidate, "environment": versions,
            "timed_benchmark_unchanged": True, "trials_per_capture_case": TRIALS,
            **_last_report(trials, duplicate)}


def main():
    if len(sys.argv) == 4 and sys.argv[1] == "_worker":
        print(json.dumps(_worker(sys.argv[2], sys.argv[3]), sort_keys=True), flush=True)
        return 0
    if len(sys.argv) != 1:
        return 2
    try:
        report = diagnostic()
    except bench.EvidenceUnavailable as exc:
        report = {"status": "unverified", "reason": str(exc), "timed_benchmark_unchanged": True}
    except bench.BrokenEvidence as exc:
        report = {"status": "invalid_evidence", "reason": str(exc), "timed_benchmark_unchanged": True}
    except (ArithmeticError, OSError, ValueError, TypeError, KeyError, IndexError, subprocess.TimeoutExpired) as exc:
        report = {"status": "invalid_evidence", "reason_type": type(exc).__name__, "timed_benchmark_unchanged": True}
    print(MARKER + json.dumps(report, sort_keys=True), flush=True)
    return int(report["status"] == "invalid_evidence")


if __name__ == "__main__":
    raise SystemExit(main())
