"""Shared plumbing for capability ``run()`` endpoints.

Capabilities all converge on the same final emission:

    await stream.result({"response": ..., ...}, source="<cap>")

Each result includes the task-local LLM usage snapshot when available. The
legacy cost_summary remains for CLI/SDK consumers; the Web footer uses token,
cache and timing measurements from usage_summary.

"""

from __future__ import annotations

from typing import Any

from deeptutor.core.trace import build_trace_metadata, new_call_id
from deeptutor.runtime.agentic.usage import UsageTracker
from deeptutor.runtime.stream_bus import StreamBus


async def emit_capability_result(
    stream: StreamBus,
    payload: dict[str, Any],
    *,
    source: str,
    usage: UsageTracker | None = None,
) -> None:
    """Emit the final capability result, attaching cost_summary if available.

    ``payload`` is mutated in place: when ``usage`` has at least one
    recorded call, its ``summary()`` is merged into
    ``payload["metadata"]["cost_summary"]``. Any pre-existing
    ``payload["metadata"]`` dict is preserved.
    """
    if usage is not None:
        cs = usage.summary()
        if cs:
            meta = payload.get("metadata")
            if not isinstance(meta, dict):
                meta = {}
                payload["metadata"] = meta
            meta["cost_summary"] = cs
    from deeptutor.services.llm.metrics import current_usage

    collector = current_usage.get()
    if collector is not None and (summary := collector.summary()):
        payload.setdefault("metadata", {})["usage_summary"] = summary
    await stream.result(payload, source=source)


async def emit_plain_reply(
    stream: StreamBus,
    text: str,
    *,
    source: str,
    stage: str = "",
    details: dict[str, Any] | None = None,
) -> None:
    """End a turn with one ordinary answer, written in one piece.

    The answer has to be streamed as well: a turn that only sends a result is
    saved without a word, and the next question knows nothing of it.

    Also for a request that cannot start because something is missing: the
    learner reads what to do about it. Raised as an error, the same sentence
    became "internal error" and the turn was repeated by itself.
    """
    call_id = new_call_id(f"{source}-reply")
    await stream.content(
        text,
        source=source,
        stage=stage,
        metadata=build_trace_metadata(
            call_id=call_id,
            phase=stage,
            label="",
            call_kind="llm_final_response",
            trace_id=call_id,
            trace_role="response",
            trace_group="stage",
        ),
    )
    await emit_capability_result(stream, {"response": text, **(details or {})}, source=source)


__all__ = ["emit_capability_result", "emit_plain_reply"]
