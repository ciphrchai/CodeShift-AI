from __future__ import annotations

import io
import json
import os
import tempfile
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.config import SAMPLES_DIR
from backend.llm.model_router import AllModelsExhaustedError, GeminiModelRouter
from backend.main import app
from backend.pipeline.analyzer import analyze_files, build_chunks, build_dependency_graph
from backend.pipeline.integration import run_integration_parity
from backend.pipeline.report import build_modernized_zip_bytes, generate_audit_report
from backend.pipeline.sandbox import verify_chunk_in_sandbox
from backend.schemas import initial_model_usage, initial_stages, utc_now_iso

client = TestClient(app)


def test_health_and_config_endpoints():
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert isinstance(body["model_chain"], list) and len(body["model_chain"]) >= 1

    r2 = client.get("/api/config")
    assert r2.status_code == 200
    cfg = r2.json()
    sample_ids = [s["id"] for s in cfg["samples"]]
    assert "legacy_payroll_app" in sample_ids
    assert "legacy_invoice_js" in sample_ids
    assert cfg["limits"]["max_upload_bytes"] == 2 * 1024 * 1024

    r3 = client.get("/api/router/status")
    assert r3.status_code == 200
    assert "models" in r3.json()


def test_upload_validation_rejects_bad_inputs():
    # Empty file
    r = client.post("/api/jobs/upload", files=[("files", ("empty.py", b"", "text/plain"))])
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "EMPTY_UPLOAD"

    # Unsupported extension
    r = client.post("/api/jobs/upload", files=[("files", ("malware.exe", b"hello", "application/octet-stream"))])
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "UNSUPPORTED_EXTENSION"

    # Binary content in .py file
    r = client.post("/api/jobs/upload", files=[("files", ("bad.py", b"\x00\x01\x02\x03\x04", "text/plain"))])
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "BINARY_FILE"

    # Oversized payload (> 2 MB)
    r = client.post("/api/jobs/upload", files=[("files", ("huge.py", b"x = 1\n" * 400_000, "text/plain"))])
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "PAYLOAD_TOO_LARGE"

    # Bad zip
    r = client.post("/api/jobs/upload", files=[("files", ("corrupt.zip", b"not a zip", "application/zip"))])
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "BAD_ZIP"

    # Asset only (no code files)
    r = client.post("/api/jobs/upload", files=[("files", ("notes.txt", b"hello world", "text/plain"))])
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "NO_CODE_FILES"


def test_analyzer_dag_and_chunking_payroll_sample():
    sample_dir = SAMPLES_DIR / "legacy_payroll_app"
    manifest = json.loads((sample_dir / "codeshift.json").read_text(encoding="utf-8"))
    files = []
    for fn in manifest["code_files"]:
        txt = (sample_dir / fn).read_text(encoding="utf-8")
        files.append({"path": fn, "language": "python", "kind": "code", "lines": len(txt.splitlines()), "size": len(txt), "content": txt})

    analysis = analyze_files(files, manifest)
    assert len(analysis["modules"]) == 4
    assert all(m["parser"] == "ast" for m in analysis["modules"])

    graph = build_dependency_graph(analysis)
    topo = graph["topological_order"]
    assert topo[0] == "db_util"
    assert topo[-1] == "payroll_runner"
    assert set(topo) == {"db_util", "tax_calc", "auth_mod", "payroll_runner"}
    assert graph["cycles_broken"] == []

    chunks = build_chunks(files, analysis, graph, target="python312")
    assert [c["module"] for c in chunks] == topo
    auth_chunk = next(c for c in chunks if c["module"] == "auth_mod")
    assert auth_chunk["risk_category"] == "high-security"
    assert len(auth_chunk["risk_reasons"]) >= 1


def test_analyzer_treesitter_js_sample_and_cycle_breaking():
    sample_dir = SAMPLES_DIR / "legacy_invoice_js"
    manifest = json.loads((sample_dir / "codeshift.json").read_text(encoding="utf-8"))
    files = []
    for fn in manifest["code_files"]:
        txt = (sample_dir / fn).read_text(encoding="utf-8")
        files.append({"path": fn, "language": "javascript", "kind": "code", "lines": len(txt.splitlines()), "size": len(txt), "content": txt})

    analysis = analyze_files(files, manifest)
    graph = build_dependency_graph(analysis)
    assert graph["topological_order"] == ["money", "pricing", "main"]

    # Synthetic cycle breaking test
    cyclic_files = [
        {"path": "a.py", "language": "python", "kind": "code", "lines": 2, "size": 20, "content": "import b\ndef fa(): return 1\n"},
        {"path": "b.py", "language": "python", "kind": "code", "lines": 2, "size": 20, "content": "import a\ndef fb(): return 2\n"},
    ]
    c_graph = build_dependency_graph(analyze_files(cyclic_files))
    assert len(c_graph["cycles_broken"]) == 1
    assert set(c_graph["topological_order"]) == {"a", "b"}


