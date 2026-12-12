from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from backend.config import SAMPLES_DIR, TARGET_BY_ID
from backend.pipeline.sandbox import scrubbed_env
from backend.schemas import utc_now_iso


def assemble_project(
    *,
    job: dict[str, Any],
    assembled_dir: Path,
) -> list[str]:
    """
    Stage 08 Assembly: write all accepted (or fallback to verified/modernized) chunks + data assets
    into `assembled_dir`. Returns list of written filenames.
    """
    if assembled_dir.exists():
        shutil.rmtree(assembled_dir)
    assembled_dir.mkdir(parents=True, exist_ok=True)

    written: list[str] = []
    # Copy non-code data assets preserving relative paths (e.g., sample_loans.txt, data/rates.csv)
    for f in job.get("files", []):
        if f.get("kind") != "code":
            rel = Path(f["path"])
            dest = assembled_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(f["content"], encoding="utf-8", newline="\n")
            written.append(rel.as_posix())

    # Write chunks: accepted/verified chunks use modernized_code; rejected chunks fall back to original legacy code
    for ch in job.get("chunks", []):
        decision = (ch.get("review") or {}).get("decision")
        if decision == "rejected":
            legacy = ch.get("legacy_code") or ch.get("original_code") or ""
            if legacy:
                rel = Path(ch["source_file"])
                dest = assembled_dir / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(legacy, encoding="utf-8", newline="\n")
                written.append(rel.as_posix())
            continue
        code = ch.get("modernized_code")
        if code:
            rel = Path(ch["target_file"])
            dest = assembled_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(code, encoding="utf-8", newline="\n")
            written.append(rel.as_posix())
            if ch.get("unit_tests"):
                t_ext = ".py" if job.get("target") == "python312" else ".test.ts"
                t_name = f"test_{ch['module']}{t_ext}"
                tests_dir = assembled_dir / "tests"
                tests_dir.mkdir(exist_ok=True)
                (tests_dir / t_name).write_text(ch["unit_tests"], encoding="utf-8", newline="\n")

    return written


def _run_entrypoint(
    work_dir: Path,
    interpreter: list[str],
    entrypoint: str,
    args: list[str],
    extra_files: dict[str, str],
    asset_dirs: list[Path],
    timeout_s: int = 10,
) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="codeshift_int_") as td:
        tmp = Path(td)
        if work_dir.exists():
            shutil.copytree(work_dir, tmp, dirs_exist_ok=True)
        for ad in asset_dirs:
            if ad.exists():
                for p in ad.rglob("*"):
                    if p.is_file() and p.suffix.lower() in {".txt", ".dat", ".json", ".csv", ".ini", ".cfg"}:
                        rel = p.relative_to(ad)
                        dest = tmp / rel
                        if not dest.exists():
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(p, dest)
        for name, content in extra_files.items():
            dest = tmp / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding="utf-8", newline="\n")

        env = scrubbed_env()
        t0 = time.perf_counter()
        try:
            proc = subprocess.run(
                [*interpreter, entrypoint, *args],
                cwd=tmp,
                capture_output=True,
                text=True,
                timeout=timeout_s,
                env=env,
            )
            return {
                "exit_code": proc.returncode,
                "stdout": proc.stdout,
                "stderr": proc.stderr,
                "duration_ms": int((time.perf_counter() - t0) * 1000),
            }
        except subprocess.TimeoutExpired:
            return {
                "exit_code": -1,
                "stdout": "",
                "stderr": f"Timed out after {timeout_s}s",
                "duration_ms": int((time.perf_counter() - t0) * 1000),
            }
        except Exception as exc:
            return {
                "exit_code": -1,
                "stdout": "",
                "stderr": str(exc),
                "duration_ms": int((time.perf_counter() - t0) * 1000),
            }


