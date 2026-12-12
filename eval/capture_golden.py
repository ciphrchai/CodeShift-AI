"""Capture golden (characterization) outputs by executing the ORIGINAL legacy code.

Usage:  python eval/capture_golden.py [sample_id]

This is how `samples/<sample>/test_inputs.json` is produced: the legacy program is run on
every test case and its observed exit code + stdout are recorded as the expected behavior.
Nothing is hand-written: if you change the legacy sample, re-run this script.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

CASES = {
    "legacy_payroll_app": {
        "description": "Golden characterization cases for the PAYBATCH legacy payroll system. "
                       "Expected values were captured by running the legacy code (eval/capture_golden.py).",
        "entrypoint": "payroll_runner.py",
        "interpreter": "python",
        "comparison": "json-records",
        "record_collections": {"records": "emp_id", "rejected": "emp_id"},
        "money_fields": ["gross", "tax", "net", "overtime", "bonus"],
        "money_tolerance": 0.01,
        "cases": [
            {"id": "main_batch", "description": "Standard weekly batch (12 employees, overtime, weekend crew, seniority, terminated)",
             "args": ["sample_input.txt"], "files": {}},
            {"id": "main_batch_masked", "description": "Same batch with --mask (PII masking of names)",
             "args": ["sample_input.txt", "--mask"], "files": {}},
            {"id": "edge_cases", "description": "Boundary hours (40/80/81), zero rate, malformed + short hire dates, unknown tax code, rounding edge",
             "args": ["edge_input.txt"], "files": {}},
            {"id": "bad_password", "description": "Wrong operator password must be rejected with exit code 3",
             "args": ["bad_auth.txt"],
             "files": {"bad_auth.txt": "HDRPAYOPS    WrongPassword   15032024\nE3001 Test Person        0020.00040.00OPS 01012020S1A\nTRL000001\n"}},
            {"id": "viewer_not_authorised", "description": "VIEWER role may not run payroll (exit code 4)",
             "args": ["viewer.txt"],
             "files": {"viewer.txt": "HDRAUDITOR   ReadOnly99      15032024\nE3001 Test Person        0020.00040.00OPS 01012020S1A\nTRL000001\n"}},
            {"id": "master_password_override", "description": "CHARACTERIZES INSECURE LEGACY BEHAVIOR: hard-coded master password lets an unknown operator run payroll",
             "args": ["override.txt"],
             "files": {"override.txt": "HDRNIGHTOP   letmein2004     15032024\nE3001 Test Person        0020.00040.00OPS 01012020S1A\nTRL000001\n"}},
            {"id": "missing_header", "description": "Input without HDR line is rejected with exit code 5",
             "args": ["noheader.txt"],
             "files": {"noheader.txt": "E3001 Test Person        0020.00040.00OPS 01012020S1A\n"}},
        ],
    },
    "legacy_invoice_js": {
        "description": "Golden characterization cases for the ES5 invoicing module. Expected values captured by running the legacy JS with Node.",
        "entrypoint": "main.js",
        "interpreter": "node",
        "comparison": "json-records",
        "record_collections": {"invoices": "invoice_id"},
        "money_fields": ["subtotal", "discount", "tax", "total", "grand_total"],
        "money_tolerance": 0.01,
        "cases": [
            {"id": "standard_orders", "description": "Mixed orders, discounts, tax regions", "args": ["orders.json"], "files": {}},
            {"id": "edge_orders", "description": "Empty lines, unknown region, negative qty, coupon stacking",
             "args": ["edge_orders.json"], "files": {}},
            {"id": "missing_file", "description": "Missing input file -> error JSON, exit 2", "args": ["nope.json"], "files": {}},
        ],
    },
}


def run_case(sample_dir: Path, spec: dict, case: dict) -> dict:
    with tempfile.TemporaryDirectory(prefix="golden_") as td:
        work = Path(td)
        for p in sample_dir.iterdir():
            if p.is_file():
                shutil.copy2(p, work / p.name)
        for name, content in case.get("files", {}).items():
            (work / name).write_text(content, encoding="utf-8", newline="\n")
        interp = sys.executable if spec["interpreter"] == "python" else "node"
        proc = subprocess.run([interp, spec["entrypoint"], *case["args"]], cwd=work, capture_output=True,
                              text=True, timeout=20)
    out = proc.stdout
    try:
        parsed = json.loads(out)
    except json.JSONDecodeError:
        parsed = None
    return {"exit_code": proc.returncode, "stdout_json": parsed, "stdout": None if parsed is not None else out}


def main() -> None:
    targets = sys.argv[1:] or list(CASES)
    for sample_id in targets:
        spec = json.loads(json.dumps(CASES[sample_id]))
        sample_dir = ROOT / "samples" / sample_id
        for case in spec["cases"]:
            case["expected"] = run_case(sample_dir, spec, case)
            print(f"[{sample_id}] {case['id']}: exit={case['expected']['exit_code']}")
        (sample_dir / "test_inputs.json").write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {sample_dir / 'test_inputs.json'}")


if __name__ == "__main__":
    main()
