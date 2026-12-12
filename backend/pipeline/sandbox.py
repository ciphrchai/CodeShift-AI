from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

SENSITIVE_ENV_PREFIXES = (
    "GEMINI",
    "GOOGLE",
    "OPENAI",
    "ANTHROPIC",
    "AWS_",
    "AZURE_",
    "SECRET",
    "TOKEN",
)


def scrubbed_env() -> dict[str, str]:
    """Return a clean environment dict with all API keys / secrets removed."""
    env = {}
    for k, v in os.environ.items():
        up = k.upper()
        if any(up.startswith(p) or p in up for p in SENSITIVE_ENV_PREFIXES):
            continue
        env[k] = v
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUTF8"] = "1"
    return env


def check_policy_violations(code: str, target: str) -> list[str]:
    """Lightweight static safety check on generated code."""
    violations: list[str] = []
    if not code:
        return violations
    if target == "python312":
        patterns = [
            (r"\bsubprocess\b", "Unexpected `subprocess` usage in generated business logic"),
            (r"\bos\.system\s*\(", "Unexpected `os.system()` call"),
            (r"\beval\s*\(", "Unsafe `eval()` call"),
            (r"\bexec\s*\(", "Unsafe `exec()` call"),
            (r"\bsocket\b", "Unexpected network `socket` import"),
        ]
    else:
        patterns = [
            (r"\bchild_process\b", "Unexpected `child_process` usage"),
            (r"\beval\s*\(", "Unsafe `eval()` call"),
        ]
    for pat, msg in patterns:
        if re.search(pat, code):
            violations.append(msg)
    return violations


def _parse_pytest_counts(output: str) -> tuple[int, int]:
    passed = 0
    failed = 0
    m_pass = re.search(r"(\d+)\s+passed", output)
    if m_pass:
        passed = int(m_pass.group(1))
    m_fail = re.search(r"(\d+)\s+failed", output)
    if m_fail:
        failed += int(m_fail.group(1))
    m_err = re.search(r"(\d+)\s+error", output)
    if m_err:
        failed += int(m_err.group(1))
    return passed, failed


def _parse_node_test_counts(output: str) -> tuple[int, int]:
    passed = 0
    failed = 0
    m_pass = re.search(r"#\s*pass\s+(\d+)", output)
    if m_pass:
        passed = int(m_pass.group(1))
    m_fail = re.search(r"#\s*fail\s+(\d+)", output)
    if m_fail:
        failed = int(m_fail.group(1))
    return passed, failed


