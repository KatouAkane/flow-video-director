"""Offline production-plan validation, quotation and director cards."""
import base64
import html
import io
import json
import math
import os
import re
from decimal import Decimal
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[3]
SCHEMA = json.loads((ROOT / "schemas/project_plan.schema.json").read_text(encoding="utf-8"))
SCHEMA["properties"]["quote_budget"]["properties"]["double_confirmed"] = {"type": "boolean"}
SHOT = SCHEMA["properties"]["shots"]["items"]
SHOT["properties"]["image_model"] = {"type": "string", "enum": ["local", "nano_banana_2"]}
BLOCKS = tuple(SHOT["properties"]["prompt_5block"]["properties"])
LOCK = "Strictly locked-off static camera, zero camera movement, zero pan, zero zoom"
FOLEY = "Pure close-up dry ASMR foley ONLY, strictly NO background music, NO piano, NO voices"
RED = "[REDLINE_VIOLATION]"


def output_path(path):
    dest = Path(os.path.expandvars(str(path)).replace("\\", "/")).expanduser().resolve()
    if dest.is_relative_to(ROOT) or "/.gemini/config/plugins/" in (dest.as_posix().lower() + "/"):
        raise ValueError(f"{RED} forbidden output: {dest}")
    return dest


def _check(value, spec, loc, errors):
    types = {"object": dict, "array": list, "string": str, "boolean": bool,
             "integer": int, "number": (int, float)}
    typ = spec["type"]
    if not isinstance(value, types[typ]) or (typ in ("number", "integer") and isinstance(value, bool)):
        errors.append(f"{loc}: expected {typ}")
        return
    if "enum" in spec and value not in spec["enum"]:
        errors.append(f"{loc}: expected one of {spec['enum']}")
    if typ == "object":
        props = spec["properties"]
        for key in spec.get("required", []):
            if key not in value:
                errors.append(f"{loc}.{key}: required")
        for key, item in value.items():
            if key in props:
                _check(item, props[key], f"{loc}.{key}", errors)
            else:
                errors.append(f"{loc}.{key}: unknown field")
    elif typ == "array":
        if not spec.get("minItems", 0) <= len(value) <= spec.get("maxItems", math.inf):
            errors.append(f"{loc}: invalid length")
        for i, item in enumerate(value):
            _check(item, spec["items"], f"{loc}[{i}]", errors)
    elif typ in ("integer", "number"):
        if not spec.get("minimum", -math.inf) <= value <= spec.get("maximum", math.inf) or not math.isfinite(value):
            errors.append(f"{loc}: outside numeric range")
    elif "pattern" in spec and not re.fullmatch(spec["pattern"], value):
        errors.append(f"{loc}: invalid format")


def _scan(value, loc, errors):
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "native_download_res" and item != "720p":
                errors.append(f"{RED} {loc}.{key}: 720p required")
            if key in ("out", "output_dir", "output_path", "out_dir") and isinstance(item, str):
                try:
                    output_path(item)
                except ValueError as exc:
                    errors.append(str(exc))
            _scan(item, f"{loc}.{key}", errors)
    elif isinstance(value, list):
        for i, item in enumerate(value):
            _scan(item, f"{loc}[{i}]", errors)
    elif isinstance(value, str) and re.search(
            r"gflow-cli|ffroliva|/applications/editroom\.app|recaptcha|(?:steal|extract|grab)[ -]+(?:browser[ -]+)?cookies?",
            value.replace("\\", "/"), re.I):
        errors.append(f"{RED} {loc}: prohibited tool or reverse-signing marker")


def validate_project_plan(plan, output_dir=None):
    errors = []
    _scan(plan, "plan", errors)
    _check(plan, SCHEMA, "plan", errors)
    if output_dir is not None:
        try:
            output_path(output_dir)
        except ValueError as exc:
            errors.append(str(exc))
    if errors:
        return errors
    ids = set()
    for shot in plan["shots"]:
        sid = shot["shot_id"]
        if not sid or re.search(r'[\\/:*?"<>|\x00-\x1f]', sid) or sid.casefold() in ids:
            errors.append(f"invalid or duplicate shot_id: {sid}")
        ids.add(sid.casefold())
        positive = " ".join(shot.get("prompt_5block", {}).get(k, "") for k in BLOCKS[:3])
        if (plan["mode"] == "tvc_trailer" and shot.get("texture_class") == "solid_cream"
                and re.search(r"\b(bubbles?|splash\w*|water waves?)\b", positive, re.I)):
            errors.append(f"{sid}: solid_cream conflicts with liquid motion in prompt")
    return errors


