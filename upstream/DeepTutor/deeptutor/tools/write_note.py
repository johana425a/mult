"""Create or edit a single notebook record from the chat agent.

DeepSteam: the target may be named the way the learner names it, and a learner
without a notebook gets one with the first note. A transcript holds exchanges
that are finished; it used to end with the request to save and "(assistant
response in progress)", and with one turn it held nothing else.

Replaces the older ``save_to_notebook`` tool. Two modes:

* **append**: create a NEW record in the target notebook. The body is
  either an auto-rendered transcript (when ``content`` is empty — the
  default; mirrors a human clicking 'Save to notebook' on the recent
  chat) or an agent-authored markdown body (when ``content`` is
  provided — for the 'write a summary into the notebook' use case).
* **edit**: update an EXISTING record's title and/or body and/or
  summary. The agent must know the ``record_id`` (typically obtained
  via the ``list_notebook`` tool).

The append mode preserves the actual conversation by default; the
agent does not author the body unless it explicitly chooses to. This
matches the user's expectation that the saved record reflect what was
actually said, not a summary the LLM invented.

Dependency-injected for tests (``notebook_manager``,
``conversation_history``, ``current_user_message``); the chat pipeline
wires in the live values via ``_augment_tool_kwargs``.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import Any, Iterable

logger = logging.getLogger(__name__)

# Length sanity caps. Generous because the tool now legitimately needs
# to support saving arbitrarily long transcripts (the user requested
# "保存任意长度的对话记录"). The 200k cap below corresponds to roughly
# 50k tokens of conversation — well beyond any reasonable single chat
# session — and still leaves headroom in the notebook UI.
MAX_TITLE_CHARS = 200
MAX_NOTE_CHARS = 4_000
MAX_CONTENT_CHARS = 200_000
# Append-mode ``turns_to_include`` accepts integers 1..N OR the
# literal string "all" to capture every turn currently in scope. Tests
# pin the default to 3 (= a sensible "couple of recent turns" slice).
DEFAULT_TURNS_TO_INCLUDE = 3
ALL_TURNS_SENTINEL = "all"

VALID_MODES = ("append", "edit")

MAX_NOTEBOOK_NAME_CHARS = 80
MAX_QUERY_CHARS = 2_000
_WORDS = {
    "en": {"notebook": "My notes", "user": "User", "assistant": "Assistant", "note": "Note"},
    "zh": {"notebook": "我的笔记", "user": "提问", "assistant": "回答", "note": "备注"},
}


@dataclass(frozen=True)
class WriteOutcome:
    """Result of a single ``write_note`` invocation."""

    ok: bool
    mode: str = ""
    record_id: str = ""
    notebook_id: str = ""
    notebook_name: str = ""
    error: str = ""
    created_notebook: bool = False


def write_note(
    *,
    mode: str,
    notebook_id: str = "",
    new_notebook: str = "",
    record_id: str = "",
    title: str = "",
    content: str = "",
    turns_to_include: Any = DEFAULT_TURNS_TO_INCLUDE,
    note: str = "",
    conversation_history: Iterable[dict[str, Any]] | None = None,
    current_user_message: str = "",
    language: str = "en",
    notebook_manager: Any = None,
) -> WriteOutcome:
    """Dispatch on ``mode`` and forward to the append / edit helpers.

    Errors are returned as ``WriteOutcome(ok=False, error=...)`` rather
    than raising — the chat loop converts the result back into an
    LLM-visible tool result.
    """
    cleaned_mode = (mode or "").strip().lower()
    if cleaned_mode not in VALID_MODES:
        return WriteOutcome(
            ok=False,
            error=(
                f"Unknown mode {mode!r}. Use one of: "
                + ", ".join(repr(m) for m in VALID_MODES)
                + "."
            ),
        )

    manager = notebook_manager
    if manager is None:
        from deeptutor.services.notebook import get_notebook_manager

        manager = get_notebook_manager()
    words = _WORDS["zh" if str(language or "").lower().startswith("zh") else "en"]
    asked = _asked(current_user_message)

    if cleaned_mode == "append":
        # Nothing may be created for a call that has nothing to save.
        prepared = _prepare_append(
            title=title,
            content=content,
            turns_to_include=turns_to_include,
            note=note,
            conversation_history=list(conversation_history or []),
            asked=asked,
            words=words,
        )
        if isinstance(prepared, str):
            return WriteOutcome(ok=False, mode="append", error=prepared)
        target, created, error = _target_of_append(
            manager, notebook_id, new_notebook, words["notebook"]
        )
        if target is None:
            return WriteOutcome(ok=False, mode="append", error=error)
        return _do_append(
            manager=manager,
            notebook_id=str(target["id"]),
            notebook_name=_name_of(target),
            created=created,
            prepared=prepared,
        )

    target, error = _target_of_edit(manager, notebook_id, record_id)
    if target is None:
        return WriteOutcome(ok=False, mode="edit", error=error)
    return _do_edit(
        manager=manager,
        notebook_id=str(target["id"]),
        notebook_name=_name_of(target),
        record_id=record_id,
        title=title,
        content=content,
        note=note,
    )


# ---------------------------------------------------------------------------
# Which notebook
# ---------------------------------------------------------------------------


def _name_of(notebook: dict[str, Any]) -> str:
    return str(notebook.get("name") or notebook.get("title") or notebook.get("id"))


def _plain(text: str) -> str:
    return " ".join(str(text or "").split()).strip("`'\"“”「」『』《》").casefold()


def _notebooks(manager: Any) -> list[dict[str, Any]]:
    rows = manager.list_notebooks()
    return [row for row in rows if row.get("id")] if isinstance(rows, list) else []


def _find(notebooks: list[dict[str, Any]], wanted: str) -> dict[str, Any] | None:
    """By id, or by the name the learner and the model use for it."""
    key = _plain(wanted)
    return next((row for row in notebooks if str(row["id"]) == wanted.strip()), None) or next(
        (row for row in notebooks if _plain(_name_of(row)) == key), None
    )


def _listed(notebooks: list[dict[str, Any]]) -> str:
    return ", ".join(f"`{row['id']}` ({_name_of(row)})" for row in notebooks[:30]) or "(none)"


def _target_of_append(
    manager: Any, wanted: str, new_name: str, default_name: str
) -> tuple[dict[str, Any] | None, bool, str]:
    notebooks = _notebooks(manager)
    usable = [row for row in notebooks if not row.get("unreadable")]
    wanted, new_name = (wanted or "").strip(), " ".join((new_name or "").split())
    if new_name:
        found = _find(usable, new_name)
        if found is not None:
            return found, False, ""
    elif wanted:
        found = _find(notebooks, wanted)
        if found is not None:
            return found, False, ""
        return (
            None,
            False,
            f"Unknown notebook_id {wanted!r}. Valid ids: {_listed(notebooks)}. To put the record "
            "into a notebook that does not exist yet, pass its name as `new_notebook`.",
        )
    elif len(usable) == 1:
        return usable[0], False, ""
    elif usable:
        return (
            None,
            False,
            "The user has several notebooks: "
            f"{_listed(usable)}. Pass the notebook_id that fits what the user said; ask the user "
            "when none clearly does.",
        )
    try:
        name = new_name[:MAX_NOTEBOOK_NAME_CHARS] or default_name
        return manager.create_notebook(name=name), True, ""
    except Exception as exc:
        logger.warning("write_note(append): create_notebook failed", exc_info=True)
        return None, False, f"Save failed: no notebook could be created: {exc}"


def _target_of_edit(
    manager: Any, wanted: str, record_id: str
) -> tuple[dict[str, Any] | None, str]:
    notebooks = _notebooks(manager)
    if (wanted or "").strip():
        found = _find(notebooks, wanted)
        if found is not None:
            return found, ""
        return None, f"Unknown notebook_id {wanted!r}. Valid ids: {_listed(notebooks)}."
    if not notebooks:
        return None, "No notebooks are available for this user."
    for row in notebooks:
        try:
            if manager.get_record(str(row["id"]), (record_id or "").strip()) is not None:
                return row, ""
        except Exception:
            logger.debug("write_note(edit): notebook %s is unreadable", row["id"])
    return None, (
        f"Record {record_id!r} not found in any notebook. Call `list_notebook` to discover "
        "valid notebook ids and record ids."
    )


# ---------------------------------------------------------------------------
# Append mode
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Prepared:
    title: str
    body: str
    summary: str
    user_query: str
    metadata: dict[str, Any]


def _prepare_append(
    *,
    title: str,
    content: str,
    turns_to_include: Any,
    note: str,
    conversation_history: list[dict[str, Any]],
    asked: str,
    words: dict[str, str],
) -> _Prepared | str:
    """The record to store, or what the model has to send first."""
    cleaned_title = (title or "").strip()
    if not cleaned_title:
        return "title must not be empty in append mode."
    if len(cleaned_title) > MAX_TITLE_CHARS:
        cleaned_title = cleaned_title[:MAX_TITLE_CHARS].rstrip() + "…"
    cleaned_note = (note or "").strip()
    if len(cleaned_note) > MAX_NOTE_CHARS:
        cleaned_note = cleaned_note[:MAX_NOTE_CHARS].rstrip() + "…"

    explicit_content = (content or "").strip()
    query = asked
    # Agent-authored body: trust it. This is for the "save a summary into the
    # notebook" use case.
    body = explicit_content
    if not explicit_content:
        # Default: render the real conversation. Agent does not author.
        exchanges = _finished_exchanges(conversation_history, _coerce_turns(turns_to_include))
        if not exchanges:
            return (
                "Nothing to save: this conversation has no finished answer before this "
                "message, and what you are writing now is not part of the transcript. Pass "
                "the text of the note as `content`."
            )
        body = _format_transcript(exchanges, words)
        query = next((question for question, _ in exchanges if question), asked)

    text = "\n\n---\n\n".join([f"**{words['note']}:** {cleaned_note}", body] if cleaned_note else [body])
    if len(text) > MAX_CONTENT_CHARS:
        text = text[:MAX_CONTENT_CHARS].rstrip() + "\n…[truncated]"

    from deeptutor.services.notebook.record_text import plain_summary

    return _Prepared(
        title=cleaned_title,
        body=text,
        summary=cleaned_note or plain_summary(body),
        user_query=query[:MAX_QUERY_CHARS],
        metadata={
            "source": "write_note_tool",
            "mode": "append",
            "note_provided": bool(cleaned_note),
            "explicit_content": bool(explicit_content),
        },
    )


def _do_append(
    *,
    manager: Any,
    notebook_id: str,
    notebook_name: str,
    created: bool,
    prepared: _Prepared,
) -> WriteOutcome:
    from deeptutor.services.notebook.service import RecordType

    try:
        outcome = manager.add_record(
            notebook_ids=[notebook_id],
            record_type=RecordType.CHAT,
            title=prepared.title,
            user_query=prepared.user_query,
            output=prepared.body,
            summary=prepared.summary,
            metadata=prepared.metadata,
        )
    except Exception as exc:
        logger.warning("write_note(append): add_record failed", exc_info=True)
        return WriteOutcome(
            ok=False,
            mode="append",
            notebook_id=notebook_id,
            notebook_name=notebook_name,
            error=f"Save failed: {exc}",
        )

    record = (outcome or {}).get("record") if isinstance(outcome, dict) else None
    record_id = str((record or {}).get("id") or "")
    if not record_id:
        return WriteOutcome(
            ok=False,
            mode="append",
            notebook_id=notebook_id,
            notebook_name=notebook_name,
            error="Notebook service did not return a record id.",
        )
    # A record id comes back even when no notebook accepted the write — the
    # service skips notebooks that are missing or damaged. Reporting success
    # off the id alone would tell the model it saved something it did not.
    added_to = (outcome or {}).get("added_to_notebooks") or []
    if notebook_id not in added_to:
        return WriteOutcome(
            ok=False,
            mode="append",
            notebook_id=notebook_id,
            notebook_name=notebook_name,
            error=(
                f"Notebook {notebook_name!r} did not accept the record. "
                "Its file may be missing or damaged."
            ),
        )
    return WriteOutcome(
        ok=True,
        mode="append",
        record_id=record_id,
        notebook_id=notebook_id,
        notebook_name=notebook_name,
        created_notebook=created,
    )


def _coerce_turns(raw: Any) -> int | None:
    """Return a positive integer or ``None`` meaning 'all turns'."""
    if isinstance(raw, str) and raw.strip().lower() == ALL_TURNS_SENTINEL:
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_TURNS_TO_INCLUDE
    return max(1, value)


# ---------------------------------------------------------------------------
# Edit mode
# ---------------------------------------------------------------------------


def _do_edit(
    *,
    manager: Any,
    notebook_id: str,
    notebook_name: str,
    record_id: str,
    title: str,
    content: str,
    note: str,
) -> WriteOutcome:
    rid = (record_id or "").strip()
    if not rid:
        return WriteOutcome(
            ok=False,
            mode="edit",
            notebook_id=notebook_id,
            notebook_name=notebook_name,
            error="record_id is required in edit mode.",
        )

    try:
        existing = manager.get_record(notebook_id, rid) if hasattr(manager, "get_record") else None
    except Exception as exc:
        # A damaged notebook file raises here. Report it as a tool result the
        # model can act on rather than letting it escape into the agent loop.
        logger.warning("write_note(edit): could not read notebook", exc_info=True)
        return WriteOutcome(
            ok=False,
            mode="edit",
            notebook_id=notebook_id,
            notebook_name=notebook_name,
            error=f"Could not read notebook {notebook_name!r}: {exc}",
        )
    if existing is None:
        return WriteOutcome(
            ok=False,
            mode="edit",
            notebook_id=notebook_id,
            notebook_name=notebook_name,
            error=(
                f"Record {rid!r} not found in notebook {notebook_id!r}. "
                "Call `list_notebook` with this notebook_id first to "
                "discover valid record ids."
            ),
        )

    cleaned_title = (title or "").strip()
    if cleaned_title and len(cleaned_title) > MAX_TITLE_CHARS:
        cleaned_title = cleaned_title[:MAX_TITLE_CHARS].rstrip() + "…"
    cleaned_content = (content or "").strip()
    if cleaned_content and len(cleaned_content) > MAX_CONTENT_CHARS:
        cleaned_content = cleaned_content[:MAX_CONTENT_CHARS].rstrip() + "\n…[truncated]"
    cleaned_note = (note or "").strip()
    if cleaned_note and len(cleaned_note) > MAX_NOTE_CHARS:
        cleaned_note = cleaned_note[:MAX_NOTE_CHARS].rstrip() + "…"

    if not (cleaned_title or cleaned_content or cleaned_note):
        return WriteOutcome(
            ok=False,
            mode="edit",
            notebook_id=notebook_id,
            notebook_name=notebook_name,
            error=("edit mode requires at least one of `title`, `content`, or `note` to change."),
        )

    update_kwargs: dict[str, Any] = {}
    if cleaned_title:
        update_kwargs["title"] = cleaned_title
    if cleaned_content:
        update_kwargs["output"] = cleaned_content
    if cleaned_note or cleaned_content:
        from deeptutor.services.notebook.record_text import plain_summary

        # The old summary would go on describing the text that was replaced.
        update_kwargs["summary"] = cleaned_note or plain_summary(cleaned_content)

    try:
        updated = manager.update_record(notebook_id, rid, **update_kwargs)
    except Exception as exc:
        logger.warning("write_note(edit): update_record failed", exc_info=True)
        return WriteOutcome(
            ok=False,
            mode="edit",
            notebook_id=notebook_id,
            notebook_name=notebook_name,
            error=f"Edit failed: {exc}",
        )
    if updated is None:
        return WriteOutcome(
            ok=False,
            mode="edit",
            notebook_id=notebook_id,
            notebook_name=notebook_name,
            error="Notebook service rejected the update (record vanished?).",
        )

    return WriteOutcome(
        ok=True,
        mode="edit",
        record_id=rid,
        notebook_id=notebook_id,
        notebook_name=notebook_name,
    )


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _asked(current_user_message: str) -> str:
    """The learner's own words, without the context the turn put around them."""
    return str(current_user_message or "").rpartition("[User Question]\n")[2].strip()


