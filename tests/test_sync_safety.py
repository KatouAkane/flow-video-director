import ctypes
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

from support import ROOT

INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
OPEN_EXISTING = 3
OPEN_ALWAYS = 4
FILE_ATTRIBUTE_NORMAL = 0x80
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000


def _win_open_handle(path: Path, access: int, share: int, disposition: int, flags: int = FILE_ATTRIBUTE_NORMAL) -> int:
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateFileW.restype = ctypes.c_void_p
    kernel32.CreateFileW.argtypes = [
        ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
    ]
    handle = kernel32.CreateFileW(str(path), access, share, None, disposition, flags, None)
    if handle in (None, 0, INVALID_HANDLE_VALUE):
        raise OSError(f"CreateFileW failed for {path} (err={ctypes.GetLastError()})")
    return handle


def _win_close_handle(handle: int) -> None:
    if handle and handle != INVALID_HANDLE_VALUE:
        ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(handle))


def _win_acquire_mutex(name: str) -> int:
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    handle = kernel32.CreateMutexW(None, True, name)
    if not handle:
        raise OSError(f"CreateMutexW failed for {name}")
    return handle


def _win_release_mutex(handle: int) -> None:
    if handle:
        kernel32 = ctypes.windll.kernel32
        kernel32.ReleaseMutex(ctypes.c_void_p(handle))
        kernel32.CloseHandle(ctypes.c_void_p(handle))


def _build_mock_source(source_dir: Path, version: str = "0.2.0-new") -> None:
    source_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "sync-plugin.ps1", source_dir / "sync-plugin.ps1")
    (source_dir / "plugin.json").write_text(
        json.dumps({"name": "flow-video-director", "version": version}, indent=2),
        encoding="utf-8",
    )
    (source_dir / "README.md").write_text(f"VERSION={version}\n", encoding="utf-8")
    (source_dir / "LICENSE").write_text("MIT License\n", encoding="utf-8")
    (source_dir / "setup_tools.ps1").write_text("Write-Host 'ok'\n", encoding="utf-8")
    for folder in ("assets", "rules", "skills", "schemas"):
        (source_dir / folder).mkdir(exist_ok=True)
        (source_dir / folder / "marker.txt").write_text(f"{folder}:{version}", encoding="utf-8")
    cache_dir = source_dir / "skills" / "__pycache__"
    cache_dir.mkdir(exist_ok=True)
    (cache_dir / "junk.pyc").write_bytes(b"PYC")
    # Sentinels outside $ItemsToSync that MUST NEVER be deleted by sync
    (source_dir / ".git").mkdir(exist_ok=True)
    (source_dir / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (source_dir / "tests").mkdir(exist_ok=True)
    (source_dir / "tests" / "sentinel_test.py").write_text("# sentinel\n", encoding="utf-8")
    (source_dir / "SENTINEL.txt").write_text("DO_NOT_DELETE", encoding="utf-8")


def _build_old_mirror(target_dir: Path, version: str = "0.1.0-old") -> None:
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / "plugin.json").write_text(
        json.dumps({"name": "flow-video-director", "version": version}, indent=2),
        encoding="utf-8",
    )
    (target_dir / "README.md").write_text(f"OLD_MIRROR={version}\n", encoding="utf-8")
    (target_dir / "skills").mkdir(exist_ok=True)
    (target_dir / "skills" / "old_only.txt").write_text("KEEP_UNTIL_SWAP", encoding="utf-8")


def _mk_junction(link_path: Path, target_path: Path) -> None:
    link_path.parent.mkdir(parents=True, exist_ok=True)
    res = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link_path), str(target_path)],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise RuntimeError(f"mklink /J failed: {res.stdout} {res.stderr}")


def _run_sync(sync_script: Path, target_dir: Path, dry_run: bool = False) -> subprocess.CompletedProcess:
    cmd = [
        "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
        "-File", str(sync_script),
        "-TargetDir", str(target_dir),
    ]
    if dry_run:
        cmd.append("-DryRun")
    return subprocess.run(cmd, capture_output=True, text=True, timeout=60)


