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


if __name__ == "__main__":
    unittest.main()
