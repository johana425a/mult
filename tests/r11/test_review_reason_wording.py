"""The page can translate every form the scheduler writes for a review reason."""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "upstream" / "DeepTutor"))

from deeptutor.learning import scheduler as module  # noqa: E402
from deeptutor.learning.models import (  # noqa: E402
    LearningEvidence,
    LearningProgress,
    RepetitionState,
)

NOW = 1_800_000_000.0


class ReviewReasonWording(unittest.TestCase):
    def patterns(self):
        source = (ROOT / "upstream/DeepTutor/web/lib/review-reason.ts").read_text(encoding="utf-8")
        found = [re.compile(body) for body in re.findall(r"\[\s*/(\^[^\n]+\$)/,", source)]
        self.assertGreaterEqual(len(found), 8)
        return found

    def test_every_part_is_a_known_form(self):
        patterns = self.patterns()
        scheduler = module.SpacedRepetitionScheduler()
        unit = scheduler._seconds_per_unit()
        seen = set()
        for days in (-9, -1.2, -0.5, -0.01, 0, 0.5, 1.2, 9):
            for lapses in (0, 1, 3):
                for wrong in (0, 1):
                    for evidence in (None, *module._EVIDENCE_SOURCE_LABELS):
                        state = RepetitionState(
                            next_review_at=NOW + days * unit,
                            last_review_at=NOW - 2 * unit,
                            stability=5.0 if lapses else 100.0,
                            lapse_count=lapses,
                            consecutive_wrong=wrong,
                        )
                        latest = evidence and LearningEvidence(
                            knowledge_point_id="k", source=evidence, result="partial"
                        )
                        reason = scheduler.review_reason(
                            state,
                            LearningProgress(book_id="path"),
                            "k",
                            now=NOW,
                            latest_evidence=latest or None,
                        )
                        for part in reason.removesuffix(".").split("; "):
                            hit = [p.pattern for p in patterns if p.match(part)]
                            self.assertTrue(hit, part)
                            seen.add(hit[0])
        self.assertEqual(len(seen), len(patterns), "a form in the page is never written")


if __name__ == "__main__":
    unittest.main()
