"""Semantic Embedding Provider Abstraction, SQLite Embedding Cache, Incremental Index,
and Hybrid Relevance Scoring for NEXORA AI (Phase 2).

Design Principles:
- Uses ONLY the existing NEXORA SQLite database (WAL mode + foreign keys via `database.py`).
- Verified official Google Gemini embedding models only (`gemini-embedding-2`, `gemini-embedding-001`)
  with documented Matryoshka Representation Learning (MRL) dimensions (`768`, `1536`, `3072`).
- Strict credential isolation: reads `GEMINI_API_KEY` from backend environment only; never logs keys.
- Content-hash embedding cache avoids redundant external API calls.
- Graceful fallback to deterministic multilingual (English, Hinglish, Hindi) keyword/lexical scoring
  when no embedding provider is configured, SDK is absent, or upstream API fails.
- Supports cooperative cancellation and safe recovery from partial indexing failures.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import re
import threading
from typing import Any, Callable, Optional, Sequence

try:
    from backend.app.ai_provider import PLACEHOLDER_API_KEYS, classify_ai_exception, redact_provider_error_text
    from backend.app.database import db
except ImportError:
    from app.ai_provider import PLACEHOLDER_API_KEYS, classify_ai_exception, redact_provider_error_text
    from app.database import db

logger = logging.getLogger("nexora.semantic_memory")

# Verified official Google Gemini embedding models (ai.google.dev/gemini-api/docs)
DEFAULT_EMBEDDING_MODEL = "gemini-embedding-2"
SUPPORTED_GEMINI_EMBEDDING_MODELS: tuple[str, ...] = (
    "gemini-embedding-2",
    "gemini-embedding-001",
)
DEPRECATED_EMBEDDING_MODELS: frozenset[str] = frozenset(
    {
        "embedding-001",
        "models/embedding-001",
        "text-embedding-004",
        "models/text-embedding-004",
        "text-embedding-gecko",
    }
)
# Official recommended MRL dimensions for Gemini embedding models (default output is 3072)
SUPPORTED_EMBEDDING_DIMENSIONS: tuple[int, ...] = (768, 1536, 3072)
DEFAULT_EMBEDDING_DIMENSIONS = 768
MAX_EMBEDDING_CACHE_ENTRIES = 5000
MAX_CHUNKS_PER_DOCUMENT = 40

_STOPWORDS: frozenset[str] = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "have", "has", "had",
        "are", "was", "were", "will", "would", "could", "should", "what", "when",
        "where", "which", "who", "whom", "whose", "why", "how", "about", "into",
        "your", "you", "our", "their", "they", "them", "been", "being", "some",
        "any", "all", "can", "not", "but", "just", "very", "also", "than", "then",
        "there", "here", "does", "did", "doing", "done", "please", "tell", "show",
        "mera", "meri", "mere", "kya", "hai", "hain", "tha", "the", "thi", "aur",
        "mein", "par", "liye", "bhi", "nahi", "karo", "karna", "aap", "tum", "mujhe",
        "है", "हैं", "था", "थे", "थी", "और", "में", "पर", "के", "की", "का", "को", "से", "यह", "वह",
    }
)

_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+|[\u0900-\u097F]+", re.UNICODE)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class EmbeddingConfigurationError(ValueError):
    """Raised when an embedding model or dimension configuration is unsupported or deprecated."""


def validate_embedding_model(raw_model: Optional[str], *, default_model: str = DEFAULT_EMBEDDING_MODEL) -> str:
    """Validate an embedding model ID against verified official Gemini embedding models."""
    candidate = (raw_model or "").strip()
    if not candidate:
        return default_model
    lower = candidate.lower()
    if lower in DEPRECATED_EMBEDDING_MODELS:
        raise EmbeddingConfigurationError(
            f"Embedding model '{candidate}' is deprecated and not permitted. "
            f"Use one of: {', '.join(SUPPORTED_GEMINI_EMBEDDING_MODELS)}."
        )
    if candidate not in SUPPORTED_GEMINI_EMBEDDING_MODELS:
        raise EmbeddingConfigurationError(
            f"Embedding model '{candidate}' is not in the verified allowlist "
            f"({', '.join(SUPPORTED_GEMINI_EMBEDDING_MODELS)})."
        )
    return candidate


def validate_embedding_dimensions(raw_dims: Any, *, default_dims: int = DEFAULT_EMBEDDING_DIMENSIONS) -> int:
    """Validate MRL embedding output dimensions (768, 1536, or 3072)."""
    if raw_dims is None or raw_dims == "":
        return default_dims
    try:
        dims = int(raw_dims)
    except (TypeError, ValueError) as exc:
        raise EmbeddingConfigurationError("Embedding dimensions must be an integer (768, 1536, or 3072).") from exc
    if dims not in SUPPORTED_EMBEDDING_DIMENSIONS:
        raise EmbeddingConfigurationError(
            f"Unsupported embedding dimensions '{dims}'. Supported MRL sizes: {SUPPORTED_EMBEDDING_DIMENSIONS}."
        )
    return dims


def normalize_text_for_hash(text: str) -> str:
    """Normalize whitespace and casing for deterministic content hashing and deduplication."""
    return re.sub(r"\s+", " ", (text or "").strip()).lower()


def compute_content_hash(text: str) -> str:
    """Return a SHA-256 hex digest of normalized text."""
    return hashlib.sha256(normalize_text_for_hash(text).encode("utf-8")).hexdigest()


def tokenize_multilingual(text: str) -> list[str]:
    """Extract meaningful Latin/English/Hinglish and Devanagari Hindi tokens."""
    if not text:
        return []
    tokens: list[str] = []
    for raw in _TOKEN_RE.findall(text.lower()):
        if len(raw) < 2:
            continue
        if raw in _STOPWORDS:
            continue
        tokens.append(raw)
    return tokens


def l2_normalize(vector: Sequence[float]) -> list[float]:
    """L2-normalize a float vector (recommended by Google for truncated MRL embeddings)."""
    vals = [float(v) for v in vector if isinstance(v, (int, float)) and math.isfinite(float(v))]
    if not vals:
        return []
    norm = math.sqrt(sum(v * v for v in vals))
    if norm <= 1e-12:
        return [0.0 for _ in vals]
    return [v / norm for v in vals]


def cosine_similarity(vec_a: Sequence[float], vec_b: Sequence[float]) -> float:
    """Compute bounded cosine similarity in [-1.0, 1.0] safely."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for a, b in zip(vec_a, vec_b):
        fa = float(a)
        fb = float(b)
        if not (math.isfinite(fa) and math.isfinite(fb)):
            return 0.0
        dot += fa * fb
        norm_a += fa * fa
        norm_b += fb * fb
    if norm_a <= 1e-12 or norm_b <= 1e-12:
        return 0.0
    sim = dot / math.sqrt(norm_a * norm_b)
    return max(-1.0, min(1.0, sim))


