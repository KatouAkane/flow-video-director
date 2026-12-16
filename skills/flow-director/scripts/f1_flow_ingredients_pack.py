"""Deterministic local Google Flow Ingredients draft ZIP. No mounted caller.

The caller supplies only approved project material and same-project, already
sanitized image bytes. It owns the physical resolver and provenance review.
This helper verifies the current Gate 0 proof and exact bytes, does not read a
path or write a file, and cannot upload, generate, share or spend anything.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import struct
import unicodedata
import zipfile
import zlib
from dataclasses import asdict, dataclass, field
from typing import Literal

from PIL import Image, ImageFile

from .f1_gate0_binding import ApprovalReceipt, AssetEvidence, LocalApprovalAuthority, QuoteInput
from .f1_provider_planner import VeoIngredientsDraft

_MAX_SHOTS = 16
_MAX_IMAGES = _MAX_SHOTS * 3
_MAX_IMAGE_BYTES = 6 * 1024**2
_MAX_MEDIA_BYTES = 15 * 1024**2
_MAX_ARCHIVE_BYTES = 16 * 1024**2
_MAX_EDGE = 4096
_MAX_TOTAL_PIXELS = 32_000_000
_MAX_BLOCK_BYTES = 2048
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}", re.ASCII)
_SHA = re.compile(r"[0-9a-f]{64}", re.ASCII)
_LICENSE = re.compile(r"[A-Za-z0-9][A-Za-z0-9+.-]{0,63}", re.ASCII)
_ROOT = "flow_ingredients/"
_BLOCKS = ("framing_and_light", "subject_and_texture", "single_continuous_action", "hard_negatives", "audio_foley_suffix")
_RIGHTS = ("owner_authored", "owner_licensed", "public_domain")
_README = b"""Google Flow Ingredients: manual draft only

