"""First vertical smoke: the running app answers and exposes A/B stats.

Runs with the stdlib only against the default local backend:
  python tests/mvp/test_smoke.py

Under pytest it needs a running DeepSteam, so it is opt-in: set
DEEPSTEAM_BASE_URL (for example http://127.0.0.1:8011) to collect it.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from api_client import Client  # noqa: E402

DEFAULT_BASE_URL = "http://127.0.0.1:8011"

if __name__ != "__main__":
    try:
        import pytest
    except ImportError:  # imported by a stdlib runner; nothing to mark
        pytest = None
    if pytest is not None and not os.environ.get("DEEPSTEAM_BASE_URL"):
        pytestmark = pytest.mark.skip(
            reason="Live-app smoke: start DeepSteam and set DEEPSTEAM_BASE_URL "
                   "(e.g. " + DEFAULT_BASE_URL + ") to run it")


def test_version_endpoint() -> None:
    client = Client(os.environ.get("DEEPSTEAM_BASE_URL", DEFAULT_BASE_URL))
    version = client.get("/api/app/version")
    assert version["deepsteam_version"]
    assert version["engine_version"]


def test_token_ab_stats_shape() -> None:
    client = Client(os.environ.get("DEEPSTEAM_BASE_URL", DEFAULT_BASE_URL))
    stats = client.get("/api/mastery-paths/token-ab-stats")
    assert stats["mode"] in {"off", "ab", "on", "1", "true"}
    assert set(stats["cohorts"]) == {"control", "compact"}
    for counter in stats["cohorts"].values():
        assert set(counter) == {"calls", "bytes"}
        assert counter["calls"] >= 0
        assert counter["bytes"] >= 0


def main() -> int:
    test_version_endpoint()
    test_token_ab_stats_shape()
    print("MVP SMOKE PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
