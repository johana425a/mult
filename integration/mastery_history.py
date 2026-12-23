"""Isolate topic resources while retaining visible text from this conversation.

The stored conversation, its other branches and explicit references stay intact.
Only automatic context, source inventory and prior-image injection use this view.
"""
from __future__ import annotations

from collections import OrderedDict

# The newest summary of each view. The stored one belongs to the whole chat, so
# without this every answer of a long lesson that began in a chat waited for a
# new one. It is gone after a restart, and then written once more.
_SUMMARIES = OrderedDict()
KEPT_SUMMARIES = 64


class TopicHistory:
    def __init__(self, store, session_id, rows, chat_ids=()):
        self._store = store
        self._session_id = session_id
        self._rows = rows
        self._ids = {row["id"] for row in rows if row.get("id") is not None}
        self._chat_ids = frozenset(chat_ids)
        self._key = str(getattr(store, "db_path", "")), session_id

    def _ids_up_to(self, watermark):
        return {row_id for row_id in self._ids | self._chat_ids if row_id <= watermark}

    def __getattr__(self, name):
        return getattr(self._store, name)

    async def get_messages(self, session_id, *args, **kwargs):
        if session_id == self._session_id and not args and not kwargs:
            return list(self._rows)
        return await self._store.get_messages(session_id, *args, **kwargs)

    async def get_messages_for_context(self, session_id, *args, **kwargs):
        rows = await self._store.get_messages_for_context(session_id, *args, **kwargs)
        if session_id != self._session_id:
            return rows
        result = []
        for row in rows:
            if row.get("id") in self._ids:
                result.append(row)
            elif row.get("id") in self._chat_ids and row.get("role") in {"user", "assistant"}:
                # A model_turn can contain tool arguments, private provider
                # state and resolved cards. Only project the displayed text.
                text = row.get("content")
                if isinstance(text, str) and text.strip():
                    result.append({"id": row["id"], "role": row["role"], "content": text})
        return result

    async def get_session(self, session_id):
        session = await self._store.get_session(session_id)
        if session is None or session_id != self._session_id:
            return session
        # The persisted summary can span multiple topics. It is not a source
        # for this view even when its watermark falls inside this topic.
        summary, watermark, ids = _SUMMARIES.get(self._key, ("", 0, None))
        if ids != self._ids_up_to(watermark):
            summary, watermark = "", 0  # Of another branch or course, or a turn was deleted.
        return {**session, "compressed_summary": summary, "summary_up_to_msg_id": watermark}

    async def update_summary(self, session_id, summary, watermark):
        if session_id != self._session_id:
            await self._store.update_summary(session_id, summary, watermark)
            return
        # A summary over a subset cannot advance the full chat's watermark.
        _SUMMARIES[self._key] = summary, watermark, self._ids_up_to(watermark)
        _SUMMARIES.move_to_end(self._key)
        while len(_SUMMARIES) > KEPT_SUMMARIES:
            _SUMMARIES.popitem(last=False)


def _snapshot(row):
    metadata = row.get("metadata")
    if not isinstance(metadata, dict):
        return {}
    value = metadata.get("request_snapshot") or metadata.get("requestSnapshot")
    return value if isinstance(value, dict) else {}


def _visible_message(row):
    meta = row.get("metadata") or {}
    text = row.get("content")
    return (row.get("id") is not None and isinstance(text, str) and bool(text.strip())
            and isinstance(meta, dict)
            and not any(meta.get(k) for k in ("hidden", "is_hidden", "mastery_answer"))
            and all(status in (None, "", "completed") for status in
                    (meta.get("status"), meta.get("turn_status"), row.get("turn_status"))))


