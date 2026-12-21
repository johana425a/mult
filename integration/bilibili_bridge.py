"""Desktop-session subtitle ingestion. Authenticated internal calls only."""
from __future__ import annotations
import asyncio
import hashlib
import json
import math
import secrets
import threading
import time
from functools import wraps

from fastapi import HTTPException, Request


async def _source_cid(parsed):
    """Resolve the selected page without making anonymous player/caption requests.

    The authenticated requests run once in the desktop session. No account
    credentials or remote subtitle URLs are passed to the local service.
    """
    import httpx
    from deeptutor.reading.ingestion import _bilibili_api_data
    from deeptutor.reading.models import ReadingError

    try:
        async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
            response = await client.get(
                "https://api.bilibili.com/x/web-interface/view",
                params={"bvid": parsed.bvid},
                headers={"Accept": "application/json", "Referer": parsed.canonical_url,
                         "User-Agent": "DeepSteam/ImmersiveReading"},
            )
            data = _bilibili_api_data(response, "video metadata")
        pages = data.get("pages")
        if not isinstance(pages, list) or not 1 <= parsed.page_number <= len(pages):
            raise HTTPException(409, "Bilibili video page is no longer available")
        page = pages[parsed.page_number - 1]
        cid = int(page["cid"])
        if cid <= 0 or data.get("bvid", parsed.bvid) != parsed.bvid:
            raise ValueError
        return cid
    except (httpx.HTTPError, ReadingError, ValueError, TypeError, KeyError, OverflowError):
        raise HTTPException(502, "Could not verify Bilibili video metadata") from None


