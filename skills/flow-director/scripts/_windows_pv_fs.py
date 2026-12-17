"""Fail-closed native boundary for owner PV projects on fixed local NTFS.

All production path operations below the validated volume root are native,
single-component and handle-relative. OS administrators and owner-controlled
processes are not isolated by this module. No Windows path fallback.
"""
from contextlib import ExitStack, contextmanager
import ctypes as C
from ctypes import wintypes as W
from hashlib import sha256
from pathlib import Path
import re
from uuid import uuid4
from . import quote_gate
from .pv_project_assets import PvInputError

H, U, P, B, S = W.HANDLE, C.c_uint32, C.c_void_p, C.c_uint8, C.c_uint16
PP = C.POINTER(P)
_IO_READ = 1
_ADD_FILE = 2
_ADD_DIR = 4
_TRAVERSE = 0x20
_DELETE = 0x10000
_SHARE_READ = 1
_ACCESS_META = 0x00120080  # SYNCHRONIZE | READ_CONTROL | FILE_READ_ATTRIBUTES
_ACCESS_DIR = _ACCESS_META | _IO_READ | _TRAVERSE
_STATUS_COLLISION = 0xC0000035
_STATUS_MISSING = 0xC0000034
_STATUS_SHARE = 0xC0000043
_ATTR_REPARSE = 0x400
_FILE_OPEN = 1
_FILE_CREATE = 2
_FILE_REPARSE_POINT = 0x00200000
_FILE_SYNC = 0x20
_FILE_DIR = 1
_FILE_NOT_DIR = 0x40
_FILE_WRITE_THROUGH = 2
_OBJ_FLAGS = 0x1040  # OBJ_DONT_REPARSE | OBJ_CASE_INSENSITIVE
_RENAME = 10  # FILE_INFORMATION_CLASS, not FILE_INFO_BY_HANDLE_CLASS
_DISPOSITION = 13
_BAD_ACCESS = 0x500D0156  # generic all/write, delete, write owner/DACL, data/attributes/EA/child
_PRIVILEGED = frozenset(("S-1-5-18", "S-1-5-32-544"))


class _Unicode(C.Structure):
    _fields_ = [("length", S), ("maximum", S), ("buffer", P)]


class _Attrs(C.Structure):
    _fields_ = [("length", U), ("directory", H), ("name", C.POINTER(_Unicode)),
                ("flags", U), ("security", P), ("qos", P)]


class _StatusValue(C.Union):
    _fields_ = [("status", C.c_int32), ("pointer", P)]


class _Status(C.Structure):
    _fields_ = [("value", _StatusValue), ("info", C.c_size_t)]


class _Identity(C.Structure):
    _fields_ = [("volume", C.c_uint64), ("file", B * 16)]


class _Attributes(C.Structure):
    _fields_ = [("attributes", U), ("tag", U)]


class _Standard(C.Structure):
    _fields_ = [("allocation", C.c_int64), ("size", C.c_int64), ("links", U),
                ("delete_pending", B), ("directory", B)]


class _Basic(C.Structure):
    _fields_ = [("created", C.c_int64), ("accessed", C.c_int64), ("written", C.c_int64),
                ("changed", C.c_int64), ("attributes", U)]


class _Name(C.Structure):
    _fields_ = [("replace_or_flags", U), ("parent", H), ("name_size", U), ("name", W.WCHAR * 1)]


class _AclSize(C.Structure):
    _fields_ = [("count", U), ("used", U), ("free", U)]


def _api(lib, symbol, out, *args):
    fn = getattr(lib, symbol)
    fn.restype, fn.argtypes = out, args
    return fn


_k, _a, _n = (C.WinDLL(name, use_last_error=True, winmode=0x800)
              for name in ("kernel32.dll", "advapi32.dll", "ntdll.dll"))
