"""Intelligent Knowledge Base & Personal Second Brain Service for NEXORA AI (Phase 6.3).
Manages knowledge CRUD operations, categories, tags, document import (TXT, Markdown, PDF, DOCX),
knowledge relationships, search, and research report saving.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

try:
    from backend.app.database import db
    from backend.app.memory import is_sensitive_memory
    from backend.app.semantic_memory import (
        BaseEmbeddingProvider,
        chunk_document_text,
        compute_content_hash,
        cosine_similarity,
        delete_entity_index,
        embed_text_cached,
        get_embedding_provider,
        get_semantic_index_stats,
        index_entity_chunks,
        init_semantic_memory_schema,
        lexical_relevance_score,
        load_entity_vectors,
        recency_score,
    )
except ImportError:
    from app.database import db
    from app.memory import is_sensitive_memory
    from app.semantic_memory import (
        BaseEmbeddingProvider,
        chunk_document_text,
        compute_content_hash,
        cosine_similarity,
        delete_entity_index,
        embed_text_cached,
        get_embedding_provider,
        get_semantic_index_stats,
        index_entity_chunks,
        init_semantic_memory_schema,
        lexical_relevance_score,
        load_entity_vectors,
        recency_score,
    )

now_iso = lambda: datetime.now(timezone.utc).isoformat()

logger = logging.getLogger("nexora.knowledge")


def normalize_tags_to_csv(tags: str | list[str] | tuple[str, ...] | None) -> str:
    """Normalize string CSV or tag list into clean deduplicated comma-separated string."""
    if tags is None:
        return ""
    if isinstance(tags, (list, tuple)):
        raw_parts = [str(t).strip() for t in tags]
    else:
        raw_parts = [part.strip() for part in str(tags).split(",")]
    seen: set[str] = set()
    cleaned: list[str] = []
    for part in raw_parts:
        if not part:
            continue
        key = part.lower()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(part)
    return ",".join(cleaned)


def tags_csv_to_list(tags: Any) -> list[str]:
    """Convert stored CSV tags or list into a clean list of tag strings."""
    if tags is None:
        return []
    if isinstance(tags, list):
        return [str(t).strip() for t in tags if str(t).strip()]
    return [part.strip() for part in str(tags).split(",") if part.strip()]


def _knowledge_content_hash(title: str, content: str) -> str:
    """Compute canonical hash over title + content for duplicate & incremental-index detection."""
    return compute_content_hash(f"{(title or '').strip()}\n{(content or '').strip()}")


def _ensure_knowledge_additive_columns(conn: sqlite3.Connection) -> None:
    """Safely apply additive columns required for Phase 1C parity and Phase 2 indexing without altering existing data."""
    cols = {row[1] for row in conn.execute("PRAGMA table_info(knowledge_items)").fetchall()}
    if "project" not in cols:
        conn.execute("ALTER TABLE knowledge_items ADD COLUMN project TEXT NOT NULL DEFAULT 'default'")
    if "legacy_id" not in cols:
        conn.execute("ALTER TABLE knowledge_items ADD COLUMN legacy_id TEXT")
    if "content_hash" not in cols:
        conn.execute("ALTER TABLE knowledge_items ADD COLUMN content_hash TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_knowledge_project ON knowledge_items(project);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_knowledge_legacy_id ON knowledge_items(legacy_id);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_knowledge_content_hash ON knowledge_items(content_hash);")

    missing_hashes = conn.execute(
        "SELECT id, title, content FROM knowledge_items WHERE content_hash IS NULL OR content_hash = ''"
    ).fetchall()
    for row in missing_hashes:
        conn.execute(
            "UPDATE knowledge_items SET content_hash = ? WHERE id = ?",
            (_knowledge_content_hash(row["title"], row["content"]), row["id"]),
        )


def init_knowledge_schema(custom_path: Optional[Path] = None):
    """Initialize knowledge base SQLite tables and indexes."""
    with db(custom_path) as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS knowledge_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                knowledge_type TEXT NOT NULL DEFAULT 'note',
                category TEXT NOT NULL DEFAULT 'General',
                tags TEXT NOT NULL DEFAULT '',
                source_url TEXT,
                source_title TEXT,
                conversation_id TEXT,
                summary TEXT,
                archived INTEGER NOT NULL DEFAULT 0,
                project TEXT NOT NULL DEFAULT 'default',
                legacy_id TEXT,
                content_hash TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )
        _ensure_knowledge_additive_columns(conn)
        conn.execute(
            """CREATE TABLE IF NOT EXISTS knowledge_relationships (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_id INTEGER NOT NULL,
                target_id INTEGER NOT NULL,
                relationship_type TEXT NOT NULL DEFAULT 'related_to',
                explanation TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY(source_id) REFERENCES knowledge_items(id) ON DELETE CASCADE,
                FOREIGN KEY(target_id) REFERENCES knowledge_items(id) ON DELETE CASCADE
            )"""
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_knowledge_type ON knowledge_items(knowledge_type);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_knowledge_category ON knowledge_items(category);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_knowledge_archived ON knowledge_items(archived);")
        conn.commit()
    init_semantic_memory_schema(custom_path)


def _lookup_legacy_knowledge_metadata(
    conn: sqlite3.Connection,
    row_id: int,
) -> dict[str, Any]:
    """Read legacy_id/project metadata from legacy_migration_records if present."""
    has_mig = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='legacy_migration_records'"
    ).fetchone()
    if not has_mig:
        return {}
    rec = conn.execute(
        """SELECT source_id, metadata_json
           FROM legacy_migration_records
           WHERE collection_name = 'knowledgeItems' AND dest_id = ?
           LIMIT 1""",
        (str(row_id),),
    ).fetchone()
    if not rec:
        return {}
    meta: dict[str, Any] = {"legacy_id": rec["source_id"]}
    try:
        parsed = json.loads(rec["metadata_json"] or "{}")
        if isinstance(parsed, dict) and parsed.get("project"):
            meta["project"] = str(parsed["project"])
    except Exception:
        pass
    return meta


def _hydrate_knowledge_row(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
    item.setdefault("project", "default")
    item.setdefault("legacy_id", None)
    if not item["project"]:
        item["project"] = "default"
    if not item.get("legacy_id"):
        mig_meta = _lookup_legacy_knowledge_metadata(conn, int(item["id"]))
        if mig_meta.get("legacy_id"):
            item["legacy_id"] = mig_meta["legacy_id"]
        if item["project"] == "default" and mig_meta.get("project"):
            item["project"] = mig_meta["project"]
    return item


def build_knowledge_source_reference(item: dict[str, Any]) -> dict[str, Any]:
    """Build a structured, secret-free source reference for a knowledge item."""
    return {
        "id": item.get("id"),
        "title": item.get("title") or "",
        "source_url": item.get("source_url"),
        "source_title": item.get("source_title") or item.get("title") or "",
        "category": item.get("category") or "General",
        "knowledge_type": item.get("knowledge_type") or "note",
        "updated_at": item.get("updated_at"),
    }


def serialize_knowledge_item_for_api(item: dict[str, Any]) -> dict[str, Any]:
    """Normalize a knowledge item dict for REST API parity with frontend & Vite contracts."""
    source_type = item.get("knowledge_type") or "manual_note"
    topic = item.get("category") or "general"
    project = item.get("project") or "default"
    payload: dict[str, Any] = {
        "id": item["id"],
        "legacy_id": item.get("legacy_id"),
        "title": item["title"],
        "content": item["content"],
        "summary": item.get("summary") or "",
        "source_type": source_type,
        "knowledge_type": source_type,
        "source_url": item.get("source_url"),
        "source_title": item.get("source_title"),
        "tags": tags_csv_to_list(item.get("tags")),
        "topic": topic,
        "category": topic,
        "project": project,
        "conversation_id": item.get("conversation_id"),
        "archived": item.get("archived", 0),
        "relationships": item.get("relationships", []),
        "created_at": item["created_at"],
        "updated_at": item["updated_at"],
    }
    for optional_key in (
        "matched_passage",
        "relevance_score",
        "retrieval_mode",
        "source_reference",
        "duplicate_detected",
        "duplicate_of_id",
        "index_status",
    ):
        if optional_key in item and item[optional_key] is not None:
            payload[optional_key] = item[optional_key]
    return payload


def resolve_knowledge_item_id(
    identifier: int | str,
    custom_path: Optional[Path] = None,
) -> Optional[int]:
    """Resolve an integer ID or legacy ID (e.g. 'kb_*') to a SQLite knowledge_items.id."""
    if isinstance(identifier, int) and not isinstance(identifier, bool):
        clean_int = identifier
        if clean_int <= 0:
            return None
        init_knowledge_schema(custom_path)
        with db(custom_path) as conn:
            row = conn.execute("SELECT id FROM knowledge_items WHERE id = ?", (clean_int,)).fetchone()
            return int(row["id"]) if row else None

    clean = str(identifier or "").strip()
    if not clean:
        return None

    init_knowledge_schema(custom_path)
    with db(custom_path) as conn:
        if clean.isdigit():
            row = conn.execute("SELECT id FROM knowledge_items WHERE id = ?", (int(clean),)).fetchone()
            if row:
                return int(row["id"])
        row = conn.execute("SELECT id FROM knowledge_items WHERE legacy_id = ?", (clean,)).fetchone()
        if row:
            return int(row["id"])
        has_mig = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='legacy_migration_records'"
        ).fetchone()
        if has_mig:
            mig = conn.execute(
                """SELECT dest_id FROM legacy_migration_records
                   WHERE collection_name = 'knowledgeItems' AND source_id = ?
                   LIMIT 1""",
                (clean,),
            ).fetchone()
            if mig and str(mig["dest_id"]).isdigit():
                dest_row = conn.execute(
                    "SELECT id FROM knowledge_items WHERE id = ?",
                    (int(mig["dest_id"]),),
                ).fetchone()
                if dest_row:
                    return int(dest_row["id"])
    return None


def find_duplicate_knowledge_item(
    title: str,
    content: str,
    *,
    exclude_id: Optional[int] = None,
    custom_path: Optional[Path] = None,
) -> Optional[dict[str, Any]]:
    """Detect an existing non-archived knowledge item with identical canonical title+content or content."""
    init_knowledge_schema(custom_path)
    content_hash = _knowledge_content_hash(title, content)
    body_hash = compute_content_hash(content)

    with db(custom_path) as conn:
        if exclude_id is not None:
            row = conn.execute(
                """SELECT * FROM knowledge_items
                   WHERE archived = 0 AND id != ? AND content_hash = ?
                   ORDER BY updated_at DESC LIMIT 1""",
                (exclude_id, content_hash),
            ).fetchone()
        else:
            row = conn.execute(
                """SELECT * FROM knowledge_items
                   WHERE archived = 0 AND content_hash = ?
                   ORDER BY updated_at DESC LIMIT 1""",
                (content_hash,),
            ).fetchone()
        if row:
            return _hydrate_knowledge_row(conn, row)

        # Secondary check: identical normalized body even if title changed slightly
        if exclude_id is not None:
            candidates = conn.execute(
                "SELECT * FROM knowledge_items WHERE archived = 0 AND id != ? ORDER BY updated_at DESC LIMIT 100",
                (exclude_id,),
            ).fetchall()
        else:
            candidates = conn.execute(
                "SELECT * FROM knowledge_items WHERE archived = 0 ORDER BY updated_at DESC LIMIT 100"
            ).fetchall()
        for cand in candidates:
            if compute_content_hash(cand["content"]) == body_hash:
                return _hydrate_knowledge_row(conn, cand)
    return None


def _index_knowledge_item(
    item: dict[str, Any],
    *,
    provider: Optional[BaseEmbeddingProvider] = None,
    custom_path: Optional[Path] = None,
    is_cancelled_fn: Optional[Callable[[], bool]] = None,
    force_reindex: bool = False,
) -> dict[str, Any]:
    """Chunk and incrementally index a single knowledge item without ever failing the caller."""
    item_id = str(item["id"])
    if int(item.get("archived") or 0) == 1:
        delete_entity_index("knowledge_chunk", item_id, custom_path=custom_path)
        return {"entity_id": item_id, "chunks_total": 0, "indexed": 0, "skipped_unchanged": 0, "pending": 0, "failed": 0, "cancelled": False}

    title = str(item.get("title") or "").strip()
    content = str(item.get("content") or "").strip()
    tags = str(item.get("tags") or "").strip()
    raw_chunks = chunk_document_text(content, max_chars=700, overlap_chars=100, max_chunks=24)
    chunks_with_title: list[str] = []
    for idx, ch in enumerate(raw_chunks):
        prefix = f"{title}\n" if title else ""
        if idx == 0 and tags:
            prefix = f"{title} [tags: {tags}]\n" if title else f"[tags: {tags}]\n"
        chunks_with_title.append(f"{prefix}{ch}".strip())

    try:
        return index_entity_chunks(
            entity_type="knowledge_chunk",
            entity_id=item_id,
            parent_id=item_id,
            chunks=chunks_with_title,
            provider=provider,
            custom_path=custom_path,
            is_cancelled_fn=is_cancelled_fn,
            force_reindex=force_reindex,
        )
    except Exception as exc:
        logger.warning("Non-fatal: failed to semantically index knowledge item %s: %s", item_id, exc)
        return {"entity_id": item_id, "chunks_total": len(chunks_with_title), "indexed": 0, "skipped_unchanged": 0, "pending": 0, "failed": len(chunks_with_title), "cancelled": False}


def create_knowledge_item(
    title: str,
    content: str,
    knowledge_type: str = "note",
    category: str = "General",
    tags: str | list[str] = "",
    source_url: Optional[str] = None,
    source_title: Optional[str] = None,
    conversation_id: Optional[str] = None,
    summary: Optional[str] = None,
    project: str = "default",
    legacy_id: Optional[str] = None,
    skip_duplicates: bool = False,
    index_semantic: bool = True,
    embedding_provider: Optional[BaseEmbeddingProvider] = None,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Create a new knowledge base item with duplicate detection and safe incremental chunk indexing."""
    init_knowledge_schema(custom_path)
    clean_title = (title or "").strip()
    clean_content = (content or "").strip()
    if not clean_title or not clean_content:
        raise ValueError("Knowledge title and content cannot be empty.")
    if is_sensitive_memory(clean_title) or is_sensitive_memory(clean_content):
        raise ValueError("Cannot store sensitive credentials or secrets in Knowledge Base.")
    if source_url and is_sensitive_memory(source_url):
        raise ValueError("Cannot store sensitive credentials or secrets in Knowledge Base source URL.")

    existing_dup = find_duplicate_knowledge_item(clean_title, clean_content, custom_path=custom_path)
    if existing_dup and skip_duplicates:
        dup_item = get_knowledge_item(existing_dup["id"], custom_path=custom_path) or existing_dup
        dup_item["duplicate_detected"] = True
        dup_item["duplicate_of_id"] = existing_dup["id"]
        return dup_item

    clean_tags = normalize_tags_to_csv(tags)
    clean_project = (project or "default").strip() or "default"
    clean_legacy_id = (legacy_id or "").strip() or None
    clean_summary = summary.strip() if isinstance(summary, str) and summary.strip() else None
    content_hash = _knowledge_content_hash(clean_title, clean_content)

    now = datetime.now(timezone.utc).isoformat()
    with db(custom_path) as conn:
        cursor = conn.execute(
            """INSERT INTO knowledge_items(
                title, content, knowledge_type, category, tags,
                source_url, source_title, conversation_id, summary,
                archived, project, legacy_id, content_hash, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?)""",
            (
                clean_title,
                clean_content,
                knowledge_type.strip().lower() or "note",
                category.strip() or "General",
                clean_tags,
                source_url,
                source_title,
                conversation_id,
                clean_summary,
                clean_project,
                clean_legacy_id,
                content_hash,
                now,
                now,
            ),
        )
        item_id = cursor.lastrowid

    created = get_knowledge_item(item_id, custom_path=custom_path)
    if created is not None:
        if index_semantic:
            idx_summary = _index_knowledge_item(
                created,
                provider=embedding_provider,
                custom_path=custom_path,
            )
            created["index_status"] = idx_summary
        if existing_dup:
            created["duplicate_detected"] = True
            created["duplicate_of_id"] = existing_dup["id"]
    return created


