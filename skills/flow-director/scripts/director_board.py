"""Single-file director board shared by the offline exporter and local Studio."""
import base64
import html
import io
import json
import re
from pathlib import Path

from PIL import Image

if __package__:
    from . import quote_gate as gate
    from .pack_renderer import PACK_IDS
else:
    import quote_gate as gate
    from pack_renderer import PACK_IDS


def esc(value):
    return html.escape(str(value))


def icon(name):
    paths = {
        "slate": "M3 10h18v11H3z M3 10l-1-5 18-3 1 5z M7 4l4 4m3-5 4 4M7 15h10M7 18h6",
        "grid": "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
        "view": "M2 4h20v16H2z M11 4v16M14 9h5m-5 4h4",
        "theme": "M12 3a9 9 0 1 0 .01 0 M12 3v18a9 9 0 0 0 0-18",
        "copy": "M9 8h11v13H9z M5 16H3V3h12v2",
        "reset": "M4 4v6h6 M4 10a8.5 8.5 0 1 1 1 7",
        "play": "M6 4v16l13-8z",
        "wave": "M2 12h4l3-8 5 16 3-8h5",
        "save": "M4 3h13l4 4v14H4z M8 3v6h8V3 M8 21v-8h9v8",
        "export": "M5 13v7h14v-7 M12 15V3m-5 5 5-5 5 5",
        "close": "M5 5l14 14M5 19 19 5",
        "tick": "M4 13l5 5L20 6",
        "frame": "M9 4H4v5m11-5h5v5M4 15v5h5m11-5v5h-5 M8 8h8v8H8z",
    }
    return (f'<svg class="icon" aria-hidden="true" viewBox="0 0 24 24">'
            f'<path d="{paths[name]}"/></svg>')


def ledger(plan, quote):
    pool = plan.get("quote_budget", {}).get("monthly_pool_credits", 1000)
    models = {"flow_browser": "Veo 3.1 Fast / Lite", "flow_inbox": "Veo 3.1 Fast / Lite",
              "gemini_veo_api": "Veo API", "volcengine_seedance": "Seedance 2.0 mini"}
    rows = []
    for shot, item in zip(plan["shots"], quote["items"]):
        ratio = item["flow"] * 100 / pool if pool else 0
        model = models.get(item["model"], item["model"])
        rows.append(f"""<tr class="{shot['kind']}">
          <th title="{shot['kind']}"><i></i>{esc(item['shot_id'])}</th>
          <td title="{esc(item['model'])}">{esc(model)}</td>
          <td>×{item['candidates']}</td><td>{item['flow']}</td>
          <td>{item['cny']:.2f}</td><td>{item['usd']:.2f}</td>
          <td><span class="meter"><b style="width:{min(100,ratio)}%"></b></span>
          {f'{ratio:.2f}%' if pool else '—'}</td></tr>""")
    ratio = quote["pool_ratio_pct"]
    return f"""<details class="panel ledger" open>
    <summary><span class="eyebrow">GATE 0</span> 制片报价
      <strong>{quote['total_flow_credits']} Flow</strong>
      <span>¥ {quote['total_cny']:.2f}　$ {quote['total_usd']:.2f}</span>
      <span class="push">月池 {pool:,}　{f'{ratio:g}%' if ratio is not None else '—'}</span></summary>
    <div class="scroll"><table><thead><tr><th>镜头</th><th>模型 / 通道</th><th>抽卡</th>
    <th>积分</th><th>CNY</th><th>USD</th><th>月池占比</th></tr></thead>
    <tbody>{''.join(rows)}</tbody></table></div>
    <details class="source"><summary>Markdown 报价单</summary>
    <button data-copy=".quote-markdown">{icon('copy')}复制报价</button>
    <pre class="quote-markdown">{esc(quote['markdown'])}</pre></details></details>"""


def timeline(shots):
    duration = sum(s["duration_sec"] for s in shots)
    cuts, tracks = [], []
    for i, s in enumerate(shots, 1):
        title = esc(f"{s['shot_id']} · {s['duration_sec']:g}s")
        style = f'flex:{s["duration_sec"]} 1 0'
        cuts.append(f'<button class="{s["kind"]}" data-jump="{i}" style="{style}" title="{title}" '
                    f'aria-label="{title}">{i:02}　{title}</button>')
        tracks.append(f'<span class="{s["kind"]}" style="{style}"></span>')
    ticks = "".join(f"<span>{duration*i/8:05.2f}</span>" for i in range(9))
    return f"""<nav class="panel reel" aria-label="分镜时间轴">
      <div class="eyebrow">TC / s</div><div class="ticks">{ticks}</div>
      <div>V1</div><div class="cuts">{''.join(cuts)}</div>
      <div>FX</div><div class="track">{''.join(tracks)}</div></nav>"""


def monitor(plan, shot, base, studio, index=None):
    w, h = gate.NATIVE_720P_SIZES[plan["aspect_ratio"]]
    ref = shot.get("clean_base_image")
    artwork = ref or shot.get("start_ref_image")
    path = base / artwork if artwork else None
    if path and (not studio or path.resolve().is_relative_to(base)) and path.is_file():
        with Image.open(path) as image:
            image.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            image.convert("RGB").save(buf, format="JPEG", quality=92)
        src = base64.b64encode(buf.getvalue()).decode("ascii")
        preview = f'<img alt="首尾参考原画" draggable="false" src="data:image/jpeg;base64,{src}">'
    else:
        typo = shot.get("typography", {})
        label = "参考原画待就位" if ref else "排版样张" if typo else "等待素材入箱"
        preview = f"""<div class="placeholder {'slate' if not typo else ''}" style="--ink:{typo.get('accent_hex','#F59E0B')}">
        <small>{label}</small><strong>{esc(typo.get('headline',shot['shot_id']))}</strong>
        <span>{esc(typo.get('subline',ref or shot.get('texture_class','')))}</span></div>"""
    needs_watermark_hud = shot["kind"].startswith("flow_") or bool(ref) or "watermark_box_norm" in shot
    overlay_attrs = 'aria-hidden="true"'
    shapes = tools = ""
    if needs_watermark_hud:
        box = json.dumps(shot.get("watermark_box_norm", [.86, .88, .995, .995]))
        overlay_attrs = f'data-box="{box}" aria-label="拖拽框选水印区域"'
        shapes = '<path class="ring" fill-rule="evenodd"/><rect class="fade"/><rect class="box"/>'
        tools = f"""
       <div class="rail tools">{icon('frame')}<span>拖拽框选</span>
       <span class="legend">羽化 12 px</span><span class="ring-count"></span></div>
       <div class="rail coords"><code class="coordinates" title="watermark_box_norm"></code>
       <button data-copy=".coordinates" title="复制坐标">{icon('copy')}</button>
       <button data-reset title="重置水印框">{icon('reset')}</button>
       <button data-save class="live">{icon('save')}保存</button></div>"""
    arc = plan["mode"] == "narrative_cut" or "arc_anchor_norm" in shot or "relay_from_prev_tail" in shot
    modes = onion = ""
    if arc:
        config = plan.get("narrative_arc_lock", {})
        target = config.get("target_anchor_norm", [.5, .382])
        source = shot.get("arc_anchor_norm", target)
        overlay_attrs = (overlay_attrs.replace('aria-hidden="true"', '') +
                         f' data-target="{json.dumps(target)}" data-anchor="{json.dumps(source)}"'
                         f' data-max-zoom="{config.get("max_zoom", 1.14)}"')
        shapes += """<g class="arc">
          <rect class="crop"/><path class="target" d="M-52 0H52M0 -52V52"/>
          <circle class="pin" r="11"/></g>"""
        patch = '<button data-hud="patch" aria-pressed="false">水印框</button>' if needs_watermark_hud else ''
        modes = f"""<div class="rail modes"><span>HUD</span>{patch}
          <button data-hud="arc" aria-pressed="true">弧顶靶心</button>
          <button data-hud="play" aria-pressed="false" hidden>播放控制</button></div>"""
        tools += f"""<div class="rail arc-tools">
          <code class="anchor-readout"></code><button data-arc-save class="live">{icon('save')}保存弧顶</button></div>"""
        if index is None:
            index = next((i for i, s in enumerate(plan["shots"]) if s["shot_id"] == shot["shot_id"]), 0)
        if index > 0:
            onion = '<img class="onion-skin" hidden alt="前镜叠影" draggable="false">'
            tools += """<div class="rail onion-tools">
              <button data-onion aria-pressed="false">前镜洋葱皮</button>
              <input data-opacity type="range" min="0" max="75" value="38" aria-label="叠影透明度">
              <output>38%</output><span class="onion-source"></span></div>"""
    return f"""<section class="monitor" data-mode="{'arc' if arc else 'patch'}"><div class="rail">
       <span class="eyebrow">MONITOR</span><span>{w} × {h}</span>
       <span class="ready" hidden>后期片已就绪</span>
       <button data-switch hidden>查看视频</button><button data-sheet hidden>接触表</button></div>
       <div class="rail variants" hidden><button data-variant="processed">后期片</button>
       <button data-variant="raw">原始片</button></div>{modes}
       <div class="bezel"><div class="screen" style="--ratio:{w/h}">
       {preview}
       <video controls playsinline hidden></video>{onion}
       <svg class="overlay" viewBox="0 0 {w} {h}" {overlay_attrs}>
         <path class="corners" d="M16 52V16H52 M{w-52} 16h36v36 M16 {h-52}v36h36 M{w-52} {h-16}h36v-36"/>
         <path class="reticle" d="M{w//2-10} {h//2}h20m-10 -10v20"/>
         {shapes}
       </svg></div></div>
       {tools}</section>"""