_Close = _api(_k, "CloseHandle", W.BOOL, H)
_Process = _api(_k, "GetCurrentProcess", H)
_Thread = _api(_k, "GetCurrentThread", H)
_LocalFree = _api(_k, "LocalFree", P, P)
_Drive = _api(_k, "GetDriveTypeW", U, W.LPCWSTR)
_VolumeName = _api(_k, "GetVolumeNameForVolumeMountPointW", W.BOOL, W.LPCWSTR, W.LPWSTR, U)
_VolumeInfo = _api(_k, "GetVolumeInformationByHandleW", W.BOOL, H, W.LPWSTR, U,
                   C.POINTER(U), C.POINTER(U), C.POINTER(U), W.LPWSTR, U)
_CreateAnchor = _api(_k, "CreateFileW", H, W.LPCWSTR, U, U, P, U, U, H)
_Info = _api(_k, "GetFileInformationByHandleEx", W.BOOL, H, C.c_int, P, U)
_FinalName = _api(_k, "GetFinalPathNameByHandleW", U, H, W.LPWSTR, U, U)
_Compare = _api(_k, "CompareStringOrdinal", C.c_int, W.LPCWSTR, C.c_int, W.LPCWSTR, C.c_int, W.BOOL)
_FileType = _api(_k, "GetFileType", U, H)
_Read = _api(_k, "ReadFile", W.BOOL, H, P, U, C.POINTER(U), P)
_Write = _api(_k, "WriteFile", W.BOOL, H, P, U, C.POINTER(U), P)
_Flush = _api(_k, "FlushFileBuffers", W.BOOL, H)
_ProcessToken = _api(_a, "OpenProcessToken", W.BOOL, H, U, C.POINTER(H))
_ThreadToken = _api(_a, "OpenThreadToken", W.BOOL, H, U, W.BOOL, C.POINTER(H))
_Token = _api(_a, "GetTokenInformation", W.BOOL, H, C.c_int, P, U, C.POINTER(U))
_Security = _api(_a, "GetSecurityInfo", U, H, C.c_int, U, PP, PP, PP, PP, PP)
_AclInfo = _api(_a, "GetAclInformation", W.BOOL, P, P, U, C.c_int)
_GetAce = _api(_a, "GetAce", W.BOOL, P, U, PP)
_Sddl = _api(_a, "ConvertStringSecurityDescriptorToSecurityDescriptorW", W.BOOL, W.LPCWSTR, U, PP, C.POINTER(U))
_NtCreate = _api(_n, "NtCreateFile", C.c_int32, C.POINTER(H), U, C.POINTER(_Attrs),
                 C.POINTER(_Status), P, U, U, U, U, P, U)
_NtSet = _api(_n, "NtSetInformationFile", C.c_int32, H, C.POINTER(_Status), P, U, C.c_int)


def _require(ok, code):
    if not ok:
        raise PvInputError(code)


def _sid(address, start, end):
    _require(address and start <= address <= end - 8, "pv_windows_sid_invalid")
    data = C.string_at(address, 8)
    count = data[1]
    _require(data[0] == 1 and count <= 15 and address + 8 + 4 * count <= end,
             "pv_windows_sid_invalid")
    sub = C.string_at(address + 8, count * 4)
    return "-".join(("S", "1", str(int.from_bytes(data[2:], "big")),
                     *(str(int.from_bytes(sub[i:i + 4], "little")) for i in range(0, len(sub), 4))))


def _owner_sid():
    token = H()
    if _ThreadToken(_Thread(), 8, True, C.byref(token)):
        _Close(token)
        raise PvInputError("pv_windows_impersonation_not_supported")
    _require(C.get_last_error() == 1008 and _ProcessToken(_Process(), 8, C.byref(token)),
             "pv_windows_token_unavailable")
    try:
        size = U()
        _Token(token, 1, None, 0, C.byref(size))  # TokenUser
        _require(16 <= size.value <= 1024, "pv_windows_token_unavailable")
        record = C.create_string_buffer(size.value)
        _require(_Token(token, 1, record, size, C.byref(size)), "pv_windows_token_unavailable")
        start = C.addressof(record)
        return _sid(P.from_buffer(record).value, start, start + len(record))
    finally:
        _Close(token)


