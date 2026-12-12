from __future__ import annotations

import copy
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from backend.config import TARGET_BY_ID
from backend.llm.model_router import (
    AllModelsExhaustedError,
    GeminiNotConfiguredError,
    LLMCallResult,
    router,
)
from backend.pipeline.analyzer import analyze_files, build_chunks, build_dependency_graph
from backend.pipeline.integration import assemble_project, run_integration_parity
from backend.pipeline.parsing import (
    MODERNIZED_CODE_KEYS,
    UNIT_TESTS_KEYS,
    extract_code_field as _extract_code_field,
    normalize_llm_dict,
)
from backend.pipeline.prompts import (
    CONVERT_SYSTEM_INSTRUCTION,
    build_chunk_convert_prompt,
    build_chunk_repair_prompt,
    build_naive_baseline_prompt,
)
from backend.pipeline.report import generate_audit_report
from backend.pipeline.sandbox import scrubbed_env, verify_chunk_in_sandbox
from backend.schemas import utc_now_iso
from backend.storage.store import store


class SourceLineMappingItem(BaseModel):
    generated_symbol: str
    source_file: str
    start_line: int
    end_line: int
    note: str = ""


class RiskFlagItem(BaseModel):
    category: str
    severity: str
    description: str


class ChunkConversionSchema(BaseModel):
    modernized_code: str
    exported_signatures: list[str] = Field(default_factory=list)
    unit_tests: str = ""
    source_line_mapping: list[SourceLineMappingItem] = Field(default_factory=list)
    rationale: str = ""
    confidence_score: int = 80
    risk_flags: list[RiskFlagItem] = Field(default_factory=list)


def _validate_chunk_payload(parsed: Any) -> str | None:
    if not _extract_code_field(parsed, MODERNIZED_CODE_KEYS):
        return "Response JSON is missing a non-empty modernized_code field."
    return None


def _preserve_existing_review(existing_chunk: dict[str, Any], updated_chunk: dict[str, Any], *, allow_reset_on_edit: bool = False, edited: bool = False) -> dict[str, Any]:
    """Preserve human review decisions/notes and accepted/rejected status across concurrent saves."""
    ex_rev = existing_chunk.get("review") or {}
    if ex_rev.get("decision") in ("accepted", "rejected"):
        if not (allow_reset_on_edit and edited):
            updated_chunk["review"] = copy.deepcopy(ex_rev)
            updated_chunk["status"] = ex_rev["decision"]
        else:
            # Explicit human edit resets decision so user re-approves edited code
            updated_chunk["review"] = {
                "decision": None,
                "note": ex_rev.get("note", ""),
                "decided_at": None,
                "edited": True,
            }
    elif ex_rev.get("note") or ex_rev.get("edited"):
        cur_rev = updated_chunk.get("review") or {}
        if not cur_rev.get("note") and ex_rev.get("note"):
            cur_rev["note"] = ex_rev["note"]
        if ex_rev.get("edited"):
            cur_rev["edited"] = True
        updated_chunk["review"] = cur_rev
    return updated_chunk


def _set_stage(job_id: str, stage_id: int, status: str, detail: str = "") -> None:
    now = utc_now_iso()

    def mutate(job: dict[str, Any]) -> None:
        for st in job["stages"]:
            if st["id"] == stage_id:
                st["status"] = status
                if detail:
                    st["detail"] = detail
                if status == "running" and not st["started_at"]:
                    st["started_at"] = now
                if status in ("passed", "failed", "flagged", "skipped"):
                    st["finished_at"] = now
                break

    store.update_job(job_id, mutate)
    lvl = "error" if status == "failed" else ("warn" if status in ("retrying", "flagged") else ("success" if status == "passed" else "info"))
    store.emit_event(
        job_id,
        "stage",
        f"Stage {stage_id:02d} -> {status.upper()}" + (f": {detail}" if detail else ""),
        stage=stage_id,
        level=lvl,
        data={"stage_id": stage_id, "status": status, "detail": detail},
    )


def _record_usage_callbacks(job_id: str, stage_id: int):
    """Build on_call and on_switch callbacks that persist to Job.model_usage and emit SSE events."""

    def on_call(call_ev: dict[str, Any]) -> None:
        def mutate(job: dict[str, Any]) -> None:
            u = job["model_usage"]
            m = call_ev["model"]
            u["current_model"] = m
            u["calls"].append(call_ev)
            pm = u["per_model"].setdefault(
                m,
                {
                    "calls": 0,
                    "failures": 0,
                    "prompt_tokens": 0,
                    "candidates_tokens": 0,
                    "total_tokens": 0,
                    "cost_usd": 0.0,
                    "latency_ms_total": 0,
                },
            )
            pm["calls"] += 1
            if not call_ev["ok"]:
                pm["failures"] += 1
            pm["prompt_tokens"] += call_ev["prompt_tokens"]
            pm["candidates_tokens"] += call_ev["candidates_tokens"]
            pm["total_tokens"] += call_ev["total_tokens"]
            pm["cost_usd"] = round(pm["cost_usd"] + call_ev["cost_usd"], 6)
            pm["latency_ms_total"] += call_ev["latency_ms"]
            u["total_tokens"] += call_ev["total_tokens"]
            u["total_cost_usd"] = round(u["total_cost_usd"] + call_ev["cost_usd"], 6)

        store.update_job(job_id, mutate)
        if call_ev["ok"]:
            store.emit_event(
                job_id,
                "model_call",
                f"Gemini [{call_ev['model']}] ({call_ev['purpose']} {call_ev.get('chunk_id') or ''}) OK — "
                f"{call_ev['total_tokens']} tokens, {call_ev['latency_ms']}ms",
                stage=stage_id,
                level="info",
                data=call_ev,
            )
        else:
            store.emit_event(
                job_id,
                "model_call",
                f"Gemini [{call_ev['model']}] failed: {call_ev.get('error', '')[:160]}",
                stage=stage_id,
                level="warn",
                data=call_ev,
            )

    def on_switch(sw_ev: dict[str, Any]) -> None:
        def mutate(job: dict[str, Any]) -> None:
            job["model_usage"]["switch_events"].append(sw_ev)
            if sw_ev.get("to_model"):
                job["model_usage"]["current_model"] = sw_ev["to_model"]

        store.update_job(job_id, mutate)
        sim_tag = " [SIMULATED 429]" if sw_ev.get("simulated") else ""
        msg = (
            f"Auto-switched model{sim_tag}: {sw_ev['from_model']} -> {sw_ev.get('to_model') or 'NONE'} "
            f"({sw_ev['reason']})"
        )
        store.emit_event(
            job_id,
            "model_switch",
            msg,
            stage=stage_id,
            level="warn",
            data=sw_ev,
        )

    return on_call, on_switch


