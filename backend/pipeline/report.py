from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Any

from backend.schemas import utc_now_iso


def generate_audit_report(job: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """
    Stage 10: Build a complete, audit-ready Migration Report covering all 7 executive sections
    plus the Model Usage & Fallback Audit table.
    """
    src = job.get("source") or {}
    graph = job.get("graph") or {}
    chunks = job.get("chunks") or []
    usage = job.get("model_usage") or {}
    integration = job.get("integration")
    benchmark = job.get("benchmark")

    lines: list[str] = []
    lines.append(f"# CodeShift AI — Audit-Ready Migration Report")
    lines.append("")
    lines.append(f"- **Job ID**: `{job['id']}`")
    lines.append(f"- **Source Repository**: {src.get('name', 'Uploaded Project')} (`{src.get('kind', 'unknown')}`)")
    lines.append(f"- **Generated At**: `{utc_now_iso()}`")
    lines.append(f"- **Verification Status**: `{job.get('status')}`")
    lines.append("")
    lines.append("> **Human Sign-Off Disclaimer**: AI-generated modernized code is a verified proposal, not guaranteed equivalent. All security-flagged and ambiguous modules require explicit human engineering sign-off before production merge.")
    lines.append("")

    # 1. Languages & Target Stack
    lines.append("## 1. Languages & Target Stack")
    lines.append("")
    lines.append(f"- **Source Language**: `{job.get('source_language', 'unknown')}`")
    lines.append(f"- **Target Stack**: `{job.get('target_label', job.get('target'))}`")
    code_files = [f for f in job.get("files", []) if f.get("kind") == "code"]
    asset_files = [f for f in job.get("files", []) if f.get("kind") != "code"]
    lines.append(f"- **Code Files Analyzed**: {len(code_files)} ({sum(f.get('lines', 0) for f in code_files)} total lines)")
    lines.append(f"- **Data / Test Assets**: {len(asset_files)}")
    lines.append("")

    # 2. Architecture Overview
    lines.append("## 2. Architecture Overview")
    lines.append("")
    mods = (job.get("analysis") or {}).get("modules", [])
    lines.append("| Module | File | Parser | Entrypoint | Lines | Symbols | Local Dependencies |")
    lines.append("|---|---|---|---|---:|---:|---|")
    for m in mods:
        deps = ", ".join(m.get("local_imports", [])) or "*(leaf)*"
        ep = "Yes" if m.get("is_entrypoint") else "No"
        lines.append(
            f"| `{m['module']}` | `{m['path']}` | `{m.get('parser')}` | {ep} | {m.get('lines', 0)} | {len(m.get('symbols', []))} | {deps} |"
        )
    lines.append("")

    # 3. Dependency Graph Summary
    lines.append("## 3. Dependency Graph Summary")
    lines.append("")
    topo = graph.get("topological_order", [])
    lines.append(f"- **Topological Build Order (Leaf -> Entrypoint)**: {' -> '.join(f'`{m}`' for m in topo)}")
    lines.append(f"- **Dependency Edges**: {len(graph.get('edges', []))}")
    lines.append(f"- **Cycles Broken**: {len(graph.get('cycles_broken', []))}")
    lines.append("")
    if graph.get("edges"):
        lines.append("| Dependency (Converted First) | Used By (Caller) | Referenced Symbols |")
        lines.append("|---|---|---|")
        for e in graph["edges"]:
            syms = ", ".join(f"`{s}`" for s in e.get("symbols", [])) or "*(module import)*"
            lines.append(f"| `{e['source']}` | `{e['target']}` | {syms} |")
        lines.append("")

    # 4. Chunking Plan & Source Traceability
    lines.append("## 4. Chunking Plan & Source Traceability")
    lines.append("")
    lines.append("| Chunk | Order | Source -> Target | Risk Category | Model Used | Confidence | Sandbox | Review Decision |")
    lines.append("|---|---:|---|---|---|---:|---|---|")
    for ch in chunks:
        sbx = ch.get("sandbox") or {}
        sbx_txt = f"PASS ({sbx.get('tests_passed', 0)}/{sbx.get('tests_total', 0)})" if sbx.get("passed") else "FAIL"
        dec = (ch.get("review") or {}).get("decision") or "pending"
        conf = f"{ch['confidence_score']}%" if ch.get("confidence_score") is not None else "N/A"
        lines.append(
            f"| `{ch['id']}` | #{ch['order']:02d} | `{ch['source_file']}` -> `{ch['target_file']}` | `{ch['risk_category']}` | `{ch.get('model_used') or 'N/A'}` | {conf} | {sbx_txt} | `{dec}` |"
        )
    lines.append("")

    # Traceability sub-table
    lines.append("### Source Line Traceability")
    lines.append("")
    lines.append("| Chunk | Generated Symbol | Original Source Span | Modernization Note |")
    lines.append("|---|---|---|---|")
    for ch in chunks:
        mappings = ch.get("source_line_mapping") or []
        if not mappings:
            lines.append(f"| `{ch['id']}` | `{ch['module']}` | `{ch['source_file']}:{ch['start_line']}-{ch['end_line']}` | Full module mapping |")
        for mp in mappings:
            lines.append(
                f"| `{ch['id']}` | `{mp.get('generated_symbol')}` | `{mp.get('source_file', ch['source_file'])}:{mp.get('start_line', 1)}-{mp.get('end_line', 1)}` | {mp.get('note', '')} |"
            )
    lines.append("")

    # 5. Per-Chunk Rationale & Attempt History
    lines.append("## 5. Per-Chunk Modernization Rationale & Repair History")
    lines.append("")
    for ch in chunks:
        lines.append(f"### {ch['id']}: `{ch['source_file']}` -> `{ch['target_file']}`")
        lines.append("")
        lines.append(f"- **Rationale**: {ch.get('rationale') or 'N/A'}")
        lines.append(f"- **Attempts**: {len(ch.get('attempts', []))}")
        for att in ch.get("attempts", []):
            err_s = f" — `{att['error'][:120]}`" if att.get("error") else ""
            lines.append(
                f"  - Attempt {att['attempt']} (`{att['kind']}`): model=`{att.get('model') or 'human'}`, outcome=`{att['outcome']}`, tokens={att.get('total_tokens', 0)}, latency={att.get('latency_ms', 0)}ms{err_s}"
            )
        lines.append("")

    # 6. Chunk + Integration Test Proof & Output Parity
    lines.append("## 6. Verification & Output Parity Proof")
    lines.append("")
    if integration:
        lines.append(f"- **Exact Output Parity**: **{integration.get('parity_percent', 0)}%** ({integration.get('records_matched', 0)}/{integration.get('records_total', 0)} records exact match)")
        lines.append(f"- **Parity (incl. tolerated <=$0.01 Decimal rounding fixes)**: **{integration.get('parity_percent_with_tolerated_fixes', 0)}%** ({integration.get('intentional_fixes', 0)} intentional rounding fix(es), {integration.get('regressions', 0)} regression(s))")
        ut = integration.get("unit_tests") or {}
        lines.append(f"- **Chunk Unit Tests**: {ut.get('passed', 0)}/{ut.get('total', 0)} passed")
        if integration.get("suite"):
            st = integration["suite"]
            lines.append(f"- **Characterization Suite (`{st['name']}`)**: {st['passed']}/{st['total']} passed")
        lines.append("")
        lines.append("**What these checks prove:**")
        for p in integration.get("proves", []):
            lines.append(f"- {p}")
        lines.append("")
        lines.append("**What remains unverified:**")
        for u in integration.get("unverified", []):
            lines.append(f"- {u}")
        lines.append("")
    else:
        lines.append("*Integration parity testing has not been executed yet.*")
        lines.append("")

    if benchmark and benchmark.get("status") == "completed":
        b = benchmark.get("baseline") or {}
        c = benchmark.get("codeshift") or {}
        lines.append("### Fair Baseline Comparison (Naive Full-Repo vs. CodeShift AI)")
        lines.append("")
        lines.append("| Metric | Naive Full-Repo Baseline | CodeShift AI Pipeline |")
        lines.append("|---|---:|---:|")
        lines.append(f"| Compiled / Executed | {b.get('compiled')} / {b.get('executed')} | {c.get('compiled')} / {c.get('executed')} |")
        lines.append(f"| Output Parity % | {b.get('parity_percent', 0)}% | {c.get('parity_percent', 0)}% |")
        lines.append(f"| Test Pass Rate | {b.get('test_pass_rate', 0)}% | {c.get('test_pass_rate', 0)}% |")
        lines.append(f"| Wall-Clock Time (s) | {b.get('wall_clock_s', 0)}s | {c.get('wall_clock_s', 0)}s |")
        lines.append(f"| Total Tokens | {b.get('total_tokens', 0)} | {c.get('total_tokens', 0)} |")
        lines.append(f"| Est. Cost (USD) | ${b.get('cost_usd', 0):.5f} | ${c.get('cost_usd', 0):.5f} |")
        lines.append(f"| Repair Loops | {b.get('repair_loops', 0)} | {c.get('repair_loops', 0)} |")
        lines.append("")

    # 7. Open Issues, Risk Flags & Human Review Items
    lines.append("## 7. Open Issues & Human Review Flags")
    lines.append("")
    any_flag = False
    for ch in chunks:
        flags = ch.get("risk_flags") or []
        reasons = ch.get("needs_human_review_reasons") or []
        if flags or reasons:
            any_flag = True
            lines.append(f"### `{ch['id']}` (`{ch['source_file']}`)")
            for r in reasons:
                lines.append(f"- **[Human Review Trigger]** {r}")
            for fl in flags:
                lines.append(f"- **[{fl.get('severity', 'medium').upper()} / {fl.get('category', 'other')}]** {fl.get('description', '')}")
            lines.append("")
    if not any_flag:
        lines.append("No open security or ambiguity flags recorded.")
        lines.append("")

    # 8. Model Usage & Automatic Fallback Audit
    lines.append("## 8. Gemini Model Usage & Automatic Fallback Audit")
    lines.append("")
    lines.append(f"- **Total Tokens Consumed**: {usage.get('total_tokens', 0):,}")
    lines.append(f"- **Estimated Total Cost**: ${usage.get('total_cost_usd', 0.0):.5f}")
    lines.append(f"- **Automatic Model Switches**: {len(usage.get('switch_events', []))}")
    lines.append("")
    per_model = usage.get("per_model") or {}
    if per_model:
        lines.append("| Model | Calls | Failures | Prompt Tokens | Output Tokens | Total Tokens | Est. Cost (USD) |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|")
        for m, stats in per_model.items():
            lines.append(
                f"| `{m}` | {stats.get('calls', 0)} | {stats.get('failures', 0)} | {stats.get('prompt_tokens', 0):,} | {stats.get('candidates_tokens', 0):,} | {stats.get('total_tokens', 0):,} | ${stats.get('cost_usd', 0.0):.5f} |"
            )
        lines.append("")
    switches = usage.get("switch_events") or []
    if switches:
        lines.append("### Model Switch Log")
        lines.append("")
        lines.append("| Timestamp | Chunk | From -> To | Reason | Simulated |")
        lines.append("|---|---|---|---|---|")
        for sw in switches:
            lines.append(
                f"| `{sw.get('timestamp')}` | `{sw.get('chunk_id') or '-'}` | `{sw.get('from_model')}` -> `{sw.get('to_model') or 'EXHAUSTED'}` | `{sw.get('reason')}` | {'Yes' if sw.get('simulated') else 'No'} |"
            )
        lines.append("")

    markdown = "\n".join(lines)
    report_json = {
        "job_id": job["id"],
        "generated_at": utc_now_iso(),
        "source": src,
        "source_language": job.get("source_language"),
        "target": job.get("target"),
        "graph": graph,
        "chunks_summary": [
            {
                "id": ch["id"],
                "source_file": ch["source_file"],
                "target_file": ch["target_file"],
                "risk_category": ch["risk_category"],
                "status": ch["status"],
                "model_used": ch["model_used"],
                "confidence_score": ch["confidence_score"],
                "risk_flags": ch["risk_flags"],
                "source_line_mapping": ch["source_line_mapping"],
                "review": ch["review"],
            }
            for ch in chunks
        ],
        "integration": integration,
        "benchmark": benchmark,
        "model_usage": usage,
    }
    return markdown, report_json


def build_modernized_zip_bytes(assembled_dir: Path, job: dict[str, Any]) -> bytes:
    """Create an in-memory .zip archive of the assembled modernized codebase + report."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        if assembled_dir.exists():
            for p in sorted(assembled_dir.rglob("*")):
                if p.is_file():
                    zf.write(p, arcname=p.relative_to(assembled_dir).as_posix())
        report = job.get("report")
        if report and report.get("markdown"):
            zf.writestr("MIGRATION_REPORT.md", report["markdown"])
    return buf.getvalue()
