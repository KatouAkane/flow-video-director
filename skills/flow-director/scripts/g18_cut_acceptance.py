"""Offline G18 single-cut evidence driver: no subprocess except the staged Flow renderer."""
from __future__ import annotations

import argparse
from hashlib import sha256
from io import BytesIO
import json
import math
from pathlib import Path
import re
from struct import unpack_from
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "scripts"

from . import anime_compositor as anime, stage_3d_core as stage
from . import g18_acceptance_io as io
from .pv_project_assets import PvInputError

import numpy as np
from PIL import Image, ImageDraw

CUT = "cut_001_clubroom_sunset"
ACTOR = "iris"
WIDTH, HEIGHT, FPS, FRAMES, RATE = 1280, 720, 24, 288, 24000
HERE = "g18_input_receipt.json"
BASES = {
    "bunko": ("bunko-illustrator-dot", "712c6922a4f4340dd6e95e43a07c3cabeff7d815",
              "dot/g18-wave-plus-w1-polish"),
    "comfy": ("comfy-scratch-studio-dot", "c479cd0400825c90f822da4906bfdc4e8a3e6e36",
              "dot/g18-wave-plus-w1-polish"),
    "muse": ("muse-wish-studio-dot", "b989f630c2cb0a37968cccbd6418de7d645b4105",
             "dot/g18-wave-plus-w1-polish"),
    "flow": ("flow-video-director-dot", "3163748590f62ddaac74d9bc9bce50ff3b78dd4f",
             "dot/g18-wave-plus-w1-polish"),
}
A_FILE, B_FILE, IRIS_FILE = "cel_style_profile.json", "character_puppet_pack.json", "iris.csrecipe.json"
IRIS_SHA = "8d033e4c43379d8444f3da61bddd37457345cd7b8d071bb2c46e25b7ca98938f"
C_FILE, D_FILE = "C/anime_timing_grid.json", "D/dialogue_mix_manifest.json"
ART = ("Char_Body_RGBA", "Eye_open", "Eye_half", "Eye_closed",
       "Mouth_closed", "Mouth_half_a_e", "Mouth_open_a_o")
ROLES = ("BG_Art", *ART, "FG_LightWrap")
MEASURE = "staged_not_run"
SCREEN_TEXT = "CUT 001 / CLUBROOM"


def stable(value):
    return (json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":")) + "\n").encode("ascii")


class ApprovedInputs:
    def __init__(self, reader, expected):
        self.reader = reader
        io.require(io.sha(expected), "g18_receipt_hash_required")
        raw = reader.capture(HERE, 64 * 1024)
        io.require(io.digest(raw) == expected, "g18_receipt_changed")
        r = io.record(io.json_object(raw, 64 * 1024, "g18_bad_receipt"),
                      "schema_version cut_id synthetic_only upstream files", "g18_bad_receipt")
        io.require(r["schema_version"] == "1.0" and r["cut_id"] == CUT and r["synthetic_only"] is True,
                   "g18_bad_receipt")
        upstream = io.record(r["upstream"], "bunko comfy muse flow", "g18_bad_sources")
        for key, (repo, base, branch) in BASES.items():
            own = io.record(upstream[key], "repository base_sha head_sha branch native_cli_exit", "g18_bad_sources")
            is_real = own["repository"] == "KatouAkane/" + repo and own["base_sha"] == base \
                and own["branch"] == branch and type(own["head_sha"]) is str \
                and re.fullmatch(r"[0-9a-f]{40}", own["head_sha"]) and own["head_sha"] != base \
                and type(own["native_cli_exit"]) is int and own["native_cli_exit"] == 0
            io.require(is_real, "g18_upstream_not_executed")
        self.sources = upstream
        self.expected = r["files"]
        io.require(type(self.expected) is dict and 26 <= len(self.expected) <= 64, "g18_bad_capture_set")
        io.require(len({k.casefold() for k in self.expected}) == len(self.expected), "g18_alias")
        for path, signature in self.expected.items():
            leaf = io.relative(path)
            io.require(len(leaf) >= 2 and leaf[0] in BASES and io.sha(signature), "g18_bad_capture_set")
        self.used = {}
        self.receipt_sha256 = expected

    def get(self, path, limit):
        io.require(path in self.expected, "g18_unapproved_asset")
        data = self.reader.capture(path, limit)
        name = io.digest(data)
        io.require(name == self.expected[path], "g18_asset_hash_changed")
        self.used[path] = name
        return data

    def close_set(self):
        io.require(self.used == self.expected, "g18_unused_or_missing_capture")
        self.reader.recheck()