def continuity(plan, shot, pack):
    tags = []
    if rig := shot.get("camera_rig_3d"):
        tags.append(f'<span class="rig">3D · {esc(rig["preset"])} · FOV {rig.get("fov_deg",35):g}°'
                    f' · {esc(rig["scene_source"])}</span>')
    if shot.get("motion_pack") or shot["kind"] == "code_motion_card":
        tags.append(f'<span>{esc(pack)}</span>')
    character = shot.get("character_id") or plan.get("ecosystem_links", {}).get("bunko_character_id")
    if character:
        tags.append(f'<span>{esc(character)} <b class="palette"></b></span>')
    lead = shot.get("audio_lead_sec", 0)
    if lead:
        tags.append(f'<span class="cut">{"J" if lead < 0 else "L"}-Cut {lead:+.2f}s</span>')
    if shot.get("relay_from_prev_tail"):
        tags.append('<span class="relay">前镜尾帧接力</span>')
    return "".join(tags)


def post_tools(shot, pack):
    kind = shot["kind"]
    buttons = []
    if kind == "colab_3d_v2v_shot":
        buttons.extend(['<button data-job="rig-preview">0 算力线框预演</button>',
                        '<button data-wireframe disabled>查看线框预演</button>'])
    if kind.startswith("flow_") or kind == "colab_3d_v2v_shot":
        if shot.get("clean_base_image"):
            hidden = "" if "watermark_box_norm" in shot else " hidden"
            buttons.append(f'<button data-job="clean-patch"{hidden} disabled>Gate 3 去水印</button>')
        if kind == "flow_loop_wallpaper":
            buttons.append('<button data-job="close-loop" disabled>无缝闭合</button>')
        buttons.append('<button data-job="extract-tail" disabled>提尾帧接力</button>')
    elif kind == "code_motion_card" and pack in PACK_IDS:
        buttons.append('<button data-job="render-pack">直渲动效入箱</button>')
    return f'<div class="rail live post">{"".join(buttons)}</div>' if buttons else ""


def card(plan, shot, i, base, studio):
    sid, kind = esc(shot["shot_id"]), shot["kind"]
    pack = shot.get("motion_pack") or plan.get("motion_pack", "fast_ffmpeg")
    subtitle = shot.get("subtitle_line")
    track = (f'<div class="subtitle"><b>SRT</b> 外挂字幕轨 · 不进视频模型'
             f'<p>{esc(subtitle)}</p></div>' if subtitle else "")
    is_flow = kind.startswith("flow_") or kind == "colab_3d_v2v_shot"
    if is_flow or shot.get("prompt_5block"):
        target = plan.get("narrative_arc_lock", {}).get("target_anchor_norm", (.5, .382))
        blocks = gate.prompt_blocks(shot, plan["mode"], target)
    else:
        typo = shot.get("typography", {})
        blocks = [("Shot Type", f"{kind} · Static 4K / Code Motion Card — do NOT send to video model"),
                  ("Headline", typo.get("headline") or shot.get("clean_base_image", "")),
                  ("Subline", typo.get("subline", "—")), ("Accent Hex", typo.get("accent_hex", "—")),
                  ("Motion Pack", pack)]
    prompt = "\n".join(f"{key}: {value}" for key, value in blocks)
    panels = "".join(f'<div><dt>{n:02}　{esc(k)}</dt><dd>{esc(v)}</dd></div>'
                     for n, (k, v) in enumerate(blocks, 1))
    return f"""<article id="shot-{i}" class="panel {kind}" data-shot-card="{sid}">
      <header><i></i><span class="number">{i:02}</span><h2>{sid}</h2>
      <code class="push">inbox/{sid}.mp4</code></header>
      <div class="split">{monitor(plan,shot,base,studio,i-1)}
      <section class="inspector"><div class="spec"><span>{kind}</span>
      <span>{shot['duration_sec']:g} s</span><span>×{shot.get('candidates_multiplier',1)}</span>
      <span>{esc(shot.get('texture_class','general'))}</span>
      <span>{esc(shot.get('native_download_res',shot.get('image_model','local')))}</span>
      {'<span title="lock_same_first_last_frame">首尾同帧锁死</span>' if shot.get('lock_same_first_last_frame') else ''}
      {continuity(plan,shot,pack)}</div>{track}
      <button data-expand aria-expanded="false" aria-controls="blocks-{i}">展开 5 段指令</button>
      <dl id="blocks-{i}">{panels}</dl><pre hidden class="prompt-code">{esc(prompt)}</pre>
      <div class="qa" hidden><svg viewBox="0 0 500 52" preserveAspectRatio="none" aria-label="逐帧位移与截尾窗">
        <rect height="52"/><polyline/></svg><div class="readings"></div><div class="purity"></div></div>
      {post_tools(shot,pack)}
      <footer><button data-copy-btn class="primary">{icon('copy')}复制 Prompt</button>
      <button data-audit class="live" disabled>{icon('wave')}Gate 2 质检</button>
      <label class="push"><input type="checkbox" data-done-check>{icon('tick')}已下载归档</label></footer>
      </section></div></article>"""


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