def _collect_dependency_context(job: dict[str, Any], chunk: dict[str, Any]) -> tuple[dict[str, list[str]], dict[str, str], dict[str, str]]:
    """Return (dep_signatures, dep_snippets, dep_files_for_sandbox) for a chunk."""
    dep_sigs: dict[str, list[str]] = {}
    dep_snips: dict[str, str] = {}
    dep_files: dict[str, str] = {}
    chunk_by_mod = {c["module"]: c for c in job.get("chunks", [])}
    for dm in chunk.get("depends_on_modules", []):
        dc = chunk_by_mod.get(dm)
        if dc and dc.get("modernized_code"):
            dep_sigs[dm] = dc.get("exported_signatures") or []
            dep_snips[dm] = dc["modernized_code"]
            dep_files[dc["target_file"]] = dc["modernized_code"]
    return dep_sigs, dep_snips, dep_files


def _asset_files_map(job: dict[str, Any]) -> dict[str, str]:
    return {f["path"]: f["content"] for f in job.get("files", []) if f.get("kind") != "code"}


def _apply_llm_output_to_chunk(chunk: dict[str, Any], parsed: Any, model: str) -> None:
    obj = normalize_llm_dict(parsed)
    # Defensively extract modernized_code and NEVER overwrite a previously generated non-empty module with ""
    new_code = _extract_code_field(obj, MODERNIZED_CODE_KEYS)
    if new_code:
        chunk["modernized_code"] = new_code
    elif chunk.get("modernized_code") is None:
        chunk["modernized_code"] = ""

    new_tests = _extract_code_field(obj, UNIT_TESTS_KEYS)
    if new_tests:
        chunk["unit_tests"] = new_tests
    elif chunk.get("unit_tests") is None:
        chunk["unit_tests"] = ""

    # Keep canonical original_code alias alongside legacy_code
    if chunk.get("legacy_code") and not chunk.get("original_code"):
        chunk["original_code"] = chunk["legacy_code"]
    sigs = obj.get("exported_signatures")
    if isinstance(sigs, list):
        chunk["exported_signatures"] = [str(s) for s in sigs]
    mapping = obj.get("source_line_mapping")
    if isinstance(mapping, list):
        clean_map = []
        for item in mapping:
            if isinstance(item, dict):
                clean_map.append(
                    {
                        "generated_symbol": str(item.get("generated_symbol", "")),
                        "source_file": str(item.get("source_file", chunk["source_file"])),
                        "start_line": int(item.get("start_line") or 1),
                        "end_line": int(item.get("end_line") or chunk["end_line"]),
                        "note": str(item.get("note", "")),
                    }
                )
        chunk["source_line_mapping"] = clean_map
    chunk["rationale"] = str(obj.get("rationale") or "")
    try:
        conf = int(obj.get("confidence_score"))
        chunk["confidence_score"] = max(0, min(100, conf))
    except Exception:
        chunk["confidence_score"] = 75
    flags = obj.get("risk_flags")
    if isinstance(flags, list):
        clean_flags = []
        for fl in flags:
            if isinstance(fl, dict):
                clean_flags.append(
                    {
                        "category": str(fl.get("category", "other")),
                        "severity": str(fl.get("severity", "medium")),
                        "description": str(fl.get("description", "")),
                    }
                )
        chunk["risk_flags"] = clean_flags
    chunk["model_used"] = model


def _compute_human_review_reasons(chunk: dict[str, Any], sandbox: dict[str, Any]) -> list[str]:
    reasons: list[str] = []
    if not sandbox.get("passed"):
        reasons.append(f"Sandbox verification failed (exit={sandbox.get('exit_code')}, failed={sandbox.get('tests_failed')}).")
    if sandbox.get("policy_violations"):
        reasons.append("Static sandbox policy warnings: " + "; ".join(sandbox["policy_violations"]))
    if chunk.get("risk_category") == "high-security":
        reasons.append("Security-sensitive module (weak hashing, hardcoded credentials, or SQL construction).")
    elif chunk.get("risk_category") == "ambiguous-logic":
        reasons.append("Ambiguous legacy logic detected (bare except or undocumented override).")
    for fl in chunk.get("risk_flags", []):
        if fl.get("category") in ("security", "ambiguous") or fl.get("severity") == "high":
            reasons.append(f"[{fl.get('category')}/{fl.get('severity')}] {fl.get('description')}")
    # Deduplicate preserving order
    seen: set[str] = set()
    unique: list[str] = []
    for r in reasons:
        if r not in seen:
            seen.add(r)
            unique.append(r)
    return unique