def _owner_only(h, owner):
    sid, acl, descriptor = P(), P(), P()
    _require(_Security(h, 1, 5, C.byref(sid), None, C.byref(acl), None, C.byref(descriptor)) == 0,
             "pv_windows_security_unavailable")  # SE_FILE_OBJECT, OWNER | DACL
    try:
        # The owner pointer is supplied by the kernel-backed API, not serialized metadata.
        if not sid.value or not acl.value or _sid(sid.value, sid.value, sid.value + 68) != owner:
            raise PvInputError("pv_owner_or_file_identity_invalid")
        summary = _AclSize()
        _require(_AclInfo(acl, C.byref(summary), C.sizeof(summary), 2)
                 and 8 <= summary.used <= 65535 and summary.count <= 256,
                 "pv_windows_security_unavailable")
        start, end = acl.value, acl.value + summary.used
        for index in range(summary.count):
            ace = P()
            _require(_GetAce(acl, index, C.byref(ace)) and ace.value and start + 8 <= ace.value <= end - 8,
                     "pv_windows_security_unavailable")
            record = C.string_at(ace, 8)
            size = int.from_bytes(record[2:4], "little")
            _require(16 <= size <= end - ace.value and record[0] in (0, 1),
                     "pv_windows_security_unavailable")
            trustee = _sid(ace.value + 8, ace.value, ace.value + size)
            if (record[0] == 0 and int.from_bytes(record[4:8], "little") & _BAD_ACCESS
                    and trustee != owner and trustee not in _PRIVILEGED):
                raise PvInputError("pv_owner_or_file_identity_invalid")
    finally:
        _LocalFree(descriptor)


@contextmanager
def _stage_acl(owner):
    sd = P()
    # Set owner explicitly; prevent broad parent ACE inheritance in staging.
    _require(_Sddl(f"O:{owner}D:P(A;OICI;FA;;;{owner})(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)",
                   1, C.byref(sd), None), "pv_windows_security_unavailable")
    try:
        yield sd
    finally:
        _LocalFree(sd)


def _status(status, code):
    value = status & 0xFFFFFFFF
    if value == 0:
        return
    if value == _STATUS_COLLISION:
        raise FileExistsError
    if value == _STATUS_MISSING:
        raise FileNotFoundError
    if value == _STATUS_SHARE:
        raise PvInputError("pv_owner_project_busy")
    raise PvInputError(code)


def _open(parent, name, stack, *, kind=None, access=None, create=False, sd=None, share=_SHARE_READ):
    _require(_component(name), "pv_windows_component_not_allowed")
    utf16 = name.encode("utf-16-le")
    storage = C.create_string_buffer(utf16 + b"\x00\x00")
    text = _Unicode(len(utf16), len(utf16) + 2, C.addressof(storage))
    a = _Attrs(C.sizeof(_Attrs), parent, C.pointer(text), _OBJ_FLAGS, sd.value if sd else None, None)
    status, h = _Status(), H()
    # FILE_DIRECTORY_FILE has a restricted compatibility list. Existing directories
    # use OPEN_REPARSE_POINT without DIRECTORY_FILE and are verified by handle.
    options = _FILE_SYNC | (_FILE_DIR | _FILE_WRITE_THROUGH if create and kind == "dir" else _FILE_REPARSE_POINT)
    if kind == "file":
        options |= _FILE_NOT_DIR | (_FILE_WRITE_THROUGH if create else 0)
    if access is None:
        access = _ACCESS_DIR if kind == "dir" else _ACCESS_META | (_IO_READ if kind == "file" else 0)
    status_code = _NtCreate(C.byref(h), access, C.byref(a), C.byref(status), None, 0,
                            share, _FILE_CREATE if create else _FILE_OPEN, options, None, 0)
    if h.value:
        stack.callback(_Close, h)
    _status(status_code, "pv_windows_open_refused")
    _require(h.value and status.info == (2 if create else 1), "pv_windows_open_result")
    return h


