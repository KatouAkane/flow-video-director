"""Inert Gate 0 quote and local approval binding for F1.

All inputs come from a trusted caller's current project snapshot. This module
opens nothing and proves neither an asset's bytes nor a tariff's authenticity.
Before a future local package write, the authenticated owner-facing caller must
re-read the plan, verify the asset bytes and accepted separate price sources,
then check a receipt under its lock. A receipt never authorizes a submission.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from dataclasses import asdict, dataclass, field
from datetime import date
from enum import Enum
from typing import Literal

from .f1_provider_planner import ArkRequestDraft, MotionPlan, Plan, Role, VeoIngredientsDraft, plan_shot

Purpose = Literal["mixed_review", "manual_ingredients", "ark_request_draft"]
Venue = Literal["local", "cloud_compute", "google_flow_manual", "ark_cn_draft"]
CommercialVenue = Literal["google_flow_manual", "ark_cn_draft"]
Currency = Literal["flow_credits", "cny_fen"]
AssetKind = Literal["image", "musewish_dry_vocal_segment"]
PriceSource = Literal["provider_published", "owner_verified_account"]
LineState = Literal["local_zero", "compute_unpriced", "priced", "unpriced", "price_stale", "price_mismatch"]

_MAX_SHOTS = 128
_MAX_ASSETS = _MAX_SHOTS * 30
_MAX_AMOUNT = 10**9
_MAX_ASSET_BYTES = 128 * 1024**2  # planner bound, not a provider limit
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}", re.ASCII)
_SHA = re.compile(r"[0-9a-f]{64}", re.ASCII)
_PURPOSE_VENUE = {"manual_ingredients": "google_flow_manual", "ark_request_draft": "ark_cn_draft"}
_CURRENCY = {"google_flow_manual": "flow_credits", "ark_cn_draft": "cny_fen"}


class BindingError(ValueError):
    """Stable error codes only. Never return inputs, source data or key material."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class QuoteScope:
    project_id: str
    mount_id: str
    session_id: str
    intent_id: str
    purpose: Purpose
    source_plan_sha256: str
    edit_generation: int
    flow_account_scope: str | None = None
    ark_account_scope: str | None = None


@dataclass(frozen=True, slots=True)
class ShotInput:
    spec: object  # always revalidated by the authoritative F1 planner
    candidates: int


@dataclass(frozen=True, slots=True)
class AssetEvidence:
    token: str
    kind: AssetKind
    sha256: str
    bytes: int


@dataclass(frozen=True, slots=True)
class BoundAsset:
    role: Role
    evidence: AssetEvidence


@dataclass(frozen=True, slots=True)
class Workload:
    plan: Plan
    venue: Venue
    candidates: int
    assets: tuple[BoundAsset, ...]
    sha256: str


@dataclass(frozen=True, slots=True)
class PriceEvidence:
    shot_id: str
    workload_sha256: str
    venue: CommercialVenue
    account_scope: str
    currency: Currency
    upper_bound_per_candidate: int  # explicit credits or CNY fen; never a guessed rate
    source: PriceSource
    source_id: str
    source_sha256: str
    observed_on: date
    valid_through: date


@dataclass(frozen=True, slots=True)
class Budget:
    policy_id: str
    observed_on: date
    valid_through: date
    max_flow_credits: int | None
    max_cny_fen: int | None
    max_usd_cents: int | None
    flow_confirm_threshold: int = 200


@dataclass(frozen=True, slots=True)
class QuoteInput:
    scope: QuoteScope
    shots: tuple[ShotInput, ...]
    assets: tuple[AssetEvidence, ...]
    prices: tuple[PriceEvidence, ...]
    budget: Budget
    as_of: date


@dataclass(frozen=True, slots=True)
class QuoteLine:
    work: Workload
    state: LineState
    currency: Currency | None
    amount: int | None
    evidence: PriceEvidence | None


@dataclass(frozen=True, slots=True)
class Gate0Quote:
    scope_sha256: str
    revision: str
    lines: tuple[QuoteLine, ...]
    flow_credits: int | None
    cny_fen: int | None
    usd_cents: None  # outside this F1 planner; no synthetic exchange or USD lane
    compute_millicu: int | None  # unknown if cloud work is selected
    flow_confirm_threshold: int
    requires_second_confirmation: bool
    blockers: tuple[str, ...]
    eligible_for_local_confirmation: bool


class ConfirmationStep(Enum):
    PRIMARY = "primary"
    HIGH_VALUE = "high_value"


