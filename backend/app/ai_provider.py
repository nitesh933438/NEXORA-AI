"""AI Model Provider Abstraction, Validated Model Selection, Timeouts & Controlled Retries
for NEXORA AI (Phase 25).

Design Principles:
- Clean provider interface (`BaseAIProvider`) centered on NEXORA's intended Google Gemini
  backend (`google-genai`), ready for future adapters without adding unnecessary paid SDKs.
- Strict API key handling from environment variables only (zero hardcoded keys, zero key logging).
- Validated model registry supporting current Gemini models while blocking deprecated models.
- Controlled exponential-backoff retries ONLY for transient retryable failures before stream
  emission begins; never retries mid-stream and never fabricates AI responses on provider failure.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
import os
import re
import threading
import time
from typing import Any, Callable, Iterable, Iterator, Optional, Sequence

logger = logging.getLogger("nexora.ai_provider")

PLACEHOLDER_API_KEYS: frozenset[str] = frozenset(
    {
        "",
        "YOUR_GEMINI_API_KEY",
        "PASTE_YOUR_GEMINI_API_KEY_HERE",
        "PASTE_YOUR_API_KEY_HERE",
        "PASTE_YOUR_NEW_GEMINI_API_KEY_HERE",
        "CHANGE_ME",
    }
)

# Deprecated models strictly rejected by configuration validation
DEPRECATED_GEMINI_MODELS: frozenset[str] = frozenset(
    {
        "gemini-1.5-flash",
        "gemini-1.5-flash-latest",
        "gemini-1.5-pro",
        "gemini-1.5-pro-latest",
        "gemini-pro",
        "gemini-pro-vision",
        "gemini-2.0-flash",
        "gemini-2.0-pro",
        "gemini-2.0-flash-thinking",
        "gemini-2.0-flash-exp",
        "gemini-2.5-flash",
        "gemini-2.5-pro",
        "gemini-2.5-flash-lite",
    }
)

# Supported validated models for NEXORA AI (active Gemini 4 / 3.x series)
DEFAULT_SUPPORTED_GEMINI_MODELS: tuple[str, ...] = (
    "gemini-4-hydrogen",
    "gemini-4-neon",
    "gemini-4-carbon",
    "gemini-4-argon",
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
)

MODEL_ALIASES: dict[str, str] = {
    "gemini flash": "gemini-4-hydrogen",
    "gemini 4 flash": "gemini-4-hydrogen",
    "gemini hydrogen": "gemini-4-hydrogen",
    "gemini 4 hydrogen": "gemini-4-hydrogen",
    "gemini 3.8 flash": "gemini-3.8-flash",
    "gemini 3.5 flash lite": "gemini-3.5-flash-lite",
    "gemini lite": "gemini-3.5-flash-lite",
    "flash lite": "gemini-3.5-flash-lite",
    "gemini pro": "gemini-4-neon",
    "gemini 4": "gemini-4-neon",
    "gemini neon": "gemini-4-neon",
    "gemini 4 neon": "gemini-4-neon",
    "gemini carbon": "gemini-4-carbon",
    "gemini 4 carbon": "gemini-4-carbon",
    "gemini argon": "gemini-4-argon",
    "gemini 4 argon": "gemini-4-argon",
}

GEMINI_4_SERIES_MODELS: frozenset[str] = frozenset(
    {
        "gemini-4-hydrogen",
        "gemini-4-neon",
        "gemini-4-carbon",
        "gemini-4-argon",
    }
)

# Only hydrogen and neon accept thinking_level="xhigh" on Gemini 4
GEMINI_4_XHIGH_MODELS: frozenset[str] = frozenset(
    {
        "gemini-4-hydrogen",
        "gemini-4-neon",
    }
)

# Gemini 3.x models accept thinking_level ("minimal", "low", "medium", "high")
GEMINI_3_THINKING_LEVEL_MODELS: frozenset[str] = frozenset(
    {
        "gemini-3.8-flash",
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
    }
)

# Error codes eligible for safe pre-emission model fallback (never auth_error or cancelled)
FALLBACK_TRIGGER_ERROR_CODES: frozenset[str] = frozenset(
    {
        "model_not_found",
        "rate_limited",
        "transient_unavailable",
        "timeout",
    }
)

DEFAULT_FALLBACK_CHAIN: tuple[str, ...] = (
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
    "gemini-4-carbon",
)

_KEY_REDACT_RE = re.compile(
    r"(AIza[0-9A-Za-z_-]{12,}|sk-[0-9A-Za-z_-]{12,}|ghp_[0-9A-Za-z_-]{12,}|Bearer\s+[0-9A-Za-z._-]{10,})",
    re.IGNORECASE,
)


def redact_provider_error_text(raw: str) -> str:
    """Redact potential API keys or bearer tokens from any upstream error string."""
    return _KEY_REDACT_RE.sub("[REDACTED]", raw or "")


class AIProviderError(RuntimeError):
    """Typed, safe provider error that never exposes credentials or fabricates responses."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 502,
        error_code: str = "provider_error",
        retryable: bool = False,
        provider: str = "gemini",
    ) -> None:
        super().__init__(redact_provider_error_text(message))
        self.status_code = status_code
        self.error_code = error_code
        self.retryable = retryable
        self.provider = provider
        self.safe_detail = redact_provider_error_text(message)


