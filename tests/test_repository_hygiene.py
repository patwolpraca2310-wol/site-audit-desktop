"""Higiena repozytorium przed publikacją kodu: brak literałów przypominających klucze API,
przykładowe domeny zarezerwowane, wzorce ``.gitignore`` i workflow CI bez prywatnych sekretów.

Testy czytają tylko pliki projektu; nie używają sieci ani narzędzia ``git``.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SKIPPED_DIRS = {
    ".git",
    ".venv",
    "venv",
    "build",
    "dist",
    "artifacts",
    "node_modules",
    "ms-playwright",
    "__pycache__",
    ".ruff_cache",
    ".pytest_cache",
}
TEXT_SUFFIXES = {".py", ".md", ".txt", ".toml", ".yml", ".yaml", ".json", ".html", ".css", ".bat"}
#: Kształty kluczy (prefiks + długość), identyczne z tymi, które wykrywają skanery sekretów.
KEY_PATTERNS = {
    "klucz Google (AIza…)": re.compile(r"AIza[0-9A-Za-z_\-]{35}"),
    "klucz w stylu OpenAI/DeepSeek (sk-…)": re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}"),
    "token GitHub": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}"),
    "klucz prywatny PEM": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |)PRIVATE KEY-----"),
    "identyfikator klucza AWS": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
}


def project_files() -> Iterator[Path]:
    for path in ROOT.rglob("*"):
        relative = path.relative_to(ROOT)
        if any(
            part in SKIPPED_DIRS or part.startswith((".test-tmp", ".pytest-tmp"))
            for part in relative.parts
        ):
            continue
        if path.is_file() and path.suffix.lower() in TEXT_SUFFIXES:
            yield path


def test_no_key_shaped_literals_in_project_files() -> None:
    """Regresja S-03: sztuczne klucze testów są składane w pamięci (``tests/fake_secrets.py``),
    więc w plikach nie ma żadnego łańcucha, który skaner sekretów uznałby za prawdziwy klucz."""
    hits: list[str] = []
    for path in project_files():
        text = path.read_text(encoding="utf-8", errors="ignore")
        for label, pattern in KEY_PATTERNS.items():
            if pattern.search(text):
                hits.append(f"{path.relative_to(ROOT).as_posix()}: {label}")  # bez wartości
    assert not hits, "\n".join(hits)


def test_fake_secrets_have_the_shape_that_redaction_is_tested_with() -> None:
    from tests.fake_secrets import fake_deepseek_key, fake_google_key

    assert KEY_PATTERNS["klucz Google (AIza…)"].fullmatch(fake_google_key())
    assert KEY_PATTERNS["klucz w stylu OpenAI/DeepSeek (sk-…)"].fullmatch(fake_deepseek_key())
    assert "TESTOWY" in fake_google_key() and "TESTOWY" in fake_deepseek_key()


@pytest.mark.parametrize("file", ["new_audit.py", "reports.py"])
def test_interface_texts_use_reserved_example_domains(file: str) -> None:
    """Regresja N-10: teksty i podpowiedzi w interfejsie nie wskazują prawdziwych domen."""
    tree = ast.parse((ROOT / "src" / "audyt_stron" / "ui" / "views" / file).read_text("utf-8"))
    reserved = re.compile(r"(^|\.)(example\.(com|net|org)|example|test|invalid)$", re.IGNORECASE)
    host = re.compile(r"\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:pl|com|net|org|io|eu|dev|app)\b", re.I)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            for name in host.findall(node.value):
                assert reserved.search(name), f"{file}: {name}"


def test_gitignore_covers_secrets_private_reports_and_agent_dirs() -> None:
    lines = {
        line.strip()
        for line in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    }
    required = {
        ".venv/",
        ".env",
        "!.env.example",
        "build/",
        "dist/",
        "artifacts/",
        "*.log",
        "*.sqlite3",
        "*.pem",
        "*.key",
        "/AUDYT_*.md",
        "/RAPORT_*.md",
        ".claude/",
        ".kilo/",
        "tools/ms-playwright/",
        "tools/node/node_modules/",
        "*.zip",
        "*.exe",
    }
    assert required <= lines, sorted(required - lines)
    # Wzorce nie mogą być tak szerokie, żeby ukrywały kod źródłowy (np. credentials.py).
    assert "credentials*" not in lines and "secrets.*" not in lines


def test_ci_workflow_needs_no_private_keys() -> None:
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert re.search(r"^permissions:\s*\n\s+contents: read", workflow, re.MULTILINE)
    assert "${{ secrets." not in workflow
    assert 'AUDYT_STRON_PUBLIC_PAGESPEED_KEY: ""' in workflow
    assert 'AUDYT_STRON_PUBLIC_AI_SMOKE: "0"' in workflow
    for expected in (
        "ruff check",
        "pyrefly check",
        "pytest",
        "bandit",
        "pip_audit",
        "npm",
        "gitleaks",
    ):
        assert expected in workflow.lower() or expected in workflow, expected


def test_no_executables_or_archives_in_the_source_tree() -> None:
    """Brak EXE, instalatorów i archiwów w drzewie kodu (poza katalogami budowy, które są
    w ``.gitignore``)."""
    forbidden = {".exe", ".msi", ".zip", ".7z", ".rar", ".dll", ".pfx"}
    found = [
        path.relative_to(ROOT).as_posix()
        for path in ROOT.rglob("*")
        if path.is_file()
        and path.suffix.lower() in forbidden
        and not any(part in SKIPPED_DIRS for part in path.relative_to(ROOT).parts)
    ]
    assert not found, found