def run_pipeline_stages_1_to_7(job_id: str, *, is_resume: bool = False) -> None:
    """Background worker executing Stages 01 through 07, stopping cleanly at Stage 08 Human Review Gate."""
    job = store.get_job(job_id)
    if not job:
        return

    try:
        store.update_job(job_id, lambda j: (j.__setitem__("status", "running"), j.__setitem__("error", None)))
        store.emit_event(
            job_id,
            "job_status",
            "Resuming pipeline from failed chunk..." if is_resume else "Starting CodeShift AI 10-stage pipeline...",
            level="info",
            data={"status": "running"},
        )

        # ---- Stage 01: Upload & Validate (already validated on create) ----
        if not is_resume:
            code_cnt = sum(1 for f in job["files"] if f.get("kind") == "code")
            _set_stage(job_id, 1, "passed", f"Validated {code_cnt} code file(s) and {len(job['files']) - code_cnt} asset(s).")

            # ---- Stage 02: Static Analysis ----
            _set_stage(job_id, 2, "running", "Parsing AST / Tree-Sitter symbols & imports...")
            analysis = analyze_files(job["files"], job.get("manifest"))
            store.update_job(job_id, lambda j: j.__setitem__("analysis", analysis))
            parsers = sorted({m["parser"] for m in analysis["modules"]})
            _set_stage(
                job_id,
                2,
                "passed",
                f"Analyzed {len(analysis['modules'])} modules using {', '.join(parsers)}.",
            )

            # ---- Stage 03: Dependency Mapping ----
            _set_stage(job_id, 3, "running", "Building directed dependency graph (NetworkX DAG)...")
            graph = build_dependency_graph(analysis)
            store.update_job(job_id, lambda j: j.__setitem__("graph", graph))
            order_str = " -> ".join(graph["topological_order"])
            _set_stage(
                job_id,
                3,
                "passed",
                f"DAG built ({len(graph['edges'])} edges, {len(graph['cycles_broken'])} cycles broken). Order: {order_str}",
            )

            # ---- Stage 04: Dependency-Ordered Chunking ----
            _set_stage(job_id, 4, "running", "Creating topologically ordered chunks with static risk tags...")
            chunks = build_chunks(job["files"], analysis, graph, job["target"])
            store.update_job(job_id, lambda j: j.__setitem__("chunks", chunks))
            _set_stage(job_id, 4, "passed", f"Prepared {len(chunks)} dependency-ordered chunks.")

        # Reload latest job state
        job = store.get_job(job_id)
        assert job is not None
        settings = job.get("settings") or {}
        chain = settings.get("model_chain") or None
        max_tokens = int(settings.get("max_tokens_per_model") or 0)
        simulate_429 = bool(settings.get("simulate_429", False))
        max_repairs = int(settings.get("max_repair_attempts", 2))
        assets = _asset_files_map(job)
        ep_mods = {m["module"] for m in (job.get("analysis") or {}).get("modules", []) if m.get("is_entrypoint")}

        _set_stage(job_id, 5, "running", "Converting chunks in topological order via GeminiModelRouter...")
        _set_stage(job_id, 6, "running", "Verifying each chunk in isolated sandbox...")

        any_repairs = False
        any_flagged = False

        for idx, ch in enumerate(job["chunks"]):
            chunk_id = ch["id"]
            if ch["status"] in ("verified", "needs_human_review", "accepted", "rejected"):
                if ch["status"] == "needs_human_review":
                    any_flagged = True
                continue

            # Refresh job for latest converted dependencies
            job = store.get_job(job_id)
            assert job is not None
            dep_sigs, dep_snips, dep_files = _collect_dependency_context(job, ch)

            # Persist chunk progress atomically (deepcopy + preserve any concurrent human review)
            def _save_ch(cid=chunk_id):
                chunk_copy = copy.deepcopy(ch)
                def m(j):
                    for i2, c2 in enumerate(j["chunks"]):
                        if c2["id"] == cid:
                            j["chunks"][i2] = _preserve_existing_review(c2, chunk_copy)
                            break
                store.update_job(job_id, m)

            # Mark chunk converting
            def _mark_status(st_val: str, cid: str = chunk_id):
                ch["status"] = st_val
                def m(j):
                    for c in j["chunks"]:
                        if c["id"] == cid:
                            if (c.get("review") or {}).get("decision") not in ("accepted", "rejected"):
                                c["status"] = st_val
                            break
                store.update_job(job_id, m)

            _mark_status("converting")
            store.emit_event(
                job_id,
                "chunk",
                f"[{chunk_id}] Converting `{ch['source_file']}` -> `{ch['target_file']}` (deps: {ch['depends_on_modules'] or 'leaf'})",
                stage=5,
                level="info",
                data={
                    "chunk_id": chunk_id,
                    "status": "converting",
                    "model_used": ch.get("model_used"),
                    "confidence_score": ch.get("confidence_score"),
                    "has_modernized_code": bool(ch.get("modernized_code")),
                },
            )

            on_call_5, on_switch_5 = _record_usage_callbacks(job_id, 5)
            prompt = build_chunk_convert_prompt(
                chunk=ch,
                target=job["target"],
                dep_signatures=dep_sigs,
                dep_snippets=dep_snips,
                is_entrypoint=(ch["module"] in ep_mods),
                manifest=job.get("manifest"),
            )

            t_att = utc_now_iso()
            res: LLMCallResult = router.generate(
                prompt=prompt,
                system_instruction=CONVERT_SYSTEM_INSTRUCTION,
                expect_json=True,
                response_schema=ChunkConversionSchema,
                validator=_validate_chunk_payload,
                thinking_level="low",
                purpose="convert",
                chunk_id=chunk_id,
                job_id=job_id,
                chain=chain,
                max_tokens_per_model=max_tokens,
                simulate_429=simulate_429,
                on_call=on_call_5,
                on_switch=on_switch_5,
            )

            parsed = normalize_llm_dict(res.parsed_json)
            _apply_llm_output_to_chunk(ch, parsed, res.model)
            # Persist modernized_code immediately BEFORE starting sandbox verification
            ch["status"] = "verifying"
            _save_ch()

            # ---- Stage 06: Isolated Sandbox Verification ----
            sbx = verify_chunk_in_sandbox(
                module_name=ch["module"],
                target_file=ch["target_file"],
                modernized_code=ch["modernized_code"] or "",
                unit_tests=ch["unit_tests"] or "",
                target=job["target"],
                dependency_files=dep_files,
                asset_files=assets,
            )
            ch["sandbox"] = sbx
            attempt_no = len(ch["attempts"]) + 1
            att_rec = {
                "attempt": attempt_no,
                "kind": "initial",
                "model": res.model,
                "started_at": t_att,
                "latency_ms": res.latency_ms,
                "total_tokens": res.total_tokens,
                "error": None if sbx["passed"] else (sbx["stderr"] or sbx["stdout"])[-600:],
                "sandbox": sbx,
                "outcome": "passed" if sbx["passed"] else "failed",
            }
            ch["attempts"].append(att_rec)
            store.save_attempt_artifact(
                job_id,
                chunk_id,
                attempt_no,
                {"attempt": att_rec, "parsed": parsed, "switch_events": res.switch_events},
            )

            # Persist chunk state strictly BEFORE emitting SSE event
            _save_ch()
            store.emit_event(
                job_id,
                "sandbox",
                f"[{chunk_id}] Sandbox {'PASSED' if sbx['passed'] else 'FAILED'} "
                f"({sbx['tests_passed']}/{sbx['tests_total']} tests, {sbx['duration_ms']}ms, model={res.model})",
                stage=6,
                level="success" if sbx["passed"] else "error",
                data={"chunk_id": chunk_id, "passed": sbx["passed"], "tests_passed": sbx["tests_passed"], "tests_total": sbx["tests_total"]},
            )

            # ---- Stage 07: Targeted Failed-Chunk Repair Loop ----
            repair_idx = 0
            while not sbx["passed"] and repair_idx < max_repairs:
                repair_idx += 1
                any_repairs = True
                _set_stage(job_id, 7, "retrying", f"Repairing {chunk_id} (attempt {repair_idx}/{max_repairs})...")
                _mark_status("repairing")
                store.emit_event(
                    job_id,
                    "chunk",
                    f"[{chunk_id}] Targeted repair attempt {repair_idx}/{max_repairs} (passing chunks untouched)...",
                    stage=7,
                    level="warn",
                    data={
                        "chunk_id": chunk_id,
                        "status": "repairing",
                        "repair_attempt": repair_idx,
                        "model_used": ch.get("model_used"),
                        "confidence_score": ch.get("confidence_score"),
                        "has_modernized_code": bool(ch.get("modernized_code")),
                    },
                )

                on_call_7, on_switch_7 = _record_usage_callbacks(job_id, 7)
                rep_prompt = build_chunk_repair_prompt(
                    chunk=ch,
                    target=job["target"],
                    dep_signatures=dep_sigs,
                    previous_code=ch["modernized_code"] or "",
                    previous_tests=ch["unit_tests"] or "",
                    sandbox_result=sbx,
                    attempt_number=repair_idx,
                )
                t_rep = utc_now_iso()
                rep_res: LLMCallResult = router.generate(
                    prompt=rep_prompt,
                    system_instruction=CONVERT_SYSTEM_INSTRUCTION,
                    expect_json=True,
                    response_schema=ChunkConversionSchema,
                    validator=_validate_chunk_payload,
                    thinking_level="low",
                    purpose="repair",
                    chunk_id=chunk_id,
                    job_id=job_id,
                    chain=chain,
                    max_tokens_per_model=max_tokens,
                    simulate_429=False,
                    on_call=on_call_7,
                    on_switch=on_switch_7,
                )
                rep_parsed = normalize_llm_dict(rep_res.parsed_json)
                _apply_llm_output_to_chunk(ch, rep_parsed, rep_res.model)
                _save_ch()

                sbx = verify_chunk_in_sandbox(
                    module_name=ch["module"],
                    target_file=ch["target_file"],
                    modernized_code=ch["modernized_code"] or "",
                    unit_tests=ch["unit_tests"] or "",
                    target=job["target"],
                    dependency_files=dep_files,
                    asset_files=assets,
                )
                ch["sandbox"] = sbx
                attempt_no = len(ch["attempts"]) + 1
                rep_att = {
                    "attempt": attempt_no,
                    "kind": "repair",
                    "model": rep_res.model,
                    "started_at": t_rep,
                    "latency_ms": rep_res.latency_ms,
                    "total_tokens": rep_res.total_tokens,
                    "error": None if sbx["passed"] else (sbx["stderr"] or sbx["stdout"])[-600:],
                    "sandbox": sbx,
                    "outcome": "passed" if sbx["passed"] else "failed",
                }
                ch["attempts"].append(rep_att)
                store.save_attempt_artifact(
                    job_id,
                    chunk_id,
                    attempt_no,
                    {"attempt": rep_att, "parsed": rep_parsed, "switch_events": rep_res.switch_events},
                )
                # Persist chunk state strictly BEFORE emitting SSE event
                _save_ch()
                store.emit_event(
                    job_id,
                    "sandbox",
                    f"[{chunk_id}] Repair #{repair_idx} sandbox {'PASSED' if sbx['passed'] else 'FAILED'} "
                    f"({sbx['tests_passed']}/{sbx['tests_total']} tests, model={rep_res.model})",
                    stage=7,
                    level="success" if sbx["passed"] else "error",
                    data={"chunk_id": chunk_id, "repair_attempt": repair_idx, "passed": sbx["passed"]},
                )

            # Compute final pre-review status and persist strictly BEFORE emitting SSE event
            review_reasons = _compute_human_review_reasons(ch, sbx)
            ch["needs_human_review_reasons"] = review_reasons
            if review_reasons:
                ch["status"] = "needs_human_review"
                any_flagged = True
                _save_ch()
                store.emit_event(
                    job_id,
                    "chunk",
                    f"[{chunk_id}] Flagged for Human Review: {review_reasons[0]}",
                    stage=7,
                    level="warn",
                    data={
                        "chunk_id": chunk_id,
                        "status": "needs_human_review",
                        "reasons": review_reasons,
                        "model_used": ch.get("model_used"),
                        "confidence_score": ch.get("confidence_score"),
                        "has_modernized_code": bool(ch.get("modernized_code")),
                    },
                )
            else:
                ch["status"] = "verified"
                _save_ch()
                store.emit_event(
                    job_id,
                    "chunk",
                    f"[{chunk_id}] Verified ({sbx['tests_passed']}/{sbx['tests_total']} unit tests passed).",
                    stage=6,
                    level="success",
                    data={
                        "chunk_id": chunk_id,
                        "status": "verified",
                        "model_used": ch.get("model_used"),
                        "confidence_score": ch.get("confidence_score"),
                        "has_modernized_code": bool(ch.get("modernized_code")),
                    },
                )

        # Mark Stages 05, 06, 07 complete and pause at Stage 08 Human Review Gate
        _set_stage(job_id, 5, "passed", f"Converted {len(job['chunks'])} chunks in topological order.")
        _set_stage(job_id, 6, "passed", "Isolated sandbox verification completed for all chunks.")
        if any_repairs:
            _set_stage(job_id, 7, "flagged" if any_flagged else "passed", "Targeted repair loop completed.")
        else:
            _set_stage(job_id, 7, "flagged" if any_flagged else "passed", "No repair retries needed." if not any_flagged else "Security/ambiguity flags routed to human review.")

        _set_stage(job_id, 8, "flagged", "Awaiting human-in-the-loop review & sign-off before assembly.")
        store.update_job(job_id, lambda j: j.__setitem__("status", "awaiting_review"))
        store.emit_event(
            job_id,
            "job_status",
            "Pipeline ready for Human-in-the-Loop Chunk Review (Stage 08).",
            stage=8,
            level="success",
            data={"status": "awaiting_review"},
        )

    except AllModelsExhaustedError as exc:
        # Determine resume_from_chunk
        cur_job = store.get_job(job_id) or {}
        resume_cid = None
        for c in cur_job.get("chunks", []):
            if c.get("status") not in ("verified", "needs_human_review", "accepted", "rejected"):
                resume_cid = c["id"]
                break

        err_obj = {
            "code": "ALL_MODELS_EXHAUSTED",
            "message": str(exc),
            "failures": exc.failures,
            "resume_from_chunk": resume_cid,
        }
        store.update_job(job_id, lambda j: (j.__setitem__("status", "paused"), j.__setitem__("error", err_obj)))
        _set_stage(job_id, 5, "failed", f"All Gemini models exhausted. Resumable from {resume_cid or 'last chunk'}.")
        store.emit_event(
            job_id,
            "error",
            f"ALL_MODELS_EXHAUSTED: {exc}. Verified chunks preserved; resume from {resume_cid}.",
            stage=5,
            level="error",
            data=err_obj,
        )

    except GeminiNotConfiguredError as exc:
        err_obj = {
            "code": "GEMINI_NOT_CONFIGURED",
            "message": str(exc),
            "failures": [],
            "resume_from_chunk": None,
        }
        store.update_job(job_id, lambda j: (j.__setitem__("status", "failed"), j.__setitem__("error", err_obj)))
        _set_stage(job_id, 5, "failed", str(exc))
        store.emit_event(job_id, "error", str(exc), stage=5, level="error", data=err_obj)

    except Exception as exc:
        err_obj = {
            "code": "PIPELINE_ERROR",
            "message": str(exc),
            "failures": [],
            "resume_from_chunk": None,
        }
        store.update_job(job_id, lambda j: (j.__setitem__("status", "failed"), j.__setitem__("error", err_obj)))
        store.emit_event(job_id, "error", f"Pipeline error: {exc}", level="error", data=err_obj)


