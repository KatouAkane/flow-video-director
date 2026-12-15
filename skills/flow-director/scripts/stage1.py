"""Stage 1: offline, data-only interchange. Imports never grant approval."""
import json
import math
import re
from pathlib import Path, PureWindowsPath

if __package__:
    from . import quote_gate
else:
    import quote_gate

GRID = "MuseWish/beat-grid/1"
MAX_JSON = 8 * 1024 * 1024


def read_json(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_JSON:
        raise ValueError("Expected a local JSON file of at most 8 MiB")
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _number(value, label, low, high):
    if type(value) not in (int, float) or not low <= value <= high or not math.isfinite(value):
        raise ValueError(f"Invalid {label}")
    return value


def _list(data, key):
    value = data.get(key, [])
    if not isinstance(value, list) or len(value) > 200_000:
        raise ValueError(f"Invalid {key}")
    return value


def native_grid(data, duration_sec=None, audio=None):
    """BPM counts quarter notes; a 6/8 bar has six ticks, not six quarters."""
    if not isinstance(data, dict) or data.get("schema") != GRID:
        raise ValueError(f"Expected {GRID}")
    bpm = _number(data.get("bpm"), "bpm", 1, 1000)
    meter = data.get("time_sig", "4/4")
    if not isinstance(meter, str) or not re.fullmatch(r"[1-9][0-9]?/(1|2|4|8|16|32)", meter):
        raise ValueError("Invalid time signature")
    num, den = map(int, meter.split("/"))
    duration = _number(data.get("duration_ms"), "duration_ms", 1, 86_400_000)
    limit = duration if duration_sec is None else min(duration, duration_sec * 1000)
    step = 60_000 * 4 / (bpm * den)
    count = math.ceil(limit / step)
    if count > 200_000:
        raise ValueError("Too many ticks")

    def timestamp(value):
        if type(value) is not int or not 0 <= value <= duration:
            raise ValueError("Invalid millisecond timestamp")
        return value

    def timed(key):
        records = []
        for entry in _list(data, key):
            if not isinstance(entry, dict):
                raise ValueError(f"Invalid {key} record")
            start, end = timestamp(entry.get("start_ms")), timestamp(entry.get("end_ms"))
            if end <= start:
                raise ValueError(f"Invalid {key} interval")
            if key == "words" and (not isinstance(entry.get("text"), str) or
                                   not isinstance(entry.get("reading") or "", str)):
                raise ValueError("Invalid lyric text or reading")
            if start < limit:
                records.append({**entry, "end_ms": min(end, round(limit))})
        return sorted(records, key=lambda item: item["start_ms"])

    points, down = [], []
    records = _list(data, "beats")
    previous = -1
    for i, record in enumerate(records):
        if not isinstance(record, dict):
            raise ValueError("Invalid beat record")
        ms = timestamp(record.get("ms"))
        if ms <= previous:
            raise ValueError("Beat times must increase")
        previous = ms
        if ms < limit:
            points.append(ms / 1000)
            if record.get("beat", i % num + 1) == 1:
                down.append(ms / 1000)
    if not records:
        points = [round(n * step) / 1000 for n in range(count) if round(n * step) < limit]
        down = points[::num]
    cuts = timed("section_cuts")
    peaks = sorted({timestamp(t) for t in _list(data, "impact_peaks_ms")})
    return dict(schema=GRID, bpm=bpm, time_sig=meter, duration_ms=round(limit),
                beat_times_sec=points, downbeat_times_sec=down, audio_path=audio,
                impact_peaks_ms=[ms for ms in peaks if ms < limit], words=timed("words"),
                section_cuts=cuts, sections=[dict(c, start_sec=c["start_ms"]/1000,
                                                  end_sec=c["end_ms"]/1000) for c in cuts])


def lyric_cues(grid):
    """Return one original/reading pair per timed line, preserving word times in grid."""
    rows = []
    for i, word in enumerate((grid or {}).get("words", [])):
        text = " ".join(word["text"].split())
        if not text:
            continue
        reading = " ".join((word.get("reading") or "").split())
        key = (word.get("section"), word.get("line", i), word.get("lang"))
        if not rows or key != rows[-1][0]:
            rows.append((key, []))
        rows[-1][1].append((word, text, reading))
    for (_, _, language), parts in rows:
        separator = " " if language in ("en", "en-US", "en-GB") else ""
        text = separator.join(item[1] for item in parts)
        reading = separator.join(item[2] or item[1] for item in parts)
        yield (parts[0][0]["start_ms"], max(item[0]["end_ms"] for item in parts),
               text + ("\n" + reading if reading != text else ""))


def character_card(data, character_id=None):
    """Unify Bunko's book, its nested single card, and Comfy's flat card."""
    if not isinstance(data, dict):
        raise ValueError("Expected character metadata")
    roster = data.get("characters")
    if isinstance(roster, dict):
        rows = [{**v, "id": k} for k, v in roster.items() if isinstance(v, dict)]
    elif isinstance(roster, list):
        rows = roster
    else:
        rows = [data.get("character", data)]
    # Bunko may use a deterministic ASCII ID internally while retaining the
    # original Comfy slug (including Unicode) as card_id. Neither is a path.
    matches = [v for v in rows if isinstance(v, dict)
               and (character_id is None or character_id in (v.get("id"), v.get("card_id")))]
    if len(matches) != 1 or not isinstance(matches[0].get("id"), str) or not matches[0]["id"].strip():
        raise ValueError("Expected exactly one matching character")
    row = matches[0]
    public = row.get("card_id") or row["id"]
    if not isinstance(public, str) or not public.strip():
        raise ValueError("Invalid public character ID")
    if "character" in data and "id" in data and data["id"] != public:
        raise ValueError("Character card has inconsistent identities")
    ref = row.get("locked_ref_image") or row.get("referenceImage")
    if not isinstance(ref, str) or not ref.strip():
        raise ValueError(f"{row['id']}: missing locked_ref_image")
    ref = ref.replace("\\", "/")
    if (ref.startswith("/") or ":" in ref or "\0" in ref or
            any(p in ("", "..") or p.endswith((" ", ".")) or PureWindowsPath(p).is_reserved()
                for p in ref.split("/") if p != ".")):
        raise ValueError("Expected a safe relative image path")
    colors = row.get("palette_hex", row.get("paletteHex", {}))
    if isinstance(colors, list):
        colors = {f"color_{i}": v for i, v in enumerate(colors)}
    if not isinstance(colors, dict):
        raise ValueError("Invalid palette")
    palette = {k: v for k, v in colors.items() if isinstance(v, str)
               and re.fullmatch(r"#[a-fA-F0-9]{6}", v)}
    return character_id or public, ref, palette


def _text(value, fallback):
    return value.strip() if isinstance(value, str) and value.strip() else fallback


def storyboard_plan(source, *, project_id=None, links=None, character_id=None):
    """Comfy timelineFiles JSON is an array; also accept wrapped shot lists."""
    meta = source if isinstance(source, dict) else {}
    rows = meta.get("shots", meta.get("timeline", source))
    if not isinstance(rows, list) or not 1 <= len(rows) <= 4096 or not all(isinstance(r, dict) for r in rows):
        raise ValueError("Expected 1–4096 storyboard rows")
    shots = []
    for index, row in enumerate(rows, 1):
        duration = row.get("durationSec", row.get("duration_sec"))
        if duration is None:
            duration = (_number(row.get("endSec"), "endSec", 0, 86400)
                        - _number(row.get("startSec"), "startSec", 0, 86400))
        duration = _number(duration, "duration_sec", .5, 30)
        subject = _text(row.get("titleZh"), _text(row.get("text"), f"Shot {index}"))
        blocks = dict(framing_and_light="Wide shot, natural light", subject_and_texture=subject,
                      single_continuous_action=_text(row.get("notesZh"), "Slow continuous dolly"),
                      hard_negatives="No logos or watermarks", audio_foley_suffix="No music")
        sid = _text(row.get("shotCode"), _text(row.get("shot_id"), f"s{index:02d}"))
        if not re.fullmatch(r"[\w-]{1,64}", sid) or PureWindowsPath(sid).is_reserved():
            raise ValueError("Invalid shot code")
        shot = dict(shot_id=sid, kind="flow_narrative_video", duration_sec=duration,
                    native_download_res="720p", prompt_5block=blocks)
        if character_id:
            shot["character_id"] = character_id
        shots.append(shot)
    # Comfy preview cadence is not an output frame rate. Keep exact cue durations.
    source_fps = rows[0].get("fps", 60)
    fps = meta.get("fps", 24 if source_fps in (8, 12, 16) else source_fps)
    plan = dict(project_id=project_id or meta.get("project_id", "comfy_import"),
                title=_text(meta.get("title"), "Comfy storyboard"), mode="narrative_cut",
                provider="flow_inbox", fps=fps, aspect_ratio=meta.get("aspect_ratio", "16:9"),
                quote_budget=dict(approved_by_user=False, double_confirmed=False),
                ecosystem_links=links or {}, shots=shots)
    errors = quote_gate.validate_project_plan(plan)
    if errors:
        raise ValueError("\n".join(errors))
    return plan


def write_import(plan, out):
    """Publish a new review-only plan, never replace an active production plan."""
    plan = {**plan, "quote_budget": {"approved_by_user": False, "double_confirmed": False}}
    errors = quote_gate.validate_project_plan(plan)
    if errors:
        raise ValueError("\n".join(errors))
    dest = quote_gate.output_path(out)
    if dest.name != "video_project.json":
        dest = dest / "video_project.json"
    if dest.is_symlink() or dest.exists():
        raise ValueError("Use a fresh output location for video_project.json")
    dest = quote_gate.output_path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(plan, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    with dest.open("x", encoding="utf-8") as stream:
        stream.write(payload)
    return dest


def import_storyboard(source, out, *, project_id=None, beat_grid=None, card=None,
                      character_id=None, bgm=None, vocal_dry=None):
    """Local CLI: explicit files or conventional sidecars next to the timeline."""
    source = Path(source)
    if source.is_dir():
        names = {source / "timeline.json", source / "storyboard.json", *source.glob("*_timeline.json")}
        candidates = [p for p in names if p.is_file()]
        if len(candidates) != 1:
            raise ValueError("Specify a single storyboard file")
        source = candidates[0]
    data = read_json(source)
    base = source.parent.resolve()
    target = quote_gate.output_path(out)
    if target.name == "video_project.json":
        target = target.parent
    links = {}

    def link(key, explicit, default):
        path = Path(explicit) if explicit else base / default
        if not explicit and not path.exists():
            return None
        if path.is_symlink() or not path.is_file() or not explicit and path.resolve().parent != base:
            raise ValueError(f"Expected an ordinary file for {key}")
        path = path.resolve()
        if default.endswith(".wav") and path.suffix.lower() != ".wav":
            raise ValueError(f"Expected WAV for {key}")
        links[key] = path.relative_to(target).as_posix() if path.is_relative_to(target) else str(path)
        return path

    grid = link("muse_wish_project_json", beat_grid, "beat_grid_storyboard.json")
    if grid:
        native_grid(read_json(grid))
    link("external_bgm_path", bgm, "bgm_master.wav")
    link("vocal_dry_path", vocal_dry, "vocal_dry.wav")
    if not card and not (base / "visual_dna.json").exists():
        cards = list(base.glob("*.character-card.json"))
        if len(cards) > 1:
            raise ValueError("Select one character card")
        card = cards[0] if cards else None
    dna = link("bunko_visual_dna_json", card, "visual_dna.json")
    if dna:
        info = quote_gate.resolve_bunko_visual_dna(dna, character_id)
        links["bunko_character_id"] = character_id = info["character_id"]
    elif character_id:
        raise ValueError("A character ID requires character metadata")
    plan = storyboard_plan(data, project_id=project_id, links=links, character_id=character_id)
    return write_import(plan, target)