def board_page(plan, quote, plan_path, project_dir, token=""):
    errors = gate.validate_project_plan(plan)
    if errors:
        raise ValueError("\n".join(errors))
    shots = plan["shots"]
    target_res = plan.get("target_resolution", "4k")
    res_label = {"4k": "4K", "1080p": "1080p", "720p": "720p"}.get(target_res, target_res.upper())
    title = esc(plan.get("title") or plan["project_id"])
    duration = sum(s["duration_sec"] for s in shots)
    approved, high = quote["can_proceed"], quote["requires_double_confirm"]
    status = "已审批 · 可开拍" if approved else "高额消耗 · 需二次确认" if high else "待用户确认报价"
    port = plan.get("colab_workspace", {}).get("local_bridge_port", 8188)
    cards = "".join(card(plan, s, i, plan_path.parent, bool(token)) for i, s in enumerate(shots, 1))
    commands = "" if token else pipeline(plan, plan_path, project_dir)
    page = f"""<!doctype html>
<html lang="zh-CN" data-theme="dark"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="flow-token" content="{esc(token)}"><link rel="icon" href="data:,">
<title>{title} · Flow Video Director</title><style>{CSS}</style></head>
<body data-project="{plan['project_id']}" data-high="{int(high)}">
<div class="top"><div class="bar">
<div class="brand">{icon('slate')}</div>
<div class="identity"><h1>{title}</h1><div>{plan['project_id']}　/　{esc(plan['provider'])}</div></div>
<div class="lamp push">720p 原生</div><span class="stamp {'ok' if approved else ''}">{status}</span>
<div id="progress">复制 0/{len(shots)}　归档 0/{len(shots)}</div>
<button class="live" id="cloud-toggle" aria-controls="cloud" aria-expanded="false"><i></i>云端显卡 :{port}</button>
<div class="group"><button id="view" title="审片双栏" aria-pressed="true">{icon('view')}</button>
<button id="grid" title="紧凑网格" aria-pressed="false">{icon('grid')}</button></div>
<button id="theme-toggle" title="切换明暗主题">{icon('theme')}</button></div></div>
<main><section class="panel live" id="cloud" hidden aria-label="云端显卡">
<div class="rail"><span class="eyebrow">COLAB / 2 TB DRIVE</span>
<output id="cloud-status" role="status">未连接</output>
<button class="push" data-cloud="export-bundle">{icon('export')}导出 2TB Drive Notebook 包</button></div>
<div class="rail"><input id="tunnel" aria-label="隧道地址" placeholder="粘贴云端隧道域名（自动补全 TLS）" spellcheck="false">
<input type="password" id="secret" aria-label="一次性令牌" placeholder="一次性 Bearer 令牌" autocomplete="off">
<button data-cloud="connect" class="primary">启动本机代理桥</button></div>
<div class="rail"><span>断开后云端仍计费</span><button data-cloud="disconnect" disabled>断开本机</button>
<button data-cloud="teardown" disabled>收工同步 Drive 并销毁实例</button></div></section>
<header class="section"><h2>分镜时间轴</h2><span class="eyebrow">SEQUENCE 01</span>
<span class="push">{len(shots):02} 镜　/　{duration:.2f} s　/　{plan['fps']} fps　/　{plan['aspect_ratio']}　/　{esc(target_res)}</span></header>
{timeline(shots)}{ledger(plan,quote)}
<header class="section"><h2>分镜审片</h2><span class="eyebrow">SHOT LIST</span>
<span class="push" id="inbox"></span></header><div id="shots">{cards}</div></main>
<aside><div id="job-bar" role="status" hidden><span></span>
<progress max="100" value="0" aria-label="任务进度"></progress><output></output></div>
<div class="dock"><span class="eyebrow">MASTER <b>/</b> 交付</span>
<div class="offline"><button data-copy="#commands">{icon('copy')}复制 CLI 流水线</button>
<button data-open>查看命令</button></div>
<div class="live"><button data-action="approve" class="primary" {'disabled' if approved else ''}>{icon('tick')}批准 Gate 0 报价</button>
<button data-action="preview">{icon('play')}2s 极速预览</button>
<button data-action="assemble">{icon('export')}{esc(res_label)} NVENC 正式合片</button>
<button data-action="making-of">{icon('view')}分屏花絮</button>
<button data-action="export-draft">{icon('save')}导出剪映草稿</button></div></div></aside>
<dialog id="modal" aria-labelledby="modal-title"><div class="modal-bar">
<strong id="modal-title"></strong><button data-close aria-label="关闭">{icon('close')}</button></div>
<img hidden alt="12 帧接触表"><video hidden controls></video>
<pre id="commands">{esc(commands)}</pre></dialog>
<div id="toast" role="status" hidden></div>
<script>{JS}</script></body></html>"""
    return re.sub(r"(https?):(?=//)", r"\1&#58;", page, flags=re.I)


