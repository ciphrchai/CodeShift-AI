#!/usr/bin/env python3
"""
CodeShift AI — Reproducible Fair Benchmark CLI (`eval/run_benchmark.py`)

Runs BOTH:
  1. Naive Baseline (Single-Shot Full-Repo Gemini Prompt, no AST chunking, no sandbox repair)
  2. CodeShift AI (Dependency-Ordered AST Chunking + Isolated Sandbox Verification + Targeted Repair)

on the exact same legacy sample repository and golden characterization test suite, using the
centralized `GeminiModelRouter` (so quota fallbacks and model switches are logged transparently).

Outputs:
  - eval/results.json
  - eval/RESULTS.md

Usage:
  python eval/run_benchmark.py --sample legacy_payroll_app --target python312
  python eval/run_benchmark.py --sample legacy_invoice_js --target python312 --simulate-429
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.config import SAMPLES_DIR, TARGET_BY_ID, get_gemini_api_key, get_model_chain
from backend.pipeline.orchestrator import (
    run_fair_benchmark,
    run_finalize_stages_8_to_10,
    run_pipeline_stages_1_to_7,
)
from backend.schemas import JobSettings, initial_model_usage, initial_stages, utc_now_iso
from backend.storage.store import store


def _load_sample_files(sample_id: str) -> tuple[dict, list[dict]]:
    sample_dir = SAMPLES_DIR / sample_id
    manifest = json.loads((sample_dir / "codeshift.json").read_text(encoding="utf-8"))
    files = []
    for fname in manifest.get("code_files", []):
        p = sample_dir / fname
        if p.exists():
            txt = p.read_text(encoding="utf-8", errors="replace")
            files.append(
                {
                    "path": fname,
                    "language": manifest.get("language", "python"),
                    "kind": "code",
                    "lines": len(txt.splitlines()),
                    "size": len(txt.encode("utf-8")),
                    "content": txt,
                }
            )
    for fname in manifest.get("assets", []):
        p = sample_dir / fname
        if p.exists():
            txt = p.read_text(encoding="utf-8", errors="replace")
            files.append(
                {
                    "path": fname,
                    "language": "text",
                    "kind": "asset",
                    "lines": len(txt.splitlines()),
                    "size": len(txt.encode("utf-8")),
                    "content": txt,
                }
            )
    return manifest, files


def _render_results_md(result: dict) -> str:
    b = result["baseline"] or {}
    c = result["codeshift"] or {}
    lines = [
        "# CodeShift AI — Reproducible Benchmark Results",
        "",
        f"- **Generated At**: `{result['generated_at']}`",
        f"- **Sample**: `{result['sample_id']}` ({result['sample_name']})",
        f"- **Target Stack**: `{result['target']}`",
        f"- **Job ID**: `{result['job_id']}`",
        f"- **Model Chain**: `{', '.join(result['model_chain'])}`",
        f"- **Simulate 429**: `{result['simulate_429']}`",
        "",
        "## Side-by-Side Comparison (Fair Same-Input Evaluation)",
        "",
        "| Metric | Naive Full-Repo Baseline | CodeShift AI Pipeline |",
        "|---|---:|---:|",
        f"| Compiled | {b.get('compiled')} | {c.get('compiled')} |",
        f"| Executed | {b.get('executed')} | {c.get('executed')} |",
        f"| Output Parity % | {b.get('parity_percent', 0)}% ({b.get('records_matched', 0)}/{b.get('records_total', 0)}) | {c.get('parity_percent', 0)}% ({c.get('records_matched', 0)}/{c.get('records_total', 0)}) |",
        f"| Integration Tests | {(b.get('integration_tests') or {}).get('passed', 0)}/{(b.get('integration_tests') or {}).get('total', 0)} | {(c.get('integration_tests') or {}).get('passed', 0)}/{(c.get('integration_tests') or {}).get('total', 0)} |",
        f"| Unit Tests | {(b.get('unit_tests') or {}).get('passed', 0)}/{(b.get('unit_tests') or {}).get('total', 0)} | {(c.get('unit_tests') or {}).get('passed', 0)}/{(c.get('unit_tests') or {}).get('total', 0)} |",
        f"| Overall Test Pass Rate | {b.get('test_pass_rate', 0)}% | {c.get('test_pass_rate', 0)}% |",
        f"| Wall-Clock Time (s) | {b.get('wall_clock_s', 0)}s | {c.get('wall_clock_s', 0)}s |",
        f"| Total Tokens | {b.get('total_tokens', 0):,} | {c.get('total_tokens', 0):,} |",
        f"| Models Used | {', '.join(b.get('models_used') or []) or 'N/A'} | {', '.join(c.get('models_used') or []) or 'N/A'} |",
        f"| Estimated Cost (USD) | ${b.get('cost_usd', 0):.5f} | ${c.get('cost_usd', 0):.5f} |",
        f"| Targeted Repair Loops | {b.get('repair_loops', 0)} | {c.get('repair_loops', 0)} |",
        f"| Est. Manual Fixes Needed | {b.get('manual_fixes_needed', 0)} | {c.get('manual_fixes_needed', 0)} |",
        "",
        "## Model Switch & Quota Fallback Events",
        "",
    ]
    switches = result.get("model_switch_events") or []
    if switches:
        lines.append("| Timestamp | Chunk | From -> To | Reason | Simulated |")
        lines.append("|---|---|---|---|---|")
        for sw in switches:
            lines.append(
                f"| `{sw.get('timestamp')}` | `{sw.get('chunk_id') or '-'}` | `{sw.get('from_model')}` -> `{sw.get('to_model')}` | `{sw.get('reason')}` | {'Yes' if sw.get('simulated') else 'No'} |"
            )
    else:
        lines.append("No model switches occurred during this run.")

    lines.append("")
    lines.append("## Baseline Errors (Logged Transparently)")
    lines.append("")
    b_errs = b.get("errors") or []
    if b_errs:
        for e in b_errs:
            lines.append(f"- `{e}`")
    else:
        lines.append("None.")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="CodeShift AI Fair Benchmark Runner")
    parser.add_argument("--sample", default="legacy_payroll_app", help="Sample directory under samples/")
    parser.add_argument("--target", default="python312", choices=list(TARGET_BY_ID.keys()))
    parser.add_argument("--simulate-429", action="store_true", help="Simulate one 429 on primary model to test fallback")
    parser.add_argument("--max-repairs", type=int, default=2, help="Max targeted repair attempts per chunk")
    parser.add_argument("--out-dir", default=str(ROOT / "eval"), help="Output directory for results.json and RESULTS.md")
    args = parser.parse_args()

    if not get_gemini_api_key():
        print("ERROR: GEMINI_API_KEY is not set. Add it to .env before running eval/run_benchmark.py.", file=sys.stderr)
        return 2

    manifest, files = _load_sample_files(args.sample)
    chain = get_model_chain()
    settings = JobSettings(
        simulate_429=args.simulate_429,
        max_repair_attempts=args.max_repairs,
        model_chain=chain,
    )

    job_id = store.new_job_id()
    now = utc_now_iso()
    job = {
        "id": job_id,
        "created_at": now,
        "updated_at": now,
        "status": "created",
        "source": {"kind": "demo", "name": manifest.get("name", args.sample), "sample_id": args.sample},
        "source_language": manifest.get("language", "python"),
        "target": args.target,
        "target_label": TARGET_BY_ID[args.target]["label"],
        "settings": settings.model_dump(),
        "manifest": {
            "entrypoint": manifest.get("entrypoint"),
            "run_args": manifest.get("run_args", []),
            "test_inputs": manifest.get("test_inputs"),
        },
        "files": files,
        "stages": initial_stages(),
        "analysis": None,
        "graph": None,
        "chunks": [],
        "model_usage": initial_model_usage(),
        "error": None,
        "integration": None,
        "report": None,
        "benchmark": None,
    }
    store.create_job(job)

    print(f"[CodeShift Eval] Running 10-stage pipeline on `{args.sample}` -> `{args.target}` (job={job_id})...")
    t0 = time.perf_counter()
    run_pipeline_stages_1_to_7(job_id)

    job = store.get_job(job_id)
    if not job or job["status"] in ("failed", "paused"):
        print(f"[CodeShift Eval] Pipeline stopped with status={job.get('status') if job else 'missing'}: {job.get('error') if job else ''}", file=sys.stderr)
        return 1

    # Auto-accept all chunks for CLI benchmark finalization
    def accept_all(j):
        ts = utc_now_iso()
        for c in j["chunks"]:
            c["review"]["decision"] = "accepted"
            c["review"]["decided_at"] = ts
            c["status"] = "accepted"

    store.update_job(job_id, accept_all)
    run_finalize_stages_8_to_10(job_id)

    print("[CodeShift Eval] Running Naive Full-Repo Baseline on exact same inputs & test suite...")
    run_fair_benchmark(job_id)
    total_elapsed = round(time.perf_counter() - t0, 2)

    final_job = store.get_job(job_id)
    bench = final_job.get("benchmark") or {}
    result = {
        "generated_at": utc_now_iso(),
        "job_id": job_id,
        "sample_id": args.sample,
        "sample_name": manifest.get("name", args.sample),
        "target": args.target,
        "model_chain": chain,
        "simulate_429": args.simulate_429,
        "total_eval_wall_clock_s": total_elapsed,
        "baseline": bench.get("baseline"),
        "codeshift": bench.get("codeshift"),
        "model_switch_events": (final_job.get("model_usage") or {}).get("switch_events", []),
        "model_usage": final_job.get("model_usage"),
    }

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    (out_dir / "RESULTS.md").write_text(_render_results_md(result), encoding="utf-8")
    print(f"[CodeShift Eval] Done in {total_elapsed}s! Wrote {out_dir / 'results.json'} and {out_dir / 'RESULTS.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
