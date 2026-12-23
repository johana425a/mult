"""One catalog resolver and installation-only adapter bridge.

Execution leases hold configuration only in memory. Public snapshots contain no
keys/endpoints, and a lost lease is an explicit error rather than a new default.
"""
from __future__ import annotations

import asyncio
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import dataclass
import hmac
import hashlib
import json
import secrets
import time
from typing import Any

from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from integration.kept_thoughts import KeptThoughts


@dataclass
class ExecutionLease:
    config: Any
    selection: dict
    snapshot: dict
    user: Any
    guard: str
    created: float
    surface: str = 'chat'
    #: The Host works with this one and records its calls (ADR 0101).
    host: bool = False


#: The Harness Host ends a response body that stays silent for 300 seconds. A
#: model may think longer than that, and the provider client has its own limit
#: for a dead one, so a waiting request says from time to time that it is alive.
SIGN_OF_LIFE_S = 15


async def while_connected(request, work):
    """Do `work` for as long as somebody waits for its answer.

    An answer that is streamed notices by itself that its reader has gone. One
    that is sent whole did not: a lesson that was deleted while a page was being
    written had that page written to its end, and the provider charged for it.
    """
    async def hung_up():
        while (await request.receive())['type'] != 'http.disconnect':
            pass
    work, gone = asyncio.ensure_future(work), asyncio.ensure_future(hung_up())
    try:
        await asyncio.wait({work, gone}, return_when=asyncio.FIRST_COMPLETED)
        return work.result() if work.done() else Response(status_code=499)
    finally:
        gone.cancel()
        if not work.done():
            work.cancel()
            # It closes its connection to the provider before this returns.
            await asyncio.wait({work})


def _completion_usage(usage):
    """Expose canonical cache counts without adding them to the inclusive prompt total."""
    if not isinstance(usage, dict):
        return usage
    prompt = usage.get('prompt_tokens')
    details = usage.get('prompt_tokens_details')
    if type(prompt) is not int or prompt < 0 or (details is not None and not isinstance(details, dict)):
        return usage
    details = dict(details or {})
    read = details.get('cached_tokens')
    if read is None:
        read = usage.get('cache_read_input_tokens')
    write = details.get('cache_write_tokens')
    if write is None:
        write = usage.get('cache_creation_input_tokens')
    if read is None and write is None:
        return usage
    counts = [v for v in (read, write) if v is not None]
    if any(type(v) is not int or v < 0 for v in counts) or sum(counts) > prompt:
        return usage
    if read is not None:
        details['cached_tokens'] = read
    if write is not None:
        details['cache_write_tokens'] = write
    return {**usage, 'prompt_tokens_details': details}