Use the prompt and approved references listed for each shot in manifest.json.
The draft specifies Veo 3.1 Lite Ingredients at 720p for 8 seconds. Its
editorial timeline length and audio policy are separate; neither is a promise
about the generated file. Check current availability and credits independently
before choosing any provider action. Nothing in this package logs in, uploads,
submits a generation, shares data or pays. Source rights are caller declarations,
not a license verification or permission to publish.
"""


class PackError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class PromptFive:
    framing_and_light: str
    subject_and_texture: str
    single_continuous_action: str
    hard_negatives: str
    audio_foley_suffix: str


@dataclass(frozen=True, slots=True)
class ManualShot:
    shot_id: str
    prompt: PromptFive


@dataclass(frozen=True, slots=True)
class ImageProvenance:
    token: str
    original_sha256: str
    rights: Literal["owner_authored", "owner_licensed", "public_domain"]
    license_id: str  # recognized by the trusted caller; not a supplied URL or path


@dataclass(frozen=True, slots=True)
class ManualMaterial:
    original_plan_sha256: str
    shots: tuple[ManualShot, ...]
    provenance: tuple[ImageProvenance, ...]


@dataclass(frozen=True, slots=True)
class PinnedBlob:
    scope_sha256: str
    token: str
    contents: bytes = field(repr=False)


@dataclass(frozen=True, slots=True)
class ManualIngredientsPack:
    contents: bytes = field(repr=False)
    sha256: str
    name: Literal["flow_ingredients.zip"] = "flow_ingredients.zip"


@dataclass(frozen=True, slots=True)
class _PngShape:
    width: int
    height: int
    color: Literal[2, 6]
    idat_ranges: tuple[tuple[int, int], ...]


def _matches(pattern: re.Pattern[str], value: object, limit: int) -> bool:
    return type(value) is str and len(value) <= limit and pattern.fullmatch(value) is not None


def _sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json_bytes(data: object) -> bytes:
    return (json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")


def _prompt(prompt: PromptFive) -> dict[str, str]:
    if type(prompt) is not PromptFive:
        raise PackError("invalid_prompt")
    values = {}
    for key in _BLOCKS:
        value = getattr(prompt, key)
        # The pack contains editorial text, not file references, URLs or control text.
        if (type(value) is not str or not value or len(value) > _MAX_BLOCK_BYTES or value.strip() != value
                or "/" in value or "\\" in value or any(unicodedata.category(c).startswith("C") for c in value)
                or len(value.encode("utf-8")) > _MAX_BLOCK_BYTES):
            raise PackError("invalid_prompt")
        values[key] = value
    return values


def _material(material: ManualMaterial) -> tuple[dict[str, dict[str, str]], dict[str, ImageProvenance], str]:
    if (type(material) is not ManualMaterial or not _matches(_SHA, material.original_plan_sha256, 64)
            or type(material.shots) is not tuple or not 1 <= len(material.shots) <= _MAX_SHOTS
            or type(material.provenance) is not tuple or not 1 <= len(material.provenance) <= _MAX_IMAGES):
        raise PackError("invalid_material")
    prompts: dict[str, dict[str, str]] = {}
    for shot in material.shots:
        if type(shot) is not ManualShot or not _matches(_ID, shot.shot_id, 48) or shot.shot_id in prompts:
            raise PackError("invalid_material")
        prompts[shot.shot_id] = _prompt(shot.prompt)
    provenance: dict[str, ImageProvenance] = {}
    for p in material.provenance:
        if (type(p) is not ImageProvenance or not _matches(_ID, p.token, 48) or p.token in provenance
                or not _matches(_SHA, p.original_sha256, 64) or type(p.rights) is not str or p.rights not in _RIGHTS
                or not _matches(_LICENSE, p.license_id, 64)):
            raise PackError("invalid_provenance")
        provenance[p.token] = p
    stable = ["flow.f1.manual-material.v1", material.original_plan_sha256, list(prompts.items()),
              [asdict(provenance[k]) for k in sorted(provenance)]]
    return prompts, provenance, _sha_bytes(_json_bytes(stable))


def manual_material_sha256(material: ManualMaterial) -> str:
    """Bind the compiled blocks and provenance in QuoteScope.source_plan_sha256 before quoting."""
    return _material(material)[2]


def _inspect_png(data: bytes) -> _PngShape:
    """Strict path-free, metadata-free static RGB/RGBA PNG subset, with all chunk CRCs."""
    if len(data) < 8 or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise PackError("invalid_png")
    shape = None
    pos, count = 8, 0
    idat_ranges = []
    while pos + 12 <= len(data) and count < 256:
        count += 1
        size = struct.unpack_from(">I", data, pos)[0]
        kind = data[pos + 4:pos + 8]
        body_start, body_end = pos + 8, pos + 8 + size
        if body_end + 4 > len(data):
            break
        body = memoryview(data)[body_start:body_end]
        if zlib.crc32(body, zlib.crc32(kind)) != struct.unpack_from(">I", data, body_end)[0]:
            break
        if kind == b"IHDR" and count == 1 and size == 13:
            width, height, depth, color, compression, filtering, interlace = struct.unpack(">IIBBBBB", body)
            if not (1 <= width <= _MAX_EDGE and 1 <= height <= _MAX_EDGE and depth == 8
                    and color in (2, 6) and compression == filtering == interlace == 0):
                break
            shape = (width, height, 2 if color == 2 else 6)
        elif kind == b"IDAT" and shape is not None and size > 0:
            idat_ranges.append((body_start, body_end))
        elif kind == b"IEND" and shape is not None and idat_ranges and size == 0 and body_end + 4 == len(data):
            return _PngShape(*shape, tuple(idat_ranges))
        else:
            break
        pos = body_end + 4
    raise PackError("invalid_png")


def _verify_png_stream(data: bytes, shape: _PngShape) -> None:
    # CRC and container checks alone do not prove a complete single pixel stream.
    decoder = zlib.decompressobj()
    stride = 1 + shape.width * (4 if shape.color == 6 else 3)
    limit = shape.height * stride
    seen = 0

    def feed(value: bytes | memoryview) -> None:
        nonlocal seen
        while True:
            size = len(value)
            output = decoder.decompress(value, min(32_768, limit - seen + 1))
            if (decoder.unused_data or seen + len(output) > limit
                    or any(output[i] > 4 for i in range((-seen) % stride, len(output), stride))):
                raise PackError("invalid_png")
            seen += len(output)
            value = decoder.unconsumed_tail
            if not value and not output:
                break
            if len(value) == size and not output:
                raise PackError("invalid_png")

    try:
        for start, end in shape.idat_ranges:
            feed(memoryview(data)[start:end])
        if not decoder.eof or seen != limit:
            raise PackError("invalid_png")
    except zlib.error:
        raise PackError("invalid_png") from None


def _verify_png_pixels(data: bytes, shape: _PngShape, cutout: bool) -> None:
    _verify_png_stream(data, shape)
    if not cutout:
        return
    if ImageFile.LOAD_TRUNCATED_IMAGES:
        raise PackError("png_verifier_not_strict")
    try:
        with Image.open(io.BytesIO(data), formats=["PNG"]) as img:
            if img.size != (shape.width, shape.height) or img.mode != ("RGBA" if shape.color == 6 else "RGB"):
                raise PackError("invalid_png")
            img.load()
            if shape.color != 6:
                raise PackError("cutout_alpha_required")
            low, high = img.getchannel("A").getextrema()
            if low == 255 or high == 0:
                raise PackError("cutout_alpha_required")
    except PackError:
        raise
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise PackError("invalid_png") from None


def _images(blobs: tuple[PinnedBlob, ...], scope_sha: str, expected: dict[str, AssetEvidence], cutouts: set[str]
            ) -> tuple[dict[str, bytes], dict[str, _PngShape]]:
    if type(blobs) is not tuple or len(blobs) != len(expected) or len(blobs) > _MAX_IMAGES:
        raise PackError("asset_coverage")
    by_token: dict[str, bytes] = {}
    shapes: dict[str, _PngShape] = {}
    total_bytes = total_pixels = 0
    for blob in blobs:
        if (type(blob) is not PinnedBlob or not _matches(_ID, blob.token, 48) or blob.token in by_token
                or type(blob.contents) is not bytes or blob.token not in expected):
            raise PackError("asset_coverage")
        if not _matches(_SHA, blob.scope_sha256, 64) or blob.scope_sha256 != scope_sha:
            raise PackError("asset_scope_changed")
        data = blob.contents
        total_bytes += len(data)
        if not 1 <= len(data) <= _MAX_IMAGE_BYTES or total_bytes > _MAX_MEDIA_BYTES:
            raise PackError("pack_size_limit")
        approved = expected[blob.token]
        if approved.kind != "image" or approved.bytes != len(data) or approved.sha256 != _sha_bytes(data):
            raise PackError("stale_asset_bytes")
        shape = _inspect_png(data)
        total_pixels += shape.width * shape.height
        if total_pixels > _MAX_TOTAL_PIXELS:
            raise PackError("pack_size_limit")
        by_token[blob.token] = data
        shapes[blob.token] = shape
    for token, data in by_token.items():
        _verify_png_pixels(data, shapes[token], token in cutouts)
    return by_token, shapes


def _archive(files: list[tuple[str, bytes]]) -> ManualIngredientsPack:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_STORED, allowZip64=False) as z:
        for name, data in files:
            info = zipfile.ZipInfo(_ROOT + name, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            z.writestr(info, data)
    data = out.getvalue()
    if len(data) > _MAX_ARCHIVE_BYTES:
        raise PackError("pack_size_limit")
    return ManualIngredientsPack(data, _sha_bytes(data))


def build_manual_ingredients_pack(authority: LocalApprovalAuthority, receipt: ApprovalReceipt, fresh: QuoteInput,
                                  material: ManualMaterial, blobs: tuple[PinnedBlob, ...]) -> ManualIngredientsPack:
    """Build actual local ZIP bytes after current approval; this function never publishes them.

    A future mounted publisher must lock the authoritative source and consume its
    pending intent before publishing. Rebuilding identical internal bytes alone
    has no side effect and is intentionally deterministic.
    """
    if type(authority) is not LocalApprovalAuthority:
        raise PackError("invalid_authority")
    quote = authority.verify(receipt, fresh)
    if fresh.scope.purpose != "manual_ingredients" or not 1 <= len(quote.lines) <= _MAX_SHOTS:
        raise PackError("manual_scope_only")
    if any(type(line.work.plan) is not VeoIngredientsDraft or line.state != "priced" or line.amount is None
           for line in quote.lines) or quote.flow_credits is None:
        raise PackError("manual_scope_only")
    prompts, provenance, material_sha = _material(material)
    if material_sha != fresh.scope.source_plan_sha256:
        raise PackError("stale_manual_material")
    if tuple(prompts) != tuple(line.work.plan.shot.shot_id for line in quote.lines):
        raise PackError("shot_coverage")
    expected: dict[str, AssetEvidence] = {}
    cutouts = set()
    for line in quote.lines:
        for bound in line.work.assets:
            token = bound.evidence.token
            expected[token] = bound.evidence
            if bound.role == "ingredient_cutout":
                cutouts.add(token)
    if provenance.keys() != expected.keys():
        raise PackError("provenance_coverage")
    sources, shapes = _images(blobs, quote.scope_sha256, expected, cutouts)
    paths = {token: f"assets/{num:03d}.png" for num, token in enumerate(expected, 1)}
    shots = []
    files = [("README.txt", _README)]
    for num, line in enumerate(quote.lines, 1):
        plan = line.work.plan
        assert isinstance(plan, VeoIngredientsDraft)  # checked above before reading material
        blocks = prompts[plan.shot.shot_id]
        prompt_file = f"shots/{num:03d}/prompt.txt"
        prompt_text = "\n".join(f"{key.replace('_', ' ').title()}: {blocks[key]}" for key in _BLOCKS) + "\n"
        files.append((prompt_file, prompt_text.encode("utf-8")))
        shots.append({"shot": num, "prompt_file": prompt_file, "aspect_ratio": plan.shot.aspect_ratio,
                      "timeline_ms": plan.shot.timeline_ms, "render_seconds": plan.render_seconds,
                      "editorial_audio_policy": plan.audio_policy, "candidates": line.work.candidates,
                      "credits_upper_bound": line.amount,
                      "ingredients": [{"role": a.role, "file": paths[a.evidence.token]} for a in line.work.assets]})
    assets = []
    for token, proof in expected.items():
        p, shape, name = provenance[token], shapes[token], paths[token]
        assets.append({"file": name, "sha256": proof.sha256, "bytes": proof.bytes, "width": shape.width,
                       "height": shape.height, "original_sha256": p.original_sha256,
                       "declared_rights": p.rights, "license_id": p.license_id})
        files.append((name, sources[token]))
    manifest = {"schema_version": 1, "kind": "manual_flow_ingredients", "manual_only": True,
                "model": "Veo 3.1 Lite", "resolution": "720p", "source_plan_sha256": material.original_plan_sha256,
                "material_sha256": material_sha, "quote_revision": quote.revision,
                "flow_credits_upper_bound": quote.flow_credits, "pricing_as_of": fresh.as_of.isoformat(),
                "shots": shots, "assets": assets}
    return _archive([("manifest.json", _json_bytes(manifest)), *files])
