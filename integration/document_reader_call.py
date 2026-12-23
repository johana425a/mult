"""Asking the document reader: one way for every caller in Python (ADR 0103).

Each request starts ``scripts/document_job_worker.py`` for a moment. That program
only passes the request to the one queue of all reading and waits for a while.
The work itself goes on without it, and asking again finds it by its number.

The Host asks in the same way (``integration/harness/documents.mjs``) and uses
the same names for the same failures.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from integration.document_jobs import MAX_RESULT, child_environment, failure, runtime_python

ROOT = Path(__file__).resolve().parents[1]
_WORKER = ROOT / 'scripts/document_job_worker.py'
#: How long a request waits for the queue, and how long the program may take in all.
WAIT_SECONDS = 20
ANSWER_SECONDS = 35
#: A busy computer may keep the program from answering. The queue loses nothing by
#: that, so it is asked again. After so many times in a row the caller is told.
INTERRUPTIONS = 3

def command(python: Path) -> list[str] | None:
    """How the program is started, or ``None`` when the installation is incomplete."""
    if not python.is_file() or not _WORKER.is_file():
        return None
    test_root = os.environ.get('DEEPSTEAM_HARNESS_TEST_ROOT')
    return [str(python), '-I', '-B', str(_WORKER), *(['--test-root', test_root] if test_root else [])]


def options() -> dict:
    """The program shows no window and gets neither keys nor settings of the user."""
    return {'env': child_environment(), **({'creationflags': 0x08000000} if os.name == 'nt' else {})}


def question(request: dict, *, wait: float = WAIT_SECONDS) -> bytes:
    return json.dumps({**request, 'wait_seconds': wait}, ensure_ascii=False).encode('utf-8')


def answer(returncode: int, output: bytes) -> dict:
    """What the program said, or why that is no answer."""
    if len(output) > MAX_RESULT:
        return failure('document_result_limit', 'The document result exceeds the reading limit. Reduce the page range.')
    try:
        value = json.loads(output) if returncode == 0 else None
    except ValueError:
        value = None
    if not isinstance(value, dict):
        return failure('document_reader_failed', 'Document not read: the file path, format, or reader is unavailable.')
    return value


def unavailable() -> dict:
    return failure('document_runtime_unavailable', 'Document not read: the installed reader is incomplete.')


def interrupted() -> dict:
    return failure('document_timeout', 'The document reader did not answer in time. The task is retained; read again to resume.',
                   retryable=True)


def under_way(value: dict) -> bool:
    return value.get('status') in {'queued', 'running'} and bool(value.get('job_id'))


__all__ = ['ANSWER_SECONDS', 'INTERRUPTIONS', 'WAIT_SECONDS', 'answer', 'command', 'interrupted', 'options', 'question', 'runtime_python',
           'unavailable', 'under_way']
