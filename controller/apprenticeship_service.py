"""CPU-friendly Guided Behavioral Apprenticeship service for Ouroboros.

Wraps ``ouroboros_learning.training_loop`` with strict workspace path guards,
local-only Ollama or deterministic mock adapters, hardware awareness, and
optional Hippocampus indexing of approved distilled memory rules.
"""

from __future__ import annotations

import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def workspace_root() -> Path:
    configured = os.getenv("WINTRIP_WORKSPACE") or os.getenv("WORKSPACE_ROOT") or "/workspace"
    root = Path(configured)
    if not root.exists():
        root = Path(__file__).resolve().parents[1]
    return root.resolve()


def has_cuda_gpu() -> bool:
    """Fast, non-blocking check for local NVIDIA GPU availability."""
    if Path("/dev/nvidia0").exists():
        return True
    return bool(shutil.which("nvidia-smi"))


def list_scenarios(root: Path | None = None) -> list[dict[str, str]]:
    base = (root or workspace_root()).resolve()
    scenarios_dir = base / "scenarios"
    if not scenarios_dir.is_dir():
        return []
    items: list[dict[str, str]] = []
    for path in sorted(scenarios_dir.glob("*.y*ml")):
        if path.is_file():
            items.append({
                "id": path.stem,
                "name": path.name,
                "path": f"scenarios/{path.name}",
            })
    return items


def _resolve_scenario_path(scenario: str, root: Path) -> Path:
    scenarios_dir = (root / "scenarios").resolve()
    raw = str(scenario or "").strip()
    if not raw:
        raise ValueError("scenario is required")
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = (root / candidate) if raw.startswith("scenarios/") else (scenarios_dir / candidate)
    resolved = candidate.resolve()
    if scenarios_dir not in resolved.parents or not resolved.is_file():
        raise ValueError(f"Scenario must be an existing file inside scenarios/: {raw}")
    return resolved


def _read_recent_cycles(root: Path, limit: int = 15) -> list[dict[str, Any]]:
    log_path = root / "logs" / "learning_cycles.jsonl"
    if not log_path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    try:
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        for line in lines[-max(1, limit):]:
            line = line.strip()
            if not line:
                continue
            item = json.loads(line)
            if isinstance(item, dict):
                rows.append({
                    "cycle_id": item.get("cycle_id"),
                    "created_at": item.get("created_at"),
                    "status": item.get("status"),
                    "scenario_id": (item.get("scenario") or {}).get("id"),
                    "adapter": (item.get("model_adapter") or {}).get("name"),
                    "model": (item.get("model_adapter") or {}).get("model"),
                    "rule_count": len(item.get("memory_rules") or []),
                })
    except Exception:
        return []
    return rows


