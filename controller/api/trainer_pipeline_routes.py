# controller/api/trainer_pipeline_routes.py
# API endpoints for the Roo/Trainer pipeline integration.

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import Any

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from pydantic import BaseModel, Field

from controller.blue_brain_adapter import get_blue_brain_status, run_blue_brain_training, setup_blue_brain_env
from controller.codex_agent import (
    codex_agent_chat,
    get_codex_agent_memory,
    get_codex_agent_status,
    record_frontend_event,
)
from controller.codeneuron_adapter import (
    get_codeneuron_pocket_map,
    get_codeneuron_status,
    index_codeneuron,
    search_codeneuron,
)
from controller.codex_registry import call_codex_function, get_codex_monitor, get_codex_registry_status, list_codex_functions
from controller.agentic_crawler import (
    crawl_filesystem,
    crawl_settings,
    crawl_system_logs,
    get_agentic_crawler_status,
    propose_cross_service_action,
)
from controller.ecosystem_knowledge_ingest import get_ecosystem_knowledge_status, ingest_ecosystem_knowledge
from controller.ecosystem_status import get_ecosystem_status
from controller.google_workspace_adapter import GoogleWorkspaceAdapter, get_google_workspace_status
from controller.host_program_inventory import get_host_program_inventory_status, scan_host_program_inventory
from controller.host_sensory_adapter import get_host_sensory_status, snapshot_host_sensory
from controller.litgpt_adapter import get_litgpt_status, run_litgpt_lora_finetune, merge_lora_weights, setup_litgpt_env
from controller.local_machine_profile import get_local_machine_status, snapshot_local_machine
from controller.microsoft_graph_adapter import MicrosoftGraphAdapter, get_microsoft_graph_status
from controller.popos_diagnostics_adapter import get_popos_diagnostics_status, run_popos_diagnostics
from controller.rclone_drive_adapter import RcloneDriveAdapter, get_rclone_drive_status
from controller.sharepoint_pnp_adapter import SharePointPnPAdapter, get_sharepoint_status
from controller.knowledge_acquisition import (
    DEFAULT_GEMMA_MODEL,
    get_knowledge_acquisition_status,
    index_knowledge_list,
    run_knowledge_tick,
)
from controller.learning_accelerator import accelerate_learning
from controller.model_artifacts import (
    get_artifacts_summary,
    list_artifacts,
    register_ollama_model,
    register_artifact,
    update_model_online_status,
)
from controller.ouroboros_independence import compute_independence_score
from controller.project_context import (
    get_changed_files,
    get_context_summary,
    get_file_tree,
    get_project_structure_summary,
    get_test_files,
)
from controller.roo_manifest import get_roo_status, get_tool_schema, list_all_modes, list_all_tools
from controller.roo_tools import (
    apply_patch,
    apply_patch_preview,
    ask_followup_question,
    attempt_completion,
    execute_command,
    list_files,
    read_file,
    search_files,
    write_file,
    write_file_preview,
)
from controller.safe_shell import workspace_root
from controller.rotating_blue_brain import (
    get_rotating_status,
    run_rotation_tick,
    start_rotating_training,
    stop_rotating_training,
)
from controller.streaming_consciousness_adapter import (
    export_streaming_dataset,
    get_streaming_status,
    run_streaming_tick,
    start_streaming_consciousness,
    stop_streaming_consciousness,
)
from controller.trainer_jobs import (
    JobState,
    TrainerMethod,
    create_job,
    delete_job,
    get_job,
    get_pipeline_status,
    list_jobs,
    set_dataset_info,
    set_ollama_model,
    update_job_state,
)
from controller.training_dataset_builder import build_dataset, count_approved_records, preview_dataset
from controller.training_curriculum import curriculum_status, list_curricula
from controller.trainer_continuous import (
    get_continuous_status,
    notify_browser_training_record,
    run_continuous_tick,
    start_continuous_training,
    stop_continuous_training,
)
from controller.unsloth_adapter import export_to_gguf, generate_modelfile, get_unsloth_status, run_unsloth_sft_training, setup_unsloth_env
from controller.api.training_routes import (
    BrowserTrainingRequest,
    _preview_payload,
    _remember_event,
    _safe_total_count,
    _store_training_snapshot,
)


trainer_pipeline_router = APIRouter(prefix="/trainer", tags=["trainer-pipeline"])
roo_tools_router = APIRouter(prefix="/roo", tags=["roo-tools"])
project_context_router = APIRouter(prefix="/context", tags=["project-context"])
_TRAINING_JOBS_IN_FLIGHT: set[str] = set()
_TRAINING_JOBS_LOCK = threading.Lock()


# ============================================================================
# Trainer Pipeline Routes
# ============================================================================


class CreateJobRequest(BaseModel):
    base_model: str = Field(..., min_length=1, max_length=256)
    method: TrainerMethod = Field(default=TrainerMethod.LITGPT)
    lora_r: int = Field(default=8, ge=1, le=64)
    lora_alpha: int = Field(default=16, ge=1, le=128)
    lora_dropout: float = Field(default=0.05, ge=0.0, le=0.5)
    learning_rate: float = Field(default=2e-4, ge=1e-6, le=1e-2)
    batch_size: int = Field(default=4, ge=1, le=32)
    epochs: int = Field(default=3, ge=1, le=50)
    description: str = Field(default="", max_length=1024)
    blue_samples: int = Field(default=10_000, ge=100, le=200_000)
    blue_estimators: int = Field(default=300, ge=10, le=2_000)
    blue_max_depth: int | None = Field(default=12, ge=1, le=100)
    blue_random_state: int = Field(default=42, ge=0, le=1_000_000)


class UpdateJobStateRequest(BaseModel):
    job_id: str = Field(..., min_length=1)
    new_state: JobState = Field(...)
    log_entry: str = Field(default="", max_length=2048)
    error: str | None = Field(default=None, max_length=2048)


class SetDatasetInfoRequest(BaseModel):
    job_id: str = Field(..., min_length=1)
    dataset_path: str = Field(..., min_length=1)
    record_count: int = Field(default=0, ge=0)


class StartTrainingRequest(BaseModel):
    job_id: str = Field(..., min_length=1)
    approval: str = Field(..., min_length=1)
    quantize: str | None = Field(default=None, max_length=32)
    background: bool = Field(default=True)
    build_dataset_if_missing: bool = Field(default=True)


class BuildDatasetRequest(BaseModel):
    output_path: str = Field(..., min_length=1)
    format: str = Field(default="chat", pattern="^(chat|completion|text)$")
    max_records: int = Field(default=1000, ge=1, le=10000)
    include_system_prompt: bool = Field(default=True)


class ApprovalRequest(BaseModel):
    approval: str = Field(..., min_length=1)


class CodeNeuronIndexRequest(BaseModel):
    max_files: int = Field(default=1500, ge=1, le=10000)
    max_bytes_per_file: int = Field(default=50000, ge=1024, le=250000)


class ContinuousStartRequest(BaseModel):
    approval: str = Field(..., min_length=1)
    methods: list[TrainerMethod] = Field(default_factory=lambda: [TrainerMethod.LITGPT, TrainerMethod.UNSLOOTH])
    interval_seconds: int = Field(default=300, ge=1, le=86400)
    execute_training: bool = Field(default=False)
    litgpt_base_model: str = Field(default="llama3.2:latest", min_length=1, max_length=256)
    unsloth_base_model: str = Field(default="unsloth/tinyllama-bnb-4bit", min_length=1, max_length=256)
    max_records: int = Field(default=1000, ge=1, le=10000)
    run_immediately: bool = Field(default=False)


class ContinuousTickRequest(BaseModel):
    approval: str = Field(default="", max_length=64)
    force: bool = Field(default=False)
    execute_training: bool = Field(default=False)
    methods: list[TrainerMethod] | None = Field(default=None)
    max_records: int | None = Field(default=None, ge=1, le=10000)