@dataclass(frozen=True, slots=True)
class LocalConfirmation:
    """In-process event from the authenticated owner-facing caller, not JSON."""

    scope_sha256: str
    revision: str
    event_id: str
    step: ConfirmationStep
    primary_event_id: str | None = None


@dataclass(frozen=True, slots=True)
class ApprovalReceipt:
    scope_sha256: str
    revision: str
    primary_event_id: str
    high_event_id: str | None
    seal: bytes = field(repr=False)


def _token(value: object) -> bool:
    return type(value) is str and len(value) <= 48 and _ID.fullmatch(value) is not None


def _hash(value: object) -> bool:
    return type(value) is str and len(value) == 64 and _SHA.fullmatch(value) is not None


def _bounded_int(value: object, low: int, high: int) -> bool:
    return type(value) is int and low <= value <= high


def _date_range(start: object, end: object) -> bool:
    return type(start) is date and type(end) is date and start <= end


def _json_default(value: object) -> str:
    if type(value) is date:
        return value.isoformat()
    raise TypeError("unexpected canonical value")


def _canonical(domain: str, payload: object) -> bytes:
    return json.dumps([domain, payload], sort_keys=True, ensure_ascii=True, separators=(",", ":"),
                      allow_nan=False, default=_json_default).encode("ascii")


def _digest(domain: str, payload: object) -> str:
    return hashlib.sha256(_canonical(domain, payload)).hexdigest()


def _scope_digest(scope: QuoteScope) -> str:
    if (type(scope) is not QuoteScope or not all(_token(v) for v in (
            scope.project_id, scope.mount_id, scope.session_id, scope.intent_id))
            or type(scope.purpose) is not str or scope.purpose not in ("mixed_review", *_PURPOSE_VENUE)
            or not _hash(scope.source_plan_sha256) or not _bounded_int(scope.edit_generation, 0, 2**53 - 1)
            or any(v is not None and not _token(v) for v in (scope.flow_account_scope, scope.ark_account_scope))):
        raise BindingError("invalid_scope")
    return _digest("flow.gate0.scope.v1", [scope.project_id, scope.mount_id, scope.session_id, scope.intent_id,
                                            scope.purpose, scope.flow_account_scope, scope.ark_account_scope])


def _asset_index(assets: tuple[AssetEvidence, ...]) -> dict[str, AssetEvidence]:
    if type(assets) is not tuple or len(assets) > _MAX_ASSETS:
        raise BindingError("invalid_asset_evidence")
    by_token: dict[str, AssetEvidence] = {}
    for asset in assets:
        if (type(asset) is not AssetEvidence or not _token(asset.token) or not _hash(asset.sha256)
                or type(asset.kind) is not str or asset.kind not in ("image", "musewish_dry_vocal_segment")
                or not _bounded_int(asset.bytes, 1, _MAX_ASSET_BYTES) or asset.token in by_token):
            raise BindingError("invalid_asset_evidence")
        by_token[asset.token] = asset
    return by_token


def _venue_refs(plan: Plan) -> tuple[Venue, tuple[tuple[str, Role], ...]]:
    if isinstance(plan, VeoIngredientsDraft):
        return "google_flow_manual", tuple((r.token, r.role) for r in plan.ingredients)
    if isinstance(plan, ArkRequestDraft):
        return "ark_cn_draft", tuple((r.slot_token, r.role) for r in plan.image_slots)
    if isinstance(plan, MotionPlan):
        venue: Venue = "cloud_compute" if plan.mode in ("wan14b_s2v", "wan14b_flf2v") else "local"
        return venue, tuple((r.token, r.role) for r in plan.references)
    raise BindingError("unexpected_plan")


def bind_workloads(scope: QuoteScope, shots: tuple[ShotInput, ...], assets: tuple[AssetEvidence, ...]) -> tuple[Workload, ...]:
    """Return immutable workload identities to match exact accepted price evidence."""
    _scope_digest(scope)
    if type(shots) is not tuple or not 1 <= len(shots) <= _MAX_SHOTS:
        raise BindingError("invalid_workloads")
    by_token = _asset_index(assets)
    work: list[Workload] = []
    used: set[str] = set()
    shot_ids: set[str] = set()
    for shot in shots:
        if type(shot) is not ShotInput or not _bounded_int(shot.candidates, 1, 4):
            raise BindingError("invalid_workloads")
        plan = plan_shot(shot.spec)
        if plan.shot.shot_id in shot_ids:
            raise BindingError("duplicate_shot")
        shot_ids.add(plan.shot.shot_id)
        venue, refs = _venue_refs(plan)
        bound = []
        for token, role in refs:
            expected = "musewish_dry_vocal_segment" if role == "musewish_dry_vocal_segment" else "image"
            asset = by_token.get(token)
            if asset is None or asset.kind != expected:
                raise BindingError("asset_coverage")
            bound.append(BoundAsset(role, asset))
            used.add(token)
        sha = _digest("flow.gate0.workload.v1", [scope.source_plan_sha256, asdict(plan), venue, shot.candidates,
                                               [asdict(a) for a in bound]])
        work.append(Workload(plan, venue, shot.candidates, tuple(bound), sha))
    if used != by_token.keys():
        raise BindingError("asset_coverage")
    return tuple(work)