def install_bilibili_routes(app, authenticate):
    proofs = {}
    # Different catalog IDs can share one content directory. Store locks are
    # instance-local, so serialize the final replacement across worker threads.
    commit_lock = threading.Lock()

    def in_content_workspace(function):
        @wraps(function)
        async def run(material_id: str, request: Request):
            authenticate(request)
            from deeptutor.services.workspace.context import workspace_context
            with workspace_context(request.query_params.get("dt_workspace", "")) as scope:
                if scope.archived:
                    raise HTTPException(403, "Restore the workspace before refreshing captions")
                return await function(material_id, request)
        return run

    @app.get("/api/contest/internal/bilibili-source/{material_id}")
    @in_content_workspace
    async def source(material_id: str, request: Request):
        from deeptutor.reading.catalog_store import ReadingCatalogStore
        from deeptutor.reading.catalog_models import SourceKind
        from deeptutor.reading.ingestion import parse_bilibili_url
        from deeptutor.services.workspace.context import get_workspace_scope
        row = ReadingCatalogStore().get_material(material_id)
        if row is None or row.source_kind is not SourceKind.BILIBILI:
            raise HTTPException(404, "Bilibili material not found")
        parsed = parse_bilibili_url(row.source_url)
        cid = await _source_cid(parsed)
        scope = get_workspace_scope()
        for key, value in list(proofs.items()):
            if value["expires"] < time.time():
                proofs.pop(key, None)
        if len(proofs) >= 100:
            proofs.pop(next(iter(proofs)))
        proof = secrets.token_urlsafe(32)
        proofs[proof] = {"material_id": material_id, "content_id": row.content_id, "scope": scope,
                         "expires": time.time() + 300, "bvid": parsed.bvid, "cid": cid,
                         "page": parsed.page_number, "url": parsed.canonical_url}
        return {"proof": proof, "bvid": parsed.bvid, "cid": cid,
                "source_url": parsed.canonical_url}

    @app.post("/api/contest/internal/bilibili-subtitles/{material_id}")
    @in_content_workspace
    async def subtitles(material_id: str, request: Request):
        from deeptutor.services.workspace.context import get_workspace_scope
        raw = await request.body()
        if len(raw) > 4 * 1024 * 1024:
            raise HTTPException(413, "Caption request exceeded the limit")
        try:
            body = json.loads(raw)
        except ValueError:
            raise HTTPException(422, "Invalid caption request") from None
        if not isinstance(body, dict) or set(body) - {"proof", "language", "cues"}:
            raise HTTPException(422, "Invalid caption request")
        proof = proofs.pop(str(body.get("proof") or ""), None)
        scope = get_workspace_scope()
        if (proof is None or proof["material_id"] != material_id or proof["expires"] < time.time()
                or scope is None or proof["scope"] != scope):
            raise HTTPException(409, "Caption source verification expired; refresh again")
        # Preserve the request context but keep thousands of synchronous file
        # writes off the event loop used by streaming chat and cancellation.
        return await asyncio.to_thread(store_captions, material_id, proof, body)

    def store_captions(material_id: str, proof: dict, body: dict):
        from deeptutor.reading import ReadingStore
        from deeptutor.reading.catalog_store import ReadingCatalogStore
        from deeptutor.reading.catalog_models import IngestionStatus, SourceKind
        from deeptutor.reading.ingestion import normalize_transcript_segments, parse_bilibili_url, _clock
        from deeptutor.reading.models import OutlineEntry, UnitReference
        from deeptutor.services.workspace.activity import data_activity
        from deeptutor.services.workspace.context import resolve_workspace_scope

        cues = body.get("cues")
        if not isinstance(cues, list) or len(cues) > 20_000:
            raise HTTPException(422, "Invalid caption cues")
        total_bytes = 0
        clean_cues = []
        for cue in cues:
            if not isinstance(cue, dict):
                raise HTTPException(422, "Invalid caption cue")
            text = cue.get("content")
            try:
                start, end = float(cue.get("from")), float(cue.get("to"))
            except (TypeError, ValueError, OverflowError):
                raise HTTPException(422, "Invalid caption timestamp") from None
            if not isinstance(text, str) or not (math.isfinite(start) and math.isfinite(end) and 0 <= start <= end <= 604800):
                raise HTTPException(422, "Invalid caption cue")
            total_bytes += len(text.encode("utf-8"))
            clean_cues.append({"content": text, "from": start, "to": end})
        if total_bytes > 2 * 1024 * 1024:
            raise HTTPException(413, "Caption text exceeded the limit")
        # Preserve the individual cues and subsecond timing for live captions.
        segments = normalize_transcript_segments(clean_cues)
        if not segments:
            raise HTTPException(422, "Caption response contained no text")
        language = str(body.get("language") or "")[:64]
        evidence = {"bvid": proof["bvid"], "cid": proof["cid"], "page": proof["page"],
                    "language": language, "cues": len(cues), "authenticated_desktop_session": True,
                    "first_cue_seconds": min(row.start_seconds for row in segments),
                    "last_cue_end_seconds": max(row.end_seconds for row in segments),
                    "retained_cues": len(segments),
                    "text_sha256": hashlib.sha256("\n".join(row.text for row in segments).encode()).hexdigest()}
        raw_caption_asset = {"language": language, "cues": [
            {"start": row.start_seconds, "end": row.end_seconds, "text": row.text}
            for row in segments]}
        with commit_lock, data_activity():
            if resolve_workspace_scope(proof["scope"].workspace_id) != proof["scope"]:
                raise HTTPException(409, "Workspace changed during caption import")
            catalog = ReadingCatalogStore()
            material = catalog.get_material(material_id)
            if (material is None or material.source_kind is not SourceKind.BILIBILI
                    or material.content_id != proof["content_id"]
                    or parse_bilibili_url(material.source_url).canonical_url != proof["url"]):
                raise HTTPException(409, "Bilibili material changed during caption import")
            store = ReadingStore()
            store.ingest_units(material_id, filename=f"bilibili-{proof['bvid']}-p{proof['page']}.vtt",
                units=[row.text for row in segments], unit="segment", title=material.title,
                mime="text/vtt", extractor="bilibili-subtitles", render_mode="video",
                source_type="bilibili_authenticated_subtitles", source_url=proof["url"],
                assets={"bilibili-source.json": json.dumps(evidence).encode(),
                        "bilibili-cues.json": json.dumps(raw_caption_asset, ensure_ascii=False).encode()},
                outline=[OutlineEntry(locator=i, title=_clock(row.start_seconds)) for i,row in enumerate(segments,1)],
                unit_refs=[UnitReference(locator=i, source_href=f"#t={row.start_seconds:g}", title=_clock(row.start_seconds))
                           for i,row in enumerate(segments,1)])
            catalog.update_material_status(material_id, IngestionStatus.READY)
        return {"segments": len(segments), "language": language, "status": "ready"}
