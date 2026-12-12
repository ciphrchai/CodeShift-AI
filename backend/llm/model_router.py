from __future__ import annotations

import json
import re
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

from google import genai
from google.genai import types as genai_types

from backend.config import (
    estimate_cost_usd,
    get_gemini_api_key,
    get_max_tokens_per_model,
    get_model_chain,
)
from backend.schemas import utc_now_iso


class GeminiNotConfiguredError(RuntimeError):
    """Raised when GEMINI_API_KEY / GOOGLE_API_KEY is missing."""


class AllModelsExhaustedError(RuntimeError):
    """Raised when every model in GEMINI_MODEL_CHAIN has failed, cooled down, or hit budget."""

    def __init__(self, message: str, failures: list[dict[str, Any]]) -> None:
        super().__init__(message)
        self.failures = failures


@dataclass
class ModelHealth:
    model: str
    state: str = "available"  # available | cooldown | exhausted | budget_reached | unavailable
    cooldown_until: float = 0.0
    tokens_used: int = 0
    calls: int = 0
    failures: int = 0
    last_error: str | None = None

    def cooldown_remaining_s(self, now: float | None = None) -> float:
        now = now if now is not None else time.monotonic()
        if self.state == "cooldown" and self.cooldown_until > now:
            return round(self.cooldown_until - now, 1)
        return 0.0

    def effective_state(self, max_tokens: int = 0, now: float | None = None) -> str:
        now = now if now is not None else time.monotonic()
        if self.state == "cooldown" and self.cooldown_until <= now:
            self.state = "available"
            self.cooldown_until = 0.0
        if self.state == "available" and max_tokens > 0 and self.tokens_used >= max_tokens:
            return "budget_reached"
        return self.state

    def to_status_dict(self, max_tokens: int = 0) -> dict[str, Any]:
        now = time.monotonic()
        st = self.effective_state(max_tokens=max_tokens, now=now)
        return {
            "model": self.model,
            "state": st,
            "cooldown_remaining_s": self.cooldown_remaining_s(now),
            "tokens_used": self.tokens_used,
            "calls": self.calls,
            "last_error": self.last_error,
        }


@dataclass
class LLMCallResult:
    call_id: str
    model: str
    text: str
    parsed_json: Any | None
    prompt_tokens: int
    candidates_tokens: int
    total_tokens: int
    latency_ms: int
    cost_usd: float
    timestamp: str
    switch_events: list[dict[str, Any]] = field(default_factory=list)


def _build_http_options(timeout_ms: int) -> genai_types.HttpOptions:
    kwargs: dict[str, Any] = {"timeout": timeout_ms}
    if hasattr(genai_types, "HttpRetryOptions"):
        kwargs["retry_options"] = genai_types.HttpRetryOptions(attempts=1)
    return genai_types.HttpOptions(**kwargs)


def _classify_error(exc: Exception) -> tuple[str, str, bool, float]:
    """
    Classify an exception from google-genai.
    Returns: (reason_code, detail, retry_once_before_switch, cooldown_seconds)
    cooldown_seconds == -1 means session-exhausted (daily quota), -2 means model unavailable.
    """
    msg = str(exc)
    lower = msg.lower()
    status_code = getattr(exc, "code", None) or getattr(exc, "status_code", None)

    if isinstance(exc, TimeoutError) or status_code == 504 or "deadline_exceeded" in lower or "timeout" in lower or "timed out" in lower:
        return ("TIMEOUT", msg[:300], False, 30.0)

    if status_code == 429 or "resource_exhausted" in lower or "429" in lower or "quota" in lower or "rate limit" in lower:
        has_minute_window = any(k in lower for k in ("minute", "rpm", "tpm"))
        is_daily = any(k in lower for k in ("per day", "daily", "rpd", "requests per day")) or (
            "free_tier_requests" in lower and not has_minute_window
        )
        if is_daily:
            return ("QUOTA_EXHAUSTED", msg[:300], False, -1.0)
        return ("RATE_LIMIT", msg[:300], True, 60.0)

    if status_code == 404 or "not found" in lower or "is not found" in lower or "not supported for generatecontent" in lower:
        return ("MODEL_UNAVAILABLE", msg[:300], False, -2.0)

    if status_code in (500, 502, 503) or any(k in lower for k in ("500", "503", "unavailable", "internal error", "overloaded")):
        return ("SERVER_ERROR", msg[:300], False, 30.0)

    if status_code in (401, 403) or "api key" in lower or "permission_denied" in lower:
        return ("AUTH_ERROR", msg[:300], False, -2.0)

    return ("SERVER_ERROR", msg[:300], False, 15.0)


