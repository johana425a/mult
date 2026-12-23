"""Keep what a research run has found until its report is complete.

DeepSteam: reading the sources takes most of the time and cost of a report.
When the writing failed, the connection broke or the app was closed, a new
attempt began with the first search again. The finished sub-topics and their
citations therefore stay in the conversation's output folder, and the next
attempt at the same confirmed outline continues from them. They lie in a folder
that the workspace search leaves out: a research that looks for a word in the
learner's files must not find its own notes.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
from pathlib import Path
import shutil
import time
from typing import Any

from deeptutor.agents.research.data_structures import (
    DynamicTopicQueue,
    TopicBlock,
    TopicStatus,
)
from deeptutor.services.file_io import atomic_write_json

logger = logging.getLogger(__name__)

#: Findings older than this are looked up again.
MAX_AGE_SECONDS = 24 * 3600
_BLOCKS = "blocks.json"
_CITATIONS = "citations.json"
_HIDDEN = ".deeptutor"


class ResearchCheckpoint:
    """The findings of one confirmed outline; ``folder`` also holds the citations."""

    def __init__(self, conversation_folder: Path, request: dict[str, Any]):
        key = json.dumps(request, ensure_ascii=False, sort_keys=True)
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]
        self.folder = Path(conversation_folder) / _HIDDEN / f"research-{digest}"
        self._knowledge: dict[str, str] = {}

    def restore(self, queue: DynamicTopicQueue) -> dict[str, str]:
        """Fill the empty ``queue`` with the earlier run; the findings by block id.

        Nothing usable leaves the queue empty and the folder clean. Call it
        before the citations are read.
        """
        try:
            file = self.folder / _BLOCKS
            if time.time() - file.stat().st_mtime > MAX_AGE_SECONDS:
                raise ValueError("too old")
            rows = json.loads(file.read_text(encoding="utf-8"))["blocks"]
            blocks = [TopicBlock.from_dict(row["block"]) for row in rows]
            found = {
                block.block_id: str(row["knowledge"])
                for block, row in zip(blocks, rows, strict=True)
                if block.status == TopicStatus.COMPLETED and str(row["knowledge"]).strip()
            }
            if not found:
                raise ValueError("no finished sub-topic")
            self._drop_unfinished_citations(found, blocks)
        except FileNotFoundError:
            self.discard()
            return {}
        except Exception as exc:
            logger.info("Earlier research is not used again: %s", exc)
            self.discard()
            return {}
        for block in blocks:
            if block.block_id not in found:
                block.status = TopicStatus.PENDING
                block.tool_traces = []
                block.iteration_count = 0
        queue.blocks = blocks
        queue.block_counter = max(int(block.block_id.rsplit("_", 1)[1]) for block in blocks)
        self._knowledge = dict(found)
        return found

    def _drop_unfinished_citations(self, found: dict[str, str], blocks: list[TopicBlock]) -> None:
        """A sub-topic that starts again must not leave its first sources behind.

        A file of the learner has one number for the whole report, given by the
        sub-topic that read it first. It stays while a finished one uses it.
        """
        file = self.folder / _CITATIONS
        if not file.exists():
            return
        data = json.loads(file.read_text(encoding="utf-8"))
        numbers = {int(block_id.rsplit("_", 1)[1]) for block_id in found}
        used = {
            trace.citation_id
            for block in blocks
            if block.block_id in found
            for trace in block.tool_traces
        }
        citations = {
            key: value
            for key, value in (data.get("citations") or {}).items()
            if key in used or (key.startswith("CIT-") and int(key.split("-")[1]) in numbers)
        }
        # Without counters the manager continues after the highest number kept.
        atomic_write_json(file, {**data, "citations": citations, "counters": {}})

    def save(self, queue: DynamicTopicQueue, block: TopicBlock, knowledge: str) -> None:
        """Keep one finished sub-topic; research goes on when that fails."""
        if block.status != TopicStatus.COMPLETED or not knowledge.strip():
            return
        self._knowledge[block.block_id] = knowledge
        rows = [
            {"block": item.to_dict(), "knowledge": self._knowledge.get(item.block_id, "")}
            for item in queue.blocks
        ]
        try:
            atomic_write_json(self.folder / _BLOCKS, {"blocks": rows})
        except Exception:
            logger.warning("The research findings could not be kept", exc_info=True)

    def discard(self) -> None:
        shutil.rmtree(self.folder, ignore_errors=True)
        with contextlib.suppress(OSError):  # another outline may still wait there
            self.folder.parent.rmdir()


__all__ = ["MAX_AGE_SECONDS", "ResearchCheckpoint"]