def _plate_png(image):
    with BytesIO() as sink:
        image.save(sink, format="PNG", compress_level=6)
        return sink.getvalue()


def _png(body, size):
    try:
        with Image.open(BytesIO(body), formats=("PNG",)) as im:
            io.require(im.size == size and im.mode == "RGBA" and getattr(im, "n_frames", 1) == 1 and
                       len(body) >= 33 and body[24:26] == bytes((8, 6)) and body[28] == 0 and
                       not im.info.get("icc_profile") and not ("gamma" in im.info and "srgb" not in im.info),
                       "g18_png_shape")
            return im.copy()
    except (OSError, SyntaxError, Image.DecompressionBombError):
        raise io.EvidenceError("g18_png_shape") from None


def plates():
    """Original procedural artwork based on the actual projected stage buffers."""
    camera = stage.Camera((2., -3., 1.65), (0., 4., 1.8))
    files = stage.render_stage(stage.stage_preset("clubroom"), camera).artifacts()
    _, board = anime.pin_from_stage(files["screen_quads.json"], "blackboard", SCREEN_TEXT)
    with Image.open(BytesIO(files["stage_depth.png"])) as raw_depth, \
            Image.open(BytesIO(files["stage_lineart.png"])) as raw_ink:
        depth = np.asarray(raw_depth, dtype=np.float32) / 65535
        dark = (255 - np.asarray(raw_ink, dtype=np.float32)) / 255
    y, x = np.mgrid[0:HEIGHT, 0:WIDTH]
    haze = np.exp(-((x/WIDTH-.22)**2*13+(y/HEIGHT-.29)**2*7))
    fg = np.zeros((HEIGHT, WIDTH, 4), dtype=np.uint8)
    fg[..., :3] = np.array([247, 158, 98], dtype=np.uint8)
    alpha = np.clip((x/WIDTH + (y/HEIGHT)*.18 - 1.03)*300, 0, 38).astype(np.uint8)
    fg[..., 3] = alpha
    fg[alpha <= 2] = 0
    channels = [np.clip(base + (40 - i*9)*haze - 27*depth - 20*dark, 0, 255).astype(np.uint8)
                for i, base in enumerate((95, 77, 105))]
    bg = Image.fromarray(np.stack((*channels, np.full_like(alpha, 255)), axis=-1))
    ImageDraw.Draw(bg).polygon(board.quad_xy, fill=(35, 57, 51, 255), outline=(93, 94, 85, 255), width=4)
    files.update({"background.png": _plate_png(bg), "foreground.png": _plate_png(Image.fromarray(fg))})
    return files


def _psd_geometry(stream):
    # Independent framing check only. The TS producer must actually decode all channels.
    code = "g18_invalid_psd_framing"
    io.require(type(stream) is bytes and len(stream) >= 50, code)
    sig, revision, reserved, channels, height, width, bits, mode = unpack_from(">4sH6sHIIHH", stream)
    io.require((sig, revision, reserved, width, height, bits, mode) ==
               (b"8BPS", 1, bytes(6), WIDTH, HEIGHT, 8, 3) and channels in (3, 4), code)
    pos = 26
    for _ in range(2):
        io.require(pos + 4 <= len(stream), code)
        pos += 4 + unpack_from(">I", stream, pos)[0]
    io.require(pos + 10 <= len(stream), code)
    section, layer_info = unpack_from(">II", stream, pos)
    io.require(6 < layer_info <= section - 4 and section <= len(stream) - pos - 6, code)
    io.require(abs(unpack_from(">h", stream, pos + 8)[0]) == len(ROLES), code)


