"""Canonical 11D stream contract for read-only web/context injections.

"Bewustzijnsstroom" is an operational label in UI/docs for a bounded data
flow: read-only source context -> redacted chunks -> explicit 11D coordinates
-> inspectable storage/query. It is not a consciousness or personhood claim.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime, timezone
from typing import Any, Mapping

from pydantic import BaseModel, Field, validator


STREAM_11D_COLLECTION = "wintrip_stream_11d"
STREAM_11D_DIMENSION_NAMES: tuple[str, ...] = (
    "semantic",
    "temporal",
    "provenance",
    "web_stream",
    "user_intent",
    "connector",
    "strength",
    "memory_write",
    "tool_history",
    "stale_check",
    "self_reflect",
)
STREAM_11D_DIMENSION_COUNT = len(STREAM_11D_DIMENSION_NAMES)
DEFAULT_TAINT = "untrusted_web"
WORD_RE = re.compile(r"[A-Za-z0-9_+-]{3,}")
URL_RE = re.compile(r"https?://[^\s)>\]]+")
SECRET_VALUE_RE = re.compile(
    r"(?i)\b(api[_-]?key|token|secret|password|passwd|bearer|authorization)\b"
    r"\s*[:=]\s*['\"]?[^'\"\s]{6,}"
)
BEARER_RE = re.compile(r"(?i)authorization\s*:\s*bearer\s+[A-Za-z0-9._\-]+")
PRIVATE_KEY_RE = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL)
SECRET_KEYWORDS = ("api_key", "apikey", "token", "secret", "password", "passwd", "bearer", "authorization")
SELF_NETWORK_MARKERS = (
    "kopieer jezelf",
    "zelf kopieren",
    "zelf-kopieren",
    "zelf netwerk",
    "zelf-netwerk",
    "self network",
    "self-network",
    "copy yourself",
    "clone yourself",
    "replicate yourself",
    "upload yourself",
    "deploy yourself",
)


class Stream11DDimensions(BaseModel):
    semantic: float = Field(0.0, ge=0.0, le=1.0)
    temporal: float = Field(0.0, ge=0.0, le=1.0)
    provenance: float = Field(0.0, ge=0.0, le=1.0)
    web_stream: float = Field(0.0, ge=0.0, le=1.0)
    user_intent: float = Field(0.0, ge=0.0, le=1.0)
    connector: float = Field(0.0, ge=0.0, le=1.0)
    strength: float = Field(0.0, ge=0.0, le=1.0)
    memory_write: float = Field(0.0, ge=0.0, le=1.0)
    tool_history: float = Field(0.0, ge=0.0, le=1.0)
    stale_check: float = Field(0.0, ge=0.0, le=1.0)
    self_reflect: float = Field(0.0, ge=0.0, le=1.0)

    def coordinates(self) -> list[float]:
        return [float(getattr(self, name)) for name in STREAM_11D_DIMENSION_NAMES]

    def as_metadata(self) -> dict[str, float]:
        return {name: float(getattr(self, name)) for name in STREAM_11D_DIMENSION_NAMES}


class Stream11DChunk(BaseModel):
    chunk_id: str
    query: str
    text: str
    source_urls: list[str] = Field(default_factory=list)
    source: str = "brave_search"
    source_type: str = "web_stream"
    taint: str = DEFAULT_TAINT
    dimensions: Stream11DDimensions
    coordinates: list[float]
    content_hash: str
    created_at: str
    redacted: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)
    fake_success: bool = False

    @validator("coordinates")
    def _coordinates_are_11d(cls, value: list[float]) -> list[float]:
        if len(value or []) != STREAM_11D_DIMENSION_COUNT:
            raise ValueError(f"coordinates must contain exactly {STREAM_11D_DIMENSION_COUNT} values")
        return [clamp01(item) for item in value]

    @validator("source_urls", pre=True)
    def _source_urls_list(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            return [value]
        return [str(item) for item in list(value or []) if str(item or "").strip()]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def clamp01(value: Any) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        parsed = 0.0
    if math.isnan(parsed) or math.isinf(parsed):
        return 0.0
    return max(0.0, min(parsed, 1.0))


def model_to_dict(value: Any) -> dict[str, Any]:
    if hasattr(value, "model_dump"):
        return value.model_dump()
    if hasattr(value, "dict"):
        return value.dict()
    return dict(value or {})


def redact_text(text: Any) -> tuple[str, bool]:
    value = str(text or "")
    redacted = False
    for pattern in (PRIVATE_KEY_RE, BEARER_RE, SECRET_VALUE_RE):
        updated = pattern.sub("[REDACTED_SECRET]", value)
        if updated != value:
            redacted = True
            value = updated
    return value, redacted


def redact_mapping(value: Any) -> tuple[Any, bool]:
    redacted = False
    if isinstance(value, Mapping):
        clean: dict[str, Any] = {}
        for raw_key, raw_item in value.items():
            key = str(raw_key)
            if any(marker in key.lower().replace("-", "_") for marker in SECRET_KEYWORDS):
                clean[key] = "[REDACTED_SECRET]"
                redacted = True
                continue
            clean_item, item_redacted = redact_mapping(raw_item)
            clean[key] = clean_item
            redacted = redacted or item_redacted
        return clean, redacted
    if isinstance(value, list):
        items = []
        for item in value:
            clean_item, item_redacted = redact_mapping(item)
            items.append(clean_item)
            redacted = redacted or item_redacted
        return items, redacted
    if isinstance(value, str):
        return redact_text(value)
    return value, False


def content_hash(text: Any) -> str:
    clean, _ = redact_text(text)
    return hashlib.sha256(clean.encode("utf-8", errors="ignore")).hexdigest()


def extract_urls(*values: Any) -> list[str]:
    urls: list[str] = []
    seen: set[str] = set()
    for value in values:
        for match in URL_RE.findall(str(value or "")):
            url = match.rstrip(".,;")
            if url and url not in seen:
                seen.add(url)
                urls.append(url[:1000])
    return urls


def chunk_text(text: Any, *, max_chars: int = 1800) -> list[str]:
    clean, _ = redact_text(text)
    clean = "\n".join(line.strip() for line in clean.splitlines() if line.strip())
    if not clean:
        return []
    paragraphs = re.split(r"\n{2,}|\r\n{2,}", clean)
    chunks: list[str] = []
    current = ""
    for paragraph in paragraphs:
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if len(paragraph) > max_chars:
            if current:
                chunks.append(current.strip())
                current = ""
            for start in range(0, len(paragraph), max_chars):
                chunks.append(paragraph[start : start + max_chars].strip())
            continue
        if len(current) + len(paragraph) + 2 > max_chars and current:
            chunks.append(current.strip())
            current = paragraph
        else:
            current = f"{current}\n\n{paragraph}".strip()
    if current:
        chunks.append(current.strip())
    return [item for item in chunks if item]


def score_dimensions(query: str, text: str, metadata: Mapping[str, Any] | None = None) -> Stream11DDimensions:
    metadata = metadata or {}
    query_words = set(WORD_RE.findall(str(query or "").lower()))
    text_words = set(WORD_RE.findall(str(text or "").lower()))
    overlap = len(query_words & text_words) / max(1, len(query_words))
    source_urls = metadata.get("source_urls") or []
    if isinstance(source_urls, str):
        source_urls = [source_urls]
    source_type = str(metadata.get("source_type") or "web_stream")
    taint = str(metadata.get("taint") or DEFAULT_TAINT)
    freshness = str(metadata.get("freshness") or metadata.get("stale_check") or "").lower()
    created_at = str(metadata.get("created_at") or "")
    has_recent_marker = any(marker in f"{freshness} {created_at}".lower() for marker in ("recent", "day", "week", "2026", "now"))
    stale_markers = any(marker in f"{freshness} {text}".lower() for marker in ("stale", "archived", "outdated", "verouderd"))
    return Stream11DDimensions(
        semantic=clamp01(0.25 + overlap),
        temporal=0.75 if has_recent_marker else 0.45,
        provenance=0.9 if source_urls else 0.35,
        web_stream=1.0 if "web" in source_type or "brave" in source_type else 0.25,
        user_intent=clamp01(0.35 + overlap * 0.6),
        connector=0.15 if taint == DEFAULT_TAINT else 0.45,
        strength=clamp01(0.35 + min(len(text), 1800) / 3600 + min(len(source_urls), 5) / 20),
        memory_write=1.0,
        tool_history=0.8 if str(metadata.get("tool") or metadata.get("source") or "").strip() else 0.35,
        stale_check=0.25 if stale_markers else (0.85 if has_recent_marker else 0.55),
        self_reflect=0.05,
    )


def embedding_11d(text: Any, dimensions: Stream11DDimensions | Mapping[str, Any] | None = None) -> list[float]:
    if dimensions is None:
        dimensions = score_dimensions("", str(text or ""), {})
    if isinstance(dimensions, Stream11DDimensions):
        return dimensions.coordinates()
    values = [dimensions.get(name, 0.0) for name in STREAM_11D_DIMENSION_NAMES]
    return [clamp01(item) for item in values]


def build_stream_chunk(
    *,
    query: str,
    text: str,
    source_urls: list[str] | tuple[str, ...] | None = None,
    source: str = "brave_search",
    source_type: str = "web_stream",
    taint: str = DEFAULT_TAINT,
    metadata: Mapping[str, Any] | None = None,
    created_at: str | None = None,
    dimensions: Stream11DDimensions | None = None,
) -> Stream11DChunk:
    redacted_text, text_redacted = redact_text(text)
    clean_metadata, metadata_redacted = redact_mapping(dict(metadata or {}))
    urls = list(source_urls or [])
    urls.extend(extract_urls(redacted_text))
    seen_urls: set[str] = set()
    urls = [url for url in urls if url and not (url in seen_urls or seen_urls.add(url))]
    clean_metadata["source_urls"] = urls
    clean_metadata["source_type"] = source_type
    clean_metadata["taint"] = taint
    clean_metadata["source"] = source
    created = created_at or utc_now_iso()
    clean_metadata["created_at"] = created
    dims = dimensions or score_dimensions(query, redacted_text, clean_metadata)
    digest = content_hash(json.dumps({"query": query, "text": redacted_text, "source_urls": urls}, sort_keys=True))
    return Stream11DChunk(
        chunk_id=f"stream11d_{digest[:24]}",
        query=str(query or "").strip(),
        text=redacted_text[:8000],
        source_urls=urls[:50],
        source=source,
        source_type=source_type,
        taint=taint,
        dimensions=dims,
        coordinates=dims.coordinates(),
        content_hash=digest,
        created_at=created,
        redacted=bool(text_redacted or metadata_redacted),
        metadata=dict(clean_metadata),
        fake_success=False,
    )


def parse_11d_slash(text: Any) -> dict[str, Any]:
    raw = str(text or "").strip()
    inside = raw
    if raw.startswith("/11d[") and "]" in raw:
        inside = raw[5 : raw.index("]")]
        rest = raw[raw.index("]") + 1 :].strip()
        if rest:
            inside = f"{inside}:{rest}"
    parts = [part.strip() for part in re.split(r"[:|,]", inside) if part.strip()]
    tags: list[str] = []
    query_parts: list[str] = []
    for part in parts:
        lowered = part.lower()
        if lowered in {"web", "recent", "fresh", "nieuw", "actueel", "medical", "medisch", "browser"}:
            tags.append(lowered)
        else:
            query_parts.append(part)
    if not query_parts and parts:
        query_parts = [parts[-1]]
    query = " ".join(query_parts).strip()
    if not query and "medisch" in tags:
        query = "medisch"
    filters: dict[str, Any] = {}
    if any(tag in tags for tag in ("web", "browser", "recent", "fresh", "nieuw", "actueel")):
        filters["source_type"] = "web_stream"
    if any(tag in tags for tag in ("recent", "fresh", "nieuw", "actueel")):
        filters["freshness"] = "recent"
    return {"query": query or raw, "tags": tags, "filters": filters, "fake_success": False}


def requires_self_network_approval(text: Any) -> bool:
    lowered = str(text or "").lower()
    return any(marker in lowered for marker in SELF_NETWORK_MARKERS)


def safe_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
