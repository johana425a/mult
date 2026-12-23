"""Tell the learner when another program stands in the way of a change."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import HTTPException

from deeptutor.services.file_io import file_in_use


@contextmanager
def told_if_in_use(name: str) -> Iterator[None]:
    """Answer 409 and name the file, instead of 500 with the path and the words of Windows."""
    try:
        yield
    except PermissionError as exc:
        reason = file_in_use(exc, name)
        if reason is None:
            raise
        raise HTTPException(status_code=409, detail=reason) from exc


__all__ = ["told_if_in_use"]
