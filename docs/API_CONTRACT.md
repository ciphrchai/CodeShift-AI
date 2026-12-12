# CodeShift AI — Backend API Contract

Base URL: `http://localhost:8000` (the Vite dev server proxies `/api` → `http://localhost:8000`).
All responses are JSON unless noted. Errors use FastAPI's shape: `{"detail": {"code": "STRING_CODE", "message": "human readable"}}` (status 400/404/409/500).

## Global

| Method | Path | Description |
|---|---|---|
| GET | `/api/health` | `{"ok": true, "gemini_configured": bool, "model_chain": [str], "max_tokens_per_model": int, "version": str}` |
| GET | `/api/config` | `{"model_chain": [str], "max_tokens_per_model": int, "targets": [{"id","label","description"}], "samples": [{"id","name","description","language","files":[str],"target_default"}], "limits": {"max_upload_bytes": 2097152, "allowed_code_extensions": [...], "allowed_asset_extensions": [...]}}` |
| GET | `/api/router/status` | Process-wide router state: `{"chain": [str], "models": [{"model","state":"available|cooldown|exhausted|budget_reached|unavailable","cooldown_remaining_s": float,"tokens_used": int,"calls": int,"last_error": str|null}], "max_tokens_per_model": int}` |
| GET | `/api/jobs` | `[{"id","created_at","status","source_name","target","chunks_total","chunks_verified"}]` newest first |

Target ids: `python312` (Modern Python 3.12: dataclasses, Decimal, type hints, pytest) and `typescript` (Modern TypeScript run natively by Node 22+, tests with `node:test`).

## Creating jobs (pipeline starts automatically in background)

`POST /api/jobs/demo` JSON body:
```json
{"sample_id": "legacy_payroll_app", "target": "python312",
 "settings": {"simulate_429": false, "max_tokens_per_model": 0, "model_chain": null, "max_repair_attempts": 2}}
```
`POST /api/jobs/upload` multipart/form-data: `files` (one or more files; may be a single `.zip`), `target` (string), `settings` (JSON string, same shape as above). Validation failures → HTTP 400 with `detail.code` in `EMPTY_UPLOAD | UNSUPPORTED_EXTENSION | BINARY_FILE | PAYLOAD_TOO_LARGE | BAD_ZIP | NO_CODE_FILES | INVALID_TARGET`.

Both return the full **Job** object (see below), status 200.

## Job lifecycle

`created → running → awaiting_review → finalizing → completed`; also `paused` (ALL_MODELS_EXHAUSTED; resumable) and `failed`.

| Method | Path | Description |
|---|---|---|
| GET | `/api/jobs/{id}` | Full Job object |
| GET | `/api/jobs/{id}/events?since=N` | **SSE** stream (`text/event-stream`). Each message `data:` is JSON `{"seq": int, "ts": iso, "type": "log|stage|chunk|model_call|model_switch|job_status|sandbox|benchmark|error", "stage": int|null, "level": "info|success|warn|error", "message": str, "data": object}`. Replays from `seq > since`. Keep-alive comments every 15s. |
| POST | `/api/jobs/{id}/resume` | Resume a `paused` job from the failed chunk (already-verified chunks untouched). Returns Job. |
| POST | `/api/jobs/{id}/chunks/{chunk_id}/rerun` | Body `{"modernized_code": str|null, "unit_tests": str|null}`. If code supplied, it is stored as a `human_edit` attempt. Runs the sandbox synchronously. Returns the updated **Chunk**. |
| POST | `/api/jobs/{id}/chunks/{chunk_id}/review` | Body `{"decision": "accepted"|"rejected", "note": str}` → updated Chunk |
| POST | `/api/jobs/{id}/review/accept-all` | Body `{"include_flagged": bool}` – accepts all `verified` chunks (and `needs_human_review` ones if include_flagged). Returns Job. |
| POST | `/api/jobs/{id}/finalize` | Requires every chunk to have a review decision (409 `REVIEW_INCOMPLETE` otherwise). Runs Stage 08 assembly → 09 integration/parity → 10 report in background. Returns Job. |
| POST | `/api/jobs/{id}/benchmark` | Starts Naive Baseline vs CodeShift comparison in background. Returns Job (`benchmark.status == "running"`). |
| GET | `/api/jobs/{id}/report.md` | text/markdown download |
| GET | `/api/jobs/{id}/report.json` | JSON download |
| GET | `/api/jobs/{id}/download.zip` | Modernized assembled repo zip |

