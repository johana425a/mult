"""Trusted, loopback-only adapter for the shared Harness document reader.

HTTP callers supply workspace identities and relative paths, never process
commands or roots. ``read_managed_document`` is for server-owned upload roots.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path, PureWindowsPath
import re

import httpx

from integration.harness_bridge import HarnessError, HarnessTransport

_ROOT = Path(__file__).resolve().parents[1]
_ACTIONS = {'list', 'search', 'inventory', 'coverage', 'read', 'asset', 'status', 'cancel', 'prepare', 'queue'}
_READ_FIELDS = {'path', 'cursor', 'start_unit', 'ocr', 'max_chars', 'max_units', 'max_recognized', 'asset_id', 'document_sha256', 'max_dimension', 'engine', 'job_id', 'tier'}
_CATALOG_FIELDS = {'path', 'depth', 'limit', 'query'}
_INVENTORY_FIELDS = {'path', 'cursor', 'limit', 'refresh'}
_COVERAGE_FIELDS = {'path', 'coverage_cursor', 'limit', 'document_sha256'}
_BATCH_FIELDS = {'paths', 'engine', 'tier', 'cancel'}


def _failure(code, message, *, retryable=False, stage=None):
    return {'ok': False, 'status': 'error', 'error': {'code': code, 'message': message,
            'retryable': retryable, 'stage': stage}}


def _payload(action, payload):
    if action in {'list', 'search', 'inventory'} and payload.get('path') == '':
        payload = {**payload, 'path': '.'}
    allowed = (_CATALOG_FIELDS if action in {'list', 'search'} else _INVENTORY_FIELDS if action == 'inventory'
               else _COVERAGE_FIELDS if action == 'coverage' else _BATCH_FIELDS if action in {'prepare', 'queue'}
               else _READ_FIELDS)
    if action not in _ACTIONS or set(payload) - allowed:
        raise ValueError('document_request_invalid')
    if action in {'prepare', 'queue'}:
        paths = payload.get('paths', [])
        if not isinstance(paths, list) or len(paths) > 50 or (action == 'prepare' and not paths):
            raise ValueError('document_path_invalid')
        for path in paths:
            _relative_path(path)
        return dict(payload)
    _relative_path(payload.get('path', '.'))
    return dict(payload)


def _relative_path(path):
    if not isinstance(path, str) or not path or len(path) > 2048 or '\x00' in path:
        raise ValueError('document_path_invalid')
    windows = PureWindowsPath(path)
    if windows.drive or windows.root or '..' in windows.parts:
        raise ValueError('document_path_invalid')


def reading_choices() -> dict:
    """The learner's settings that decide how a file is read: another choice gives another text."""
    from integration import document_reading_policy
    from scripts.storage_paths import select_storage

    policy = document_reading_policy.get_policy(select_storage(_ROOT).state_root / 'runtime/document-jobs')
    return {key: policy[key] for key in ('local_mineru_enabled', 'local_ocr', 'vision_verification')}


