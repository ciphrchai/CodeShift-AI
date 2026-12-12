from __future__ import annotations

from typing import Any

WRAPPER_KEYS = ("result", "response", "output", "data", "payload")

MODERNIZED_CODE_KEYS: tuple[str, ...] = (
    "modernized_code",
    "code",
    "converted_code",
    "source_code",
    "output_code",
    "python_code",
    "typescript_code",
    "refactored_code",
    "updated_code",
    "modern_code",
)

UNIT_TESTS_KEYS: tuple[str, ...] = (
    "unit_tests",
    "tests",
    "test_code",
    "pytest_code",
)


def normalize_llm_dict(parsed: Any) -> dict[str, Any]:
    """
    Unwrap single-element lists ([{...}]) and single-key nested dict wrappers
    ({"result": ...}, {"response": ...}, {"output": ...}, {"data": ...})
    so downstream code always receives the inner payload dict.
    """
    cur = parsed
    for _ in range(5):
        if isinstance(cur, list) and len(cur) == 1:
            cur = cur[0]
            continue
        if isinstance(cur, dict) and len(cur) == 1:
            only_key = next(iter(cur.keys()))
            only_val = cur[only_key]
            if str(only_key).lower() in WRAPPER_KEYS and isinstance(only_val, (dict, list)):
                cur = only_val
                continue
        break
    return cur if isinstance(cur, dict) else {}


def _strip_fences(txt: str) -> str:
    cleaned = txt.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if len(lines) >= 2 and lines[-1].strip() == "```":
            return "\n".join(lines[1:-1]).strip()
    return cleaned


def extract_code_field(parsed: Any, keys: tuple[str, ...] = MODERNIZED_CODE_KEYS) -> str:
    """
    Defensively extract a non-empty code string from an LLM JSON payload,
    handling single-element lists, single-key nested dict wrappers, synonym keys,
    and accidental markdown code fences.
    """
    obj = normalize_llm_dict(parsed)
    for k in keys:
        val = obj.get(k)
        if isinstance(val, str) and val.strip():
            return _strip_fences(val)
    return ""
