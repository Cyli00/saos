from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "src" / "saos"

BASE = {"protocol", "config", "budget", "lensdata", "geometry", "prescription", "lens_files", "glasscat", "library", "ctx", "ctx.rows"}
MEASURE = {"kit", "fast", "search", "micro", "metrics"}
TOP = 9


def layer(module: str) -> int:
    if module in BASE:
        return 0
    if module == "backend" or module.startswith("backend."):
        return 1
    if module in MEASURE or module.startswith("ctx."):
        return 2
    return TOP


def modules() -> dict[str, Path]:
    out = {}
    for path in ROOT.rglob("*.py"):
        parts = list(path.relative_to(ROOT).with_suffix("").parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        out[".".join(parts)] = path
    return out


def _absolute(path: Path, node: ast.ImportFrom) -> str | None:
    if node.level == 0:
        module = node.module or ""
        return None if module != "saos" and not module.startswith("saos.") else module[len("saos."):]
    package = list(path.relative_to(ROOT).with_suffix("").parts)[:-1]
    if node.level > 1:
        package = package[:-(node.level - 1)]
    return ".".join(package + ([node.module] if node.module else []))


def imports(path: Path, known: dict[str, Path]):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        base = _absolute(path, node) if isinstance(node, ast.ImportFrom) else None
        if base is not None:
            for alias in node.names:
                name = f"{base}.{alias.name}" if base else alias.name
                yield node.lineno, name if name in known else base
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("saos."):
                    yield node.lineno, alias.name[len("saos."):]


def test_lower_layers_never_import_higher_ones():
    known = modules()
    found = [f"{m} (L{layer(m)}) imports {t} (L{layer(t)}) at {path.name}:{line}"
             for m, path in sorted(known.items()) if layer(m) < TOP
             for line, t in imports(path, known) if t and layer(t) > layer(m)]
    assert not found, "\n".join(found)


def test_every_named_lower_module_exists():
    known = modules()
    assert (BASE | MEASURE) <= set(known), sorted((BASE | MEASURE) - set(known))


def test_lower_layers_form_no_import_cycle():
    known = modules()
    low = sorted(m for m in known if layer(m) < TOP)
    graph = {m: sorted({t for _, t in imports(known[m], known) if t in known and layer(t) < TOP and t != m}) for m in low}
    index: dict[str, int] = {}
    lowest: dict[str, int] = {}
    stack: list[str] = []
    components = []

    def connect(node):
        index[node] = lowest[node] = len(index)
        stack.append(node)
        for nxt in graph[node]:
            if nxt not in index:
                connect(nxt)
                lowest[node] = min(lowest[node], lowest[nxt])
            elif nxt in stack:
                lowest[node] = min(lowest[node], index[nxt])
        if lowest[node] == index[node]:
            component = []
            while True:
                member = stack.pop()
                component.append(member)
                if member == node:
                    break
            components.append(sorted(component))

    for node in low:
        if node not in index:
            connect(node)
    crossing = [c for c in components if len({m.split(".")[0] for m in c}) > 1]
    assert not crossing, "; ".join(" ↔ ".join(c) for c in crossing)
