from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

import networkx as nx

from backend.config import TARGET_BY_ID

# Optional tree-sitter support with safe fallback
try:
    import tree_sitter
    import tree_sitter_javascript as ts_js
    import tree_sitter_python as ts_py

    _TS_AVAILABLE = True
except Exception:
    _TS_AVAILABLE = False


EXT_TO_LANG = {
    ".py": "python",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".java": "java",
    ".cob": "cobol",
    ".cbl": "cobol",
}


def detect_language(path: str) -> str:
    return EXT_TO_LANG.get(Path(path).suffix.lower(), "unknown")


def module_name_from_path(path: str) -> str:
    return Path(path).stem


# ---------------- Python Analysis ----------------

def _analyze_python_ast(path: str, content: str) -> dict[str, Any]:
    tree = ast.parse(content, filename=path)
    imports: list[str] = []
    symbols: list[dict[str, Any]] = []
    is_entrypoint = False

    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imports.append(node.module.split(".")[0])
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            calls = _extract_py_calls(node)
            symbols.append(
                {
                    "name": node.name,
                    "kind": "function",
                    "start_line": node.lineno,
                    "end_line": getattr(node, "end_lineno", node.lineno),
                    "calls": sorted(calls),
                }
            )
            if node.name == "main":
                is_entrypoint = True
        elif isinstance(node, ast.ClassDef):
            calls = _extract_py_calls(node)
            symbols.append(
                {
                    "name": node.name,
                    "kind": "class",
                    "start_line": node.lineno,
                    "end_line": getattr(node, "end_lineno", node.lineno),
                    "calls": sorted(calls),
                }
            )
        elif isinstance(node, ast.If):
            # Detect if __name__ == "__main__":
            try:
                src = ast.unparse(node.test)
                if "__name__" in src and "__main__" in src:
                    is_entrypoint = True
            except Exception:
                pass

    return {
        "module": module_name_from_path(path),
        "path": path,
        "language": "python",
        "parser": "ast",
        "is_entrypoint": is_entrypoint,
        "lines": len(content.splitlines()),
        "imports": sorted(set(imports)),
        "local_imports": [],
        "symbols": symbols,
    }


def _extract_py_calls(node: ast.AST) -> set[str]:
    calls: set[str] = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call):
            if isinstance(sub.func, ast.Name):
                calls.add(sub.func.id)
            elif isinstance(sub.func, ast.Attribute):
                if isinstance(sub.func.value, ast.Name):
                    calls.add(f"{sub.func.value.id}.{sub.func.attr}")
                else:
                    calls.add(sub.func.attr)
    return calls


# ---------------- JS / Tree-Sitter + Regex Analysis ----------------

