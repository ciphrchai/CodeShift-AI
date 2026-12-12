# CodeShift AI — Verified AI Modernization of Legacy Code

> **Track 1, Problem Statement 1 — Niveus Solutions / CODERED '26**
>
> Dependency-ordered, sandbox-verified, human-in-the-loop legacy code modernization powered by Google Gemini with automatic multi-model quota fallback.

---

## Architecture Overview

CodeShift AI implements a **3-Layer, 10-Stage Modernization Pipeline** designed to eliminate the failure modes of naive single-shot LLM rewrites (broken cross-file imports, silent rounding regressions, unverified security flaws, and quota stalls):

| Layer | Stages | What Happens |
|---|---|---|
| **Ingestion & AST Analysis** | `01` Upload & Validate → `02` Static Analysis → `03` Dependency Mapping → `04` Dependency-Ordered Chunking | Strict input validation (size ≤ 2 MB, no binaries, allowed extensions). Parses Python `ast` / `tree-sitter` (with regex fallback for JS, Java, COBOL). Builds a `networkx.DiGraph` DAG, breaks cycles if any, and topologically sorts modules so leaf utilities are converted **before** callers. |
| **AI Conversion & Verification** | `05` Gemini API Conversion → `06` Isolated Sandbox Verification → `07` Targeted Failed-Chunk Repair | Converts one chunk at a time via `GeminiModelRouter` passing **only** the chunk source + verified signatures of already-converted dependencies. Executes generated code + unit tests in an isolated temp directory with scrubbed env (`GEMINI_API_KEY` never exposed) and 10s timeout. Failed chunks trigger up to 2 targeted repair loops while passing chunks stay untouched. |
| **Human Gate & Delivery** | `08` Human Review Gate & Assembly → `09` Integration & Output Parity → `10` Audit-Ready Migration Report | Security-sensitive (`MD5`, hardcoded passwords, SQL concat) and ambiguous chunks are flagged `NEEDS_HUMAN_REVIEW`. Engineers inspect side-by-side diffs, source line traceability, edit & re-run sandbox tests, and sign off before assembly. Side-by-side execution against golden test inputs computes exact **Output Parity %** and generates downloadable Markdown/JSON audit reports + `.zip` bundle. |

---

## Automatic Multi-Model Quota Fallback (`backend/llm/model_router.py`)

Every Gemini API call (conversion, targeted repair, and baseline benchmark) routes through `GeminiModelRouter`:

- **Ordered Fallback Chain** (`GEMINI_MODEL_CHAIN`):
  `gemini-3.1-flash-lite → gemini-3.5-flash-lite → gemini-3.6-flash → gemini-3.8-flash`
- **Automatic Switching Triggers**:
  1. **HTTP 429 / `RESOURCE_EXHAUSTED` / Quota Exceeded**: 1 bounded 2s retry for transient bursts, then marks cooldown (60s for RPM/TPM, or session-exhausted for daily RPD) and switches immediately to the next model.
  2. **Proactive Token Budget Guard** (`GEMINI_MAX_TOKENS_PER_MODEL`): Optional soft cap per model; proactively switches before the next request when reached.
  3. **Transient 500/503/Timeout**: Retries once, then falls back to the next model.
- **Resumable Exhausted State**: If all models are exhausted, returns structured `ALL_MODELS_EXHAUSTED` with per-model reasons & cooldown timers so jobs can resume from the exact failed chunk without losing already-verified chunks.
- **Live Demo Toggle**: Includes a **"Simulate Quota Exhaustion (429) / Model Switch"** switch in the UI to demonstrate live automatic fallback during judging (all real code outputs still come from real Gemini calls on the fallback model).

---

## Built-In Legacy Demo Repositories (`/samples`)

1. **`samples/legacy_payroll_app`** (MIT-licensed, 4 files, ~280 lines):
   - `db_util.py` *(leaf)*: Fixed-width flat-file ledger parser, `DDMMYYYY` dates, implicit encoding, string-concatenated queries.
   - `tax_calc.py` *(depends on `db_util`)*: Float rounding bugs, magic tax brackets, bare `except: pass`.
   - `auth_mod.py` *(depends on `db_util`)*: Weak MD5 hashing, hardcoded override password, non-constant-time comparisons (triggers **Security Human Review Flag**).
   - `payroll_runner.py` *(entrypoint)*: Batch processor outputting deterministic JSON/CSV payroll summaries.
   - Includes `sample_input.txt`, `edge_input.txt`, `users.dat`, `test_inputs.json` (7 golden cases), and `expected_behavior.py` (pytest characterization suite).
2. **`samples/legacy_invoice_js`** (MIT-licensed, 3 files):
   - Legacy ES5 Node.js invoicing module (`money.js → pricing.js → main.js`) demonstrating cross-language modernization (ES5 JavaScript → Modern Python 3.12) with golden test cases in `test_inputs.json`.

