"""Minimal async GitHub REST API client used by the KB source-sync engine.

Self-contained, depends only on ``httpx`` (already a project dependency).
No ``gh`` or ``git`` CLI required.  A ``GITHUB_TOKEN`` environment variable
is optional but recommended — it lifts the unauthenticated rate limit from
60 to 5 000 requests/hour and enables private-repo access.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from fnmatch import fnmatch
import os
from typing import Any
from urllib.parse import quote

import httpx

GITHUB_API_BASE = "https://api.github.com"
GITHUB_RAW_BASE = "https://raw.githubusercontent.com"
DEFAULT_TIMEOUT_S = 30.0
#: The pauses before a request that found no way through is sent again.
_PAUSES_S = (1.0, 4.0)


@dataclass
class GitHubAPIError(Exception):
    """Raised when the GitHub API returns a non-2xx response."""

    status_code: int
    message: str
    #: GitHub takes 60 requests an hour from one network address, and people who
    #: share a proxy share its address.
    limited: bool = False

    def __str__(self) -> str:
        return f"GitHub API {self.status_code}: {self.message}"


def _token() -> str | None:
    return os.environ.get("GITHUB_TOKEN") or None


def _headers() -> dict[str, str]:
    h: dict[str, str] = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "DeepTutor/1.0 (+https://hkuds.dev/deeptutor)",
    }
    token = _token()
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


class GitHubClient:
    """The few requests we need, over one connection: use it with ``async with``."""

    def __init__(self, *, timeout_s: float = DEFAULT_TIMEOUT_S, client_factory: Any = None) -> None:
        # A repository that was renamed or moved answers from its new address.
        self._open = client_factory or (
            lambda: httpx.AsyncClient(timeout=timeout_s, follow_redirects=True)
        )
        self._http: httpx.AsyncClient | None = None

    async def __aenter__(self) -> GitHubClient:
        self._http = self._open()
        return self

    async def __aexit__(self, *_error: object) -> None:
        if self._http is not None:
            await self._http.aclose()

    async def _get(self, url: str, **kw: Any) -> httpx.Response:
        assert self._http is not None, "use the client with `async with`"
        for pause in (*_PAUSES_S, None):
            try:
                resp = await self._http.get(url, headers=_headers(), **kw)
            except httpx.TransportError:
                if pause is None:
                    raise
            else:
                if resp.status_code < 500 or pause is None:
                    break
            await asyncio.sleep(pause)
        if resp.status_code < 400:
            return resp
        try:
            message = str(resp.json()["message"])
        except (ValueError, KeyError, TypeError):
            message = resp.text[:500]
        raise GitHubAPIError(
            resp.status_code,
            message,
            limited=resp.status_code == 429
            or (resp.status_code == 403 and "rate limit" in message.lower()),
        )

    async def get_default_branch(self, repo: str) -> str:
        data = (await self._get(f"{GITHUB_API_BASE}/repos/{repo}")).json()
        return data.get("default_branch", "main")

    async def get_latest_commit_sha(self, repo: str, branch: str) -> str:
        url = f"{GITHUB_API_BASE}/repos/{repo}/commits/{quote(branch, safe='')}"
        return (await self._get(url)).json()["sha"]

    async def files_at(
        self, repo: str, commit: str, *, path_prefix: str = "", glob: str = "*.md"
    ) -> tuple[dict[str, str], bool]:
        """The files of a commit with the hashes of their content, and whether these are all.

        GitHub cuts the list of a very large repository.
        """
        url = f"{GITHUB_API_BASE}/repos/{repo}/git/trees/{commit}"
        data = (await self._get(url, params={"recursive": "1"})).json()
        prefix = path_prefix.strip("/")
        files = {
            item["path"]: item.get("sha", "")
            for item in data.get("tree", [])
            if item.get("type") == "blob"
            and (not prefix or item["path"] == prefix or item["path"].startswith(prefix + "/"))
            and _match_glob(item["path"], glob)
        }
        return files, not data.get("truncated")

    async def download_file(self, repo: str, path: str, ref: str) -> bytes:
        return (await self._get(f"{GITHUB_RAW_BASE}/{repo}/{ref}/{quote(path)}")).content


def _match_glob(path: str, glob: str) -> bool:
    # ``**/*.md`` means the files of the topmost folder too.
    return any(
        fnmatch(name, pattern)
        for name in (path, path.rsplit("/", 1)[-1])
        for pattern in (glob, glob.removeprefix("**/"))
    )