class UnifiedModelRuntime:
    def __init__(self, *, resolver=None, provider_factory=None, user_loader=None, image_registry=None):
        self.resolver = resolver
        self.provider_factory = provider_factory
        self.user_loader = user_loader
        self.image_registry = image_registry
        self.leases: dict[str, ExecutionLease] = {}
        self.thoughts = KeptThoughts()

    def resolve(self, selection=None, surface='chat'):
        from deeptutor.services.model_selection.runtime import resolve_model_selection
        try:
            config, concrete, snapshot = (self.resolver or resolve_model_selection)(selection)
        except PermissionError:
            raise HTTPException(403, {'code': 'model_not_allowed', 'message': 'This model is unavailable to the current account.'}) from None
        except (ValueError, KeyError):
            raise HTTPException(409, {'code': 'model_selection_unavailable', 'message': 'The selected model is unavailable. Check unified model settings.'}) from None
        if surface == 'workspace' and not snapshot.get('capabilities', {}).get('tools'):
            raise HTTPException(409, {'code': 'model_tools_unsupported', 'message': 'This model does not support the tool calls required by the file agent.'})
        from integration.model_image_verification import default_registry
        try:
            evidence = (self.image_registry or default_registry()).status(config, snapshot)
        except Exception:
            from integration.model_image_verification import image_unverified_message
            evidence = {'verified': False, 'status': 'verification_storage_unavailable',
                        'supported': snapshot.get('capabilities', {}).get('vision') is True,
                        'message': image_unverified_message()}
        snapshot.setdefault('capabilities', {})['vision_verified'] = evidence['verified'] is True
        snapshot['capabilities']['vision'] = evidence.get('supported') is True
        snapshot['image_verification'] = evidence
        return config, concrete, snapshot

    def freeze(self, selection=None, surface='chat', model_snapshot=None, *, prefer_harness=False):
        from deeptutor.multi_user.context import get_current_user
        if model_snapshot is not None:
            if not isinstance(model_snapshot, dict) or not isinstance(model_snapshot.get('selection'), dict) or not isinstance(model_snapshot.get('resolved_model'), dict):
                raise HTTPException(422, 'Invalid saved model snapshot')
            selection = model_snapshot['selection']
        config, concrete, snapshot = self.resolve(selection, surface)
        if model_snapshot is not None:
            previous = model_snapshot['resolved_model']
            if any(snapshot.get(key) != previous.get(key) for key in ('provider', 'model', 'reasoning_effort', 'configuration_revision')):
                raise HTTPException(409, {'code': 'model_configuration_changed',
                    'message': 'The saved task model configuration changed. Select a model explicitly and restart the task.'})
            snapshot['selection_source'] = previous.get('selection_source', 'override')
        if prefer_harness and surface == 'workspace' and str(config.model).startswith('dsroute_'):
            # DeepSteam: the official agent can use its own account/key adapter.
            # Return the local route guard only to the authenticated portal.
            # The portal must match the saved route and account before dispatch.
            from integration.harness_bridge import GATEWAY
            base_url = str(config.base_url or '').rstrip('/')
            if (concrete.get('profile_id') != 'deepsteam-harness-' + config.model
                    or concrete.get('model_id') != config.model
                    or base_url != GATEWAY + '/v1'
                    or str(config.effective_url or base_url).rstrip('/') != base_url
                    or config.extra_headers or not config.get_api_key()):
                raise HTTPException(409, {'code': 'model_configuration_changed',
                    'message': 'The managed connection no longer matches this installation.'})
            return {'selection': dict(concrete), 'resolved_model': deepcopy(snapshot),
                    'harness_route': {'route_id': config.model, 'base_url': base_url,
                                      'guard': config.get_api_key()},
                    'provider': {k: snapshot[k] for k in ('context_window', 'max_output_tokens',
                                                        'context_window_source') if k in snapshot}}
        now = time.monotonic()
        self.leases = {key: lease for key, lease in self.leases.items() if now - lease.created < 86400}
        if len(self.leases) >= 1024:
            raise HTTPException(503, {'code': 'model_execution_capacity', 'message': 'Too many model tasks are running. Retry shortly.'})
        key = 'dsexec_' + secrets.token_urlsafe(24)
        self.leases[key] = ExecutionLease(deepcopy(config), deepcopy(concrete), deepcopy(snapshot),
            (self.user_loader or get_current_user)(), secrets.token_urlsafe(32), now, surface,
            host=prefer_harness and surface == 'workspace')
        execution = self.execution(key)
        if prefer_harness and surface == 'workspace':
            from integration.model_connection import host_connection
            # Only the authenticated portal asks this way, and hands it to the Host.
            if plan := host_connection(config):
                execution['host_connection'] = plan
        return execution

    def lease(self, key):
        lease = self.leases.get(key)
        if lease is None or time.monotonic() - lease.created >= 86400:
            raise HTTPException(409, {'code': 'model_execution_expired',
                'message': 'The model task expired. Start again; no other model will be substituted.'})
        return lease

    def execution(self, key):
        lease = self.lease(key)
        value = deepcopy(lease.snapshot)
        limits = {field: value[field] for field in ('context_window', 'max_output_tokens', 'context_window_source') if field in value}
        host_limits = {}
        if lease.surface in ('workspace', 'classroom'):
            # One size for every surface: the Host compacts the history that
            # DeepTutor planned, and the classroom decides from it whether a
            # material fits. The snapshot still says when nobody declared one.
            from deeptutor.services.llm.context_window import resolve_effective_context_window
            host_limits = {'context_window': resolve_effective_context_window(
                context_window=value.get('context_window'), model=str(value['model']))}
        return {'execution_id': key, 'selection': dict(lease.selection), 'resolved_model': dict(value),
            'model_snapshot': {'selection': dict(lease.selection), 'resolved_model': dict(value)},
            'provider': {'base_url': 'http://127.0.0.1:8011/api/contest/internal/model/v1',
                'model': key, 'display_model': value['model'], 'api_key': lease.guard,
                'provider_type': 'openai', 'binding': 'openai', **limits, **host_limits},
            'connection': {'selection': 'native', 'managed': False, 'provider': value['provider'],
                'provider_label': value['provider_label'], 'model': value['model'], 'route': 'native',
                'available': True, 'text': {'verified': False},
                'vision': {'verified': value.get('capabilities', {}).get('vision_verified') is True,
                           'configured': value.get('capabilities', {}).get('vision') is True},
                'targets': {'learning': 'selected', 'classroom': 'selected'},
                'resolved_model': dict(value), **limits}}

    def authorize(self, body, authorization):
        key = body.get('model')
        lease = self.lease(key if isinstance(key, str) else '')
        if not hmac.compare_digest(authorization or '', 'Bearer ' + lease.guard):
            raise HTTPException(401, 'Model execution authentication required')
        messages = body.get('messages')
        if not isinstance(messages, list) or not messages or len(messages) > 10000:
            raise HTTPException(422, 'Invalid model messages')
        if any(not isinstance(item, dict) or item.get('role') not in ('system', 'developer', 'user', 'assistant', 'tool') for item in messages):
            raise HTTPException(422, 'Invalid model message')
        caps = lease.snapshot.get('capabilities', {})
        if body.get('tools') and not caps.get('tools'):
            raise HTTPException(422, {'code': 'model_tools_unsupported'})
        images = any(isinstance(item.get('content'), list) and any(
            isinstance(part, dict) and part.get('type') in ('image_url', 'input_image', 'image')
            for part in item['content']) for item in messages)
        if images and not caps.get('vision'):
            from integration.model_image_verification import image_unsupported_message
            raise HTTPException(422, {'code': 'model_vision_unsupported', 'message': image_unsupported_message(body.get('language', 'en'))})
        response_format = body.get('response_format')
        if response_format is not None and not isinstance(response_format, dict):
            raise HTTPException(422, 'Invalid response format')
        if (response_format or {}).get('type') not in (None, 'text') and not caps.get('json_output'):
            raise HTTPException(422, {'code': 'model_json_unsupported'})
        return lease

    async def verify_image(self, selection=None, *, confirm=False, language='en'):
        """An explicit action sends only a fresh synthetic image to the frozen model."""
        from deeptutor.multi_user.context import get_current_user
        from integration.model_image_verification import default_registry, synthetic_image_probe, probe_answer_matches
        if confirm is not True:
            raise HTTPException(422, {'code': 'image_probe_confirmation_required',
                'message': 'Confirm sending a small synthetic colour image to the selected model; this may use its quota.'})
        config, concrete, snapshot = self.resolve(selection)
        registry = self.image_registry or default_registry()
        evidence = registry.status(config, snapshot, language)
        # An explicit probe may establish support for an unknown model too.
        # The metadata directory must not become a model-name allowlist.
        identity = evidence['configuration_identity']
        messages, expected = synthetic_image_probe()
        lease = ExecutionLease(deepcopy(config), deepcopy(concrete), deepcopy(snapshot),
            (self.user_loader or get_current_user)(), '', time.monotonic(), 'image-verification')
        try:
            # Leave room for a reasoning-capable model's analysis and the short
            # visual answer; a 64-token cap can create a false-negative probe.
            response = await self.invoke(lease, {'messages': messages, 'max_tokens': 512, 'temperature': 0})
            verified = response.finish_reason != 'error' and probe_answer_matches(response.content, expected)
        except asyncio.CancelledError:
            # Cancellation never becomes positive evidence and no retry follows.
            raise
        except Exception:
            verified = False
        # A late result cannot authorize a newly edited connection or new login.
        fresh_config, _, fresh_snapshot = self.resolve(concrete)
        if registry.identity(fresh_config, fresh_snapshot) != identity:
            raise HTTPException(409, {'code': 'image_probe_configuration_changed',
                'message': 'The model connection changed during verification. Verify the current connection again.'})
        evidence = registry.record(config, snapshot, verified, language=language)
        snapshot['capabilities']['vision'] = evidence['supported']
        snapshot['capabilities']['vision_verified'] = evidence['verified']
        snapshot['image_verification'] = evidence
        return {'selection': concrete, 'resolved_model': snapshot, 'image_verification': evidence, 'available': verified}

    async def invoke(self, lease, body, *, on_content=None, on_reasoning=None):
        from deeptutor.multi_user.context import set_current_user, reset_current_user
        from deeptutor.services.llm.config import set_scoped_llm_config, reset_scoped_llm_config
        from deeptutor.services.llm.provider_factory import borrow_runtime_provider, load_library
        from deeptutor.services.llm.metrics import TurnUsage, current_usage, measurement_active
        config = lease.config
        user_token = set_current_user(lease.user)
        config_token = set_scoped_llm_config(config)
        usage_token = current_usage.set(TurnUsage(source='deepsteam-' + lease.surface))
        # The Host reports this call itself, under the id that the turn's history
        # uses. A second record here had another id and counted every answer twice.
        measured = measurement_active.set(lease.host or measurement_active.get())
        try:
            if not self.provider_factory:
                await load_library(config)
            provider_scope = (nullcontext(self.provider_factory(config)) if self.provider_factory
                              else borrow_runtime_provider(config))
            maximum = body.get('max_completion_tokens', body.get('max_tokens'))
            if maximum is None:
                # An omitted budget used to become 4096, and the DeepSeek API
                # applies the same 4096 default, which silently truncates
                # JSON-heavy classroom scenes and long agent answers. Ask for a
                # real budget instead; the model capability still caps it below.
                maximum = 131072
            if not isinstance(maximum, int) or isinstance(maximum, bool) or maximum <= 0:
                raise HTTPException(422, 'Invalid output token budget')
            cap = getattr(config, 'max_output_tokens', None)
            if cap:
                maximum = min(maximum, cap)
            # The Host's library names its rules `developer` as soon as a model
            # has a strength to choose. Here they are `system`: the route to
            # OpenAI used to leave a `developer` message out without a word,
            # and most other providers refuse the name.
            messages = [{**item, 'role': 'system'} if item['role'] == 'developer' else item for item in body['messages']]
            from integration.model_failures import invoke_with_recovery
            async def request(content, reasoning):
                async def send(history):
                    return await provider.chat_stream_with_retry(
                        messages=history, tools=body.get('tools'), model=config.model,
                        max_tokens=maximum, temperature=body.get('temperature', 0.7),
                        reasoning_effort=config.reasoning_effort, tool_choice=body.get('tool_choice'),
                        on_content_delta=content, on_reasoning_delta=reasoning,
                        allow_image_fallback=False, retry_delays=(),
                        # The Host summarizes a conversation that is too long. Cutting
                        # its oldest messages here would lose them without a trace.
                        allow_history_trim=lease.surface != 'workspace',
                        **{field: body[field] for field in ('response_format', 'stop', 'parallel_tool_calls') if field in body})
                return await self.thoughts.ask((config.binding, config.base_url, config.model), messages, send)
            with provider_scope as provider:
                return await invoke_with_recovery(request,on_content=on_content,on_reasoning=on_reasoning)
        finally:
            measurement_active.reset(measured)
            current_usage.reset(usage_token)
            reset_scoped_llm_config(config_token)
            reset_current_user(user_token)

    @staticmethod
    def error(exc):
        from integration.model_failures import failure_details
        details = failure_details(exc)
        return details['status'], {'error': details}

    async def completion(self, body, authorization):
        lease = self.authorize(body, authorization)
        base = {'id': 'chatcmpl-' + secrets.token_hex(12), 'created': int(time.time()),
                'model': lease.snapshot['model'], 'resolved_model': lease.snapshot}
        def tools(response):
            return [call.to_openai_tool_call() for call in response.tool_calls]
        def validate(response):
            if response.finish_reason == 'error':
                raise RuntimeError(response.content or 'Model execution failed')
        from integration.model_text_protocols import AnswerReader, host_response
        reader = AnswerReader(body.get('tools'))
        if not body.get('stream'):
            try:
                response = await self.invoke(lease, body)
                validate(response)
            except Exception as exc:
                status, failure = self.error(exc)
                return JSONResponse(failure, status_code=status)
            parts = reader.feed(response.content or '')
            rest, calls = reader.finish()
            text = {kind: ''.join(value for part, value in parts + rest if part == kind)
                    for kind in ('content', 'reasoning')}
            response = host_response(response, calls, body.get('tools'))
            reasoning_content = (response.reasoning_content or '') + text['reasoning']
            message = {'role': 'assistant', 'content': text['content'] if response.content else response.content,
                **({'tool_calls': tools(response)} if response.tool_calls else {}),
                **({'reasoning_content': reasoning_content} if reasoning_content else {})}
            return JSONResponse({**base, 'object': 'chat.completion', 'choices': [
                {'index': 0, 'message': message, 'finish_reason': response.finish_reason}], 'usage': _completion_usage(response.usage)})

        async def events():
            queue = asyncio.Queue(maxsize=256)
            async def answer(parts):
                for kind, value in parts:
                    await queue.put(('delta', {'reasoning_content' if kind == 'reasoning' else 'content': value}))
            async def content(value):
                await answer(reader.feed(value))
            async def reasoning(value):
                await queue.put(('delta', {'reasoning_content': value}))
            async def run():
                try:
                    response = await self.invoke(lease, body, on_content=content, on_reasoning=reasoning)
                    validate(response)
                    rest, calls = reader.finish()
                    await answer(rest)
                    await queue.put(('done', host_response(response, calls, body.get('tools'))))
                except Exception as exc:
                    await queue.put(('error', self.error(exc)[1]))
            task = asyncio.create_task(run())
            def frame(delta, finish=None, usage=None):
                return 'data: ' + json.dumps({**base, 'object': 'chat.completion.chunk',
                    'choices': [{'index': 0, 'delta': delta, 'finish_reason': finish}],
                    **({'usage': usage} if usage else {})}, ensure_ascii=False) + '\n\n'
            try:
                yield frame({'role': 'assistant'})
                while True:
                    try:
                        kind, value = await asyncio.wait_for(queue.get(), SIGN_OF_LIFE_S)
                    except TimeoutError:
                        yield ': thinking\n\n'
                        continue
                    if kind == 'delta':
                        yield frame(value)
                    elif kind == 'error':
                        yield 'data: ' + json.dumps(value, ensure_ascii=False) + '\n\n'
                        break
                    else:
                        if value.tool_calls:
                            yield frame({'tool_calls': [{'index': index, **call} for index, call in enumerate(tools(value))]})
                        yield frame({}, value.finish_reason, _completion_usage(value.usage))
                        break
                yield 'data: [DONE]\n\n'
            finally:
                if not task.done():
                    task.cancel()
                # Not `await task`: when the reader has gone, this is cancelled
                # again and again, and each time would reach the task. The second
                # one kept it from closing its connection, and the provider wrote on.
                await asyncio.wait({task})
        return StreamingResponse(events(), media_type='text/event-stream', headers={'Cache-Control': 'no-store'})


