"""Owner-local JSON ledger. No network, credentials, asset paths, or paid side effects."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import stat
from tempfile import NamedTemporaryFile

RESUME_SECONDS = 30 * 60
CLAIM_SECONDS = 7 * 24 * 60 * 60
MAX_BYTES = 512 * 1024
MAX_ENTRIES = 1024
_SHA = re.compile(r'[0-9a-f]{64}', re.ASCII)
_TASK = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,127}', re.ASCII)


class LedgerError(ValueError):
    pass


def check(condition, error='invalid_ledger'):
    if not condition:
        raise LedgerError(error)


def token(regex, value):
    return type(value) is str and regex.fullmatch(value) is not None


def now_value(value):
    return type(value) is int and 0 <= value < (1 << 53)


def _strict_object(pairs):
    record = {}
    for key, value in pairs:
        check(key not in record)
        record[key] = value
    return record


def _reject_constant(_value):
    raise LedgerError('invalid_ledger')


def local_stat(path, directory=False):
    info = path.lstat()
    check((stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))
          and not getattr(info, 'st_file_attributes', 0) & 1024
          and (directory or info.st_nlink == 1), 'nonlocal_ledger')
    return info


@contextmanager
def held(fd):
    # OS-owned locks release on process exit; no lock deletion or stale stealing.
    if os.name == 'nt':
        import msvcrt
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        try:
            yield
        finally:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)


class FlowJobsLedger:
    """Pass the already-authorized local project root, never a client path."""

    def __init__(self, root: Path):
        self.root = Path(os.path.abspath(root))
        check(self.root.resolve(strict=True) == self.root, 'nonlocal_ledger')
        self.identity = local_stat(self.root, True)
        self.index = self.root / 'flow_jobs_ledger.json'
        self.lock = self.root / '.flow_jobs_ledger.lock'

    def _same_root(self):
        check(os.path.samestat(self.identity, local_stat(self.root, True))
              and self.root.resolve(strict=True) == self.root, 'ledger_root_changed')

    def _read(self):
        data = {'schema': 1, 'jobs': {}, 'claims': {}}
        try:
            before = local_stat(self.index)
        except FileNotFoundError:
            return data
        flags = (os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
                 | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_CLOEXEC', 0))
        fd = os.open(self.index, flags)
        with os.fdopen(fd, 'rb') as stream:
            opened = os.fstat(stream.fileno())
            check(os.path.samestat(before, opened)
                  and os.path.samestat(before, local_stat(self.index)), 'ledger_file_changed')
            raw = stream.read(MAX_BYTES + 1)
            after = os.fstat(stream.fileno())
            named = local_stat(self.index)
            check(os.path.samestat(before, after) and os.path.samestat(before, named)
                  and (opened.st_size, opened.st_mtime_ns, opened.st_ctime_ns) ==
                      (after.st_size, after.st_mtime_ns, after.st_ctime_ns)
                  and (before.st_size, before.st_mtime_ns, before.st_ctime_ns) ==
                      (named.st_size, named.st_mtime_ns, named.st_ctime_ns)
                  and (before.st_size, before.st_mtime_ns) ==
                      (after.st_size, after.st_mtime_ns), 'ledger_file_changed')
        check(len(raw) <= MAX_BYTES)
        try:
            data = json.loads(raw.decode('ascii'), object_pairs_hook=_strict_object, parse_constant=_reject_constant)
        except (ValueError, RecursionError):
            raise LedgerError('invalid_ledger') from None
        check(type(data) is dict and set(data) == {'schema', 'jobs', 'claims'}
              and type(data['schema']) is int and data['schema'] == 1)
        jobs, claims = data['jobs'], data['claims']
        check(type(jobs) is dict and type(claims) is dict and len(jobs) <= MAX_ENTRIES and len(claims) <= MAX_ENTRIES)
        for key, row in jobs.items():
            check(token(_SHA, key) and type(row) is dict and set(row) == {'at', 'task'} and now_value(row['at'])
                  and (row['task'] is None or token(_TASK, row['task'])))
        for key, row in claims.items():
            check(token(_SHA, key) and type(row) is dict and set(row) == {'at', 'job'} and now_value(row['at'])
                  and token(_SHA, row['job']) and row['job'] in jobs
                  and jobs[row['job']]['task'] is not None and row['at'] >= jobs[row['job']]['at'])
        return data

    def _write(self, data):
        raw = (json.dumps(data, sort_keys=True, separators=(',', ':')) + '\n').encode('ascii')
        check(len(raw) <= MAX_BYTES, 'ledger_full')
        temp = None
        try:
            self._same_root()
            with NamedTemporaryFile(dir=self.root, prefix='.flow_jobs_', delete=False) as out:
                temp = Path(out.name)
                out.write(raw)
                out.flush()
                os.fsync(out.fileno())
                staged = os.fstat(out.fileno())
            self._same_root()
            try:
                local_stat(self.index)
            except FileNotFoundError:
                pass
            self._replace(temp, staged)
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)

    def _replace(self, temp, staged):
        try:
            if os.name == 'nt':
                # Process-restart atomicity only. Full NTFS power-loss durability
                # is not proven by Python's atomic replacement or this ledger.
                check(os.path.samestat(staged, local_stat(temp)), 'ledger_temp_changed')
                os.replace(temp, self.index)
                return
            check(os.name == 'posix' and hasattr(os, 'O_DIRECTORY') and hasattr(os, 'O_NOFOLLOW'),
                  'ledger_durability_unconfirmed')
            fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, 'O_CLOEXEC', 0))
            try:
                check(os.path.samestat(self.identity, os.fstat(fd)), 'ledger_root_changed')
                named = os.stat(temp.name, dir_fd=fd, follow_symlinks=False)
                check(stat.S_ISREG(named.st_mode) and named.st_nlink == 1 and os.path.samestat(staged, named),
                      'ledger_temp_changed')
                os.replace(temp.name, self.index.name, src_dir_fd=fd, dst_dir_fd=fd)
                # Atomic naming and persistence are separate. A failure here may
                # leave a visible reservation; never undo it or proceed to POST.
                os.fsync(fd)
            finally:
                os.close(fd)
        except (OSError, NotImplementedError):
            raise LedgerError('ledger_durability_unconfirmed') from None

    @contextmanager
    def _transaction(self):
        self._same_root()
        try:
            local_stat(self.lock)
        except FileNotFoundError:
            pass
        fd = os.open(self.lock, os.O_RDWR | os.O_CREAT | getattr(os, 'O_BINARY', 0) |
                     getattr(os, 'O_NOFOLLOW', 0), 0o600)
        try:
            check(os.path.samestat(os.fstat(fd), local_stat(self.lock)), 'ledger_lock_changed')
            try:
                with held(fd):
                    self._same_root()
                    check(os.path.samestat(os.fstat(fd), local_stat(self.lock)), 'ledger_lock_changed')
                    yield self._read()
                    self._same_root()
                    check(os.path.samestat(os.fstat(fd), local_stat(self.lock)), 'ledger_lock_changed')
            except (BlockingIOError, PermissionError) as error:
                raise LedgerError('ledger_busy_or_unavailable') from error
        finally:
            os.close(fd)

    def reserve(self, key, now):
        """Persist one-shot intent BEFORE a paid call. Unknown outcomes never retry automatically."""
        check(token(_SHA, key) and now_value(now), 'invalid_job')
        with self._transaction() as data:
            if key in data['jobs']:
                return False
            check(len(data['jobs']) < MAX_ENTRIES, 'ledger_full')
            data['jobs'][key] = {'at': now, 'task': None}
            self._write(data)
            return True

    def attach_task(self, key, task):
        check(token(_SHA, key) and token(_TASK, task), 'invalid_job')
        with self._transaction() as data:
            row = data['jobs'].get(key)
            check(row is not None and row['task'] in (None, task), 'job_identity_changed')
            if row['task'] is None:
                row['task'] = task
                self._write(data)

    def resumable_task(self, key, now):
        check(token(_SHA, key) and now_value(now), 'invalid_job')
        with self._transaction() as data:
            row = data['jobs'].get(key)
            return row['task'] if row and 0 <= now - row['at'] < RESUME_SECONDS else None

    def claim_media(self, key, sha256, now):
        """Record verified local media bytes, not a signed provider URL or file path."""
        check(token(_SHA, key) and token(_SHA, sha256) and now_value(now), 'invalid_claim')
        with self._transaction() as data:
            job = data['jobs'].get(key)
            check(job is not None and job['task'] is not None and now >= job['at'], 'unknown_job')
            old = data['claims'].get(sha256)
            if old and now - old['at'] < CLAIM_SECONDS:
                return old['job'] == key
            check(old is not None or len(data['claims']) < MAX_ENTRIES, 'ledger_full')
            data['claims'][sha256] = {'at': now, 'job': key}
            self._write(data)
            return True