class TrainerBrowserIngestRequest(BrowserTrainingRequest):
    notify_continuous: bool = Field(default=True)
    trigger_tick: bool = Field(default=False)
    execute_training: bool = Field(default=False)
    methods: list[TrainerMethod] | None = Field(default=None)


class RotatingBlueStartRequest(BaseModel):
    approval: str = Field(..., min_length=1)
    n_samples: int = Field(default=1000, ge=100, le=200000)
    interval_seconds: float = Field(default=120, ge=0, le=86400)
    max_rotations: int = Field(default=0, ge=0, le=1000000000)
    cpu_clock_mode: bool = Field(default=False)
    clock_divisor: int = Field(default=100000, ge=1, le=1000000000)
    max_rotation_hz: int = Field(default=20000, ge=1, le=2000000)
    train_every_rotations: int = Field(default=10000, ge=1, le=10000000)
    clock_burst_seconds: float = Field(default=0.05, ge=0.001, le=1.0)
    n_estimators: int = Field(default=120, ge=10, le=2000)
    max_depth: int | None = Field(default=12, ge=1, le=100)
    random_state: int = Field(default=42, ge=0, le=1000000)
    test_size: float = Field(default=0.2, ge=0.05, le=0.5)
    target_accuracy: float = Field(default=0.9, ge=0.0, le=1.0)
    target_f1: float = Field(default=0.9, ge=0.0, le=1.0)
    run_immediately: bool = Field(default=False)


class RotatingBlueTickRequest(BaseModel):
    approval: str = Field(..., min_length=1)
    force: bool = Field(default=True)


class StreamingConsciousnessStartRequest(BaseModel):
    approval: str = Field(..., min_length=1)
    n_samples: int = Field(default=8000, ge=100, le=200000)
    seed: int = Field(default=42, ge=0, le=1000000)
    interval_seconds: float = Field(default=0.2, ge=0.01, le=3600)
    steps_per_tick: int = Field(default=25, ge=1, le=5000)
    max_steps: int = Field(default=0, ge=0, le=100000000)
    run_immediately: bool = Field(default=False)
    reset: bool = Field(default=False)


class StreamingConsciousnessTickRequest(BaseModel):
    approval: str = Field(..., min_length=1)
    force: bool = Field(default=True)
    steps: int | None = Field(default=None, ge=1, le=5000)


class StreamingConsciousnessExportRequest(BaseModel):
    approval: str = Field(..., min_length=1)
    n_samples: int = Field(default=1000, ge=1, le=100000)
    path: str | None = Field(default=None, max_length=1024)


class CodexCallRequest(BaseModel):
    approval: str = Field(..., min_length=1)
    function: str = Field(..., min_length=1, max_length=256)
    args: list[Any] = Field(default_factory=list)
    kwargs: dict[str, Any] = Field(default_factory=dict)
    timeout_seconds: int = Field(default=5, ge=1, le=30)


class CodexAgentChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=8000)
    approval: str = Field(default="", max_length=64)
    auto_extend: bool = Field(default=False)
    execute: bool = Field(default=True)


class KnowledgeIndexRequest(BaseModel):
    approval: str = Field(..., min_length=1)
    path: str | None = Field(default=None, max_length=1024)


class KnowledgeTickRequest(BaseModel):
    approval: str = Field(..., min_length=1)
    mode: str = Field(default="both", pattern="^(both|gemma|browser|brave|gemma_brave|all)$")
    max_topics: int = Field(default=3, ge=1, le=10)
    start_index: int | None = Field(default=None, ge=0)
    model: str = Field(default="gemma4:latest", min_length=1, max_length=256)


class AccelerateLearningRequest(BaseModel):
    approval: str = Field(..., min_length=1)
    knowledge_mode: str = Field(default="gemma_brave", pattern="^(off|gemma|browser|brave|both|gemma_brave|all)$")
    knowledge_topics: int = Field(default=3, ge=0, le=10)
    knowledge_passes: int = Field(default=3, ge=1, le=5)
    start_index: int | None = Field(default=None, ge=0)
    model: str = Field(default=DEFAULT_GEMMA_MODEL, min_length=1, max_length=256)
    continuous_methods: list[TrainerMethod] = Field(default_factory=lambda: [TrainerMethod.LITGPT, TrainerMethod.UNSLOOTH])
    execute_training: bool = Field(default=False)
    max_records: int = Field(default=1000, ge=1, le=10000)


class EcosystemKnowledgeIngestRequest(BaseModel):
    approval: str = Field(..., min_length=1)
    path: str | None = Field(default=None, max_length=2048)
    max_topics: int = Field(default=500, ge=1, le=5000)


class PopOSDiagnosticsRequest(BaseModel):
    approval: str = Field(..., min_length=1)
    commands: list[str] | None = Field(default=None)


class CrawlerFilesystemRequest(BaseModel):
    approval: str = Field(..., min_length=1)
    paths: list[str] | None = Field(default=None)
    max_files: int = Field(default=200, ge=1, le=5000)
    include_content: bool = Field(default=False)


class CrawlerLogRequest(BaseModel):
    approval: str = Field(..., min_length=1)
    max_lines: int = Field(default=200, ge=1, le=1000)


class CrossServiceProposalRequest(BaseModel):
    findings: list[dict[str, Any]] = Field(default_factory=list)
    target_service: str = Field(default="sharepoint", max_length=64)


class HostProgramInventoryRequest(BaseModel):
    approval: str = Field(..., min_length=1)
    max_desktop_apps: int = Field(default=1000, ge=1, le=5000)
    max_packages: int = Field(default=8000, ge=1, le=50000)
    max_path_binaries: int = Field(default=3000, ge=1, le=20000)


class HostSensorySnapshotRequest(BaseModel):
    approval: str = Field(..., min_length=1)
    max_processes: int = Field(default=80, ge=1, le=500)
    max_flows: int = Field(default=120, ge=1, le=1000)
    max_windows: int = Field(default=80, ge=1, le=500)
    max_recent: int = Field(default=60, ge=1, le=500)


class GoogleDriveFilesRequest(BaseModel):
    approval: str = Field(..., min_length=1)
    page_size: int = Field(default=25, ge=1, le=100)


class RcloneDriveFilesRequest(BaseModel):
    approval: str = Field(..., min_length=1)
    remote: str = Field(default="", max_length=128)
    path: str = Field(default="", max_length=1024)
    max_items: int = Field(default=100, ge=1, le=1000)
    max_depth: int = Field(default=1, ge=1, le=5)


class GoogleCalendarEventsRequest(BaseModel):
    approval: str = Field(..., min_length=1)
    calendar_id: str = Field(default="primary", min_length=1, max_length=256)
    max_results: int = Field(default=20, ge=1, le=100)


class GoogleGmailSearchRequest(BaseModel):
    approval: str = Field(..., min_length=1)
    query: str = Field(..., min_length=1, max_length=512)
    max_results: int = Field(default=10, ge=1, le=50)


class MicrosoftSitesRequest(BaseModel):
    approval: str = Field(..., min_length=1)
    search: str = Field(default="*", min_length=1, max_length=128)


class CodexFrontendEventRequest(BaseModel):
    action_id: str = Field(..., min_length=1, max_length=128)
    status: str = Field(..., min_length=1, max_length=64)
    detail: str = Field(default="", max_length=2048)
    payload: dict[str, Any] = Field(default_factory=dict)


