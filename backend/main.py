from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import io
import json
import threading
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

from dotenv import load_dotenv

# Ensure .env is loaded in the backend entrypoint before initializing genai.Client() / model_router
_REPO_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(_REPO_ROOT / ".env", override=False)
load_dotenv(Path(__file__).resolve().parent / ".env", override=False)

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from backend.config import (
    ALLOWED_ASSET_EXTENSIONS,
    ALLOWED_CODE_EXTENSIONS,
    IGNORED_UPLOAD_FILES,
    MAX_UPLOAD_BYTES,
    SAMPLES_DIR,
    TARGET_BY_ID,
    TARGETS,
    VERSION,
    get_gemini_api_key,
    get_max_tokens_per_model,
    get_model_chain,
    list_samples,
)
from backend.llm.model_router import router as model_router
from backend.pipeline.analyzer import detect_language
from backend.pipeline.orchestrator import (
    rerun_chunk_sandbox,
    run_fair_benchmark,
    run_finalize_stages_8_to_10,
    run_pipeline_stages_1_to_7,
)
from backend.pipeline.report import build_modernized_zip_bytes, generate_audit_report
from backend.schemas import (
    AcceptAllRequest,
    DemoJobRequest,
    JobSettings,
    RerunChunkRequest,
    ReviewChunkRequest,
    initial_model_usage,
    initial_stages,
    utc_now_iso,
)
from backend.storage.store import store

_shutdown_event = asyncio.Event()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _shutdown_event.clear()
    try:
        yield
    finally:
        _shutdown_event.set()
        store.notify_shutdown()


app = FastAPI(title="CodeShift AI API", version=VERSION, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _api_error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


def _spawn_background(target_fn, *args, **kwargs) -> None:
    t = threading.Thread(target=target_fn, args=args, kwargs=kwargs, daemon=True)
    t.start()


def _detect_project_language(files: list[dict[str, Any]]) -> str:
    langs = {f["language"] for f in files if f.get("kind") == "code" and f.get("language") != "unknown"}
    if not langs:
        return "unknown"
    if len(langs) == 1:
        return next(iter(langs))
    return "mixed"


def _is_binary_bytes(data: bytes) -> bool:
    if b"\x00" in data[:8192]:
        return True
    try:
        data.decode("utf-8")
        return False
    except UnicodeDecodeError:
        try:
            data.decode("latin-1")
            # Check for excessive non-printable bytes
            sample = data[:4096]
            bad = sum(1 for b in sample if b < 9 or (13 < b < 32))
            return (bad / max(1, len(sample))) > 0.15
        except Exception:
            return True


def _build_file_entry(rel_path: str, raw_bytes: bytes) -> dict[str, Any]:
    ext = Path(rel_path).suffix.lower()
    if ext in ALLOWED_CODE_EXTENSIONS:
        kind = "code"
        lang = detect_language(rel_path)
    elif ext in ALLOWED_ASSET_EXTENSIONS:
        kind = "asset"
        lang = "text"
    else:
        raise _api_error(
            400,
            "UNSUPPORTED_EXTENSION",
            f"Unsupported file extension `{ext or '(none)'}` for `{rel_path}`. "
            f"Allowed code extensions: {', '.join(sorted(ALLOWED_CODE_EXTENSIONS))}.",
        )

    if _is_binary_bytes(raw_bytes):
        raise _api_error(400, "BINARY_FILE", f"File `{rel_path}` appears to be binary and cannot be analyzed.")

    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        text = raw_bytes.decode("latin-1")

    return {
        "path": rel_path.replace("\\", "/"),
        "language": lang,
        "kind": kind,
        "lines": len(text.splitlines()),
        "size": len(raw_bytes),
        "content": text,
    }


# ---------------- Global Endpoints ----------------

@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "ok": True,
        "gemini_configured": bool(get_gemini_api_key()),
        "model_chain": get_model_chain(),
        "max_tokens_per_model": get_max_tokens_per_model(),
        "version": VERSION,
    }


@app.get("/api/config")
def config() -> dict[str, Any]:
    return {
        "model_chain": get_model_chain(),
        "max_tokens_per_model": get_max_tokens_per_model(),
        "targets": [{"id": t["id"], "label": t["label"], "description": t["description"]} for t in TARGETS],
        "samples": list_samples(),
        "limits": {
            "max_upload_bytes": MAX_UPLOAD_BYTES,
            "allowed_code_extensions": sorted(ALLOWED_CODE_EXTENSIONS),
            "allowed_asset_extensions": sorted(ALLOWED_ASSET_EXTENSIONS),
        },
    }