_VOLUME_ROOT = re.compile(r"\\\\\?\\Volume\{[0-9a-f-]{36}\}\\", re.ASCII | re.I)
_RESERVED = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³])(?:\..*)?\Z", re.I)


def _component(value):
    return (type(value) is str and 0 < len(value.encode("utf-16-le", "surrogatepass")) <= 510
            and value not in (".", "..") and value[-1] not in " ."
            and not _RESERVED.fullmatch(value.partition(".")[0].rstrip(" ."))
            and not any(ch in '<>:"/\\|?*$%' or ord(ch) < 32 or ord(ch) == 127
                        or 0xD800 <= ord(ch) <= 0xDFFF for ch in value))


def _split(raw):
    _require(type(raw) is str and len(raw) <= 4096, "pv_absolute_project_required")
    parsed = re.fullmatch(r"([A-Za-z]):[\\/](.+)", raw)
    _require(parsed is not None, "pv_absolute_project_required")
    parts = tuple(re.split(r"[\\/]", parsed[2]))
    _require(len(parts) <= 64 and all(_component(p) for p in parts), "pv_absolute_project_required")
    return parsed[1].upper() + ":\\", parts


def _same(a, b):
    return _Compare(a, -1, b, -1, True) == 2


def _drive_guid(drive):
    vol = C.create_unicode_buffer(64)
    _require(_Drive(drive) == 3 and _VolumeName(drive, vol, len(vol)) and _VOLUME_ROOT.fullmatch(vol.value),
             "pv_windows_local_ntfs_required")
    return vol.value


def _volume_anchor(drive, stack):
    vol = _drive_guid(drive)
    h = _CreateAnchor(vol, _ACCESS_DIR, _SHARE_READ, None, 3, 0x02200000, None)
    _require(h not in (None, H(-1).value), "pv_windows_volume_unavailable")
    stack.callback(_Close, h)
    name = C.create_unicode_buffer(32)
    _require(_VolumeInfo(h, None, 0, None, None, None, name, len(name)) and name.value == "NTFS",
             "pv_windows_local_ntfs_required")
    return vol.rstrip("\\"), h


def _get(h, tag, record):
    result = record()
    _require(_Info(h, tag, C.byref(result), C.sizeof(result)), "pv_windows_identity_unavailable")
    return result


def _check(h, canonical, directory, owner=None):
    tag = _get(h, 9, _Attributes)
    info = _get(h, 1, _Standard)
    ident = _get(h, 18, _Identity)
    _require(_FileType(h) == 1 and not tag.attributes & _ATTR_REPARSE and not tag.tag
             and bool(info.directory) == directory and not info.delete_pending
             and (directory or info.links == 1) and any(ident.file), "pv_owner_or_file_identity_invalid")
    actual = C.create_unicode_buffer(32768)
    n = _FinalName(h, actual, len(actual), 1)  # FILE_NAME_NORMALIZED | VOLUME_NAME_GUID
    _require(0 < n < len(actual) and _same(actual.value.rstrip("\\"), canonical),
             "pv_windows_path_identity_invalid")
    if owner is not None:
        _owner_only(h, owner)
    return (ident.volume, bytes(ident.file).hex()), info


def _version(h, canonical, owner):
    identity, info = _check(h, canonical, False, owner)
    basic = _get(h, 0, _Basic)
    return identity, info.size, basic.written, basic.changed, basic.attributes


def _delete(h):
    state, yes = _Status(), B(1)
    _status(_NtSet(h, C.byref(state), C.byref(yes), 1, _DISPOSITION), "pv_windows_cleanup_refused")


def _rename(h, final):
    # A simple name + NULL RootDirectory changes only the name in the
    # pinned source parent. Use NT class 10, which is not Win32 class 3.
    name = final.encode("utf-16-le")
    raw = C.create_string_buffer(C.sizeof(_Name) + len(name))
    header = _Name.from_buffer(raw)
    header.replace_or_flags, header.parent, header.name_size = 0, None, len(name)
    C.memmove(C.addressof(raw) + _Name.name.offset, name, len(name))
    status = _Status()
    _status(_NtSet(h, C.byref(status), raw, len(raw), _RENAME), "pv_atomic_no_replace_failed")


