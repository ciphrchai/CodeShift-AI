from __future__ import annotations

import json
from typing import Any

from backend.config import TARGET_BY_ID


def _numbered_source(code: str) -> str:
    return "\n".join(f"{i:4d} | {ln}" for i, ln in enumerate(code.splitlines(), 1))


CONVERT_SYSTEM_INSTRUCTION = """You are CodeShift AI, a senior legacy-code modernization engineer.
You convert ONE legacy module at a time in dependency order into clean, idiomatic, verifiable modern code.

CRITICAL RULES:
1. Preserve exact observable CLI / API behavior, JSON schemas, field names, exit codes, and edge-case semantics so the modernized module achieves maximum output parity with the legacy system.
2. When modernizing Python to Python 3.12:
   - Use full type annotations (`from __future__ import annotations`), `dataclasses` where helpful, `pathlib.Path`, explicit `encoding="utf-8"` (or `"latin-1"` where legacy binary/hash compatibility requires it), and `Decimal` with `ROUND_HALF_UP` for monetary arithmetic (converting to `float` only at final JSON serialization if legacy outputs JSON floats).
   - Keep function names, parameter lists, and return value shapes compatible with downstream callers (or match the verified dependency signatures provided).
   - NEVER silently swallow security flaws: if the legacy module has weak MD5 hashing, hardcoded master passwords, or SQL string concatenation, you MUST emit explicit `risk_flags` with `category: "security"` and `severity: "high"` explaining the issue and any compatibility trade-off. If maintaining legacy `users.dat` MD5 compatibility for parity, use `hmac.compare_digest` and explicitly flag MD5 + any override password for human security review.
   - Replace bare `except:` with explicit exception types and log/flag ambiguous behavior.
   - Do NOT use `subprocess`, `os.system`, `eval`, or `exec`.
3. Write thorough, self-contained, deterministic `unit_tests` (pytest for Python 3.12; `node:test` + `node:assert/strict` for TypeScript) that test normal cases, edge cases, and error paths using `tmp_path` / temporary files so tests NEVER depend on external state.
4. Always return STRICT valid JSON matching the requested schema. No markdown fences outside JSON."""


def build_chunk_convert_prompt(
    *,
    chunk: dict[str, Any],
    target: str,
    dep_signatures: dict[str, list[str]],
    dep_snippets: dict[str, str],
    is_entrypoint: bool,
    manifest: dict[str, Any] | None,
) -> str:
    target_info = TARGET_BY_ID.get(target, {"label": target, "description": ""})
    deps_block = "None (this is a leaf utility module)."
    if dep_signatures:
        parts = []
        for mod, sigs in dep_signatures.items():
            sig_lines = "\n".join(f"  - {s}" for s in sigs) if sigs else "  (see module code)"
            parts.append(f"Module `{mod}` verified exported signatures:\n{sig_lines}")
            if mod in dep_snippets:
                # Include compact public interface / constants so callers use exact names & types
                parts.append(f"Module `{mod}` modernized code (verified):\n```\n{dep_snippets[mod]}\n```")
        deps_block = "\n\n".join(parts)

    ep_note = ""
    if is_entrypoint:
        run_args = (manifest or {}).get("run_args", [])
        ep_note = (
            f"\nENTRYPOINT REQUIREMENT: This module is the CLI entrypoint (`{chunk['target_file']}`). "
            f"It MUST be directly runnable via CLI (e.g. `python {chunk['target_file']} {' '.join(run_args)}`) "
            f"and preserve exact CLI flags, exit codes, and stdout JSON/CSV format."
        )

    return f"""Modernize chunk `{chunk['id']}` (`{chunk['source_file']}` -> `{chunk['target_file']}`).
Target stack: {target_info['label']} — {target_info['description']}
Static risk hints: {json.dumps(chunk.get('risk_reasons', []))}
{ep_note}

=== ALREADY-VERIFIED DEPENDENCIES ===
{deps_block}

=== LEGACY SOURCE CODE (`{chunk['source_file']}`, lines {chunk['start_line']}-{chunk['end_line']}) ===
{_numbered_source(chunk['legacy_code'])}

=== REQUIRED JSON OUTPUT SCHEMA ===
Return a single JSON object with these exact keys:
{{
  "modernized_code": "<complete runnable source code for {chunk['target_file']}>",
  "exported_signatures": ["<function/class signature 1>", "..."],
  "unit_tests": "<complete self-contained pytest (or node:test) file importing `{chunk['module']}`>",
  "source_line_mapping": [
    {{
      "generated_symbol": "<function or class name in modernized_code>",
      "source_file": "{chunk['source_file']}",
      "start_line": 1,
      "end_line": 10,
      "note": "<brief description of modernization change>"
    }}
  ],
  "rationale": "<concise engineering rationale explaining modernization improvements and parity preservation>",
  "confidence_score": 85,
  "risk_flags": [
    {{
      "category": "rounding|date|security|ambiguous|encoding|error-handling|other",
      "severity": "low|medium|high",
      "description": "<specific risk requiring human attention>"
    }}
  ]
}}"""