@app.get("/api/router/status")
def router_status() -> dict[str, Any]:
    return model_router.status()


@app.get("/api/jobs")
def list_jobs() -> list[dict[str, Any]]:
    return store.list_jobs()


# ---------------- Job Creation ----------------

def _create_and_start_job(
    *,
    source: dict[str, Any],
    files: list[dict[str, Any]],
    target: str,
    settings: JobSettings,
    manifest: dict[str, Any] | None,
) -> dict[str, Any]:
    if target not in TARGET_BY_ID:
        raise _api_error(400, "INVALID_TARGET", f"Unknown target stack `{target}`.")

    code_files = [f for f in files if f.get("kind") == "code"]
    if not code_files:
        raise _api_error(
            400,
            "NO_CODE_FILES",
            "Upload must contain at least one supported source code file (.py, .js, .java, .cob, .cbl).",
        )

    chain = settings.model_chain if settings.model_chain else get_model_chain()
    max_tok = settings.max_tokens_per_model if settings.max_tokens_per_model > 0 else get_max_tokens_per_model()

    job_id = store.new_job_id()
    now = utc_now_iso()
    job: dict[str, Any] = {
        "id": job_id,
        "created_at": now,
        "updated_at": now,
        "status": "created",
        "source": source,
        "source_language": _detect_project_language(files),
        "target": target,
        "target_label": TARGET_BY_ID[target]["label"],
        "settings": {
            "simulate_429": settings.simulate_429,
            "max_tokens_per_model": max_tok,
            "model_chain": chain,
            "max_repair_attempts": max(0, min(5, settings.max_repair_attempts)),
        },
        "manifest": manifest,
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
    _spawn_background(run_pipeline_stages_1_to_7, job_id)
    return job


@app.post("/api/jobs/demo")
def create_demo_job(req: DemoJobRequest) -> dict[str, Any]:
    sample_dir = SAMPLES_DIR / req.sample_id
    manifest_path = sample_dir / "codeshift.json"
    if not sample_dir.exists() or not manifest_path.exists():
        raise _api_error(404, "SAMPLE_NOT_FOUND", f"Demo sample `{req.sample_id}` not found.")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    files: list[dict[str, Any]] = []
    for fname in manifest.get("code_files", []):
        p = sample_dir / fname
        if p.exists():
            files.append(_build_file_entry(fname, p.read_bytes()))
    for fname in manifest.get("assets", []):
        p = sample_dir / fname
        if p.exists():
            files.append(_build_file_entry(fname, p.read_bytes()))

    return _create_and_start_job(
        source={"kind": "demo", "name": manifest.get("name", req.sample_id), "sample_id": req.sample_id},
        files=files,
        target=req.target,
        settings=req.settings,
        manifest={
            "entrypoint": manifest.get("entrypoint"),
            "run_args": manifest.get("run_args", []),
            "test_inputs": manifest.get("test_inputs"),
        },
    )


@app.post("/api/jobs/upload")
async def create_upload_job(
    files: list[UploadFile] = File(default=[]),
    target: str = Form(default="python312"),
    settings: str = Form(default="{}"),
) -> dict[str, Any]:
    if not files:
        raise _api_error(400, "EMPTY_UPLOAD", "No files were uploaded. Please select source files or a .zip archive.")

    try:
        parsed_settings = JobSettings(**(json.loads(settings) if settings else {}))
    except Exception as exc:
        raise _api_error(400, "INVALID_SETTINGS", f"Invalid settings JSON: {exc}")

    collected: list[dict[str, Any]] = []
    total_bytes = 0
    project_name = "Uploaded Legacy Project"

    for uf in files:
        fname = (uf.filename or "").strip()
        if not fname:
            continue
        raw = await uf.read()
        total_bytes += len(raw)
        if total_bytes > MAX_UPLOAD_BYTES:
            raise _api_error(
                400,
                "PAYLOAD_TOO_LARGE",
                f"Upload exceeds maximum allowed size of {MAX_UPLOAD_BYTES // (1024 * 1024)} MB.",
            )
        if len(raw) == 0:
            raise _api_error(400, "EMPTY_UPLOAD", f"Uploaded file `{fname}` is empty (0 bytes).")

        if fname.lower().endswith(".zip"):
            project_name = Path(fname).stem
            try:
                with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                    extracted_bytes = 0
                    raw_entries: list[tuple[PurePosixPath, bytes]] = []
                    for info in zf.infolist():
                        if info.is_dir():
                            continue
                        norm_raw = info.filename.replace("\\", "/")
                        if norm_raw.startswith("/") or (len(norm_raw) >= 2 and norm_raw[1] == ":"):
                            raise _api_error(400, "UNSAFE_ZIP_PATH", f"Zip entry `{info.filename}` uses an absolute path.")
                        posix_p = PurePosixPath(norm_raw)
                        if ".." in posix_p.parts:
                            raise _api_error(400, "UNSAFE_ZIP_PATH", f"Zip entry `{info.filename}` contains path traversal (`..`).")
                        if "__MACOSX" in posix_p.parts or posix_p.name.lower() in IGNORED_UPLOAD_FILES:
                            continue
                        if posix_p.name.startswith("."):
                            continue
                        extracted_bytes += info.file_size
                        if extracted_bytes > MAX_UPLOAD_BYTES:
                            raise _api_error(
                                400,
                                "PAYLOAD_TOO_LARGE",
                                f"Uncompressed zip contents exceed {MAX_UPLOAD_BYTES // (1024 * 1024)} MB.",
                            )
                        data = zf.read(info)
                        if not data:
                            continue
                        raw_entries.append((posix_p, data))

                    # Strip ONLY a single shared top-level directory when all files sit inside one root folder
                    top_dirs = {p.parts[0] for p, _ in raw_entries if len(p.parts) > 1}
                    all_nested = bool(raw_entries) and all(len(p.parts) > 1 for p, _ in raw_entries)
                    strip_root = all_nested and len(top_dirs) == 1
                    for posix_p, data in raw_entries:
                        rel_p = PurePosixPath(*posix_p.parts[1:]) if strip_root else posix_p
                        collected.append(_build_file_entry(rel_p.as_posix(), data))
            except zipfile.BadZipFile:
                raise _api_error(400, "BAD_ZIP", f"File `{fname}` is not a valid .zip archive.")
        else:
            if Path(fname).name.lower() in IGNORED_UPLOAD_FILES:
                continue
            collected.append(_build_file_entry(Path(fname).name, raw))

    if not collected:
        raise _api_error(400, "EMPTY_UPLOAD", "No valid files found in upload.")

    # Optional codeshift.json manifest inside uploaded files
    manifest = None
    for f in collected:
        if f["path"] == "codeshift.json":
            try:
                m = json.loads(f["content"])
                manifest = {
                    "entrypoint": m.get("entrypoint"),
                    "run_args": m.get("run_args", []),
                    "test_inputs": m.get("test_inputs"),
                }
            except Exception:
                pass

    return _create_and_start_job(
        source={"kind": "upload", "name": project_name, "sample_id": None},
        files=collected,
        target=target,
        settings=parsed_settings,
        manifest=manifest,
    )


# ---------------- Job Inspection & SSE ----------------

@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> dict[str, Any]:
    job = store.get_job(job_id)
    if not job:
        raise _api_error(404, "JOB_NOT_FOUND", f"Job `{job_id}` not found.")
    return job


@app.get("/api/jobs/{job_id}/events")
async def stream_job_events(job_id: str, request: Request, since: int = Query(default=0, ge=0)):
    job = await asyncio.to_thread(store.get_job, job_id)
    if not job:
        raise _api_error(404, "JOB_NOT_FOUND", f"Job `{job_id}` not found.")

    loop = asyncio.get_running_loop()
    q = store.subscribe(job_id, loop)

    async def event_generator():
        try:
            # 1. Replay missed events (off the event loop)
            last_seq = since
            missed = await asyncio.to_thread(store.read_events, job_id, since)
            for ev in missed:
                if _shutdown_event.is_set() or await request.is_disconnected():
                    return
                last_seq = max(last_seq, ev.get("seq", 0))
                yield f"data: {json.dumps(ev, default=str)}\n\n"

            # 2. Stream live events with 15s keep-alive, checking disconnect & shutdown cleanly
            while not _shutdown_event.is_set():
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15.0)
                    if ev is None or _shutdown_event.is_set():
                        break
                    if ev.get("seq", 0) <= last_seq:
                        continue
                    last_seq = ev.get("seq", last_seq)
                    yield f"data: {json.dumps(ev, default=str)}\n\n"
                except asyncio.TimeoutError:
                    if _shutdown_event.is_set() or await request.is_disconnected():
                        break
                    yield ": keep-alive\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            store.unsubscribe(job_id, q)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ---------------- Job Actions ----------------