def test_sandbox_verification_and_env_scrubbing(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "SUPER_SECRET_SHOULD_NOT_LEAK")

    code = """
import os
def add(a: int, b: int) -> int:
    return a + b
def leaked_key() -> str | None:
    return os.environ.get("GEMINI_API_KEY")
"""
    tests = """
import sample_mod

def test_add():
    assert sample_mod.add(2, 3) == 5

def test_no_secret_leak():
    assert sample_mod.leaked_key() is None
"""
    res = verify_chunk_in_sandbox(
        module_name="sample_mod",
        target_file="sample_mod.py",
        modernized_code=code,
        unit_tests=tests,
        target="python312",
        dependency_files={},
        asset_files={},
    )
    assert res["passed"] is True
    assert res["tests_passed"] == 2
    assert res["tests_failed"] == 0

    # Syntax error fails cleanly
    bad = verify_chunk_in_sandbox(
        module_name="bad_mod",
        target_file="bad_mod.py",
        modernized_code="def broken(:\n    pass\n",
        unit_tests="",
        target="python312",
        dependency_files={},
        asset_files={},
    )
    assert bad["passed"] is False
    assert bad["exit_code"] != 0


def test_model_router_fallback_and_exhaustion(monkeypatch):
    r = GeminiModelRouter(default_chain=["m1", "m2", "m3"], max_tokens_per_model=100)

    calls_seen = []

    class FakeModels:
        def generate_content(self, model, contents, config):
            calls_seen.append(model)
            if model == "m1":
                err = RuntimeError("429 RESOURCE_EXHAUSTED: quota exceeded per day")
                err.code = 429
                raise err
            if model == "m2":
                return SimpleNamespace(
                    text='{"ok": true}',
                    usage_metadata=SimpleNamespace(prompt_token_count=60, candidates_token_count=50, total_token_count=110),
                )
            return SimpleNamespace(
                text='{"ok": "from_m3"}',
                usage_metadata=SimpleNamespace(prompt_token_count=10, candidates_token_count=10, total_token_count=20),
            )

    monkeypatch.setattr(r, "_get_client", lambda: SimpleNamespace(models=FakeModels()))

    switches = []
    res1 = r.generate(prompt="hi", expect_json=True, on_switch=switches.append)
    assert res1.model == "m2"
    assert res1.parsed_json == {"ok": True}
    assert len(switches) == 1
    assert switches[0]["from_model"] == "m1" and switches[0]["to_model"] == "m2"

    # Now m2 has 110 tokens >= 100 budget -> next call should proactively switch to m3!
    switches2 = []
    res2 = r.generate(prompt="hi2", expect_json=True, on_switch=switches2.append)
    assert res2.model == "m3"
    assert any(s["reason"] == "TOKEN_BUDGET_REACHED" and s["from_model"] == "m2" for s in switches2)

    # All models exhausted raises structured AllModelsExhaustedError
    r_fail = GeminiModelRouter(default_chain=["x1", "x2"])

    class Always429:
        def generate_content(self, model, contents, config):
            err = RuntimeError("429 RESOURCE_EXHAUSTED daily quota")
            err.code = 429
            raise err

    monkeypatch.setattr(r_fail, "_get_client", lambda: SimpleNamespace(models=Always429()))
    with pytest.raises(AllModelsExhaustedError) as exc_info:
        r_fail.generate(prompt="test")
    assert len(exc_info.value.failures) == 2


