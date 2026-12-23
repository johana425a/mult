"""
Notebook API Router
Provides notebook creation, querying, updating, deletion, and record management functions
"""

import asyncio
import json
import logging
from typing import AsyncGenerator, Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel

from deeptutor.agents.notebook import NotebookSummarizeAgent
from deeptutor.services.llm import clean_thinking_tags
from deeptutor.services.llm.patience import while_it_writes
from deeptutor.services.notebook import notebook_manager
from deeptutor.services.notebook.record_text import plain_summary
from deeptutor.services.notebook.service import NotebookCorruptedError

logger = logging.getLogger(__name__)

router = APIRouter()


def _unreadable(exc: NotebookCorruptedError) -> HTTPException:
    """Translate a damaged notebook file into a response the UI can explain.

    409 rather than 500: the request was fine, the stored file is not, and
    the client can act on it (restore a backup, delete the notebook).

    Every endpoint re-raises through this before its generic `except
    Exception`, because that generic clause would otherwise flatten a
    diagnosable "your file is damaged" into an anonymous 500. The contract is
    covered by a test that walks the routes, so a new endpoint that forgets
    it fails CI rather than degrading quietly.
    """
    return HTTPException(
        status_code=409,
        detail={
            "code": "notebook_unreadable",
            "notebook_id": exc.notebook_id,
            "message": str(exc),
        },
    )


# === Request/Response Models ===


class CreateNotebookRequest(BaseModel):
    """Create notebook request"""

    name: str
    description: str = ""
    color: str = "#3B82F6"
    icon: str = "book"


class UpdateNotebookRequest(BaseModel):
    """Update notebook request"""

    name: str | None = None
    description: str | None = None
    color: str | None = None
    icon: str | None = None


class AddRecordRequest(BaseModel):
    """Add record request"""

    notebook_ids: list[str]
    record_type: Literal[
        "solve",
        "question",
        "research",
        "chat",
        "co_writer",
        "tutorbot",
        "reading",
        "video_learning",
        "note",
    ]
    title: str
    summary: str = ""
    user_query: str
    output: str
    metadata: dict = {}
    kb_name: str | None = None


class RemoveRecordRequest(BaseModel):
    """Remove record request"""

    record_id: str


class UpdateRecordRequest(BaseModel):
    """Update an existing notebook record.

    Only the fields the client actually sends are forwarded (see
    ``exclude_unset`` at the call site), which is what keeps ``kb_name``
    from being wiped by a request that merely renames the record.
    """

    title: str | None = None
    summary: str | None = None
    user_query: str | None = None
    output: str | None = None
    metadata: dict | None = None
    kb_name: str | None = None


class MoveRecordRequest(BaseModel):
    """Move or copy a record into another notebook."""

    target_notebook_id: str


# === API Endpoints ===


#: The model's summary is a help for the list. It is given up after this long without a sign of life.
_SUMMARY_TIMEOUT_SECONDS = 90.0
_SUMMARY_CHARS = 1_000
#: The event loop only keeps weak references to its tasks.
_summary_tasks: set[asyncio.Task[str]] = set()


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _save_record(request: AddRecordRequest) -> dict:
    """Store the record at once, listed by the summary at hand.

    DeepSteam: saving used to wait for a model's summary, so without a working
    model, or with the window closed early, the learner's note was not kept.
    """
    summary = clean_thinking_tags(request.summary).strip()
    summary = summary or plain_summary(request.output or request.user_query)
    saved = notebook_manager.add_record(
        notebook_ids=request.notebook_ids,
        record_type=request.record_type,
        title=request.title,
        summary=summary,
        user_query=request.user_query,
        output=request.output,
        metadata=request.metadata,
        kb_name=request.kb_name,
    )
    return {
        # Notebooks that are missing or damaged are skipped without an error.
        "success": bool(saved["added_to_notebooks"]),
        "summary": saved["record"]["summary"],
        "record": saved["record"],
        "added_to_notebooks": saved["added_to_notebooks"],
    }


