"""Practice workflow. Every operation resolves the current user's scoped store."""

from __future__ import annotations

import asyncio
import csv
import io
import time
from typing import Literal
import zipfile

from defusedxml.ElementTree import ParseError
from fastapi import APIRouter, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field

from deeptutor.services.practice.answers import check_answer
from deeptutor.services.practice.importing import MAX_BYTES, preview
from deeptutor.services.practice.scheduler import Rating, day_bounds
from deeptutor.services.practice.storage import PracticeStore, ReviewConflict
from deeptutor.services.session import get_sqlite_session_store

from .question_notebook import NotebookEntryItem, _course_session_ids

router = APIRouter()


class PracticeSummary(BaseModel):
    total: int
    mistakes: int
    due: int
    overdue: int
    #: Marked resolved, or withdrawn by the tutor: in the bank, in no review.
    paused: int = 0
    reviewed_today: int
    next_due_at: float | None
    day_end: float
    timezone: str
    unavailable_workspaces: list[str] = Field(default_factory=list)


class PracticeQuestion(BaseModel):
    entry: NotebookEntryItem
    state: dict
    content_workspace_id: str = ""
    content_workspace_name: str = ""


class PracticeCounts(BaseModel):
    questions: int
    mistakes: int
    reviews: int


class PracticeDailyCounts(PracticeCounts):
    date: str


class PracticeSourceCounts(PracticeCounts):
    source: str


class PracticeAnalytics(BaseModel):
    timezone: str
    days: int
    start_date: str
    end_date: str
    updated_at: float
    daily: list[PracticeDailyCounts]
    sources: list[PracticeSourceCounts]
    totals: PracticeCounts


class AnswerRequest(BaseModel):
    answer: str = Field(default="", max_length=20000)


class ReviewRequest(AnswerRequest):
    self_report: bool = False
    request_id: str = Field(min_length=16, max_length=100, pattern=r"^[a-zA-Z0-9_-]+$")
    version: int = Field(ge=0)
    rating: Rating


class CommitRequest(BaseModel):
    token: str = Field(min_length=32, max_length=32, pattern=r"^[a-f0-9]+$")


def _validate_timezone(timezone: str) -> tuple[float, float]:
    try:
        return day_bounds(timezone, time.time())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


async def _entry(entry_id: int) -> dict:
    store = get_sqlite_session_store()
    if not await asyncio.to_thread(PracticeStore(store.db_path).is_visible, entry_id):
        raise HTTPException(404, "Question not found")
    entry = await store.get_notebook_entry(entry_id)
    if entry is None:
        raise HTTPException(404, "Question not found")
    return entry


@router.get("/summary", response_model=PracticeSummary)
async def summary(timezone: str = "UTC", course_id: str = "", all_workspaces: bool = False):
    if all_workspaces and not course_id:
        from deeptutor.services.workspace.navigation import read_workspace_indexes

        _, end = _validate_timezone(timezone)

        async def read():
            return [await summary(timezone, course_id)]

        rows, unavailable = await read_workspace_indexes(read)
        return {
            **{
                key: sum(row[key] for row in rows)
                for key in ("total", "mistakes", "due", "overdue", "paused", "reviewed_today")
            },
            "next_due_at": min(
                (row["next_due_at"] for row in rows if row["next_due_at"]), default=None
            ),
            "day_end": end,
            "timezone": timezone,
            "unavailable_workspaces": unavailable,
        }

    store = get_sqlite_session_store()
    sessions = await _course_session_ids(store, course_id)
    try:
        return await asyncio.to_thread(PracticeStore(store.db_path).overview, timezone, sessions)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/queue", response_model=list[PracticeQuestion])
async def queue(
    timezone: str = "UTC",
    course_id: str = "",
    category_id: int | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    all_workspaces: bool = False,
):
    if all_workspaces and not course_id:
        from deeptutor.services.workspace.navigation import read_workspace_indexes

        _validate_timezone(timezone)

        async def read():
            return await queue(timezone, course_id, category_id, limit)

        rows, _ = await read_workspace_indexes(read)
        rows.sort(
            key=lambda row: (
                row["state"].get("due_at") or row["entry"].get("created_at", 0),
                row["content_workspace_id"],
                row["entry"]["id"],
            )
        )
        return rows[:limit]

    store = get_sqlite_session_store()
    practice = PracticeStore(store.db_path)
    sessions = await _course_session_ids(store, course_id)
    try:
        ids = await asyncio.to_thread(practice.queue, timezone, sessions, category_id, limit)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    from deeptutor.services.workspace.context import current_workspace_id

    questions = []
    for entry_id in ids:
        entry = await store.get_notebook_entry(entry_id)
        if entry:
            questions.append(
                {
                    "entry": entry,
                    "state": await asyncio.to_thread(practice.state, entry_id),
                    "content_workspace_id": current_workspace_id(),
                }
            )
    return questions


