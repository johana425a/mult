"""Memory consolidator — update / audit / dedup / merge of a memory document.

* ``runs.py`` — a run as the screen sees it: events, stop, undo.
* ``tidy_work.py`` — the same run as work of the one ledger (ADR 0104): which
  steps it has, in which order, and how it goes on after a restart.
* :func:`_parse_ops_response` — for :meth:`store.MemoryStore.apply_ops_payload`.

Submodule layout:

    chunker.py         pure char-based chunker with boundary expansion
    line_doc.py        line-numbered view + replace/delete/insert edits
    meta.py            *.meta.json read/write for "seen ids" diffs
    references.py      ref pool validation + raw-trace annotation
    guards.py          banned-phrase filter
    parse.py           ops-array parser (apply_ops_payload)
    modes/
      _runtime.py      shared prompt loading + LLM + writing a document
      update.py        chunk-based incremental fact extraction
      audit.py         chunk-based line edits vs raw evidence
      dedup.py         line-level dedup over full doc, round by round
      merge.py         no-LLM footnote consolidation
    prompts/
      {en,zh}/{update_l2,update_l3,audit_l2,audit_l3,dedup,_meta}.yaml
"""

from __future__ import annotations

from deeptutor.services.memory.consolidator.guards import _filter_banned, _has_banned
from deeptutor.services.memory.consolidator.parse import _parse_ops_response

__all__ = ["_filter_banned", "_has_banned", "_parse_ops_response"]
