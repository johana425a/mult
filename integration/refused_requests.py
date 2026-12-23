"""One sentence for a request whose fields do not fit (ADR 0066).

FastAPI compares a request with its fields before a route is asked, and answers
with a list for programmers. A page can show a sentence only. A number beyond
its limit was therefore refused with "not saved, try again", however often it
was tried.
"""
from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


def _plain(number: Any) -> str:
    """2.0 is written as 2."""
    return str(int(number)) if isinstance(number, float) and number.is_integer() else str(number)


def refusal(problem: dict[str, Any]) -> str:
    """What the learner can do about one finding of FastAPI."""
    kind, limit, given = problem['type'], problem.get('ctx') or {}, problem.get('input')
    if kind == 'value_error':
        return str(limit['error'])
    if kind == 'string_too_long':
        return f"This text is too long. At most {limit['max_length']} characters fit here."
    if kind == 'string_too_short' and str(given).strip():
        return f"This text is too short. It needs at least {limit['min_length']} characters."
    if kind == 'string_too_short':
        return 'Something is still empty. Fill it in, then try again.'
    if kind == 'greater_than_equal':
        return f"{_plain(given)} is too small. The smallest number that fits here is {_plain(limit['ge'])}."
    if kind == 'less_than_equal':
        return f"{_plain(given)} is too large. The largest number that fits here is {_plain(limit['le'])}."
    if kind == 'greater_than':
        return f"{_plain(given)} is too small. The number has to be larger than {_plain(limit['gt'])}."
    if kind in ('int_type', 'int_parsing', 'int_from_float'):
        return 'A whole number is needed here.'
    if kind in ('float_type', 'float_parsing', 'finite_number'):
        return 'A number is needed here.'
    if kind == 'too_long':
        return f"That is too much at once. At most {limit['max_length']} fit here."
    # Nothing that a learner typed: usually a page from before an update.
    return 'This page no longer fits the program. Reload the page, then try again.'


async def _answer(_request: Request, error: RequestValidationError) -> JSONResponse:
    problems = error.errors()
    fields = [{'field': '.'.join(map(str, problem['loc'])), 'problem': problem['type']} for problem in problems]
    return JSONResponse({'detail': refusal(problems[0]), 'fields': fields}, status_code=422)


def tell_refused_requests(app: FastAPI) -> None:
    app.add_exception_handler(RequestValidationError, _answer)
