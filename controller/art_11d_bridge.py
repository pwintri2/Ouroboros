"""ART-11D Bridge: Agent Reinforcement Trainer concepts mapped to Ouroboros 11D.

This module translates OpenPipe ART patterns (trajectories, rollouts, rewards,
policy versions) into the native 11D metadata/geometry/resonance stack. It does
NOT import the external ART package; instead it re-implements the minimal
contract needed so Ouroboros can speak the same RL vocabulary locally.

Safety:
- No shell commands, no network calls, no file mutations outside approved paths.
- All storage goes through the existing ChromaDB training collection or
  JSONL audit logs.
- Secrets are redacted before any payload is persisted.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence


APPROVAL_PHRASE = "Akkoord"
MAX_TRAJECTORY_MESSAGES = 48
MAX_MESSAGE_CHARS = 4000
SECRET_RE = re.compile(
    r"(?i)(api[_-]?key|bearer|token|password|passwd|secret|authorization)\s*[:=]\s*['\"]?[^'\"\s,}]+"
)


@dataclass
class ART11DMessage:
    """One turn in an ART-style trajectory, enriched with 11D resonance."""

    role: str
    content: str
    tool_calls: list[dict[str, Any]] | None = None
    metrics: dict[str, float | int | bool] = field(default_factory=dict)
    policy_version: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "content": _redact(_clip(self.content, MAX_MESSAGE_CHARS)),
            "tool_calls": self.tool_calls or [],
            "metrics": self.metrics,
            "policy_version": self.policy_version,
        }


@dataclass
class ART11DTrajectory:
    """An ART trajectory living inside the 11D bubble.

    Attributes:
        messages: Ordered list of ART11DMessage turns.
        reward: Scalar reward assigned at trajectory finish (0..1 clamped).
        metadata: 11D-layered metadata dict (auto-populated on finish).
        metrics: Timing, token, and custom metrics.
        logs: Human-readable trace lines.
        start_time: ISO timestamp when the trajectory began.
        finish_time: ISO timestamp when finish() was called.
    """

    messages: list[ART11DMessage] = field(default_factory=list)
    reward: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)
    metrics: dict[str, float | int | bool] = field(default_factory=dict)
    logs: list[str] = field(default_factory=list)
    start_time: str = field(default_factory=lambda: _utc_now())
    finish_time: str | None = None
    trajectory_id: str = field(default_factory=lambda: f"art11d_{uuid.uuid4().hex[:16]}")

    def log(self, message: str) -> None:
        self.logs.append(f"{_utc_now()} {message}")

    def append(self, role: str, content: str, **kwargs: Any) -> ART11DMessage:
        msg = ART11DMessage(role=role, content=content, **kwargs)
        self.messages.append(msg)
        if len(self.messages) > MAX_TRAJECTORY_MESSAGES:
            self.messages = self.messages[-MAX_TRAJECTORY_MESSAGES:]
        return msg

    def finish(self, reward: float | None = None, **metadata: Any) -> dict[str, Any]:
        if reward is not None:
            self.reward = _clamp01(reward)
        self.finish_time = _utc_now()
        duration_seconds = _duration(self.start_time, self.finish_time)
        self.metrics.setdefault("duration_seconds", duration_seconds)
        self.metrics.setdefault("message_count", len(self.messages))
        self.metadata.update(metadata)
        self.metadata.update(self._build_11d_metadata())
        return self.to_dict()

    def to_dict(self) -> dict[str, Any]:
        return {
            "trajectory_id": self.trajectory_id,
            "start_time": self.start_time,
            "finish_time": self.finish_time,
            "reward": round(_clamp01(self.reward), 6),
            "messages": [m.to_dict() for m in self.messages],
            "metrics": self.metrics,
            "logs": self.logs,
            "metadata": self.metadata,
        }

    def _build_11d_metadata(self) -> dict[str, Any]:
        """Project this trajectory onto the canonical 11D layers."""
        dream_hz = _dream_hz(self.trajectory_id)
        radius = _radius_from_reward(self.reward)
        try:
            from controller.stream.geometry_11d import bereken_11d_bol

            volume, oppervlakte = bereken_11d_bol(radius)
        except Exception:
            volume = oppervlakte = 0.0
        return {
            "dimension_count": 11,
            "d1_physical_body": "art_trajectory",
            "d2_physical_source": "art_11d_bridge",
            "d3_physical_container": "wintrip_training_11d",
            "d4_chronology": self.start_time,
            "d5_persona_actor": "ouroboros",
            "d6_persona_intent": "observe_orient_decide_act_reflect",
            "d7_persona_relation": "wintrip_art_11d_training",
            "d8_karmic_taint": "local_redacted:auto_learnable",
            "d9_resonance_frequency": f"{dream_hz:.6f}Hz",
            "d10_resonance_score": f"{self.reward:.6f}:importance={_importance(self.reward):.1f}",
            "d11_field": f"ouroboros_field:art_11d:{self.trajectory_id}",
            "art_radius": round(radius, 6),
            "art_volume": round(volume, 6),
            "art_oppervlakte": round(oppervlakte, 6),
        }


class BubbleLanguageARTAware:
    """11D Bubble Language compiler that is aware of ART RL vocabulary.

    Translates text/intent into 11D geometric embeddings while understanding
    ART concepts: trajectory, rollout, reward, policy, GRPO, distillation.
    """

    ART_KEYWORDS: tuple[str, ...] = (
        "trajectory", "rollout", "reward", "policy", "grpo", "distillation",
        "lora", "checkpoint", "inference", "training", "completion",
        "tool_call", "guided", "freeze", "student", "teacher",
    )

    def __init__(self) -> None:
        self._keyword_hash = {kw: _stable_hash(kw) for kw in self.ART_KEYWORDS}

    def compile(self, text: str) -> dict[str, Any]:
        """Compile text into an ART-aware 11D bubble representation."""
        clean = str(text or "").lower()
        matched_keywords = [kw for kw in self.ART_KEYWORDS if kw in clean]
        keyword_vector = self._keyword_vector(matched_keywords)
        geometry = self._geometry_from_text(text)
        matrix = geometry.get("matrix")
        # Convert numpy arrays to plain Python lists for JSON serialization
        if matrix is not None:
            try:
                matrix = matrix.tolist()
            except AttributeError:
                pass
        return {
            "type": "art_11d_bubble",
            "input": _redact(_clip(text, 2000)),
            "matched_keywords": matched_keywords,
            "keyword_vector": keyword_vector,
            "geometry": {**geometry, "matrix": matrix},
            "art_awareness_score": round(len(matched_keywords) / len(self.ART_KEYWORDS), 4),
            "dimension_count": 11,
            "compiled_at": _utc_now(),
        }

    def _keyword_vector(self, matched: list[str]) -> list[float]:
        """Map matched ART keywords to an 11D vector slice."""
        vector = [0.0] * 11
        for kw in matched:
            h = self._keyword_hash.get(kw, 0)
            for i in range(11):
                vector[i] += ((h >> (i * 2)) & 0x3) / 3.0
        norm = math.sqrt(sum(v * v for v in vector)) or 1.0
        return [round(v / norm, 6) for v in vector]

    def _geometry_from_text(self, text: str) -> dict[str, Any]:
        """Build 11D geometry from text using the existing light-language path."""
        try:
            from ouroboros_esoteric.light_language import LightLanguageCompiler

            compiler = LightLanguageCompiler()
            matrix = compiler.compile_to_geometry(text)
            return {
                "matrix": matrix,
                "source": "light_language_compiler",
                "resonant": compiler.validate_resonance(528.0, target_frequency=528.0, tolerance=0.1),
            }
        except Exception as exc:
            digest = hashlib.sha256(text.encode("utf-8")).digest()
            values = [round((digest[i] / 255.0) * 2.0 - 1.0, 6) for i in range(11)]
            return {
                "matrix": values,
                "source": "fallback_hash",
                "resonant": True,
                "fallback_reason": str(exc),
            }


@dataclass
class ART11DTrainCycle:
    """One GRPO-inspired training cycle inside the 11D bubble.

    Not a real GPU trainer; it produces inspectable learner/critic/reflection
    artifacts compatible with the existing ouroboros_learning pipeline.
    """

    cycle_id: str = field(default_factory=lambda: f"art11d_cycle_{uuid.uuid4().hex[:12]}")
    trajectories: list[ART11DTrajectory] = field(default_factory=list)
    group_reward_mean: float = 0.0
    group_reward_std: float = 0.0
    advantage: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=lambda: _utc_now())

    def add_trajectory(self, trajectory: ART11DTrajectory) -> None:
        self.trajectories.append(trajectory)

    def compute_group_statistics(self) -> dict[str, float]:
        rewards = [t.reward for t in self.trajectories if t.finish_time is not None]
        if not rewards:
            return {"mean": 0.0, "std": 0.0, "count": 0.0}
        mean = sum(rewards) / len(rewards)
        variance = sum((r - mean) ** 2 for r in rewards) / len(rewards)
        self.group_reward_mean = mean
        self.group_reward_std = math.sqrt(variance)
        return {"mean": round(mean, 6), "std": round(self.group_reward_std, 6), "count": len(rewards)}

    def compute_advantages(self) -> list[dict[str, Any]]:
        """Return per-trajectory advantage (reward - group_mean) / (std + epsilon)."""
        stats = self.compute_group_statistics()
        epsilon = 1e-6
        results: list[dict[str, Any]] = []
        for t in self.trajectories:
            if t.finish_time is None:
                continue
            advantage = (t.reward - self.group_reward_mean) / (self.group_reward_std + epsilon)
            t.metrics["art_advantage"] = round(advantage, 6)
            t.metrics["art_group_mean"] = round(self.group_reward_mean, 6)
            results.append({"trajectory_id": t.trajectory_id, "advantage": round(advantage, 6)})
        return results

    def finish(self) -> dict[str, Any]:
        advantages = self.compute_advantages()
        self.metadata.update({
            "cycle_id": self.cycle_id,
            "created_at": self.created_at,
            "finished_at": _utc_now(),
            "trajectory_count": len(self.trajectories),
            "group_statistics": self.compute_group_statistics(),
            "advantages": advantages,
            "art_contract": "grpo_like_group_relative_advantage",
        })
        return {
            "cycle_id": self.cycle_id,
            "metadata": self.metadata,
            "trajectories": [t.to_dict() for t in self.trajectories],
        }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _clip(value: Any, limit: int = 4000) -> str:
    text = str(value or "")
    return text if len(text) <= limit else text[:limit] + "\n...[truncated]"


def _redact(text: str) -> str:
    redacted = str(text or "")
    redacted = SECRET_RE.sub(lambda match: f"{match.group(1)}=[REDACTED]", redacted)
    redacted = re.sub(r"(?i)authorization:\s*bearer\s+[A-Za-z0-9._\\-]+", "authorization: bearer [REDACTED]", redacted)
    return redacted


def _clamp01(value: float) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        v = 0.0
    if math.isnan(v):
        v = 0.0
    return max(0.0, min(1.0, v))


def _dream_hz(seed: str) -> float:
    digest = hashlib.sha256(str(seed).encode("utf-8")).hexdigest()
    try:
        raw = int(digest[:8], 16)
    except ValueError:
        raw = 0
    return round(418.0 + (raw / 0xFFFFFFFF) * 14.0, 6)


def _radius_from_reward(reward: float) -> float:
    """Map 0..1 reward to 1..11 radius."""
    return 1.0 + _clamp01(reward) * 10.0


def _importance(reward: float) -> float:
    return 1.0 + _clamp01(reward) * 4.0


def _stable_hash(text: str) -> int:
    return int(hashlib.sha256(text.encode("utf-8")).hexdigest()[:8], 16)


def _duration(start: str, finish: str) -> float:
    try:
        t0 = datetime.fromisoformat(start.replace("Z", "+00:00"))
        t1 = datetime.fromisoformat(finish.replace("Z", "+00:00"))
        return (t1 - t0).total_seconds()
    except Exception:
        return 0.0


# ---------------------------------------------------------------------------
# Persistence helpers (use existing training infrastructure)
# ---------------------------------------------------------------------------

def store_art11d_trajectory(trajectory: ART11DTrajectory) -> dict[str, Any]:
    """Store one ART-11D trajectory in the local training collection."""
    payload = trajectory.to_dict()
    document = json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2)
    digest = hashlib.sha256(document.encode("utf-8", errors="replace")).hexdigest()
    metadata = payload.get("metadata") or {}
    metadata.update({
        "type": "art11d_trajectory",
        "source": "art_11d_bridge",
        "source_type": "art_11d_bridge",
        "approval_status": "auto_local",
        "learnable": True,
        "audit_only": False,
        "trust_level": "local_redacted_art_trace",
        "taint": "local_redacted",
        "content_hash": digest,
        "ingested_at": _utc_now(),
    })
    try:
        from controller.knowledge_acquisition import store_knowledge_record
        stored = store_knowledge_record(document, metadata)
    except Exception as exc:
        return {"status": "error", "stored": False, "reason": str(exc)[:500], "fake_success": False}
    return {**stored, "record_type": "art11d_trajectory", "fake_success": False}


def get_art11d_status() -> dict[str, Any]:
    """Return runtime status of the ART-11D bridge."""
    try:
        from controller.stream.geometry_11d import UNIT_11D_BALL_VOLUME, UNIT_11D_BALL_SURFACE
        geometry_constants = {
            "unit_volume": round(UNIT_11D_BALL_VOLUME, 6),
            "unit_surface": round(UNIT_11D_BALL_SURFACE, 6),
        }
    except Exception:
        geometry_constants = {"unit_volume": 0.0, "unit_surface": 0.0}
    return {
        "status": "online",
        "bridge": "art_11d_bridge",
        "version": "1.0",
        "art_keywords": list(BubbleLanguageARTAware.ART_KEYWORDS),
        "geometry_constants": geometry_constants,
        "fake_success": False,
    }