class ModelConfigurationError(ValueError):
    """Raised when configured model or provider selection fails validation."""


def classify_ai_exception(exc: BaseException, provider: str = "gemini") -> AIProviderError:
    """Classify an upstream provider exception into a typed, safe AIProviderError."""
    if isinstance(exc, AIProviderError):
        return exc

    raw = str(exc)
    upper = raw.upper()

    if (
        "API_KEY_INVALID" in upper
        or "INVALID API KEY" in upper
        or "PERMISSION_DENIED" in upper
        or "401" in raw
        or "403" in raw
    ):
        return AIProviderError(
            "AI provider rejected the configured API key or permissions. Verify GEMINI_API_KEY configuration.",
            status_code=502,
            error_code="auth_error",
            retryable=False,
            provider=provider,
        )

    if (
        "429" in raw
        or "RESOURCE_EXHAUSTED" in upper
        or "QUOTA" in upper
        or "RATE_LIMIT" in upper
        or "RATE LIMIT" in upper
    ):
        return AIProviderError(
            "Gemini API rate limit or quota exceeded. Please wait a moment and try again.",
            status_code=429,
            error_code="rate_limited",
            retryable=True,
            provider=provider,
        )

    if (
        isinstance(exc, TimeoutError)
        or "TIMEOUT" in upper
        or "TIMED OUT" in upper
        or "DEADLINE_EXCEEDED" in upper
    ):
        return AIProviderError(
            "AI service request timed out. Please try again.",
            status_code=504,
            error_code="timeout",
            retryable=True,
            provider=provider,
        )

    if "404" in raw or "NOT_FOUND" in upper or ("MODEL" in upper and "NOT FOUND" in upper):
        return AIProviderError(
            "The configured AI model is unavailable or unsupported by the provider.",
            status_code=502,
            error_code="model_not_found",
            retryable=False,
            provider=provider,
        )

    if (
        "503" in raw
        or "502" in raw
        or "500" in raw
        or "UNAVAILABLE" in upper
        or "OVERLOADED" in upper
        or "CONNECTION" in upper
        or "TEMPORARILY" in upper
    ):
        return AIProviderError(
            "AI provider is temporarily unavailable. Please retry shortly.",
            status_code=503,
            error_code="transient_unavailable",
            retryable=True,
            provider=provider,
        )

    return AIProviderError(
        "AI service request failed. Please try again.",
        status_code=502,
        error_code="provider_error",
        retryable=False,
        provider=provider,
    )


def _parse_env_float(name: str, default: float, *, minimum: float, maximum: float) -> float:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        val = float(raw)
    except ValueError:
        return default
    return max(minimum, min(maximum, val))


def _parse_env_int(name: str, default: int, *, minimum: int, maximum: int) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        val = int(raw)
    except ValueError:
        return default
    return max(minimum, min(maximum, val))


def get_allowed_gemini_models() -> tuple[str, ...]:
    """Return the validated model allowlist (default models + any safe explicit env additions)."""
    allowed = list(DEFAULT_SUPPORTED_GEMINI_MODELS)
    extra_raw = (os.getenv("NEXORA_ALLOWED_MODELS") or "").strip()
    if extra_raw:
        for item in extra_raw.split(","):
            candidate = item.strip()
            if (
                candidate
                and candidate.lower() not in DEPRECATED_GEMINI_MODELS
                and re.fullmatch(r"[a-zA-Z0-9._-]{3,80}", candidate)
                and candidate not in allowed
            ):
                allowed.append(candidate)
    return tuple(allowed)


def validate_model_name(raw_model: Optional[str], *, default_model: str = "gemini-4-hydrogen") -> str:
    """Validate and normalize a model name against deprecated and allowlisted model policies."""
    candidate = (raw_model or "").strip()
    if not candidate:
        return default_model

    lower = candidate.lower()
    if lower in MODEL_ALIASES:
        candidate = MODEL_ALIASES[lower]
        lower = candidate.lower()

    if lower in DEPRECATED_GEMINI_MODELS:
        raise ModelConfigurationError(
            f"Model '{candidate}' is deprecated and not permitted. Use one of: {', '.join(DEFAULT_SUPPORTED_GEMINI_MODELS)}."
        )

    allowed = get_allowed_gemini_models()
    if candidate not in allowed:
        raise ModelConfigurationError(
            f"Model '{candidate}' is not in the validated model allowlist ({', '.join(allowed)})."
        )
    return candidate


def _parse_env_bool(name: str, default: bool) -> bool:
    raw = (os.getenv(name) or "").strip().lower()
    if not raw:
        return default
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    return default


def _parse_env_model(name: str, fallback: str) -> str:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return fallback
    try:
        return validate_model_name(raw, default_model=fallback)
    except ModelConfigurationError as exc:
        logger.warning("Invalid %s configuration (%s); using fallback %s.", name, exc, fallback)
        return fallback


