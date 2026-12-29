"""Etap 21: przebieg analizy AI audytu – kontekst → jedno zapytanie → walidacja → rekord.

Analiza powstaje dopiero z gotowego, zapisanego wyniku audytu i nigdy go nie zmienia. Każdy błąd
AI (brak klucza, zły klucz, brak środków, limit, awaria, sieć, czas, anulowanie, niepoprawna
odpowiedź) zamienia się w rekord ze statusem i bezpiecznym komunikatem – audyt, historia i
raporty deterministyczne działają dalej. Bez klucza nie jest wysyłane żadne zapytanie. Używany
jest wyłącznie provider z ``AISelection`` – nie ma przełączenia na innego providera.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterable
from datetime import datetime, timezone

from audyt_stron.core.ai.analysis import (
    AUDIT_SCOPE,
    AIAnalysis,
    AIAnalysisRecord,
    AIAnalysisStatus,
    comparison_scope,
    parse_analysis,
    unverified_claims,
)
from audyt_stron.core.ai.audit_context import AIContextLimits, build_audit_context
from audyt_stron.core.ai.config import AITimeouts, RetryPolicy
from audyt_stron.core.ai.errors import AICancelledError, AIError
from audyt_stron.core.ai.http import Transport
from audyt_stron.core.ai.models import AISelection, TokenUsage
from audyt_stron.core.ai.presentation import error_message, missing_key_message
from audyt_stron.core.ai.prompts import PROMPT_VERSION, analysis_request
from audyt_stron.core.ai.registry import ProviderRegistry, default_registry
from audyt_stron.core.ai.secrets import APIKey, CredentialSource
from audyt_stron.core.ai.service import AISession
from audyt_stron.core.cancellation import CancelToken
from audyt_stron.core.comparison.models import ComparisonResult
from audyt_stron.core.history.models import AuditSnapshot

log = logging.getLogger(__name__)


def run_analysis(
    snapshot: AuditSnapshot,
    selection: AISelection,
    credentials: APIKey | CredentialSource | None,
    *,
    comparison: ComparisonResult | None = None,
    secrets: Iterable[str] = (),
    registry: ProviderRegistry | None = None,
    transport: Transport | None = None,
    timeouts: AITimeouts | None = None,
    retry: RetryPolicy | None = None,
    base_url: str = "",
    cancel: CancelToken | None = None,
    limits: AIContextLimits | None = None,
) -> AIAnalysisRecord:
    """Jedna analiza AI zapisanego audytu (albo porównania) wybranym providerem."""
    registry = registry or default_registry()
    spec = registry.get(selection.provider_id)
    scope = comparison_scope(comparison.before.audit_id) if comparison is not None else AUDIT_SCOPE
    started = time.monotonic()

    def record(
        status: AIAnalysisStatus,
        *,
        analysis: AIAnalysis | None = None,
        usage: TokenUsage | None = None,
        calls: int = 0,
        context_stats: tuple[tuple[str, int], ...] = (),
        warnings: tuple[str, ...] = (),
        error_code: str = "",
        error_title: str = "",
        error_message: str = "",
        error_action: str = "",
    ) -> AIAnalysisRecord:
        return AIAnalysisRecord(
            audit_id=snapshot.audit_id,
            scope=scope,
            selection=selection,
            status=status,
            generated_at=datetime.now(timezone.utc).astimezone(),
            analysis=analysis,
            usage=usage or TokenUsage(),
            calls=calls,
            duration_ms=(time.monotonic() - started) * 1000,
            prompt_version=PROMPT_VERSION,
            context_stats=context_stats,
            warnings=warnings,
            error_code=error_code,
            error_title=error_title,
            error_message=error_message,
            error_action=error_action,
        )

    key = (
        credentials.api_key(spec.provider_id)
        if isinstance(credentials, CredentialSource)
        else credentials
    )
    if key is None:
        message = missing_key_message(spec.account_name)
        log.info(
            "Analiza AI %s: brak klucza %s – bez zapytania", snapshot.audit_id, spec.account_name
        )
        return record(
            message.status,
            error_code=message.code,
            error_title=message.title,
            error_message=message.message,
            error_action=message.action,
        )
    if cancel is not None and cancel.cancelled:
        message = error_message(AICancelledError(spec.provider_id, "anulowano"), spec.account_name)
        return record(
            message.status,
            error_code=message.code,
            error_title=message.title,
            error_message=message.message,
            error_action=message.action,
        )
    context = build_audit_context(
        snapshot, comparison=comparison, secrets=(*secrets, key.reveal()), limits=limits
    )
    stats = context.stats
    usage, calls = TokenUsage(), 0
    try:
        session = AISession.start(
            selection,
            key,
            registry=registry,
            transport=transport,
            timeouts=timeouts,
            retry=retry,
            base_url=base_url,
        )
        calls = 1  # próba wywołania (liczba prób HTTP znana jest dopiero z odpowiedzi)
        response = session.generate(analysis_request(context), cancel=cancel)
        usage, calls = session.usage, response.attempts
        analysis, warnings = parse_analysis(
            response.data, provider_id=spec.provider_id, comparison_expected=context.is_comparison
        )
    except AIError as error:
        message = error_message(error, spec.account_name)
        log.info(
            "Analiza AI %s (%s): %s – %s",
            snapshot.audit_id,
            selection.label,
            message.status.value,
            message.code,
        )
        return record(
            message.status,
            usage=usage,
            calls=calls,
            context_stats=stats,
            error_code=message.code,
            error_title=message.title,
            error_message=message.message,
            error_action=message.action,
        )
    claims = unverified_claims(analysis, context.to_json())
    log.info(
        "Analiza AI %s (%s): gotowa, tokeny %s, próby %d",
        snapshot.audit_id,
        selection.label,
        response.usage.total_tokens,
        response.attempts,
    )
    return record(
        AIAnalysisStatus.READY,
        analysis=analysis,
        usage=usage,
        calls=calls,
        context_stats=stats,
        warnings=(*warnings, *claims),
    )


def error_record(
    snapshot: AuditSnapshot,
    selection: AISelection,
    error: BaseException,
    *,
    comparison: ComparisonResult | None = None,
    registry: ProviderRegistry | None = None,
) -> AIAnalysisRecord:
    """Rekord analizy zakończonej przed zapytaniem albo nieoczekiwanym błędem (bez szczegółów
    technicznych – te trafiają tylko do dziennika aplikacji)."""
    spec = (registry or default_registry()).get(selection.provider_id)
    message = error_message(error, spec.account_name)
    return AIAnalysisRecord(
        audit_id=snapshot.audit_id,
        scope=comparison_scope(comparison.before.audit_id)
        if comparison is not None
        else AUDIT_SCOPE,
        selection=selection,
        status=message.status,
        generated_at=datetime.now(timezone.utc).astimezone(),
        prompt_version=PROMPT_VERSION,
        error_code=message.code,
        error_title=message.title,
        error_message=message.message,
        error_action=message.action,
    )
