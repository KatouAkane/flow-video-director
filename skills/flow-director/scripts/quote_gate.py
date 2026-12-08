"""Offline production-plan validation, quotation and director cards."""
import base64
import html
import io
import json
import math
import os
import re
import stat
import tempfile
from decimal import Decimal
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[3]
SOURCE_ROOT = Path(r"d:\ai\gemini\Software Engineering\projects\flow-video-director").resolve()
PLUGINS_ROOT = (Path.home() / ".gemini" / "config" / "plugins").resolve()
HOST_CONFIG_FILE = (Path.home() / ".gemini" / "config" / "config.json").resolve()
SCHEMA = json.loads((ROOT / "schemas/project_plan.schema.json").read_text(encoding="utf-8"))
SHOT = SCHEMA["properties"]["shots"]["items"]
BLOCKS = tuple(SHOT["properties"]["prompt_5block"]["properties"])
ALLOWED_MODES = frozenset(SCHEMA["properties"]["mode"]["enum"])
ALLOWED_PROVIDERS = frozenset(SCHEMA["properties"]["provider"]["enum"])
ALLOWED_SHOT_KINDS = frozenset(SHOT["properties"]["kind"]["enum"])
MAX_SINGLE_RUN_THRESHOLD = 200
NATIVE_720P_SIZES = {"16:9": (1280, 720), "9:16": (720, 1280), "1:1": (720, 720)}
DEFAULT_PATCH_FEATHER_PX = 12
DEFAULT_PATCH_RING_PX = 10
HEX_COLOR_RE = re.compile(r"^#(?:[0-9A-Fa-f]{3}|[0-9A-Fa-f]{6})$")
BLANK_CODEPOINTS_CLASS = (
    "\u0009-\u000D\u001C-\u0020\u0085\u00A0\u1680\u2000-\u200A"
    "\u2028\u2029\u202F\u205F\u3000\uFEFF"
)
NON_BLANK_HEADLINE_PATTERN = next(
    rule["then"]["properties"]["typography"]["properties"]["headline"]["pattern"]
    for rule in SHOT["allOf"]
    if rule["if"]["properties"]["kind"]["const"] == "code_motion_card"
)
NON_BLANK_HEADLINE_RE = re.compile(NON_BLANK_HEADLINE_PATTERN)


def has_visible_headline(value):
    return isinstance(value, str) and bool(NON_BLANK_HEADLINE_RE.fullmatch(value))
LOCK = "Strictly locked-off static camera, zero camera movement, zero pan, zero zoom"
FOLEY = "Pure close-up dry ASMR foley ONLY, strictly NO background music, NO piano, NO voices"
RED = "[REDLINE_VIOLATION]"
REDLINE_PATTERN = re.compile(
    r"gflow-cli|ffroliva|/applications/editroom\.app|\beditroom\.app\b|"
    r"recaptcha|hcaptcha|"
    r"cloudflare[\s_-]+turnstile|"
    r"turnstile[\s_-]+(?:captcha|challenge|token|bypass|solver|solve|verify|verification|anti[\s_-]?bot|widget)|"
    r"(?:bypass|solve|solving|defeat|crack|auto[\s_-]?solve|headless)[\s_-]+(?:[\w-]+[\s_-]+){0,2}turnstile|"
    r"bypass(?:ing)?[\s_-]+(?:captcha|bot|human)|"
    r"(?:steal|extract|grab|scrape|dump|harvest|hijack|sniff|read|export|copy|inject|replay|spoof|forge|pull)\w*"
    r"[\s_-]+(?:[\w-]+[\s_-]+){0,2}(?:browser[\s_-]+)?cookies?|"
    r"browser[\s_-]+cookies?[\s_-]+(?:dump|extract|steal|grab|export|replay|auth)|"
    r"(?:抓取|提取|窃取|导出|读取|偷取|复制|劫持|伪造|注入|复用|获取|拦截|抓包)[^\n。；;]{0,12}"
    r"(?:浏览器|chrome|edge|firefox|账号|登录|会话)?[^\n。；;]{0,8}(?:cookies?|登录态|凭证)|"
    r"cookies?[^\n。；;]{0,12}(?:抓取|提取|导出|注入|复用|调私有|私有(?:网页)?接口|逆向)|"
    r"(?:无头|后台|自动|脚本|绕过|破解|代签|打码)[^\n。；;]{0,10}"
    r"(?:代签|人机验证|验证码|recaptcha|hcaptcha|turnstile|逆向|爬虫|私有(?:网页)?接口)|"
    r"(?:逆向|爬虫)[^\n。；;]{0,12}(?:私有(?:网页)?接口|flow\.google\.com|网页接口)",
    re.I,
)