class Project:
    def __init__(self, uid, volume, drive, write):
        self.uid, self.volume, self.drive, self.write = uid, volume, drive, write
        self.fds, self.ids, self.names, self.ancestors = {}, {}, {}, []

    @property
    def mount_scope(self):
        stamp = sha256(repr(self.ids["root"]).encode("ascii")).hexdigest()[:48]
        return "pv_ntfs_" + stamp

    def pin(self, slot, h, canonical, owner):
        ident, _ = _check(h, canonical, True, owner)
        if self.ancestors and self.ancestors[0][3][0] != ident[0]:
            raise PvInputError("pv_cross_mount_directory")
        self.ancestors.append((h, canonical, owner, ident))
        if slot is not None:
            self.fds[slot], self.names[slot] = h, canonical
            self.ids[slot] = (self.volume.lower(), *ident)

    def revalidate(self):
        _require(_same(_drive_guid(self.drive).rstrip("\\"), self.volume), "pv_project_replaced")
        for h, canonical, owner, identity in self.ancestors:
            if _check(h, canonical, True, owner)[0] != identity:
                raise PvInputError("pv_project_replaced")

    def read(self, group, name, cap):
        from .pv_project_fs import _LEAF
        _require(group in ("plans", "approvals", "assets") and type(name) is str
                 and _LEAF.fullmatch(name) and type(cap) is int and 1 <= cap <= 3 * 1024**2,
                 "pv_unrecognized_input")
        return self._read_regular(self.fds[group], self.names[group], name, cap)

    def read_selected_board(self, parts, cap):
        _require(type(parts) is tuple and 1 <= len(parts) <= 12 and type(cap) is int and 1 <= cap <= 1024**2
                 and all(_component(p) for p in parts) and parts[-1].lower().endswith(".json"),
                 "pv_selected_board_not_allowed")
        parent, canonical = self.fds["root"], self.names["root"]
        with ExitStack() as stack:
            checked = []
            for name in parts[:-1]:
                parent = _open(parent, name, stack, kind="dir")
                canonical += "\\" + name
                ident, _ = _check(parent, canonical, True, self.uid)
                _require(ident[0] == self.ids["root"][1], "pv_cross_mount_directory")
                checked.append((parent, canonical, ident))
            result = self._read_regular(parent, canonical, parts[-1], cap)
            for h, path, ident in checked:
                _require(_check(h, path, True, self.uid)[0] == ident, "pv_selected_board_changed")
            return result

    def _read_regular(self, parent, canonical, name, cap):
        with ExitStack() as stack:
            h = _open(parent, name, stack, kind="file")
            path = canonical + "\\" + name
            before = _version(h, path, self.uid)
            _require(before[0][0] == self.ids["root"][1], "pv_cross_mount_input")
            size = before[1]
            _require(0 < size <= cap, "pv_input_exceeds_bound")
            data, got = C.create_string_buffer(size + 1), U()
            _require(_Read(h, data, len(data), C.byref(got), None) and got.value == size,
                     "pv_input_changed")
            same = _open(parent, name, stack, kind="file")
            _require(before == _version(h, path, self.uid) == _version(same, path, self.uid), "pv_input_changed")
            return data.raw[:size]

    def require_unpublished(self, name):
        from .pv_project_fs import _TARGET
        _require(type(name) is str and _TARGET.fullmatch(name), "pv_invalid_output_name")
        try:
            with ExitStack() as stack:
                _open(self.fds["output"], name, stack)
        except FileNotFoundError:
            return
        raise PvInputError("pv_preview_already_exists")

    def publish(self, final, artifacts):
        from .pv_project_fs import _ARTIFACT_LIMITS
        _require(self.write, "pv_windows_write_lease_required")
        _require(artifacts.keys() == _ARTIFACT_LIMITS.keys()
                 and all(type(body) is bytes and 0 < len(body) <= _ARTIFACT_LIMITS[name]
                         for name, body in artifacts.items()), "pv_invalid_artifact_set")
        self.revalidate()
        self.require_unpublished(final)
        target, temp = self.fds["output"], ".pv-stage-" + uuid4().hex
        directory = self.names["output"] + "\\" + temp
        with ExitStack() as root:
            sd = root.enter_context(_stage_acl(self.uid))
            stage = _open(target, temp, root, kind="dir", create=True, sd=sd,
                          access=_ACCESS_DIR | _ADD_FILE | _DELETE)
            made = {}
            committed = False
            try:
                stage_id, _ = _check(stage, directory, True, self.uid)
                _require(stage_id[0] == self.ids["root"][1], "pv_stage_replaced")
                for name, body in artifacts.items():
                    path = directory + "\\" + name
                    with ExitStack() as file:
                        h = _open(stage, name, file, kind="file", create=True, share=0, sd=sd,
                                  access=_ACCESS_META | _ADD_FILE | _DELETE)
                        try:
                            made[name] = _check(h, path, False, self.uid)[0]
                            data, got = C.create_string_buffer(body, len(body)), U()
                            _require(_Write(h, data, len(body), C.byref(got), None) and got.value == len(body)
                                     and _Flush(h) and _check(h, path, False, self.uid)[1].size == len(body),
                                     "pv_windows_artifact_write_failed")
                        except BaseException:
                            if name not in made:
                                _delete(h)  # Exactly the object this call created.
                            raise
                self.revalidate()
                _require(_check(stage, directory, True, self.uid)[0] == stage_id, "pv_stage_replaced")
                for name, ident in made.items():
                    with ExitStack() as file:
                        h = _open(stage, name, file, kind="file")
                        current, info = _check(h, directory + "\\" + name, False, self.uid)
                        _require(current == ident and info.size == len(artifacts[name]), "pv_stage_replaced")
                        staged, got = C.create_string_buffer(info.size + 1), U()
                        _require(_Read(h, staged, len(staged), C.byref(got), None) and got.value == info.size
                                 and staged.raw[:info.size] == artifacts[name], "pv_stage_replaced")
                try:
                    _rename(stage, final)
                except FileExistsError:
                    raise PvInputError("pv_preview_already_exists") from None
                committed = True
                # Data handles were flushed, but full directory crash durability is
                # not asserted for a non-elevated Windows owner process.
                return False
            finally:
                if not committed:
                    for name, ident in made.items():
                        with ExitStack() as file:
                            h = _open(stage, name, file, kind="file", share=0, access=_ACCESS_META | _DELETE)
                            if _check(h, directory + "\\" + name, False, self.uid)[0] == ident:
                                _delete(h)
                    _delete(stage)  # Won't remove a nonempty directory or follow an alias.