def _same_bunko_layers(inputs, normalized, original):
    a, b = anime._puppet(normalized), anime._puppet(original)
    io.require(a[:5] == b[:5] and a[0] == ACTOR and a[1] == (WIDTH, HEIGHT), "g18_actor_geometry")
    body = b[5]
    eyes, mouth = b[6], b[7]
    io.require(len({k.casefold() for k in (body, *eyes, *mouth)}) == 7, "g18_alias")
    raws = [inputs.get("bunko/" + k, anime.MAX_PNG) for k in (body, *eyes, *mouth)]
    full, crops = (0, 0, WIDTH, HEIGHT), (b[3],)*3 + (b[4],)*3
    expected = [_png(raws[0], (WIDTH, HEIGHT))]
    for raw, box in zip(raws[1:], crops, strict=True):
        io.require(len(raw) >= 33, "g18_bunko_layer_shape")
        l, top, r, bottom = box
        size = unpack_from(">II", raw, 16)
        io.require(size in ((WIDTH, HEIGHT), (r-l, bottom-top)), "g18_bunko_layer_shape")
        layer = _png(raw, size)
        if size == (WIDTH, HEIGHT):
            found = layer.getchannel("A").point(lambda v: v if v > 2 else 0).getbbox()
            io.require(not found or found[0] >= l and found[1] >= top and found[2] <= r and found[3] <= bottom,
                       "g18_bunko_outside_roi")
            layer = layer.crop(box)
        expected.append(layer)
    for image in expected:
        rgba = np.asarray(image, dtype=np.uint8)
        io.require(not np.any(rgba[..., :3][rgba[..., 3] <= 2]), "g18_bunko_hidden_rgb")
    return a, expected, [full, *crops], [io.digest(r) for r in raws]


def _photos(inputs, projected):
    bunko_style = inputs.get("bunko/" + A_FILE, 16 * 1024)
    bunko_pack = inputs.get("bunko/" + B_FILE, 16 * 1024)
    iris_recipe = inputs.get("bunko/" + IRIS_FILE, 3352)
    io.require(len(iris_recipe) == 3352 and io.digest(iris_recipe) == IRIS_SHA, "g18_iris_oracle_changed")
    a = io.json_object(bunko_style, 16 * 1024, "g18_invalid_a")
    ink = anime._style(bunko_style)
    io.require(inputs.get("comfy/" + A_FILE, 16 * 1024) == bunko_style, "g18_cel_style_changed")

    compositor_pack = inputs.get("comfy/" + B_FILE, 16 * 1024)
    cast, source_pixels, bounds, originals = _same_bunko_layers(inputs, compositor_pack, bunko_pack)
    psd = inputs.get(f"comfy/{CUT}.psd", 32 * 1024**2)
    _psd_geometry(psd)
    snap = io.record(io.json_object(inputs.get("comfy/psd_layer_snapshots.json", 64 * 1024), 64 * 1024,
                                    "g18_invalid_psd_snapshot"),
                     "schema_version cut_id canvas_size psd psd_sha256 source_puppet_pack_sha256 "
                     "source_cel_style_profile_sha256 normalized_puppet_pack_sha256 layers contour_guide",
                     "g18_invalid_psd_snapshot")
    io.require((snap["schema_version"], snap["cut_id"], snap["canvas_size"], snap["psd"]) ==
               ("1.0", CUT, [WIDTH, HEIGHT], f"{CUT}.psd")
               and snap["psd_sha256"] == io.digest(psd)
               and snap["source_puppet_pack_sha256"] == io.digest(bunko_pack)
               and snap["source_cel_style_profile_sha256"] == io.digest(bunko_style)
               and snap["normalized_puppet_pack_sha256"] == io.digest(compositor_pack),
               "g18_psd_chain_changed")
    layer_rows = snap["layers"]
    io.require(type(layer_rows) is list and len(layer_rows) == len(ROLES), "g18_psd_layers")
    photos, guides = {}, {}
    normalized_refs = (cast[5], *cast[6], *cast[7])
    expected_pngs = [_png(projected[name], (WIDTH, HEIGHT)) for name in ("background.png", "foreground.png")]
    compositor_layers = [expected_pngs[0], *source_pixels, expected_pngs[1]]
    all_bounds = [(0, 0, WIDTH, HEIGHT), *bounds, (0, 0, WIDTH, HEIGHT)]
    input_hashes = [io.digest(projected["background.png"]), *originals, io.digest(projected["foreground.png"])]
    for row, name, wanted_box, pix, source_hash in zip(layer_rows, ROLES, all_bounds, compositor_layers, input_hashes, strict=True):
        io.record(row, "name bounds_xyxy blend_mode opacity visible png png_sha256 rgba_sha256 source_png_sha256",
                  "g18_psd_layers")
        expected_name = f"layers/{name}.png"
        io.require(row["name"] == name and row["png"] == expected_name
                   and row["bounds_xyxy"] == list(wanted_box)
                   and row["blend_mode"] == ("scrn" if name == "FG_LightWrap" else "norm")
                   and type(row["opacity"]) is int and row["opacity"] == 255
                   and row["visible"] is (name in ("BG_Art", "Char_Body_RGBA", "Eye_open", "Mouth_closed", "FG_LightWrap"))
                   and row["source_png_sha256"] == source_hash, "g18_psd_layer_metadata")
        actual = inputs.get("comfy/" + expected_name, anime.MAX_PNG)
        pixels = _png(actual, pix.size).tobytes()
        io.require(pixels == pix.tobytes() and row["rgba_sha256"] == io.digest(pixels)
                   and row["png_sha256"] == io.digest(actual), "g18_psd_pixel_changed")
        photos[name], guides[name] = actual, row["blend_mode"]
    bound = {k: photos[n] for k, n in zip(normalized_refs, ART, strict=True)}
    io.require(tuple(bound) == tuple(f"layers/{role}.png" for role in ART) and
               len({name.casefold() for name in bound}) == len(ART), "g18_psd_puppet_paths")
    contour = io.record(snap["contour_guide"], "png png_sha256 line_hex line_width_px max_quantized_delta_e2000",
                        "g18_contour")
    io.require(contour["png"] == "layers/Cel_Contour_Guide.png"
               and contour["line_hex"] == a["iro_toresu_line_hex"]
               and contour["line_width_px"] == a["line_width_px"]
               and contour["max_quantized_delta_e2000"] == a["max_quantized_delta_e2000"]
               and ink == tuple(bytes.fromhex(contour["line_hex"][1:])), "g18_contour")
    guide = inputs.get("comfy/" + contour["png"], anime.MAX_PNG)
    io.require(contour["png_sha256"] == io.digest(guide) and
               _png(guide, (WIDTH, HEIGHT)).getchannel("A").getextrema()[1] > 0, "g18_contour")
    return compositor_pack, bunko_style, bound, photos["BG_Art"], photos["FG_LightWrap"], guides

