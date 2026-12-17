"""Synthetic, paid-call-free Ark protocol tests."""
import hashlib
from datetime import UTC, datetime, timedelta
from io import BytesIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills' / 'flow-director'))
from scripts.f1_gate0_binding import (  # noqa: E402
    AssetEvidence, Budget, ConfirmationStep, LocalApprovalAuthority, LocalConfirmation,
    PriceEvidence, QuoteInput, QuoteScope, ShotInput, bind_workloads, build_quote,
)
from scripts.flow_jobs_ledger import FlowJobsLedger  # noqa: E402
from scripts.seedance_provider import ArkCredential, JOBS, SeedanceError, SeedanceProvider  # noqa: E402

NOW = datetime(2026, 12, 17, 7, tzinfo=UTC)


def h(data):
    return hashlib.sha256(data).hexdigest()


def approval(authority, mode, roles, model):
    date = NOW.date()
    image = BytesIO()
    Image.new('RGB', (640, 360), (91, 38, 27)).save(image, 'PNG')
    blobs = {f'asset_{i}': image.getvalue() for i in range(len(roles))}
    project = json.dumps({'shots': [{'shot_id': 'shotA', 'prompt_5block': {'scene': 'Synthetic clay boat'}}]}).encode()
    scope = QuoteScope('project', 'mount', 'session', 'intent', 'ark_request_draft', h(project), 1,
                       ark_account_scope='fixture_profile')
    refs = [{'token': k, 'role': role, 'declared_aspect_ratio': '16:9'} for k, role in zip(blobs, roles)]
    shots = (ShotInput({'shot_id': 'shotA', 'provider_tier': 'tier3_commercial_hero', 'mode': mode,
                       'aspect_ratio': '16:9', 'timeline_ms': 5000, 'references': refs,
                       'render_seconds': 5, 'model': model}, 1),)
    assets = tuple(AssetEvidence(k, 'image', h(data), len(data)) for k, data in blobs.items())
    work, = bind_workloads(scope, shots, assets)
    price = PriceEvidence('shotA', work.sha256, 'ark_cn_draft', 'fixture_profile', 'cny_fen', 100,
                          'provider_published', 'synthetic_pricing', h(b'synthetic'), date, date + timedelta(days=1))
    snap = QuoteInput(scope, shots, assets, (price,), Budget('policy', date, date, 0, 1000, 0), date)
    q = build_quote(snap)
    r = authority.issue(snap, LocalConfirmation(q.scope_sha256, q.revision, 'owner_approve', ConfirmationStep.PRIMARY))
    return {'approved_by_user': True, 'snapshot': snap, 'receipt': r, 'shot_id': 'shotA',
            'source_plan': project, 'images': blobs}


class SeedanceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.authority = LocalApprovalAuthority(bytes(range(32)))
        self.requests = []
        self.when = NOW.timestamp()
        self.provider = SeedanceProvider(self.authority, FlowJobsLedger(self.root),
                                        credentials=lambda: ArkCredential('fixture_profile', 'fixture_only_key'),
                                        transport=self.request, clock=lambda: self.when)

    def request(self, method, endpoint, key, content):
        self.assertEqual(key, 'fixture_only_key')
        self.requests.append((method, endpoint, content))
        if method == 'POST':
            return {'id': 'synthetic-task'}
        return {'id': 'synthetic-task', 'status': 'running'}

    async def test_seedance_25_keyframes_and_resume(self):
        data = approval(self.authority, 'ark_first_last', ('first_frame', 'last_frame'), 'doubao-seedance-2-5-260628')
        result = await self.provider.submit(**data)
        method, endpoint, content = self.requests[0]
        self.assertEqual((method, endpoint), ('POST', JOBS))
        body = json.loads(content)
        self.assertEqual(body['ratio'], 'adaptive')
        self.assertEqual(body['duration'], 5)
        self.assertEqual([c['role'] for c in body['content'][1:]], ['first_frame', 'last_frame'])
        self.assertNotIn('omni_reference_task_type', body)
        self.assertTrue(all(c['image_url']['url'].startswith('data:image/png;base64,') for c in body['content'][1:]))
        resume = {k: data[k] for k in ('approved_by_user', 'snapshot', 'receipt', 'shot_id')}
        self.assertEqual(await self.provider.resume(**resume), {'task_id': result['task_id'], 'status': 'running'})
        self.assertEqual(self.requests[-1][:2], ('GET', JOBS + '/synthetic-task'))
        with self.assertRaisesRegex(SeedanceError, 'submission_already_reserved'):
            await self.provider.submit(**data)
        self.when += 1800
        with self.assertRaisesRegex(SeedanceError, 'no_resumable_task'):
            await self.provider.resume(**resume)
        self.assertEqual(len(self.requests), 2)
        self.assertNotIn('fixture_only_key', (self.root / 'flow_jobs_ledger.json').read_text())

    async def test_seedance_20_and_25_omni_modes_do_not_mix_keyframes(self):
        for model in ('doubao-seedance-2-0-260128', 'doubao-seedance-2-5-260628'):
            data = approval(self.authority, 'ark_omni_images', ('reference_image',), model)
            await self.provider.submit(**data)
            body = json.loads(self.requests[-1][2])
            self.assertEqual(body['content'][1]['role'], 'reference_image')
            self.assertEqual(body['ratio'], '16:9')
            self.assertEqual(body.get('omni_reference_task_type'), 'reference' if '-2-5-' in model else None)

    async def test_reference_or_approval_changes_do_not_touch_transport(self):
        data = approval(self.authority, 'ark_first', ('first_frame',), 'doubao-seedance-2-0-260128')
        for changes in ({'approved_by_user': 1}, {'receipt': None}, {'source_plan': b'{}'},
                        {'images': {'asset_0': b'substituted bytes'}}):
            with self.assertRaises(SeedanceError):
                await self.provider.submit(**(data | changes))
        self.assertEqual(self.requests, [])
        self.assertFalse((self.root / 'flow_jobs_ledger.json').exists())

    async def test_unknown_post_result_is_not_retried(self):
        data = approval(self.authority, 'ark_first', ('first_frame',), 'doubao-seedance-2-0-260128')
        seen = []
        def unavailable(*args):
            seen.append(args[0]); raise SeedanceError('provider_response_unknown')
        self.provider.transport = unavailable
        with self.assertRaisesRegex(SeedanceError, 'provider_response_unknown'):
            await self.provider.submit(**data)
        with self.assertRaisesRegex(SeedanceError, 'submission_already_reserved'):
            await self.provider.submit(**data)
        self.assertEqual(seen, ['POST'])


if __name__ == '__main__':
    unittest.main()