@app.post("/api/jobs/{job_id}/resume")
def resume_job(job_id: str) -> dict[str, Any]:
    job = store.get_job(job_id)
    if not job:
        raise _api_error(404, "JOB_NOT_FOUND", f"Job `{job_id}` not found.")
    if job.get("status") == "running":
        raise _api_error(409, "JOB_ALREADY_RUNNING", f"Job `{job_id}` is already running.")
    model_router.reset_cooldowns(job.get("settings", {}).get("model_chain"), force=True)
    _spawn_background(run_pipeline_stages_1_to_7, job_id, is_resume=True)
    return store.get_job(job_id) or job


@app.post("/api/jobs/{job_id}/chunks/{chunk_id}/rerun")
async def rerun_chunk(job_id: str, chunk_id: str, req: RerunChunkRequest) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(
            rerun_chunk_sandbox,
            job_id,
            chunk_id,
            modernized_code=req.modernized_code,
            unit_tests=req.unit_tests,
        )
    except KeyError as exc:
        raise _api_error(404, "NOT_FOUND", str(exc))


@app.post("/api/jobs/{job_id}/chunks/{chunk_id}/review")
def review_chunk(job_id: str, chunk_id: str, req: ReviewChunkRequest) -> dict[str, Any]:
    job = store.get_job(job_id)
    if not job:
        raise _api_error(404, "JOB_NOT_FOUND", f"Job `{job_id}` not found.")

    updated_chunk: dict[str, Any] | None = None

    def mutate(j: dict[str, Any]) -> None:
        nonlocal updated_chunk
        for c in j.get("chunks", []):
            if c["id"] == chunk_id:
                c["review"]["decision"] = req.decision
                c["review"]["note"] = req.note
                c["review"]["decided_at"] = utc_now_iso()
                c["status"] = req.decision
                updated_chunk = c
                break

    store.update_job(job_id, mutate)
    if not updated_chunk:
        raise _api_error(404, "CHUNK_NOT_FOUND", f"Chunk `{chunk_id}` not found.")

    store.emit_event(
        job_id,
        "chunk",
        f"[{chunk_id}] Human review decision: {req.decision.upper()}" + (f" ({req.note})" if req.note else ""),
        stage=8,
        level="success" if req.decision == "accepted" else "warn",
        data={"chunk_id": chunk_id, "decision": req.decision, "status": req.decision},
    )
    return updated_chunk


