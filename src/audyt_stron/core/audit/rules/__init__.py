"""Rejestr reguł audytu HTML.

Import modułów tematycznych rejestruje ich reguły w ``RULES`` (dekorator ``@rule``). Nowa
reguła = funkcja z dekoratorem w odpowiednim module – silnik uruchomi ją automatycznie.
"""

from audyt_stron.core.audit.rules import (  # noqa: F401  (import rejestruje reguły)
    content,
    content_seo,
    forms,
    headings,
    http,
    images,
    links,
    meta,
    semantics,
    technical,
    technical_html,
)
from audyt_stron.core.audit.rules.base import RULES, Outcome, Rule, RuleContext

__all__ = ["RULES", "Outcome", "Rule", "RuleContext"]
