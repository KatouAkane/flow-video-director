"""Allowlisted, non-executable bootstrap data for the offline and Studio boards."""

import json
import re
from collections.abc import Sequence
from typing import Literal, TypedDict

if __package__:
    from . import quote_gate as gate
    from .pack_renderer import PACK_IDS
else:
    import quote_gate as gate
    from pack_renderer import PACK_IDS


class ProjectData(TypedDict):
    id: str
    title: str
    mode: str
    provider: str
    aspectRatio: str
    fps: int
    targetResolution: str
    resolutionLabel: str
    durationSec: float


class PlaceholderData(TypedDict):
    label: str
    headline: str
    subline: str
    accentHex: str
    slate: bool


class WatermarkData(TypedDict):
    box: list[float]


class ArcData(TypedDict):
    target: list[float]
    anchor: list[float]
    maxZoom: float


class MonitorData(TypedDict):
    width: int
    height: int
    previewInDom: bool
    placeholder: PlaceholderData
    watermark: WatermarkData | None
    arc: ArcData | None
    hasPrevious: bool


class PromptBlock(TypedDict):
    label: str
    value: str


class RigData(TypedDict):
    preset: str
    fovDeg: float
    sceneSource: str


class ContinuityData(TypedDict):
    rig: RigData | None
    showPack: bool
    characterId: str | None
    audioLeadSec: float
    relayFromPrevTail: bool


PostAction = Literal["rig-preview", "clean-patch", "close-loop", "extract-tail", "render-pack"]


class ShotData(TypedDict):
    index: int
    id: str
    kind: str
    durationSec: float
    candidates: int
    textureClass: str
    downloadLabel: str
    lockFirstLast: bool
    pack: str
    subtitle: str | None
    prompt: str
    promptBlocks: list[PromptBlock]
    continuity: ContinuityData
    postActions: list[PostAction]
    cleanBaseConfigured: bool
    hasWatermarkBox: bool
    monitor: MonitorData


class QuoteItem(TypedDict):
    kind: str
    shotId: str
    model: str
    modelLabel: str
    candidates: int
    flow: int
    cny: float
    usd: float


class QuoteData(TypedDict):
    monthlyPoolCredits: int
    poolRatioPct: float | None
    canProceed: bool
    requiresDoubleConfirm: bool
    totalFlowCredits: int
    totalCny: float
    totalUsd: float
    markdown: str
    items: list[QuoteItem]


class ColabData(TypedDict):
    localBridgePort: int


class BoardState(TypedDict):
    schemaVersion: Literal[1]
    studio: bool
    project: ProjectData
    quote: QuoteData
    colab: ColabData
    offlineCommands: str
    shots: list[ShotData]


def _actions(kind, pack, clean_base) -> list[PostAction]:
    actions: list[PostAction] = []
    if kind == "colab_3d_v2v_shot":
        actions.append("rig-preview")
    if kind.startswith("flow_") or kind == "colab_3d_v2v_shot":
        if clean_base:
            actions.append("clean-patch")
        if kind == "flow_loop_wallpaper":
            actions.append("close-loop")
        actions.append("extract-tail")
    elif kind == "code_motion_card" and pack in PACK_IDS:
        actions.append("render-pack")
    return actions


def _monitor(plan, shot, i, preview: bool) -> MonitorData:
    width, height = gate.NATIVE_720P_SIZES[plan["aspect_ratio"]]
    ref = shot.get("clean_base_image")
    typo = shot.get("typography", {})
    patch = shot["kind"].startswith("flow_") or bool(ref) or "watermark_box_norm" in shot
    arc = None
    if plan["mode"] == "narrative_cut" or "arc_anchor_norm" in shot or "relay_from_prev_tail" in shot:
        cfg = plan.get("narrative_arc_lock", {})
        target = cfg.get("target_anchor_norm", [.5, .382])
        arc = dict(target=list(target), anchor=list(shot.get("arc_anchor_norm", target)),
                   maxZoom=cfg.get("max_zoom", 1.14))
    label = "参考原画待就位" if ref else "排版样张" if typo else "等待素材入箱"
    return dict(
        width=width, height=height, previewInDom=preview,
        placeholder=dict(label=label, headline="" if preview else typo.get("headline", shot["shot_id"]),
                         subline="" if preview else typo.get("subline", ref or shot.get("texture_class", "")),
                         accentHex=typo.get("accent_hex", "#F59E0B"), slate=not bool(typo)),
        watermark=dict(box=list(shot.get("watermark_box_norm", [.86, .88, .995, .995]))) if patch else None,
        arc=arc, hasPrevious=arc is not None and i > 0,
    )


