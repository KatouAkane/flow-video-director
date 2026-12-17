"""Owner-invoked, review-then-confirm CLI for the bounded Anime Book PV pack."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from hashlib import sha256
from hmac import compare_digest
import json

from . import pv_film, pv_pack
from .pv_project_assets import (AssetApproval, AssetCapture, ProjectScope, PvInputError, _CAPTURE_LIMITS,
                                read_json_bytes, valid_asset_id, valid_digest)
from .pv_project_fs import Project, owner_project

_APPROVAL_SCHEMA = "Flow/MusicMvPvAssets/1"
_APPROVAL_LIMIT = 8192
_EXTENSION = {"art_rgba8": "rgba8", "matte_rgba8": "rgba8", "native_grid": "json", "dry_vocal_pcm16": "wav",
              "bgm_master_pcm16": "wav", "vocal_dry_wav": "wav"}


@dataclass(frozen=True, slots=True)
class Review:
    document: bytes = field(repr=False)
    declaration: bytes = field(repr=False)
    plan: pv_pack.PvPlan
    scope: ProjectScope
    approved: tuple[AssetApproval, ...] = field(repr=False)
    digest: str


def _digest(data: bytes) -> str:
    return sha256(data).hexdigest()


def _owner_review(project: Project, name: str) -> Review:
    doc = project.read("plans", name + ".json", pv_pack.PLAN_LIMIT)
    film = read_json_bytes(doc, pv_pack.PLAN_LIMIT, "invalid_pv_plan").get("schema") == pv_film.SCHEMA
    plan = pv_film.parse_plan(doc) if film else pv_pack.parse_plan(doc)
    slots = pv_film.SLOTS if film else pv_pack._SLOT_ROLES
    declaration = project.read("approvals", name + ".json", _APPROVAL_LIMIT)
    code = "pv_invalid_owner_approval_declaration"
    manifest = read_json_bytes(declaration, _APPROVAL_LIMIT, code)
    if (manifest.keys() != {"schema", "project_id", "project_revision", "plan_sha256", "assets"}
            or (manifest["schema"], manifest["project_id"], manifest["project_revision"], manifest["plan_sha256"])
            != (_APPROVAL_SCHEMA, plan.project_id, plan.project_revision, _digest(doc))):
        raise PvInputError(code)
    bindings = dict(plan.bindings)
    expected = {bindings[slot]: role for slot, role in slots if slot in bindings}
    rows = manifest["assets"]
    if type(rows) is not list or len(rows) != len(expected):
        raise PvInputError(code)
    scope = ProjectScope(plan.project_id, project.mount_scope, plan.project_revision)
    approved = {}
    total = 0
    for item in rows:
        if (type(item) is not dict or item.keys() != {"asset_id", "role", "byte_length", "sha256"}
                or not valid_asset_id(item["asset_id"]) or item["asset_id"] in approved
                or type(item["role"]) is not str or expected.get(item["asset_id"]) != item["role"]
                or type(item["byte_length"]) is not int or not 1 <= item["byte_length"] <= _CAPTURE_LIMITS[item["role"]]
                or not valid_digest(item["sha256"])):
            raise PvInputError(code)
        total += item["byte_length"]
        if total > 3 * 1024**2:
            raise PvInputError(code)
        approved[item["asset_id"]] = AssetApproval(scope, item["asset_id"], item["role"], item["byte_length"], item["sha256"])
    state = json.dumps(["flow.pv.local-review.v1", project.uid, project.ids, name, _digest(doc), _digest(declaration)],
                       sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode("ascii")
    return Review(doc, declaration, plan, scope, tuple(approved[key] for key in expected), _digest(state))


def _acquire(project: Project, review: Review) -> tuple[AssetCapture, ...]:
    found = []
    for item in review.approved:
        raw = project.read("assets", f"{item.asset_id}.{_EXTENSION[item.role]}", item.byte_length)
        if len(raw) != item.byte_length or not compare_digest(_digest(raw), item.sha256):
            raise PvInputError("pv_approved_asset_changed")
        found.append(AssetCapture(review.scope, item.asset_id, item.role, raw))
    return tuple(found)


def run_local_preview(project_dir: str, name: str, *, review: bool, approve_snapshot: str | None,
                      check_selected: Callable[[Project, Review], None] | None = None) -> dict:
    """Shared owner transaction; the optional Studio guard runs under the same project flock."""
    if not valid_asset_id(name):
        raise PvInputError("pv_logical_plan_id_required")
    if type(review) is not bool or review == (approve_snapshot is not None) or (not review and not valid_digest(approve_snapshot)):
        raise PvInputError("pv_explicit_review_or_confirmation_required")
    try:
        with owner_project(project_dir, write=not review) as project:
            snapshot = _owner_review(project, name)
            film = snapshot.plan.profile in pv_film.PROFILES
            if film and check_selected is not None:
                # Existing Studio confirmation describes a silent preview only.
                raise PvInputError("pv_film_owner_cli_required")
            if check_selected is not None:
                check_selected(project, snapshot)
            project.revalidate()
            output_name = f"{name}-{snapshot.digest[:20]}"
            output_dir = "pv/output/" + output_name
            if review:
                result = dict(status="review_only", pack_id=pv_pack.PACK_ID, profile=snapshot.plan.profile,
                              input_count=len(snapshot.approved), snapshot_sha256=snapshot.digest,
                              asset_bytes_verified=False, output_directory=output_dir)
                if film:
                    result.update(duration_ms=3000, audio="bgm_master_only_aac", vocal_dry="mouth_cues_only")
                return result
            if not compare_digest(snapshot.digest, approve_snapshot):
                raise PvInputError("pv_review_snapshot_changed")
            project.require_unpublished(output_name)
            assets = _acquire(project, snapshot)
            assemble = pv_film.assemble if film else pv_pack.assemble_pack_04
            content = assemble(snapshot.document, snapshot.scope, snapshot.approved, assets)
            if _owner_review(project, name) != snapshot or _acquire(project, snapshot) != assets:
                raise PvInputError("pv_input_snapshot_changed_before_publish")
            if check_selected is not None:
                check_selected(project, snapshot)
            artifacts = {"preview.mp4": content.mp4, "lyrics.srt": content.srt, "preview.json": content.manifest}
            durable = project.publish(output_name, artifacts)
            return dict(status="published", durability_confirmed=durable, output_directory=output_dir,
                        artifacts={key: _digest(value) for key, value in artifacts.items()})
    except PvInputError:
        raise
    except OSError:
        raise PvInputError("pv_local_project_io_failed") from None
    except (ValueError, RuntimeError):
        raise PvInputError("pv_local_preview_failed") from None