def install_unified_model_routes(app, authenticate, *, runtime=None):
    from deeptutor.api.routers.auth import require_auth
    runtime = runtime or UnifiedModelRuntime()
    app.state.deepsteam_model_runtime = runtime

    async def body_of(request, allowed):
        raw = await request.body()
        if len(raw) > 25 * 1024 * 1024:
            raise HTTPException(413, 'Model request too large')
        try:
            body = json.loads(raw or '{}')
        except ValueError:
            raise HTTPException(422, 'Invalid model request') from None
        if not isinstance(body, dict) or (allowed is not None and set(body) - set(allowed)):
            raise HTTPException(422, 'Invalid model request fields')
        return body

    @app.post('/api/contest/models/resolve', dependencies=[Depends(require_auth)])
    async def preview(request: Request):
        body = await body_of(request, ('llm_selection', 'surface'))
        _, selection, snapshot = runtime.resolve(body.get('llm_selection'), body.get('surface', 'chat'))
        return {'selection': selection, 'resolved_model': snapshot, 'available': True}

    async def image_status(body):
        from integration.model_image_verification import default_registry
        config, selection, snapshot = runtime.resolve(body.get('llm_selection'))
        evidence = (runtime.image_registry or default_registry()).status(config, snapshot, body.get('language', 'en'))
        return {'selection': selection, 'resolved_model': snapshot, 'image_verification': evidence, 'available': evidence['supported']}

    @app.post('/api/contest/models/image-verification', dependencies=[Depends(require_auth)])
    async def public_image_status(request: Request):
        return await image_status(await body_of(request, ('llm_selection', 'language')))

    @app.post('/api/contest/models/verify-image', dependencies=[Depends(require_auth)])
    async def public_verify_image(request: Request):
        body = await body_of(request, ('llm_selection', 'confirm', 'language'))
        return await runtime.verify_image(body.get('llm_selection'), confirm=body.get('confirm'), language=body.get('language', 'en'))

    @app.post('/api/contest/internal/model-image-status')
    async def internal_image_status(request: Request):
        authenticate(request)
        return await image_status(await body_of(request, ('llm_selection', 'language')))

    @app.post('/api/contest/internal/model-verify-image')
    async def internal_verify_image(request: Request):
        authenticate(request)
        body = await body_of(request, ('llm_selection', 'confirm', 'language'))
        return await runtime.verify_image(body.get('llm_selection'), confirm=body.get('confirm'), language=body.get('language', 'en'))

    @app.post('/api/contest/internal/model-image-verification')
    async def reuse_managed_image_probe(request: Request):
        authenticate(request)
        from integration.model_image_verification import default_registry
        body = await body_of(request, ('llm_selection', 'expected_configuration_revision', 'route_id', 'model', 'verified', 'execution_id'))
        execution_id = body.get('execution_id')
        if execution_id is not None:
            # A workspace turn already owns a concrete model and credential.
            # Import the proof for that lease, never a fresh catalog selection.
            if not isinstance(execution_id, str) or not execution_id:
                raise HTTPException(422, 'Invalid model execution')
            lease = runtime.lease(execution_id)
            if lease.selection != body.get('llm_selection'):
                raise HTTPException(409, {'code': 'managed_image_probe_identity_mismatch'})
            config, selection, snapshot = lease.config, lease.selection, lease.snapshot
        else:
            config, selection, snapshot = runtime.resolve(body.get('llm_selection'))
        # Only installation-owned dsroute connections can import an already-real
        # managed probe. General API/Codex support is never upgraded from a flag.
        if (body.get('verified') is not True or not str(config.model).startswith('dsroute_')
                or body.get('route_id') != config.model or body.get('model') != snapshot['model']
                or body.get('expected_configuration_revision') != snapshot['configuration_revision']):
            raise HTTPException(409, {'code': 'managed_image_probe_identity_mismatch'})
        registry = runtime.image_registry or default_registry()
        evidence = registry.status(config, snapshot)
        # A later explicit probe takes precedence, including a negative result.
        if evidence.get('status') == 'not_verified' and not evidence.get('checked_at'):
            evidence = registry.record(config, snapshot, True, source='managed_real_probe')
        snapshot['capabilities']['vision_verified'] = evidence.get('verified') is True
        snapshot['capabilities']['vision'] = evidence.get('supported') is True
        snapshot['image_verification'] = evidence
        if execution_id is not None:
            return runtime.execution(execution_id)
        return {'selection': selection, 'resolved_model': snapshot, 'image_verification': evidence, 'available': evidence.get('verified') is True}

    @app.put('/api/contest/models/default', dependencies=[Depends(require_auth)])
    async def choose_default(request: Request):
        from deeptutor.api.routers.settings import _require_settings_admin
        from deeptutor.services.config import get_model_catalog_service
        from deeptutor.services.llm.config import clear_llm_config_cache
        from deeptutor.services.model_selection import apply_llm_selection_to_catalog
        _require_settings_admin()
        body = await body_of(request, ('llm_selection',))
        if not body.get('llm_selection'):
            raise HTTPException(422, 'Choose a configured model')
        _, selection, _ = runtime.resolve(body['llm_selection'])
        service = get_model_catalog_service()
        def update(catalog):
            selected = apply_llm_selection_to_catalog(catalog, selection)['services']['llm']
            catalog['services']['llm']['active_profile_id'] = selected['active_profile_id']
            catalog['services']['llm']['active_model_id'] = selected['active_model_id']
        service.update(update)
        # Provider pools are keyed by full configuration. Changing the default
        # must not close the client used by an already accepted, pinned task.
        clear_llm_config_cache()
        _, selection, snapshot = runtime.resolve()
        return {'selection': selection, 'resolved_model': snapshot, 'available': True}

    @app.put('/api/contest/models/sessions/{session_id}', dependencies=[Depends(require_auth)])
    async def choose_session(session_id: str, request: Request):
        from deeptutor.services.session import get_session_store
        body = await body_of(request, ('llm_selection',))
        if 'llm_selection' not in body:
            raise HTTPException(422, 'Model selection required')
        _, _, snapshot = runtime.resolve(body['llm_selection'])
        store = get_session_store()
        if not await store.get_session(session_id):
            raise HTTPException(404, 'Session not found')
        await store.update_session_preferences(session_id, {'llm_selection': body['llm_selection']})
        return {'llm_selection': body['llm_selection'], 'resolved_model': snapshot}

    @app.post('/api/contest/internal/model-executions')
    async def freeze(request: Request):
        authenticate(request)
        body = await body_of(request, ('llm_selection', 'surface', 'execution_id', 'model_snapshot', 'legacy_provider', 'prefer_harness'))
        if body.get('execution_id'):
            try:
                return runtime.execution(body['execution_id'])
            except HTTPException:
                if not body.get('model_snapshot'):
                    raise
        selection = body.get('llm_selection')
        if body.get('legacy_provider'):
            selection = materialize_legacy_provider(body['legacy_provider'])
        return runtime.freeze(selection, body.get('surface', 'classroom'), body.get('model_snapshot'),
                              prefer_harness=body.get('prefer_harness') is True)

    @app.post('/api/contest/internal/model-resolution')
    async def internal_preview(request: Request):
        authenticate(request)
        body = await body_of(request, ('llm_selection', 'surface'))
        _, selection, snapshot = runtime.resolve(body.get('llm_selection'), body.get('surface', 'chat'))
        return {'selection': selection, 'resolved_model': snapshot, 'available': True}

    @app.post('/api/contest/internal/model-read-calls')
    async def read_calls(request: Request):
        from integration.model_text_protocols import calls_for_host
        authenticate(request)
        body = await body_of(request, ('text', 'tools', 'calls'))
        return calls_for_host(body.get('text') or '', body.get('tools') or [], body.get('calls') or [])

    @app.post('/api/contest/internal/model-calls')
    async def record_model_calls(request: Request):
        from integration.model_usage import record_host_calls
        authenticate(request)
        body = await body_of(request, ('calls',))
        return await asyncio.to_thread(record_host_calls, body.get('calls'), runtime)

    @app.post('/api/contest/internal/model/v1/chat/completions')
    async def complete(request: Request):
        if request.headers.get('origin'):
            raise HTTPException(403, 'Service-only model execution')
        body = await body_of(request, None)
        answer = runtime.completion(body, request.headers.get('authorization'))
        return await (answer if body.get('stream') else while_connected(request, answer))

    return runtime