@contextmanager
def owner_project(raw, *, write):
    from .pv_project_fs import _DIRS
    owner = _owner_sid()
    drive, parts = _split(raw)
    with ExitStack() as stack:
        vol, parent = _volume_anchor(drive, stack)
        project = Project(owner, vol, drive, write)
        canonical = vol
        project.pin(None, parent, canonical, None)
        for i, name in enumerate(parts):
            last = i + 1 == len(parts)
            # All root opens share only READ. FILE_ADD_FILE on a writer adds
            # write access, so two reads can coexist but a writer excludes both.
            parent = _open(parent, name, stack, kind="dir",
                           access=_ACCESS_DIR | (_ADD_FILE if last and write else 0))
            canonical += "\\" + name
            project.pin("root" if last else None, parent, canonical, owner if last else None)
        try:
            if quote_gate.output_path(raw) != Path(raw):
                raise ValueError
        except (OSError, ValueError):
            raise PvInputError("pv_project_not_allowed") from None
        for parent_name, names in (("root", ("pv",)), ("pv", _DIRS)):
            for name in names:
                access = _ACCESS_DIR | (_ADD_DIR if write and name == "output" else 0)
                h = _open(project.fds[parent_name], name, stack, kind="dir", access=access)
                project.pin(name, h, project.names[parent_name] + "\\" + name, owner)
        yield project
