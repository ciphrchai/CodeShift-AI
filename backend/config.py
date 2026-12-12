from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = Path(__file__).resolve().parent
SAMPLES_DIR = REPO_ROOT / "samples"
STORAGE_DIR = BACKEND_DIR / "storage"

# Load .env from repo root and backend/ (without overriding real shell env vars)
load_dotenv(REPO_ROOT / ".env", override=False)
load_dotenv(BACKEND_DIR / ".env", override=False)

_env_jobs_dir = (os.environ.get("CODESHIFT_JOBS_DIR") or "").strip()
JOBS_DIR = (
    Path(_env_jobs_dir).expanduser().resolve()
    if _env_jobs_dir
    else (REPO_ROOT / ".codeshift_data" / "jobs").resolve()
)

VERSION = "1.0.0"

DEFAULT_MODEL_CHAIN = [
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
    "gemini-3.6-flash",
    "gemini-3.8-flash",
]


def get_gemini_api_key() -> str:
    return (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()


def get_model_chain() -> list[str]:
    raw = (os.environ.get("GEMINI_MODEL_CHAIN") or "").strip()
    if not raw:
        return list(DEFAULT_MODEL_CHAIN)
    chain = [m.strip() for m in raw.split(",") if m.strip()]
    return chain or list(DEFAULT_MODEL_CHAIN)


def get_max_tokens_per_model() -> int:
    raw = (os.environ.get("GEMINI_MAX_TOKENS_PER_MODEL") or "0").strip()
    try:
        return max(0, int(raw))
    except ValueError:
        return 0


# Approximate USD per 1M tokens (input, output) for transparent cost estimation
MODEL_PRICING_USD_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-3.5-flash-lite": (0.075, 0.30),
    "gemini-3.6-flash": (0.15, 0.60),
    "gemini-3.8-flash": (0.15, 0.60),
    "gemini-3.1-flash-lite": (0.075, 0.30),
}


def estimate_cost_usd(model: str, prompt_tokens: int, candidates_tokens: int) -> float:
    inp_rate, out_rate = MODEL_PRICING_USD_PER_1M.get(model, (0.15, 0.60))
    cost = (prompt_tokens / 1_000_000.0) * inp_rate + (candidates_tokens / 1_000_000.0) * out_rate
    return round(cost, 6)


MAX_UPLOAD_BYTES = 2 * 1024 * 1024  # 2 MB
ALLOWED_CODE_EXTENSIONS = {".py", ".js", ".mjs", ".cjs", ".ts", ".java", ".cob", ".cbl"}
ALLOWED_ASSET_EXTENSIONS = {".txt", ".dat", ".json", ".csv", ".ini", ".cfg", ".md"}
IGNORED_UPLOAD_FILES = {".ds_store", "thumbs.db"}

TARGETS: list[dict[str, str]] = [
    {
        "id": "python312",
        "label": "Modern Python 3.12",
        "description": "Type hints, dataclasses, Decimal arithmetic, pathlib, explicit UTF-8, and pytest unit tests.",
        "extension": ".py",
    },
    {
        "id": "typescript",
        "label": "Modern TypeScript (Node 22+)",
        "description": "Strict TypeScript interfaces, ESM/CJS clean modules, safe integer/cents math, and node:test unit tests.",
        "extension": ".ts",
    },
]

TARGET_BY_ID = {t["id"]: t for t in TARGETS}


def list_samples() -> list[dict[str, Any]]:
    samples: list[dict[str, Any]] = []
    if not SAMPLES_DIR.exists():
        return samples
    for d in sorted(SAMPLES_DIR.iterdir()):
        manifest_path = d / "codeshift.json"
        if d.is_dir() and manifest_path.exists():
            try:
                m = json.loads(manifest_path.read_text(encoding="utf-8"))
                samples.append(
                    {
                        "id": d.name,
                        "name": m.get("name", d.name),
                        "description": m.get("description", ""),
                        "language": m.get("language", "python"),
                        "files": m.get("code_files", []),
                        "target_default": m.get("target_default", "python312"),
                    }
                )
            except Exception:
                continue
    # Put legacy_payroll_app first
    samples.sort(key=lambda s: (0 if s["id"] == "legacy_payroll_app" else 1, s["id"]))
    return samples
