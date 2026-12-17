"""Read-only, script-free episode timeline overlay for Flow's director board."""
from __future__ import annotations

from html import escape
from pathlib import Path
import os
import stat
import sys

from .fast_assembler import readonly_input
from .universe_core import (
    AXIS_WARNING, FPS, TIERS, Episode, UniverseError, decode_universe_json, plan_universe,
)

_STYLES = """
#flow-universe {
  margin: .8rem 0; padding: .9rem; min-width: 0;
  max-width: 100%; color: var(--text); background: var(--panel);
}
#flow-universe summary {
  cursor: pointer; font-weight: 700; overflow-wrap: anywhere;
}
#flow-universe summary:focus-visible {
  outline: 2px solid var(--cyan); outline-offset: 3px;
}
#flow-universe .universe-meta {
  display: flex; flex-wrap: wrap; gap: .4rem .9rem; margin: .7rem 0;
  color: var(--sub);
}
#flow-universe .universe-grid {
  list-style: none; padding: 0; margin: 0;
  display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 12rem), 1fr));
  gap: .4rem;
}
#flow-universe .universe-cut {
  min-width: 0; padding: .48rem .55rem; border: 1px solid var(--line);
  border-radius: .35rem; background: var(--slot); overflow-wrap: anywhere;
  display: grid; gap: .14rem 0;
}
#flow-universe .universe-cut strong, #flow-universe .universe-cut small {
  white-space: normal; overflow-wrap: anywhere;
}
#flow-universe .universe-time, #flow-universe .universe-cut small { color: var(--sub); }
#flow-universe .universe-warning { color: var(--red); }
#flow-universe .universe-hit { color: var(--good); }
"""


def _timecode(frame: int) -> str:
    sec, remainder = divmod(frame, FPS)
    minutes, seconds = divmod(sec, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}:{remainder:02}"


def render_universe_panel(episode: Episode) -> tuple[str, str]:
    if not isinstance(episode, Episode):
        raise UniverseError("the board requires a validated episode")
    jobs = {job.cut.cut_id: job for job in episode.jobs}
    warnings = sum(c.axis_warning == AXIS_WARNING for c in episode.timeline)
    labels = ("2.5D 角色", "K1/K2 原画", "Krita 作画")
    tiers = dict(zip(TIERS, labels))
    counts = "".join(f"<span>{label} {episode.counts_by_tier[tier]}</span>"
                     for tier, label in tiers.items())
    rows = []
    for cut in episode.timeline:
        w = ('<strong class="universe-warning" title="W_AXIS_180_CROSSED">180° 越轴</strong>'
             if cut.axis_warning == AXIS_WARNING else '<small>轴线未标记</small>')
        status = ('<small class="universe-hit">缓存已核验</small>'
                  if jobs[cut.cut_id].reuse_sha256 is not None else '<small>待渲染</small>')
        rows.append(f'<li class="universe-cut"><strong>{escape(cut.cut_id)}</strong>'
                    f'<span class="universe-time">{_timecode(cut.start_frame)} — '
                    f'{_timecode(cut.end_frame)}</span><small>{tiers[cut.tier]}</small>'
                    f'{w}{status}</li>')
    panel = ('<details id="flow-universe" class="panel" aria-label="整集增量时间线">'
             f'<summary>整集 {escape(episode.episode_id)} · {len(rows)} 卡 · '
             f'{warnings} 条越轴警告 · 仅预览</summary>'
             f'<div class="universe-meta"><span>{FPS} fps</span>{counts}'
             f'<span>待渲染 {len(episode.dirty_ids)}</span></div>'
             f'<ol class="universe-grid">{"".join(rows)}</ol></details>')
    return panel, _STYLES


def load_universe_cli(source: str, project_dir) -> Episode:
    """Owner-selected project-local JSON only, loaded once before exposing a page."""
    if source == "-":
        # Explicit process stdin can also be used by a trusted orchestrator.
        return plan_universe(decode_universe_json(sys.stdin.buffer.read(8 * 1024 * 1024 + 1)))
    candidate = Path(source)
    if candidate.is_absolute() or not candidate.parts or candidate.suffix.lower() != ".json":
        raise UniverseError("--universe requires a project-relative JSON file, or - for stdin")
    root = Path(project_dir).resolve(strict=True)
    path = readonly_input(root, source, require_external=False)
    # No sockets/devices, redirects, hardlinked reads, or unbounded buffering.
    before = path.lstat()
    if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
            or getattr(before, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)):
        raise UniverseError("episode must be a plain project file")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        opened = os.fstat(stream.fileno())
        if _identity(before) != _identity(opened) or readonly_input(root, source, require_external=False) != path:
            raise UniverseError("episode file changed before read")
        raw = stream.read(8 * 1024 * 1024 + 1)
        if _identity(os.fstat(stream.fileno())) != _identity(before) or _identity(path.lstat()) != _identity(before):
            raise UniverseError("episode file changed during read")
    return plan_universe(decode_universe_json(raw))


def _identity(st):
    return (st.st_dev, st.st_ino, st.st_mode, st.st_size, st.st_nlink, st.st_mtime_ns, st.st_ctime_ns)