async def _write_summary(request: AddRecordRequest, saved: dict) -> str:
    """Replace the plain summary of a stored record with the model's."""
    plain = saved["summary"]
    try:
        async with while_it_writes(_SUMMARY_TIMEOUT_SECONDS):
            agent = NotebookSummarizeAgent(language=str(request.metadata.get("ui_language", "en")))
            parts = [
                chunk
                async for chunk in agent.stream_summary(
                    title=request.title,
                    record_type=request.record_type,
                    user_query=request.user_query,
                    output=request.output,
                    metadata=request.metadata,
                )
                if chunk
            ]
        # It is shown as plain text, so a heading or a list would show its marks.
        summary = plain_summary(clean_thinking_tags("".join(parts)), limit=_SUMMARY_CHARS)
        if not summary:
            return plain
        for notebook_id in saved["added_to_notebooks"]:
            stored = notebook_manager.get_record(notebook_id, saved["record"]["id"])
            # The learner may have written another one, or deleted the record.
            if stored and stored.get("summary") == plain:
                notebook_manager.update_record(
                    notebook_id, saved["record"]["id"], summary=summary
                )
        return summary
    except Exception as exc:
        logger.warning("The saved record keeps its plain summary: %s", exc)
        return plain


def _summarize_later(request: AddRecordRequest, saved: dict) -> asyncio.Task[str] | None:
    """Ask for a better summary, unless one was given or nothing was stored."""
    if request.summary.strip() or not saved["added_to_notebooks"]:
        return None
    if request.record_type == "note":
        # The learner's own words need no model to say what they are about.
        return None
    task = asyncio.create_task(_write_summary(request, saved))
    _summary_tasks.add(task)
    task.add_done_callback(_summary_tasks.discard)
    return task


async def _stream_add_record_with_summary(
    request: AddRecordRequest,
) -> AsyncGenerator[str, None]:
    try:
        saved = _save_record(request)
        # From here on the learner may close the window: the record is kept,
        # and the summary is finished without anyone listening.
        task = _summarize_later(request, saved)
        yield _sse({"type": "saved", **saved})
        summary = await asyncio.shield(task) if task else saved["summary"]
        if summary:
            yield _sse({"type": "summary_chunk", "content": summary})
        record = {**saved["record"], "summary": summary}
        yield _sse({"type": "result", **saved, "summary": summary, "record": record})
    except Exception as exc:
        logger.warning("Saving a record failed", exc_info=True)
        yield _sse({"type": "error", "detail": str(exc)})


# NOTE: every literal path below must stay above the `/{notebook_id}` routes.
# FastAPI matches in declaration order, so a literal declared later is shadowed
# by the parameterised route and becomes unreachable.
@router.get("/notebooks/health")
async def health_check():
    """Health check"""
    return {"status": "healthy", "service": "notebook"}


@router.get("/notebooks")
async def list_notebooks():
    """
    Get all notebook list

    Returns:
        Notebook list (includes summary information)
    """
    try:
        notebooks = notebook_manager.list_notebooks()
        return {"notebooks": notebooks, "total": len(notebooks)}
    except NotebookCorruptedError as exc:
        raise _unreadable(exc)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/notebooks/statistics")
async def get_statistics():
    """
    Get notebook statistics

    Returns:
        Statistics information
    """
    try:
        stats = notebook_manager.get_statistics()
        return stats
    except NotebookCorruptedError as exc:
        raise _unreadable(exc)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/notebooks")
async def create_notebook(request: CreateNotebookRequest):
    """
    Create new notebook

    Args:
        request: Create request

    Returns:
        Created notebook information
    """
    try:
        notebook = notebook_manager.create_notebook(
            name=request.name,
            description=request.description,
            color=request.color,
            icon=request.icon,
        )
        return {"success": True, "notebook": notebook}
    except NotebookCorruptedError as exc:
        raise _unreadable(exc)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/notebooks/{notebook_id}")
async def get_notebook(notebook_id: str):
    """
    Get notebook details

    Args:
        notebook_id: Notebook ID

    Returns:
        Notebook details (includes all records)
    """
    try:
        notebook = notebook_manager.get_notebook(notebook_id)
        if not notebook:
            raise HTTPException(status_code=404, detail="Notebook not found")
        return notebook
    except HTTPException:
        raise
    except NotebookCorruptedError as exc:
        raise _unreadable(exc)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/notebooks/{notebook_id}")
async def update_notebook(notebook_id: str, request: UpdateNotebookRequest):
    """
    Update notebook information

    Args:
        notebook_id: Notebook ID
        request: Update request

    Returns:
        Updated notebook information
    """
    try:
        notebook = notebook_manager.update_notebook(
            notebook_id=notebook_id,
            name=request.name,
            description=request.description,
            color=request.color,
            icon=request.icon,
        )
        if not notebook:
            raise HTTPException(status_code=404, detail="Notebook not found")
        return {"success": True, "notebook": notebook}
    except HTTPException:
        raise
    except NotebookCorruptedError as exc:
        raise _unreadable(exc)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/notebooks/{notebook_id}")