def lexical_relevance_score(query: str, text: str) -> float:
    """Deterministic multilingual keyword/phrase relevance score in [0.0, 1.0]."""
    q_norm = normalize_text_for_hash(query)
    t_norm = normalize_text_for_hash(text)
    if not q_norm or not t_norm:
        return 0.0
    if q_norm == t_norm:
        return 1.0

    q_tokens = tokenize_multilingual(q_norm)
    t_tokens = set(tokenize_multilingual(t_norm))
    if not q_tokens:
        return 0.65 if q_norm in t_norm else 0.0
    if not t_tokens:
        return 0.0

    q_unique = list(dict.fromkeys(q_tokens))
    exact_hits = 0.0
    prefix_hits = 0.0
    for qt in q_unique:
        if qt in t_tokens:
            exact_hits += 1.0
        elif len(qt) >= 4 and any(tt.startswith(qt) or qt.startswith(tt) for tt in t_tokens if len(tt) >= 4):
            prefix_hits += 0.6

    coverage = (exact_hits + prefix_hits) / float(len(q_unique))
    phrase_bonus = 0.25 if (len(q_norm) >= 4 and q_norm in t_norm) else 0.0
    return max(0.0, min(1.0, coverage * 0.85 + phrase_bonus))


def token_jaccard_similarity(text_a: str, text_b: str) -> float:
    """Compute Jaccard similarity over normalized multilingual tokens."""
    ta = set(tokenize_multilingual(text_a))
    tb = set(tokenize_multilingual(text_b))
    if not ta or not tb:
        return 0.0
    inter = len(ta & tb)
    union = len(ta | tb)
    return float(inter) / float(union) if union else 0.0


