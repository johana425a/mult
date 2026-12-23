"""What the Harness Host needs to call a model provider itself (ADR 0100).

The rules about what each model accepts stay where they are: in the provider
that builds the requests today. The plan is read off a request that it builds
for a one-word conversation, so there is no second list of rules. The Host
puts the real conversation in (``integration/harness/model_requests.mjs``).

A plan holds keys. It goes from the backend through the portal to the Host over
the loopback interface with the keys of the other managed connections, and is
kept in memory only.
"""
from __future__ import annotations

import logging
import os
from typing import Any

log = logging.getLogger(__name__)

VERSION = 1
#: '0' brings back the way from before, on which the backend calls the models itself.
SWITCH = 'DEEPSTEAM_HOST_MODELS'
_TOOL = {'type': 'function', 'function': {'name': 'probe', 'description': '', 'parameters': {'type': 'object', 'properties': {}}}}
_SEARCH = {'type': 'function', 'function': {'name': 'web_search', 'parameters': {}}}
_QUESTION = [{'role': 'user', 'content': 'x'}]
_AFTER_A_TOOL = [*_QUESTION,
    {'role': 'assistant', 'content': None, 'tool_calls': [
        {'id': 'call_1', 'type': 'function', 'function': {'name': 'probe', 'arguments': '{}'}}]},
    {'role': 'tool', 'tool_call_id': 'call_1', 'content': 'x'}]
#: The parts of a request that belong to the conversation, not to the rules.
_CONVERSATION = ('model', 'messages', 'input', 'instructions', 'tools', 'stream')
_LENGTHS = ('max_tokens', 'max_completion_tokens', 'max_output_tokens')


def host_models_enabled() -> bool:
    return os.environ.get(SWITCH, '').strip().lower() not in ('0', 'false', 'off')


def host_connection(config: Any) -> dict[str, Any] | None:
    """The plan when the Host is to call the model itself; otherwise the backend does, as before."""
    if not host_models_enabled():
        return None
    try:
        return connection_plan(config)
    except Exception as exc:
        log.warning('No direct model connection for the Host: %s', type(exc).__name__)
        return None


def connection_plan(config: Any) -> dict[str, Any] | None:
    """The plan for ``config``, or ``None`` while only the backend can call it.

    Sign-in connections (ChatGPT, GitHub Copilot), Azure, CodeBuddy and Claude
    still go through the backend.
    """
    from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
    from deeptutor.services.llm.provider_factory import get_runtime_provider
    provider = get_runtime_provider(config)
    if type(provider) is not OpenAICompatProvider or getattr(provider._spec, 'is_oauth', False):
        return None
    if provider._uses_native_web_search(config.model, [_SEARCH]):
        # The provider searches while it writes. Only the backend reads that.
        return None
    base = str(provider._client.base_url).rstrip('/')
    if provider._client.default_query:
        return None
    chat = _chat(provider, config)
    responses = provider._should_use_responses_api(config.model, config.reasoning_effort)
    keys = config.api_key if isinstance(config.api_key, list) else [config.api_key]
    return {
        'version': VERSION,
        **({'shape': _responses(provider, config), 'fallback': None if provider._wire_api == 'responses' else chat}
           if responses else {'shape': chat, 'fallback': None}),
        'base_url': base,
        'keys': [str(key).strip() for key in keys if str(key or '').strip()] or ['no-key'],
        'headers': {str(name): str(value) for name, value in dict(provider._client._custom_headers).items()},
        'longest_answer': config.max_output_tokens or None,
        'network': _network(base),
    }


def _settings(build):
    """The rules in ``build(messages, tools, longest, temperature)`` for each kind of step."""
    settings = {}
    for kind, messages, tools in (('plain', _QUESTION, None), ('tools', _AFTER_A_TOOL, [_TOOL]),
                                  ('question', _QUESTION, [_TOOL])):
        short, longer = build(messages, tools, 1, 0.7), build(messages, tools, 2, 0.6)
        rest = {name: value for name, value in short.items() if name not in _CONVERSATION}
        output = next(({'field': name, 'room': short[name] - 1} for name in _LENGTHS
                       if name in short and short[name] != longer[name]), None)
        if output:
            rest.pop(output['field'])
            if output['room']:
                # The thinking is added only as far as the model's own limit.
                output['limit'] = _limit(build, messages, tools, output)
        chosen = short.get('temperature') != longer.get('temperature')
        if chosen:
            # The caller chooses it. A model that takes one value has a fixed one.
            rest.pop('temperature')
        extras = rest.pop('extra_body', None) or {}
        settings[kind] = {'body': {**rest, **extras}, 'extras': sorted(extras), 'output': output, 'temperature': chosen}
    return settings


def _limit(build, messages, tools, output):
    field, room = output['field'], output['room']
    low, high = room, 10_000_000
    while low < high:
        middle = (low + high) // 2
        if build(messages, tools, middle, 0.7)[field] >= middle + room:
            low = middle + 1
        else:
            high = middle
    return low - 1 + room


def _chat(provider, config):
    def build(messages, tools, longest, temperature):
        return provider._build_kwargs(messages, tools, config.model, longest, temperature,
            config.reasoning_effort, 'auto' if tools else None)
    request = build(_AFTER_A_TOOL, [_TOOL], 1, 0.7)
    return {
        'protocol': 'chat',
        'model': request['model'],
        'steps': _settings(build),
        'usage_option': provider._spec is None or provider._spec.supports_stream_options,
        'short_tool_ids': getattr(provider._spec, 'name', None) == 'mistral',
        'cache_marks': isinstance(request['messages'][-1]['content'], list),
    }


def _responses(provider, config):
    def build(messages, tools, longest, temperature):
        return provider._build_responses_body(messages, tools, config.model, longest, temperature,
            config.reasoning_effort, 'auto' if tools else None)
    probe = build([{'role': 'system', 'content': 'x'}, *_QUESTION], None, 1, 0.7)
    return {'protocol': 'responses', 'model': probe['model'], 'rules_in_input': not probe['instructions'],
            'steps': _settings(build)}


def _network(base):
    """The way out that the backend's own client would take to ``base``."""
    from deeptutor.services.llm.openai_http_client import disable_ssl_verify_enabled, sanitize_invalid_ssl_env
    sanitize_invalid_ssl_env()
    return {'proxy': _proxy(base), 'verify': not disable_ssl_verify_enabled(),
            'ca_file': os.environ.get('SSL_CERT_FILE') or None}


def _proxy(base):
    import httpx
    from httpx._utils import URLPattern, get_environment_proxies
    from scripts.storage_paths import proxy_from_windows, windows_way_out
    url = httpx.URL(base)
    if proxy_from_windows():
        return windows_way_out(url.scheme, url.host)
    for pattern, proxy in sorted((URLPattern(name), proxy) for name, proxy in get_environment_proxies().items()):
        if pattern.matches(url):
            return proxy
    return None
