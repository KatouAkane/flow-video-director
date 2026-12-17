"""Owner-approved Ark video adapter. No networking on import and no automatic POST retry."""
from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass, field
from datetime import UTC, datetime
from hashlib import sha256
from http.client import HTTPSConnection, HTTPException
from io import BytesIO
import json
import os
from pathlib import Path
import re
from time import time
from urllib.parse import urlsplit

from PIL import Image, UnidentifiedImageError

from .f1_gate0_binding import ApprovalReceipt, BindingError, LocalApprovalAuthority, QuoteInput
from .f1_provider_planner import ArkRequestDraft
from .flow_jobs_ledger import FlowJobsLedger, local_stat

HOST = 'ark.cn-beijing.volces.com'
JOBS = '/api/v3/contents/generations/tasks'
PROFILE = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,47}', re.ASCII)
TASK_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,127}', re.ASCII)
MAX_MEDIA = 16 << 20
MAX_PLAN = 512 << 10
MAX_RESPONSE = 1 << 20


class SeedanceError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class ArkCredential:
    account_scope: str
    api_key: str = field(repr=False)


def need(condition, reason):
    if not condition:
        raise SeedanceError(reason)


def token(regex, value):
    return type(value) is str and regex.fullmatch(value) is not None


def load_ark_credential():
    key = os.getenv('ARK_API_KEY')
    profile = os.getenv('FLOW_ARK_ACCOUNT_SCOPE')
    if key is None:
        try:
            path = Path.home() / '.flow-director' / 'providers.json'
            local_stat(path.parent, True)
            info = local_stat(path)
            need(info.st_size <= 16_384, 'invalid_provider_settings')
            with path.open('rb') as handle:
                need(os.path.samestat(info, os.fstat(handle.fileno())) and
                     os.path.samestat(info, local_stat(path)), 'invalid_provider_settings')
                raw = handle.read(16_385)
            need(len(raw) <= 16_384, 'invalid_provider_settings')
            settings = json.loads(raw)['ark']
            key, profile = settings['api_key'], settings['account_scope']
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise SeedanceError('ark_not_configured') from error
    return ArkCredential(profile, key)


def _credential(expected_scope, loader):
    value = loader()
    need(type(value) is ArkCredential and token(PROFILE, value.account_scope) and
         value.account_scope == expected_scope and type(value.api_key) is str and
         8 <= len(value.api_key) <= 512 and all(33 <= ord(c) <= 126 for c in value.api_key),
         'ark_account_not_authorized')
    return value


def _quote(approved_by_user, authority, receipt, snapshot, shot_id, clock, *, resume=False):
    need(approved_by_user is True and type(authority) is LocalApprovalAuthority and
         type(receipt) is ApprovalReceipt and type(snapshot) is QuoteInput and
         snapshot.scope.purpose == 'ark_request_draft' and token(PROFILE, shot_id), 'gate0_required')
    now = int(clock())
    need(resume or snapshot.as_of == datetime.fromtimestamp(now, UTC).date(), 'gate0_refresh_required')
    try:
        quote = authority.verify(receipt, snapshot)
    except BindingError as error:
        raise SeedanceError('gate0_rejected') from error
    matches = [line for line in quote.lines if line.work.plan.shot.shot_id == shot_id]
    need(len(matches) == 1, 'missing_approved_shot')
    line = matches[0]
    need(line.state == 'priced' and line.currency == 'cny_fen' and line.work.venue == 'ark_cn_draft' and
         line.work.candidates == 1 and type(line.work.plan) is ArkRequestDraft, 'unapproved_ark_workload')
    job = sha256(json.dumps([snapshot.scope.project_id, snapshot.scope.ark_account_scope, line.work.sha256],
                            separators=(',', ':')).encode('ascii')).hexdigest()
    return line.work, job, now


def _prompt(source_plan, source_sha, shot_id):
    need(type(source_plan) is bytes and 0 < len(source_plan) <= MAX_PLAN and
         sha256(source_plan).hexdigest() == source_sha, 'approved_plan_changed')
    try:
        plan = json.loads(source_plan)
        rows = [row for row in plan['shots'] if row.get('shot_id') == shot_id]
        if len(rows) != 1:
            raise ValueError
        blocks = rows[0]['prompt_5block']
        text = ' '.join(value.strip() for value in blocks.values())
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        raise SeedanceError('invalid_shot_prompt') from error
    need(0 < len(text) <= 500, 'invalid_shot_prompt')
    return text


def _inline_image(data, aspect):
    try:
        with Image.open(BytesIO(data), formats=['PNG', 'JPEG', 'WEBP']) as image:
            w, h = image.size
            need(300 <= w <= 6000 and 300 <= h <= 6000 and 2*h <= 5*w and 2*w <= 5*h and
                 getattr(image, 'n_frames', 1) == 1, 'invalid_reference_image')
            if aspect:
                a, b = map(int, aspect.split(':'))
                need(w*b == h*a, 'reference_ratio_changed')
            mime = {'PNG': 'png', 'JPEG': 'jpeg', 'WEBP': 'webp'}[image.format]
            image.verify()
    except (OSError, UnidentifiedImageError, Image.DecompressionBombError, KeyError) as error:
        raise SeedanceError('invalid_reference_image') from error
    return f'data:image/{mime};base64,' + base64.b64encode(data).decode('ascii')


