"""FastAPI routes for the ART-11D Bridge.

Endpoints:
- /api/art-11d/status          Bridge health and constants
- /api/art-11d/bubble/compile  Compile text into ART-aware 11D bubble
- /api/art-11d/trajectory/start   Start a new trajectory
- /api/art-11d/trajectory/append  Append a message turn
- /api/art-11d/trajectory/finish  Finish with reward and store
- /api/art-11d/cycle/start     Start a GRPO-like training cycle
- /api/art-11d/cycle/finish    Finish cycle, compute advantages
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from controller.art_11d_bridge import (
    ART11DTrajectory,
    ART11DTrainCycle,
    BubbleLanguageARTAware,
    get_art11d_status,
    store_art11d_trajectory,
)


art_11d_router = APIRouter(prefix="/api/art-11d", tags=["art-11d"])

# In-memory trajectory registry (server-side only; not a secret store)
_trajectory_registry: dict[str, ART11DTrajectory] = {}
_cycle_registry: dict[str, ART11DTrainCycle] = {}


class BubbleCompileRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=8000)


class TrajectoryStartRequest(BaseModel):
    context: dict[str, Any] = Field(default_factory=dict)


class TrajectoryAppendRequest(BaseModel):
    trajectory_id: str = Field(..., min_length=1, max_length=64)
    role: str = Field(..., min_length=1, max_length=32)
    content: str = Field(..., min_length=0, max_length=8000)
    tool_calls: list[dict[str, Any]] | None = None
    policy_version: int | None = None


class TrajectoryFinishRequest(BaseModel):
    trajectory_id: str = Field(..., min_length=1, max_length=64)
    reward: float = Field(..., ge=0.0, le=1.0)
    metadata: dict[str, Any] = Field(default_factory=dict)


class CycleStartRequest(BaseModel):
    context: dict[str, Any] = Field(default_factory=dict)


class CycleAddTrajectoryRequest(BaseModel):
    cycle_id: str = Field(..., min_length=1, max_length=64)
    trajectory_id: str = Field(..., min_length=1, max_length=64)


class CycleFinishRequest(BaseModel):
    cycle_id: str = Field(..., min_length=1, max_length=64)


def init_art_11d_routes(app: Any) -> None:
    app.include_router(art_11d_router)


# ---------------------------------------------------------------------------
# Status
# ---------------------------------------------------------------------------

@art_11d_router.get("/status")
async def art_11d_status() -> dict[str, Any]:
    return {
        **get_art11d_status(),
        "active_trajectories": len(_trajectory_registry),
        "active_cycles": len(_cycle_registry),
    }


# ---------------------------------------------------------------------------
# Bubble compiler
# ---------------------------------------------------------------------------

@art_11d_router.post("/bubble/compile")
async def art_11d_bubble_compile(req: BubbleCompileRequest) -> dict[str, Any]:
    compiler = BubbleLanguageARTAware()
    result = compiler.compile(req.text)
    return {"status": "compiled", "result": result, "fake_success": False}


# ---------------------------------------------------------------------------
# Trajectory lifecycle
# ---------------------------------------------------------------------------

@art_11d_router.post("/trajectory/start")
async def art_11d_trajectory_start(req: TrajectoryStartRequest) -> dict[str, Any]:
    trajectory = ART11DTrajectory()
    trajectory.metadata.update(req.context)
    _trajectory_registry[trajectory.trajectory_id] = trajectory
    return {
        "status": "started",
        "trajectory_id": trajectory.trajectory_id,
        "start_time": trajectory.start_time,
        "fake_success": False,
    }


@art_11d_router.post("/trajectory/append")
async def art_11d_trajectory_append(req: TrajectoryAppendRequest) -> dict[str, Any]:
    trajectory = _trajectory_registry.get(req.trajectory_id)
    if trajectory is None:
        return {"status": "error", "reason": "trajectory_not_found", "fake_success": False}
    trajectory.append(
        role=req.role,
        content=req.content,
        tool_calls=req.tool_calls,
        policy_version=req.policy_version,
    )
    return {
        "status": "appended",
        "trajectory_id": req.trajectory_id,
        "message_count": len(trajectory.messages),
        "fake_success": False,
    }


@art_11d_router.post("/trajectory/finish")
async def art_11d_trajectory_finish(req: TrajectoryFinishRequest) -> dict[str, Any]:
    trajectory = _trajectory_registry.pop(req.trajectory_id, None)
    if trajectory is None:
        return {"status": "error", "reason": "trajectory_not_found", "fake_success": False}
    trajectory.finish(reward=req.reward, **req.metadata)
    stored = store_art11d_trajectory(trajectory)
    return {
        "status": "finished",
        "trajectory_id": req.trajectory_id,
        "reward": trajectory.reward,
        "stored": stored.get("stored", False),
        "storage": stored,
        "fake_success": False,
    }


# ---------------------------------------------------------------------------
# Training cycle lifecycle
# ---------------------------------------------------------------------------

@art_11d_router.post("/cycle/start")
async def art_11d_cycle_start(req: CycleStartRequest) -> dict[str, Any]:
    cycle = ART11DTrainCycle()
    cycle.metadata.update(req.context)
    _cycle_registry[cycle.cycle_id] = cycle
    return {
        "status": "started",
        "cycle_id": cycle.cycle_id,
        "created_at": cycle.created_at,
        "fake_success": False,
    }


@art_11d_router.post("/cycle/add-trajectory")
async def art_11d_cycle_add_trajectory(req: CycleAddTrajectoryRequest) -> dict[str, Any]:
    cycle = _cycle_registry.get(req.cycle_id)
    if cycle is None:
        return {"status": "error", "reason": "cycle_not_found", "fake_success": False}
    trajectory = _trajectory_registry.get(req.trajectory_id)
    if trajectory is None:
        # Try to load from storage? For now, require active trajectory.
        return {"status": "error", "reason": "trajectory_not_found", "fake_success": False}
    cycle.add_trajectory(trajectory)
    return {
        "status": "added",
        "cycle_id": req.cycle_id,
        "trajectory_id": req.trajectory_id,
        "cycle_trajectory_count": len(cycle.trajectories),
        "fake_success": False,
    }


@art_11d_router.post("/cycle/finish")
async def art_11d_cycle_finish(req: CycleFinishRequest) -> dict[str, Any]:
    cycle = _cycle_registry.pop(req.cycle_id, None)
    if cycle is None:
        return {"status": "error", "reason": "cycle_not_found", "fake_success": False}
    result = cycle.finish()
    return {
        "status": "finished",
        "cycle_id": req.cycle_id,
        "result": result,
        "fake_success": False,
    }


# ---------------------------------------------------------------------------
# Helpers for other backend modules
# ---------------------------------------------------------------------------

def get_active_trajectory(trajectory_id: str) -> ART11DTrajectory | None:
    return _trajectory_registry.get(trajectory_id)


def get_active_cycle(cycle_id: str) -> ART11DTrainCycle | None:
    return _cycle_registry.get(cycle_id)
