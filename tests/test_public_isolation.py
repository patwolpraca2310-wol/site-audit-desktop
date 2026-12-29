"""Public edition isolation checks. Only synthetic legacy data is used."""

from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from tests.ai_analysis_fakes import MemoryCredentialStore

from audyt_stron.config import APP_ID, APP_NAME, APP_USER_MODEL_ID
from audyt_stron.core.ai.credentials import CredentialManagerSource, target_for
from audyt_stron.core.ai.secrets import APIKey
from audyt_stron.core.history.repository import HistoryRepository
from audyt_stron.core.perf.pagespeed import PageSpeedClient
from audyt_stron.paths import log_file_path, settings_file_path, user_data_dir


def test_legacy_profile_and_public_profile_are_independent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    legacy = tmp_path / "AudytowanieStron"
    legacy.mkdir()
    for name in ("settings.ini", "audit-history.sqlite3", "app.log"):
        (legacy / name).write_bytes(b"synthetic legacy data")
    assert APP_NAME == "Audytowanie Stron"
    assert APP_ID == "AudytowanieStronPublic"
    assert APP_USER_MODEL_ID == "AudytowanieStronPublic.Desktop"
    assert user_data_dir() == tmp_path / APP_ID
    repository = HistoryRepository()
    assert repository.list() == ()
    settings = QSettings(str(settings_file_path()), QSettings.Format.IniFormat)
    settings.setValue("edition", "public")
    settings.sync()
    assert settings_file_path().is_file()
    assert log_file_path().parent.parent == user_data_dir()
    for name in ("settings.ini", "audit-history.sqlite3", "app.log"):
        assert (legacy / name).read_bytes() == b"synthetic legacy data"


def test_public_credentials_do_not_access_legacy_targets() -> None:
    store = MemoryCredentialStore()
    source = CredentialManagerSource(store)
    for provider, suffix in (("gemini", "Gemini"), ("deepseek", "DeepSeek")):
        legacy = f"AudytowanieStron/AI/{suffix}"
        store.write(legacy, "synthetic-legacy-key")
        assert source.api_key(provider) is None
        assert target_for(provider) == f"AudytowanieStronPublic/AI/{suffix}"
        source.save(provider, APIKey("synthetic-public-key"))
        assert source.api_key(provider) == APIKey("synthetic-public-key")
        assert source.delete(provider)
        assert store.read(legacy) == "synthetic-legacy-key"


def test_legacy_pagespeed_environment_key_is_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUDYT_STRON_PAGESPEED_KEY", "synthetic-legacy-key")
    monkeypatch.delenv("AUDYT_STRON_PUBLIC_PAGESPEED_KEY", raising=False)
    assert not PageSpeedClient().has_key
    monkeypatch.setenv("AUDYT_STRON_PUBLIC_PAGESPEED_KEY", "synthetic-public-key")
    assert PageSpeedClient().has_key


def test_test_session_never_uses_the_real_user_profile(isolated_profile: Path) -> None:
    """Regresja: ustawienia, historia i dziennik testów trafiają do tymczasowego profilu."""
    for folder in (user_data_dir(), settings_file_path().parent, log_file_path().parent):
        assert isolated_profile in folder.parents or folder == isolated_profile
    assert HistoryRepository().list() == ()
