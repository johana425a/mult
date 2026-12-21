"""DeepSteam delegates through its existing authenticated, durable Harness Host."""
from __future__ import annotations
from pathlib import Path
from uuid import uuid4
from deeptutor.services.subagent.base import OnEvent, SubagentBackend
from deeptutor.services.subagent.config import BackendConfig
from deeptutor.services.subagent.types import (
    EVENT_TEXT, EVENT_TOOL, EVENT_TOOL_RESULT, ConsultResult, DetectResult, SubagentEvent,
)


class DeepSeekHarnessBackend(SubagentBackend):
    kind = "deepseek_harness"
    display_name = "DeepSeek Harness"
    cli_command = ""
    local_cli = False
    detectable = True

    async def detect(self) -> DetectResult:
        from integration.harness_execution import ExecutionClient
        try:
            await ExecutionClient().transport.host("GET", "/workspace-dependencies", timeout=5)
            ok = True
        except Exception:
            ok = False
        return DetectResult(kind=self.kind, display_name=self.display_name, available=ok,
            version="DeepSteam shared Host" if ok else "",
            detail="" if ok else "The shared Harness Host is unavailable. Start DeepSteam and retry.")

    async def consult(
        self,
        question: str,
        *,
        on_event: OnEvent,
        cwd: str | None = None,
        session_id: str | None = None,
        config: BackendConfig | None = None,
        images: list[str] | None = None,
        partner_id: str | None = None,  # noqa: ARG002 — partner-only
        workspace_id: str | None = None,
        request_id: str | None = None,
    ) -> ConsultResult:
        from integration.harness_execution import execute_native_task, stable_task_key
        from deeptutor.services.workspace import get_content_workspace_service
        from deeptutor.services.workspace.context import current_workspace_id

        if config is not None and not config.enabled:
            return ConsultResult(success=False, error="DeepSeek Harness is disabled in agent settings.")
        service = get_content_workspace_service()
        # DeepSteam: use the admitted workspace, including its registered
        # general workspace. The legacy current_binding may be a different
        # folder or an id the Host cannot admit at all.
        selected = workspace_id or current_workspace_id()
        if cwd:
            wanted = Path(cwd).resolve()
            selected = next((
                row["workspace_id"] for row in service.list_workspaces()
                if row.get("kind") in {"workspace", "general"} and not row.get("archived")
                and row.get("path") and Path(row["path"]).resolve() == wanted
            ), None)
            if not selected:
                return ConsultResult(success=False, error="Select a registered workspace for this task first.")
        binding = service.validate_chat_binding(selected) if selected else service.general_binding()
        prompt = question
        if config and config.system_prompt.strip():
            prompt = config.system_prompt.strip() + '\n\n' + prompt
        if images:
            prompt += '\n\nUser-selected image files:\n' + '\n'.join(images)
        event_count = 0

        async def event(value):
            nonlocal event_count
            kind = {'assistant/message': EVENT_TEXT, 'tool/call': EVENT_TOOL, 'tool/result': EVENT_TOOL_RESULT}.get(value.get('type'))
            if kind:
                event_count += 1
                await on_event(SubagentEvent(kind=kind, text=value.get('text') or value.get('tool_name') or '', raw=value))

        # A fresh sidebar submission has no turn id. Allocate one admission
        # key per submission, reused by every transport retry. Identical
        # questions in independent chats must never share a task/session.
        continuation = session_id if session_id and session_id.startswith("task-") else None
        task = await execute_native_task(
            prompt, workspace_id=binding.workspace_id, source="subagent",
            task_key=stable_task_key(binding.workspace_id, request_id or uuid4().hex, prompt),
            on_event=event, continuation_task_id=continuation,
        )
        status = task["status"]
        if status == "completed":
            return ConsultResult(session_id=task["id"], final_text=task.get("result") or "",
                                 event_count=event_count)
        # Never replace a usable resume pointer with a task that failed
        # admission, or has not yet reached a terminal state.
        error = task.get("error")
        detail = error.get("message") if isinstance(error, dict) else None
        if status == "awaiting_input":
            session = task.get("session_id") or task["id"]
            detail = f"DeepSeek Harness is waiting for an answer in session {session}."
        return ConsultResult(
            success=False, event_count=event_count,
            error=detail or f"DeepSeek Harness task {status}.",
        )