async def document_request(workspace_id: str, action: str, *, wait_seconds: float | None = None, **payload) -> dict:
    """Resolve a native workspace id through its existing authenticated binding.

    A read waits until its job finishes unless ``wait_seconds`` is given; then
    a job still running after that budget is returned as pending (with its
    progress) so a model can continue other work and read again later.
    """
    try:
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', workspace_id or ''):
            raise ValueError('workspace_identity_invalid')
        request = _payload(action, payload)
        loop = asyncio.get_running_loop()
        deadline = None if wait_seconds is None else loop.time() + max(0.0, min(300.0, float(wait_seconds)))
        transport = HarnessTransport(_ROOT)
        binding_params = {}
        try:
            from deeptutor.multi_user.context import get_current_user_or_none
            current = get_current_user_or_none()
            if current is not None:
                binding_params['owner'] = current.id
        except ImportError:
            pass  # Standalone Portal has no native request context.
        for attempt in range(3):
            try:
                async with httpx.AsyncClient(timeout=120, trust_env=False) as client:
                    response = await client.get(
                        f'http://127.0.0.1:3791/api/harness/internal/workspaces/{workspace_id}',
                        headers={'Authorization': 'Bearer ' + transport.token()},
                        **({'params': binding_params} if binding_params else {}),
                    )
                response.raise_for_status()
                break
            except (httpx.TransportError, HarnessError):
                if attempt == 2:
                    raise
                await asyncio.sleep(.5 * (attempt + 1))
        binding = response.json()
        harness_id = binding.get('harness_workspace_id')
        if binding.get('workspace_id') != workspace_id or not isinstance(harness_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', harness_id):
            raise ValueError('workspace_binding_invalid')
        connection_failures = 0
        while True:
            if deadline is not None and action == 'read':
                # Each call waits inside the dispatcher for at most the time left.
                request['wait_seconds'] = int(max(0, min(20, deadline - loop.time())))
            try:
                result = await transport.host('POST', f'/workspaces/{harness_id}/documents/{action}', request, timeout=65)
                connection_failures = 0
            except HarnessError as exc:
                if exc.code not in {'host_unavailable', 'host_closing'} or connection_failures >= 3:
                    raise
                connection_failures += 1
                await asyncio.sleep(min(2, .5 * connection_failures))
                continue  # The same request/job id deduplicates after reconnect.
            if action != 'read' or result.get('status') not in {'queued', 'running'}:
                return {**result, 'workspace_id': workspace_id}
            if deadline is not None and loop.time() >= deadline:
                return {**result, 'workspace_id': workspace_id}
            request['job_id'] = result['job_id']
            await asyncio.sleep(min(2, max(.1, result.get('retry_after_ms', 500) / 1000)))
    except asyncio.CancelledError:
        raise  # Detach this waiter; the persisted job remains resumable.
    except ValueError:
        return _failure('document_request_invalid', 'Document not read: the workspace or relative path is invalid.')
    except HarnessError as exc:
        messages = {'workspace_archived': 'Restore the workspace before continuing to read.',
                    'workspace_unknown': 'Select the source workspace again.',
                    'workspace_missing': 'Select the source workspace again.',
                    'workspace_directory_unavailable': 'The source folder moved or is inaccessible. Select it again.',
                    'workspace_recovery_required': 'Workspace recovery is in progress. Continue shortly.'}
        return _failure(exc.code, messages.get(exc.code, 'The document connection was interrupted. The task is retained; continue shortly.'),
                        retryable=exc.status >= 500, stage='workspace_host')
    except httpx.HTTPStatusError as exc:
        code = 'workspace_binding_failed'
        try:
            data = exc.response.json()
            candidate = data.get('code') or data.get('error', {}).get('code')
            if isinstance(candidate, str) and re.fullmatch(r'[A-Za-z0-9_]{1,80}', candidate):
                code = candidate.lower()
        except (ValueError, AttributeError):
            pass
        return _failure(code, 'The source workspace is unavailable. Select it again to continue.',
                        retryable=exc.response.status_code >= 500, stage='workspace_binding')
    except httpx.HTTPError:
        return _failure('workspace_connection_interrupted', 'The document connection was interrupted. The task is retained; continue shortly.',
                        retryable=True, stage='workspace_binding')


# A page budget from the model must not end a read of a text after a few lines.
_FLOWING = ('.md', '.markdown', '.txt', '.csv', '.tsv', '.json', '.rst', '.log', '.docx', '.xlsx')
_RANGES = {'line': ('line_start', 'line_end'), 'paragraph': ('paragraph', 'paragraph_end'),
           'worksheet_row': ('row', 'row_end')}


def without_page_budget(path: str, request: dict) -> dict:
    """Drop ``max_units`` for documents that have no pages; ``max_chars`` bounds them."""
    if not str(path).lower().endswith(_FLOWING):
        return request
    return {key: value for key, value in request.items() if key != 'max_units'}


def joined_units(units: list) -> list:
    """Neighbouring lines, paragraphs and rows as one unit with one range.

    One unit for each line of a note repeats the bookkeeping of a page for every
    line: the reply was ten times as long as the text in it.
    """
    joined: list = []
    for unit in units:
        first, last = _RANGES.get(unit.get('kind'), ('', ''))
        locator = unit.get('locator') or {}
        plain = (first in locator and not (unit.get('assets') or unit.get('table') or unit.get('equations'))
                 and unit.get('extraction', 'text') == 'text' and unit.get('status') in (None, 'ready', 'empty')
                 and not (unit.get('coverage') or {}).get('unresolved')
                 and not unit.get('char_start') and not unit.get('truncated_unit'))
        if not plain:
            joined.append(unit)
            continue
        previous = joined[-1] if joined else {}
        if previous.get('kind') == unit['kind'] and previous.get('joined') \
                and previous['locator'].get('sheet') == locator.get('sheet') \
                and previous['locator'][last] + 1 == locator[first]:
            separator = '' if previous['text'].endswith('\n') else '\n'
            previous['text'] += separator + unit.get('text', '')
            previous['locator'] = {**previous['locator'], last: locator.get(last, locator[first])}
            if isinstance(unit.get('unit_index'), int):
                previous['unit_index_end'] = unit['unit_index']
            continue
        joined.append({'kind': unit['kind'], 'joined': True, 'text': unit.get('text', ''),
                       'locator': {**locator, last: locator.get(last, locator[first])},
                       **{key: unit[key] for key in ('unit_index', 'extraction') if key in unit}})
    return [{key: value for key, value in unit.items() if key != 'joined'} for unit in joined]


# Facts of a reading that the model already has or cannot use: bookkeeping of
# the job, the settings, and what the units and the navigation say themselves.
_RESULT_BOOKKEEPING = frozenset({
    'ok', 'text', 'units', 'navigation', 'coverage', 'document', 'next_cursor', 'next_start_unit', 'next_tool', 'truncated',
    'visual_pending', 'document_sha256', 'format', 'image_reading', 'reading_policy', 'schema_version', 'job_id', 'job_status',
    'stage', 'attempt'})
_COVERAGE_BOOKKEEPING = frozenset({
    'document_fully_read', 'scope', 'semantic_completeness', 'source_units_enumerated', 'returned_unit_count', 'returned_locators',
    'text_units', 'visual_units', 'ocr_units', 'ocr_filtered_lines', 'ocr_watermark_lines', 'vision_verification'})
_UNIT_BOOKKEEPING = frozenset({'unit_text_sha256', 'ocr_applied', 'visual_verification', 'image_reading'})
_UNIT_COVERAGE_BOOKKEEPING = frozenset({
    'table_structure', 'text_method', 'visual_assets', 'visual_review_required', 'visual_verification', 'visual_status'})
# The answer "no" to these is news. Of everything else only a "yes" is.
_WHOLE = frozenset({'document_fully_read', 'text_extraction_complete', 'text_layer_complete', 'visual_fully_read'})
_USUAL = {'status': ('ready', 'empty'), 'engine': ('builtin',), 'extraction': ('text',),
          'visual_status': ('not_requested', 'ocr_text_available')}


def _news(facts: dict | None, bookkeeping: frozenset) -> dict:
    return {name: value for name, value in (facts or {}).items() if name not in bookkeeping
            and (value is False if name in _WHOLE else bool(value) and value not in _USUAL.get(name, ()))}


def _unit_view(unit: dict) -> dict:
    shown = {key: unit[key] for key in ('kind', 'locator', 'unit_index') if unit.get(key) is not None}
    if unit.get('truncated_unit') or unit.get('char_start'):
        shown |= {key: unit.get(key) for key in ('char_start', 'char_end', 'total_chars')}
    shown['text'] = unit.get('text')
    shown |= _news({key: value for key, value in unit.items() if key not in {
        'kind', 'locator', 'unit_index', 'text', 'assets', 'coverage', 'char_start', 'char_end', 'total_chars'}}, _UNIT_BOOKKEEPING)
    if facts := _news(unit.get('coverage'), _UNIT_COVERAGE_BOOKKEEPING):
        shown['coverage'] = facts
    if unit.get('assets'):
        shown['assets'] = [{key: value for key, value in asset.items() if key != 'mime_type'
                            and not (key == 'locator' and value == unit.get('locator'))} for asset in unit['assets']]
    return shown


def model_view(result: dict) -> dict:
    """Model-facing read result: the text with its places, how to go on, and what is unusual.

    The bookkeeping around a short note was twenty times the note. The next
    position stands in front and, after a long text, also at the end, because
    tool-output trimming keeps a head and a tail. The full result stays in the
    metadata. integration/harness/documents.mjs makes the same view;
    integration/harness/test/fixtures/reading-view.json is the contract of both.
    """
    if isinstance(result, dict) and result.get('ok') and result.get('status') in {'queued', 'running'} and result.get('job_id') \
            and not isinstance(result.get('units'), list):
        # Not an error: local work continues while the model does other work.
        body = {key: value for key, value in result.items() if key not in {'status', 'retry_after_ms'}}
        return {'status': 'pending', **body, 'how_to_continue': (
            f"{result.get('message') or 'The document is still being read on this computer.'} To continue, call "
            f"workspace_document_read again with the same arguments (it resumes job {result['job_id']}); "
            'workspace_document_prepare with operation=status shows progress.')}
    if not isinstance(result, dict) or not isinstance(result.get('units'), list):
        return result
    navigation = result.get('navigation') or {'next_cursor': result.get('next_cursor'),
                                              'next_start_unit': result.get('next_start_unit'),
                                              'done': not result.get('truncated')}
    complete_hint = ('Text-layer extraction is complete, but visual content remains unread. '
        'Call workspace_document_image for each vision_pending asset using the selected, '
        'image-verified model; do not mark the document fully read.'
        if result.get('visual_pending') or result.get('vision_pending') else
        'Requested document data has been delivered. Delivery is not proof of semantic comprehension.')
    done = bool(navigation.get('done'))
    hint = (complete_hint if done else 'Continue with cursor=navigation.next_cursor or, equivalently, '
            f'start_unit={navigation.get("next_start_unit")}.')
    units = [_unit_view(unit) for unit in joined_units([unit for unit in result['units'] if isinstance(unit, dict)])]
    coverage = dict(result.get('coverage') or {})
    if not done:
        # While pages are left, the navigation says that the text is not complete.
        coverage.pop('text_extraction_complete', None)
        coverage.pop('text_layer_complete', None)
    told = ({'document_fully_read': coverage['document_fully_read']} if 'document_fully_read' in coverage else {}) \
        | _news(coverage, _COVERAGE_BOOKKEEPING)
    # workspace_document_image asks for the checksum. Without pictures nothing does.
    digest = (result.get('document') or {}).get('sha256')
    pictures = any(unit.get('assets') for unit in units) or result.get('vision_pending')
    long = sum(len(unit.get('text') or '') for unit in units) > 4000
    return {'navigation': {'done': done, **_news(navigation, frozenset({'done', 'complete_through_unit'})), 'how_to_continue': hint},
            **_news(result, _RESULT_BOOKKEEPING), **({'coverage': told} if told else {}),
            **({'document': {'sha256': digest}} if pictures and digest else {}), 'units': units,
            **({'navigation_end': {'next_start_unit': navigation.get('next_start_unit'), 'how_to_continue': hint}} if long and not done else {})}


async def load_workspace_dependencies() -> dict:
    try:
        return await HarnessTransport(_ROOT).host('GET', '/workspace-dependencies', timeout=20)
    except HarnessError:
        return _failure('document_runtime_unavailable', 'Local runtime information is unavailable. No software was installed or downloaded.')


def _runtime_paths():
    # Installation-owned runtime, independent of ambient PATH and user site.
    portable = _ROOT / 'runtime' / 'python' / 'python.exe'
    development = _ROOT / 'runtime' / 'deeptutor-venv' / 'Scripts' / 'python.exe'
    return (portable if portable.is_file() else development), _ROOT / 'scripts' / 'workspace_document_reader.py'


async def read_managed_document(root: Path, path: str, action='read', **payload) -> dict:
    """Read only a root chosen by a trusted server (e.g. its uploads directory).

Never pass an HTTP/model-supplied root to this function. The same standalone
parser enforces canonical/reparse boundaries and budgets in both entrypoints.
"""
    try:
        if action not in {'read', 'asset', 'status', 'cancel', 'inventory', 'coverage'}:
            raise ValueError('document_action_invalid')
        request = _payload(action, {'path': path, **payload})
        trusted_root = Path(root)
        if not trusted_root.is_absolute():
            raise ValueError('document_root_invalid')
        python, _ = _runtime_paths()
        helper = _ROOT / 'scripts/document_job_worker.py'
        if not python.is_file() or not helper.is_file():
            return _failure('document_runtime_unavailable', 'Document not read: the installed reader is incomplete.')
        allowed = {'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'PATH', 'PATHEXT', 'TEMP', 'TMP'}
        environment = {key: value for key, value in os.environ.items() if key.upper() in allowed}
        environment.update(PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1')
        try:
            max_bytes = min(512 * 1024 * 1024, max(1024 * 1024, int(os.environ.get('EDUAGENT_DOCUMENT_MAX_BYTES', str(512 * 1024 * 1024)))))
        except ValueError:
            max_bytes = 512 * 1024 * 1024
        environment['EDUAGENT_DOCUMENT_MAX_BYTES'] = str(max_bytes)
        arguments = [str(python), '-I', '-B', str(helper)]
        if os.environ.get('DEEPSTEAM_HARNESS_TEST_ROOT'):
            arguments += ['--test-root', os.environ['DEEPSTEAM_HARNESS_TEST_ROOT']]
        while True:
            process = await asyncio.create_subprocess_exec(
                *arguments, stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                env=environment, **({'creationflags': 0x08000000} if os.name == 'nt' else {}),
            )
            try:
                stdout, _ = await asyncio.wait_for(process.communicate(json.dumps(
                    {**request, 'action': action, 'root': str(trusted_root)}, ensure_ascii=False,
                ).encode('utf-8')), timeout=35)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                if process.returncode is None:
                    process.kill()  # Only the short waiter, not its detached queue.
                await process.wait()
                raise
            if len(stdout) > 24 * 1024 * 1024:
                return _failure('document_result_limit', 'The document result exceeds the reading limit. Reduce the page range.')
            result = json.loads(stdout)
            if not isinstance(result, dict):
                raise ValueError('document_result_invalid')
            if action != 'read' or result.get('status') not in {'queued', 'running'}:
                return result
            request['job_id'] = result['job_id']
            await asyncio.sleep(.25)
    except asyncio.CancelledError:
        raise
    except asyncio.TimeoutError:
        return _failure('document_connection_interrupted', 'The document connection was interrupted. The task is retained; continue shortly.', retryable=True)
    except (OSError, ValueError):
        return _failure('document_reader_failed', 'Document not read: the file path, format, or reader is unavailable.')