@trainer_pipeline_router.get("/status")
async def trainer_pipeline_status() -> dict[str, Any]:
    """Get overall trainer pipeline status."""
    pipeline_status = get_pipeline_status()
    litgpt_status = get_litgpt_status()
    unsloth_status = get_unsloth_status()
    blue_brain_status = get_blue_brain_status()
    artifacts_summary = get_artifacts_summary()
    approved_count = count_approved_records()
    
    return {
        "pipeline": pipeline_status,
        "litgpt": litgpt_status,
        "unsloth": unsloth_status,
        "blue_brain": blue_brain_status,
        "rotating_blue": get_rotating_status(),
        "streaming_consciousness": get_streaming_status(),
        "codex_registry": get_codex_registry_status(),
        "codex_agent": get_codex_agent_status(),
        "codeneuron": get_codeneuron_status(),
        "ecosystem": get_ecosystem_status(),
        "popos_diagnostics": get_popos_diagnostics_status(),
        "google_workspace": get_google_workspace_status(),
        "microsoft_graph": get_microsoft_graph_status(),
        "sharepoint": get_sharepoint_status(),
        "agentic_crawler": get_agentic_crawler_status(),
        "program_inventory": get_host_program_inventory_status(),
        "host_sensory": get_host_sensory_status(),
        "ecosystem_knowledge": get_ecosystem_knowledge_status(),
        "curriculum": curriculum_status(),
        "knowledge_acquisition": get_knowledge_acquisition_status(),
        "local_machine": get_local_machine_status(),
        "independence": compute_independence_score(),
        "continuous": get_continuous_status(),
        "artifacts": artifacts_summary,
        "approved_dataset_records": approved_count,
    }


@trainer_pipeline_router.post("/jobs")
async def create_trainer_job(request: CreateJobRequest) -> dict[str, Any]:
    """Create a new trainer job."""
    job = create_job(
        base_model=request.base_model,
        method=request.method,
        lora_r=request.lora_r,
        lora_alpha=request.lora_alpha,
        lora_dropout=request.lora_dropout,
        learning_rate=request.learning_rate,
        batch_size=request.batch_size,
        epochs=request.epochs,
        description=request.description,
        extra_training_params={
            "blue_samples": request.blue_samples,
            "blue_estimators": request.blue_estimators,
            "blue_max_depth": request.blue_max_depth,
            "blue_random_state": request.blue_random_state,
            "blue_cycles": request.epochs,
        } if request.method == TrainerMethod.BLUE_BRAIN else None,
    )
    return job


@trainer_pipeline_router.post("/blue-brain/setup")
async def setup_blue_brain(request: ApprovalRequest) -> dict[str, Any]:
    """Set up the dedicated Blue Brain trainer venv (requires approval)."""
    if request.approval != "Akkoord":
        raise HTTPException(status_code=403, detail="Approval phrase must be 'Akkoord'")
    return setup_blue_brain_env()


@trainer_pipeline_router.post("/litgpt/setup")
async def setup_litgpt(request: ApprovalRequest) -> dict[str, Any]:
    """Set up or repair the dedicated LitGPT trainer venv (requires approval)."""
    if request.approval != "Akkoord":
        raise HTTPException(status_code=403, detail="Approval phrase must be 'Akkoord'")
    return setup_litgpt_env()


@trainer_pipeline_router.post("/unsloth/setup")
async def setup_unsloth(request: ApprovalRequest) -> dict[str, Any]:
    """Set up or repair the dedicated Unsloth trainer venv (requires approval)."""
    if request.approval != "Akkoord":
        raise HTTPException(status_code=403, detail="Approval phrase must be 'Akkoord'")
    return setup_unsloth_env()


@trainer_pipeline_router.get("/continuous/status")
async def trainer_continuous_status() -> dict[str, Any]:
    """Get LitGPT/Unsloth continuous trainer status."""
    return get_continuous_status()


@trainer_pipeline_router.post("/continuous/start")
async def trainer_continuous_start(request: ContinuousStartRequest) -> dict[str, Any]:
    """Start the continuous LitGPT/Unsloth trainer loop (requires approval)."""
    methods = [method.value for method in request.methods if method.value in {TrainerMethod.LITGPT.value, TrainerMethod.UNSLOOTH.value}]
    result = start_continuous_training(
        approval=request.approval,
        methods=methods,
        interval_seconds=request.interval_seconds,
        execute_training=request.execute_training,
        base_models={
            TrainerMethod.LITGPT.value: request.litgpt_base_model,
            TrainerMethod.UNSLOOTH.value: request.unsloth_base_model,
        },
        max_records=request.max_records,
        run_immediately=request.run_immediately,
    )
    if result.get("status") == "blocked":
        raise HTTPException(status_code=403, detail=result.get("reason"))
    return result


@trainer_pipeline_router.post("/continuous/stop")
async def trainer_continuous_stop(request: ApprovalRequest) -> dict[str, Any]:
    """Stop the continuous LitGPT/Unsloth trainer loop (requires approval)."""
    result = stop_continuous_training(approval=request.approval)
    if result.get("status") == "blocked":
        raise HTTPException(status_code=403, detail=result.get("reason"))
    return result


@trainer_pipeline_router.post("/continuous/tick")
async def trainer_continuous_tick(request: ContinuousTickRequest) -> dict[str, Any]:
    """Run one bounded continuous-trainer tick."""
    methods = [method.value for method in request.methods] if request.methods else None
    result = await asyncio.to_thread(
        run_continuous_tick,
        approval=request.approval,
        force=request.force,
        execute_training=request.execute_training,
        methods=methods,
        max_records=request.max_records,
    )
    if result.get("status") == "blocked":
        raise HTTPException(status_code=403, detail=result.get("reason"))
    return result


@trainer_pipeline_router.post("/learning/accelerate")
async def trainer_learning_accelerate(request: AccelerateLearningRequest) -> dict[str, Any]:
    """Run one bounded learning accelerator pass (requires approval)."""
    methods = [
        method.value
        for method in request.continuous_methods
        if method.value in {TrainerMethod.LITGPT.value, TrainerMethod.UNSLOOTH.value}
    ]
    result = await asyncio.to_thread(
        accelerate_learning,
        approval=request.approval,
        knowledge_mode=request.knowledge_mode,
        knowledge_topics=request.knowledge_topics,
        knowledge_passes=request.knowledge_passes,
        start_index=request.start_index,
        model=request.model,
        continuous_methods=methods,
        execute_training=request.execute_training,
        max_records=request.max_records,
    )
    if result.get("status") == "blocked":
        raise HTTPException(status_code=403, detail=result.get("reason"))
    if result.get("status") == "error":
        raise HTTPException(status_code=400, detail=result)
    return result


@trainer_pipeline_router.get("/rotating-blue/status")
async def trainer_rotating_blue_status() -> dict[str, Any]:
    """Get the rotating 11D Blue Brain trainer status."""
    return get_rotating_status()


@trainer_pipeline_router.post("/rotating-blue/start")
async def trainer_rotating_blue_start(request: RotatingBlueStartRequest) -> dict[str, Any]:
    """Start the rotating 11D Blue Brain trainer loop (requires approval)."""
    result = start_rotating_training(
        approval=request.approval,
        config={
            "n_samples": request.n_samples,
            "interval_seconds": request.interval_seconds,
            "max_rotations": request.max_rotations,
            "cpu_clock_mode": request.cpu_clock_mode,
            "clock_divisor": request.clock_divisor,
            "max_rotation_hz": request.max_rotation_hz,
            "train_every_rotations": request.train_every_rotations,
            "clock_burst_seconds": request.clock_burst_seconds,
            "target_accuracy": request.target_accuracy,
            "target_f1": request.target_f1,
            "run_immediately": request.run_immediately,
            "hyperparams": {
                "n_estimators": request.n_estimators,
                "max_depth": request.max_depth,
                "random_state": request.random_state,
                "test_size": request.test_size,
            },
        },
    )
    if result.get("status") == "blocked":
        raise HTTPException(status_code=403, detail=result.get("reason"))
    return result


@trainer_pipeline_router.post("/rotating-blue/stop")
async def trainer_rotating_blue_stop(request: ApprovalRequest) -> dict[str, Any]:
    """Stop the rotating 11D Blue Brain trainer loop (requires approval)."""
    result = stop_rotating_training(approval=request.approval)
    if result.get("status") == "blocked":
        raise HTTPException(status_code=403, detail=result.get("reason"))
    return result