@router.get("/analytics", response_model=PracticeAnalytics)
async def practice_analytics(
    timezone: str = "UTC", days: int = 30, course_id: str = "", all_workspaces: bool = False
):
    _validate_timezone(timezone)
    if days not in {7, 30, 90}:
        raise HTTPException(422, "Days must be 7, 30, or 90")
    if all_workspaces and not course_id:
        from deeptutor.services.workspace.navigation import read_workspace_indexes

        async def read():
            return [await practice_analytics(timezone, days, course_id)]

        rows, _ = await read_workspace_indexes(read)
        if not rows:
            return await practice_analytics(timezone, days, course_id)
        result = dict(rows[0])
        for bucket, identity in (("daily", "date"), ("sources", "source")):
            combined = {}
            for row in rows:
                for item in row[bucket]:
                    target = combined.setdefault(
                        item[identity],
                        {identity: item[identity], "questions": 0, "mistakes": 0, "reviews": 0},
                    )
                    for metric in ("questions", "mistakes", "reviews"):
                        target[metric] += item[metric]
            result[bucket] = list(combined.values())
        result["totals"] = {
            metric: sum(row["totals"][metric] for row in rows)
            for metric in ("questions", "mistakes", "reviews")
        }
        return result

    store = get_sqlite_session_store()
    sessions = await _course_session_ids(store, course_id)
    try:
        return await asyncio.to_thread(
            PracticeStore(store.db_path).analytics, timezone, days, sessions
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/questions/{entry_id}", response_model=PracticeQuestion)
async def practice_question(entry_id: int):
    entry = await _entry(entry_id)
    state = await asyncio.to_thread(
        PracticeStore(get_sqlite_session_store().db_path).state, entry_id
    )
    return {"entry": entry, "state": state}


@router.post("/questions/{entry_id}/check")
async def check(entry_id: int, payload: AnswerRequest):
    entry = await _entry(entry_id)
    return {"correct": check_answer(entry, payload.answer)}


@router.post("/questions/{entry_id}/review")
async def review(entry_id: int, payload: ReviewRequest):
    try:
        return await asyncio.to_thread(
            PracticeStore(get_sqlite_session_store().db_path).review,
            entry_id,
            payload.request_id,
            payload.version,
            payload.rating,
            payload.answer,
            self_report=payload.self_report,
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ReviewConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


_TEMPLATES = {
    "en": [
        ["question", "question_type", "A", "B", "C", "D",
         "correct_answer", "explanation", "tags", "user_answer"],
        ["2 + 2 = ?", "single_choice", "3", "4", "5", "6",
         "B", "2 + 2 = 4", "Math,Addition", ""],
        ["Select the prime numbers", "multi_choice", "2", "3", "4", "6",
         "A,B", "2 and 3 are prime", "Math", ""],
        ["The Earth orbits the Sun", "true_false", "", "", "", "",
         "true", "", "Science", ""],
        ["Explain photosynthesis", "short_answer", "", "", "", "",
         "Plants convert light into chemical energy.", "", "Biology", ""],
    ],
    "zh": [
        ["题目", "题型", "选项A", "选项B", "选项C", "选项D",
         "正确答案", "解析", "标签", "我的答案"],
        ["下列哪种酶属于水解酶？", "单选题", "胃蛋白酶", "己糖激酶", "乳酸脱氢酶", "DNA 连接酶",
         "A", "胃蛋白酶催化肽键水解。", "酶", ""],
        ["下列哪些是必需氨基酸？", "多选题", "赖氨酸", "甘氨酸", "色氨酸", "丙氨酸",
         "A,C", "赖氨酸和色氨酸要从食物中获得。", "氨基酸", ""],
        ["酶能改变反应的平衡点。", "判断题", "", "", "", "",
         "错", "酶只加快到达平衡的速度。", "酶", ""],
        ["同工酶", "名词解释", "", "", "", "",
         "催化相同反应，但分子结构和理化性质不同的一组酶。", "", "酶", ""],
    ],
}


@router.get("/import/template")
async def import_template(
    format: Literal["csv", "xlsx"] = "csv", language: Literal["en", "zh"] = "en"
):
    rows = _TEMPLATES[language]
    if format == "xlsx":
        from openpyxl import Workbook

        book = Workbook()
        for row in rows:
            book.active.append(row)
        for column, width in {"A": 36, "B": 14, "G": 24, "H": 36, "I": 16}.items():
            book.active.column_dimensions[column].width = width
        output = io.BytesIO()
        book.save(output)
        book.close()
        data = output.getvalue()
        media = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        output = io.StringIO(newline="")
        csv.writer(output).writerows(rows)
        data, media = output.getvalue().encode("utf-8-sig"), "text/csv"
    return Response(
        data,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="practice-template.{format}"'},
    )


@router.post("/import/preview")
async def import_preview(
    file: UploadFile = File(...),
    target: Literal["bank", "mistakes"] = Form("bank"),
    course_id: str = Form("", max_length=200),
):
    await _course_session_ids(get_sqlite_session_store(), course_id)
    try:
        data = await file.read(MAX_BYTES + 1)
        parsed = await asyncio.to_thread(preview, data, file.filename or "")
    except (ValueError, UnicodeError, OSError, zipfile.BadZipFile, KeyError, ParseError) as exc:
        raise HTTPException(422, str(exc)) from exc
    finally:
        await file.close()
    token = None
    # A row that cannot be read does not hold back the others. The same file
    # can be chosen again once it is corrected: what is saved is skipped then.
    if parsed["questions"]:
        token = await asyncio.to_thread(
            PracticeStore(get_sqlite_session_store().db_path).stage_import,
            file.filename or "",
            target,
            parsed["questions"],
            course_id,
        )
    return {
        "token": token,
        "total": len(parsed["questions"]) + len(parsed["errors"]),
        "valid": len(parsed["questions"]),
        "errors": parsed["errors"],
        "samples": parsed["questions"][:5],
    }


@router.post("/import/commit")
async def import_commit(payload: CommitRequest):
    try:
        return await asyncio.to_thread(
            PracticeStore(get_sqlite_session_store().db_path).commit_import, payload.token
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
