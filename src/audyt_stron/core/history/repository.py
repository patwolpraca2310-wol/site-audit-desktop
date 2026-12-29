"""SQLite: migracje, transakcje i repozytorium snapshotów audytu.

Lista historii, Dashboard, filtry i grupy korzystają wyłącznie z lekkich metadanych: kolumn
``audit_snapshots`` leżących przed ``payload`` oraz tabeli ``audit_metadata`` (schema v2). Pełny
payload snapshotu jest odczytywany i weryfikowany sumą kontrolną dopiero przy otwarciu audytu,
porównaniu i eksporcie. Uszkodzony rekord nie jest usuwany – zostaje oznaczony
(kolumna ``integrity``), zapisany w dzienniku i pominięty tam, gdzie potrzebne są jego dane.

Schema v3 (Etap 21) dodaje tabelę ``audit_ai`` z zapisanymi analizami AI. Analiza jest zapisem
obok audytu, a nie jego częścią: snapshot i jego suma kontrolna nigdy się nie zmieniają, a stare
bazy (v1, v2) są migrowane z kopią zapasową bez dotykania istniejących rekordów.
"""

from __future__ import annotations

import json
import logging
import shutil
import sqlite3
import time
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any

from audyt_stron.core.history.errors import (
    CorruptSnapshotError,
    HistoryDatabaseError,
    HistoryError,
    SnapshotValidationError,
)
from audyt_stron.core.history.models import (
    DATABASE_SCHEMA_VERSION,
    HISTORY_SCHEMA_VERSION,
    AuditSnapshot,
    HistoryFilters,
    SnapshotCategory,
    SnapshotSummary,
)
from audyt_stron.core.history.serialization import (
    snapshot_checksum,
    snapshot_from_json,
    snapshot_json,
)
from audyt_stron.core.models import AuditCategory, AuditKind, AuditSummary, CategoryScore
from audyt_stron.paths import user_data_dir

log = logging.getLogger(__name__)

DEFAULT_DATABASE_NAME = "audit-history.sqlite3"
INTEGRITY_OK = "ok"
INTEGRITY_CORRUPT = "corrupt"

