"""Z-up camera paths shared between the local projector and headless Blender."""
import inspect
import itertools
import json
import os
import re
import struct
import subprocess
import uuid
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .fast_assembler import readonly_input, resolve_tool
from .quote_gate import NATIVE_720P_SIZES, atomic_save_image, atomic_write_text, output_path


def trajectory(rig, count):
    # yaw, pitch, radius. The focal angle is fixed unless a zoom is requested.
    defaults = {
        "orbit": ((-45, 12, 6), (45, 12, 6)),
        "dolly_in": ((0, 8, 9), (0, 8, 4)),
        "crane_arc": ((-35, 5, 5), (40, 55, 8)),
        "turntable_macro": ((0, 18, 3.6), (360, 18, 3.6)),
        "fpv_track": ((-55, 24, 8), (25, 3, 3.8)),
    }
    ends = []
    for tag, (yaw, pitch, radius) in zip(("start", "end"), defaults[rig["preset"]]):
        ends.append([rig.get(f"yaw_{tag}_deg", yaw), rig.get(f"pitch_{tag}_deg", pitch),
                     rig.get(f"distance_{tag}", radius), rig.get(f"fov_{tag}_deg", rig.get("fov_deg", 35))])
    u = np.linspace(0, 1, count)[:, None]
    return ends[0] + u*u*(3-2*u)*np.subtract(*ends[::-1])


def pose(yaw, pitch, distance, fov):
    a, b = np.radians([yaw, pitch])
    right = np.array([np.cos(a), np.sin(a), 0])
    back = np.array([np.sin(a)*np.cos(b), -np.cos(a)*np.cos(b), np.sin(b)])
    return distance*back, np.stack([right, np.cross(back, right), back])


def projection(params, width, height):
    center, axes = pose(*params)
    rotation = np.diag([1, -1, -1]) @ axes
    focal = width / (2*np.tan(np.radians(params[3])/2))
    k = np.array([[focal, 0, width/2], [0, focal, height/2], [0, 0, 1]])
    return k @ np.column_stack((rotation, -rotation @ center))


def glb_bounds(path):
    with open(path, "rb") as file:
        magic, version, total, length, kind = struct.unpack("<4sIII4s", file.read(20))
        if (magic != b"glTF" or version != 2 or kind != b"JSON"
                or length > min(32 << 20, total-20)):
            raise ValueError("Invalid GLB 2 JSON chunk")
        doc = json.loads(file.read(length))
    bounds = []
    for mesh in doc["meshes"]:
        for primitive in mesh["primitives"]:
            position = doc["accessors"][primitive["attributes"]["POSITION"]]
            bounds.extend((position["min"], position["max"]))
    points = np.asarray(bounds, dtype=float)
    if points.ndim != 2 or points.shape[1] != 3 or not np.isfinite(points).all():
        raise ValueError("Invalid POSITION bounds")
    return points.min(0), points.max(0)


def ply_points(path):
    types = dict(char="b", uchar="B", short="h", ushort="H", int="i", uint="I", float="f",
                 double="d", int8="b", uint8="B", int16="h", uint16="H", int32="i",
                 uint32="I", float32="f", float64="d")
    with open(path, "rb") as file:
        if file.readline(128).strip() != b"ply":
            raise ValueError("Expected PLY")
        fmt = element = None
        count, fields = 0, []
        for _ in range(1024):
            parts = file.readline(4096).decode("ascii").split()
            if parts == ["end_header"]:
                break
            if parts[:1] == ["format"]:
                fmt = parts[1]
            if parts[:1] == ["element"]:
                element = parts[1]
                if not count and element != "vertex" and int(parts[2]):
                    raise ValueError("Expected vertices first")
                if element == "vertex":
                    count = int(parts[2])
            if element == "vertex" and parts[:1] == ["property"]:
                fields.append((parts[2], types[parts[1]]))
        else:
            raise ValueError("Invalid PLY header")
        if count <= 0 or fmt not in ("ascii", "binary_little_endian"):
            raise ValueError("Expected ASCII or little endian vertices")
        indices = [[k for k, _ in fields].index(k) for k in "xyz"]
        stride = (count+2499)//2500
        points = []
        if fmt == "binary_little_endian":
            record = struct.Struct("<"+"".join(t for _, t in fields))
            start = file.tell()
            for i in range(0, count, stride):
                file.seek(start+i*record.size)
                row = record.unpack(file.read(record.size))
                points.append([row[j] for j in indices])
        else:
            for i in range(count):
                line = file.readline(65536)
                if not line:
                    raise ValueError("Truncated vertices")
                if i % stride == 0:
                    row = line.split()
                    points.append([float(row[j]) for j in indices])
    points = np.array(points, dtype=float)
    if not np.isfinite(points).all():
        raise ValueError("Invalid PLY coordinates")
    return (points - (points.max(0)+points.min(0))/2) * (2/max(np.ptp(points, axis=0).max(), 1e-9))


