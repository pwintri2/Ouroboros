"""FastAPI routes for the canonical 11D stream memory."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from controller.stream_11d_ingest import ingest_web_stream
from controller.stream_11d_memory import query_stream_memory, stream_11d_status


class StreamIngestRequest(BaseModel):
    query: str
    limit: int = Field(5, ge=1, le=20)
    llm_context: bool = True
    store: bool = True
    approval: str = ""
    raw_response: dict[str, Any] | None = None


class StreamQueryRequest(BaseModel):
    query: str
    limit: int = Field(5, ge=1, le=25)
    filters: dict[str, Any] = Field(default_factory=dict)


router = APIRouter(tags=["stream_11d"])


@router.get("/api/ouroboros/memory/stream_status", include_in_schema=False)
@router.get("/memory/stream_status")
async def memory_stream_status() -> dict[str, Any]:
    return stream_11d_status()


@router.post("/api/ouroboros/memory/stream_ingest", include_in_schema=False)
@router.post("/memory/stream_ingest")
async def memory_stream_ingest(req: StreamIngestRequest) -> dict[str, Any]:
    return ingest_web_stream(
        req.query,
        limit=req.limit,
        llm_context=req.llm_context,
        raw_response=req.raw_response,
        store=req.store,
        approval=req.approval,
    )


@router.post("/api/ouroboros/memory/stream_query", include_in_schema=False)
@router.post("/memory/stream_query")
async def memory_stream_query(req: StreamQueryRequest) -> dict[str, Any]:
    return query_stream_memory(req.query, limit=req.limit, filters=req.filters)


def init_stream_11d_routes(app: Any) -> None:
    app.include_router(router)
