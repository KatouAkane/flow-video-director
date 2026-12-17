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
        with self.index.open('rb') as stream:
            check(os.path.samestat(before, os.fstat(stream.fileno()))
                  and os.path.samestat(before, local_stat(self.index)), 'ledger_file_changed')
            raw = stream.read(MAX_BYTES + 1)
        check(len(raw) <= MAX_BYTES)
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError) as error:
            raise LedgerError('invalid_ledger') from error
        check(type(data) is dict and set(data) == {'schema', 'jobs', 'claims'} and data['schema'] == 1)
        jobs, claims = data['jobs'], data['claims']
        check(type(jobs) is dict and type(claims) is dict and len(jobs) <= MAX_ENTRIES and len(claims) <= MAX_ENTRIES)
        for key, row in jobs.items():
            check(token(_SHA, key) and type(row) is dict and set(row) == {'at', 'task'} and now_value(row['at'])
                  and (row['task'] is None or token(_TASK, row['task'])))
        for key, row in claims.items():
            check(token(_SHA, key) and type(row) is dict and set(row) == {'at', 'job'} and now_value(row['at'])
                  and row['job'] in jobs and jobs[row['job']]['task'] is not None)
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
            self._same_root()
            try:
                local_stat(self.index)
            except FileNotFoundError:
                pass
            os.replace(temp, self.index)
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)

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
                    yield self._read()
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