def _body(work, images, text):
    draft = work.plan
    need(type(images) is dict and set(images) == {a.evidence.token for a in work.assets}, 'reference_scope_changed')
    content = [{'type': 'text', 'text': text}]
    total = 0
    for asset, slot in zip(work.assets, draft.image_slots, strict=True):
        data = images[slot.slot_token]
        need(type(data) is bytes and len(data) == asset.evidence.bytes and asset.role == slot.role,
             'reference_scope_changed')
        total += len(data)
        need(total <= MAX_MEDIA and sha256(data).hexdigest() == asset.evidence.sha256, 'reference_bytes_changed')
        aspect = draft.shot.aspect_ratio if slot.role in ('first_frame', 'last_frame') else None
        content.append({'type': 'image_url', 'image_url': {'url': _inline_image(data, aspect)}, 'role': slot.role})
    result = dict(model=draft.model, content=content, ratio=draft.ratio, duration=draft.duration,
                  resolution=draft.resolution, generate_audio=False)
    if draft.omni_reference_task_type:
        result['omni_reference_task_type'] = draft.omni_reference_task_type
    return result


def _transport(method, path, key, body):
    # Fixed service; never follow redirects or emit a response body in an exception.
    conn = HTTPSConnection(HOST, timeout=25)
    try:
        conn.request(method, path, body=body, headers={'Authorization': f'Bearer {key}',
                     'Content-Type': 'application/json', 'Accept': 'application/json'})
        with conn.getresponse() as response:
            need(200 <= response.status < 300, 'provider_rejected_or_unavailable')
            data = response.read(MAX_RESPONSE + 1)
        need(len(data) <= MAX_RESPONSE, 'provider_reply_limit')
        value = json.loads(data)
        need(type(value) is dict, 'invalid_provider_reply')
        return value
    except (HTTPException, OSError, json.JSONDecodeError, UnicodeError) as error:
        raise SeedanceError('provider_response_unknown') from error
    finally:
        conn.close()


class SeedanceProvider:
    """Owner-facing host must supply its current quote, receipt and scoped image bytes."""

    def __init__(self, authority: LocalApprovalAuthority, ledger: FlowJobsLedger, *,
                 credentials=load_ark_credential, transport=_transport, clock=time):
        self.authority, self.ledger = authority, ledger
        self.credentials, self.transport, self.clock = credentials, transport, clock

    async def submit(self, *, approved_by_user, snapshot, receipt, shot_id, source_plan, images):
        work, job, now = _quote(approved_by_user, self.authority, receipt, snapshot, shot_id, self.clock)
        prompt = _prompt(source_plan, snapshot.scope.source_plan_sha256, shot_id)
        body = _body(work, images, prompt)
        key = _credential(snapshot.scope.ark_account_scope, self.credentials).api_key
        need(self.ledger.reserve(job, now), 'submission_already_reserved')
        reply = await asyncio.to_thread(self.transport, 'POST', JOBS, key,
                                        json.dumps(body, ensure_ascii=False, separators=(',', ':')).encode('utf8'))
        need(type(reply) is dict, 'provider_task_unknown_no_retry')
        task = reply.get('id')
        need(token(TASK_ID, task), 'provider_task_unknown_no_retry')
        self.ledger.attach_task(job, task)
        return {'job': job, 'task_id': task}

    async def resume(self, *, approved_by_user, snapshot, receipt, shot_id):
        _, job, now = _quote(approved_by_user, self.authority, receipt, snapshot, shot_id, self.clock, resume=True)
        task = self.ledger.resumable_task(job, now)
        need(task is not None, 'no_resumable_task')
        key = _credential(snapshot.scope.ark_account_scope, self.credentials).api_key
        reply = await asyncio.to_thread(self.transport, 'GET', f'{JOBS}/{task}', key, None)
        need(type(reply) is dict, 'invalid_provider_reply')
        status = reply.get('status')
        need(reply.get('id') == task and status in ('queued', 'running', 'succeeded', 'failed', 'expired', 'cancelled'),
             'invalid_provider_reply')
        result = {'task_id': task, 'status': status}
        if status == 'succeeded':
            content = reply.get('content')
            value = content.get('video_url') if type(content) is dict else None
            need(type(value) is str and 0 < len(value) <= 4096
                 and all(33 <= ord(c) < 127 for c in value), 'invalid_provider_reply')
            try:
                url = urlsplit(value)
                valid = (url.scheme == 'https' and url.hostname and url.username is None
                         and url.password is None and not url.fragment and url.port in (None, 443))
            except ValueError:
                raise SeedanceError('invalid_provider_reply') from None
            need(valid, 'invalid_provider_reply')
            result['video_url'] = value  # caller may present privately; ledger and logs never store it
        return result