def _parse_env_fallback_models(primary_model: Optional[str] = None) -> tuple[str, ...]:
    raw = (os.getenv("NEXORA_FALLBACK_MODELS") or "").strip()
    candidates = [item.strip() for item in raw.split(",") if item.strip()] if raw else list(DEFAULT_FALLBACK_CHAIN)
    validated: list[str] = []
    for item in candidates:
        try:
            norm = validate_model_name(item)
        except ModelConfigurationError as exc:
            logger.warning("Skipping invalid fallback model '%s' (%s).", item, exc)
            continue
        if norm != primary_model and norm not in validated:
            validated.append(norm)
    return tuple(validated)


def normalize_thinking_level(model: str, requested_level: Optional[str]) -> Optional[str]:
    """Normalize a requested thinking level for a specific verified Gemini model family."""
    if not requested_level:
        return None
    level = str(requested_level).strip().lower()
    if level in {"", "none", "auto"}:
        return None

    if model in GEMINI_4_SERIES_MODELS:
        # Gemini 4 accepts low, medium, high; xhigh only on hydrogen/neon; NEVER minimal.
        if level == "minimal":
            return "low"
        if level == "xhigh":
            return "xhigh" if model in GEMINI_4_XHIGH_MODELS else "high"
        if level in {"low", "medium", "high"}:
            return level
        return "low"

    if model in GEMINI_3_THINKING_LEVEL_MODELS:
        if level == "xhigh":
            return "high"
        if level in {"minimal", "low", "medium", "high"}:
            return level
        return "low"

    return None


def build_thinking_config(
    model: str,
    thinking_level: Optional[str],
    *,
    types_module: Any = None,
) -> Any:
    """Build a model-family-compliant ThinkingConfig (or dict fallback when SDK types are absent).

    Official parameter rules enforced:
    - Gemini 4 models: use `thinking_level` (`low|medium|high` + `xhigh` only on hydrogen/neon);
      NEVER send `thinking_budget` or `thinking_level="minimal"`.
    - Gemini 3.x models: use `thinking_level` (`minimal|low|medium|high`).
    - Retired Gemini 2.5 models are rejected by model validation.
    """
    norm_level = normalize_thinking_level(model, thinking_level)
    if not norm_level:
        return None

    kwargs: dict[str, Any]
    if model in GEMINI_4_SERIES_MODELS or model in GEMINI_3_THINKING_LEVEL_MODELS:
        kwargs = {"thinking_level": norm_level}
    else:
        return None

    if types_module is not None and hasattr(types_module, "ThinkingConfig"):
        try:
            return types_module.ThinkingConfig(**kwargs)
        except Exception as exc:
            logger.warning("SDK ThinkingConfig rejected kwargs %s for %s: %s", kwargs, model, exc)
            return None
    return kwargs


@dataclass(frozen=True)
class ModelRoutingDecision:
    """Structured outcome of NEXORA's intelligent model router."""

    primary_model: str
    fallback_models: tuple[str, ...]
    routing_tier: str  # "explicit" | "configured" | "fast" | "standard" | "reasoning"
    task_complexity: str  # "simple" | "standard" | "complex"
    thinking_level: Optional[str]
    max_output_tokens: int
    reason: str

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "primary_model": self.primary_model,
            "fallback_models": list(self.fallback_models),
            "routing_tier": self.routing_tier,
            "task_complexity": self.task_complexity,
            "thinking_level": self.thinking_level,
            "max_output_tokens": self.max_output_tokens,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class AIProviderConfig:
    provider_name: str = "gemini"
    model_name: str = "gemini-4-hydrogen"
    timeout_seconds: float = 90.0
    max_retries: int = 2
    retry_base_seconds: float = 0.75
    max_output_tokens: int = 2048
    auto_routing: bool = True
    fast_model: str = "gemini-3.5-flash-lite"
    reasoning_model: str = "gemini-4-hydrogen"
    fallback_models: tuple[str, ...] = DEFAULT_FALLBACK_CHAIN

    @classmethod
    def from_env(cls) -> "AIProviderConfig":
        provider = (os.getenv("NEXORA_AI_PROVIDER") or "gemini").strip().lower() or "gemini"
        raw_model = os.getenv("GEMINI_MODEL", "gemini-4-hydrogen")
        try:
            validated_model = validate_model_name(raw_model)
        except ModelConfigurationError as exc:
            logger.warning("Invalid GEMINI_MODEL configuration (%s); falling back to gemini-4-hydrogen.", exc)
            validated_model = "gemini-4-hydrogen"
        auto_routing = _parse_env_bool("NEXORA_AUTO_MODEL_ROUTING", True)
        fast_model = _parse_env_model("NEXORA_MODEL_FAST", "gemini-3.5-flash-lite")
        reasoning_model = _parse_env_model("NEXORA_MODEL_REASONING", "gemini-4-hydrogen")
        fallback_models = _parse_env_fallback_models(primary_model=validated_model)
        return cls(
            provider_name=provider,
            model_name=validated_model,
            timeout_seconds=_parse_env_float("NEXORA_AI_TIMEOUT_SECONDS", 90.0, minimum=5.0, maximum=300.0),
            max_retries=_parse_env_int("NEXORA_AI_MAX_RETRIES", 2, minimum=0, maximum=4),
            retry_base_seconds=_parse_env_float("NEXORA_AI_RETRY_BASE_SECONDS", 0.75, minimum=0.05, maximum=10.0),
            max_output_tokens=_parse_env_int("NEXORA_AI_MAX_OUTPUT_TOKENS", 2048, minimum=128, maximum=8192),
            auto_routing=auto_routing,
            fast_model=fast_model,
            reasoning_model=reasoning_model,
            fallback_models=fallback_models,
        )


