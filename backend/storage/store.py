from __future__ import annotations

import asyncio
import copy
import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from backend.config import JOBS_DIR
from backend.pipeline.parsing import MODERNIZED_CODE_KEYS, extract_code_field
from backend.schemas import utc_now_iso


class JobStore:
    """File-based local JSON + artifact store per migration job, with live SSE event broadcasting."""

    def __init__(self, jobs_dir: Path = JOBS_DIR) -> None:
        self.jobs_dir = jobs_dir
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        # Fast in-memory lock for self._cache (never held during disk I/O retries)
        self._cache_lock = threading.RLock()
        self._cache: dict[str, dict[str, Any]] = {}
        # Per-job disk I/O locks
        self._io_locks: dict[str, threading.RLock] = {}
        self._global_lock = threading.Lock()
        self._seq: dict[str, int] = {}
        # Subscribers: job_id -> list of (asyncio.AbstractEventLoop, asyncio.Queue)
        self._subs: dict[str, list[tuple[asyncio.AbstractEventLoop, asyncio.Queue]]] = {}

    def _io_lock(self, job_id: str) -> threading.RLock:
        with self._global_lock:
            if job_id not in self._io_locks:
                self._io_locks[job_id] = threading.RLock()
            return self._io_locks[job_id]

    def job_dir(self, job_id: str) -> Path:
        return self.jobs_dir / job_id

    def new_job_id(self) -> str:
        return f"job_{uuid.uuid4().hex[:10]}"

    def _refresh_derived_fields(self, job: dict[str, Any]) -> dict[str, Any]:
        """Always refresh derived top-level fields so they never stay stuck at []."""
        for ch in job.get("chunks") or []:
            if ch.get("legacy_code") and not ch.get("original_code"):
                ch["original_code"] = ch["legacy_code"]
        graph = job.get("graph") or {}
        job["build_order"] = list(graph.get("topological_order") or [])
        usage = job.get("model_usage") or {}
        job["model_switches"] = list(usage.get("switch_events") or [])
        return job

    def _hydrate_job_from_disk(self, job: dict[str, Any]) -> dict[str, Any]:
        """Run attempt_*.json backfill ONLY on disk load (cache miss)."""
        job_id = job.get("id")
        for ch in job.get("chunks") or []:
            if ch.get("legacy_code") and not ch.get("original_code"):
                ch["original_code"] = ch["legacy_code"]
            if not ch.get("modernized_code") and job_id:
                cdir = self.job_dir(job_id) / "chunks" / ch.get("id", "")
                if cdir.exists():
                    for ap in sorted(cdir.glob("attempt_*.json"), reverse=True):
                        try:
                            ad = json.loads(ap.read_text(encoding="utf-8"))
                            mc = extract_code_field(ad.get("parsed"), MODERNIZED_CODE_KEYS)
                            if mc:
                                ch["modernized_code"] = mc
                                break
                        except Exception:
                            continue
        return self._refresh_derived_fields(job)

    def create_job(self, job: dict[str, Any]) -> dict[str, Any]:
        job_id = job["id"]
        d = self.job_dir(job_id)
        (d / "original").mkdir(parents=True, exist_ok=True)
        (d / "chunks").mkdir(parents=True, exist_ok=True)
        (d / "assembled").mkdir(parents=True, exist_ok=True)
        (d / "baseline").mkdir(parents=True, exist_ok=True)
        for f in job.get("files", []):
            rel = Path(f["path"])
            target = d / "original" / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(f["content"], encoding="utf-8", newline="\n")
        self.save_job(job)
        return job

    def _write_job_to_disk(self, job_id: str, snapshot: dict[str, Any]) -> None:
        with self._io_lock(job_id):
            d = self.job_dir(job_id)
            d.mkdir(parents=True, exist_ok=True)
            final = d / "job.json"
            tmp = d / f"job.json.{os.getpid()}.{threading.get_ident()}.tmp"
            payload = json.dumps(snapshot, indent=2, default=str)
            tmp.write_text(payload, encoding="utf-8", newline="\n")
            last_err: Exception | None = None
            for attempt in range(5):
                try:
                    os.replace(tmp, final)
                    last_err = None
                    break
                except PermissionError as exc:
                    last_err = exc
                    time.sleep(0.03 * (attempt + 1))
            if last_err is not None:
                try:
                    final.write_text(payload, encoding="utf-8", newline="\n")
                finally:
                    tmp.unlink(missing_ok=True)

    def save_job(self, job: dict[str, Any]) -> None:
        job_id = job["id"]
        job["updated_at"] = utc_now_iso()
        self._refresh_derived_fields(job)
        snapshot = copy.deepcopy(job)
        with self._cache_lock:
            self._cache[job_id] = snapshot
        self._write_job_to_disk(job_id, snapshot)

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._cache_lock:
            cached = self._cache.get(job_id)
            if cached is not None:
                return self._refresh_derived_fields(copy.deepcopy(cached))

        # Cache miss: load from disk under per-job disk I/O lock
        with self._io_lock(job_id):
            p = self.job_dir(job_id) / "job.json"
            if not p.exists():
                return None
            data: dict[str, Any] | None = None
            for attempt in range(4):
                try:
                    data = json.loads(p.read_text(encoding="utf-8"))
                    break
                except (json.JSONDecodeError, PermissionError):
                    time.sleep(0.03 * (attempt + 1))
            if data is None:
                return None
            hydrated = self._hydrate_job_from_disk(data)
            with self._cache_lock:
                self._cache[job_id] = copy.deepcopy(hydrated)
            return hydrated

    def update_job(self, job_id: str, mutator: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
        # Perform in-memory mutation atomically, then write snapshot to disk outside _cache_lock
        with self._cache_lock:
            cached = self._cache.get(job_id)
        if cached is None:
            loaded = self.get_job(job_id)
            if loaded is None:
                raise KeyError(f"Job {job_id} not found")
        with self._cache_lock:
            current = copy.deepcopy(self._cache[job_id])
            mutator(current)
            current["updated_at"] = utc_now_iso()
            self._refresh_derived_fields(current)
            snapshot = copy.deepcopy(current)
            self._cache[job_id] = snapshot
        self._write_job_to_disk(job_id, snapshot)
        return copy.deepcopy(snapshot)

    def list_jobs(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        if not self.jobs_dir.exists():
            return out
        for d in self.jobs_dir.iterdir():
            p = d / "job.json"
            if d.is_dir() and p.exists():
                try:
                    with self._cache_lock:
                        j = self._cache.get(d.name)
                    if j is None:
                        j = json.loads(p.read_text(encoding="utf-8"))
                    chunks = j.get("chunks") or []
                    verified = sum(
                        1 for c in chunks if c.get("status") in {"verified", "accepted"}
                    )
                    out.append(
                        {
                            "id": j["id"],
                            "created_at": j.get("created_at"),
                            "status": j.get("status"),
                            "source_name": (j.get("source") or {}).get("name", j["id"]),
                            "target": j.get("target"),
                            "chunks_total": len(chunks),
                            "chunks_verified": verified,
                        }
                    )
                except Exception:
                    continue
        out.sort(key=lambda x: x.get("created_at") or "", reverse=True)
        return out

    def save_attempt_artifact(self, job_id: str, chunk_id: str, attempt_no: int, payload: dict[str, Any]) -> None:
        cdir = self.job_dir(job_id) / "chunks" / chunk_id
        cdir.mkdir(parents=True, exist_ok=True)
        (cdir / f"attempt_{attempt_no}.json").write_text(
            json.dumps(payload, indent=2, default=str), encoding="utf-8"
        )

    def save_report_artifacts(self, job_id: str, markdown: str, report_json: dict[str, Any]) -> None:
        d = self.job_dir(job_id)
        (d / "report.md").write_text(markdown, encoding="utf-8", newline="\n")
        (d / "report.json").write_text(json.dumps(report_json, indent=2, default=str), encoding="utf-8")

    # ---- SSE event log & pub/sub ----

    def _next_seq(self, job_id: str) -> int:
        if job_id not in self._seq:
            ev_path = self.job_dir(job_id) / "events.jsonl"
            if ev_path.exists():
                lines = [ln for ln in ev_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
                self._seq[job_id] = len(lines)
            else:
                self._seq[job_id] = 0
        self._seq[job_id] += 1
        return self._seq[job_id]

    def emit_event(
        self,
        job_id: str,
        ev_type: str,
        message: str,
        *,
        stage: int | None = None,
        level: str = "info",
        data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._io_lock(job_id):
            seq = self._next_seq(job_id)
            ev = {
                "seq": seq,
                "ts": utc_now_iso(),
                "type": ev_type,
                "stage": stage,
                "level": level,
                "message": message,
                "data": data or {},
            }
            ev_path = self.job_dir(job_id) / "events.jsonl"
            ev_path.parent.mkdir(parents=True, exist_ok=True)
            for attempt in range(4):
                try:
                    with ev_path.open("a", encoding="utf-8", newline="\n") as fh:
                        fh.write(json.dumps(ev, default=str) + "\n")
                    break
                except PermissionError:
                    time.sleep(0.02 * (attempt + 1))
        with self._global_lock:
            subs = list(self._subs.get(job_id, []))
        for loop, q in subs:
            try:
                loop.call_soon_threadsafe(q.put_nowait, ev)
            except Exception:
                pass
        return ev

    def read_events(self, job_id: str, since: int = 0) -> list[dict[str, Any]]:
        ev_path = self.job_dir(job_id) / "events.jsonl"
        if not ev_path.exists():
            return []
        raw_text = ""
        for attempt in range(4):
            try:
                raw_text = ev_path.read_text(encoding="utf-8")
                break
            except PermissionError:
                time.sleep(0.03 * (attempt + 1))
        events: list[dict[str, Any]] = []
        for ln in raw_text.splitlines():
            if not ln.strip():
                continue
            try:
                ev = json.loads(ln)
                if ev.get("seq", 0) > since:
                    events.append(ev)
            except json.JSONDecodeError:
                continue
        return events

    def subscribe(self, job_id: str, loop: asyncio.AbstractEventLoop) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        with self._global_lock:
            self._subs.setdefault(job_id, []).append((loop, q))
        return q

    def unsubscribe(self, job_id: str, q: asyncio.Queue) -> None:
        with self._global_lock:
            lst = self._subs.get(job_id)
            if not lst:
                return
            self._subs[job_id] = [(lp, qq) for lp, qq in lst if qq is not q]

    def notify_shutdown(self) -> None:
        """Push None sentinel to all active SSE subscriber queues so streams close cleanly on shutdown."""
        with self._global_lock:
            all_subs = [pair for lst in self._subs.values() for pair in lst]
        for loop, q in all_subs:
            try:
                loop.call_soon_threadsafe(q.put_nowait, None)
            except Exception:
                pass


store = JobStore()
