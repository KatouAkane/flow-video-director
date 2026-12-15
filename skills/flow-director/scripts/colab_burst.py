"""Compile an explicit argv job for a disposable Colab runtime."""
import json
import os
import re
from pathlib import Path, PureWindowsPath

if __package__:
    from .quote_gate import atomic_write_text, output_path
else:
    from quote_gate import atomic_write_text, output_path


def decide_compute_route(total_frames, estimated_vram_gb=2.2, requested_target="auto"):
    if requested_target != "auto":
        if requested_target not in {"local_5070", "colab_l4", "colab_a100"}:
            raise ValueError("Unknown compute target")
        target, reason = requested_target, "Explicit compute target"
    elif total_frames <= 300 and estimated_vram_gb <= 7.2:
        target, reason = "local_5070", "Local tiled upscale and NVENC avoid upload"
    elif estimated_vram_gb <= 21:
        target, reason = "colab_l4", "L4 fits the burst job"
    else:
        target, reason = "colab_a100", "VRAM estimate exceeds L4 budget"
    return dict(target=target, reason=reason)


RUNNER = '''def _load_colab_runtime():
    try:
        from google.colab import runtime as colab_runtime
        return colab_runtime
    except ImportError as exc:
        raise ImportError(
            "colab_runner.py requires Google Colab runtime (`google.colab.runtime`) "
            "to guarantee automatic GPU release via runtime.unassign(). "
            "Run this bundle inside Google Colab (e.g. google-colab-cli / colab-mcp) instead of bare local Python."
        ) from exc


runtime = _load_colab_runtime()

try:
    import json
    import os
    import subprocess
    from pathlib import Path

    manifest = json.loads(Path(__file__).with_name("job_manifest.json").read_text(encoding="utf-8"))
    for model in manifest.get("models", []):
        path = model["path"]
        if os.path.getsize(path) != model["expected_bytes"]:
            raise ValueError(f"Model cache size mismatch: {path}")
    subprocess.run(manifest["command"], check=True)
finally:
    runtime.unassign()
'''


def generate_colab_job_bundle(job_spec, out_dir):
    if not isinstance(job_spec, dict):
        raise ValueError("job_spec must be a JSON object")
    command = job_spec.get("command")
    if (not isinstance(command, list) or not command
            or not all(isinstance(arg, str) and "\x00" not in arg for arg in command)
            or not command[0].strip()):
        raise ValueError("job_spec.command must be a nonempty argv list with a non-empty executable")
    models = job_spec.get("models", [])
    if not isinstance(models, list):
        raise ValueError("job_spec.models must be a list")
    for idx, model in enumerate(models):
        if not isinstance(model, dict):
            raise ValueError(f"job_spec.models[{idx}] must be an object")
        mpath = model.get("path")
        mbytes = model.get("expected_bytes")
        if not isinstance(mpath, str) or not mpath.strip() or "\x00" in mpath:
            raise ValueError(f"job_spec.models[{idx}].path must be a non-empty string")
        if isinstance(mbytes, bool) or not isinstance(mbytes, int) or mbytes < 0:
            raise ValueError(f"job_spec.models[{idx}].expected_bytes must be a non-negative integer")
    dest = output_path(out_dir)
    runner = output_path(dest/"colab_runner.py")
    manifest = output_path(dest/"job_manifest.json")
    payload = json.dumps(job_spec, ensure_ascii=False, indent=2)
    dest.mkdir(parents=True, exist_ok=True)
    atomic_write_text(manifest, payload, encoding="utf-8")
    atomic_write_text(runner, RUNNER, encoding="utf-8")
    return dict(runner=str(runner), manifest=str(manifest))