def shot_data(plan, shot, i, preview: bool = False) -> ShotData:
    kind = shot["kind"]
    pack = shot.get("motion_pack") or plan.get("motion_pack", "fast_ffmpeg")
    clean_base = bool(shot.get("clean_base_image"))
    if kind.startswith("flow_") or kind == "colab_3d_v2v_shot" or shot.get("prompt_5block"):
        target = plan.get("narrative_arc_lock", {}).get("target_anchor_norm", (.5, .382))
        blocks = gate.prompt_blocks(shot, plan["mode"], target)
    else:
        typo = shot.get("typography", {})
        blocks = [("Shot Type", f"{kind} · Static 4K / Code Motion Card — do NOT send to video model"),
                  ("Headline", typo.get("headline") or shot.get("clean_base_image", "")),
                  ("Subline", typo.get("subline", "—")), ("Accent Hex", typo.get("accent_hex", "—")),
                  ("Motion Pack", pack)]
    rig = shot.get("camera_rig_3d")
    return dict(
        index=i, id=shot["shot_id"], kind=kind, durationSec=shot["duration_sec"],
        candidates=shot.get("candidates_multiplier", 1), textureClass=shot.get("texture_class", "general"),
        downloadLabel=shot.get("native_download_res", shot.get("image_model", "local")),
        lockFirstLast=bool(shot.get("lock_same_first_last_frame")), pack=pack, subtitle=shot.get("subtitle_line"),
        prompt="\n".join(f"{key}: {value}" for key, value in blocks),
        promptBlocks=[dict(label=key, value=value) for key, value in blocks],
        continuity=dict(
            rig=dict(preset=rig["preset"], fovDeg=rig.get("fov_deg", 35),
                     sceneSource=rig["scene_source"]) if rig else None,
            showPack=bool(shot.get("motion_pack")) or kind == "code_motion_card",
            characterId=shot.get("character_id") or plan.get("ecosystem_links", {}).get("bunko_character_id"),
            audioLeadSec=shot.get("audio_lead_sec", 0),
            relayFromPrevTail=bool(shot.get("relay_from_prev_tail")),
        ),
        postActions=_actions(kind, pack, clean_base),
        cleanBaseConfigured=clean_base, hasWatermarkBox="watermark_box_norm" in shot,
        monitor=_monitor(plan, shot, i, preview),
    )


def _quote(plan, quote) -> QuoteData:
    labels = {"flow_browser": "Veo 3.1 Fast / Lite", "flow_inbox": "Veo 3.1 Fast / Lite",
              "gemini_veo_api": "Veo API", "volcengine_seedance": "Seedance 2.0 mini"}
    return dict(
        monthlyPoolCredits=plan.get("quote_budget", {}).get("monthly_pool_credits", 1000),
        poolRatioPct=quote["pool_ratio_pct"], canProceed=quote["can_proceed"],
        requiresDoubleConfirm=quote["requires_double_confirm"],
        totalFlowCredits=quote["total_flow_credits"], totalCny=quote["total_cny"], totalUsd=quote["total_usd"],
        markdown=quote["markdown"],
        items=[dict(kind=shot["kind"], shotId=q["shot_id"], model=q["model"],
                    modelLabel=labels.get(q["model"], q["model"]), candidates=q["candidates"],
                    flow=q["flow"], cny=q["cny"], usd=q["usd"])
               for shot, q in zip(plan["shots"], quote["items"])],
    )


def build_board_state(plan, quote, *, studio: bool = False, offline_commands: str = "",
                      previews: Sequence[bool] = ()) -> BoardState:
    errors = gate.validate_project_plan(plan)
    if errors:
        raise ValueError("\n".join(errors))
    shots = plan["shots"]
    if previews and len(previews) != len(shots):
        raise ValueError("Board thumbnail flags must match the shot list")
    target = plan.get("target_resolution", "4k")
    return dict(
        schemaVersion=1, studio=studio,
        project=dict(id=plan["project_id"], title=plan.get("title") or plan["project_id"],
                     mode=plan["mode"], provider=plan["provider"], aspectRatio=plan["aspect_ratio"],
                     fps=plan["fps"], targetResolution=target,
                     resolutionLabel={"4k": "4K", "1080p": "1080p", "720p": "720p"}.get(target, target.upper()),
                     durationSec=sum(s["duration_sec"] for s in shots)),
        quote=_quote(plan, quote),
        colab=dict(localBridgePort=plan.get("colab_workspace", {}).get("local_bridge_port", 8188)),
        offlineCommands="" if studio else offline_commands,
        shots=[shot_data(plan, shot, i, bool(previews[i]) if previews else False)
               for i, shot in enumerate(shots)],
    )


_SCRIPT_ESCAPES = {ord("<"): r"\u003c", ord(">"): r"\u003e", ord("&"): r"\u0026",
                   0x2028: r"\u2028", 0x2029: r"\u2029"}


def serialize_board_state(state: BoardState) -> str:
    """Encode for an inert HTML script, not an HTML attribute or executable code."""
    json_text = json.dumps(state, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    no_literal_links = re.sub(r"(https?):(?=//)", lambda match: match[1] + r"\u003a", json_text, flags=re.I)
    return no_literal_links.translate(_SCRIPT_ESCAPES)