---

## Quick Start

### 1. Configure Environment

```bash
cp .env.example .env
```

Edit `.env` and set your real Google Gemini API key (never committed to git, never exposed to the frontend):

```env
GEMINI_API_KEY=your_real_gemini_api_key
GEMINI_MODEL_CHAIN=gemini-3.1-flash-lite,gemini-3.5-flash-lite,gemini-3.6-flash,gemini-3.8-flash
GEMINI_MAX_TOKENS_PER_MODEL=0
# Optional: override where job artifacts are stored (default: ./.codeshift_data/jobs)
# CODESHIFT_JOBS_DIR=
```

### 2. Start Backend (FastAPI on port 8000)

```powershell
# From repo root (Windows PowerShell)
python -m venv backend\.venv
backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
backend\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

*(For backend development with auto-reload, use `--reload --reload-dir backend --reload-exclude "storage/*"`.)*

### 3. Start Frontend (React + Vite on port 5173)

```powershell
cd frontend
npm install
npm run dev
```

Open **http://localhost:5173** in your browser. Vite proxies `/api/*` (including live SSE streams) to `http://127.0.0.1:8000`.

---

## Reproducible CLI Evaluation & Fair Baseline Benchmark

Run both the **Naive Full-Repo Single-Shot Baseline** and **CodeShift AI** on the exact same legacy sample and golden test suite:

```powershell
backend\.venv\Scripts\python.exe eval\run_benchmark.py --sample legacy_payroll_app --target python312
```

Optional flags:
- `--simulate-429` — inject a simulated 429 on the primary model to verify live fallback in the CLI report.
- `--sample legacy_invoice_js` — run on the ES5 JavaScript → Python 3.12 sample.

Outputs:
- `eval/results.json` — full machine-readable metrics, token/cost breakdown, and model switch log.
- `eval/RESULTS.md` — human-readable side-by-side comparison table.

---

## Running Backend & Characterization Tests

```powershell
# Run golden characterization suites on original legacy samples
backend\.venv\Scripts\python.exe -m pytest -q samples\legacy_payroll_app\expected_behavior.py
backend\.venv\Scripts\python.exe -m pytest -q samples\legacy_invoice_js\expected_behavior.py

# Run backend unit & integration tests (API validation, AST/DAG, sandbox, model router fallback)
backend\.venv\Scripts\python.exe -m pytest -q backend\tests\test_backend.py
```

---

## Project Structure

```text
CODERED/
├── backend/
│   ├── main.py                  # FastAPI app, REST & SSE endpoints, strict upload validation
│   ├── config.py                # Env config, model chain, pricing table, upload limits
│   ├── schemas.py               # Pydantic v2 request/response models & stage definitions
│   ├── llm/model_router.py      # Centralized GeminiModelRouter (429/quota/budget fallback)
│   ├── pipeline/
│   │   ├── analyzer.py          # Stages 02-04: AST/Tree-Sitter, NetworkX DAG, chunking
│   │   ├── prompts.py           # Structured JSON prompts (convert, repair, baseline)
│   │   ├── sandbox.py           # Stage 06: Isolated temp-dir sandbox with env scrubbing
│   │   ├── integration.py       # Stages 08-09: Assembly & Output Parity comparison
│   │   ├── report.py            # Stage 10: Audit-ready Markdown/JSON report & .zip export
│   │   └── orchestrator.py      # 10-stage workflow & Fair Baseline benchmark runner
│   ├── storage/store.py         # Per-job JSON + artifact store & SSE event pub/sub
│   └── tests/test_backend.py    # Automated backend test suite
├── frontend/                    # React 18 + Vite + Tailwind + React Flow + Diff Viewer
├── samples/
│   ├── legacy_payroll_app/      # 4-file legacy Python payroll demo + golden tests
│   └── legacy_invoice_js/       # 3-file legacy ES5 JS invoicing demo + golden tests
├── eval/
│   ├── capture_golden.py        # Captures golden expected outputs from legacy code
│   └── run_benchmark.py         # Reproducible CLI benchmark (Baseline vs. CodeShift AI)
├── docs/API_CONTRACT.md         # Complete REST & SSE contract
├── .env.example
└── LICENSE (MIT)
```

---

## Security & Verification Honesty

- **No exposed secrets**: `GEMINI_API_KEY` is read strictly server-side from `.env` and scrubbed from every sandbox subprocess environment (`backend/pipeline/sandbox.py`).
- **No false equivalence claims**: CodeShift AI explicitly distinguishes what tests prove (behavior on golden inputs + isolated unit tests) from what remains unverified (untested edge cases, production load, security policy decisions) and requires human sign-off before final assembly.
