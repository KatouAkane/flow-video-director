"""Closed MuseWish clip contract. Only validated master PCM reaches FFmpeg."""
from __future__ import annotations

from dataclasses import dataclass, field
from math import isfinite
from struct import pack, unpack_from

from .pv_project_assets import PvInputError, _CAPTURE_LIMITS


@dataclass(frozen=True, slots=True)
class Track:
    rate: int
    channels: int
    frames: int
    floating: bool
    pcm: memoryview = field(repr=False)


def _track(raw: bytes, *, dry: bool) -> Track:
    """No generic WAV decoder: closed chunk order, sizes, rate, encoding and span."""
    err = "invalid_pv_dry_wav" if dry else "invalid_pv_master_wav"
    role = "vocal_dry_wav" if dry else "bgm_master_pcm16"
    if (type(raw) is not bytes or not 44 < len(raw) <= _CAPTURE_LIMITS[role]
            or raw[:4] != b"RIFF" or raw[8:12] != b"WAVE" or unpack_from("<I", raw, 4)[0] != len(raw) - 8):
        raise PvInputError(err)
    chunks = {}
    pos = 12
    while pos < len(raw):
        if pos + 8 > len(raw) or len(chunks) == 4:
            raise PvInputError(err)
        key, size = unpack_from("<4sI", raw, pos)
        pos += 8
        if key in chunks or size % 2 or not 0 < size <= len(raw) - pos:
            raise PvInputError(err)
        chunks[key] = memoryview(raw)[pos:pos + size]
        pos += size
    fmt = chunks.get(b"fmt ", b"")
    if len(fmt) not in (16, 18) or (len(fmt) == 18 and bytes(fmt[16:]) != b"\0\0"):
        raise PvInputError(err)
    tag, channels, rate, byte_rate, stride, bits = unpack_from("<HHIIHH", fmt)
    floating = tag == 3
    if (rate not in (16_000, 22_050, 24_000, 32_000, 44_100, 48_000) or channels not in (1, 2)
            or stride != channels * (bits // 8) or byte_rate != rate * stride
            or not ((tag, bits) == (1, 16) or (dry and floating and bits == 32))):
        raise PvInputError(err)
    if floating:
        # libsndfile writes a fact chunk and may add a timestamped PEAK chunk.
        if tuple(chunks) not in ((b"fmt ", b"fact", b"data"), (b"fmt ", b"fact", b"PEAK", b"data")):
            raise PvInputError(err)
    elif tuple(chunks) != (b"fmt ", b"data") or len(fmt) != 16:
        raise PvInputError(err)
    pcm = chunks[b"data"]
    frames, remainder = divmod(len(pcm), stride)
    # At 44.1 kHz the producer's int(rate * .35) is one sample below exact floor.
    if remainder or frames - 3 * rate not in (0, int(rate * .35), rate * 350 // 1000):
        raise PvInputError(err)
    if floating:
        if bytes(chunks[b"fact"]) != pack("<I", frames):
            raise PvInputError(err)
        peak = chunks.get(b"PEAK")
        if peak is not None:
            if len(peak) != 8 + 8 * channels or unpack_from("<I", peak)[0] != 1:
                raise PvInputError(err)
            for i in range(channels):
                value, offset = unpack_from("<fI", peak, 8 + 8 * i)
                if not isfinite(value) or value < 0 or offset >= frames:
                    raise PvInputError(err)
    return Track(rate, channels, frames, floating, pcm)


def decode_pair(master: bytes, dry: bytes) -> tuple[Track, bytes]:
    """The score window is exactly 3s, never an arbitrary prefix of a long song."""
    import numpy as np

    music, control = _track(master, dry=False), _track(dry, dry=True)
    if (music.rate, music.frames) != (control.rate, control.frames):
        raise PvInputError("pv_audio_clock_mismatch")
    pcm = np.frombuffer(control.pcm, dtype="<f4" if control.floating else "<i2")
    if control.floating and not np.isfinite(pcm).all():
        raise PvInputError("invalid_pv_dry_wav")
    mono = pcm.reshape(-1, control.channels)[:control.rate * 3].mean(axis=1, dtype=np.float64)
    if control.floating:
        mono = mono * 32768.0
    return music, np.rint(np.clip(mono, -32768, 32767)).astype("<i2").tobytes()
