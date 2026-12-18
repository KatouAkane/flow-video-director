#!/usr/bin/env python3
"""Offline six-cut Bunko witness. Run only on the pinned runner's synthetic G18 files."""
import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import stat
import sys

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/bunko-illustrate/scripts"))
from bunko_core.novel_to_cuts import TIERS, canonical, compile_episode, read_clock
from bunko_core.puppet_pack import MAX_RENDER_PNG, ROLES, compile_assets, validate_manifest

SIZE = (1280, 720)
MANIFEST = "character_puppet_pack.json"
BODY = "puppet/body.png"
LAYER_REFS = {k: {s: f"puppet/{k.split('_')[0]}_{s}.png" for s in states} for k, states in ROLES.items()}
HEIGHTS = {"iris": 156, "twin": 174}
CAST = (("iris", "twin"), ("iris", "twin"), ("iris",), ("twin",), ("iris",), ("iris", "twin"))
MARKS = {"crown": [619, 48], "shoulder": [631, 300], "feet": [640, 684]}
STARTS = tuple(range(0, 288, 48))


def require(ok, why):
    if not ok:
        raise ValueError(why)


def read_file(path, limit):
    # The harness owns the physical source tree; this is not for concurrent untrusted writers.
    absolute = path.absolute()
    info = absolute.lstat()
    require(absolute == absolute.resolve(strict=True) and stat.S_ISREG(info.st_mode)
            and not getattr(info, "st_file_attributes", 0) & 0x400 and 0 < info.st_size <= limit,
            "expected a bounded physical synthetic fixture file")
    with absolute.open("rb") as stream:
        raw = stream.read(limit + 1)
    require(len(raw) == info.st_size, "fixture byte length changed")
    return raw


def strict_json(raw):
    def unique(pairs):
        out = dict(pairs)
        require(len(out) == len(pairs), "duplicate fixture JSON key")
        return out
    return json.loads(raw, object_pairs_hook=unique)


def rgba(raw):
    with Image.open(BytesIO(raw), formats=("PNG",)) as im:
        return im.copy()


def encode(image):
    out = BytesIO()
    image.save(out, format="PNG", compress_level=6)
    return out.getvalue()


def digest(raw):
    return sha256(raw).hexdigest()


