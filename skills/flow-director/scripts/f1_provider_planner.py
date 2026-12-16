"""Pure F1 shot planning. Drafts are not requests, quotes, or permissions.

References are opaque handles supplied by a future project-scoped resolver.
This module never opens them, proves their provenance, or authorizes a run.
Declared ratios and roles must be checked against the actual assets by that
resolver before building a package. No legacy plan calls this module.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal, TypeVar, cast

Tier = Literal[
    "tier0_local_ae_60fps", "tier1_local_comfy_wan5b",
    "tier2_cloud_comfy_s2v", "tier3_commercial_hero",
]
MotionMode = Literal["code_motion", "wan5b_start", "wan14b_s2v", "wan14b_flf2v"]
ArkMode = Literal["ark_first", "ark_first_last", "ark_omni_images"]
Mode = MotionMode | ArkMode | Literal["veo_ingredients"]
Aspect = Literal["16:9", "9:16", "1:1"]
AudioPolicy = Literal["keep_veo_dialogue", "keep_asmr_foley", "mute_for_mv"]
ArkModel = Literal["doubao-seedance-2-0-260128", "doubao-seedance-2-5-260628"]
ArkRole = Literal["first_frame", "last_frame", "reference_image"]
Role = ArkRole | Literal[
    "musewish_dry_vocal_segment", "ingredient_character", "ingredient_cutout",
    "ingredient_prop", "ingredient_scene",
]
ErrorCode = Literal[
    "invalid_shape", "unsupported_tier", "unsupported_mode", "unsupported_model",
    "invalid_reference", "reference_roles", "unsupported_aspect", "invalid_duration",
    "invalid_option",
]

_TIERS: tuple[Tier, ...] = (
    "tier0_local_ae_60fps", "tier1_local_comfy_wan5b",
    "tier2_cloud_comfy_s2v", "tier3_commercial_hero",
)
_ASPECTS: tuple[Aspect, ...] = ("16:9", "9:16", "1:1")
_AUDIO: tuple[AudioPolicy, ...] = ("keep_veo_dialogue", "keep_asmr_foley", "mute_for_mv")
_MOTION: tuple[MotionMode, ...] = ("code_motion", "wan5b_start", "wan14b_s2v", "wan14b_flf2v")
_ARK_MODES: tuple[ArkMode, ...] = ("ark_first", "ark_first_last", "ark_omni_images")
_MODELS: tuple[ArkModel, ...] = ("doubao-seedance-2-0-260128", "doubao-seedance-2-5-260628")
_ARK_ROLES: tuple[ArkRole, ...] = ("first_frame", "last_frame", "reference_image")
_INGREDIENTS: tuple[Role, ...] = (
    "ingredient_character", "ingredient_cutout", "ingredient_prop", "ingredient_scene",
)
_ROLES: tuple[Role, ...] = (*_ARK_ROLES, *_INGREDIENTS, "musewish_dry_vocal_segment")
_BASE = ("shot_id", "provider_tier", "mode", "aspect_ratio", "timeline_ms", "references")
_OPTIONAL = ("draft_height", "render_seconds", "audio_policy", "model")
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}", re.ASCII)
_Choice = TypeVar("_Choice", bound=str)


class PlanningError(ValueError):
    def __init__(self, code: ErrorCode):
        self.code = code
        # Never echo input handles or malformed data.
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class Reference:
    token: str
    role: Role
    declared_aspect_ratio: Aspect | None


@dataclass(frozen=True, slots=True)
class Shot:
    shot_id: str
    provider_tier: Tier
    aspect_ratio: Aspect
    timeline_ms: int


@dataclass(frozen=True, slots=True)
class MotionPlan:
    shot: Shot
    mode: MotionMode
    references: tuple[Reference, ...]
    fps: Literal[60] | None = None
    draft_height: Literal[480, 540] | None = None
    kind: Literal["motion_plan"] = "motion_plan"


@dataclass(frozen=True, slots=True)
class VeoIngredientsDraft:
    shot: Shot
    ingredients: tuple[Reference, ...]
    audio_policy: AudioPolicy
    render_seconds: Literal[8] = 8
    resolution: Literal["720p"] = "720p"
    model: Literal["Veo 3.1 Lite"] = "Veo 3.1 Lite"
    mode: Literal["veo_ingredients"] = "veo_ingredients"
    kind: Literal["manual_ingredients_draft"] = "manual_ingredients_draft"
    manual_only: Literal[True] = True


@dataclass(frozen=True, slots=True)
class ArkImageSlot:
    slot_token: str
    role: ArkRole
    type: Literal["image_url"] = "image_url"


@dataclass(frozen=True, slots=True)
class ArkRequestDraft:
    shot: Shot
    mode: ArkMode
    model: ArkModel
    image_slots: tuple[ArkImageSlot, ...]
    ratio: Aspect | Literal["adaptive"]
    duration: int
    omni_reference_task_type: Literal["reference"] | None
    resolution: Literal["720p"] = "720p"
    kind: Literal["ark_request_draft"] = "ark_request_draft"


Plan = MotionPlan | VeoIngredientsDraft | ArkRequestDraft


def _closed(value: object, required: tuple[str, ...], optional: tuple[str, ...] = ()) -> dict[str, object]:
    if type(value) is not dict or len(value) > len(required) + len(optional):
        raise PlanningError("invalid_shape")
    if any(type(k) is not str or k not in (*required, *optional) for k in value):
        raise PlanningError("invalid_shape")
    if any(k not in value for k in required):
        raise PlanningError("invalid_shape")
    return cast(dict[str, object], value)


def _select(value: object, choices: tuple[_Choice, ...], code: ErrorCode) -> _Choice:
    if type(value) is str:
        for member in choices:
            if value == member:
                return member
    raise PlanningError(code)


def _token(value: object) -> str:
    if type(value) is not str or len(value) > 48 or _TOKEN.fullmatch(value) is None:
        raise PlanningError("invalid_reference")
    return value


def _duration(value: object, minimum: int, maximum: int) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise PlanningError("invalid_duration")
    return value


def _options(values: dict[str, object], *options: str) -> None:
    if any((key in values) != (key in options) for key in _OPTIONAL):
        raise PlanningError("invalid_option")


def _references(value: object) -> tuple[Reference, ...]:
    if (type(value) is not tuple and type(value) is not list) or len(value) > 30:
        raise PlanningError("invalid_reference")
    refs: list[Reference] = []
    for item in value:
        data = _closed(item, ("token", "role"), ("declared_aspect_ratio",))
        role = _select(data["role"], _ROLES, "reference_roles")
        aspect = None
        if "declared_aspect_ratio" in data:
            if role == "musewish_dry_vocal_segment":
                raise PlanningError("invalid_reference")
            aspect = _select(data["declared_aspect_ratio"], _ASPECTS, "unsupported_aspect")
        refs.append(Reference(_token(data["token"]), role, aspect))
    # A locked loop may intentionally reuse exactly the same first and last still.
    if len({ref.token for ref in refs}) != len(refs):
        if not (len(refs) == 2 and (refs[0].role, refs[1].role) == ("first_frame", "last_frame")
                and refs[0].declared_aspect_ratio == refs[1].declared_aspect_ratio):
            raise PlanningError("invalid_reference")
    return tuple(refs)


def _roles(refs: tuple[Reference, ...], *expected: Role) -> None:
    if tuple(ref.role for ref in refs) != expected:
        raise PlanningError("reference_roles")


def _matching_keyframes(refs: tuple[Reference, ...], ratio: Aspect, *, require: bool = False) -> None:
    for ref in refs:
        if ref.role in ("first_frame", "last_frame"):
            declared = ref.declared_aspect_ratio
            if (require or declared is not None) and declared != ratio:
                raise PlanningError("unsupported_aspect")


def _motion(shot: Shot, mode: MotionMode, refs: tuple[Reference, ...], data: dict[str, object]) -> MotionPlan:
    if mode == "code_motion":
        _options(data)
        _roles(refs)
        return MotionPlan(shot, mode, refs, fps=60)
    if mode == "wan5b_start":
        if any(ref.role == "last_frame" for ref in refs):
            # The documented 5B Comfy template accepts only start_image.
            raise PlanningError("unsupported_mode")
        _options(data, "draft_height")
        _roles(refs, "first_frame")
        _matching_keyframes(refs, shot.aspect_ratio)
        height = data["draft_height"]
        if type(height) is not int or height not in (480, 540):
            raise PlanningError("invalid_option")
        return MotionPlan(shot, mode, refs, draft_height=480 if height == 480 else 540)
    _options(data)
    if mode == "wan14b_s2v":
        _roles(refs, "first_frame", "musewish_dry_vocal_segment")
    else:
        _roles(refs, "first_frame", "last_frame")
    _matching_keyframes(refs, shot.aspect_ratio)
    return MotionPlan(shot, mode, refs)


def _veo(shot: Shot, refs: tuple[Reference, ...], data: dict[str, object]) -> VeoIngredientsDraft:
    _options(data, "render_seconds", "audio_policy")
    _duration(data["render_seconds"], 8, 8)
    if shot.aspect_ratio == "1:1":
        raise PlanningError("unsupported_aspect")
    # A local draft limit, not a guarantee of an account-specific Flow limit.
    if not 1 <= len(refs) <= 3 or any(ref.role not in _INGREDIENTS for ref in refs):
        raise PlanningError("reference_roles")
    return VeoIngredientsDraft(shot, refs, _select(data["audio_policy"], _AUDIO, "invalid_option"))


def _ark(shot: Shot, mode: ArkMode, refs: tuple[Reference, ...], data: dict[str, object]) -> ArkRequestDraft:
    _options(data, "render_seconds", "model")
    model = _select(data["model"], _MODELS, "unsupported_model")
    newer = model == "doubao-seedance-2-5-260628"
    duration = _duration(data["render_seconds"], 4, 30 if newer else 15)
    if mode == "ark_omni_images":
        if not 1 <= len(refs) <= (30 if newer else 9):
            raise PlanningError("reference_roles")
        _roles(refs, *("reference_image" for _ in refs))
    elif mode == "ark_first":
        _roles(refs, "first_frame")
    else:
        _roles(refs, "first_frame", "last_frame")
    adaptive = newer and mode != "ark_omni_images"
    _matching_keyframes(refs, shot.aspect_ratio, require=adaptive)
    # Token slots are deliberately not serialized image_url objects. There is
    # no URL, text, credential, endpoint, or API caller in a planning result.
    image_slots = tuple(
        ArkImageSlot(ref.token, _select(ref.role, _ARK_ROLES, "reference_roles")) for ref in refs
    )
    return ArkRequestDraft(
        shot, mode, model, image_slots, "adaptive" if adaptive else shot.aspect_ratio, duration,
        "reference" if newer and mode == "ark_omni_images" else None,
    )


def plan_shot(spec: object) -> Plan:
    """Validate a closed F1 spec. Reject rather than drop or reclassify inputs.

    Timeline length is editorial and never replaces the provider render length.
    The caller must explicitly choose an exclusive mode; an eventual shot
    router can recommend another mode, but may not silently drop references.
    """
    data = _closed(spec, _BASE, _OPTIONAL)
    tier = _select(data["provider_tier"], _TIERS, "unsupported_tier")
    mode: Mode = _select(data["mode"], (*_MOTION, *_ARK_MODES, "veo_ingredients"), "unsupported_mode")
    allowed = (
        ("code_motion",), ("wan5b_start",), ("wan14b_s2v", "wan14b_flf2v"),
        ("veo_ingredients", *_ARK_MODES),
    )[_TIERS.index(tier)]
    if mode not in allowed:
        raise PlanningError("unsupported_mode")
    shot = Shot(
        _token(data["shot_id"]), tier, _select(data["aspect_ratio"], _ASPECTS, "unsupported_aspect"),
        _duration(data["timeline_ms"], 500, 30_000),
    )
    refs = _references(data["references"])
    if mode == "veo_ingredients":
        return _veo(shot, refs, data)
    if mode in _ARK_MODES:
        return _ark(shot, _select(mode, _ARK_MODES, "unsupported_mode"), refs, data)
    return _motion(shot, _select(mode, _MOTION, "unsupported_mode"), refs, data)
