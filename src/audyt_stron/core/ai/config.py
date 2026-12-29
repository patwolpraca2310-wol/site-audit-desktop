"""Konfiguracja wywołań AI (Etap 20): timeouty, ostrożna polityka ponowień i dane providera."""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from audyt_stron.core.ai.secrets import APIKey

#: Twardy limit dodatkowych prób – więcej ponowień tylko zwiększa koszt i czas oczekiwania.
MAX_RETRIES_LIMIT = 2


@dataclass(frozen=True)
class AITimeouts:
    """Jawne limity czasu. Generowanie bez strumieniowania zwraca odpowiedź dopiero na końcu,
    więc ``read_s`` to najdłuższe oczekiwanie na odpowiedź (i na kolejne dane), a ``total_s`` –
    termin całego wywołania razem z ponowieniami. Żadne wywołanie nie czeka bez końca."""

    connect_s: float = 10.0
    read_s: float = 120.0
    total_s: float = 180.0

    def __post_init__(self) -> None:
        if min(self.connect_s, self.read_s, self.total_s) <= 0:
            raise ValueError("Limity czasu muszą być dodatnie.")


@dataclass(frozen=True)
class RetryPolicy:
    """Ponawianie wyłącznie błędów chwilowych (wybrane 429 i 5xx, reset połączenia): najwyżej
    ``max_retries`` dodatkowych prób z wykładniczym opóźnieniem i losowym rozrzutem (jitter)."""

    max_retries: int = MAX_RETRIES_LIMIT
    base_delay_s: float = 1.0
    max_delay_s: float = 8.0
    jitter: float = 0.25  # ± ułamek opóźnienia

    def __post_init__(self) -> None:
        if not 0 <= self.max_retries <= MAX_RETRIES_LIMIT:
            raise ValueError(f"Dozwolone są najwyżej {MAX_RETRIES_LIMIT} dodatkowe próby.")
        if self.base_delay_s < 0 or self.max_delay_s < self.base_delay_s:
            raise ValueError("Nieprawidłowe opóźnienia ponowień.")
        if not 0 <= self.jitter < 1:
            raise ValueError("Jitter musi być w zakresie 0–1.")

    def delay(
        self, attempt: int, rng: random.Random, retry_after_s: float | None = None
    ) -> float | None:
        """Opóźnienie przed ponowieniem nr ``attempt`` (od 0); ``None`` – nie ponawiać.

        ``Retry-After`` providera ma pierwszeństwo, ale dłuższy niż ``max_delay_s`` oznacza
        rezygnację z ponowienia (np. wyczerpany dzienny limit).
        """
        if attempt >= self.max_retries:
            return None
        if retry_after_s is not None:
            return retry_after_s if 0 <= retry_after_s <= self.max_delay_s else None
        base = min(self.max_delay_s, self.base_delay_s * 2**attempt)
        return max(0.0, base * (1 + rng.uniform(-self.jitter, self.jitter)))


@dataclass(frozen=True)
class ProviderConfig:
    """Konfiguracja jednego providera. ``repr`` nie ujawnia klucza (``APIKey``)."""

    api_key: APIKey | None = None
    model_id: str = ""  # puste – model domyślny providera
    base_url: str = ""  # puste – oficjalny adres API (inny tylko w testach: http://127.0.0.1)
    timeouts: AITimeouts = field(default_factory=AITimeouts)
    retry: RetryPolicy = field(default_factory=RetryPolicy)
