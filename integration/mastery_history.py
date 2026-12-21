"""Limit implicit replay to the current run of a mastery topic.

The stored conversation, its other branches and explicit references stay intact.
Only automatic context, source inventory and prior-image injection use this view.
"""
from __future__ import annotations


class TopicHistory:
    def __init__(self, store, session_id, rows):
        self._store = store
        self._session_id = session_id
        self._rows = rows
        self._ids = {row["id"] for row in rows if row.get("id") is not None}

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
        return [row for row in rows if row.get("id") in self._ids]

    async def get_session(self, session_id):
        session = await self._store.get_session(session_id)
        if session is None or session_id != self._session_id:
            return session
        # The persisted summary can span multiple topics. It is not a source
        # for this view even when its watermark falls inside this topic.
        return {**session, "compressed_summary": "", "summary_up_to_msg_id": 0}

    async def update_summary(self, session_id, summary, watermark):
        # A summary over a subset cannot advance the full chat's watermark.
        if session_id != self._session_id:
            await self._store.update_summary(session_id, summary, watermark)


async def topic_history(store, session_id, leaf, path_id):
    """Return an isolated view only if the active branch crosses a topic boundary."""
    from deeptutor.services.session.source_inventory import _load_lineage

    if not path_id:
        return store
    rows = await _load_lineage(store, session_id, leaf)
    first = len(rows)
    for index in range(len(rows) - 1, -1, -1):
        row = rows[index]
        if row.get("role") != "user":
            continue
        metadata = row.get("metadata")
        # Match the two metadata spellings accepted by native regeneration.
        snapshot = None
        if isinstance(metadata, dict):
            snapshot = metadata.get("request_snapshot") or metadata.get("requestSnapshot")
        if not isinstance(snapshot, dict):
            snapshot = {}
        # Legacy rows without a workspace marker are not positive evidence
        # of a switch. An explicit move out of mastery is a boundary.
        if (snapshot.get("workspaceMode", "mastery_path") != "mastery_path"
                or snapshot.get("masteryPathId", path_id) != path_id):
            return TopicHistory(store, session_id, rows[first:])
        first = index
    return store