@trainer_pipeline_router.post("/rotating-blue/tick")
async def trainer_rotating_blue_tick(request: RotatingBlueTickRequest) -> dict[str, Any]:
    """Run one bounded rotating Blue Brain tick (requires approval)."""
    if request.approval != "Akkoord":
        raise HTTPException(status_code=403, detail="Approval phrase must be 'Akkoord'")
    return run_rotation_tick(force=request.force)


@trainer_pipeline_router.get("/streaming-consciousness/status")
async def trainer_streaming_consciousness_status() -> dict[str, Any]:
    """Get the Streaming Consciousness 11D runtime status."""
    return get_streaming_status()


@trainer_pipeline_router.post("/streaming-consciousness/start")
async def trainer_streaming_consciousness_start(request: StreamingConsciousnessStartRequest) -> dict[str, Any]:
    """Start the bounded Streaming Consciousness 11D loop (requires approval)."""
    result = start_streaming_consciousness(
        approval=request.approval,
        config={
            "n_samples": request.n_samples,
            "seed": request.seed,
            "interval_seconds": request.interval_seconds,
            "steps_per_tick": request.steps_per_tick,
            "max_steps": request.max_steps,
            "run_immediately": request.run_immediately,
            "reset": request.reset,
        },
    )
    if result.get("status") == "blocked":
        raise HTTPException(status_code=403, detail=result.get("reason"))
    return result


@trainer_pipeline_router.post("/streaming-consciousness/stop")
async def trainer_streaming_consciousness_stop(request: ApprovalRequest) -> dict[str, Any]:
    """Stop the Streaming Consciousness 11D loop (requires approval)."""
    result = stop_streaming_consciousness(approval=request.approval)
    if result.get("status") == "blocked":
        raise HTTPException(status_code=403, detail=result.get("reason"))
    return result


@trainer_pipeline_router.post("/streaming-consciousness/tick")
async def trainer_streaming_consciousness_tick(request: StreamingConsciousnessTickRequest) -> dict[str, Any]:
    """Run one bounded Streaming Consciousness tick (requires approval)."""
    if request.approval != "Akkoord":
        raise HTTPException(status_code=403, detail="Approval phrase must be 'Akkoord'")
    return run_streaming_tick(force=request.force, steps=request.steps)


@trainer_pipeline_router.post("/streaming-consciousness/export-dataset")
async def trainer_streaming_consciousness_export(request: StreamingConsciousnessExportRequest) -> dict[str, Any]:
    """Export a 17-feature Streaming Consciousness dataset (requires approval)."""
    result = export_streaming_dataset(approval=request.approval, n_samples=request.n_samples, path=request.path)
    if result.get("status") == "blocked":
        raise HTTPException(status_code=403, detail=result.get("reason"))
    if result.get("status") == "error":
        raise HTTPException(status_code=400, detail=result)
    return result


@trainer_pipeline_router.get("/codeneuron/status")
async def trainer_codeneuron_status() -> dict[str, Any]:
    """Get read-only CodeNeuron index status."""
    return get_codeneuron_status()


@trainer_pipeline_router.post("/codeneuron/index")
async def trainer_codeneuron_index(request: CodeNeuronIndexRequest) -> dict[str, Any]:
    """Build a compact read-only CodeNeuron index."""
    return index_codeneuron(max_files=request.max_files, max_bytes_per_file=request.max_bytes_per_file)


@trainer_pipeline_router.get("/codeneuron/pocket-map")
async def trainer_codeneuron_pocket_map() -> dict[str, Any]:
    """Get the 11D pocket map enriched with CodeNeuron sources."""
    return get_codeneuron_pocket_map()


@trainer_pipeline_router.get("/codeneuron/search")
async def trainer_codeneuron_search(q: str, limit: int = 20) -> dict[str, Any]:
    """Search the compact CodeNeuron index."""
    return search_codeneuron(q, limit=limit)


@trainer_pipeline_router.get("/curriculum/status")
async def trainer_curriculum_status() -> dict[str, Any]:
    """Get training curriculum labels and coverage."""
    status = curriculum_status()
    status["available_curricula"] = list_curricula().get("curricula", [])
    return status


@trainer_pipeline_router.get("/knowledge/status")
async def trainer_knowledge_status() -> dict[str, Any]:
    """Get traceable knowledge-acquisition status."""
    return get_knowledge_acquisition_status()


@trainer_pipeline_router.get("/ecosystem/status")
async def trainer_ecosystem_status() -> dict[str, Any]:
    """Get Pop!_OS/cloud/crawler ecosystem status."""
    return get_ecosystem_status()


@trainer_pipeline_router.get("/ecosystem/knowledge/status")
async def trainer_ecosystem_knowledge_status() -> dict[str, Any]:
    """Get ecosystem knowledge-list ingestion status."""
    return get_ecosystem_knowledge_status()


@trainer_pipeline_router.post("/ecosystem/knowledge/ingest")
async def trainer_ecosystem_knowledge_ingest(request: EcosystemKnowledgeIngestRequest) -> dict[str, Any]:
    """Parse OUROBOROS_KENNIS_LIJST.md into ecosystem 11D records."""
    result = ingest_ecosystem_knowledge(approval=request.approval, path=request.path, max_topics=request.max_topics)
    if result.get("status") == "blocked":
        raise HTTPException(status_code=403, detail=result.get("reason"))
    if result.get("status") == "error":
        raise HTTPException(status_code=400, detail=result)
    return result


@trainer_pipeline_router.get("/popos/status")
async def trainer_popos_status() -> dict[str, Any]:
    """Get Pop!_OS diagnostics adapter status."""
    return get_popos_diagnostics_status()


@trainer_pipeline_router.post("/popos/diagnostics")
async def trainer_popos_diagnostics(request: PopOSDiagnosticsRequest) -> dict[str, Any]:
    """Run approval-gated read-only Pop!_OS/Linux diagnostics."""
    result = run_popos_diagnostics(approval=request.approval, command_keys=request.commands)
    if result.get("status") == "blocked":
        raise HTTPException(status_code=403, detail=result.get("reason"))
    return result


@trainer_pipeline_router.get("/google/status")
async def trainer_google_status() -> dict[str, Any]:
    """Get Google Workspace adapter status."""
    return get_google_workspace_status()


@trainer_pipeline_router.post("/google/drive/files")
async def trainer_google_drive_files(request: GoogleDriveFilesRequest) -> dict[str, Any]:
    """List Google Drive files through the local token adapter."""
    result = GoogleWorkspaceAdapter().list_drive_files(approval=request.approval, page_size=request.page_size)
    if result.get("status") == "blocked":
        raise HTTPException(status_code=403, detail=result.get("reason"))
    return result


@trainer_pipeline_router.get("/rclone/status")
async def trainer_rclone_status() -> dict[str, Any]:
    """Get rclone Drive bridge status without returning tokens."""
    return get_rclone_drive_status()


@trainer_pipeline_router.post("/rclone/drive/files")
async def trainer_rclone_drive_files(request: RcloneDriveFilesRequest) -> dict[str, Any]:
    """List Google Drive files through the existing human-authenticated rclone remote."""
    result = RcloneDriveAdapter().list_drive_files(
        approval=request.approval,
        remote=request.remote,
        path=request.path,
        max_items=request.max_items,
        max_depth=request.max_depth,
    )
    if result.get("status") == "blocked":
        raise HTTPException(status_code=403, detail=result.get("reason"))
    return result


@trainer_pipeline_router.post("/google/calendar/events")
async def trainer_google_calendar_events(request: GoogleCalendarEventsRequest) -> dict[str, Any]:
    """List Google Calendar events through the local token adapter."""
    result = GoogleWorkspaceAdapter().get_calendar_events(
        approval=request.approval,
        calendar_id=request.calendar_id,
        max_results=request.max_results,
    )
    if result.get("status") == "blocked":
        raise HTTPException(status_code=403, detail=result.get("reason"))
    return result


