"""Deterministic CPU hard-surface stage guides; no imported assets or Blender runtime.

World coordinates in metres, right-handed +Z up. Image coordinates use a
top-left origin and pixel centers at half-integers. The depth PNG is 16-bit:
0 means no surface; codes 1..65535 increase linearly from camera near to far.
All operations are in memory; owner-project publication is a separate boundary.
"""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
import json
import math
import re

import numpy as np
from PIL import Image

WIDTH, HEIGHT = 1280, 720
_MAX_BOXES, _MAX_SCREENS = 48, 12
_MAX_RASTER_WORK = 42_000_000
_ID = re.compile(r"[a-z][a-z0-9_]{0,47}", re.ASCII)
_AXIS_CODE = "W_AXIS_180_CROSSED"
_EPS = 1e-9


class StageError(ValueError):
    """An unsupported stage, camera, or projection budget."""


@dataclass(frozen=True, slots=True)
class Camera:
    position: tuple[float, float, float]
    target: tuple[float, float, float]
    up: tuple[float, float, float] = (0., 0., 1.)
    vertical_fov_deg: float = 45.
    near: float = .05
    far: float = 80.


@dataclass(frozen=True, slots=True)
class StageRender:
    depth_png: bytes
    lineart_png: bytes
    screen_quads: dict

    def artifacts(self) -> dict[str, bytes]:
        return {
            "stage_depth.png": self.depth_png,
            "stage_lineart.png": self.lineart_png,
            "screen_quads.json": (json.dumps(self.screen_quads, ensure_ascii=True,
                                            allow_nan=False, indent=2) + "\n").encode("ascii"),
        }


def _num(value, low, high):
    if type(value) not in (int, float) or not low <= value <= high or not math.isfinite(value):
        raise StageError("stage_number_out_of_range")
    return float(value)


def _xyz(value):
    if type(value) not in (tuple, list) or len(value) != 3:
        raise StageError("stage_xyz_required")
    return np.array([_num(n, -500, 500) for n in value], dtype=np.float64)


def _keys(value, fields):
    if type(value) is not dict or value.keys() != fields:
        raise StageError("stage_unrecognized_fields_or_assets")


def _id(value):
    if type(value) is not str or _ID.fullmatch(value) is None:
        raise StageError("stage_invalid_surface_identifier")
    return value


def _norm(vec):
    n = float(np.linalg.norm(vec))
    if n < 1e-6:
        raise StageError("stage_degenerate_vector")
    return vec / n


def _basis(camera):
    if type(camera) is not Camera:
        raise StageError("stage_camera_required")
    pos = _xyz(camera.position)
    forward = _norm(_xyz(camera.target) - pos)
    right = _norm(np.cross(forward, _norm(_xyz(camera.up))))
    up = np.cross(right, forward)
    near, far = _num(camera.near, .01, 200), _num(camera.far, .02, 2000)
    if far <= near:
        raise StageError("stage_invalid_clipping_range")
    tangent = math.tan(math.radians(_num(camera.vertical_fov_deg, 5, 150)) / 2)
    return pos, np.stack((right, up, forward)), near, far, tangent


_FACES = ((0, 1, 2, 3), (4, 7, 6, 5), (0, 4, 5, 1),
          (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 4, 0))
_EDGES = ((0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6),
          (6, 7), (7, 4), (0, 4), (1, 5), (2, 6), (3, 7))


def _geometry(stage):
    # Closed schema deliberately has no mesh, texture, path or extension fields.
    _keys(stage, {"schema_version", "boxes", "screens"})
    if stage["schema_version"] != "1.0":
        raise StageError("stage_unknown_version")
    boxes, screens = stage["boxes"], stage["screens"]
    if (type(boxes) is not list or type(screens) is not list
            or not 1 <= len(boxes) <= _MAX_BOXES or len(screens) > _MAX_SCREENS):
        raise StageError("stage_surface_budget")
    all_ids = set()
    box_geometry, screen_geometry = [], []
    for box in boxes:
        _keys(box, {"id", "min_xyz", "max_xyz"})
        name = _id(box["id"])
        if name in all_ids:
            raise StageError("stage_duplicate_surface_id")
        all_ids.add(name)
        a, b = _xyz(box["min_xyz"]), _xyz(box["max_xyz"])
        if np.any(b - a < .001):
            raise StageError("stage_box_must_have_positive_volume")
        x, y, z = a
        xx, yy, zz = b
        box_geometry.append((name, np.array(((x, y, z), (xx, y, z), (xx, yy, z), (x, yy, z),
                                              (x, y, zz), (xx, y, zz), (xx, yy, zz), (x, yy, zz)))))
    for screen in screens:
        _keys(screen, {"id", "top_left_xyz", "right_xyz", "down_xyz"})
        name = _id(screen["id"])
        if name in all_ids:
            raise StageError("stage_duplicate_surface_id")
        all_ids.add(name)
        tl, right, down = (_xyz(screen[key]) for key in ("top_left_xyz", "right_xyz", "down_xyz"))
        if abs(float(np.dot(_norm(right), _norm(down)))) > 1e-5:
            raise StageError("stage_screen_axes_must_be_orthogonal")
        corners = np.array((tl, tl + right, tl + right + down, tl + down))
        if np.any(np.abs(corners) > 500):
            raise StageError("stage_screen_out_of_bounds")
        screen_geometry.append((name, corners))
    return box_geometry, screen_geometry