@unittest.skipUnless(os.name == "nt", "Windows junction and NTFS locking tests require Windows")
class SyncPluginSafetyTests(unittest.TestCase):
    def test_junction_overlap_protection_and_sentinels(self):
        tmp = Path(tempfile.mkdtemp(prefix="fvd_sync_junc_"))
        junctions = []
        try:
            mock_repo_parent = tmp / "mock_repo"
            mock_src = mock_repo_parent / "flow-video-director"
            _build_mock_source(mock_src)
            sync_script = mock_src / "sync-plugin.ps1"

            j_direct = tmp / "alias_direct" / "flow-video-director"
            _mk_junction(j_direct, mock_src)
            junctions.append(j_direct)

            j_parent = tmp / "alias_parent"
            _mk_junction(j_parent, mock_repo_parent)
            junctions.append(j_parent)

            j_src = tmp / "alias_src"
            _mk_junction(j_src, mock_src)
            junctions.append(j_src)

            j_sub = tmp / "alias_sub"
            _mk_junction(j_sub, mock_src / "skills")
            junctions.append(j_sub)

            j_broken = tmp / "alias_broken"
            _mk_junction(j_broken, tmp / "nonexistent_target_dir")
            junctions.append(j_broken)

            unrelated = tmp / "unrelated_dir"
            _build_old_mirror(unrelated)
            j_unrelated = tmp / "alias_unrelated" / "flow-video-director"
            _mk_junction(j_unrelated, unrelated)
            junctions.append(j_unrelated)

            cases = [
                (j_direct, "overlap"),
                (j_parent / "flow-video-director", "overlap"),
                (j_src / "flow-video-director", "overlap"),
                (j_sub / "flow-video-director", "overlap"),
                (j_broken / "flow-video-director", "identity"),
                (j_unrelated, "junction"),
            ]
            for target_path, expected_hint in cases:
                res = _run_sync(sync_script, target_path, dry_run=False)
                combined = (res.stdout + "\n" + res.stderr).lower()
                self.assertNotEqual(res.returncode, 0, f"should have rejected {target_path}: {combined}")
                self.assertIn(expected_hint, combined, f"unexpected error for {target_path}: {combined}")

            # Verify ALL source sentinels survived untouched and no spurious child dirs were created
            self.assertEqual((mock_src / ".git" / "HEAD").read_text(encoding="utf-8"), "ref: refs/heads/main\n")
            self.assertTrue((mock_src / "tests" / "sentinel_test.py").is_file())
            self.assertEqual((mock_src / "SENTINEL.txt").read_text(encoding="utf-8"), "DO_NOT_DELETE")
            self.assertFalse((mock_src / "flow-video-director").exists())
            self.assertFalse((mock_src / "skills" / "flow-video-director").exists())
        finally:
            for jp in reversed(junctions):
                if jp.exists() or jp.is_symlink():
                    subprocess.run(["cmd", "/c", "rmdir", str(jp)], capture_output=True)
            shutil.rmtree(tmp, ignore_errors=True)

    def test_mutex_locked_target_rollback_and_clean_swap(self):
        tmp = Path(tempfile.mkdtemp(prefix="fvd_sync_swap_"))
        try:
            mock_src = tmp / "mock_src" / "flow-video-director"
            _build_mock_source(mock_src, version="0.2.0-new")
            sync_script = mock_src / "sync-plugin.ps1"

            deploy_parent = tmp / "deploy_root"
            target_dir = deploy_parent / "flow-video-director"
            _build_old_mirror(target_dir, version="0.1.0-old")

            # 1a) Mutual exclusion via kernel Named Mutex
            canonical_target = str(target_dir.resolve()).lower()
            mutex_name = "Local\\flow-video-director-sync-" + hashlib.sha256(canonical_target.encode("utf-8")).hexdigest()[:32]
            m_handle = _win_acquire_mutex(mutex_name)
            try:
                res_mutex = _run_sync(sync_script, target_dir)
                self.assertNotEqual(res_mutex.returncode, 0)
                self.assertIn("concurrent sync", (res_mutex.stdout + res_mutex.stderr).lower())
            finally:
                _win_release_mutex(m_handle)

            # 1b) Mutual exclusion via exclusive lock file
            lock_path = deploy_parent / ".flow-video-director.sync.lock"
            lock_handle = _win_open_handle(lock_path, GENERIC_READ | GENERIC_WRITE, 0, OPEN_ALWAYS)
            try:
                res_lock = _run_sync(sync_script, target_dir)
                self.assertNotEqual(res_lock.returncode, 0)
                self.assertIn("concurrent sync", (res_lock.stdout + res_lock.stderr).lower())
            finally:
                _win_close_handle(lock_handle)
                if lock_path.exists():
                    lock_path.unlink()

            self.assertEqual(json.loads((target_dir / "plugin.json").read_text(encoding="utf-8"))["version"], "0.1.0-old")
            self.assertTrue((target_dir / "skills" / "old_only.txt").is_file())

            # 2) Locked file in existing target fails BEFORE removing any files; old mirror stays 100% usable
            target_handle = _win_open_handle(target_dir / "plugin.json", GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING)
            try:
                res_locked = _run_sync(sync_script, target_dir)
                self.assertNotEqual(res_locked.returncode, 0)
            finally:
                _win_close_handle(target_handle)

            self.assertEqual(json.loads((target_dir / "plugin.json").read_text(encoding="utf-8"))["version"], "0.1.0-old")
            self.assertEqual((target_dir / "README.md").read_text(encoding="utf-8"), "OLD_MIRROR=0.1.0-old\n")
            self.assertTrue((target_dir / "skills" / "old_only.txt").is_file())
            self.assertEqual(list(deploy_parent.glob(".flow-video-director.stage.*")), [])
            self.assertEqual(list(deploy_parent.glob(".flow-video-director.backup.*")), [])

            # 3) Mid-swap failure (old -> backup succeeds, stage -> target fails) must roll back old mirror cleanly
            pad_file = mock_src / "assets" / "pad.bin"
            pad_file.write_bytes(b"\x00" * (24 * 1024 * 1024))
            stage_locked = threading.Event()
            saw_backup = threading.Event()
            stop_watch = threading.Event()
            held_stage_handles = []

            def lock_staged_readme():
                deadline = time.monotonic() + 25.0
                while not stop_watch.is_set() and time.monotonic() < deadline:
                    if not stage_locked.is_set():
                        for stage in deploy_parent.glob(".flow-video-director.stage.*"):
                            readme = stage / "README.md"
                            if readme.is_file():
                                try:
                                    h = _win_open_handle(readme, GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING)
                                    held_stage_handles.append(h)
                                    stage_locked.set()
                                    break
                                except OSError:
                                    pass
                    else:
                        if list(deploy_parent.glob(".flow-video-director.backup.*")):
                            saw_backup.set()
                            return
                    time.sleep(0.002)

            watcher = threading.Thread(target=lock_staged_readme, daemon=True)
            watcher.start()
            try:
                res_midfail = _run_sync(sync_script, target_dir)
            finally:
                stop_watch.set()
                watcher.join(timeout=5)
                for h in held_stage_handles:
                    _win_close_handle(h)
                if pad_file.exists():
                    pad_file.unlink()
                for stale in deploy_parent.glob(".flow-video-director.stage.*"):
                    shutil.rmtree(stale, ignore_errors=True)

            self.assertTrue(stage_locked.is_set(), "watcher should have locked staged README.md during staging")
            self.assertTrue(saw_backup.is_set(), "old mirror should have been moved to backup before rollback")
            self.assertNotEqual(res_midfail.returncode, 0)
            self.assertTrue(target_dir.is_dir(), "target mirror must be restored after mid-swap failure")
            self.assertEqual(json.loads((target_dir / "plugin.json").read_text(encoding="utf-8"))["version"], "0.1.0-old")
            self.assertEqual((target_dir / "README.md").read_text(encoding="utf-8"), "OLD_MIRROR=0.1.0-old\n")
            self.assertTrue((target_dir / "skills" / "old_only.txt").is_file())
            self.assertEqual(list(deploy_parent.glob(".flow-video-director.backup.*")), [])

            # 4) Watched top-level target directory handle (IDE watcher simulation):
            #    4a) Mid-swap staged file lock under Tier-2 transactional fallback must roll back cleanly
            dir_watch_handle = _win_open_handle(
                target_dir, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS
            )
            try:
                pad_file.write_bytes(b"\x00" * (24 * 1024 * 1024))
                tx_locked = threading.Event()
                tx_stop = threading.Event()
                tx_handles = []

                def lock_staged_for_tx():
                    deadline = time.monotonic() + 25.0
                    while not tx_stop.is_set() and time.monotonic() < deadline:
                        for stage in deploy_parent.glob(".flow-video-director.stage.*"):
                            readme = stage / "README.md"
                            if readme.is_file():
                                try:
                                    tx_handles.append(_win_open_handle(readme, GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING))
                                    tx_locked.set()
                                    return
                                except OSError:
                                    pass
                        time.sleep(0.002)

                t_tx = threading.Thread(target=lock_staged_for_tx, daemon=True)
                t_tx.start()
                try:
                    res_tx_fail = _run_sync(sync_script, target_dir)
                finally:
                    tx_stop.set()
                    t_tx.join(timeout=5)
                    for h in tx_handles:
                        _win_close_handle(h)
                    if pad_file.exists():
                        pad_file.unlink()
                    for stale in deploy_parent.glob(".flow-video-director.stage.*"):
                        shutil.rmtree(stale, ignore_errors=True)

                self.assertTrue(tx_locked.is_set())
                self.assertNotEqual(res_tx_fail.returncode, 0)
                self.assertEqual(json.loads((target_dir / "plugin.json").read_text(encoding="utf-8"))["version"], "0.1.0-old")
                self.assertEqual((target_dir / "README.md").read_text(encoding="utf-8"), "OLD_MIRROR=0.1.0-old\n")
                self.assertTrue((target_dir / "skills" / "old_only.txt").is_file())
                self.assertEqual(list(deploy_parent.glob(".flow-video-director.backup.*")), [])

                # 4b) Clean sync succeeds even while host holds top-level target directory handle
                res_ok = _run_sync(sync_script, target_dir)
                self.assertEqual(res_ok.returncode, 0, res_ok.stdout + res_ok.stderr)
            finally:
                _win_close_handle(dir_watch_handle)

            self.assertEqual(json.loads((target_dir / "plugin.json").read_text(encoding="utf-8"))["version"], "0.2.0-new")
            self.assertEqual((target_dir / "README.md").read_text(encoding="utf-8"), "VERSION=0.2.0-new\n")
            self.assertFalse((target_dir / "skills" / "old_only.txt").exists())
            self.assertFalse((target_dir / "skills" / "__pycache__").exists())
            self.assertEqual(list(deploy_parent.glob(".flow-video-director.*")), [])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
