"""Normalize read-only web results into canonical 11D stream chunks."""

from __future__ import annotations

from typing import Any, Callable, Mapping

from controller.stream_11d_contract import (
    DEFAULT_TAINT,
    STREAM_11D_DIMENSION_NAMES,
    build_stream_chunk,
    chunk_text,
    model_to_dict,
    redact_mapping,
    requires_self_network_approval,
)
from controller.stream_11d_memory import store_stream_chunks


Fetcher = Callable[..., dict[str, Any]]


def ingest_web_stream(
    query: str,
    *,
    limit: int = 5,
    llm_context: bool = True,
    raw_response: Mapping[str, Any] | None = None,
    store: bool = True,
    collection: Any | None = None,
    audit_path: str | None = None,
    fetcher: Fetcher | None = None,
    approval: str = "",
) -> dict[str, Any]:
    clean_query = " ".join(str(query or "").split())[:400]
    limit = max(1, min(int(limit or 5), 20))
    if not clean_query:
        return {"status": "blocked", "reason": "query is empty", "chunks": [], "chunk_count": 0, "fake_success": False}
    if requires_self_network_approval(clean_query) and str(approval or "").strip() != "Akkoord":
        return {
            "status": "blocked",
            "reason": "self-network/self-copy intent requires exact Akkoord before any web ingest.",
            "approval_required": True,
            "approval_phrase": "Akkoord",
            "chunks": [],
            "chunk_count": 0,
            "source_urls": [],
            "storage": {"status": "not_attempted", "stored": False, "fake_success": False},
            "metadata_11d": _metadata_11d([]),
            "fake_success": False,
        }

    raw = dict(raw_response or {})
    if raw_response is None:
        raw = _fetch_brave(clean_query, limit=limit, llm_context=llm_context, fetcher=fetcher)
    safe_raw, redacted_raw = redact_mapping(raw)
    chunks = build_chunks_from_response(clean_query, safe_raw, limit=limit)
    if not chunks and raw.get("status") != "success":
        return {
            "status": str(raw.get("status") or "empty"),
            "query": clean_query,
            "reason": str(raw.get("reason") or raw.get("provider_error") or ""),
            "provider": raw.get("provider", "brave"),
            "chunks": [],
            "chunk_count": 0,
            "source_urls": [],
            "storage": {"status": "not_attempted", "stored": False, "fake_success": False},
            "redacted": bool(redacted_raw),
            "metadata_11d": _metadata_11d([]),
            "fake_success": False,
        }

    storage = {"status": "skipped", "stored": False, "fake_success": False}
    if store and chunks:
        storage = store_stream_chunks(chunks, collection=collection, audit_path=audit_path)

    chunk_dicts = [model_to_dict(chunk) for chunk in chunks]
    source_urls = _source_urls(chunk_dicts)
    status = "success" if chunks and (not store or storage.get("stored")) else ("degraded" if chunks else "empty")
    return {
        "status": status,
        "query": clean_query,
        "provider": str(safe_raw.get("provider") or "brave"),
        "source": str(safe_raw.get("source") or ("brave:llm_context" if llm_context else "brave:web_search")),
        "chunks": chunk_dicts[:limit],
        "chunk_count": len(chunk_dicts),
        "source_urls": source_urls,
        "storage": storage,
        "redacted": bool(redacted_raw or any(chunk.redacted for chunk in chunks)),
        "metadata_11d": _metadata_11d(chunk_dicts),
        "fake_success": False,
    }


def build_chunks_from_response(query: str, raw: Mapping[str, Any], *, limit: int = 5) -> list[Any]:
    documents = _documents_from_response(raw)
    chunks: list[Any] = []
    seen_hashes: set[str] = set()
    source_urls = _response_urls(raw)
    source = str(raw.get("source") or "brave_search")
    for document in documents:
        text = str(document.get("text") or "")
        urls = list(document.get("source_urls") or source_urls)
        for chunk_index, part in enumerate(chunk_text(text, max_chars=1800)):
            chunk = build_stream_chunk(
                query=query,
                text=part,
                source_urls=urls,
                source=str(document.get("source") or source),
                source_type="web_stream",
                taint=DEFAULT_TAINT,
                metadata={
                    "tool": "web_stream_ingest",
                    "raw_status": raw.get("status", "unknown"),
                    "rank": document.get("rank", chunk_index + 1),
                    "title": document.get("title", ""),
                    "freshness": raw.get("freshness", ""),
                },
            )
            if chunk.content_hash in seen_hashes:
                continue
            seen_hashes.add(chunk.content_hash)
            chunks.append(chunk)
            if len(chunks) >= limit:
                return chunks
    return chunks


def _fetch_brave(query: str, *, limit: int, llm_context: bool, fetcher: Fetcher | None = None) -> dict[str, Any]:
    try:
        if fetcher is not None:
            return dict(fetcher(query=query, limit=limit, llm_context=llm_context) or {})
        from controller.brave_search import search_brave_llm_context, search_brave_web

        if llm_context:
            return search_brave_llm_context(query, maximum_number_of_urls=limit)
        return search_brave_web(query, count=limit)
    except Exception as exc:
        return {"status": "error", "provider": "brave", "reason": str(exc), "fake_success": False}


def _documents_from_response(raw: Mapping[str, Any]) -> list[dict[str, Any]]:
    document = str(raw.get("document") or "").strip()
    if document:
        return [{"text": document, "source_urls": _response_urls(raw), "source": raw.get("source") or "brave:llm_context"}]
    matches = raw.get("matches") if isinstance(raw.get("matches"), list) else []
    documents: list[dict[str, Any]] = []
    for item in matches:
        if not isinstance(item, Mapping):
            continue
        snippets = " ".join(str(value) for value in item.get("extra_snippets") or [] if value)
        text = "\n".join(
            part
            for part in (
                str(item.get("title") or ""),
                str(item.get("description") or ""),
                snippets,
            )
            if part.strip()
        )
        if not text.strip():
            continue
        documents.append(
            {
                "text": text,
                "source_urls": [str(item.get("url") or "")] if item.get("url") else [],
                "source": item.get("source") or "brave:web_search",
                "rank": item.get("rank"),
                "title": item.get("title"),
            }
        )
    return documents


def _response_urls(raw: Mapping[str, Any]) -> list[str]:
    urls: list[str] = []
    for item in raw.get("source_urls") or []:
        text = str(item or "").strip()
        if text and text not in urls:
            urls.append(text)
    for match in raw.get("matches") or []:
        if isinstance(match, Mapping):
            url = str(match.get("url") or "").strip()
            if url and url not in urls:
                urls.append(url)
    return urls[:50]


def _source_urls(chunks: list[Mapping[str, Any]]) -> list[str]:
    urls: list[str] = []
    for chunk in chunks:
        for url in chunk.get("source_urls") or []:
            text = str(url or "").strip()
            if text and text not in urls:
                urls.append(text)
    return urls[:50]


def _metadata_11d(chunks: list[Mapping[str, Any]]) -> dict[str, Any]:
    first = chunks[0] if chunks else {}
    return {
        "dimension_count": len(STREAM_11D_DIMENSION_NAMES),
        "dimension_names": list(STREAM_11D_DIMENSION_NAMES),
        "source_type": "web_stream",
        "taint": DEFAULT_TAINT,
        "coordinates": list(first.get("coordinates") or []),
        "fake_success": False,
    }
