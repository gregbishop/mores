"""hard constraint: nothing in the tick loop may call a model, or the network."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

# render.py is not tick code, but both scratch rendering and life-vault export
# are pure reading surfaces and hold to the same bar: no model, network, or
# flavor import.
TICK_MODULES = ["engine.py", "traits.py", "stats.py", "state.py", "config.py", "render.py"]
BANNED_IMPORTS = {
    "anthropic",
    "openai",
    "httpx",
    "requests",
    "urllib",
    "urllib3",
    "socket",
    "http",
    "aiohttp",
    "mores.flavor",
    "flavor",
    "mores.providers",
    "providers",
}


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text())
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(alias.name.split(".")[0])
                found.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                found.add(node.module.split(".")[0])
                found.add(node.module)
            found.update(alias.name.split(".")[0] for alias in node.names)
    return found


def _model_boundary_importers(root: Path) -> list[str]:
    boundary = {"flavor", "providers", "mores.flavor", "mores.providers"}
    return sorted(
        path.name for path in root.glob("*.py") if _imports(path) & boundary
    )


def test_relative_provider_import_is_detected_and_banned(tmp_path):
    module = tmp_path / "boundary.py"
    module.write_text("from . import providers\n")

    assert "providers" in _imports(module)
    assert "providers" in BANNED_IMPORTS


def test_absolute_provider_import_is_detected_and_banned(tmp_path):
    module = tmp_path / "boundary.py"
    module.write_text("import mores.providers\n")

    assert "mores.providers" in _imports(module)
    assert "mores.providers" in BANNED_IMPORTS


def test_flavor_importer_scan_detects_relative_provider_import_in_tick_code(tmp_path):
    (tmp_path / "narrative.py").write_text("from . import providers\n")

    assert _model_boundary_importers(tmp_path) == ["narrative.py"]


@pytest.mark.parametrize("module", TICK_MODULES)
def test_tick_modules_import_nothing_that_can_talk_to_a_model(module):
    path = Path(__file__).resolve().parent.parent / "mores" / module
    offenders = _imports(path) & BANNED_IMPORTS
    assert not offenders, f"{module} imports {sorted(offenders)}"


def test_the_flavor_pass_is_reachable_only_from_the_cli():
    """the pass is real now, not a stub — the guarantee is the module boundary.

    engine/traits/variants/stats/state/narrative must not import it, so no code
    path from a tick can reach a model. only cli.py wires it up.
    """
    root = Path(__file__).resolve().parent.parent / "mores"
    importers = _model_boundary_importers(root)
    assert set(importers) <= {"cli.py", "flavor.py"}, (
        f"the flavour pass is imported by {sorted(set(importers))}; only the cli may"
    )

    # and it still declares its own hard rule at the top of the file
    text = (root / "flavor.py").read_text()
    assert "POST HOC ONLY" in text


def test_vault_export_stays_inside_the_model_free_render_boundary():
    from mores import render

    path = Path(__file__).resolve().parent.parent / "mores" / "render.py"
    assert callable(render.export_vault)
    offenders = _imports(path) & BANNED_IMPORTS
    assert not offenders, f"vault export imports {sorted(offenders)}"

    for provider_module in ("flavor.py", "providers.py"):
        imports = _imports(path.parent / provider_module)
        assert not ({"render", "mores.render"} & imports), (
            f"{provider_module} imports the vault renderer"
        )


def test_every_provider_build_is_owned_by_the_kept_run_guard():
    path = Path(__file__).resolve().parent.parent / "mores" / "cli.py"
    tree = ast.parse(path.read_text())
    owners = []
    for function in (
        node for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ):
        for node in ast.walk(function):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            if (
                node.func.attr == "build"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "providers"
            ):
                owners.append(function.name)

    assert owners == ["_guarded_flavor_provider"]
