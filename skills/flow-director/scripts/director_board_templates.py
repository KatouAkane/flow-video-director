"""Compact server-rendered compatibility markup for the director board."""
import base64
import html
import io
import json

from PIL import Image

if __package__:
    from . import quote_gate as gate
    from .pack_renderer import PACK_IDS
    from .director_board_state import shot_data
else:
    import quote_gate as gate
    from pack_renderer import PACK_IDS
    from director_board_state import shot_data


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


_UNSET_PREVIEW = object()


def preview_jpeg(shot, base, studio):
    artwork = shot.get("clean_base_image") or shot.get("start_ref_image")
    path = base / artwork if artwork else None
    if not path or (studio and not path.resolve().is_relative_to(base)) or not path.is_file():
        return None
    with Image.open(path) as image:
        image.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        image.convert("RGB").save(buf, format="JPEG", quality=92)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def monitor(plan, shot, base, studio, index=None, *, preview_src=_UNSET_PREVIEW):
    w, h = gate.NATIVE_720P_SIZES[plan["aspect_ratio"]]
    ref = shot.get("clean_base_image")
    src = preview_jpeg(shot, base, studio) if preview_src is _UNSET_PREVIEW else preview_src
    if src is not None:
        preview = f'<img alt="首尾参考原画" draggable="false" src="data:image/jpeg;base64,{esc(src)}">'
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


def card(plan, shot, i, base, studio, *, preview_src=_UNSET_PREVIEW, view=None):
    sid, kind = esc(shot["shot_id"]), shot["kind"]
    pack = shot.get("motion_pack") or plan.get("motion_pack", "fast_ffmpeg")
    subtitle = shot.get("subtitle_line")
    track = (f'<div class="subtitle"><b>SRT</b> 外挂字幕轨 · 不进视频模型'
             f'<p>{esc(subtitle)}</p></div>' if subtitle else "")
    data = shot_data(plan, shot, i - 1) if view is None else view
    blocks = [(item["label"], item["value"]) for item in data["promptBlocks"]]
    prompt = data["prompt"]
    panels = "".join(f'<div><dt>{n:02}　{esc(k)}</dt><dd>{esc(v)}</dd></div>'
                     for n, (k, v) in enumerate(blocks, 1))
    return f"""<article id="shot-{i}" class="panel {kind}" data-shot-card="{sid}">
      <header><i></i><span class="number">{i:02}</span><h2>{sid}</h2>
      <code class="push">inbox/{sid}.mp4</code></header>
      <div class="split">{monitor(plan, shot, base, studio, i - 1, preview_src=preview_src)}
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