_SHARED = ["models/clip/qwen3vl_4b_fp8_scaled.safetensors", "models/vae/qwen_image_vae.safetensors"]
_OFFLINE_PACKS = {
    "illustrious_xl_v20": ["models/checkpoints/Illustrious-XL-v2.0.safetensors"],
    "noobai_xl_v11": ["models/checkpoints/NoobAI-XL-v1.1.safetensors"],
    "animagine_xl_40": ["models/checkpoints/Animagine-XL-4.0-Opt.safetensors"],
    "juggernaut_xl_v11": ["models/checkpoints/Juggernaut-XL-v11.safetensors"],
    "realvis_xl_v50": ["models/checkpoints/RealVisXL_V5.0_fp16.safetensors"],
    "helloworld_xl_70": ["models/checkpoints/LEOSAM_HelloWorldXL_v7.0.safetensors"],
    "dreamshaper_xl_lightning": ["models/checkpoints/DreamShaperXL_Lightning.safetensors"],
    "krea2_turbo_nvfp4": ["models/unet/krea2_turbo_nvfp4.safetensors", *_SHARED],
    "krea2_turbo_gguf_q4km": ["models/unet/krea2_turbo_q4_k_m.gguf", *_SHARED],
    "krea2_turbo_fp8": ["models/unet/krea2_turbo_fp8_scaled.safetensors", *_SHARED],
    "qwen_image_fp8": ["models/unet/qwen_image_fp8_e4m3fn.safetensors", *_SHARED],
    "controlnet_union_sdxl_promax": ["models/controlnet/controlnet-union-sdxl-promax.safetensors"],
    "controlnet_union_krea_flux_fp8": ["models/controlnet/flux-krea-union-controlnet-fp8.safetensors"],
    "essential_upscale_vae_kit": ["models/upscale_models/4x-UltraSharp.safetensors",
                                  "models/upscale_models/4x-AnimeSharp.safetensors",
                                  "models/vae/sdxl_vae_fp16fix.safetensors"],
}


def _parse_scratch_packs(source):
    """Read literal artifact keys only. Never import or evaluate the TypeScript."""
    declaration = re.search(r"\bconst\s+RAW_PACKS\b[^=;]*=\s*\[", source)
    if not declaration:
        raise ValueError("Expected a literal RAW_PACKS array")
    prefix, body = source[:declaration.start()], source[declaration.end():]
    end = re.search(r"(?m)^\s*\]\s*(?:as const\s*)?;", body)
    if not end:
        raise ValueError("Incomplete RAW_PACKS")
    body = body[:end.start()]
    shared = dict(re.findall(
        r"\bconst\s+([A-Z0-9_]+_ARTIFACT)\b[^=;]*=\s*\{\s*artifactKey\s*:\s*['\"]([^'\"\r\n]+)['\"]",
        prefix))
    records = list(re.finditer(r"\bpackId\s*:\s*['\"]([\w-]+)['\"]", body, flags=re.ASCII))
    if not records or len(records) != len(re.findall(r"\bpackId\s*:", body)):
        raise ValueError("Missing or non-literal Comfy pack ID")
    result = {}
    token = re.compile(r"\bartifactKey\s*:\s*['\"]([^'\"\r\n]+)['\"]|\b([A-Z0-9_]+_ARTIFACT)\b")
    for i, match in enumerate(records):
        pack = match.group(1)
        segment = body[match.end():records[i + 1].start() if i + 1 < len(records) else len(body)]
        files = re.search(r"\bfiles\s*:\s*\[", segment)
        if not files or pack in result:
            raise ValueError(f"Invalid or duplicate Comfy pack: {pack}")
        entries = segment[files.end():].split("canvasBinding:", 1)[0]
        keys = token.findall(entries)
        if not keys or sum(bool(key) for key, _ in keys) != len(re.findall(r"\bartifactKey\s*:", entries)):
            raise ValueError(f"Expected literal artifact keys in {pack}")
        paths = []
        for literal, ref in keys:
            key = literal or shared.get(ref, "")
            if (not re.fullmatch(r"[a-zA-Z0-9_-]+/[a-zA-Z0-9_+ .()/\-]+", key)
                    or any(not item or item.startswith(".") or item.endswith((" ", "."))
                           or PureWindowsPath(item).is_reserved() for item in key.split("/"))):
                raise ValueError(f"Unsafe or unresolved artifact in {pack}")
            paths.append("models/" + key)
        result[pack] = list(dict.fromkeys(paths))
    return result