def recency_score(iso_timestamp: Optional[str], *, half_life_days: float = 30.0) -> float:
    """Compute smooth exponential recency score in [0.05, 1.0]."""
    if not iso_timestamp:
        return 0.5
    try:
        dt = datetime.fromisoformat(str(iso_timestamp).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        age_days = max(0.0, (datetime.now(timezone.utc) - dt).total_seconds() / 86400.0)
        return max(0.05, math.exp(-math.log(2.0) * (age_days / max(1.0, half_life_days))))
    except Exception:
        return 0.5


def chunk_document_text(
    text: str,
    *,
    max_chars: int = 600,
    overlap_chars: int = 100,
    max_chunks: int = MAX_CHUNKS_PER_DOCUMENT,
) -> list[str]:
    """Split a knowledge document into bounded, paragraph-aware passages for semantic indexing."""
    clean = (text or "").strip()
    if not clean:
        return []
    safe_max = max(120, min(2000, int(max_chars)))
    safe_overlap = max(0, min(safe_max // 3, int(overlap_chars)))
    if len(clean) <= safe_max:
        return [clean]

    paragraphs = [p.strip() for p in re.split(r"\n{2,}", clean) if p.strip()]
    chunks: list[str] = []
    current = ""

    def _flush_long_block(block: str) -> None:
        start = 0
        n = len(block)
        while start < n and len(chunks) < max_chunks:
            end = min(n, start + safe_max)
            if end < n:
                # Try breaking cleanly on sentence or whitespace boundary
                split_at = max(block.rfind(". ", start + safe_max // 2, end), block.rfind(" ", start + safe_max // 2, end))
                if split_at > start:
                    end = split_at + 1
            piece = block[start:end].strip()
            if piece:
                chunks.append(piece)
            if end >= n:
                break
            next_start = max(start + 1, end - safe_overlap)
            start = next_start

    for para in paragraphs:
        if len(chunks) >= max_chunks:
            break
        if len(para) > safe_max:
            if current:
                chunks.append(current.strip())
                current = ""
            _flush_long_block(para)
            continue
        if not current:
            current = para
        elif len(current) + 2 + len(para) <= safe_max:
            current = f"{current}\n\n{para}"
        else:
            chunks.append(current.strip())
            tail = current[-safe_overlap:].strip() if safe_overlap > 0 else ""
            current = f"{tail}\n\n{para}".strip() if tail and len(tail) + 2 + len(para) <= safe_max else para

    if current.strip() and len(chunks) < max_chunks:
        chunks.append(current.strip())

    return chunks[:max_chunks]


# =====================================================================
# EMBEDDING PROVIDER ABSTRACTION
# =====================================================================

@dataclass(frozen=True)
class EmbeddingProviderConfig:
    provider_name: str = "gemini"  # "gemini" | "keyword_only" | "disabled"
    model_name: str = DEFAULT_EMBEDDING_MODEL
    dimensions: int = DEFAULT_EMBEDDING_DIMENSIONS
    timeout_seconds: float = 15.0

    @classmethod
    def from_env(cls) -> "EmbeddingProviderConfig":
        provider = (os.getenv("NEXORA_EMBEDDING_PROVIDER") or "gemini").strip().lower() or "gemini"
        raw_model = os.getenv("NEXORA_EMBEDDING_MODEL")
        try:
            model = validate_embedding_model(raw_model, default_model=DEFAULT_EMBEDDING_MODEL)
        except EmbeddingConfigurationError as exc:
            logger.warning("Invalid NEXORA_EMBEDDING_MODEL (%s); falling back to %s.", exc, DEFAULT_EMBEDDING_MODEL)
            model = DEFAULT_EMBEDDING_MODEL
        raw_dims = os.getenv("NEXORA_EMBEDDING_DIMENSIONS")
        try:
            dims = validate_embedding_dimensions(raw_dims, default_dims=DEFAULT_EMBEDDING_DIMENSIONS)
        except EmbeddingConfigurationError as exc:
            logger.warning("Invalid NEXORA_EMBEDDING_DIMENSIONS (%s); falling back to %d.", exc, DEFAULT_EMBEDDING_DIMENSIONS)
            dims = DEFAULT_EMBEDDING_DIMENSIONS
        raw_timeout = (os.getenv("NEXORA_EMBEDDING_TIMEOUT_SECONDS") or "").strip()
        timeout = 15.0
        if raw_timeout:
            try:
                timeout = max(2.0, min(60.0, float(raw_timeout)))
            except ValueError:
                timeout = 15.0
        return cls(
            provider_name=provider,
            model_name=model,
            dimensions=dims,
            timeout_seconds=timeout,
        )


@dataclass(frozen=True)
class EmbeddingAvailability:
    provider: str
    model: str
    dimensions: int
    configured: bool
    sdk_available: bool
    available: bool
    fallback_mode: str = "keyword_fallback"
    reason: Optional[str] = None

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "dimensions": self.dimensions,
            "configured": self.configured,
            "sdk_available": self.sdk_available,
            "available": self.available,
            "fallback_mode": self.fallback_mode,
            "reason": self.reason,
        }


class BaseEmbeddingProvider:
    """Configurable embedding provider interface with graceful fallback support."""

    name: str = "base"

    def __init__(self, config: Optional[EmbeddingProviderConfig] = None) -> None:
        self.config = config or EmbeddingProviderConfig.from_env()

    @property
    def model_name(self) -> str:
        return self.config.model_name

    @property
    def dimensions(self) -> int:
        return self.config.dimensions

    def check_availability(self) -> EmbeddingAvailability:
        raise NotImplementedError

    def embed_texts(
        self,
        texts: Sequence[str],
        *,
        task_type: str = "RETRIEVAL_DOCUMENT",
        is_cancelled_fn: Optional[Callable[[], bool]] = None,
    ) -> list[list[float]]:
        raise NotImplementedError


class KeywordOnlyEmbeddingProvider(BaseEmbeddingProvider):
    """Explicit offline / zero-API-call provider that relies on keyword retrieval."""

    name = "keyword_only"

    def check_availability(self) -> EmbeddingAvailability:
        return EmbeddingAvailability(
            provider=self.name,
            model="none",
            dimensions=0,
            configured=False,
            sdk_available=True,
            available=False,
            fallback_mode="keyword_only",
            reason="Embedding provider is configured for keyword-only mode.",
        )

    def embed_texts(
        self,
        texts: Sequence[str],
        *,
        task_type: str = "RETRIEVAL_DOCUMENT",
        is_cancelled_fn: Optional[Callable[[], bool]] = None,
    ) -> list[list[float]]:
        raise RuntimeError("Keyword-only embedding provider does not generate vector embeddings.")


class CallableEmbeddingProvider(BaseEmbeddingProvider):
    """Configurable custom/local embedding provider adapter (ideal for custom backends & tests)."""

    def __init__(
        self,
        embed_fn: Callable[[Sequence[str], str], list[list[float]]],
        *,
        provider_name: str = "custom",
        model_name: str = DEFAULT_EMBEDDING_MODEL,
        dimensions: int = DEFAULT_EMBEDDING_DIMENSIONS,
    ) -> None:
        super().__init__(
            EmbeddingProviderConfig(
                provider_name=provider_name,
                model_name=model_name,
                dimensions=dimensions,
            )
        )
        self.name = provider_name
        self._embed_fn = embed_fn

    def check_availability(self) -> EmbeddingAvailability:
        return EmbeddingAvailability(
            provider=self.name,
            model=self.config.model_name,
            dimensions=self.config.dimensions,
            configured=True,
            sdk_available=True,
            available=True,
            fallback_mode="keyword_fallback",
            reason=None,
        )

    def embed_texts(
        self,
        texts: Sequence[str],
        *,
        task_type: str = "RETRIEVAL_DOCUMENT",
        is_cancelled_fn: Optional[Callable[[], bool]] = None,
    ) -> list[list[float]]:
        if is_cancelled_fn and is_cancelled_fn():
            raise InterruptedError("Embedding generation was cancelled.")
        vectors = self._embed_fn(list(texts), task_type)
        return [l2_normalize(v) for v in vectors]


class GeminiEmbeddingProvider(BaseEmbeddingProvider):
    """Official Google Gemini embedding provider using `google-genai` `models.embed_content`."""

    name = "gemini"

    def __init__(
        self,
        config: Optional[EmbeddingProviderConfig] = None,
        *,
        api_key_getter: Optional[Callable[[], str]] = None,
        client_factory: Optional[Callable[[str, float], Any]] = None,
    ) -> None:
        super().__init__(config)
        self._api_key_getter = api_key_getter or (lambda: (os.getenv("GEMINI_API_KEY") or "").strip())
        self._client_factory = client_factory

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

    def check_availability(self) -> EmbeddingAvailability:
        api_key = self._get_valid_api_key()
        configured = api_key is not None
        sdk_ok = True if self._client_factory is not None else self._sdk_installed()
        reason: Optional[str] = None
        if not configured:
            reason = "GEMINI_API_KEY is not configured; using keyword retrieval fallback."
        elif not sdk_ok:
            reason = "google-genai SDK is not installed; using keyword retrieval fallback."
        return EmbeddingAvailability(
            provider=self.name,
            model=self.config.model_name,
            dimensions=self.config.dimensions,
            configured=configured,
            sdk_available=sdk_ok,
            available=configured and sdk_ok,
            fallback_mode="keyword_fallback",
            reason=reason,
        )

    def _create_client(self) -> Any:
        api_key = self._get_valid_api_key()
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is not configured.")
        if self._client_factory is not None:
            return self._client_factory(api_key, self.config.timeout_seconds)
        from google import genai
        from google.genai import types

        timeout_ms = int(self.config.timeout_seconds * 1000)
        return genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=timeout_ms))

    def _build_embed_config(self, task_type: str) -> Any:
        kwargs: dict[str, Any] = {"output_dimensionality": self.config.dimensions}
        if task_type:
            kwargs["task_type"] = task_type
        try:
            from google.genai import types

            if hasattr(types, "EmbedContentConfig"):
                return types.EmbedContentConfig(**kwargs)
        except Exception:
            pass
        return kwargs

    @staticmethod
    def _extract_vectors(response: Any) -> list[list[float]]:
        embeddings = getattr(response, "embeddings", None)
        if embeddings is not None:
            out: list[list[float]] = []
            for item in embeddings:
                vals = getattr(item, "values", None)
                if vals is None and isinstance(item, dict):
                    vals = item.get("values")
                if vals:
                    out.append(l2_normalize(vals))
            if out:
                return out
        single = getattr(response, "embedding", None)
        if single is not None:
            vals = getattr(single, "values", None) or (single.get("values") if isinstance(single, dict) else None)
            if vals:
                return [l2_normalize(vals)]
        if isinstance(response, dict):
            if isinstance(response.get("embeddings"), list):
                return [l2_normalize(it.get("values") or []) for it in response["embeddings"] if isinstance(it, dict)]
            if isinstance(response.get("embedding"), dict) and response["embedding"].get("values"):
                return [l2_normalize(response["embedding"]["values"])]
        raise RuntimeError("Embedding provider returned an unexpected response shape.")

    def embed_texts(
        self,
        texts: Sequence[str],
        *,
        task_type: str = "RETRIEVAL_DOCUMENT",
        is_cancelled_fn: Optional[Callable[[], bool]] = None,
    ) -> list[list[float]]:
        clean_texts = [str(t or "").strip() for t in texts]
        if not clean_texts:
            return []
        if is_cancelled_fn and is_cancelled_fn():
            raise InterruptedError("Embedding generation was cancelled.")

        client = self._create_client()
        cfg = self._build_embed_config(task_type)
        contents: Any = clean_texts[0] if len(clean_texts) == 1 else clean_texts
        try:
            response = client.models.embed_content(
                model=self.config.model_name,
                contents=contents,
                config=cfg,
            )
        except Exception as exc:
            classified = classify_ai_exception(exc, provider=self.name)
            raise classified from exc

        if is_cancelled_fn and is_cancelled_fn():
            raise InterruptedError("Embedding generation was cancelled.")

        vectors = self._extract_vectors(response)
        if len(vectors) != len(clean_texts):
            raise RuntimeError(
                f"Embedding provider returned {len(vectors)} vector(s) for {len(clean_texts)} input(s)."
            )
        return vectors


_PROVIDER_LOCK = threading.Lock()
_CUSTOM_PROVIDER_OVERRIDE: Optional[BaseEmbeddingProvider] = None


def set_embedding_provider_override(provider: Optional[BaseEmbeddingProvider]) -> None:
    """Register or clear a process-wide embedding provider override (for custom backends or tests)."""
    global _CUSTOM_PROVIDER_OVERRIDE
    with _PROVIDER_LOCK:
        _CUSTOM_PROVIDER_OVERRIDE = provider


def get_embedding_provider(config: Optional[EmbeddingProviderConfig] = None) -> BaseEmbeddingProvider:
    """Resolve the active embedding provider from override or environment configuration."""
    with _PROVIDER_LOCK:
        if _CUSTOM_PROVIDER_OVERRIDE is not None and config is None:
            return _CUSTOM_PROVIDER_OVERRIDE
    cfg = config or EmbeddingProviderConfig.from_env()
    if cfg.provider_name in {"keyword_only", "disabled", "none", "off"}:
        return KeywordOnlyEmbeddingProvider(cfg)
    if cfg.provider_name == "gemini":
        return GeminiEmbeddingProvider(cfg)
    logger.warning("Unknown NEXORA_EMBEDDING_PROVIDER '%s'; falling back to keyword_only.", cfg.provider_name)
    return KeywordOnlyEmbeddingProvider(cfg)


# =====================================================================
# SAFE ADDITIVE SQLITE SCHEMA (EXISTING nexora.db, WAL + FOREIGN KEYS)
# =====================================================================

def init_semantic_memory_schema(custom_path: Optional[Path] = None) -> None:
    """Idempotently initialize embedding cache and semantic index tables inside existing SQLite DB."""
    with db(custom_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS embedding_cache (
                content_hash TEXT NOT NULL,
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                dimensions INTEGER NOT NULL,
                task_type TEXT NOT NULL DEFAULT 'RETRIEVAL_DOCUMENT',
                vector_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                last_used_at TEXT NOT NULL,
                PRIMARY KEY (content_hash, provider, model, dimensions, task_type)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS semantic_index_entries (
                entity_type TEXT NOT NULL,
                entity_id TEXT NOT NULL,
                chunk_index INTEGER NOT NULL DEFAULT 0,
                parent_id TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                chunk_text TEXT NOT NULL,
                provider TEXT NOT NULL DEFAULT 'keyword_only',
                model TEXT NOT NULL DEFAULT 'none',
                dimensions INTEGER NOT NULL DEFAULT 0,
                vector_json TEXT,
                index_status TEXT NOT NULL DEFAULT 'pending',
                error_message TEXT,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (entity_type, entity_id, chunk_index)
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_embed_cache_last_used ON embedding_cache(last_used_at);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_sem_idx_entity_parent ON semantic_index_entries(entity_type, parent_id);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_sem_idx_status ON semantic_index_entries(entity_type, index_status);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_sem_idx_hash ON semantic_index_entries(content_hash);"
        )


def prune_embedding_cache(
    *,
    max_entries: int = MAX_EMBEDDING_CACHE_ENTRIES,
    custom_path: Optional[Path] = None,
) -> int:
    """Evict least-recently-used cached embeddings when cache exceeds max_entries."""
    init_semantic_memory_schema(custom_path)
    safe_max = max(50, int(max_entries))
    with db(custom_path) as conn:
        count = conn.execute("SELECT COUNT(*) FROM embedding_cache").fetchone()[0]
        if count <= safe_max:
            return 0
        excess = count - safe_max
        res = conn.execute(
            """
            DELETE FROM embedding_cache
            WHERE rowid IN (
                SELECT rowid FROM embedding_cache
                ORDER BY last_used_at ASC
                LIMIT ?
            )
            """,
            (excess,),
        )
        return res.rowcount or 0


def embed_text_cached(
    text: str,
    *,
    provider: Optional[BaseEmbeddingProvider] = None,
    task_type: str = "RETRIEVAL_DOCUMENT",
    custom_path: Optional[Path] = None,
    is_cancelled_fn: Optional[Callable[[], bool]] = None,
) -> tuple[Optional[list[float]], dict[str, Any]]:
    """Return a cached or newly computed embedding vector, gracefully degrading to keyword fallback.

    Avoids external API calls on cache hits or when the provider is unavailable.
    """
    init_semantic_memory_schema(custom_path)
    clean = (text or "").strip()
    if not clean:
        return None, {"cache_hit": False, "mode": "empty", "provider": "none", "model": "none", "dimensions": 0}

    eff_provider = provider or get_embedding_provider()
    avail = eff_provider.check_availability()
    content_hash = compute_content_hash(clean)
    now = _now_iso()

    if not avail.available:
        return None, {
            "cache_hit": False,
            "mode": "keyword_fallback",
            "provider": avail.provider,
            "model": avail.model,
            "dimensions": avail.dimensions,
            "reason": avail.reason,
        }

    # 1. Check SQLite embedding cache first to avoid unnecessary external API calls
    with db(custom_path) as conn:
        cached = conn.execute(
            """
            SELECT vector_json FROM embedding_cache
            WHERE content_hash = ? AND provider = ? AND model = ? AND dimensions = ? AND task_type = ?
            LIMIT 1
            """,
            (content_hash, avail.provider, avail.model, avail.dimensions, task_type),
        ).fetchone()
        if cached and cached["vector_json"]:
            try:
                vec = json.loads(cached["vector_json"])
                if isinstance(vec, list) and vec:
                    conn.execute(
                        """
                        UPDATE embedding_cache SET last_used_at = ?
                        WHERE content_hash = ? AND provider = ? AND model = ? AND dimensions = ? AND task_type = ?
                        """,
                        (now, content_hash, avail.provider, avail.model, avail.dimensions, task_type),
                    )
                    return [float(v) for v in vec], {
                        "cache_hit": True,
                        "mode": "semantic",
                        "provider": avail.provider,
                        "model": avail.model,
                        "dimensions": len(vec),
                    }
            except Exception:
                pass

    if is_cancelled_fn and is_cancelled_fn():
        return None, {
            "cache_hit": False,
            "mode": "cancelled",
            "provider": avail.provider,
            "model": avail.model,
            "dimensions": avail.dimensions,
            "reason": "Embedding call cancelled before execution.",
        }

    # 2. Compute fresh embedding via provider with safe error handling
    try:
        vectors = eff_provider.embed_texts([clean], task_type=task_type, is_cancelled_fn=is_cancelled_fn)
        vec = vectors[0] if vectors else None
    except InterruptedError:
        return None, {
            "cache_hit": False,
            "mode": "cancelled",
            "provider": avail.provider,
            "model": avail.model,
            "dimensions": avail.dimensions,
            "reason": "Embedding call cancelled.",
        }
    except Exception as exc:
        safe_err = redact_provider_error_text(str(exc))[:240]
        logger.warning("Embedding provider failed (provider=%s model=%s); falling back to keyword search: %s", avail.provider, avail.model, safe_err)
        return None, {
            "cache_hit": False,
            "mode": "keyword_fallback",
            "provider": avail.provider,
            "model": avail.model,
            "dimensions": avail.dimensions,
            "error": safe_err,
        }

    if not vec:
        return None, {
            "cache_hit": False,
            "mode": "keyword_fallback",
            "provider": avail.provider,
            "model": avail.model,
            "dimensions": avail.dimensions,
            "error": "Empty vector returned by embedding provider.",
        }

    # 3. Persist into embedding cache cleanly
    try:
        with db(custom_path) as conn:
            conn.execute(
                """
                INSERT INTO embedding_cache (
                    content_hash, provider, model, dimensions, task_type, vector_json, created_at, last_used_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(content_hash, provider, model, dimensions, task_type)
                DO UPDATE SET vector_json = excluded.vector_json, last_used_at = excluded.last_used_at
                """,
                (
                    content_hash,
                    avail.provider,
                    avail.model,
                    len(vec),
                    task_type,
                    json.dumps(vec),
                    now,
                    now,
                ),
            )
    except Exception as cache_err:
        logger.debug("Non-fatal: failed to persist embedding cache entry: %s", cache_err)

    return vec, {
        "cache_hit": False,
        "mode": "semantic",
        "provider": avail.provider,
        "model": avail.model,
        "dimensions": len(vec),
    }


def index_entity_chunks(
    *,
    entity_type: str,
    entity_id: str,
    parent_id: str,
    chunks: Sequence[str],
    provider: Optional[BaseEmbeddingProvider] = None,
    custom_path: Optional[Path] = None,
    is_cancelled_fn: Optional[Callable[[], bool]] = None,
    force_reindex: bool = False,
) -> dict[str, Any]:
    """Incrementally index text chunks for a memory or knowledge item with partial-failure tracking.

    - Skips re-embedding chunks whose `content_hash`, `provider`, `model`, and `dimensions` already match
      an `'indexed'` entry (incremental indexing).
    - Removes stale trailing chunks when a document shrinks.
    - Never aborts the caller's write on embedding outage: marks entries `'pending'` or `'failed'` while
      preserving `chunk_text` so keyword fallback works immediately and recovery can resume later.
    """
    init_semantic_memory_schema(custom_path)
    clean_chunks = [str(c or "").strip() for c in chunks if str(c or "").strip()][:MAX_CHUNKS_PER_DOCUMENT]
    eff_provider = provider or get_embedding_provider()
    avail = eff_provider.check_availability()
    now = _now_iso()

    if not clean_chunks:
        delete_entity_index(entity_type, parent_id, custom_path=custom_path)
        return {"indexed": 0, "skipped_unchanged": 0, "pending": 0, "failed": 0, "cancelled": False}

    # Load existing rows for incremental comparison
    existing_by_idx: dict[int, dict[str, Any]] = {}
    with db(custom_path) as conn:
        rows = conn.execute(
            """
            SELECT chunk_index, content_hash, provider, model, dimensions, index_status, vector_json
            FROM semantic_index_entries
            WHERE entity_type = ? AND entity_id = ?
            """,
            (entity_type, str(entity_id)),
        ).fetchall()
        for r in rows:
            existing_by_idx[int(r["chunk_index"])] = dict(r)

    indexed = 0
    skipped = 0
    pending = 0
    failed = 0
    cancelled = False

    for idx, chunk_text in enumerate(clean_chunks):
        if is_cancelled_fn and is_cancelled_fn():
            cancelled = True
            break

        c_hash = compute_content_hash(chunk_text)
        prev = existing_by_idx.get(idx)
        already_indexed = (
            not force_reindex
            and prev is not None
            and prev.get("content_hash") == c_hash
            and prev.get("index_status") == "indexed"
            and prev.get("vector_json")
            and (
                not avail.available
                or (
                    prev.get("provider") == avail.provider
                    and prev.get("model") == avail.model
                    and int(prev.get("dimensions") or 0) == avail.dimensions
                )
            )
        )
        if already_indexed:
            skipped += 1
            continue

        vec, meta = embed_text_cached(
            chunk_text,
            provider=eff_provider,
            task_type="RETRIEVAL_DOCUMENT",
            custom_path=custom_path,
            is_cancelled_fn=is_cancelled_fn,
        )
        mode = meta.get("mode")
        if mode == "cancelled":
            cancelled = True
            # Persist pending row so partial run is cleanly resumable
            status = "pending"
            err_msg = "Indexing cancelled before completion."
            vec_json = None
            pending += 1
        elif vec is not None:
            status = "indexed"
            err_msg = None
            vec_json = json.dumps(vec)
            indexed += 1
        elif meta.get("error"):
            status = "failed"
            err_msg = str(meta["error"])[:240]
            vec_json = None
            failed += 1
        else:
            status = "pending"
            err_msg = str(meta.get("reason") or "Embedding provider unavailable; keyword fallback active.")[:240]
            vec_json = None
            pending += 1

        with db(custom_path) as conn:
            conn.execute(
                """
                INSERT INTO semantic_index_entries (
                    entity_type, entity_id, chunk_index, parent_id, content_hash,
                    chunk_text, provider, model, dimensions, vector_json,
                    index_status, error_message, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(entity_type, entity_id, chunk_index) DO UPDATE SET
                    parent_id = excluded.parent_id,
                    content_hash = excluded.content_hash,
                    chunk_text = excluded.chunk_text,
                    provider = excluded.provider,
                    model = excluded.model,
                    dimensions = excluded.dimensions,
                    vector_json = excluded.vector_json,
                    index_status = excluded.index_status,
                    error_message = excluded.error_message,
                    updated_at = excluded.updated_at
                """,
                (
                    entity_type,
                    str(entity_id),
                    idx,
                    str(parent_id),
                    c_hash,
                    chunk_text,
                    str(meta.get("provider") or avail.provider),
                    str(meta.get("model") or avail.model),
                    int(len(vec) if vec is not None else avail.dimensions),
                    vec_json,
                    status,
                    err_msg,
                    now,
                ),
            )
        if cancelled:
            break

    # Remove stale trailing chunks if the updated document has fewer chunks now
    if not cancelled:
        with db(custom_path) as conn:
            conn.execute(
                """
                DELETE FROM semantic_index_entries
                WHERE entity_type = ? AND entity_id = ? AND chunk_index >= ?
                """,
                (entity_type, str(entity_id), len(clean_chunks)),
            )

    return {
        "indexed": indexed,
        "skipped_unchanged": skipped,
        "pending": pending,
        "failed": failed,
        "cancelled": cancelled,
    }


def delete_entity_index(
    entity_type: str,
    parent_id: str | int,
    *,
    custom_path: Optional[Path] = None,
) -> int:
    """Delete all semantic index rows belonging to a memory or knowledge document."""
    init_semantic_memory_schema(custom_path)
    with db(custom_path) as conn:
        res = conn.execute(
            "DELETE FROM semantic_index_entries WHERE entity_type = ? AND parent_id = ?",
            (entity_type, str(parent_id)),
        )
        return res.rowcount or 0


def load_entity_vectors(
    entity_type: str,
    parent_ids: Sequence[str | int],
    *,
    provider: Optional[BaseEmbeddingProvider] = None,
    custom_path: Optional[Path] = None,
) -> dict[str, list[dict[str, Any]]]:
    """Load indexed chunk rows (including parsed vectors matching active provider/dims) for parent IDs."""
    init_semantic_memory_schema(custom_path)
    clean_ids = [str(pid) for pid in parent_ids if pid is not None]
    if not clean_ids:
        return {}
    eff_provider = provider or get_embedding_provider()
    avail = eff_provider.check_availability()

    placeholders = ",".join("?" for _ in clean_ids)
    with db(custom_path) as conn:
        rows = conn.execute(
            f"""
            SELECT entity_id, chunk_index, parent_id, chunk_text, provider, model, dimensions, vector_json, index_status
            FROM semantic_index_entries
            WHERE entity_type = ? AND parent_id IN ({placeholders})
            ORDER BY parent_id, chunk_index ASC
            """,
            [entity_type, *clean_ids],
        ).fetchall()

    grouped: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        vec: Optional[list[float]] = None
        if (
            r["vector_json"]
            and r["index_status"] == "indexed"
            and avail.available
            and r["provider"] == avail.provider
            and r["model"] == avail.model
            and int(r["dimensions"] or 0) == avail.dimensions
        ):
            try:
                parsed = json.loads(r["vector_json"])
                if isinstance(parsed, list) and len(parsed) == avail.dimensions:
                    vec = [float(v) for v in parsed]
            except Exception:
                vec = None
        grouped.setdefault(str(r["parent_id"]), []).append(
            {
                "entity_id": str(r["entity_id"]),
                "chunk_index": int(r["chunk_index"]),
                "chunk_text": r["chunk_text"],
                "vector": vec,
                "index_status": r["index_status"],
            }
        )
    return grouped


def get_semantic_index_stats(
    *,
    custom_path: Optional[Path] = None,
    provider: Optional[BaseEmbeddingProvider] = None,
) -> dict[str, Any]:
    """Return secret-free diagnostic status of semantic embeddings, memory index, and knowledge index."""
    init_semantic_memory_schema(custom_path)
    eff_provider = provider or get_embedding_provider()
    avail = eff_provider.check_availability()

    with db(custom_path) as conn:
        cache_count = conn.execute("SELECT COUNT(*) FROM embedding_cache").fetchone()[0]
        rows = conn.execute(
            """
            SELECT entity_type, index_status, COUNT(*) as cnt
            FROM semantic_index_entries
            GROUP BY entity_type, index_status
            """
        ).fetchall()

    counts: dict[tuple[str, str], int] = {(r["entity_type"], r["index_status"]): int(r["cnt"]) for r in rows}
    mem_indexed = counts.get(("personal_memory", "indexed"), 0)
    mem_pending = counts.get(("personal_memory", "pending"), 0)
    mem_failed = counts.get(("personal_memory", "failed"), 0)
    kb_indexed = counts.get(("knowledge_chunk", "indexed"), 0)
    kb_pending = counts.get(("knowledge_chunk", "pending"), 0)
    kb_failed = counts.get(("knowledge_chunk", "failed"), 0)

    return {
        "embedding": avail.to_public_dict(),
        "retrieval_mode": "hybrid_semantic" if avail.available else "keyword_fallback",
        "cache_entries": int(cache_count),
        "memory_index": {
            "indexed": mem_indexed,
            "pending": mem_pending,
            "failed": mem_failed,
        },
        "knowledge_index": {
            "indexed_chunks": kb_indexed,
            "pending_chunks": kb_pending,
            "failed_chunks": kb_failed,
        },
    }
