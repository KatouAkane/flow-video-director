"""Offline production-plan validation, quotation and director cards."""
import json
import math
import os
import re
import stat
import tempfile
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SOURCE_ROOT = Path(os.path.expandvars(os.getenv("FLOW_SOURCE_ROOT") or str(ROOT))).expanduser().resolve()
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
        props = spec.get("properties", {})
        if spec.get("additionalProperties") is True:
            try:
                json.dumps(value, allow_nan=False)
            except (TypeError, ValueError):
                errors.append(f"{loc}: expected JSON values")
        for key in spec.get("required", []):
            if key not in value:
                errors.append(f"{loc}.{key}: required")
        for key, item in value.items():
            if key in props:
                _check(item, props[key], f"{loc}.{key}", errors)
            elif spec.get("additionalProperties") is not True:
                errors.append(f"{loc}.{key}: unknown field")
    elif typ == "array":
        if not spec.get("minItems", 0) <= len(value) <= spec.get("maxItems", math.inf):
            errors.append(f"{loc}: invalid length")
        prefix = spec.get("prefixItems", ())
        for i, item in enumerate(value):
            child = prefix[i] if i < len(prefix) else spec.get("items")
            if child:
                _check(item, child, f"{loc}[{i}]", errors)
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
            if isinstance(key, str) and REDLINE_PATTERN.search(key.replace("\\", "/")):
                errors.append(f"{RED} {loc}: prohibited field name")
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
    for index, shot in enumerate(plan["shots"]):
        sid = shot["shot_id"]
        kind = shot["kind"]
        if "comp_layers" in shot:
            track = shot["comp_layers"][0]["tracks"]["position"]
            start, middle, end = (k["ms"] for k in track)
            if not (start == 0 < middle < end == round(shot["duration_sec"] * 1000)):
                errors.append(f"{sid}: camera keys must span the shot in increasing milliseconds")
        if not index and shot.get("relay_from_prev_tail"):
            errors.append(f"{sid}: first shot cannot relay_from_prev_tail")
        rig = shot.get("camera_rig_3d")
        if rig and rig["scene_source"] != "procedural_blockout" and not rig.get("asset_path", "").strip():
            errors.append(f"{sid}: asset_path required for {rig['scene_source']}")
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
        elif kind in ("flow_narrative_video", "colab_3d_v2v_shot"):
            if shot.get("native_download_res") != "720p":
                errors.append(f"{RED} {sid}: {kind} requires native_download_res='720p'")
            if not _has_complete_5block(shot):
                errors.append(f"{sid}: {kind} requires complete prompt_5block")
            if kind == "colab_3d_v2v_shot" and not rig:
                errors.append(f"{sid}: camera_rig_3d required")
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
    items = []
    rows = ["|Shot|Model|Candidates|Flow|CNY|USD|", "|---|---|---:|---:|---:|---:|"]
    budget = plan.get("quote_budget", {}) if isinstance(plan, dict) and isinstance(plan.get("quote_budget"), dict) else {}
    shots = plan.get("shots", []) if isinstance(plan, dict) and isinstance(plan.get("shots"), list) else []
    provider = plan.get("provider") if isinstance(plan, dict) else None
    workspace = plan.get("colab_workspace") if isinstance(plan, dict) else None
    target = plan.get("compute_target") if isinstance(plan, dict) else None
    tier = workspace.get("gpu_tier", target) if isinstance(workspace, dict) else target
    remote = (isinstance(workspace, dict) or target in ("colab_l4", "colab_a100")
              or (isinstance(plan, dict) and plan.get("mode") == "colab_3d_v2v"))
    batches = 0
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
            is_3d = shot["kind"] == "colab_3d_v2v_shot"
            video = is_3d or shot["kind"].startswith("flow_")
            if is_3d or (remote and video):
                batches += 1
            if not video:
                model = shot.get("image_model", "local")
                flow = 2 * n if model in ("nano_banana_2", "nano_banana_3") else 0
            elif model == "volcengine_seedance":
                yuan = max(4, seconds) * Decimal("0.50") * n
            elif model == "gemini_veo_api":
                dollars = seconds * Decimal("0.35") * n
            else:
                flow = 10 * n
            rig = shot.get("camera_rig_3d")
            if (is_3d and isinstance(rig, dict) and rig.get("stylize_mode") == "cloud_image_model"
                    and shot.get("image_model") in ("nano_banana_2", "nano_banana_3")):
                flow += 4 * n
            credits += flow
            cny += yuan
            usd += dollars
            items.append(dict(shot_id=shot.get("shot_id", "?"), model=model, candidates=n,
                              flow=flow, cny=float(yuan), usd=float(dollars)))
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
    cu = round(batches * (.45 if tier == "colab_a100" else .15), 2)
    if cu:
        rows.append(f"Estimated Colab CU: {cu:.2f}")
    return dict(total_flow_credits=credits, total_cny=float(cny), total_usd=float(usd), estimated_colab_cu=cu,
                pool_ratio_pct=ratio, effective_confirm_threshold=effective_threshold,
                requires_double_confirm=double, can_proceed=proceed,
                errors=errors, items=items, markdown="\n".join(rows))


def prompt_blocks(shot, mode, target_anchor_norm=(.5, .382)):
    parts = [shot.get("prompt_5block", {}).get(k, "").strip() for k in BLOCKS]
    if mode in ("narrative_cut", "colab_3d_v2v") or shot.get("kind") in ("flow_narrative_video", "colab_3d_v2v_shot"):
        tx, ty = target_anchor_norm
        parts[0] += f" Visual composition anchor near normalized ({tx}, {ty}). Maintain screen direction across cuts."
        if "no text, no subtitles, no watermarks" not in parts[3].lower():
            parts[3] += " no text, no subtitles, no watermarks."
        if FOLEY not in parts[4]:
            parts[4] += " " + FOLEY + "."
    elif mode == "live_wallpaper":
        if LOCK not in parts[0]:
            parts[0] = f"{LOCK}. {parts[0]}"
        parts[2] += " Loop returning naturally to the exact initial frame."
    else:
        parts[3] += " ZERO bare skin / no text / no watermarks."
        if FOLEY not in parts[4]:
            parts[4] += " " + FOLEY + "."
    return [(key.replace("_", " ").title(), part.strip()) for key, part in zip(BLOCKS, parts)]


def compile_veo_prompt(shot, mode):
    return "\n".join(f"{key}: {text}" for key, text in prompt_blocks(shot, mode))


def resolve_bunko_visual_dna(visual_dna_path, character_id=None, *, reference_resolver=None):
    """Resolve an explicit Bunko character or a single Comfy/Bunko card."""
    if __package__:
        from .stage1 import character_card, read_json
    else:
        from stage1 import character_card, read_json
    path = Path(visual_dna_path)
    character_id, ref, palette = character_card(read_json(path), character_id)
    root = path.resolve().parent
    image = root / ref
    if image.resolve() != image or not image.is_relative_to(root):
        raise ValueError("Image reference cannot leave the character package or follow redirects")
    if reference_resolver:
        image = reference_resolver(root, ref)
    return dict(character_id=character_id, locked_ref_image=str(image), palette_hex=palette)


def render_director_board_html(plan, quote, out_path, *, plan_path=None, universe=None):
    if __package__:
        from .director_board import board_page
    else:
        from director_board import board_page

    dest = output_path(out_path)
    source = Path(plan_path).resolve() if plan_path else dest.parent / "video_project.json"
    return atomic_write_text(dest, board_page(plan, quote, source, dest.parent, universe=universe))
