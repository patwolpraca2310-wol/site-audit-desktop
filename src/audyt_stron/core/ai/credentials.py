"""Etap 22: klucze API w Windows Credential Manager (natywnie, ``advapi32`` przez ``ctypes``).

Każdy provider ma jeden rekord typu „generic” o stałej nazwie, np.
``AudytowanieStronPublic/AI/Gemini``
i ``AudytowanieStronPublic/AI/DeepSeek``; rekord zawiera wyłącznie sekret (bez nazwy użytkownika,
komentarza ani atrybutów). Klucz jest odczytywany tylko na chwilę – do nagłówka zapytania albo do
maskowanego podglądu (cztery ostatnie znaki) – i nigdy nie jest pokazywany w całości.

Poza Windows magazyn jest jawnie niedostępny (``UnavailableCredentialStore``): zapis kończy się
błędem, a nie zapisem do pliku – aplikacja nie ma żadnego zapasowego magazynu w postaci tekstu.
Testy podstawiają własny magazyn w pamięci przez ``CredentialStore``.
"""

from __future__ import annotations

import ctypes
import logging
import sys
from dataclasses import dataclass
from typing import Protocol

from audyt_stron.config import APP_ID
from audyt_stron.core.ai.secrets import APIKey

log = logging.getLogger(__name__)

TARGET_PREFIX = f"{APP_ID}/AI/"
#: Stałe nazwy rekordów providerów (nazwa konta w komunikatach = część nazwy rekordu).
TARGETS = {"gemini": f"{TARGET_PREFIX}Gemini", "deepseek": f"{TARGET_PREFIX}DeepSeek"}


class CredentialStoreError(Exception):
    """Błąd magazynu kluczy (bez wartości sekretu w komunikacie)."""


class CredentialStoreUnavailableError(CredentialStoreError):
    """Magazyn kluczy systemu nie jest dostępny (np. system inny niż Windows)."""


class CredentialStore(Protocol):
    """Magazyn sekretów według nazwy rekordu."""

    @property
    def available(self) -> bool: ...

    def read(self, target: str) -> str | None: ...

    def write(self, target: str, secret: str) -> None: ...

    def delete(self, target: str) -> bool: ...


class UnavailableCredentialStore:
    """Brak magazynu systemowego – brak zapisu (żadnego zapasowego pliku z kluczami)."""

    available = False

    def read(self, target: str) -> str | None:
        return None

    def write(self, target: str, secret: str) -> None:
        raise CredentialStoreUnavailableError(
            "Magazyn kluczy systemu Windows (Credential Manager) jest niedostępny – klucz nie "
            "został zapisany."
        )

    def delete(self, target: str) -> bool:
        return False


if sys.platform == "win32":
    from ctypes import wintypes

    _CRED_TYPE_GENERIC = 1
    _CRED_PERSIST_LOCAL_MACHINE = 2  # ten użytkownik, ten komputer (bez synchronizacji profilu)
    _ERROR_NOT_FOUND = 1168
    _CRED_MAX_BLOB = 5 * 512

    class _FILETIME(ctypes.Structure):
        _fields_ = (("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD))

    class _CREDENTIALW(ctypes.Structure):
        _fields_ = (
            ("Flags", wintypes.DWORD),
            ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR),
            ("Comment", wintypes.LPWSTR),
            ("LastWritten", _FILETIME),
            ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
            ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD),
            ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR),
            ("UserName", wintypes.LPWSTR),
        )

    _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    _CredWriteW = _advapi32.CredWriteW
    _CredWriteW.argtypes = (ctypes.POINTER(_CREDENTIALW), wintypes.DWORD)
    _CredWriteW.restype = wintypes.BOOL
    _CredReadW = _advapi32.CredReadW
    _CredReadW.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.POINTER(_CREDENTIALW)),
    )
    _CredReadW.restype = wintypes.BOOL
    _CredDeleteW = _advapi32.CredDeleteW
    _CredDeleteW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD)
    _CredDeleteW.restype = wintypes.BOOL
    _CredFree = _advapi32.CredFree
    _CredFree.argtypes = (ctypes.c_void_p,)
    _CredFree.restype = None

    class WindowsCredentialStore:
        """Windows Credential Manager – rekordy „generic” bieżącego użytkownika."""

        available = True

        def read(self, target: str) -> str | None:
            pointer = ctypes.POINTER(_CREDENTIALW)()
            if not _CredReadW(target, _CRED_TYPE_GENERIC, 0, ctypes.byref(pointer)):
                code = ctypes.get_last_error()
                if code == _ERROR_NOT_FOUND:
                    return None
                raise CredentialStoreError(f"Nie udało się odczytać klucza (kod {code}).")
            try:
                credential = pointer.contents
                data = ctypes.string_at(credential.CredentialBlob, credential.CredentialBlobSize)
            finally:
                _CredFree(pointer)
            try:
                return data.decode("utf-8")
            except UnicodeDecodeError:
                raise CredentialStoreError("Zapisany klucz ma nieprawidłowy format.") from None

        def write(self, target: str, secret: str) -> None:
            blob = secret.encode("utf-8")
            if not blob or len(blob) > _CRED_MAX_BLOB:
                raise CredentialStoreError("Klucz API ma nieprawidłową długość.")
            buffer = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
            credential = _CREDENTIALW()
            credential.Type = _CRED_TYPE_GENERIC
            credential.TargetName = target
            credential.CredentialBlobSize = len(blob)
            credential.CredentialBlob = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte))
            credential.Persist = _CRED_PERSIST_LOCAL_MACHINE
            try:
                if not _CredWriteW(ctypes.byref(credential), 0):
                    code = ctypes.get_last_error()
                    raise CredentialStoreError(f"Nie udało się zapisać klucza (kod {code}).")
            finally:
                ctypes.memset(buffer, 0, len(blob))  # kopia sekretu w buforze ctypes

        def delete(self, target: str) -> bool:
            if _CredDeleteW(target, _CRED_TYPE_GENERIC, 0):
                return True
            code = ctypes.get_last_error()
            if code == _ERROR_NOT_FOUND:
                return False
            raise CredentialStoreError(f"Nie udało się usunąć klucza (kod {code}).")


