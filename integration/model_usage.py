"""The Host's model calls in the one usage record (ADR 0101).

The Host measures every call it makes, whoever carries it to the provider, and
sends the numbers here. A call that arrives twice is written once.
"""
from __future__ import annotations

import logging
import math

log = logging.getLogger(__name__)

_COUNTS = ('prompt_tokens', 'completion_tokens', 'total_tokens')
_OPTIONAL_COUNTS = ('cache_read_input_tokens', 'cache_creation_input_tokens', 'reasoning_tokens')
_TIMES = ('duration_seconds', 'ttft_seconds', 'generation_seconds')
_STATES = ('completed', 'failed', 'interrupted')


def record_host_calls(calls, runtime=None):
    """Write the calls; ``recorded`` counts those that belong to a known account."""
    from fastapi import HTTPException
    from deeptutor.multi_user.paths import user_context
    from deeptutor.services.llm.usage_ledger import ledger_path, record_call
    if not isinstance(calls, list) or len(calls) > 500:
        raise HTTPException(422, 'Invalid model calls')
    recorded = 0
    for call in calls:
        try:
            record = _record(call)
            user = _account(call, runtime)
        except (ValueError, HTTPException):
            # One that can never be written must not hold up the others.
            log.warning('A model call of the Host has no usable record')
            continue
        with user_context(user):
            record_call(ledger_path(), record, started_at=record.pop('started_at'),
                        session_id=_text(call.get('session_id')), source=_text(call.get('source')))
        recorded += 1
    return {'recorded': recorded}


def _account(call, runtime):
    lease = runtime.leases.get(call.get('execution_id')) if runtime else None
    if lease is not None:
        return lease.user
    from deeptutor.multi_user.models import LOCAL_ADMIN_ID
    from integration.execution_workspace_binding import native_execution_owner
    return native_execution_owner(call.get('owner') or LOCAL_ADMIN_ID)


def _record(call):
    if not isinstance(call, dict) or not _text(call.get('call_id')) or _number(call.get('started_at')) is None:
        raise ValueError('model call')
    counts = {name: _count(call.get(name)) or 0 for name in _COUNTS}
    counts.update({name: value for name in _OPTIONAL_COUNTS if (value := _count(call.get(name))) is not None})
    times = {name: _number(call.get(name)) for name in _TIMES}
    estimated = call.get('estimated') is True
    model, provider = _text(call.get('model')), _text(call.get('provider'))
    return {
        'call_id': _text(call['call_id']), 'started_at': float(call['started_at']), **counts, **times,
        'model': model, 'provider': provider, 'requested_model_id': model, 'resolved_model_id': model,
        'resolved_provider_id': provider, 'model_identity_source': 'dispatch' if model else 'unknown',
        'status': call['status'] if call.get('status') in _STATES else 'interrupted',
        'estimated': estimated, 'usage_source': 'estimated' if estimated else 'reported',
        'tokens_per_second': counts['completion_tokens'] / times['generation_seconds']
        if times['generation_seconds'] and not estimated else None,
        'cache_hit_rate': counts['cache_read_input_tokens'] / counts['prompt_tokens']
        if 'cache_read_input_tokens' in counts and counts['prompt_tokens'] else None,
    }


def _text(value):
    return value if isinstance(value, str) and len(value) <= 200 else ''


def _count(value):
    return value if type(value) is int and 0 <= value < 10**12 else None


def _number(value):
    return float(value) if type(value) in (int, float) and math.isfinite(value) and value >= 0 else None
