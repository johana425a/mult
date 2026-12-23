"""DeepSteam's restricted Harness onboarding bridge.

The LLM proposes tools; this module owns credential custody, state transitions
and configuration commits. Unit transports are fixtures, never model evidence.
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
from functools import lru_cache
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import ssl
import time
from urllib.parse import urlsplit

import httpx
import certifi
from portal.storage import identifier, now
from integration.model_limits import managed_model_limits
from integration.whole_text import load_json

GATEWAY = 'http://127.0.0.1:3796'
GUIDE = {
    'provider': 'deepseek', 'label': 'DeepSeek',
    'links': [
        {'label': 'DeepSeek platform', 'url': 'https://platform.deepseek.com/'},
        {'label': 'API key management', 'url': 'https://platform.deepseek.com/api_keys'},
        {'label': 'Official API documentation', 'url': 'https://api-docs.deepseek.com/'},
        {'label': 'Balance and billing', 'url': 'https://platform.deepseek.com/top_up'},
    ],
    'steps': ['Choose Sign in to DeepSeek and complete authorization on the official page.',
              'If you have an API key, use the dedicated secure field. Do not paste it into chat.',
              'Register on the official platform and review current prices and billing requirements. Complete purchases yourself.',
              'After a successful model test, enable learning and classrooms. Speech uses separate settings.'],
    'billing': 'Signing in does not guarantee free calls. DeepSeek determines permissions and quota.',
}


_UNSET_SELECTION = object()


@lru_cache(maxsize=4)
def _verified_internal_context(path, modified, size):
    # Keep certificate verification enabled. The stat identity refreshes the
    # context when an update replaces the bundled CA file.
    return ssl.create_default_context(cafile=path)


def _load_internal_context():
    path = str(Path(certifi.where()).resolve())
    info = Path(path).stat()
    return _verified_internal_context(path, info.st_mtime_ns, info.st_size)


@asynccontextmanager
async def _internal_http_client(**kwargs):
    # httpx otherwise reads the entire CA bundle synchronously for every local
    # request. Under concurrent UI polling that starves the ASGI/task heartbeat.
    context = await asyncio.to_thread(_load_internal_context)
    async with httpx.AsyncClient(**kwargs, trust_env=False, verify=context) as client:
        yield client


class HarnessError(RuntimeError):
    def __init__(self, code, message, status=409, diagnostic=None):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status
        self.diagnostic = diagnostic or {}


def public_operation(op):
    if not op:
        return None
    return {key: deepcopy(op.get(key)) for key in
            ('id', 'revision', 'status', 'mode', 'model', 'credential_set', 'probe',
             'error_code', 'applied_targets', 'created_at', 'updated_at')}


def safe_code(value):
    value = str(value or 'unavailable').lower()
    return value if re.fullmatch(r'[a-z0-9_]{1,60}', value) else 'upstream_error'


def _capability_identity(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', value):
        raise HarnessError('invalid_identity', 'The requested session or question is invalid.', 422)
    return value


def _capability_index(value):
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 1_000_000_000:
        raise HarnessError('invalid_cursor', 'The requested file position is invalid.', 422)
    return value


class HarnessTransport:
    def __init__(self, root, dt_url='http://127.0.0.1:8011'):
        self.root = Path(root)
        self.dt_url = dt_url.rstrip('/')

    def token(self):
        from scripts.storage_paths import select_storage
        selected = select_storage(self.root)
        state_root = Path(os.environ.get('DEEPSTEAM_STATE_ROOT', str(selected.state_root)))
        path = state_root / 'runtime' / 'harness-state' / 'control-token'
        try:
            token = path.read_text('utf-8').strip()
        except (OSError, UnicodeError):
            raise HarnessError('host_unavailable', 'The desktop model service has not started.', 503) from None
        if len(token) < 40 or not token.isascii() or not token.isprintable():
            raise HarnessError('host_unavailable', 'Desktop model service authentication is not ready.', 503)
        return token

    async def host(self, method, path, body=None, timeout=45):
        try:
            async with _internal_http_client(timeout=timeout) as client:
                response = await client.request(method, GATEWAY + path,
                    headers={'Authorization': 'Bearer ' + self.token()}, json=body)
            if response.status_code >= 400:
                data = load_json(response.content) if response.headers.get('content-type', '').startswith('application/json') else {}
                diagnostic = data.get('error') if isinstance(data.get('error'), dict) else {}
                code = safe_code(data.get('code') or diagnostic.get('code') or ('unauthorized' if response.status_code == 401 else 'upstream_error'))
                message = {'workspace_busy': 'This workspace has a running task, pending confirmation, or background command. Stop it before managing the workspace.',
                    'workspace_recovery_required': 'Workspace management is incomplete. Refresh and retry. Files and sessions are retained.',
                    'workspace_archived': 'This workspace was removed. Restore it in workspace management first.',
                    'workspace_migrated': 'This workspace moved. Open its new location to continue. Previous sessions remain readable.',
                    'execution_access_changed': 'The running task has a different access level. Stop it before continuing with a narrower scope.',
                    'workspace_protected': 'The default workspace cannot be renamed or removed.',
                    'workspace_unknown': 'The workspace is not registered.'}.get(code, 'The model service request failed. Check connection status.')
                # The authenticated Host returns redacted structured diagnostics.
                # Keep the actual failing phase and cause across the UI bridge.
                reason = diagnostic.get('message')
                if isinstance(reason, str) and reason.strip() and reason.strip() != code:
                    message = re.sub(r'Bearer\s+\S+', 'Bearer [redacted]', reason)[:2400]
                raise HarnessError(code, message, response.status_code, diagnostic)
            # A preview that the Host cut can end inside a character.
            return load_json(response.content)
        except HarnessError:
            raise
        except (httpx.HTTPError, ValueError):
            raise HarnessError('host_unavailable', 'The model service is temporarily unavailable. Previous settings are retained.', 503) from None

    async def host_binary(self, path, timeout=45):
        """Read a declared deliverable through authenticated, bounded Host access."""
        try:
            async with _internal_http_client(timeout=timeout) as client:
                async with client.stream('GET', GATEWAY + path,
                        headers={'Authorization': 'Bearer ' + self.token()}) as response:
                    if response.status_code >= 400:
                        await response.aread()
                        try:
                            data = response.json()
                        except ValueError:
                            data = {}
                        code = safe_code((data.get('error') or {}).get('code'))
                        raise HarnessError(code, 'The declared file is unavailable or access was denied.', response.status_code)
                    chunks, count = [], 0
                    async for chunk in response.aiter_bytes():
                        count += len(chunk)
                        if count > 64 * 1024 * 1024:
                            raise HarnessError('deliverable_too_large', 'This file exceeds the preview/download limit.', 413)
                        chunks.append(chunk)
                    return {'content': b''.join(chunks), 'media_type': response.headers.get('content-type', 'application/octet-stream'),
                        'headers': {name: response.headers[name] for name in ('content-disposition', 'content-security-policy', 'x-content-type-options', 'cache-control')
                                    if name in response.headers}}
        except HarnessError:
            raise
        except httpx.HTTPError:
            raise HarnessError('host_unavailable', 'The desktop file service is temporarily unavailable.', 503) from None

    async def native(self, method, path, body=None):
        try:
            async with _internal_http_client(timeout=20) as client:
                response = await client.request(method, self.dt_url + path, json=body)
                response.raise_for_status()
                return response.json()
        except (httpx.HTTPError, ValueError):
            raise HarnessError('learning_settings_unavailable', 'Learning settings were not saved. Check the learning service and sign-in permissions.', 503) from None

    async def native_internal(self):
        try:
            async with _internal_http_client(timeout=20) as client:
                response = await client.get(self.dt_url + '/api/contest/internal/provider',
                    headers={'Authorization': 'Bearer ' + self.token()})
            if response.status_code != 200:
                raise HarnessError('native_provider_unavailable', 'The learning model is temporarily unavailable. Check learning settings.', 409)
            return response.json()
        except HarnessError:
            raise
        except (httpx.HTTPError, ValueError):
            raise HarnessError('native_provider_unavailable', 'The learning model is temporarily unavailable. Check the learning service.', 503) from None

    async def native_service(self, method, path, body=None):
        if path.startswith('model-'):
            failure = ('model_service_unavailable', 'The selected model could not be prepared. Check the learning service and retry.')
        elif path == 'workspace-binding':
            failure = ('execution_workspace_unavailable', 'The task workspace could not be opened. Check its location and permissions.')
        elif path in {'surface-tools/invoke', 'harness-surface-binding'}:
            failure = ('surface_tool_failed', 'The teaching tool could not reach the learning service.')
        elif path == 'web-search':
            failure = ('web_search_failed', 'The web search did not work, so nothing was looked up.')
        else:
            failure = ('learning_defaults_unavailable', 'The default model selection did not synchronize. Check the learning service.')
        try:
            # The picture check waits for the model itself, which may reason first.
            timeout = (httpx.Timeout(20, read=None) if path == 'surface-tools/invoke'
                       # A slow search service, then the next one in the learner's list.
                       else httpx.Timeout(20, read=90) if path in {'model-verify-image', 'web-search'} else 20)
            async with _internal_http_client(timeout=timeout) as client:
                response = await client.request(method, self.dt_url + '/api/contest/internal/' + path,
                    headers={'Authorization': 'Bearer ' + self.token()}, json=body)
            if response.status_code != 200:
                data = response.json() if response.headers.get('content-type', '').startswith('application/json') else {}
                detail = data.get('detail', {}) if isinstance(data, dict) else {}
                code = detail.get('code') if isinstance(detail, dict) else None
                messages = {
                    'model_configuration_changed': 'The saved task model configuration changed. Select a model explicitly and restart the task.',
                    'model_execution_expired': 'The model task expired. Start it again.',
                    'model_execution_capacity': 'Too many model tasks are running. Retry shortly.',
                    'managed_image_probe_identity_mismatch': 'The image check belongs to a different model configuration. Refresh model settings.',
                    'model_selection_unavailable': 'The selected model is unavailable. Check unified model settings.',
                    'model_tools_unsupported': 'This model does not support the tool calls required by the file agent.',
                    'model_not_allowed': 'This model is unavailable to the current account.',
                }
                if code in messages:
                    raise HarnessError(code, messages[code], response.status_code)
                if path in {'surface-tools/invoke', 'harness-surface-binding', 'workspace-binding', 'web-search'} and isinstance(detail, dict):
                    raise HarnessError(safe_code(code or failure[0]), detail.get('message') or failure[1], response.status_code)
                raise HarnessError(*failure, response.status_code)
            return response.json()
        except HarnessError:
            raise
        except (httpx.HTTPError, ValueError):
            raise HarnessError(*failure, 503) from None

    async def native_workspace_service(self, method, path='workspaces', body=None):
        if not re.fullmatch(r'workspaces(?:/[A-Za-z0-9_-]{1,100})?', path):
            raise HarnessError('workspace_identity_invalid', 'The workspace identifier is invalid.', 422)
        try:
            async with _internal_http_client(timeout=20) as client:
                response = await client.request(method, self.dt_url + '/api/contest/internal/' + path,
                    headers={'Authorization': 'Bearer ' + self.token()}, json=body)
            if response.status_code != 200:
                data = response.json() if response.headers.get('content-type', '').startswith('application/json') else {}
                detail = data.get('detail')
                code = safe_code(detail.get('code') if isinstance(detail, dict) else 'workspace_unavailable')
                messages = {'workspace_missing': 'The workspace is not registered.',
                    'workspace_protected': 'The default workspace cannot be renamed or removed.',
                    'workspace_revision_changed': 'The workspace state changed. Refresh and retry.',
                    'workspace_busy_or_unavailable': 'The workspace has running or recoverable tasks. Stop them before managing it.',
                    'workspace_catalog_unavailable': 'The workspace directory is temporarily unavailable. Retry shortly.'}
                # DeepSteam 2026-10-16 workspaces: show the service's own reason when it gives one.
                reason = detail.get('message') if isinstance(detail, dict) else None
                message = messages.get(code) or (reason.strip() if isinstance(reason, str) and reason.strip() else
                    'The workspace service is temporarily unavailable. Files and sessions are retained.')
                raise HarnessError(code, message, response.status_code)
            return response.json()
        except HarnessError:
            raise
        except (httpx.HTTPError, ValueError):
            raise HarnessError('workspace_unavailable', 'The workspace service is temporarily unavailable. Files and sessions are retained.', 503) from None

    async def native_workspace(self, workspace_id):
        try:
            async with _internal_http_client(timeout=20) as client:
                response = await client.get(self.dt_url + '/api/contest/internal/workspaces/' + workspace_id,
                    headers={'Authorization': 'Bearer ' + self.token()})
            if response.status_code != 200:
                raise HarnessError('workspace_missing', 'The workspace is not registered.', 404)
            return response.json()
        except HarnessError:
            raise
        except (httpx.HTTPError, ValueError):
            raise HarnessError('workspace_directory_unavailable', 'The workspace folder is inaccessible.', 503) from None

    async def host_attachment(self, session_id, attachment_id):
        try:
            async with _internal_http_client(timeout=30) as client:
                response = await client.get(GATEWAY + '/sessions/' + session_id + '/attachments/' + attachment_id,
                    headers={'Authorization': 'Bearer ' + self.token()})
            if response.status_code != 200:
                raise HarnessError('attachment_unavailable', 'The image in this session is unavailable.', response.status_code)
            media_type = response.headers.get('content-type', '').split(';', 1)[0]
            if media_type not in ('image/png', 'image/jpeg', 'image/webp', 'image/gif') or len(response.content) > 25 * 1024 * 1024:
                raise HarnessError('attachment_invalid', 'The image format or size is unsupported for preview.', 422)
            return response.content, media_type
        except HarnessError:
            raise
        except httpx.HTTPError:
            raise HarnessError('attachment_unavailable', 'The image is temporarily unavailable. Retry.', 503) from None


class HarnessBridge:
    def __init__(self, store, root=None, transport=None):
        self.store = store
        self.transport = transport or HarnessTransport(root)
        self.commit_lock = asyncio.Lock()
        self.image_restore_lock = asyncio.Lock()
        self.image_restore_key = None
        self.image_restore_after = 0
        self.image_restore_result = None
        self.route_instance = None
        self.registered_routes = set()
        self.probes = {}

    def _op(self, op_id=None, revision=None):
        op = self.store.harness_state()
        if not op or (op_id and op['id'] != op_id):
            raise HarnessError('operation_missing', 'This connection operation ended. Start again.')
        if revision is not None and op['revision'] != revision:
            raise HarnessError('stale_revision', 'The state changed. Refresh to continue.')
        return op

    def _save(self, op, expected=None):
        op = deepcopy(op)
        op['revision'] += 1
        op['updated_at'] = now()
        if not self.store.save_harness_state(op, expected_revision=expected):
            raise HarnessError('stale_revision', 'The operation was cancelled or its state changed.')
        return op

    def _new(self, mode):
        existing = self.store.harness_state()
        if existing and existing['status'] == 'rollback_required':
            raise HarnessError('rollback_required', 'Restore the unfinished connection settings before starting another change.')
        if existing and existing['status'] in ('authorizing', 'probing', 'applying', 'rolling_back'):
            raise HarnessError('operation_busy', 'Settings are being saved or restored. Please wait.')
        op = {'id': identifier('harness'), 'revision': 1, 'status': 'awaiting_credential',
              'mode': mode, 'model': '', 'credential_set': False, 'probe': None,
              'error_code': None, 'applied_targets': [], 'created_at': now(), 'updated_at': now()}
        self.store.save_harness_state(op)
        return op

    def current(self):
        saved = self.store.harness_state('current')
        return ({'model': saved['model'], 'route_id': saved['route_id'], 'targets': saved['targets'],
                 'mode': saved['route'], 'capabilities': self._capabilities(saved),
                 **managed_model_limits(saved['model'], saved['route'])}
                if saved else None)

    def _capabilities(self, current):
        verified = current.get('capabilities')
        if not isinstance(verified, dict):
            # Old installations stored the actual probe in the operation, not
            # the route. Recover only when its identity still matches.
            operation = self.store.harness_state() or {}
            probe = operation.get('probe') or {}
            matches = (operation.get('id') == current.get('operation_id')
                       and operation.get('model') == current.get('model'))
            verified = {'text': True, 'vision': bool(matches and probe.get('ok') and probe.get('vision'))}
        return {'text': bool(verified.get('text')), 'vision': bool(verified.get('vision'))}

    def connection(self, settings=None):
        """Public display metadata; never a gateway URL, key or account grant."""
        settings = settings if settings is not None else self.store.settings()
        current = self.store.harness_state('current')
        route_id = settings.get('harness_route_id')
        if route_id:
            if not current or current.get('route_id') != route_id:
                raise HarnessError('connection_unavailable', 'The model connection changed. Select a verified connection again.', 409)
            caps = self._capabilities(current)
            # The enabled targets are persisted on the active route by apply();
            # report them instead of assuming learning was never selected.
            applied = set(current.get('targets') or [])
            value = {'selection': 'current', 'managed': True, 'provider': 'deepseek',
                     'provider_label': 'DeepSeek', 'model': current['model'], 'route': current['route'],
                     'text': {'verified': caps['text']}, 'vision': {'verified': caps['vision']},
                     'targets': {'learning': 'selected' if 'learning' in applied else 'not_selected',
                                 'classroom': 'selected' if 'classroom' in applied else 'not_selected'}}
            value.update(managed_model_limits(current['model'], current['route']))
        else:
            from integration.local_qwen_defaults import is_local_provider
            configured = bool(settings.get('base_url') and settings.get('model')) and settings.get('model_mode') != 'local' and not is_local_provider(settings)
            value = {'selection': 'custom' if configured else 'unconfigured', 'managed': False,
                     'provider': 'custom' if configured else '',
                     'provider_label': 'Custom API' if configured else 'Choose a model',
                     'model': str(settings.get('model', ''))[:200] if configured else '',
                     'route': 'custom' if configured else 'unconfigured',
                     'text': {'verified': False}, 'vision': {'verified': False},
                     'targets': {'learning': 'not_selected', 'classroom': 'selected' if configured else 'not_selected'}}
        value['narration'] = self._narration(settings)
        return value

    @staticmethod
    def _narration(settings):
        # A stale classroom selection must not invalidate an unrelated pinned
        # execution which only needs the speech settings.
        local_tts = settings.get('tts_mode', 'local') == 'local'
        return {'enabled': bool(settings.get('tts_enabled', True)),
            'mode': 'local' if local_tts else 'api',
            'configured': local_tts or bool(settings.get('tts_base_url') and settings.get('tts_key_set')),
            'provider': 'windows-system-tts' if local_tts else 'openai-tts',
            'model': 'system-speech' if local_tts else settings.get('tts_model') or 'tts-1',
            'voice': 'auto-zh' if local_tts else settings.get('tts_voice') or 'alloy'}

    def _route(self, route_id):
        current = self.store.harness_state('current')
        while current:
            if current.get('route_id') == route_id:
                return current
            current = current.get('previous')
        return None

    async def _native_execution(self):
        result = await self.transport.native_internal()
        public = result.get('connection') or {}
        provider = result.get('provider')
        if provider and (str(provider.get('base_url', '')).rstrip('/') == GATEWAY + '/v1'
                         or str(provider.get('model', '')).startswith('dsroute_')):
            route = self._route(provider.get('model'))
            if not route or not hmac.compare_digest(provider.get('api_key', ''), route.get('guard', '')):
                raise HarnessError('native_provider_unavailable', 'The selected desktop connection expired. Enable it again.', 409)
            caps = self._capabilities(route)
            public.update(managed=True, provider='deepseek', provider_label='DeepSeek', model=route['model'],
                route=route['route'], text={'verified': caps['text']}, vision={'verified': caps['vision']})
            limits = managed_model_limits(route['model'], route['route'])
            public.update(limits)
            provider.update(limits)
        public['selection'] = 'native'
        # Copy only declared display fields; a native resolver extension cannot
        # accidentally forward private provider values into browser metadata.
        public = {key: deepcopy(public.get(key)) for key in ('selection', 'managed', 'provider', 'provider_label',
            'model', 'route', 'text', 'vision', 'targets', 'available', 'error_code', 'message',
            'context_window', 'max_output_tokens', 'context_window_source') if key in public}
        public['narration'] = self.connection(self.store.settings())['narration']
        return {'provider': provider, 'connection': public}

    async def connection_status(self):
        # The native catalog is the sole application default. Legacy classroom
        # connection fields remain stored but no longer choose a second model.
        settings = self.store.settings()
        if settings.get('connection_mode') in ('custom', 'local'):
            value = self.connection(settings)
            value['selection_source'] = 'override'
            return value
        mode = settings.get('connection_mode')
        if mode not in ('native', 'unconfigured'):
            # A managed sign-in reports its own capability evidence.
            value = self.connection(settings)
            value['selection_source'] = 'default'
            return value
        # 'unconfigured' only means that no classroom-specific choice was saved.
        # Lessons already run on the learning default in that state
        # (execution_config), so the status has to name that same model.
        try:
            result = await self.transport.native_service('POST', 'model-resolution', {})
        except HarnessError as exc:
            if mode == 'native' and exc.code != 'model_selection_unavailable':
                raise
            # A first run, a removed selection, or a learning service that is
            # still starting. That is a readable state, not a service failure:
            # this same endpoint carries the sign-in progress the connection
            # page polls, so failing here would also stall an in-progress
            # official authorization.
            value = self.connection(settings)
            value.update(selection_source='default', available=False, error_code=exc.code)
            return value
        model = result['resolved_model']
        return {'selection': 'native', 'managed': False, 'provider': model['provider'],
            'provider_label': model['provider_label'], 'model': model['model'], 'route': 'native',
            'available': True, 'resolved_model': model, 'text': {'verified': False},
            'vision': {'verified': model.get('capabilities', {}).get('vision_verified') is True,
                       'configured': model.get('capabilities', {}).get('vision') is True},
            'targets': {'learning': 'selected', 'classroom': 'selected'},
            'narration': self._narration(settings),
            **{field: model[field] for field in ('context_window', 'max_output_tokens', 'context_window_source') if field in model}}

    async def legacy_connection_status(self):
        defaults_error = None
        try:
            await self.reconcile_learning_defaults()
        except HarnessError as exc:
            # Startup may precede the native backend. A later status read can
            # finish the owned-route migration without login or model calls.
            defaults_error = exc.code
        embedding = {'status': 'unavailable', 'configured': False, 'available': False, 'verified': False,
                     'provider': '', 'model': '', 'message': 'The learning service is unavailable; embedding settings could not be read.'}
        native_catalog = None
        try:
            native_catalog = (await self.transport.native('GET', '/api/settings/catalog'))['catalog']
            embedding = await self.transport.native_service('GET', 'embedding-status')
        except (HarnessError, KeyError, TypeError):
            pass
        if self.store.settings().get('connection_mode') == 'native':
            try:
                value = (await self._native_execution())['connection']
                value['embedding'] = embedding
                return value
            except HarnessError as exc:
                return {'selection': 'native', 'managed': False, 'provider': 'native', 'provider_label': 'Current learning model',
                        'model': '', 'route': 'native', 'available': False, 'error_code': exc.code, 'message': exc.message,
                        'text': {'verified': False}, 'vision': {'verified': False},
                        'targets': {'learning': 'unavailable', 'classroom': 'blocked'},
                        'narration': self.connection()['narration'], 'embedding': embedding}
        value = self.connection()
        value['embedding'] = embedding
        value['learning_defaults'] = {'synchronized': bool((self.store.harness_state('current') or {}).get('learning_defaults_revision') == 1),
                                      'error_code': defaults_error}
        current = self.store.harness_state('current')
        try:
            bucket = native_catalog['services']['llm']
            selected = (current and bucket.get('active_profile_id') == current.get('profile_id')
                        and bucket.get('active_model_id') == current.get('route_id'))
            value['targets']['learning'] = 'selected' if selected and value['managed'] else 'not_selected'
        except (HarnessError, KeyError, TypeError):
            value['targets']['learning'] = 'unavailable'
        return value

    async def status(self, refresh_account=False):
        # A poll may predate the current login even if its response arrives last.
        observed = self.store.harness_state()
        try:
            health, account = await asyncio.gather(self.transport.host('GET', '/health'),
                self.transport.host('GET', '/account/status' + ('?refresh=true' if refresh_account else '')))
            available = health.get('healthy', health.get('ok')) is True
        except HarnessError as exc:
            available, account = False, {'authenticated': False, 'error_code': exc.code}
        # Never expose arbitrary upstream/account credential fields.
        authenticated = account.get('authenticated', account.get('status') == 'credential-stored')
        attempt_id = account.get('attempt_id') or (account.get('attempt') or {}).get('id')
        attempt_phase = (account.get('attempt') or {}).get('phase')
        account = {**account, 'authenticated': authenticated, 'balance_status': account.get('balance_status', 'not_queried'),
                   'login_pending': account.get('login_pending', (account.get('attempt') or {}).get('phase') == 'waiting')}
        account = {key: deepcopy(account.get(key)) for key in
                   ('authenticated', 'balance_status', 'error_code', 'login_pending', 'expires_at')}
        op = self.store.harness_state()
        if available and op and op == observed and op['status'] == 'authorizing':
            matching = bool(op.get('auth_attempt_id') and op['auth_attempt_id'] == attempt_id)
            changed = False
            if matching and attempt_phase in ('failed', 'cancelled', 'timed-out', 'expired'):
                op.update(status='failed', credential_set=False,
                          error_code=safe_code(account.get('error_code') or 'authorization_' + attempt_phase.replace('-', '_')))
                changed = True
            elif account.get('authenticated') and (
                    (matching and attempt_phase in ('succeeded', None))
                    or (op.get('auth_attempt_id') and not attempt_id and not account.get('login_pending'))):
                # After a Host restart the official persisted grant survives,
                # but its in-memory attempt does not. It still needs a fresh
                # actual probe and explicit enablement; cancellation never
                # reaches this branch because cancelled operations stay terminal.
                op.update(status='awaiting_model', credential_set=True, error_code=None)
                changed = True
            elif op.get('auth_attempt_id') and not attempt_id and not account.get('authenticated') and not account.get('login_pending'):
                op.update(status='failed', credential_set=False, error_code='authorization_interrupted')
                changed = True
            try:
                if changed:
                    op = self._save(op, op['revision'])
            except HarnessError:
                op = self.store.harness_state()
        if available and self.store.harness_state('current'):
            try:
                await self._ensure_routes(health=health)
            except HarnessError as exc:
                # Keep the connection controls available to replace a retired model.
                available = exc.code == 'model_selection_unavailable'
                account['error_code'] = exc.code
        image_restore = await self.restore_managed_image_proofs()
        return {'available': bool(available), 'account': account,
                'operation': public_operation(self.store.harness_state()), 'current': self.current(),
                'image_verification_restore': image_restore}

    async def models(self):
        result = await self.transport.host('GET', '/models')
        models = result.get('models', result.get('data', []))
        rows = []
        for model in models if isinstance(models, list) else []:
            if isinstance(model, dict) and re.fullmatch(r'[A-Za-z0-9_.:/-]{1,150}', str(model.get('id', ''))):
                rows.append({'id': model['id'], 'label': str(model.get('label', model['id']))[:200],
                             'vision': bool(model.get('vision', False))})
        return {'models': rows, 'source': 'official-harness', 'available': True}

    async def reuse_connection(self, model):
        """Prepare a user-requested model change with this app's saved reference.

        This makes no inference request and never returns the credential. The
        caller must still probe and apply the new operation before selection.
        """
        if not isinstance(model, str) or not re.fullmatch(r'[A-Za-z0-9_.:/-]{1,150}', model):
            raise HarnessError('model_invalid', 'Choose a valid model.', 422)
        current = self.store.harness_state('current')
        if not current or current.get('route') not in ('account', 'apikey'):
            raise HarnessError('connection_missing', 'Sign in to DeepSeek or connect an API key first.')
        previous = self.store.harness_state() or {}
        same_credential = (previous.get('mode') == current['route']
                           and (current['route'] == 'account'
                                or previous.get('secret_ref') == current.get('secret_ref')))
        if previous.get('status') == 'credential_invalid' and same_credential:
            raise HarnessError('credential_invalid', 'The credential expired. Sign in again or update the key before retrying.')
        if current['route'] == 'account':
            account = await self.transport.host('GET', '/account/status')
            if current != self.store.harness_state('current') or previous != (self.store.harness_state() or {}):
                raise HarnessError('stale_revision', 'The connection changed. Refresh before choosing another model.')
            if not account.get('authenticated', account.get('status') == 'credential-stored'):
                raise HarnessError('account_not_authenticated', 'Sign-in expired. Complete official authorization again.')
        else:
            self._read_secret(current.get('secret_ref'))
        op = self._new(current['route'])
        op.update(status='awaiting_model', model=model, credential_set=True,
                  probe=None, error_code=None)
        if current['route'] == 'apikey':
            op['secret_ref'] = current['secret_ref']
        return {'operation': public_operation(self._save(op, op['revision']))}

    async def start(self):
        op = self._new('account')
        op.update(status='authorizing')
        op = self._save(op, op['revision'])
        try:
            result = await self.transport.host('POST', '/account/login/start', {'operation_id': op['id']})
            url = result.get('authorization_url') or (result.get('attempt') or {}).get('authorizeUrl', '')
            attempt_id = result.get('attempt_id') or (result.get('attempt') or {}).get('id')
            try:
                parsed = urlsplit(url if isinstance(url, str) else '')
                valid = (parsed.scheme == 'https' and parsed.hostname == 'platform.deepseek.com'
                         and parsed.path == '/dsh/authorize' and parsed.username is None and parsed.password is None
                         and parsed.port in (None, 443) and not parsed.fragment)
            except ValueError:
                valid = False
            if not valid or not attempt_id:
                raise HarnessError('authorization_url_invalid', 'The official authorization address did not pass validation.', 502)
            op.update(status='authorizing', auth_attempt_id=attempt_id)
            op = self._save(op, op['revision'])
            return {'operation': public_operation(op), 'authorization_url': url, 'expires_at': result.get('expires_at')}
        except (HarnessError, asyncio.CancelledError) as exc:
            code = exc.code if isinstance(exc, HarnessError) else 'authorization_interrupted'
            latest = self.store.harness_state()
            if latest and latest['id'] == op['id'] and latest['revision'] == op['revision']:
                op.update(status='failed', error_code=code)
                self._save(op, op['revision'])
            if code in ('stale_revision', 'authorization_interrupted', 'authorization_url_invalid'):
                try:
                    await self.transport.host('POST', '/account/login/cancel', {'operation_id': op['id']}, timeout=5)
                except HarnessError:
                    pass
            raise

    def credential(self, api_key, model='', op_id=None, revision=None):
        if not isinstance(api_key, str) or not 8 <= len(api_key.strip()) <= 8000 or any(c in api_key for c in '\r\n\x00'):
            raise HarnessError('credential_invalid', 'Enter a valid DeepSeek API key in the dedicated field.', 422)
        op = self._op(op_id, revision) if op_id else self._new('apikey')
        if op['status'] in ('authorizing', 'probing', 'applying', 'rolling_back', 'rollback_required', 'applied'):
            raise HarnessError('operation_busy', 'Start a new connection operation.')
        ref = self.store.put_harness_secret(api_key.strip())
        prior_ref = op.get('secret_ref')
        op.update(mode='apikey', secret_ref=ref, credential_set=True, status='awaiting_model',
                  model=model[:150], probe=None, error_code=None)
        try:
            saved = self._save(op, op['revision'])
        except Exception:
            self.store.delete_harness_secret(ref)
            raise
        active = self.store.harness_state('current') or {}
        if prior_ref and prior_ref != active.get('secret_ref'):
            self.store.delete_harness_secret(prior_ref)
        return {'operation': public_operation(saved)}

    async def cancel(self, op_id=None, revision=None):
        op = self._op(op_id, revision)
        if op['status'] in ('applied', 'applying', 'rolling_back', 'rollback_required'):
            raise HarnessError('already_applied', 'Use restore settings or sign out to change an enabled connection.')
        op.update(status='cancelled', probe=None, error_code=None)
        op = self._save(op, op['revision'])
        pending = self.probes.get(op['id'])
        if pending:
            pending.cancel()
        if op['mode'] == 'account':
            try:
                await self.transport.host('POST', '/account/login/cancel', {'operation_id': op['id']})
            except HarnessError:
                pass
        active = self.store.harness_state('current') or {}
        if op.get('secret_ref') and op['secret_ref'] != active.get('secret_ref'):
            self.store.delete_harness_secret(op['secret_ref'])
        return {'operation': public_operation(op)}

    async def probe(self, op_id, revision, model):
        op = self._op(op_id, revision)
        if op['status'] not in ('awaiting_model', 'probe_failed') or not op.get('credential_set'):
            raise HarnessError('probe_not_allowed', 'Sign in first or provide an updated valid key.')
        if not re.fullmatch(r'[A-Za-z0-9_.:/-]{1,150}', model):
            raise HarnessError('model_invalid', 'Choose a valid model.', 422)
        op.update(status='probing', model=model, probe=None, error_code=None)
        op = self._save(op, op['revision'])
        expected = op['revision']
        payload = {'route': op['mode'], 'model': model}
        try:
            if op['mode'] == 'apikey':
                payload['api_key'] = self._read_secret(op.get('secret_ref'))
            probe = asyncio.create_task(self.transport.host('POST', '/probe', payload, timeout=90))
            self.probes[op_id] = probe
            result = await probe
            ok = result.get('ok') is True
            code = None if ok else safe_code(result.get('code') or (result.get('error') or {}).get('code'))
            if (result.get('error') or {}).get('status') == 401:
                code = 'unauthorized'
        except HarnessError as exc:
            ok, code, result = False, exc.code, {}
        except asyncio.CancelledError:
            # Either this request was cancelled, or only its probe was: Cancel
            # or a newer connection attempt stopped it while the request that
            # started it is still waiting for an answer.
            current = asyncio.current_task()
            request_cancelled = current is not None and current.cancelling() > 0
            latest = self.store.harness_state()
            if latest and latest.get('id') == op_id and latest.get('status') == 'cancelled':
                return {'operation': public_operation(latest)}
            if latest and latest.get('id') == op_id and latest.get('revision') == expected:
                op.update(status='probe_failed', error_code='probe_interrupted')
                self._save(op, expected)
            if request_cancelled:
                raise
            # Never let the probe's cancellation escape into a live request
            # (it would end it without a response). The newer operation wins.
            raise HarnessError('stale_revision', 'This connection attempt was replaced. Check the current status.', 409) from None
        finally:
            self.probes.pop(op_id, None)
        op.update(status='verified' if ok else ('credential_invalid' if code in ('unauthorized', 'auth_expired', 'invalid_api_key', '401',
                    'account_token_invalid', 'account_sign_in_required', 'missing_credential') else 'probe_failed'),
                  error_code=code, probe={'ok': ok, 'code': code, 'vision': bool(ok and result.get('vision_verified', False))})
        return {'operation': public_operation(self._save(op, expected))}

    async def _register(self, current):
        await self.transport.host('POST', '/routes', {**{key: current.get(key) for key in
            ('route_id', 'route', 'model', 'secret_ref', 'guard')},
            **managed_model_limits(current['model'], current['route'])})

    async def _ensure_routes(self, *, health=None, route_id=None):
        """Repopulate a restarted host's volatile map without re-probing a model."""
        async with self.commit_lock:
            route = self._route(route_id) if route_id else self.store.harness_state('current')
            if not route:
                if route_id:
                    raise HarnessError('connection_unavailable', 'The selected connection was removed. Select a model again.')
                return
            root_id = route['route_id']
            if health is None:
                health = await self.transport.host('GET', '/health', timeout=5)
            if health.get('healthy', health.get('ok')) is not True:
                raise HarnessError('host_unavailable', 'The model service is starting. Retry shortly.', 503)
            instance = health.get('instance_id')
            if not instance or self.route_instance != instance:
                self.route_instance = instance
                self.registered_routes.clear()
            failed = None
            while route:
                key = route['route_id']
                if key not in self.registered_routes:
                    try:
                        await self._register(route)
                        self.registered_routes.add(key)
                    except HarnessError as exc:
                        # A retired historical model must not block newer routes.
                        # Never substitute another model for a rejected identity.
                        if exc.code != 'invalid_route':
                            raise
                        if key == root_id:
                            failed = HarnessError('model_selection_unavailable',
                                'This model is unavailable. Select and verify an available model in settings.')
                route = None if route_id else route.get('previous')
            if failed:
                raise failed

    async def restore_host_routes(self):
        """Register the selected models with a Host that was just started."""
        await self._ensure_routes()

    async def restore_routes(self):
        operation = self.store.harness_state()
        if operation and operation.get('status') == 'probing':
            # The previous portal died before the probe completed. Never
            # dispatch a second paid request automatically on startup.
            operation.update(status='probe_failed', error_code='probe_interrupted', probe=None)
            self._save(operation, operation['revision'])
        if operation and operation.get('status') == 'authorizing' and not operation.get('auth_attempt_id'):
            operation.update(status='failed', error_code='authorization_interrupted')
            self._save(operation, operation['revision'])
        if operation and operation.get('status') in ('applying', 'rolling_back') and operation.get('recovery'):
            # A durable journal exists before the first external write. A crash
            # cannot leave an unverified half-commit silently selected on restart.
            await self.rollback(operation['id'], operation['revision'], True)
        await self._ensure_routes()
        await self.reconcile_learning_defaults()
        await self.restore_managed_image_proofs(force=True)

    async def restore_managed_image_proofs(self, force=False):
        """Bounded cold-start reuse of this application's actual old image probe.

        Reads masked catalog identities, never changes selections or contacts a
        model. A previously failed/rejected verification is not overwritten by
        the older managed evidence. A temporarily absent native backend leaves
        the operation retryable from connection status.
        """
        owned, current, seen = [], self.store.harness_state('current'), set()
        while current and len(seen) < 32:
            identity = current.get('route_id')
            if identity in seen:
                break
            seen.add(identity)
            if ('learning' in current.get('targets', [])
                    and current.get('profile_id') == 'deepsteam-harness-' + str(identity)
                    and self._capabilities(current).get('vision') is True):
                owned.append(current)
            current = current.get('previous')
        key = tuple((item.get('profile_id'), item.get('route_id'), item.get('model'),
                     item.get('secret_ref'), item.get('context_metadata_revision')) for item in owned)
        if not owned:
            return {'restored': 0, 'existing': 0, 'skipped': 0, 'deferred': 0}
        if self.image_restore_lock.locked():
            return self.image_restore_result or {'restored': 0, 'existing': 0, 'skipped': 0, 'deferred': len(owned)}
        if not force and key == self.image_restore_key and time.monotonic() < self.image_restore_after:
            return deepcopy(self.image_restore_result)
        async with self.image_restore_lock:
            result = {'restored': 0, 'existing': 0, 'skipped': 0, 'deferred': max(0, len(owned) - 8)}
            async def restore():
                # Older managed profiles may not yet name the actual model.
                # Repair only their already-owned metadata before resolving the
                # exact image identity, without activating any profile.
                catalog = await self._reconcile_context_metadata(self.store.harness_state('current'))
                profiles = {item.get('id'): item for item in catalog.get('services', {}).get('llm', {}).get('profiles', [])}
                for route in owned[:8]:
                    profile = profiles.get(route['profile_id'], {})
                    model = next((item for item in profile.get('models', []) if item.get('id') == route['route_id']), {})
                    if (profile.get('managed_by') not in (None, '', 'deepsteam-harness')
                            or str(profile.get('base_url') or '').rstrip('/') != GATEWAY + '/v1'
                            or model.get('model') != route['route_id']
                            or model.get('actual_model') != route['model']):
                        result['skipped'] += 1
                        continue
                    selection = {'profile_id': route['profile_id'], 'model_id': route['route_id']}
                    state = await self.transport.native_service('POST', 'model-image-status', {'llm_selection': selection})
                    evidence = state.get('image_verification') or {}
                    snapshot = state.get('resolved_model') or {}
                    if evidence.get('verified') is True:
                        result['existing'] += 1
                        continue
                    if (evidence.get('status') != 'not_verified' or evidence.get('checked_at')
                            or snapshot.get('model') != route['model'] or not snapshot.get('configuration_revision')):
                        result['skipped'] += 1
                        continue
                    # This authenticated endpoint rechecks the exact current
                    # config.model, displayed model and configuration revision.
                    verified = await self.transport.native_service('POST', 'model-image-verification', {
                        'llm_selection': selection, 'expected_configuration_revision': snapshot['configuration_revision'],
                        'route_id': route['route_id'], 'model': route['model'], 'verified': True})
                    result['restored' if verified.get('available') else 'skipped'] += 1
            try:
                await asyncio.wait_for(restore(), timeout=6)
            except (HarnessError, asyncio.TimeoutError, KeyError, TypeError) as exc:
                result['deferred'] += max(0, min(8, len(owned)) - result['restored'] - result['existing'] - result['skipped'])
                result['error_code'] = exc.code if isinstance(exc, HarnessError) else 'image_verification_restore_deferred'
            self.image_restore_key = key
            self.image_restore_after = time.monotonic() + (10 if result['deferred'] else 30)
            self.image_restore_result = deepcopy(result)
            return result

    async def reconcile_learning_defaults(self):
        async with self.commit_lock:
            return await self._reconcile_learning_defaults()

    async def _reconcile_learning_defaults(self):
        """Repair owned route metadata and old defaults without inference."""
        current = self.store.harness_state('current')
        if not current or 'learning' not in current.get('targets', []):
            return
        # A revision describes a previous successful write, not the current
        # native catalog. An older editor or restored backup may remove fields.
        catalog = await self._reconcile_context_metadata(current)
        if current.get('learning_defaults_revision') == 1:
            return
        bucket = catalog.get('services', {}).get('llm', {})
        if (bucket.get('active_profile_id') != current.get('profile_id')
                or bucket.get('active_model_id') != current.get('route_id')):
            return  # a later explicit model choice belongs to the user
        snapshot = current.get('native_snapshot')
        if not isinstance(snapshot, dict):
            # Old classroom-only records used None; do not assume every older
            # database has the same snapshot representation.
            snapshot = current['native_snapshot'] = {}
        if 'learning_defaults' not in snapshot:
            snapshot['learning_defaults'] = await self.transport.native_service('GET', 'learning-defaults')
            # Durable rollback references exist before the first defaults write.
            self.store.save_harness_state(current, 'current')
        await self.transport.native_service('POST', 'learning-defaults',
            {'profile_id': current['profile_id'], 'vision': self._capabilities(current)['vision']})
        current['learning_defaults_revision'] = 1
        self.store.save_harness_state(current, 'current')

    async def _reconcile_context_metadata(self, current):
        """Repair owned metadata through a native atomic field-only merge."""
        catalog = (await self.transport.native('GET', '/api/settings/catalog'))['catalog']
        owned = {}
        route = current
        while route:
            if 'learning' in route.get('targets', []):
                owned[route.get('profile_id')] = route
            route = route.get('previous')
        changed, expected, updates = False, {}, []
        for profile in catalog.get('services', {}).get('llm', {}).get('profiles', []):
            route = owned.get(profile.get('id'))
            # Early releases did not write managed_by. Require the persisted
            # route, exact profile/model identities and our gateway instead of
            # treating the editable ownership label as sufficient evidence.
            if (not route or not route.get('route_id')
                    or profile.get('id') != 'deepsteam-harness-' + route['route_id']
                    or str(profile.get('base_url') or '').rstrip('/') != GATEWAY + '/v1'
                    or profile.get('managed_by') not in (None, '', 'deepsteam-harness')):
                continue
            for model in profile.get('models', []):
                if model.get('id') != route.get('route_id') or model.get('model') != route.get('route_id'):
                    continue
                metadata = {'actual_model': route['model'],
                            **managed_model_limits(route['model'], route['route'])}
                if managed_model_limits(route['model'], route['route']):
                    metadata['codex_supported_reasoning_levels'] = ['none', 'low', 'high', 'max']
                    metadata['capabilities'] = {**dict(model.get('capabilities') or {}), 'reasoning': True}
                updates.append({key: route[key] for key in ('profile_id', 'route_id', 'model', 'route')})
                for key, value in metadata.items():
                    # The public catalog represents context as an editable string.
                    value = str(value) if key == 'context_window' else value
                    if model.get(key) != value:
                        model[key], changed = value, True
                expected[(profile['id'], model['id'])] = {
                    key: model[key] for key in metadata}
        if changed:
            # Never PUT this GET snapshot: the user may have switched models
            # or edited another profile while the request was in flight.
            await self.transport.native_service('POST', 'learning-context-metadata', {'routes': updates})
            # Verify the native serializer and persisted catalog accepted the
            # fields before recording success. Never trust the submitted copy.
            catalog = (await self.transport.native('GET', '/api/settings/catalog'))['catalog']
        persisted = {(profile.get('id'), model.get('id')): model
                     for profile in catalog.get('services', {}).get('llm', {}).get('profiles', [])
                     for model in profile.get('models', [])}
        if expected and not all(
                all((persisted.get(identity, {}).get(key) or {}).get('reasoning') is True if key == 'capabilities'
                    else persisted.get(identity, {}).get(key) == value for key, value in metadata.items())
                for identity, metadata in expected.items()):
            self._metadata_revision(current, verified=False)
            raise HarnessError('context_metadata_not_saved', 'Model context settings were not saved. Refresh connection status and retry.', 503)
        if expected:
            self._metadata_revision(current, verified=True)
        return catalog

    def _metadata_revision(self, current, *, verified):
        # This background read can overlap apply/rollback. Patch only the
        # matching live row, never put a snapshot over a newer selection.
        if not current:
            return
        latest = self.store.harness_state('current')
        if not latest or latest['route_id'] != current['route_id']:
            return
        if verified:
            current['context_metadata_revision'] = 1
            if latest.get('context_metadata_revision') == 1:
                return
            latest['context_metadata_revision'] = 1
        else:
            current.pop('context_metadata_revision', None)
            if latest.pop('context_metadata_revision', None) is None:
                return
        self.store.save_harness_state(latest, 'current')

    async def _native_snapshot(self):
        catalog = (await self.transport.native('GET', '/api/settings/catalog'))['catalog']
        bucket = catalog.get('services', {}).get('llm', {})
        value = {key: bucket.get(key) for key in ('active_profile_id', 'active_model_id')}
        value['learning_defaults'] = await self.transport.native_service('GET', 'learning-defaults')
        return value

    async def _remove_native(self, profile_id, original):
        if original.get('learning_defaults') is not None:
            await self.transport.native_service('POST', 'learning-defaults/restore',
                {'profile_id': profile_id, 'snapshot': original['learning_defaults']})
        result = await self.transport.native('GET', '/api/settings/catalog')
        catalog = result['catalog']
        bucket = catalog.get('services', {}).get('llm', {})
        bucket['profiles'] = [p for p in bucket.get('profiles', []) if p.get('id') != profile_id]
        if bucket.get('active_profile_id') == profile_id:
            for key in ('active_profile_id', 'active_model_id'):
                bucket[key] = original.get(key)
        # Merge into the just-read redacted catalog: upstream restores masked
        # secrets from its live state. Never replay an old whole-catalog snapshot.
        await self.transport.native('PUT', '/api/settings/catalog', {'catalog': catalog})

    async def apply(self, op_id, revision, confirm, targets):
        if confirm is not True or not targets or set(targets) - {'learning', 'classroom'}:
            raise HarnessError('confirmation_required', 'Select and confirm the features to enable.', 422)
        async with self.commit_lock:
            op = self._op(op_id, revision)
            if op['status'] != 'verified' or not (op.get('probe') or {}).get('ok'):
                raise HarnessError('not_verified', 'Only a model with a successful connection test can be enabled.')
            route_id = identifier('dsroute')
            current = {'route_id': route_id, 'route': op['mode'], 'model': op['model'],
                       'secret_ref': op.get('secret_ref'), 'guard': secrets.token_urlsafe(36),
                       'targets': sorted(set(targets)), 'operation_id': op['id'],
                       'profile_id': 'deepsteam-harness-' + route_id,
                       'native_snapshot': None, 'portal_snapshot': self.store.harness_settings_snapshot(),
                       'previous': self.store.harness_state('current'),
                       'capabilities': {'text': True, 'vision': bool(op['probe']['vision'])},
                       **managed_model_limits(op['model'], op['mode'])}
            if 'learning' in targets:
                current['native_snapshot'] = await self._native_snapshot()
            op.update(status='applying', error_code=None, recovery=current)
            op = self._save(op, op['revision'])
            expected = op['revision']
            native_changed, portal_changed = False, False
            try:
                await self._register(current)
                if 'learning' in targets:
                    profile = {'id': current['profile_id'], 'name': 'DeepSeek desktop connection',
                        'managed_by': 'deepsteam-harness', 'read_only': True,
                        'binding': 'openai', 'api_format': 'openai_chat', 'base_url': GATEWAY + '/v1',
                        'api_key': current['guard'], 'models': [{'id': route_id, 'name': op['model'],
                        'managed_by': 'deepsteam-harness', 'read_only': True,
                        'model': route_id, 'actual_model': op['model'],
                        **{key: str(value) if key == 'context_window' else value
                           for key, value in managed_model_limits(op['model'], op['mode']).items()},
                        'capabilities': {'tools': True, 'vision': bool(op['probe']['vision']), 'reasoning': True},
                        'codex_supported_reasoning_levels': ['none', 'low', 'high', 'max']}]}
                    # Mark before call: timeout may happen after upstream commits.
                    native_changed = True
                    await self.transport.native('POST', '/api/settings/apply/provider',
                        {'service': 'llm', 'profile': profile, 'activate': True, 'active_model_id': route_id})
                    await self.transport.native_service('POST', 'learning-defaults',
                        {'profile_id': current['profile_id'], 'vision': bool(op['probe']['vision'])})
                    current['learning_defaults_revision'] = 1
                    current['context_metadata_revision'] = 1
                self._op(op_id, expected)
                if 'classroom' in targets:
                    self.store.apply_harness_settings(route_id, route_id)
                    portal_changed = True
                self._op(op_id, expected)
                self.store.save_harness_state(current, 'current')
                op.update(status='applied', route_id=route_id, applied_targets=current['targets'], recovery=None)
                op = self._save(op, expected)
                return {'operation': public_operation(op), 'current': self.current()}
            except Exception:
                if portal_changed:
                    self.store.restore_harness_settings(route_id, current['portal_snapshot'])
                rollback_ok = True
                if native_changed:
                    try:
                        await self._remove_native(current['profile_id'], current['native_snapshot'])
                    except HarnessError:
                        rollback_ok = False
                try:
                    await self.transport.host('DELETE', '/routes/' + route_id)
                except HarnessError:
                    pass
                latest = self.store.harness_state()
                if latest and latest['id'] == op_id and latest['revision'] == expected:
                    latest.update(status='apply_failed' if rollback_ok else 'rollback_required',
                                  error_code='apply_failed' if rollback_ok else 'rollback_failed',
                                  recovery=current if not rollback_ok else None)
                    self._save(latest, expected)
                raise HarnessError('apply_failed' if rollback_ok else 'rollback_failed',
                    'Configuration failed. Previous settings were restored.' if rollback_ok else 'Configuration failed and learning settings could not be restored. Use restore settings to recover.', 503) from None

    async def rollback(self, op_id=None, revision=None, confirm=False):
        if confirm is not True:
            raise HarnessError('confirmation_required', 'Confirm restoration of the settings changed by this connection.', 422)
        async with self.commit_lock:
            op = self._op(op_id, revision)
            current = op.get('recovery') or self.store.harness_state('current')
            if not current or current.get('operation_id') != op['id']:
                raise HarnessError('nothing_to_rollback', 'There is no connection configuration to restore.')
            op.update(status='rolling_back', recovery=current)
            op = self._save(op, op['revision'])
            try:
                if 'learning' in current['targets']:
                    await self._remove_native(current['profile_id'], current['native_snapshot'])
                if 'classroom' in current['targets']:
                    self.store.restore_harness_settings(current['route_id'], current['portal_snapshot'])
                await self.transport.host('DELETE', '/routes/' + current['route_id'])
                self.registered_routes.discard(current['route_id'])
                self.store.save_harness_state(current.get('previous'), 'current')
                op.update(status='rolled_back', applied_targets=[], recovery=None)
                return {'operation': public_operation(self._save(op, op['revision'])), 'current': self.current()}
            except HarnessError:
                op.update(status='rollback_required', error_code='rollback_failed', recovery=current)
                self._save(op, op['revision'])
                raise

    async def signout(self):
        # Restore only our account route before making that credential unavailable.
        current = self.store.harness_state('current')
        if current and current['route'] == 'account':
            op = self.store.harness_state()
            if not op or op['id'] != current['operation_id']:
                # A later cancelled draft must not make the earlier active
                # account impossible to disconnect. Journal a new logout txn.
                op = self._new('account')
                recovery = deepcopy(current)
                recovery['operation_id'] = op['id']
                op.update(status='rollback_required', recovery=recovery)
                op = self._save(op, op['revision'])
            await self.rollback(op['id'], op['revision'], True)
        result = await self.transport.host('POST', '/account/signout', {})
        return {'signed_out': bool(result.get('ok', result.get('signed_out', result.get('status') == 'signed-out'))),
                'operation': public_operation(self.store.harness_state()), 'current': self.current()}

    def provider(self, settings):
        if settings.get('connection_mode') == 'native':
            raise HarnessError('native_provider_resolution_required', 'The current learning model must be resolved by the desktop service.', 409)
        current = self.store.harness_state('current')
        if settings.get('harness_route_id'):
            if not current or settings['harness_route_id'] != current['route_id']:
                raise HarnessError('connection_unavailable', 'The model connection changed. Select a verified connection again.', 409)
            return {'base_url': GATEWAY + '/v1', 'model': current['route_id'],
                    'api_key': current['guard'], 'provider_type': 'openai',
                    **managed_model_limits(current['model'], current['route'])}
        if (settings.get('model_mode') == 'api' and
                (str(settings.get('base_url', '')).rstrip('/') == GATEWAY + '/v1'
                 or str(settings.get('model', '')).startswith('dsroute_'))):
            raise HarnessError('connection_selection_required', 'Choose the current connection. Internal model addresses do not require manual entry.', 409)
        from integration.local_qwen_defaults import execution_provider
        try:
            return execution_provider(settings)
        except ValueError as cause:
            raise HarnessError('model_selection_required', str(cause), 409) from cause

    async def execution_config(self, require_managed=False, llm_selection=_UNSET_SELECTION, execution_id=None, model_snapshot=None):
        settings = self.store.settings(secret=True)
        payload = {'surface': 'classroom',
            **({'execution_id': execution_id} if execution_id else {}),
            **({'model_snapshot': model_snapshot} if model_snapshot else {})}
        if llm_selection is not _UNSET_SELECTION:
            payload['llm_selection'] = llm_selection
        elif not model_snapshot and not execution_id and settings.get('connection_mode') in ('custom', 'local'):
            payload['legacy_provider'] = self.provider(settings)
        selected = await self._prepare_execution(payload, require_managed=require_managed)
        narration = self._narration(settings)
        if narration['mode'] == 'api':
            narration.update(base_url=settings.get('tts_base_url', ''), api_key=settings.get('tts_api_key', ''))
        selected['narration'] = narration
        selected['connection']['narration'] = {key: value for key, value in narration.items() if key not in ('base_url', 'api_key')}
        return selected

    async def check_picture_input(self, llm_selection=None):
        """Show the selected model one small generated picture and ask what is on it.

        Only a right answer counts, and it is remembered for exactly this
        connection. Nothing of the learner's is sent.
        """
        try:
            state = await self.transport.native_service('POST', 'model-verify-image',
                                                        {'llm_selection': llm_selection, 'confirm': True})
        except HarnessError:
            return False
        return (state.get('image_verification') or {}).get('verified') is True

    async def legacy_execution_config(self, require_managed=False):
        settings = self.store.settings(secret=True)
        if settings.get('connection_mode') == 'native':
            result = await self._native_execution()
            provider, connection = result['provider'], result['connection']
            if not provider:
                raise HarnessError(connection.get('error_code') or 'native_provider_unsupported',
                                   connection.get('message') or 'The current learning model cannot be reused for classrooms.', 409)
        else:
            connection, provider = self.connection(settings), self.provider(settings)
        if require_managed and not connection['managed']:
            raise HarnessError('connection_selection_required', 'Enable a verified model connection first.', 409)
        narration = dict(connection['narration'])
        if narration['mode'] == 'api':
            narration.update(base_url=settings.get('tts_base_url', ''), api_key=settings.get('tts_api_key', ''))
        return {'provider': provider, 'connection': connection, 'narration': narration}

    async def selected_provider(self, settings):
        return (await self.execution_config())['provider']

    def _owned_selection(self, selection):
        if not isinstance(selection, dict):
            return None
        owned = self.store.harness_state('current')
        while owned and not (owned.get('profile_id') == selection.get('profile_id')
                             and owned.get('route_id') == selection.get('model_id')):
            owned = owned.get('previous')
        return owned

    def _direct_route(self, selected):
        """Only a native-authorized, still-owned learning profile can bypass the proxy."""
        owned = self._owned_selection(selected.get('selection'))
        route = selected.get('harness_route')
        public = selected.get('resolved_model') or {}
        guard = route.get('guard') if isinstance(route, dict) else None
        if (not owned or not isinstance(guard, str) or not guard.isascii() or len(guard) < 32
                or not isinstance(owned.get('guard'), str) or not owned['guard'].isascii()
                or not hmac.compare_digest(guard, owned['guard'])
                or route.get('base_url') != GATEWAY + '/v1'
                or route.get('route_id') != owned['route_id']
                or not owned['route_id'].startswith('dsroute_')
                or owned['profile_id'] != 'deepsteam-harness-' + owned['route_id']
                or owned.get('route') not in ('account', 'apikey')
                or 'learning' not in (owned.get('targets') or [])
                or self._capabilities(owned)['text'] is not True
                or public.get('provider') != 'deepseek' or public.get('model') != owned['model']
                or public.get('capabilities', {}).get('tools') is not True):
            raise HarnessError('model_configuration_changed',
                'The selected model no longer matches a verified learning connection. Select it again.', 409)
        return owned

    async def _prepare_execution(self, payload, *, require_managed=False):
        requested = payload.get('llm_selection')
        if not any(payload.get(field) for field in ('execution_id', 'model_snapshot', 'legacy_provider')):
            current = self.store.harness_state('current')
            if (current and current.get('context_metadata_revision') != 1 and
                    (not requested or isinstance(requested, dict) and self._owned_selection(requested))):
                # Migration is best-effort. The native resolver remains
                # authoritative even when an old, unrelated profile is broken.
                try:
                    await self._reconcile_context_metadata(current)
                except HarnessError:
                    pass
        selected = await self.transport.native_service('POST', 'model-executions', payload)
        selection = selected.get('selection') or {}
        public = selected.get('resolved_model') or {}
        direct = 'harness_route' in selected
        if direct and (payload.get('surface') != 'workspace' or payload.get('prefer_harness') is not True):
            raise HarnessError('model_configuration_changed', 'Unexpected direct model route.', 409)
        if payload.get('surface') == 'workspace' and not direct:
            # A custom profile may reuse a display name or a previously saved
            # selection ID. It has no authority over a managed key or image proof.
            return selected
        owned = self._direct_route(selected) if direct else self._owned_selection(selection)
        if not owned:
            if require_managed:
                raise HarnessError('connection_selection_required', 'Enable a verified model connection first.', 409)
            return selected
        await self._ensure_routes(route_id=owned['route_id'])
        if self._capabilities(owned).get('vision') is not True or public.get('capabilities', {}).get('vision_verified') is True:
            return selected
        evidence = public.get('image_verification') or {}
        if evidence.get('status') != 'not_verified' or evidence.get('checked_at'):
            return selected
        # Import only an actual earlier managed image probe into the common
        # identity registry. A catalog capability flag is not verification.
        result = await self.transport.native_service('POST', 'model-image-verification', {
            'llm_selection': selection, **({} if direct else {'execution_id': selected['execution_id']}),
            'expected_configuration_revision': public.get('configuration_revision'),
            'route_id': owned['route_id'], 'model': owned['model'], 'verified': True})
        if not direct:
            return result
        updated = result['resolved_model']
        if (result.get('selection') != selection or any(updated.get(field) != public.get(field)
                for field in ('provider', 'model', 'configuration_revision', 'reasoning_effort'))):
            raise HarnessError('model_configuration_changed', 'The model changed during image verification.', 409)
        # Preserve the original turn's selection source and reasoning setting.
        return {**selected, 'resolved_model': {**public, 'capabilities': updated['capabilities'],
                'image_verification': updated['image_verification']}}

    async def workspace_provider(self, llm_selection=None):
        selected = await self._prepare_execution({'llm_selection': llm_selection, 'surface': 'workspace',
                                                  'prefer_harness': True})
        provider, public = selected['provider'], selected['resolved_model']
        # Search is a separate official DeepSeek capability. Reuse only the
        # exact managed connection selected for this execution, not another
        # account or an arbitrary OpenAI-compatible model with a similar name.
        direct = 'harness_route' in selected
        owned = self._direct_route(selected) if direct else None
        search_route = {'eligible': False, 'reason': 'search_connection_required'}
        if direct:
            search_route = {'eligible': True, 'kind': owned['route'],
                            'model': 'deepseek-v4-pro' if owned['model'] == 'deepseek-v4-pro' else 'deepseek-v4-flash'}
            # The Host already owns the native DeepSeek tool stream. Do not
            # proxy it back through a second OpenAI conversion and model lease.
            dispatch = {'route_id': owned['route_id'], 'model': owned['model'],
                        'provider': 'deepseek-account' if owned['route'] == 'account' else 'deepseek-official'}
            if owned['route'] == 'apikey':
                dispatch['api_key'] = search_route['api_key'] = self.secret(owned.get('secret_ref'), owned['route_id'])
        else:
            dispatch = {'route_id': selected['execution_id'], 'provider': 'deepsteam-custom',
                        'model': provider['model'], 'base_url': provider['base_url'], 'api_key': provider['api_key']}
            if 'host_connection' in selected:
                # The Host calls the provider itself (ADR 0100). It holds keys: memory only.
                dispatch['connection'] = selected['host_connection']
        return {**dispatch, 'resolved_model': public, 'llm_selection': selected.get('selection', llm_selection),
                'vision_verified': public.get('capabilities', {}).get('vision_verified') is True,
                'vision_supported': public.get('capabilities', {}).get('vision') is True,
                'search_route': search_route,
                **{field: provider[field] for field in ('context_window', 'max_output_tokens', 'context_window_source') if field in provider}}

    async def workspace_search_status(self, llm_selection=None):
        catalog = (await self.transport.native('GET', '/api/settings/catalog'))['catalog']
        bucket = catalog.get('services', {}).get('llm', {})
        selection = llm_selection or {key: bucket.get('active_' + key) for key in ('profile_id', 'model_id')}
        owned = self._owned_selection(selection)
        profile = next((row for row in bucket.get('profiles', []) if owned and row.get('id') == owned['profile_id']), {})
        if (owned and self._capabilities(owned)['text'] and 'learning' in owned.get('targets', [])
                and profile.get('managed_by') in (None, '', 'deepsteam-harness')
                and str(profile.get('base_url') or '').rstrip('/') == GATEWAY + '/v1'
                and any(model.get('id') == model.get('model') == owned['route_id']
                        and model.get('actual_model') == owned['model'] for model in profile.get('models', []))):
            if owned['route'] == 'account':
                state = await self.transport.host('GET', '/account/status')
                if not state.get('authenticated', state.get('status') == 'credential-stored'):
                    return {'eligible': False, 'provider': 'deepseek-official', 'reason': 'search_sign_in_required', 'consumes_model_quota': True}
            return {'eligible': True, 'provider': 'deepseek-official', 'consumes_model_quota': True}
        search = catalog.get('services', {}).get('search', {})
        active = next((row for row in search.get('profiles', []) if row.get('id') == search.get('active_profile_id')), {})
        if str(active.get('provider') or '').lower() == 'none':
            return {'eligible': False, 'provider': 'none', 'reason': 'search_off', 'consumes_model_quota': False}
        # Without a choice DeepTutor searches with DuckDuckGo, which needs no key.
        return {'eligible': False, 'provider': 'learner-settings', 'consumes_model_quota': False}

    async def capability_state(self, session_id, *, poll=False):
        session_id = _capability_identity(session_id)
        suffix = '?poll=1' if poll else ''
        return await self.transport.host('GET', f'/sessions/{session_id}/capabilities-state{suffix}')

    async def answer_question(self, session_id, question_id, answers=None, cancel=False, nonce=None):
        session_id, question_id = _capability_identity(session_id), _capability_identity(question_id)
        payload = {'cancel': True} if cancel else {'answers': answers}
        # A host approval card is granted only with the nonce issued with it.
        if not cancel and nonce is not None:
            payload['nonce'] = _capability_identity(nonce)
        return await self.transport.host('POST', f'/sessions/{session_id}/questions/{question_id}', payload)

    async def plan_mode(self, session_id, active):
        session_id = _capability_identity(session_id)
        if type(active) is not bool:
            raise HarnessError('plan_mode_invalid', 'Choose planning or execution mode.', 422)
        return await self.transport.host('POST', f'/sessions/{session_id}/plan', {'active': active})

    async def workspace_diff(self, session_id, seq, index):
        session_id = _capability_identity(session_id)
        seq, index = _capability_index(seq), _capability_index(index)
        return await self.transport.host('GET', f'/sessions/{session_id}/changes/{seq}/diff/{index}')

    async def delivered_file(self, session_id, seq, index, mode='preview'):
        session_id = _capability_identity(session_id)
        seq, index = _capability_index(seq), _capability_index(index)
        if mode not in ('preview', 'download'):
            raise HarnessError('deliverable_mode_invalid', 'Choose preview or download.', 422)
        return await self.transport.host_binary(f'/sessions/{session_id}/deliverables/{seq}/files/{index}?mode={mode}')

    async def legacy_workspace_provider(self):
        """Resolve only this application's active connection, inside the Host."""
        settings = self.store.settings(secret=True)
        selected = await self.execution_config()
        public = selected['connection']
        provider = selected['provider']
        if public['managed']:
            current = self._route(provider['model'])
            value = {'route_id': current['route_id'], 'provider': 'deepseek-account' if current['route'] == 'account' else 'deepseek-official',
                     'model': current['model'], 'vision_verified': public['vision']['verified'],
                     **managed_model_limits(current['model'], current['route'])}
            if current['route'] == 'apikey':
                value['api_key'] = self.secret(current['secret_ref'], current['route_id'])
            return value
        if provider.get('provider_type') != 'openai':
            raise HarnessError('workspace_provider_unsupported', 'This model protocol cannot be used by the file agent. Choose an OpenAI-compatible API.', 409)
        if not provider['base_url'] or not provider['model']:
            raise HarnessError('connection_unavailable', 'Configure a model connection for learning and classrooms first.', 409)
        # Stable nonsecret identity lets pending turns detect a changed custom
        # model without persisting its key in session options.
        import hashlib
        identity = hashlib.sha256((provider['base_url'] + '\n' + provider['model'] + '\n'
                                   + str(provider.get('api_key', ''))).encode()).hexdigest()[:24]
        return {'route_id': 'custom-' + identity, 'provider': 'deepsteam-custom', 'model': public['model'],
                'base_url': provider['base_url'], 'api_key': provider['api_key'], 'vision_verified': False,
                **{key: provider[key] for key in ('context_window', 'max_output_tokens', 'context_window_source')
                   if key in provider}}

    def secret(self, ref, route_id):
        current = self.store.harness_state('current')
        # A previous route can remain live while the user selects another model;
        # only application-created routes with matching opaque refs can resolve.
        while current:
            if current['route_id'] == route_id and current.get('secret_ref') == ref and current['route'] == 'apikey':
                return self._read_secret(ref)
            current = current.get('previous')
        raise HarnessError('credential_unavailable', 'The connection key is unavailable.', 403)

    def _read_secret(self, ref):
        try:
            value = self.store.harness_secret(ref) if ref else None
        except (OSError, ValueError, RuntimeError):
            value = None
        if not value:
            raise HarnessError('missing_credential', 'The saved key is unavailable. Enter it again.', 409)
        return value

    async def assistant(self, message, op_id=None):
        """Compatibility response for stale clients; never runs an onboarding model."""
        raise HarnessError('onboarding_assistant_removed', 'Use the sign-in or API key controls on the connection page.', 410)

    async def tool(self, name, arguments, op_id=None):
        raise HarnessError('onboarding_assistant_removed', 'Use the sign-in or API key controls on the connection page.', 410)

    def authenticate_internal(self, authorization):
        expected = 'Bearer ' + self.transport.token()
        return hmac.compare_digest(authorization or '', expected)
