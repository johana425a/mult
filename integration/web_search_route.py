"""The chat's web search for every model that is not DeepSeek (ADR 0056).

The Host searches with DeepSeek's own service when the learner's model is a
DeepSeek connection. For any other model this route answers with the search
service chosen in Settings > Search, which used to serve research and quizzes
only.
"""
from __future__ import annotations

import asyncio
import re

from fastapi import HTTPException, Request

# Longer passages belong to web_fetch, where the model asks for the page.
SNIPPET_CHARS = 1200
WHERE = 'The learner can check or change the search service in Settings > Search.'
# A small model otherwise answers from memory as if the search had worked.
SAY_SO = 'Say in your answer that the search failed and that you answer from memory.'


def _sources(result):
    seen, sources = set(), []
    for item in [*(result.get('search_results') or []), *(result.get('citations') or [])]:
        url = str(item.get('url') or '')
        if url in seen or not re.match(r'https?://', url, re.I):
            continue
        seen.add(url)
        sources.append({'url': url, **{name: value for name, value in (
            ('title', str(item.get('title') or '').strip()),
            ('snippet', str(item.get('snippet') or item.get('content') or '').strip()[:SNIPPET_CHARS]),
            ('publishedAt', str(item.get('date') or '').strip())) if value}})
    return sources


def _without_secrets(text, resolved):
    """Some services repeat the request, with its key, in their error."""
    for secret in (resolved.api_key, resolved.proxy):
        if secret:
            text = text.replace(secret, '***')
    return re.sub(r'((?:api[_-]?key|key|token)=)[^&\s"\']+', r'\1***', text, flags=re.I)


def search_the_web(query):
    from deeptutor.services.config.provider_runtime import (
        resolve_search_runtime_config, search_provider_spec)
    from deeptutor.services.llm.request_compat import logged_error_text
    from deeptutor.services.search import web_search
    try:
        result = web_search(query)
    except Exception as exc:
        reason = _without_secrets(logged_error_text(exc), resolve_search_runtime_config())[:600]
        raise HTTPException(502, {'code': 'web_search_failed',
            'message': f'The web search did not work, so nothing was looked up. {reason} {WHERE} {SAY_SO}'}) from None
    if result.get('error_code'):
        raise HTTPException(409, {'code': 'web_search_off',
            'message': f'Web search is switched off, so nothing was looked up. {WHERE} {SAY_SO}'})
    spec = search_provider_spec(result.get('provider'))
    # Other services return hits only. Their "answer" is the hits written out
    # once more, which the model gets as sources already.
    answer = str(result.get('answer') or '') if spec is not None and spec.supports_answer else ''
    return {'provider': result.get('provider'), 'sources': _sources(result),
            **({'content': answer} if answer else {})}


def install_web_search_route(app, authenticate):
    @app.post('/api/contest/internal/web-search')
    async def web_search(request: Request):
        authenticate(request)
        body = await request.json()
        query = body.get('query') if isinstance(body, dict) else None
        if not isinstance(query, str) or not query.strip() or set(body) != {'query'}:
            raise HTTPException(422, {'code': 'web_search_invalid', 'message': 'A search needs a query.'})
        return await asyncio.to_thread(search_the_web, query.strip()[:2000])