@trainer_pipeline_router.post("/google/gmail/search")
async def trainer_google_gmail_search(request: GoogleGmailSearchRequest) -> dict[str, Any]:
    """Search Gmail through the local token adapter."""
    result = GoogleWorkspaceAdapter().search_gmail(
        query=request.query,
        approval=request.approval,
        max_results=request.max_results,
    )
    if result.get("status") == "blocked":
        raise HTTPException(status_code=403, detail=result.get("reason"))
    return result


@trainer_pipeline_router.post("/google/gcp/projects")
async def trainer_google_gcp_projects(request: ApprovalRequest) -> dict[str, Any]:
    """List GCP projects through the local token adapter."""
    result = GoogleWorkspaceAdapter().gcp_list_projects(approval=request.approval)
    if result.get("status") == "blocked":
        raise HTTPException(status_code=403, detail=result.get("reason"))
    return result


@trainer_pipeline_router.get("/microsoft/status")
async def trainer_microsoft_status() -> dict[str, Any]:
    """Get Microsoft Graph adapter status."""
    return get_microsoft_graph_status()


@trainer_pipeline_router.post("/microsoft/me")
async def trainer_microsoft_me(request: ApprovalRequest) -> dict[str, Any]:
    """Read /me through the local Microsoft Graph token adapter."""
    result = MicrosoftGraphAdapter().get_me(approval=request.approval)
    if result.get("status") == "blocked":
        raise HTTPException(status_code=403, detail=result.get("reason"))
    return result


@trainer_pipeline_router.post("/microsoft/teams")
async def trainer_microsoft_teams(request: ApprovalRequest) -> dict[str, Any]:
    """List joined Teams through the local Microsoft Graph token adapter."""
    result = MicrosoftGraphAdapter().list_teams(approval=request.approval)
    if result.get("status") == "blocked":
        raise HTTPException(status_code=403, detail=result.get("reason"))
    return result


@trainer_pipeline_router.post("/microsoft/sharepoint/sites")
async def trainer_microsoft_sharepoint_sites(request: MicrosoftSitesRequest) -> dict[str, Any]:
    """Search SharePoint sites through Microsoft Graph."""
    result = MicrosoftGraphAdapter().get_sharepoint_sites(approval=request.approval, search=request.search)
    if result.get("status") == "blocked":
        raise HTTPException(status_code=403, detail=result.get("reason"))
    return result


@trainer_pipeline_router.post("/microsoft/onedrive/files")
async def trainer_microsoft_onedrive_files(request: ApprovalRequest) -> dict[str, Any]:
    """List OneDrive root files through Microsoft Graph."""
    result = MicrosoftGraphAdapter().list_onedrive_files(approval=request.approval)
    if result.get("status") == "blocked":
        raise HTTPException(status_code=403, detail=result.get("reason"))
    return result


@trainer_pipeline_router.post("/microsoft/calendar")
async def trainer_microsoft_calendar(request: ApprovalRequest) -> dict[str, Any]:
    """List Microsoft calendar events through Graph."""
    result = MicrosoftGraphAdapter().get_calendar(approval=request.approval)
    if result.get("status") == "blocked":
        raise HTTPException(status_code=403, detail=result.get("reason"))
    return result


@trainer_pipeline_router.get("/sharepoint/status")
async def trainer_sharepoint_status() -> dict[str, Any]:
    """Get SharePoint adapter status."""
    return get_sharepoint_status()


@trainer_pipeline_router.post("/sharepoint/sites")
async def trainer_sharepoint_sites(request: ApprovalRequest) -> dict[str, Any]:
    """List SharePoint site collections through the SharePoint adapter."""
    result = SharePointPnPAdapter().list_site_collections(approval=request.approval)
    if result.get("status") == "blocked":
        raise HTTPException(status_code=403, detail=result.get("reason"))
    return result


@trainer_pipeline_router.get("/crawler/status")
async def trainer_crawler_status() -> dict[str, Any]:
    """Get agentic crawler status."""
    return get_agentic_crawler_status()


@trainer_pipeline_router.post("/crawler/filesystem")
async def trainer_crawler_filesystem(request: CrawlerFilesystemRequest) -> dict[str, Any]:
    """Run approval-gated local filesystem crawl."""
    result = crawl_filesystem(
        paths=request.paths,
        approval=request.approval,
        max_files=request.max_files,
        include_content=request.include_content,
    )
    if result.get("status") == "blocked":
        raise HTTPException(status_code=403, detail=result.get("reason"))
    if result.get("status") == "error":
        raise HTTPException(status_code=400, detail=result)
    return result


@trainer_pipeline_router.post("/crawler/system-logs")
async def trainer_crawler_system_logs(request: CrawlerLogRequest) -> dict[str, Any]:
    """Run approval-gated system log crawl."""
    result = crawl_system_logs(approval=request.approval, max_lines=request.max_lines)
    if result.get("status") == "blocked":
        raise HTTPException(status_code=403, detail=result.get("reason"))
    return result


@trainer_pipeline_router.post("/crawler/settings")
async def trainer_crawler_settings(request: ApprovalRequest) -> dict[str, Any]:
    """Run approval-gated settings crawl."""
    result = crawl_settings(approval=request.approval)
    if result.get("status") == "blocked":
        raise HTTPException(status_code=403, detail=result.get("reason"))
    return result


@trainer_pipeline_router.post("/crawler/propose-cross-service")
async def trainer_crawler_cross_service(request: CrossServiceProposalRequest) -> dict[str, Any]:
    """Create a cross-service action proposal without executing writes."""
    return propose_cross_service_action(findings=request.findings, target_service=request.target_service)


@trainer_pipeline_router.get("/host-programs/status")
async def trainer_host_programs_status() -> dict[str, Any]:
    """Get the latest host/container program inventory status."""
    return get_host_program_inventory_status()


@trainer_pipeline_router.post("/host-programs/scan")
async def trainer_host_programs_scan(request: HostProgramInventoryRequest) -> dict[str, Any]:
    """Run an approval-gated program inventory in the current runtime scope."""
    result = scan_host_program_inventory(
        approval=request.approval,
        max_desktop_apps=request.max_desktop_apps,
        max_packages=request.max_packages,
        max_path_binaries=request.max_path_binaries,
    )
    if result.get("status") == "blocked":
        raise HTTPException(status_code=403, detail=result.get("reason"))
    return result


@trainer_pipeline_router.get("/host-sensory/status")
async def trainer_host_sensory_status() -> dict[str, Any]:
    """Get the latest read-only host sensory status."""
    return get_host_sensory_status()


@trainer_pipeline_router.post("/host-sensory/snapshot")
async def trainer_host_sensory_snapshot(request: HostSensorySnapshotRequest) -> dict[str, Any]:
    """Capture read-only host process/window/network-flow metadata."""
    result = snapshot_host_sensory(
        approval=request.approval,
        max_processes=request.max_processes,
        max_flows=request.max_flows,
        max_windows=request.max_windows,
        max_recent=request.max_recent,
    )
    if result.get("status") == "blocked":
        raise HTTPException(status_code=403, detail=result.get("reason"))
    return result


@trainer_pipeline_router.post("/knowledge/index-list")
async def trainer_knowledge_index_list(request: KnowledgeIndexRequest) -> dict[str, Any]:
    """Index the local Ouroboros knowledge list into a bounded acquisition plan."""
    result = index_knowledge_list(approval=request.approval, path=request.path)
    if result.get("status") == "blocked":
        raise HTTPException(status_code=403, detail=result.get("reason"))
    return result


@trainer_pipeline_router.post("/knowledge/tick")
async def trainer_knowledge_tick(request: KnowledgeTickRequest) -> dict[str, Any]:
    """Run one bounded Gemma/browser knowledge-acquisition tick."""
    result = await asyncio.to_thread(
        run_knowledge_tick,
        approval=request.approval,
        mode=request.mode,
        max_topics=request.max_topics,
        start_index=request.start_index,
        model=request.model,
    )
    if result.get("status") == "blocked":
        raise HTTPException(status_code=403, detail=result.get("reason"))
    if result.get("status") == "error":
        raise HTTPException(status_code=400, detail=result)
    return result


