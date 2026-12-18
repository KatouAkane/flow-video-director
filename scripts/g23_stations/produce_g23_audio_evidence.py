"""Produce the six-cut G23 synthetic MuseWish audio handoff through real CLI calls."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import os
import re
import subprocess
import sys
import time
import wave
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from studio_core.safe_fs import directory_session, open_session_file, write_session_file

FPS, RATE, SECONDS, CUT_COUNT = 24, 24_000, 12, 6
N = SECONDS * RATE
FRAMES = FPS * SECONDS
SPF = RATE // FPS
CUT_FRAMES = FRAMES // CUT_COUNT
BOUNDARIES = tuple(range(0, FRAMES, CUT_FRAMES))
SCRIPT = "synthetic-inputs/scene.json"
SCORE = "synthetic-inputs/score.wav"
GRID = "C/anime_timing_grid.json"
D = "D/dialogue_mix_manifest.json"
MASTER = "D/mixed_master.wav"
STEMS = "D/dialogue_stems_manifest.json"
TIMELINE = "D/dialogue_timeline.json"
EVIDENCE = "g23_audio_evidence.json"
ASS, VTT = "D/dialogue.ass", "D/dialogue.vtt"
ROLES = ("iris", "twin")
WINDOW = (10, 38)
PHASE_BUDGET_SEC = {"ingest-audio": 60, "mix-dialogue-scripted": 90}
MAX_MEMBER = 2_000_000
SAFE_LEAF = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
WINDOWS_DEVICE = {"AUX", "CON", "NUL", "PRN", *(f"{p}{i}" for p in ("COM", "LPT") for i in range(1, 10))}
CAPTIONS = (
    ("日が落ちるよ。", "太阳快落山了。"),
    ("窓を閉めようか。", "我去关窗吧。"),
    ("待って、光がきれい。", "等等，光很好看。"),
    ("うん、もう少し見よう。", "嗯，再看一会儿。"),
    ("じゃあ、明日もここで。", "那明天也在这里见。"),
    ("約束ね。", "一言为定。"),
)


def need(ok: bool, diagnostic: str) -> None:
    if not ok:
        raise ValueError(diagnostic)


def json_bytes(doc: dict) -> bytes:
    return (json.dumps(doc, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def role_at(i: int) -> str:
    return ROLES[i % 2]


def clip_name(i: int) -> str:
    return f"cut_{i + 1:04d}_{role_at(i)}.wav"


def quantize(pcm: np.ndarray) -> np.ndarray:
    return np.rint(pcm * 32768).clip(-32768, 32767).astype("<i2")


def reference() -> np.ndarray:
    clock = np.arange(N)
    t = clock / RATE
    # A beat every half-second, including exact zero phase. These spectral toys
    # are original; the energy steps at 4 s and 8 s do not pre-write Wire C.
    on = (clock % (RATE // 2)) / RATE
    pulses = .9 * np.exp(-on / .018) * (on < .07)
    gain = np.where(clock < 4 * RATE, .064, np.where(clock < 8 * RATE, .2, .36))
    return quantize(gain * (1 + pulses) * np.sin(2 * np.pi * 311 * t))


def source_clip(i: int) -> np.ndarray:
    count = (WINDOW[1] - WINDOW[0]) * SPF
    t = np.arange(count) / RATE
    ramp = np.clip(t / .025, 0, 1) * np.clip((t[-1] - t) / .025, 0, 1)
    width = np.clip((t - count / RATE / 2 + .015) / .030, 0, 1)
    freq = (191, 132)[i % 2] + 2 * (i // 2)
    carrier = np.sin(2 * np.pi * freq * t) + .2 * np.sin(6 * np.pi * freq * t)
    return quantize(ramp * (.034 + .126 * width) * carrier)


def fixture_script() -> dict:
    rows = []
    for i, (ja, zh) in enumerate(CAPTIONS):
        cue = BOUNDARIES[i] + WINDOW[0]
        rows.append({"line_id": f"cut_{i+1:04d}", "character_id": role_at(i),
                     "wav": f"synthetic-inputs/{clip_name(i)}",
                     "earliest_frame_24fps": cue, "latest_frame_24fps": cue, "ja": ja, "zh": zh})
    return {"schema_version": "1.0", "visible_cast": list(ROLES), "bar_frames_24fps": list(BOUNDARIES),
            "breath_frames_24fps": [f + WINDOW[0] for f in BOUNDARIES], "lines": rows}


def write_wav(root, name: str, pcm: np.ndarray) -> None:
    def writer(handle):
        with wave.open(handle, "wb") as wav:
            wav.setparams((1, 2, RATE, len(pcm), "NONE", "not compressed"))
            wav.writeframes(pcm.tobytes(order="C"))
    write_session_file(root, name, writer)


def read(root, path: str) -> bytes:
    with open_session_file(root, path, max_bytes=MAX_MEMBER) as handle:
        raw = handle.read(MAX_MEMBER + 1)
    need(len(raw) <= MAX_MEMBER, f"Audio witness member too large: {path}")
    return raw


def wav16(raw: bytes, channels: int, samples: int) -> np.ndarray:
    with wave.open(io.BytesIO(raw), "rb") as wav:
        need((wav.getframerate(), wav.getnchannels(), wav.getsampwidth(), wav.getnframes(), wav.getcomptype())
             == (RATE, channels, 2, samples, "NONE"), "G23 WAV clock/format mismatch")
        pcm = wav.readframes(samples)
    need(len(pcm) == 2 * channels * samples, "Truncated PCM audio")
    return np.frombuffer(pcm, "<i2").reshape(-1, channels)


def invoke(root: Path, args: tuple[str, ...], directory: str, manifests: dict[str, str]) -> int:
    allowed = ("PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR",
               "APPDATA", "LOCALAPPDATA", "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH")
    env = {k: os.environ[k] for k in allowed if k in os.environ}
    env.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    out = root / directory
    result = subprocess.run(
        [sys.executable, "-B", str(REPO / "studio_cli.py"), *args, "--input-root", str(root), "--out-dir", str(out)],
        cwd=REPO, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
        timeout=PHASE_BUDGET_SEC[args[0]], env=env, check=False,
    )
    need(result.returncode == 0, f"{args[0]} exited {result.returncode}: {result.stderr.strip()[-400:]}")
    expected = {key: str(out / name) for key, name in manifests.items()}
    need(json.loads(result.stdout) == expected, f"Unexpected {args[0]} receipt")
    return result.returncode


def measure_ratio(a: np.ndarray, b: np.ndarray) -> float:
    am = float(np.linalg.norm(a.astype(np.float64)))
    bm = float(np.linalg.norm(b.astype(np.float64)))
    need(min(am, bm) > 0, "G23 duck witness unexpectedly silent")
    return 20 * math.log10(am / bm)


def cut_checks(captured: dict[str, bytes]) -> dict:
    from studio_core.anime_loudness import integrated_lufs, true_peak

    grid = json.loads(captured[GRID])
    need(set(grid) == {"schema_version", "fps", "duration_sec", "bpm", "beat_frames_24fps",
                       "section_markers", "recommended_cut_frames_24fps"}, "Wire C schema drift")
    need((grid["schema_version"], grid["fps"], grid["duration_sec"]) == ("1.0", FPS, SECONDS)
         and abs(grid["bpm"] - 120) <= 1.0
         and grid["beat_frames_24fps"] == list(range(0, FRAMES, FPS // 2))
         and grid["recommended_cut_frames_24fps"] == list(BOUNDARIES), "Wire C does not give the six-cut grid")
    markers = grid["section_markers"]
    need([(m["label"], m["frame_24fps"]) for m in markers] ==
         [("intro", 0), ("buildup", 96), ("drop_chorus", 192)]
         and all(abs(m["sec"] - point) <= .050 for m, point in zip(markers, (0, 4, 8), strict=True)),
         "Unexpected G23 section anchors")

    doc = json.loads(captured[D])
    need(set(doc) == {"schema_version", "fps", "mixed_master_wav", "integrated_lufs", "true_peak_dbtp",
                       "tracks", "subtitles_ass", "subtitles_vtt"}
         and (doc["schema_version"], doc["fps"], doc["mixed_master_wav"], doc["subtitles_ass"],
              doc["subtitles_vtt"]) == ("1.0", FPS, "mixed_master.wav", "dialogue.ass", "dialogue.vtt")
         and set(doc["tracks"]) == set(ROLES), "Wire D schema/role drift")
    mouth = {role: doc["tracks"][role]["mouth_track_24fps"] for role in ROLES}
    states = {"closed", "half_a_e", "open_a_o"}
    need(all(set(doc["tracks"][r]) == {"mouth_track_24fps"} and len(seq) == FRAMES and set(seq) == states
             for r, seq in mouth.items()), "D role tracks must independently cover the scene")

    score = wav16(captured[SCORE], 1, N)[:, 0]
    master = wav16(captured[MASTER], 2, N).astype(np.float32) / 32768.
    lufs = integrated_lufs(master, RATE)
    dbtp = 20 * math.log10(max(true_peak(master), 1e-12))
    need(-15 <= lufs <= -13 and dbtp <= -1 and abs(lufs - doc["integrated_lufs"]) <= 1e-6
         and abs(dbtp - doc["true_peak_dbtp"]) <= 1e-6, "Delivery master loudness/peak gate")

    stems = json.loads(captured[STEMS])
    need((stems["schema_version"], stems["stage"], stems["sample_rate_hz"], stems["sample_frames"],
          stems["channels"], stems["start_sample"], stems["sample_format"])
         == ("1.0", "pre_master", RATE, N, 2, 0, "s16le")
         and stems["dialogue_manifest_sha256"] == sha(captured[D])
         and stems["reference_master"] == {"wav": "mixed_master.wav", "sha256": sha(captured[MASTER])},
         "G21 stem sidecar not bound to exact D/master clock")
    need(set(stems["tracks"]) == {"A1_BGM_Ducked", "A2_Dialogue"}, "G21 two editable buses required")
    bus = {}
    for role, detail in stems["tracks"].items():
        raw = captured[f"D/{role}.wav"]
        need(detail == {"wav": f"{role}.wav", "sha256": sha(raw)}, "G21 stem SHA mismatch")
        bus[role] = wav16(raw, 2, N)
    need(not np.array_equal(bus["A1_BGM_Ducked"], bus["A2_Dialogue"]), "Editable buses do not separate")

    tl = json.loads(captured[TIMELINE])
    need((tl["schema_version"], tl["fps"], tl["sample_rate_hz"], tl["sample_frames"], tl["min_gap_samples"])
         == ("1.0", FPS, RATE, N, 4320) and tl["timing_grid_sha256"] == sha(captured[GRID])
         and tl["script_sha256"] == sha(captured[SCRIPT]) and len(tl["cues"]) == CUT_COUNT,
         "G21 timing sidecar not bound to real scene inputs")
    ass, vtt = (captured[p].decode("utf-8") for p in (ASS, VTT))
    need(ass.startswith("[Script Info]\n") and vtt.startswith("WEBVTT\n\n")
         and sum(s.startswith("Dialogue: ") for s in ass.splitlines()) == CUT_COUNT
         and sum(" --> " in s for s in vtt.splitlines()) == CUT_COUNT
         and all(ja in ass and ja in vtt and zh in ass and zh in vtt for ja, zh in CAPTIONS),
         "Six real bilingual ASS/VTT cues are required")

    result = []
    for i, f0 in enumerate(BOUNDARIES):
        role, listener = role_at(i), role_at(i+1)
        lo, hi = f0 + WINDOW[0], f0 + WINDOW[1]
        span = slice(f0, f0 + CUT_FRAMES)
        speaker = mouth[role]
        need(all(s == "closed" for s in mouth[listener][span])
             and all(s == "closed" for s in speaker[f0:lo] + speaker[hi:f0+CUT_FRAMES])
             and all(speaker[f0 + at] == "half_a_e" for at in (14, 16))
             and all(speaker[f0 + at] == "open_a_o" for at in (30, 32)),
             f"Speaking/listener mouth isolation failed for cut {i+1}")
        cue = tl["cues"][i]
        need(cue == {"line_id": f"cut_{i+1:04d}", "character_id": role,
                      "start_sample": lo*SPF, "end_sample": hi*SPF, "anchor": "breath"},
             f"G21 cue moved or drifted for cut {i+1}")
        dialogue = bus["A2_Dialogue"]
        original = wav16(captured[f"synthetic-inputs/{clip_name(i)}"], 1, (hi-lo)*SPF)
        need(not np.any(dialogue[f0*SPF:lo*SPF]) and not np.any(dialogue[hi*SPF:(f0+CUT_FRAMES)*SPF])
             and np.array_equal(dialogue[lo*SPF:hi*SPF], np.repeat(original, 2, axis=1)),
             f"A2 speech/gap or source waveform mismatch for cut {i+1}")
        active = slice((f0+14)*SPF, (f0+17)*SPF)
        quiet = slice((f0+2)*SPF, (f0+4)*SPF)
        bed = bus["A1_BGM_Ducked"][:, 0]
        plateau, pre = measure_ratio(bed[active], score[active]), measure_ratio(bed[quiet], score[quiet])
        need(-9 <= plateau <= -6 and abs(plateau + 7.5) <= .15 and abs(pre) <= .03,
             f"A1 authored duck plateau/non-voice gain mismatch for cut {i+1}")
        result.append({"cut_id": f"cut_{i+1:04d}", "first_frame": f0, "end_frame": f0+CUT_FRAMES,
                       "speaker": role, "listener": listener, "speech_half_open_frame": [lo, hi],
                       "duck_plateau_db": round(plateau, 6), "quiet_bgm_gain_db": round(pre, 6)})
    return {"schema_version": "1.0", "synthetic_only": True, "fps": FPS, "picture_frames": FRAMES,
            "sample_rate_hz": RATE, "sample_frames": N, "bpm": grid["bpm"], "cuts": result,
            "master_integrated_lufs": doc["integrated_lufs"], "master_true_peak_dbtp": doc["true_peak_dbtp"],
            "native_listening": "not_run", "native_picture_playback": "not_run",
            "sha256": {path: sha(data) for path, data in sorted(captured.items())}}


def produce(path: Path) -> tuple[dict, dict]:
    need(".." not in path.parts and SAFE_LEAF.fullmatch(path.name) and path.name.upper() not in WINDOWS_DEVICE,
         "Use a new simple output directory under a trusted existing external parent")
    out = path.absolute()
    raw = out.resolve(strict=False)
    protected = (REPO, (Path.home() / ".gemini" / "config").resolve(strict=False))
    need(not any(raw.is_relative_to(root) for root in protected), "Cannot emit G23 fixtures in source/plugin storage")
    with directory_session(out.parent) as parent:
        identity = None
        times = {}
        try:
            with parent.new_directory(out.name) as root:
                identity = root.identity
                start = time.monotonic()
                with root.new_directory("synthetic-inputs") as inputs:
                    write_wav(inputs, "score.wav", reference())
                    for i in range(CUT_COUNT):
                        write_wav(inputs, clip_name(i), source_clip(i))
                    write_session_file(inputs, "scene.json", lambda fh: fh.write(json_bytes(fixture_script())))
                times["fixture"] = time.monotonic() - start
                start = time.monotonic()
                cexit = invoke(out, ("ingest-audio", SCORE), "C", {"manifest": Path(GRID).name})
                times["ingest-audio"] = time.monotonic() - start
                start = time.monotonic()
                dexit = invoke(out, ("mix-dialogue-scripted", SCORE, "--timing-grid", GRID, "--script", SCRIPT,
                                     "--duck-db", "7.5", "--edit-stems"), "D",
                               {"manifest": Path(D).name, "timeline": Path(TIMELINE).name,
                                "editable_stems": Path(STEMS).name})
                times["mix-dialogue-scripted"] = time.monotonic() - start
                start = time.monotonic()
                paths = (SCORE, SCRIPT, GRID, D, MASTER, ASS, VTT, STEMS, TIMELINE,
                         "D/A1_BGM_Ducked.wav", "D/A2_Dialogue.wav",
                         *(f"synthetic-inputs/{clip_name(i)}" for i in range(CUT_COUNT)))
                receipt = cut_checks({path: read(root, path) for path in paths})
                receipt["exit_codes"] = {"ingest-audio": cexit, "mix-dialogue-scripted": dexit}
                receipt["phase_timeout_sec"] = PHASE_BUDGET_SEC
                write_session_file(root, EVIDENCE, lambda fh: fh.write(json_bytes(receipt)))
                times["verification"] = time.monotonic() - start
            return receipt, times
        except BaseException:
            if identity is not None:
                try:
                    parent.remove(out.name, expected=identity, recursive=True)
                except (OSError, ValueError):
                    pass
            raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()
    try:
        evidence, phases = produce(args.out_dir)
    except (ValueError, TypeError, KeyError, OSError, EOFError, wave.Error, subprocess.TimeoutExpired) as exc:
        print(f"G23 Muse audio evidence: {exc}", file=sys.stderr)
        return 2
    # Measured runtime diagnostics never contaminate the reproducible receipt.
    print(json.dumps({"evidence": EVIDENCE, "cuts": len(evidence["cuts"]),
                      "native_listening": evidence["native_listening"],
                      "phase_seconds": {k: round(v, 6) for k, v in phases.items()}}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
