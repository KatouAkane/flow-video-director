"""Synthetic local ledger tests. No provider or media network access."""
import concurrent.futures
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills' / 'flow-director'))
from scripts.flow_jobs_ledger import (  # noqa: E402
    CLAIM_SECONDS, RESUME_SECONDS, FlowJobsLedger, LedgerError,
)


class FlowJobsLedgerTests(unittest.TestCase):
    def test_only_one_charge_intent_across_competing_instances(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            key = 'a' * 64
            start = threading.Barrier(6)

            def request():
                ledger = FlowJobsLedger(root)
                start.wait(timeout=3)
                try:
                    return ledger.reserve(key, 1000)
                except LedgerError as error:
                    self.assertEqual(str(error), 'ledger_busy_or_unavailable')
                    return False

            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
                results = list(pool.map(lambda _: request(), range(6)))
            self.assertEqual(sum(results), 1)
            again = FlowJobsLedger(root)
            self.assertFalse(again.reserve(key, 1001))
            # A disconnected response without any task ID is not resubmitted.
            self.assertIsNone(again.resumable_task(key, 1001))
            self.assertFalse(again.reserve(key, 1000 + CLAIM_SECONDS * 2))
            self.assertEqual(len(json.loads((root / 'flow_jobs_ledger.json').read_text())['jobs']), 1)

    def test_same_task_resume_and_fingerprint_windows(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            a, b, sha = 'a' * 64, 'b' * 64, 'c' * 64
            ledger = FlowJobsLedger(root)
            self.assertTrue(ledger.reserve(a, 1000))
            self.assertTrue(ledger.reserve(b, 1001))
            ledger.attach_task(a, 'task-alpha')
            ledger.attach_task(b, 'task-beta')
            ledger.attach_task(a, 'task-alpha')
            with self.assertRaisesRegex(LedgerError, 'job_identity_changed'):
                ledger.attach_task(a, 'task-other')
            reopened = FlowJobsLedger(root)
            self.assertEqual(reopened.resumable_task(a, 1000 + RESUME_SECONDS - 1), 'task-alpha')
            self.assertIsNone(reopened.resumable_task(a, 1000 + RESUME_SECONDS))
            self.assertTrue(reopened.claim_media(a, sha, 1002))
            self.assertFalse(reopened.claim_media(b, sha, 1002 + CLAIM_SECONDS - 1))
            self.assertTrue(reopened.claim_media(b, sha, 1002 + CLAIM_SECONDS))
            self.assertFalse(reopened.claim_media(a, sha, 1003 + CLAIM_SECONDS))

    def test_unreadable_state_does_not_start_a_fresh_charge_attempt(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            path = root / 'flow_jobs_ledger.json'
            path.write_text('incomplete local data', encoding='ascii')
            with self.assertRaisesRegex(LedgerError, 'invalid_ledger'):
                FlowJobsLedger(root).reserve('1' * 64, 1000)
            self.assertEqual(path.read_text(encoding='ascii'), 'incomplete local data')


if __name__ == '__main__':
    unittest.main()
