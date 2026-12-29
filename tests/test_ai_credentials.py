"""Etap 22: klucze API w Windows Credential Manager – magazyn, maskowanie, brak zapasowego
zapisu w plikach i jeden prawdziwy test Credential Manager z unikalnym rekordem i sprzątaniem."""

from __future__ import annotations

import ast
import sys
import uuid
from pathlib import Path

import pytest
from tests.ai_analysis_fakes import MemoryCredentialStore
from tests.ai_fakes import DEEPSEEK_KEY, GEMINI_KEY

from audyt_stron.app import parse_options
from audyt_stron.core.ai import credentials
from audyt_stron.core.ai.credentials import (
    ISOLATED_CREDENTIALS_ENV,
    TARGETS,
    CredentialManagerSource,
    CredentialStoreError,
    CredentialStoreUnavailableError,
    UnavailableCredentialStore,
    target_for,
)
from audyt_stron.core.ai.secrets import APIKey
from audyt_stron.ui.ai_controller import isolate_test_credentials

#: Funkcja produkcyjna sprzed podmiany w ``conftest`` (moduł importowany przed fiksturami).
ORIGINAL_DEFAULT_STORE = credentials.default_credential_store
SRC = Path(__file__).resolve().parents[1] / "src" / "audyt_stron"


def test_record_names_are_fixed_per_provider() -> None:
    assert TARGETS == {
        "gemini": "AudytowanieStronPublic/AI/Gemini",
        "deepseek": "AudytowanieStronPublic/AI/DeepSeek",
    }
    assert target_for("gemini") == "AudytowanieStronPublic/AI/Gemini"


def test_source_saves_reads_masks_and_deletes_only_the_secret() -> None:
    store = MemoryCredentialStore()
    source = CredentialManagerSource(store)
    assert source.api_key("gemini") is None and not source.status("gemini").configured
    source.save("gemini", APIKey(GEMINI_KEY))
    source.save("deepseek", APIKey(DEEPSEEK_KEY))
    assert store.secrets == {
        "AudytowanieStronPublic/AI/Gemini": GEMINI_KEY,
        "AudytowanieStronPublic/AI/DeepSeek": DEEPSEEK_KEY,
    }
    key = source.api_key("gemini")
    assert key is not None and key.reveal() == GEMINI_KEY
    status = source.status("gemini")
    assert status.configured and status.masked.endswith(GEMINI_KEY[-4:])
    assert GEMINI_KEY not in status.masked and GEMINI_KEY[:-4] not in status.masked
    assert GEMINI_KEY not in repr(source) and GEMINI_KEY not in repr(status)
    assert source.delete("gemini") and source.api_key("gemini") is None
    assert not source.delete("gemini")
    assert source.api_key("deepseek") is not None  # osobne rekordy providerów


def test_blank_secret_is_treated_as_missing() -> None:
    store = MemoryCredentialStore()
    store.secrets[TARGETS["gemini"]] = "   "
    source = CredentialManagerSource(store)
    assert source.api_key("gemini") is None and not source.status("gemini").configured


def test_store_errors_never_expose_the_key() -> None:
    class BrokenStore(MemoryCredentialStore):
        def read(self, target: str) -> str | None:
            raise CredentialStoreError("Nie udało się odczytać klucza (kod 5).")

    source = CredentialManagerSource(BrokenStore())
    assert source.api_key("gemini") is None
    status = source.status("gemini")
    assert not status.configured and "kod 5" in status.error


def test_unavailable_store_has_no_plaintext_fallback(tmp_path: Path) -> None:
    store = UnavailableCredentialStore()
    source = CredentialManagerSource(store)
    assert not source.available
    with pytest.raises(CredentialStoreUnavailableError):
        source.save("gemini", APIKey(GEMINI_KEY))
    assert source.api_key("gemini") is None and not source.delete("gemini")
    assert list(tmp_path.iterdir()) == []  # nic nie trafiło na dysk


def test_default_store_is_windows_credential_manager_or_explicitly_unavailable() -> None:
    store = ORIGINAL_DEFAULT_STORE()
    if sys.platform == "win32":
        assert type(store).__name__ == "WindowsCredentialStore" and store.available
    else:
        assert isinstance(store, UnavailableCredentialStore) and not store.available