## Job object
```jsonc
{
  "id": "job_xxx", "created_at": "iso", "updated_at": "iso",
  "status": "created|running|awaiting_review|finalizing|completed|paused|failed",
  "source": {"kind": "demo|upload", "name": "Legacy Payroll System", "sample_id": "legacy_payroll_app|null"},
  "source_language": "python|javascript|java|cobol|mixed",
  "target": "python312|typescript", "target_label": "Modern Python 3.12 ...",
  "settings": {"simulate_429": bool, "max_tokens_per_model": int, "model_chain": [str], "max_repair_attempts": int},
  "manifest": {"entrypoint": "payroll_runner.py", "run_args": ["sample_input.txt"], "test_inputs": "test_inputs.json"} | null,
  "files": [{"path": "db_util.py", "language": "python", "kind": "code|asset", "lines": 80, "size": 2400, "content": "..."}],
  "stages": [{"id": 1, "key": "upload", "name": "Upload & Validate", "layer": "Ingestion|Analysis|AI Conversion|Verification|Delivery",
              "status": "pending|running|passed|retrying|flagged|failed|skipped", "detail": "", "started_at": "iso|null", "finished_at": "iso|null"}],
  "analysis": {"modules": [{"module": "db_util", "path": "db_util.py", "language": "python", "parser": "ast|tree-sitter|regex",
               "is_entrypoint": false, "lines": 80, "imports": ["os"], "local_imports": [], 
               "symbols": [{"name": "parse_record", "kind": "function|class|method|paragraph", "start_line": 10, "end_line": 25, "calls": ["parse_date"]}]}]},
  "graph": {"nodes": [{"id": "db_util", "label": "db_util.py", "order": 1, "chunk_id": "CHK-01", "is_entrypoint": false, "symbols": 6}],
            "edges": [{"source": "db_util", "target": "tax_calc", "kind": "import", "symbols": ["parse_date"]}],   // source = dependency, target = dependent (arrow = "is used by")
            "topological_order": ["db_util", "tax_calc", "auth_mod", "payroll_runner"], "cycles_broken": [{"source","target"}],
            "symbol_edges": [{"source": "tax_calc.calc_pay", "target": "db_util.parse_date"}]},
  "chunks": [Chunk],
  "model_usage": {
     "current_model": "gemini-3.1-flash-lite|null", "total_tokens": 0, "total_cost_usd": 0.0,
     "per_model": {"gemini-3.1-flash-lite": {"calls": 0, "failures": 0, "prompt_tokens": 0, "candidates_tokens": 0, "total_tokens": 0, "cost_usd": 0.0, "latency_ms_total": 0}},
     "switch_events": [{"from_model": str, "to_model": str|null, "reason": "QUOTA_EXHAUSTED|RATE_LIMIT|TOKEN_BUDGET_REACHED|SERVER_ERROR|TIMEOUT|MODEL_UNAVAILABLE|SIMULATED_429", "detail": str, "timestamp": iso, "chunk_id": str|null, "purpose": str, "simulated": bool}],
     "calls": [{"call_id", "purpose": "convert|repair|report|baseline", "chunk_id", "model", "ok": bool, "error": str|null, "prompt_tokens", "candidates_tokens", "total_tokens", "latency_ms", "cost_usd", "timestamp"}]
  },
  "error": null | {"code": "ALL_MODELS_EXHAUSTED|PIPELINE_ERROR|GEMINI_NOT_CONFIGURED", "message": str,
                   "failures": [{"model", "reason", "detail", "cooldown_remaining_s"}], "resume_from_chunk": "CHK-03"|null},
  "integration": null | Integration,
  "report": null | {"generated_at": iso, "markdown": str, "summary_model": str|null},
  "benchmark": null | Benchmark
}
```