def load_scratch_catalog(path=None):
    """Prefer a checked-out sibling; keep the packaged snapshot for standalone use."""
    explicit = path or os.getenv("FLOW_COMFY_MODEL_PACKS")
    source = Path(explicit) if explicit else (
        Path(__file__).resolve().parents[4] / "comfy-scratch-studio-dot" / "src/shared/model-packs.ts")
    if not explicit and not source.exists():
        return {key: list(values) for key, values in _OFFLINE_PACKS.items()}
    if (source.name != "model-packs.ts" or not source.is_file() or source.is_symlink()
            or source.stat().st_size > 2 * 1024 * 1024 or source.resolve() != source.absolute()):
        raise ValueError("Expected an ordinary local model-packs.ts")
    return _parse_scratch_packs(source.read_text(encoding="utf-8-sig"))


COMFY_SCRATCH_PACK_CATALOG = load_scratch_catalog()


CLOUD = r'''
import os
import secrets
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

COMFY = "http://127.0.0.1:8188"
HOME = Path("/content/ComfyUI")
CACHE = Path("/content/nvme_cache")


def install_weight(source, path, expected_bytes):
    if path.is_file() and os.path.getsize(path) == expected_bytes:
        return
    if not source:
        raise ValueError(f"Missing or incomplete weight: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name+"."+secrets.token_hex(8)+".part")
    try:
        with (urllib.request.urlopen(source, timeout=120) if str(source).startswith("https://")
              else open(source, "rb")) as stream, part.open("xb") as out:
            shutil.copyfileobj(stream, out, 8 << 20)
            out.flush()
            os.fsync(out.fileno())
        if os.path.getsize(part) != expected_bytes:
            raise ValueError(f"Size mismatch: {path}")
        os.replace(part, path)
    finally:
        part.unlink(missing_ok=True)


def link(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink():
        target.unlink()
    if target.is_dir() and not any(target.iterdir()):
        target.rmdir()
    target.symlink_to(source, target_is_directory=source.is_dir())


def prepare(root, job):
    for name in ("input", "output", "custom_nodes", "models"):
        (root/name).mkdir(parents=True, exist_ok=True)
    hot = {Path(name) for name in job["preload_files"]}
    for name in sorted(hot | set(map(Path, job["weights"]))):
        weight = root/name
        spec = job["weights"].get(name.as_posix(), {})
        expected = spec.get("expected_bytes")
        if expected is None:
            expected = os.path.getsize(weight)
        if expected <= 0:
            raise ValueError(f"Empty model: {name}")
        install_weight(spec.get("url"), weight, expected)
        if name in hot:
            install_weight(weight, CACHE/name, expected)
    if not (HOME/"main.py").is_file():
        subprocess.run(["git", "clone", "--depth", "1", "https://github.com/Comfy-Org/ComfyUI.git",
                        str(HOME)], check=True)
    subprocess.run([sys.executable, "-B", "-m", "pip", "install", "-q", "-r", str(HOME/"requirements.txt")],
                   check=True)
    for name in ("input", "output", "custom_nodes"):
        target = HOME/name
        if target.is_dir() and not target.is_symlink():
            # Retain stock custom nodes; keep original checkout directories intact.
            if name == "custom_nodes":
                for file in target.iterdir():
                    if file.is_file() and not (root/name/file.name).exists():
                        shutil.copy2(file, root/name/file.name)
            target.rename(HOME/(".flow_original_"+name))
        link(root/name, target)
    for file in (root/"models").rglob("*"):
        if file.is_file() and file.suffix != ".part":
            rel = file.relative_to(root)
            link(CACHE/rel if rel in hot else file, HOME/rel)


def api(route, payload=None):
    data = None if payload is None else json.dumps(payload).encode()
    req = urllib.request.Request(COMFY+route, data, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as response:
        return json.load(response)


def checked(process):
    if process.poll() is not None:
        raise RuntimeError(f"Unexpected process exit: {process.returncode}")


def wait_ready(process):
    for _ in range(300):
        checked(process)
        try:
            return api("/system_stats")
        except OSError:
            time.sleep(1)
    raise TimeoutError("ComfyUI startup failed")


def prompt(process, graph):
    identifier = api("/prompt", {"prompt": graph})["prompt_id"]
    while True:
        checked(process)
        result = api("/history/"+identifier).get(identifier)
        if result:
            if result["status"]["status_str"] != "success":
                raise RuntimeError(f"ComfyUI failed: {identifier}")
            return
        time.sleep(1)


def node(kind, **inputs):
    return {"class_type": kind, "inputs": inputs}


def control_graph(job, image, text, prefix):
    ckpt = job["checkpoint"]
    return {
        "1": node("CheckpointLoaderSimple", ckpt_name=ckpt),
        "2": node("CLIPTextEncode", clip=["1", 1], text=text),
        "3": node("CLIPTextEncode", clip=["1", 1], text="letters, watermark, deformed geometry"),
        "4": node("LoadImage", image=image),
        "5": node("ControlNetLoader", control_net_name=job["controlnet"]),
        "6": node("ControlNetApplyAdvanced", positive=["2", 0], negative=["3", 0], control_net=["5", 0],
                  image=["4", 0], strength=.85, start_percent=0., end_percent=1.),
        "7": node("EmptyLatentImage", width=job["size"][0], height=job["size"][1], batch_size=1),
        "8": node("KSampler", model=["1", 0], positive=["6", 0], negative=["6", 1], latent_image=["7", 0],
                  seed=42, steps=24, cfg=6., sampler_name="euler", scheduler="normal", denoise=1.),
        "9": node("VAEDecode", samples=["8", 0], vae=["1", 2]),
        "10": node("SaveImage", images=["9", 0], filename_prefix=prefix)
    }


def batch(process, root, job):
    for rig in job["rigs"]:
        if rig["stylize_mode"] != "comfy_controlnet":
            continue
        for key in ("start", "mid", "end"):
            name = rig["shot_id"]+"/depth_"+key+".png"
            image = root/"input"/name
            image.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(root/"output"/name, image)
            prompt(process, control_graph(job, name, rig["prompt"], rig["shot_id"]+"/texture_"+key))
    frames = sorted((root/"input"/"upscale").glob("*.png"))
    if len(frames) > 300:
        for frame in frames:
            prompt(process, {
                "1": node("LoadImage", image="upscale/"+frame.name),
                "2": node("UpscaleModelLoader", model_name=job["upscaler"]),
                "3": node("ImageUpscaleWithModel", upscale_model=["2", 0], image=["1", 0]),
                "4": node("SaveImage", images=["3", 0], filename_prefix="upscale/"+frame.stem)})
    for graph in job["workflows"]:
        prompt(process, graph)


def render(root, rigs, bundle):
    if not rigs:
        return
    blender = shutil.which("blender")
    if not blender:
        release = "blender-4.3.2-linux-x64"
        archive = Path("/content")/(release+".tar.xz")
        blender = archive.parent/release/"blender"
        if not blender.exists():
            urllib.request.urlretrieve("https://download.blender.org/release/Blender4.3/"+archive.name, archive)
            subprocess.run(["tar", "-xf", str(archive), "-C", "/content"], check=True)
    for rig in rigs:
        path = root/"output"/rig["shot_id"]
        path.mkdir(parents=True, exist_ok=True)
        subprocess.run([str(blender), "-b", "--factory-startup", "--python-exit-code", "1",
                        "-P", str(bundle/rig["script"])], check=True, cwd=path,
                       env=dict(os.environ, FLOW_INPUT=str(root/"input")))


def stop(proc):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(30)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def flush(root):
    for file in (root/"output").rglob("*"):
        if file.is_file():
            with file.open("rb") as stream:
                os.fsync(stream.fileno())
    os.sync()


def tunnel(port):
    binary = shutil.which("cloudflared")
    if not binary:
        binary = "/content/cloudflared"
        urllib.request.urlretrieve("https://github.com/cloudflare/cloudflared/releases/latest/download/"
                                   "cloudflared-linux-amd64", binary)
        os.chmod(binary, 0o700)
    proc = subprocess.Popen([binary, "tunnel", "--url", f"http://127.0.0.1:{port}"],
                            stderr=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True)
    try:
        for line in proc.stderr:
            match = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", line)
            if match:
                threading.Thread(target=drain, args=(proc.stderr,), daemon=True).start()
                return proc, match.group()
        raise RuntimeError("Tunnel failed")
    except BaseException:
        stop(proc)
        raise


def drain(stream):
    for _ in stream:
        pass


def persistent(root, job, process, stats):
    secret = secrets.token_hex(32)
    lock = threading.Lock()
    closing_down = threading.Event()

    def manage(method, path):
        if (method, path) == ("GET", "/__flow__/health"):
            queue = api("/queue")
            return 200, dict(gpu=stats["devices"][0]["name"], gpu_tier=job["gpu_tier"],
                             drive_synced=root.is_dir(), drive_mounted=root.is_dir(),
                             preloaded=job["preload_pack_ids"],
                             queue_depth=len(queue["queue_pending"])+len(queue["queue_running"]))
        if (method, path) == ("POST", "/__flow__/teardown"):
            with lock:
                closing_down.set()
                try:
                    stop(process)
                    flush(root)
                except BaseException:
                    gateway.shutdown_event.set()
                    raise
                return 200, dict(drive_synced=True)
        return 404, {}

    with ProxyServer(0, COMFY, secret, manage) as gateway:
        proxy, url = tunnel(gateway.server_port)
        worker = threading.Thread(target=gateway.serve_forever, args=(.1,), daemon=True)
        worker.start()
        try:
            print("Tunnel:", url, "Bearer:", secret, flush=True)
            if callback := globals().get("on_gateway_ready"):
                callback((gateway.server_port, secret))
            while not gateway.shutdown_event.wait(.5):
                if not closing_down.is_set():
                    checked(proxy)
                    if process.poll() is not None and not closing_down.is_set():
                        checked(process)
        finally:
            gateway.shutdown()
            worker.join()
            stop(proxy)


def run(job, bundle):
    from google.colab import drive
    drive.mount("/content/drive")
    root = Path(job["drive_shared_root"])
    prepare(root, job)
    render(root, job["rigs"], bundle)
    process = subprocess.Popen([sys.executable, "-B", "main.py", "--listen", "127.0.0.1", "--port", "8188"],
                               cwd=HOME)
    synced = False
    try:
        stats = wait_ready(process)
        if job["lifecycle_mode"] == "one_shot_batch":
            batch(process, root, job)
        else:
            persistent(root, job, process, stats)
            synced = True
    finally:
        if not synced:
            stop(process)
            flush(root)


from google.colab import runtime
try:
    bundle = Path(__file__).resolve().parent
    run(json.loads((bundle/"job_manifest.json").read_text(encoding="utf-8")), bundle)
finally:
    runtime.unassign()
'''