def puppet(role, source):
    doc = {"schema_version": "1.0", "character_id": role, "canvas_size": list(SIZE),
           "height_cm": HEIGHTS[role], "head_pivot_xy": [631, 174], "eye_roi": [565, 174, 694, 213],
           "mouth_roi": [595, 234, 667, 273], "body_base_rgba": BODY, **LAYER_REFS}
    # Extend the G18 waist-up sprite with explicitly drawn synthetic trouser legs
    # and feet. Reframe its actual crown/shoulder rather than invent off-canvas feet.
    art = Image.new("RGBA", SIZE)
    brush = ImageDraw.Draw(art)
    shade = (44, 48, 68, 255) if role == "iris" else (62, 48, 84, 255)
    for poly in (((519, 472), (638, 493), (622, 665), (561, 665)),
                 ((639, 493), (762, 472), (724, 665), (653, 665))):
        brush.polygon(poly, fill=shade)
    brush.polygon(((560, 652), (622, 652), (625, 684), (544, 684), (544, 672)), fill=(31, 25, 43, 255))
    brush.polygon(((653, 652), (725, 652), (740, 672), (740, 684), (650, 684)), fill=(31, 25, 43, 255))
    top = rgba(source[BODY]).crop((200, 108, 592, 720)).resize((294, 459), Image.Resampling.NEAREST)
    if role == "twin":
        r, g, b, a = top.split()
        top = Image.merge("RGBA", (r.point(lambda v: min(255, v + 18)), g,
                                  b.point(lambda v: min(255, v + 29)), a))
    art.alpha_composite(top, (493, 45))
    layers = {BODY: encode(art)}
    for key, box in (("eye_layers", doc["eye_roi"]), ("mouth_layers", doc["mouth_roi"])):
        size = (box[2] - box[0], box[3] - box[1])
        for ref in LAYER_REFS[key].values():
            layers[ref] = encode(rgba(source[ref]).resize(size, Image.Resampling.NEAREST))
    layers = compile_assets(doc, layers)
    manifest = canonical(doc)
    components = {"manifest": digest(manifest), "body": digest(layers[BODY])}
    for key, refs in LAYER_REFS.items():
        components[key] = {state: digest(layers[ref]) for state, ref in refs.items()}
    bundle = digest(json.dumps(components, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    return {"puppet": doc, "landmarks": MARKS, "body_sha256": components["body"],
            "visual_bundle_sha256": bundle}, {MANIFEST: manifest, **layers}, components


def produce(source_b, timing_path, flow_revision):
    require(source_b.name == MANIFEST and re.fullmatch(r"[0-9a-f]{40}", flow_revision) is not None,
            "expected canonical G18 B basename and exact Flow revision")
    base = validate_manifest(strict_json(read_file(source_b, 16_384)))
    require((base["character_id"], base["canvas_size"], base["body_base_rgba"], base["eye_roi"], base["mouth_roi"])
            == ("iris", list(SIZE), BODY, [296, 280, 468, 332], [336, 360, 432, 412])
            and all(base[k] == LAYER_REFS[k] for k in ROLES), "expected the G18 synthetic Iris source shape")
    names = [BODY, *(r for refs in LAYER_REFS.values() for r in refs.values())]
    source = compile_assets(base, {r: read_file(source_b.parent / r, MAX_RENDER_PNG) for r in names})
    raw_c = read_file(timing_path, 64 * 1024)
    timing = strict_json(raw_c)
    clock = read_clock(timing)
    require(clock.frames == 288 and clock.recommended == STARTS, "G23 requires exact 12 s, six-cut MuseWish C")
    roster, files, roles = {}, {}, {}
    for role, height in HEIGHTS.items():
        record, exact, comp = puppet(role, source)
        roster[role] = record
        files.update({f"roles/{role}/{path}": blob for path, blob in exact.items()})
        roles[role] = {"height_cm": height, "landmarks": MARKS, "components": comp,
                       "visual_bundle_sha256": record["visual_bundle_sha256"]}
    require(roles["iris"]["visual_bundle_sha256"] != roles["twin"]["visual_bundle_sha256"]
            and roles["iris"]["components"]["body"] != roles["twin"]["components"]["body"],
            "the two roles must bind independent visuals")
    script = {"schema_version": "1.0", "episode_id": "g23_six_cut",
              "engine_revision": digest(flow_revision.encode("ascii")), "canvas_size": list(SIZE),
              "cast": roster, "scenes": [
                  {"scene_id": f"scene_{i}", "units": [
                      {"unit_id": f"unit_{i}", "kind": "paragraph", "text": f"Synthetic story cut {i}.",
                       "roles": list(cast), "framing": "FS", "motion": "dialogue" if i <= 4 else "action"}]}
                  for i, cast in enumerate(CAST, 1)]}
    doc = compile_episode(script, timing, 6)
    expected_tiers = [TIERS[0]] * 4 + [TIERS[1], TIERS[2]]
    for i, cut in enumerate(doc["cuts"]):
        require((cut["cut_id"], cut["duration_frames"], cut["recipe"]["start_frame"], cut["tier"])
                == (f"cut_{i+1:04d}", 48, STARTS[i], expected_tiers[i])
                and cut["assets"] == {r: roles[r]["visual_bundle_sha256"] for r in CAST[i]}
                and set(cut["recipe"]["anchors"]) == set(CAST[i]), "G19 output disagrees with the six-cut contract")
    universe = canonical(doc)
    receipt = {"schema_version": "1.0", "timing_sha256": digest(raw_c),
               "universe_sha256": digest(universe), "roles": roles}
    return {**files, "universe.json": universe, "bunko_receipt.json": canonical(receipt)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source-b", type=Path, required=True)
    p.add_argument("--timing", type=Path, required=True)
    p.add_argument("--flow-revision", required=True)
    p.add_argument("--out", type=Path, required=True, help="New directory within the runner's private workspace")
    args = p.parse_args()
    try:
        files = produce(args.source_b, args.timing, args.flow_revision)
        parent = args.out.parent.absolute()
        require(parent == parent.resolve(strict=True) and parent.is_dir(), "expected a physical output parent")
        root = args.out.absolute()
        root.mkdir(mode=0o700)  # Fail if destination already exists; receipt is emitted last.
        for rel, blob in files.items():
            target = root / rel
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with target.open("xb") as stream:
                stream.write(blob)
    except (OSError, ValueError) as e:
        p.exit(2, f"Bunko synthetic G23 witness: {e}\n")
    print(files["bunko_receipt.json"].decode("utf-8"), end="")


if __name__ == "__main__":
    main()