def _real(value, minimum, maximum):
    return type(value) in (float, int) and minimum <= value <= maximum and math.isfinite(value)


def _ordinals(value, field):
    io.require(type(value) is list and 1 <= len(value) <= FRAMES and
               all(type(x) is int and 0 <= x < FRAMES for x in value) and
               all(a < b for a, b in zip(value, value[1:])), field)
    return value


def verify_timing(raw):
    err = "g18_bad_timing_clock"
    c = io.record(io.json_object(raw, 64 * 1024, err),
                  "schema_version fps duration_sec bpm beat_frames_24fps section_markers recommended_cut_frames_24fps",
                  err)
    io.require(c["schema_version"] == "1.0" and type(c["fps"]) is int and c["fps"] == FPS
               and c["duration_sec"] == FRAMES / FPS and _real(c["bpm"], 20, 350), err)
    beats, cuts = (_ordinals(c[k], err) for k in ("beat_frames_24fps", "recommended_cut_frames_24fps"))
    io.require(len(beats) >= 4 and len(cuts) >= 2 and cuts[0] == 0, err)
    markers = c["section_markers"]
    io.require(type(markers) is list and 1 <= len(markers) <= 16, err)
    points = []
    for mark in markers:
        io.record(mark, "label sec frame_24fps", err)
        frame, seconds = mark["frame_24fps"], mark["sec"]
        io.require(mark["label"] in ("intro", "buildup", "drop_chorus", "bridge", "outro")
                   and type(frame) is int and 0 <= frame < FRAMES
                   and _real(seconds, 0, FRAMES/FPS) and abs(FPS * seconds - frame) <= .500001, err)
        points.append(frame)
    _ordinals(points, err)
    return c