@app.post("/api/jobs/{job_id}/review/accept-all")
def accept_all_chunks(job_id: str, req: AcceptAllRequest) -> dict[str, Any]:
    job = store.get_job(job_id)
    if not job:
        raise _api_error(404, "JOB_NOT_FOUND", f"Job `{job_id}` not found.")

    count = 0

    def mutate(j: dict[str, Any]) -> None:
        nonlocal count
        now = utc_now_iso()
        allowed = {"verified"}
        if req.include_flagged:
            allowed.add("needs_human_review")
        for c in j.get("chunks", []):
            if c["status"] in allowed and c["review"]["decision"] is None:
                c["review"]["decision"] = "accepted"
                c["review"]["decided_at"] = now
                c["status"] = "accepted"
                count += 1

    updated = store.update_job(job_id, mutate)
    store.emit_event(
        job_id,
        "chunk",
        f"Bulk human review: accepted {count} chunk(s).",
        stage=8,
        level="success",
        data={"accepted_count": count},
    )
    return updated


@app.post("/api/jobs/{job_id}/finalize")
def finalize_job(job_id: str) -> dict[str, Any]:
    job = store.get_job(job_id)
    if not job:
        raise _api_error(404, "JOB_NOT_FOUND", f"Job `{job_id}` not found.")
    if job.get("status") in ("created", "running", "finalizing"):
        raise _api_error(409, "JOB_BUSY", f"Job `{job_id}` is currently `{job.get('status')}` and cannot be finalized yet.")
    if not job.get("chunks"):
        raise _api_error(409, "JOB_NOT_READY", "Job has no converted chunks to assemble.")

    undecided = [c["id"] for c in job.get("chunks", []) if not (c.get("review") or {}).get("decision")]
    if undecided:
        raise _api_error(
            409,
            "REVIEW_INCOMPLETE",
            f"Human sign-off required before assembly. Undecided chunks: {', '.join(undecided)}.",
        )

    _spawn_background(run_finalize_stages_8_to_10, job_id)
    return store.get_job(job_id) or job