#: Wersja 2.8.0 – testy wydania (autotest EXE, UI Automation): zmienna środowiskowa odczytywana
#: przy starcie programu (``app.py``). Test nie może użyć prawdziwych kluczy (płatne zapytania).
ISOLATED_CREDENTIALS_ENV = "AUDYT_STRON_PUBLIC_ISOLATED_CREDENTIALS"


class MemoryCredentialStore:
    """Magazyn w pamięci procesu (tryb testowy): pusty przy starcie, znika po zamknięciu."""

    available = True

    def __init__(self) -> None:
        self._items: dict[str, str] = {}

    def read(self, target: str) -> str | None:
        return self._items.get(target)

    def write(self, target: str, secret: str) -> None:
        self._items[target] = secret

    def delete(self, target: str) -> bool:
        return self._items.pop(target, None) is not None


class _Isolation:
    store: MemoryCredentialStore | None = None


def use_isolated_store() -> MemoryCredentialStore:
    """Tryb testowy: od tej chwili ``default_credential_store`` zwraca jeden pusty magazyn w
    pamięci zamiast Credential Manager – prawdziwe klucze użytkownika są niewidoczne."""
    if _Isolation.store is None:
        _Isolation.store = MemoryCredentialStore()
        log.info("Tryb testowy: klucze AI z pustego magazynu w pamięci (bez Credential Manager)")
    return _Isolation.store


def default_credential_store() -> CredentialStore:
    """Magazyn produkcyjny: Windows Credential Manager albo jawny brak magazynu (w trybie
    testowym – ``use_isolated_store``)."""
    if _Isolation.store is not None:
        return _Isolation.store
    if sys.platform == "win32":
        return WindowsCredentialStore()
    return UnavailableCredentialStore()


def target_for(provider_id: str) -> str:
    return TARGETS.get(provider_id, f"{TARGET_PREFIX}{provider_id}")


@dataclass(frozen=True)
class KeyStatus:
    """Stan klucza providera dla ustawień – bez wartości klucza."""

    configured: bool
    masked: str = ""  # np. „••••a1b2” – tylko końcówka
    error: str = ""


class CredentialManagerSource:
    """``CredentialSource`` aplikacji: klucze providerów w magazynie systemu (Etap 22)."""

    def __init__(self, store: CredentialStore | None = None) -> None:
        self.store = store or default_credential_store()

    def __repr__(self) -> str:
        return f"CredentialManagerSource(store={type(self.store).__name__})"

    @property
    def available(self) -> bool:
        return self.store.available

    def api_key(self, provider_id: str) -> APIKey | None:
        try:
            value = self.store.read(target_for(provider_id))
        except CredentialStoreError as error:
            log.warning("Odczyt klucza %s nie powiódł się: %s", provider_id, error)
            return None
        return APIKey(value) if value and value.strip() else None

    def save(self, provider_id: str, key: APIKey) -> None:
        self.store.write(target_for(provider_id), key.reveal())
        log.info("Zapisano klucz API %s w magazynie systemu", provider_id)

    def delete(self, provider_id: str) -> bool:
        removed = self.store.delete(target_for(provider_id))
        log.info("Usunięto klucz API %s z magazynu systemu: %s", provider_id, removed)
        return removed

    def status(self, provider_id: str) -> KeyStatus:
        try:
            value = self.store.read(target_for(provider_id))
        except CredentialStoreError as error:
            return KeyStatus(False, error=str(error))
        if not value or not value.strip():
            return KeyStatus(False)
        return KeyStatus(True, APIKey(value).masked())
