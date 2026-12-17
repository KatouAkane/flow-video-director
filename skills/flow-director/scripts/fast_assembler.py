"""Local media tool discovery, argv builders and layered draft export."""
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path, PureWindowsPath

import numpy as np
from PIL import Image, ImageOps

if __package__:
    from . import narrative_lock
    from .audio_sync import load_beat_grid, snap_cuts_to_beats
    from .colab_burst import decide_compute_route
    from .quote_gate import atomic_write_text, output_path, resolve_bunko_visual_dna, validate_project_plan
else:
    import narrative_lock
    from audio_sync import load_beat_grid, snap_cuts_to_beats
    from colab_burst import decide_compute_route
    from quote_gate import atomic_write_text, output_path, resolve_bunko_visual_dna, validate_project_plan

RESOLUTION_TABLE = {
    "720p": {"16:9": (1280, 720), "9:16": (720, 1280), "1:1": (720, 720)},
    "1080p": {"16:9": (1920, 1080), "9:16": (1080, 1920), "1:1": (1080, 1080)},
    "4k": {"16:9": (3840, 2160), "9:16": (2160, 3840), "1:1": (2160, 2160)},
}
ALLOWED_MEDIA_EXTS = frozenset({
    ".mp4", ".mov", ".mkv", ".webm", ".avi",
    ".png", ".jpg", ".jpeg", ".webp", ".bmp",
    ".wav", ".mp3", ".m4a", ".aac", ".flac",
})
PROTOCOL_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]+:")
FFCONCAT_INT64_MAX_US = (1 << 63) - 1
FFCONCAT_TIME_COLON_RE = re.compile(r"^(?:([0-9]{1,4}):)?([0-9]{1,2}):([0-9]{1,2})(?:\.([0-9]*))?$", re.ASCII)
FFCONCAT_TIME_UNIT_RE = re.compile(r"^([0-9]+)(?:\.([0-9]*))?(s|ms|us)?$", re.ASCII)


class ToolResolver:
    def __init__(self, tools_root=r"D:\ai\gemini\视频\.tools"):
        self.root = Path(tools_root)

    def resolve_tool(self, name):
        name = name.removesuffix(".exe")
        if name not in {"ffmpeg", "ffprobe", "realesrgan-ncnn-vulkan"}:
            raise ValueError(f"Unsupported tool: {name}")
        ai = name == "realesrgan-ncnn-vulkan"
        override = os.getenv("FLOW_ESRGAN_BIN" if ai else "FLOW_FFMPEG_BIN")
        exe = name + ".exe"
        candidates = []
        if override:
            path = Path(override)
            if path.is_dir():
                path = path/exe
            elif name == "ffprobe":
                path = path.with_name("ffprobe" + path.suffix)
            candidates.append(path)
        candidates.append(self.root/("realesrgan" if ai else "ffmpeg")/exe)
        found = shutil.which(name)
        if found:
            candidates.append(Path(found))
        if not ai and os.name == "nt":
            user = os.getenv("USERNAME")
            if user:
                candidates.append(Path("D:/") / user / "Documents" / "oopz" / exe)
        for path in candidates:
            if path.is_file():
                return str(path.resolve())
        raise FileNotFoundError(f"Cannot locate {name}")


resolve_tool = ToolResolver().resolve_tool


def _unquote_ffconcat_path(raw):
    text = raw.strip()
    if not text:
        raise ValueError("Empty file entry in ffconcat manifest")
    out = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "'":
            i += 1
            while i < n and text[i] != "'":
                out.append(text[i])
                i += 1
            if i >= n:
                raise ValueError(f"Unterminated quote in ffconcat file entry: {raw}")
            i += 1
        elif ch == "\\" and i + 1 < n:
            out.append(text[i + 1])
            i += 2
        elif ch.isspace():
            raise ValueError(f"Unescaped whitespace in ffconcat file entry (quote paths with spaces): {raw}")
        else:
            out.append(ch)
            i += 1
    result = "".join(out)
    if not result:
        raise ValueError("Empty file entry in ffconcat manifest")
    return result


def _parse_ffconcat_time(raw, directive, lineno):
    text = raw.strip()
    if not text:
        raise ValueError(f"ffconcat line {lineno}: missing time value for {directive}")
    colon = FFCONCAT_TIME_COLON_RE.fullmatch(text)
    if colon:
        hours = int(colon.group(1) or "0")
        minutes = int(colon.group(2))
        seconds = int(colon.group(3))
        if minutes >= 60 or seconds >= 60:
            raise ValueError(f"ffconcat line {lineno}: invalid time value for {directive}: {raw}")
        frac_digits = colon.group(4) or ""
        frac_us = int(frac_digits[:6].ljust(6, "0")) if frac_digits else 0
        total_us = (hours * 3600 + minutes * 60 + seconds) * 1_000_000 + frac_us
    else:
        unit_match = FFCONCAT_TIME_UNIT_RE.fullmatch(text)
        if not unit_match:
            raise ValueError(f"ffconcat line {lineno}: invalid time value for {directive}: {raw}")
        whole = int(unit_match.group(1))
        frac_digits = unit_match.group(2) or ""
        unit = unit_match.group(3) or "s"
        if unit == "s":
            frac_us = int(frac_digits[:6].ljust(6, "0")) if frac_digits else 0
            total_us = whole * 1_000_000 + frac_us
        elif unit == "ms":
            frac_us = int(frac_digits[:3].ljust(3, "0")) if frac_digits else 0
            total_us = whole * 1_000 + frac_us
        else:
            total_us = whole
    if total_us > FFCONCAT_INT64_MAX_US or (total_us <= 0 if directive == "duration" else total_us < 0):
        raise ValueError(f"ffconcat line {lineno}: out-of-range value for {directive}: {raw}")
    return total_us / 1_000_000.0