def rerun_chunk_sandbox(
    job_id: str,
    chunk_id: str,
    *,
    modernized_code: str | None = None,
    unit_tests: str | None = None,
) -> dict[str, Any]:
    """Synchronously re-run sandbox verification on a chunk (after optional human edit)."""
    job = store.get_job(job_id)
    if not job:
        raise KeyError(f"Job {job_id} not found")

    target_chunk = None
    for c in job.get("chunks", []):
        if c["id"] == chunk_id:
            target_chunk = c
            break
    if not target_chunk:
        raise KeyError(f"Chunk {chunk_id} not found")

    edited = False
    if modernized_code is not None and modernized_code != target_chunk.get("modernized_code"):
        target_chunk["modernized_code"] = modernized_code
        edited = True
    if unit_tests is not None and unit_tests != target_chunk.get("unit_tests"):
        target_chunk["unit_tests"] = unit_tests
        edited = True
    if edited:
        target_chunk["review"]["edited"] = True

    _, _, dep_files = _collect_dependency_context(job, target_chunk)
    assets = _asset_files_map(job)

    t0 = utc_now_iso()
    sbx = verify_chunk_in_sandbox(
        module_name=target_chunk["module"],
        target_file=target_chunk["target_file"],
        modernized_code=target_chunk.get("modernized_code") or "",
        unit_tests=target_chunk.get("unit_tests") or "",
        target=job["target"],
        dependency_files=dep_files,
        asset_files=assets,
    )
    target_chunk["sandbox"] = sbx
    attempt_no = len(target_chunk["attempts"]) + 1
    target_chunk["attempts"].append(
        {
            "attempt": attempt_no,
            "kind": "human_edit" if edited else "repair",
            "model": None,
            "started_at": t0,
            "latency_ms": sbx["duration_ms"],
            "total_tokens": 0,
            "error": None if sbx["passed"] else (sbx["stderr"] or sbx["stdout"])[-600:],
            "sandbox": sbx,
            "outcome": "passed" if sbx["passed"] else "failed",
        }
    )

    reasons = _compute_human_review_reasons(target_chunk, sbx)
    target_chunk["needs_human_review_reasons"] = reasons
    if edited or target_chunk["review"]["decision"] not in ("accepted", "rejected"):
        target_chunk["status"] = "needs_human_review" if reasons else "verified"

    saved_chunk: dict[str, Any] = target_chunk

    def mutate(j: dict[str, Any]) -> None:
        nonlocal saved_chunk
        for idx, c in enumerate(j["chunks"]):
            if c["id"] == chunk_id:
                merged = _preserve_existing_review(
                    c,
                    copy.deepcopy(target_chunk),
                    allow_reset_on_edit=True,
                    edited=edited,
                )
                j["chunks"][idx] = merged
                saved_chunk = merged
                break

    store.update_job(job_id, mutate)
    store.emit_event(
        job_id,
        "sandbox",
        f"[{chunk_id}] Re-run sandbox ({'human edit' if edited else 're-verify'}): "
        f"{'PASSED' if sbx['passed'] else 'FAILED'} ({sbx['tests_passed']}/{sbx['tests_total']} tests)",
        stage=8,
        level="success" if sbx["passed"] else "error",
        data={"chunk_id": chunk_id, "passed": sbx["passed"], "edited": edited},
    )
    return saved_chunk


