from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class JobSettings(BaseModel):
    simulate_429: bool = False
    max_tokens_per_model: int = 0
    model_chain: list[str] | None = None
    max_repair_attempts: int = 2


class DemoJobRequest(BaseModel):
    sample_id: str = "legacy_payroll_app"
    target: str = "python312"
    settings: JobSettings = Field(default_factory=JobSettings)


class RerunChunkRequest(BaseModel):
    modernized_code: str | None = None
    unit_tests: str | None = None


class ReviewChunkRequest(BaseModel):
    decision: Literal["accepted", "rejected"]
    note: str = ""


class AcceptAllRequest(BaseModel):
    include_flagged: bool = False


STAGE_DEFINITIONS: list[tuple[int, str, str, str]] = [
    (1, "upload", "Upload & Validate", "Ingestion"),
    (2, "static_analysis", "Static Analysis", "Analysis"),
    (3, "dependency_map", "Dependency Mapping", "Analysis"),
    (4, "chunking", "Dependency-Ordered Chunking", "Analysis"),
    (5, "gemini_convert", "Gemini API Conversion", "AI Conversion"),
    (6, "sandbox_verify", "Isolated Sandbox Verification", "Verification"),
    (7, "targeted_repair", "Targeted Failed-Chunk Repair", "Verification"),
    (8, "human_review", "Human Review Gate & Assembly", "Delivery"),
    (9, "integration_parity", "Integration & Output Parity", "Delivery"),
    (10, "audit_report", "Audit-Ready Migration Report", "Delivery"),
]


def initial_stages() -> list[dict[str, Any]]:
    return [
        {
            "id": sid,
            "key": key,
            "name": name,
            "layer": layer,
            "status": "pending",
            "detail": "",
            "started_at": None,
            "finished_at": None,
        }
        for sid, key, name, layer in STAGE_DEFINITIONS
    ]


def initial_model_usage() -> dict[str, Any]:
    return {
        "current_model": None,
        "total_tokens": 0,
        "total_cost_usd": 0.0,
        "per_model": {},
        "switch_events": [],
        "calls": [],
    }