def get_knowledge_item(item_id: int | str, custom_path: Optional[Path] = None) -> Optional[dict[str, Any]]:
    """Retrieve a single knowledge item by integer ID or legacy ID."""
    resolved_id = resolve_knowledge_item_id(item_id, custom_path=custom_path)
    if resolved_id is None:
        return None
    with db(custom_path) as conn:
        row = conn.execute("SELECT * FROM knowledge_items WHERE id = ?", (resolved_id,)).fetchone()
        if not row:
            return None
        item = _hydrate_knowledge_row(conn, row)
        rel_rows = conn.execute(
            """SELECT r.*, t.title as target_title
               FROM knowledge_relationships r
               JOIN knowledge_items t ON r.target_id = t.id
               WHERE r.source_id = ?""",
            (resolved_id,),
        ).fetchall()
        item["relationships"] = [dict(r) for r in rel_rows]
        return item


def list_knowledge_items(
    knowledge_type: Optional[str] = None,
    category: Optional[str] = None,
    tag: Optional[str] = None,
    search: Optional[str] = None,
    archived: int = 0,
    limit: int = 50,
    project: Optional[str] = None,
    custom_path: Optional[Path] = None,
) -> list[dict[str, Any]]:
    """List knowledge items with optional filters and keyword search."""
    init_knowledge_schema(custom_path)
    query = "SELECT * FROM knowledge_items WHERE archived = ?"
    params: list[Any] = [archived]

    if knowledge_type:
        query += " AND LOWER(knowledge_type) = LOWER(?)"
        params.append(knowledge_type.strip())
    if category:
        query += " AND LOWER(category) = LOWER(?)"
        params.append(category.strip())
    if project:
        query += " AND LOWER(COALESCE(project, 'default')) = LOWER(?)"
        params.append(project.strip())
    if tag:
        clean_tag = tag.strip().lower()
        query += " AND (',' || LOWER(tags) || ',') LIKE ?"
        params.append(f"%,{clean_tag},%")
    if search:
        query += " AND (title LIKE ? OR content LIKE ? OR summary LIKE ? OR tags LIKE ?)"
        pattern = f"%{search}%"
        params.extend([pattern, pattern, pattern, pattern])

    query += " ORDER BY updated_at DESC LIMIT ?"
    params.append(max(1, min(limit, 200)))

    with db(custom_path) as conn:
        rows = conn.execute(query, params).fetchall()
        return [_hydrate_knowledge_row(conn, r) for r in rows]