def _find_entrypoint(job: dict[str, Any], directory: Path, is_modern: bool) -> tuple[str | None, list[str]]:
    manifest = job.get("manifest") or {}
    if is_modern:
        target = job.get("target", "python312")
        ext = TARGET_BY_ID.get(target, {}).get("extension", ".py")
        interp = [sys.executable] if target == "python312" else ["node"]
        if manifest.get("entrypoint"):
            stem = Path(manifest["entrypoint"]).stem
            cand = f"{stem}{ext}"
            if (directory / cand).exists():
                return cand, interp
        # Fallback: entrypoint node from analysis
        for m in (job.get("analysis") or {}).get("modules", []):
            if m.get("is_entrypoint"):
                cand = f"{m['module']}{ext}"
                if (directory / cand).exists():
                    return cand, interp
        # Last fallback: last chunk in topological order
        chunks = job.get("chunks") or []
        if chunks and (directory / chunks[-1]["target_file"]).exists():
            return chunks[-1]["target_file"], interp
        return None, interp
    else:
        src_lang = job.get("source_language", "python")
        interp = [sys.executable] if src_lang == "python" else (["node"] if src_lang == "javascript" else [])
        if not interp:
            return None, []
        if manifest.get("entrypoint") and (directory / manifest["entrypoint"]).exists():
            return manifest["entrypoint"], interp
        for m in (job.get("analysis") or {}).get("modules", []):
            if m.get("is_entrypoint") and (directory / m["path"]).exists():
                return m["path"], interp
        return None, interp


def _compare_json_case(
    leg_json: Any,
    mod_json: Any,
    record_collections: dict[str, str],
    money_fields: set[str],
    money_tol: float,
) -> tuple[int, int, int, int, list[dict[str, Any]]]:
    """
    Compare legacy vs modern JSON outputs record-by-record.
    Returns: (records_total, records_matched, intentional_fixes, regressions, record_diffs)
    """
    records_total = 0
    records_matched = 0
    intentional_fixes = 0
    regressions = 0
    record_diffs: list[dict[str, Any]] = []

    if isinstance(leg_json, dict) and isinstance(mod_json, dict) and record_collections:
        matched_any_collection = False
        for col_name, key_field in record_collections.items():
            if col_name not in leg_json and col_name not in mod_json:
                continue
            matched_any_collection = True
            leg_list = leg_json.get(col_name) if isinstance(leg_json.get(col_name), list) else []
            mod_list = mod_json.get(col_name) if isinstance(mod_json.get(col_name), list) else []
            leg_map = {str(r.get(key_field, i)): r for i, r in enumerate(leg_list) if isinstance(r, dict)}
            mod_map = {str(r.get(key_field, i)): r for i, r in enumerate(mod_list) if isinstance(r, dict)}

            all_keys = list(leg_map.keys()) + [k for k in mod_map.keys() if k not in leg_map]
            for rk in all_keys:
                records_total += 1
                lr = leg_map.get(rk)
                mr = mod_map.get(rk)
                label = f"{col_name}:{rk}" if len(record_collections) > 1 and col_name != "records" else rk
                if lr is None:
                    regressions += 1
                    record_diffs.append({"key": label, "status": "extra", "fields": []})
                    continue
                if mr is None:
                    regressions += 1
                    record_diffs.append({"key": label, "status": "missing", "fields": []})
                    continue

                fields_diff: list[dict[str, Any]] = []
                has_reg = False
                has_fix = False
                for fk in sorted(set(lr.keys()) | set(mr.keys())):
                    lv = lr.get(fk)
                    mv = mr.get(fk)
                    if lv == mv:
                        continue
                    # Numeric comparison
                    if isinstance(lv, (int, float)) and isinstance(mv, (int, float)) and not isinstance(lv, bool):
                        diff_abs = abs(float(lv) - float(mv))
                        if diff_abs < 1e-9:
                            continue
                        if fk in money_fields and diff_abs <= money_tol + 1e-9:
                            has_fix = True
                            fields_diff.append({"field": fk, "legacy": lv, "modern": mv, "classification": "rounding"})
                            continue
                    has_reg = True
                    fields_diff.append({"field": fk, "legacy": lv, "modern": mv, "classification": "regression"})

                if has_reg:
                    regressions += 1
                    record_diffs.append({"key": label, "status": "regression", "fields": fields_diff})
                elif has_fix:
                    intentional_fixes += 1
                    record_diffs.append({"key": label, "status": "intentional_fix", "fields": fields_diff})
                else:
                    records_matched += 1
                    record_diffs.append({"key": label, "status": "match", "fields": []})

        if matched_any_collection:
            return records_total, records_matched, intentional_fixes, regressions, record_diffs

    # Fallback: top-level JSON comparison (e.g. error JSON responses like AUTH_FAILED)
    records_total = 1
    if leg_json == mod_json:
        records_matched = 1
        record_diffs.append({"key": "response", "status": "match", "fields": []})
    else:
        fields_diff = []
        if isinstance(leg_json, dict) and isinstance(mod_json, dict):
            for fk in sorted(set(leg_json.keys()) | set(mod_json.keys())):
                if leg_json.get(fk) != mod_json.get(fk):
                    fields_diff.append(
                        {"field": fk, "legacy": leg_json.get(fk), "modern": mod_json.get(fk), "classification": "regression"}
                    )
        regressions = 1
        record_diffs.append({"key": "response", "status": "regression", "fields": fields_diff})

    return records_total, records_matched, intentional_fixes, regressions, record_diffs