def build_chunk_repair_prompt(
    *,
    chunk: dict[str, Any],
    target: str,
    dep_signatures: dict[str, list[str]],
    previous_code: str,
    previous_tests: str,
    sandbox_result: dict[str, Any],
    attempt_number: int,
) -> str:
    deps_block = "\n".join(
        f"- `{m}`: {', '.join(sigs)}" for m, sigs in dep_signatures.items()
    ) or "None"

    return f"""TARGETED REPAIR (Attempt {attempt_number}) for chunk `{chunk['id']}` (`{chunk['target_file']}`).
ONLY fix this failing chunk so it compiles and passes its unit tests while preserving exact legacy behavior.

Verified dependency signatures:
{deps_block}

=== LEGACY SOURCE (`{chunk['source_file']}`) ===
{_numbered_source(chunk['legacy_code'])}

=== PREVIOUS MODERNIZED CODE (FAILED SANDBOX) ===
{previous_code}

=== PREVIOUS UNIT TESTS ===
{previous_tests}

=== EXACT SANDBOX FAILURE OUTPUT ===
Command: {sandbox_result.get('command')}
Exit code: {sandbox_result.get('exit_code')} (timed_out={sandbox_result.get('timed_out')})
STDOUT:
{sandbox_result.get('stdout', '')}
STDERR:
{sandbox_result.get('stderr', '')}

Return a single valid JSON object with the exact same keys:
{{
  "modernized_code": "<fixed complete source code>",
  "exported_signatures": ["..."],
  "unit_tests": "<fixed complete unit tests>",
  "source_line_mapping": [...],
  "rationale": "<what caused the failure and how this repair fixes it>",
  "confidence_score": 80,
  "risk_flags": [...]
}}"""


def build_naive_baseline_prompt(
    *,
    code_files: list[dict[str, Any]],
    target: str,
    manifest: dict[str, Any] | None,
) -> str:
    """
    Fair Naive Baseline prompt: sends the entire legacy repository in a single Gemini call
    without AST dependency ordering, without per-chunk isolation, and without a sandbox repair loop.
    """
    target_info = TARGET_BY_ID.get(target, {"label": target, "description": ""})
    target_ext = target_info.get("extension", ".py")
    files_blob = []
    for f in code_files:
        files_blob.append(f"--- FILE: {f['path']} ---\n{f['content']}\n")
    ep = (manifest or {}).get("entrypoint", "")
    return f"""Modernize all of the following legacy repository files into {target_info['label']} ({target_info['description']}).
Preserve CLI behavior and output format. Target file extension is `{target_ext}` (entrypoint: `{ep}`).

{''.join(files_blob)}

Return a single JSON object mapping each modernized filename (e.g. "db_util{target_ext}") to its full source code string:
{{
  "files": {{
    "<filename>": "<full modernized source code>"
  }}
}}"""