def validate_ffconcat_manifest(manifest_path):
    manifest = Path(manifest_path).resolve()
    if not manifest.is_file():
        raise FileNotFoundError(f"ffconcat manifest not found: {manifest}")
    raw_bytes = manifest.read_bytes()
    if raw_bytes.startswith(b"\xef\xbb\xbf"):
        raise ValueError(f"ffconcat line 1: UTF-8 BOM is not supported by FFmpeg concat demuxer: {manifest}")
    try:
        content = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"ffconcat manifest must be valid UTF-8 without BOM: {manifest}") from exc
    members = []
    seen_directive = False
    for lineno, raw_line in enumerate(content.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line == "ffconcat version 1.0":
            if seen_directive:
                raise ValueError(f"ffconcat line {lineno}: header must appear before directives")
            seen_directive = True
            continue
        seen_directive = True
        parts = line.split(None, 1)
        directive = parts[0]
        arg = parts[1].strip() if len(parts) > 1 else ""
        if directive == "file":
            unquoted = _unquote_ffconcat_path(arg)
            if PROTOCOL_RE.match(unquoted) or unquoted.startswith(("\\\\", "//")):
                raise ValueError(f"ffconcat line {lineno}: remote or protocol URI is forbidden: {unquoted}")
            candidate = Path(unquoted)
            resolved = candidate.resolve() if candidate.is_absolute() else (manifest.parent / candidate).resolve()
            if not resolved.is_file():
                raise FileNotFoundError(f"ffconcat line {lineno}: local media file not found: {resolved}")
            if resolved.suffix.lower() not in ALLOWED_MEDIA_EXTS:
                raise ValueError(f"ffconcat line {lineno}: unapproved media extension: {resolved.name}")
            members.append(resolved)
        elif directive in ("duration", "inpoint", "outpoint"):
            if not members:
                raise ValueError(f"ffconcat line {lineno}: {directive} without file")
            _parse_ffconcat_time(arg, directive, lineno)
        else:
            raise ValueError(f"ffconcat line {lineno}: disallowed directive (FFmpeg requires lowercase): {directive}")
    if not members:
        raise ValueError(f"ffconcat manifest contains no media entries: {manifest}")
    return members


def _ffmpeg_input_args(input_path):
    if str(input_path).lower().endswith(".ffconcat"):
        validate_ffconcat_manifest(input_path)
        return ["-f", "concat", "-safe", "0", "-i", str(Path(input_path).resolve())]
    return ["-i", str(input_path)]


def _has_audio_stream(input_path):
    input_args = _ffmpeg_input_args(input_path)
    try:
        ffprobe = resolve_tool("ffprobe")
    except FileNotFoundError:
        ffmpeg = resolve_tool("ffmpeg")
        probe = [ffmpeg, "-v", "error", *input_args, "-map", "0:a:0", "-t", "0.05", "-f", "null", "-"]
        res = subprocess.run(probe, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return res.returncode == 0
    probe = [
        ffprobe, "-v", "error", *input_args,
        "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0",
    ]
    res = subprocess.run(probe, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    return res.returncode == 0 and isinstance(res.stdout, str) and bool(res.stdout.strip())


def build_upscale_command(input_path, output, mode="tvc_trailer", preview=False, aspect_ratio="16:9", fps=None):
    dest_path = output_path(output)
    dest = str(dest_path)
    if aspect_ratio not in RESOLUTION_TABLE["4k"]:
        raise ValueError(f"Unsupported aspect_ratio: {aspect_ratio}")
    if preview:
        w, h = RESOLUTION_TABLE["4k"][aspect_ratio]
        cmd = [resolve_tool("ffmpeg"), "-y", *_ffmpeg_input_args(input_path), "-t", "2", "-vf",
               f"scale={w}:{h}:flags=lanczos,cas=0.4"]
        if fps is not None:
            if isinstance(fps, bool) or not math.isfinite(float(fps)) or float(fps) <= 0:
                raise ValueError("fps must be a positive number")
            cmd += ["-r", str(fps)]
        return cmd + ["-pix_fmt", "yuv420p", dest]
    if dest_path.is_dir():
        for existing in dest_path.rglob("*"):
            if existing.is_file():
                output_path(existing)
    model = "realesr-animevideov3" if mode == "live_wallpaper" else "realesrgan-x4plus"
    return [resolve_tool("realesrgan-ncnn-vulkan"), "-i", str(input_path), "-o", dest,
            "-t", "256", "-s", "4", "-n", model]


def _encoder(video_input, prefer_nvenc, hevc):
    if prefer_nvenc:
        for codec in (("hevc_nvenc", "h264_nvenc") if hevc else ("h264_nvenc", "hevc_nvenc")):
            probe = [*video_input, "-v", "error", "-map", "0:v:0", "-frames:v", "1",
                     "-pix_fmt", "yuv420p", "-c:v", codec, "-f", "null", "-"]
            if subprocess.run(probe, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
                return codec
    return "libx264"


def build_ffmpeg_assemble_command(input_path, out_mp4, audio_path=None, prefer_nvenc=True, hevc=False,
                                  fps=None, mix_original=False, aspect_ratio="16:9", target_resolution=None):
    if aspect_ratio not in RESOLUTION_TABLE["4k"]:
        raise ValueError(f"Unsupported aspect_ratio: {aspect_ratio}")
    if target_resolution is not None and target_resolution not in RESOLUTION_TABLE:
        raise ValueError(f"Unsupported target_resolution: {target_resolution}")
    if fps is not None and (isinstance(fps, bool) or not math.isfinite(float(fps)) or float(fps) <= 0):
        raise ValueError("fps must be a positive number")
    ffmpeg = resolve_tool("ffmpeg")
    dest = str(output_path(out_mp4))
    cmd = [ffmpeg, "-y", *_ffmpeg_input_args(input_path)]
    codec = _encoder(cmd, prefer_nvenc, hevc)
    norm = "loudnorm=I=-14:TP=-1.5:LRA=11"
    vfilter = None
    if target_resolution is not None:
        w, h = RESOLUTION_TABLE[target_resolution][aspect_ratio]
        vfilter = f"scale={w}:{h}:flags=lanczos:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1"
    if audio_path:
        should_mix = bool(mix_original) and _has_audio_stream(input_path)
        if should_mix:
            cmd += ["-i", str(audio_path)]
            amix = f"[0:a:0]apad[orig];[1:a:0]aloop=loop=-1:size=2e9[bgm];[orig][bgm]amix=inputs=2:duration=first:normalize=0,{norm}[mix]"
            if vfilter:
                cmd += ["-filter_complex", f"[0:v:0]{vfilter}[vout];{amix}", "-map", "[vout]", "-map", "[mix]"]
            else:
                cmd += ["-filter_complex", amix, "-map", "0:v:0", "-map", "[mix]"]
        else:
            cmd += ["-stream_loop", "-1", "-i", str(audio_path), "-map", "0:v:0", "-map", "1:a:0"]
            if vfilter:
                cmd += ["-vf", vfilter]
            cmd += ["-af", norm]
        cmd += ["-shortest"]
    else:
        cmd += ["-map", "0:v:0"]
        if vfilter:
            cmd += ["-vf", vfilter]
        cmd += ["-map", "0:a?", "-af", norm]
    if fps is not None:
        cmd += ["-r", str(fps)]
    return cmd + ["-c:v", codec, "-pix_fmt", "yuv420p", "-c:a", "aac", dest]


def build_making_of_command(before_media, after_media, out_mp4, aspect_ratio="16:9"):
    layouts = {
        "16:9": (640, 720, "hstack"),
        "9:16": (720, 640, "vstack"),
        "1:1": (540, 1080, "hstack"),
    }
    if aspect_ratio not in layouts:
        raise ValueError(f"Unsupported aspect_ratio: {aspect_ratio}")
    dest = str(output_path(out_mp4))
    w, h, layout = layouts[aspect_ratio]
    streams = []
    for i, label in enumerate(("Reference", "Final")):
        streams.append(f"[{i}:v]fps=50,scale={w}:{h}:force_original_aspect_ratio=decrease,"
                       f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,"
                       f"drawtext=text={label}:x=12:y=12:fontcolor=white:box=1:boxcolor=black[v{i}]")
    streams.append(f"[v0][v1]{layout}=shortest=1[v]")
    still = Path(before_media).suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
    before_args = ["-loop", "1", "-i", str(before_media)] if still else _ffmpeg_input_args(before_media)
    after_args = _ffmpeg_input_args(after_media)
    return [resolve_tool("ffmpeg"), "-y", *before_args, *after_args,
            "-filter_complex", ";".join(streams), "-map", "[v]", "-map",
            "1:a?", "-pix_fmt", "yuv420p", "-c:v", "libx264", dest]


STILLS = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
VIDEOS = (".mp4", ".mov", ".mkv", ".webm", ".avi")


def _within(root, path):
    _local_name(path)
    resolved = output_path(path)
    if not resolved.is_relative_to(root):
        raise ValueError(f"Path leaves project directory: {path}")
    return resolved


def _local_name(value):
    raw = str(value).replace("\\", "/")
    win = PureWindowsPath(raw)
    if (raw.startswith("//") or (win.drive and not re.match(r"^[a-zA-Z]:/", raw))
            or ":" in raw[len(win.drive):] or "\x00" in raw
            or any(PureWindowsPath(p).is_reserved() or p.rstrip(" .").upper() in ("CONIN$", "CONOUT$")
                   for p in raw.split("/"))):
        raise ValueError(f"Invalid local input: {value}")
    return Path(raw)


def readonly_input(root, value, declared=(), *, require_external=True):
    """Only exact plan declarations may cross the project boundary. Never follow redirects."""
    candidate = root / _local_name(value)
    path = Path(os.path.abspath(candidate))
    external = not path.is_relative_to(root)
    if external and not any(p and path == Path(os.path.abspath(root / _local_name(p))) for p in declared):
        raise ValueError(f"Path leaves project directory: {value}")
    for part in (*reversed(path.parents), path):
        if part.is_symlink() or part.is_junction():
            raise ValueError(f"Redirected input: {part}")
    resolved = _local_name(path.resolve())
    if resolved != path or (external and require_external and not path.is_file()):
        raise ValueError(f"Path leaves project directory without a regular declared file: {value}")
    return path


def _bind_references(root, plan, clips, sandbox):
    # Only record the name from DNA. It does not authorize opening an undeclared asset.
    def image_name(parent, ref):
        return Path(os.path.abspath(parent / _local_name(ref)))

    links = plan.get("ecosystem_links", {})
    dna = links.get("bunko_visual_dna_json")
    for index, (clip, shot) in enumerate(zip(clips, plan["shots"])):
        for key in ("clean_base_image", "start_ref_image", "end_ref_image"):
            value = shot.get(key)
            if value:
                path = readonly_input(root, value, [value]) if sandbox else (root / value).resolve()
                clip[key] = str(path)
        if shot.get("relay_from_prev_tail") and not shot.get("start_ref_image"):
            previous = clips[index-1]["shot_id"]
            relay = _within(root, root / "work" / "relays" / f"{previous}_tail.png")
            if relay.is_file():
                clip["start_ref_image"] = str(relay)
        character = shot.get("character_id") or links.get("bunko_character_id")
        if dna and character:
            path = readonly_input(root, dna, [dna]) if sandbox else root / dna
            clip.update(resolve_bunko_visual_dna(path, character, reference_resolver=image_name))


def _qa_report(root, shot_id, kind, media):
    path = _within(root, root / "qa" / f"{shot_id}.{kind}.json")
    if not path.exists():
        return None
    if path.stat().st_mtime_ns < media.stat().st_mtime_ns:
        raise ValueError(f"Stale QA report for {shot_id}: rerun qa-{kind} after replacing media")
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError(f"Invalid QA report: {path}")
    return data


def _seconds(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError(f"Invalid timeline time: {value}")
    return round(value, 6)


def select_media(root, shot):
    sid = shot["shot_id"]
    for ext in VIDEOS + STILLS:
        media = _within(root, root / "inbox" / f"{sid}{ext}")
        if media.is_file() and media.suffix.lower() == ext:
            break
    else:
        raise FileNotFoundError(f"Missing media for inbox/{sid}")

    processed = _within(root, root / "work" / "processed" / f"{sid}.mp4")
    fresh = processed.is_file() and processed.stat().st_mtime_ns >= media.stat().st_mtime_ns
    return media, processed if fresh else media


def _resolve_clip(root, shot):
    sid = shot["shot_id"]
    raw, media = select_media(root, shot)
    # QA is tied to the inbox take, not the time at which its patch was published.
    start, limit = 0., math.inf
    frames = _qa_report(root, sid, "frames", raw)
    if media != raw:
        timing = _within(root, media.with_suffix(".timing.json"))
        if timing.is_file():
            meta = json.loads(timing.read_text(encoding="utf-8"))
            if meta["mtime_ns"] == media.stat().st_mtime_ns:
                frames = meta
    if frames is not None:
        start = _seconds(frames.get("trim_start_sec"))
        limit = round(_seconds(frames.get("trim_end_sec")) - start, 6)
        if limit <= 0:
            raise ValueError(f"Empty QA window for {sid}")
    still = media.suffix.lower() in STILLS
    audio = _qa_report(root, sid, "audio", raw) or {}
    if any(type(audio[key]) is not bool for key in ("has_audio", "is_clean_asmr", "mute_original") if key in audio):
        raise ValueError(f"Invalid QA audio flags for {sid}")
    has_audio = not still and audio.get("has_audio", True)
    clean = not has_audio or audio.get("is_clean_asmr") is True
    mute = has_audio and (not clean or audio.get("mute_original", False))
    clip = dict(shot_id=sid, path=str(media), source_start_sec=start,
                duration_sec=min(_seconds(shot["duration_sec"]), limit),
                has_audio=has_audio, is_clean_asmr=clean, mute_original=mute)
    if has_audio and not mute:
        clip["asmr_path"] = str(media)
    if media != raw:
        clip.update(processed=True, raw_inbox_path=str(raw))
    if shot.get("audio_lead_sec"):
        clip["audio_lead_sec"] = shot["audio_lead_sec"]
    return clip, limit


def _timeline_music(root, links, bgm_project, wav_path, duration, sandbox, *, native_out=None):
    def resolve(path):
        if sandbox:
            return readonly_input(root, path, (links.get("muse_wish_project_json"), links.get("external_bgm_path")))
        return (root / path).resolve()

    if not (bgm_project or wav_path):
        bgm_project = links.get("muse_wish_project_json")
        external = links.get("external_bgm_path")
        if external and not bgm_project:
            if Path(external).suffix.lower() != ".wav":
                return [], str(resolve(external))
            wav_path = external
    if not (bgm_project or wav_path):
        return [], None
    project = resolve(bgm_project) if bgm_project else None
    if sandbox and project:
        # audio_sync resolves candidates before selecting a file. Check them before that lookup.
        data = json.loads(project.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError("Expected a music project object")
        for group in (data, data.get("exports"), data.get("artifacts")):
            if isinstance(group, dict):
                for key in ("audio_path", "audio_export_path", "wav", "export_master_wav", "master_wav", "master_whitebox_wav"):
                    if isinstance(group.get(key), str) and group[key]:
                        resolve(project.parent / _local_name(group[key]))
    grid = load_beat_grid(project,
                          resolve(wav_path) if wav_path else None, duration)
    if native_out is not None and grid.get("schema") == "MuseWish/beat-grid/1":
        native_out.update(grid)
    audio = grid["audio_path"] or links.get("external_bgm_path")
    return grid["beat_times_sec"], str(resolve(audio)) if audio else None


def _apply_beats(clips, limits, beats, max_shift):
    original = [0.]
    for clip in clips:
        original.append(round(original[-1] + clip["duration_sec"], 6))
    cuts = snap_cuts_to_beats(original[1:-1], [_seconds(t) for t in beats], _seconds(max_shift))
    times = original.copy()
    for i, cut in enumerate(cuts, 1):
        # Respect both neighboring windows, including the previous adjusted cut.
        if (0 < round(cut - times[i-1], 6) <= limits[i-1]
                and 0 < round(times[i+1] - cut, 6) <= limits[i]):
            times[i] = cut
    for i, clip in enumerate(clips):
        clip["start_sec"] = times[i]
        clip["duration_sec"] = round(times[i+1] - times[i], 6)
        clip["source_end_sec"] = round(clip["source_start_sec"] + clip["duration_sec"], 6)
    return times[-1]


def _write_manifest(path, clips):
    lines = ["ffconcat version 1.0"]
    for clip in clips:
        source = Path(clip["path"])
        # Relative names avoid drive letters being treated as URI schemes.
        name = source.as_posix()
        if source.drive == path.drive:
            name = Path(os.path.relpath(source, path.parent)).as_posix()
        escaped = name.replace("'", "'\\''")
        lines.append(f"file '{escaped}'")
        if source.suffix.lower() in VIDEOS:
            lines += [f"inpoint {clip['source_start_sec']:.6f}",
                      f"outpoint {clip['source_end_sec']:.6f}"]
        lines.append(f"duration {clip['duration_sec']:.6f}")
    staged = _within(path.parent, path.parent / f".fvd_tmp_{uuid.uuid4().hex}.ffconcat")
    try:
        atomic_write_text(staged, "\n".join(lines) + "\n")
        if validate_ffconcat_manifest(staged) != [Path(c["path"]) for c in clips]:
            raise ValueError("Unexpected media in compiled manifest")
        os.replace(staged, _within(path.parent, path))
    finally:
        staged.unlink(missing_ok=True)


def _arc_filter(transform, width, height):
    if not transform or transform["zoom"] <= 1.0001:
        return ""
    t = transform
    if (width, height) != (t["crop_w"], t["crop_h"]):
        t = narrative_lock.compute_arc_lock_transform(t["source_anchor_norm"], t["target_anchor_norm"],
                                                      t["zoom"], width, height)
    return (f",scale={t['scaled_w']}:{t['scaled_h']}:flags=lanczos,"
            f"crop={width}:{height}:{t['crop_x']}:{t['crop_y']}:exact=1,setsar=1")


def _sample_frames(path, fps, first, stop, size, transform=None):
    w, h = size
    if Path(path).suffix.lower() in STILLS:
        with Image.open(path) as image:
            frame = ImageOps.pad(image.convert("RGB"), size)
            if transform:
                t = narrative_lock.compute_arc_lock_transform(transform["source_anchor_norm"],
                    transform["target_anchor_norm"], transform["zoom"], w, h)
                x, y = t["crop_x"], t["crop_y"]
                frame = frame.resize((t["scaled_w"], t["scaled_h"])).crop((x, y, x+w, y+h))
            return [np.asarray(frame)] * (stop-first)
    filters = (f"fps={fps},scale={w}:{h}:force_original_aspect_ratio=decrease,"
               f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2" + _arc_filter(transform, w, h))
    cmd = [resolve_tool("ffmpeg"), "-v", "error", "-nostdin", "-protocol_whitelist", "file",
           "-ss", f"{first/fps:.8f}", "-i", str(path), "-frames:v", str(stop-first),
           "-vf", filters, "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"]
    data = subprocess.run(cmd, stdout=subprocess.PIPE, check=True).stdout
    return np.frombuffer(data, np.uint8).reshape(-1, h, w, 3)


def detect_media_anchor(path, fps, size, start=0., duration=0.):
    samples = []
    for index in sorted({round(start*fps), round((start + duration/2)*fps)}):
        frames = _sample_frames(path, fps, index, index+1, size)
        if len(frames):
            samples.append(narrative_lock.detect_arc_anchor(frames[0]))
    if not samples:
        raise ValueError(f"No anchor frames: {path}")
    return np.mean(samples, axis=0).tolist()


def _lock_timeline(plan, clips, limits, max_shift):
    config = plan.get("narrative_arc_lock", {})
    target = config.get("target_anchor_norm", narrative_lock.TARGET)
    fps = plan["fps"]
    size = RESOLUTION_TABLE["720p"][plan["aspect_ratio"]]
    for shot, clip, limit in zip(plan["shots"], clips, limits):
        start = clip["source_start_sec"]
        anchor = shot.get("arc_anchor_norm") or detect_media_anchor(
            clip["path"], fps, size, start, clip["duration_sec"])
        clip["arc_transform"] = narrative_lock.compute_arc_lock_transform(
            anchor, target, config.get("max_zoom", 1.14), *size)
        if len(anchor) == 3:
            clip["radius_norm"] = anchor[2]
        clip["trim_start_sec"] = start
        clip["trim_end_sec"] = round(start+limit, 6) if math.isfinite(limit) else clip["source_end_sec"]

    def read(clip, first, stop):
        return _sample_frames(clip["path"], fps, first, stop, tuple(n//4 for n in size), clip["arc_transform"])

    narrative_lock.optimize_narrative_cut_points(clips, read, fps, max_shift, target,
                                                 config.get("match_cut_weight", .6))


def compile_project_timeline(plan, project_dir, out_dir=None, *, beat_times=None,
                             bgm_project=None, wav_path=None, max_shift_sec=.18, sandbox=False):
    """Compile the inbox in plan order. Absent audio QA never authorizes original sound."""
    errors = validate_project_plan(plan)
    if errors:
        raise ValueError("\n".join(errors))
    root = output_path(project_dir)
    dest = _within(root, root / "work") if out_dir is None else output_path(out_dir)
    if sandbox:
        dest = _within(root, dest)
        links = plan.get("ecosystem_links", {})
        for key in ("external_bgm_path", "muse_wish_project_json", "bunko_visual_dna_json", "vocal_dry_path"):
            if links.get(key):
                readonly_input(root, links[key], [links[key]])
    manifest = _within(dest, dest / "timeline.ffconcat")
    clips_path = _within(dest, dest / "clips.json")
    clips, limits = zip(*(_resolve_clip(root, shot) for shot in plan["shots"]))
    clips = list(clips)
    _bind_references(root, plan, clips, sandbox)
    duration = sum(clip["duration_sec"] for clip in clips)
    native = {}
    grid, audio = _timeline_music(root, plan.get("ecosystem_links", {}), bgm_project, wav_path,
                                  duration, sandbox, native_out=native)
    if audio and Path(audio).suffix.lower() not in (".wav", ".mp3", ".m4a", ".aac", ".flac"):
        raise ValueError(f"Invalid BGM path: {audio}")
    duration = _apply_beats(clips, limits, grid if beat_times is None else beat_times, max_shift_sec)
    if plan["mode"] == "narrative_cut" and plan.get("narrative_arc_lock", {}).get("enabled", True):
        _lock_timeline(plan, clips, limits, max_shift_sec)
    _write_manifest(manifest, clips)
    atomic_write_text(clips_path, json.dumps(clips, ensure_ascii=False, indent=2))
    return dict(manifest_path=str(manifest), clips_path=str(clips_path), clips=clips,
                duration_sec=duration, audio_path=audio, beat_grid=native or None)


def upscale_frame_directory(frames_dir, out_dir, mode="tvc_trailer", allow_over_300=False):
    """Stage and verify a complete frame set before publishing any ESRGAN output."""
    source = Path(frames_dir).resolve()
    frames = list(source.iterdir())
    if not frames or any(not f.is_file() or f.suffix.lower() not in STILLS for f in frames):
        raise ValueError("Expected an image-only frame directory")
    total = len(frames)
    route = decide_compute_route(total)
    if route["target"] != "local_5070" and not allow_over_300:
        raise ValueError(f"{total} frames: use colab-pack or explicitly pass --allow-over-300")
    dest = output_path(out_dir)
    if dest.is_relative_to(source):
        raise ValueError("Upscale output overlaps source directory")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".fvd_upscale_") as tmp:
        stage = output_path(tmp)
        cmd = build_upscale_command(source, stage, mode)
        subprocess.run(cmd, check=True)
        rendered = list(stage.iterdir())
        if len(rendered) != total or any(not p.is_file() or p.suffix.lower() not in STILLS
                                         or not p.stat().st_size for p in rendered):
            raise ValueError(f"Incomplete upscale: expected {total} images")
        targets = [(_within(stage, p), _within(dest, dest / p.name)) for p in rendered]
        dest.mkdir(parents=True, exist_ok=True)
        for src, dst in targets:
            os.replace(src, dst)
    return dict(total_frames=total, target="local_5070", recommended_target=route["target"], out_dir=str(dest))


def _audio_range(clip, start, duration, lead, total):
    shifted = start + lead
    skip = max(0, -shifted)
    source = clip.get("source_start_sec", 0) + skip
    available = clip.get("trim_end_sec", clip.get("source_end_sec", source+duration)) - source
    return max(0, shifted), source, min(duration-skip, total-max(0, shifted), available)


def _timestamp(seconds):
    hours, rest = divmod(round(seconds*1000), 3600000)
    minutes, rest = divmod(rest, 60000)
    seconds, millis = divmod(rest, 1000)
    return f"{hours:02}:{minutes:02}:{seconds:02},{millis:03}"


def export_srt_subtitles(plan, resolved_clips, out_srt):
    shots = {s["shot_id"]: s for s in plan["shots"]}
    entries = []
    end = 0.
    for clip in resolved_clips:
        shot = shots[clip["shot_id"]]
        start = clip.get("start_sec", end)
        end = start + clip.get("duration_sec", shot["duration_sec"])
        line = "\n".join(part.strip() for part in shot.get("subtitle_line", "").splitlines() if part.strip())
        if line:
            entries.append(f"{len(entries)+1}\n{_timestamp(start)} --> {_timestamp(end)}\n{line}\n\n")
    return atomic_write_text(out_srt, "".join(entries)) if entries else None


def assemble_timeline(plan, timeline, out_mp4, *, preview=False, prefer_nvenc=True):
    """Decode separately for frame-accurate inpoints, stills and heterogeneous audio."""
    dest = output_path(out_mp4)
    target_res = "720p" if preview else plan.get("target_resolution", "4k")
    width, height = RESOLUTION_TABLE[target_res][plan["aspect_ratio"]]
    fps = plan["fps"]
    total = min(2., timeline["duration_sec"]) if preview else timeline["duration_sec"]
    clips = [c for c in timeline["clips"] if c["start_sec"] < total]
    bgm = timeline.get("audio_path")
    sound = bool(bgm) or any(c.get("asmr_path") for c in clips)
    leads = {shot["shot_id"]: shot.get("audio_lead_sec", 0.) for shot in plan["shots"]}
    voices = [c for c in timeline["clips"] if c.get("asmr_path") and not c.get("mute_original")]
    shifted = any(c.get("audio_lead_sec", leads[c["shot_id"]]) for c in voices)
    sound = sound or shifted
    concat_audio = sound and not shifted
    cmd = [resolve_tool("ffmpeg"), "-nostdin", "-v", "error", "-y"]
    filters, inputs = [], []
    for i, clip in enumerate(clips):
        path = clip["path"]
        ext = Path(path).suffix.lower()
        duration = min(clip["duration_sec"], total - clip["start_sec"])
        cmd += ["-protocol_whitelist", "file"]
        if ext in STILLS:
            cmd += ["-f", "image2", "-pattern_type", "none", "-loop", "1", "-framerate", str(fps)]
        else:
            demuxer = {".mp4": "mov", ".mov": "mov", ".mkv": "matroska", ".webm": "matroska", ".avi": "avi"}
            cmd += ["-f", demuxer[ext], "-ss", f"{clip['source_start_sec']:.6f}"]
        cmd += ["-t", f"{duration:.6f}", "-i", path]
        if i == 0:
            codec = _encoder(cmd, prefer_nvenc, False)
        sharpen = ",cas=0.4" if preview else ""
        arc = _arc_filter(clip.get("arc_transform"), width, height)
        filters.append(f"[{i}:v:0]setpts=PTS-STARTPTS,fps={fps},"
                       f"scale={width}:{height}:flags=lanczos:force_original_aspect_ratio=decrease,"
                       f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1{arc},format=yuv420p{sharpen},"
                       f"tpad=stop_mode=clone:stop_duration={duration:.6f},trim=duration={duration:.6f}[v{i}]")
        inputs.append(f"[v{i}]")
        if concat_audio:
            audio = (f"[{i}:a:0]aformat=sample_rates=48000:channel_layouts=stereo,apad"
                     if clip.get("asmr_path") and not clip["mute_original"] else "anullsrc=r=48000:cl=stereo")
            filters.append(f"{audio},atrim=duration={duration:.6f},asetpts=PTS-STARTPTS[a{i}]")
            inputs.append(f"[a{i}]")
    filters.append(f"{''.join(inputs)}concat=n={len(clips)}:v=1:a={int(concat_audio)}[video]"
                   + ("[orig]" if concat_audio else ""))
    if sound:
        index = len(clips)
        mix = "[orig]"
        if shifted:
            filters.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={total:.6f}[orig]")
            for clip in voices:
                lead = clip.get("audio_lead_sec", leads[clip["shot_id"]])
                start, source, length = _audio_range(clip, clip["start_sec"], clip["duration_sec"], lead, total)
                if length <= 0:
                    continue
                fade = min(.025, length/2)
                cmd += ["-protocol_whitelist", "file", "-ss", f"{source:.6f}", "-t", f"{length:.6f}",
                        "-i", clip["asmr_path"]]
                filters.append(f"[{index}:a:0]aformat=sample_rates=48000:channel_layouts=stereo,"
                               f"atrim=duration={length:.6f},asetpts=PTS-STARTPTS,afade=t=in:d={fade:.6f},"
                               f"afade=t=out:st={length-fade:.6f}:d={fade:.6f},"
                               f"adelay={round(start*48000)}S:all=1[voice{index}]")
                mix += f"[voice{index}]"
                index += 1
        if bgm:
            demuxer = {".wav": "wav", ".mp3": "mp3", ".m4a": "mov", ".aac": "aac", ".flac": "flac"}
            cmd += ["-protocol_whitelist", "file", "-f", demuxer[Path(bgm).suffix.lower()],
                    "-t", f"{total:.6f}", "-i", bgm]
            filters.append(f"[{index}:a:0]aresample=48000,aloop=loop=-1:size={math.ceil(total*48000)},"
                           f"atrim=duration={total:.6f}[bgm]")
            mix += "[bgm]"
        count = 1 + index - len(clips) + int(bool(bgm))
        if count > 1:
            mix += f"amix=inputs={count}:duration=first:normalize=0,"
        filters.append(mix + "loudnorm=I=-14:TP=-1.5:LRA=11[audio]")
    cmd += ["-filter_complex", ";".join(filters), "-map", "[video]", "-c:v", codec, "-pix_fmt", "yuv420p", "-r", str(fps)]
    if sound:
        cmd += ["-map", "[audio]", "-c:a", "aac", "-ar", "48000"]
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = _within(dest.parent, dest.parent / f".fvd_tmp_{uuid.uuid4().hex}.mp4")
    try:
        subprocess.run([*cmd, "-t", f"{total:.6f}", str(tmp)], check=True)
        if not preview:
            export_srt_subtitles(plan, clips, _within(dest.parent, dest.with_suffix(".srt")))
        os.replace(tmp, _within(dest.parent, dest))
    finally:
        tmp.unlink(missing_ok=True)
    return dest


def export_lyric_srt(grid, target):
    if __package__:
        from .stage1 import lyric_cues
    else:
        from stage1 import lyric_cues
    cues = [f"{i}\n{_timestamp(start / 1000)} --> {_timestamp(end / 1000)}\n{line}\n\n"
            for i, (start, end, line) in enumerate(lyric_cues(grid), 1)]
    if not cues:
        raise ValueError("No timed lyrics found")
    return atomic_write_text(target, "".join(cues))


def export_jianying_draft_minimal(plan, resolved_clips, out_draft_dir, *, audio_path=None,
                                   beat_grid=None, project_dir=None):
    errors = validate_project_plan(plan, out_draft_dir)
    if errors:
        raise ValueError("\n".join(errors))
    dest = output_path(out_draft_dir)
    def uid():
        return str(uuid.uuid4()).upper()
    tracks = {key:dict(id=uid(), type=typ, segments=[]) for key, typ in
              (("video","video"), ("card","video"), ("asmr","audio"), ("bgm","audio"))}
    materials = {"videos": [], "audios": []}

    def add(track, media, start, duration, source_start=0):
        if duration <= 0 or min(start, source_start) < 0:
            raise ValueError("Invalid clip time range")
        material_id = uid()
        is_audio = tracks[track]["type"] == "audio"
        material_type = "photo" if Path(media).suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"} else "video"
        materials["audios" if is_audio else "videos"].append(
            dict(id=material_id, type="extract_music" if is_audio else material_type,
                 path=str(Path(media).resolve()), duration=source_start+duration))
        tracks[track]["segments"].append(dict(id=uid(), material_id=material_id,
            source_timerange=dict(start=source_start, duration=duration),
            target_timerange=dict(start=start, duration=duration)))

    if not isinstance(resolved_clips, list):
        raise ValueError("resolved_clips must be a list")
    planned_ids = {shot["shot_id"] for shot in plan["shots"]}
    by_id = {}
    for clip in resolved_clips:
        if not isinstance(clip, dict) or not isinstance(clip.get("shot_id"), str) or not clip["shot_id"].strip():
            raise ValueError("Each resolved clip must be an object with a non-empty shot_id")
        if not isinstance(clip.get("path"), str) or not clip["path"].strip():
            raise ValueError(f"Resolved clip {clip['shot_id']} requires a non-empty path")
        sid = clip["shot_id"]
        if sid in by_id:
            raise ValueError(f"Duplicate resolved clip shot_id: {sid}")
        if sid not in planned_ids:
            raise ValueError(f"Unknown clip shot_id not in plan: {sid}")
        by_id[sid] = clip
    total = sum(by_id.get(s["shot_id"], {}).get("duration_sec", s["duration_sec"]) for s in plan["shots"])
    time = 0
    for shot in plan["shots"]:
        sid = shot["shot_id"]
        if sid not in by_id:
            raise ValueError(f"Unresolved clip: {sid}")
        clip = by_id[sid]
        duration = round(clip.get("duration_sec", shot["duration_sec"])*1_000_000)
        start = round(clip.get("source_start_sec", 0)*1_000_000)
        visual_track = "video" if shot["kind"].startswith("flow_") or shot["kind"] == "colab_3d_v2v_shot" else "card"
        add(visual_track, clip["path"], time, duration, start)
        if transform := clip.get("arc_transform"):
            zoom = transform["zoom"]
            dx, dy = transform["jianying_transform_xy"]
            tracks[visual_track]["segments"][-1]["clip"] = dict(scale=dict(x=zoom, y=zoom), transform=dict(x=dx, y=dy))
        if line := "\n".join(part.strip() for part in shot.get("subtitle_line", "").splitlines() if part.strip()):
            if "text" not in tracks:
                tracks["text"] = dict(id=uid(), type="text", segments=[])
                materials["texts"] = []
            text_id = uid()
            materials["texts"].append(dict(id=text_id, type="text", content=json.dumps({"text": line}, ensure_ascii=False)))
            tracks["text"]["segments"].append(dict(id=uid(), material_id=text_id,
                target_timerange=dict(start=time, duration=duration), source_timerange=dict(start=0, duration=duration)))
        if clip.get("mute_original") or clip.get("asmr_path"):
            tracks[visual_track]["segments"][-1]["volume"] = 0.0
        if clip.get("asmr_path") and clip.get("is_clean_asmr") is True and not clip.get("mute_original"):
            offset, source, length = _audio_range(clip, time/1e6, duration/1e6, shot.get("audio_lead_sec", 0), total)
            if round(length*1e6) > 0:
                add("asmr", clip["asmr_path"], round(offset*1e6), round(length*1e6), round(source*1e6))
        time += duration
    links = plan.get("ecosystem_links", {})
    bgm = audio_path or links.get("external_bgm_path")
    if project_dir is not None:
        root = Path(project_dir).resolve()
        if bgm:
            bgm = readonly_input(root, bgm, [bgm])
        if beat_grid is None and links.get("muse_wish_project_json"):
            beat_grid = {}
            _timeline_music(root, links, None, None, total, True, native_out=beat_grid)
    if beat_grid and beat_grid.get("words"):
        if __package__:
            from .stage1 import lyric_cues
        else:
            from stage1 import lyric_cues
        lyrics = dict(id=uid(), type="text", name="MuseWish", segments=[])
        for start_ms, end_ms, text in lyric_cues(beat_grid):
            start = start_ms * 1000
            duration = min(end_ms * 1000, time) - start
            if duration <= 0:
                continue
            text_id = uid()
            materials.setdefault("texts", []).append(dict(id=text_id, type="text",
                content=json.dumps({"text": text}, ensure_ascii=False)))
            lyrics["segments"].append(dict(id=uid(), material_id=text_id,
                target_timerange=dict(start=start, duration=duration), source_timerange=dict(start=0, duration=duration)))
        if lyrics["segments"]:
            tracks["lyrics"] = lyrics
    if bgm:
        add("bgm", bgm, 0, time)
    draft_id = uid()
    width, height = {"9:16":(1080,1920), "16:9":(1920,1080), "1:1":(1080,1080)}[plan["aspect_ratio"]]
    data = dict(id=draft_id, duration=time, fps=plan["fps"], canvas_config=dict(width=width,height=height),
                materials=materials, tracks=list(tracks.values()))
    meta = dict(draft_id=draft_id, draft_name=plan.get("title", plan["project_id"]),
                draft_fold_path=str(dest), tm_duration=time)
    content_dest = _within(dest, dest / "draft_content.json")
    meta_dest = _within(dest, dest / "draft_meta_info.json")
    dest.mkdir(parents=True, exist_ok=True)
    atomic_write_text(content_dest, json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    atomic_write_text(meta_dest, json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    export_srt_subtitles(plan, [by_id[s["shot_id"]] for s in plan["shots"]], _within(dest, dest / "subtitles.srt"))
    if "lyrics" in tracks:
        export_lyric_srt(beat_grid, _within(dest, dest / "lyrics.srt"))
    return dest
