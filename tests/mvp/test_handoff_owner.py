"""Contract: the handoff reader and writer use one session preference."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "upstream" / "DeepTutor"))

from deeptutor.capabilities.mastery.binding import (  # noqa: E402
    remember_review_handoff,
    review_handoff_pending,
)
import deeptutor.services.session as session_service  # noqa: E402


class FakeStore:
    def __init__(self) -> None:
        self.preferences: dict = {}

    async def update_session_preferences(self, session_id: str, values: dict) -> bool:
        self.preferences.update(values)
        return True

    async def get_session(self, session_id: str) -> dict:
        return {"preferences": dict(self.preferences)}


def main() -> int:
    store = FakeStore()
    session_service.get_session_store = lambda: store  # type: ignore[assignment]

    asyncio.run(remember_review_handoff("s1", True))
    assert asyncio.run(review_handoff_pending("s1")) is True
    asyncio.run(remember_review_handoff("s1", False))
    assert asyncio.run(review_handoff_pending("s1")) is False
    print("HANDOFF OWNER PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