# Block centers and full dimensions, in stage units.
BLOCKS = [((0, 0, -.91), (2.8, 2, .18)), ((0, 0, -.16), (1.5, 1.2, 1.32)),
          ((0, 0, .57), (1.92, 1.54, .14)), ((0, 0, .82), (.78, .78, .36))]
BLOCKS += [((x, y, -.16), (.12, .12, 1.32)) for x in (-.84, .84) for y in (-.68, .68)]


def geometry(rig, base, placeholder):
    segments, points, label = [], [], ""
    for i in np.arange(-6, 6.1, .5):
        segments.extend([((i, -6, -1), (i, 6, -1)), ((-6, i, -1), (6, i, -1))])
    theta = np.linspace(0, 2*np.pi, 73)
    ring = np.column_stack((1.84*np.cos(theta), 1.84*np.sin(theta), np.full_like(theta, -.99)))
    segments.extend(zip(ring, ring[1:]))
    background = len(segments)
    blocks = BLOCKS
    if rig["scene_source"] != "procedural_blockout":
        name = rig["asset_path"]
        path = readonly_input(Path(base).resolve(), name, [name], require_external=False)
        label = path.name
        if placeholder or not path.is_file():
            label += " / PLACEHOLDER"
            blocks = [((0, 0, 0), (1.6, 1.2, 2))]
        elif rig["scene_source"] == "glb_asset":
            lo, hi = glb_bounds(path)
            size = (hi-lo)[[0, 2, 1]]
            blocks = [((0, 0, 0), size*2/max(size.max(), 1e-9))]
        else:
            blocks, points = [], ply_points(path)
    for center, size in blocks:
        corners = center + np.array(list(itertools.product([-.5, .5], repeat=3)))*size
        segments.extend((corners[i], corners[i ^ bit]) for bit in (1, 2, 4)
                        for i in range(8) if not i & bit)
    return np.asarray(segments), background, np.asarray(points), label