CSS = """
:root {
 color-scheme:dark; --bg:#09090B; --panel:#111215; --slot:#060709; --glass:rgba(20,22,27,.86);
 --line:rgba(255,255,255,.08); --edge:inset 0 1px 0 rgba(255,255,255,.06);
 --text:#F4F4F5; --sub:#A1A1AA; --muted:#8E8E98; --amber:#F59E0B; --cyan:#38BDF8; --good:#10B981;
 --ink:#111215; --violet:#A78BFA; --red:#ff776f; --mono:Consolas,"Cascadia Mono",monospace; --ease:140ms cubic-bezier(0.22, 1, 0.36, 1);
}
:root[data-theme="light"] {
 color-scheme:light; --bg:#F5F4EF; --panel:#FFFFFF; --slot:#ECEAE3; --glass:rgba(255,255,255,.9);
 --line:#D6D3C9; --edge:inset 0 1px 0 white; --text:#141413; --sub:#44403C; --muted:#615d55;
 --amber:#B45309; --cyan:#0369A1; --good:#047857; --violet:#6D28D9; --ink:white; --red:#b42318;
}
*{box-sizing:border-box;font-variant-numeric:tabular-nums}
body{margin:0;height:100dvh;display:flex;flex-direction:column;background:var(--bg);color:var(--text);
 font:14px/1.5 "Segoe UI","Microsoft YaHei",sans-serif}
h1,h2,dl,dd,pre{margin:0}
h1,h2{font-size:17px;font-weight:650;letter-spacing:.02em}
h1{overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
code,pre,.eyebrow,.rail,.number,.identity div,.section span,.reel,.spec,.readings,#progress{font-family:var(--mono)}
button,summary,label,input{cursor:pointer;transition:color var(--ease),background-color var(--ease),border-color var(--ease),transform var(--ease)}
button,label{display:inline-flex;align-items:center;justify-content:center;gap:6px;white-space:nowrap}
button{color:var(--text);background:var(--panel);border:1px solid var(--line);box-shadow:var(--edge);border-radius:5px;
 font:inherit;font-size:13px;font-weight:600;padding:7px 11px}
button:hover:enabled,button[aria-pressed=true]{background-color:var(--slot);border-color:var(--amber);color:var(--amber)}
button:active:enabled,label:active,summary:active{transform:translateY(1px)}
button:disabled{color:var(--muted);background:var(--panel);cursor:default}
:root[data-theme="light"] button:is(:hover:enabled,[aria-pressed=true]){background-color:var(--panel)}
:focus-visible{outline:2px solid var(--cyan);outline-offset:3px}
.icon{width:17px;height:17px;fill:none;stroke:currentColor;stroke-width:1.65;stroke-linecap:round;stroke-linejoin:round;flex:none}
.primary{background:var(--amber);color:var(--ink);border-color:transparent}
[hidden],body:not(.studio) .live,.studio .offline{display:none!important}
.top{position:sticky;top:0;z-index:4;background:var(--glass);backdrop-filter:blur(16px);border-bottom:1px solid var(--line)}
.bar,.dock{width:min(94%,1480px);margin:auto}
main{flex:1;min-height:0;overflow:auto;scrollbar-color:var(--muted) var(--bg);
 padding:0 max(3%,calc((100% - 1480px)/2)) 16px}
.bar,.group,.section,article header,.rail,footer,.dock,.dock div{display:flex;align-items:center;gap:12px}
.bar{min-height:74px;padding:10px 0;flex-wrap:wrap}
#cloud-toggle{border-radius:22px}
#cloud-toggle i{margin:0;color:var(--muted)}
#cloud-toggle.connected i{color:var(--good)}
#cloud{margin-top:16px;padding:14px 18px}
#cloud .rail+.rail{margin-top:10px}
#cloud input{flex:1 1 235px;width:auto;min-width:0;padding:8px;height:auto;cursor:text;color:var(--text);font:inherit}
#cloud input::placeholder{color:var(--sub);opacity:1}
#cloud-status{overflow-wrap:anywhere}
#cloud [data-cloud=teardown]:enabled{color:var(--red);border-color:currentColor}
.spec .rig{color:var(--violet)}
.brand{padding:6px 9px 4px;border:1px solid var(--line);background:var(--slot);border-radius:6px;color:var(--amber)}
.brand svg{width:28px;height:28px}
.identity{min-width:0;flex:0 1 auto}
.identity div{color:var(--sub);font-size:12px;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
.push{margin-left:auto}
.lamp,.stamp,#progress{font-size:12px;white-space:nowrap}
.lamp{color:var(--good);font-weight:650}
.lamp:before,i{display:inline-block;content:"";height:7px;width:7px;border-radius:50%;background:currentColor;margin-right:7px}
.lamp:before{box-shadow:0 0 9px color-mix(in srgb,var(--good) 60%,transparent)}
.stamp{color:var(--amber);padding:3px 7px;border:1px solid currentColor;transform:rotate(-2deg);font-weight:650}
.ok,.is-done .number,.is-copied{color:var(--good)}
.group{gap:2px}
.group button,#theme-toggle{padding:9px}
.section{margin:24px 0 12px}
.section span,#progress,code{font-size:12px;color:var(--sub)}
.eyebrow,.section .eyebrow{font-size:11px;letter-spacing:.12em;font-weight:bold;color:var(--amber)}
.panel,.dock{background:var(--panel);border:1px solid var(--line);border-radius:9px;box-shadow:var(--edge);min-width:0}
.reel{display:grid;grid-template-columns:50px minmax(0,1fr);align-items:center;gap:5px 10px;
 color:var(--sub);font-size:11px;padding:13px 18px;margin-bottom:14px}
.ticks,.cuts,.track{display:flex;justify-content:space-between;min-width:0}
.ticks{padding-bottom:9px;background:repeating-linear-gradient(90deg,var(--muted) 0 1px,transparent 1px 1.5625%) left bottom/100% 5px no-repeat}
.flow_loop_wallpaper,.flow_macro_video{--kind:var(--cyan)}
.static_4k_brand{--kind:var(--amber)}
.code_motion_card{--kind:var(--good)}
.flow_narrative_video{--kind:var(--cyan)}
.colab_3d_v2v_shot{--kind:var(--violet)}
.cuts button{display:block;text-align:left;overflow:hidden;text-overflow:ellipsis;min-width:0;padding:7px 0;text-indent:10px;
 font:600 12px var(--mono);border:0;border-radius:3px;box-shadow:inset 0 2px var(--kind),inset -2px 0 var(--panel);
 background-color:color-mix(in srgb,var(--kind) 14%,var(--slot));color:var(--kind)}
.cuts button:hover:enabled{background:var(--kind);color:var(--ink)}
:root[data-theme="light"] .cuts button{background-color:var(--panel);color:var(--kind)}
:root[data-theme="light"] .cuts button:hover{background-color:var(--kind);color:var(--ink)}
.track span{height:7px;background:var(--kind);opacity:.5;box-shadow:inset -2px 0 var(--panel)}
.track span:not(.code_motion_card){background:repeating-linear-gradient(120deg,var(--kind) 0 3px,transparent 3px 6px)}
summary{padding:13px 18px;display:flex;align-items:center;gap:15px;font-weight:600}
summary::-webkit-details-marker{display:none}
summary:after{content:"";border:solid currentColor;border-width:0 1.5px 1.5px 0;width:6px;height:6px;transform:rotate(-45deg)}
details[open]>summary:after{transform:rotate(45deg)}
summary:hover,label:hover{color:var(--amber)}
summary strong{color:var(--amber);font-size:18px}
summary .push,.source summary{font-size:12px;color:var(--sub)}
.scroll{overflow:auto}
table{border-collapse:collapse;width:100%;text-align:right;font:13px var(--mono)}
td,th{padding:7px 18px;border-block:1px solid var(--line)}
tr>:nth-child(-n+2){text-align:left;overflow-wrap:anywhere}
thead,.source pre,dialog pre{background:var(--slot);color:var(--sub)}
thead{font-size:12px}
tbody tr:hover{background:var(--slot)}
i{color:var(--kind)}
.meter,.purity{height:4px;background:var(--line)}
.meter{display:inline-block;width:25%;margin-right:8px;vertical-align:middle}
.meter b{display:block;height:100%;background:var(--kind)}
.source summary{padding-block:7px}
.source button{margin:0 18px 8px}
pre{white-space:pre-wrap;overflow-wrap:anywhere;padding:16px}
#shots{display:grid;gap:20px}
[data-expand]{display:none}
.grid [data-expand]{display:flex;justify-content:flex-start;color:var(--cyan);background:var(--slot)}
.grid [data-expand][aria-expanded=false]+dl{display:none}
.grid [data-expand][aria-expanded=true]+dl{margin-top:6px}
article{scroll-margin:12px;overflow:hidden}
article.selected{outline:1px solid var(--amber);outline-offset:2px}
article header{padding:12px 18px;border-bottom:1px solid var(--line);overflow-wrap:anywhere}
article header i{margin:0}
.number{color:var(--kind);font-size:17px}
.split{display:grid;grid-template-columns:42% 58%}
.monitor,.inspector{min-width:0;padding:16px 19px}
.monitor{border-right:1px solid var(--line);display:flex;flex-direction:column;gap:10px}
.rail{font-size:12px;color:var(--sub);gap:9px;min-height:27px;flex-wrap:wrap}
.rail button{font-size:12px;padding:5px 7px}
.rail [data-switch],.ring-count,.coords code+button{margin-left:auto}
.legend{color:var(--amber)}
.ring-count{color:var(--cyan)}
.invalid .ring-count,.bad{color:var(--red)}
.coords code{overflow-wrap:anywhere}
.bezel{display:grid;place-items:center;flex:1;min-height:235px;background:var(--slot);
 padding:10px;border:1px solid var(--line);border-radius:6px;box-shadow:inset 0 2px 10px #0003}
.screen{position:relative;container-type:inline-size;width:min(100%,calc(400px * var(--ratio)));aspect-ratio:var(--ratio);overflow:hidden;
 background:radial-gradient(ellipse at 50% 25%,#24252a,#090a0b 80%) #090a0b;color:#fafafa}
.screen img,.overlay,.placeholder{position:absolute;inset:0;width:100%;height:100%;user-select:none}
.screen video{position:absolute;inset:0;width:100%;height:100%;background:#000}
.screen.video>:is(.placeholder,img:not(.onion-skin)){display:none}
.screen.video:not(.editing) .overlay,.monitor:not([data-mode=patch]) :is(.tools,.coords,.box,.ring,.fade),
.monitor:not([data-mode=arc]) :is(.arc,.arc-tools),[data-mode=arc] .reticle{display:none}
.onion-skin{pointer-events:none;opacity:.38}
.onion-tools input{appearance:auto;width:clamp(74px,24%,130px);accent-color:var(--cyan)}
.onion-tools output{min-width:3ch}
.monitor[data-mode=arc] .overlay{pointer-events:auto;cursor:crosshair;touch-action:none}
.arc{stroke:#38BDF8;stroke-width:3;filter:drop-shadow(0 1px 2px #000)}
.target{stroke:#F59E0B;stroke-width:5;stroke-dasharray:11 5}
.pin{fill:#38BDF8;stroke:#060709}
.anchor-readout,.cut{color:var(--cyan)}
.ready,.relay{color:var(--good);border:1px solid var(--line);padding:2px 6px;border-radius:12px}
.palette i{height:11px;width:11px;margin:0 0 0 4px;border:1px solid var(--muted);vertical-align:middle}
.spec span,.anchor-readout{overflow-wrap:anywhere}
.subtitle{background:var(--slot);border-left:2px solid var(--violet);padding:8px 12px;margin-bottom:10px;font-size:12px;color:var(--sub)}
.subtitle b{color:var(--violet);margin-right:6px}
.subtitle p{color:var(--text);font-size:14px;overflow-wrap:anywhere;margin:4px 0 0;white-space:pre-wrap}
.post{border-top:1px solid var(--line);margin-top:12px;padding-top:12px}
#job-bar{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin:0 auto 7px;width:min(94%,850px);font:12px var(--mono)}
#job-bar progress{flex:1;min-width:50px;accent-color:var(--good);height:8px}
.dock div{flex-wrap:wrap;justify-content:center}
.dock .eyebrow{white-space:nowrap}
:root[data-theme="light"] :is(.top,.dock){background:var(--panel)}
button,input,output,.rail,body,code,table{font-variant-numeric:tabular-nums}
.placeholder{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:12px;text-align:center;
 overflow-wrap:anywhere;padding:10%;background:linear-gradient(115deg,transparent 20%,#ffffff08 49%,transparent 50%)}
.placeholder small,.placeholder span{font-size:11px;color:#c7c7cb}
.placeholder small{border-bottom:2px solid var(--ink);padding-bottom:7px;letter-spacing:.16em}
.placeholder strong{font-size:clamp(12px,8cqw,24px);letter-spacing:.04em;text-wrap:balance}
.slate strong{font:600 clamp(11px,6.8cqw,22px) var(--mono);letter-spacing:0;max-width:100%;
 white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.overlay:not([data-box]){pointer-events:none}
.overlay[data-box]{touch-action:none;cursor:crosshair}
.overlay{stroke:#ffffff88;stroke-width:2;fill:none}
.ring{fill:#38BDF85C;stroke:none}
.box{stroke:#F59E0B;stroke-width:4;fill:#F59E0B22}
.fade{stroke:#fff;stroke-dasharray:9 6}
.invalid .box{stroke:#ff5544;fill:#ff554433}
.inspector{display:flex;flex-direction:column}
.spec{display:flex;flex-wrap:wrap;gap:6px 0;margin:0 -10px 12px;font-size:12px;color:var(--sub)}
.spec span{padding:0 10px;border-left:1px solid var(--line)}
.spec span:first-child{color:var(--kind);border:0}
dl{background:var(--slot);padding:0 13px;border-radius:5px;flex:1}
dl div{padding:10px 0}
dl div+div{border-top:1px solid var(--line)}
dt{color:var(--cyan);font:600 11px var(--mono);text-transform:uppercase;letter-spacing:.08em;margin-bottom:4px}
dd{overflow-wrap:anywhere;white-space:pre-wrap}
footer{margin-top:14px;flex-wrap:wrap;gap:9px}
label{position:relative;font-size:13px;color:var(--sub)}
input{appearance:none;margin:0;width:18px;height:18px;background:var(--slot);border:1px solid var(--muted);border-radius:4px}
label .icon{position:absolute;left:0;pointer-events:none;visibility:hidden}
input:checked{background:var(--good);border-color:var(--good)}
input:checked+.icon{visibility:visible;color:var(--ink)}
.qa{margin-top:10px;font-size:12px;color:var(--sub)}
.qa svg{width:100%;height:52px;display:block;background:var(--slot)}
.qa rect{fill:var(--good);opacity:.14}
.qa polyline{fill:none;stroke:var(--cyan);stroke-width:1.6}
.readings{margin:6px 0;overflow-wrap:anywhere}
.purity{background:linear-gradient(90deg,var(--good) var(--score),var(--line) var(--score))}
aside{position:relative;z-index:4;padding:8px 0 14px;flex:none}
.dock{width:fit-content;max-width:98%;padding:10px 14px;background:var(--glass);backdrop-filter:blur(16px);
 box-shadow:var(--edge),0 10px 24px #0003;pointer-events:auto}
.dock b{color:var(--muted)}
#toast{position:fixed;bottom:92px;left:50%;transform:translateX(-50%);max-width:90%;overflow-wrap:anywhere;z-index:6;
 border:1px solid var(--amber);background:var(--panel);padding:10px 16px;border-radius:6px;white-space:pre-wrap}
dialog{width:min(95vw,1800px);max-height:95vh;border:1px solid var(--line);padding:12px;background:var(--panel);border-radius:8px}
dialog::backdrop{background:#000c}
dialog img,dialog video{width:100%;display:block;margin-top:10px}
dialog video{max-height:80vh}
.modal-bar{display:flex;align-items:center;justify-content:space-between;gap:12px;color:var(--text)}
#modal-title{overflow-wrap:anywhere}
@media(min-width:761px){
 .grid #shots{grid-template-columns:repeat(2,minmax(0,1fr))}
 .grid .split{display:block}
 .grid .screen{width:min(100%,calc(245px * var(--ratio)))}
 .grid .monitor{padding-bottom:0;border:0}
 .grid article header{flex-wrap:wrap;gap:6px}
 .grid .bezel{min-height:0}
}
@media(max-width:990px){
 .bar{width:96%}
 main{padding-inline:2%}
 .cuts button{font-size:11px;text-indent:6px}
 .bar,.dock,.dock div{gap:7px}
 .bar{flex-wrap:wrap}
 .identity{max-width:calc(100% - 70px);flex:1 1 60%}
 .lamp{margin-left:0}
 .group{margin-left:auto}
 .monitor,.inspector{padding:12px}
 td,th{padding:6px 10px}
 .grid .split{display:block}
 .grid .monitor{border:0}
 .grid .screen{width:min(100%,calc(220px * var(--ratio)))}
 .dock .eyebrow{display:none}
 .dock button{font-size:12px;padding:8px}
}
@media(max-width:760px){
 .split{display:block}
 .rail,summary,.section,.dock div,article header{flex-wrap:wrap}
 .monitor{border:0}
 .section,summary{gap:7px}
 .dock div{justify-content:center}
 .ticks span:nth-child(even){display:none}
 .bar{min-height:0}
 .brand,.lamp,.identity div{display:none}
 .identity{flex-basis:100%;max-width:100%}
 .stamp{font-size:10px}
 .bar button{padding:4px}
 .dock button{font-size:11px}
 #toast{bottom:128px}
}
"""

