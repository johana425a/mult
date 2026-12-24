"""Turn an indexing error into one sentence a learner can act on.

The sentence is English and is also the interface's translation key; the
technical text stays in the server log.
"""

from __future__ import annotations

import errno


class KnowledgeBaseFailure(RuntimeError):
    """A failure whose text is ready for people."""

    def __init__(self, message: str, *, code: str, retryable: bool = True) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable


NOTHING_READABLE = (
    "None of the files could be read. They may be damaged, protected by a password or empty. "
    "Replace them, then try again."
)
NO_FILES = "This knowledge base has no files yet. Add files first."
LINKED_CONFLICT = (
    "Sync stopped because the linked file has conflicting copies. Back them up, check which "
    "copies are outdated, remove only those from the knowledge base, then sync again."
)
LINKED_UNSUPPORTED = (
    "This search engine cannot replace an indexed file during sync. Keep a backup and rebuild "
    "the knowledge base from the current files."
)
BUSY = "This knowledge base is still being prepared. Wait until that has finished, then try again."
STALLED = (
    "Preparing the knowledge base stopped making progress. Check the embedding service, "
    "restart DeepSteam, then try again."
)
NOT_WRITABLE = (
    "The files of the knowledge base could not be written. Close programs that use them, "
    "then try again."
)
DISK_FULL = "The disk is full. Free some space, then try again."
CANCELLED = "Preparing the knowledge base was cancelled."
UNKNOWN = "The knowledge base could not be prepared. Try again; if it fails again, restart DeepSteam."
SENTENCES = (
    NOTHING_READABLE,
    NO_FILES,
    LINKED_CONFLICT,
    LINKED_UNSUPPORTED,
    BUSY,
    STALLED,
    NOT_WRITABLE,
    DISK_FULL,
    CANCELLED,
    UNKNOWN,
)


def nothing_readable() -> KnowledgeBaseFailure:
    return KnowledgeBaseFailure(NOTHING_READABLE, code="nothing_readable", retryable=False)


def no_files() -> KnowledgeBaseFailure:
    return KnowledgeBaseFailure(NO_FILES, code="no_files", retryable=False)


def explain(exc: BaseException) -> BaseException:
    """The learner's version of ``exc``; an engine's own coded error stays."""
    if isinstance(exc, KnowledgeBaseFailure):
        return exc
    from deeptutor.knowledge.indexing_run import IndexingBusyError, IndexingCancelled
    from deeptutor.services.embedding.failures import explain_embedding_failure
    from deeptutor.services.rag.pipelines.llamaindex.errors import IndexingStallError

    if isinstance(exc, IndexingBusyError):
        return KnowledgeBaseFailure(BUSY, code="indexing_busy")
    if isinstance(exc, IndexingCancelled):
        return KnowledgeBaseFailure(CANCELLED, code="indexing_cancelled")
    if isinstance(exc, IndexingStallError):
        return KnowledgeBaseFailure(STALLED, code="indexing_stalled")
    if isinstance(exc, PermissionError):
        return KnowledgeBaseFailure(NOT_WRITABLE, code="not_writable")
    if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
        return KnowledgeBaseFailure(DISK_FULL, code="disk_full")
    embedding = explain_embedding_failure(exc)
    if embedding is not None:
        return KnowledgeBaseFailure(
            embedding.message, code=embedding.code, retryable=embedding.retryable
        )
    if isinstance(getattr(exc, "code", None), str):
        return exc
    return KnowledgeBaseFailure(UNKNOWN, code="indexing_failed")