def _analyze_js_treesitter(path: str, content: str) -> dict[str, Any]:
    lang = tree_sitter.Language(ts_js.language())
    parser = tree_sitter.Parser(lang)
    src_bytes = content.encode("utf-8", errors="replace")
    tree = parser.parse(src_bytes)

    imports: list[str] = []
    symbols: list[dict[str, Any]] = []
    is_entrypoint = "process.argv" in content or "process.exitCode" in content

    # Extract require(...) and import ... from '...'
    for m in re.finditer(r"""require\(\s*['"]([^'"]+)['"]\s*\)""", content):
        imports.append(Path(m.group(1)).stem)
    for m in re.finditer(r"""import\s+.*?\s+from\s+['"]([^'"]+)['"]""", content):
        imports.append(Path(m.group(1)).stem)

    def walk(node) -> None:
        if node.type == "function_declaration":
            name_node = node.child_by_field_name("name")
            if name_node:
                nm = src_bytes[name_node.start_byte : name_node.end_byte].decode("utf-8", errors="replace")
                symbols.append(
                    {
                        "name": nm,
                        "kind": "function",
                        "start_line": node.start_point[0] + 1,
                        "end_line": node.end_point[0] + 1,
                        "calls": _regex_calls(src_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace")),
                    }
                )
                if nm == "main":
                    nonlocal is_entrypoint
                    is_entrypoint = True
        elif node.type == "expression_statement":
            txt = src_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace")
            m = re.match(r"(\w+)\.prototype\.(\w+)\s*=\s*function", txt.strip())
            if m:
                symbols.append(
                    {
                        "name": f"{m.group(1)}.{m.group(2)}",
                        "kind": "method",
                        "start_line": node.start_point[0] + 1,
                        "end_line": node.end_point[0] + 1,
                        "calls": _regex_calls(txt),
                    }
                )
        elif node.type == "class_declaration":
            name_node = node.child_by_field_name("name")
            if name_node:
                nm = src_bytes[name_node.start_byte : name_node.end_byte].decode("utf-8", errors="replace")
                symbols.append(
                    {
                        "name": nm,
                        "kind": "class",
                        "start_line": node.start_point[0] + 1,
                        "end_line": node.end_point[0] + 1,
                        "calls": [],
                    }
                )
        for ch in node.children:
            walk(ch)

    walk(tree.root_node)
    return {
        "module": module_name_from_path(path),
        "path": path,
        "language": "javascript",
        "parser": "tree-sitter",
        "is_entrypoint": is_entrypoint,
        "lines": len(content.splitlines()),
        "imports": sorted(set(imports)),
        "local_imports": [],
        "symbols": symbols,
    }


def _regex_calls(code: str) -> list[str]:
    found = set(re.findall(r"\b([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)?)\s*\(", code))
    return sorted(found - {"if", "for", "while", "switch", "function", "return", "catch"})


def _analyze_regex_fallback(path: str, content: str, language: str) -> dict[str, Any]:
    lines = content.splitlines()
    imports: list[str] = []
    symbols: list[dict[str, Any]] = []
    is_entrypoint = False

    if language == "python":
        for ln in lines:
            m = re.match(r"^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.,\s]+))", ln)
            if m:
                raw = m.group(1) or m.group(2)
                for part in raw.split(","):
                    tok = part.strip().split(" ")[0].split(".")[0]
                    if tok:
                        imports.append(tok)
        for idx, ln in enumerate(lines, 1):
            m = re.match(r"^\s*(def|class)\s+(\w+)", ln)
            if m:
                symbols.append({"name": m.group(2), "kind": "class" if m.group(1) == "class" else "function", "start_line": idx, "end_line": idx, "calls": []})
        if "__main__" in content:
            is_entrypoint = True
    elif language in ("javascript", "typescript"):
        for m in re.finditer(r"""require\(\s*['"]([^'"]+)['"]\s*\)""", content):
            imports.append(Path(m.group(1)).stem)
        for m in re.finditer(r"""import\s+.*?\s+from\s+['"]([^'"]+)['"]""", content):
            imports.append(Path(m.group(1)).stem)
        for idx, ln in enumerate(lines, 1):
            m = re.match(r"^\s*(?:export\s+)?function\s+(\w+)", ln)
            if m:
                symbols.append({"name": m.group(1), "kind": "function", "start_line": idx, "end_line": idx, "calls": []})
            m2 = re.match(r"^\s*(\w+)\.prototype\.(\w+)\s*=", ln)
            if m2:
                symbols.append({"name": f"{m2.group(1)}.{m2.group(2)}", "kind": "method", "start_line": idx, "end_line": idx, "calls": []})
        is_entrypoint = "process.argv" in content or "function main" in content
    elif language == "java":
        for m in re.finditer(r"^\s*import\s+([\w.]+);", content, re.MULTILINE):
            imports.append(m.group(1).split(".")[-1])
        for idx, ln in enumerate(lines, 1):
            m = re.search(r"\bclass\s+(\w+)", ln)
            if m:
                symbols.append({"name": m.group(1), "kind": "class", "start_line": idx, "end_line": idx, "calls": []})
        is_entrypoint = "public static void main" in content
    elif language == "cobol":
        for m in re.finditer(r"\b(?:CALL|COPY)\s+['\"]?([A-Za-z0-9_-]+)['\"]?", content, re.IGNORECASE):
            imports.append(m.group(1).lower())
        for idx, ln in enumerate(lines, 1):
            m = re.match(r"^\s{0,11}([A-Z0-9][A-Z0-9-]+)\.\s*$", ln)
            if m and m.group(1) not in ("IDENTIFICATION", "ENVIRONMENT", "DATA", "PROCEDURE"):
                symbols.append({"name": m.group(1), "kind": "paragraph", "start_line": idx, "end_line": idx, "calls": []})
        is_entrypoint = "PROCEDURE DIVISION" in content.upper()

    return {
        "module": module_name_from_path(path),
        "path": path,
        "language": language,
        "parser": "regex",
        "is_entrypoint": is_entrypoint,
        "lines": len(lines),
        "imports": sorted(set(imports)),
        "local_imports": [],
        "symbols": symbols,
    }


def analyze_files(files: list[dict[str, Any]], manifest: dict[str, Any] | None = None) -> dict[str, Any]:
    """Stage 02: Static analysis across all code files."""
    modules: list[dict[str, Any]] = []
    code_files = [f for f in files if f.get("kind") == "code"]
    manifest_ep = (manifest or {}).get("entrypoint")

    for f in code_files:
        path = f["path"]
        content = f["content"]
        lang = f.get("language") or detect_language(path)

        mod: dict[str, Any]
        if lang == "python":
            try:
                mod = _analyze_python_ast(path, content)
            except SyntaxError:
                mod = _analyze_regex_fallback(path, content, "python")
        elif lang == "javascript" and _TS_AVAILABLE:
            try:
                mod = _analyze_js_treesitter(path, content)
            except Exception:
                mod = _analyze_regex_fallback(path, content, "javascript")
        else:
            mod = _analyze_regex_fallback(path, content, lang)

        if manifest_ep and Path(path).name == Path(manifest_ep).name:
            mod["is_entrypoint"] = True
        modules.append(mod)

    # Resolve local_imports among the project's own modules
    known_mods = {m["module"]: m for m in modules}
    known_lower = {m["module"].lower(): m["module"] for m in modules}

    for m in modules:
        local: list[str] = []
        for imp in m["imports"]:
            if imp in known_mods and imp != m["module"]:
                local.append(imp)
            elif imp.lower() in known_lower and known_lower[imp.lower()] != m["module"]:
                local.append(known_lower[imp.lower()])
        m["local_imports"] = sorted(set(local))

    return {"modules": modules}


# ---------------- Stage 03: Dependency Mapping ----------------

def build_dependency_graph(analysis: dict[str, Any]) -> dict[str, Any]:
    """
    Build networkx.DiGraph where edge (dep -> dependent) means 'dep is used by dependent'.
    Topological sort therefore yields leaf utilities FIRST and entrypoints LAST.
    """
    modules = analysis["modules"]
    g = nx.DiGraph()
    mod_by_name = {m["module"]: m for m in modules}

    for m in modules:
        g.add_node(m["module"], path=m["path"], is_entrypoint=m["is_entrypoint"], symbols=len(m["symbols"]))

    symbol_edges: list[dict[str, str]] = []
    for m in modules:
        dependent = m["module"]
        for dep in m["local_imports"]:
            if dep in mod_by_name:
                # Find which symbols in `dep` are referenced in `dependent`
                used_syms: list[str] = []
                for sym in m["symbols"]:
                    for c in sym.get("calls", []):
                        if c.startswith(f"{dep}."):
                            target_sym = c.split(".", 1)[1]
                            used_syms.append(target_sym)
                            symbol_edges.append({"source": f"{dependent}.{sym['name']}", "target": f"{dep}.{target_sym}"})
                g.add_edge(dep, dependent, kind="import", symbols=sorted(set(used_syms)))

    # Detect and cleanly break any cycles
    cycles_broken: list[dict[str, str]] = []
    while not nx.is_directed_acyclic_graph(g):
        cycle = nx.find_cycle(g, orientation="original")
        # Break the last edge in the cycle
        u, v, _ = cycle[-1]
        g.remove_edge(u, v)
        cycles_broken.append({"source": u, "target": v})

    # Deterministic topological order (leaf utilities first, entrypoints last)
    topo_order = list(
        nx.lexicographical_topological_sort(
            g,
            key=lambda n: (1 if mod_by_name[n]["is_entrypoint"] else 0, n),
        )
    )

    nodes: list[dict[str, Any]] = []
    for idx, mod_name in enumerate(topo_order, 1):
        m = mod_by_name[mod_name]
        nodes.append(
            {
                "id": mod_name,
                "label": m["path"],
                "order": idx,
                "chunk_id": f"CHK-{idx:02d}",
                "is_entrypoint": m["is_entrypoint"],
                "symbols": len(m["symbols"]),
            }
        )

    edges: list[dict[str, Any]] = []
    for u, v, data in g.edges(data=True):
        edges.append(
            {
                "source": u,
                "target": v,
                "kind": data.get("kind", "import"),
                "symbols": data.get("symbols", []),
            }
        )

    return {
        "nodes": nodes,
        "edges": edges,
        "topological_order": topo_order,
        "cycles_broken": cycles_broken,
        "symbol_edges": symbol_edges,
    }


# ---------------- Stage 04: Dependency-Ordered Chunking ----------------

def _assess_static_risk(content: str, path: str) -> tuple[str, list[str]]:
    """Static heuristic risk classification before LLM conversion."""
    reasons: list[str] = []
    category = "low"
    lower = content.lower()

    # High-security indicators
    if any(k in lower for k in ("hashlib.md5", "md5(", "sha1(", "master_password", "password ==", "pw ==")):
        reasons.append("Weak hashing (MD5/SHA1) or hardcoded credential / non-constant-time password check")
        category = "high-security"
    if re.search(r"SELECT\s+\*\s+FROM\s+['\"]\s*\+", content, re.IGNORECASE):
        reasons.append("String-concatenated SQL query construction (injection risk)")
        if category != "high-security":
            category = "high-security"
    if "auth" in path.lower() and category != "high-security":
        reasons.append("Authentication / authorization module requires security sign-off")
        category = "high-security"

    # Ambiguous-logic indicators
    if re.search(r"except\s*:", content):
        reasons.append("Bare `except:` swallows errors silently")
        if category == "low":
            category = "ambiguous-logic"
    if "parseint(" in lower and not re.search(r"parseint\([^,]+,\s*10\)", lower):
        reasons.append("Radix-less parseInt() may coerce malformed strings unexpectedly")
        if category == "low":
            category = "ambiguous-logic"
    if "nobody remembers why" in lower or "override" in lower:
        reasons.append("Undocumented legacy business rule or override branch")
        if category == "low":
            category = "ambiguous-logic"

    # Medium risk indicators (float money, legacy dates, implicit encoding)
    if any(k in lower for k in ("float(", "round(", "math.round")):
        reasons.append("Floating-point monetary calculation (potential Decimal rounding delta)")
        if category == "low":
            category = "medium"
    if "ddmmyyyy" in lower or "open(" in lower and "encoding=" not in lower:
        reasons.append("Legacy date format (DDMMYYYY) or implicit platform file encoding")
        if category == "low":
            category = "medium"

    return category, reasons


def build_chunks(
    files: list[dict[str, Any]],
    analysis: dict[str, Any],
    graph: dict[str, Any],
    target: str,
) -> list[dict[str, Any]]:
    """Stage 04: Create topologically ordered migration chunks with metadata & risk tags."""
    file_by_path = {f["path"]: f for f in files}
    mod_by_name = {m["module"]: m for m in analysis["modules"]}
    chunk_id_by_mod = {n["id"]: n["chunk_id"] for n in graph["nodes"]}
    target_ext = TARGET_BY_ID.get(target, {}).get("extension", ".py")

    chunks: list[dict[str, Any]] = []
    for order, mod_name in enumerate(graph["topological_order"], 1):
        mod = mod_by_name[mod_name]
        f = file_by_path[mod["path"]]
        content = f["content"]
        lines = content.splitlines()
        chunk_id = chunk_id_by_mod[mod_name]

        dep_mods = [e["source"] for e in graph["edges"] if e["target"] == mod_name]
        dep_chunk_ids = [chunk_id_by_mod[d] for d in dep_mods if d in chunk_id_by_mod]

        risk_cat, risk_reasons = _assess_static_risk(content, mod["path"])
        target_file = f"{mod_name}{target_ext}"

        chunks.append(
            {
                "id": chunk_id,
                "order": order,
                "module": mod_name,
                "source_file": mod["path"],
                "target_file": target_file,
                "start_line": 1,
                "end_line": max(1, len(lines)),
                "symbols": [
                    {
                        "name": s["name"],
                        "kind": s["kind"],
                        "start_line": s["start_line"],
                        "end_line": s["end_line"],
                    }
                    for s in mod["symbols"]
                ],
                "depends_on": dep_chunk_ids,
                "depends_on_modules": dep_mods,
                "risk_category": risk_cat,
                "risk_reasons": risk_reasons,
                "status": "pending",
                "legacy_code": content,
                "original_code": content,
                "modernized_code": None,
                "unit_tests": None,
                "exported_signatures": [],
                "source_line_mapping": [],
                "rationale": "",
                "confidence_score": None,
                "risk_flags": [],
                "model_used": None,
                "attempts": [],
                "sandbox": None,
                "needs_human_review_reasons": [],
                "review": {
                    "decision": None,
                    "note": "",
                    "decided_at": None,
                    "edited": False,
                },
            }
        )
    return chunks
