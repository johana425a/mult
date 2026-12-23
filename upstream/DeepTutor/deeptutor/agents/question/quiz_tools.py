"""The tools of a quiz: what it may look things up with.

DeepSteam: every request of a quiz used to carry the tools of a whole
conversation, 24 to 28 descriptions with each question. Most of them had no use
there: they save notes, change the memory or set reminders. ``ask_user`` even
put a question on the screen whose answer the quiz never waited for. A quiz
reads and computes. It changes nothing of the learner's and asks nothing.
"""

from __future__ import annotations

from collections.abc import Iterable

from deeptutor.agents._shared.tool_composition import WORKSPACE_BASELINE_TOOLS
from deeptutor.agents.question.reading_grounding import READING_QUIZ_TOOLS

#: Built-in tools of a quiz in a conversation. Each is still offered only when
#: there is something for it to read.
_LOOKUP = frozenset(
    {
        "rag",
        "kb_files",
        "read_source",
        "read_memory",
        "learning_status",
        "list_notebook",
        "question_bank",
        "web_fetch",
        "exec",
    }
)
_WORKSPACE_LOOKUP = frozenset(
    {
        "workspace_list",
        "workspace_search",
        "workspace_read",
        "workspace_document_read",
        "workspace_document_image",
    }
)
#: A quiz about the open document draws on that document and on what the
#: learner added to it, not on the rest of the workspace.
_READING_LOOKUP = frozenset({"rag", "kb_files", "read_source", "exec"})
#: What a single question may need although the exploration did without it: the
#: sources of the turn, a fact, a calculation or a figure.
_FOR_A_QUESTION = frozenset(
    {"rag", "read_source", "exec", "web_search", "reason", "imagegen", *READING_QUIZ_TOOLS}
)


def lookup_tools(allowed: Iterable[str] | None, *, reading: bool) -> set[str]:
    """The built-in tools of a quiz, within what the owner of the turn allows."""
    names = _READING_LOOKUP if reading else _LOOKUP
    return set(names if allowed is None else names & set(allowed))


def withheld_workspace_tools(*, reading: bool, workspace: bool) -> list[str]:
    """Workspace tools that a quiz goes without; the shared composition mounts them all."""
    kept = _WORKSPACE_LOOKUP if workspace and not reading else frozenset()
    return [name for name in WORKSPACE_BASELINE_TOOLS if name not in kept]


def question_tools(names: list[str], explored_with: Iterable[str]) -> list[str]:
    """The tools of a single question: where the exploration found its material, and little else."""
    useful = _FOR_A_QUESTION | set(explored_with)
    return [name for name in names if name in useful]


__all__ = ["lookup_tools", "question_tools", "withheld_workspace_tools"]
