"""Linux descriptor boundary for an explicit local owner's Anime Book preview.

No ambient input/output paths from a plan. Only same-mount regular leaves in
one pinned owner project, with advisory CLI locking and no-replace publish.
This is not an authentication service or a sandbox for the operating-system
owner (or root). Unsupported kernels/filesystems do not take a weaker path.
"""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
import ctypes
from dataclasses import dataclass
import errno
import os
from pathlib import Path
import re
import stat
import sys
from uuid import uuid4

from . import quote_gate
from .pv_project_assets import PvInputError

_LEAF = re.compile(r"[a-z][a-z0-9_-]{0,31}\.(?:json|rgba8|wav)", re.ASCII)
_TARGET = re.compile(r"[a-z][a-z0-9_-]{0,31}-[0-9a-f]{20}", re.ASCII)
_DIRS = ("plans", "approvals", "assets", "output")
_ARTIFACT_LIMITS = {"preview.mp4": 8 * 1024**2, "lyrics.srt": 64 * 1024, "preview.json": 128 * 1024}
_RENAME_NOREPLACE = 1  # Linux renameat2 ABI


def _platform():
    if (sys.platform != "linux" or not all(hasattr(os, flag) for flag in
            ("geteuid", "O_DIRECTORY", "O_NOFOLLOW", "O_CLOEXEC", "O_NONBLOCK"))
            or not all(fn in os.supports_dir_fd for fn in (os.open, os.stat, os.mkdir, os.unlink, os.rmdir))
            or os.stat not in os.supports_follow_symlinks):
        raise PvInputError("pv_linux_descriptor_required")
    if os.geteuid() == 0 or os.geteuid() != os.getuid():
        raise PvInputError("pv_unprivileged_owner_required")
    try:
        api = ctypes.CDLL(None, use_errno=True).renameat2
    except (OSError, AttributeError):
        raise PvInputError("pv_atomic_no_replace_unavailable") from None
    api.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    api.restype = ctypes.c_int
    return api


def _parts(raw: str) -> tuple[str, ...]:
    if (type(raw) is not str or not raw.startswith("/") or len(raw) > 4096 or "$" in raw
            or any(ord(char) < 32 or ord(char) == 127 for char in raw)):
        raise PvInputError("pv_absolute_project_required")
    parts = tuple(raw[1:].split("/"))
    if any(p in ("", ".", "..") or len(os.fsencode(p)) > 255 for p in parts):
        raise PvInputError("pv_absolute_project_required")
    return parts


def _open_dir(parent: int | None, name: str) -> int:
    return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)


def _root(parts: tuple[str, ...]) -> int:
    fd = _open_dir(None, "/")
    try:
        for leaf in parts:
            child = _open_dir(fd, leaf)
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def _mount_id(fd: int) -> int:
    # The kernel's bounded descriptor metadata, not a selected project file.
    try:
        with open(f"/proc/self/fdinfo/{fd}", "rb") as stream:
            info = stream.read(4097)
    except OSError:
        raise PvInputError("pv_mount_identity_unavailable") from None
    values = [line.partition(b":")[2].strip() for line in info.splitlines() if line.startswith(b"mnt_id:")]
    if len(info) > 4096 or len(values) != 1 or not 1 <= len(values[0]) <= 20 or not values[0].isdigit():
        raise PvInputError("pv_mount_identity_unavailable")
    return int(values[0])


def _identity(fd: int, uid: int, *, directory: bool) -> tuple[int, int, int]:
    info = os.fstat(fd)
    mode_ok = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    if (not mode_ok or info.st_uid != uid or info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
            or info.st_ino <= 0):
        raise PvInputError("pv_owner_or_file_identity_invalid")
    return info.st_dev, info.st_ino, _mount_id(fd)


def _version(info: os.stat_result) -> tuple:
    return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_nlink,
            info.st_size, info.st_mtime_ns, info.st_ctime_ns)