def test_integration_parity_and_report_export():
    sample_dir = SAMPLES_DIR / "legacy_payroll_app"
    manifest = json.loads((sample_dir / "codeshift.json").read_text(encoding="utf-8"))
    job = {
        "id": "job_test_parity",
        "created_at": utc_now_iso(),
        "status": "completed",
        "source": {"kind": "demo", "name": manifest["name"], "sample_id": "legacy_payroll_app"},
        "source_language": "python",
        "target": "python312",
        "target_label": "Modern Python 3.12",
        "manifest": {"entrypoint": "payroll_runner.py", "run_args": ["sample_input.txt"], "test_inputs": "test_inputs.json"},
        "files": [],
        "stages": initial_stages(),
        "analysis": {"modules": []},
        "graph": {"nodes": [], "edges": [], "topological_order": ["db_util", "tax_calc", "auth_mod", "payroll_runner"], "cycles_broken": []},
        "chunks": [],
        "model_usage": initial_model_usage(),
    }

    integration = run_integration_parity(job=job, original_dir=sample_dir, modern_dir=sample_dir)
    assert integration["parity_percent"] == 100.0
    assert integration["regressions"] == 0
    assert integration["suite"] is not None
    assert integration["suite"]["passed"] == 7
    assert integration["suite"]["failed"] == 0

    job["integration"] = integration
    md, rjson = generate_audit_report(job)
    assert "## 1. Languages & Target Stack" in md
    assert "## 8. Gemini Model Usage & Automatic Fallback Audit" in md
    assert rjson["job_id"] == "job_test_parity"

    job["report"] = {"markdown": md}
    zbytes = build_modernized_zip_bytes(sample_dir, job)
    with zipfile.ZipFile(io.BytesIO(zbytes)) as zf:
        names = zf.namelist()
        assert "payroll_runner.py" in names
        assert "MIGRATION_REPORT.md" in names


def test_extract_code_field_unwraps_list_nested_and_synonyms():
    from backend.pipeline.orchestrator import _extract_code_field
    from backend.pipeline.parsing import MODERNIZED_CODE_KEYS

    # Single-element list wrapper
    assert _extract_code_field([{"modernized_code": "x = 1"}], MODERNIZED_CODE_KEYS) == "x = 1"
    # Nested single-key dict wrapper
    assert _extract_code_field({"result": {"response": {"refactored_code": "```python\ny = 2\n```"}}}, MODERNIZED_CODE_KEYS) == "y = 2"
    # Synonym keys
    assert _extract_code_field({"updated_code": "z = 3"}, MODERNIZED_CODE_KEYS) == "z = 3"
    assert _extract_code_field({"data": [{"modern_code": "w = 4"}]}, MODERNIZED_CODE_KEYS) == "w = 4"


def test_integration_parity_does_not_pass_when_both_crash():
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        (d / "crash.py").write_text("import sys\nsys.exit(1)\n", encoding="utf-8")
        job = {
            "id": "job_crash_test",
            "source": {"kind": "upload", "name": "crash", "sample_id": None},
            "source_language": "python",
            "target": "python312",
            "manifest": {"entrypoint": "crash.py", "run_args": []},
            "chunks": [],
        }
        res = run_integration_parity(job=job, original_dir=d, modern_dir=d)
        assert res["parity_percent"] == 0.0
        assert res["regressions"] == 1
        assert res["cases"][0]["passed"] is False


def test_router_force_reset_cooldowns_and_rpm_free_tier_classification():
    import time as _time
    from backend.llm.model_router import _classify_error

    # "free_tier_requests" with per-minute / rpm window must NOT be permanent daily exhaustion (-1.0)
    reason, _, _, cooldown_s = _classify_error(RuntimeError("429 RESOURCE_EXHAUSTED: free_tier_requests per minute (RPM) limit"))
    assert reason == "RATE_LIMIT"
    assert cooldown_s > 0

    # force=True clears active cooldowns
    r = GeminiModelRouter(default_chain=["m1", "m2"])
    h = r._ensure_model("m1")
    h.state = "cooldown"
    h.cooldown_until = _time.monotonic() + 120.0
    r.reset_cooldowns(force=False)
    assert h.state == "cooldown"
    r.reset_cooldowns(force=True)
    assert h.state == "available"
    assert h.cooldown_until == 0.0


def test_preserve_existing_review_across_chunk_save():
    from backend.pipeline.orchestrator import _preserve_existing_review

    existing = {
        "id": "CHK-01",
        "status": "accepted",
        "review": {"decision": "accepted", "note": "Approved by lead", "decided_at": "2026-12-12T00:00:00Z", "edited": False},
    }
    incoming = {
        "id": "CHK-01",
        "status": "verified",
        "review": {"decision": None, "note": "", "decided_at": None, "edited": False},
    }
    merged = _preserve_existing_review(existing, incoming)
    assert merged["status"] == "accepted"
    assert merged["review"]["decision"] == "accepted"
    assert merged["review"]["note"] == "Approved by lead"