def materialize_legacy_provider(provider):
    """Move one explicitly saved local classroom override into the same catalog.

    Only installation-authenticated requests reach this migration. No profile is
    activated and no credentials are returned through a browser endpoint.
    """
    from urllib.parse import urlsplit
    from deeptutor.services.config import get_model_catalog_service
    from deeptutor.services.llm.config import clear_llm_config_cache
    if not isinstance(provider, dict):
        raise HTTPException(422, 'Invalid legacy model')
    model, base = str(provider.get('model', '')), str(provider.get('base_url', ''))
    url = urlsplit(base)
    if not model or model.startswith(('dsroute_', 'dsexec_')) or '/api/contest/internal/model/' in base or url.scheme not in ('http', 'https') or not url.hostname:
        raise HTTPException(422, 'Invalid legacy model route')
    identity = hashlib.sha256((base + '\n' + model).encode()).hexdigest()[:20]
    profile_id = 'deepsteam-legacy-classroom-' + identity
    binding = {'openai': 'openai', 'anthropic': 'anthropic', 'google': 'gemini'}.get(provider.get('provider_type', 'openai'))
    if not binding:
        raise HTTPException(409, 'Unsupported saved model protocol')
    def update(catalog):
        profiles = catalog['services']['llm']['profiles']
        migrated = {'id': profile_id, 'name': 'Previous independent classroom configuration', 'binding': binding,
            'base_url': base, 'api_key': provider.get('api_key', ''),
            'api_format': 'anthropic' if binding == 'anthropic' else 'auto',
            'models': [{'id': identity, 'name': model, 'model': model,
                **{key: provider[key] for key in ('context_window', 'max_output_tokens', 'context_window_source') if key in provider}}]}
        for index, item in enumerate(profiles):
            if item.get('id') == profile_id:
                # Keep catalog references stable while honoring edits to the
                # original explicit connection, including credential rotation.
                profiles[index] = migrated
                return
        profiles.append(migrated)
    get_model_catalog_service().update(update)
    clear_llm_config_cache()
    return {'profile_id': profile_id, 'model_id': identity}