def _price_index(prices: tuple[PriceEvidence, ...], work: tuple[Workload, ...]) -> dict[str, PriceEvidence]:
    if type(prices) is not tuple or len(prices) > len(work):
        raise BindingError("invalid_price_evidence")
    commercial = {w.plan.shot.shot_id for w in work if w.venue in _CURRENCY}
    by_shot: dict[str, PriceEvidence] = {}
    for p in prices:
        if (type(p) is not PriceEvidence or not _token(p.shot_id) or p.shot_id not in commercial or p.shot_id in by_shot
                or not _hash(p.workload_sha256) or not _token(p.account_scope) or not _token(p.source_id)
                or not _hash(p.source_sha256) or not _date_range(p.observed_on, p.valid_through)
                or type(p.source) is not str or p.source not in ("provider_published", "owner_verified_account")
                or type(p.venue) is not str or p.venue not in _CURRENCY
                or type(p.currency) is not str or p.currency not in ("flow_credits", "cny_fen")
                or not _bounded_int(p.upper_bound_per_candidate, 0, _MAX_AMOUNT)):
            raise BindingError("invalid_price_evidence")
        by_shot[p.shot_id] = p
    return by_shot


def _quote_line(work: Workload, scope: QuoteScope, price: PriceEvidence | None, as_of: date) -> QuoteLine:
    venue = work.venue
    if venue == "local":
        return QuoteLine(work, "local_zero", None, 0, None)
    if venue == "cloud_compute":
        return QuoteLine(work, "compute_unpriced", None, None, None)
    currency: Currency = "flow_credits" if venue == "google_flow_manual" else "cny_fen"
    account = scope.flow_account_scope if venue == "google_flow_manual" else scope.ark_account_scope
    if price is None:
        return QuoteLine(work, "unpriced", currency, None, None)
    if (account is None or price.account_scope != account or price.venue != venue or price.currency != currency
            or price.workload_sha256 != work.sha256):
        return QuoteLine(work, "price_mismatch", currency, None, price)
    if not price.observed_on <= as_of <= price.valid_through:
        return QuoteLine(work, "price_stale", currency, None, price)
    return QuoteLine(work, "priced", currency, price.upper_bound_per_candidate * work.candidates, price)


def _total(lines: tuple[QuoteLine, ...], currency: Currency) -> int | None:
    total = 0
    for line in lines:
        if line.currency == currency:
            if line.amount is None:
                return None
            total += line.amount
    return total


def build_quote(snapshot: QuoteInput) -> Gate0Quote:
    """Compute a pinned snapshot; a quote or public revision is not approval."""
    if type(snapshot) is not QuoteInput or type(snapshot.as_of) is not date:
        raise BindingError("invalid_quote_input")
    scope, budget = snapshot.scope, snapshot.budget
    scope_sha = _scope_digest(scope)
    if (type(budget) is not Budget or not _token(budget.policy_id)
            or not _date_range(budget.observed_on, budget.valid_through)
            or not _bounded_int(budget.flow_confirm_threshold, 1, _MAX_AMOUNT)
            or any(v is not None and not _bounded_int(v, 0, _MAX_AMOUNT)
                   for v in (budget.max_flow_credits, budget.max_cny_fen, budget.max_usd_cents))):
        raise BindingError("invalid_budget")
    work = bind_workloads(scope, snapshot.shots, snapshot.assets)
    prices = _price_index(snapshot.prices, work)
    lines = tuple(_quote_line(w, scope, prices.get(w.plan.shot.shot_id), snapshot.as_of) for w in work)
    reasons: set[str] = {line.state for line in lines if line.state not in ("local_zero", "priced")}
    flow, yuan = _total(lines, "flow_credits"), _total(lines, "cny_fen")
    commercial = [line.work.venue for line in lines if line.currency is not None]
    if not budget.observed_on <= snapshot.as_of <= budget.valid_through:
        reasons.add("budget_stale")
    for unit, value, limit in (("flow_credits", flow, budget.max_flow_credits), ("cny_fen", yuan, budget.max_cny_fen)):
        if any(line.currency == unit for line in lines):
            if limit is None:
                reasons.add(f"missing_{unit}_cap")
            elif value is not None and value > limit:
                reasons.add(f"over_{unit}_cap")
    purpose_venue = _PURPOSE_VENUE.get(scope.purpose)
    if purpose_venue is not None and (not commercial or any(v != purpose_venue for v in commercial)):
        reasons.add("purpose_mismatch")
    threshold = min(budget.flow_confirm_threshold, 200)
    second = flow is not None and flow > threshold
    blockers = tuple(sorted(reasons))
    revision = _digest("flow.gate0.quote.v1", [scope_sha, scope.source_plan_sha256, scope.edit_generation,
                                              snapshot.as_of, asdict(budget), [asdict(line) for line in lines], blockers])
    return Gate0Quote(scope_sha, revision, lines, flow, yuan, None,
                      None if "compute_unpriced" in reasons else 0, threshold, second, blockers,
                      purpose_venue is not None and not blockers)


