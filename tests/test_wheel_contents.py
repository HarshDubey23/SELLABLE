"""The wheel ships only the apps/api modules that mcp_server imports (see setup.py).

If the server starts importing another apps module, add it to SHIPPED_APPS_MODULES,
or the installed package fails with ModuleNotFoundError.
"""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _shipped() -> set[str]:
    # Read the set from setup.py without importing it, so setuptools need not be installed.
    for node in ast.parse((ROOT / "setup.py").read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and node.targets[0].id == "SHIPPED_APPS_MODULES":
            return set(ast.literal_eval(node.value))
    raise AssertionError("SHIPPED_APPS_MODULES not found in setup.py")


def _file(name: str) -> Path | None:
    p = ROOT.joinpath(*name.split("."))
    if (p / "__init__.py").is_file():
        return p / "__init__.py"
    return p.with_suffix(".py") if p.with_suffix(".py").is_file() else None


def _apps_imports(path: Path) -> set[str]:
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        names = []
        if isinstance(node, ast.ImportFrom) and node.module:
            base = node.module
            if node.level:
                parts = list(path.relative_to(ROOT).parent.parts)
                base = ".".join(parts[: len(parts) - node.level + 1] + [node.module])
            names = [base] + [f"{base}.{a.name}" for a in node.names]
        elif isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        found |= {n for n in names if n == "apps" or n.startswith("apps.")}
    return found


def _needed() -> set[str]:
    todo = set()
    for f in (ROOT / "mcp_server").rglob("*.py"):
        todo |= _apps_imports(f)
    seen: set[str] = set()
    while todo:
        name = todo.pop()
        path = _file(name)
        if path is None or name in seen:
            continue
        seen.add(name)
        todo |= _apps_imports(path)
        parts = name.split(".")
        todo |= {".".join(parts[:i]) for i in range(1, len(parts))}
    return {n + ".__init__" if _file(n).name == "__init__.py" else n for n in seen}


def test_wheel_ships_every_apps_module_the_server_imports_and_no_others():
    assert _shipped() == _needed()