def _extract_best_passage_fallback(content: str, query: str, max_chars: int = 320) -> str:
    """Extract the most relevant passage from document content when no indexed chunks are stored."""
    chunks = chunk_document_text(content, max_chars=max_chars, overlap_chars=60, max_chunks=24)
    if not chunks:
        return (content or "")[:max_chars]
    best = chunks[0]
    best_score = -1.0
    for ch in chunks:
        sc = lexical_relevance_score(query, ch)
        if sc > best_score:
            best_score = sc
            best = ch
    return best[:max_chars]


def search_knowledge_semantic(
    query: str,
    *,
    knowledge_type: Optional[str] = None,
    category: Optional[str] = None,
    tag: Optional[str] = None,
    project: Optional[str] = None,
    limit: int = 10,
    min_relevance: float = 0.16,
    provider: Optional[BaseEmbeddingProvider] = None,
    custom_path: Optional[Path] = None,
    is_cancelled_fn: Optional[Callable[[], bool]] = None,
) -> dict[str, Any]:
    """Hybrid semantic + keyword retrieval across knowledge base chunks with passage extraction and source references.

    Avoids external embedding API calls when no indexed vectors exist or provider is unavailable.
    """
    init_knowledge_schema(custom_path)
    clean_query = (query or "").strip()
    bounded_limit = max(1, min(int(limit), 30))

    if not clean_query:
        items = list_knowledge_items(
            knowledge_type=knowledge_type,
            category=category,
            tag=tag,
            project=project,
            limit=bounded_limit,
            custom_path=custom_path,
        )
        for it in items:
            it["matched_passage"] = (it.get("summary") or it.get("content") or "")[:320]
            it["source_reference"] = build_knowledge_source_reference(it)
            it["retrieval_mode"] = "recency"
        return {
            "query": "",
            "retrieval_mode": "recency",
            "embedding_used": False,
            "items": items,
            "count": len(items),
        }

    # Bounded candidate fetch honoring filters
    sql = "SELECT * FROM knowledge_items WHERE archived = 0"
    params: list[Any] = []
    if knowledge_type:
        sql += " AND LOWER(knowledge_type) = LOWER(?)"
        params.append(knowledge_type.strip())
    if category:
        sql += " AND LOWER(category) = LOWER(?)"
        params.append(category.strip())
    if project:
        sql += " AND LOWER(COALESCE(project, 'default')) = LOWER(?)"
        params.append(project.strip())
    if tag:
        clean_tag = tag.strip().lower()
        sql += " AND (',' || LOWER(tags) || ',') LIKE ?"
        params.append(f"%,{clean_tag},%")
    sql += " ORDER BY updated_at DESC LIMIT 100"

    with db(custom_path) as conn:
        rows = conn.execute(sql, params).fetchall()
        candidates = [_hydrate_knowledge_row(conn, r) for r in rows]

    if not candidates:
        return {
            "query": clean_query,
            "retrieval_mode": "keyword_fallback",
            "embedding_used": False,
            "items": [],
            "count": 0,
        }

    if is_cancelled_fn and is_cancelled_fn():
        return {
            "query": clean_query,
            "retrieval_mode": "cancelled",
            "embedding_used": False,
            "items": [],
            "count": 0,
        }

    active_provider = provider if provider is not None else get_embedding_provider()
    candidate_ids = [str(it["id"]) for it in candidates]
    chunk_map = load_entity_vectors(
        entity_type="knowledge_chunk",
        parent_ids=candidate_ids,
        provider=active_provider,
        custom_path=custom_path,
    )
    has_indexed_vectors = any(
        entry.get("vector") is not None
        for entries in chunk_map.values()
        for entry in entries
    )

    query_vec: Optional[list[float]] = None
    embedding_used = False
    avail = active_provider.check_availability()
    if has_indexed_vectors and avail.available:
        if not (is_cancelled_fn and is_cancelled_fn()):
            vec, _meta = embed_text_cached(
                clean_query,
                provider=active_provider,
                task_type="RETRIEVAL_QUERY",
                custom_path=custom_path,
                is_cancelled_fn=is_cancelled_fn,
            )
            if vec:
                query_vec = vec
                embedding_used = True

    retrieval_mode = "hybrid_semantic" if embedding_used else "keyword_fallback"
    q_lower = clean_query.lower()

    scored_items: list[tuple[float, dict[str, Any]]] = []
    for item in candidates:
        if is_cancelled_fn and is_cancelled_fn():
            break
        item_id = str(item["id"])
        title = str(item.get("title") or "")
        content = str(item.get("content") or "")
        summary = str(item.get("summary") or "")
        tags_str = str(item.get("tags") or "")

        title_lex = lexical_relevance_score(clean_query, f"{title} {tags_str}")
        rec = recency_score(item.get("updated_at") or item.get("created_at"))

        entries = chunk_map.get(item_id) or []
        best_passage = ""
        best_chunk_score = -1.0
        best_sem = 0.0
        best_lex = 0.0

        if entries:
            for ent in entries:
                ch_text = str(ent.get("chunk_text") or "")
                ch_lex = lexical_relevance_score(clean_query, ch_text)
                ch_sem = 0.0
                if query_vec is not None and ent.get("vector"):
                    ch_sem = max(0.0, cosine_similarity(query_vec, ent["vector"]))
                if query_vec is not None and ent.get("vector"):
                    ch_combined = (0.62 * ch_sem) + (0.38 * ch_lex)
                else:
                    ch_combined = ch_lex
                if ch_combined > best_chunk_score:
                    best_chunk_score = ch_combined
                    best_passage = ch_text
                    best_sem = ch_sem
                    best_lex = ch_lex
        else:
            best_passage = _extract_best_passage_fallback(content, clean_query, max_chars=360)
            best_lex = lexical_relevance_score(clean_query, f"{title} {summary} {best_passage} {tags_str}")
            best_chunk_score = best_lex

        # Direct substring boost keeps exact keyword queries deterministic and accurate
        combined_text_lower = f"{title}\n{summary}\n{content}\n{tags_str}".lower()
        exact_substring_hit = q_lower in combined_text_lower
        effective_lex = max(best_lex, title_lex, 0.85 if exact_substring_hit else 0.0)

        if embedding_used and best_sem > 0.0:
            relevance = (0.58 * best_sem) + (0.30 * effective_lex) + (0.12 * rec)
        else:
            relevance = (0.85 * effective_lex) + (0.15 * rec) if effective_lex > 0.0 else 0.0

        if relevance < min_relevance and not exact_substring_hit:
            continue

        enriched = dict(item)
        # Strip title prefix from passage snippet if present so passage reads cleanly
        clean_passage = best_passage.strip()
        if title and clean_passage.startswith(title):
            remainder = clean_passage[len(title):].lstrip("\n :")
            if remainder:
                clean_passage = remainder
        enriched["matched_passage"] = clean_passage[:360]
        enriched["relevance_score"] = round(min(1.0, relevance), 4)
        enriched["semantic_score"] = round(best_sem, 4)
        enriched["lexical_score"] = round(effective_lex, 4)
        enriched["retrieval_mode"] = retrieval_mode
        enriched["source_reference"] = build_knowledge_source_reference(item)
        scored_items.append((relevance, enriched))

    scored_items.sort(key=lambda pair: (pair[0], pair[1].get("updated_at") or ""), reverse=True)
    top_items = [pair[1] for pair in scored_items[:bounded_limit]]

    return {
        "query": clean_query,
        "retrieval_mode": retrieval_mode,
        "embedding_used": embedding_used,
        "items": top_items,
        "count": len(top_items),
    }