def _dedupe_fallbacks(primary_model: str, candidates: Sequence[str]) -> tuple[str, ...]:
    ordered: list[str] = []
    for item in candidates:
        try:
            norm = validate_model_name(item)
        except ModelConfigurationError:
            continue
        if norm != primary_model and norm not in ordered:
            ordered.append(norm)
    return tuple(ordered)


def route_model_for_task(
    *,
    config: AIProviderConfig,
    requested_model: Optional[str] = None,
    turn_analysis: Optional[dict[str, Any]] = None,
    research_mode: bool = False,
    has_attachments: bool = False,
    message_text: str = "",
) -> ModelRoutingDecision:
    """Select the optimal verified Gemini model, thinking level, token budget, and fallback chain.

    Rules:
    - Explicit user/API `requested_model` is always validated and respected first.
    - When `config.auto_routing` is disabled, stays on `config.model_name`.
    - When `config.auto_routing` is enabled, routes by verified task complexity:
      * complex (task planning, research mode, multimodal files, deep reasoning/coding) -> reasoning_model
      * simple (short greeting / quick lookup with no attachments or research) -> fast_model
      * standard -> config.model_name
    - Always attaches an ordered, validated fallback chain excluding the primary model.
    """
    analysis = turn_analysis or {}
    intent = str(analysis.get("intent") or "conversation")
    inferred_complexity = str(analysis.get("task_complexity") or "").strip().lower()
    clean_msg = (message_text or "").strip()

    if inferred_complexity not in {"simple", "standard", "complex"}:
        if research_mode or has_attachments or intent == "task_planning" or len(clean_msg) >= 320:
            inferred_complexity = "complex"
        elif (
            len(clean_msg) <= 45
            and intent in {"conversation", "question"}
            and not analysis.get("sensitive_action")
            and not analysis.get("suggested_tools")
        ):
            inferred_complexity = "simple"
        else:
            inferred_complexity = "standard"

    if research_mode or has_attachments or intent == "task_planning":
        inferred_complexity = "complex"

    base_fallbacks = list(config.fallback_models) + [
        config.model_name,
        config.reasoning_model,
        config.fast_model,
        *DEFAULT_FALLBACK_CHAIN,
    ]

    if requested_model and requested_model.strip():
        primary = validate_model_name(requested_model, default_model=config.model_name)
        raw_thinking = "medium" if inferred_complexity == "complex" else "low"
        norm_thinking = normalize_thinking_level(primary, raw_thinking)
        return ModelRoutingDecision(
            primary_model=primary,
            fallback_models=_dedupe_fallbacks(primary, base_fallbacks),
            routing_tier="explicit",
            task_complexity=inferred_complexity,
            thinking_level=norm_thinking,
            max_output_tokens=config.max_output_tokens,
            reason="Explicitly requested model validated against allowlist.",
        )

    if not config.auto_routing:
        primary = validate_model_name(config.model_name)
        raw_thinking = "medium" if inferred_complexity == "complex" else "low"
        return ModelRoutingDecision(
            primary_model=primary,
            fallback_models=_dedupe_fallbacks(primary, base_fallbacks),
            routing_tier="configured",
            task_complexity=inferred_complexity,
            thinking_level=normalize_thinking_level(primary, raw_thinking),
            max_output_tokens=config.max_output_tokens,
            reason="Auto model routing disabled; using configured default model.",
        )

    if inferred_complexity == "complex":
        primary = validate_model_name(config.reasoning_model, default_model=config.model_name)
        desired_thinking = "high" if (research_mode or intent == "task_planning") else "medium"
        max_tokens = min(8192, max(config.max_output_tokens, 3072))
        return ModelRoutingDecision(
            primary_model=primary,
            fallback_models=_dedupe_fallbacks(primary, base_fallbacks),
            routing_tier="reasoning",
            task_complexity="complex",
            thinking_level=normalize_thinking_level(primary, desired_thinking),
            max_output_tokens=max_tokens,
            reason="Routed to reasoning tier for complex planning, analysis, research, or multimodal turn.",
        )

    if inferred_complexity == "simple":
        primary = validate_model_name(config.fast_model, default_model=config.model_name)
        return ModelRoutingDecision(
            primary_model=primary,
            fallback_models=_dedupe_fallbacks(primary, base_fallbacks),
            routing_tier="fast",
            task_complexity="simple",
            thinking_level=normalize_thinking_level(primary, "minimal"),
            max_output_tokens=min(config.max_output_tokens, 1536),
            reason="Routed to fast tier for short, direct conversational turn.",
        )

    primary = validate_model_name(config.model_name)
    return ModelRoutingDecision(
        primary_model=primary,
        fallback_models=_dedupe_fallbacks(primary, base_fallbacks),
        routing_tier="standard",
        task_complexity="standard",
        thinking_level=normalize_thinking_level(primary, "low"),
        max_output_tokens=config.max_output_tokens,
        reason="Routed to standard configured model tier.",
    )


