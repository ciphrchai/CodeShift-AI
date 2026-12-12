"""Golden characterization test suite (CodeShift AI).

Runs the program's entrypoint on every case in ``test_inputs.json`` and compares its observable
behaviour (exit code + JSON stdout) against the golden values captured from the ORIGINAL legacy
code (see ``eval/capture_golden.py``).

By default it tests the legacy code that sits next to this file:

    pytest expected_behavior.py

To test a modernized build, point it at another directory / entrypoint / runner:

    CODESHIFT_TARGET_DIR=/path/to/assembled \
    CODESHIFT_ENTRYPOINT=payroll_runner.py \
    CODESHIFT_RUN_CMD='["python"]' pytest expected_behavior.py

Comparison rules (documented, not hidden):
  * exit codes must match exactly
  * all non-monetary fields must match exactly (record collections matched by key)
  * monetary fields must match within ``money_tolerance`` (default 0.01) -- this tolerates
    intentional float -> Decimal rounding fixes, which CodeShift reports separately as
    "intentional fixes" rather than silently hiding them.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SPEC = json.loads((HERE / "test_inputs.json").read_text(encoding="utf-8"))
TARGET_DIR = Path(os.environ.get("CODESHIFT_TARGET_DIR", HERE))
ENTRYPOINT = os.environ.get("CODESHIFT_ENTRYPOINT", SPEC["entrypoint"])
DEFAULT_CMD = [sys.executable] if SPEC.get("interpreter", "python") == "python" else ["node"]
RUN_CMD = json.loads(os.environ["CODESHIFT_RUN_CMD"]) if os.environ.get("CODESHIFT_RUN_CMD") else DEFAULT_CMD
MONEY = set(SPEC.get("money_fields", []))
TOL = float(SPEC.get("money_tolerance", 0.01))


def _run(case: dict) -> tuple[int, str]:
    with tempfile.TemporaryDirectory(prefix="charac_") as td:
        work = Path(td)
        for p in TARGET_DIR.iterdir():
            if p.is_file():
                shutil.copy2(p, work / p.name)
        # data assets always come from the golden sample directory
        for p in HERE.iterdir():
            if p.is_file() and p.suffix in {".txt", ".dat", ".json", ".csv"} and not (work / p.name).exists():
                shutil.copy2(p, work / p.name)
        for name, content in case.get("files", {}).items():
            (work / name).write_text(content, encoding="utf-8", newline="\n")
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("GEMINI", "GOOGLE"))}
        proc = subprocess.run([*RUN_CMD, ENTRYPOINT, *case["args"]], cwd=work, capture_output=True, text=True,
                              timeout=20, env=env)
        return proc.returncode, proc.stdout


def _close(a, b) -> bool:
    try:
        return abs(float(a) - float(b)) <= TOL + 1e-9
    except (TypeError, ValueError):
        return a == b


def _compare(expected, actual, path="$"):
    """Yield human-readable mismatch descriptions."""
    collections = SPEC.get("record_collections", {})
    if isinstance(expected, dict) and isinstance(actual, dict):
        for key in expected:
            if key not in actual:
                yield f"{path}.{key}: missing"
                continue
            if key in collections and isinstance(expected[key], list) and isinstance(actual[key], list):
                kf = collections[key]
                exp_map = {str(r.get(kf)): r for r in expected[key] if isinstance(r, dict)}
                act_map = {str(r.get(kf)): r for r in actual[key] if isinstance(r, dict)}
                for rk in exp_map:
                    if rk not in act_map:
                        yield f"{path}.{key}[{rk}]: missing record"
                    else:
                        yield from _compare(exp_map[rk], act_map[rk], f"{path}.{key}[{rk}]")
                for rk in act_map:
                    if rk not in exp_map:
                        yield f"{path}.{key}[{rk}]: unexpected extra record"
            elif key in MONEY or (isinstance(expected[key], float) and path.endswith("totals")):
                if not _close(expected[key], actual[key]):
                    yield f"{path}.{key}: expected {expected[key]!r}, got {actual[key]!r}"
            else:
                yield from _compare(expected[key], actual[key], f"{path}.{key}")
    elif isinstance(expected, list) and isinstance(actual, list):
        if len(expected) != len(actual):
            yield f"{path}: expected {len(expected)} items, got {len(actual)}"
        for i, (e, a) in enumerate(zip(expected, actual)):
            yield from _compare(e, a, f"{path}[{i}]")
    elif isinstance(expected, (int, float)) and isinstance(actual, (int, float)) and not isinstance(expected, bool):
        if float(expected) != float(actual):
            yield f"{path}: expected {expected!r}, got {actual!r}"
    elif expected != actual:
        yield f"{path}: expected {expected!r}, got {actual!r}"


@pytest.mark.parametrize("case", SPEC["cases"], ids=[c["id"] for c in SPEC["cases"]])
def test_characterization(case):
    code, out = _run(case)
    exp = case["expected"]
    assert code == exp["exit_code"], f"exit code: expected {exp['exit_code']}, got {code}\n{out[:500]}"
    if exp.get("stdout_json") is not None:
        try:
            actual = json.loads(out)
        except json.JSONDecodeError:
            pytest.fail(f"stdout is not valid JSON:\n{out[:500]}")
        problems = list(_compare(exp["stdout_json"], actual))
        assert not problems, "behaviour differs from legacy:\n  " + "\n  ".join(problems[:25])
    else:
        assert out.strip() == (exp.get("stdout") or "").strip()