def search_knowledge_base(
    query: str,
    knowledge_type: Optional[str] = None,
    category: Optional[str] = None,
    tag: Optional[str] = None,
    limit: int = 30,
    project: Optional[str] = None,
    custom_path: Optional[Path] = None,
    **kwargs: Any,
) -> list[dict[str, Any]]:
    """Search knowledge items using hybrid semantic + keyword retrieval with passage extraction."""
    eff_category = category or kwargs.get("topic")
    eff_type = knowledge_type or kwargs.get("source_type")
    eff_project = project or kwargs.get("project")
    clean_query = (query or "").strip()
    if not clean_query:
        return list_knowledge_items(
            knowledge_type=eff_type,
            category=eff_category,
            tag=tag,
            search=None,
            limit=limit,
            project=eff_project,
            custom_path=custom_path,
        )
    res = search_knowledge_semantic(
        clean_query,
        knowledge_type=eff_type,
        category=eff_category,
        tag=tag,
        project=eff_project,
        limit=limit,
        provider=kwargs.get("provider"),
        custom_path=custom_path,
        is_cancelled_fn=kwargs.get("is_cancelled_fn"),
    )
    return res["items"]


def update_knowledge_item(
    item_id: int | str,
    title: Optional[str] = None,
    content: Optional[str] = None,
    category: Optional[str] = None,
    tags: Optional[str | list[str]] = None,
    summary: Optional[str] = None,
    archived: Optional[int] = None,
    project: Optional[str] = None,
    index_semantic: bool = True,
    embedding_provider: Optional[BaseEmbeddingProvider] = None,
    custom_path: Optional[Path] = None,
) -> Optional[dict[str, Any]]:
    """Update an existing knowledge item and incrementally maintain its semantic chunk index."""
    resolved_id = resolve_knowledge_item_id(item_id, custom_path=custom_path)
    if resolved_id is None:
        return None
    existing = get_knowledge_item(resolved_id, custom_path=custom_path)
    if not existing:
        return None

    new_title = (title if title is not None else existing["title"]).strip()
    new_content = (content if content is not None else existing["content"]).strip()
    if not new_title or not new_content:
        raise ValueError("Knowledge title and content cannot be empty.")
    if is_sensitive_memory(new_title) or is_sensitive_memory(new_content):
        raise ValueError("Cannot store sensitive credentials or secrets in Knowledge Base.")

    new_cat = (category if category is not None else existing["category"]).strip() or existing["category"]
    new_tags = normalize_tags_to_csv(tags) if tags is not None else existing["tags"]
    new_sum = summary if summary is not None else existing["summary"]
    new_archived = archived if archived is not None else existing["archived"]
    new_project = (project if project is not None else existing.get("project") or "default").strip() or "default"
    new_hash = _knowledge_content_hash(new_title, new_content)
    old_hash = existing.get("content_hash") or _knowledge_content_hash(existing["title"], existing["content"])
    content_changed = (new_hash != old_hash) or (new_tags != existing.get("tags"))
    now = datetime.now(timezone.utc).isoformat()

    with db(custom_path) as conn:
        conn.execute(
            """UPDATE knowledge_items SET
                title = ?, content = ?, category = ?, tags = ?,
                summary = ?, archived = ?, project = ?, content_hash = ?, updated_at = ?
               WHERE id = ?""",
            (new_title, new_content, new_cat, new_tags, new_sum, new_archived, new_project, new_hash, now, resolved_id),
        )

    updated = get_knowledge_item(resolved_id, custom_path=custom_path)
    if updated is not None:
        if int(new_archived or 0) == 1:
            delete_entity_index("knowledge_chunk", str(resolved_id), custom_path=custom_path)
        elif index_semantic and content_changed:
            updated["index_status"] = _index_knowledge_item(
                updated,
                provider=embedding_provider,
                custom_path=custom_path,
            )
    return updated