def _norm_path(path):
    return Path(os.path.expandvars(str(path)).replace("\\", "/")).expanduser().resolve()


def _is_within(dest, root):
    dest_nc = os.path.normcase(str(dest)).rstrip("\\/")
    root_nc = os.path.normcase(str(root)).rstrip("\\/")
    return dest_nc == root_nc or dest_nc.startswith(root_nc + os.sep)


def forbidden_output_roots():
    candidates = [ROOT.resolve(), SOURCE_ROOT, PLUGINS_ROOT, (Path.home() / ".gemini" / "config" / "plugins").resolve()]
    userprofile = os.getenv("USERPROFILE", "").strip()
    if userprofile:
        candidates.append(_norm_path(Path(userprofile) / ".gemini" / "config" / "plugins"))
    extra = os.getenv("FLOW_PROTECTED_ROOTS", "")
    for item in extra.split(os.pathsep):
        if item.strip():
            candidates.append(_norm_path(item.strip()))
    seen = set()
    unique = []
    for root in candidates:
        key = os.path.normcase(str(root)).rstrip("\\/")
        if key not in seen:
            seen.add(key)
            unique.append(root)
    return tuple(unique)


def forbidden_output_files():
    candidates = [HOST_CONFIG_FILE, (Path.home() / ".gemini" / "config" / "config.json").resolve()]
    userprofile = os.getenv("USERPROFILE", "").strip()
    if userprofile:
        candidates.append(_norm_path(Path(userprofile) / ".gemini" / "config" / "config.json"))
    extra = os.getenv("FLOW_PROTECTED_FILES", "")
    for item in extra.split(os.pathsep):
        if item.strip():
            candidates.append(_norm_path(item.strip()))
    seen = set()
    unique = []
    for path in candidates:
        key = os.path.normcase(str(path)).rstrip("\\/")
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return tuple(unique)


def assert_allowed_provider(provider):
    if not isinstance(provider, str) or provider not in ALLOWED_PROVIDERS:
        raise ValueError(f"{RED} unauthorized provider: {provider!r} (allowed: {sorted(ALLOWED_PROVIDERS)})")
    return provider


def _stat_identity(st):
    if st is None:
        return None
    ino = getattr(st, "st_ino", 0)
    if not ino:
        return None
    return (st.st_dev, ino)


def _safe_stat(path):
    try:
        return os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError:
        return None


def _has_ntfs_ads(raw_path):
    if os.name != "nt":
        return False
    p = Path(raw_path)
    parts = p.parts[1:] if p.drive else p.parts
    return any(":" in part for part in parts)


def output_path(path):
    raw_str = os.path.expandvars(str(path))
    if _has_ntfs_ads(raw_str):
        raise ValueError(f"{RED} forbidden output (alternate data stream): {path}")
    dest = _norm_path(path)
    if _has_ntfs_ads(dest):
        raise ValueError(f"{RED} forbidden output (alternate data stream): {dest}")
    posix_lower = dest.as_posix().lower()
    protected_roots = forbidden_output_roots()
    protected_files = forbidden_output_files()
    if (any(_is_within(dest, root) for root in protected_roots)
            or any(_is_within(dest, protected) for protected in protected_files)
            or "/.gemini/config/plugins/" in (posix_lower + "/")
            or "/.gemini/config/config.json/" in (posix_lower + "/")):
        raise ValueError(f"{RED} forbidden output: {dest}")

    protected_file_ids = {
        ident for ident in (_stat_identity(_safe_stat(p)) for p in protected_files) if ident is not None
    }
    protected_root_ids = {
        ident for ident in (_stat_identity(_safe_stat(r)) for r in protected_roots) if ident is not None
    }

    dest_st = None
    try:
        dest_st = os.stat(dest)
    except (FileNotFoundError, NotADirectoryError):
        dest_st = None
    except OSError as exc:
        raise ValueError(f"{RED} forbidden output (cannot verify existing file identity): {dest}") from exc

    if dest_st is not None:
        dest_id = _stat_identity(dest_st)
        if dest_id is not None and dest_id in protected_file_ids:
            raise ValueError(f"{RED} forbidden output (shares file identity with protected file): {dest}")
        if dest_id is not None and dest_id in protected_root_ids:
            raise ValueError(f"{RED} forbidden output (shares directory identity with protected root): {dest}")
        if stat.S_ISREG(dest_st.st_mode) and getattr(dest_st, "st_nlink", 1) > 1:
            raise ValueError(
                f"{RED} forbidden output (existing hard-linked file, nlink={dest_st.st_nlink}): {dest}"
            )

    if protected_root_ids or protected_file_ids:
        for ancestor in dest.parents:
            anc_id = _stat_identity(_safe_stat(ancestor))
            if anc_id is not None:
                if anc_id in protected_root_ids:
                    raise ValueError(f"{RED} forbidden output (ancestor shares identity with protected root): {dest}")
                if anc_id in protected_file_ids:
                    raise ValueError(f"{RED} forbidden output (ancestor shares identity with protected file): {dest}")
    return dest


