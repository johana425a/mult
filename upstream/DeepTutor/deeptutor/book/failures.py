"""Why the model did not write a part of a book, for the reader to act on.

The names and the sentences are the ones of ``integration/model_failures.py``,
which the page translates. This module only tells a failed model call from the
other faults of a book, and says whether the next chapter would meet the same.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .errors import BookModelGone

#: These stay until the reader has paid, corrected a key or chosen another model.
_LASTING_CODES = frozenset(
    {
        "model_authentication_required",
        "model_access_blocked",
        "model_address_wrong",
        "model_not_found",
        "model_rate_or_quota_limit",
        "model_selection_required",
        "model_tls_failed",
    }
)
#: Drawings and quizzes talk to the provider's own library.
_LIBRARIES = frozenset({"openai", "anthropic"})
_NO_MODEL = {
    "code": "model_selection_required",
    "message": "Connect or choose a model first.",
    "retryable": False,
}


@dataclass(frozen=True)
class ModelFailure:
    """A failed model call, under its shared name."""

    code: str
    #: An English sentence that is also a translation key of the page.
    message: str
    #: The same request can go through a little later.
    retryable: bool
    #: Every other request fails too, until the reader has done something.
    lasting: bool


def model_failure(exc: BaseException) -> ModelFailure | None:
    """What *exc* says about the model, or ``None`` when the model is not the reason.

    A drawing that was not rendered in time and a reply that could not be read
    are no failures of the model service, although their texts look like one.
    """
    from deeptutor.services.llm.exceptions import LLMConfigError, LLMError
    from deeptutor.services.llm.turn_recovery import exception_chain
    from integration.model_failures import ModelExecutionFailure, failure_details

    chain = exception_chain(exc)
    details: dict[str, Any]
    if gone := next((item for item in chain if isinstance(item, BookModelGone)), None):
        details = {**_NO_MODEL, "message": str(gone)}
    elif any(isinstance(item, LLMConfigError) for item in chain):
        details = _NO_MODEL
    elif any(
        isinstance(item, (LLMError, ModelExecutionFailure))
        or type(item).__module__.partition(".")[0] in _LIBRARIES
        for item in chain
    ):
        details = failure_details(exc)
    else:
        return None
    if details["code"] == "model_execution_failed":
        return None  # Its sentence only says that it failed.
    code, retryable = details["code"], details["retryable"]
    lasting = code in _LASTING_CODES and not retryable
    return ModelFailure(code, details["message"], retryable=retryable, lasting=lasting)