def render_local_wireframe_preview(shot, out_mp4, *, fps=24, aspect_ratio="16:9",
                                   project_dir=".", preview_placeholder=False, keyframe_dir=None):
    rig = shot["camera_rig_3d"]
    width, height = NATIVE_720P_SIZES[aspect_ratio]
    count = max(2, round(shot["duration_sec"]*fps))
    dest = output_path(out_mp4)
    if dest.suffix.lower() != ".mp4":
        raise ValueError("Expected an MP4 output")
    folder = output_path(keyframe_dir or dest.parent)
    keys = dict(start=0, mid=count//2, end=count-1)
    paths = {k: output_path(folder/f"kf_{k}.png") for k in keys}
    if any(p.parent != folder for p in paths.values()):
        raise ValueError("Redirected keyframe")
    edges, background, cloud, label = geometry(rig, project_dir, preview_placeholder)
    font = ImageFont.load_default(size=16)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = output_path(dest.parent/f".fvd_{uuid.uuid4().hex}.mp4")
    command = [resolve_tool("ffmpeg"), "-v", "error", "-nostdin", "-n", "-f", "rawvideo",
               "-pix_fmt", "rgb24", "-video_size", f"{width}x{height}", "-framerate", str(fps),
               "-i", "pipe:0", "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", str(tmp)]
    try:
        with subprocess.Popen(command, stdin=subprocess.PIPE) as proc:
            with proc.stdin:
                for i, params in enumerate(trajectory(rig, count)):
                    matrix = projection(params, width, height)
                    frame = Image.new("RGB", (width, height), "#090f18")
                    draw = ImageDraw.Draw(frame)
                    lines = edges @ matrix[:, :3].T + matrix[:, 3]
                    # Clip endpoints in homogeneous space before dividing by z.
                    near = .04
                    for a, b in ((0, 1), (1, 0)):
                        mask = (lines[:, a, 2] < near) & (lines[:, b, 2] >= near)
                        delta = lines[mask, b]-lines[mask, a]
                        lines[mask, a] += delta*((near-lines[mask, a, 2:])/delta[:, 2:])
                    for j, line in enumerate(lines):
                        if line[:, 2].max() >= near:
                            xy = (line[:, :2]/line[:, 2:]).ravel().tolist()
                            draw.line(xy, "#293c52" if j < background else "#7ee8ff", 1 if j < background else 2)
                    if len(cloud):
                        xyz = cloud @ matrix[:, :3].T + matrix[:, 3]
                        for x, y, z in xyz[xyz[:, 2].argsort()[::-1]]:
                            if z > near:
                                c = int(220/(1+z/params[2]))
                                draw.ellipse((x/z-2, y/z-2, x/z+2, y/z+2), fill=(c, 2*c if c < 128 else 255, 245))
                    yaw, pitch, _, fov = params
                    focal = 18/np.tan(np.radians(fov)/2)
                    draw.text((22, 18), f"{rig['preset']}    {focal:.1f} mm    FOV {fov:.1f}    "
                              f"AZ {yaw:+.1f}    EL {pitch:+.1f}    {i+1:04}/{count}", "#ffbd56", font=font)
                    draw.text((22, height-40), label, "#d2ddea", font=font)
                    for k, index in keys.items():
                        if i == index:
                            atomic_save_image(frame, paths[k])
                    proc.stdin.write(frame.tobytes())
            if proc.wait():
                raise subprocess.CalledProcessError(proc.returncode, command)
        os.replace(tmp, output_path(dest))
    finally:
        tmp.unlink(missing_ok=True)
    return dict(path=str(dest), frames=count, keyframes={k: str(v) for k, v in paths.items()})


BLENDER = r'''
import bpy
from mathutils import Matrix, Vector

out = Path.cwd()
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.samples = 8
scene.render.resolution_x, scene.render.resolution_y = size
scene.render.resolution_percentage = 100
scene.render.fps = fps
scene.world = bpy.data.worlds.new("Studio")
scene.world.color = (.26, .28, .32)
clay = bpy.data.materials.new("Porcelain")
clay.diffuse_color = (.76, .76, .76, 1)
scene.view_layers[0].material_override = clay

if source == "glb_asset":
    bpy.ops.import_scene.gltf(filepath=str(asset))
    meshes = [o for o in scene.objects if o.type == "MESH"]
    bounds = np.array([tuple(o.matrix_world @ Vector(p)) for o in meshes for p in o.bound_box])
    center = (bounds.min(0)+bounds.max(0))/2
    scale = 2/max(np.ptp(bounds, axis=0).max(), 1e-9)
    for obj in list(scene.objects):
        obj.animation_data_clear()
        if not obj.parent:
            obj.matrix_world = Matrix.Scale(scale, 4) @ Matrix.Translation(Vector(-center)) @ obj.matrix_world
elif source == "ply_pointcloud":
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=1, radius=.018)
    prototype = bpy.context.object
    for i, xyz in enumerate(ply_points(asset)):
        instance = prototype if i == 0 else prototype.copy()
        if i:
            scene.collection.objects.link(instance)
        instance.location = xyz
else:
    for center, dimensions in blocks:
        bpy.ops.mesh.primitive_cube_add(location=center)
        bpy.context.object.dimensions = dimensions
bpy.ops.mesh.primitive_plane_add(size=80, location=(0, 0, -1.01))
bpy.ops.object.light_add(type="AREA", location=(-3, -4, 6))
light = bpy.context.object
light.data.energy, light.data.size = 900, 5
light.rotation_euler = (-light.location).to_track_quat("-Z", "Y").to_euler()
bpy.ops.object.camera_add()
cam = scene.camera = bpy.context.object
cam.data.sensor_fit = "HORIZONTAL"
cam.data.sensor_width = 36
cam.data.clip_start, cam.data.clip_end = .04, 2000
scene.view_layers[0].use_pass_z = True
scene.use_nodes = True
tree = scene.node_tree
tree.nodes.clear()
layers = tree.nodes.new("CompositorNodeRLayers")
composite = tree.nodes.new("CompositorNodeComposite")
tree.links.new(layers.outputs["Image"], composite.inputs[0])
depth = tree.nodes.new("CompositorNodeOutputFile")
depth.base_path = str(out)
depth.format.file_format = "OPEN_EXR"
depth.format.color_depth = "32"
tree.links.new(layers.outputs["Depth"], depth.inputs[0])


def save_map(name, values):
    image = bpy.data.images.new(name, width=size[0], height=size[1], float_buffer=True)
    image.colorspace_settings.name = "Non-Color"
    pixels = np.ones((*values.shape, 4), dtype=np.float32)
    pixels[:, :, :3] = values[:, :, None]
    image.pixels.foreach_set(pixels.ravel())
    image.filepath_raw = str(out/name)
    image.file_format = "PNG"
    image.save()
    bpy.data.images.remove(image)


def channels(key, path):
    image = bpy.data.images.load(str(path))
    z = np.array(image.pixels[:]).reshape(size[1], size[0], 4)[:, :, 0]
    bpy.data.images.remove(image)
    path.unlink()
    valid = z[np.isfinite(z) & (z < cam.data.clip_end)]
    lo, hi = (valid.min(), valid.max()) if valid.size else (0, 1)
    d = 1 - np.clip((z-lo)/max(hi-lo, 1e-6), 0, 1)
    save_map("depth_"+key+".png", d)
    a = np.pad(d, 1, mode="edge")
    def sobel(m):
        diff = m[:, 2:] - m[:, :-2]
        return diff[:-2] + 2*diff[1:-1] + diff[2:]
    edge = np.hypot(sobel(a), sobel(a.T).T)
    save_map("sobel_"+key+".png", edge/max(edge.max(), 1e-6))


with tempfile.TemporaryDirectory() as tmp:
    for i, params in enumerate(trajectory(rig, count)):
        scene.frame_set(i+1)
        center, axes = pose(*params)
        cam.matrix_world = Matrix.Translation(Vector(center)) @ Matrix(axes.T).to_4x4()
        cam.data.lens = 18/np.tan(np.radians(params[3])/2)
        keys = [k for k, n in zip(("start", "mid", "end"), (0, count//2, count-1)) if i == n]
        depth.mute = not keys
        depth.file_slots[0].path = "z_####"
        scene.render.image_settings.file_format = "PNG"
        scene.render.filepath = str(Path(tmp)/f"{i:06}.png")
        bpy.ops.render.render(write_still=True)
        for key in keys:
            shutil.copyfile(scene.render.filepath, out/f"kf_{key}.png")
        if keys:
            channels(keys[0], out/f"z_{i+1:04}.exr")
            for key in keys[1:]:
                for channel in ("depth", "sobel"):
                    shutil.copyfile(out/f"{channel}_{keys[0]}.png", out/f"{channel}_{key}.png")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-framerate", str(fps), "-i", str(Path(tmp)/"%06d.png"),
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", f"clay_{sid}_720p.mp4"], check=True)
'''


def compile_blender_rig_bundle(shot, out_dir, *, fps=24, aspect_ratio="16:9"):
    sid = shot["shot_id"]
    if shot["kind"] != "colab_3d_v2v_shot" or not re.fullmatch(r"[\w.-]+", sid) or sid in (".", ".."):
        raise ValueError("Invalid 3D shot")
    rig = shot["camera_rig_3d"].copy()
    asset = Path(rig.pop("asset_path", "")).name
    if rig["scene_source"] != "procedural_blockout" and Path(asset).suffix.lower() != (
            ".glb" if rig["scene_source"] == "glb_asset" else ".ply"):
        raise ValueError("Expected a GLB or PLY asset")
    data = dict(rig=rig, source=rig["scene_source"], sid=sid, fps=fps, blocks=BLOCKS,
                size=NATIVE_720P_SIZES[aspect_ratio], count=max(2, round(shot["duration_sec"]*fps)))
    code = ("import os, struct, shutil, subprocess, tempfile\nfrom pathlib import Path\nimport numpy as np\n"
            + "".join(f"{k} = {v!r}\n" for k, v in data.items())
            + f"asset = Path(os.environ.get('FLOW_INPUT', '.')) / {asset!r}\n"
            + "\n".join(inspect.getsource(fn) for fn in (pose, trajectory, ply_points)) + BLENDER)
    root = output_path(out_dir)
    path = output_path(root/f"blender_rig_{sid}.py")
    if path.parent != root:
        raise ValueError("Redirected Blender script")
    atomic_write_text(path, code)
    return dict(script=str(path), shot_id=sid, asset=asset, frames=data["count"])