def atomic_write_text(path, text, encoding="utf-8"):
    dest = output_path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".fvd_tmp_", suffix=dest.suffix or ".tmp", dir=str(dest.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding=encoding) as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        dest = output_path(dest)
        os.replace(tmp_path, dest)
    except BaseException:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise
    return dest


def atomic_save_image(image, path, **save_kwargs):
    dest = output_path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".fvd_tmp_", suffix=dest.suffix or ".tmp", dir=str(dest.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        image.save(tmp_path, **save_kwargs)
        dest = output_path(dest)
        os.replace(tmp_path, dest)
    except BaseException:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise
    return dest


def compute_clean_ring_geometry(width, height, box_norm,
                                feather_px=DEFAULT_PATCH_FEATHER_PX, ring_px=DEFAULT_PATCH_RING_PX):
    if (isinstance(width, bool) or isinstance(height, bool)
            or not isinstance(width, int) or not isinstance(height, int)
            or width < 1 or height < 1):
        raise ValueError("Invalid frame dimensions")
    if (isinstance(feather_px, bool) or isinstance(ring_px, bool)
            or not isinstance(feather_px, int) or not isinstance(ring_px, int)
            or feather_px < 0 or ring_px < 1):
        raise ValueError("Invalid feather or ring size")
    if not isinstance(box_norm, (list, tuple)) or len(box_norm) != 4:
        raise ValueError("watermark_box_norm must be a 4-element [x0, y0, x1, y1] box")
    left, top, right, bottom = box_norm
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
           for v in (left, top, right, bottom)):
        raise ValueError("watermark_box_norm coordinates must be finite numbers")
    if not (0.0 <= left < right <= 1.0 and 0.0 <= top < bottom <= 1.0):
        raise ValueError("Invalid normalized box coordinates")
    x0, y0 = int(left * width), int(top * height)
    x1, y1 = int(math.ceil(right * width)), int(math.ceil(bottom * height))
    px, py = max(0, x0 - feather_px), max(0, y0 - feather_px)
    ex, ey = min(width, x1 + feather_px), min(height, y1 + feather_px)
    rx, ry = max(0, px - ring_px), max(0, py - ring_px)
    rex, rey = min(width, ex + ring_px), min(height, ey + ring_px)
    ring_pixels = (rey - ry) * (rex - rx) - (ey - py) * (ex - px)
    return dict(
        x0=x0, y0=y0, x1=x1, y1=y1,
        px=px, py=py, ex=ex, ey=ey,
        rx=rx, ry=ry, rex=rex, rey=rey,
        ring_pixels=ring_pixels,
        has_clean_ring=ring_pixels > 0,
    )


def _check(value, spec, loc, errors):
    types = {"object": dict, "array": list, "string": str, "boolean": bool,
             "integer": int, "number": (int, float)}
    typ = spec["type"]
    if not isinstance(value, types[typ]) or (typ in ("number", "integer") and isinstance(value, bool)):
        errors.append(f"{loc}: expected {typ}")
        return
    if "const" in spec and value != spec["const"]:
        errors.append(f"{loc}: expected {spec['const']!r}")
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
    elif typ == "string":
        if "minLength" in spec and len(value.strip()) < spec["minLength"]:
            errors.append(f"{loc}: must be non-empty")
        if "pattern" in spec and not re.fullmatch(spec["pattern"], value):
            errors.append(f"{loc}: invalid format")


def _scan(value, loc, errors):
    if isinstance(value, dict):
        for key, item in value.items():
            if loc == "plan" and key == "provider" and (not isinstance(item, str) or item not in ALLOWED_PROVIDERS):
                errors.append(f"{RED} {loc}.{key}: unauthorized provider {item!r}")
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
    elif isinstance(value, str) and REDLINE_PATTERN.search(value.replace("\\", "/")):
        errors.append(f"{RED} {loc}: prohibited tool or reverse-signing marker")


