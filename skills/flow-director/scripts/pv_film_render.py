"""Fixed, three-second Pack_04 H.264/AAC renderer; no path or command language in a plan."""
from __future__ import annotations

from hashlib import sha256
import json
from math import ceil, cos, floor, radians, sin
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Event, Timer

from PIL import Image, ImageChops, ImageFilter

from .comp_render_driver import BACKGROUND_RGB, MAX_MP4_BYTES, TIME_SCALE, Mp4Blob, _mp4_boxes, _snapshot
from .comp_sampling import AudioCues, FrameSample, RgbaSprite, sample_frame
from .comp_scene import Scene
from .fast_assembler import resolve_tool
from .pv_project_assets import PvInputError

_ENCODE_SECONDS = 150


def _images(sprites: dict[str, RgbaSprite]) -> dict[str, Image.Image]:
    return {key: Image.frombytes("RGBA", (s.width, s.height), s.rgba) for key, s in sprites.items()}


def _sprite(layer, source, width, height):
    # Input resolution affects detail, not the authored billboard height or aspect ratio.
    units = (10 if layer.asset in ("book_back", "book_cover") else 8) / source.height
    sx, sy = (scale * units for scale in layer.scale)
    angle = radians(layer.rotation_deg)
    c, s = cos(angle), sin(angle)
    cx, cy = layer.center
    rx = (abs(c) * sx * source.width + abs(s) * sy * source.height) / 2 + 1
    ry = (abs(s) * sx * source.width + abs(c) * sy * source.height) / 2 + 1
    x, y = max(0, floor(cx - rx)), max(0, floor(cy - ry))
    right, bottom = min(width, ceil(cx + rx)), min(height, ceil(cy + ry))
    if right <= x or bottom <= y:
        return None
    matrix = (c / sx, s / sx, source.width / 2 + (c * (x - cx) + s * (y - cy)) / sx,
              -s / sy, c / sy, source.height / 2 + (c * (y - cy) - s * (x - cx)) / sy)
    tile = source.transform((right - x, bottom - y), Image.Transform.AFFINE, matrix, Image.Resampling.BILINEAR)
    alpha = tile.getchannel("A")
    if layer.opacity != 1:
        alpha = alpha.point([round(value * layer.opacity) for value in range(256)])
    return (x, y, right, bottom), tile, alpha