def _dialogue_tree(inputs):
    evidence = io.record(io.json_object(inputs.get("muse/audio_evidence.json", 32 * 1024), 32 * 1024,
                                        "g18_invalid_audio_evidence"),
                         "synthetic fps sample_rate_hz sample_frames picture_frames timing dialogue mix bpm_error "
                         "max_cut_error_ms duck_plateau_db integrated_lufs true_peak_dbtp active_frames "
                         "speech_windows_24fps exit_codes sha256", "g18_invalid_audio_evidence")
    io.require(evidence["synthetic"] is True and (evidence["fps"], evidence["sample_rate_hz"],
                evidence["sample_frames"], evidence["picture_frames"]) == (FPS, RATE, RATE*12, FRAMES)
               and (evidence["timing"], evidence["dialogue"], evidence["mix"]) ==
               (C_FILE, D_FILE, "D/mixed_master.wav"), "g18_invalid_audio_evidence")
    codes = io.record(evidence["exit_codes"], "ingest-audio mix-dialogue", "g18_upstream_not_executed")
    io.require(all(type(v) is int and v == 0 for v in codes.values()), "g18_upstream_not_executed")
    caps = {
        C_FILE: 64 * 1024, D_FILE: 192 * 1024, "D/mixed_master.wav": anime.MAX_AUDIO,
        "D/dialogue.ass": 256 * 1024, "D/dialogue.vtt": 256 * 1024,
        "synthetic-inputs/reference.wav": anime.MAX_AUDIO, "synthetic-inputs/primary.wav": anime.MAX_AUDIO,
        "synthetic-inputs/secondary.wav": anime.MAX_AUDIO,
    }
    signatures = evidence["sha256"]
    io.require(type(signatures) is dict and signatures.keys() == caps.keys(), "g18_invalid_audio_evidence")
    found = {p: inputs.get("muse/" + p, cap) for p, cap in caps.items()}
    io.require(all(io.sha(signatures[k]) and io.digest(data) == signatures[k] for k, data in found.items()),
               "g18_audio_evidence_drift")
    timing = verify_timing(found[C_FILE])
    doc, symbols = found[D_FILE], {}
    voices, wav, ass, vtt = anime._dialogue(doc)
    io.require((wav, ass, vtt) == ("mixed_master.wav", "dialogue.ass", "dialogue.vtt") and
               set(voices) == {"iris", "twin"} and all(len(v) == FRAMES for v in voices.values()),
               "g18_bad_dialogue_clock")
    for k in (wav, ass, vtt):
        symbols[k] = found["D/" + k]
    io.require(anime._audio(symbols[wav], expected_bits=16) == (RATE, 2, FRAMES, 12*RATE), "g18_bad_dialogue_clock")
    info = io.json_object(doc, 192 * 1024, "g18_invalid_d")
    io.require(_real(evidence["bpm_error"], 0, 1.0) and _real(evidence["max_cut_error_ms"], 0, 50)
               and _real(evidence["duck_plateau_db"], -9, -6)
               and _real(evidence["integrated_lufs"], -15, -13)
               and _real(evidence["true_peak_dbtp"], -100, -1)
               and info["integrated_lufs"] == evidence["integrated_lufs"]
               and info["true_peak_dbtp"] == evidence["true_peak_dbtp"], "g18_audio_threshold")
    windows = io.record(evidence["speech_windows_24fps"], "iris twin", "g18_bad_speech_windows")
    io.require(windows == {"iris": [[8, 22], [108, 139]], "twin": [[28, 43], [205, 232]]},
               "g18_bad_speech_windows")
    active = {key: sum(v != "closed" for v in values) for key, values in voices.items()}
    io.require(evidence["active_frames"] == active and all(active.values()) and all(
        a == "closed" or b == "closed" for a, b in zip(voices["iris"], voices["twin"], strict=True)
    ), "g18_speaker_clock")
    return timing, doc, voices, symbols, info


def _check_poses(shot, voice):
    io.require(shot.size == (WIDTH, HEIGHT) and shot.frame_count == FRAMES, "g18_picture_clock")
    opened = set()
    largest_hold_error = 0
    for i in range(FRAMES):
        pose, = shot.pose(i)
        expected = i & ~1
        io.require(pose.character_id == ACTOR and pose.source_frame == expected and pose.mouth == voice[expected],
                   "g18_pose_clock")
        if i % 2:
            io.require(shot.pose(i-1) == (pose,), "g18_pose_hold_broken")
        opened.add(pose.mouth)
        if pose.mouth != voice[i]:
            io.require(i % 2 == 1 and pose.mouth == voice[i-1], "g18_pose_clock")
            largest_hold_error = 1
    io.require(opened == set(anime.MOUTHS), "g18_no_three_state_voice")
    return largest_hold_error


