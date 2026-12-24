"""Core sync logic: pull Markdown and MDX from a GitHub repo into a KB's raw/ dir."""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import logging
from pathlib import Path
import re
from urllib.parse import urlsplit, urlunsplit

import httpx

from deeptutor.knowledge.add_documents import DEFAULT_BASE_DIR
from deeptutor.services.github_source.client import (
    GitHubAPIError,
    GitHubClient,
)

logger = logging.getLogger(__name__)

SYNC_INTERVAL_HOURS = 24
# MDX is Markdown plus JSX.
MARKDOWN_EXTENSIONS = (".md", ".markdown", ".mdx")
# What Windows does not take in the name of a file, and the names it keeps for devices.
_NOT_IN_A_NAME = re.compile(r'[<>:"\\|?*\x00-\x1f]')
_DEVICE = re.compile(r"(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?", re.IGNORECASE)


@dataclass
class SyncResult:
    ok: bool
    skipped: bool = False
    files_added: int = 0
    files_updated: int = 0
    files_removed: int = 0
    files_in_all: int | None = None
    error: str = ""


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def redact_sync_error(exc: Exception) -> str:
    """Return a bounded sync error without credential-shaped values."""
    message = str(exc).strip() or type(exc).__name__

    def redact_url(match: re.Match[str]) -> str:
        try:
            parsed = urlsplit(match.group(0))
            host = parsed.hostname or ""
            if parsed.port is not None:
                host = f"{host}:{parsed.port}"
            return urlunsplit((parsed.scheme, host, parsed.path, "", ""))
        except ValueError:
            # Error strings are untrusted input too. A malformed bracket or port
            # must not make credential redaction mask the original sync failure.
            return "[redacted-url]"

    message = re.sub(r"https?://[^\s,;]+", redact_url, message)
    message = re.sub(r"\bsk-[A-Za-z0-9_-]{4,}\b", "[redacted]", message)
    message = re.sub(
        r"(?i)((?:api[_-]?key|authorization|token|password)\s*[:=]\s*)[^\s,;]+",
        r"\1[redacted]",
        message,
    )
    return message[:1000]


def _why(exc: Exception) -> str:
    """What the card of a repository says when it could not be synchronized."""
    if isinstance(exc, httpx.TransportError):
        return (
            "GitHub could not be reached. Check your network or proxy;"
            " it is tried again by itself within an hour."
        )
    if isinstance(exc, GitHubAPIError):
        if exc.limited:
            return (
                "GitHub takes no more requests from this network right now;"
                " it is tried again by itself within an hour."
            )
        if exc.status_code == 404:
            return "This repository does not exist on GitHub, or it is private."
        if exc.status_code >= 500:
            return "GitHub is having trouble right now; it is tried again by itself within an hour."
    return redact_sync_error(exc)


def _record_sync_failure(kb_name: str, source: dict, base_dir: str, error: str) -> None:
    try:
        from deeptutor.knowledge.manager import KnowledgeBaseManager

        KnowledgeBaseManager(base_dir=base_dir).update_github_source_state(
            kb_name=kb_name,
            source_id=source["id"],
            last_sync_status="error",
            last_sync_error=error,
        )
    except Exception:
        logger.warning("Could not persist GitHub sync failure status for '%s'", kb_name)


def _record_sync_success(
    kb_name: str,
    source: dict,
    base_dir: str,
    *,
    sha: str,
    files_synced: int | None = None,
) -> None:
    """Persist "GitHub was checked and the source is current".

    A same-SHA check is a successful sync that had nothing to transfer, so it
    owes the same freshness stamp as one that did: without it the hourly
    service read the source as stale forever and re-queried GitHub every
    cycle, and an error left by an earlier transient failure stayed on the
    source after a later check had confirmed it current (#1489). ``files_synced``
    is omitted on that path so the last real transfer's count survives.
    """
    from deeptutor.knowledge.manager import KnowledgeBaseManager

    fields: dict = {} if files_synced is None else {"files_synced": files_synced}
    KnowledgeBaseManager(base_dir=base_dir).update_github_source_state(
        kb_name=kb_name,
        source_id=source["id"],
        last_synced_sha=sha,
        last_synced_at=_utcnow_iso(),
        last_sync_status="success",
        last_sync_error=None,
        **fields,
    )