def delete_knowledge_item(item_id: int | str, custom_path: Optional[Path] = None) -> bool:
    """Permanently delete a knowledge item, its relationships, and its semantic chunk index."""
    resolved_id = resolve_knowledge_item_id(item_id, custom_path=custom_path)
    if resolved_id is None:
        return False
    with db(custom_path) as conn:
        conn.execute("DELETE FROM knowledge_relationships WHERE source_id = ? OR target_id = ?", (resolved_id, resolved_id))
        res = conn.execute("DELETE FROM knowledge_items WHERE id = ?", (resolved_id,))
        deleted = res.rowcount > 0
    if deleted:
        delete_entity_index("knowledge_chunk", str(resolved_id), custom_path=custom_path)
    return deleted


def reindex_knowledge_base(
    *,
    only_pending_or_failed: bool = True,
    provider: Optional[BaseEmbeddingProvider] = None,
    custom_path: Optional[Path] = None,
    is_cancelled_fn: Optional[Callable[[], bool]] = None,
) -> dict[str, Any]:
    """Incrementally re-index knowledge base documents, recovering from partial indexing failures."""
    init_knowledge_schema(custom_path)
    items = list_knowledge_items(archived=0, limit=200, custom_path=custom_path)
    totals = {
        "documents_processed": 0,
        "chunks_indexed": 0,
        "chunks_skipped_unchanged": 0,
        "chunks_pending": 0,
        "chunks_failed": 0,
        "cancelled": False,
    }
    for item in items:
        if is_cancelled_fn and is_cancelled_fn():
            totals["cancelled"] = True
            break
        res = _index_knowledge_item(
            item,
            provider=provider,
            custom_path=custom_path,
            is_cancelled_fn=is_cancelled_fn,
            force_reindex=not only_pending_or_failed,
        )
        totals["documents_processed"] += 1
        totals["chunks_indexed"] += int(res.get("indexed", 0))
        totals["chunks_skipped_unchanged"] += int(res.get("skipped_unchanged", 0))
        totals["chunks_pending"] += int(res.get("pending", 0))
        totals["chunks_failed"] += int(res.get("failed", 0))
        if res.get("cancelled"):
            totals["cancelled"] = True
            break
    return totals