def run_finalize_stages_8_to_10(job_id: str) -> None:
    """Background worker for Stage 08 Assembly -> Stage 09 Integration & Parity -> Stage 10 Audit Report."""
    job = store.get_job(job_id)
    if not job:
        return
    try:
        store.update_job(job_id, lambda j: j.__setitem__("status", "finalizing"))
        _set_stage(job_id, 8, "running", "Assembling human-reviewed modernized chunks...")
        d = store.job_dir(job_id)
        assembled_dir = d / "assembled"
        original_dir = d / "original"
        written = assemble_project(job=job, assembled_dir=assembled_dir)
        _set_stage(job_id, 8, "passed", f"Assembled {len(written)} files into jobs/{job_id}/assembled/.")

        # Stage 09: Project-Level Integration & Output Parity Testing
        _set_stage(job_id, 9, "running", "Running legacy vs. modernized integration & output parity tests...")
        job = store.get_job(job_id)
        assert job is not None
        integration = run_integration_parity(job=job, original_dir=original_dir, modern_dir=assembled_dir)
        store.update_job(job_id, lambda j: j.__setitem__("integration", integration))
        parity_str = (
            f"Exact parity {integration['parity_percent']}% "
            f"(with tolerated Decimal fixes: {integration['parity_percent_with_tolerated_fixes']}%, "
            f"{integration['regressions']} regressions)"
        )
        _set_stage(
            job_id,
            9,
            "passed" if integration["regressions"] == 0 else "flagged",
            parity_str,
        )

        # Stage 10: Audit-Ready Migration Report
        _set_stage(job_id, 10, "running", "Generating audit-ready Migration Report & export bundle...")
        job = store.get_job(job_id)
        assert job is not None
        markdown, report_json = generate_audit_report(job)
        store.save_report_artifacts(job_id, markdown, report_json)
        report_obj = {
            "generated_at": utc_now_iso(),
            "markdown": markdown,
            "summary_model": (job.get("model_usage") or {}).get("current_model"),
        }
        store.update_job(
            job_id,
            lambda j: (j.__setitem__("report", report_obj), j.__setitem__("status", "completed")),
        )
        _set_stage(job_id, 10, "passed", "Audit-ready Markdown/JSON report and modernized .zip ready.")
        store.emit_event(
            job_id,
            "job_status",
            "Migration finalized! Integration parity & Audit Report are ready.",
            stage=10,
            level="success",
            data={"status": "completed", "parity_percent": integration["parity_percent"]},
        )
    except Exception as exc:
        store.update_job(
            job_id,
            lambda j: (
                j.__setitem__("status", "failed"),
                j.__setitem__("error", {"code": "PIPELINE_ERROR", "message": str(exc), "failures": [], "resume_from_chunk": None}),
            ),
        )
        store.emit_event(job_id, "error", f"Finalization error: {exc}", level="error")