@app.post("/api/jobs/{job_id}/benchmark")
def start_benchmark(job_id: str) -> dict[str, Any]:
    job = store.get_job(job_id)
    if not job:
        raise _api_error(404, "JOB_NOT_FOUND", f"Job `{job_id}` not found.")
    if not job.get("chunks"):
        raise _api_error(409, "JOB_NOT_READY", "Wait until chunks are converted before running benchmark.")
    if (job.get("benchmark") or {}).get("status") == "running":
        raise _api_error(409, "BENCHMARK_ALREADY_RUNNING", "Fair Baseline Comparison is already running for this job.")

    # Persist benchmark.status = "running" BEFORE spawning background thread
    updated = store.update_job(
        job_id,
        lambda j: j.__setitem__(
            "benchmark",
            {
                "status": "running",
                "started_at": utc_now_iso(),
                "finished_at": None,
                "error": None,
                "baseline": (j.get("benchmark") or {}).get("baseline"),
                "codeshift": (j.get("benchmark") or {}).get("codeshift"),
            },
        ),
    )
    try:
        _spawn_background(run_fair_benchmark, job_id)
    except Exception as exc:
        store.update_job(
            job_id,
            lambda j: j.__setitem__(
                "benchmark",
                {
                    "status": "failed",
                    "started_at": (j.get("benchmark") or {}).get("started_at", utc_now_iso()),
                    "finished_at": utc_now_iso(),
                    "error": f"Failed to start benchmark thread: {exc}",
                    "baseline": None,
                    "codeshift": None,
                },
            ),
        )
        raise _api_error(500, "BENCHMARK_START_FAILED", str(exc))
    return updated


# ---------------- Report & Artifact Exports ----------------

@app.get("/api/jobs/{job_id}/report.md")
async def download_report_md(job_id: str):
    job = await asyncio.to_thread(store.get_job, job_id)
    if not job:
        raise _api_error(404, "JOB_NOT_FOUND", f"Job `{job_id}` not found.")
    md, _ = await asyncio.to_thread(generate_audit_report, job)
    return Response(
        content=md,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="codeshift_report_{job_id}.md"'},
    )


@app.get("/api/jobs/{job_id}/report.json")
async def download_report_json(job_id: str):
    job = await asyncio.to_thread(store.get_job, job_id)
    if not job:
        raise _api_error(404, "JOB_NOT_FOUND", f"Job `{job_id}` not found.")
    _, rjson = await asyncio.to_thread(generate_audit_report, job)
    return JSONResponse(
        content=rjson,
        headers={"Content-Disposition": f'attachment; filename="codeshift_report_{job_id}.json"'},
    )


@app.get("/api/jobs/{job_id}/download.zip")
async def download_modernized_zip(job_id: str):
    job = await asyncio.to_thread(store.get_job, job_id)
    if not job:
        raise _api_error(404, "JOB_NOT_FOUND", f"Job `{job_id}` not found.")
    assembled_dir = store.job_dir(job_id) / "assembled"
    data = await asyncio.to_thread(build_modernized_zip_bytes, assembled_dir, job)
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="codeshift_modernized_{job_id}.zip"'},
    )


# ---------------- Production SPA Static Serving (Single-URL Docker Deploy) ----------------
_FRONTEND_DIST = _REPO_ROOT / "frontend" / "dist"
if _FRONTEND_DIST.exists() and (_FRONTEND_DIST / "index.html").exists():
    _assets_dir = _FRONTEND_DIST / "assets"
    if _assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(_assets_dir)), name="frontend-assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa(full_path: str):
        if full_path.startswith("api/") or full_path == "api":
            raise _api_error(404, "NOT_FOUND", f"API endpoint `/{full_path}` not found.")
        candidate = (_FRONTEND_DIST / full_path).resolve()
        if full_path and candidate.is_file() and _FRONTEND_DIST.resolve() in candidate.parents:
            return FileResponse(candidate)
        return FileResponse(_FRONTEND_DIST / "index.html")