def verify_chunk_in_sandbox(
    *,
    module_name: str,
    target_file: str,
    modernized_code: str,
    unit_tests: str,
    target: str,
    dependency_files: dict[str, str],
    asset_files: dict[str, str],
    timeout_s: int = 10,
) -> dict[str, Any]:
    """
    Stage 06: Execute modernized chunk + generated unit tests inside an isolated temporary directory
    with scrubbed environment and strict timeout.
    """
    violations = check_policy_violations(modernized_code, target)

    if not modernized_code or not modernized_code.strip():
        return {
            "passed": False,
            "exit_code": 1,
            "timed_out": False,
            "duration_ms": 0,
            "command": "",
            "tests_passed": 0,
            "tests_failed": 1,
            "tests_total": 1,
            "stdout": "",
            "stderr": "Empty modernized_code returned by model.",
            "policy_violations": violations,
        }

    with tempfile.TemporaryDirectory(prefix="codeshift_sbx_") as td:
        work = Path(td)

        # Write data assets
        for rel_path, content in asset_files.items():
            p = work / Path(rel_path).name
            p.write_text(content, encoding="utf-8", newline="\n")

        # Write already-converted dependency modules
        for dep_filename, dep_code in dependency_files.items():
            (work / dep_filename).write_text(dep_code, encoding="utf-8", newline="\n")

        # Write current chunk target file
        (work / target_file).write_text(modernized_code, encoding="utf-8", newline="\n")

        env = scrubbed_env()
        t0 = time.perf_counter()
        timed_out = False

        if target == "python312":
            # 1. Syntax check via py_compile
            compile_cmd = [sys.executable, "-m", "py_compile", target_file]
            try:
                cp = subprocess.run(
                    compile_cmd,
                    cwd=work,
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                    env=env,
                )
            except subprocess.TimeoutExpired:
                return {
                    "passed": False,
                    "exit_code": -1,
                    "timed_out": True,
                    "duration_ms": int((time.perf_counter() - t0) * 1000),
                    "command": " ".join(compile_cmd),
                    "tests_passed": 0,
                    "tests_failed": 1,
                    "tests_total": 1,
                    "stdout": "",
                    "stderr": f"Sandbox compilation timed out after {timeout_s}s.",
                    "policy_violations": violations,
                }

            if cp.returncode != 0:
                return {
                    "passed": False,
                    "exit_code": cp.returncode,
                    "timed_out": False,
                    "duration_ms": int((time.perf_counter() - t0) * 1000),
                    "command": f"python -m py_compile {target_file}",
                    "tests_passed": 0,
                    "tests_failed": 1,
                    "tests_total": 1,
                    "stdout": cp.stdout[-4000:],
                    "stderr": cp.stderr[-4000:],
                    "policy_violations": violations,
                }

            # 2. Run pytest on generated unit tests
            test_filename = f"test_{module_name}.py"
            test_code = unit_tests.strip() if unit_tests and unit_tests.strip() else (
                f"import {module_name}\n\ndef test_module_imports():\n    assert {module_name} is not None\n"
            )
            (work / test_filename).write_text(test_code, encoding="utf-8", newline="\n")
            env["PYTHONPATH"] = str(work)
            cmd = [sys.executable, "-m", "pytest", "-v", "--tb=short", "-p", "no:cacheprovider", test_filename]
            display_cmd = f"pytest -v --tb=short {test_filename}"

            try:
                proc = subprocess.run(
                    cmd,
                    cwd=work,
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                    env=env,
                )
                stdout = proc.stdout
                stderr = proc.stderr
                exit_code = proc.returncode
            except subprocess.TimeoutExpired as te:
                timed_out = True
                stdout = (te.stdout or "") if isinstance(te.stdout, str) else ""
                stderr = f"Sandbox execution timed out after {timeout_s}s."
                exit_code = -1

            duration_ms = int((time.perf_counter() - t0) * 1000)
            combined = f"{stdout}\n{stderr}"
            passed_cnt, failed_cnt = _parse_pytest_counts(combined)
            total_cnt = passed_cnt + failed_cnt
            ok = (not timed_out) and exit_code == 0 and passed_cnt > 0

            return {
                "passed": ok,
                "exit_code": exit_code,
                "timed_out": timed_out,
                "duration_ms": duration_ms,
                "command": display_cmd,
                "tests_passed": passed_cnt,
                "tests_failed": failed_cnt if failed_cnt > 0 else (0 if ok else 1),
                "tests_total": total_cnt if total_cnt > 0 else 1,
                "stdout": stdout[-6000:],
                "stderr": stderr[-4000:],
                "policy_violations": violations,
            }

        else:
            # TypeScript (Node 22+ native type stripping + node:test)
            test_filename = f"test_{module_name}.test.ts"
            test_code = unit_tests.strip() if unit_tests and unit_tests.strip() else (
                f"import test from 'node:test';\nimport assert from 'node:assert/strict';\n"
                f"import * as mod from './{target_file}';\n"
                f"test('module loads', () => {{ assert.ok(mod); }});\n"
            )
            (work / test_filename).write_text(test_code, encoding="utf-8", newline="\n")
            cmd = ["node", "--test", test_filename]
            display_cmd = f"node --test {test_filename}"
            try:
                proc = subprocess.run(
                    cmd,
                    cwd=work,
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                    env=env,
                )
                stdout = proc.stdout
                stderr = proc.stderr
                exit_code = proc.returncode
            except subprocess.TimeoutExpired:
                timed_out = True
                stdout = ""
                stderr = f"Sandbox execution timed out after {timeout_s}s."
                exit_code = -1
            except FileNotFoundError:
                stdout = ""
                stderr = "Node.js is not installed or not on PATH."
                exit_code = 127

            duration_ms = int((time.perf_counter() - t0) * 1000)
            combined = f"{stdout}\n{stderr}"
            passed_cnt, failed_cnt = _parse_node_test_counts(combined)
            total_cnt = passed_cnt + failed_cnt
            ok = (not timed_out) and exit_code == 0 and (passed_cnt > 0 or total_cnt == 0)
            return {
                "passed": ok,
                "exit_code": exit_code,
                "timed_out": timed_out,
                "duration_ms": duration_ms,
                "command": display_cmd,
                "tests_passed": passed_cnt,
                "tests_failed": failed_cnt if failed_cnt > 0 else (0 if ok else 1),
                "tests_total": total_cnt if total_cnt > 0 else 1,
                "stdout": stdout[-6000:],
                "stderr": stderr[-4000:],
                "policy_violations": violations,
            }
