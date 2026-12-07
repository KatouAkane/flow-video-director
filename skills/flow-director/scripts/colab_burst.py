"""Compile an explicit argv job for a disposable Colab runtime."""
import json

if __package__:
    from .quote_gate import output_path
else:
    from quote_gate import output_path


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
    command = job_spec.get("command")
    if not isinstance(command, list) or not command or not all(isinstance(arg, str) for arg in command):
        raise ValueError("job_spec.command must be a nonempty argv list")
    dest = output_path(out_dir)
    runner = output_path(dest/"colab_runner.py")
    manifest = output_path(dest/"job_manifest.json")
    payload = json.dumps(job_spec, ensure_ascii=False, indent=2)
    dest.mkdir(parents=True, exist_ok=True)
    manifest.write_text(payload, encoding="utf-8")
    runner.write_text(RUNNER, encoding="utf-8")
    return dict(runner=str(runner), manifest=str(manifest))