@dataclass(frozen=True)
class ProviderAvailability:
    provider: str
    configured: bool
    sdk_available: bool
    available: bool
    model: str
    timeout_seconds: float
    max_retries: int
    supported_models: tuple[str, ...] = field(default_factory=lambda: DEFAULT_SUPPORTED_GEMINI_MODELS)
    reason: Optional[str] = None
    auto_routing_enabled: bool = True
    fallback_models: tuple[str, ...] = DEFAULT_FALLBACK_CHAIN

    def to_public_dict(self) -> dict[str, Any]:
        """Return safe status payload for diagnostics/UI (never includes API keys or secrets)."""
        return {
            "provider": self.provider,
            "configured": self.configured,
            "sdk_available": self.sdk_available,
            "available": self.available,
            "model": self.model,
            "timeout_seconds": self.timeout_seconds,
            "max_retries": self.max_retries,
            "supported_models": list(self.supported_models),
            "reason": self.reason,
            "auto_routing_enabled": self.auto_routing_enabled,
            "fallback_models": list(self.fallback_models),
            "thinking_supported": True,
        }


def execute_with_retry(
    operation: Callable[[], Any],
    *,
    max_retries: int = 2,
    retry_base_seconds: float = 0.75,
    provider_name: str = "gemini",
    sleep_fn: Callable[[float], None] = time.sleep,
    is_cancelled_fn: Optional[Callable[[], bool]] = None,
) -> Any:
    """Execute a provider operation with bounded exponential backoff on retryable errors only.

    Never fabricates a response when all retries fail; raises typed AIProviderError.
    """
    attempts = max(0, int(max_retries)) + 1
    last_error: Optional[AIProviderError] = None

    for attempt in range(attempts):
        if is_cancelled_fn and is_cancelled_fn():
            raise AIProviderError(
                "AI request was cancelled before completion.",
                status_code=499,
                error_code="cancelled",
                retryable=False,
                provider=provider_name,
            )
        try:
            return operation()
        except Exception as exc:
            classified = classify_ai_exception(exc, provider=provider_name)
            last_error = classified
            if not classified.retryable or attempt >= attempts - 1:
                logger.warning(
                    "AI provider call failed (provider=%s code=%s retryable=%s attempt=%d/%d)",
                    provider_name,
                    classified.error_code,
                    classified.retryable,
                    attempt + 1,
                    attempts,
                )
                raise classified from exc

            backoff = min(8.0, retry_base_seconds * (2 ** attempt))
            logger.warning(
                "Transient AI provider error (provider=%s code=%s attempt=%d/%d); retrying in %.2fs",
                provider_name,
                classified.error_code,
                attempt + 1,
                attempts,
                backoff,
            )
            if _wait_retry_backoff(
                backoff,
                sleep_fn=sleep_fn,
                is_cancelled_fn=is_cancelled_fn,
            ):
                raise AIProviderError(
                    "AI request was cancelled during retry backoff.",
                    status_code=499,
                    error_code="cancelled",
                    retryable=False,
                    provider=provider_name,
                ) from classified

    assert last_error is not None
    raise last_error


class BaseAIProvider:
    """Abstract base interface for NEXORA AI model providers."""

    name: str = "base"

    def __init__(self, config: Optional[AIProviderConfig] = None) -> None:
        self.config = config or AIProviderConfig.from_env()

    def check_availability(self) -> ProviderAvailability:
        raise NotImplementedError

    def resolve_model(self, requested_model: Optional[str] = None) -> str:
        return validate_model_name(requested_model or self.config.model_name, default_model=self.config.model_name)

    def route_model(
        self,
        *,
        requested_model: Optional[str] = None,
        turn_analysis: Optional[dict[str, Any]] = None,
        research_mode: bool = False,
        has_attachments: bool = False,
        message_text: str = "",
    ) -> ModelRoutingDecision:
        return route_model_for_task(
            config=self.config,
            requested_model=requested_model,
            turn_analysis=turn_analysis,
            research_mode=research_mode,
            has_attachments=has_attachments,
            message_text=message_text,
        )

    def generate(
        self,
        *,
        contents: Any,
        system_instruction: str,
        tool_declarations: Optional[list[dict[str, Any]]] = None,
        model_name: Optional[str] = None,
        is_cancelled_fn: Optional[Callable[[], bool]] = None,
    ) -> Any:
        raise NotImplementedError

    def stream_generate(
        self,
        *,
        contents: Any,
        system_instruction: str,
        tool_declarations: Optional[list[dict[str, Any]]] = None,
        model_name: Optional[str] = None,
        is_cancelled_fn: Optional[Callable[[], bool]] = None,
    ) -> Iterator[Any]:
        raise NotImplementedError