def _has_complete_5block(shot):
    p5 = shot.get("prompt_5block")
    return isinstance(p5, dict) and all(isinstance(p5.get(k), str) and bool(p5[k].strip()) for k in BLOCKS)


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
        kind = shot["kind"]
        if not sid or re.search(r'[\\/:*?"<>|\x00-\x1f]', sid) or sid.casefold() in ids:
            errors.append(f"invalid or duplicate shot_id: {sid}")
        ids.add(sid.casefold())
        if not isinstance(kind, str) or kind not in ALLOWED_SHOT_KINDS:
            errors.append(f"{RED} {sid}: unauthorized shot kind {kind!r}")
        if "watermark_box_norm" in shot:
            native_w, native_h = NATIVE_720P_SIZES.get(plan["aspect_ratio"], (1280, 720))
            try:
                geom = compute_clean_ring_geometry(native_w, native_h, shot["watermark_box_norm"])
            except ValueError:
                geom = None
            if geom is None or not geom["has_clean_ring"]:
                errors.append(
                    f"{sid}: watermark_box_norm leaves no clean reference ring at native 720p "
                    f"({native_w}x{native_h}, feather={DEFAULT_PATCH_FEATHER_PX}px, ring={DEFAULT_PATCH_RING_PX}px)"
                )
        typo = shot.get("typography")
        if isinstance(typo, dict) and "accent_hex" in typo and not HEX_COLOR_RE.fullmatch(typo["accent_hex"]):
            errors.append(f"{sid}: typography.accent_hex must be #RGB or #RRGGBB")
        if kind == "flow_loop_wallpaper":
            if shot.get("lock_same_first_last_frame") is not True:
                errors.append(f"{sid}: flow_loop_wallpaper requires lock_same_first_last_frame=true")
            if shot.get("native_download_res") != "720p":
                errors.append(f"{RED} {sid}: flow_loop_wallpaper requires native_download_res='720p'")
            if not isinstance(shot.get("clean_base_image"), str) or not shot["clean_base_image"].strip():
                errors.append(f"{sid}: flow_loop_wallpaper requires non-empty clean_base_image")
            if "watermark_box_norm" not in shot:
                errors.append(f"{sid}: flow_loop_wallpaper requires watermark_box_norm")
            if not _has_complete_5block(shot):
                errors.append(f"{sid}: flow_loop_wallpaper requires complete prompt_5block")
        elif kind == "flow_macro_video":
            if shot.get("native_download_res") != "720p":
                errors.append(f"{RED} {sid}: flow_macro_video requires native_download_res='720p'")
            if not shot.get("texture_class"):
                errors.append(f"{sid}: flow_macro_video requires texture_class")
            if not _has_complete_5block(shot):
                errors.append(f"{sid}: flow_macro_video requires complete prompt_5block")
        elif kind == "code_motion_card":
            if not (isinstance(typo, dict) and has_visible_headline(typo.get("headline"))):
                errors.append(f"{sid}: code_motion_card requires non-empty typography.headline")
        elif kind == "static_4k_brand":
            has_img = isinstance(shot.get("clean_base_image"), str) and bool(shot["clean_base_image"].strip())
            has_hl = isinstance(typo, dict) and has_visible_headline(typo.get("headline"))
            if not (has_img or has_hl):
                errors.append(f"{sid}: static_4k_brand requires clean_base_image or typography.headline")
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
    budget = plan.get("quote_budget", {}) if isinstance(plan, dict) and isinstance(plan.get("quote_budget"), dict) else {}
    shots = plan.get("shots", []) if isinstance(plan, dict) and isinstance(plan.get("shots"), list) else []
    provider = plan.get("provider") if isinstance(plan, dict) else None
    if isinstance(provider, str) and provider in ALLOWED_PROVIDERS:
        for shot in shots:
            if not isinstance(shot, dict) or not isinstance(shot.get("kind"), str) or "duration_sec" not in shot:
                continue
            dur = shot["duration_sec"]
            n = shot.get("candidates_multiplier", 1)
            if isinstance(dur, bool) or not isinstance(dur, (int, float)) or not math.isfinite(dur) or dur <= 0:
                continue
            if isinstance(n, bool) or not isinstance(n, int) or n < 1:
                continue
            seconds = Decimal(str(dur))
            model = provider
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
            rows.append(f"|{shot.get('shot_id', '?')}|{model}|{n}|{flow}|{yuan}|{dollars}|")
    pool = budget.get("monthly_pool_credits", 1000)
    if isinstance(pool, bool) or not isinstance(pool, int) or pool < 0:
        pool = 0
    configured = budget.get("single_run_confirm_threshold", MAX_SINGLE_RUN_THRESHOLD)
    effective_threshold = (
        min(configured, MAX_SINGLE_RUN_THRESHOLD)
        if isinstance(configured, int) and not isinstance(configured, bool) and configured >= 1
        else MAX_SINGLE_RUN_THRESHOLD
    )
    double = credits > effective_threshold
    proceed = not errors and budget.get("approved_by_user") is True and (not double or budget.get("double_confirmed") is True)
    ratio = round(100 * credits / pool, 3) if pool else None
    rows.append(f"\nTotal: {credits} Flow · CNY {cny} · USD {usd} · Pool {ratio}%"
                if pool else f"\nTotal: {credits} Flow · CNY {cny} · USD {usd} · Pool unavailable")
    return dict(total_flow_credits=credits, total_cny=float(cny), total_usd=float(usd),
                pool_ratio_pct=ratio, effective_confirm_threshold=effective_threshold,
                requires_double_confirm=double, can_proceed=proceed,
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
    title = esc(plan.get("title", plan["project_id"]))
    mode = esc(plan["mode"])
    provider = esc(plan["provider"])
    aspect = esc(plan["aspect_ratio"])
    fps = esc(str(plan["fps"]))
    res = esc(str(plan.get("target_resolution", "4k")))
    total_shots = len(plan["shots"])

    if quote.get("can_proceed"):
        status_label, status_cls = "已审批 · 可开拍", "status-ok"
    elif quote.get("requires_double_confirm"):
        status_label, status_cls = "高额消耗 · 需二次确认", "status-warn"
    else:
        status_label, status_cls = "待用户确认报价", "status-pending"

    pool_pct = f"{quote['pool_ratio_pct']}%" if quote.get("pool_ratio_pct") is not None else "N/A"
    api_est = f"¥{quote['total_cny']:.2f} / ${quote['total_usd']:.2f}"

    cards = []
    for idx, shot in enumerate(plan["shots"], start=1):
        sid = esc(shot["shot_id"])
        kind = esc(shot["kind"])
        dur = esc(f"{shot['duration_sec']}s")
        cand = esc(f"×{shot.get('candidates_multiplier', 1)}")
        tex = esc(shot.get("texture_class", "general"))
        res_badge = esc(shot.get("native_download_res", "720p")) if shot["kind"].startswith("flow_") else esc(shot.get("image_model", "local"))
        lock_badge = (
            '<span class="chip chip-lock"><strong>lock_same_first_last_frame</strong> · 首尾同帧锁死</span>'
            if shot.get("lock_same_first_last_frame")
            else ""
        )
        ref = shot.get("clean_base_image")
        preview = ""
        if ref and Path(ref).is_file():
            with Image.open(ref) as image:
                image.thumbnail((480, 480), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                image.convert("RGB").save(buf, format="JPEG", quality=85)
            data = base64.b64encode(buf.getvalue()).decode("ascii")
            preview = (
                f'<figure class="ref-figure"><img src="data:image/jpeg;base64,{data}" alt="首尾参考帧 {sid}">'
                f'<figcaption>本地无水印参考原画（首尾帧锁脸）</figcaption></figure>'
            )
        elif ref:
            preview = f'<div class="ref-missing">参考原画待就位：<code>{esc(ref)}</code></div>'
        if shot["kind"].startswith("flow_") or shot.get("prompt_5block"):
            compiled_text = compile_veo_prompt(shot, plan["mode"])
        else:
            typo = shot.get("typography", {})
            compiled_text = "\n".join(
                line for line in (
                    f"Shot Type: {shot['kind']} (Static 4K / Code Motion Card — do NOT send to video model)",
                    f"Headline: {typo['headline']}" if typo.get("headline") else "",
                    f"Subline: {typo['subline']}" if typo.get("subline") else "",
                    f"Accent Hex: {typo['accent_hex']}" if typo.get("accent_hex") else "",
                    f"Motion Pack: {plan.get('motion_pack', 'fast_ffmpeg')}",
                ) if line
            )
        compiled = esc(compiled_text)
        cards.append(
            f'<article class="shot-card" data-shot-card="{sid}">'
            f'<div class="shot-head">'
            f'<div class="shot-title-group"><span class="shot-idx">#{idx:02d}</span><h2>{sid}</h2></div>'
            f'<div class="shot-chips">'
            f'<span class="chip chip-kind">{kind}</span>'
            f'<span class="chip">{dur}</span>'
            f'<span class="chip">抽卡 {cand}</span>'
            f'<span class="chip">{tex}</span>'
            f'<span class="chip chip-res">{res_badge}</span>'
            f'{lock_badge}'
            f'</div></div>'
            f'{preview}'
            f'<pre class="prompt-code">{compiled}</pre>'
            f'<div class="shot-actions">'
            f'<div class="action-left">'
            f'<button type="button" class="btn btn-copy" data-copy-btn>复制 Prompt</button>'
            f'<label class="inbox-check"><input type="checkbox" data-done-check> <span>已下载归档</span></label>'
            f'</div>'
            f'<div class="drop-target">落盘路径：<code>inbox/{sid}.mp4</code></div>'
            f'</div></article>'
        )

    page = f"""<!doctype html>
<html lang="zh-CN" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} · Flow Video Director 离线导演台</title>
<style>
:root, :root[data-theme="dark"] {{
  color-scheme: dark;
  --bg: #0B0E14;
  --surface: #131823;
  --surface-alt: #1A2232;
  --code-bg: #090C12;
  --border: #2B364A;
  --text: #F1F5F9;
  --text-sub: #CBD5E1;
  --text-muted: #94A3B8;
  --accent: #F59E0B;
  --accent-ink: #0B0E14;
  --accent-soft: rgba(245, 158, 11, 0.16);
  --cyan: #38BDF8;
  --cyan-soft: rgba(56, 189, 248, 0.15);
  --ok: #34D399;
  --ok-soft: rgba(52, 211, 153, 0.16);
  --warn-bg: #2A1D0B;
  --warn-border: #D97706;
  --warn-text: #FEF3C7;
  --shadow: 0 18px 42px rgba(0, 0, 0, 0.42);
}}
:root[data-theme="light"] {{
  color-scheme: light;
  --bg: #F4F7FB;
  --surface: #FFFFFF;
  --surface-alt: #F1F5F9;
  --code-bg: #F8FAFC;
  --border: #CBD5E1;
  --text: #0F172A;
  --text-sub: #334155;
  --text-muted: #475569;
  --accent: #B45309;
  --accent-ink: #FFFFFF;
  --accent-soft: #FEF3C7;
  --cyan: #0369A1;
  --cyan-soft: #E0F2FE;
  --ok: #047857;
  --ok-soft: #D1FAE5;
  --warn-bg: #FFFBEB;
  --warn-border: #D97706;
  --warn-text: #78350F;
  --shadow: 0 12px 28px rgba(15, 23, 42, 0.08);
}}
* {{ box-sizing: border-box; }}
body {{
  margin: 0;
  background: var(--bg);
  color: var(--text);
  font: 15px/1.6 "Segoe UI Variable Text", "HarmonyOS Sans SC", "PingFang SC", "Microsoft YaHei UI", system-ui, sans-serif;
  -webkit-font-smoothing: antialiased;
}}
.wrap {{
  max-width: 1040px;
  margin: 0 auto;
  padding: 28px 20px 56px;
  display: flex;
  flex-direction: column;
  gap: 20px;
}}
.topbar {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 16px;
  padding: 22px 24px;
  box-shadow: var(--shadow);
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
}}
.brand-row {{
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 8px;
}}
.brand-badge {{
  font: 700 12px/1 "Cascadia Code", Consolas, monospace;
  letter-spacing: 0.1em;
  color: var(--accent-ink);
  background: var(--accent);
  padding: 4px 10px;
  border-radius: 999px;
}}
h1 {{
  margin: 0;
  font-size: clamp(20px, 3vw, 28px);
  line-height: 1.25;
  letter-spacing: -0.02em;
}}
.meta-row {{
  margin-top: 10px;
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}}
.topbar-controls {{
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}}
.progress-pill {{
  font: 600 13px/1 "Cascadia Code", Consolas, monospace;
  color: var(--cyan);
  background: var(--cyan-soft);
  border: 1px solid var(--border);
  padding: 8px 12px;
  border-radius: 10px;
}}
.redline-banner {{
  background: var(--warn-bg);
  border: 1px solid var(--warn-border);
  border-left: 5px solid var(--warn-border);
  color: var(--warn-text);
  border-radius: 12px;
  padding: 13px 18px;
  font-weight: 600;
}}
.quote-panel {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 16px;
  padding: 20px 22px;
  box-shadow: var(--shadow);
  display: flex;
  flex-direction: column;
  gap: 16px;
}}
.kpi-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
  gap: 12px;
}}
.kpi-card {{
  background: var(--surface-alt);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 14px 16px;
}}
.kpi-label {{
  display: block;
  font-size: 12px;
  color: var(--text-muted);
  margin-bottom: 4px;
}}
.kpi-value {{
  font: 800 20px/1.2 "Cascadia Code", Consolas, monospace;
  color: var(--text);
}}
.status-ok {{ color: var(--ok); }}
.status-warn {{ color: var(--accent); }}
.status-pending {{ color: var(--cyan); }}
.quote-markdown {{
  margin: 0;
  padding: 14px 16px;
  border-radius: 10px;
  background: var(--code-bg);
  border: 1px solid var(--border);
  color: var(--text-sub);
  font: 13px/1.55 "Cascadia Code", Consolas, monospace;
  white-space: pre-wrap;
  overflow-x: auto;
}}
.shots-list {{
  display: flex;
  flex-direction: column;
  gap: 16px;
}}
.shot-card {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 16px;
  padding: 20px 22px;
  box-shadow: var(--shadow);
  display: flex;
  flex-direction: column;
  gap: 14px;
  transition: border-color 0.15s ease;
}}
.shot-card.is-done {{
  border-color: var(--ok);
}}
.shot-head {{
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
}}
.shot-title-group {{
  display: flex;
  align-items: center;
  gap: 10px;
}}
.shot-idx {{
  font: 700 12px/1 "Cascadia Code", Consolas, monospace;
  color: var(--accent-ink);
  background: var(--accent);
  padding: 5px 9px;
  border-radius: 8px;
}}
.shot-head h2 {{
  margin: 0;
  font-size: 18px;
}}
.shot-chips {{
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}}
.chip {{
  font: 600 12px/1.2 "Cascadia Code", Consolas, monospace;
  color: var(--text-sub);
  background: var(--surface-alt);
  border: 1px solid var(--border);
  padding: 4px 9px;
  border-radius: 999px;
}}
.chip-kind {{
  color: var(--cyan);
  background: var(--cyan-soft);
}}
.chip-res {{
  color: var(--ok);
  background: var(--ok-soft);
}}
.chip-lock {{
  color: var(--warn-text);
  background: var(--warn-bg);
  border-color: var(--warn-border);
}}
.ref-figure {{
  margin: 0;
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 10px 12px;
  background: var(--surface-alt);
  border: 1px solid var(--border);
  border-radius: 12px;
}}
.ref-figure img {{
  display: block;
  max-width: 140px;
  max-height: 110px;
  border-radius: 8px;
  border: 1px solid var(--border);
}}
.ref-figure figcaption {{
  font-size: 13px;
  color: var(--text-muted);
}}
.ref-missing {{
  font-size: 13px;
  color: var(--text-muted);
  background: var(--surface-alt);
  border: 1px dashed var(--border);
  border-radius: 10px;
  padding: 9px 12px;
}}
.prompt-code {{
  margin: 0;
  padding: 14px 16px;
  border-radius: 12px;
  background: var(--code-bg);
  border: 1px solid var(--border);
  color: var(--text);
  font: 13.5px/1.65 "Cascadia Code", Consolas, monospace;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}}
.shot-actions {{
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
}}
.action-left {{
  display: flex;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
}}
.btn {{
  font: 700 13.5px/1 inherit;
  cursor: pointer;
  border-radius: 10px;
  padding: 10px 16px;
  border: 1px solid var(--border);
  background: var(--surface-alt);
  color: var(--text);
}}
.btn:focus-visible {{
  outline: 2px solid var(--cyan);
  outline-offset: 2px;
}}
.btn-copy {{
  background: var(--accent);
  color: var(--accent-ink);
  border-color: var(--accent);
}}
.btn-copy.is-copied {{
  background: var(--ok);
  color: #06281E;
  border-color: var(--ok);
}}
:root[data-theme="light"] .btn-copy.is-copied {{
  color: #FFFFFF;
}}
.inbox-check {{
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-size: 13.5px;
  color: var(--text-sub);
  cursor: pointer;
  user-select: none;
}}
.drop-target {{
  font-size: 13px;
  color: var(--text-muted);
}}
code {{
  font-family: "Cascadia Code", Consolas, monospace;
  font-size: 0.92em;
  background: var(--surface-alt);
  border: 1px solid var(--border);
  padding: 2px 6px;
  border-radius: 6px;
  color: var(--text);
}}
</style>
</head>
<body>
<div class="wrap">
  <header class="topbar">
    <div>
      <div class="brand-row">
        <span class="brand-badge">FLOW VIDEO DIRECTOR</span>
        <span class="chip">{mode}</span>
        <span class="chip">{provider}</span>
      </div>
      <h1>{title}</h1>
      <div class="meta-row">
        <span class="chip">ID: {esc(plan['project_id'])}</span>
        <span class="chip">比例 {aspect}</span>
        <span class="chip">{fps} fps</span>
        <span class="chip">目标 {res}</span>
        <span class="chip">共 {total_shots} 镜</span>
      </div>
    </div>
    <div class="topbar-controls">
      <span class="progress-pill" id="copy-progress">已复制 0 / {total_shots}</span>
      <button type="button" class="btn" id="theme-toggle" aria-label="切换浅色或深色主题">切换浅色主题</button>
    </div>
  </header>

  <section class="redline-banner" role="alert">
    合规红线提醒：请仅在官方 flow.google.com 手动登录后下载原生 720p 素材（严禁云端 1080p 超分导出，严禁使用无头逆向爬虫工具），下载后按每张分镜卡标注的文件名落盘至 inbox/ 目录。
  </section>

  <section class="quote-panel" aria-label="Gate 0 报价摘要">
    <div class="kpi-grid">
      <div class="kpi-card">
        <span class="kpi-label">预计总 Flow 积分</span>
        <strong class="kpi-value">{quote['total_flow_credits']} Flow</strong>
      </div>
      <div class="kpi-card">
        <span class="kpi-label">占月度积分池比例</span>
        <strong class="kpi-value">{esc(pool_pct)}</strong>
      </div>
      <div class="kpi-card">
        <span class="kpi-label">官方按量 API 预估</span>
        <strong class="kpi-value">{esc(api_est)}</strong>
      </div>
      <div class="kpi-card">
        <span class="kpi-label">Gate 0 审批状态</span>
        <strong class="kpi-value {status_cls}">{status_label}</strong>
      </div>
    </div>
    <pre class="quote-markdown">{esc(quote['markdown'])}</pre>
  </section>

  <main class="shots-list">
    {"".join(cards)}
  </main>
</div>
<script>
(function () {{
  "use strict";
  var root = document.documentElement;
  var toggleBtn = document.getElementById("theme-toggle");
  var progressEl = document.getElementById("copy-progress");
  var cards = Array.prototype.slice.call(document.querySelectorAll("[data-shot-card]"));
  var copiedSet = new Set();

  function applyTheme(mode) {{
    var theme = mode === "light" ? "light" : "dark";
    root.setAttribute("data-theme", theme);
    if (toggleBtn) {{
      toggleBtn.textContent = theme === "dark" ? "切换浅色主题" : "切换深色主题";
    }}
    return theme;
  }}

  window.__setTheme = applyTheme;

  var params = new URLSearchParams(window.location.search);
  var preferredLight = window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches;
  var initTheme = params.get("theme") || (preferredLight ? "light" : "dark");
  applyTheme(initTheme);

  if (toggleBtn) {{
    toggleBtn.addEventListener("click", function () {{
      var next = root.getAttribute("data-theme") === "dark" ? "light" : "dark";
      applyTheme(next);
    }});
  }}

  function updateProgress() {{
    if (progressEl) {{
      progressEl.textContent = "已复制 " + copiedSet.size + " / " + cards.length;
    }}
  }}

  cards.forEach(function (card) {{
    var sid = card.getAttribute("data-shot-card");
    var btn = card.querySelector("[data-copy-btn]");
    var pre = card.querySelector(".prompt-code");
    var chk = card.querySelector("[data-done-check]");
    if (chk) {{
      chk.addEventListener("change", function () {{
        card.classList.toggle("is-done", chk.checked);
      }});
    }}
    if (btn && pre) {{
      btn.addEventListener("click", async function () {{
        var ok = false;
        try {{
          if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {{
            await navigator.clipboard.writeText(pre.textContent);
            ok = true;
          }} else {{
            throw new Error("clipboard_unavailable");
          }}
        }} catch (_err) {{
          var range = document.createRange();
          range.selectNodeContents(pre);
          var sel = window.getSelection();
          sel.removeAllRanges();
          sel.addRange(range);
          try {{
            ok = Boolean(document.execCommand && document.execCommand("copy"));
          }} catch (_copyErr) {{
            ok = false;
          }}
          if (!ok) {{
            sel.removeAllRanges();
            sel.addRange(range);
          }}
        }}
        if (ok) {{
          btn.textContent = "已复制 ✓";
          btn.classList.add("is-copied");
          copiedSet.add(sid);
          updateProgress();
        }} else {{
          btn.textContent = "已选中，请按 Ctrl+C";
          btn.classList.remove("is-copied");
        }}
      }});
    }}
  }});
}})();
</script>
</body>
</html>"""
    return atomic_write_text(dest, page, encoding="utf-8")
