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
from contextlib import ExitStack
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
                # Assert leftover staging & cleanup-failure reporting BEFORE releasing handles or any test cleanup
                tier1_stale = list(deploy_parent.glob(".flow-video-director.stage.*"))
                self.assertEqual(len(tier1_stale), 1, "locked stage dir should remain on disk after cleanup failure")
                self.assertTrue((tier1_stale[0] / "README.md").is_file())
                self.assertIn("[sync cleanup failed]", res_midfail.stderr.lower())
                self.assertIn(str(tier1_stale[0]).lower(), res_midfail.stderr.lower())
                tx_data = json.loads((deploy_parent / ".flow-video-director.tx.json").read_text(encoding="utf-8"))
                self.assertIn(str(tier1_stale[0]), tx_data.get("staleStages", []))
            finally:
                stop_watch.set()
                watcher.join(timeout=5)
                for h in held_stage_handles:
                    _win_close_handle(h)
                if pad_file.exists():
                    pad_file.unlink()

            # Do NOT manually delete tier1_stale; also plant an unowned sibling stage dir to confirm ownership checks
            foreign_stage = deploy_parent / ".flow-video-director.stage.foreign_unowned"
            foreign_stage.mkdir()
            (foreign_stage / "keep.txt").write_text("UNOWNED", encoding="utf-8")

            self.assertTrue(stage_locked.is_set(), "watcher should have locked staged README.md during staging")
            self.assertTrue(saw_backup.is_set(), "old mirror should have been moved to backup before rollback")
            self.assertNotEqual(res_midfail.returncode, 0)
            self.assertTrue(target_dir.is_dir(), "target mirror must be restored after mid-swap failure")
            self.assertEqual(json.loads((target_dir / "plugin.json").read_text(encoding="utf-8"))["version"], "0.1.0-old")
            self.assertEqual((target_dir / "README.md").read_text(encoding="utf-8"), "OLD_MIRROR=0.1.0-old\n")
            self.assertTrue((target_dir / "skills" / "old_only.txt").is_file())
            self.assertEqual(list(deploy_parent.glob(".flow-video-director.backup.*")), [])

            # 4) Watched top-level target directory handle (IDE watcher simulation):
            #    4a) Mid-swap staged file lock under Tier-2 transactional fallback must:
            #        - clean up prior confirmed stale stage dir on locked startup
            #        - roll back cleanly and report cleanup failure for the new locked stage dir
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
                            if stage.name in (tier1_stale[0].name, foreign_stage.name):
                                continue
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
                    # Prior confirmed stale stage must already have been cleaned on locked startup
                    self.assertFalse(tier1_stale[0].exists(), "next locked run must clean confirmed stale stage")
                    self.assertTrue((foreign_stage / "keep.txt").is_file(), "unowned dir must not be deleted")
                    tier2_stale = [
                        p for p in deploy_parent.glob(".flow-video-director.stage.*")
                        if p.name != foreign_stage.name
                    ]
                    self.assertEqual(len(tier2_stale), 1)
                    self.assertTrue((tier2_stale[0] / "README.md").is_file())
                    self.assertIn("[sync cleanup failed]", res_tx_fail.stderr.lower())
                    self.assertIn(str(tier2_stale[0]).lower(), res_tx_fail.stderr.lower())
                finally:
                    tx_stop.set()
                    t_tx.join(timeout=5)
                    for h in tx_handles:
                        _win_close_handle(h)
                    if pad_file.exists():
                        pad_file.unlink()

                self.assertTrue(tx_locked.is_set())
                self.assertNotEqual(res_tx_fail.returncode, 0)
                self.assertEqual(json.loads((target_dir / "plugin.json").read_text(encoding="utf-8"))["version"], "0.1.0-old")
                self.assertEqual((target_dir / "README.md").read_text(encoding="utf-8"), "OLD_MIRROR=0.1.0-old\n")
                self.assertTrue((target_dir / "skills" / "old_only.txt").is_file())
                self.assertEqual(list(deploy_parent.glob(".flow-video-director.backup.*")), [])

                # 4b) Clean sync succeeds while host holds top-level target handle AND sweeps tier2_stale automatically
                res_ok = _run_sync(sync_script, target_dir)
                self.assertEqual(res_ok.returncode, 0, res_ok.stdout + res_ok.stderr)
                self.assertFalse(tier2_stale[0].exists(), "confirmed tier2 stale stage must be swept on next locked run")
                self.assertTrue((foreign_stage / "keep.txt").is_file(), "unowned foreign dir must stay untouched")
                shutil.rmtree(foreign_stage)
            finally:
                _win_close_handle(dir_watch_handle)

            self.assertEqual(json.loads((target_dir / "plugin.json").read_text(encoding="utf-8"))["version"], "0.2.0-new")
            self.assertEqual((target_dir / "README.md").read_text(encoding="utf-8"), "VERSION=0.2.0-new\n")
            self.assertFalse((target_dir / "skills" / "old_only.txt").exists())
            self.assertFalse((target_dir / "skills" / "__pycache__").exists())
            self.assertEqual(list(deploy_parent.glob(".flow-video-director.*")), [])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_interrupted_sync_recovery_tier1_and_tier2(self):
        tmp = Path(tempfile.mkdtemp(prefix="fvd_sync_recover_"))
        try:
            mock_src = tmp / "mock_src" / "flow-video-director"
            _build_mock_source(mock_src, version="0.2.0-new")
            sync_script = mock_src / "sync-plugin.ps1"

            # --- Case A: Tier-1 interrupted (target absent, complete old mirror in backup + journal + stale stage) ---
            dp_t1 = tmp / "deploy_t1"
            td_t1 = dp_t1 / "flow-video-director"
            _build_old_mirror(td_t1, version="0.1.0-old")
            bk_t1 = dp_t1 / ".flow-video-director.backup.11111111111111111111111111111111"
            st_t1 = dp_t1 / ".flow-video-director.stage.11111111111111111111111111111111"
            shutil.move(str(td_t1), str(bk_t1))
            st_t1.mkdir()
            (st_t1 / "partial.tmp").write_text("stale", encoding="utf-8")
            (dp_t1 / ".flow-video-director.tx.json").write_text(
                json.dumps({
                    "version": 1,
                    "plugin": "flow-video-director",
                    "runId": "11111111111111111111111111111111",
                    "target": str(td_t1.resolve()),
                    "tier": "tier1",
                    "phase": "tier1_moving_stage_to_target",
                    "stageDir": str(st_t1.resolve()),
                    "backupDir": str(bk_t1.resolve()),
                    "staleStages": [],
                }),
                encoding="utf-8",
            )
            self.assertFalse(td_t1.exists())
            res_dry_t1 = _run_sync(sync_script, td_t1, dry_run=True)
            self.assertEqual(res_dry_t1.returncode, 0, res_dry_t1.stdout + res_dry_t1.stderr)
            self.assertFalse(td_t1.exists(), "DryRun must not mutate disk")

            res_t1 = _run_sync(sync_script, td_t1)
            self.assertEqual(res_t1.returncode, 0, res_t1.stdout + res_t1.stderr)
            self.assertEqual(json.loads((td_t1 / "plugin.json").read_text(encoding="utf-8"))["version"], "0.2.0-new")
            self.assertEqual(list(dp_t1.glob(".flow-video-director.*")), [])

            # --- Case A2: Unjournaled Tier-1 interrupted (backup only, prove old mirror recovered before new swap) ---
            dp_t1u = tmp / "deploy_t1_unjournaled"
            td_t1u = dp_t1u / "flow-video-director"
            _build_old_mirror(td_t1u, version="0.1.0-old")
            bk_t1u = dp_t1u / ".flow-video-director.backup.tier1sim"
            shutil.move(str(td_t1u), str(bk_t1u))
            res_t1u = _run_sync(sync_script, td_t1u)
            self.assertEqual(res_t1u.returncode, 0, res_t1u.stdout + res_t1u.stderr)
            self.assertEqual(json.loads((td_t1u / "plugin.json").read_text(encoding="utf-8"))["version"], "0.2.0-new")
            self.assertEqual(list(dp_t1u.glob(".flow-video-director.*")), [])

            # --- Case B: Tier-2 interrupted with old plugin.json moved out while target still has README.md & skills ---
            # Subcase B1: Disk-only (unjournaled) interrupted Tier-2 state, verifying old mirror is fully restored first
            dp_t2u = tmp / "deploy_t2_unjournaled"
            td_t2u = dp_t2u / "flow-video-director"
            _build_old_mirror(td_t2u, version="0.1.0-old")
            bk_t2u = dp_t2u / ".flow-video-director.backup.tier2sim"
            bk_t2u.mkdir()
            shutil.move(str(td_t2u / "plugin.json"), str(bk_t2u / "plugin.json"))
            self.assertFalse((td_t2u / "plugin.json").exists())
            self.assertTrue((td_t2u / "README.md").is_file())

            # Hold lock on target README.md so recovery runs first and new swap fails cleanly before modifying old mirror
            readme_lock = _win_open_handle(td_t2u / "README.md", GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING)
            try:
                res_rec_only = _run_sync(sync_script, td_t2u)
                self.assertNotEqual(res_rec_only.returncode, 0)
            finally:
                _win_close_handle(readme_lock)
            # Recovery must have restored old plugin.json & cleaned backup BEFORE the new sync attempted swap
            self.assertEqual(json.loads((td_t2u / "plugin.json").read_text(encoding="utf-8"))["version"], "0.1.0-old")
            self.assertEqual((td_t2u / "README.md").read_text(encoding="utf-8"), "OLD_MIRROR=0.1.0-old\n")
            self.assertTrue((td_t2u / "skills" / "old_only.txt").is_file())
            self.assertEqual(list(dp_t2u.glob(".flow-video-director.backup.*")), [])

            # Now clean retry finishes installing 0.2.0-new
            res_t2u_ok = _run_sync(sync_script, td_t2u)
            self.assertEqual(res_t2u_ok.returncode, 0, res_t2u_ok.stdout + res_t2u_ok.stderr)
            self.assertEqual(json.loads((td_t2u / "plugin.json").read_text(encoding="utf-8"))["version"], "0.2.0-new")
            self.assertEqual(list(dp_t2u.glob(".flow-video-director.*")), [])

            # Subcase B2: Journaled Tier-2 interrupted mid-install (old plugin.json in backup, new LICENSE installed, README in target)
            dp_t2j = tmp / "deploy_t2_journaled"
            td_t2j = dp_t2j / "flow-video-director"
            _build_old_mirror(td_t2j, version="0.1.0-old")
            bk_t2j = dp_t2j / ".flow-video-director.backup.22222222222222222222222222222222"
            st_t2j = dp_t2j / ".flow-video-director.stage.22222222222222222222222222222222"
            bk_t2j.mkdir()
            st_t2j.mkdir()
            shutil.move(str(td_t2j / "plugin.json"), str(bk_t2j / "plugin.json"))
            (td_t2j / "LICENSE").write_text("NEW_PARTIAL_LICENSE", encoding="utf-8")
            (dp_t2j / ".flow-video-director.tx.json").write_text(
                json.dumps({
                    "version": 1,
                    "plugin": "flow-video-director",
                    "runId": "22222222222222222222222222222222",
                    "target": str(td_t2j.resolve()),
                    "tier": "tier2",
                    "phase": "tier2_installing",
                    "stageDir": str(st_t2j.resolve()),
                    "backupDir": str(bk_t2j.resolve()),
                    "originalEntries": ["plugin.json", "README.md", "skills"],
                    "backedUp": ["plugin.json"],
                    "installed": ["LICENSE"],
                    "staleStages": [],
                }),
                encoding="utf-8",
            )
            res_t2j = _run_sync(sync_script, td_t2j)
            self.assertEqual(res_t2j.returncode, 0, res_t2j.stdout + res_t2j.stderr)
            self.assertEqual(json.loads((td_t2j / "plugin.json").read_text(encoding="utf-8"))["version"], "0.2.0-new")
            self.assertEqual((td_t2j / "LICENSE").read_text(encoding="utf-8"), "MIT License\n")
            self.assertEqual(list(dp_t2j.glob(".flow-video-director.*")), [])

            # --- Case C: Safety regression — foreign non-empty dir without plugin.json or backup MUST still be rejected ---
            dp_foreign = tmp / "deploy_foreign"
            td_foreign = dp_foreign / "flow-video-director"
            td_foreign.mkdir(parents=True)
            (td_foreign / "unrelated.txt").write_text("KEEP_ME", encoding="utf-8")
            for dry in (True, False):
                res_for = _run_sync(sync_script, td_foreign, dry_run=dry)
                self.assertNotEqual(res_for.returncode, 0)
                self.assertIn("lacking flow-video-director plugin.json", (res_for.stdout + res_for.stderr).lower())
            self.assertEqual((td_foreign / "unrelated.txt").read_text(encoding="utf-8"), "KEEP_ME")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_tier2_rollback_continues_when_installed_item_locked_and_retries(self):
        tmp = Path(tempfile.mkdtemp(prefix="fvd_sync_rb_cont_"))
        try:
            mock_src = tmp / "mock_src" / "flow-video-director"
            _build_mock_source(mock_src, version="0.2.0-new")
            sync_script = mock_src / "sync-plugin.ps1"

            deploy_parent = tmp / "deploy_root"
            target_dir = deploy_parent / "flow-video-director"
            _build_old_mirror(target_dir, version="0.1.0-old")

            pad_file = mock_src / "assets" / "pad.bin"
            pad_file.write_bytes(b"\x00" * (24 * 1024 * 1024))

            # Force Tier-2 by holding a watch handle on the top-level target directory
            dir_watch_handle = _win_open_handle(
                target_dir, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS
            )
            stage_locked = threading.Event()
            installed_locked = threading.Event()
            stop_watch = threading.Event()
            stage_handles = []
            installed_handles = []

            def lock_stage_and_newly_installed():
                deadline = time.monotonic() + 30.0
                while not stop_watch.is_set() and time.monotonic() < deadline:
                    if not stage_locked.is_set():
                        for stage in deploy_parent.glob(".flow-video-director.stage.*"):
                            readme = stage / "README.md"
                            if readme.is_file():
                                try:
                                    stage_handles.append(
                                        _win_open_handle(readme, GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING)
                                    )
                                    stage_locked.set()
                                    break
                                except OSError:
                                    pass
                    elif not installed_locked.is_set():
                        pjson = target_dir / "plugin.json"
                        if pjson.is_file():
                            try:
                                if '"0.2.0-new"' in pjson.read_text(encoding="utf-8"):
                                    installed_handles.append(
                                        _win_open_handle(pjson, GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING)
                                    )
                                    installed_locked.set()
                                    return
                            except OSError:
                                pass
                    time.sleep(0.002)

            watcher = threading.Thread(target=lock_stage_and_newly_installed, daemon=True)
            watcher.start()
            try:
                res_fail = _run_sync(sync_script, target_dir)
                # Assertions BEFORE releasing locks or performing any cleanup
                self.assertTrue(stage_locked.is_set(), "watcher must lock staged README.md")
                self.assertTrue(installed_locked.is_set(), "watcher must lock newly installed plugin.json")
                self.assertNotEqual(res_fail.returncode, 0)

                # Independent old items MUST have been restored despite plugin.json failing withdrawal/restore
                self.assertEqual((target_dir / "README.md").read_text(encoding="utf-8"), "OLD_MIRROR=0.1.0-old\n")
                self.assertTrue((target_dir / "skills" / "old_only.txt").is_file())

                # Locked new plugin.json remains in target while old plugin.json stays preserved in backup
                self.assertEqual(json.loads((target_dir / "plugin.json").read_text(encoding="utf-8"))["version"], "0.2.0-new")
                backups = list(deploy_parent.glob(".flow-video-director.backup.*"))
                self.assertEqual(len(backups), 1)
                backup_dir = backups[0]
                self.assertEqual(json.loads((backup_dir / "plugin.json").read_text(encoding="utf-8"))["version"], "0.1.0-old")
                self.assertFalse((backup_dir / "README.md").exists(), "README.md should already have been restored out of backup")
                self.assertFalse((backup_dir / "skills").exists(), "skills should already have been restored out of backup")

                stages = list(deploy_parent.glob(".flow-video-director.stage.*"))
                self.assertEqual(len(stages), 1)
                stage_dir = stages[0]

                err_lower = (res_fail.stdout + "\n" + res_fail.stderr).lower()
                self.assertIn("withdraw failures", err_lower)
                self.assertIn("unrestored items: plugin.json", err_lower)
                self.assertIn(str(backup_dir).lower(), err_lower)
                self.assertIn("[sync cleanup failed]", err_lower)
                self.assertIn(str(stage_dir).lower(), err_lower)

                tx_state = json.loads((deploy_parent / ".flow-video-director.tx.json").read_text(encoding="utf-8"))
                self.assertEqual(tx_state["phase"], "rollback_incomplete")
                self.assertIn("plugin.json", tx_state["unrestoredItems"])
                self.assertIn(str(stage_dir), tx_state["staleStages"])
            finally:
                stop_watch.set()
                watcher.join(timeout=5)
                for h in installed_handles + stage_handles:
                    _win_close_handle(h)
                if pad_file.exists():
                    pad_file.unlink()

            # Release locks (NO manual deletion of backup/stage/tx); lock README.md briefly to prove retry restores 0.1.0-old first
            readme_lock = _win_open_handle(target_dir / "README.md", GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING)
            try:
                res_recover = _run_sync(sync_script, target_dir)
                self.assertNotEqual(res_recover.returncode, 0)
            finally:
                _win_close_handle(readme_lock)

            self.assertEqual(json.loads((target_dir / "plugin.json").read_text(encoding="utf-8"))["version"], "0.1.0-old")
            self.assertEqual((target_dir / "README.md").read_text(encoding="utf-8"), "OLD_MIRROR=0.1.0-old\n")
            self.assertTrue((target_dir / "skills" / "old_only.txt").is_file())
            self.assertFalse(backup_dir.exists(), "backup must be removed after complete mirror restoration")
            self.assertFalse(stage_dir.exists(), "stale stage must be swept on locked retry")

            # Final clean retry completes upgrade cleanly with zero leftovers
            res_final = _run_sync(sync_script, target_dir)
            _win_close_handle(dir_watch_handle)
            self.assertEqual(res_final.returncode, 0, res_final.stdout + res_final.stderr)
            self.assertEqual(json.loads((target_dir / "plugin.json").read_text(encoding="utf-8"))["version"], "0.2.0-new")
            self.assertEqual((target_dir / "README.md").read_text(encoding="utf-8"), "VERSION=0.2.0-new\n")
            self.assertEqual(list(deploy_parent.glob(".flow-video-director.*")), [])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_tier2_rollback_rejects_unowned_backup_and_invalid_journal_entries(self):
        with tempfile.TemporaryDirectory(prefix="fvd_sync_p0_guard_") as tmp_str:
            tmp = Path(tmp_str)
            mock_src = tmp / "mock_src" / "flow-video-director"
            _build_mock_source(mock_src, version="0.2.0-new")
            sync_script = mock_src / "sync-plugin.ps1"

            # External sentinels outside deploy_parent that must remain untouched
            ext_backup = tmp / "external_backup_sentinel"
            ext_backup.mkdir()
            ext_backup_file = ext_backup / "sentinel.txt"
            ext_backup_file.write_text("EXTERNAL_BACKUP_SENTINEL", encoding="utf-8")
            (ext_backup / "plugin.json").write_text(
                json.dumps({"name": "flow-video-director", "version": "9.9.9-ext"}, indent=2),
                encoding="utf-8",
            )

            ext_stage = tmp / "external_stage_sentinel"
            ext_stage.mkdir()
            ext_stage_file = ext_stage / "keep.txt"
            ext_stage_file.write_text("EXTERNAL_STAGE_SENTINEL", encoding="utf-8")

            # Case 1: External backupDir in Tier-2 journal (both absent target & existing target)
            for idx, with_target in enumerate((False, True)):
                dp = tmp / f"deploy_ext_bk_{idx}"
                dp.mkdir()
                td = dp / "flow-video-director"
                if with_target:
                    _build_old_mirror(td, version="0.1.0-old")
                tx_path = dp / ".flow-video-director.tx.json"
                tx_payload = json.dumps({
                    "version": 1,
                    "plugin": "flow-video-director",
                    "runId": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                    "target": str(td.resolve()),
                    "tier": "tier2",
                    "phase": "tier2_rollback",
                    "stageDir": str((dp / ".flow-video-director.stage.aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa").resolve()),
                    "backupDir": str(ext_backup.resolve()),
                    "originalEntries": ["plugin.json", "sentinel.txt"],
                    "backedUp": ["plugin.json", "sentinel.txt"],
                    "installed": ["plugin.json"],
                    "staleStages": [],
                })
                tx_path.write_text(tx_payload, encoding="utf-8")

                for dry in (True, False):
                    res = _run_sync(sync_script, td, dry_run=dry)
                    self.assertNotEqual(res.returncode, 0, f"dry={dry} should reject external backupDir: {res.stdout}\n{res.stderr}")
                self.assertEqual(ext_backup_file.read_text(encoding="utf-8"), "EXTERNAL_BACKUP_SENTINEL")
                self.assertTrue((ext_backup / "plugin.json").is_file())
                self.assertEqual(tx_path.read_text(encoding="utf-8"), tx_payload)
                if not with_target:
                    self.assertFalse(td.exists(), "must not create target dir before backup ownership validation")
                else:
                    self.assertEqual(json.loads((td / "plugin.json").read_text(encoding="utf-8"))["version"], "0.1.0-old")

            # Case 2: Reparse-point (junction) backupDir inside deploy_parent pointing to external sentinel
            dp_j = tmp / "deploy_junc_bk"
            dp_j.mkdir()
            td_j = dp_j / "flow-video-director"
            _build_old_mirror(td_j, version="0.1.0-old")
            bk_junc = dp_j / ".flow-video-director.backup.bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
            _mk_junction(bk_junc, ext_backup)
            try:
                tx_j = dp_j / ".flow-video-director.tx.json"
                tx_j_payload = json.dumps({
                    "version": 1,
                    "plugin": "flow-video-director",
                    "runId": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                    "target": str(td_j.resolve()),
                    "tier": "tier2",
                    "phase": "rollback_incomplete",
                    "stageDir": str((dp_j / ".flow-video-director.stage.bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb").resolve()),
                    "backupDir": str(bk_junc),
                    "originalEntries": ["plugin.json", "sentinel.txt"],
                    "backedUp": ["sentinel.txt"],
                    "installed": ["plugin.json"],
                    "staleStages": [],
                })
                tx_j.write_text(tx_j_payload, encoding="utf-8")
                for dry in (True, False):
                    res = _run_sync(sync_script, td_j, dry_run=dry)
                    self.assertNotEqual(res.returncode, 0, f"dry={dry} should reject junction backupDir: {res.stdout}\n{res.stderr}")
                self.assertEqual(ext_backup_file.read_text(encoding="utf-8"), "EXTERNAL_BACKUP_SENTINEL")
                self.assertTrue((ext_backup / "plugin.json").is_file())
                self.assertEqual(tx_j.read_text(encoding="utf-8"), tx_j_payload)
            finally:
                subprocess.run(["cmd", "/c", "rmdir", str(bk_junc)], capture_output=True)

            # Case 3: Traversal / non-direct-child entry names in journal (targeting sibling sentinel file)
            dp_tr = tmp / "deploy_traversal"
            dp_tr.mkdir()
            td_tr = dp_tr / "flow-video-director"
            _build_old_mirror(td_tr, version="0.1.0-old")
            bk_tr = dp_tr / ".flow-video-director.backup.cccccccccccccccccccccccccccccccc"
            bk_tr.mkdir()
            (bk_tr / "plugin.json").write_text(
                json.dumps({"name": "flow-video-director", "version": "0.1.0-old"}, indent=2),
                encoding="utf-8",
            )
            outside_sentinel = dp_tr / "outside_sentinel.txt"
            outside_sentinel.write_text("DO_NOT_MOVE_OUTSIDE", encoding="utf-8")
            bad_entries = [
                ("installed", ["..\\outside_sentinel.txt"]),
                ("backedUp", ["..\\outside_sentinel.txt"]),
                ("originalEntries", ["plugin.json", "sub\\nested.txt"]),
                ("installed", [str(outside_sentinel.resolve())]),
                ("installed", ["plugin.json:ads"]),
            ]
            for field_name, bad_val in bad_entries:
                tx_tr = dp_tr / ".flow-video-director.tx.json"
                doc = {
                    "version": 1,
                    "plugin": "flow-video-director",
                    "runId": "cccccccccccccccccccccccccccccccc",
                    "target": str(td_tr.resolve()),
                    "tier": "tier2",
                    "phase": "tier2_rollback",
                    "stageDir": str((dp_tr / ".flow-video-director.stage.cccccccccccccccccccccccccccccccc").resolve()),
                    "backupDir": str(bk_tr.resolve()),
                    "originalEntries": ["plugin.json", "README.md", "skills"],
                    "backedUp": ["plugin.json"],
                    "installed": ["plugin.json"],
                    "staleStages": [],
                }
                doc[field_name] = bad_val
                tx_tr_payload = json.dumps(doc)
                tx_tr.write_text(tx_tr_payload, encoding="utf-8")
                for dry in (True, False):
                    res = _run_sync(sync_script, td_tr, dry_run=dry)
                    self.assertNotEqual(res.returncode, 0, f"dry={dry} field={field_name} val={bad_val}: {res.stdout}\n{res.stderr}")
                self.assertEqual(outside_sentinel.read_text(encoding="utf-8"), "DO_NOT_MOVE_OUTSIDE")
                self.assertTrue((bk_tr / "plugin.json").is_file())
                self.assertEqual(tx_tr.read_text(encoding="utf-8"), tx_tr_payload)

            # Case 4: External stageDir in Tier-2 journal
            dp_st = tmp / "deploy_ext_stage"
            dp_st.mkdir()
            td_st = dp_st / "flow-video-director"
            _build_old_mirror(td_st, version="0.1.0-old")
            bk_st = dp_st / ".flow-video-director.backup.dddddddddddddddddddddddddddddddd"
            bk_st.mkdir()
            tx_st = dp_st / ".flow-video-director.tx.json"
            tx_st_payload = json.dumps({
                "version": 1,
                "plugin": "flow-video-director",
                "runId": "dddddddddddddddddddddddddddddddd",
                "target": str(td_st.resolve()),
                "tier": "tier2",
                "phase": "tier2_rollback",
                "stageDir": str(ext_stage.resolve()),
                "backupDir": str(bk_st.resolve()),
                "originalEntries": ["plugin.json", "README.md", "skills"],
                "backedUp": ["plugin.json"],
                "installed": ["plugin.json"],
                "staleStages": [],
            })
            tx_st.write_text(tx_st_payload, encoding="utf-8")
            for dry in (True, False):
                res = _run_sync(sync_script, td_st, dry_run=dry)
                self.assertNotEqual(res.returncode, 0, f"dry={dry} should reject external stageDir: {res.stdout}\n{res.stderr}")
            self.assertEqual(ext_stage_file.read_text(encoding="utf-8"), "EXTERNAL_STAGE_SENTINEL")
            self.assertEqual(tx_st.read_text(encoding="utf-8"), tx_st_payload)

    def test_tier2_rollback_interrupted_after_restore_is_idempotent_on_retry(self):
        with tempfile.TemporaryDirectory(prefix="fvd_sync_rb_retry_") as tmp_str:
            tmp = Path(tmp_str)
            mock_src = tmp / "mock_src" / "flow-video-director"
            _build_mock_source(mock_src, version="0.2.0-new")
            sync_script = mock_src / "sync-plugin.ps1"

            # Subcase 1: Old plugin.json already restored in target, backup empty, new plugin.json withdrawn to stage,
            # journal still in tier2_rollback with backedUp/installed unclosed.
            dp = tmp / "deploy_restored_unclosed"
            dp.mkdir()
            td = dp / "flow-video-director"
            _build_old_mirror(td, version="0.1.0-old")
            bk = dp / ".flow-video-director.backup.33333333333333333333333333333333"
            st = dp / ".flow-video-director.stage.33333333333333333333333333333333"
            bk.mkdir()
            st.mkdir()
            (st / "plugin.json").write_text(
                json.dumps({"name": "flow-video-director", "version": "0.2.0-new"}, indent=2),
                encoding="utf-8",
            )
            (dp / ".flow-video-director.tx.json").write_text(
                json.dumps({
                    "version": 1,
                    "plugin": "flow-video-director",
                    "runId": "33333333333333333333333333333333",
                    "target": str(td.resolve()),
                    "tier": "tier2",
                    "phase": "tier2_rollback",
                    "stageDir": str(st.resolve()),
                    "backupDir": str(bk.resolve()),
                    "originalEntries": ["plugin.json", "README.md", "skills"],
                    "backedUp": ["plugin.json", "README.md", "skills"],
                    "installed": ["plugin.json"],
                    "staleStages": [],
                }),
                encoding="utf-8",
            )

            res_dry = _run_sync(sync_script, td, dry_run=True)
            self.assertEqual(res_dry.returncode, 0, res_dry.stdout + res_dry.stderr)
            self.assertTrue(bk.is_dir())
            self.assertTrue((dp / ".flow-video-director.tx.json").is_file())

            # First retry with README.md locked proves recovery finalizes WITHOUT withdrawing old plugin.json
            readme_lock = _win_open_handle(td / "README.md", GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING)
            try:
                res_retry1 = _run_sync(sync_script, td)
                self.assertNotEqual(res_retry1.returncode, 0)
            finally:
                _win_close_handle(readme_lock)

            self.assertTrue((td / "plugin.json").is_file(), "retry must NOT withdraw already-restored old plugin.json")
            self.assertEqual(json.loads((td / "plugin.json").read_text(encoding="utf-8"))["version"], "0.1.0-old")
            self.assertEqual((td / "README.md").read_text(encoding="utf-8"), "OLD_MIRROR=0.1.0-old\n")
            self.assertTrue((td / "skills" / "old_only.txt").is_file())
            self.assertFalse(bk.exists(), "empty backup should be cleaned after verified rollback completion")
            self.assertFalse(st.exists(), "withdrawn stage should be cleaned after rollback completion")
            self.assertFalse((dp / ".flow-video-director.tx.json").exists())

            # Second retry completes upgrade to 0.2.0-new cleanly
            res_retry2 = _run_sync(sync_script, td)
            self.assertEqual(res_retry2.returncode, 0, res_retry2.stdout + res_retry2.stderr)
            self.assertEqual(json.loads((td / "plugin.json").read_text(encoding="utf-8"))["version"], "0.2.0-new")
            self.assertEqual(list(dp.glob(".flow-video-director.*")), [])

            # Subcase 2: Direct single-shot retry from the same unclosed state upgrades directly without withdrawing plugin.json
            dp2 = tmp / "deploy_direct_retry"
            dp2.mkdir()
            td2 = dp2 / "flow-video-director"
            _build_old_mirror(td2, version="0.1.0-old")
            bk2 = dp2 / ".flow-video-director.backup.34343434343434343434343434343434"
            st2 = dp2 / ".flow-video-director.stage.34343434343434343434343434343434"
            bk2.mkdir()
            st2.mkdir()
            (st2 / "plugin.json").write_text(
                json.dumps({"name": "flow-video-director", "version": "0.2.0-new"}, indent=2),
                encoding="utf-8",
            )
            (dp2 / ".flow-video-director.tx.json").write_text(
                json.dumps({
                    "version": 1,
                    "plugin": "flow-video-director",
                    "runId": "34343434343434343434343434343434",
                    "target": str(td2.resolve()),
                    "tier": "tier2",
                    "phase": "tier2_rollback",
                    "stageDir": str(st2.resolve()),
                    "backupDir": str(bk2.resolve()),
                    "originalEntries": ["plugin.json", "README.md", "skills"],
                    "backedUp": ["plugin.json", "README.md", "skills"],
                    "installed": ["plugin.json"],
                    "staleStages": [],
                }),
                encoding="utf-8",
            )
            res_direct = _run_sync(sync_script, td2)
            self.assertEqual(res_direct.returncode, 0, res_direct.stdout + res_direct.stderr)
            self.assertEqual(json.loads((td2 / "plugin.json").read_text(encoding="utf-8"))["version"], "0.2.0-new")
            self.assertEqual(list(dp2.glob(".flow-video-director.*")), [])

            # Subcase 3: Partial restore interruption (old plugin.json already restored, old skills still in backup & occupied
            # by locked new skills on retry 1 -> retry 1 must keep old plugin.json & persist progress -> retry 2 upgrades)
            dp3 = tmp / "deploy_partial_restore_retry"
            dp3.mkdir()
            td3 = dp3 / "flow-video-director"
            _build_old_mirror(td3, version="0.1.0-old")
            bk3 = dp3 / ".flow-video-director.backup.35353535353535353535353535353535"
            st3 = dp3 / ".flow-video-director.stage.35353535353535353535353535353535"
            bk3.mkdir()
            st3.mkdir()
            shutil.move(str(td3 / "skills"), str(bk3 / "skills"))
            (td3 / "skills").mkdir()
            locked_new_skill = td3 / "skills" / "marker.txt"
            locked_new_skill.write_text("NEW_LOCKED", encoding="utf-8")
            (dp3 / ".flow-video-director.tx.json").write_text(
                json.dumps({
                    "version": 1,
                    "plugin": "flow-video-director",
                    "runId": "35353535353535353535353535353535",
                    "target": str(td3.resolve()),
                    "tier": "tier2",
                    "phase": "tier2_rollback",
                    "stageDir": str(st3.resolve()),
                    "backupDir": str(bk3.resolve()),
                    "originalEntries": ["plugin.json", "README.md", "skills"],
                    "backedUp": ["plugin.json", "README.md", "skills"],
                    "installed": ["plugin.json", "skills"],
                    "staleStages": [],
                }),
                encoding="utf-8",
            )
            sk_lock = _win_open_handle(locked_new_skill, GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING)
            try:
                res_p1 = _run_sync(sync_script, td3)
                self.assertNotEqual(res_p1.returncode, 0)
                self.assertEqual(json.loads((td3 / "plugin.json").read_text(encoding="utf-8"))["version"], "0.1.0-old")
                tx_mid = json.loads((dp3 / ".flow-video-director.tx.json").read_text(encoding="utf-8"))
                self.assertEqual(tx_mid["phase"], "rollback_incomplete")
                self.assertNotIn("plugin.json", tx_mid["installed"])
                self.assertIn("skills", tx_mid["backedUp"])
            finally:
                _win_close_handle(sk_lock)

            res_p2 = _run_sync(sync_script, td3)
            self.assertEqual(res_p2.returncode, 0, res_p2.stdout + res_p2.stderr)
            self.assertEqual(json.loads((td3 / "plugin.json").read_text(encoding="utf-8"))["version"], "0.2.0-new")
            self.assertEqual(list(dp3.glob(".flow-video-director.*")), [])

    def test_first_install_interrupted_before_publish_recovers_and_cleans_up(self):
        with tempfile.TemporaryDirectory(prefix="fvd_sync_first_install_") as tmp_str:
            tmp = Path(tmp_str)
            mock_src = tmp / "mock_src" / "flow-video-director"
            _build_mock_source(mock_src, version="0.2.0-new")
            sync_script = mock_src / "sync-plugin.ps1"

            # Subcase 1: All 8 distribution items staged, Tier-1 journal persisted with empty backupDir, target absent
            dp = tmp / "deploy_first_complete"
            dp.mkdir()
            td = dp / "flow-video-director"
            st = dp / ".flow-video-director.stage.44444444444444444444444444444444"
            st.mkdir()
            for item in ("plugin.json", "README.md", "LICENSE", "setup_tools.ps1", "assets", "rules", "skills", "schemas"):
                src_item = mock_src / item
                dst_item = st / item
                if src_item.is_dir():
                    shutil.copytree(src_item, dst_item, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"))
                else:
                    shutil.copy2(src_item, dst_item)
            (dp / ".flow-video-director.tx.json").write_text(
                json.dumps({
                    "version": 1,
                    "plugin": "flow-video-director",
                    "runId": "44444444444444444444444444444444",
                    "target": str(td.resolve()),
                    "tier": "tier1",
                    "phase": "tier1_moving_stage_to_target",
                    "stageDir": str(st.resolve()),
                    "backupDir": "",
                    "staleStages": [],
                }),
                encoding="utf-8",
            )
            self.assertFalse(td.exists())

            res_dry = _run_sync(sync_script, td, dry_run=True)
            self.assertEqual(res_dry.returncode, 0, res_dry.stdout + res_dry.stderr)
            self.assertFalse(td.exists(), "DryRun must not publish stage")
            self.assertTrue(st.is_dir())

            res_run = _run_sync(sync_script, td)
            self.assertEqual(res_run.returncode, 0, res_run.stdout + res_run.stderr)
            self.assertTrue(td.is_dir())
            self.assertEqual(json.loads((td / "plugin.json").read_text(encoding="utf-8"))["version"], "0.2.0-new")
            for item in ("plugin.json", "README.md", "LICENSE", "setup_tools.ps1", "assets", "rules", "skills", "schemas"):
                self.assertTrue((td / item).exists(), f"missing installed item {item}")
            self.assertFalse((td / "skills" / "__pycache__").exists())
            self.assertEqual(list(dp.glob(".flow-video-director.*")), [])

            # Subcase 2: Incomplete owned stage on interrupted first install (target & backup absent)
            dp2 = tmp / "deploy_first_incomplete"
            dp2.mkdir()
            td2 = dp2 / "flow-video-director"
            st2 = dp2 / ".flow-video-director.stage.45454545454545454545454545454545"
            st2.mkdir()
            (st2 / "partial.txt").write_text("INCOMPLETE", encoding="utf-8")
            (dp2 / ".flow-video-director.tx.json").write_text(
                json.dumps({
                    "version": 1,
                    "plugin": "flow-video-director",
                    "runId": "45454545454545454545454545454545",
                    "target": str(td2.resolve()),
                    "tier": "tier1",
                    "phase": "tier1_moving_stage_to_target",
                    "stageDir": str(st2.resolve()),
                    "backupDir": "",
                    "staleStages": [],
                }),
                encoding="utf-8",
            )
            res_run2 = _run_sync(sync_script, td2)
            self.assertEqual(res_run2.returncode, 0, res_run2.stdout + res_run2.stderr)
            self.assertEqual(json.loads((td2 / "plugin.json").read_text(encoding="utf-8"))["version"], "0.2.0-new")
            self.assertEqual(list(dp2.glob(".flow-video-director.*")), [])

    def test_unjournaled_recovery_preserves_ambiguous_manual_backup_dirs(self):
        with tempfile.TemporaryDirectory(prefix="fvd_sync_manual_bk_") as tmp_str:
            tmp = Path(tmp_str)
            mock_src = tmp / "mock_src" / "flow-video-director"
            _build_mock_source(mock_src, version="0.2.0-new")
            sync_script = mock_src / "sync-plugin.ps1"

            # Case 1: Healthy target + manual retention dir with same backup prefix lacking plugin.json
            dp1 = tmp / "deploy_manual_no_manifest"
            dp1.mkdir()
            td1 = dp1 / "flow-video-director"
            _build_old_mirror(td1, version="0.1.0-old")
            manual1 = dp1 / ".flow-video-director.backup.manual_keep"
            manual1.mkdir()
            (manual1 / "notes.txt").write_text("KEEP_MANUAL_NOTES", encoding="utf-8")
            (manual1 / "README.md").write_text("MANUAL_README_CONTENT", encoding="utf-8")

            for dry in (True, False):
                res = _run_sync(sync_script, td1, dry_run=dry)
                combined = (res.stdout + "\n" + res.stderr).lower()
                self.assertNotEqual(res.returncode, 0, f"dry={dry} must refuse unverified manual backup: {combined}")
                self.assertIn(str(manual1).lower(), combined)
                self.assertIn(str(td1).lower(), combined)
            self.assertEqual(json.loads((td1 / "plugin.json").read_text(encoding="utf-8"))["version"], "0.1.0-old")
            self.assertEqual((td1 / "README.md").read_text(encoding="utf-8"), "OLD_MIRROR=0.1.0-old\n")
            self.assertTrue((td1 / "skills" / "old_only.txt").is_file())
            self.assertEqual((manual1 / "notes.txt").read_text(encoding="utf-8"), "KEEP_MANUAL_NOTES")
            self.assertEqual((manual1 / "README.md").read_text(encoding="utf-8"), "MANUAL_README_CONTENT")
            self.assertFalse((dp1 / ".flow-video-director.tx.json").exists())

            # Case 2: Healthy target + manual retention dir with same backup prefix ALSO containing valid plugin.json
            dp2 = tmp / "deploy_manual_with_manifest"
            dp2.mkdir()
            td2 = dp2 / "flow-video-director"
            _build_old_mirror(td2, version="0.1.0-old")
            manual2 = dp2 / ".flow-video-director.backup.manual_v009"
            _build_old_mirror(manual2, version="0.0.9-archive")

            for dry in (True, False):
                res = _run_sync(sync_script, td2, dry_run=dry)
                combined = (res.stdout + "\n" + res.stderr).lower()
                self.assertNotEqual(res.returncode, 0, f"dry={dry} must refuse ambiguous dual-manifest state: {combined}")
                self.assertIn(str(manual2).lower(), combined)
                self.assertIn(str(td2).lower(), combined)
            self.assertEqual(json.loads((td2 / "plugin.json").read_text(encoding="utf-8"))["version"], "0.1.0-old")
            self.assertEqual(json.loads((manual2 / "plugin.json").read_text(encoding="utf-8"))["version"], "0.0.9-archive")
            self.assertEqual((manual2 / "README.md").read_text(encoding="utf-8"), "OLD_MIRROR=0.0.9-archive\n")
            self.assertFalse((dp2 / ".flow-video-director.tx.json").exists())

            # Case 3: Foreign target dir (lacking plugin.json, has non-plugin file) + manual backup with valid plugin.json
            dp3 = tmp / "deploy_foreign_plus_manual"
            dp3.mkdir()
            td3 = dp3 / "flow-video-director"
            td3.mkdir()
            (td3 / "user_doc.txt").write_text("KEEP_USER_DOC", encoding="utf-8")
            manual3 = dp3 / ".flow-video-director.backup.manual_copy"
            _build_old_mirror(manual3, version="0.0.9-archive")

            for dry in (True, False):
                res = _run_sync(sync_script, td3, dry_run=dry)
                combined = (res.stdout + "\n" + res.stderr).lower()
                self.assertNotEqual(res.returncode, 0, f"dry={dry} must refuse ambiguous foreign target + manual backup: {combined}")
                self.assertIn(str(manual3).lower(), combined)
                self.assertIn(str(td3).lower(), combined)
            self.assertEqual((td3 / "user_doc.txt").read_text(encoding="utf-8"), "KEEP_USER_DOC")
            self.assertEqual(json.loads((manual3 / "plugin.json").read_text(encoding="utf-8"))["version"], "0.0.9-archive")
            self.assertFalse((dp3 / ".flow-video-director.tx.json").exists())

    def test_backup_cleanup_failure_persists_ownership_and_cleans_on_retry(self):
        with tempfile.TemporaryDirectory(prefix="fvd_sync_bk_cleanup_") as tmp_str:
            tmp = Path(tmp_str)
            mock_src = tmp / "mock_src" / "flow-video-director"
            _build_mock_source(mock_src, version="0.2.0-new")
            sync_script = mock_src / "sync-plugin.ps1"

            # Subcase 1: Exact R5-P1-1 — empty backup dir locked during tier2_rollback cleanup
            dp1 = tmp / "deploy_rb_bk_lock"
            dp1.mkdir()
            td1 = dp1 / "flow-video-director"
            _build_old_mirror(td1, version="0.1.0-old")
            bk1 = dp1 / ".flow-video-director.backup.55555555555555555555555555555555"
            st1 = dp1 / ".flow-video-director.stage.55555555555555555555555555555555"
            bk1.mkdir()
            st1.mkdir()
            tx1 = dp1 / ".flow-video-director.tx.json"
            tx1.write_text(
                json.dumps({
                    "version": 1,
                    "plugin": "flow-video-director",
                    "runId": "55555555555555555555555555555555",
                    "target": str(td1.resolve()),
                    "tier": "tier2",
                    "phase": "tier2_rollback",
                    "stageDir": str(st1.resolve()),
                    "backupDir": str(bk1.resolve()),
                    "originalEntries": ["plugin.json", "README.md", "skills"],
                    "backedUp": ["plugin.json", "README.md", "skills"],
                    "installed": ["plugin.json"],
                    "staleStages": [],
                }),
                encoding="utf-8",
            )

            bk1_lock = _win_open_handle(
                bk1, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS
            )
            try:
                res_locked = _run_sync(sync_script, td1)
                self.assertEqual(res_locked.returncode, 0, res_locked.stdout + res_locked.stderr)
                self.assertIn("[sync cleanup failed]", res_locked.stderr.lower())
                self.assertTrue(bk1.is_dir(), "locked empty backup must still exist")
                self.assertTrue(tx1.is_file(), "journal ownership must be persisted when backup cleanup fails")
                tx1_data = json.loads(tx1.read_text(encoding="utf-8"))
                self.assertEqual(tx1_data["phase"], "cleanup_pending")
                self.assertIn(str(bk1.resolve()), tx1_data.get("staleBackups", []))
                self.assertEqual(json.loads((td1 / "plugin.json").read_text(encoding="utf-8"))["version"], "0.2.0-new")

                # While still locked, DryRun & retry must NOT fail with [SYNC RECOVERY AMBIGUOUS]
                res_dry_still_locked = _run_sync(sync_script, td1, dry_run=True)
                self.assertEqual(res_dry_still_locked.returncode, 0, res_dry_still_locked.stdout + res_dry_still_locked.stderr)
                res_retry_still_locked = _run_sync(sync_script, td1)
                self.assertEqual(res_retry_still_locked.returncode, 0, res_retry_still_locked.stdout + res_retry_still_locked.stderr)
                self.assertTrue(tx1.is_file())
                self.assertIn(str(bk1.resolve()), json.loads(tx1.read_text(encoding="utf-8")).get("staleBackups", []))
            finally:
                _win_close_handle(bk1_lock)

            # After unlock: DryRun succeeds without mutating disk; formal retry removes stale backup & tx
            res_dry_unlocked = _run_sync(sync_script, td1, dry_run=True)
            self.assertEqual(res_dry_unlocked.returncode, 0, res_dry_unlocked.stdout + res_dry_unlocked.stderr)
            self.assertTrue(bk1.is_dir(), "DryRun must not remove stale backup")
            self.assertTrue(tx1.is_file(), "DryRun must not remove cleanup_pending journal")

            res_clean = _run_sync(sync_script, td1)
            self.assertEqual(res_clean.returncode, 0, res_clean.stdout + res_clean.stderr)
            self.assertIn("[sync cleanup] removed stale backup directory", res_clean.stdout.lower())
            self.assertFalse(bk1.exists())
            self.assertFalse(tx1.exists())
            self.assertEqual(list(dp1.glob(".flow-video-director.*")), [])

            # Subcase 2: Normal Tier-1 commit obsolete backup cleanup failure persists ownership & cleans after unlock
            dp2 = tmp / "deploy_t1_commit_bk_lock"
            dp2.mkdir()
            td2 = dp2 / "flow-video-director"
            _build_old_mirror(td2, version="0.1.0-old")
            bulk_dir = td2 / "skills" / "bulk_old"
            bulk_dir.mkdir(parents=True)
            for idx in range(150):
                (bulk_dir / f"f_{idx:03d}.txt").write_text("BULK", encoding="utf-8")

            t1_bk_locked = threading.Event()
            t1_stop = threading.Event()
            t1_handles = []
            t1_bk_paths = []

            def lock_t1_backup():
                deadline = time.monotonic() + 25.0
                while not t1_stop.is_set() and time.monotonic() < deadline:
                    for bk in dp2.glob(".flow-video-director.backup.*"):
                        try:
                            h = _win_open_handle(
                                bk, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS
                            )
                            t1_handles.append(h)
                            t1_bk_paths.append(bk)
                            t1_bk_locked.set()
                            return
                        except OSError:
                            pass
                    time.sleep(0.001)

            w_t1 = threading.Thread(target=lock_t1_backup, daemon=True)
            w_t1.start()
            try:
                res_t1 = _run_sync(sync_script, td2)
                self.assertEqual(res_t1.returncode, 0, res_t1.stdout + res_t1.stderr)
                self.assertTrue(t1_bk_locked.is_set(), "watcher should have locked Tier-1 obsolete backup dir")
                self.assertIn("[sync cleanup failed]", res_t1.stderr.lower())
                tx2 = dp2 / ".flow-video-director.tx.json"
                self.assertTrue(tx2.is_file(), "Tier-1 commit backup cleanup failure must persist cleanup_pending")
                tx2_data = json.loads(tx2.read_text(encoding="utf-8"))
                self.assertEqual(tx2_data["phase"], "cleanup_pending")
                self.assertIn(str(t1_bk_paths[0].resolve()), tx2_data.get("staleBackups", []))
            finally:
                t1_stop.set()
                w_t1.join(timeout=5)
                for h in t1_handles:
                    _win_close_handle(h)

            res_t1_dry = _run_sync(sync_script, td2, dry_run=True)
            self.assertEqual(res_t1_dry.returncode, 0, res_t1_dry.stdout + res_t1_dry.stderr)
            res_t1_retry = _run_sync(sync_script, td2)
            self.assertEqual(res_t1_retry.returncode, 0, res_t1_retry.stdout + res_t1_retry.stderr)
            self.assertEqual(json.loads((td2 / "plugin.json").read_text(encoding="utf-8"))["version"], "0.2.0-new")
            self.assertEqual(list(dp2.glob(".flow-video-director.*")), [])

            # Subcase 3: Normal Tier-2 commit obsolete backup cleanup failure persists ownership & cleans after unlock
            dp3 = tmp / "deploy_t2_commit_bk_lock"
            dp3.mkdir()
            td3 = dp3 / "flow-video-director"
            _build_old_mirror(td3, version="0.1.0-old")
            td3_host_handle = _win_open_handle(
                td3, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS
            )
            t2_bk_locked = threading.Event()
            t2_stop = threading.Event()
            t2_handles = []
            t2_bk_paths = []

            def lock_t2_backup():
                deadline = time.monotonic() + 25.0
                while not t2_stop.is_set() and time.monotonic() < deadline:
                    for bk in dp3.glob(".flow-video-director.backup.*"):
                        try:
                            h = _win_open_handle(
                                bk, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS
                            )
                            t2_handles.append(h)
                            t2_bk_paths.append(bk)
                            t2_bk_locked.set()
                            return
                        except OSError:
                            pass
                    time.sleep(0.001)

            w_t2 = threading.Thread(target=lock_t2_backup, daemon=True)
            w_t2.start()
            try:
                res_t2 = _run_sync(sync_script, td3)
                self.assertEqual(res_t2.returncode, 0, res_t2.stdout + res_t2.stderr)
                self.assertTrue(t2_bk_locked.is_set(), "watcher should have locked Tier-2 obsolete backup dir")
                self.assertIn("[sync cleanup failed]", res_t2.stderr.lower())
                tx3 = dp3 / ".flow-video-director.tx.json"
                self.assertTrue(tx3.is_file(), "Tier-2 commit backup cleanup failure must persist cleanup_pending")
                tx3_data = json.loads(tx3.read_text(encoding="utf-8"))
                self.assertEqual(tx3_data["phase"], "cleanup_pending")
                self.assertIn(str(t2_bk_paths[0].resolve()), tx3_data.get("staleBackups", []))
            finally:
                t2_stop.set()
                w_t2.join(timeout=5)
                for h in t2_handles:
                    _win_close_handle(h)
                _win_close_handle(td3_host_handle)

            res_t2_retry = _run_sync(sync_script, td3)
            self.assertEqual(res_t2_retry.returncode, 0, res_t2_retry.stdout + res_t2_retry.stderr)
            self.assertEqual(json.loads((td3 / "plugin.json").read_text(encoding="utf-8"))["version"], "0.2.0-new")
            self.assertEqual(list(dp3.glob(".flow-video-director.*")), [])

            # Subcase 4: Security non-regression — unowned staleBackups (external dir & junction) AND coexisting manual backup rejected
            dp4 = tmp / "deploy_stale_bk_security"
            dp4.mkdir()
            td4 = dp4 / "flow-video-director"
            _build_old_mirror(td4, version="0.1.0-old")
            ext_sentinel = tmp / "external_stale_backup_sentinel"
            ext_sentinel.mkdir()
            ext_file = ext_sentinel / "keep.txt"
            ext_file.write_text("KEEP_EXTERNAL_SENTINEL", encoding="utf-8")
            junc_bk = dp4 / ".flow-video-director.backup.eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"
            _mk_junction(junc_bk, ext_sentinel)
            tx4 = dp4 / ".flow-video-director.tx.json"
            try:
                for bad_bk in (str(ext_sentinel.resolve()), str(junc_bk.resolve())):
                    tx4.write_text(
                        json.dumps({
                            "version": 1,
                            "plugin": "flow-video-director",
                            "runId": "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee",
                            "target": str(td4.resolve()),
                            "tier": "cleanup",
                            "phase": "cleanup_pending",
                            "stageDir": "",
                            "backupDir": "",
                            "staleStages": [],
                            "staleBackups": [bad_bk],
                        }),
                        encoding="utf-8",
                    )
                    for dry in (True, False):
                        res_bad = _run_sync(sync_script, td4, dry_run=dry)
                        self.assertNotEqual(res_bad.returncode, 0, f"dry={dry} must reject unowned staleBackups={bad_bk}")
                    self.assertEqual(ext_file.read_text(encoding="utf-8"), "KEEP_EXTERNAL_SENTINEL")
            finally:
                subprocess.run(["cmd", "/c", "rmdir", str(junc_bk)], capture_output=True)

            # Coexisting manual backup alongside valid cleanup_pending must STILL be rejected and preserved
            owned_stale_bk = dp4 / ".flow-video-director.backup.56565656565656565656565656565656"
            owned_stale_bk.mkdir()
            manual_bk = dp4 / ".flow-video-director.backup.manual_keep"
            manual_bk.mkdir()
            (manual_bk / "notes.txt").write_text("KEEP_MANUAL", encoding="utf-8")
            tx4.write_text(
                json.dumps({
                    "version": 1,
                    "plugin": "flow-video-director",
                    "runId": "56565656565656565656565656565656",
                    "target": str(td4.resolve()),
                    "tier": "cleanup",
                    "phase": "cleanup_pending",
                    "stageDir": "",
                    "backupDir": "",
                    "staleStages": [],
                    "staleBackups": [str(owned_stale_bk.resolve())],
                }),
                encoding="utf-8",
            )
            for dry in (True, False):
                res_coexist = _run_sync(sync_script, td4, dry_run=dry)
                self.assertNotEqual(res_coexist.returncode, 0, f"dry={dry} must reject unjournaled manual backup coexisting with cleanup_pending")
                self.assertIn("[sync recovery ambiguous]", (res_coexist.stdout + res_coexist.stderr).lower())
            self.assertEqual((manual_bk / "notes.txt").read_text(encoding="utf-8"), "KEEP_MANUAL")
            self.assertTrue(owned_stale_bk.is_dir(), "must not mutate owned stale backup when ambiguous manual backup coexists")

            # Non-empty staleBackups when target lacks valid plugin.json must be refused before disk mutation
            dp5 = tmp / "deploy_stale_bk_no_manifest"
            dp5.mkdir()
            td5 = dp5 / "flow-video-director"
            td5.mkdir()
            nonempty_bk = dp5 / ".flow-video-director.backup.57575757575757575757575757575757"
            _build_old_mirror(nonempty_bk, version="0.1.0-old")
            (dp5 / ".flow-video-director.tx.json").write_text(
                json.dumps({
                    "version": 1,
                    "plugin": "flow-video-director",
                    "runId": "57575757575757575757575757575757",
                    "target": str(td5.resolve()),
                    "tier": "cleanup",
                    "phase": "cleanup_pending",
                    "stageDir": "",
                    "backupDir": "",
                    "staleStages": [],
                    "staleBackups": [str(nonempty_bk.resolve())],
                }),
                encoding="utf-8",
            )
            for dry in (True, False):
                res_ne = _run_sync(sync_script, td5, dry_run=dry)
                self.assertNotEqual(res_ne.returncode, 0, f"dry={dry} must refuse deleting non-empty stale backup when target lacks manifest")
            self.assertEqual(json.loads((nonempty_bk / "plugin.json").read_text(encoding="utf-8"))["version"], "0.1.0-old")

    def test_preexisting_empty_target_tier2_first_install_recovery_and_retry(self):
        with tempfile.TemporaryDirectory(prefix="fvd_sync_empty_t2_") as tmp_str:
            tmp = Path(tmp_str)
            mock_src = tmp / "mock_src" / "flow-video-director"
            _build_mock_source(mock_src, version="0.2.0-new")
            sync_script = mock_src / "sync-plugin.ps1"

            # Subcase 1: Exact R5-P1-2 — legacy journal (no targetWasEmpty field), target holds only new plugin.json,
            # backup empty, host directory handle keeps target in Tier-2 across recovery + fresh install
            dp1 = tmp / "deploy_r5_exact"
            dp1.mkdir()
            td1 = dp1 / "flow-video-director"
            td1.mkdir()
            (td1 / "plugin.json").write_text(
                json.dumps({"name": "flow-video-director", "version": "0.2.0-new"}, indent=2),
                encoding="utf-8",
            )
            bk1 = dp1 / ".flow-video-director.backup.66666666666666666666666666666666"
            st1 = dp1 / ".flow-video-director.stage.66666666666666666666666666666666"
            bk1.mkdir()
            st1.mkdir()
            (dp1 / ".flow-video-director.tx.json").write_text(
                json.dumps({
                    "version": 1,
                    "plugin": "flow-video-director",
                    "runId": "66666666666666666666666666666666",
                    "target": str(td1.resolve()),
                    "tier": "tier2",
                    "phase": "tier2_installing",
                    "stageDir": str(st1.resolve()),
                    "backupDir": str(bk1.resolve()),
                    "originalEntries": [],
                    "backedUp": [],
                    "installed": ["plugin.json"],
                    "staleStages": [],
                }),
                encoding="utf-8",
            )

            host_h1 = _win_open_handle(
                td1, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS
            )
            try:
                res_dry1 = _run_sync(sync_script, td1, dry_run=True)
                self.assertEqual(res_dry1.returncode, 0, res_dry1.stdout + res_dry1.stderr)
                self.assertTrue((td1 / "plugin.json").is_file(), "DryRun must not mutate disk")
                self.assertTrue((dp1 / ".flow-video-director.tx.json").is_file())

                res_run1 = _run_sync(sync_script, td1)
                self.assertEqual(res_run1.returncode, 0, res_run1.stdout + res_run1.stderr)
            finally:
                _win_close_handle(host_h1)

            self.assertEqual(json.loads((td1 / "plugin.json").read_text(encoding="utf-8"))["version"], "0.2.0-new")
            for item in ("plugin.json", "README.md", "LICENSE", "setup_tools.ps1", "assets", "rules", "skills", "schemas"):
                self.assertTrue((td1 / item).exists(), f"missing installed item {item}")
            self.assertEqual(list(dp1.glob(".flow-video-director.*")), [])

            # Subcase 2: Pre-existing empty target under host handle with live Tier-2 install failure (locked staged README.md)
            # -> live rollback verifies empty target and persists targetWasEmpty=true -> retry completes fresh Tier-2 install
            dp2 = tmp / "deploy_live_empty_t2"
            dp2.mkdir()
            td2 = dp2 / "flow-video-director"
            td2.mkdir()
            pad_file = mock_src / "assets" / "pad_empty_t2.bin"
            pad_file.write_bytes(b"\x00" * (16 * 1024 * 1024))

            host_h2 = _win_open_handle(
                td2, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS
            )
            try:
                st_locked = threading.Event()
                st_stop = threading.Event()
                st_handles = []
                saw_target_was_empty = threading.Event()

                def lock_staged_readme_for_empty_t2():
                    deadline = time.monotonic() + 25.0
                    while not st_stop.is_set() and time.monotonic() < deadline:
                        if not st_locked.is_set():
                            for stage in dp2.glob(".flow-video-director.stage.*"):
                                readme = stage / "README.md"
                                if readme.is_file():
                                    try:
                                        st_handles.append(_win_open_handle(readme, GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING))
                                        st_locked.set()
                                        break
                                    except OSError:
                                        pass
                        else:
                            if (td2 / "plugin.json").is_file():
                                tx_p = dp2 / ".flow-video-director.tx.json"
                                if tx_p.is_file():
                                    try:
                                        d = json.loads(tx_p.read_text(encoding="utf-8"))
                                        if d.get("tier") == "tier2" and d.get("targetWasEmpty") is True:
                                            saw_target_was_empty.set()
                                            return
                                    except Exception:
                                        pass
                        time.sleep(0.005)

                w_empty = threading.Thread(target=lock_staged_readme_for_empty_t2, daemon=True)
                w_empty.start()
                try:
                    res_live_fail = _run_sync(sync_script, td2)
                    self.assertNotEqual(res_live_fail.returncode, 0)
                finally:
                    st_stop.set()
                    w_empty.join(timeout=5)
                    for h in st_handles:
                        _win_close_handle(h)
                    if pad_file.exists():
                        pad_file.unlink()

                self.assertTrue(st_locked.is_set(), "watcher should have locked staged README.md")
                self.assertTrue(saw_target_was_empty.is_set(), "live Tier-2 on empty target must persist targetWasEmpty=true")
                self.assertEqual(list(td2.iterdir()), [], "live Tier-2 rollback on pre-existing empty target must restore empty directory")
                self.assertEqual(list(dp2.glob(".flow-video-director.backup.*")), [])

                # Immediate retry while host STILL holds directory handle installs all 8 items & sweeps stale stage
                res_live_ok = _run_sync(sync_script, td2)
                self.assertEqual(res_live_ok.returncode, 0, res_live_ok.stdout + res_live_ok.stderr)
            finally:
                _win_close_handle(host_h2)

            self.assertEqual(json.loads((td2 / "plugin.json").read_text(encoding="utf-8"))["version"], "0.2.0-new")
            self.assertEqual(list(dp2.glob(".flow-video-director.*")), [])

            # Subcase 3: Empty-target Tier-2 rollback itself interrupted by locked plugin.json, then consecutive retry
            dp3 = tmp / "deploy_empty_t2_rollback_retry"
            dp3.mkdir()
            td3 = dp3 / "flow-video-director"
            td3.mkdir()
            (td3 / "plugin.json").write_text(
                json.dumps({"name": "flow-video-director", "version": "0.2.0-new"}, indent=2),
                encoding="utf-8",
            )
            bk3 = dp3 / ".flow-video-director.backup.67676767676767676767676767676767"
            st3 = dp3 / ".flow-video-director.stage.67676767676767676767676767676767"
            bk3.mkdir()
            st3.mkdir()
            tx3 = dp3 / ".flow-video-director.tx.json"
            tx3.write_text(
                json.dumps({
                    "version": 1,
                    "plugin": "flow-video-director",
                    "runId": "67676767676767676767676767676767",
                    "target": str(td3.resolve()),
                    "tier": "tier2",
                    "phase": "tier2_installing",
                    "stageDir": str(st3.resolve()),
                    "backupDir": str(bk3.resolve()),
                    "targetWasEmpty": True,
                    "originalEntries": [],
                    "backedUp": [],
                    "installed": ["plugin.json"],
                    "staleStages": [],
                }),
                encoding="utf-8",
            )

            host_h3 = _win_open_handle(
                td3, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS
            )
            try:
                pj_lock = _win_open_handle(td3 / "plugin.json", GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING)
                try:
                    res_rb1 = _run_sync(sync_script, td3)
                    self.assertNotEqual(res_rb1.returncode, 0)
                    tx3_mid = json.loads(tx3.read_text(encoding="utf-8"))
                    self.assertEqual(tx3_mid["phase"], "rollback_incomplete")
                    self.assertIs(tx3_mid["targetWasEmpty"], True)
                    self.assertIn("plugin.json", tx3_mid["installed"])
                finally:
                    _win_close_handle(pj_lock)

                res_rb2_dry = _run_sync(sync_script, td3, dry_run=True)
                self.assertEqual(res_rb2_dry.returncode, 0, res_rb2_dry.stdout + res_rb2_dry.stderr)
                res_rb2 = _run_sync(sync_script, td3)
                self.assertEqual(res_rb2.returncode, 0, res_rb2.stdout + res_rb2.stderr)
            finally:
                _win_close_handle(host_h3)

            self.assertEqual(json.loads((td3 / "plugin.json").read_text(encoding="utf-8"))["version"], "0.2.0-new")
            self.assertEqual(list(dp3.glob(".flow-video-director.*")), [])

            # Subcase 4: Combined R5-P1-1 + R5-P1-2 — already-emptied legacy rollback_incomplete + locked empty backup
            dp4 = tmp / "deploy_empty_t2_plus_bk_lock"
            dp4.mkdir()
            td4 = dp4 / "flow-video-director"
            td4.mkdir()
            bk4 = dp4 / ".flow-video-director.backup.68686868686868686868686868686868"
            st4 = dp4 / ".flow-video-director.stage.68686868686868686868686868686868"
            bk4.mkdir()
            st4.mkdir()
            (dp4 / ".flow-video-director.tx.json").write_text(
                json.dumps({
                    "version": 1,
                    "plugin": "flow-video-director",
                    "runId": "68686868686868686868686868686868",
                    "target": str(td4.resolve()),
                    "tier": "tier2",
                    "phase": "rollback_incomplete",
                    "stageDir": str(st4.resolve()),
                    "backupDir": str(bk4.resolve()),
                    "originalEntries": [],
                    "backedUp": [],
                    "installed": [],
                    "staleStages": [],
                }),
                encoding="utf-8",
            )
            host_h4 = _win_open_handle(
                td4, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS
            )
            bk4_lock = _win_open_handle(
                bk4, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS
            )
            try:
                res_combo1 = _run_sync(sync_script, td4)
                self.assertEqual(res_combo1.returncode, 0, res_combo1.stdout + res_combo1.stderr)
                self.assertIn("[sync cleanup failed]", res_combo1.stderr.lower())
                tx4_after = json.loads((dp4 / ".flow-video-director.tx.json").read_text(encoding="utf-8"))
                self.assertEqual(tx4_after["phase"], "cleanup_pending")
                self.assertIn(str(bk4.resolve()), tx4_after.get("staleBackups", []))
            finally:
                _win_close_handle(bk4_lock)
                _win_close_handle(host_h4)

            res_combo2 = _run_sync(sync_script, td4)
            self.assertEqual(res_combo2.returncode, 0, res_combo2.stdout + res_combo2.stderr)
            self.assertEqual(json.loads((td4 / "plugin.json").read_text(encoding="utf-8"))["version"], "0.2.0-new")
            self.assertEqual(list(dp4.glob(".flow-video-director.*")), [])

            # Subcase 5: Security non-regression — existing mirror still requires plugin.json; contradictory targetWasEmpty rejected
            dp5 = tmp / "deploy_empty_t2_guardrails"
            dp5.mkdir()
            td5 = dp5 / "flow-video-director"
            td5.mkdir()
            bk5 = dp5 / ".flow-video-director.backup.69696969696969696969696969696969"
            st5 = dp5 / ".flow-video-director.stage.69696969696969696969696969696969"
            bk5.mkdir()
            st5.mkdir()
            tx5 = dp5 / ".flow-video-director.tx.json"

            # 5a) Existing non-empty mirror journal (targetWasEmpty=False) with empty backup & empty target MUST fail
            tx5.write_text(
                json.dumps({
                    "version": 1,
                    "plugin": "flow-video-director",
                    "runId": "69696969696969696969696969696969",
                    "target": str(td5.resolve()),
                    "tier": "tier2",
                    "phase": "tier2_rollback",
                    "stageDir": str(st5.resolve()),
                    "backupDir": str(bk5.resolve()),
                    "targetWasEmpty": False,
                    "originalEntries": ["plugin.json", "README.md"],
                    "backedUp": [],
                    "installed": [],
                    "staleStages": [],
                }),
                encoding="utf-8",
            )
            for dry in (True, False):
                res_5a = _run_sync(sync_script, td5, dry_run=dry)
                self.assertNotEqual(res_5a.returncode, 0, f"dry={dry} must still enforce plugin.json on non-empty origin mirror")

            # 5b) targetWasEmpty=True with unexpected file in target outside installed list MUST fail before mutating disk
            (td5 / "plugin.json").write_text(json.dumps({"name": "flow-video-director", "version": "0.2.0-new"}), encoding="utf-8")
            (td5 / "user_doc.txt").write_text("KEEP_USER_DOC", encoding="utf-8")
            tx5.write_text(
                json.dumps({
                    "version": 1,
                    "plugin": "flow-video-director",
                    "runId": "69696969696969696969696969696969",
                    "target": str(td5.resolve()),
                    "tier": "tier2",
                    "phase": "tier2_installing",
                    "stageDir": str(st5.resolve()),
                    "backupDir": str(bk5.resolve()),
                    "targetWasEmpty": True,
                    "originalEntries": [],
                    "backedUp": [],
                    "installed": ["plugin.json"],
                    "staleStages": [],
                }),
                encoding="utf-8",
            )
            for dry in (True, False):
                res_5b = _run_sync(sync_script, td5, dry_run=dry)
                self.assertNotEqual(res_5b.returncode, 0, f"dry={dry} must reject unexpected target entries for targetWasEmpty=true")
            self.assertEqual((td5 / "user_doc.txt").read_text(encoding="utf-8"), "KEEP_USER_DOC")
            self.assertTrue((td5 / "plugin.json").is_file(), "must not withdraw plugin.json on contradictory targetWasEmpty journal")

            # 5c) targetWasEmpty=True with non-empty backup MUST fail before mutating disk
            (td5 / "user_doc.txt").unlink()
            (bk5 / "plugin.json").write_text(json.dumps({"name": "flow-video-director", "version": "0.1.0-old"}), encoding="utf-8")
            for dry in (True, False):
                res_5c = _run_sync(sync_script, td5, dry_run=dry)
                self.assertNotEqual(res_5c.returncode, 0, f"dry={dry} must reject non-empty backup when targetWasEmpty=true")
            self.assertEqual(json.loads((bk5 / "plugin.json").read_text(encoding="utf-8"))["version"], "0.1.0-old")

            # 5d) Non-boolean targetWasEmpty (e.g. empty array []) MUST be rejected
            tx5.write_text(
                json.dumps({
                    "version": 1,
                    "plugin": "flow-video-director",
                    "runId": "69696969696969696969696969696969",
                    "target": str(td5.resolve()),
                    "tier": "tier2",
                    "phase": "tier2_installing",
                    "stageDir": str(st5.resolve()),
                    "backupDir": str(bk5.resolve()),
                    "targetWasEmpty": [],
                    "originalEntries": [],
                    "backedUp": [],
                    "installed": ["plugin.json"],
                    "staleStages": [],
                }),
                encoding="utf-8",
            )
            for dry in (True, False):
                res_5d = _run_sync(sync_script, td5, dry_run=dry)
                self.assertNotEqual(res_5d.returncode, 0, f"dry={dry} must reject non-boolean targetWasEmpty")

            # Subcase 6: Tier-1 pre-existing empty target interrupted after moving empty target to backup
            dp6 = tmp / "deploy_t1_empty_target"
            dp6.mkdir()
            td6 = dp6 / "flow-video-director"
            bk6 = dp6 / ".flow-video-director.backup.6a6a6a6a6a6a6a6a6a6a6a6a6a6a6a6a"
            st6 = dp6 / ".flow-video-director.stage.6a6a6a6a6a6a6a6a6a6a6a6a6a6a6a6a"
            bk6.mkdir()
            st6.mkdir()
            (st6 / "partial.txt").write_text("PARTIAL", encoding="utf-8")
            (dp6 / ".flow-video-director.tx.json").write_text(
                json.dumps({
                    "version": 1,
                    "plugin": "flow-video-director",
                    "runId": "6a6a6a6a6a6a6a6a6a6a6a6a6a6a6a6a",
                    "target": str(td6.resolve()),
                    "tier": "tier1",
                    "phase": "tier1_moving_stage_to_target",
                    "stageDir": str(st6.resolve()),
                    "backupDir": str(bk6.resolve()),
                    "targetWasEmpty": True,
                    "staleStages": [],
                }),
                encoding="utf-8",
            )
            res_t1e_dry = _run_sync(sync_script, td6, dry_run=True)
            self.assertEqual(res_t1e_dry.returncode, 0, res_t1e_dry.stdout + res_t1e_dry.stderr)
            self.assertFalse(td6.exists(), "DryRun must not restore empty Tier-1 backup")
            res_t1e = _run_sync(sync_script, td6)
            self.assertEqual(res_t1e.returncode, 0, res_t1e.stdout + res_t1e.stderr)
            self.assertEqual(json.loads((td6 / "plugin.json").read_text(encoding="utf-8"))["version"], "0.2.0-new")
            self.assertEqual(list(dp6.glob(".flow-video-director.*")), [])

    def _watched_mirror(self, root, handles):
        source = root / "source"
        target = root / "plugins" / "flow-video-director"
        _build_mock_source(source)
        _build_old_mirror(target)
        for base, version in ((source, "new"), (target, "old")):
            (base / "skills/flow-director").mkdir()
            (base / "skills/flow-director/SKILL.md").write_bytes(version.encode())
            (base / "rules").mkdir(exist_ok=True)
            (base / "rules/AGENTS.md").write_bytes(version.encode())
        (target / "skills/flow-director/old_only.py").write_bytes(b"old")
        (source / "skills/flow-director/new_only.py").write_bytes(b"new")
        for name in ("", "skills", "skills/flow-director", "rules"):
            handles.callback(_win_close_handle, _win_open_handle(
                target / name, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS))
        return source / "sync-plugin.ps1", target

    @staticmethod
    def _tree(root):
        return {p.relative_to(root): p.read_bytes() if p.is_file() else None
                for p in root.rglob("*")}

    def _assert_leaf_upgrade(self, script, target):
        self.assertEqual(json.loads((target / "plugin.json").read_bytes())["version"], "0.2.0-new")
        expected = {p: data for p, data in self._tree(script.parent).items()
                    if p.parts[0] not in {".git", "tests", "sync-plugin.ps1", "SENTINEL.txt"}
                    and "__pycache__" not in p.parts}
        self.assertEqual(self._tree(target), expected)
        self.assertEqual(list(target.parent.iterdir()), [target])

    def test_recursive_watched_subdirs_tier3_hotsync_and_obsolete_file_pruning(self):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as handles:
            script, target = self._watched_mirror(Path(tmp), handles)
            before = self._tree(target.parent)
            dry = _run_sync(script, target, dry_run=True)
            self.assertEqual(dry.returncode, 0, dry.stderr)
            self.assertEqual(self._tree(target.parent), before)
            result = _run_sync(script, target)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Tier-3 leaf sync", result.stdout)
            self._assert_leaf_upgrade(script, target)

    def test_tier3_locked_leaf_file_rolls_back_cleanly_while_subdirs_watched(self):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as handles:
            script, target = self._watched_mirror(Path(tmp), handles)
            before = self._tree(target)
            leaf = Path("skills/flow-director/SKILL.md")
            lock = _win_open_handle(target / leaf, GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING)
            try:
                result = _run_sync(script, target)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Tier-3 leaf sync", result.stdout)
                self.assertEqual(self._tree(target), before)
                self.assertEqual(list(target.parent.iterdir()), [target])
            finally:
                _win_close_handle(lock)

            held = []
            stop = threading.Event()

            def lock_stage():
                while not stop.wait(0.002):
                    for stage in target.parent.glob(".flow-video-director.stage.*"):
                        if (stage / leaf).is_file():
                            try:
                                held.append(_win_open_handle(stage / leaf, GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING))
                                return
                            except OSError:
                                continue  # Copy-Item may still hold the writer.

            watcher = threading.Thread(target=lock_stage)
            watcher.start()
            try:
                result = _run_sync(script, target)
                self.assertTrue(held)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Tier-3 leaf sync", result.stdout)
                self.assertEqual(self._tree(target), before)
                self.assertFalse(list(target.parent.glob(".flow-video-director.backup.*")))
                tx = json.loads((target.parent / ".flow-video-director.tx.json").read_bytes())
                self.assertEqual(tx["phase"], "cleanup_pending")
                self.assertEqual((Path(tx["staleStages"][0]) / leaf).read_bytes(), b"new")
            finally:
                stop.set()
                watcher.join()
                for handle in held:
                    _win_close_handle(handle)
            # A junction planted after the lock failure must block deferred cleanup.
            stale = Path(tx["staleStages"][0])
            outside = Path(tmp) / "external"
            outside.mkdir()
            sentinel = outside / "keep"
            sentinel.write_bytes(b"SAFE")
            link = stale / "junction"
            _mk_junction(link, outside)
            try:
                self._assert_recovery_refused(script, target)
                self.assertEqual(sentinel.read_bytes(), b"SAFE")
            finally:
                link.rmdir()
            retry = _run_sync(script, target)
            self.assertEqual(retry.returncode, 0, retry.stderr)
            self._assert_leaf_upgrade(script, target)

    def test_tier3_interrupted_journal_recovery_and_locked_rollback_retry(self):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as handles:
            script, target, stage, backup, state = self._empty_origin_fixture(
                Path(tmp), "tier3", "tier3_installing")
            _build_old_mirror(backup)
            leaf = Path("skills/flow-director/SKILL.md")
            for base, payload in ((backup, b"OLD"), (target, b"NEW")):
                (base / leaf.parent).mkdir(parents=True)
                (base / leaf).write_bytes(payload)
            (stage / "plugin.json").rename(target / "plugin.json")
            originals = [p.as_posix() for p, data in self._tree(backup).items() if data is not None]
            state.update(targetWasEmpty=False, originalEntries=[p.name for p in backup.iterdir()],
                         originalFiles=originals, originalDirs=["skills", leaf.parent.as_posix()],
                         backedUpFiles=originals, installedFiles=["plugin.json", leaf.as_posix()])
            tx = target.parent / ".flow-video-director.tx.json"
            tx.write_text(json.dumps(state), encoding="utf-8")
            for directory in (target, target / "skills"):
                handles.callback(_win_close_handle, _win_open_handle(
                    directory, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                    OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS))
            before = self._tree(target.parent)
            dry = _run_sync(script, target, dry_run=True)
            self.assertEqual(dry.returncode, 0, dry.stderr)
            self.assertIn("[DRY RUN] Pending recovery detected: tier3_rollback", dry.stdout)
            self.assertEqual(self._tree(target.parent), before)
            lock = _win_open_handle(target / leaf, GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING)
            try:
                result = _run_sync(script, target)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("[SYNC ROLLBACK INCOMPLETE]", result.stderr)
                pending = json.loads(tx.read_bytes())
                self.assertEqual(pending["phase"], "tier3_rollback_incomplete")
                self.assertEqual(pending["unrestoredFiles"], [str(leaf)])
                self.assertEqual((backup / leaf).read_bytes(), b"OLD")
                self.assertEqual((target / leaf).read_bytes(), b"NEW")
                self.assertEqual(json.loads((target / "plugin.json").read_bytes())["version"], "0.1.0-old")
                self.assertIn("plugin.json", pending["restoredFiles"])
            finally:
                _win_close_handle(lock)
            retry = _run_sync(script, target)
            self.assertEqual(retry.returncode, 0, retry.stderr)
            self.assertIn("Recovering interrupted Tier-3", retry.stdout)
            self.assertIn("Tier-3 leaf sync", retry.stdout)
            self._assert_leaf_upgrade(script, target)

    def test_tier3_verifying_protects_user_files_and_finalizes_complete_mirror(self):
        with tempfile.TemporaryDirectory() as tmp:
            script, target, stage, _, state = self._empty_origin_fixture(
                Path(tmp), "tier3", "tier3_verifying")
            stage.rename(target)
            files = [str(p) for p, data in self._tree(target).items() if data is not None]
            state.update(targetWasEmpty=True, originalEntries=[], originalFiles=[], originalDirs=[],
                         backedUpFiles=[], installedFiles=files)
            (target.parent / ".flow-video-director.tx.json").write_text(json.dumps(state), encoding="utf-8")
            for name in ("user_doc.txt", "skills/user_doc.txt"):
                (target / name).write_bytes(b"KEEP")
                self._assert_recovery_refused(script, target)
                (target / name).unlink()
            dry = _run_sync(script, target, dry_run=True)
            self.assertEqual(dry.returncode, 0, dry.stderr)
            self.assertIn("tier3_finalize_completed", dry.stdout)
            result = _run_sync(script, target)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Verified completed Tier-3", result.stdout)
            self._assert_leaf_upgrade(script, target)

    def test_tier3_watched_directory_conflict_and_harmless_empty_shell(self):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as handles:
            script, target = self._watched_mirror(Path(tmp), handles)
            old = target / "skills/obsolete"
            old.mkdir()
            (old / "old.txt").write_bytes(b"KEEP")
            handles.callback(_win_close_handle, _win_open_handle(
                old, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS))
            before = self._tree(target)
            conflict = script.parent / "skills/obsolete"
            conflict.write_bytes(b"new leaf")
            result = _run_sync(script, target)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("blocks installing", result.stderr)
            self.assertEqual(self._tree(target), before)
            self.assertEqual(list(target.parent.iterdir()), [target])
            conflict.unlink()
            retry = _run_sync(script, target)
            self.assertEqual(retry.returncode, 0, retry.stderr)
            self.assertEqual(list(old.iterdir()), [])
            self.assertEqual((target / "skills/flow-director/SKILL.md").read_bytes(), b"new")
            self.assertEqual(list(target.parent.iterdir()), [target])

    def test_tier3_recovery_refuses_unsafe_paths_and_junctions_before_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            script, target, stage, backup, state = self._empty_origin_fixture(
                Path(tmp), "tier3", "tier3_backing_up")
            _build_old_mirror(target)
            state.update(targetWasEmpty=False, originalEntries=[p.name for p in target.iterdir()],
                         originalFiles=["plugin.json", "README.md", "skills/old_only.txt"],
                         originalDirs=["skills"], backedUpFiles=["plugin.json"], installedFiles=[])
            tx = target.parent / ".flow-video-director.tx.json"
            interrupted = dict(state, phase="tier3_installing")
            tx.write_text(json.dumps(interrupted), encoding="utf-8")
            backup.rmdir()
            self._assert_recovery_refused(script, target)
            backup.mkdir()
            for field, value in (("installedFiles", ["skills/../README.md"]),
                                 ("originalDirs", ["skills//nested"]),
                                 ("restoredFiles", [None]), ("backedUpFiles", ["C:/outside"])):
                with self.subTest(field=field):
                    tx.write_text(json.dumps({**state, field: value}), encoding="utf-8")
                    self._assert_recovery_refused(script, target)
            tx.write_text(json.dumps(state), encoding="utf-8")
            outside = Path(tmp) / "outside"
            outside.mkdir()
            sentinel = outside / "keep"
            sentinel.write_bytes(b"SAFE")
            for base in (target / "skills", stage / "skills", backup):
                link = base / "junction"
                _mk_junction(link, outside)
                try:
                    self._assert_recovery_refused(script, target)
                    self.assertEqual(sentinel.read_bytes(), b"SAFE")
                finally:
                    link.rmdir()
            result = _run_sync(script, target)
            self.assertEqual(result.returncode, 0, result.stderr)
            self._assert_leaf_upgrade(script, target)

    def _empty_origin_fixture(self, root, tier, phase):
        source = root / "source" / "flow-video-director"
        _build_mock_source(source)
        deploy = root / "plugins"
        deploy.mkdir()
        target = deploy / "flow-video-director"
        run_id = "a1" * 16
        stage = deploy / f".flow-video-director.stage.{run_id}"
        backup = deploy / f".flow-video-director.backup.{run_id}"
        backup.mkdir()
        stage.mkdir()
        for name in ("plugin.json", "README.md", "LICENSE", "setup_tools.ps1", "assets", "rules", "skills", "schemas"):
            src = source / name
            if src.is_dir():
                shutil.copytree(src, stage / name, ignore=shutil.ignore_patterns("__pycache__"))
            else:
                shutil.copy2(src, stage / name)
        state = dict(version=1, plugin=target.name, runId=run_id, target=str(target),
                     tier=tier, phase=phase, stageDir=str(stage), backupDir=str(backup), staleStages=[])
        return source / "sync-plugin.ps1", target, stage, backup, state

    def _assert_recovery_refused(self, script, target):
        def snapshot():
            return {p.relative_to(target.parent): p.read_bytes() if p.is_file() else None
                    for p in target.parent.rglob("*")}

        before = snapshot()
        for dry in (True, False):
            result = _run_sync(script, target, dry_run=dry)
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertEqual(snapshot(), before)

    def test_empty_origin_verification_preserves_unowned_entries(self):
        for tier, problem in (("tier1", "extra-file"), ("tier2", "extra-file"),
                              ("tier2", "missing-installed"), ("tier2", "legacy-extra")):
            with self.subTest(tier=tier, problem=problem), tempfile.TemporaryDirectory() as tmp:
                script, target, stage, _, state = self._empty_origin_fixture(
                    Path(tmp), tier, f"{tier}_verifying")
                stage.rename(target)
                state["targetWasEmpty"] = True
                if tier == "tier2":
                    state.update(originalEntries=[], backedUp=[], installed=[p.name for p in target.iterdir()])
                if problem == "missing-installed":
                    state["installed"].remove("README.md")
                else:
                    (target / "user_doc.txt").write_bytes(b"KEEP")
                if problem == "legacy-extra":
                    del state["targetWasEmpty"]
                (target.parent / ".flow-video-director.tx.json").write_text(json.dumps(state), encoding="utf-8")
                self._assert_recovery_refused(script, target)

    def test_legacy_tier1_empty_backup_publishes_only_verified_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            script, target, stage, backup, state = self._empty_origin_fixture(
                Path(tmp), "tier1", "tier1_moving_stage_to_target")
            journal = target.parent / ".flow-video-director.tx.json"
            journal.write_text(json.dumps(dict(state, runId="b2" * 16)), encoding="utf-8")
            self._assert_recovery_refused(script, target)
            journal.write_text(json.dumps(state), encoding="utf-8")
            (stage / "README.md").rename(stage / "unexpected")
            self._assert_recovery_refused(script, target)
            (stage / "unexpected").rename(stage / "README.md")
            (backup / "personal.txt").write_bytes(b"KEEP")
            self._assert_recovery_refused(script, target)
            (backup / "personal.txt").unlink()
            expected = {p.name for p in stage.iterdir()}
            result = _run_sync(script, target, dry_run=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(target.exists())
            self.assertEqual(json.loads(journal.read_text()), state)
            self.assertTrue(backup.is_dir())
            result = _run_sync(script, target)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Publishing interrupted first-install stage", result.stdout)
            self.assertEqual({p.name for p in target.iterdir()}, expected)
            self.assertEqual(list(target.parent.glob(".flow-video-director.*")), [])

    def test_explicit_null_empty_origin_refused_before_legacy_inference(self):
        with tempfile.TemporaryDirectory() as tmp:
            script, target, stage, _, state = self._empty_origin_fixture(
                Path(tmp), "tier2", "tier2_installing")
            target.mkdir()
            (stage / "plugin.json").rename(target / "plugin.json")
            state.update(originalEntries=[], backedUp=[], installed=["plugin.json"], targetWasEmpty=None)
            journal = target.parent / ".flow-video-director.tx.json"
            journal.write_text(json.dumps(state), encoding="utf-8")
            self._assert_recovery_refused(script, target)
            del state["targetWasEmpty"]
            journal.write_text(json.dumps(state), encoding="utf-8")
            result = _run_sync(script, target)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(list(target.iterdir())), 8)
            self.assertEqual(list(target.parent.glob(".flow-video-director.*")), [])


if __name__ == "__main__":
    unittest.main()
