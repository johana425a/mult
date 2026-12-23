"""The libraries chosen for a turn, sorted by the tool that reads them.

A conversation keeps the names it was started with, and it can have several: an
ordinary index that ``rag`` searches, a PageIndex library with tools of its own,
a connected Obsidian vault. Quizzes, reports and audio overviews took the first
name only, said nothing of the others, and failed for good once that first
library had been deleted.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
import logging
import re
from typing import Any

from deeptutor.core.tool_protocol import ToolLookup

logger = logging.getLogger(__name__)

#: Read-only. The path of the vault is filled in here, never by the model.
VAULT_TOOLS: tuple[str, ...] = ("obsidian_search", "obsidian_read", "obsidian_list")
#: What takes the name of a library that ``rag`` can search.
_NAMED_BY_LIBRARY = frozenset({"rag", "kb_files", "knowledge_frontier"})

MISSING = "missing"
UNREADABLE = "unreadable"
FAILED = "failed"

_NOTICES: dict[str, dict[str, str]] = {
    "zh": {
        MISSING: "之前选的知识库{names}已经不在了，这次没有用到。",
        UNREADABLE: "{names}里的内容这里还读不了，这次没有用到。",
        FAILED: "知识库{names}这次没能打开，没有用到。可以到「知识库」页面看看它的状态。",
    },
    "en": {
        MISSING: "Chosen earlier but no longer there, so not used this time: {names}.",
        UNREADABLE: "Not used this time, because it cannot be read here yet: {names}.",
        FAILED: (
            "Could not be opened, so not used this time: {names}. "
            "The Knowledge page shows its state."
        ),
    },
}


@dataclass(frozen=True)
class PagedLibrary:
    """One PageIndex library: read page by page with the tools of its provider."""

    name: str
    provider: str
    documents: dict[str, str]


@dataclass(frozen=True)
class TurnKnowledge:
    #: The registry of the turn, with the PageIndex tools in it.
    registry: ToolLookup | None = None
    #: Names that ``rag`` searches, as the learner chose them.
    searched: tuple[str, ...] = ()
    paged: tuple[PagedLibrary, ...] = ()
    paged_tools: tuple[str, ...] = ()
    #: How each PageIndex provider wants to be read.
    paged_instructions: tuple[str, ...] = ()
    #: Name and folder of the connected Obsidian vault.
    vault: tuple[str, str] | None = None
    #: Why a chosen library is not used: reason -> names for the learner.
    left_out: dict[str, tuple[str, ...]] = field(default_factory=dict)

    @property
    def found(self) -> bool:
        return bool(self.searched or self.paged or self.vault)

    def without(self, name: str, reason: str) -> TurnKnowledge:
        """The same libraries, but *name* could not be used after all."""
        names = (*self.left_out.get(reason, ()), library_name(name))
        return replace(
            self,
            searched=tuple(item for item in self.searched if item != name),
            left_out={**self.left_out, reason: names},
        )

    def tool_names(self) -> list[str]:
        """The tools of these libraries that no shared policy mounts."""
        return [*self.paged_tools, *(VAULT_TOOLS if self.vault else ())]

    def narrow(self, schemas: Iterable[dict[str, Any]]) -> None:
        """Let the model name only a library that was chosen."""
        for schema in schemas:
            function = schema.get("function") if isinstance(schema, dict) else None
            if not isinstance(function, dict) or function.get("name") not in _NAMED_BY_LIBRARY:
                continue
            properties = (function.get("parameters") or {}).get("properties") or {}
            name = properties.get("kb_name")
            if isinstance(name, dict) and self.searched:
                name["enum"] = list(self.searched)

    def bind(self, tool_name: str, kwargs: dict[str, Any]) -> None:
        """Fill in what the model left out or must not decide."""
        if tool_name in _NAMED_BY_LIBRARY and self.searched:
            if not str(kwargs.get("kb_name") or "").strip():
                kwargs["kb_name"] = self.searched[0]
        elif tool_name in VAULT_TOOLS and self.vault:
            kwargs["_vault_path"] = self.vault[1]

    def note(self, language: str) -> str:
        """For the model: which libraries there are, and what reads which."""
        zh = str(language or "").startswith("zh")
        parts: list[str] = []
        if self.searched:
            names = ("、" if zh else ", ").join(self.searched)
            several = len(self.searched) > 1
            if zh:
                parts.append(
                    f"用户已挂载知识库：{names}。用 rag 检索，kb_name "
                    + ("从中选一个；几个知识库都可能有答案时，每个都要查。" if several else "必须填这个名称。")
                )
            else:
                parts.append(
                    f"Attached knowledge bases: {names}. Search them with rag; kb_name must be "
                    + (
                        "one of these names. Search every one that may hold the answer."
                        if several
                        else "this name."
                    )
                )
        if self.paged:
            tools = ", ".join(self.paged_tools)
            listed = "\n".join(
                f"- {library.name}: "
                + ("; ".join(f"{doc} (doc_id: {key})" for doc, key in sorted(library.documents.items()))
                   or "(no indexed documents)")
                for library in self.paged
            )
            parts.append(
                f"下面的 PageIndex 知识库不能用 rag 检索，请用这些工具逐页阅读：{tools}。文档：\n{listed}"
                if zh
                else "Read these PageIndex knowledge bases page by page with the following tools, "
                f"not with rag: {tools}. Documents:\n{listed}"
            )
            parts.extend(
                ("PageIndex SDK 阅读说明：\n" if zh else "PageIndex SDK reading instructions:\n") + text
                for text in self.paged_instructions
            )
        if self.vault:
            parts.append(
                f"知识库 {self.vault[0]} 是一个只读的 Obsidian vault。请用 obsidian_search、"
                "obsidian_list 和 obsidian_read 查阅，不要用 rag。"
                if zh
                else f"Knowledge base {self.vault[0]} is a read-only Obsidian vault. Look things up "
                "with obsidian_search, obsidian_list and obsidian_read, not with rag."
            )
        return "\n".join(parts)

    def notice(self, language: str) -> str:
        """For the learner: what was chosen and is not in the answer."""
        zh = str(language or "").startswith("zh")
        texts = _NOTICES["zh" if zh else "en"]
        return ("" if zh else " ").join(
            texts[reason].format(
                names="".join(f"「{name}」" for name in names)
                if zh
                else ", ".join(f"“{name}”" for name in names)
            )
            for reason, names in self.left_out.items()
        )


_REF_PREFIX = re.compile(r"^(?:account|admin|user|workspace:[^:]+):kb:")


def library_name(ref: str) -> str:
    """The name on screen of ``workspace:<id>:kb:<name>`` and its relatives."""
    return _REF_PREFIX.sub("", ref)


@dataclass
class _Sorted:
    searched: list[str] = field(default_factory=list)
    paged: list[tuple[str, str, str, str]] = field(default_factory=list)
    vault: tuple[str, str] | None = None
    left_out: dict[str, list[str]] = field(default_factory=dict)

    def leave_out(self, reason: str, ref: str) -> None:
        self.left_out.setdefault(reason, []).append(library_name(ref))


def _sort(selected: Sequence[str]) -> _Sorted:
    from fastapi import HTTPException

    from deeptutor.multi_user.knowledge_access import DEFAULT_KB_ALIASES

    out = _Sorted()
    for ref in selected:
        try:
            _sort_one(ref, out)
        except HTTPException:
            if ref.lower() not in DEFAULT_KB_ALIASES:
                out.leave_out(MISSING, ref)
        except Exception:
            logger.warning("Knowledge base %s could not be looked up", ref, exc_info=True)
            out.leave_out(FAILED, ref)
    return out


def _sort_one(ref: str, out: _Sorted) -> None:
    from deeptutor.knowledge.kb_types import (
        OBSIDIAN_KB_TYPE,
        SUBAGENT_KB_TYPE,
        supports_rag_retrieval,
    )
    from deeptutor.multi_user.knowledge_access import resolve_kb, resolve_kb_metadata
    from deeptutor.services.rag.pipelines.pageindex.tools import TOOL_PREFIXES
    from deeptutor.services.rag.provider_binding import resolve_bound_provider

    resource = resolve_kb(ref)
    metadata = resolve_kb_metadata(ref) or {}
    kind = metadata.get("type")
    if kind == SUBAGENT_KB_TYPE:
        return  # a connected agent, chosen in the same list; it holds no documents
    vault = str(metadata.get("vault_path") or "").strip() if kind == OBSIDIAN_KB_TYPE else ""
    if vault and out.vault is None:
        out.vault = (library_name(ref), vault)
    elif not supports_rag_retrieval(metadata):
        out.leave_out(UNREADABLE, ref)
    else:
        base_dir = str(resource.base_dir)
        provider = resolve_bound_provider(base_dir, resource.name)
        if provider in TOOL_PREFIXES:
            out.paged.append((ref, resource.name, base_dir, provider))
        else:
            out.searched.append(ref)


async def turn_knowledge(
    selected: Iterable[Any], *, registry: ToolLookup | None = None
) -> TurnKnowledge:
    """Look up every chosen library. One that cannot be used never ends the turn.

    Without a *registry* the caller only searches. A library that has to be read
    with tools is then one that it leaves out.
    """
    refs = list(dict.fromkeys(name for item in selected if (name := str(item or "").strip())))
    if not refs:
        return TurnKnowledge(registry=registry)
    found = await asyncio.to_thread(_sort, refs)
    if registry is None:
        for name in [*(ref for ref, *_ in found.paged), *([found.vault[0]] if found.vault else [])]:
            found.leave_out(UNREADABLE, name)
        found.paged, found.vault = [], None
    libraries: list[PagedLibrary] = []
    tools: dict[str, Any] = {}
    instructions: dict[str, str] = {}
    if found.paged:
        from deeptutor.services.rag.pipelines.pageindex.tools import build_sdk_tool_bundle

        for ref, name, base_dir, provider in found.paged:
            try:
                bundle = await build_sdk_tool_bundle(name, base_dir, provider=provider)
            except Exception:
                logger.warning("PageIndex library %s could not be opened", ref, exc_info=True)
                found.leave_out(FAILED, ref)
                continue
            libraries.append(PagedLibrary(library_name(ref), provider, dict(bundle.documents)))
            for tool in bundle.tools:
                tools.setdefault(tool.name, tool)
            if text := bundle.instructions.strip():
                instructions.setdefault(provider, text)
    if tools:
        from deeptutor.runtime.registry.scoped_registry import ScopedToolRegistry

        registry = ScopedToolRegistry(base=registry, overlay=tools.values())
    return TurnKnowledge(
        registry=registry,
        searched=tuple(found.searched),
        paged=tuple(libraries),
        paged_tools=tuple(tools),
        paged_instructions=tuple(instructions.values()),
        vault=found.vault,
        left_out={reason: tuple(names) for reason, names in found.left_out.items()},
    )


__all__ = ["PagedLibrary", "TurnKnowledge", "VAULT_TOOLS", "library_name", "turn_knowledge"]