### Chunk
```jsonc
{
  "id": "CHK-01", "order": 1, "module": "db_util", "source_file": "db_util.py", "target_file": "db_util.py",
  "start_line": 1, "end_line": 82, "symbols": [{"name","kind","start_line","end_line"}],
  "depends_on": ["CHK-00"], "depends_on_modules": ["db_util"],
  "risk_category": "low|medium|high-security|ambiguous-logic", "risk_reasons": [str],
  "status": "pending|converting|verifying|repairing|verified|needs_human_review|failed|accepted|rejected",
  "legacy_code": str, "modernized_code": str|null, "unit_tests": str|null, "exported_signatures": [str],
  "source_line_mapping": [{"generated_symbol": str, "source_file": str, "start_line": int, "end_line": int, "note": str}],
  "rationale": str, "confidence_score": int|null, "risk_flags": [{"category": "rounding|date|security|ambiguous|encoding|error-handling|other", "severity": "low|medium|high", "description": str}],
  "model_used": str|null,
  "attempts": [{"attempt": 1, "kind": "initial|repair|human_edit", "model": str|null, "started_at": iso, "latency_ms": int, "total_tokens": int,
                "error": str|null, "sandbox": Sandbox|null, "outcome": "passed|failed|error"}],
  "sandbox": Sandbox|null,
  "needs_human_review_reasons": [str],
  "review": {"decision": "accepted|rejected|null", "note": str, "decided_at": iso|null, "edited": bool}
}
```
### Sandbox
```jsonc
{"passed": bool, "exit_code": int, "timed_out": bool, "duration_ms": int, "command": str,
 "tests_passed": int, "tests_failed": int, "tests_total": int, "stdout": str, "stderr": str, "policy_violations": [str]}
```
### Integration
```jsonc
{"ran_at": iso, "legacy_runnable": bool, "modern_runnable": bool, "comparison_mode": "json-records|stdout-lines",
 "cases": [{"case_id", "description", "args": [str], "legacy": {"exit_code","stdout","stderr","duration_ms"}, "modern": {...},
            "records_total": int, "records_matched": int, "passed": bool,
            "record_diffs": [{"key": "E1001", "status": "match|intentional_fix|regression|missing|extra",
                              "fields": [{"field": "net", "legacy": any, "modern": any, "classification": "match|rounding|regression"}]}]}],
 "records_total": int, "records_matched": int, "intentional_fixes": int, "regressions": int,
 "parity_percent": float, "parity_percent_with_tolerated_fixes": float,
 "suite": {"name": "expected_behavior.py", "passed": int, "failed": int, "total": int, "output": str} | null,
 "unit_tests": {"passed": int, "failed": int, "total": int},
 "proves": [str], "unverified": [str]}
```
### Benchmark
```jsonc
{"status": "idle|running|completed|failed", "started_at": iso, "finished_at": iso|null, "error": str|null,
 "baseline": Metrics|null, "codeshift": Metrics|null}
// Metrics:
{"approach": "naive_single_shot|codeshift_pipeline", "compiled": bool, "executed": bool,
 "parity_percent": float, "records_matched": int, "records_total": int,
 "integration_tests": {"passed": int, "total": int}, "unit_tests": {"passed": int, "total": int}, "test_pass_rate": float,
 "wall_clock_s": float, "total_tokens": int, "models_used": [str], "cost_usd": float,
 "repair_loops": int, "manual_fixes_needed": int, "errors": [str], "integration": Integration|null,
 "files": [{"path": str, "content": str}]}
```