def _place_of(raw_dir: Path, source: dict, github_path: str) -> Path | None:
    """Where a file of the repository is kept, or ``None`` when that is outside of *raw_dir*."""
    prefix = str(source.get("path") or "").strip("/")
    rel = github_path.removeprefix(prefix + "/") if prefix else github_path
    if rel.lower().endswith(".mdx"):
        rel = rel[:-1]  # every part of the app can read ``.md``
    names = []
    for name in rel.split("/"):
        name = _NOT_IN_A_NAME.sub("_", name)
        if name not in {".", ".."}:
            # Windows drops dots and spaces at the end of a name.
            name = name.rstrip(". ") or "_"
        names.append(f"_{name}" if _DEVICE.fullmatch(name) else name)
    return _contained_dest(raw_dir, "/".join([str(source.get("folder") or "."), *names]))


def _contained_dest(raw_dir: Path, rel: str) -> Path | None:
    """Resolve *rel* under *raw_dir*, or ``None`` if it escapes.

    ``rel`` comes from the GitHub API's tree/compare response, so it is remote
    input. Two shapes would otherwise write outside the KB: a ``..`` segment,
    and — more quietly — an absolute path, because ``Path("/kb") / "/etc/x"``
    is ``/etc/x``, silently discarding the base. git rejects both in tree
    entries today, but a downloader must not depend on the remote to enforce
    where it writes.
    """
    candidate = (raw_dir / rel).resolve()
    root = raw_dir.resolve()
    if candidate != root and root not in candidate.parents:
        logger.warning("GitHub sync: refusing path outside the KB raw dir: %s", rel)
        return None
    return candidate


def _is_stored(place: Path, blob: str) -> bool:
    """Whether a file has the content that GitHub names by this hash."""
    try:
        content = place.read_bytes()
    except OSError:
        return False
    head = f"blob {len(content)}\0".encode()
    return hashlib.sha1(head + content, usedforsecurity=False).hexdigest() == blob


def _store(place: Path, content: bytes) -> None:
    place.parent.mkdir(parents=True, exist_ok=True)
    place.write_bytes(content)


async def sync_source(
    kb_name, source, *, base_dir=DEFAULT_BASE_DIR, client=None, priority="next"
):
    """Do :func:`sync_now` when nothing else writes this knowledge base (ADR 0104)."""
    from deeptutor.knowledge import library_work

    async def run():
        return asdict(await sync_now(kb_name, source, base_dir=base_dir, client=client))

    try:
        result = await library_work.synchronise(
            "github",
            run,
            kb_name=kb_name,
            base_dir=base_dir,
            source_id=str(source["id"]),
            priority=priority,
        )
    except library_work.HostAway:
        result = await run()
    except library_work.WorkEnded as error:
        return SyncResult(ok=False, error=redact_sync_error(error))
    return SyncResult(**result)


async def sync_now(kb_name, source, *, base_dir=DEFAULT_BASE_DIR, client=None):
    from deeptutor.services.rag.provider_binding import resolve_bound_provider

    accepted_indexing_snapshot = None
    if resolve_bound_provider(base_dir, kb_name) == "lightrag":
        from deeptutor.services.rag.pipelines.lightrag.indexing_policy import (
            bind_target,
            resolve_write_snapshot,
        )

        kb_dir = Path(base_dir) / kb_name
        try:
            accepted_indexing_snapshot = bind_target(
                resolve_write_snapshot(kb_dir, base_dir=str(base_dir), kb_name=kb_name), kb_dir
            )
        except Exception as exc:
            return await _failed(kb_name, source, base_dir, redact_sync_error(exc))
    indexing_options = (
        {"accepted_indexing_snapshot": accepted_indexing_snapshot}
        if accepted_indexing_snapshot is not None
        else {}
    )
    raw_dir = Path(base_dir) / kb_name / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    old_sha = source.get("last_synced_sha") or ""
    try:
        async with client or GitHubClient() as client:
            source, latest_sha = await _newest_commit(client, kb_name, source, base_dir)
            if old_sha == latest_sha:
                result = SyncResult(ok=True, skipped=True)
            else:
                result = await _bring_over(
                    client,
                    kb_name,
                    raw_dir,
                    source,
                    (old_sha, latest_sha),
                    base_dir,
                    indexing_options,
                )
    except Exception as exc:
        logger.warning("GitHub source '%s' was not synchronized: %s", source["repo"], exc)
        return await _failed(kb_name, source, base_dir, _why(exc))
    await asyncio.to_thread(
        _record_sync_success,
        kb_name,
        source,
        base_dir,
        sha=latest_sha,
        files_synced=result.files_in_all,
    )
    return result