def _read_memory_rules(root: Path) -> list[dict[str, Any]]:
    rules_dir = root / "memory_rules"
    if not rules_dir.is_dir():
        return []
    summary: list[dict[str, Any]] = []
    for path in sorted(rules_dir.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            items = data if isinstance(data, list) else (data.get("rules") if isinstance(data, dict) else [])
            summary.append({
                "file": f"memory_rules/{path.name}",
                "scenario_id": path.stem,
                "count": len(items) if isinstance(items, list) else 0,
            })
        except Exception:
            continue
    return summary


def get_apprenticeship_status(root: Path | None = None) -> dict[str, Any]:
    base = (root or workspace_root()).resolve()
    gpu = has_cuda_gpu()
    scenarios = list_scenarios(base)
    rules = _read_memory_rules(base)
    cycles = _read_recent_cycles(base, limit=15)
    passed = sum(1 for c in cycles if str(c.get("status") or "").lower() == "pass")
    return {
        "status": "online" if scenarios else "no_scenarios",
        "mode": "guided_behavioral_apprenticeship",
        "hardware": {
            "gpu_available": gpu,
            "recommended_method": "unsloth" if gpu else "apprenticeship",
            "reason": (
                "NVIDIA GPU gedetecteerd."
                if gpu
                else "CPU-only server zonder CUDA GPU; Guided Behavioral Apprenticeship is de aanbevolen lokale leermethode."
            ),
        },
        "scenario_count": len(scenarios),
        "scenarios": scenarios,
        "memory_rule_files": rules,
        "total_memory_rules": sum(int(item.get("count") or 0) for item in rules),
        "recent_cycles": cycles,
        "recent_pass_count": passed,
        "local_only": True,
        "fake_success": False,
    }


def _sync_rules_to_hippocampus(scenario_id: str, rules: list[dict[str, Any]]) -> dict[str, Any]:
    if not rules:
        return {"stored": False, "count": 0, "reason": "no_rules"}
    try:
        from controller.knowledge_base import KnowledgeBase

        kb = KnowledgeBase()
        stored = 0
        for idx, rule in enumerate(rules):
            if not isinstance(rule, dict):
                continue
            text = str(rule.get("rule") or rule.get("guidance") or rule.get("summary") or "").strip()
            if not text:
                continue
            kb.add_memory(
                text=f"[Apprenticeship Rule: {scenario_id}] {text}",
                metadata={
                    "type": "memory_rule",
                    "doc_type": "distilled_memory_rule",
                    "scenario_id": str(scenario_id),
                    "rule_index": idx,
                    "source": "ouroboros_learning",
                    "language": "nl",
                    "stored_at": datetime.now(timezone.utc).isoformat(),
                },
            )
            stored += 1
        return {"stored": stored > 0, "count": stored, "reason": "ok"}
    except Exception as exc:
        return {"stored": False, "count": 0, "reason": str(exc)[:240]}


def run_apprenticeship(
    *,
    scenario: str = "scenarios/virus_popup.yaml",
    adapter: str = "mock",
    model: str = "",
    sync_to_hippocampus: bool = False,
    root: Path | None = None,
) -> dict[str, Any]:
    """Run one or all guided behavioral apprenticeship cycles safely."""
    from ouroboros_learning.training_loop import run_training_cycle

    base = (root or workspace_root()).resolve()
    clean_adapter = str(adapter or "mock").strip()
    if clean_adapter == "ollama" and str(model or "").strip():
        clean_adapter = f"ollama:{str(model).strip()}"
    elif clean_adapter == "ollama":
        try:
            from controller.ollama_router import select_ollama_model

            chosen = select_ollama_model(role="default")
            if chosen:
                clean_adapter = f"ollama:{chosen}"
        except Exception:
            pass

    if str(scenario or "").strip().lower() == "all":
        targets = [_resolve_scenario_path(item["path"], base) for item in list_scenarios(base)]
    else:
        targets = [_resolve_scenario_path(scenario, base)]

    if not targets:
        return {
            "status": "error",
            "reason": "Geen scenario's gevonden in scenarios/.",
            "cycles": [],
            "fake_success": False,
        }

    cycles: list[dict[str, Any]] = []
    hippocampus_synced = 0
    for target in targets:
        event = run_training_cycle(target, output_root=base, adapter_name=clean_adapter)
        sync_res = {"stored": False, "count": 0, "reason": "skipped"}
        if sync_to_hippocampus and str(event.get("status") or "").lower() == "pass":
            sync_res = _sync_rules_to_hippocampus(
                str((event.get("scenario") or {}).get("id") or target.stem),
                list(event.get("memory_rules") or []),
            )
            hippocampus_synced += int(sync_res.get("count") or 0)
        cycles.append({
            "cycle_id": event.get("cycle_id"),
            "scenario_id": (event.get("scenario") or {}).get("id"),
            "status": event.get("status"),
            "adapter": event.get("model_adapter"),
            "memory_rules_count": len(event.get("memory_rules") or []),
            "artifacts": event.get("artifacts"),
            "hippocampus_sync": sync_res,
        })

    passed = sum(1 for item in cycles if str(item.get("status") or "").lower() == "pass")
    return {
        "status": "completed",
        "total_cycles": len(cycles),
        "passed_cycles": passed,
        "hippocampus_rules_synced": hippocampus_synced,
        "cycles": cycles,
        "local_only": True,
        "runtime_actions": [],
        "external_calls": [],
        "fake_success": False,
    }
