"""Bounded local F2 proof driver, separate from the Studio and pack registry.

Scene JSON names logical asset IDs only. The trusted caller supplies complete,
immutable RGBA and optional PCM snapshots already authorized for this project.
This driver opens no input files. Its only output is an in-memory video blob;
the encoder gets one private temporary file, deleted before the blob returns.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic

from .comp_sampling import AudioCues, FPS, MAX_REFERENCE_PIXELS, RgbaSprite, reference_rgba, sample_frame
from .comp_scene import Scene, parse_scene
from .fast_assembler import resolve_tool

MAX_EDGE = 512
MAX_FRAMES = 240
MAX_FRAME_PIXELS = 2_000_000  # aggregate, not per frame
MAX_BLEND_WORK = 12_000_000  # frame pixels times layer count
MAX_SPRITE_BYTES = 4 * 1024**2
MAX_MP4_BYTES = 8 * 1024**2
RENDER_SECONDS = 30
ENCODE_SECONDS = 20
TIME_SCALE = 60_000  # integer frame PTS for each supported FPS
BACKGROUND_RGB = (16, 20, 28)


class PreviewError(ValueError):
    """Fixed messages only, without scene content, paths or encoder stderr."""


@dataclass(frozen=True, slots=True)
class Mp4Blob:
    data: bytes = field(repr=False)
    width: int
    height: int
    fps: int
    frame_count: int
    source_rgb_sha256: str
    sha256: str
    mime: str = "video/mp4"


def _raster_budget(scene: Scene, fps: int, width: int, height: int) -> int:
    if (type(fps) is not int or fps not in FPS
            or any(type(n) is not int or not 16 <= n <= MAX_EDGE or n % 2 for n in (width, height))
            or width * height > MAX_REFERENCE_PIXELS):
        raise PreviewError("Invalid local preview geometry")
    count = (scene.duration_ms * fps + 999) // 1000
    area = width * height * count
    if (not 1 <= count <= MAX_FRAMES or area > MAX_FRAME_PIXELS
            or area * len(scene.comp_layers) > MAX_BLEND_WORK):
        raise PreviewError("Local preview raster budget exceeded")
    return count


def _supported(scene: Scene) -> None:
    if (scene.adjustments or any(fx.kind != "impact_wiggle" for fx in scene.camera.effects)
            or any(layer.blur_px != 0 or any(fx.kind != "lip_sync" for fx in layer.effects)
                   or any(track.property == "blur_px" and any(key.value != 0 for key in track.keys)
                          for track in layer.tracks)
                   for layer in scene.comp_layers)):
        raise PreviewError("Effect is not rendered by the local preview")


def _snapshot(scene: Scene, sprites: dict[str, RgbaSprite]) -> dict[str, RgbaSprite]:
    expected = {asset.id for asset in scene.assets}
    if type(sprites) is not dict or len(sprites) != len(expected) or sprites.keys() != expected:
        raise PreviewError("Invalid sprite snapshot coverage")
    snapshot = sprites.copy()
    total = 0
    for sprite in snapshot.values():
        if (type(sprite) is not RgbaSprite
                or any(type(n) is not int or not 1 <= n <= MAX_EDGE for n in (sprite.width, sprite.height))
                or sprite.width * sprite.height > MAX_REFERENCE_PIXELS or type(sprite.rgba) is not bytes
                or len(sprite.rgba) != sprite.width * sprite.height * 4):
            raise PreviewError("Invalid sprite snapshot shape")
        total += len(sprite.rgba)
        if total > MAX_SPRITE_BYTES:
            raise PreviewError("Local preview sprite budget exceeded")
    return snapshot


def _rgb_frame(scene: Scene, sprites: dict[str, RgbaSprite], ordinal: int,
               fps: int, width: int, height: int, audio: AudioCues | None) -> bytes:
    state = sample_frame(scene, ordinal, fps, width, height, audio)
    rgba = reference_rgba(state, sprites)
    opaque = bytearray(width * height * 3)
    for src in range(0, len(rgba), 4):
        alpha = rgba[src + 3]
        dst = src // 4 * 3
        for channel, background in enumerate(BACKGROUND_RGB):
            opaque[dst + channel] = (rgba[src + channel] * alpha + background * (255 - alpha) + 127) // 255
    return bytes(opaque)


def _mp4_boxes(data: bytes) -> bool:
    required = (b"ftyp", b"moov", b"mdat")
    found: list[bytes] = []
    offset = 0
    while offset < len(data):
        if len(data) - offset < 8:
            return False
        size = int.from_bytes(data[offset:offset + 4], "big")
        kind = data[offset + 4:offset + 8]
        header = 8
        if size == 1 and len(data) - offset >= 16:
            size = int.from_bytes(data[offset + 8:offset + 16], "big")
            header = 16
        if size < header or size > len(data) - offset or (kind in required and size == header):
            return False
        if kind in required:
            found.append(kind)
        offset += size
    return tuple(found) == required


def _encode(rgb: bytes, *, width: int, height: int, fps: int, count: int) -> bytes:
    with TemporaryDirectory(prefix="flow_f2_preview_") as scratch:
        dest = Path(scratch) / "preview.mp4"
        try:
            ffmpeg = resolve_tool("ffmpeg")  # trusted host resolver, not scene/caller input
            # Reference-only scalar conversion and x264, independent of host CPU dispatch.
            result = subprocess.run([
                ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-xerror", "-cpuflags", "0",
                "-nostats", "-stats_period", "60", "-progress", "pipe:1", "-filter_threads", "1",
                "-protocol_whitelist", "pipe", "-f", "rawvideo", "-pixel_format", "rgb24",
                "-video_size", f"{width}x{height}", "-framerate", str(fps), "-i", "pipe:0",
                "-map", "0:v:0", "-an", "-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1",
                "-vf", "scale=flags=accurate_rnd+bitexact,format=yuv420p",
                "-c:v", "libx264", "-threads:v", "1", "-flags:v", "+bitexact",
                "-x264-params", "asm=0:threads=1:lookahead-threads=1:sliced-threads=0",
                "-preset", "veryfast", "-crf", "18",
                "-maxrate", "2M", "-bufsize", "1M", "-bf", "0", "-pix_fmt", "yuv420p",
                "-fps_mode", "passthrough", "-frames:v", str(count),
                "-video_track_timescale", str(TIME_SCALE), "-movflags", "+faststart",
                "-fflags", "+bitexact", "-fs", str(MAX_MP4_BYTES), "-f", "mp4", dest.name,
            ], input=rgb, cwd=scratch, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=ENCODE_SECONDS, check=True)
            frames = [line.partition(b"=")[2].strip() for line in result.stdout.splitlines()
                      if line.startswith(b"frame=")]
            if (result.stdout.splitlines()[-1:] != [b"progress=end"] or not frames
                    or frames[-1] != str(count).encode("ascii")):
                raise PreviewError("Local preview encoder did not finish every frame")
            with dest.open("rb") as media:
                blob = media.read(MAX_MP4_BYTES + 1)
        except (OSError, subprocess.SubprocessError):
            raise PreviewError("Local preview encode failed") from None
        if not 0 < len(blob) < MAX_MP4_BYTES or not _mp4_boxes(blob):
            raise PreviewError("Invalid local preview MP4")
        return blob


def render_preview_mp4(document: bytes, sprites: dict[str, RgbaSprite], *, fps: int,
                       width: int, height: int, audio: AudioCues | None = None) -> Mp4Blob:
    """Render a complete, short video-only clip at exact source ordinals.

    PCM schedules camera and mouth cues only; audio is never encoded. This
    supports only the rasterized sampler subset, not deferred visual effects.
    """
    if type(document) is not bytes:
        raise PreviewError("Expected immutable preview scene bytes")
    scene = parse_scene(document)
    count = _raster_budget(scene, fps, width, height)
    _supported(scene)
    snapshot = _snapshot(scene, sprites)
    deadline = monotonic() + RENDER_SECONDS
    chunks = []
    for ordinal in range(count):
        if monotonic() >= deadline:
            raise PreviewError("Local preview raster timed out")
        chunks.append(_rgb_frame(scene, snapshot, ordinal, fps, width, height, audio))
    if monotonic() >= deadline:
        raise PreviewError("Local preview raster timed out")
    source = b"".join(chunks)
    blob = _encode(source, width=width, height=height, fps=fps, count=count)
    return Mp4Blob(blob, width, height, fps, count, sha256(source).hexdigest(), sha256(blob).hexdigest())