class LocalApprovalAuthority:
    """In-memory signer with an injected host-only 32-byte key.

    The caller must register distinct actual owner confirmations and bind the
    second to the first. Imported plans never create these events. A future
    publisher still owns locking and one-shot consumption; verification here
    is a pure check, not publication, replay tracking or spending authority.
    """

    __slots__ = ("_key",)

    def __init__(self, key: bytes):
        if type(key) is not bytes or len(key) != 32:
            raise BindingError("invalid_authority")
        self._key = key

    def _seal(self, scope_sha: str, revision: str, primary: str, high: str | None) -> bytes:
        data = _canonical("flow.gate0.local-receipt.v1", [scope_sha, revision, primary, high])
        return hmac.digest(self._key, data, "sha256")

    @staticmethod
    def _confirmation(event: LocalConfirmation, quote: Gate0Quote, step: ConfirmationStep,
                      primary_id: str | None) -> None:
        if (type(event) is not LocalConfirmation or event.step is not step or not _token(event.event_id)
                or not _hash(event.scope_sha256) or not _hash(event.revision)
                or (event.primary_event_id is not None and not _token(event.primary_event_id))
                or event.primary_event_id != primary_id or event.event_id == primary_id):
            raise BindingError("invalid_confirmation")
        if event.scope_sha256 != quote.scope_sha256:
            raise BindingError("approval_scope_changed")
        if event.revision != quote.revision:
            raise BindingError("stale_revision")

    def issue(self, snapshot: QuoteInput, primary: LocalConfirmation,
              high: LocalConfirmation | None = None) -> ApprovalReceipt:
        quote = build_quote(snapshot)
        if not quote.eligible_for_local_confirmation:
            raise BindingError("quote_not_eligible")
        self._confirmation(primary, quote, ConfirmationStep.PRIMARY, None)
        high_id = None
        if quote.requires_second_confirmation:
            if high is None:
                raise BindingError("second_confirmation_required")
            self._confirmation(high, quote, ConfirmationStep.HIGH_VALUE, primary.event_id)
            high_id = high.event_id
        elif high is not None:
            raise BindingError("invalid_confirmation")
        return ApprovalReceipt(quote.scope_sha256, quote.revision, primary.event_id, high_id,
                               self._seal(quote.scope_sha256, quote.revision, primary.event_id, high_id))

    def verify(self, receipt: ApprovalReceipt, fresh_snapshot: QuoteInput) -> Gate0Quote:
        if (type(receipt) is not ApprovalReceipt or not _hash(receipt.scope_sha256) or not _hash(receipt.revision)
                or not _token(receipt.primary_event_id) or type(receipt.seal) is not bytes or len(receipt.seal) != 32
                or (receipt.high_event_id is not None and (not _token(receipt.high_event_id)
                                                           or receipt.high_event_id == receipt.primary_event_id))):
            raise BindingError("invalid_approval")
        expected = self._seal(receipt.scope_sha256, receipt.revision, receipt.primary_event_id, receipt.high_event_id)
        if not hmac.compare_digest(expected, receipt.seal):
            raise BindingError("invalid_approval")
        quote = build_quote(fresh_snapshot)
        if receipt.scope_sha256 != quote.scope_sha256:
            raise BindingError("approval_scope_changed")
        if receipt.revision != quote.revision:
            raise BindingError("stale_revision")
        if not quote.eligible_for_local_confirmation:
            raise BindingError("quote_not_eligible")
        if quote.requires_second_confirmation != (receipt.high_event_id is not None):
            raise BindingError("invalid_approval")
        return quote