async def delete_notebook(notebook_id: str):
    """
    Delete notebook

    Args:
        notebook_id: Notebook ID

    Returns:
        Deletion result
    """
    try:
        success = notebook_manager.delete_notebook(notebook_id)
        if not success:
            raise HTTPException(status_code=404, detail="Notebook not found")
        return {"success": True, "message": "Notebook deleted successfully"}
    except HTTPException:
        raise
    except NotebookCorruptedError as exc:
        raise _unreadable(exc)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/notebooks/actions/add-record")
async def add_record(request: AddRecordRequest):
    """
    Add record to notebook

    Args:
        request: Add record request

    Returns:
        Addition result
    """
    try:
        saved = _save_record(request)
        _summarize_later(request, saved)
        return saved
    except NotebookCorruptedError as exc:
        raise _unreadable(exc)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/notebooks/actions/add-record-with-summary")
async def add_record_with_summary(request: AddRecordRequest):
    """Add record to notebook and stream generated summary."""
    return StreamingResponse(
        _stream_add_record_with_summary(request),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.delete("/notebooks/{notebook_id}/records/{record_id}")
async def remove_record(notebook_id: str, record_id: str):
    """
    Remove record from notebook

    Args:
        notebook_id: Notebook ID
        record_id: Record ID

    Returns:
        Deletion result
    """
    try:
        success = notebook_manager.remove_record(notebook_id, record_id)
        if not success:
            raise HTTPException(status_code=404, detail="Record not found")
        return {"success": True, "message": "Record removed successfully"}
    except HTTPException:
        raise
    except NotebookCorruptedError as exc:
        raise _unreadable(exc)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/notebooks/{notebook_id}/records/{record_id}")
async def update_record(notebook_id: str, record_id: str, request: UpdateRecordRequest):
    """Update an existing notebook record in place."""
    try:
        # Forward only what the client actually sent. Passing every field
        # unconditionally would hand `kb_name=None` to the service on every
        # request and clear the record's knowledge-base link as a side effect
        # of renaming it; the service's sentinel default only works if an
        # omitted field never reaches it.
        changes = request.model_dump(exclude_unset=True)
        if not changes:
            raise HTTPException(status_code=400, detail="No fields to update")
        updated = notebook_manager.update_record(
            notebook_id=notebook_id,
            record_id=record_id,
            **changes,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Record not found")
        return {"success": True, "record": updated}
    except HTTPException:
        raise
    except NotebookCorruptedError as exc:
        raise _unreadable(exc)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/notebooks/{notebook_id}/records/{record_id}/actions/copy")
async def copy_record(notebook_id: str, record_id: str, request: MoveRecordRequest):
    """Duplicate a record into another notebook under a fresh id."""
    try:
        copied = notebook_manager.copy_record(notebook_id, record_id, request.target_notebook_id)
        if not copied:
            raise HTTPException(status_code=404, detail="Record or target notebook not found")
        return {"success": True, "record": copied}
    except HTTPException:
        raise
    except NotebookCorruptedError as exc:
        raise _unreadable(exc)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/notebooks/{notebook_id}/records/{record_id}/actions/move")
async def move_record(notebook_id: str, record_id: str, request: MoveRecordRequest):
    """Move a record from this notebook into another one."""
    try:
        moved = notebook_manager.move_record(notebook_id, record_id, request.target_notebook_id)
        if not moved:
            raise HTTPException(status_code=404, detail="Record or target notebook not found")
        return {"success": True, "record": moved}
    except HTTPException:
        raise
    except NotebookCorruptedError as exc:
        raise _unreadable(exc)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/notebooks/{notebook_id}/export", response_class=PlainTextResponse)
async def export_notebook(notebook_id: str):
    """Render the whole notebook as a single Markdown document."""
    try:
        markdown = notebook_manager.export_markdown(notebook_id)
        if markdown is None:
            raise HTTPException(status_code=404, detail="Notebook not found")
        return PlainTextResponse(
            markdown,
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{notebook_id}.md"'},
        )
    except HTTPException:
        raise
    except NotebookCorruptedError as exc:
        raise _unreadable(exc)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
