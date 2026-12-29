"""Formatowanie tekstów interfejsu po polsku: liczebniki, daty względne i adresy."""

from __future__ import annotations

from datetime import datetime

from audyt_stron.core.models import AuditKind, AuditSummary
from audyt_stron.core.text import plural_pl

_MONTHS = ("sty", "lut", "mar", "kwi", "maj", "cze", "lip", "sie", "wrz", "paź", "lis", "gru")


def count_pl(count: int, one: str, few: str, many: str) -> str:
    return f"{format_number(count)} {plural_pl(count, one, few, many)}"


def format_number(value: int) -> str:
    """Grupuje tysiące twardą spacją, jak w polskiej typografii: 12 480."""
    return f"{value:,}".replace(",", " ")


def format_size(size: int) -> str:
    """Rozmiar danych: „512 bajtów”, „12,4 KB”, „1,2 MB”."""
    if size < 1024:
        return count_pl(size, "bajt", "bajty", "bajtów")
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB".replace(".", ",")
    return f"{size / 1024 / 1024:.1f} MB".replace(".", ",")


def format_relative_datetime(moment: datetime, now: datetime) -> str:
    """„Dzisiaj, 14:32”, „Wczoraj, 09:10”, „3 dni temu” albo „12 wrz 2026”."""
    days = (now.date() - moment.date()).days
    if days <= 0:
        return f"Dzisiaj, {moment:%H:%M}"
    if days == 1:
        return f"Wczoraj, {moment:%H:%M}"
    if days < 7:
        return f"{days} dni temu"
    return f"{moment.day} {_MONTHS[moment.month - 1]} {moment.year}"


def format_full_datetime(moment: datetime) -> str:
    return f"{moment:%d.%m.%Y, %H:%M}"


def display_target(audit: AuditSummary) -> str:
    """Adres bez schematu (czytelniejszy na listach) albo nazwa pliku HTML."""
    if audit.kind is AuditKind.URL:
        return audit.target.split("://", 1)[-1].rstrip("/")
    return audit.target