_MIGRATION_1 = (
    """CREATE TABLE IF NOT EXISTS audit_snapshots (
    audit_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    target TEXT NOT NULL,
    site_name TEXT NOT NULL,
    domain TEXT NOT NULL,
    audit_kind TEXT NOT NULL,
    overall_score INTEGER,
    p1_count INTEGER NOT NULL,
    p2_count INTEGER NOT NULL,
    quick_win_count INTEGER NOT NULL,
    analysed_pages INTEGER NOT NULL,
    duration_s REAL NOT NULL,
    app_version TEXT NOT NULL,
    status TEXT NOT NULL,
    schema_version INTEGER NOT NULL,
    snapshot_version INTEGER NOT NULL,
    payload TEXT NOT NULL,
    checksum TEXT NOT NULL
)""",
    "CREATE INDEX IF NOT EXISTS idx_history_finished ON audit_snapshots(finished_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_history_domain ON audit_snapshots(domain, finished_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_history_kind ON audit_snapshots(audit_kind)",
    "CREATE INDEX IF NOT EXISTS idx_history_score ON audit_snapshots(overall_score)",
    "CREATE INDEX IF NOT EXISTS idx_history_p1 ON audit_snapshots(p1_count)",
)
#: Schema v2: metadane listy historii i Dashboardu w osobnej tabeli 1:1. Osobna tabela jest
#: celowa – kolumny dopisane do ``audit_snapshots`` leżałyby fizycznie za wielomegabajtowym
#: ``payload`` i każdy odczyt listy przechodziłby przez wszystkie jego strony przepełnienia.
_MIGRATION_2 = (
    """CREATE TABLE IF NOT EXISTS audit_metadata (
    audit_id TEXT PRIMARY KEY REFERENCES audit_snapshots(audit_id) ON DELETE CASCADE,
    group_key TEXT NOT NULL,
    categories_json TEXT NOT NULL,
    findings_count INTEGER NOT NULL,
    critical_count INTEGER NOT NULL,
    integrity TEXT NOT NULL
)""",
    "CREATE INDEX IF NOT EXISTS idx_history_group ON audit_metadata(group_key)",
)
#: Schema v3 (Etap 21): zapisane analizy AI audytu – osobno od niezmiennego snapshotu, żeby
#: ponowienie analizy nigdy nie zmieniało payloadu ani sumy kontrolnej audytu. Jeden rekord na
#: audyt i zakres (``audit`` albo ``comparison:<audit_id BEFORE>``); znika razem z audytem.
_MIGRATION_3 = (
    """CREATE TABLE IF NOT EXISTS audit_ai (
    audit_id TEXT NOT NULL REFERENCES audit_snapshots(audit_id) ON DELETE CASCADE,
    scope TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    payload TEXT NOT NULL,
    checksum TEXT NOT NULL,
    PRIMARY KEY (audit_id, scope)
)""",
)
#: Schema v4: liczba problemów (błędy i ostrzeżenia) dla Dashboardu. ``findings_count`` zostaje
#: liczbą wszystkich ustaleń (także „do weryfikacji”). Wartości istniejących rekordów są
#: uzupełniane z zapisanych payloadów (metadane są osobno od niezmiennego snapshotu).
_MIGRATION_4 = (
    "ALTER TABLE audit_metadata ADD COLUMN problem_count INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE audit_metadata ADD COLUMN critical_problem_count INTEGER NOT NULL DEFAULT 0",
)
PROBLEM_STATUSES = frozenset({"error", "warning"})
# Zapytania SQL w tym pliku składają się wyłącznie ze stałych modułu (_FROM, _GROUP, listy kolumn),
# z liczby znaków ``?`` oraz z kolumny sortowania wybranej ze słownika o stałych kluczach.
# Wartości pochodzące od użytkownika (adresy, nazwy grup, wyniki, limit) trafiają zawsze jako
# parametry ``?``, nigdy do tekstu zapytania. Ostrzeżenia Bandit B608 są więc tu fałszywie
# pozytywne (oznaczone ``# nosec B608``); testy ``test_history_sql_injection.py`` to sprawdzają.
_FROM = "audit_snapshots AS s LEFT JOIN audit_metadata AS m ON m.audit_id = s.audit_id"
#: Klucz grupy; rekord bez metadanych dostaje tę samą wartość co ``group_key_for``.
_GROUP = "COALESCE(m.group_key, NULLIF(s.domain, ''), NULLIF(s.site_name, ''), s.target)"
#: Kolumny listy historii – celowo bez ``payload`` (wielomegabajtowy JSON snapshotu).
_SUMMARY_COLUMNS = (
    "s.audit_id, s.target, s.site_name, s.domain, s.audit_kind, s.finished_at, s.overall_score, "
    "COALESCE(m.categories_json, '[]') AS categories_json, s.p1_count, s.p2_count, "
    "s.quick_win_count, s.analysed_pages, s.duration_s, s.app_version, s.status, "
    "COALESCE(m.findings_count, 0) AS findings_count, "
    "COALESCE(m.critical_count, 0) AS critical_count, "
    "COALESCE(m.integrity, 'unknown') AS integrity, "
    "COALESCE(m.problem_count, 0) AS problem_count, "
    "COALESCE(m.critical_problem_count, 0) AS critical_problem_count"
)
_INSERT_COLUMNS = (
    "audit_id, created_at, finished_at, target, site_name, domain, audit_kind, overall_score, "
    "p1_count, p2_count, quick_win_count, analysed_pages, duration_s, app_version, status, "
    "schema_version, snapshot_version, payload, checksum"
)
#: Wstawienie metadanych w schemacie v2–v3 (używane tylko przez migrację do v2).
_METADATA_INSERT_V2 = (
    "INSERT OR REPLACE INTO audit_metadata (audit_id, group_key, categories_json, "
    "findings_count, critical_count, integrity) VALUES (?, ?, ?, ?, ?, ?)"
)
_METADATA_INSERT = (
    "INSERT OR REPLACE INTO audit_metadata (audit_id, group_key, categories_json, "
    "findings_count, critical_count, integrity, problem_count, critical_problem_count) "
    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
)


def group_key_for(domain: str, site_name: str, target: str = "") -> str:
    """Grupa historii: domena witryny, a dla audytu HTML (bez domeny) nazwa źródła."""
    return domain or site_name or target