@trainer_pipeline_router.get("/local-machine/status")
async def trainer_local_machine_status() -> dict[str, Any]:
    """Get local machine profile status."""
    return get_local_machine_status()


@trainer_pipeline_router.post("/local-machine/snapshot")
async def trainer_local_machine_snapshot(request: ApprovalRequest) -> dict[str, Any]:
    """Capture a read-only local machine snapshot (requires approval)."""
    result = snapshot_local_machine(approval=request.approval)
    if result.get("status") == "blocked":
        raise HTTPException(status_code=403, detail=result.get("reason"))
    return result


@trainer_pipeline_router.get("/independence/status")
async def trainer_independence_status() -> dict[str, Any]:
    """Get the current Ouroboros independence score."""
    return compute_independence_score()


@trainer_pipeline_router.get("/codex/functions")
async def trainer_codex_functions() -> dict[str, Any]:
    """List safely callable Codex functions discovered without importing modules."""
    return list_codex_functions()


@trainer_pipeline_router.get("/codex/monitor")
async def trainer_codex_monitor() -> dict[str, Any]:
    """Get recent Codex registry call activity."""
    return get_codex_monitor()


@trainer_pipeline_router.post("/codex/call")
async def trainer_codex_call(request: CodexCallRequest) -> dict[str, Any]:
    """Call a safe registered Codex function (requires approval)."""
    if request.approval != "Akkoord":
        raise HTTPException(status_code=403, detail="Approval phrase must be 'Akkoord'")
    result = call_codex_function(
        request.function,
        args=request.args,
        kwargs=request.kwargs,
        timeout_seconds=request.timeout_seconds,
    )
    if result.get("status") in {"error", "timeout"}:
        raise HTTPException(status_code=400, detail=result)
    return result


@trainer_pipeline_router.get("/codex/agent/status")
async def trainer_codex_agent_status() -> dict[str, Any]:
    """Get Codex Agent memory, tool and backlog status."""
    return get_codex_agent_status()


@trainer_pipeline_router.get("/codex/agent/memory")
async def trainer_codex_agent_memory(limit: int = 20) -> dict[str, Any]:
    """Get recent Codex Agent memory and conversation entries."""
    return get_codex_agent_memory(limit=limit)


@trainer_pipeline_router.post("/codex/agent/chat")
async def trainer_codex_agent_chat(request: CodexAgentChatRequest) -> dict[str, Any]:
    """Run one bounded Codex Agent turn."""
    return codex_agent_chat(
        message=request.message,
        approval=request.approval,
        auto_extend=request.auto_extend,
        execute=request.execute,
    )


@trainer_pipeline_router.post("/codex/agent/frontend-event")
async def trainer_codex_agent_frontend_event(request: CodexFrontendEventRequest) -> dict[str, Any]:
    """Record a frontend-side action such as window.open completion."""
    return record_frontend_event(
        action_id=request.action_id,
        status=request.status,
        detail=request.detail,
        payload=request.payload,
    )


@trainer_pipeline_router.post("/browser/ingest")
async def trainer_browser_ingest(request_body: TrainerBrowserIngestRequest, request: Request) -> dict[str, Any]:
    """Receive browser training data, store approved snapshots, and notify the continuous trainer."""
    try:
        approved = request_body.approval == "Akkoord"
        payload = _preview_payload(request_body, approval=request_body.approval if approved else None, request=request)
        if payload["approval_status"] != "approved":
            _remember_event(request, "trainer_browser_ingest_preview", payload)
            return {
                "status": "preview",
                "stored": False,
                "approval_required": True,
                "ingest": payload,
                "continuous": get_continuous_status(),
            }

        stored = _store_training_snapshot(payload)
        payload.update(
            {
                "stored": stored["stored"],
                "approval_required": False,
                "item_id": stored["item_id"],
                "reason": stored["reason"],
                "storage_target": stored["storage_target"],
                "collection_count": _safe_total_count(request.app.state.training_storage),
            }
        )
        _remember_event(request, "trainer_browser_ingest_stored", payload)
        continuous = None
        if request_body.notify_continuous:
            continuous = notify_browser_training_record(item_id=stored.get("item_id"), source_url=payload.get("source_url"))
        tick = None
        if request_body.trigger_tick:
            methods = [method.value for method in request_body.methods] if request_body.methods else None
            tick = await asyncio.to_thread(
                run_continuous_tick,
                approval=request_body.approval or "",
                force=True,
                execute_training=request_body.execute_training,
                methods=methods,
            )
        return {
            "status": "stored",
            "stored": bool(stored["stored"]),
            "ingest": payload,
            "continuous": continuous or get_continuous_status(),
            "tick": tick,
        }
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@trainer_pipeline_router.get("/jobs")
async def list_trainer_jobs(state: JobState | None = None) -> dict[str, Any]:
    """List all trainer jobs, optionally filtered by state."""
    jobs = list_jobs(state=state)
    return {"jobs": jobs, "count": len(jobs)}


@trainer_pipeline_router.get("/jobs/{job_id}")
async def get_trainer_job(job_id: str) -> dict[str, Any]:
    """Get a specific trainer job by ID."""
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@trainer_pipeline_router.post("/jobs/state")
async def update_trainer_job_state(request: UpdateJobStateRequest) -> dict[str, Any]:
    """Update a trainer job's state."""
    job = update_job_state(
        job_id=request.job_id,
        new_state=request.new_state,
        log_entry=request.log_entry,
        error=request.error,
    )
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@trainer_pipeline_router.post("/jobs/dataset")
async def set_job_dataset_info(request: SetDatasetInfoRequest) -> dict[str, Any]:
    """Set dataset information for a job."""
    job = set_dataset_info(
        job_id=request.job_id,
        dataset_path=request.dataset_path,
        record_count=request.record_count,
    )
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@trainer_pipeline_router.delete("/jobs/{job_id}")
async def delete_trainer_job(job_id: str) -> dict[str, Any]:
    """Delete a trainer job."""
    success = delete_job(job_id)
    if not success:
        raise HTTPException(status_code=404, detail="Job not found")
    return {"status": "deleted", "job_id": job_id}


def _job_state(job: dict[str, Any]) -> JobState:
    try:
        return JobState(str(job.get("state") or JobState.DRAFT.value))
    except ValueError:
        return JobState.DRAFT


def _training_blocked(job: dict[str, Any], reason: str, *, failed: bool = False) -> dict[str, Any]:
    state = JobState.FAILED if failed else _job_state(job)
    update_job_state(
        str(job["job_id"]),
        state,
        f"Training blocked: {reason}",
        error=reason if failed else None,
    )
    return {
        "status": "blocked",
        "job_id": job["job_id"],
        "method": job.get("method"),
        "state": state.value,
        "reason": reason,
        "fake_success": False,
    }


def _trainer_dataset_path(job_id: str) -> Path:
    return (workspace_root() / "out" / "trainer_datasets" / f"{job_id}.jsonl").resolve()