JS = r"""
(() => {
"use strict";
const $ = (selector, el=document) => el.querySelector(selector);
const all = (selector, el=document) => [...el.querySelectorAll(selector)];
const body = document.body, root = document.documentElement;
const online = window.location.protocol.indexOf("http") === 0;
const token = $('meta[name="flow-token"]').content;
const cards = all('[data-shot-card]'), modal = $('#modal');
const key = 'flow-director:' + body.dataset.project + ':';
function store(k,v) {
  try { localStorage.setItem(key+k, JSON.stringify(v)); } catch { /* file storage may be disabled */ }
}
function read(k, fallback) {
  try { return JSON.parse(localStorage.getItem(key+k)) ?? fallback; } catch { return fallback; }
}
window.__setTheme = t => {
  root.dataset.theme = t === 'light' ? 'light' : 'dark';
  store('theme', root.dataset.theme);
};
window.__setTheme(new URLSearchParams(location.search).get('theme') || read('theme','dark'));
$('#theme-toggle').onclick = () => window.__setTheme(root.dataset.theme === 'light' ? 'dark':'light');
function layout(grid) {
  body.classList.toggle('grid',grid);
  $('#grid').setAttribute('aria-pressed',grid);
  $('#view').setAttribute('aria-pressed',!grid);
  store('grid',grid);
}
layout(read('grid',false));
$('#grid').onclick = () => layout(true);
$('#view').onclick = () => layout(false);
all('[data-jump]').forEach(b => b.onclick = () => {
  const chosen = $('#shot-'+b.dataset.jump);
  cards.forEach(c=>c.classList.toggle('selected', c===chosen));
  chosen.scrollIntoView({behavior:'smooth',block:'start'});
});
let timer;
function flash(text, delay=4500) {
  clearTimeout(timer);
  const toast = $('#toast');
  toast.textContent = text;
  toast.hidden = false;
  if (delay) timer = setTimeout(()=>toast.hidden=true, delay);
}
let inboxCount=0;
function progress() {
  $('#progress').textContent = '已复制 '+all('.is-copied').length+'/'+cards.length+
    (online && token?'　入箱 '+inboxCount:'　归档 '+all('[data-done-check]:checked').length)+'/'+cards.length;
  if(online && token) $('#inbox').textContent='已下载归档 '+all('[data-done-check]:checked').length+' / '+cards.length;
}
async function copy(source) {
  let ok = false;
  try { await navigator.clipboard.writeText(source.textContent); ok=true; }
  catch {
    const box = document.createElement('textarea');
    box.value=source.textContent;
    box.style.cssText='position:fixed;inset:auto 5% 100px;width:90%;height:100px;z-index:10;background:var(--slot);color:var(--text);border:1px solid var(--amber)';
    body.append(box);
    box.select();
    box.onblur = () => box.remove();
    try { ok = document.execCommand('copy'); } catch { ok=false; }
    if (ok) box.remove();
  }
  flash(ok?'已复制到剪贴板':'已选中，请按 Ctrl+C');
  return ok;
}
all('[data-copy]').forEach(b => b.onclick = ()=>copy($(b.dataset.copy, b.closest('article') || document)));
function show(target,title) {
  $('#modal-title').textContent=title;
  for (const el of all('img,video,pre',modal)) el.hidden = !el.matches(target);
  modal.showModal();
}
$('[data-close]').onclick=()=>modal.close();
$('[data-open]').onclick=()=>show('pre','PowerShell 离线制片流水线');
modal.onclose=()=>$('video',modal).pause();

function patchEditor(card,sid) {
  const svg=$('.overlay[data-box]',card);
  if (!svg) return;
  const {width:w,height:h}=svg.viewBox.baseVal;
  const initial=JSON.parse(svg.dataset.box);
  const k='box:'+sid;
  const rect=(sel,r)=>{
    const el=$(sel,svg);
    [r[0],r[1],r[2]-r[0],r[3]-r[1]].forEach((v,i)=>el.setAttribute(['x','y','width','height'][i],v));
  };
  const path=r=>'M'+r[0]+' '+r[1]+' H'+r[2]+' V'+r[3]+' H'+r[0]+' Z';
  const area=r=>(r[2]-r[0])*(r[3]-r[1]);
  function draw(box) {
    const [l,t,r,b]=box;
    const expand=d=>[Math.max(0,Math.floor(l*w)-d),Math.max(0,Math.floor(t*h)-d),
      Math.min(w,Math.ceil(r*w)+d),Math.min(h,Math.ceil(b*h)+d)];
    const core=expand(0), fade=expand(12), ring=expand(22);
    rect('.box',core);
    rect('.fade',fade);
    $('.ring',svg).setAttribute('d',path(ring)+path(fade));
    const pixels=area(ring)-area(fade);
    $('.ring-count',card).textContent=pixels?'环带 10 px · '+pixels+' px²':'无干净环带 · 0 px²';
    card.classList.toggle('invalid',!pixels);
    $('[data-save]',card).disabled=busy || !pixels;
    $('.coordinates',card).textContent=JSON.stringify(box);
  }
  let committed=read(k,initial), start=null, draft=null;
  draw(committed);
  function point(e) {
    const bounds=svg.getBoundingClientRect();
    return [(e.clientX-bounds.left)/bounds.width,(e.clientY-bounds.top)/bounds.height]
      .map(n=>+Math.min(1,Math.max(0,n)).toFixed(6));
  }
  svg.onpointerdown=e=>{
    if(!e.isPrimary || e.button!==0 || $('.monitor',card).dataset.mode!=='patch') return;
    svg.setPointerCapture(e.pointerId);
    start=point(e);
  };
  svg.onpointermove=e=>{
    if(!start || !e.isPrimary) return;
    const [x,y]=point(e), [a,b]=start;
    if(x===a || y===b) return;
    draft=[Math.min(x,a),Math.min(y,b),Math.max(x,a),Math.max(y,b)];
    draw(draft);
  };
  svg.onpointerup=e=>{
    if(!start || !e.isPrimary) return;
    svg.onpointermove(e);
    if(draft) { committed=draft; store(k,committed); }
    start=draft=null;
  };
  svg.onpointercancel=()=>{ if(start) { start=draft=null; draw(committed); } };
  $('[data-reset]',card).onclick=()=>{committed=initial; draw(initial); store(k,initial);};
  $('[data-save]',card).onclick=()=>run('watermark',{shot_id:sid,watermark_box_norm:committed},()=>{
    flash(sid+' 水印框已保存');
  });
}

function arcEditor(card,index) {
  const svg=$('.overlay[data-anchor]',card);
  if(!svg) return;
  const {width:w,height:h}=svg.viewBox.baseVal;
  const target=JSON.parse(svg.dataset.target), anchor=JSON.parse(svg.dataset.anchor);
  const monitor=$('.monitor',card), video=$('video',card), screen=$('.screen',card);
  const modes=all('[data-hud]',card);
  function select(mode) {
    monitor.dataset.mode=mode;
    modes.forEach(b=>b.setAttribute('aria-pressed',b.dataset.hud===mode));
    if(mode!=='play') video.pause();
    video.controls=mode==='play';
    screen.classList.toggle('editing',mode!=='play');
    svg.setAttribute('aria-label',mode==='arc'?'拖拽定位主体弧顶':'拖拽框选水印区域');
  }
  modes.forEach(b=>b.onclick=()=>select(b.dataset.hud));
  select('arc');
  $('.target',svg).setAttribute('transform','translate('+target[0]*w+' '+target[1]*h+')');
  // Mirror compute_arc_lock_transform, including round-to-even pixel boundaries.
  const round=n=>n%1===.5 ? 2*Math.round((n-1)/2) : Math.round(n);
  function draw() {
    const zoom=Math.min(+svg.dataset.maxZoom,Math.max(1,...target.map((t,i)=>{
      const s=anchor[i];
      return s===t ? 1 : s<t ? t/s : (1-t)/(1-s);
    })));
    const crop=$('.crop',svg), pin=$('.pin',svg);
    let limited=false;
    [w,h].forEach((size,i)=>{
      const full=round(size*zoom), delta=round(anchor[i]*full)-round(target[i]*size);
      const origin=Math.max(0,Math.min(full-size,delta));
      limited ||= origin!==delta;
      crop.setAttribute(i?'y':'x',origin*size/full);
      crop.setAttribute(i?'height':'width',size*size/full);
      pin.setAttribute(i?'cy':'cx',anchor[i]*size);
    });
    const pair=p=>p.slice(0,2).map(n=>n.toFixed(3)).join(', ');
    $('.anchor-readout',card).textContent='源 '+pair(anchor)+' · 目标 '+pair(target)+
      ' · zoom '+zoom.toFixed(3)+'×'+(limited?' · 已达过扫上限':'');
  }
  draw();
  function move(e) {
    if(!e.isPrimary || monitor.dataset.mode!=='arc' || !svg.hasPointerCapture(e.pointerId)) return;
    const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(svg.getScreenCTM().inverse());
    const norm=n=>+Math.min(1,Math.max(0,n)).toFixed(6);
    anchor[0]=norm(p.x/w);
    anchor[1]=norm(p.y/h);
    draw();
  }
  svg.addEventListener('pointerdown',e=>{
    if(!e.isPrimary || e.button!==0 || monitor.dataset.mode!=='arc') return;
    svg.setPointerCapture(e.pointerId);
    move(e);
  });
  svg.addEventListener('pointermove',move);
  svg.addEventListener('pointerup',move);
  $('[data-arc-save]',card).onclick=()=>run('arc-lock',{
    shot_id:card.dataset.shotCard,arc_anchor_norm:anchor.slice()
  },()=>flash(card.dataset.shotCard+' 弧顶已保存'));

  const image=$('.onion-skin',card);
  if(!image) return;
  const previous=cards[index-1], toggle=$('[data-onion]',card), slider=$('[data-opacity]',card);
  const source=$('.onion-source',card);
  slider.oninput=()=>{
    image.style.opacity=slider.value/100;
    $('.onion-tools output',card).textContent=slider.value+'%';
  };
  slider.oninput();
  toggle.onclick=async()=>{
    if(!image.hidden) {
      image.hidden=true;
      toggle.setAttribute('aria-pressed','false');
      source.textContent='';
      return;
    }
    toggle.disabled=true;
    try {
      if(online && token && previous.dataset.relay==='true') {
        await loadMedia(image,'relay',previous.dataset.shotCard);
        await image.decode();
        source.textContent='前镜净尾帧';
      } else {
        throw new Error('暂无前镜尾帧');
      }
    } catch(e) {
      const ref=$('.screen img:not(.onion-skin)',previous);
      if(!ref) return flash(e.message+' · 无可用参考原画');
      if(image.src.startsWith('blob:')) URL.revokeObjectURL(image.src);
      image.src=ref.src;
      source.textContent='前镜参考原画';
    } finally {
      toggle.disabled=false;
    }
    image.hidden=false;
    toggle.setAttribute('aria-pressed','true');
  };
}

async function api(route,data,media=false) {
  const options={headers:{'X-Flow-Token':token}};
  if(data) {
    options.method='POST';
    options.headers['Content-Type']='application/json';
    options.body=JSON.stringify(data);
  }
  const res=await fetch('/api/'+route,options);
  if(!res.ok) throw new Error((await res.json()).error || '请求失败');
  return media ? res.blob() : res.json();
}
let busy=false;
const jobBar=$('#job-bar');
const approved=$('[data-action="approve"]').disabled;
function lockWrites(locked) {
  busy=locked;
  for(const b of all('[data-job],[data-action],[data-audit],[data-save],[data-arc-save]')) {
    const card=b.closest('article');
    const needsMedia=b.hasAttribute('data-audit') || (b.dataset.job && !['render-pack','rig-preview'].includes(b.dataset.job));
    b.disabled=locked || (b.dataset.action==='approve' && approved) || (needsMedia && !card.dataset.mediaKey) ||
      (b.hasAttribute('data-save') && card.classList.contains('invalid'));
  }
}
async function track(job) {
  const start=performance.now();
  jobBar.hidden=false;
  do {
    const pct=job.progress_pct ?? 0;
    $('span',jobBar).textContent=job.action+' · '+(job.stage || 'queued');
    $('progress',jobBar).value=pct;
    $('output',jobBar).textContent=pct+'% · '+((performance.now()-start)/1000).toFixed(1)+' s';
    jobBar.classList.toggle('bad',job.status==='failed');
    if(job.status==='failed') throw new Error(job.error);
    if(job.status==='succeeded') return job.result;
    await new Promise(resolve=>setTimeout(resolve,180));
    job=await api('job?job_id='+encodeURIComponent(job.job_id));
  } while(true);
}
async function run(action,data,onSuccess,resume=null) {
  if(busy) return flash('当前任务仍在运行');
  lockWrites(true);
  try {
    if(action==='approve' || action==='watermark') await onSuccess(await api(action,data));
    else {
      const receipt=resume || await api('job',{action,...data});
      await onSuccess(await track(receipt));
    }
  }
  catch(e){flash(e.message,8500);}
  finally {
    lockWrites(false);
    await refresh();
  }
}
async function loadMedia(target,kind,sid,variant) {
  let route=kind+(sid?'?shot_id='+encodeURIComponent(sid):'');
  if(variant) route+='&variant='+variant;
  const blob=await api(route,null,true);
  if(target.src.startsWith('blob:')) URL.revokeObjectURL(target.src);
  target.src=URL.createObjectURL(blob);
}
function readings(card,report) {
  const panel=$('.qa',card), f=report.frames, a=report.audio, d=f.frame_displacements || [];
  const jitter=f.jitter_frame_indices?.length || 0, collapse=f.collapse_frame_indices?.length || 0;
  const seam=Number.isFinite(f.seam_mse) ? f.seam_mse.toFixed(2)+' · '+(f.loop_seamless?'可循环':'接缝超限') : '未测';
  const count=d.length+1, max=d.reduce((m,n)=>Math.max(m,n),0);
  $('polyline',panel).setAttribute('points','0,50 '+d.map((v,i)=>
    (500*(i+1)/Math.max(1,d.length))+','+(50-48*v/Math.max(1,max))).join(' '));
  $('rect',panel).setAttribute('x',500*f.best_start_frame/count);
  $('rect',panel).setAttribute('width',500*(f.best_end_frame+1-f.best_start_frame)/count);
  const score=Number.isFinite(a.tonal_contamination_score)?Math.round(100*(1-a.tonal_contamination_score)):null;
  $('.readings',panel).textContent='位移峰值 '+max.toFixed(2)+' · 跳帧 '+jitter+
    ' · 崩坏 '+collapse+' · 截尾窗 '+f.trim_start_sec.toFixed(2)+'–'+f.trim_end_sec.toFixed(2)+
    ' s · seam_mse '+seam+' · ASMR 纯净度 '+(a.has_audio===false?'无音轨':
      (score===null?'未测 ':score+'% ')+(a.mute_original?'静音':'保留'));
  $('.readings',panel).classList.toggle('bad',a.mute_original || !!collapse);
  $('.purity',panel).style.setProperty('--score',(score??0)+'%');
  panel.hidden=false;
  $('[data-sheet]',card).hidden=false;
}

function displayVideo(card,visible) {
  const video=$('video',card);
  if(!visible) video.pause();
  video.hidden=!visible;
  $('.screen',card).classList.toggle('video',visible);
  $('[data-switch]',card).textContent=visible?'参考原画':'查看视频';
  $('.variants',card).hidden=!visible || $('.ready',card).hidden;
  const play=$('[data-hud=play]',card);
  if(play) {
    play.hidden=!visible;
    if(visible) play.click();
    else if($('.monitor',card).dataset.mode==='play') $('[data-hud=arc]',card).click();
  }
}
cards.forEach((card,index)=>{
  const sid=card.dataset.shotCard, check=$('[data-done-check]',card), btn=$('[data-copy-btn]',card);
  const expand=$('[data-expand]',card);
  expand.onclick=()=>{
    const open=expand.getAttribute('aria-expanded')!=='true';
    expand.setAttribute('aria-expanded',open);
    expand.textContent=open?'收起指令':'展开 5 段指令';
  };
  check.checked=read('done:'+sid,false);
  card.classList.toggle('is-done',check.checked);
  check.onchange=()=>{
    card.classList.toggle('is-done',check.checked);
    store('done:'+sid,check.checked); progress();
  };
  function copied(){
    btn.classList.add('is-copied');
    btn.classList.remove('primary');
    btn.textContent='已复制 Prompt';
    progress();
  }
  if(read('copied:'+sid,false)) copied();
  btn.onclick=async()=>{
    const ok=await copy($('.prompt-code',card));
    if (ok) { copied(); store('copied:'+sid,true); }
  };
  patchEditor(card,sid);
  arcEditor(card,index);
  all('[data-job]',card).forEach(b=>b.onclick=()=>{
    const data={shot_id:sid};
    if(b.dataset.job==='extract-tail' && cards[index+1]) data.bind_next_shot=true;
    run(b.dataset.job,data,()=>flash(sid+' · '+b.textContent+'完成'));
  });
  const wire=$('[data-wireframe]',card);
  if(wire) wire.onclick=async()=>{
    try {
      await loadMedia($('video',modal),'media',sid,'wireframe');
      show('video',sid+' · 线框预演');
    } catch(e) { flash(e.message); }
  };
  const video=$('video',card), toggle=$('[data-switch]',card);
  const variants=all('[data-variant]',card);
  async function view(variant) {
    const key=card.dataset.mediaKey;
    const position=video.currentTime;
    for(const button of [toggle,...variants]) button.disabled=true;
    try {
      await loadMedia(video,'media',sid,variant);
      if(card.dataset.mediaKey!==key) {
        URL.revokeObjectURL(video.src);
        video.removeAttribute('src');
        return;
      }
      video.currentTime=position;
      variants.forEach(b=>b.setAttribute('aria-pressed',b.dataset.variant===variant));
      if(video.hidden) displayVideo(card,true);
    } catch(e){ flash(e.message); refresh(); }
    finally {for(const button of [toggle,...variants]) button.disabled=false;}
  }
  variants.forEach(b=>b.onclick=()=>view(b.dataset.variant));
  toggle.onclick=()=>video.hidden && !video.src ? view($('.ready',card).hidden?'raw':'processed')
                                             : displayVideo(card,video.hidden);
  $('[data-sheet]',card).onclick=async()=>{
    try { await loadMedia($('img',modal),'sheet',sid); show('img',sid+' · 12 帧质检接触表'); }
    catch(e) { flash(e.message); }
  };
  $('[data-audit]',card).onclick=()=>run('qa',{shot_id:sid},result=>{
    readings(card,result); flash(sid+' 质检完成');
  });
});
progress();
if(!online || !token) return;
body.classList.add('studio');
const toggleCloud=$('#cloud-toggle'), cloud=$('#cloud'), secret=$('#secret');
let cloudBusy=false;
function cloudState(state) {
  toggleCloud.classList.toggle('connected',state.connected);
  $('#cloud-status').textContent=state.connected
    ? state.gpu_tier+' · '+state.remote_host+' → '+state.listen_url+(state.drive_synced?' · Drive 已连接':'')
    : (state.drive_synced?'Drive 已同步 · 已请求释放实例':'本机未连接');
  $('[data-cloud=connect]').disabled=state.connected;
  for(const b of all('[data-cloud=disconnect],[data-cloud=teardown]')) b.disabled=!state.connected;
}
async function manageCloud(action) {
  if(cloudBusy) return;
  if(action==='teardown' && !confirm('确认停止 ComfyUI、同步 Drive 并销毁 GPU 实例？')) return;
  cloudBusy=true;
  try {
    const data=action ? {action} : null;
    if(action==='connect') {
      data.remote_url=$('#tunnel').value.trim();
      data.token=secret.value.trim();
      secret.value='';
    }
    const result=await api('colab',data);
    if(action==='export-bundle') flash('已导出 · '+result.notebook,9500);
    else cloudState(result);
  } catch(e) {
    flash(e.message,8000);
    if(action==='teardown') cloudState({connected:false});
  } finally {cloudBusy=false;}
}
toggleCloud.onclick=()=>{
  cloud.hidden=!cloud.hidden;
  toggleCloud.setAttribute('aria-expanded',!cloud.hidden);
  if(cloud.hidden) secret.value='';
  else { $('main').scrollTop=0; manageCloud(); }
};
all('[data-cloud]').forEach(b=>b.onclick=()=>manageCloud(b.dataset.cloud));
manageCloud();
let refreshId=0;
async function refresh(){
  const id=++refreshId;
  try {
    const state=await api('state');
    if(id!==refreshId) return;
    let count=0;
    for(const card of cards) {
      const status=state.shots.find(s=>s.shot_id===card.dataset.shotCard);
      if(!status) continue;
      if(status.inbox) count++;
      const wire=$('[data-wireframe]',card);
      if(wire) wire.disabled=!status.wireframe;
      card.dataset.relay=String(status.relay_tail);
      $('.ready',card).hidden=!status.processed;
      const patch=$('[data-job="clean-patch"]',card);
      if(patch) patch.hidden=!status.can_patch;
      const palette=$('.palette',card);
      if(palette) palette.replaceChildren(...Object.entries(status.palette_hex).map(([key,hex])=>{
        const dot=document.createElement('i');
        dot.style.backgroundColor=hex;
        dot.title=key+' '+hex;
        return dot;
      }));
      const mediaKey=status.media_key || '';
      if(card.dataset.mediaKey!==mediaKey) {
        const video=$('video',card);
        if(video.src) {
          video.pause();
          URL.revokeObjectURL(video.src);
          video.removeAttribute('src');
          video.load();
        }
        displayVideo(card,false);
        card.dataset.mediaKey=mediaKey;
      }
      $('[data-switch]',card).hidden=!status.inbox;
      if(status.qa) readings(card,status.qa);
      else {
        $('.qa',card).hidden=true;
        $('[data-sheet]',card).hidden=true;
      }
    }
    inboxCount=count;
    progress();
    lockWrites(busy);
    if(!busy && state.active_job.status==='running') {
      const job=state.active_job;
      run(job.action,{},result=>delivered(job.action,result),job);
    }
  } catch(e){flash(e.message);}
}
refresh();
window.addEventListener('focus',refresh);
async function delivered(action,result) {
  if(action==='approve') return location.reload();
  if(action==='preview' || action==='making-of') {
    const video=$('video',modal);
    await loadMedia(video,action);
    show('video',action==='preview'?'2s 极速预览成片':'一鱼两吃 · 分屏幕后花絮');
    if(action==='making-of') {
      try { await video.play(); }
      catch(e) { if(e.name!=='NotAllowedError') throw e; }
    }
  } else flash(result.path?'已交付 · '+result.path:action+' 已完成',8500);
}
all('[data-action]').forEach(b=>b.onclick=()=>{
  const action=b.dataset.action, data={};
  if(action==='approve'){
    if(!confirm('确认批准本页 Gate 0 报价并回写工程单？')) return;
    if(body.dataset.high==='1'){
      if(!confirm('本次超过单次积分阈值。请再次确认高额报价。')) return;
      data.double_confirmed=true;
    }
  }
  if(action==='making-of') {
    const ref=$('article.selected[data-media-key]:not([data-media-key=""])') || cards.find(c=>c.dataset.mediaKey);
    if(ref) data.reference_shot_id=ref.dataset.shotCard;
  }
  run(action,data,result=>delivered(action,result));
});
})();
"""
