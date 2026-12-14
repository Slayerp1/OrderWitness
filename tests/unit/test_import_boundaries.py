"""The controller and the verifier are separate authorities; their imports must say so."""

import ast
import subprocess
import sys
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[2] / "src" / "orderwitness"
VERIFIER_PRIVATE = {
    "orderwitness.verifier.keys",
    "orderwitness.verifier.service",
    "orderwitness.verifier.cli",
}
PUBLIC_CHECKING = ("verifier/signing.py", "verifier/manifest.py")


def module_name(path: Path) -> str:
    relative = path.relative_to(PACKAGE.parent).with_suffix("")
    parts = relative.parts[:-1] if relative.name == "__init__" else relative.parts
    return ".".join(parts)


def imports(path: Path) -> set[str]:
    """Every module ``path`` imports, with ``from a import b`` also counted as ``a.b``."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, f"{path}: use absolute imports"
            assert node.module is not None
            found.add(node.module)
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
    return found


SOURCES = sorted(PACKAGE.rglob("*.py"))


@pytest.mark.parametrize("path", SOURCES, ids=lambda p: str(p.relative_to(PACKAGE)))
def test_only_the_verifier_touches_its_key_and_signing_service(path: Path) -> None:
    if path.relative_to(PACKAGE).parts[0] == "verifier":
        return
    assert not imports(path) & VERIFIER_PRIVATE


@pytest.mark.parametrize("path", sorted((PACKAGE / "verifier").rglob("*.py")), ids=str)
def test_the_verifier_never_imports_the_controller_cli(path: Path) -> None:
    assert "orderwitness.cli" not in imports(path)


@pytest.mark.parametrize("path", sorted((PACKAGE / "verifier").rglob("*.py")), ids=str)
def test_the_verifier_never_imports_a_model_provider(path: Path) -> None:
    assert not {name for name in imports(path) if name.startswith("orderwitness.providers")}


@pytest.mark.parametrize("path", sorted((PACKAGE / "providers").rglob("*.py")), ids=str)
def test_a_model_provider_cannot_reach_execution_or_the_ledger(path: Path) -> None:
    reachable = {name.split(".")[1] for name in imports(path) if name.startswith("orderwitness.")}
    assert not reachable & {"sandbox", "probe", "ledger", "tools", "verifier", "cli"}


@pytest.mark.parametrize("path", sorted((PACKAGE / "controller").rglob("*.py")), ids=str)
def test_the_controller_proposes_and_never_reaches_the_verifier(path: Path) -> None:
    assert not {name for name in imports(path) if name.startswith("orderwitness.verifier")}


@pytest.mark.parametrize("relative", PUBLIC_CHECKING)
def test_checking_a_verdict_needs_no_private_key_code(relative: str) -> None:
    assert not imports(PACKAGE / relative) & VERIFIER_PRIVATE


def test_the_guest_recorder_imports_nothing_from_orderwitness() -> None:
    recorder = PACKAGE / "recorder" / "guest" / "ow_recorder.py"
    assert not {name for name in imports(recorder) if name.split(".")[0] == "orderwitness"}


def test_loading_the_controller_never_loads_verifier_private_modules() -> None:
    probe = (
        "import sys, orderwitness.cli; "
        f"print(sorted(m for m in sys.modules if m in {sorted(VERIFIER_PRIVATE)!r}))"
    )
    out = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"