def _ensure_job_dataset(job: dict[str, Any], *, build_if_missing: bool) -> dict[str, Any]:
    method = str(job.get("method") or "")
    if method not in {TrainerMethod.LITGPT.value, TrainerMethod.UNSLOOTH.value}:
        return {"status": "ready", "job": job}

    dataset_path = str(job.get("dataset_path") or "").strip()
    if dataset_path:
        return {"status": "ready", "job": job}

    if not build_if_missing:
        return _training_blocked(job, "Dataset path is missing. Build or attach a dataset before training.")

    approved_count = count_approved_records()
    if approved_count <= 0:
        return _training_blocked(
            job,
            "No approved training records are available. Add approved records before starting LitGPT/Unsloth.",
        )

    output_path = _trainer_dataset_path(str(job["job_id"]))
    dataset = build_dataset(
        output_path=str(output_path),
        format="chat",
        max_records=1000,
        include_system_prompt=True,
    )
    if dataset.get("status") != "success":
        return _training_blocked(
            job,
            str(dataset.get("reason") or "Dataset build failed."),
            failed=True,
        )

    record_count = int(dataset.get("included_count") or dataset.get("record_count") or 0)
    if record_count <= 0:
        return _training_blocked(
            job,
            "Dataset build produced zero usable records.",
            failed=True,
        )

    set_dataset_info(str(job["job_id"]), str(output_path), record_count)
    update_job_state(
        str(job["job_id"]),
        JobState.DATASET_READY,
        f"Dataset built for training: {output_path} ({record_count} records)",
    )
    refreshed = get_job(str(job["job_id"])) or job
    return {"status": "ready", "job": refreshed, "dataset": dataset}


def _run_training_now(job_id: str, *, quantize: str | None, build_dataset_if_missing: bool) -> dict[str, Any]:
    job = get_job(job_id)
    if not job:
        return {"status": "error", "reason": "Job not found", "fake_success": False}

    dataset_ready = _ensure_job_dataset(job, build_if_missing=build_dataset_if_missing)
    if dataset_ready.get("status") != "ready":
        return dataset_ready
    job = dataset_ready.get("job") or job

    method = job.get("method")
    if method == TrainerMethod.LITGPT.value:
        return run_litgpt_lora_finetune(
            job_id=job_id,
            base_model=job["base_model"],
            dataset_path=str(job.get("dataset_path") or ""),
            lora_r=job["lora_params"]["r"],
            lora_alpha=job["lora_params"]["alpha"],
            lora_dropout=job["lora_params"]["dropout"],
            learning_rate=job["training_params"]["learning_rate"],
            batch_size=job["training_params"]["batch_size"],
            epochs=job["training_params"]["epochs"],
            quantize=quantize,
        )
    if method == TrainerMethod.UNSLOOTH.value:
        return run_unsloth_sft_training(
            job_id=job_id,
            base_model=job["base_model"],
            dataset_path=str(job.get("dataset_path") or ""),
            lora_r=job["lora_params"]["r"],
            lora_alpha=job["lora_params"]["alpha"],
            lora_dropout=job["lora_params"]["dropout"],
            learning_rate=job["training_params"]["learning_rate"],
            batch_size=job["training_params"]["batch_size"],
            epochs=job["training_params"]["epochs"],
        )
    if method == TrainerMethod.BLUE_BRAIN.value:
        training_params = job.get("training_params", {})
        return run_blue_brain_training(
            job_id=job_id,
            n_samples=int(training_params.get("blue_samples", 10_000)),
            n_features=11,
            n_estimators=int(training_params.get("blue_estimators", 300)),
            max_depth=training_params.get("blue_max_depth", 12),
            random_state=int(training_params.get("blue_random_state", 42)),
            cycles=int(training_params.get("blue_cycles", training_params.get("epochs", 1))),
        )

    reason = f"Unsupported training method: {method}"
    update_job_state(job_id, JobState.FAILED, reason, error=reason)
    return {"status": "error", "reason": reason, "fake_success": False}


def _release_training_job(job_id: str) -> None:
    with _TRAINING_JOBS_LOCK:
        _TRAINING_JOBS_IN_FLIGHT.discard(job_id)


def _run_training_background(job_id: str, quantize: str | None, build_dataset_if_missing: bool) -> None:
    try:
        _run_training_now(
            job_id,
            quantize=quantize,
            build_dataset_if_missing=build_dataset_if_missing,
        )
    except Exception as exc:
        update_job_state(
            job_id,
            JobState.FAILED,
            f"Training worker crashed: {exc}",
            error=str(exc),
        )
    finally:
        _release_training_job(job_id)


def _reserve_training_job(job_id: str) -> bool:
    with _TRAINING_JOBS_LOCK:
        if job_id in _TRAINING_JOBS_IN_FLIGHT:
            return False
        _TRAINING_JOBS_IN_FLIGHT.add(job_id)
        return True