async def whole_conversation(session_id: str, leaf_message_id: int | None) -> list[dict[str, Any]]:
    """The conversation as it was stored.

    What the model is given of a long conversation begins with a summary, so
    "save this whole conversation" kept only the last part of it.
    """
    from deeptutor.services.session import get_session_store
    from deeptutor.services.session.context_builder import expand_message_context

    rows = await get_session_store().get_messages_for_context(
        session_id, leaf_message_id=leaf_message_id
    )
    return [part for row in rows for part in expand_message_context(row)]


def _finished_exchanges(
    conversation_history: list[dict[str, Any]], turns: int | None
) -> list[tuple[str, str]]:
    """The last *turns* questions that have an answer; all of them for ``None``.

    The message this tool is called from has none yet. It is the request to
    save, or its answer is what the model has to pass as ``content``.
    """
    pairs: list[tuple[str, str]] = []
    question = ""
    for entry in conversation_history:
        role = str(entry.get("role") or "").strip().lower()
        text = _coerce_text(entry.get("content"))
        if not text:
            continue
        if role == "user":
            question = f"{question}\n\n{text}" if question else text
        elif role == "assistant":
            pairs.append((question, text))
            question = ""
    return pairs if turns is None else pairs[-turns:]


def _format_transcript(exchanges: list[tuple[str, str]], words: dict[str, str]) -> str:
    blocks: list[str] = []
    for question, answer in exchanges:
        if question:
            blocks.append(f"### {words['user']}\n\n{question}")
        blocks.append(f"### {words['assistant']}\n\n{answer}")
    return "\n\n---\n\n".join(blocks)


def _coerce_text(content: Any) -> str:
    if isinstance(content, list):
        return "\n".join(
            str(part.get("text") or "")
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        ).strip()
    return str(content or "").strip()


__all__ = [
    "ALL_TURNS_SENTINEL",
    "DEFAULT_TURNS_TO_INCLUDE",
    "MAX_CONTENT_CHARS",
    "MAX_NOTE_CHARS",
    "MAX_TITLE_CHARS",
    "VALID_MODES",
    "WriteOutcome",
    "whole_conversation",
    "write_note",
]
