"""Rejestr providerów AI (Etap 20): Gemini (domyślny) i DeepSeek (alternatywny).

Rejestr zna klasy adapterów i ich modele. Kolejny provider to nowa podklasa ``AIProvider`` i
jedno ``register`` – bez zmian w istniejących adapterach i w warstwie wspólnej. Z rejestru
powstaje ``AISelection`` (wybór domyślny albo wybrany przed audytem) i provider dla dokładnie
tego wyboru.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from audyt_stron.core.ai.config import AITimeouts, ProviderConfig, RetryPolicy
from audyt_stron.core.ai.deepseek import DeepSeekProvider
from audyt_stron.core.ai.errors import AIModelUnavailableError
from audyt_stron.core.ai.gemini import GeminiProvider
from audyt_stron.core.ai.http import Transport
from audyt_stron.core.ai.models import AISelection, ModelInfo
from audyt_stron.core.ai.provider import AIProvider
from audyt_stron.core.ai.secrets import APIKey, CredentialSource

DEFAULT_PROVIDER_ID = GeminiProvider.provider_id
ALTERNATIVE_PROVIDER_ID = DeepSeekProvider.provider_id


class UnknownProviderError(LookupError):
    """Provider nie jest zarejestrowany."""


@dataclass(frozen=True)
class ProviderSpec:
    """Opis zarejestrowanego providera (do list wyboru w interfejsie)."""

    provider_class: type[AIProvider]

    @property
    def provider_id(self) -> str:
        return self.provider_class.provider_id

    @property
    def display_name(self) -> str:
        return self.provider_class.display_name

    @property
    def account_name(self) -> str:
        return self.provider_class.account_name

    @property
    def models(self) -> tuple[ModelInfo, ...]:
        return self.provider_class.models

    @property
    def default_model(self) -> ModelInfo:
        return next(
            item for item in self.models if item.model_id == self.provider_class.default_model_id
        )

    def model(self, model_id: str) -> ModelInfo | None:
        return next((item for item in self.models if item.model_id == model_id), None)


class ProviderRegistry:
    def __init__(
        self, providers: Iterable[type[AIProvider]] = (), *, default: str | None = None
    ) -> None:
        self._specs: dict[str, ProviderSpec] = {}
        for provider in providers:
            self.register(provider)
        self._default = default

    def register(self, provider_class: type[AIProvider]) -> ProviderSpec:
        spec = ProviderSpec(provider_class)
        if spec.provider_id in self._specs:
            raise ValueError(f"Provider {spec.provider_id!r} jest już zarejestrowany.")
        if spec.model(provider_class.default_model_id) is None:
            raise ValueError(f"Model domyślny providera {spec.provider_id!r} nie jest znany.")
        self._specs[spec.provider_id] = spec
        return spec

    @property
    def providers(self) -> tuple[ProviderSpec, ...]:
        return tuple(self._specs.values())

    @property
    def default_provider(self) -> ProviderSpec:
        if not self._specs:
            raise UnknownProviderError("Brak zarejestrowanych providerów AI.")
        return self.get(self._default) if self._default else next(iter(self._specs.values()))

    def get(self, provider_id: str) -> ProviderSpec:
        try:
            return self._specs[provider_id]
        except KeyError:
            raise UnknownProviderError(f"Nieznany provider AI: {provider_id!r}") from None

    def validate_model(self, provider_id: str, model_id: str) -> ModelInfo:
        spec = self.get(provider_id)
        info = spec.model(model_id)
        if info is None:
            raise AIModelUnavailableError(
                provider_id,
                f"Model {model_id!r} nie jest obsługiwany przez {spec.display_name}.",
                code="unknown_model",
            )
        return info

    def selection(self, provider_id: str | None = None, model_id: str | None = None) -> AISelection:
        """Wybór AI: domyślny provider i model albo wskazane (np. przed konkretnym audytem)."""
        spec = self.get(provider_id) if provider_id else self.default_provider
        info = self.validate_model(spec.provider_id, model_id or spec.default_model.model_id)
        return AISelection(spec.provider_id, info.model_id, spec.display_name, info.display_name)

    def create(
        self,
        selection: AISelection,
        api_key: APIKey | CredentialSource | None,
        *,
        transport: Transport | None = None,
        timeouts: AITimeouts | None = None,
        retry: RetryPolicy | None = None,
        base_url: str = "",
        rng: random.Random | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> AIProvider:
        """Provider skonfigurowany dla dokładnie jednego wyboru (bez zapasowego providera)."""
        spec = self.get(selection.provider_id)
        self.validate_model(selection.provider_id, selection.model_id)
        key = (
            api_key.api_key(spec.provider_id) if isinstance(api_key, CredentialSource) else api_key
        )
        config = ProviderConfig(
            api_key=key,
            model_id=selection.model_id,
            base_url=base_url,
            timeouts=timeouts or AITimeouts(),
            retry=retry or RetryPolicy(),
        )
        return spec.provider_class(config, transport=transport, rng=rng, sleep=sleep)


def default_registry() -> ProviderRegistry:
    """Rejestr startowy: Gemini (domyślny) i DeepSeek (alternatywny)."""
    return ProviderRegistry((GeminiProvider, DeepSeekProvider), default=DEFAULT_PROVIDER_ID)
