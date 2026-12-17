"""Private, owner-pinned Linux file boundary for the G18 acceptance commands."""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
from hashlib import sha256
import ctypes
import errno
import os
from pathlib import Path
import re
import stat
from uuid import uuid4

from . import pv_project_fs as pv, quote_gate
from .pv_project_assets import PvInputError, read_json_bytes

_SHA = re.compile(r"[0-9a-f]{64}", re.ASCII)
_LEAF = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", re.ASCII)
_DEVICE = re.compile(r"(?:AUX|CON|NUL|PRN|COM[0-9]|LPT[0-9])", re.I | re.ASCII)
LIMIT = 112 * 1024**2


class EvidenceError(ValueError):
    def __init__(self, code, status=3):
        super().__init__(code)
        self.code, self.status = code, status


def require(condition, code, status=3):
    if not condition:
        raise EvidenceError(code, status)


def digest(data):
    return sha256(data).hexdigest()


def sha(value):
    return type(value) is str and _SHA.fullmatch(value) is not None


def relative(value):
    require(type(value) is str and 0 < len(value) <= 230, "g18_path")
    parts = tuple(value.split("/"))
    require(1 <= len(parts) <= 8 and all(
        _LEAF.fullmatch(p) and not p.endswith(".")
        and not _DEVICE.fullmatch(p.split(".")[0]) for p in parts
    ), "g18_path")
    return parts


def record(value, keys, code):
    require(type(value) is dict and value.keys() == set(keys.split()), code)
    return value


def json_object(body, limit, code):
    try:
        return read_json_bytes(body, limit, code)
    except PvInputError:
        raise EvidenceError(code) from None


def platform():
    try:
        return pv._platform()
    except PvInputError:
        raise EvidenceError("g18_linux_owner_atomic_boundary_required", 5) from None


@contextmanager
def _anchor(path):
    fd = pv._root(pv._parts(path))
    try:
        yield fd, pv._identity(fd, os.geteuid(), directory=True)
    finally:
        os.close(fd)


class Reader:
    """Capture bytes from one owner directory, never from a plan-supplied absolute path."""
    def __init__(self, raw, fd, identity):
        self.raw, self.fd, self.identity = raw, fd, identity
        self.stamps = {}
        self.cache = {}
        self.size = 0

    @contextmanager
    def _parent(self, path):
        parts = relative(path)
        parent = self.fd
        with ExitStack() as close:
            for folder in parts[:-1]:
                parent = pv._open_dir(parent, folder)
                close.callback(os.close, parent)
                info = pv._identity(parent, os.geteuid(), directory=True)
                require((info[0], info[2]) == (self.identity[0], self.identity[2]), "g18_foreign_mount")
            yield parent, parts[-1]

    def _same_leaf(self, parent, name, fd, seen):
        current = os.stat(name, dir_fd=parent, follow_symlinks=False)
        return pv._version(current) == seen == pv._version(os.fstat(fd))

    def _take(self, path, cap, read):
        with self._parent(path) as (parent, name):
            parent_id = pv._identity(parent, os.geteuid(), directory=True)
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=parent)
            with os.fdopen(fd, "rb") as inp:
                target = pv._identity(fd, os.geteuid(), directory=False)
                require((target[0], target[2]) == (self.identity[0], self.identity[2]), "g18_foreign_mount")
                seen = pv._version(os.fstat(fd))
                count = seen[5]
                require(0 < count <= cap, "g18_capture_budget")
                if read:
                    body = inp.read(cap + 1)
                    require(len(body) == count, "g18_capture_changed")
                else:
                    body = None
                require(self._same_leaf(parent, name, fd, seen), "g18_capture_changed")
            return body, (parent_id, seen)

    def capture(self, path, cap):
        relative(path)
        if path in self.cache:
            body = self.cache[path]
            require(len(body) <= cap, "g18_capture_budget")
            return body
        require(all(k.casefold() != path.casefold() for k in self.cache), "g18_alias")
        body, stamp = self._take(path, cap, True)
        self.size += len(body)
        require(self.size <= LIMIT, "g18_capture_budget")
        self.stamps[path], self.cache[path] = stamp, body
        return body

    def recheck(self):
        with _anchor(self.raw) as (_, current):
            require(current == self.identity, "g18_input_root_changed")
            for path, (parent, version) in self.stamps.items():
                try:
                    body, stamp = self._take(path, version[5], False)
                except (OSError, PvInputError, EvidenceError):
                    raise EvidenceError("g18_capture_changed") from None
                require(body is None and stamp == (parent, version), "g18_capture_changed")