@dataclass(slots=True)
class Project:
    parts: tuple[str, ...]
    raw: str
    uid: int
    fds: dict[str, int]
    ids: dict[str, tuple[int, int, int]]
    rename_noreplace: object

    @property
    def mount_scope(self) -> str:
        dev, ino, mount = self.ids["root"]
        return f"pv_{dev:x}_{ino:x}_{mount:x}"

    def same_mount(self, identity: tuple[int, int, int]) -> bool:
        return (identity[0], identity[2]) == (self.ids["root"][0], self.ids["root"][2])

    def revalidate(self) -> None:
        with _opened(self.raw, self.parts, self.uid, self.rename_noreplace) as again:
            if again.ids != self.ids:
                raise PvInputError("pv_project_replaced")

    def read(self, group: str, name: str, cap: int) -> bytes:
        if group not in ("plans", "approvals", "assets") or not _LEAF.fullmatch(name) or not 1 <= cap <= 3 * 1024**2:
            raise PvInputError("pv_unrecognized_input")
        return self._read_regular(self.fds[group], name, cap)

    def read_selected_board(self, parts: tuple[str, ...], cap: int) -> bytes:
        """Read only the Studio's internally selected plan, never a request path."""
        if (type(parts) is not tuple or not 1 <= len(parts) <= 12 or not 1 <= cap <= 1024**2
                or any(type(p) is not str or p in ("", ".", "..") or len(os.fsencode(p)) > 255
                       or any(ch in "/\\" or ord(ch) < 32 or ord(ch) == 127 for ch in p) for p in parts)
                or not parts[-1].lower().endswith(".json")):
            raise PvInputError("pv_selected_board_not_allowed")
        parent = self.fds["root"]
        pinned = []
        with ExitStack() as closing:
            for name in parts[:-1]:
                child = _open_dir(parent, name)
                closing.callback(os.close, child)
                identity = _identity(child, self.uid, directory=True)
                if not self.same_mount(identity):
                    raise PvInputError("pv_cross_mount_directory")
                pinned.append((parent, name, identity))
                parent = child
            source = self._read_regular(parent, parts[-1], cap)
            for parent, name, identity in pinned:
                entry = os.stat(name, dir_fd=parent, follow_symlinks=False)
                if not stat.S_ISDIR(entry.st_mode) or (entry.st_dev, entry.st_ino) != identity[:2]:
                    raise PvInputError("pv_selected_board_changed")
            return source

    def _read_regular(self, parent: int, name: str, cap: int) -> bytes:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, "rb") as stream:
            if not self.same_mount(_identity(fd, self.uid, directory=False)):
                raise PvInputError("pv_cross_mount_input")
            before = _version(os.fstat(fd))
            expected = before[5]
            if not 0 < expected <= cap:
                raise PvInputError("pv_input_exceeds_bound")
            content = stream.read(cap + 1)
            if (len(content) != expected or _version(os.fstat(fd)) != before
                    or _version(os.stat(name, dir_fd=parent, follow_symlinks=False)) != before):
                raise PvInputError("pv_input_changed")
            return content

    def require_unpublished(self, name: str) -> None:
        if not _TARGET.fullmatch(name):
            raise PvInputError("pv_invalid_output_name")
        try:
            os.stat(name, dir_fd=self.fds["output"], follow_symlinks=False)
        except FileNotFoundError:
            return
        raise PvInputError("pv_preview_already_exists")

    def publish(self, final: str, artifacts: dict[str, bytes]) -> bool:
        """Publish exactly once. False means committed, durability unconfirmed."""
        if (artifacts.keys() != _ARTIFACT_LIMITS.keys() or any(type(body) is not bytes or not 0 < len(body) <= _ARTIFACT_LIMITS[key]
                                                           for key, body in artifacts.items())):
            raise PvInputError("pv_invalid_artifact_set")
        self.revalidate()
        self.require_unpublished(final)
        target = self.fds["output"]
        tmp = ".pv-stage-" + uuid4().hex
        os.mkdir(tmp, mode=0o700, dir_fd=target)
        stage = None
        created = None
        made: list[str] = []
        committed = False
        try:
            created = os.stat(tmp, dir_fd=target, follow_symlinks=False)
            stage = _open_dir(target, tmp)
            identity = _identity(stage, self.uid, directory=True)
            if not self.same_mount(identity) or identity[:2] != (created.st_dev, created.st_ino):
                raise PvInputError("pv_stage_replaced")
            for name, body in artifacts.items():
                fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                             0o600, dir_fd=stage)
                made.append(name)
                with os.fdopen(fd, "wb") as stream:
                    stream.write(body)
                    stream.flush()
                    os.fsync(fd)
            os.fsync(stage)
            self.revalidate()
            at = os.stat(tmp, dir_fd=target, follow_symlinks=False)
            if not stat.S_ISDIR(at.st_mode) or (at.st_dev, at.st_ino) != identity[:2]:
                raise PvInputError("pv_stage_replaced")
            if self.rename_noreplace(target, os.fsencode(tmp), target, os.fsencode(final), _RENAME_NOREPLACE) != 0:
                err = ctypes.get_errno()
                if err == errno.EEXIST:
                    raise PvInputError("pv_preview_already_exists")
                raise PvInputError("pv_atomic_no_replace_failed")
            committed = True
            try:
                os.fsync(target)
            except OSError:
                return False  # Do not retry or remove a successfully published directory.
            return True
        finally:
            try:
                if not committed and created is not None:
                    if stage is not None and made:
                        for name in made:
                            os.unlink(name, dir_fd=stage)
                    try:
                        entry = os.stat(tmp, dir_fd=target, follow_symlinks=False)
                    except FileNotFoundError:
                        entry = None
                    if entry is not None and (created.st_dev, created.st_ino) == (entry.st_dev, entry.st_ino):
                        os.rmdir(tmp, dir_fd=target)
            finally:
                if stage is not None:
                    os.close(stage)


