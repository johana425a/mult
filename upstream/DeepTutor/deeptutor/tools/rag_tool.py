"""RAG query tool — thin wrapper around :class:`RAGService`.

The chat pipeline always passes an explicit ``kb_name`` selected by the user;
this module therefore never resolves aliases or falls back to a default KB.
"""

from __future__ import annotations

import asyncio
from typing import Dict, List, Optional

from deeptutor.services.rag.service import RAGService


def selected_knowledge_base(kb_name: str):
    """The knowledge base to search, or ``None`` when it was deleted or is not shared.

    A conversation keeps the names it was started with, so this is an ordinary
    answer for the model and not an error of the turn.
    """
    from fastapi import HTTPException

    from deeptutor.multi_user.knowledge_access import resolve_for_rag

    try:
        return resolve_for_rag(kb_name)
    except HTTPException:
        return None


def missing_knowledge_base(kb_name: str) -> str:
    return (
        f"There is no knowledge base '{kb_name}' any more, or it is no longer shared with this "
        "account. Tell the learner that nothing was looked up and that another one can be chosen."
    )


async def rag_search(
    query: str,
    kb_name: str,
    provider: Optional[str] = None,
    kb_base_dir: Optional[str] = None,
    event_sink=None,
    **kwargs,
) -> dict:
    """Retrieve passages from ``kb_name`` and synthesise an answer.

    ``kb_name`` must match a knowledge base the current user can access;
    multi-user routing is delegated to :func:`resolve_for_rag` when no
    explicit ``kb_base_dir`` is given.
    """
    query = query.strip() if isinstance(query, str) else ""
    kb_name = kb_name.strip() if isinstance(kb_name, str) else ""
    if not query:
        raise ValueError("RAG query must be a non-empty string.")
    if not kb_name:
        raise ValueError("RAG requires an explicit kb_name.")

    if kb_base_dir is None:
        resource = selected_knowledge_base(kb_name)
        if resource is None:
            return {
                "query": query,
                "answer": missing_knowledge_base(kb_name),
                "content": "",
                "error_type": "knowledge_base_missing",
            }
        kb_base_dir = str(resource.base_dir)
        kb_name = resource.name

    service = RAGService(kb_base_dir=kb_base_dir, provider=provider)
    return await service.search(
        query=query,
        kb_name=kb_name,
        event_sink=event_sink,
        **kwargs,
    )


class KnowledgeBaseUnavailable(RuntimeError):
    """The knowledge base could not be searched; the text says why."""


async def retrieve_material(query: str, kb_name: str, **kwargs) -> dict:
    """``rag_search`` for code that uses the answer as source material.

    A failed search explains itself in ``answer``. Books, edits and overviews
    took that sentence for the content of the knowledge base.
    """
    result = await rag_search(query=query, kb_name=kb_name, **kwargs)
    if result.get("error_type") or result.get("needs_reindex"):
        raise KnowledgeBaseUnavailable(str(result.get("answer") or result.get("error_type")))
    return result


async def initialize_rag(
    kb_name: str,
    documents: List[str],
    provider: Optional[str] = None,
    kb_base_dir: Optional[str] = None,
    **kwargs,
) -> bool:
    """Index ``documents`` into ``kb_name`` using the configured RAG pipeline."""
    service = RAGService(kb_base_dir=kb_base_dir, provider=provider)
    return await service.initialize(kb_name=kb_name, file_paths=documents, **kwargs)


async def delete_rag(
    kb_name: str,
    provider: Optional[str] = None,
    kb_base_dir: Optional[str] = None,
) -> bool:
    """Delete the knowledge base ``kb_name``."""
    service = RAGService(kb_base_dir=kb_base_dir, provider=provider)
    return await service.delete(kb_name=kb_name)


def get_available_providers() -> List[Dict]:
    return RAGService.list_providers()


def get_current_provider() -> str:
    return RAGService.get_current_provider()


# Backward-compat aliases used by a few callers / tests
get_available_plugins = get_available_providers
list_providers = RAGService.list_providers


if __name__ == "__main__":
    import sys

    if sys.platform == "win32":
        import io

        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

    print("Available RAG Pipelines:")
    for provider in get_available_providers():
        print(f"  - {provider['id']}: {provider['description']}")
    print(f"\nCurrent provider: {get_current_provider()}\n")

    result = asyncio.run(
        rag_search(
            "What is the lookup table (LUT) in FPGA?",
            kb_name="DE-all",
        )
    )
    print(f"Query: {result['query']}")
    print(f"Answer: {result['answer']}")
    print(f"Provider: {result.get('provider', 'unknown')}")