def _wait_retry_backoff(
    seconds: float,
    *,
    sleep_fn: Callable[[float], None],
    is_cancelled_fn: Optional[Callable[[], bool]] = None,
) -> bool:
    """Wait between retries; return early when a streaming request is cancelled."""
    if is_cancelled_fn is None:
        sleep_fn(seconds)
        return False
    deadline = time.monotonic() + max(0.0, seconds)
    while True:
        if is_cancelled_fn():
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return bool(is_cancelled_fn())
        time.sleep(min(0.05, remaining))


class _ManagedProviderStream(Iterator[Any]):
    """Iterator wrapper holding a direct reference to the active provider stream so close() propagates immediately.

    Supports bounded retries AND safe model fallback strictly BEFORE the first chunk is emitted.
    Never retries or falls back mid-stream once any chunk has been yielded to the caller.
    """

    def __init__(
        self,
        *,
        provider_name: str,
        client: Any,
        model: str,
        contents: Any,
        gen_config: Any,
        max_retries: int,
        retry_base_seconds: float,
        sleep_fn: Callable[[float], None],
        is_cancelled_fn: Optional[Callable[[], bool]] = None,
        fallback_models: Optional[Sequence[str]] = None,
        config_builder: Optional[Callable[[str], Any]] = None,
    ) -> None:
        self._provider_name = provider_name
        self._client = client
        self._candidate_models: list[str] = [model]
        for fb in fallback_models or ():
            if fb and fb not in self._candidate_models:
                self._candidate_models.append(fb)
        self._model_index = 0
        self._model = self._candidate_models[0]
        self._contents = contents
        self._gen_config = gen_config
        self._config_builder = config_builder
        self._max_attempts = max(0, int(max_retries)) + 1
        self._retry_base_seconds = retry_base_seconds
        self._sleep_fn = sleep_fn
        self._is_cancelled_fn = is_cancelled_fn
        self._lock = threading.Lock()
        self._closed = False
        self._active_stream: Optional[Iterable[Any]] = None
        self._active_iter: Optional[Iterator[Any]] = None
        self._attempt = 0
        self._emitted_any = False
        self._fallback_used = False

    @property
    def active_model(self) -> str:
        return self._model

    @property
    def fallback_used(self) -> bool:
        return self._fallback_used

    def __iter__(self) -> "_ManagedProviderStream":
        return self

    def close(self) -> None:
        with self._lock:
            self._closed = True
            stream_obj = self._active_stream
            self._active_stream = None
            self._active_iter = None
        if stream_obj is not None and hasattr(stream_obj, "close"):
            try:
                stream_obj.close()
            except Exception:
                pass

    def _close_current_stream(self) -> None:
        with self._lock:
            stream_obj = self._active_stream
            self._active_stream = None
            self._active_iter = None
        if stream_obj is not None and hasattr(stream_obj, "close"):
            try:
                stream_obj.close()
            except Exception:
                pass

    def _advance_to_fallback_model(self, error_code: str) -> bool:
        """Move to the next validated fallback model if eligible and no chunks have been emitted."""
        if self._closed or self._emitted_any:
            return False
        if error_code not in FALLBACK_TRIGGER_ERROR_CODES:
            return False
        if self._model_index + 1 >= len(self._candidate_models):
            return False
        previous_model = self._model
        self._model_index += 1
        self._model = self._candidate_models[self._model_index]
        self._attempt = 0
        self._fallback_used = True
        if self._config_builder is not None:
            self._gen_config = self._config_builder(self._model)
        logger.warning(
            "Falling back AI stream model before first chunk (provider=%s from=%s to=%s code=%s)",
            self._provider_name,
            previous_model,
            self._model,
            error_code,
        )
        return True

    def _handle_pre_emission_error(self, exc: Exception, stage: str) -> None:
        classified = classify_ai_exception(exc, provider=self._provider_name)
        if self._closed or self._emitted_any:
            raise classified from exc

        # Retryable error with remaining attempts on current model
        if classified.retryable and self._attempt < self._max_attempts - 1:
            backoff = min(8.0, self._retry_base_seconds * (2 ** self._attempt))
            logger.warning(
                "Transient stream %s error (provider=%s model=%s code=%s attempt=%d/%d); retrying in %.2fs",
                stage,
                self._provider_name,
                self._model,
                classified.error_code,
                self._attempt + 1,
                self._max_attempts,
                backoff,
            )
            self._attempt += 1
            if _wait_retry_backoff(
                backoff,
                sleep_fn=self._sleep_fn,
                is_cancelled_fn=self._is_cancelled_fn,
            ):
                self.close()
                raise StopIteration
            return

        # Retries exhausted or non-retryable model_not_found -> try safe fallback model
        if self._advance_to_fallback_model(classified.error_code):
            return

        raise classified from exc

    def __next__(self) -> Any:
        while True:
            if self._closed or (self._is_cancelled_fn and self._is_cancelled_fn()):
                self.close()
                raise StopIteration

            active_iter = self._active_iter
            if active_iter is None:
                if self._attempt >= self._max_attempts:
                    raise StopIteration
                try:
                    stream_obj = self._client.models.generate_content_stream(
                        model=self._model,
                        contents=self._contents,
                        config=self._gen_config,
                    )
                    new_iter = iter(stream_obj)
                    with self._lock:
                        if self._closed:
                            should_close = True
                        else:
                            self._active_stream = stream_obj
                            self._active_iter = new_iter
                            active_iter = new_iter
                            should_close = False
                    if should_close:
                        if hasattr(stream_obj, "close"):
                            try:
                                stream_obj.close()
                            except Exception:
                                pass
                        raise StopIteration
                except StopIteration:
                    raise
                except Exception as exc:
                    self._handle_pre_emission_error(exc, "open")
                    continue

            try:
                chunk = next(active_iter)
                if self._closed or (self._is_cancelled_fn and self._is_cancelled_fn()):
                    self.close()
                    raise StopIteration
                self._emitted_any = True
                return chunk
            except StopIteration:
                self._close_current_stream()
                raise
            except Exception as exc:
                self._close_current_stream()
                self._handle_pre_emission_error(exc, "pre-emission")