@contextmanager
def _opened(raw: str, parts: tuple[str, ...], uid: int, rename):
    with ExitStack() as closing:
        root = _root(parts)
        closing.callback(os.close, root)
        root_id = _identity(root, uid, directory=True)
        # Additional existing protected-output policy, not the containment authority.
        try:
            if quote_gate.output_path(raw) != Path(raw):
                raise ValueError
        except (OSError, ValueError):
            raise PvInputError("pv_project_not_allowed") from None
        fds = {"root": root}
        ids = {"root": root_id}
        project = Project(parts, raw, uid, fds, ids, rename)
        for parent, names in (("root", ("pv",)), ("pv", _DIRS)):
            for name in names:
                child = _open_dir(fds[parent], name)
                closing.callback(os.close, child)
                ident = _identity(child, uid, directory=True)
                if not project.same_mount(ident):
                    raise PvInputError("pv_cross_mount_directory")
                fds[name], ids[name] = child, ident
        yield project


@contextmanager
def owner_project(raw: str, *, write: bool):
    if os.name == "nt":
        try:
            from ._windows_pv_fs import owner_project as windows_project
        except (ImportError, AttributeError, OSError):
            raise PvInputError("pv_windows_descriptor_required") from None
        with windows_project(raw, write=write) as project:
            yield project
        return
    rename = _platform()
    parts = _parts(raw)
    from fcntl import LOCK_EX, LOCK_NB, LOCK_SH, LOCK_UN, flock
    with _opened(raw, parts, os.geteuid(), rename) as project:
        try:
            flock(project.fds["root"], (LOCK_EX if write else LOCK_SH) | LOCK_NB)
        except OSError:
            raise PvInputError("pv_owner_project_busy") from None
        try:
            yield project
        finally:
            flock(project.fds["root"], LOCK_UN)