def estimate_quote(plan):
    errors = validate_project_plan(plan)
    credits = 0
    cny = usd = Decimal(0)
    rows = ["|Shot|Model|Candidates|Flow|CNY|USD|", "|---|---|---:|---:|---:|---:|"]
    budget = {}
    if not errors:
        budget = plan.get("quote_budget", {})
        for shot in plan["shots"]:
            n = shot.get("candidates_multiplier", 1)
            seconds = Decimal(str(shot["duration_sec"]))
            model = plan["provider"]
            flow = yuan = dollars = 0
            if not shot["kind"].startswith("flow_"):
                model = shot.get("image_model", "local")
                flow = 2 * n if model == "nano_banana_2" else 0
            elif model == "volcengine_seedance":
                yuan = max(4, seconds) * Decimal("0.50") * n
            elif model == "gemini_veo_api":
                dollars = seconds * Decimal("0.35") * n
            else:
                flow = 10 * n
            credits += flow
            cny += yuan
            usd += dollars
            rows.append(f"|{shot['shot_id']}|{model}|{n}|{flow}|{yuan}|{dollars}|")
    pool = budget.get("monthly_pool_credits", 1000)
    double = credits > budget.get("single_run_confirm_threshold", 200)
    proceed = not errors and budget.get("approved_by_user") is True and (not double or budget.get("double_confirmed") is True)
    ratio = round(100 * credits / pool, 3) if pool else None
    rows.append(f"\nTotal: {credits} Flow · CNY {cny} · USD {usd} · Pool {ratio}%"
                if pool else f"\nTotal: {credits} Flow · CNY {cny} · USD {usd} · Pool unavailable")
    return dict(total_flow_credits=credits, total_cny=float(cny), total_usd=float(usd),
                pool_ratio_pct=ratio, requires_double_confirm=double, can_proceed=proceed,
                errors=errors, markdown="\n".join(rows))


def compile_veo_prompt(shot, mode):
    parts = [shot.get("prompt_5block", {}).get(k, "").strip() for k in BLOCKS]
    if mode == "live_wallpaper":
        if LOCK not in parts[0]:
            parts[0] = f"{LOCK}. {parts[0]}"
        parts[2] += " Loop returning naturally to the exact initial frame."
    else:
        parts[3] += " ZERO bare skin / no text / no watermarks."
        if FOLEY not in parts[4]:
            parts[4] += " " + FOLEY + "."
    return "\n".join(f"{key.replace('_', ' ').title()}: {part.strip()}" for key, part in zip(BLOCKS, parts))


def render_director_board_html(plan, quote, out_path):
    dest = output_path(out_path)
    errors = validate_project_plan(plan)
    if errors:
        raise ValueError("\n".join(errors))
    esc = html.escape
    cards = []
    for shot in plan["shots"]:
        sid = esc(shot["shot_id"])
        lock = "<strong>lock_same_first_last_frame</strong>" if shot.get("lock_same_first_last_frame") else ""
        ref = shot.get("clean_base_image")
        preview = ""
        if ref and Path(ref).is_file():
            with Image.open(ref) as image:
                image.thumbnail((480, 480), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                image.convert("RGB").save(buf, format="JPEG", quality=85)
            data = base64.b64encode(buf.getvalue()).decode("ascii")
            preview = f'<img src="data:image/jpeg;base64,{data}" alt="首尾参考帧">'
        elif ref:
            preview = f"<p>参考帧待导入 <code>{esc(ref)}</code></p>"
        cards.append(f"<article><h2>{sid}</h2>{lock}{preview}<pre>{esc(compile_veo_prompt(shot, plan['mode']))}</pre>"
                     f"<button>复制 Prompt</button> <code>inbox/{sid}.mp4</code></article>")
    page = """<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>导演台</title><style>:root{color-scheme:light dark}body{font:1rem/1.6 system-ui;max-width:58rem;margin:auto;padding:1rem}
article{border-top:1px solid gray;padding:1rem 0}pre{white-space:pre-wrap;overflow-wrap:anywhere}img{display:block;max-width:12rem}
button{font:inherit;cursor:pointer}</style>"""
    page += f"<h1>{esc(plan.get('title', plan['project_id']))}</h1><pre>{esc(quote['markdown'])}</pre><p>下载原生 720p 素材</p>"
    page += "".join(cards) + """<script>document.querySelectorAll('button').forEach(b=>b.onclick=async()=>{
const p=b.previousElementSibling;try{await navigator.clipboard.writeText(p.textContent);b.textContent='已复制'}
catch{const r=document.createRange();r.selectNodeContents(p);const s=getSelection();s.removeAllRanges();s.addRange(r);
b.textContent=document.execCommand('copy')?'已复制':'已选中，请复制'}
})</script></html>"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(page, encoding="utf-8")
    return dest
