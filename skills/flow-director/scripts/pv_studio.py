"""Prepared local Studio Pack_04 capability, without GUI or media delivery.

All methods are called under the existing Studio write lock. The shared CLI
transaction additionally retains its same-owner Linux file descriptor flock.
The review ID correlates a live authenticated confirmation; it is not auth.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
from hmac import compare_digest
from pathlib import Path
import re
import secrets
from time import monotonic
from typing import Literal

from .pv_local_cli import run_local_preview
from .pv_pack import PACK_ID
from .pv_project_assets import PvInputError, read_json_bytes, valid_asset_id, valid_digest
from .pv_project_fs import owner_project

BODY_LIMIT = 2048
_BOARD_LIMIT = 1024**2
_REVIEW_SECONDS = 180
_CONFIRMATION = "materialize-local-pv"
_REVIEW_ID = re.compile(r"[0-9a-f]{32}", re.ASCII)
_ARTIFACTS = ("preview.mp4", "lyrics.srt", "preview.json")


class PvStudioError(PvInputError):
    def __init__(self, code: str, status: int):
        super().__init__(code)
        self.code = code
        self.status = status


@dataclass(frozen=True, slots=True)
class Request:
    op: Literal["review", "materialize"]
    plan_id: str
    review_id: str | None = field(default=None, repr=False)
    snapshot_sha256: str | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class _LiveReview:
    plan_id: str
    correlation: str = field(repr=False)
    snapshot: str = field(repr=False)
    board_sha256: str = field(repr=False)
    expires: float


def parse_request(raw: bytes) -> Request:
    invalid = "pv_bad_request"
    try:
        data = read_json_bytes(raw, BODY_LIMIT, invalid)
    except PvInputError:
        raise PvStudioError(invalid, 400) from None
    name = data.get("plan_id")
    if not valid_asset_id(name):
        raise PvStudioError(invalid, 400)
    if data.get("op") == "review" and data.keys() == {"op", "plan_id"}:
        return Request("review", name)
    if (data.get("op") == "materialize"
            and data.keys() == {"op", "plan_id", "review_id", "snapshot_sha256", "confirmation"}
            and data["confirmation"] == _CONFIRMATION
            and type(data["review_id"]) is str and len(data["review_id"]) == 32
            and _REVIEW_ID.fullmatch(data["review_id"]) and valid_digest(data["snapshot_sha256"])):
        return Request("materialize", name, data["review_id"], data["snapshot_sha256"])
    raise PvStudioError(invalid, 400)


class StudioPv:
    def __init__(self, root: Path, selected: Path, current: dict):
        self._root = str(root)
        self._selected = selected.relative_to(root).parts
        self._id = current["project_id"]
        self._pending: _LiveReview | None = None
        with owner_project(self._root, write=False) as project:
            self._owner = (project.uid, project.ids["root"])
            self._board_sha(project, current)
            project.revalidate()

    @staticmethod
    def prepared(root: Path, selected: Path, current: dict) -> StudioPv | None:
        """A missing/unverifiable capability does not affect the ordinary Studio."""
        try:
            return StudioPv(root, selected, current)
        except (OSError, ValueError, KeyError):
            return None

    def _board_sha(self, project, current: dict, snapshot=None) -> str:
        if (project.uid, project.ids["root"]) != self._owner:
            raise PvStudioError("pv_studio_project_replaced", 409)
        if (current.get("project_id") != self._id
                or (snapshot is not None and snapshot.plan.project_id != self._id)):
            raise PvStudioError("pv_studio_project_mismatch", 409)
        raw = project.read_selected_board(self._selected, _BOARD_LIMIT)
        if read_json_bytes(raw, _BOARD_LIMIT, "pv_studio_board_invalid") != current:
            raise PvStudioError("pv_studio_board_changed", 409)
        return sha256(raw).hexdigest()

    def review(self, current: dict, request: Request) -> dict:
        if type(request) is not Request or request.op != "review":
            raise PvStudioError("pv_bad_request", 400)
        self._pending = None
        observed = None

        def selected(project, snapshot):
            nonlocal observed
            observed = self._board_sha(project, current, snapshot)

        try:
            view = run_local_preview(self._root, request.plan_id, review=True, approve_snapshot=None,
                                     check_selected=selected)
        except PvStudioError:
            raise
        except PvInputError as exc:
            raise PvStudioError(str(exc), 409) from None
        if observed is None:
            raise PvStudioError("pv_studio_board_not_checked", 409)
        pending = _LiveReview(request.plan_id, secrets.token_hex(16), view["snapshot_sha256"], observed,
                              monotonic() + _REVIEW_SECONDS)
        self._pending = pending
        return dict(status="review_only", pack_id=PACK_ID, profile=view["profile"], input_count=view["input_count"],
                    asset_bytes_verified=False, review_id=pending.correlation, snapshot_sha256=pending.snapshot,
                    expires_in_seconds=_REVIEW_SECONDS, artifacts=list(_ARTIFACTS))

    def consume(self, request: Request) -> _LiveReview:
        if type(request) is not Request or request.op != "materialize":
            raise PvStudioError("pv_bad_request", 400)
        pending = self._pending
        if pending is None or monotonic() >= pending.expires:
            self._pending = None
            raise PvStudioError("pv_studio_review_required", 409)
        if (request.plan_id != pending.plan_id or type(request.review_id) is not str
                or type(request.snapshot_sha256) is not str
                or not compare_digest(pending.correlation, request.review_id)
                or not compare_digest(pending.snapshot, request.snapshot_sha256)):
            raise PvStudioError("pv_studio_review_mismatch", 409)
        self._pending = None
        return pending

    def materialize(self, current: dict, grant: _LiveReview) -> dict:
        if type(grant) is not _LiveReview or monotonic() >= grant.expires:
            raise PvStudioError("pv_studio_review_required", 409)

        def selected(project, snapshot):
            if self._board_sha(project, current, snapshot) != grant.board_sha256:
                raise PvStudioError("pv_studio_board_changed", 409)

        output = run_local_preview(self._root, grant.plan_id, review=False, approve_snapshot=grant.snapshot,
                                   check_selected=selected)
        return dict(status=output["status"], pack_id=PACK_ID, durability_confirmed=output["durability_confirmed"],
                    artifacts={name: output["artifacts"][name] for name in _ARTIFACTS})