class GeminiAIProvider(BaseAIProvider):
    """Production Google Gemini provider using google-genai SDK with safe config, thinking, routing & retries."""

    name = "gemini"

    def __init__(
        self,
        config: Optional[AIProviderConfig] = None,
        *,
        api_key_getter: Optional[Callable[[], str]] = None,
        client_factory: Optional[Callable[[str, float], Any]] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        super().__init__(config)
        self._api_key_getter = api_key_getter or (lambda: (os.getenv("GEMINI_API_KEY") or "").strip())
        self._client_factory = client_factory
        self._sleep_fn = sleep_fn
        self.last_used_model: str = self.config.model_name
        self.last_fallback_used: bool = False

    def _get_valid_api_key(self) -> Optional[str]:
        raw = (self._api_key_getter() or "").strip()
        if not raw or raw in PLACEHOLDER_API_KEYS:
            return None
        return raw

    @staticmethod
    def _sdk_installed() -> bool:
        try:
            from google import genai  # noqa: F401
            return True
        except ImportError:
            return False

    def check_availability(self) -> ProviderAvailability:
        api_key = self._get_valid_api_key()
        configured = api_key is not None
        sdk_ok = True if self._client_factory is not None else self._sdk_installed()
        supported = get_allowed_gemini_models()

        reason: Optional[str] = None
        if not configured:
            reason = "GEMINI_API_KEY is not configured in environment."
        elif not sdk_ok:
            reason = "google-genai Python SDK is not installed."

        return ProviderAvailability(
            provider=self.name,
            configured=configured,
            sdk_available=sdk_ok,
            available=configured and sdk_ok,
            model=self.config.model_name,
            timeout_seconds=self.config.timeout_seconds,
            max_retries=self.config.max_retries,
            supported_models=supported,
            reason=reason,
            auto_routing_enabled=self.config.auto_routing,
            fallback_models=self.config.fallback_models,
        )

    def create_client(self) -> Any:
        api_key = self._get_valid_api_key()
        if not api_key:
            raise AIProviderError(
                "AI service is not configured. Add GEMINI_API_KEY to backend/.env.",
                status_code=503,
                error_code="not_configured",
                retryable=False,
                provider=self.name,
            )
        if self._client_factory is not None:
            return self._client_factory(api_key, self.config.timeout_seconds)

        try:
            from google import genai
            from google.genai import types
        except ImportError as exc:
            raise AIProviderError(
                "AI provider SDK (google-genai) is not installed in this environment.",
                status_code=503,
                error_code="sdk_missing",
                retryable=False,
                provider=self.name,
            ) from exc

        timeout_ms = int(self.config.timeout_seconds * 1000)
        return genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(timeout=timeout_ms),
        )

    def _build_config(
        self,
        *,
        model: str,
        system_instruction: str,
        tool_declarations: Optional[list[dict[str, Any]]],
        thinking_level: Optional[str] = None,
        max_output_tokens: Optional[int] = None,
    ) -> Any:
        effective_max_tokens = (
            max(128, min(8192, int(max_output_tokens)))
            if max_output_tokens is not None
            else self.config.max_output_tokens
        )
        try:
            from google.genai import types
        except ImportError:
            cfg: dict[str, Any] = {
                "system_instruction": system_instruction,
                "max_output_tokens": effective_max_tokens,
            }
            if tool_declarations:
                cfg["tools"] = [{"function_declarations": tool_declarations}]
            # Do not send deprecated sampling parameters to Gemini 4 series models
            if model not in GEMINI_4_SERIES_MODELS:
                cfg["temperature"] = 0.7
            thinking_cfg = build_thinking_config(model, thinking_level, types_module=None)
            if thinking_cfg is not None:
                cfg["thinking_config"] = thinking_cfg
            return cfg

        kwargs: dict[str, Any] = {
            "system_instruction": system_instruction,
            "max_output_tokens": effective_max_tokens,
        }
        if tool_declarations:
            if hasattr(types, "Tool"):
                try:
                    kwargs["tools"] = [types.Tool(function_declarations=tool_declarations)]
                except Exception:
                    kwargs["tools"] = [{"function_declarations": tool_declarations}]
            else:
                kwargs["tools"] = [{"function_declarations": tool_declarations}]
        # Do not send deprecated sampling parameters to Gemini 4 series models
        if model not in GEMINI_4_SERIES_MODELS:
            kwargs["temperature"] = 0.7
        thinking_cfg = build_thinking_config(model, thinking_level, types_module=types)
        if thinking_cfg is not None:
            kwargs["thinking_config"] = thinking_cfg
        return types.GenerateContentConfig(**kwargs)

    def generate(
        self,
        *,
        contents: Any,
        system_instruction: str,
        tool_declarations: Optional[list[dict[str, Any]]] = None,
        model_name: Optional[str] = None,
        client: Any = None,
        is_cancelled_fn: Optional[Callable[[], bool]] = None,
        thinking_level: Optional[str] = None,
        fallback_models: Optional[Sequence[str]] = None,
        max_output_tokens: Optional[int] = None,
    ) -> Any:
        primary_model = self.resolve_model(model_name)
        active_client = client if client is not None else self.create_client()
        candidates: list[str] = [primary_model]
        for fb in fallback_models or ():
            try:
                norm_fb = validate_model_name(fb)
            except ModelConfigurationError:
                continue
            if norm_fb not in candidates:
                candidates.append(norm_fb)

        last_error: Optional[AIProviderError] = None
        for idx, candidate_model in enumerate(candidates):
            gen_config = self._build_config(
                model=candidate_model,
                system_instruction=system_instruction,
                tool_declarations=tool_declarations,
                thinking_level=thinking_level,
                max_output_tokens=max_output_tokens,
            )
            try:
                response = execute_with_retry(
                    lambda m=candidate_model, cfg=gen_config: active_client.models.generate_content(
                        model=m,
                        contents=contents,
                        config=cfg,
                    ),
                    max_retries=self.config.max_retries,
                    retry_base_seconds=self.config.retry_base_seconds,
                    provider_name=self.name,
                    sleep_fn=self._sleep_fn,
                    is_cancelled_fn=is_cancelled_fn,
                )
                self.last_used_model = candidate_model
                self.last_fallback_used = idx > 0
                return response
            except AIProviderError as prov_err:
                last_error = prov_err
                can_fallback = (
                    idx + 1 < len(candidates)
                    and prov_err.error_code in FALLBACK_TRIGGER_ERROR_CODES
                    and not (is_cancelled_fn and is_cancelled_fn())
                )
                if not can_fallback:
                    raise
                logger.warning(
                    "Falling back AI generate model (provider=%s from=%s to=%s code=%s)",
                    self.name,
                    candidate_model,
                    candidates[idx + 1],
                    prov_err.error_code,
                )

        assert last_error is not None
        raise last_error

    def stream_generate(
        self,
        *,
        contents: Any,
        system_instruction: str,
        tool_declarations: Optional[list[dict[str, Any]]] = None,
        model_name: Optional[str] = None,
        client: Any = None,
        is_cancelled_fn: Optional[Callable[[], bool]] = None,
        thinking_level: Optional[str] = None,
        fallback_models: Optional[Sequence[str]] = None,
        max_output_tokens: Optional[int] = None,
    ) -> Iterator[Any]:
        """Open and stream model chunks with controlled retry and fallback ONLY before first chunk emission."""
        model = self.resolve_model(model_name)
        active_client = client if client is not None else self.create_client()
        validated_fallbacks: list[str] = []
        for fb in fallback_models or ():
            try:
                norm_fb = validate_model_name(fb)
            except ModelConfigurationError:
                continue
            if norm_fb != model and norm_fb not in validated_fallbacks:
                validated_fallbacks.append(norm_fb)

        def _build_for_model(candidate_model: str) -> Any:
            return self._build_config(
                model=candidate_model,
                system_instruction=system_instruction,
                tool_declarations=tool_declarations,
                thinking_level=thinking_level,
                max_output_tokens=max_output_tokens,
            )

        gen_config = _build_for_model(model)
        return _ManagedProviderStream(
            provider_name=self.name,
            client=active_client,
            model=model,
            contents=contents,
            gen_config=gen_config,
            max_retries=self.config.max_retries,
            retry_base_seconds=self.config.retry_base_seconds,
            sleep_fn=self._sleep_fn,
            is_cancelled_fn=is_cancelled_fn,
            fallback_models=validated_fallbacks,
            config_builder=_build_for_model,
        )


def get_ai_provider(config: Optional[AIProviderConfig] = None) -> BaseAIProvider:
    """Resolve the active validated AI provider from environment configuration."""
    effective_cfg = config or AIProviderConfig.from_env()
    if effective_cfg.provider_name != "gemini":
        raise ModelConfigurationError(
            f"Unsupported AI provider '{effective_cfg.provider_name}'. Supported provider: gemini."
        )
    return GeminiAIProvider(effective_cfg)