def stage_preset(name):
    """Independent, original geometric stages with one world-plane blackboard/phone."""
    if name == "clubroom":
        raw = [
            ("floor", (-4.5, -2, -.12), (4.5, 6, 0)),
            ("back_wall", (-4.5, 5.3, 0), (4.5, 5.45, 3.2)),
            ("side_wall", (-4.6, -2, 0), (-4.5, 5.45, 3.2)),
            ("chalkboard_frame", (-2.15, 5.17, 1.18), (2.15, 5.28, 2.68)),
            ("board_shelf", (-2.14, 5.05, 1.17), (2.14, 5.28, 1.23)),
            ("desk_top", (-.95, 2.1, .76), (.73, 3.02, .83)),
        ]
        raw.extend((f"desk_leg_{i}", (x, y, 0), (x+.08, y+.08, .76))
                   for i, (x, y) in enumerate(((-.85, 2.19), (.57, 2.19), (-.85, 2.85), (.57, 2.85))))
        screen = ("blackboard", (-2.06, 5.166, 2.60), (4.12, 0, 0), (0, 0, -1.30))
    elif name == "diner_booth":
        raw = [
            ("floor", (-4, -2, -.15), (4, 6, 0)), ("back_wall", (-4, 5.8, 0), (4, 6, 3)),
            ("left_seat", (-2.2, .5, 0), (-1.2, 3.1, .52)),
            ("left_back", (-2.25, .5, .51), (-2.05, 3.1, 1.26)),
            ("right_seat", (1.2, .5, 0), (2.2, 3.1, .52)),
            ("right_back", (2.05, .5, .51), (2.25, 3.1, 1.26)),
            ("table", (-.96, 1.0, .82), (.96, 3.0, .92)),
            ("pedestal", (-.14, 1.86, 0), (.14, 2.14, .82)),
            ("phone_mount", (-.30, 1.90, .92), (.15, 1.99, 1.62)),
        ]
        screen = ("phone", (-.26, 1.896, 1.57), (.37, 0, 0), (0, 0, -.59))
    elif name == "seaside_platform":
        raw = [
            ("platform", (-5, -2, -.2), (5, 6, 0)),
            ("roof", (-4, .4, 2.75), (4, 5.8, 2.92)),
            ("pillar_left", (-3.6, 4.8, 0), (-3.38, 5.03, 2.75)),
            ("pillar_right", (3.38, 4.8, 0), (3.60, 5.03, 2.75)),
            ("bench_seat", (-1.3, 3.9, .4), (1.3, 4.45, .52)),
            ("bench_left_leg", (-1.18, 4, 0), (-1.04, 4.33, .4)),
            ("bench_right_leg", (1.04, 4, 0), (1.18, 4.33, .4)),
            ("sign_mount", (-1.50, 4.8, 1.90), (1.50, 4.95, 2.5)),
        ]
        screen = ("platform_sign", (-1.45, 4.796, 2.46), (2.90, 0, 0), (0, 0, -.53))
    else:
        raise StageError("stage_unknown_preset")
    name, tl, right, down = screen
    return {"schema_version": "1.0",
            "boxes": [{"id": n, "min_xyz": a, "max_xyz": b} for n, a, b in raw],
            "screens": [{"id": name, "top_left_xyz": tl, "right_xyz": right, "down_xyz": down}]}


def axis_warning(actor_a, actor_b, prior_camera, current_camera, *, deadband_m=.025):
    """Compare positions on opposite sides of the ordered A-to-B floor axis.

    Inputs are XYZ points in the same world coordinate system. A view within
    the deadband is neutral (a deliberate on-axis transition is not a flip).
    Elevation does not affect the classification; equality isn't a crossing.
    """
    a, b, p, q = map(_xyz, (actor_a, actor_b, prior_camera, current_camera))
    ux, uy = _norm((b-a)[:2])
    margin = _num(deadband_m, 0, 10)

    def distance(pos):
        x, y = (pos-a)[:2]
        return float(ux*y - uy*x)

    prev, now = distance(p), distance(q)
    if abs(prev) > margin and abs(now) > margin and (prev < 0) != (now < 0):
        return _AXIS_CODE
    return None


