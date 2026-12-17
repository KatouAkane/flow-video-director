"""Content-addressed 24 fps cut DAG; no implicit edit-order dependencies or I/O."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from hashlib import sha256
from heapq import heapify, heappop, heappush
import json
import math
import re
from types import MappingProxyType

FPS = 24
TIERS = ("tier1_25d_puppet", "tier2_k1k2_flf2v", "tier3_krita_sakuga")
AXIS_WARNING = "W_AXIS_180_CROSSED"
MAX_CUTS = 2048
MAX_FRAMES = 2 * 60 * 60 * FPS
MAX_ROLES = 64
MAX_RECIPE_BYTES = 32_768
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
_SHA = re.compile(r"[a-f0-9]{64}\Z")
_EPISODE_FIELDS = {"schema_version", "episode_id", "fps", "engine_revision", "cuts"}
_CUT_FIELDS = {"cut_id", "tier", "duration_frames", "recipe", "assets", "depends_on", "axis_warning"}


class UniverseError(ValueError):
    """Invalid episode, cache metadata, or render contract."""


@dataclass(frozen=True)
class Cut:
    cut_id: str
    tier: str
    start_frame: int
    duration_frames: int
    recipe_json: str
    assets: tuple[tuple[str, str], ...]
    dependencies: tuple[tuple[str, str], ...]
    axis_warning: str | None

    @property
    def end_frame(self) -> int:
        return self.start_frame + self.duration_frames

    def recipe(self) -> dict:
        """Fresh copy; consumers cannot mutate the validated job fingerprint."""
        return json.loads(self.recipe_json)


@dataclass(frozen=True)
class Job:
    cut: Cut
    render_key: str
    # An artifact SHA is present only after a caller verified immutable bytes.
    reuse_sha256: str | None


@dataclass(frozen=True)
class Episode:
    episode_id: str
    # Screen/assembly order is separate from DAG execution order.
    timeline: tuple[Cut, ...]
    jobs: tuple[Job, ...]
    duration_frames: int
    counts_by_tier: Mapping[str, int]

    @property
    def dirty_ids(self) -> tuple[str, ...]:
        return tuple(job.cut.cut_id for job in self.jobs if job.reuse_sha256 is None)


def _label(value, field: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise UniverseError(f"{field} must be a 1–64 character ASCII identifier")
    return value


def _digest(value, field: str) -> str:
    if not isinstance(value, str) or not _SHA.fullmatch(value):
        raise UniverseError(f"{field} must be a lower-case SHA-256")
    return value


def _canonical(value) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"),
                      allow_nan=False)


def _normalize_recipe(value) -> str:
    if not isinstance(value, dict):
        raise UniverseError("recipe must be an object")
    remaining = MAX_RECIPE_BYTES

    def visit(node, depth=0):
        nonlocal remaining
        remaining -= 1
        if depth > 16 or remaining < 0:
            raise UniverseError("recipe exceeds depth or complexity budget")
        if isinstance(node, dict):
            for k, item in node.items():
                if not isinstance(k, str) or len(k) > 256:
                    raise UniverseError("recipe keys must be strings of at most 256 characters")
                remaining -= len(k)
                visit(item, depth + 1)
        elif isinstance(node, (list, tuple)):
            if isinstance(node, tuple):
                raise UniverseError("recipe arrays must be JSON lists")
            for item in node:
                visit(item, depth + 1)
        elif isinstance(node, str):
            remaining -= len(node)
        elif type(node) is int:
            if not -(2**53 - 1) <= node <= 2**53 - 1:
                raise UniverseError("recipe integer outside interoperable JSON range")
        elif type(node) is float:
            if not math.isfinite(node):
                raise UniverseError("recipe numbers must be finite")
        elif node is not None and type(node) is not bool:
            raise UniverseError("recipe must be JSON data")
        if remaining < 0:
            raise UniverseError("recipe exceeds complexity budget")

    visit(value)
    packed = _canonical(value)
    if len(packed) > MAX_RECIPE_BYTES:
        raise UniverseError("recipe exceeds its byte budget")
    return packed


def _roles(value, field: str, validate) -> tuple[tuple[str, str], ...]:
    if not isinstance(value, dict) or len(value) > MAX_ROLES:
        raise UniverseError(f"{field} must be an object with at most {MAX_ROLES} roles")
    return tuple(sorted((_label(k, field), validate(v, field)) for k, v in value.items()))


def _read_episode(document) -> tuple[str, str, tuple[Cut, ...], int]:
    if (not isinstance(document, dict) or document.keys() != _EPISODE_FIELDS
            or document.get("schema_version") != "1.0"
            or type(document.get("fps")) is not int or document["fps"] != FPS):
        raise UniverseError("expected a complete version 1.0 24 fps universe document")
    episode_id = _label(document["episode_id"], "episode_id")
    revision = _digest(document["engine_revision"], "engine_revision")
    source = document["cuts"]
    if not isinstance(source, list) or not 1 <= len(source) <= MAX_CUTS:
        raise UniverseError(f"cuts must contain 1–{MAX_CUTS} entries")
    seen: set[str] = set()
    cuts: list[Cut] = []
    cursor = 0
    for row in source:
        if (not isinstance(row, dict) or set(row) - _CUT_FIELDS
                or (_CUT_FIELDS - {"axis_warning"}) - set(row)):
            raise UniverseError("cut has missing or unexpected fields")
        cut_id = _label(row["cut_id"], "cut_id")
        if cut_id in seen:
            raise UniverseError(f"duplicate cut_id {cut_id}")
        seen.add(cut_id)
        tier = row["tier"]
        if tier not in TIERS:
            raise UniverseError(f"invalid tier for {cut_id}")
        n = row["duration_frames"]
        if type(n) is not int or not 1 <= n <= MAX_FRAMES or cursor + n > MAX_FRAMES:
            raise UniverseError(f"invalid cut or episode duration at {cut_id}")
        axis = row.get("axis_warning")
        if axis is not None and axis != AXIS_WARNING:
            raise UniverseError(f"unknown axis state at {cut_id}")
        cuts.append(Cut(cut_id, tier, cursor, n, _normalize_recipe(row["recipe"]),
                        _roles(row["assets"], "assets", _digest),
                        _roles(row["depends_on"], "depends_on", _label), axis))
        cursor += n
    return episode_id, revision, tuple(cuts), cursor


def _toposort(timeline: tuple[Cut, ...]) -> tuple[Cut, ...]:
    by_id = {cut.cut_id: cut for cut in timeline}
    outgoing: dict[str, list[str]] = {key: [] for key in by_id}
    unmet: dict[str, int] = {}
    for cut in timeline:
        parents = {dep for _, dep in cut.dependencies}
        if cut.cut_id in parents or parents - by_id.keys():
            raise UniverseError(f"unknown or self dependency for {cut.cut_id}")
        unmet[cut.cut_id] = len(parents)
        for parent in parents:
            outgoing[parent].append(cut.cut_id)
    # Lexical order resolves ties independently of assembly order.
    queue = [key for key, n in unmet.items() if n == 0]
    heapify(queue)
    order = []
    while queue:
        key = heappop(queue)
        order.append(by_id[key])
        for successor in outgoing[key]:
            unmet[successor] -= 1
            if not unmet[successor]:
                heappush(queue, successor)
    if len(order) != len(timeline):
        raise UniverseError("dependency cycle in episode")
    return tuple(order)


def plan_universe(document, cache_index: dict[str, str] | None = None, *,
                  verified_artifacts: frozenset[str] = frozenset()) -> Episode:
    """Plan the exact dirty set. The trusted caller supplies content-verified SHA digests.

    Cache entries map render key -> SHA-256 of rendered artifact bytes. An entry alone
    is never a hit. Playback reordering does not re-render independent clips. A dirty
    true dependency conservatively invalidates consumers even if its key is unchanged
    (for example when its cached artifact went missing).
    """
    episode_id, revision, timeline, duration = _read_episode(document)
    cache = {} if cache_index is None else cache_index
    if not isinstance(cache, dict) or len(cache) > MAX_CUTS:
        raise UniverseError("invalid cache index")
    for key, value in cache.items():
        _digest(key, "cache key")
        _digest(value, "cache artifact")
    if not isinstance(verified_artifacts, frozenset) or len(verified_artifacts) > MAX_CUTS:
        raise UniverseError("invalid verified artifact set")
    for value in verified_artifacts:
        _digest(value, "verified artifact")
    counts = dict.fromkeys(TIERS, 0)
    jobs: dict[str, Job] = {}
    for cut in _toposort(timeline):
        counts[cut.tier] += 1
        # Axis marks are ordinarily UI metadata; present them in recipe too if baked in.
        key = sha256(_canonical([
            "flow-universe-cut-v1", episode_id, FPS, revision, cut.cut_id, cut.tier,
            cut.duration_frames, cut.recipe_json, cut.assets,
            [(role, jobs[dep].render_key) for role, dep in cut.dependencies],
        ]).encode("utf-8")).hexdigest()
        hit = cache.get(key)
        if hit not in verified_artifacts or any(jobs[d].reuse_sha256 is None for _, d in cut.dependencies):
            hit = None
        jobs[cut.cut_id] = Job(cut, key, hit)
    return Episode(episode_id, timeline, tuple(jobs.values()), duration, MappingProxyType(counts))


def execute_pending(
    episode: Episode,
    render: Callable[[Job, Mapping[str, str]], str],
    verify_artifact: Callable[[str], bool],
) -> dict[str, str]:
    """Run and verify dirty jobs in topological order. Return an index, never publish it.

    The callback resolves logical assets from owner-approved, content-verified input
    storage and returns the immutable artifact digest. Callers publish the new index
    only on success. Verify each distinct artifact against actual storage, not metadata.
    """
    verified: set[str] = set()
    results_by_cut = {}
    index = {}
    for job in episode.jobs:
        cut = job.cut
        sha = job.reuse_sha256
        if sha is not None and sha not in verified and verify_artifact(sha) is not True:
            raise UniverseError(f"cached artifact changed after planning: {cut.cut_id}")
        if sha is None:
            parents = MappingProxyType({role: results_by_cut[dep] for role, dep in cut.dependencies})
            sha = _digest(render(job, parents), "result")
            if verify_artifact(sha) is not True:
                raise UniverseError(f"new artifact verification failed for {cut.cut_id}")
        verified.add(sha)
        results_by_cut[cut.cut_id] = sha
        index[job.render_key] = sha
    return index


def decode_universe_json(raw: bytes) -> dict:
    """Bound input, and reject ambiguous duplicate keys and non-finite constants."""
    if not isinstance(raw, bytes) or len(raw) > 8 * 1024 * 1024:
        raise UniverseError("universe JSON exceeds 8 MiB")

    def unique(pairs):
        out = {}
        for key, value in pairs:
            if key in out:
                raise UniverseError("duplicate JSON key")
            out[key] = value
        return out

    def reject(_):
        raise UniverseError("non-finite JSON constant")

    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=reject)
    except (UnicodeError, ValueError, RecursionError) as exc:
        if isinstance(exc, UniverseError):
            raise
        raise UniverseError("invalid universe JSON") from exc