def problem_counts(snapshot: AuditSnapshot) -> tuple[int, int]:
    """Problemy audytu (status „błąd” lub „ostrzeżenie”) i krytyczne spośród nich.

    To ta sama definicja co „problemy” na ekranie wyniku i w raporcie; ustalenia „do weryfikacji
    ręcznej” (status ``unverifiable``) nie są problemami, więc nie zawyżają licznika Dashboardu.
    """
    problems = [finding for finding in snapshot.findings if finding.status in PROBLEM_STATUSES]
    return len(problems), sum(finding.severity == "critical" for finding in problems)


def _metadata(snapshot: AuditSnapshot) -> tuple[str, int, int, str]:
    categories = json.dumps(
        [asdict(item) for item in snapshot.categories], ensure_ascii=False, sort_keys=True
    )
    critical = sum(finding.severity == "critical" for finding in snapshot.findings)
    group = group_key_for(snapshot.domain, snapshot.site_name, snapshot.target)
    return categories, len(snapshot.findings), critical, group


def _categories(raw: str) -> tuple[SnapshotCategory, ...]:
    data = json.loads(raw)
    if not isinstance(data, list):
        raise ValueError("categories_json nie jest listą")
    return tuple(SnapshotCategory(**item) for item in data)


class HistoryRepository:
    """Repozytorium otwierające krótkotrwałe połączenie dla każdej operacji."""

    def __init__(self, database: Path | None = None) -> None:
        self.database = database or user_data_dir() / DEFAULT_DATABASE_NAME
        self.database.parent.mkdir(parents=True, exist_ok=True)
        self._corrupt: set[str] = set()
        self.migrate()

    @contextmanager
    def _connect(self) -> Generator[sqlite3.Connection, None, None]:
        try:
            connection = sqlite3.connect(self.database, timeout=10.0)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA busy_timeout=10000")
            try:
                yield connection
            finally:
                connection.close()
        except sqlite3.DatabaseError as exc:
            raise HistoryDatabaseError(f"Błąd bazy historii: {exc}") from exc

    # --- migracje -------------------------------------------------------------------------------

    def migrate(self) -> None:
        with self._connect() as connection:
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version > DATABASE_SCHEMA_VERSION:
                raise HistoryDatabaseError(
                    f"Baza ma nowszy schemat {version}; "
                    f"aplikacja obsługuje {DATABASE_SCHEMA_VERSION}."
                )
            if version == DATABASE_SCHEMA_VERSION:
                return
            if version > 0 and self.database.exists():
                stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                backup = self.database.with_suffix(f".v{version}.{stamp}.backup")
                connection.commit()
                try:
                    shutil.copy2(self.database, backup)
                except OSError as exc:
                    raise HistoryDatabaseError(
                        f"Nie udało się utworzyć kopii bazy przed migracją: {exc}"
                    ) from exc
                log.info("Kopia bazy historii przed migracją v%d: %s", version, backup)
            started = time.perf_counter()
            try:
                connection.execute("BEGIN IMMEDIATE")
                if version < 1:
                    for statement in _MIGRATION_1:
                        connection.execute(statement)
                if version < 2:
                    self._migrate_to_2(connection)
                if version < 3:
                    for statement in _MIGRATION_3:
                        connection.execute(statement)
                if version < 4:
                    self._migrate_to_4(connection)
                connection.execute(f"PRAGMA user_version={DATABASE_SCHEMA_VERSION}")
                connection.commit()
            except sqlite3.DatabaseError:
                if connection.in_transaction:
                    connection.rollback()
                raise
            log.info(
                "Baza historii: migracja v%d → v%d w %.2f s",
                version,
                DATABASE_SCHEMA_VERSION,
                time.perf_counter() - started,
            )

    def _migrate_to_2(self, connection: sqlite3.Connection) -> None:
        for statement in _MIGRATION_2:
            connection.execute(statement)
        # Jednorazowe uzupełnienie metadanych istniejących rekordów – jedyne miejsce, w którym
        # czytane są wszystkie payloady; po jednym naraz, żeby nie trzymać całej bazy w pamięci.
        ids = [str(row[0]) for row in connection.execute("SELECT audit_id FROM audit_snapshots")]
        for audit_id in ids:
            row = connection.execute(
                "SELECT target, site_name, domain, payload, checksum FROM audit_snapshots "
                "WHERE audit_id=?",
                (audit_id,),
            ).fetchone()
            group = group_key_for(str(row["domain"]), str(row["site_name"]), str(row["target"]))
            values: tuple[Any, ...] = (group, "[]", 0, 0, INTEGRITY_CORRUPT)
            payload = str(row["payload"])
            try:
                if snapshot_checksum(payload) != row["checksum"]:
                    raise SnapshotValidationError("niezgodna suma kontrolna")
                categories, findings, critical, group = _metadata(snapshot_from_json(payload))
                values = (group, categories, findings, critical, INTEGRITY_OK)
            except SnapshotValidationError as exc:
                log.warning("Migracja historii: rekord %s jest uszkodzony (%s)", audit_id, exc)
            connection.execute(_METADATA_INSERT_V2, (audit_id, *values))

    def _migrate_to_4(self, connection: sqlite3.Connection) -> None:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(audit_metadata)")}
        for column, statement in zip(
            ("problem_count", "critical_problem_count"), _MIGRATION_4, strict=True
        ):
            if (
                column not in columns
            ):  # migracja jest idempotentna (np. po ręcznym cofnięciu wersji)
                connection.execute(statement)
        ids = [
            str(row[0])
            for row in connection.execute(
                "SELECT audit_id FROM audit_metadata WHERE integrity=?", (INTEGRITY_OK,)
            )
        ]
        for audit_id in ids:
            row = connection.execute(
                "SELECT payload, checksum FROM audit_snapshots WHERE audit_id=?", (audit_id,)
            ).fetchone()
            if row is None:
                continue
            payload = str(row["payload"])
            try:
                if snapshot_checksum(payload) != row["checksum"]:
                    raise SnapshotValidationError("niezgodna suma kontrolna")
                problems, critical = problem_counts(snapshot_from_json(payload))
            except SnapshotValidationError as exc:
                log.warning("Migracja historii: rekord %s jest uszkodzony (%s)", audit_id, exc)
                continue
            connection.execute(
                "UPDATE audit_metadata SET problem_count=?, critical_problem_count=? "
                "WHERE audit_id=?",
                (problems, critical, audit_id),
            )

    @property
    def schema_version(self) -> int:
        """Wersja schematu bazy SQLite (``PRAGMA user_version``)."""
        with self._connect() as connection:
            return int(connection.execute("PRAGMA user_version").fetchone()[0])

    # --- zapis i odczyt pełnego snapshotu ------------------------------------------------------

    def save(self, snapshot: AuditSnapshot) -> None:
        if snapshot.schema_version != HISTORY_SCHEMA_VERSION:
            raise SnapshotValidationError("Snapshot ma niezgodną wersję schematu historii.")
        payload = snapshot_json(snapshot)
        categories, findings, critical, group = _metadata(snapshot)
        problems, critical_problems = problem_counts(snapshot)
        values = (
            snapshot.audit_id,
            snapshot.created_at.isoformat(),
            snapshot.finished_at.isoformat(),
            snapshot.target,
            snapshot.site_name,
            snapshot.domain,
            snapshot.audit_kind,
            snapshot.overall_score,
            snapshot.priority_count("p1"),
            snapshot.priority_count("p2"),
            len(snapshot.quick_wins),
            snapshot.analysed_pages,
            snapshot.duration_s,
            snapshot.app_version,
            snapshot.status.value,
            snapshot.schema_version,
            snapshot.snapshot_version,
            payload,
            snapshot_checksum(payload),
        )
        placeholders = ", ".join("?" for _ in values)
        with self._connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute(
                    f"INSERT INTO audit_snapshots ({_INSERT_COLUMNS}) "  # nosec B608
                    f"VALUES ({placeholders})",
                    values,
                )
                connection.execute(
                    _METADATA_INSERT,
                    (
                        snapshot.audit_id,
                        group,
                        categories,
                        findings,
                        critical,
                        INTEGRITY_OK,
                        problems,
                        critical_problems,
                    ),
                )
                connection.commit()
            except sqlite3.DatabaseError:
                connection.rollback()
                raise

    def get(self, audit_id: str) -> AuditSnapshot | None:
        """Pełny snapshot z weryfikacją sumy kontrolnej (otwarcie, porównanie, eksport)."""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT payload, checksum FROM audit_snapshots WHERE audit_id=?", (audit_id,)
            ).fetchone()
        if row is None:
            return None
        payload = str(row["payload"])
        if snapshot_checksum(payload) != row["checksum"]:
            self._mark_corrupt(audit_id, "niezgodna suma kontrolna")
            raise CorruptSnapshotError(f"Snapshot {audit_id} ma niezgodną sumę kontrolną.")
        try:
            return snapshot_from_json(payload)
        except SnapshotValidationError as exc:
            self._mark_corrupt(audit_id, str(exc))
            raise CorruptSnapshotError(f"Snapshot {audit_id} jest uszkodzony: {exc}") from exc

    def _mark_corrupt(self, audit_id: str, reason: str) -> None:
        """Oznacza rekord jako uszkodzony (bez usuwania i bez zmiany payloadu)."""
        log.warning("Uszkodzony snapshot historii %s: %s", audit_id, reason)
        self._corrupt.add(audit_id)
        try:
            with self._connect() as connection:
                connection.execute(
                    "UPDATE audit_metadata SET integrity=? WHERE audit_id=?",
                    (INTEGRITY_CORRUPT, audit_id),
                )
                connection.commit()
        except HistoryError as exc:
            log.warning("Nie udało się oznaczyć rekordu %s jako uszkodzonego: %s", audit_id, exc)

    # --- lista i metadane (bez payloadu) -------------------------------------------------------

    def list(self, filters: HistoryFilters | None = None) -> tuple[SnapshotSummary, ...]:
        query = filters or HistoryFilters()
        where: list[str] = []
        values: list[object] = []
        if query.search:
            where.append(
                "(LOWER(s.target) LIKE ? OR LOWER(s.site_name) LIKE ? OR LOWER(s.domain) LIKE ?)"
            )
            token = f"%{query.search.strip().lower()}%"
            values.extend((token, token, token))
        if query.domain:
            where.append(f"{_GROUP}=?")
            values.append(query.domain)
        if query.audit_kind:
            where.append("s.audit_kind=?")
            values.append(query.audit_kind)
        if query.minimum_score is not None:
            where.append("s.overall_score>=?")
            values.append(query.minimum_score)
        if query.maximum_score is not None:
            where.append("s.overall_score<=?")
            values.append(query.maximum_score)
        if query.has_p1 is not None:
            where.append("s.p1_count>0" if query.has_p1 else "s.p1_count=0")
        columns = {
            "date": "s.finished_at",
            "score": "s.overall_score",
            "domain": _GROUP,
            "pages": "s.analysed_pages",
        }
        order = columns.get(query.sort_by, "s.finished_at")
        sql = f"SELECT {_SUMMARY_COLUMNS} FROM {_FROM}"  # nosec B608
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += f" ORDER BY {order} {'DESC' if query.descending else 'ASC'}, s.audit_id ASC"
        if query.limit is not None:
            sql += " LIMIT ?"
            values.append(max(0, query.limit))
        with self._connect() as connection:
            rows = connection.execute(sql, values).fetchall()
        result: list[SnapshotSummary] = []
        for row in rows:
            audit_id = str(row["audit_id"])
            try:
                result.append(
                    SnapshotSummary(
                        audit_id,
                        str(row["target"]),
                        str(row["site_name"]),
                        str(row["domain"]),
                        str(row["audit_kind"]),
                        datetime.fromisoformat(str(row["finished_at"])),
                        row["overall_score"],
                        _categories(str(row["categories_json"])),
                        int(row["p1_count"]),
                        int(row["p2_count"]),
                        int(row["quick_win_count"]),
                        int(row["analysed_pages"]),
                        float(row["duration_s"]),
                        str(row["app_version"]),
                        str(row["status"]),
                        int(row["findings_count"]),
                        int(row["critical_count"]),
                        row["integrity"] == INTEGRITY_CORRUPT or audit_id in self._corrupt,
                        int(row["problem_count"]),
                        int(row["critical_problem_count"]),
                    )
                )
            except (TypeError, ValueError) as exc:
                # Uszkodzone metadane jednego rekordu nie blokują listy; rekord nie jest usuwany.
                log.warning(
                    "Pominięto rekord historii %s z uszkodzonymi metadanymi: %s", audit_id, exc
                )
        return tuple(result)

    def list_audits(self) -> tuple[AuditSummary, ...]:
        """Kontrakt Dashboardu – wyłącznie z metadanych; uszkodzone rekordy są pomijane."""
        categories = {
            "seo": AuditCategory.SEO,
            "performance": AuditCategory.PERFORMANCE,
            "accessibility": AuditCategory.ACCESSIBILITY,
            "ux": AuditCategory.UX,
        }
        output: list[AuditSummary] = []
        for item in self.list():
            if item.corrupt:
                log.info("Dashboard: pominięto uszkodzony audyt %s", item.audit_id)
                continue
            try:
                kind = AuditKind(item.audit_kind)
            except ValueError:
                log.warning(
                    "Dashboard: nieznany rodzaj audytu %s w %s", item.audit_kind, item.audit_id
                )
                continue
            output.append(
                AuditSummary(
                    item.audit_id,
                    item.target,
                    kind,
                    item.finished_at,
                    item.overall_score or 0,
                    item.problem_count,
                    item.critical_problem_count,
                    tuple(
                        CategoryScore(categories[score.key], score.score)
                        for score in item.categories
                        if score.key in categories and score.score is not None
                    ),
                )
            )
        return tuple(output)

    def domains(self) -> tuple[str, ...]:
        """Grupy historii (domeny witryn oraz nazwy źródeł audytów HTML)."""
        with self._connect() as connection:
            rows = connection.execute(
                f"SELECT DISTINCT grp FROM (SELECT {_GROUP} AS grp "  # nosec B608
                f"FROM {_FROM}) "
                "WHERE grp<>'' ORDER BY grp"
            ).fetchall()
        return tuple(str(row[0]) for row in rows)

    def previous(self, audit_id: str) -> AuditSnapshot | None:
        """Bezpośrednio wcześniejszy, poprawny audyt tej samej grupy i rodzaju (uszkodzone
        rekordy są pomijane z wpisem w dzienniku)."""
        with self._connect() as connection:
            current = connection.execute(
                f"SELECT {_GROUP} AS grp, s.audit_kind, s.finished_at "  # nosec B608
                f"FROM {_FROM} "
                "WHERE s.audit_id=?",
                (audit_id,),
            ).fetchone()
            if current is None:
                return None
            rows = connection.execute(
                f"SELECT s.audit_id FROM {_FROM} "  # nosec B608
                f"WHERE {_GROUP}=? AND s.audit_kind=? "
                "AND s.finished_at<? AND s.audit_id<>? ORDER BY s.finished_at DESC",
                (current["grp"], current["audit_kind"], current["finished_at"], audit_id),
            ).fetchall()
        for row in rows:
            try:
                return self.get(str(row[0]))
            except CorruptSnapshotError:
                continue
        return None

    def count_group(self, group_key: str) -> int:
        with self._connect() as connection:
            row = connection.execute(
                f"SELECT COUNT(*) FROM {_FROM} "  # nosec B608
                f"WHERE {_GROUP}=?",
                (group_key,),
            ).fetchone()
        return int(row[0])

    # --- usuwanie, eksport, import -------------------------------------------------------------

    def delete(self, audit_id: str) -> bool:
        with self._connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                cursor = connection.execute(
                    "DELETE FROM audit_snapshots WHERE audit_id=?", (audit_id,)
                )
                connection.commit()
                self._corrupt.discard(audit_id)
                return cursor.rowcount > 0
            except sqlite3.DatabaseError:
                connection.rollback()
                raise

    def delete_group(self, group_key: str) -> int:
        """Usuwa wszystkie audyty grupy: domeny witryny albo źródła audytu HTML."""
        if not group_key:
            return 0
        with self._connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                # Metadane znikają razem z rekordem (ON DELETE CASCADE).
                cursor = connection.execute(
                    "DELETE FROM audit_snapshots WHERE audit_id IN "  # nosec B608
                    f"(SELECT s.audit_id FROM {_FROM} WHERE {_GROUP}=?)",
                    (group_key,),
                )
                connection.commit()
                return cursor.rowcount
            except sqlite3.DatabaseError:
                connection.rollback()
                raise

    def delete_domain(self, domain: str) -> int:
        """Zgodność wsteczna: domena witryny jest kluczem jej grupy."""
        return self.delete_group(domain)

    def export_json(self, audit_id: str, path: Path) -> None:
        snapshot = self.get(audit_id)
        if snapshot is None:
            raise SnapshotValidationError("Nie znaleziono audytu do eksportu.")
        payload = snapshot_json(snapshot)
        envelope = {
            "format": "audyt-stron-snapshot",
            "schema_version": HISTORY_SCHEMA_VERSION,
            "checksum": snapshot_checksum(payload),
            "snapshot": json.loads(payload),
        }
        path.write_text(json.dumps(envelope, ensure_ascii=False, indent=2), encoding="utf-8")

    def import_json(self, path: Path) -> AuditSnapshot:
        try:
            envelope = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise SnapshotValidationError(f"Nie można odczytać importu: {exc}") from exc
        if not isinstance(envelope, dict) or envelope.get("format") != "audyt-stron-snapshot":
            raise SnapshotValidationError("Plik nie jest eksportem snapshotu Audytowanie Stron.")
        if envelope.get("schema_version") != HISTORY_SCHEMA_VERSION:
            raise SnapshotValidationError("Nieobsługiwana wersja schematu importu.")
        payload = json.dumps(
            envelope.get("snapshot"), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        if snapshot_checksum(payload) != envelope.get("checksum"):
            raise SnapshotValidationError("Suma kontrolna importu jest nieprawidłowa.")
        snapshot = snapshot_from_json(payload)
        self.save(snapshot)
        return snapshot

    # --- analizy AI (Etap 21) ------------------------------------------------------------------
    # Repozytorium przechowuje gotowy JSON rekordu analizy z sumą kontrolną; format rekordu zna
    # warstwa AI (``AIAnalysisRecord``), dzięki czemu historia nie zależy od modułów AI.

    def save_ai(self, audit_id: str, scope: str, payload: str) -> None:
        """Zapisuje (albo zastępuje) analizę AI audytu dla danego zakresu."""
        with self._connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                exists = connection.execute(
                    "SELECT 1 FROM audit_snapshots WHERE audit_id=?", (audit_id,)
                ).fetchone()
                if exists is None:
                    raise SnapshotValidationError("Nie znaleziono audytu dla analizy AI.")
                connection.execute(
                    "INSERT OR REPLACE INTO audit_ai (audit_id, scope, updated_at, payload, "
                    "checksum) VALUES (?, ?, ?, ?, ?)",
                    (
                        audit_id,
                        scope,
                        datetime.now().astimezone().isoformat(),
                        payload,
                        snapshot_checksum(payload),
                    ),
                )
                connection.commit()
            except (sqlite3.DatabaseError, HistoryError):
                connection.rollback()
                raise

    def get_ai(self, audit_id: str, scope: str) -> str | None:
        """JSON zapisanej analizy AI albo ``None`` (brak analizy lub uszkodzony zapis)."""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT payload, checksum FROM audit_ai WHERE audit_id=? AND scope=?",
                (audit_id, scope),
            ).fetchone()
        if row is None:
            return None
        payload = str(row["payload"])
        if snapshot_checksum(payload) != row["checksum"]:
            # Uszkodzona analiza nie narusza audytu – jest tylko pomijana (bez usuwania).
            log.warning("Uszkodzony zapis analizy AI %s (%s) – pominięto", audit_id, scope)
            return None
        return payload

    def ai_scopes(self, audit_id: str) -> tuple[str, ...]:
        """Zakresy zapisanych analiz AI audytu."""
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT scope FROM audit_ai WHERE audit_id=? ORDER BY scope", (audit_id,)
            ).fetchall()
        return tuple(str(row[0]) for row in rows)

    def delete_ai(self, audit_id: str, scope: str) -> bool:
        with self._connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                cursor = connection.execute(
                    "DELETE FROM audit_ai WHERE audit_id=? AND scope=?", (audit_id, scope)
                )
                connection.commit()
                return cursor.rowcount > 0
            except sqlite3.DatabaseError:
                connection.rollback()
                raise

    def integrity_check(self) -> bool:
        with self._connect() as connection:
            return connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
