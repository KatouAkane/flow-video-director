"""Local media tool discovery, argv builders and layered draft export."""
import json
import math
import os
import re
import shutil
import subprocess
import uuid
from pathlib import Path

if __package__:
    from .quote_gate import atomic_write_text, output_path, validate_project_plan
else:
    from quote_gate import atomic_write_text, output_path, validate_project_plan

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
        if not ai:
            candidates.append(Path(r"D:\lenovo\Documents\oopz")/exe)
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


def export_jianying_draft_minimal(plan, resolved_clips, out_draft_dir):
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
    time = 0
    for shot in plan["shots"]:
        sid = shot["shot_id"]
        if sid not in by_id:
            raise ValueError(f"Unresolved clip: {sid}")
        clip = by_id[sid]
        duration = round(clip.get("duration_sec", shot["duration_sec"])*1_000_000)
        start = round(clip.get("source_start_sec", 0)*1_000_000)
        add("video" if shot["kind"].startswith("flow_") else "card", clip["path"], time, duration, start)
        if clip.get("asmr_path") and clip.get("is_clean_asmr") is True:
            add("asmr", clip["asmr_path"], time, duration, start)
        time += duration
    bgm = plan.get("ecosystem_links", {}).get("external_bgm_path")
    if bgm:
        add("bgm", bgm, 0, time)
    draft_id = uid()
    width, height = {"9:16":(1080,1920), "16:9":(1920,1080), "1:1":(1080,1080)}[plan["aspect_ratio"]]
    data = dict(id=draft_id, duration=time, fps=plan["fps"], canvas_config=dict(width=width,height=height),
                materials=materials, tracks=list(tracks.values()))
    meta = dict(draft_id=draft_id, draft_name=plan.get("title", plan["project_id"]),
                draft_fold_path=str(dest), tm_duration=time)
    content_dest = output_path(dest / "draft_content.json")
    meta_dest = output_path(dest / "draft_meta_info.json")
    dest.mkdir(parents=True, exist_ok=True)
    atomic_write_text(content_dest, json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    atomic_write_text(meta_dest, json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return dest