@trainer_pipeline_router.post("/training/start")
async def start_training(request: StartTrainingRequest, background_tasks: BackgroundTasks) -> dict[str, Any]:
    """Start training for a job (requires approval).

    The cockpit starts jobs in background mode so long-running trainer processes
    do not turn into HTTP timeouts. Pass background=false for a synchronous
    test/debug run.
    """
    if request.approval != "Akkoord":
        raise HTTPException(status_code=403, detail="Approval phrase must be 'Akkoord'")

    job = get_job(request.job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    if job.get("state") == JobState.TRAINING.value:
        return {
            "status": "already_running",
            "job_id": request.job_id,
            "state": JobState.TRAINING.value,
            "fake_success": False,
        }

    if not request.background:
        return await asyncio.to_thread(
            _run_training_now,
            request.job_id,
            quantize=request.quantize,
            build_dataset_if_missing=request.build_dataset_if_missing,
        )

    method = str(job.get("method") or "")
    if method in {TrainerMethod.LITGPT.value, TrainerMethod.UNSLOOTH.value} and not str(job.get("dataset_path") or "").strip():
        if not request.build_dataset_if_missing:
            return _training_blocked(job, "Dataset path is missing. Build or attach a dataset before training.")
        if count_approved_records() <= 0:
            return _training_blocked(
                job,
                "No approved training records are available. Add approved records before starting LitGPT/Unsloth.",
            )

    if not _reserve_training_job(request.job_id):
        return {
            "status": "already_running",
            "job_id": request.job_id,
            "state": JobState.TRAINING.value,
            "fake_success": False,
        }

    update_job_state(
        request.job_id,
        JobState.TRAINING,
        "Training queued in background; poll /trainer/jobs for progress.",
    )
    background_tasks.add_task(
        _run_training_background,
        request.job_id,
        request.quantize,
        request.build_dataset_if_missing,
    )
    return {
        "status": "queued",
        "job_id": request.job_id,
        "method": method,
        "state": JobState.TRAINING.value,
        "background": True,
        "fake_success": False,
    }


@trainer_pipeline_router.post("/training/merge")
async def merge_lora(job_id: str, checkpoint_path: str, approval: str) -> dict[str, Any]:
    """Merge LoRA weights (requires approval)."""
    if approval != "Akkoord":
        raise HTTPException(status_code=403, detail="Approval phrase must be 'Akkoord'")
    
    result = merge_lora_weights(job_id=job_id, checkpoint_path=checkpoint_path)
    return result


@trainer_pipeline_router.post("/dataset/preview")
async def preview_training_dataset(max_records: int = 10) -> dict[str, Any]:
    """Preview approved training records."""
    return preview_dataset(max_records=max_records)


@trainer_pipeline_router.post("/dataset/build")
async def build_training_dataset(request: BuildDatasetRequest) -> dict[str, Any]:
    """Build a training dataset from approved records."""
    result = build_dataset(
        output_path=request.output_path,
        format=request.format,
        max_records=request.max_records,
        include_system_prompt=request.include_system_prompt,
    )
    return result


@trainer_pipeline_router.get("/artifacts")
async def list_model_artifacts(job_id: str | None = None) -> dict[str, Any]:
    """List model artifacts, optionally filtered by job ID."""
    artifacts = list_artifacts(job_id=job_id)
    return {"artifacts": artifacts, "count": len(artifacts)}


@trainer_pipeline_router.get("/artifacts/summary")
async def get_artifacts_status() -> dict[str, Any]:
    """Get artifacts summary."""
    return get_artifacts_summary()


@trainer_pipeline_router.post("/ollama/register")
async def register_ollama_model_endpoint(
    job_id: str,
    gguf_path: str,
    modelfile_path: str,
    model_name: str,
) -> dict[str, Any]:
    """Register an Ollama model after creation."""
    result = register_ollama_model(
        job_id=job_id,
        gguf_path=gguf_path,
        modelfile_path=modelfile_path,
        model_name=model_name,
    )
    return result


@trainer_pipeline_router.post("/ollama/check")
async def check_ollama_model_status(model_name: str) -> dict[str, Any]:
    """Check and update Ollama model online status."""
    result = update_model_online_status(model_name)
    if not result:
        raise HTTPException(status_code=404, detail="Model not found")
    return result


# ============================================================================
# Roo Tools Routes
# ============================================================================


@roo_tools_router.get("/status")
async def roo_adapter_status() -> dict[str, Any]:
    """Get Roo adapter status and capability inventory."""
    return get_roo_status()


@roo_tools_router.get("/tools")
async def list_roo_tools() -> dict[str, Any]:
    """List all available Roo tools."""
    return {"tools": list_all_tools()}


@roo_tools_router.get("/tools/{tool_name}")
async def get_roo_tool_schema(tool_name: str) -> dict[str, Any]:
    """Get schema for a specific Roo tool."""
    schema = get_tool_schema(tool_name)
    if not schema:
        raise HTTPException(status_code=404, detail="Tool not found")
    return schema


@roo_tools_router.get("/modes")
async def list_roo_modes() -> dict[str, Any]:
    """List all available Roo modes."""
    return {"modes": list_all_modes()}


@roo_tools_router.post("/read_file")
async def roo_read_file_endpoint(path: str, offset: int | None = None, limit: int | None = None) -> dict[str, Any]:
    """Read a file via Roo tool."""
    return read_file(path=path, offset=offset, limit=limit)


@roo_tools_router.post("/list_files")
async def roo_list_files_endpoint(path: str = ".", recursive: bool = False, limit: int = 200) -> dict[str, Any]:
    """List files via Roo tool."""
    return list_files(path=path, recursive=recursive, limit=limit)


@roo_tools_router.post("/search_files")
async def roo_search_files_endpoint(
    path: str,
    regex: str,
    file_pattern: str | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    """Search files via Roo tool."""
    return search_files(path=path, regex=regex, file_pattern=file_pattern, limit=limit)


@roo_tools_router.post("/write_file_preview")
async def roo_write_file_preview_endpoint(path: str, content: str) -> dict[str, Any]:
    """Preview file write via Roo tool."""
    return write_file_preview(path=path, content=content)


@roo_tools_router.post("/write_file")
async def roo_write_file_endpoint(path: str, content: str, approval: str) -> dict[str, Any]:
    """Write file via Roo tool (requires approval)."""
    return write_file(path=path, content=content, approval=approval)


@roo_tools_router.post("/apply_patch_preview")
async def roo_apply_patch_preview_endpoint(patch: str) -> dict[str, Any]:
    """Preview patch application via Roo tool."""
    return apply_patch_preview(patch=patch)


@roo_tools_router.post("/apply_patch")
async def roo_apply_patch_endpoint(patch: str, approval: str) -> dict[str, Any]:
    """Apply patch via Roo tool (requires approval)."""
    return apply_patch(patch=patch, approval=approval)


@roo_tools_router.post("/execute_command")
async def roo_execute_command_endpoint(command: str, approval: str, timeout: int = 20) -> dict[str, Any]:
    """Execute command via Roo tool (requires approval)."""
    return execute_command(command=command, approval=approval, timeout=timeout)


@roo_tools_router.post("/attempt_completion")
async def roo_attempt_completion_endpoint(result: str, command: str | None = None) -> dict[str, Any]:
    """Mark task as completed via Roo tool."""
    return attempt_completion(result=result, command=command)


@roo_tools_router.post("/ask_followup_question")
async def roo_ask_followup_question_endpoint(question: str) -> dict[str, Any]:
    """Ask followup question via Roo tool."""
    return ask_followup_question(question=question)


# ============================================================================
# Project Context Routes
# ============================================================================


def _context_prefer_bridge(source: str) -> bool:
    return str(source or "auto").strip().lower() not in {"local", "backend", "container"}


def _annotate_context_source(payload: dict[str, Any], source: str) -> dict[str, Any]:
    requested = str(source or "auto").strip().lower() or "auto"
    resolved = "bridge" if payload.get("via_bridge") else "local"
    payload["requested_source"] = requested
    payload["resolved_source"] = resolved
    if requested in {"bridge", "host", "vps"} and resolved != "bridge":
        payload["bridge_unavailable"] = True
        payload.setdefault("reason", "Host bridge did not return context; showing local backend context instead.")
    return payload


@project_context_router.get("/summary")
async def project_context_summary(source: str = "auto") -> dict[str, Any]:
    """Get project context summary."""
    return _annotate_context_source(get_context_summary(prefer_bridge=_context_prefer_bridge(source)), source)


@project_context_router.get("/file_tree")
@project_context_router.get("/file-tree")
async def project_file_tree(max_depth: int = 3, limit: int = 500, source: str = "auto") -> dict[str, Any]:
    """Get project file tree."""
    return _annotate_context_source(get_file_tree(max_depth=max_depth, limit=limit, prefer_bridge=_context_prefer_bridge(source)), source)


@project_context_router.get("/changed_files")
@project_context_router.get("/changed-files")
async def project_changed_files(limit: int = 50, source: str = "auto") -> dict[str, Any]:
    """Get changed files from git."""
    return _annotate_context_source(get_changed_files(limit=limit, prefer_bridge=_context_prefer_bridge(source)), source)


@project_context_router.get("/test_files")
@project_context_router.get("/test-files")
async def project_test_files(limit: int = 100, source: str = "auto") -> dict[str, Any]:
    """Get test files from project context."""
    return _annotate_context_source(get_test_files(limit=limit, prefer_bridge=_context_prefer_bridge(source)), source)


@project_context_router.get("/structure")
async def project_structure(source: str = "auto") -> dict[str, Any]:
    """Get project structure counts."""
    return _annotate_context_source(get_project_structure_summary(prefer_bridge=_context_prefer_bridge(source)), source)




class ApprenticeshipRunRequest(BaseModel):
    scenario: str = Field("scenarios/virus_popup.yaml", description="Scenario path in scenarios/ or 'all'")
    adapter: str = Field("mock", description="Adapter: 'mock' or 'ollama'")
    model: str = Field("", description="Optional Ollama model name when adapter='ollama'")
    sync_to_hippocampus: bool = Field(False, description="Index passed distilled rules into Hippocampus")


class ArchiveFailedJobsRequest(BaseModel):
    approval: str = Field("", description="Exact approval phrase: Akkoord")


@trainer_pipeline_router.get("/apprenticeship/status")
async def trainer_apprenticeship_status() -> dict[str, Any]:
    """Status of CPU-friendly Guided Behavioral Apprenticeship (scenarios, rules, cycles)."""
    from controller.apprenticeship_service import get_apprenticeship_status

    return get_apprenticeship_status()


@trainer_pipeline_router.post("/apprenticeship/run")
async def trainer_apprenticeship_run(req: ApprenticeshipRunRequest) -> dict[str, Any]:
    """Run a safe Guided Behavioral Apprenticeship cycle (local-only, no shell/network side effects)."""
    from controller.apprenticeship_service import run_apprenticeship

    try:
        return await asyncio.to_thread(
            run_apprenticeship,
            scenario=req.scenario,
            adapter=req.adapter,
            model=req.model,
            sync_to_hippocampus=req.sync_to_hippocampus,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@trainer_pipeline_router.post("/jobs/archive-failed")
async def trainer_archive_failed_jobs(req: ArchiveFailedJobsRequest) -> dict[str, Any]:
    """Archive failed historical GPU trainer jobs (requires Akkoord)."""
    from controller.trainer_jobs import archive_failed_jobs

    return archive_failed_jobs(approval=req.approval)


def init_trainer_pipeline(app: Any) -> None:
    """Initialize trainer pipeline routes."""
    app.include_router(trainer_pipeline_router)
    app.include_router(roo_tools_router)
    app.include_router(project_context_router)