async def _failed(kb_name, source, base_dir, error: str) -> SyncResult:
    await asyncio.to_thread(_record_sync_failure, kb_name, source, base_dir, error)
    return SyncResult(ok=False, error=error)


async def _newest_commit(client, kb_name, source, base_dir) -> tuple[dict, str]:
    """The newest commit of the branch, or of the repository's own when nobody named one."""
    repo, branch = source["repo"], source.get("branch") or "main"
    try:
        return source, await client.get_latest_commit_sha(repo, branch)
    except GitHubAPIError as exc:
        if exc.status_code not in (404, 422):
            raise
        own = await client.get_default_branch(repo)
        if branch != "main" or own == branch:
            raise ValueError("This repository has no branch with this name.") from exc
    from deeptutor.knowledge.manager import KnowledgeBaseManager

    commit = await client.get_latest_commit_sha(repo, own)
    await asyncio.to_thread(
        lambda: KnowledgeBaseManager(base_dir=base_dir).update_github_source_state(
            kb_name=kb_name, source_id=source["id"], branch=own
        )
    )
    return {**source, "branch": own}, commit


async def _files_of(client, source, commit: str) -> tuple[dict[str, str], bool]:
    files, all_of_them = await client.files_at(
        source["repo"],
        commit,
        path_prefix=source.get("path") or "",
        glob=source.get("glob") or "*.md",
    )
    return {
        path: blob for path, blob in files.items() if path.lower().endswith(MARKDOWN_EXTENSIONS)
    }, all_of_them


async def _bring_over(
    client, kb_name, raw_dir, source, commits, base_dir, indexing_options
) -> SyncResult:
    """Bring over what differs between two *commits*; without an old one, every file.

    What was fetched before a failure is indexed, and not fetched again the next time.
    """
    from deeptutor.knowledge.add_documents import remove_raw_document

    old_sha, new_sha = commits
    now, all_of_them = await _files_of(client, source, new_sha)
    if not now:
        raise ValueError(
            "This repository has no Markdown files that fit the path and the pattern."
            " Check both, then add the source again."
        )
    before: dict[str, str] = {}
    if old_sha:
        try:
            before, _ = await _files_of(client, source, old_sha)
        except GitHubAPIError as exc:
            # The history of the branch was rewritten, and the old commit is gone.
            if exc.status_code not in (404, 409, 422):
                raise
    result = SyncResult(ok=True, files_in_all=len(now))
    fetched: list[str] = []
    failure: Exception | None = None
    for path, blob in now.items():
        place = _place_of(raw_dir, source, path)
        if place is None or before.get(path) == blob:
            continue
        try:
            if not await asyncio.to_thread(_is_stored, place, blob):
                content = await client.download_file(source["repo"], path, new_sha)
                await asyncio.to_thread(_store, place, content)
        except Exception as exc:
            failure = exc
            break
        fetched.append(str(place))
        if path in before:
            result.files_updated += 1
        else:
            result.files_added += 1
    # An empty file has nothing to index.
    with_text = [path for path in fetched if Path(path).stat().st_size]
    await _index_files(kb_name, with_text, base_dir, **indexing_options)
    if failure is not None:
        raise failure
    # On Windows a name in other letters is the same file.
    kept = {str(_place_of(raw_dir, source, path)).casefold() for path in now}
    for path in before.keys() - now.keys() if all_of_them else ():
        place = _place_of(raw_dir, source, path)
        if place is not None and str(place).casefold() not in kept and place.exists():
            await asyncio.to_thread(remove_raw_document, raw_dir.parent, place)
            result.files_removed += 1
    return result


async def _index_files(kb_name, file_paths, base_dir, *, accepted_indexing_snapshot=None):
    if not file_paths:
        return 0
    from deeptutor.knowledge.add_documents import add_documents

    count = await add_documents(
        kb_name=kb_name,
        source_files=file_paths,
        base_dir=base_dir,
        allow_duplicates=False,
        **(
            {"accepted_indexing_snapshot": accepted_indexing_snapshot}
            if accepted_indexing_snapshot is not None
            else {}
        ),
    )
    return count or 0
