#!/usr/bin/env python3
"""Cross-platform (Linux Dot Cloud Sandbox & Windows) single-command gate for flow-video-director.

Isomorphic to `check.ps1`:
  [1/4] git diff --check
  [2/4] Python AST, .codex/config.toml & PowerShell syntax verification
  [3/4] Offline unit tests + CLI validate/quote smoke from isolated system temp CWD
  [4/4] Bytecode & worktree hygiene check (zero `__pycache__` / `*.pyc` / `*.pyo`)
"""

from __future__ import annotations

import argparse
import ast
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path

sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SKIP_WALK_DIRS = frozenset({".git", ".venv", ".tools", "node_modules"})

PS_AST_CHECK_SCRIPT = r"""
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$root = $env:CHECK_PROJECT_ROOT
$psFiles = @(Get-ChildItem -LiteralPath $root -Recurse -Filter "*.ps1" -File)
foreach ($file in $psFiles) {
    $tokens = $null
    $parseErrors = $null
    [void][System.Management.Automation.Language.Parser]::ParseFile($file.FullName, [ref]$tokens, [ref]$parseErrors)
    if ($null -ne $parseErrors -and $parseErrors.Count -gt 0) {
        $firstErr = $parseErrors[0]
        throw "PowerShell syntax error in '$($file.FullName)' at line $($firstErr.Extent.StartLineNumber): $($firstErr.Message)"
    }
}
"""


def _run_checked(cmd: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None, quiet: bool = False) -> None:
    proc = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        stdout=subprocess.PIPE if quiet else None,
        stderr=subprocess.STDOUT if quiet else None,
        text=True,
    )
    if proc.returncode != 0:
        if quiet and proc.stdout:
            sys.stderr.write(proc.stdout)
        raise RuntimeError(f"Command failed (exit {proc.returncode}): {' '.join(cmd)}")


def _verify_syntax_and_codex_config(root: Path) -> None:
    py_count = 0
    ps_files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_WALK_DIRS]
        base = Path(dirpath)
        for fname in filenames:
            fpath = base / fname
            if fname.endswith(".py"):
                source = fpath.read_text(encoding="utf-8")
                ast.parse(source, filename=str(fpath))
                py_count += 1
            elif fname.endswith(".ps1"):
                raw = fpath.read_bytes()
                if b"\x00" in raw:
                    raise RuntimeError(f"NUL byte detected in PowerShell script: {fpath}")
                raw.decode("utf-8")
                ps_files.append(fpath)

    codex_cfg = root / ".codex" / "config.toml"
    if codex_cfg.is_file():
        parsed = tomllib.loads(codex_cfg.read_text(encoding="utf-8"))
        env_set = parsed.get("shell_environment_policy", {}).get("set", {})
        if env_set.get("PYTHONDONTWRITEBYTECODE") != "1":
            raise RuntimeError(f"{codex_cfg} must enforce PYTHONDONTWRITEBYTECODE = '1'")
        fallbacks = parsed.get("project_doc_fallback_filenames", [])
        if "PROJECT_RULES.md" not in fallbacks:
            raise RuntimeError(f"{codex_cfg} must include 'PROJECT_RULES.md' in project_doc_fallback_filenames")

    ps_bin = shutil.which("pwsh") or shutil.which("powershell")
    if ps_files and ps_bin:
        env = {**os.environ, "CHECK_PROJECT_ROOT": str(root)}
        proc = subprocess.run(
            [ps_bin, "-NoProfile", "-NonInteractive", "-Command", "-"],
            input=PS_AST_CHECK_SCRIPT,
            env=env,
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"PowerShell AST verification failed:\n{proc.stderr or proc.stdout}")
        print(f"      Verified {py_count} Python ASTs and {len(ps_files)} PowerShell ASTs.")
    else:
        print(f"      Verified {py_count} Python ASTs and {len(ps_files)} PowerShell UTF-8 scripts (pwsh not installed).")


def _verify_bytecode_and_worktree_hygiene(root: Path) -> None:
    pycache_dirs: list[Path] = []
    pyc_files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        if "__pycache__" in dirnames:
            pycache_dirs.append(Path(dirpath) / "__pycache__")
        dirnames[:] = [d for d in dirnames if d not in SKIP_WALK_DIRS and d != "__pycache__"]
        for fname in filenames:
            if fname.endswith((".pyc", ".pyo")):
                pyc_files.append(Path(dirpath) / fname)

    if pycache_dirs or pyc_files:
        raise RuntimeError(
            f"Bytecode residue detected under '{root}' "
            f"(__pycache__={len(pycache_dirs)}, pyc/pyo={len(pyc_files)}). Always invoke Python with -B."
        )
    if (root / "_handoff").exists():
        raise RuntimeError(f"Worktree hygiene violation: '_handoff' must not exist inside '{root}'.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Portable single-command verification gate for flow-video-director")
    parser.add_argument("--skip-cli-smoke", action="store_true", help="Skip example plan CLI validate/quote smoke checks")
    args = parser.parse_args(argv)

    t0 = time.perf_counter()
    print(f"[1/4] git diff --check ({PROJECT_ROOT})")
    _run_checked(["git", "-C", str(PROJECT_ROOT), "diff", "--check"])

    print("[2/4] Python AST, .codex/config.toml & PowerShell syntax verification")
    _verify_syntax_and_codex_config(PROJECT_ROOT)

    print("[3/4] Offline unit tests + CLI smoke from isolated system temp CWD")
    env = {
        **os.environ,
        "PYTHONDONTWRITEBYTECODE": "1",
        "FLOW_PROTECTED_ROOTS": os.environ.get("FLOW_PROTECTED_ROOTS") or str(PROJECT_ROOT),
    }
    with tempfile.TemporaryDirectory(prefix="fvd_check_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        _run_checked(
            [
                sys.executable,
                "-B",
                "-m",
                "unittest",
                "discover",
                "-s",
                str(PROJECT_ROOT / "tests"),
                "-p",
                "test_*.py",
                "-v",
            ],
            cwd=tmp_path,
            env=env,
        )

        if not args.skip_cli_smoke:
            cli_path = PROJECT_ROOT / "skills" / "flow-director" / "scripts" / "director_cli.py"
            example_plans = [
                PROJECT_ROOT / "schemas" / "example_tvc_trailer.json",
                PROJECT_ROOT / "schemas" / "example_live_wallpaper.json",
            ]
            for plan_path in example_plans:
                _run_checked([sys.executable, "-B", str(cli_path), "validate", "--plan", str(plan_path)], cwd=tmp_path, env=env, quiet=True)
                _run_checked([sys.executable, "-B", str(cli_path), "quote", "--plan", str(plan_path)], cwd=tmp_path, env=env, quiet=True)

    print("[4/4] Bytecode & worktree hygiene check (zero __pycache__ / *.pyc / *.pyo)")
    _verify_bytecode_and_worktree_hygiene(PROJECT_ROOT)

    elapsed = round(time.perf_counter() - t0, 2)
    print(f"[CHECK PASS] flow-video-director all portable gates green ({elapsed}s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
