"""Dane demonstracyjne do prezentacji interfejsu – zostaną zastąpione wynikami audytów.

Adresy korzystają z domen example.com/.org/.net zarezerwowanych do przykładów (RFC 2606).
"""

from __future__ import annotations

from datetime import datetime, timedelta

from audyt_stron.core.models import AuditCategory, AuditKind, AuditSummary, CategoryScore

_URL, _HTML = AuditKind.URL, AuditKind.HTML

# cel, rodzaj, ile godzin temu, wynik, problemy, krytyczne,
# wyniki obszarów: SEO, wydajność, dostępność, bezpieczeństwo
_DEMO_AUDITS = (
    ("https://sklep.example.com", _URL, 1.2, 87, 14, 1, (91, 78, 88, 92)),
    ("strona-glowna.html", _HTML, 5.7, 74, 23, 2, (80, 66, 71, 79)),
    ("https://blog.example.org", _URL, 27, 92, 6, 0, (95, 89, 94, 90)),
    ("https://www.example.net/oferta", _URL, 54, 68, 31, 4, (72, 55, 70, 75)),
    ("landing-promocja.html", _HTML, 74, 81, 12, 1, (84, 76, 83, 81)),
    ("https://docs.example.com", _URL, 121, 95, 3, 0, (97, 93, 96, 94)),
    ("https://sklep.example.com/koszyk", _URL, 148, 58, 42, 6, (63, 47, 60, 62)),
    ("kontakt.html", _HTML, 216, 89, 7, 0, (92, 85, 90, 89)),
    ("https://www.example.net", _URL, 269, 71, 25, 3, (75, 62, 73, 74)),
    ("https://blog.example.org/2026/wrzesien", _URL, 312, 84, 11, 1, (88, 79, 85, 84)),
    ("regulamin.html", _HTML, 410, 63, 28, 3, (69, 58, 61, 64)),
    ("https://app.example.com/login", _URL, 583, 77, 18, 2, (81, 70, 76, 81)),
)


class DemoAuditRepository:
    """Repozytorium z przykładowymi audytami; daty są liczone względem bieżącej chwili."""

    def __init__(self, now: datetime | None = None) -> None:
        reference = now or datetime.now()
        self._audits = tuple(
            AuditSummary(
                audit_id=f"demo-{index:02d}",
                target=target,
                kind=kind,
                finished_at=(reference - timedelta(hours=hours)).replace(second=0, microsecond=0),
                score=score,
                issues=issues,
                critical_issues=critical,
                category_scores=tuple(
                    CategoryScore(category, value)
                    for category, value in zip(
                        (item for item in AuditCategory if item is not AuditCategory.UX),
                        scores,
                        strict=True,
                    )
                ),
            )
            for index, (target, kind, hours, score, issues, critical, scores) in enumerate(
                _DEMO_AUDITS, start=1
            )
        )

    def list_audits(self) -> tuple[AuditSummary, ...]:
        return self._audits