def collect(reader, approved):
    captured = ApprovedInputs(reader, approved)
    projected = plates()  # No replacement plate or handwritten screen corners.
    for name, data in projected.items():
        io.require(captured.get("flow/" + name, anime.MAX_PNG) == data, "g18_stage_bytes_changed")
    camera_extent, pin = anime.pin_from_stage(projected["screen_quads.json"], "blackboard", SCREEN_TEXT)
    io.require(camera_extent == (WIDTH, HEIGHT), "g18_bad_stage_canvas")
    x0, y0 = pin.quad_xy[0]
    x1, y1 = pin.quad_xy[1]
    # A visibly skewed perspective is required, not an axis-aligned fake panel.
    io.require(abs(y1-y0) > 1 and x1-x0 >= 100, "g18_flat_stage_quad")
    actor, style, pixels, bg, fg, blend = _photos(captured, projected)
    timing, dialogue, voices, audio, dynamics = _dialogue_tree(captured)
    io.require(pixels.keys().isdisjoint(audio), "g18_alias")
    # Foreground PNG is preserved as a source photograph. The PSD retains its
    # screen blend; Flow's photographic pipeline uses alpha foreground and its
    # independent, background-dependent Light-Wrap for the actor.
    shot = anime.prepare_shot(actor, dialogue, pixels | audio, background_png=bg, foreground_png=fg, pin=pin,
                              style_profile=style, camera=anime.CameraMove((-32., -5.), (34., 7.)),
                              size=(WIDTH, HEIGHT))
    potential_delay = _check_poses(shot, voices[ACTOR])
    captured.close_set()
    report = {"schema_version": "1.0", "cut_id": CUT, "synthetic": True, "technical_status": "input_audit_pass",
              "input_receipt_sha256": captured.receipt_sha256, "upstream": captured.sources,
              "captures_sha256": captured.used, "bpm": timing["bpm"], "picture_frames": FRAMES,
              "fps": FPS, "pcm_sample_rate_hz": RATE, "pcm_sample_frames": shot.samples,
              "integrated_lufs_reported_by_muse": dynamics["integrated_lufs"],
              "true_peak_dbtp_reported_by_muse": dynamics["true_peak_dbtp"],
              "max_pose_transition_hold_frames": potential_delay,
              "psd_foreground_blend": blend["FG_LightWrap"], "flow_foreground_operator": "alpha_plate",
              "audio_visual_review": {name: MEASURE for name in ("first_complete_pass", "second_complete_pass",
                   "mouth_sync", "light_wrap", "blackboard_readability_two_seconds", "ducking_pop", "parallax_motion")},
              "sealed": False}
    return shot, report


def parser():
    command = argparse.ArgumentParser(description="G18 private owner-only cross-artifact CLI")
    sub = command.add_subparsers(dest="action", required=True)
    plates_cmd = sub.add_parser("plates", help="Create actual Flow guides and RGBA art plates for the Comfy CLI")
    plates_cmd.add_argument("--out", required=True, metavar="NEW_ABSOLUTE_DIR")
    for name in ("audit", "render"):
        run = sub.add_parser(name)
        run.add_argument("--inputs", required=True, metavar="ABSOLUTE_ARTIFACT_ROOT")
        run.add_argument("--receipt-sha256", required=True, metavar="APPROVED_SHA256")
        if name == "render":
            run.add_argument("--out", required=True, metavar="NEW_ABSOLUTE_DIR")
    return command


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        io.platform()
        if args.action == "plates":
            io.preview_output(args.out)
            guides = plates()
            io.publish(args.out, guides)
            print(stable({"status": "plates_published", "sha256": {k: io.digest(v) for k, v in guides.items()}}).decode(),
                  end="")
            return 0
        if args.action == "render":
            io.preview_output(args.out, args.inputs)
        with io.pin_inputs(args.inputs) as source:
            shot, report = collect(source, args.receipt_sha256)
            if args.action == "render":
                media = anime.render_anime(shot)
                io.require(media.sha256 == sha256(media.data).hexdigest() and
                           (media.width, media.height, media.fps, media.frame_count) == (WIDTH, HEIGHT, FPS, FRAMES),
                           "g18_render_clock", 4)
                products = {CUT + ".mp4": media.data, "dialogue.ass": shot.subtitles_ass,
                            "dialogue.vtt": shot.subtitles_vtt}
                report.update(technical_status="render_mux_probe_pass", source_rgb_sha256=media.source_rgb_sha256,
                              products_sha256={k: io.digest(v) for k, v in products.items()})
                io.publish(args.out, products | {"g18_cut_evidence.json": stable(report)},
                           inputs=args.inputs, verify=source.recheck)
            print(stable(report).decode(), end="")
            return 0
    except io.EvidenceError as exc:
        print(exc.code, file=sys.stderr)
        return exc.status
    except PvInputError as exc:
        code = str(exc)
        print(code if code.isascii() and code.replace("_", "").isalnum() else "g18_inputs_rejected", file=sys.stderr)
        return 4 if code.startswith("anime_") and args.action == "render" else 3
    except stage.StageError:
        print("g18_stage_failed", file=sys.stderr)
        return 4
    except OSError:
        print("g18_local_io", file=sys.stderr)
        return 6


if __name__ == "__main__":
    raise SystemExit(main())