def _extract_json(text: str) -> Any:
    """Parse JSON response robustly, stripping markdown fences if any slipped through."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            return json.loads(cleaned[start : end + 1])
        raise


def _is_max_tokens_truncated(resp: Any) -> bool:
    candidates = getattr(resp, "candidates", None) or []
    for cand in candidates:
        fr = getattr(cand, "finish_reason", None)
        if fr is not None and "MAX_TOKENS" in str(fr).upper():
            return True
    return False


class GeminiModelRouter:
    """
    Centralized Gemini API router with ordered fallback chain, quota/429/503/504/404 auto-switching,
    proactive per-model token budget guards, structured output validation, and live demo simulation.
    """

    def __init__(self, default_chain: list[str] | None = None, max_tokens_per_model: int | None = None) -> None:
        self._lock = threading.RLock()
        self.default_chain: list[str] = default_chain or get_model_chain()
        self.default_max_tokens: int = (
            max_tokens_per_model if max_tokens_per_model is not None else get_max_tokens_per_model()
        )
        self._health: dict[str, ModelHealth] = {}
        self._client: genai.Client | None = None
        self._client_key: str | None = None
        self._sim_fired: set[str] = set()
        for m in self.default_chain:
            self._health[m] = ModelHealth(model=m)

    def _get_client(self) -> genai.Client:
        api_key = get_gemini_api_key()
        if not api_key:
            raise GeminiNotConfiguredError(
                "GEMINI_API_KEY is not set. Add GEMINI_API_KEY to .env or backend/.env and restart."
            )
        with self._lock:
            if self._client is None or self._client_key != api_key:
                self._client = genai.Client(
                    api_key=api_key,
                    http_options=_build_http_options(28_000),
                )
                self._client_key = api_key
            return self._client

    def _ensure_model(self, model: str) -> ModelHealth:
        with self._lock:
            if model not in self._health:
                self._health[model] = ModelHealth(model=model)
            return self._health[model]

    def status(self, chain: list[str] | None = None, max_tokens_per_model: int | None = None) -> dict[str, Any]:
        active_chain = chain or self.default_chain
        cap = self.default_max_tokens if max_tokens_per_model is None else max_tokens_per_model
        with self._lock:
            models = [self._ensure_model(m).to_status_dict(max_tokens=cap) for m in active_chain]
        return {
            "chain": list(active_chain),
            "models": models,
            "max_tokens_per_model": cap,
        }

    def reset_cooldowns(self, chain: list[str] | None = None, force: bool = False) -> None:
        """Clear cooldowns (expired ones by default; active cooldowns too when force=True)."""
        with self._lock:
            targets = chain or list(self._health.keys())
            for m in targets:
                h = self._health.get(m)
                if not h or h.state != "cooldown":
                    continue
                if force or h.cooldown_remaining_s() <= 0:
                    h.state = "available"
                    h.cooldown_until = 0.0

    def generate(
        self,
        *,
        prompt: str,
        system_instruction: str | None = None,
        expect_json: bool = False,
        response_schema: Any | None = None,
        max_output_tokens: int | None = None,
        timeout_ms: int | None = None,
        validator: Callable[[Any], str | None] | None = None,
        thinking_level: str = "low",
        purpose: str = "convert",
        chunk_id: str | None = None,
        job_id: str | None = None,
        chain: list[str] | None = None,
        max_tokens_per_model: int | None = None,
        simulate_429: bool = False,
        on_switch: Callable[[dict[str, Any]], None] | None = None,
        on_call: Callable[[dict[str, Any]], None] | None = None,
    ) -> LLMCallResult:
        """
        Execute a Gemini call through the ordered fallback chain.
        Guarantees every failure, retry, and cross-model switch is logged and surfaced cleanly.
        """
        client = self._get_client()
        active_chain = [m.strip() for m in (chain or self.default_chain) if m.strip()]
        if not active_chain:
            active_chain = list(self.default_chain)
        token_cap = self.default_max_tokens if max_tokens_per_model is None else max_tokens_per_model

        failures: list[dict[str, Any]] = []
        switch_events: list[dict[str, Any]] = []
        sim_key = f"{job_id or 'global'}"

        def record_switch(
            from_model: str,
            to_model: str | None,
            reason: str,
            detail: str,
            simulated: bool = False,
        ) -> None:
            if to_model and from_model == to_model:
                return
            ev = {
                "from_model": from_model,
                "to_model": to_model,
                "reason": reason,
                "detail": detail,
                "timestamp": utc_now_iso(),
                "chunk_id": chunk_id,
                "purpose": purpose,
                "simulated": simulated,
            }
            switch_events.append(ev)
            if on_switch:
                on_switch(ev)

        def record_call_event(
            call_id: str,
            model: str,
            ok: bool,
            error: str | None,
            prompt_tok: int,
            cand_tok: int,
            total_tok: int,
            latency_ms: int,
            cost_usd: float,
            ts: str,
        ) -> None:
            if on_call:
                on_call(
                    {
                        "call_id": call_id,
                        "purpose": purpose,
                        "chunk_id": chunk_id,
                        "model": model,
                        "ok": ok,
                        "error": error,
                        "prompt_tokens": prompt_tok,
                        "candidates_tokens": cand_tok,
                        "total_tokens": total_tok,
                        "latency_ms": latency_ms,
                        "cost_usd": cost_usd,
                        "timestamp": ts,
                    }
                )

        for idx, model in enumerate(active_chain):
            next_model = active_chain[idx + 1] if idx + 1 < len(active_chain) else None
            health = self._ensure_model(model)

            # 1. Check current health / proactive token budget guard
            with self._lock:
                st = health.effective_state(max_tokens=token_cap)
                rem = health.cooldown_remaining_s()
                last_err = health.last_error

            if st == "budget_reached":
                detail = f"Model {model} reached configured token budget ({health.tokens_used}/{token_cap} tokens)."
                failures.append({"model": model, "reason": "TOKEN_BUDGET_REACHED", "detail": detail, "cooldown_remaining_s": 0.0})
                record_switch(model, next_model, "TOKEN_BUDGET_REACHED", detail)
                continue

            if st in ("cooldown", "exhausted", "unavailable"):
                reason_map = {
                    "cooldown": "RATE_LIMIT",
                    "exhausted": "QUOTA_EXHAUSTED",
                    "unavailable": "MODEL_UNAVAILABLE",
                }
                failures.append(
                    {
                        "model": model,
                        "reason": reason_map[st],
                        "detail": last_err or f"Model {model} is currently {st}.",
                        "cooldown_remaining_s": rem,
                    }
                )
                continue

            # 2. Optional hackathon demo simulation: inject ONE synthetic 429 on primary model
            if simulate_429 and idx == 0 and len(active_chain) > 1:
                with self._lock:
                    already_fired = sim_key in self._sim_fired
                    if not already_fired:
                        self._sim_fired.add(sim_key)
                if not already_fired:
                    detail = f"Simulated HTTP 429 RESOURCE_EXHAUSTED on {model} (demo mode). Switching to {next_model}."
                    with self._lock:
                        health.failures += 1
                        health.last_error = detail
                        health.state = "cooldown"
                        health.cooldown_until = time.monotonic() + 25.0
                    failures.append(
                        {"model": model, "reason": "SIMULATED_429", "detail": detail, "cooldown_remaining_s": 25.0}
                    )
                    record_call_event(
                        uuid.uuid4().hex[:8], model, False, detail, 0, 0, 0, 50, 0.0, utc_now_iso()
                    )
                    record_switch(model, next_model, "SIMULATED_429", detail, simulated=True)
                    continue

            # 3. Call Gemini API: 1 bounded retry for transient 429 rate-limit bursts or malformed JSON;
            #    HTTP 404 / 500 / 502 / 503 / 504 / TIMEOUT switch immediately to the next model.
            max_attempts = 2
            for attempt in range(max_attempts):
                call_id = uuid.uuid4().hex[:8]
                t0 = time.perf_counter()
                ts = utc_now_iso()
                try:
                    # Gemini 3+ config: never pass deprecated temperature/top_p/top_k/candidate_count
                    cfg_kwargs: dict[str, Any] = {
                        "thinking_config": genai_types.ThinkingConfig(thinking_level=thinking_level),
                    }
                    if system_instruction:
                        cfg_kwargs["system_instruction"] = system_instruction
                    if expect_json:
                        cfg_kwargs["response_mime_type"] = "application/json"
                    if response_schema is not None:
                        cfg_kwargs["response_schema"] = response_schema
                    if max_output_tokens is not None:
                        cfg_kwargs["max_output_tokens"] = max_output_tokens
                    if timeout_ms is not None:
                        cfg_kwargs["http_options"] = _build_http_options(timeout_ms)

                    config = genai_types.GenerateContentConfig(**cfg_kwargs)
                    resp = client.models.generate_content(
                        model=model,
                        contents=prompt,
                        config=config,
                    )
                    latency_ms = int((time.perf_counter() - t0) * 1000)
                    text = resp.text or ""
                    usage = getattr(resp, "usage_metadata", None)
                    prompt_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
                    cand_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
                    thoughts_tok = int(getattr(usage, "thoughts_token_count", 0) or 0)
                    raw_total = int(getattr(usage, "total_token_count", 0) or 0)
                    effective_out_tok = cand_tok + thoughts_tok
                    total_tok = raw_total if raw_total >= (prompt_tok + effective_out_tok) else (prompt_tok + effective_out_tok)
                    cost = estimate_cost_usd(model, prompt_tok, effective_out_tok)

                    if _is_max_tokens_truncated(resp):
                        err_msg = f"Response truncated (finish_reason=MAX_TOKENS) from {model}."
                        record_call_event(call_id, model, False, err_msg, prompt_tok, effective_out_tok, total_tok, latency_ms, cost, ts)
                        if attempt == 0:
                            time.sleep(1.0)
                            continue
                        failures.append({"model": model, "reason": "INVALID_JSON", "detail": err_msg, "cooldown_remaining_s": 0.0})
                        record_switch(model, next_model, "INVALID_JSON", err_msg)
                        break

                    parsed_json = None
                    if expect_json:
                        parsed_json = _extract_json(text)
                        if validator is not None:
                            val_err = validator(parsed_json)
                            if val_err:
                                err_msg = f"Schema/content validation failed on {model}: {val_err}"
                                record_call_event(call_id, model, False, err_msg, prompt_tok, effective_out_tok, total_tok, latency_ms, cost, ts)
                                if attempt == 0:
                                    time.sleep(1.0)
                                    continue
                                failures.append({"model": model, "reason": "INVALID_JSON", "detail": err_msg, "cooldown_remaining_s": 0.0})
                                record_switch(model, next_model, "INVALID_JSON", err_msg)
                                break

                    with self._lock:
                        health.calls += 1
                        health.tokens_used += total_tok
                        health.last_error = None

                    record_call_event(call_id, model, True, None, prompt_tok, effective_out_tok, total_tok, latency_ms, cost, ts)
                    return LLMCallResult(
                        call_id=call_id,
                        model=model,
                        text=text,
                        parsed_json=parsed_json,
                        prompt_tokens=prompt_tok,
                        candidates_tokens=effective_out_tok,
                        total_tokens=total_tok,
                        latency_ms=latency_ms,
                        cost_usd=cost,
                        timestamp=ts,
                        switch_events=switch_events,
                    )

                except json.JSONDecodeError as je:
                    latency_ms = int((time.perf_counter() - t0) * 1000)
                    err_msg = f"Invalid JSON output from {model}: {je}"
                    record_call_event(call_id, model, False, err_msg, 0, 0, 0, latency_ms, 0.0, ts)
                    if attempt == 0:
                        time.sleep(1.0)
                        continue
                    failures.append({"model": model, "reason": "INVALID_JSON", "detail": err_msg, "cooldown_remaining_s": 0.0})
                    record_switch(model, next_model, "INVALID_JSON", err_msg)
                    break

                except Exception as exc:
                    latency_ms = int((time.perf_counter() - t0) * 1000)
                    reason, detail, can_retry, cooldown_s = _classify_error(exc)
                    exact_exc = f"{type(exc).__name__}: {exc}"
                    print(
                        f"[GeminiModelRouter] {model} failed ({reason}, attempt {attempt + 1}/{max_attempts}): {exact_exc}",
                        file=sys.stderr,
                        flush=True,
                    )
                    record_call_event(call_id, model, False, f"{reason}: {exact_exc[:400]}", 0, 0, 0, latency_ms, 0.0, ts)

                    if can_retry and attempt == 0:
                        # 1 short bounded retry (2s) on transient 429 burst before switching
                        time.sleep(2.0)
                        continue

                    with self._lock:
                        health.failures += 1
                        health.last_error = exact_exc[:400]
                        if cooldown_s == -1.0:
                            health.state = "exhausted"
                            health.cooldown_until = 0.0
                        elif cooldown_s == -2.0:
                            health.state = "unavailable"
                            health.cooldown_until = 0.0
                        elif cooldown_s > 0:
                            health.state = "cooldown"
                            health.cooldown_until = time.monotonic() + cooldown_s

                    rem_s = cooldown_s if cooldown_s > 0 else 0.0
                    failures.append(
                        {"model": model, "reason": reason, "detail": exact_exc[:500], "cooldown_remaining_s": rem_s}
                    )
                    print(
                        f"[GeminiModelRouter] Switching {model} -> {next_model or 'NONE'} ({reason})",
                        file=sys.stderr,
                        flush=True,
                    )
                    record_switch(model, next_model, reason, exact_exc[:400])
                    break

        summary_lines = "; ".join(f"{f['model']} [{f['reason']}]: {f['detail']}" for f in failures)
        full_err_msg = (
            f"All {len(active_chain)} models in GEMINI_MODEL_CHAIN failed or are exhausted. "
            f"Exceptions: {summary_lines}"
        )
        print(f"[GeminiModelRouter] ALL_MODELS_EXHAUSTED: {full_err_msg}", file=sys.stderr, flush=True)
        raise AllModelsExhaustedError(full_err_msg, failures=failures)


# Singleton process-wide router
router = GeminiModelRouter()