def _check_directory_compiles(directory: Path, target: str) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if target == "python312":
        py_files = sorted(directory.glob("*.py"))
        if not py_files:
            return False, ["No .py files generated."]
        env = scrubbed_env()
        for f in py_files:
            cp = subprocess.run(
                [sys.executable, "-m", "py_compile", str(f)],
                cwd=directory,
                capture_output=True,
                text=True,
                timeout=10,
                env=env,
            )
            if cp.returncode != 0:
                errors.append(f"{f.name}: {(cp.stderr or cp.stdout).strip()[:300]}")
        return len(errors) == 0, errors
    else:
        ts_files = sorted(directory.glob("*.ts"))
        return (len(ts_files) > 0), ([] if ts_files else ["No .ts files generated."])


def _compute_metrics_from_integration(
    *,
    approach: str,
    compiled: bool,
    integration: dict[str, Any] | None,
    wall_clock_s: float,
    total_tokens: int,
    models_used: list[str],
    cost_usd: float,
    repair_loops: int,
    errors: list[str],
    files: list[dict[str, str]],
) -> dict[str, Any]:
    executed = False
    parity = 0.0
    rec_matched = 0
    rec_total = 0
    int_passed = 0
    int_total = 0
    u_passed = 0
    u_total = 0

    if integration:
        cases = integration.get("cases") or []
        executed = any((c.get("modern") or {}).get("exit_code", -1) >= 0 for c in cases)
        parity = float(integration.get("parity_percent_with_tolerated_fixes", integration.get("parity_percent", 0.0)))
        rec_matched = int(integration.get("records_matched", 0)) + int(integration.get("intentional_fixes", 0))
        rec_total = int(integration.get("records_total", 0))
        if integration.get("suite"):
            int_passed = int(integration["suite"].get("passed", 0))
            int_total = int(integration["suite"].get("total", 0))
        else:
            int_passed = sum(1 for c in cases if c.get("passed"))
            int_total = len(cases)
        ut = integration.get("unit_tests") or {}
        u_passed = int(ut.get("passed", 0))
        u_total = int(ut.get("total", 0))

    tot_tests = int_total + u_total
    tot_passed = int_passed + u_passed
    pass_rate = round((tot_passed / tot_tests) * 100.0, 1) if tot_tests > 0 else 0.0
    manual_fixes = (
        (0 if compiled else 1)
        + (integration.get("regressions", 0) if integration else 1)
        + max(0, int_total - int_passed)
    )

    return {
        "approach": approach,
        "compiled": compiled,
        "executed": executed,
        "parity_percent": parity,
        "records_matched": rec_matched,
        "records_total": rec_total,
        "integration_tests": {"passed": int_passed, "total": int_total},
        "unit_tests": {"passed": u_passed, "total": u_total},
        "test_pass_rate": pass_rate,
        "wall_clock_s": round(wall_clock_s, 2),
        "total_tokens": total_tokens,
        "models_used": models_used,
        "cost_usd": round(cost_usd, 6),
        "repair_loops": repair_loops,
        "manual_fixes_needed": manual_fixes,
        "errors": errors,
        "integration": integration,
        "files": files,
    }