def _run_characterization_suite(
    sample_dir: Path,
    modern_dir: Path,
    modern_ep: str,
    modern_interp: list[str],
) -> dict[str, Any] | None:
    suite_file = sample_dir / "expected_behavior.py"
    if not suite_file.exists():
        return None
    env = scrubbed_env()
    env["CODESHIFT_TARGET_DIR"] = str(modern_dir)
    env["CODESHIFT_ENTRYPOINT"] = modern_ep
    env["CODESHIFT_RUN_CMD"] = json.dumps(modern_interp)
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-v", "--tb=short", "-p", "no:cacheprovider", str(suite_file)],
            cwd=sample_dir,
            capture_output=True,
            text=True,
            timeout=30,
            env=env,
        )
        out = f"{proc.stdout}\n{proc.stderr}".strip()
        m_p = re.search(r"(\d+)\s+passed", out)
        m_f = re.search(r"(\d+)\s+failed", out)
        m_e = re.search(r"(\d+)\s+error", out)
        passed = int(m_p.group(1)) if m_p else 0
        failed = (int(m_f.group(1)) if m_f else 0) + (int(m_e.group(1)) if m_e else 0)
        return {
            "name": "expected_behavior.py",
            "passed": passed,
            "failed": failed,
            "total": passed + failed,
            "output": out[-5000:],
        }
    except Exception as exc:
        return {
            "name": "expected_behavior.py",
            "passed": 0,
            "failed": 1,
            "total": 1,
            "output": f"Suite execution error: {exc}",
        }