def _frustum(near, far, tangent):
    aspect = WIDTH / HEIGHT
    return [(np.array(n), k) for n, k in (
        ((0., 0., 1.), -near), ((0., 0., -1.), far), ((1., 0., aspect*tangent), 0),
        ((-1., 0., aspect*tangent), 0), ((0., 1., tangent), 0), ((0., -1., tangent), 0))]


def _clip_polygon(polygon, planes):
    poly = list(polygon)
    for n, k in planes:
        if not poly:
            break
        out, a = [], poly[-1]
        da = float(a@n + k)
        for b in poly:
            db = float(b@n + k)
            if (da < 0) != (db < 0):
                out.append(a + da / (da-db) * (b-a))
            if db >= 0:
                out.append(b)
            a, da = b, db
        poly = out
    return poly


def _clip_edge(a, b, planes):
    first, last = 0., 1.
    for n, k in planes:
        da, db = float(a@n+k), float(b@n+k)
        if da < 0 and db < 0:
            return None
        if da < 0:
            first = max(first, da / (da-db))
        elif db < 0:
            last = min(last, da / (da-db))
        if first > last:
            return None
    return a + first*(b-a), a + last*(b-a)


def _project(xyz, focal):
    xyz = np.asarray(xyz)
    inv = 1 / xyz[..., 2]
    return np.stack((WIDTH/2 + focal*xyz[..., 0]*inv,
                     HEIGHT/2 - focal*xyz[..., 1]*inv, inv), axis=-1)


def _orient(a, b, x, y):
    return (b[0]-a[0]) * (y-a[1]) - (b[1]-a[1]) * (x-a[0])


def _tri_points(a, b, c, budget):
    signed = _orient(a, b, c[0], c[1])
    if abs(signed) < 1e-8:
        return None
    if signed < 0:
        b, c, signed = c, b, -signed
    x0 = max(0, int(math.ceil(min(a[0], b[0], c[0])-.5)))
    x1 = min(WIDTH-1, int(math.floor(max(a[0], b[0], c[0])-.5)))
    y0 = max(0, int(math.ceil(min(a[1], b[1], c[1])-.5)))
    y1 = min(HEIGHT-1, int(math.floor(max(a[1], b[1], c[1])-.5)))
    if x0 > x1 or y0 > y1:
        return None
    budget[0] += (x1-x0+1)*(y1-y0+1)
    if budget[0] > _MAX_RASTER_WORK:
        raise StageError("stage_projection_work_budget")
    xx, yy = np.arange(x0, x1+1)[None, :] + .5, np.arange(y0, y1+1)[:, None] + .5
    u = _orient(b, c, xx, yy)
    v = _orient(c, a, xx, yy)
    w = _orient(a, b, xx, yy)
    ok = (u >= -_EPS) & (v >= -_EPS) & (w >= -_EPS)
    iy, ix = np.nonzero(ok)
    inv = ((u[iy, ix]*a[2]+v[iy, ix]*b[2]+w[iy, ix]*c[2]) / signed).astype(np.float32)
    return iy+y0, ix+x0, inv


def _poly_points(poly, budget):
    for i in range(1, len(poly)-1):
        samples = _tri_points(poly[0], poly[i], poly[i+1], budget)
        if samples is not None:
            yield samples


def _draw_visible_edges(lines, inverse, edge_pairs, focal, planes):
    for a, b in edge_pairs:
        clipped = _clip_edge(a, b, planes)
        if clipped is None:
            continue
        p, q = _project(clipped, focal)
        count = max(1, int(math.ceil(np.linalg.norm(q[:2]-p[:2])*2)))
        line = p + np.linspace(0., 1., count+1)[:, None]*(q-p)
        # Rounding to the nearest pixel center; screen boundary itself is outside.
        xs = np.clip(np.floor(line[:, 0]).astype(int), 0, WIDTH-1)
        ys = np.clip(np.floor(line[:, 1]).astype(int), 0, HEIGHT-1)
        values = inverse[ys, xs]
        # Allow subpixel depth slope at shared edges, not a world-space offset.
        visible = line[:, 2] >= values * .996 - 1e-7
        lines[ys[visible], xs[visible]] = 0


def _png(array):
    out = BytesIO()
    Image.fromarray(array).save(out, format="PNG", compress_level=6)
    return out.getvalue()