def get_knowledge_index_status(
    *,
    provider: Optional[BaseEmbeddingProvider] = None,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Return secret-free indexing health and coverage statistics for the Knowledge Base."""
    init_knowledge_schema(custom_path)
    with db(custom_path) as conn:
        total_docs = int(
            conn.execute("SELECT COUNT(*) FROM knowledge_items WHERE archived = 0").fetchone()[0]
        )
        archived_docs = int(
            conn.execute("SELECT COUNT(*) FROM knowledge_items WHERE archived = 1").fetchone()[0]
        )
        indexed_doc_ids = int(
            conn.execute(
                "SELECT COUNT(DISTINCT entity_id) FROM semantic_index_entries WHERE entity_type = 'knowledge_chunk' AND index_status = 'indexed'"
            ).fetchone()[0]
        )
    stats = get_semantic_index_stats(custom_path=custom_path, provider=provider)
    raw_kb = stats.get("knowledge_index") or {}
    kb_indexed = int(raw_kb.get("indexed_chunks", 0))
    kb_pending = int(raw_kb.get("pending_chunks", 0))
    kb_failed = int(raw_kb.get("failed_chunks", 0))
    kb_chunks = {
        "indexed": kb_indexed,
        "pending": kb_pending,
        "failed": kb_failed,
        "total": kb_indexed + kb_pending + kb_failed,
    }
    return {
        "total_documents": total_docs,
        "archived_documents": archived_docs,
        "indexed_documents": indexed_doc_ids,
        "chunks": kb_chunks,
        "cache_entries": stats["cache_entries"],
        "embedding": stats["embedding"],
        "retrieval_mode": stats["retrieval_mode"],
    }


def add_knowledge_relationship(
    source_id: int,
    target_id: int,
    relationship_type: str = "related_to",
    explanation: Optional[str] = None,
    custom_path: Optional[Path] = None,
) -> bool:
    """Add a relationship between two knowledge items."""
    if source_id == target_id:
        return False
    now = datetime.now(timezone.utc).isoformat()
    with db(custom_path) as conn:
        # Check if items exist
        src = conn.execute("SELECT id FROM knowledge_items WHERE id = ?", (source_id,)).fetchone()
        tgt = conn.execute("SELECT id FROM knowledge_items WHERE id = ?", (target_id,)).fetchone()
        if not src or not tgt:
            return False

        # Check duplicate
        dup = conn.execute(
            "SELECT id FROM knowledge_relationships WHERE source_id = ? AND target_id = ? AND relationship_type = ?",
            (source_id, target_id, relationship_type),
        ).fetchone()
        if dup:
            return True

        conn.execute(
            """INSERT INTO knowledge_relationships(source_id, target_id, relationship_type, explanation, created_at)
               VALUES (?, ?, ?, ?, ?)""",
            (source_id, target_id, relationship_type.strip() or "related_to", explanation, now),
        )
    return True

