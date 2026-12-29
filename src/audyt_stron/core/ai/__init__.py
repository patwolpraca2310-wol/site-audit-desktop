"""Etap 20: warstwa providerów AI (infrastruktura – bez treści AI w raportach i audycie).

* ``models`` – ``AISelection``, ``AIRequest``, ``AIResponse``, ``TokenUsage``,
  ``ModelCapabilities``, ``ModelInfo``, ``ProviderStatus``, ``ConnectionCheck``,
* ``errors`` – wspólna hierarchia błędów (``AIError`` …), bez sekretów,
* ``secrets`` – ``APIKey`` (maskowany, nieserializowalny) i źródła kluczy,
* ``config`` – timeouty, polityka ponowień, konfiguracja providera,
* ``http`` – minimalny klient HTTP (biblioteka standardowa) z anulowaniem,
* ``provider`` – wspólny interfejs ``AIProvider`` (retry, timeout, anulowanie, błędy),
* ``gemini`` / ``deepseek`` – adaptery protokołów,
* ``registry`` – rejestr providerów (Gemini domyślny, DeepSeek alternatywny),
* ``service`` – ``AISession``: jeden audyt = jeden provider, bez automatycznego fallbacku.

Warstwa nie zależy od Qt ani od SDK providerów i nie zapisuje kluczy (Etap 22: Windows
Credential Manager przez ``CredentialSource``).
"""

from audyt_stron.core.ai.config import MAX_RETRIES_LIMIT, AITimeouts, ProviderConfig, RetryPolicy
from audyt_stron.core.ai.deepseek import DEEPSEEK_V4_1_FLASH, DeepSeekProvider
from audyt_stron.core.ai.errors import (
    AIAuthenticationError,
    AICancelledError,
    AIError,
    AIInsufficientBalanceError,
    AIInvalidRequestError,
    AIInvalidResponseError,
    AIModelUnavailableError,
    AINetworkError,
    AINotConfiguredError,
    AIProviderUnavailableError,
    AIRateLimitError,
    AITimeoutError,
    status_for,
)
from audyt_stron.core.ai.gemini import GEMINI_3_8_FLASH, GeminiProvider
from audyt_stron.core.ai.http import HttpRequest, HttpResponse, StdlibTransport, Transport
from audyt_stron.core.ai.models import (
    AI_SELECTION_VERSION,
    AIRequest,
    AIResponse,
    AISelection,
    ConnectionCheck,
    FinishReason,
    ModelCapabilities,
    ModelInfo,
    ProviderStatus,
    ResponseFormat,
    TokenUsage,
)
from audyt_stron.core.ai.provider import AIProvider
from audyt_stron.core.ai.registry import (
    ALTERNATIVE_PROVIDER_ID,
    DEFAULT_PROVIDER_ID,
    ProviderRegistry,
    ProviderSpec,
    UnknownProviderError,
    default_registry,
)
from audyt_stron.core.ai.secrets import (
    APIKey,
    CredentialSource,
    EnvironmentCredentials,
    StaticCredentials,
)
from audyt_stron.core.ai.service import AISession

__all__ = [
    "AI_SELECTION_VERSION",
    "ALTERNATIVE_PROVIDER_ID",
    "DEEPSEEK_V4_1_FLASH",
    "DEFAULT_PROVIDER_ID",
    "GEMINI_3_8_FLASH",
    "MAX_RETRIES_LIMIT",
    "AIAuthenticationError",
    "AICancelledError",
    "AIError",
    "AIInsufficientBalanceError",
    "AIInvalidRequestError",
    "AIInvalidResponseError",
    "AIModelUnavailableError",
    "AINetworkError",
    "AINotConfiguredError",
    "AIProvider",
    "AIProviderUnavailableError",
    "AIRateLimitError",
    "AIRequest",
    "AIResponse",
    "AISelection",
    "AISession",
    "AITimeoutError",
    "AITimeouts",
    "APIKey",
    "ConnectionCheck",
    "CredentialSource",
    "DeepSeekProvider",
    "EnvironmentCredentials",
    "FinishReason",
    "GeminiProvider",
    "HttpRequest",
    "HttpResponse",
    "ModelCapabilities",
    "ModelInfo",
    "ProviderConfig",
    "ProviderRegistry",
    "ProviderSpec",
    "ProviderStatus",
    "ResponseFormat",
    "RetryPolicy",
    "StaticCredentials",
    "StdlibTransport",
    "TokenUsage",
    "Transport",
    "UnknownProviderError",
    "default_registry",
    "status_for",
]
