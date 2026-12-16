"""Opt-in F1 local runtime behind the existing Studio HTTP guard and lock.

TrustedSource is installed by a local host, never by an imported plan or HTTP.
No built-in price source, paid action, external file, provider or output path.
A tokened request is a protocol event, not proof of physical human presence.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import stat
import struct
import time
from contextlib import ExitStack
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Callable, Literal

from . import quote_gate
from .f1_flow_ingredients_pack import (
    ImageProvenance, ManualIngredientsPack, ManualMaterial, ManualShot, PackError, PinnedBlob, PromptFive,
    build_manual_ingredients_pack, manual_material_sha256,
)
from .f1_gate0_binding import (
    ApprovalReceipt, AssetEvidence, BindingError, Budget, ConfirmationStep, Gate0Quote, LocalApprovalAuthority,
    LocalConfirmation, PriceEvidence, QuoteInput, QuoteScope, ShotInput, Workload, bind_workloads, build_quote,
)
from .f1_provider_planner import ArkModel, Aspect, AudioPolicy, Mode, PlanningError, Role, Tier, plan_shot

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}", re.ASCII)
_SHA = re.compile(r"[a-f0-9]{64}", re.ASCII)
_MAX_PLAN = 1024 * 1024
_MAX_ASSET = 6 * 1024**2
_MAX_MEDIA = 15 * 1024**2
_MAX_SHOTS = 16
_TTL = 300.0
Purpose = Literal["mixed_review", "manual_ingredients"]


class F1RequestError(ValueError):
    def __init__(self, code: str, status: int = 400):
        self.code = code
        self.status = status
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class AssetSlot:
    token: str
    role: Role
    sha256: str
    original_sha256: str
    rights: Literal["owner_authored", "owner_licensed", "public_domain"]
    license_id: str
    declared_aspect_ratio: Aspect | None = None


@dataclass(frozen=True, slots=True)
class ShotChoice:
    shot_id: str
    tier: Tier
    mode: Mode
    assets: tuple[AssetSlot, ...] = ()
    draft_height: int | None = None
    render_seconds: int | None = None
    model: ArkModel | None = None
    audio_policy: AudioPolicy | None = None


@dataclass(frozen=True, slots=True)
class LocalManifest:
    project_id: str
    rows: tuple[ShotChoice, ...]
    flow_account_scope: str | None = None
    ark_account_scope: str | None = None


@dataclass(frozen=True, slots=True)
class LocalPricing:
    prices: tuple[PriceEvidence, ...]
    budget: Budget


@dataclass(frozen=True, slots=True)
class TrustedSource:
    """Install only from host-owned, scoped local readers. No default configurator."""
    read_manifest: Callable[[], LocalManifest]
    read_pricing: Callable[[QuoteScope, tuple[Workload, ...], date], LocalPricing | None] | None = None


def _match(pattern: re.Pattern[str], value: object, size: int) -> bool:
    return type(value) is str and len(value) <= size and pattern.fullmatch(value) is not None


def _id(value: object) -> bool:
    return _match(_ID, value, 48)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _stamp(s: os.stat_result) -> tuple[int, ...]:
    return (s.st_dev, s.st_ino, s.st_mode, s.st_nlink, s.st_size, s.st_mtime_ns, s.st_ctime_ns)


def _dir_id(s: os.stat_result) -> tuple[int, int]:
    if not stat.S_ISDIR(s.st_mode) or not s.st_ino:
        raise F1RequestError("f1_root_unavailable", 503)
    return s.st_dev, s.st_ino


class _PinnedProject:
    """Descriptor-rooted reads only; unsupported local platforms fail closed."""

    def __init__(self, root: Path, expected: tuple[int, int]):
        self.root, self.expected = root, expected
        self.fd: int | None = None
        self.stamps: dict[tuple[str, ...], tuple[int, ...]] = {}

    def __enter__(self):
        if (os.open not in os.supports_dir_fd or os.stat not in os.supports_dir_fd
                or os.stat not in os.supports_follow_symlinks
                or any(not hasattr(os, a) for a in ("O_NOFOLLOW", "O_DIRECTORY", "O_NONBLOCK"))):
            raise F1RequestError("f1_stable_reader_unavailable", 503)
        fd = os.open(self.root, self.dir_flags)
        try:
            if _dir_id(os.fstat(fd)) != self.expected:
                raise F1RequestError("f1_root_changed", 409)
        except BaseException:
            os.close(fd)
            raise
        self.fd = fd
        return self

    @property
    def dir_flags(self) -> int:
        return os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW

    def __exit__(self, *exc):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def _parent(self, parts: tuple[str, ...], stack: ExitStack) -> int:
        assert self.fd is not None
        if not parts or any(p in ("", ".", "..") or "/" in p or "\\" in p or ":" in p for p in parts):
            raise F1RequestError("f1_source_unavailable", 409)
        parent = self.fd
        for part in parts[:-1]:
            parent = os.open(part, self.dir_flags, dir_fd=parent)
            stack.callback(os.close, parent)
            if os.fstat(parent).st_dev != self.expected[0]:
                raise F1RequestError("f1_source_unavailable", 409)
        return parent

    def read(self, parts: tuple[str, ...], limit: int) -> bytes:
        with ExitStack() as stack:
            parent = self._parent(parts, stack)
            fd = os.open(parts[-1], os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent)
            stack.callback(os.close, fd)
            before = os.fstat(fd)
            if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or not before.st_ino
                    or before.st_uid != os.geteuid() or before.st_dev != self.expected[0]
                    or not 1 <= before.st_size <= limit):
                raise F1RequestError("f1_source_unavailable", 409)
            stamp = _stamp(before)
            data = bytearray()
            while len(data) < before.st_size:
                chunk = os.read(fd, min(64 * 1024, before.st_size - len(data)))
                if not chunk:
                    break
                data.extend(chunk)
            if (len(data) != before.st_size or os.read(fd, 1) or _stamp(os.fstat(fd)) != stamp
                    or _stamp(os.stat(parts[-1], dir_fd=parent, follow_symlinks=False)) != stamp):
                raise F1RequestError("f1_snapshot_stale", 409)
            self.stamps[parts] = stamp
            return bytes(data)

    def still_current(self) -> None:
        if _dir_id(self.root.lstat()) != self.expected:
            raise F1RequestError("f1_root_changed", 409)
        for parts, stamp in self.stamps.items():
            with ExitStack() as stack:
                parent = self._parent(parts, stack)
                if _stamp(os.stat(parts[-1], dir_fd=parent, follow_symlinks=False)) != stamp:
                    raise F1RequestError("f1_snapshot_stale", 409)


@dataclass(slots=True)
class _Intent:
    id: str
    revision: str
    purpose: Purpose
    shot_ids: tuple[str, ...]
    generation: int
    deadline: float
    primary: LocalConfirmation | None = None
    high_challenge: str | None = None
    receipt: ApprovalReceipt | None = None


def parse_f1_body(raw: bytes) -> dict:
    def pairs(items):
        out = {}
        for k, v in items:
            if k in out:
                raise F1RequestError("f1_bad_request")
            out[k] = v
        return out

    def constant(_value):
        raise F1RequestError("f1_bad_request")

    try:
        obj = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=constant)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise F1RequestError("f1_bad_request") from None
    if type(obj) is not dict:
        raise F1RequestError("f1_bad_request")
    return obj


def _shot_input(plan: dict, shot: dict, choice: ShotChoice) -> ShotInput:
    if (type(choice.assets) is not tuple or len(choice.assets) > 30
            or any(type(a) is not AssetSlot or not _id(a.token) or not _match(_SHA, a.sha256, 64)
                   for a in choice.assets)):
        raise F1RequestError("f1_bad_manifest")
    if choice.mode == "code_motion" and shot["kind"] != "code_motion_card":
        raise F1RequestError("unsupported_mode")
    if ((shot.get("end_ref_image") or shot.get("lock_same_first_last_frame") is True)
            and choice.mode not in ("ark_first_last", "wan14b_flf2v")):
        raise F1RequestError("unsupported_mode")
    ms = Decimal(str(shot["duration_sec"])) * 1000
    if not ms.is_finite() or ms != ms.to_integral_value() or not 500 <= ms <= 30_000:
        raise F1RequestError("invalid_duration")
    refs = [{"token": a.token, "role": a.role, **({"declared_aspect_ratio": a.declared_aspect_ratio}
             if a.declared_aspect_ratio is not None else {})} for a in choice.assets]
    raw = {"shot_id": choice.shot_id, "provider_tier": choice.tier, "mode": choice.mode,
           "aspect_ratio": plan["aspect_ratio"], "timeline_ms": int(ms), "references": refs}
    for k in ("draft_height", "model", "render_seconds", "audio_policy"):
        if (v := getattr(choice, k)) is not None:
            raw[k] = v
    plan_shot(raw)
    return ShotInput(raw, shot.get("candidates_multiplier", 1))


def _verify_extent(data: bytes, proposal: Aspect | None) -> None:
    if len(data) < 33 or data[:16] != b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR":
        raise F1RequestError("f1_image_unavailable", 409)
    width, height = struct.unpack_from(">II", data, 16)
    if not 1 <= width <= 4096 or not 1 <= height <= 4096:
        raise F1RequestError("f1_image_unavailable", 409)
    if proposal is not None:
        w, h = map(int, proposal.split(":"))
        if h * width != w * height:
            raise F1RequestError("unsupported_aspect")


class ManualRuntime:
    """All handle operations are called under the existing Studio lock."""

    def __init__(self, root: Path, plan_path: Path, source: TrustedSource):
        if type(source) is not TrustedSource:
            raise F1RequestError("f1_source_unconfigured", 503)
        self.root = root
        self.root_id = _dir_id(root.lstat())
        self.plan_parts = plan_path.relative_to(root).parts
        self.source = source
        self.mount = "m" + secrets.token_hex(16)
        self.session = "s" + secrets.token_hex(16)
        self.authority = LocalApprovalAuthority(secrets.token_bytes(32))
        self.generation = 0
        self.intent: _Intent | None = None

    def _snapshot(self, pinned: _PinnedProject, loaded: dict, intent: _Intent
                  ) -> tuple[QuoteInput, Gate0Quote, ManualMaterial | None, tuple[PinnedBlob, ...]]:
        raw = pinned.read(self.plan_parts, _MAX_PLAN)
        try:
            project = parse_f1_body(raw.removeprefix(b"\xef\xbb\xbf"))
        except F1RequestError:
            raise F1RequestError("f1_snapshot_stale", 409) from None
        # Studio validated the loaded object; different on-disk plan data needs a new mount/review.
        if project != loaded:
            raise F1RequestError("f1_snapshot_stale", 409)
        try:
            manifest = self.source.read_manifest()
        except Exception:
            raise F1RequestError("f1_source_unavailable", 503) from None
        if (type(manifest) is not LocalManifest or manifest.project_id != project["project_id"]
                or type(manifest.rows) is not tuple or len(manifest.rows) > 128):
            raise F1RequestError("f1_bad_manifest", 409)
        choices = {}
        for c in manifest.rows:
            if type(c) is not ShotChoice or not _id(c.shot_id) or c.shot_id in choices:
                raise F1RequestError("f1_bad_manifest", 409)
            choices[c.shot_id] = c
        selected = set(intent.shot_ids)
        rows = [s for s in project["shots"] if s["shot_id"] in selected]
        if len(rows) != len(selected) or not selected <= choices.keys():
            raise F1RequestError("f1_unknown_shot", 400)
        inputs = tuple(_shot_input(project, shot, choices[shot["shot_id"]]) for shot in rows)
        if intent.purpose == "manual_ingredients" and any(choices[s["shot_id"]].mode != "veo_ingredients" for s in rows):
            raise F1RequestError("f1_manual_only")
        raw_assets: dict[str, bytes] = {}
        evidence: dict[str, AssetEvidence] = {}
        provenance: dict[str, ImageProvenance] = {}
        total = 0
        for shot in rows:
            for slot in choices[shot["shot_id"]].assets:
                kind = "musewish_dry_vocal_segment" if slot.role == "musewish_dry_vocal_segment" else "image"
                extension = ".png" if kind == "image" else ".wav"
                token = slot.token
                if token not in raw_assets:
                    data = pinned.read(("f1_inputs", token + extension), min(_MAX_ASSET, _MAX_MEDIA - total))
                    total += len(data)
                    raw_assets[token] = data
                    evidence[token] = AssetEvidence(token, kind, _sha(data), len(data))
                if evidence[token].sha256 != slot.sha256 or evidence[token].kind != kind:
                    raise F1RequestError("f1_asset_changed", 409)
                if kind == "image":
                    _verify_extent(raw_assets[token], slot.declared_aspect_ratio)
                p = ImageProvenance(token, slot.original_sha256, slot.rights, slot.license_id)
                if token in provenance and provenance[token] != p:
                    raise F1RequestError("f1_bad_manifest", 409)
                provenance[token] = p
        source_sha = _sha(raw)
        material = None
        if intent.purpose == "manual_ingredients":
            target = project.get("narrative_arc_lock", {}).get("target_anchor_norm", (.5, .382))
            prompt_shots = tuple(ManualShot(shot["shot_id"], PromptFive(*(v for _, v in
                                 quote_gate.prompt_blocks(shot, project["mode"], target)))) for shot in rows)
            material = ManualMaterial(source_sha, prompt_shots, tuple(provenance.values()))
            source_sha = manual_material_sha256(material)
        else:
            choice_bytes = json.dumps([source_sha, [asdict(choices[s["shot_id"]]) for s in rows]],
                                      sort_keys=True, allow_nan=False).encode("utf-8")
            source_sha = _sha(choice_bytes)
        scope = QuoteScope(manifest.project_id, self.mount, self.session, intent.id, intent.purpose, source_sha,
                           intent.generation, manifest.flow_account_scope, manifest.ark_account_scope)
        as_of = datetime.now(timezone.utc).date()
        assets = tuple(evidence.values())
        workloads = bind_workloads(scope, inputs, assets)
        try:
            pricing = self.source.read_pricing(scope, workloads, as_of) if self.source.read_pricing is not None else None
        except Exception:
            raise F1RequestError("f1_pricing_unavailable", 503) from None
        if pricing is None:
            pricing = LocalPricing((), Budget("f1_unpriced", as_of, as_of, None, None, None))
        if type(pricing) is not LocalPricing:
            raise F1RequestError("f1_bad_pricing", 409)
        current = QuoteInput(scope, inputs, assets, pricing.prices, pricing.budget, as_of)
        quote = build_quote(current)
        pinned.still_current()
        blobs = tuple(PinnedBlob(quote.scope_sha256, token, data) for token, data in raw_assets.items())
        return current, quote, material, blobs

    @staticmethod
    def _view(intent: _Intent, quote: Gate0Quote) -> dict:
        return {"intent": intent.id, "revision": quote.revision, "flow_credits": quote.flow_credits,
                "cny_fen": quote.cny_fen, "usd_cents": quote.usd_cents, "compute_millicu": quote.compute_millicu,
                "requires_second_confirmation": quote.requires_second_confirmation,
                "available_for_local_confirmation": quote.eligible_for_local_confirmation,
                "blockers": quote.blockers, "rows": [{"shot_id": row.work.plan.shot.shot_id,
                "provider_tier": row.work.plan.shot.provider_tier, "mode": row.work.plan.mode,
                "status": row.state, "currency": row.currency, "upper_bound": row.amount} for row in quote.lines]}

    def handle(self, loaded: dict, request: dict) -> dict | ManualIngredientsPack:
        try:
            with _PinnedProject(self.root, self.root_id) as pinned:
                return self._handle_locked(pinned, loaded, request)
        except (PackError, BindingError, PlanningError) as exc:
            self.intent = None
            raise F1RequestError(exc.code, 409 if request.get("op") != "preview" else 400) from None
        except (OSError, UnicodeError, KeyError, RecursionError, ValueError) as exc:
            if isinstance(exc, F1RequestError):
                if exc.status in (409, 503):
                    self.intent = None
                raise
            self.intent = None
            raise F1RequestError("f1_snapshot_unavailable", 409) from None

    def _handle_locked(self, pinned: _PinnedProject, loaded: dict, request: dict) -> dict | ManualIngredientsPack:
        op = request.get("op")
        if op == "preview":
            ids, purpose = request.get("shot_ids"), request.get("purpose")
            if (set(request) != {"op", "purpose", "shot_ids"} or purpose not in ("manual_ingredients", "mixed_review")
                    or type(ids) is not list or not 1 <= len(ids) <= _MAX_SHOTS or not all(_id(v) for v in ids)
                    or len(set(ids)) != len(ids)):
                raise F1RequestError("f1_bad_request")
            self.intent = None
            self.generation += 1
            intent = _Intent("i" + secrets.token_hex(16), "", purpose, tuple(ids), self.generation, time.monotonic() + _TTL)
            _, quote, _, _ = self._snapshot(pinned, loaded, intent)
            intent.revision = quote.revision
            self.intent = intent
            return self._view(intent, quote)
        fields = {"op", "intent", "revision"}
        if op == "confirm" and "challenge" in request:
            fields.add("challenge")
        if (op not in ("confirm", "export") or set(request) != fields or not _id(request["intent"])
                or not _match(_SHA, request["revision"], 64)
                or ("challenge" in request and not _id(request["challenge"]))):
            raise F1RequestError("f1_bad_request")
        intent = self.intent
        if (intent is None or request["intent"] != intent.id or request["revision"] != intent.revision
                or time.monotonic() > intent.deadline):
            raise F1RequestError("f1_intent_unavailable", 409)
        current, quote, material, blobs = self._snapshot(pinned, loaded, intent)
        if quote.revision != intent.revision:
            raise F1RequestError("f1_snapshot_stale", 409)
        if not quote.eligible_for_local_confirmation or material is None:
            raise F1RequestError("f1_quote_blocked", 409)
        if op == "export":
            if intent.receipt is None:
                raise F1RequestError("f1_confirmation_required", 409)
            self.intent = None  # consume before any ZIP bytes leave the lock
            result = build_manual_ingredients_pack(self.authority, intent.receipt, current, material, blobs)
            pinned.still_current()
            return result
        if intent.receipt is not None:
            raise F1RequestError("f1_confirmation_complete", 400)
        if intent.primary is None:
            if "challenge" in request:
                raise F1RequestError("f1_bad_request")
            intent.primary = LocalConfirmation(quote.scope_sha256, quote.revision, "p" + secrets.token_hex(16),
                                               ConfirmationStep.PRIMARY)
            if quote.requires_second_confirmation:
                intent.high_challenge = "h" + secrets.token_hex(16)
                return {"status": "high_confirmation_required", "intent": intent.id, "revision": intent.revision,
                        "challenge": intent.high_challenge}
            high = None
        else:
            if intent.high_challenge is None or request.get("challenge") != intent.high_challenge:
                raise F1RequestError("f1_high_confirmation_required")
            high = LocalConfirmation(quote.scope_sha256, quote.revision, "e" + secrets.token_hex(16),
                                     ConfirmationStep.HIGH_VALUE, intent.primary.event_id)
        intent.receipt = self.authority.issue(current, intent.primary, high)
        return {"status": "approved_for_local_pack", "intent": intent.id, "revision": intent.revision}
