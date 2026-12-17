"""G13: synthetic persistence and approved known-task-only adapter checks."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

import support
import test_g12_seedance_provider as g12
from scripts import flow_jobs_ledger as file_ledger, seedance_provider as ark

A, B, MEDIA = "a" * 64, "b" * 64, "c" * 64
CHILD = """
import os, sys
sys.path.insert(0, sys.argv[1])
import support
from pathlib import Path
from scripts.flow_jobs_ledger import FlowJobsLedger, LedgerError
ledger = FlowJobsLedger(Path(sys.argv[2]))
if sys.argv[3] == "crash":
    if not ledger.reserve(sys.argv[4], 1000):
        os._exit(3)
    with ledger._transaction():
        os._exit(0)
try:
    print(ledger.claim_media(sys.argv[4], sys.argv[5], 1001))
except LedgerError as exc:
    if str(exc) != "ledger_busy_or_unavailable":
        raise
    print("busy")
"""


class PersistedLedgerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="flow_g13_ledger_"))).resolve()
        self.ledger = file_ledger.FlowJobsLedger(self.root)
        self.index = self.root / "flow_jobs_ledger.json"

    def worker(self, op, key):
        return subprocess.run([sys.executable, "-B", "-c", CHILD, str(Path(__file__).resolve().parent),
                               str(self.root), op, key, MEDIA], capture_output=True, timeout=20, check=True)

    def test_process_restart_does_not_repeat_an_unknown_reservation(self):
        self.worker("crash", A)
        self.assertEqual(json.loads(self.index.read_text())["jobs"], {A: {"at": 1000, "task": None}})
        self.assertFalse(self.ledger.reserve(A, 1001))
        self.assertIsNone(self.ledger.resumable_task(A, 1001))
        self.ledger.attach_task(A, "synthetic-a")
        self.assertEqual(self.ledger.resumable_task(A, 1001), "synthetic-a")

    def test_only_one_process_can_claim_overlapping_fingerprint(self):
        for key, task in ((A, "synthetic-a"), (B, "synthetic-b")):
            self.assertTrue(self.ledger.reserve(key, 1000))
            self.ledger.attach_task(key, task)
        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(lambda key: self.worker("claim", key).stdout.strip(), (A, B)))
        self.assertEqual(results.count(b"True"), 1)
        self.assertIn(results[1 - results.index(b"True")], (b"False", b"busy"))
        state = json.loads(self.index.read_text())
        winner = (A, B)[results.index(b"True")]
        self.assertEqual(state["claims"], {MEDIA: {"at": 1001, "job": winner}})
        loser = B if winner == A else A
        self.assertFalse(file_ledger.FlowJobsLedger(self.root).claim_media(loser, MEDIA, 1002))

    def test_corrupt_records_are_not_reset_or_coerced(self):
        base = {"schema": 1, "jobs": {A: {"at": 1000, "task": "synthetic-a"}}, "claims": {}}
        malformed = [
            b'{"schema":1,"schema":1,"jobs":{},"claims":{}}',
            json.dumps(dict(base, schema=True)).encode(),
            json.dumps(dict(base, claims={MEDIA: {"at": 1000, "job": []}})).encode(),
            json.dumps(dict(base, claims={MEDIA: {"at": 999, "job": A}})).encode(),
        ]
        for raw in malformed:
            self.index.write_bytes(raw)
            with self.assertRaisesRegex(file_ledger.LedgerError, "invalid_ledger"):
                self.ledger.reserve(B, 1001)
            self.assertEqual(self.index.read_bytes(), raw)

    def test_failed_replace_does_not_change_existing_ledger(self):
        self.assertTrue(self.ledger.reserve(A, 1000))
        before = self.index.read_bytes()
        with patch.object(file_ledger.os, "replace", side_effect=OSError("synthetic replacement failure")):
            with self.assertRaisesRegex(file_ledger.LedgerError, "ledger_durability_unconfirmed"):
                self.ledger.reserve(B, 1001)
        self.assertEqual(self.index.read_bytes(), before)
        self.assertEqual(list(self.root.glob(".flow_jobs_*")), [self.ledger.lock])


class ApprovedResumeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="flow_g13_ark_"))).resolve()
        self.authority = g12.LocalApprovalAuthority(bytes(range(32)))
        self.now = g12.NOW.timestamp()
        self.ledger = file_ledger.FlowJobsLedger(self.root)
        self.requests, self.credential_lookups = [], []
        self.sent, self.allow_reply, self.mock_done = (threading.Event() for _ in range(3))
        self.resume_reply = {"id": "synthetic-a", "status": "running"}
        self.provider = ark.SeedanceProvider(self.authority, self.ledger, credentials=self.credential,
                                            transport=self.request, clock=lambda: self.now)
        self.enterContext(patch.object(ark, "HTTPSConnection", side_effect=AssertionError("No live provider calls")))
        self.submit_args = g12.approval(self.authority, "ark_first", ("first_frame",), "doubao-seedance-2-0-260128")
        self.resume_args = {k: self.submit_args[k] for k in ("approved_by_user", "snapshot", "receipt", "shot_id")}

    def credential(self):
        self.credential_lookups.append(True)
        return ark.ArkCredential("fixture_profile", "test_key_only_1")

    def request(self, method, path, _key, body):
        self.requests.append((method, path, body))
        return {"id": "synthetic-a"} if method == "POST" else self.resume_reply

    async def test_resume_is_bound_to_approval_known_task_and_exact_window(self):
        with self.assertRaisesRegex(ark.SeedanceError, "no_resumable_task"):
            await self.provider.resume(**self.resume_args)
        self.assertEqual((self.requests, self.credential_lookups), ([], []))
        receipt = await self.provider.submit(**self.submit_args)
        args = self.resume_args | {"approved_by_user": False}
        with self.assertRaisesRegex(ark.SeedanceError, "gate0_required"):
            await self.provider.resume(**args)
        self.assertEqual(len(self.credential_lookups), 1)
        self.now += file_ledger.RESUME_SECONDS - 1
        result = await self.provider.resume(**self.resume_args)
        self.assertEqual(result, {"task_id": receipt["task_id"], "status": "running"})
        self.assertEqual(self.requests[-1], ("GET", ark.JOBS + "/synthetic-a", None))
        self.now += 1
        with self.assertRaisesRegex(ark.SeedanceError, "no_resumable_task"):
            await self.provider.resume(**self.resume_args)
        self.assertEqual([value[0] for value in self.requests], ["POST", "GET"])
        self.assertEqual(len(self.credential_lookups), 2)

    async def test_unusable_result_is_clean_rejection_and_never_followed(self):
        await self.provider.submit(**self.submit_args)
        for reply in (None, {"id": "foreign-test-task", "status": "running"},
                      {"id": "synthetic-a", "status": "succeeded", "content": {"video_url": "not a URL"}},
                      {"id": "synthetic-a", "status": "succeeded", "content": {"video_url": "https://["}}):
            self.resume_reply = reply
            with self.assertRaisesRegex(ark.SeedanceError, "invalid_provider_reply"):
                await self.provider.resume(**self.resume_args)
        self.assertEqual([req[:2] for req in self.requests[1:]], [("GET", ark.JOBS + "/synthetic-a")] * 4)
        self.assertNotIn("video_url", self.ledger.index.read_text())
        self.assertNotIn("test_key_only_1", self.ledger.index.read_text())

    async def test_cancelled_submitting_caller_does_not_reissue_mock_post(self):
        original = self.request
        def slow(method, route, key, body):
            self.sent.set()
            try:
                if not self.allow_reply.wait(timeout=10):
                    raise AssertionError("fixture was never released")
                return original(method, route, key, body)
            finally:
                self.mock_done.set()
        self.provider.transport = slow
        pending = asyncio.create_task(self.provider.submit(**self.submit_args))
        try:
            self.assertTrue(await asyncio.to_thread(self.sent.wait, 5))
            pending.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await pending
        finally:
            self.allow_reply.set()
        with self.assertRaisesRegex(ark.SeedanceError, "submission_already_reserved"):
            await self.provider.submit(**self.submit_args)
        with self.assertRaisesRegex(ark.SeedanceError, "no_resumable_task"):
            await self.provider.resume(**self.resume_args)
        self.assertTrue(await asyncio.to_thread(self.mock_done.wait, 5))
        self.assertEqual([item[0] for item in self.requests], ["POST"])

    @unittest.skipUnless(os.name == "posix", "POSIX parent fsync witness")
    async def test_unknown_parent_sync_never_reaches_even_mock_transport(self):
        fsync = file_ledger.os.fsync
        parent_checks = []
        def failed_parent(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                parent_checks.append(fd)
                raise OSError("synthetic directory persistence failure")
            return fsync(fd)
        with patch.object(file_ledger.os, "fsync", side_effect=failed_parent):
            with self.assertRaisesRegex(file_ledger.LedgerError, "ledger_durability_unconfirmed"):
                await self.provider.submit(**self.submit_args)
        self.assertEqual(len(parent_checks), 1)
        self.assertEqual(self.requests, [])
        self.assertTrue(self.ledger.index.exists())
        with self.assertRaisesRegex(ark.SeedanceError, "submission_already_reserved"):
            await self.provider.submit(**self.submit_args)
        self.assertEqual(self.requests, [])