def run_fair_benchmark(job_id: str) -> None:
    """
    Fair Baseline Comparison:
    Runs Naive Full-Repo Single-Shot Gemini prompt via GeminiModelRouter and evaluates it
    on the EXACT same integration test suite as CodeShift AI.
    """
    job = store.get_job(job_id)
    if not job:
        return

    store.update_job(
        job_id,
        lambda j: j.__setitem__(
            "benchmark",
            {
                "status": "running",
                "started_at": utc_now_iso(),
                "finished_at": None,
                "error": None,
                "baseline": None,
                "codeshift": None,
            },
        ),
    )
    store.emit_event(
        job_id,
        "benchmark",
        "Starting Fair Baseline Comparison (Naive Full-Repo Single-Shot vs. CodeShift AI)...",
        level="info",
    )

    try:
        d = store.job_dir(job_id)
        original_dir = d / "original"
        baseline_dir = d / "baseline"
        if baseline_dir.exists():
            shutil.rmtree(baseline_dir)
        baseline_dir.mkdir(parents=True, exist_ok=True)

        # Copy data assets into baseline_dir preserving relative paths
        for f in job.get("files", []):
            if f.get("kind") != "code":
                rel = Path(f["path"])
                dest = baseline_dir / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(f["content"], encoding="utf-8", newline="\n")

        code_files = [f for f in job.get("files", []) if f.get("kind") == "code"]
        settings = job.get("settings") or {}
        chain = settings.get("model_chain") or None
        max_tokens = int(settings.get("max_tokens_per_model") or 0)
        on_call_b, on_switch_b = _record_usage_callbacks(job_id, 9)

        prompt = build_naive_baseline_prompt(
            code_files=code_files,
            target=job["target"],
            manifest=job.get("manifest"),
        )
        t0 = time.perf_counter()
        res = router.generate(
            prompt=prompt,
            system_instruction="You are a code modernization assistant. Return strict JSON.",
            expect_json=True,
            timeout_ms=45_000,
            thinking_level="low",
            purpose="baseline",
            chunk_id=None,
            job_id=job_id,
            chain=chain,
            max_tokens_per_model=max_tokens,
            simulate_429=False,
            on_call=on_call_b,
            on_switch=on_switch_b,
        )
        b_wall = time.perf_counter() - t0

        b_errors: list[str] = []
        b_files_list: list[dict[str, str]] = []
        parsed = res.parsed_json if isinstance(res.parsed_json, dict) else {}
        files_map = parsed.get("files") if isinstance(parsed.get("files"), dict) else {}
        if not files_map and isinstance(parsed, dict):
            # Some models return top-level filename -> code directly
            files_map = {k: v for k, v in parsed.items() if isinstance(v, str) and "." in k}

        for fname, content in files_map.items():
            safe_name = Path(fname).name
            (baseline_dir / safe_name).write_text(str(content), encoding="utf-8", newline="\n")
            b_files_list.append({"path": safe_name, "content": str(content)})

        b_compiled, comp_errs = _check_directory_compiles(baseline_dir, job["target"])
        b_errors.extend(comp_errs)

        # Evaluate baseline with the EXACT same integration suite
        b_job_stub = dict(job)
        b_job_stub["chunks"] = []  # Naive baseline has no chunk unit tests
        b_integration = run_integration_parity(job=b_job_stub, original_dir=original_dir, modern_dir=baseline_dir)
        for c in b_integration.get("cases", []):
            if not c.get("passed"):
                err_txt = (c.get("modern") or {}).get("stderr", "").strip()
                if err_txt:
                    b_errors.append(f"Case {c['case_id']}: {err_txt[:200]}")

        baseline_metrics = _compute_metrics_from_integration(
            approach="naive_single_shot",
            compiled=b_compiled,
            integration=b_integration,
            wall_clock_s=b_wall,
            total_tokens=res.total_tokens,
            models_used=[res.model],
            cost_usd=res.cost_usd,
            repair_loops=0,
            errors=b_errors,
            files=b_files_list,
        )

        # ---- CodeShift AI Metrics (use assembled/ or assemble into temp dir if not finalized yet) ----
        job = store.get_job(job_id)
        assert job is not None
        assembled_dir = d / "assembled"
        if not any(assembled_dir.glob("*.py")) and not any(assembled_dir.glob("*.ts")):
            assemble_project(job=job, assembled_dir=assembled_dir)

        c_compiled, c_comp_errs = _check_directory_compiles(assembled_dir, job["target"])
        c_integration = job.get("integration") or run_integration_parity(
            job=job, original_dir=original_dir, modern_dir=assembled_dir
        )

        # Aggregate CodeShift AI calls (exclude baseline calls)
        cs_calls = [c for c in (job.get("model_usage") or {}).get("calls", []) if c.get("purpose") != "baseline"]
        cs_tokens = sum(c.get("total_tokens", 0) for c in cs_calls)
        cs_cost = sum(c.get("cost_usd", 0.0) for c in cs_calls)
        cs_wall = sum(c.get("latency_ms", 0) for c in cs_calls) / 1000.0
        cs_models = sorted({c["model"] for c in cs_calls if c.get("ok")})
        cs_repairs = sum(
            1
            for ch in job.get("chunks", [])
            for att in ch.get("attempts", [])
            if att.get("kind") == "repair"
        )
        cs_files = [
            {"path": ch["target_file"], "content": ch.get("modernized_code") or ""}
            for ch in job.get("chunks", [])
            if ch.get("modernized_code")
        ]

        codeshift_metrics = _compute_metrics_from_integration(
            approach="codeshift_pipeline",
            compiled=c_compiled,
            integration=c_integration,
            wall_clock_s=cs_wall,
            total_tokens=cs_tokens,
            models_used=cs_models,
            cost_usd=cs_cost,
            repair_loops=cs_repairs,
            errors=c_comp_errs,
            files=cs_files,
        )

        bench_obj = {
            "status": "completed",
            "started_at": (job.get("benchmark") or {}).get("started_at", utc_now_iso()),
            "finished_at": utc_now_iso(),
            "error": None,
            "baseline": baseline_metrics,
            "codeshift": codeshift_metrics,
        }
        store.update_job(
            job_id,
            lambda j: (
                j.__setitem__("benchmark", bench_obj),
                j.__setitem__("integration", j.get("integration") or c_integration),
            ),
        )
        store.emit_event(
            job_id,
            "benchmark",
            f"Fair Baseline complete! Naive Parity: {baseline_metrics['parity_percent']}% vs. CodeShift AI Parity: {codeshift_metrics['parity_percent']}%",
            level="success",
            data={"baseline_parity": baseline_metrics["parity_percent"], "codeshift_parity": codeshift_metrics["parity_percent"]},
        )

    except Exception as exc:
        store.update_job(
            job_id,
            lambda j: j.__setitem__(
                "benchmark",
                {
                    "status": "failed",
                    "started_at": (j.get("benchmark") or {}).get("started_at", utc_now_iso()),
                    "finished_at": utc_now_iso(),
                    "error": str(exc),
                    "baseline": None,
                    "codeshift": None,
                },
            ),
        )
        store.emit_event(job_id, "benchmark", f"Benchmark failed: {exc}", level="error", data={"status": "failed", "error": str(exc)})
