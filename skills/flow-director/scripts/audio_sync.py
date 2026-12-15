"""Offline tonal contamination detection and cut timing."""
import json
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np

if __package__:
    from .quote_gate import output_path
else:
    from quote_gate import output_path


def evaluate_asmr_purity(pcm_mono, sample_rate):
    pcm = np.asarray(pcm_mono, dtype=float)
    if pcm.ndim != 1 or sample_rate <= 400 or not np.isfinite(pcm).all():
        raise ValueError("Expected finite mono PCM and a sampling rate above 400 Hz")
    size = 2048
    hop = size//2
    length = size + max(0, int(np.ceil((len(pcm)-size)/hop))) * hop
    frames = np.lib.stride_tricks.sliding_window_view(np.pad(pcm, (0, length-len(pcm))), size)[::hop]
    freq = np.fft.rfftfreq(size, 1/sample_rate)
    band = (freq >= 200) & (freq <= 4000)
    window = np.hanning(size)
    energy, flat, concentration = [], [], []
    for frame in frames:
        power = np.abs(np.fft.rfft(frame * window)[band])**2
        total = power.sum()
        energy.append(total)
        normalized = power / max(total, 1e-30)
        flat.append(float(np.exp(np.log(normalized + 1e-20).mean()) * len(power)))
        k = min(9, max(1, len(power)//8))
        concentration.append(np.partition(normalized, -k)[-k:].sum())
    active = np.array(energy) > max(1e-20, max(energy)*1e-5)
    tonal = np.asarray(concentration) * (1-np.clip(flat, 0, 1))
    # Sustained harmonics must survive at least two consecutive active windows.
    paired = active[1:] & active[:-1]
    score = float(np.mean(np.minimum(tonal[1:], tonal[:-1])[paired])) if paired.any() else 0.
    clean = score <= .62
    return dict(is_clean_asmr=clean, mute_original=not clean, tonal_contamination_score=score,
                spectral_flatness=float(np.mean(np.array(flat)[active])) if active.any() else 0.,
                tonal_peak_ratio=float(np.mean(np.array(concentration)[active])) if active.any() else 0.)


def _read_wav(path, duration=None):
    try:
        with wave.open(str(path), "rb") as wav:
            width, rate, channels = wav.getsampwidth(), wav.getframerate(), wav.getnchannels()
            count = wav.getnframes() if duration is None else min(wav.getnframes(), int(duration*rate))
            raw = wav.readframes(count)
    except (wave.Error, EOFError) as exc:
        raise ValueError(f"Invalid PCM WAV: {path}") from exc
    if width not in (1, 2, 3, 4) or len(raw) != count * width * channels:
        raise ValueError(f"Unsupported or truncated PCM WAV: {path}")
    if width == 3:
        b = np.frombuffer(raw, dtype=np.uint8).astype(np.int32).reshape(-1, 3)
        signed = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        samples = ((signed ^ 0x800000) - 0x800000).astype(float)
    else:
        samples = np.frombuffer(raw, {1:"u1", 2:"<i2", 4:"<i4"}[width]).astype(float)
        if width == 1:
            samples -= 128
    return samples.reshape(-1, channels) / (1 << (8*width - 1)), rate


def audit_media_asmr_purity(media_path, sample_rate=16000):
    """Use native PCM for WAV and decode the first audio stream of a local video."""
    if isinstance(sample_rate, bool) or not isinstance(sample_rate, int) or sample_rate <= 400:
        raise ValueError("Expected a sampling rate above 400 Hz")
    media = Path(media_path).resolve(strict=True)
    if media.suffix.lower() == ".wav":
        samples, rate = _read_wav(media)
    else:
        if __package__:
            from .fast_assembler import resolve_tool
        else:
            from fast_assembler import resolve_tool
        with tempfile.TemporaryDirectory() as tmp:
            wav = output_path(Path(tmp) / "mono.wav")
            fmt = ["-protocol_whitelist", "file", "-f", "mov"] if media.suffix.lower() == ".mp4" else []
            cmd = [resolve_tool("ffmpeg"), "-nostdin", "-v", "error", "-xerror",
                   *fmt, "-i", str(media), "-map", "0:a:0", "-vn", "-ac", "1", "-ar", str(sample_rate),
                   "-c:a", "pcm_s16le", str(wav)]
            decoded = subprocess.run(cmd, stderr=subprocess.PIPE)
            if decoded.returncode:
                message = decoded.stderr.decode("utf-8", errors="replace")
                if "matches no streams" in message or "does not contain any stream" in message:
                    return dict(has_audio=False, is_clean_asmr=True, mute_original=False)
                raise ValueError(f"Audio decode failed: {message.strip()}")
            samples, rate = _read_wav(wav)
    return dict(has_audio=True, sample_rate=rate, **evaluate_asmr_purity(samples.mean(1), rate))


def _wav_beats(path, duration):
    samples, rate = _read_wav(path, duration)
    if not samples.size:
        return []
    mono_power = np.square(samples).mean(1)
    hop = max(1, round(.01*rate))
    envelope = np.pad(mono_power, (0, -len(mono_power) % hop)).reshape(-1, hop).mean(1)
    onset = np.maximum(0., np.diff(envelope, prepend=0.))
    peaks = np.flatnonzero((onset > max(np.median(onset)*3, onset.max()*.08))
                           & (onset > np.r_[-1., onset[:-1]]) & (onset >= np.r_[onset[1:], -1.]))
    selected = []
    for idx in peaks:
        if not selected or (idx-selected[-1])*hop/rate >= .12:
            selected.append(idx)
        elif onset[idx] > onset[selected[-1]]:
            selected[-1] = idx
    return [round(float(i*hop/rate), 3) for i in selected]


SECTION_SUMMARY_KEYS = ("id", "name", "kind", "label")
ARTIFACT_AUDIO_KEYS = ("export_master_wav", "master_wav", "master_whitebox_wav", "wav", "audio_path")


def _beats_per_bar(time_sig):
    if isinstance(time_sig, str) and "/" in time_sig:
        parts = time_sig.strip().split("/", 1)
        try:
            num, den = int(parts[0]), int(parts[1])
            if num > 0 and den > 0:
                return num * (4.0 / den)
        except ValueError:
            pass
    return 4.0


def _resolve_project_audio(project, project_dir):
    artifacts = project.get("artifacts")
    candidates = []
    if isinstance(artifacts, dict):
        for key in ARTIFACT_AUDIO_KEYS:
            val = artifacts.get(key)
            if isinstance(val, str) and val.strip():
                candidates.append((project_dir / val).resolve())
    for val in (
        project.get("audio_export_path"),
        project.get("audio_path"),
        (project.get("exports") or {}).get("wav") if isinstance(project.get("exports"), dict) else None,
    ):
        if isinstance(val, str) and val.strip():
            candidates.append((project_dir / val).resolve())
    for cand in candidates:
        if cand.is_file():
            return str(cand)
    return str(candidates[0]) if candidates else None


def load_beat_grid(muse_wish_json=None, wav_path=None, duration_sec=None):
    # Native grids own their full duration; only legacy inputs default to 22 s.
    requested_duration = duration_sec
    if duration_sec is None:
        duration_sec = 22.0
    if not np.isfinite(duration_sec) or duration_sec < 0:
        raise ValueError("Expected a nonnegative duration")
    audio = str(wav_path) if wav_path else None
    sections = []
    downbeats = []
    if wav_path and not muse_wish_json:
        beats = _wav_beats(wav_path, duration_sec)
        bpm = round(60/float(np.median(np.diff(beats))), 3) if len(beats) > 1 else None
        downbeats = beats[::4]
    else:
        project = {}
        blueprint = {}
        if muse_wish_json:
            path = Path(muse_wish_json)
            project = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(project, dict):
                raise ValueError("Expected a music project object")
            if str(project.get("schema", "")).startswith("MuseWish/beat-grid/"):
                if __package__:
                    from .stage1 import native_grid
                else:
                    from stage1 import native_grid
                return native_grid(project, requested_duration, audio)
            if isinstance(project.get("blueprint"), dict):
                blueprint = project["blueprint"]
            resolved = _resolve_project_audio(project, path.parent)
            if resolved:
                audio = resolved
        raw_bpm = None
        for cand in (
            blueprint.get("bpm"),
            project.get("bpm"),
            project.get("tempo"),
            project.get("meta", {}).get("bpm") if isinstance(project.get("meta"), dict) else None,
        ):
            if cand is not None:
                raw_bpm = cand
                break
        bpm = float(120 if raw_bpm is None else raw_bpm)
        if not np.isfinite(bpm) or bpm <= 0:
            raise ValueError("BPM must be positive")
        beats_per_bar = _beats_per_bar(blueprint.get("time_sig") or project.get("time_sig"))
        step = 60/bpm
        beats = np.arange(0, duration_sec, step).round(3).tolist()
        bar_sec = beats_per_bar * step
        if duration_sec > 0:
            bar_idx = 0
            while True:
                t = bar_idx * bar_sec
                if t >= duration_sec - 1e-12:
                    break
                downbeats.append(round(t, 3))
                bar_idx += 1
        raw_sections = project.get("sections") or blueprint.get("sections") or []
        cursor_bar = 0.0
        for section in raw_sections:
            if not isinstance(section, dict):
                continue
            summary = {
                k: section[k]
                for k in SECTION_SUMMARY_KEYS
                if k in section and isinstance(section[k], (str, int, float)) and not isinstance(section[k], bool)
            }
            if "start_beat" in section and "end_beat" in section:
                start_beat = float(section["start_beat"])
                end_beat = float(section["end_beat"])
                sections.append({
                    **summary,
                    "start_beat": start_beat,
                    "end_beat": end_beat,
                    "start_sec": round(start_beat * step, 3),
                    "end_sec": round(end_beat * step, 3),
                })
            elif "bars" in section:
                bars = float(section["bars"])
                start_bar = cursor_bar
                end_bar = cursor_bar + bars
                cursor_bar = end_bar
                start_beat = round(start_bar * beats_per_bar, 3)
                end_beat = round(end_bar * beats_per_bar, 3)
                sections.append({
                    **summary,
                    "bars": int(bars) if bars.is_integer() else bars,
                    "start_bar": int(start_bar) if start_bar.is_integer() else start_bar,
                    "end_bar": int(end_bar) if end_bar.is_integer() else end_bar,
                    "start_beat": start_beat,
                    "end_beat": end_beat,
                    "start_sec": round(start_beat * step, 3),
                    "end_sec": round(end_beat * step, 3),
                })
    return dict(bpm=bpm, beat_times_sec=beats, downbeat_times_sec=downbeats,
                audio_path=audio, sections=sections)


def snap_cuts_to_beats(cut_times, beat_times, max_shift_sec=.18):
    beats = sorted(beat_times)
    cuts = []
    for cut in cut_times:
        nearest = min(beats, key=lambda t: abs(t-cut), default=cut)
        cuts.append(nearest if abs(nearest-cut) <= max_shift_sec + 1e-12 else cut)
    return cuts
