"""G23 bounded synthetic six-cut compositor, G22 preview, and FCPXML handoff."""
from __future__ import annotations

import argparse
from bisect import bisect_right
from contextlib import ExitStack
from io import BytesIO
import json
from math import cos, pi
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import wave
from zipfile import ZIP_STORED, ZipFile, ZipInfo

import numpy as np
from PIL import Image, ImageDraw, ImageFont

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "scripts"

from . import anime_compositor as anime, g18_acceptance_io as io
from . import g22_animatic as anim, g22_fcpxml as nle, stage_3d_core as stage
from .universe_core import plan_universe

FPS, RATE, FRAMES, SPAN = 24, 24000, 288, 48
ROLES = ("iris", "twin")
CUTS = tuple(f"cut_{i:04d}" for i in range(1, 7))
TIER = ("tier1_25d_puppet",) * 4 + ("tier2_k1k2_flf2v", "tier3_krita_sakuga")
B_NAME = "character_puppet_pack.json"
BODY = "Char_Body_RGBA"
ART = (BODY, "Eye_open", "Eye_half", "Eye_closed",
       "Mouth_closed", "Mouth_half_a_e", "Mouth_open_a_o")
EDIT = ("iris", "Mouth_half_a_e")
C_PATH = "muse/C/anime_timing_grid.json"
D_PATH = "muse/D/dialogue_mix_manifest.json"
SCORE = "muse/synthetic-inputs/score.wav"
L = 2 * 1024**2
MAX_ASSET = 8 * 1024**2
MAX_PACKAGE = 32 * 1024**2
AXIS = "W_AXIS_180_CROSSED"
CAST_AXIS = ((-1., 0., 0.), (1., 0., 0.))
CAMERAS = ((2., -3., 1.65), (-2., -3., 1.65), (1., 1., 1.65),
           (-1., 1., 1.65), (1., -3., 1.65), (-1., -3., 1.65))
EXPECTED_REFS = {
    "bunko": "1f31d4a787d14777edcafa06a78c2afe137fdb52",
    "comfy": "027c69ece2590c4dc79e4f1e94f9f4f6bc5bbd7d",
    "muse": "d0291c999dd268875e7a35e47ce9bb4225bfdeb2",
    "flow": "2f94dd18504d51c37ee155b3e20a6f553d38b5a0",
}


def check(ok, message, status=3):
    io.require(ok, "g23_" + message, status)


def compact(doc):
    return json.dumps(doc, sort_keys=True, ensure_ascii=True, allow_nan=False,
                      separators=(",", ":")).encode("ascii")


def json_read(reader, name):
    body = reader.capture(name, L)
    return body, io.json_object(body, L, "g23_json_document")


def _side(parent, ref, ext):
    return (PurePosixPath(parent).parent / anim.relative_ext(ref, ext)).as_posix()


def _role_b(reader, origin, role):
    parent = f"{origin}/roles/{role}"
    path = f"{parent}/{B_NAME}"
    original, model = json_read(reader, path)
    actual, size, _, boxes_eye, boxes_mouth, body, eyes, mouths = anime._puppet(original)
    check(actual == role, "wrong_role_identity")
    references = dict(zip(ART, (body, *eyes, *mouths), strict=True))
    check(len({v.casefold() for v in references.values()}) == 7, "role_layer_alias")
    images = {}
    editor_capture = {}
    for name, ref in references.items():
        actual_path = f"{parent}/{ref}"
        raw = reader.capture(actual_path, MAX_ASSET)
        roi = None if name == BODY else (boxes_eye if name.startswith("Eye_") else boxes_mouth)
        pixel = anime._png(raw, allowed=(size,)) if roi is None else anime._layer(raw, size, roi)
        images[name] = {"ref": ref, "png_sha256": io.digest(raw), "rgba": pixel.tobytes()}
        editor_capture[f"roles/{role}/{ref}"] = raw
    model["body_base_rgba"] = f"roles/{role}/{body}"
    for group in ("eye_layers", "mouth_layers"):
        model[group] = {k: f"roles/{role}/{ref}" for k, ref in model[group].items()}
    parts = {"manifest": io.digest(original), "body": images[BODY]["png_sha256"],
             "eye_layers": {name: images["Eye_"+name]["png_sha256"] for name in anime.EYES},
             "mouth_layers": {name: images["Mouth_"+name]["png_sha256"] for name in anime.MOUTHS}}
    return compact(model), editor_capture, images, parts, io.digest(compact(parts))