def run_integration_parity(
    *,
    job: dict[str, Any],
    original_dir: Path,
    modern_dir: Path,
) -> dict[str, Any]:
    """
    Stage 09: Run legacy entrypoint and modernized project side-by-side on the exact same
    test_inputs.json cases and compute exact Output Parity %.
    """
    leg_ep, leg_interp = _find_entrypoint(job, original_dir, is_modern=False)
    mod_ep, mod_interp = _find_entrypoint(job, modern_dir, is_modern=True)

    sample_id = (job.get("source") or {}).get("sample_id")
    sample_dir = (SAMPLES_DIR / sample_id) if sample_id else None
    asset_dirs = [original_dir]
    if sample_dir and sample_dir.exists():
        asset_dirs.append(sample_dir)

    # Load test_inputs.json if available
    spec: dict[str, Any] | None = None
    for d in asset_dirs:
        p = d / "test_inputs.json"
        if p.exists():
            try:
                spec = json.loads(p.read_text(encoding="utf-8"))
                break
            except Exception:
                pass

    if spec and spec.get("cases"):
        cases_spec = spec["cases"]
        record_collections = spec.get("record_collections", {})
        money_fields = set(spec.get("money_fields", []))
        money_tol = float(spec.get("money_tolerance", 0.01))
        comparison_mode = spec.get("comparison", "json-records")
    else:
        run_args = (job.get("manifest") or {}).get("run_args") or []
        cases_spec = [{"id": "default_run", "description": "Default entrypoint execution", "args": run_args, "files": {}}]
        record_collections = {}
        money_fields = set()
        money_tol = 0.01
        comparison_mode = "stdout-lines"

    total_records = 0
    total_matched = 0
    total_fixes = 0
    total_regressions = 0
    case_results: list[dict[str, Any]] = []

    for c in cases_spec:
        c_args = c.get("args", [])
        c_files = c.get("files", {})
        leg_res = (
            _run_entrypoint(original_dir, leg_interp, leg_ep, c_args, c_files, asset_dirs)
            if (leg_ep and leg_interp)
            else {"exit_code": -1, "stdout": "", "stderr": "Legacy runtime unavailable", "duration_ms": 0}
        )
        mod_res = (
            _run_entrypoint(modern_dir, mod_interp, mod_ep, c_args, c_files, asset_dirs)
            if (mod_ep and mod_interp)
            else {"exit_code": -1, "stdout": "", "stderr": "Modernized entrypoint not found", "duration_ms": 0}
        )

        # Parse JSON if both emitted JSON
        leg_json = None
        mod_json = None
        try:
            leg_json = json.loads(leg_res["stdout"])
        except Exception:
            pass
        try:
            mod_json = json.loads(mod_res["stdout"])
        except Exception:
            pass

        exit_match = leg_res["exit_code"] == mod_res["exit_code"]

        if leg_json is not None and mod_json is not None:
            r_tot, r_mat, r_fix, r_reg, r_diffs = _compare_json_case(
                leg_json, mod_json, record_collections, money_fields, money_tol
            )
            c_passed = exit_match and r_reg == 0
        else:
            # Fallback line comparison: do NOT award 100% pass when both programs crashed/failed
            r_tot = 1
            expected_exit = (c.get("expected") or {}).get("exit_code")
            exits_ok = (
                (leg_res["exit_code"] == expected_exit and mod_res["exit_code"] == expected_exit)
                if expected_exit is not None
                else (leg_res["exit_code"] == 0 and mod_res["exit_code"] == 0)
            )
            if exit_match and exits_ok and leg_res["stdout"].strip() == mod_res["stdout"].strip():
                r_mat, r_fix, r_reg = 1, 0, 0
                r_diffs = [{"key": "stdout", "status": "match", "fields": []}]
                c_passed = True
            else:
                r_mat, r_fix, r_reg = 0, 0, 1
                r_diffs = [
                    {
                        "key": "stdout",
                        "status": "regression",
                        "fields": [
                            {
                                "field": "exit_code/stdout",
                                "legacy": f"exit={leg_res['exit_code']} | {(leg_res['stdout'] or leg_res['stderr'])[:120]}",
                                "modern": f"exit={mod_res['exit_code']} | {(mod_res['stdout'] or mod_res['stderr'])[:120]}",
                                "classification": "regression",
                            }
                        ],
                    }
                ]
                c_passed = False

        total_records += r_tot
        total_matched += r_mat
        total_fixes += r_fix
        total_regressions += r_reg

        case_results.append(
            {
                "case_id": c["id"],
                "description": c.get("description", ""),
                "args": c_args,
                "legacy": leg_res,
                "modern": mod_res,
                "records_total": r_tot,
                "records_matched": r_mat,
                "passed": c_passed,
                "record_diffs": r_diffs,
            }
        )

    parity_exact = round((total_matched / total_records) * 100.0, 2) if total_records > 0 else 0.0
    parity_with_fixes = (
        round(((total_matched + total_fixes) / total_records) * 100.0, 2) if total_records > 0 else 0.0
    )

    suite_res = None
    if sample_dir and sample_dir.exists() and mod_ep and mod_interp:
        suite_res = _run_characterization_suite(sample_dir, modern_dir, mod_ep, mod_interp)

    # Aggregate chunk unit tests
    u_passed = sum((c.get("sandbox") or {}).get("tests_passed", 0) for c in job.get("chunks", []))
    u_failed = sum((c.get("sandbox") or {}).get("tests_failed", 0) for c in job.get("chunks", []))
    u_total = u_passed + u_failed

    proves = [
        f"Executed legacy (`{leg_ep or 'N/A'}`) and modernized (`{mod_ep or 'N/A'}`) entrypoints side-by-side across {len(case_results)} golden test case(s) ({total_records} total record checks).",
        f"Exact record parity: {total_matched}/{total_records} ({parity_exact}%); with tolerated <=$0.01 Decimal rounding fixes: {total_matched + total_fixes}/{total_records} ({parity_with_fixes}%).",
        f"Isolated chunk unit tests passed: {u_passed}/{u_total}.",
    ]
    if suite_res:
        proves.append(
            f"Golden characterization suite (`{suite_res['name']}`): {suite_res['passed']}/{suite_res['total']} tests passed."
        )

    unverified = [
        "Behavior on untested edge cases, malformed inputs, or production data volumes not covered by the golden dataset.",
        "Concurrency, performance/latency under production batch sizes, and memory footprint.",
        "Security posture of legacy authentication/override semantics (human security review required before production merge).",
        "Downstream integrations or undocumented side-effects outside stdout/exit-code contracts.",
    ]

    return {
        "ran_at": utc_now_iso(),
        "legacy_runnable": bool(leg_ep and leg_interp),
        "modern_runnable": bool(mod_ep and mod_interp),
        "comparison_mode": comparison_mode,
        "cases": case_results,
        "records_total": total_records,
        "records_matched": total_matched,
        "intentional_fixes": total_fixes,
        "regressions": total_regressions,
        "parity_percent": parity_exact,
        "parity_percent_with_tolerated_fixes": parity_with_fixes,
        "suite": suite_res,
        "unit_tests": {"passed": u_passed, "failed": u_failed, "total": u_total},
        "proves": proves,
        "unverified": unverified,
    }