def render_stage(stage, camera) -> StageRender:
    """Rasterize box faces/screens with near/far and side clipping, no hidden wireframe."""
    boxes, screens = _geometry(stage)
    pos, basis, near, far, tangent = _basis(camera)
    planes, focal = _frustum(near, far, tangent), HEIGHT/(2*tangent)
    inverse = np.zeros((HEIGHT, WIDTH), np.float32)
    owner = np.zeros((HEIGHT, WIDTH), np.uint8)
    lines = np.full((HEIGHT, WIDTH), 255, np.uint8)
    budget, edge_pairs, candidates = [0], [], []

    for _, world in boxes:
        pts = (world-pos) @ basis.T
        for indices in _FACES:
            face = _clip_polygon(pts[list(indices)], planes)
            if len(face) >= 3:
                for rows, cols, values in _poly_points(_project(face, focal), budget):
                    inverse[rows, cols] = np.maximum(values, inverse[rows, cols])
        edge_pairs.extend((pts[i], pts[j]) for i, j in _EDGES)

    for index, (name, world) in enumerate(screens, start=1):
        pts = (world-pos) @ basis.T
        face = _clip_polygon(pts, planes)
        if len(face) < 3:
            continue
        for rows, cols, values in _poly_points(_project(face, focal), budget):
            hit = values > inverse[rows, cols]
            rows, cols = rows[hit], cols[hit]
            inverse[rows, cols] = values[hit]
            owner[rows, cols] = index
        edge_pairs.extend((pts[i], pts[(i+1)%4]) for i in range(4))
        facing = float(np.dot(np.cross(world[3]-world[0], world[1]-world[0]), pos-world[0])) > _EPS
        if facing and all(np.all(pts@n+k > 1e-8) for n, k in planes):
            quad = _project(pts, focal)
            if (min(float(np.linalg.norm(quad[i,:2]-quad[(i+1)%4,:2])) for i in range(4)) >= 2
                    and abs(_orient(quad[0], quad[1], quad[2,0], quad[2,1])) >= 8):
                candidates.append((index, name, quad))

    quads = []
    for index, name, quad in candidates:
        footprints = list(_poly_points(quad, budget))
        # Don't paint a corner pin in front of a foreground set element.
        if footprints and all(np.all(owner[rows, cols] == index) for rows, cols, _ in footprints):
            quads.append({"id": name, "points_xy": [[round(float(x), 4), round(float(y), 4)]
                                                    for x, y in quad[:, :2]]})
    _draw_visible_edges(lines, inverse, edge_pairs, focal, planes)
    present = inverse > 0
    depths = np.zeros((HEIGHT, WIDTH), dtype=np.uint16)
    depths[present] = (1 + np.rint(np.clip((1/inverse[present]-near)/(far-near), 0, 1)*65534)).astype(np.uint16)
    return StageRender(_png(depths.astype("<u2")), _png(lines),
                       {"schema_version": "1.0", "canvas_size": [WIDTH, HEIGHT], "quads": quads})


def blender_script(stage, camera) -> str:
    """Return an optional editable Blender script; never invoke it or load a mesh."""
    boxes, screens = _geometry(stage)
    pos, basis, near, far, tangent = _basis(camera)
    surfaces = [(name, world.tolist(), tuple(face[::-1] for face in _FACES)) for name, world in boxes]
    surfaces.extend((name, world.tolist(), ((0, 3, 2, 1),)) for name, world in screens)
    right, up, forward = basis
    matrix = [(*map(float, row), float(t)) for row, t in zip(np.column_stack((right, up, -forward)), pos)]
    matrix.append((0., 0., 0., 1.))
    return (
        "# Generated hard-surface stage. Run explicitly in Blender's scripting UI.\n"
        "# This script creates a new scene; it does not clear existing user scenes.\n"
        "import bpy\nfrom mathutils import Matrix\n"
        "scene = bpy.data.scenes.new('Flow Stage')\n"
        "if bpy.context.window is not None:\n    bpy.context.window.scene = scene\n"
        f"surfaces = {surfaces!r}\n"
        "for name, vertices, faces in surfaces:\n"
        "    mesh = bpy.data.meshes.new(name)\n"
        "    mesh.from_pydata(vertices, [], faces)\n"
        "    mesh.update()\n"
        "    scene.collection.objects.link(bpy.data.objects.new(name, mesh))\n"
        "camera_data = bpy.data.cameras.new('Flow Stage Camera')\n"
        "camera = bpy.data.objects.new('Flow Stage Camera', camera_data)\n"
        "scene.collection.objects.link(camera)\nscene.camera = camera\n"
        f"camera.matrix_world = Matrix({matrix!r})\n"
        "camera_data.sensor_fit = 'VERTICAL'\ncamera_data.sensor_height = 36.0\n"
        f"camera_data.lens = {18/tangent!r}\ncamera_data.clip_start = {near!r}\n"
        f"camera_data.clip_end = {far!r}\n"
        f"scene.render.resolution_x = {WIDTH}\nscene.render.resolution_y = {HEIGHT}\n"
        "scene.render.resolution_percentage = 100\n"
    )
