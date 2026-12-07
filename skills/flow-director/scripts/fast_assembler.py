"""Local media tool discovery, argv builders and layered draft export."""
import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path

if __package__:
    from .quote_gate import output_path, validate_project_plan
else:
    from quote_gate import output_path, validate_project_plan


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


def build_upscale_command(input_path, output, mode="tvc_trailer", preview=False, aspect_ratio="16:9"):
    dest = str(output_path(output))
    if preview:
        size = {"9:16":"2160:3840", "16:9":"3840:2160", "1:1":"2160:2160"}[aspect_ratio]
        return [resolve_tool("ffmpeg"), "-y", "-i", str(input_path), "-t", "2", "-vf",
                f"scale={size}:flags=lanczos,cas=0.4", dest]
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
                                  fps=None, mix_original=False):
    ffmpeg = resolve_tool("ffmpeg")
    dest = str(output_path(out_mp4))
    cmd = [ffmpeg, "-y"]
    if str(input_path).lower().endswith(".ffconcat"):
        cmd += ["-f", "concat", "-safe", "0"]
    cmd += ["-i", str(input_path)]
    codec = _encoder(cmd, prefer_nvenc, hevc)
    norm = "loudnorm=I=-14:TP=-1.5:LRA=11"
    if audio_path:
        cmd += ["-stream_loop", "-1", "-i", str(audio_path), "-map", "0:v:0"]
        if mix_original:
            cmd += ["-filter_complex", f"[0:a][1:a]amix=inputs=2:duration=longest,{norm}[mix]", "-map", "[mix]"]
        else:
            cmd += ["-map", "1:a:0", "-af", norm]
        cmd += ["-shortest"]
    else:
        cmd += ["-map", "0:v:0", "-map", "0:a?", "-af", norm]
    if fps:
        cmd += ["-r", str(fps)]
    return cmd + ["-c:v", codec, "-pix_fmt", "yuv420p", "-c:a", "aac", dest]


def build_making_of_command(before_media, after_media, out_mp4, aspect_ratio="16:9"):
    vertical = aspect_ratio == "9:16"
    w, h = (720, 640) if vertical else (640, 720)
    streams = []
    for i, label in enumerate(("Reference", "Final")):
        streams.append(f"[{i}:v]fps=50,scale={w}:{h}:force_original_aspect_ratio=decrease,"
                       f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,"
                       f"drawtext=text={label}:x=12:y=12:fontcolor=white:box=1:boxcolor=black[v{i}]")
    layout = "vstack" if vertical else "hstack"
    streams.append(f"[v0][v1]{layout}=shortest=1[v]")
    still = Path(before_media).suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
    return [resolve_tool("ffmpeg"), "-y", *(["-loop", "1"] if still else []), "-i", str(before_media),
            "-i", str(after_media), "-filter_complex", ";".join(streams), "-map", "[v]", "-map",
            "1:a?", "-pix_fmt", "yuv420p", "-c:v", "libx264", str(output_path(out_mp4))]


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

    by_id = {clip["shot_id"]:clip for clip in resolved_clips}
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
    dest.mkdir(parents=True, exist_ok=True)
    for filename, value in (("draft_content.json", data), ("draft_meta_info.json", meta)):
        output_path(dest/filename).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    return dest
