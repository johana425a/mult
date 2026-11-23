"""First vertical smoke: the running app answers and exposes A/B stats.

Runs with the stdlib only:
  python tests/mvp/test_smoke.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from api_client import Client  # noqa: E402


def test_version_endpoint() -> None:
    client = Client(os.environ.get("DEEPSTEAM_BASE_URL", "http://127.0.0.1:8011"))
    version = client.get("/api/app/version")
    assert version["deepsteam_version"]
    assert version["engine_version"]


def test_token_ab_stats_shape() -> None:
    client = Client(os.environ.get("DEEPSTEAM_BASE_URL", "http://127.0.0.1:8011"))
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
