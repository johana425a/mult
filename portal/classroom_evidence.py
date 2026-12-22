"""Forward graded classroom quiz answers to the learning record (ADR 0021).

The classroom service grades each answer (choice by key, short answer by its
scoring points) and reports it here with the service token. This module only
attaches what the portal knows about the lesson (its title and the Mastery
objective it was made for) and hands the answers to DeepTutor, which records
each one once. The classroom keeps unsent reports and sends them again.
"""
from __future__ import annotations

import re

_ID = re.compile(r'^[A-Za-z0-9_-]{1,100}$')
MAX_ANSWERS = 20
_FIELDS = ('scene_id', 'attempt_id', 'question_id', 'question_type', 'question', 'options',
           'correct_answer', 'analysis', 'user_answer', 'earned', 'points', 'comment',
           'answered_at', 'scene_title', 'final_check')


class EvidenceError(ValueError):
    """The report cannot be recorded as sent."""


def lesson_for(store, classroom_id: str) -> dict | None:
    return next((lesson for lesson in store.list('lessons')
                 if lesson.get('classroom_id') == classroom_id and lesson.get('status') != 'deleting'), None)


def answers_from(report: dict, lesson: dict | None) -> list[dict]:
    classroom_id = str(report.get('classroom_id') or '')
    if not _ID.match(classroom_id):
        raise EvidenceError('Invalid classroom')
    answers = report.get('answers')
    if not isinstance(answers, list) or not 1 <= len(answers) <= MAX_ANSWERS:
        raise EvidenceError('Invalid answers')
    link = {}
    if lesson and lesson.get('mastery_path_id') and lesson.get('objective_id'):
        link = {'mastery_path_id': lesson['mastery_path_id'], 'objective_id': lesson['objective_id']}
    title = str((lesson or {}).get('title') or report.get('lesson_title') or '')[:200]
    result = []
    for answer in answers:
        if not isinstance(answer, dict):
            raise EvidenceError('Invalid answer')
        item = {key: answer[key] for key in _FIELDS if key in answer}
        result.append({**item, 'classroom_id': classroom_id, 'lesson_title': title, **link})
    return result


async def forward(store, bridge, report: dict) -> dict:
    lesson = lesson_for(store, str(report.get('classroom_id') or ''))
    answers = answers_from(report, lesson)
    # Answers for a linked lesson go to the workspace that owns its path.
    workspace = (lesson or {}).get('objective_workspace_id') or '' if (lesson or {}).get('objective_id') else ''
    recorded = await bridge.record_classroom_answers(answers, workspace)
    return {'lesson_id': (lesson or {}).get('id'), 'recorded': recorded.get('recorded', [])}