def _settled_reply(answer):
    # SQLite's message preview includes terminal events even for long traces.
    # A linked turn without DONE may still be running. Old unlinked messages
    # can have text but no turn trace at all.
    trace = answer.get("trace") or {}
    completed = False
    for event in answer.get("events") or ():
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        meta = event.get("metadata") or {}
        if not isinstance(meta, dict):
            return False
        if kind in ("cancelled", "interrupted") or (kind == "error" and (
                meta.get("turn_terminal") or meta.get("status") in ("failed", "cancelled", "interrupted"))):
            return False
        if kind == "done":
            if meta.get("status", "completed") != "completed":
                return False
            completed = True
    return completed or (isinstance(trace, dict) and not trace.get("turn_id"))


def _lesson_card(answer):
    for event in answer.get("events") or ():
        if isinstance(event, dict):
            meta = event.get("metadata")
            if not isinstance(meta, dict):
                continue
            for data in (meta, meta.get("tool_metadata")):
                if isinstance(data, dict) and any(data.get(k) for k in (
                        "mastery_question", "mastery_explain", "mastery_grade",
                        "ask_user", "ask_user_resolved")):
                    return True
    return False


def _ordinary_chat_ids(ancestors, path_id, workspace_id):
    """Read only the proven ancestor chain. Never merge two course histories."""
    visible = set()
    answers = []
    for row in reversed(ancestors):
        role = row.get("role")
        if role == "assistant":
            answers.append(row)
            continue
        if role != "user":
            break
        snap = _snapshot(row)
        mode = snap.get("workspaceMode")
        path = snap.get("masteryPathId")
        if ((snap.get("workspaceId") or "") != workspace_id
                or snap.get("workspaceAccess") not in (None, "workspace")
                or (path and path != path_id)):
            break
        lesson = mode == "mastery_path" and path == path_id
        ordinary = mode == "" and snap.get("capability") == "chat"
        if not (lesson or ordinary) or any(
            snap.get(key) for key in (
                "courseId", "readingWorkspaceId", "readingMaterialId", "timedMediaId",
                "consultPartnerId", "partnerDiscussionGroupId", "selectionTutorContext",
            )
        ):
            break
        # Re-entering a lesson may reuse earlier completed dialogue in that
        # same lesson. Cards and grading belong to the active course state.
        if (len(answers) == 1 and _visible_message(row) and _visible_message(answers[0])
                and (ordinary or (workspace_id and snap.get("capability") in ("chat", "mastery_path")
                                  and not _lesson_card(answers[0])))
                and not (snap.get("masteryAnswer") or snap.get("masterySkip"))
                and not row["content"].lstrip().startswith("[Quiz Performance]")
                and _settled_reply(answers[0])):
            visible.update((row["id"], answers[0]["id"]))
        answers.clear()
    return visible


async def topic_history(store, session_id, leaf, path_id):
    """Return an isolated view only if the active branch crosses a topic boundary."""
    from deeptutor.services.session.source_inventory import _load_lineage

    if not path_id:
        return store
    rows = await _load_lineage(store, session_id, leaf)
    if leaf is not None and (not rows or rows[0].get("parent_message_id") is not None):
        # A missing parent, a cycle or a truncated walk cannot prove lineage.
        return TopicHistory(store, session_id, [])
    first = len(rows)
    for index in range(len(rows) - 1, -1, -1):
        row = rows[index]
        if row.get("role") != "user":
            continue
        snapshot = _snapshot(row)
        # Legacy rows without a workspace marker are not positive evidence
        # of a switch. An explicit move out of mastery is a boundary.
        if (snapshot.get("workspaceMode", "mastery_path") != "mastery_path"
                or snapshot.get("masteryPathId", path_id) != path_id):
            ids = set()
            # With no pinned leaf the legacy API can return sibling branches.
            # Keep its old resource boundary and do not import ordinary text.
            if leaf and snapshot.get("workspaceMode") == "":
                session = await store.get_session(session_id)
                prefs = (session or {}).get("preferences") or {}
                if (session and isinstance(prefs, dict)
                        and prefs.get("session_kind") not in (
                            "selection_tutor", "immersive_reading", "immersive_watching")):
                    ids = _ordinary_chat_ids(rows[:first], path_id, prefs.get("workspace_id") or "")
            return TopicHistory(store, session_id, rows[first:], ids)
        first = index
    return store
