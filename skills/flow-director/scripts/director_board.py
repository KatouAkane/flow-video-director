"""Self-contained board exporter and Studio page, with static compatibility views."""

import re
from pathlib import Path
from string import Template

if __package__:
    from .director_board_state import build_board_state, serialize_board_state
    from .universe_board import render_universe_panel
    from .director_board_templates import card, continuity, esc, icon, ledger, monitor, post_tools, preview_jpeg, timeline
else:
    from director_board_state import build_board_state, serialize_board_state
    from director_board_templates import card, continuity, esc, icon, ledger, monitor, post_tools, preview_jpeg, timeline


_WEB_ROOT = Path(__file__).resolve().parent.parent / "studio_web"
_ASSET_MAX_BYTES = 1 << 20
_HTTP_LITERAL = re.compile(r"https?://", re.I)


def _read_board_source(folder, name):
    path = _WEB_ROOT / folder / name
    try:
        if path.resolve(strict=True) != path or not path.is_file():
            raise ValueError(f"Director board asset must be a plain file: {name}")
        with path.open("rb") as stream:
            data = stream.read(_ASSET_MAX_BYTES + 1)
    except FileNotFoundError:
        raise ValueError(f"Director board source {name} is missing; build studio_web first") from None
    if not data or len(data) > _ASSET_MAX_BYTES:
        raise ValueError(f"Director board asset is empty or oversized: {name}")
    text = data.decode("utf-8")
    if not text.strip() or _HTTP_LITERAL.search(text):
        raise ValueError(f"Director board source is not safe for inline use: {name}")
    return text


def _trusted_asset(name, closing):
    text = _read_board_source("dist", name)
    if (closing in text.lower()
            or (name == "board.css" and re.search(r"@import\b", text, flags=re.I))):
        raise ValueError(f"Director board asset is not safe for inline use: {name}")
    return text


def _disable_text_autolinks(markup):
    return re.sub(r"(https?):(?=//)", r"\1&#58;", markup, flags=re.I)


def pipeline(plan, plan_path, project_dir):
    def ps(path):
        return "'" + str(path).replace("'", "''") + "'"

    cli = "python -B " + ps(Path(__file__).with_name("director_cli.py").resolve())
    args = f"--plan {ps(plan_path)} --project-dir {ps(project_dir)}"
    master = project_dir / "output" / f"master_{plan.get('target_resolution', '4k')}.mp4"
    qa = project_dir / "qa"
    steps = []
    for shot in plan["shots"]:
        if not shot["kind"].startswith("flow_") and shot["kind"] != "colab_3d_v2v_shot":
            continue
        sid = shot["shot_id"]
        path = ps(project_dir / "inbox" / (sid + ".mp4"))
        steps.append(f"{cli} qa-frames --video {path} --fps {plan['fps']} --window {shot['duration_sec']} "
                     f"--check-loop-seam --contact-sheet {ps(qa / (sid + '_contact_sheet.jpg'))} "
                     f"--report {ps(qa / (sid + '.frames.json'))}")
        steps.append(f"{cli} qa-audio --media {path} --report {ps(qa / (sid + '.audio.json'))}")
    steps.append(f"{cli} build-timeline {args} --preview --render {ps(project_dir / 'output/preview.mp4')}")
    steps.append(f"{cli} export-draft --plan {ps(plan_path)} "
                 f"--clips {ps(project_dir / 'work/clips.json')} --out {ps(project_dir / 'jianying_draft')}")
    body = "\n  if ($LASTEXITCODE -ne 0) { return }\n  ".join(steps)
    return (f"& {{\n  {body}\n}}\n"
            f"# {cli} build-timeline {args} --render {ps(master)}\n"
            f"# {cli} serve {args}")


def board_page(plan, quote, plan_path, project_dir, token="", *, f1_ui=False, pv_board_plan_id=None, universe=None):
    studio = bool(token)
    # Validate before inspecting any reference image or assembling output.
    state = build_board_state(plan, quote, studio=studio)
    css = _trusted_asset("board.css", "</style")
    js = _trusted_asset("board.js", "</script")
    universe_panel = ""
    if universe is not None:
        if not __package__:
            raise ValueError("Episode UI requires the Flow package entrypoint")
        universe_panel, extra_styles = render_universe_panel(universe)
        css += extra_styles
    shots = plan["shots"]
    target_res = state["project"]["targetResolution"]
    res_label = state["project"]["resolutionLabel"]
    title = esc(state["project"]["title"])
    duration = state["project"]["durationSec"]
    approved = state["quote"]["canProceed"]
    high = state["quote"]["requiresDoubleConfirm"]
    status = "已审批 · 可开拍" if approved else "高额消耗 · 需二次确认" if high else "待用户确认报价"
    port = state["colab"]["localBridgePort"]
    commands = "" if studio else pipeline(plan, plan_path, project_dir)
    state["offlineCommands"] = commands
    rows = []
    for i, (shot, view) in enumerate(zip(shots, state["shots"]), 1):
        src = preview_jpeg(shot, plan_path.parent, studio)
        if src is not None:
            view["monitor"]["previewInDom"] = True
            view["monitor"]["placeholder"]["headline"] = ""
            view["monitor"]["placeholder"]["subline"] = ""
        rows.append(card(plan, shot, i, plan_path.parent, studio, preview_src=src, view=view))
    cards = "".join(rows)

    local_exports = ""
    if studio and (f1_ui is True or isinstance(pv_board_plan_id, str)):
        attrs = ' data-f1="1"' if f1_ui is True else ""
        if isinstance(pv_board_plan_id, str):
            attrs += ' data-pv-plan="' + esc(pv_board_plan_id) + '"'
        local_exports = '<section id="flow-local-exports" class="panel" aria-label="本地交付" hidden' + attrs + '></section>'

    markup = dict(
        local_exports=local_exports, universe_panel=universe_panel,
        token=esc(token), title=title, project_id=esc(plan["project_id"]), high=str(int(high)),
        provider=esc(plan["provider"]), approved_class="ok" if approved else "",
        status=status, shot_count=str(len(shots)), port=str(port), shot_count_padded=f"{len(shots):02}",
        duration=f"{duration:.2f}", fps=str(plan["fps"]), aspect_ratio=esc(plan["aspect_ratio"]),
        target_resolution=esc(target_res), timeline=timeline(shots), ledger=ledger(plan, quote),
        cards=cards, approval_disabled="disabled" if approved else "", resolution_label=esc(res_label),
        commands=esc(commands),
    )
    for name in ("slate", "view", "grid", "theme", "export", "copy", "tick", "play", "save", "close"):
        markup[f"icon_{name}"] = icon(name)
    shell = Template(_read_board_source("templates", "board.html"))
    return shell.substitute({name: _disable_text_autolinks(value) for name, value in markup.items()},
                            bootstrap=serialize_board_state(state), styles=css, script=js)
