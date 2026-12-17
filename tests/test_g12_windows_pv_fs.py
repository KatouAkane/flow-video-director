"""Native NTFS proof on Windows Server; no assertions on actual user projects."""
from contextlib import ExitStack
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import support  # Register the source scripts tested by existing Dot Gate.
from scripts.pv_project_assets import PvInputError
from scripts.pv_project_fs import owner_project
from scripts.pv_local_cli import run_local_preview

_FILES = {"preview.mp4": b"synthetic mp4", "lyrics.srt": b"synthetic srt", "preview.json": b"{}"}
_TARGET = "anime_book-" + "a" * 20
_CHILD = r"""
import sys
sys.path.insert(0, sys.argv[1])
import support
from scripts.pv_project_fs import owner_project
from scripts.pv_project_assets import PvInputError
try:
    with owner_project(sys.argv[2], write=sys.argv[3] == "write"):
        print("leased")
except PvInputError as exc:
    print(str(exc))
    sys.exit(2)
"""


class WindowsPVProjectTests(unittest.TestCase):
    def setUp(self):
        required = os.environ.get("FLOW_WIN_PV_REQUIRED") == "1"
        if os.name != "nt":
            if required:
                self.fail("Required native witness is not on Windows")
            self.skipTest("Native Windows FILE_ID_INFO/NtCreateFile witness")
        from scripts import _windows_pv_fs as native
        from test_g7_pv_pack_cli import setup_project
        self.native = native
        location = os.environ.get("FLOW_WIN_PV_TMP")
        self.assertTrue(location or not required, "Required native witness needs the verified SystemDrive temp base")
        base = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="flow_g12_native_", dir=location)))
        drive, _ = native._split(str(base))
        with ExitStack() as stack:
            try:
                native._volume_anchor(drive, stack)
            except PvInputError:
                if required:
                    raise
                self.skipTest("Temporary volume does not support fixed local NTFS")
        self.root = base / "Synthetic Camera 长目录"
        self.pv = setup_project(self.root)
        self.uid = native._owner_sid()
        self.nt = native.C.WinDLL("advapi32.dll", use_last_error=True, winmode=0x800)
        self.set_security = native._api(self.nt, "SetFileSecurityW", native.W.BOOL,
                                        native.W.LPCWSTR, native.U, native.P)
        for p in (self.root, *self.root.rglob("*")):
            self.owner_only(p)

    def owner_only(self, path, *, writable_everyone=False):
        n = self.native
        descriptor = n.P()
        sddl = f"O:{self.uid}D:P(A;OICI;FA;;;{self.uid})(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)"
        if writable_everyone:
            sddl += "(A;;GW;;;WD)"
        self.assertTrue(n._Sddl(sddl, 1, n.C.byref(descriptor), None))
        try:
            self.assertTrue(self.set_security(str(path), 0x80000005, descriptor), "synthetic ACL setup failed")
        finally:
            n._LocalFree(descriptor)

    def child(self, mode):
        result = subprocess.run([sys.executable, "-B", "-c", _CHILD, str(Path(__file__).parent), str(self.root), mode],
                                capture_output=True, timeout=15)
        return result.returncode, result.stdout.strip()

    def test_native_review_owner_and_cross_process_share_lease(self):
        n = self.native
        abi = n.C.sizeof(n.P)
        self.assertEqual((n.C.sizeof(n._Unicode), n.C.sizeof(n._Attrs), n.C.sizeof(n._Status), n._Name.name.offset),
                         (16, 48, 16, 20) if abi == 8 else (8, 24, 8, 12))
        before = sorted(p.relative_to(self.root) for p in self.root.rglob("*"))
        review = run_local_preview(str(self.root), "anime_book", review=True, approve_snapshot=None)
        self.assertEqual(review["status"], "review_only")
        self.assertFalse(review["asset_bytes_verified"])
        self.assertEqual(sorted(p.relative_to(self.root) for p in self.root.rglob("*")), before)
        with owner_project(str(self.root), write=False) as p:
            self.assertEqual(p.uid, self.uid)
            self.assertEqual(len(p.ids["root"][2]), 32)
            self.assertRegex(p.mount_scope, r"^pv_ntfs_[0-9a-f]{48}$")
            p.revalidate()
            self.assertEqual(self.child("read"), (0, b"leased"))
            self.assertEqual(self.child("write"), (2, b"pv_owner_project_busy"))
            with self.assertRaisesRegex(PvInputError, "pv_windows_write_lease_required"):
                p.publish(_TARGET, _FILES)
            with self.assertRaises(OSError):
                self.root.rename(self.root.with_name("Synthetic Moved"))
            self.assertTrue(self.root.is_dir())
        with owner_project(str(self.root), write=True):
            self.assertEqual(self.child("read"), (2, b"pv_owner_project_busy"))
            self.assertEqual(self.child("write"), (2, b"pv_owner_project_busy"))
        self.assertEqual(self.child("write"), (0, b"leased"))
        print("FLOW_G12_WINDOWS_NTFS abi=true fixed_volume=true owner_sid=true cross_process_lease=true pinned_ancestor=true review_read_only=true",
              flush=True)

    def test_native_no_replace_publish_and_handle_relative_cleanup(self):
        before = dict(_FILES)
        out = self.pv / "output"
        with owner_project(str(self.root), write=True) as project:
            self.assertFalse(project.publish(_TARGET, before))  # Done; power-loss durability not asserted.
            self.assertEqual({p.name: p.read_bytes() for p in (out / _TARGET).iterdir()}, before)
            with self.assertRaisesRegex(PvInputError, "pv_preview_already_exists"):
                project.publish(_TARGET, before)
            # Suppress only the preflight in this synthetic test. The real Windows
            # no-replace primitive itself must refuse an existing final directory.
            with patch.object(project, "require_unpublished", return_value=None):
                with self.assertRaisesRegex(PvInputError, "pv_preview_already_exists"):
                    project.publish(_TARGET, dict(before, **{"preview.mp4": b"different"}))
        self.assertEqual([p.name for p in out.iterdir()], [_TARGET])
        self.assertEqual({p.name: p.read_bytes() for p in (out / _TARGET).iterdir()}, before)
        print("FLOW_G12_WINDOWS_NTFS atomic_no_replace=true leaves_exact=true stage_cleanup=true durability_unconfirmed=true",
              flush=True)

    def test_native_rejects_links_and_nonexclusive_acl(self):
        assets = self.pv / "assets"
        plan_leaf = self.pv / "plans" / "anime_book.json"
        approved = plan_leaf.read_bytes()
        alias = self.pv / "plans" / "linked.json"
        os.link(plan_leaf, alias)
        try:
            with owner_project(str(self.root), write=False) as project:
                with self.assertRaisesRegex(PvInputError, "pv_owner_or_file_identity_invalid"):
                    project.read("plans", "anime_book.json", 8192)
        finally:
            alias.unlink()
        self.owner_only(plan_leaf, writable_everyone=True)
        with owner_project(str(self.root), write=False) as project:
            with self.assertRaisesRegex(PvInputError, "pv_owner_or_file_identity_invalid"):
                project.read("plans", "anime_book.json", 8192)
        self.owner_only(plan_leaf)
        existing = self.pv / "assets-original"
        assets.rename(existing)
        marker = existing / "marker.json"
        marker.write_bytes(b"synthetic marker")
        completed = subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(assets), str(existing)],
                                   capture_output=True, timeout=10)
        self.assertEqual(completed.returncode, 0, "must create local-only junction fixture")
        try:
            with self.assertRaises(PvInputError):
                with owner_project(str(self.root), write=False):
                    self.fail("Reparse point directory accepted")
        finally:
            assets.rmdir()  # Remove the junction only.
            existing.rename(assets)
        self.assertEqual((assets / marker.name).read_bytes(), b"synthetic marker")
        self.assertEqual(plan_leaf.read_bytes(), approved)
        self.assertEqual(list((self.pv / "output").iterdir()), [])
        print("FLOW_G12_WINDOWS_NTFS native_hardlink_refused=true native_junction_refused=true broad_write_refused=true",
              flush=True)

    def test_native_selected_board_and_closed_path_contract(self):
        node = self.root / "Studio 交接"
        node.mkdir()
        self.owner_only(node)
        source = node / "selected.json"
        body = b'{"synthetic":true}'
        source.write_bytes(body)
        self.owner_only(source)
        with owner_project(str(self.root), write=False) as project:
            self.assertEqual(project.read_selected_board((node.name, source.name), 1024), body)
            for parts in ((node.name, "selected.json:metadata"), ("..", "selected.json"),
                          (node.name + ".", "selected.json"), ("CON.txt", "selected.json")):
                with self.subTest(parts=parts), self.assertRaises(PvInputError):
                    project.read_selected_board(parts, 1024)
        self.assertEqual(source.read_bytes(), body)

    def test_8_3_spelling_when_os_provides_alias(self):
        n = self.native
        short = n.C.create_unicode_buffer(32768)
        get_short = n._api(n._k, "GetShortPathNameW", n.U, n.W.LPCWSTR, n.W.LPWSTR, n.U)
        length = get_short(str(self.root), short, len(short))
        if not 0 < length < len(short) or Path(short.value) == self.root:
            print("FLOW_G12_WINDOWS_NTFS short_name=not_present physical_8_3_unverified", flush=True)
            return
        with self.assertRaises(PvInputError):
            with owner_project(short.value, write=False):
                self.fail("8.3 alias accepted instead of the canonical directory name")
        print("FLOW_G12_WINDOWS_NTFS short_name=real_alias_refused", flush=True)