def test_tests_use_in_memory_store_by_default(credential_store: MemoryCredentialStore) -> None:
    source = CredentialManagerSource()
    assert source.store is credential_store


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Credential Manager")
def test_real_windows_credential_manager_round_trip() -> None:
    """Prawdziwy Credential Manager: unikalny rekord testowy, zawsze usuwany."""
    store = ORIGINAL_DEFAULT_STORE()
    target = f"AudytowanieStronPublic/AI/Test-{uuid.uuid4().hex}"
    secret = f"sk-test-{uuid.uuid4().hex}"
    try:
        assert store.read(target) is None
        store.write(target, secret)
        assert store.read(target) == secret
        store.write(target, secret + "x")  # nadpisanie tego samego rekordu
        assert store.read(target) == secret + "x"
    finally:
        removed = store.delete(target)
    assert removed and store.read(target) is None and not store.delete(target)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Credential Manager")
def test_windows_store_rejects_empty_secret() -> None:
    store = ORIGINAL_DEFAULT_STORE()
    with pytest.raises(CredentialStoreError):
        store.write(f"AudytowanieStronPublic/AI/Test-{uuid.uuid4().hex}", "")


def imports_of(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    return names


def test_credentials_module_has_no_file_or_settings_storage() -> None:
    names = imports_of(SRC / "core" / "ai" / "credentials.py")
    for forbidden in ("json", "sqlite3", "PySide6", "configparser", "pickle", "shelve", "os"):
        assert forbidden not in names, forbidden


def test_application_never_uses_environment_credentials() -> None:
    """``EnvironmentCredentials`` służy tylko testom ręcznym – aplikacja go nie używa."""
    for path in SRC.rglob("*.py"):
        if path.name in ("secrets.py", "__init__.py") and "ai" in path.parts:
            continue
        assert "EnvironmentCredentials" not in path.read_text(encoding="utf-8"), path


# --- wersja 2.8.0: testy wydania bez prawdziwych kluczy ------------------------------------------


@pytest.fixture
def no_isolation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(credentials._Isolation, "store", None)
    monkeypatch.delenv(ISOLATED_CREDENTIALS_ENV, raising=False)


@pytest.mark.usefixtures("no_isolation")
def test_isolated_store_hides_real_keys() -> None:
    store = credentials.use_isolated_store()
    assert ORIGINAL_DEFAULT_STORE() is store and ORIGINAL_DEFAULT_STORE() is store
    source = CredentialManagerSource(ORIGINAL_DEFAULT_STORE())
    assert not source.status("gemini").configured and not source.status("deepseek").configured
    store.write(TARGETS["gemini"], GEMINI_KEY)  # zapis tylko w pamięci procesu
    assert source.status("gemini").configured and store.delete(TARGETS["gemini"])


@pytest.mark.usefixtures("no_isolation")
@pytest.mark.parametrize(
    ("arguments", "environment", "isolated"),
    [
        (["--self-test", "wynik.json", "--scenario", "ai"], "", True),
        (["--self-test", "wynik.json"], "", True),  # scenariusz „podstawowy”
        (["--self-test", "wynik.json", "--scenario", "klucze"], "", False),
        ([], "1", True),  # zwykłe uruchomienie w teście wydania (UI Automation)
        ([], "", False),  # zwykłe uruchomienie użytkownika – Credential Manager
    ],
)
def test_release_tests_never_use_real_keys(
    monkeypatch: pytest.MonkeyPatch, arguments: list[str], environment: str, isolated: bool
) -> None:
    if environment:
        monkeypatch.setenv(ISOLATED_CREDENTIALS_ENV, environment)
    options = parse_options(["Audytowanie Stron.exe", *arguments])
    self_test = options.self_test is not None
    assert isolate_test_credentials(self_test=self_test, scenario=options.scenario) is isolated
    assert (credentials._Isolation.store is not None) is isolated
    if not isolated and sys.platform == "win32":
        assert type(ORIGINAL_DEFAULT_STORE()).__name__ == "WindowsCredentialStore"