def compile_colab_comfy_bundle(config: dict, out_dir: Path) -> dict:
    from pathlib import PurePosixPath
    from .camera_rig_3d import compile_blender_rig_bundle
    from .quote_gate import NATIVE_720P_SIZES

    dest = output_path(out_dir)
    workspace = config.get("colab_workspace", config)
    mode = workspace.get("lifecycle_mode", "one_shot_batch")
    if mode not in ("one_shot_batch", "persistent_remote_backend"):
        raise ValueError("Invalid lifecycle_mode")
    root = workspace.get("drive_shared_root", "/content/drive/MyDrive/ComfyUI-Shared")
    if not root.startswith("/content/drive/MyDrive/") or ".." in PurePosixPath(root).parts:
        raise ValueError("Expected a folder under MyDrive")
    # Re-read for each bundle: an open Studio must see catalog updates too.
    catalog = load_scratch_catalog()
    packs = list(dict.fromkeys(workspace.get("preload_pack_ids", [])))
    if any(p not in catalog for p in packs):
        raise ValueError("Unknown preload pack")
    preload = list(dict.fromkeys(name for p in packs for name in catalog[p]))
    weights = config.get("weights", {})
    if not set(weights).issubset(name for files in catalog.values() for name in files):
        raise ValueError("Unknown weight path")
    for spec in weights.values():
        if (type(spec.get("expected_bytes")) is not int or spec["expected_bytes"] <= 0
                or ("url" in spec and not spec["url"].startswith("https://"))):
            raise ValueError("Expected positive weight size and optional HTTPS URL")
    ratio = config.get("aspect_ratio", "16:9")
    checkpoint = next((Path(name).name for name in preload if name.startswith("models/checkpoints/")),
                      "Juggernaut-XL-v11.safetensors")
    job = dict(lifecycle_mode=mode, gpu_tier=workspace.get("gpu_tier", "colab_l4"),
               drive_shared_root=root, preload_pack_ids=packs, preload_files=preload, catalog=catalog, weights=weights,
               size=NATIVE_720P_SIZES[ratio], checkpoint=config.get("checkpoint", checkpoint),
               controlnet=config.get("controlnet", "controlnet-union-sdxl-promax.safetensors"),
               upscaler=config.get("upscaler", "4x-UltraSharp.safetensors"), rigs=[],
               workflows=config.get("workflows", []))
    files = {}
    for shot in config.get("shots", []):
        if shot["kind"] == "colab_3d_v2v_shot":
            rig = compile_blender_rig_bundle(shot, dest, fps=config.get("fps", 24), aspect_ratio=ratio)
            script = Path(rig["script"])
            files[script.name] = script.read_text(encoding="utf-8")
            blocks = shot.get("prompt_5block", {})
            job["rigs"].append(dict(rig, script=script.name, prompt=" ".join(
                blocks.get(k, "") for k in ("framing_and_light", "subject_and_texture", "single_continuous_action")),
                stylize_mode=shot["camera_rig_3d"].get("stylize_mode", "comfy_controlnet")))
    # Embed the identical HTTP/WS implementation so the notebook needs no project checkout.
    bridge = Path(__file__).with_name("colab_bridge.py").read_text(encoding="utf-8")
    files["colab_runner.py"] = bridge.partition("class ColabLoopbackBridge:")[0] + CLOUD
    files["job_manifest.json"] = json.dumps(job, indent=2, ensure_ascii=False)

    def cell(source):
        return dict(cell_type="code", execution_count=None, outputs=[], metadata={},
                    source=source.splitlines(keepends=True))

    launch = "runpy.run_path(str(folder/'colab_runner.py'))"
    if mode == "persistent_remote_backend":
        launch = """import queue, threading
gateway = queue.Queue()
def run_station():
    runpy.run_path(str(folder/'colab_runner.py'), init_globals={'on_gateway_ready': gateway.put})
station = threading.Thread(target=run_station, daemon=True)
station.start()
while station.is_alive():
    try:
        port, credential = gateway.get(timeout=1)
        break
    except queue.Empty:
        continue
else:
    raise RuntimeError('Colab startup failed')"""
    cells = [dict(cell_type="markdown", metadata={}, source=[
        "## Flow Studio · "+mode+"\n",
        "先确认报价和 GPU 档位。将授权权重放入 Drive 的 models，场景文件放入 input。"
        "仅在私人会话运行。不要分享含临时令牌的输出。常驻模式请用下方手动收工单元或 Studio 销毁实例。"]),
        cell("from pathlib import Path\nimport runpy\n"
             "folder = Path('/content/flow_studio')\nfolder.mkdir(exist_ok=True)\n"
             f"files = {files!r}\n"
             "for name, text in files.items():\n    (folder/name).write_text(text, encoding='utf-8')\n"
             + launch)]
    if mode == "persistent_remote_backend":
        cells.append(cell("""# 手动收工 · 通过本机门卫停止服务并刷盘
import urllib.request
request = urllib.request.Request(f'http://127.0.0.1:{port}/__flow__/teardown', data=b'',
                                 headers={'Authorization': 'Bearer '+credential})
with urllib.request.urlopen(request, timeout=180) as response:
    print(response.read().decode())
station.join()"""))
    files["flow_colab_studio.ipynb"] = json.dumps(dict(
        nbformat=4, nbformat_minor=4, metadata=dict(kernelspec=dict(
            display_name="Python 3", name="python3", language="python"), accelerator="GPU"),
        cells=cells), ensure_ascii=False, indent=1)
    result = {}
    for key, name in (("manifest", "job_manifest.json"), ("runner", "colab_runner.py"),
                      ("notebook", "flow_colab_studio.ipynb")):
        path = output_path(dest/name)
        if path.parent != dest:
            raise ValueError("Redirected bundle output")
        result[key] = str(atomic_write_text(path, files[name]))
    return result