@contextmanager
def pin_inputs(raw):
    platform()
    with _anchor(raw) as (fd, identity):
        yield Reader(raw, fd, identity)


def _absent(parent, name):
    try:
        os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return
    raise EvidenceError("g18_output_exists", 6)


def preview_output(raw, inputs=None):
    parts = pv._parts(raw)
    require(len(parts) >= 2 and len(relative(parts[-1])) == 1, "g18_output_path", 6)
    target = Path(raw)
    if inputs is not None:
        source = Path(inputs)
        require(not target.is_relative_to(source) and not source.is_relative_to(target), "g18_output_overlap", 6)
    try:
        require(quote_gate.output_path(raw) == target, "g18_output_path", 6)
    except ValueError:
        raise EvidenceError("g18_output_path", 6) from None
    with _anchor(str(target.parent)) as (parent, _):
        _absent(parent, target.name)


def publish(raw, files, *, inputs=None, verify=lambda: None):
    """Publish all bytes together, no overwrite. Never undo a completed rename."""
    rename = platform()
    preview_output(raw, inputs)
    require(type(files) is dict and 1 <= len(files) <= 12 and all(
        len(relative(name)) == 1 and type(body) is bytes and 0 < len(body) <= 32 * 1024**2
        for name, body in files.items()
    ), "g18_output_shape", 6)
    target = Path(raw)
    parent_path = str(target.parent)
    with _anchor(parent_path) as (parent, parent_id):
        stage_leaf = ".g18-" + uuid4().hex
        os.mkdir(stage_leaf, mode=0o700, dir_fd=parent)
        stage = None
        stage_id = None
        created = []
        committed = False
        try:
            stage = pv._open_dir(parent, stage_leaf)
            stage_id = pv._identity(stage, os.geteuid(), directory=True)
            for name, body in files.items():
                fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                             mode=0o600, dir_fd=stage)
                created.append(name)
                with os.fdopen(fd, "wb") as out:
                    require(out.write(body) == len(body), "g18_output_write", 6)
                    out.flush()
                    os.fsync(out.fileno())
            os.fsync(stage)
            verify()
            with _anchor(parent_path) as (_, now):
                require(now == parent_id, "g18_output_parent_changed", 6)
                named = os.stat(stage_leaf, dir_fd=parent, follow_symlinks=False)
                require(stat.S_ISDIR(named.st_mode) and (named.st_dev, named.st_ino) == stage_id[:2],
                        "g18_output_stage_changed", 6)
                if rename(parent, os.fsencode(stage_leaf), parent, os.fsencode(target.name), 1) != 0:
                    code = "g18_output_exists" if ctypes.get_errno() == errno.EEXIST else "g18_output_rename"
                    raise EvidenceError(code, 6)
                committed = True
            try:
                os.fsync(parent)
            except OSError:
                raise EvidenceError("g18_published_durability_unconfirmed", 6) from None
        finally:
            if stage is not None:
                try:
                    if not committed:
                        for name in created:
                            os.unlink(name, dir_fd=stage)
                        entry = os.stat(stage_leaf, dir_fd=parent, follow_symlinks=False)
                        if stage_id is not None and (entry.st_dev, entry.st_ino) == stage_id[:2]:
                            os.rmdir(stage_leaf, dir_fd=parent)
                finally:
                    os.close(stage)