def _check_xsheet(reader, receipt):
    raw, sheet = json_read(reader, "comfy/x-sheet.json")
    csv = reader.capture("comfy/x-sheet.csv", L)
    got = receipt["x_sheet"]
    check(got == {"json_sha256": io.digest(raw), "csv_sha256": io.digest(csv), "fps": FPS,
                   "frame_count": FRAMES}, "xsheet_checksum")
    check(sheet.get("schema") == "ComfyScratch/x-sheet/1" and sheet.get("fps") == FPS
          and sheet.get("clock") == "24/1_non_drop" and sheet.get("total_frames") == FRAMES
          and sheet.get("columns") == ["BG", "A", "B", "C"]
          and type(sheet.get("rows")) is list and len(sheet["rows"]) == FRAMES, "xsheet_schema")
    for i, row in enumerate(sheet["rows"]):
        local = i % SPAN
        check(type(row) is dict and row.get("global_frame") == i and row.get("cut_id") == CUTS[i//SPAN]
              and row.get("cut_frame_index") == local and row.get("sheet_row") == local+1
              and row.get("timecode") == anim.clock_of(i)
              and set(row.get("cells", {})) == {"BG","A","B","C"}, "xsheet_clock")
    check(csv.decode("utf-8-sig").count("\r\n") == 289, "xsheet_csv_row_count")
    return got


def _upstream(reader):
    uni_raw, uni = json_read(reader, "bunko/universe.json")
    _, bun = json_read(reader, "bunko/bunko_receipt.json")
    _, com = json_read(reader, "comfy/comfy_receipt.json")
    c_raw, c = json_read(reader, C_PATH)
    d_raw, d = json_read(reader, D_PATH)
    check(bun.get("schema_version") == "1.0" and bun.get("timing_sha256") == io.digest(c_raw)
          and bun.get("universe_sha256") == io.digest(uni_raw) and set(bun.get("roles", {})) == set(ROLES)
          and uni.get("engine_revision") == io.digest(EXPECTED_REFS["flow"].encode("ascii")), "bunko_immutable_inputs")
    check(com.get("schema_version") == "1.0" and com.get("case_id") == "g23_six_cut_two_role"
          and com.get("method") == "synthetic-psd-raster-edit" and com.get("desktop_krita_verified") is False
          and (com.get("edited_role"), com.get("edited_layer")) == EDIT
          and type(com.get("changed_pixels")) is int and com["changed_pixels"] > 0
          and com.get("changed_pngs") == 1 and com.get("universe_sha256") == io.digest(uni_raw)
          and com.get("timing_c_sha256") == io.digest(c_raw)
          and set(com.get("roles", {})) == set(ROLES), "comfy_receipt")
    if "dialogue_d_sha256" in com:
        check(com["dialogue_d_sha256"] == io.digest(d_raw), "xsheet_dialogue_hash")
    psd = tuple(io.digest(reader.capture(f"comfy/iris.{v}.psd", 23*1024**2))
                for v in ("before", "after"))
    check(psd[0] != psd[1] and psd == (com.get("before_psd_sha256"), com.get("after_psd_sha256")),
          "comfy_psd_evidence")
    old_pairs, new_pairs, replacements, pix_edits, changes = {}, {}, {}, [], []
    for role in ROLES:
        old, new = (_role_b(reader, app, role) for app in ("bunko", "comfy"))
        a, b = bun["roles"][role], com["roles"][role]
        check(a.get("components") == old[3] and a.get("visual_bundle_sha256") == old[4]
              and a.get("height_cm") == (156 if role == "iris" else 174)
              and b.get("before_manifest_sha256") == old[3]["manifest"]
              and b.get("after_manifest_sha256") == new[3]["manifest"]
              and set(b.get("layers", {})) == set(ART), "role_component_receipt")
        for layer in ART:
            before, after = old[2][layer], new[2][layer]
            w = b["layers"][layer]
            check((w.get("before_ref"), w.get("after_ref")) == (before["ref"], after["ref"])
                  and (w.get("before_png_sha256"), w.get("after_png_sha256")) ==
                     (before["png_sha256"], after["png_sha256"]), "comfy_layer_checksum")
            if before["png_sha256"] != after["png_sha256"]:
                changes.append((role, layer))
            if before["rgba"] != after["rgba"]:
                pix_edits.append((role, layer))
        old_pairs[role], new_pairs[role] = old[:2], new[:2]
        replacements[role] = (old[4], new[4])
    check(changes == [EDIT] and pix_edits == [EDIT]
          and replacements["iris"][0] != replacements["iris"][1]
          and replacements["twin"][0] == replacements["twin"][1], "unexpected_psd_drift")
    return (uni_raw, uni, c_raw, c, d_raw, d, old_pairs, new_pairs, replacements,
            _check_xsheet(reader, com), dict(before=psd[0], after=psd[1], role=EDIT[0], layer=EDIT[1],
                                         editor="synthetic_not_desktop_krita"))


def _clock_audio(body, channels):
    with wave.open(BytesIO(body), "rb") as wav:
        shape = wav.getparams()
        check(shape.nchannels == channels and shape.sampwidth == 2 and shape.framerate == RATE
              and shape.nframes == RATE*12 and shape.comptype == "NONE", "audio_pcm_clock")
        pcm = wav.readframes(shape.nframes)
        check(len(pcm) == shape.nframes * channels * 2, "audio_pcm_length")
    return np.frombuffer(pcm, dtype="<i2").reshape((-1, channels))


def _audio(reader, c_raw, d_raw, d):
    verified = anim.verify_dialogue(d_raw, FRAMES)
    check(set(verified["tracks"]) == set(ROLES), "dialogue_roles")
    _, ready = json_read(reader, "muse/g23_audio_evidence.json")
    check(ready.get("synthetic_only") is True and ready.get("picture_frames") == FRAMES
          and ready.get("sample_frames") == RATE*12 and ready.get("native_listening") == "not_run"
          and ready.get("exit_codes") == {"ingest-audio":0,"mix-dialogue-scripted":0},
          "muse_actual_producer_exits")
    hashes = ready.get("sha256", {})
    check(hashes.get("C/anime_timing_grid.json") == io.digest(c_raw)
          and hashes.get("D/dialogue_mix_manifest.json") == io.digest(d_raw),"muse_producer_wire_hash")
    _, side = json_read(reader, "muse/D/dialogue_stems_manifest.json")
    _, cues = json_read(reader, "muse/D/dialogue_timeline.json")
    check(side.get("schema_version") == "1.0" and side.get("stage") == "pre_master"
          and side.get("sample_rate_hz") == RATE and side.get("channels") == 2
          and side.get("sample_frames") == RATE*12 and side.get("start_sample") == 0
          and side.get("sample_format") == "s16le"
          and side.get("dialogue_manifest_sha256") == io.digest(d_raw)
          and cues.get("timing_grid_sha256") == io.digest(c_raw), "muse_stem_receipt")
    references = side.get("tracks", {})
    check(set(references) == {"A1_BGM_Ducked","A2_Dialogue"}, "muse_stem_roles")
    wav_path = _side(D_PATH, d["mixed_master_wav"], ".wav")
    src_wav = reader.capture(wav_path, MAX_ASSET)
    check(hashes.get(wav_path.removeprefix("muse/")) == io.digest(src_wav),"muse_producer_master_hash")
    check(side.get("reference_master") ==
          {"wav": d["mixed_master_wav"], "sha256": io.digest(src_wav)}, "muse_master_hash")
    track_bytes = {}
    audio = {}
    for name, ref in references.items():
        p = _side(D_PATH, ref["wav"], ".wav")
        data = reader.capture(p, MAX_ASSET)
        check(ref["wav"] == name+".wav" and io.digest(data) == ref["sha256"]
              and hashes.get(p.removeprefix("muse/")) == io.digest(data), "muse_stem_hash")
        track_bytes[name] = data
        audio[name] = _clock_audio(data, 2)
    master_pcm = _clock_audio(src_wav, 2)
    bgm = audio["A1_BGM_Ducked"][:,0].astype(np.float64)
    speech = audio["A2_Dialogue"][:,0].astype(np.float64)
    score_raw = reader.capture(SCORE, MAX_ASSET)
    check(hashes.get(SCORE.removeprefix("muse/")) == io.digest(score_raw),"muse_producer_score_hash")
    score = _clock_audio(score_raw, 1)[:,0].astype(np.float64)
    check(all(np.any(a) for a in audio.values()) and len({io.digest(x.tobytes()) for x in
          (*audio.values(),master_pcm)}) == 3, "muse_independent_pre_master")
    def rms(x):
        return float(np.sqrt(np.mean(x*x)))
    measured = []
    for i, cut in enumerate(CUTS):
        active = ROLES[i%2]
        silent = ROLES[1-i%2]
        a = d["tracks"][active]["mouth_track_24fps"][i*SPAN:(i+1)*SPAN]
        q = d["tracks"][silent]["mouth_track_24fps"][i*SPAN:(i+1)*SPAN]
        check(q == ["closed"]*SPAN and {"half_a_e","open_a_o"} <= set(a[::2]), "muse_listener_or_vowel")
        start = i*SPAN*RATE//FPS
        mid = slice(start+14_000,start+17_000)
        gap = slice(start+2000,start+4000)
        mid_gain = rms(bgm[mid])/rms(score[mid])
        gap_gain = rms(bgm[gap])/rms(score[gap])
        check(abs(mid_gain - 10**(-7.5/20)) < .008 and abs(gap_gain-1.) < .006
              and rms(speech[mid]) > 150 and rms(speech[gap]) < 2, "muse_measured_duck_or_gap")
        measured.append(dict(cut_id=cut, speaker=active, listener=silent,
                             talk_gain=round(mid_gain,6), gap_gain=round(gap_gain,6),
                             spoken_rms_pcm16=round(rms(speech[mid]),2)))
    subs = tuple(reader.capture(_side(D_PATH,d[k],ext), L) for k,ext in
                 (("subtitles_ass",".ass"),("subtitles_vtt",".vtt")))
    anim.subtitle(subs[0],"[Script Info]")
    anim.subtitle(subs[1],"WEBVTT")
    check(subs[0].count(b"Dialogue:") >= 6 and subs[1].count(b"-->") >= 6, "bilingual_subtitle_cues")
    return src_wav, master_pcm, track_bytes, subs, measured


def _episodes(universe, replacements):
    start = plan_universe(universe)
    check(start.duration_frames == FRAMES and tuple(x.cut_id for x in start.timeline) == CUTS
          and [x.start_frame for x in start.timeline] == list(range(0, FRAMES, SPAN))
          and tuple(x.tier for x in start.timeline) == TIER, "g19_episode_clock_or_tiers")
    rows, before = [], []
    expected_cross = (None, None, AXIS, None, AXIS, None)
    focus = []
    for i, row in enumerate(universe["cuts"]):
        cam = CAMERAS[i]
        code = stage.axis_warning(*CAST_AXIS, cam if i==0 else CAMERAS[i-1], cam)
        check(code == expected_cross[i], "world_axis_witness")
        assets, recipe = row["assets"], row["recipe"]
        who = tuple(role for role in ROLES if role in assets)
        check(set(assets) <= set(ROLES) and set(assets) == set(recipe.get("anchors", {}))
              and recipe.get("start_frame") == i*SPAN
              and all(v == replacements[k][0] for k,v in assets.items()), "g19_role_binding")
        if i < 2:
            check(who == ROLES, "g19_two_roles_in_reverse_shot")
        if i in (2,3):
            check(who == (ROLES[i%2],), "g19_isolated_role_witness")
        if "iris" in who:
            focus.append(row["cut_id"])
        before.append(row | {"axis_warning":code})
        rows.append(row | {"axis_warning":code, "assets":{k:replacements[k][1] for k in assets}})
    check(0 < len(focus) < 6, "edit_dependency_fixture")
    orig = plan_universe(universe | {"cuts":before})
    edit = plan_universe(universe | {"cuts":rows})
    keys_a, keys_b = ({j.cut.cut_id:j.render_key for j in ep.jobs} for ep in (orig,edit))
    dirty = [k for k in CUTS if keys_a[k] != keys_b[k]]
    check(dirty == focus, "edit_cache_invalidation_scope")
    return universe | {"cuts":rows}, dirty, expected_cross


def _png(image):
    with BytesIO() as memory:
        image.save(memory, format="PNG")
        return memory.getvalue()


def _wav_slice(pcm):
    with BytesIO() as memory:
        with wave.open(memory, "wb") as out:
            out.setparams((2, 2, RATE, len(pcm), "NONE", ""))
            out.writeframes(pcm.tobytes())
        return memory.getvalue()


def _stage_plate(ordinal, cut):
    # The same world camera positions drive both the true projection and the
    # axis check. Board is presented only when the 3D renderer sees the full quad.
    origin = CAMERAS[ordinal]
    rendered = stage.render_stage(stage.stage_preset("clubroom"),
        stage.Camera(origin, (0.,4.,1.8))).artifacts()
    with Image.open(BytesIO(rendered["stage_lineart.png"])) as line, \
            Image.open(BytesIO(rendered["stage_depth.png"])) as depth:
        ink = (255-np.asarray(line,dtype=np.float32))/255.
        dep = np.asarray(depth,dtype=np.float32)/65535.
        shade = np.clip(8 + 15*dep - 24*ink, -25, 25)
        palette = (99+ordinal*3, 77+ordinal*2, 108-ordinal)
        rgba = np.stack([np.clip(v+shade,0,255).astype("uint8") for v in palette]
                        + [np.full_like(ink,255,dtype="uint8")],axis=-1)
        stage_rgb = Image.fromarray(rgba,mode="RGBA")
        sketch = line.convert("RGB").resize(anim.SIZE,Image.Resampling.LANCZOS)
    quads = json.loads(rendered["screen_quads.json"])
    pin = None
    if any(q["id"] == "blackboard" for q in quads["quads"]):
        _, pin = anime.pin_from_stage(rendered["screen_quads.json"],"blackboard",
                                      f"CLUBROOM / {ordinal+1:02}")
        ImageDraw.Draw(stage_rgb).polygon(pin.quad_xy, fill=(38,59,50,255),
                                          outline=(122,97,78,255), width=4)
    d = ImageDraw.Draw(sketch)
    d.rounded_rectangle((440,252,614,322),radius=8,fill=(247,233,211),outline=(76,67,78),width=2)
    d.line(((462,298),(516,271),(554,307),(589,274)),fill=(120,58,59),width=2)
    d.text((457,258),f"KEYFRAME STUDY {cut}",fill=(52,41,46),font=ImageFont.load_default())
    return _png(stage_rgb), rendered["stage_lineart.png"], _png(sketch), pin


def _shot(row, pairs, dialogue, master_pcm, subs, bg, pin, camera):
    i = row["recipe"]["start_frame"]
    roles = tuple(role for role in ROLES if role in row["assets"])
    if not roles:
        # Legal empty cast: a stage plate, never a fake/dummy puppet.
        return None
    derived = dialogue | {"tracks":{
        role: {"mouth_track_24fps": dialogue["tracks"][role]["mouth_track_24fps"][i:i+SPAN]}
        for role in ROLES}}
    cast, captured = [], {}
    author_canvas = row["recipe"]["canvas_size"]
    check(author_canvas == [1280,720] and anim.SIZE == (640,360),"g19_placement_canvas")
    anchors = row["recipe"]["anchors"]
    if len(roles) == 2:
        a,b = (anchors[role] for role in ROLES)
        check(abs(b["projected_height_px"]/a["projected_height_px"]-174/156) < .001,
              "g19_height_ratio")
    for role in roles:
        spec = anchors[role]["placement"]
        place = anime.ActorPlacement(tuple(float(x)/2 for x in spec["offset_xy"]),
                                     float(spec["scale"]), float(spec["parallax"]))
        doc, layers = pairs[role]
        check(captured.keys().isdisjoint(layers),"namespaced_actor_capture")
        captured.update(layers)
        cast.append((doc,place))
    captured[derived["mixed_master_wav"]] = _wav_slice(master_pcm[i*1000:(i+SPAN)*1000])
    captured[derived["subtitles_ass"]],captured[derived["subtitles_vtt"]] = subs
    return anime.prepare_shot(tuple(cast), compact(derived), captured, background_png=bg, size=anim.SIZE,
        camera=camera, pin=pin)


def _pan(cam,index):
    mix = (1-cos(pi*index/(SPAN-1)))/2
    return tuple(a+(b-a)*mix for a,b in zip(cam.pan_from,cam.pan_to,strict=True))


def _fx(i, row, timing):
    w,h = anim.SIZE
    layer = Image.new("RGBA",(w,h))
    d = ImageDraw.Draw(layer)
    d.rectangle((0,0,w,40), fill=(12,15,24,220))
    d.text((8,4),f"CUT {row['cut_id']}", fill=(253,250,242,255), font=ImageFont.load_default())
    axis = "CROSSED" if row["axis_warning"] else "UNMARKED"
    beat = bisect_right(timing["beat_frames_24fps"],i)
    n = row["tier"].split("_",1)[0].upper()
    d.text((8,22),f"TC {anim.clock_of(i)} | BPM {timing['bpm']:.2f} BEAT {beat} | {n} | AXIS {axis}",
           fill=(255,208,150,255),font=ImageFont.load_default())
    # Synthetic foreground light below the slate, above the subtitle safe band.
    d.arc((w-113,67,w-12,163),199,318,fill=(252,182,99,101),width=4)
    return layer


def _frame(shot, fallback, local):
    w,h = anim.SIZE
    actors = Image.new("RGBA",(w,h))
    poses = {}
    if shot is None:
        return fallback, actors, poses
    pan = _pan(shot.camera,local)
    bg_pan = tuple(v*.38 for v in pan)
    backdrop = anime._plate(shot.background,shot.size,shot.bg_fit,bg_pan)
    if shot.pin is not None:
        sticker, quad = shot.pin
        anime._project_pin(backdrop, sticker, quad, shot.bg_fit, bg_pan)
    for actor in shot.actors:
        pose = actor.pose(local)
        painted = actor.paint(pose,shot.size,pan)
        actors.alpha_composite(painted)
        poses[pose.character_id] = (pose,painted)
    return backdrop,actors,poses


def _encode(ffmpeg, source, dest, frames, *, alpha=False):
    pix = "rgba" if alpha else "rgb24"
    w,h = anim.SIZE
    check(source.stat().st_size == frames*w*h*(4 if alpha else 3),"raw_raster_budget")
    opts = (["-c:v","prores_ks","-profile:v","4","-pix_fmt","yuva444p10le","-alpha_bits","16","-qscale:v","8"]
            if alpha else ["-c:v","libx264","-preset","veryfast","-bf","0","-pix_fmt","yuv420p",
                           "-crf","23","-maxrate","2000000","-bufsize","4000000"])
    with anim.child([ffmpeg,"-hide_banner","-nostdin","-v","error","-xerror","-filter_threads","1",
        "-protocol_whitelist","file","-f","rawvideo","-pixel_format",pix,"-video_size",f"{w}x{h}",
        "-framerate",str(FPS),"-i",str(source),"-map","0:v:0","-frames:v",str(frames),"-an","-sn","-dn",
        "-map_metadata","-1","-threads:v","1","-video_track_timescale","24000","-fflags","+bitexact",
        *opts,"-fs",str(nle.MAX_BYTES),str(dest)], cwd=source.parent,timeout=120):
        pass
    check(0 < dest.stat().st_size < nle.MAX_BYTES,"encoded_plane_budget")


def _render(work, input_root, rows, before, after, timing, dialogue, pcm, subs):
    ffmpeg = anim.resolve_tool("ffmpeg")
    names = ("V1_BG","V2_Char","V3_FX")
    canvas = dict(zip(names,(work/"background.rgb",work/"actors.rgba",work/"fx.rgba"),strict=True))
    sources, witnesses = {}, []
    for parent in ("shot","plane"):
        (input_root/parent).mkdir(mode=0o700)
    with ExitStack() as stack:
        stream = {k:stack.enter_context(p.open("xb")) for k,p in canvas.items()}
        for i,row in enumerate(rows):
            ident = row["cut_id"]
            bg, line, sketch, pin = _stage_plate(i,ident)
            with Image.open(BytesIO(bg)) as fallback:
                still = fallback.resize(anim.SIZE,Image.Resampling.LANCZOS)
            # Disable plate-dependent color wrap so the independently editable alpha
            # plane matches the G17 puppet paint used to flatten the review proxy.
            move = anime.CameraMove((-4.,1.),(4.,0.),bokeh_radius=1,
                                    foreground_bokeh=0,sunset_strength=.09,wrap_strength=0.)
            control = _shot(row,before,dialogue,pcm,subs,bg,pin,move)
            altered = _shot(row,after,dialogue,pcm,subs,bg,pin,move)
            check((control is None)==(altered is None),"cast_changed")
            proxy = work/f"{ident}.rgb"
            changed, composites, speaker_holds, bg_count = [], [], [], 0
            with proxy.open("xb") as raw:
                for j in range(SPAN):
                    global_frame = i*SPAN+j
                    base, actor, poses = _frame(altered,still,j)
                    _, _, base_pose = _frame(control,still,j)
                    fx = _fx(global_frame,row,timing)
                    stream["V1_BG"].write(base.convert("RGB").tobytes())
                    stream["V2_Char"].write(actor.tobytes())
                    stream["V3_FX"].write(fx.tobytes())
                    layer_difference = [who for who in poses
                        if poses[who][1].tobytes()!=base_pose[who][1].tobytes()]
                    if layer_difference:
                        check(layer_difference == ["iris"] and poses["iris"][0].mouth == "half_a_e",
                              "psd_delta_outside_edited_mouth_hold")
                        changed.append(global_frame)
                    if i<2 and len(poses)==2:
                        talk,silent = ROLES[i%2],ROLES[1-i%2]
                        vox,listen = poses[talk][0],poses[silent][0]
                        check(listen.mouth=="closed" and vox.source_frame==listen.source_frame==(j&~1),
                              "independent_visible_listener_or_hold")
                        if vox.mouth != "closed":
                            speaker_holds.append({"frame":global_frame,"speaker":talk,"mouth":vox.mouth,
                                                  "listener":silent,"listener_mouth":listen.mouth})
                    if pin is not None:
                        bg_count += 1
                    if altered is None:
                        raw.write(base.convert("RGB").tobytes())
                    else:
                        composite = altered.frame(j)
                        if layer_difference and composite != control.frame(j):
                            composites.append(global_frame)
                        raw.write(composite)
            if i<2:
                check(len(speaker_holds)>=8,"insufficient_dual_framed_talking_poses")
            if i==0:
                check(changed and composites,"genuine_psd_edit_did_not_change_visible_pixels")
                check(bg_count==SPAN,"first_cut_board_not_projected")
            if i==3:
                check(not changed,"untouched_twin_changed_pixels")
            tier = row["tier"]
            kind = anim.TYPES[tier]
            if tier == TIER[0]:
                p = f"shot/{ident}.mp4"
                _encode(ffmpeg,proxy,input_root/p,SPAN)
            else:
                p = f"shot/{ident}.png"
                anim.put(input_root/p, line if tier==TIER[-2] else sketch)
            proxy.unlink()
            sources[ident] = {"kind":kind,"path":p}
            witnesses.append(dict(cut_id=ident,axis=row["axis_warning"],world_camera=CAMERAS[i],
                reference_kind=kind,actor_roles=list(row["assets"]),projected_board_ticks=bg_count,
                changed_iris_mouth_pixel_frames=changed,changed_composite_frames=composites,
                visible_speaker_listener=speaker_holds))
    for role,path in canvas.items():
        filename = nle.TRACKS[role][0]
        _encode(ffmpeg,path,input_root/"plane"/filename,FRAMES,alpha=role!="V1_BG")
    return sources,witnesses


def _subtitled(work, movie, ass):
    ffmpeg, ffprobe = anim.resolve_tool("ffmpeg"), anim.resolve_tool("ffprobe")
    source, captioned, input_ass = (work/x for x in ("original.mp4","with-captions.mp4","dialogue.ass"))
    anim.put(source,movie)
    anim.put(input_ass,ass)
    # Input ASS is a byte-exact G21 synthetic sidecar. No user relay or network.
    # Managed work path has no FFmpeg filter delimiters. A trusted Linux runner
    # supplies libass and Noto CJK, then a human still checks readability.
    with anim.child([ffmpeg,"-hide_banner","-nostdin","-v","error","-xerror","-filter_threads","1",
        "-protocol_whitelist","file","-f","mov","-enable_drefs","0","-i",str(source),
        "-map","0:v:0","-map","0:a:0","-vf","ass=dialogue.ass","-c:v","libx264","-bf","0",
        "-preset","veryfast","-threads:v","1","-pix_fmt","yuv420p","-crf","21",
        "-video_track_timescale","24000","-fps_mode","passthrough","-c:a","copy",
        "-map_metadata","-1","-map_chapters","-1","-fs",str(MAX_PACKAGE),str(captioned)],
        cwd=work,timeout=120):
        pass
    clock = anim.mux_clock(anim.probe(ffprobe,captioned),FRAMES)
    check(captioned.stat().st_size < MAX_PACKAGE,"captioned_preview_size")
    def raw_frame(path, ordinal):
        args = [ffmpeg,"-hide_banner","-nostdin","-v","error","-xerror",
            "-protocol_whitelist","file","-f","mov","-enable_drefs","0","-i",str(path),
            "-map","0:v:0","-vf",f"select=eq(n\\,{ordinal})","-frames:v","1",
            "-threads:v","1","-f","rawvideo","-pix_fmt","rgb24","pipe:1"]
        w,h = anim.SIZE
        with anim.child(args,cwd=work,stdout=subprocess.PIPE,timeout=30) as proc:
            raw = proc.stdout.read(w*h*3+1)
        check(len(raw)==w*h*3,"caption_probe_pixels")
        return np.frombuffer(raw,dtype=np.uint8).reshape((h,w,3)).astype(np.int16)
    orig = raw_frame(source,24)
    burn = raw_frame(captioned,24)
    difference = np.max(np.abs(orig-burn),axis=2)
    upper = int(np.count_nonzero(difference[:40]>40))
    lower = int(np.count_nonzero(difference[242:]>40))
    check(lower>35 and lower>2*upper,"caption_visible_lower_safe_band")
    filter_evidence = {"active_frame":24,"lower_strong_pixel_changes":lower,
        "slate_strong_pixel_changes":upper,"native_readability":"not_run"}
    return captioned.read_bytes(),clock,filter_evidence


def _zip(files):
    with BytesIO() as stream:
        with ZipFile(stream,"w",compression=ZIP_STORED) as z:
            running = 0
            for name,value in sorted(files.items()):
                io.relative(name)
                running += len(value)
                check(running < MAX_PACKAGE-4096 and value,"exchange_archive_budget")
                entry = ZipInfo(name,date_time=(1980,1,1,0,0,0))
                entry.external_attr = 0o100600<<16
                z.writestr(entry,value)
        return stream.getvalue()


def _assemble(args, reader):
    payload = _upstream(reader)
    uni_raw,uni,c_raw,c,d_raw,d,old,new,replacements,sheet,psd = payload
    anim.verify_timing(c_raw,FRAMES)
    unified,dirty,axis = _episodes(uni,replacements)
    src_wav,pcm,stems,subs,audio = _audio(reader,c_raw,d_raw,d)
    with tempfile.TemporaryDirectory(prefix="flow-g23-review-") as tmp:
        work = Path(tmp).resolve()
        normalized, editable = work/"inputs", work/"edit"
        normalized.mkdir(mode=0o700)
        (normalized/"D").mkdir(mode=0o700)
        paths = {"episode.json":compact(unified),"timing.json":c_raw,"D/dialogue_mix_manifest.json":d_raw}
        for key, suffix, data in (("mixed_master_wav",".wav",src_wav),("subtitles_ass",".ass",subs[0]),
                                  ("subtitles_vtt",".vtt",subs[1])):
            name = _side("D/dialogue_mix_manifest.json",d[key],suffix)
            check(name.count("/")==1,"muse_sidecar_layout")
            paths[name] = data
        sources,shots = _render(work,normalized,unified["cuts"],old,new,c,d,pcm,subs)
        for name,data in paths.items():
            anim.put(normalized/name,data)
        manifest = dict(schema_version="flow-animatic-local/1",universe="episode.json",timing="timing.json",
                        dialogue="D/dialogue_mix_manifest.json",cuts=sources,
                        files={k:io.digest(v) for k,v in paths.items()}|
                              {x["path"]:io.digest((normalized/x["path"]).read_bytes()) for x in sources.values()})
        manifest_raw = compact(manifest)
        anim.put(normalized/"g22_animatic_manifest.json",manifest_raw)
        a_sha = io.digest(manifest_raw)
        for role,data in stems.items():
            anim.put(normalized/"plane"/nle.TRACKS[role][0],data)
        tracks = {role:{"path":"plane/"+nle.TRACKS[role][0],
                        "sha256":io.digest((normalized/"plane"/nle.TRACKS[role][0]).read_bytes())}
                  for role in nle.TRACKS}
        tracks_raw = compact(dict(schema_version="flow-fcpxml-local/1",animatic_manifest_sha256=a_sha,
                    fps=FPS,duration_frames=FRAMES,stem_stage="pre_master",tracks=tracks))
        anim.put(normalized/"g22_fcpxml_manifest.json",tracks_raw)
        check((args.dtd is None)==(args.dtd_sha256 is None),"dtd_args")
        dtd_name = None
        if args.dtd is not None:
            dtd = reader.capture(anim.relative_ext(args.dtd,".dtd"),nle.MAX_DTD_BYTES)
            check(io.digest(dtd) == args.dtd_sha256,"dtd_sha256")
            dtd_name = "caller-pinned-19.dtd"
            anim.put(normalized/dtd_name,dtd)
        with io.pin_inputs(str(normalized)) as fresh:
            cap = anim.Capture(fresh,"g22_animatic_manifest.json",a_sha)
            plan = anim.build_plan(cap)
            movie_out, movie_meta = anim.render(cap,plan)
            fresh.recheck()
        fcpxml = nle.export(SimpleNamespace(input_root=str(normalized),out=str(editable),
            animatic_manifest="g22_animatic_manifest.json",animatic_manifest_sha256=a_sha,
            tracks_manifest="g22_fcpxml_manifest.json",tracks_manifest_sha256=io.digest(tracks_raw),
            dtd=dtd_name,dtd_sha256=args.dtd_sha256))
        movie,clock,caption = _subtitled(work,movie_out["animatic.mp4"],subs[0])
        check(clock==movie_meta["clock"],"captioning_changed_exact_av_clock")
        exchange = {p.name:p.read_bytes() for p in editable.iterdir()}
        check(set(exchange)=={"edit.fcpxml","fcpxml_report.json",*(x[0] for x in nle.TRACKS.values())},
              "output_exchange_set")
        exchange |= {"mixed_master.wav":src_wav,"dialogue.ass":subs[0],"dialogue.vtt":subs[1],
            "x-sheet.json":reader.capture("comfy/x-sheet.json",L),
            "x-sheet.csv":reader.capture("comfy/x-sheet.csv",L)}
        pack = _zip(exchange)
    evidence = dict(schema_version="flow-g23-synthetic-evidence/1",fps=FPS,frame_count=FRAMES,
        upstream_revision_targets=EXPECTED_REFS, known_checkout_targets_are_not_a_signature=True,
        source_c_sha256=io.digest(c_raw),source_d_sha256=io.digest(d_raw),
        canonical_pre_edit_universe_sha256=io.digest(uni_raw),
        source_master_sha256=io.digest(src_wav),final_animatic_sha256=io.digest(movie),
        edit_archive_sha256=io.digest(pack),cache_key_changed_cuts=dirty,expected_axis=axis,
        psd_roundtrip=psd,x_sheet=sheet,six_shots=shots,measured_audio_pre_master=audio,
        verified_five_tracks=fcpxml["tracks"],fcpxml_dtd=fcpxml["dtd"],preview_clock=clock,
        caption_machine_witness=caption,native_nle_import="not_run",
        native_audio_visual_pass_one="staged_not_run",native_audio_visual_pass_two="staged_not_run",
        paid_provider_calls=0)
    return {"g23_animatic.mp4":movie,"g23_edit_package.zip":pack,
            "g23_report.json":compact(evidence)+b"\n"}, evidence


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-root",required=True)
    parser.add_argument("--out",required=True)
    parser.add_argument("--dtd")
    parser.add_argument("--dtd-sha256")
    args = parser.parse_args(argv)
    try:
        io.preview_output(args.out,args.input_root)
        with io.pin_inputs(args.input_root) as reader:
            files, evidence = _assemble(args,reader)
            io.publish(args.out,files,inputs=args.input_root,verify=reader.recheck)
        print(compact(evidence).decode("ascii"))
    except io.EvidenceError as error:
        print(error.code,file=sys.stderr)
        return error.status
    except (ValueError,OSError,KeyError,TypeError,subprocess.SubprocessError,wave.Error) as error:
        print(f"g23_contract_or_tool_error:{type(error).__name__}",file=sys.stderr)
        return 4
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