def _glow(canvas: Image.Image, age: int | None) -> Image.Image:
    if age is None or not 0 <= age < 3:
        return canvas
    # Threshold AFTER compositing on the dark canvas: hidden RGB never seeds light.
    seed = canvas.convert("L").point([max(0, min(255, (i - 84) * 2)) for i in range(256)])
    for radius, strength in ((4, 3), (18, 1)):
        field = seed.filter(ImageFilter.BoxBlur(radius)).point([i * strength * (3 - age) // 12 for i in range(256)])
        canvas = ImageChops.screen(canvas, field.convert("RGB"))
    return canvas


def _raster(frame: FrameSample, images: dict[str, Image.Image]) -> bytes:
    canvas = Image.new("RGB", (frame.width, frame.height), BACKGROUND_RGB)
    matte = None
    for layer in frame.layers:
        if layer.blend != "normal" or layer.blur_px or (layer.matte and
                (layer.matte.mode != "alpha" or layer.matte.source_layer != "portrait_matte")):
            raise PvInputError("unsupported_pv_film_layer")
        projected = _sprite(layer, images[layer.asset], frame.width, frame.height)
        if projected is None:
            continue
        box, tile, alpha = projected
        if not layer.draw:
            if layer.id != "portrait_matte" or layer.matte:
                raise PvInputError("unsupported_pv_film_matte")
            matte = Image.new("L", canvas.size, 0)
            matte.paste(alpha, box[:2])
            continue
        if layer.matte:
            if matte is None:
                continue  # clipped matte is transparent
            alpha = ImageChops.multiply(alpha, matte.crop(box))
        canvas.paste(tile.convert("RGB"), box[:2], alpha)
    return _glow(canvas, frame.peak_age_frames).tobytes()


def _verify(root: Path, w: int, h: int, fps: int, rate: int, channels: int) -> None:
    probe = subprocess.run([
        resolve_tool("ffprobe"), "-v", "error", "-threads", "1", "-protocol_whitelist", "file", "-f", "mov",
        "-show_streams", "-show_frames", "-show_entries",
        "stream=codec_type,codec_name,width,height,pix_fmt,time_base,duration_ts,sample_rate,channels:frame=media_type,pts",
        "-of", "json", "film.mp4",
    ], cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30, check=True)
    if probe.stderr or len(probe.stdout) > 512 * 1024:
        raise PvInputError("pv_film_probe_failed")
    try:
        info = json.loads(probe.stdout)
        video, audio = info["streams"]
        timestamps = [f["pts"] for f in info["frames"] if f["media_type"] == "video"]
        samples = [f["pts"] for f in info["frames"] if f["media_type"] == "audio"]
        if ((video["codec_type"], video["codec_name"], video["width"], video["height"], video["pix_fmt"],
             video["time_base"], video["duration_ts"]) != ("video", "h264", w, h, "yuv420p", f"1/{TIME_SCALE}", 3 * TIME_SCALE)
                or timestamps != [i * (TIME_SCALE // fps) for i in range(fps * 3)]
                or (audio["codec_type"], audio["codec_name"], audio["sample_rate"], audio["channels"], audio["time_base"])
                != ("audio", "aac", str(rate), channels, f"1/{rate}")
                or abs(audio["duration_ts"] - 3 * rate) > 1024 or not samples or samples[0] != 0
                or not 3 * rate - 1024 <= samples[-1] < 3 * rate
                or any(b - a != 1024 for a, b in zip(samples, samples[1:]))):
            raise PvInputError("pv_film_probe_mismatch")
    except (TypeError, ValueError, KeyError, IndexError):
        raise PvInputError("pv_film_probe_mismatch") from None


def _encode(root: Path, frame_at, w: int, h: int, fps: int, rate: int) -> str:
    command = [
        resolve_tool("ffmpeg"), "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-filter_threads", "1",
        "-protocol_whitelist", "pipe", "-f", "rawvideo", "-pixel_format", "rgb24", "-video_size", f"{w}x{h}",
        "-framerate", str(fps), "-i", "pipe:0", "-protocol_whitelist", "file", "-f", "wav", "-i", "master.wav",
        "-map", "0:v:0", "-map", "1:a:0", "-map_metadata", "-1", "-map_chapters", "-1", "-sn", "-dn",
        "-vf", "scale=flags=accurate_rnd+bitexact,format=yuv420p", "-c:v", "libx264", "-threads:v", "1",
        "-x264-params", "threads=1:lookahead-threads=1:sliced-threads=0", "-preset", "veryfast", "-crf", "18",
        "-flags:v", "+bitexact", "-maxrate", "8M", "-bufsize", "8M", "-bf", "0", "-fps_mode", "passthrough",
        "-video_track_timescale", str(TIME_SCALE), "-af", f"atrim=end_sample={3 * rate}", "-c:a", "aac",
        "-b:a", "128k", "-flags:a", "+bitexact", "-fflags", "+bitexact", "-movflags", "+faststart",
        "-fs", str(MAX_MP4_BYTES), "-f", "mp4", "film.mp4",
    ]
    source = sha256()
    expired = Event()
    with subprocess.Popen(command, cwd=root, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, shell=False) as process:
        def abort():
            expired.set()
            try:
                process.kill()
            except OSError:
                pass

        timer = Timer(_ENCODE_SECONDS, abort)
        timer.start()
        try:
            for i in range(fps * 3):
                if expired.is_set() or process.poll() is not None:
                    raise PvInputError("pv_film_encoder_stopped")
                raw = frame_at(i)
                if type(raw) is not bytes or len(raw) != w * h * 3 or process.stdin.write(raw) != len(raw):
                    raise PvInputError("pv_film_frame_incomplete")
                source.update(raw)
                del raw
            process.stdin.close()
            if process.wait(timeout=_ENCODE_SECONDS) or expired.is_set():
                raise PvInputError("pv_film_encode_failed")
        finally:
            timer.cancel()
            timer.join()
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
    return source.hexdigest()


def render_film(scene: Scene, sprites: dict[str, RgbaSprite], audio: AudioCues, master: bytes,
                channels: int, width: int, height: int, fps: int) -> Mp4Blob:
    """Only called after the approved pair and installed recipe have been validated."""
    if ((width, height, fps) not in ((1920, 1080, 60), (1080, 1920, 50)) or scene.duration_ms != 3000
            or scene.adjustments or [layer.id for layer in scene.comp_layers]
            != ["paper_depth", "book_page", "portrait_matte", "portrait"]
            or [fx.kind for fx in scene.camera.effects] != ["impact_wiggle"]
            or [fx.kind for layer in scene.comp_layers for fx in layer.effects] != ["lip_sync"]):
        raise PvInputError("unsupported_pv_film_recipe")
    images = _images(_snapshot(scene, sprites))

    def frame_at(i):
        return _raster(sample_frame(scene, i, fps, width, height, audio), images)

    try:
        with TemporaryDirectory(prefix="flow_pv_film_") as scratch:
            root = Path(scratch)
            (root / "master.wav").write_bytes(master)
            source_sha = _encode(root, frame_at, width, height, fps, audio.rate)
            with (root / "film.mp4").open("rb") as fp:
                data = fp.read(MAX_MP4_BYTES + 1)
            if not 0 < len(data) < MAX_MP4_BYTES or not _mp4_boxes(data):
                raise PvInputError("pv_film_invalid_mp4")
            _verify(root, width, height, fps, audio.rate, channels)
    except (OSError, subprocess.SubprocessError):
        raise PvInputError("pv_film_media_failed") from None
    return Mp4Blob(data, width, height, fps, fps * 3, source_sha, sha256(data).hexdigest())
