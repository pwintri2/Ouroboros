"""Storage and query helpers for the canonical 11D stream collection."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Mapping, Sequence

from controller.chroma_runtime import get_or_create_collection, workspace_root
from controller.stream_11d_contract import (
    STREAM_11D_COLLECTION,
    STREAM_11D_DIMENSION_NAMES,
    build_stream_chunk,
    content_hash,
    embedding_11d,
    model_to_dict,
    redact_mapping,
    safe_json,
    score_dimensions,
)


def stream_collection_name() -> str:
    return str(os.getenv("WINTRIP_STREAM_11D_COLLECTION") or STREAM_11D_COLLECTION).strip() or STREAM_11D_COLLECTION


def stream_jsonl_path(audit_path: str | os.PathLike[str] | None = None) -> Path:
    if audit_path:
        return Path(audit_path).expanduser().resolve()
    configured = os.getenv("WINTRIP_STREAM_11D_JSONL")
    if configured:
        return Path(configured).expanduser().resolve()
    return (workspace_root() / "out" / "stream_11d" / "events.jsonl").resolve()


def store_stream_chunks(
    chunks: Sequence[Any],
    *,
    collection: Any | None = None,
    audit_path: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    clean_chunks = [_chunk_dict(chunk) for chunk in chunks]
    if not clean_chunks:
        return {"status": "empty", "count": 0, "stored": False, "fake_success": False}

    jsonl = _append_jsonl(clean_chunks, audit_path=audit_path)
    chroma_status = _store_chroma(clean_chunks, collection=collection)
    if chroma_status.get("stored"):
        status = "stored"
        target = "chroma_jsonl"
    elif jsonl.get("stored"):
        status = "jsonl_only"
        target = "jsonl_fallback"
    else:
        status = "error"
        target = "none"
    return {
        "status": status,
        "stored": bool(chroma_status.get("stored") or jsonl.get("stored")),
        "storage_target": target,
        "collection": stream_collection_name(),
        "jsonl_path": str(stream_jsonl_path(audit_path)),
        "count": len(clean_chunks),
        "chroma": chroma_status,
        "jsonl": jsonl,
        "fake_success": False,
    }


def query_stream_memory(
    query: str,
    *,
    limit: int = 5,
    filters: Mapping[str, Any] | None = None,
    collection: Any | None = None,
    audit_path: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    limit = max(1, min(int(limit or 5), 25))
    filters = dict(filters or {})
    chroma = _query_chroma(query, limit=limit, filters=filters, collection=collection)
    matches = list(chroma.get("matches") or [])
    fallback_used = False
    if not matches:
        fallback = _query_jsonl(query, limit=limit, filters=filters, audit_path=audit_path)
        matches = list(fallback.get("matches") or [])
        fallback_used = True
    else:
        fallback = {"status": "not_needed", "matches": [], "fake_success": False}
    return {
        "status": "success" if matches else ("empty" if chroma.get("status") in {"success", "empty"} else "degraded"),
        "query": str(query or ""),
        "filters": filters,
        "limit": limit,
        "matches": matches[:limit],
        "count": len(matches[:limit]),
        "storage_status": {
            "collection": stream_collection_name(),
            "jsonl_path": str(stream_jsonl_path(audit_path)),
            "primary": chroma.get("status"),
            "fallback": fallback.get("status"),
            "fallback_used": fallback_used,
            "primary_error": chroma.get("reason", ""),
        },
        "fake_success": False,
    }


def stream_11d_status(*, collection: Any | None = None, audit_path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    jsonl_path = stream_jsonl_path(audit_path)
    jsonl_count = _jsonl_count(jsonl_path)
    chroma_count = 0
    chroma_status = "unknown"
    reason = ""
    try:
        coll = collection or get_or_create_collection(
            name=stream_collection_name(),
            metadata={"purpose": "WintripAI read-only 11D stream chunks"},
        )
        count_fn = getattr(coll, "count", None)
        chroma_count = int(count_fn()) if callable(count_fn) else 0
        chroma_status = "online"
    except Exception as exc:
        chroma_status = "degraded"
        reason = str(exc)
    status = "online" if chroma_status == "online" else ("degraded" if jsonl_count else "off")
    return {
        "status": status,
        "collection": stream_collection_name(),
        "dimension_names": list(STREAM_11D_DIMENSION_NAMES),
        "dimension_count": len(STREAM_11D_DIMENSION_NAMES),
        "chroma": {"status": chroma_status, "count": chroma_count, "reason": reason},
        "jsonl": {"status": "available" if jsonl_path.exists() else "missing", "path": str(jsonl_path), "count": jsonl_count},
        "fake_success": False,
    }


def _chunk_dict(chunk: Any) -> dict[str, Any]:
    if not isinstance(chunk, Mapping):
        return model_to_dict(chunk)
    return dict(chunk)


def _append_jsonl(chunks: list[dict[str, Any]], *, audit_path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    path = stream_jsonl_path(audit_path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            for chunk in chunks:
                handle.write(json.dumps({"event_type": "stream_11d_chunk", "chunk": chunk, "fake_success": False}, ensure_ascii=False, default=str) + "\n")
        return {"status": "stored", "stored": True, "path": str(path), "count": len(chunks), "fake_success": False}
    except Exception as exc:
        return {"status": "error", "stored": False, "path": str(path), "reason": str(exc), "fake_success": False}


def _store_chroma(chunks: list[dict[str, Any]], *, collection: Any | None = None) -> dict[str, Any]:
    try:
        coll = collection or get_or_create_collection(
            name=stream_collection_name(),
            metadata={"purpose": "WintripAI read-only 11D stream chunks"},
        )
        ids = [str(chunk["chunk_id"]) for chunk in chunks]
        documents = [str(chunk.get("text") or "")[:8000] for chunk in chunks]
        metadatas = [_chroma_metadata(chunk) for chunk in chunks]
        embeddings = [embedding_11d(chunk.get("text", ""), _dimensions_from_chunk(chunk)) for chunk in chunks]
        upsert = getattr(coll, "upsert", None)
        if callable(upsert):
            upsert(ids=ids, documents=documents, metadatas=metadatas, embeddings=embeddings)
        else:
            coll.add(ids=ids, documents=documents, metadatas=metadatas, embeddings=embeddings)
        return {"status": "stored", "stored": True, "count": len(chunks), "fake_success": False}
    except Exception as exc:
        return {"status": "degraded", "stored": False, "reason": str(exc), "fake_success": False}


def _query_chroma(query: str, *, limit: int, filters: Mapping[str, Any], collection: Any | None = None) -> dict[str, Any]:
    try:
        coll = collection or get_or_create_collection(
            name=stream_collection_name(),
            metadata={"purpose": "WintripAI read-only 11D stream chunks"},
        )
        where = _chroma_where(filters)
        kwargs: dict[str, Any] = {
            "query_embeddings": [embedding_11d(query, score_dimensions(query, query, {"source_type": "web_stream"}))],
            "n_results": limit,
            "include": ["documents", "metadatas", "distances"],
        }
        if where:
            kwargs["where"] = where
        raw = coll.query(**kwargs)
        matches = _matches_from_chroma(raw)
        return {"status": "success" if matches else "empty", "matches": matches, "fake_success": False}
    except Exception as exc:
        return {"status": "degraded", "matches": [], "reason": str(exc), "fake_success": False}


def _query_jsonl(
    query: str,
    *,
    limit: int,
    filters: Mapping[str, Any],
    audit_path: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    records = _read_jsonl_records(stream_jsonl_path(audit_path))
    chunks = [record.get("chunk") for record in records if isinstance(record.get("chunk"), Mapping)]
    filtered = [_chunk_with_score(chunk, query) for chunk in chunks if _matches_filters(chunk, filters)]
    filtered.sort(key=lambda item: item.get("score", 0.0), reverse=True)
    return {"status": "success" if filtered else "empty", "matches": filtered[:limit], "fake_success": False}


def _chroma_metadata(chunk: Mapping[str, Any]) -> dict[str, Any]:
    metadata, _ = redact_mapping(dict(chunk.get("metadata") or {}))
    dims = chunk.get("dimensions") if isinstance(chunk.get("dimensions"), Mapping) else {}
    output: dict[str, Any] = {
        "chunk_id": str(chunk.get("chunk_id") or ""),
        "query": str(chunk.get("query") or "")[:500],
        "source": str(chunk.get("source") or "")[:200],
        "source_type": str(chunk.get("source_type") or "")[:100],
        "taint": str(chunk.get("taint") or "")[:100],
        "content_hash": str(chunk.get("content_hash") or content_hash(chunk.get("text") or "")),
        "created_at": str(chunk.get("created_at") or "")[:80],
        "redacted": bool(chunk.get("redacted")),
        "source_urls_json": safe_json(list(chunk.get("source_urls") or [])[:50])[:4000],
        "metadata_json": safe_json(metadata)[:4000],
    }
    for name in STREAM_11D_DIMENSION_NAMES:
        try:
            output[f"dimension_{name}"] = float(dims.get(name, 0.0))
        except Exception:
            output[f"dimension_{name}"] = 0.0
    return output


def _dimensions_from_chunk(chunk: Mapping[str, Any]) -> dict[str, Any]:
    dims = chunk.get("dimensions") if isinstance(chunk.get("dimensions"), Mapping) else {}
    return {name: dims.get(name, 0.0) for name in STREAM_11D_DIMENSION_NAMES}


def _chroma_where(filters: Mapping[str, Any]) -> dict[str, Any]:
    where: dict[str, Any] = {}
    for key in ("source_type", "taint", "content_hash"):
        value = filters.get(key)
        if value:
            where[key] = str(value)
    return where


def _matches_from_chroma(raw: Mapping[str, Any]) -> list[dict[str, Any]]:
    documents = _first_list(raw.get("documents"))
    metadatas = _first_list(raw.get("metadatas"))
    distances = _first_list(raw.get("distances"))
    matches: list[dict[str, Any]] = []
    for index, document in enumerate(documents):
        metadata = metadatas[index] if index < len(metadatas) and isinstance(metadatas[index], Mapping) else {}
        chunk = _chunk_from_chroma(str(document or ""), metadata)
        distance = distances[index] if index < len(distances) else None
        score = 1.0
        try:
            if distance is not None:
                score = max(0.0, 1.0 - float(distance))
        except Exception:
            score = 1.0
        matches.append({"score": score, "distance": distance, "chunk": chunk, "fake_success": False})
    return matches


def _chunk_from_chroma(document: str, metadata: Mapping[str, Any]) -> dict[str, Any]:
    source_urls = _json_field(metadata.get("source_urls_json"), [])
    extra = _json_field(metadata.get("metadata_json"), {})
    dimensions = {name: float(metadata.get(f"dimension_{name}") or 0.0) for name in STREAM_11D_DIMENSION_NAMES}
    return {
        "chunk_id": str(metadata.get("chunk_id") or ""),
        "query": str(metadata.get("query") or ""),
        "text": document,
        "source_urls": source_urls if isinstance(source_urls, list) else [],
        "source": str(metadata.get("source") or ""),
        "source_type": str(metadata.get("source_type") or ""),
        "taint": str(metadata.get("taint") or ""),
        "content_hash": str(metadata.get("content_hash") or content_hash(document)),
        "created_at": str(metadata.get("created_at") or ""),
        "redacted": bool(metadata.get("redacted")),
        "dimensions": dimensions,
        "coordinates": [dimensions[name] for name in STREAM_11D_DIMENSION_NAMES],
        "metadata": extra if isinstance(extra, dict) else {},
        "fake_success": False,
    }


def _first_list(value: Any) -> list[Any]:
    if isinstance(value, list) and value and isinstance(value[0], list):
        return list(value[0])
    if isinstance(value, list):
        return value
    return []


def _json_field(value: Any, default: Any) -> Any:
    try:
        return json.loads(str(value or ""))
    except Exception:
        return default


def _read_jsonl_records(path: Path, *, max_records: int = 2000) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    records: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                try:
                    record = json.loads(line)
                except Exception:
                    continue
                if isinstance(record, dict):
                    records.append(record)
                    if len(records) > max_records:
                        records = records[-max_records:]
    except Exception:
        return []
    return records


def _jsonl_count(path: Path) -> int:
    if not path.exists():
        return 0
    try:
        with path.open("r", encoding="utf-8") as handle:
            return sum(1 for line in handle if line.strip())
    except Exception:
        return 0


def _matches_filters(chunk: Mapping[str, Any], filters: Mapping[str, Any]) -> bool:
    for key in ("source_type", "taint", "content_hash"):
        value = filters.get(key)
        if value and str(chunk.get(key) or "") != str(value):
            return False
    freshness = str(filters.get("freshness") or "")
    if freshness == "recent":
        created = str(chunk.get("created_at") or "")
        if created and not created.startswith(("2026", "2025")):
            return False
    return True


def _chunk_with_score(chunk: Mapping[str, Any], query: str) -> dict[str, Any]:
    query_words = set(str(query or "").lower().split())
    haystack = f"{chunk.get('query', '')} {chunk.get('text', '')}".lower()
    overlap = sum(1 for word in query_words if word and word in haystack)
    score = overlap / max(1, len(query_words))
    return {"score": score, "chunk": dict(chunk), "fake_success": False}


def build_and_store_single_chunk(query: str, text: str, *, audit_path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    chunk = build_stream_chunk(query=query, text=text)
    return store_stream_chunks([chunk], audit_path=audit_path)
