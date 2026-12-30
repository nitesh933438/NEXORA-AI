-- NEXORA AI Production PostgreSQL + pgvector Initial Schema (Phase 8)
-- Excludes Gmail and Google Calendar integrations by policy.

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT 'New Conversation',
    project_id TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS messages (
    id BIGSERIAL PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_messages_conv_created ON messages(conversation_id, created_at);

CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    goals JSONB NOT NULL DEFAULT '[]'::jsonb,
    important_decisions JSONB NOT NULL DEFAULT '[]'::jsonb,
    architecture_notes TEXT NOT NULL DEFAULT '',
    completed_milestones JSONB NOT NULL DEFAULT '[]'::jsonb,
    pending_tasks JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS memories (
    id BIGSERIAL PRIMARY KEY,
    content TEXT NOT NULL UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS personal_memories (
    id BIGSERIAL PRIMARY KEY,
    category TEXT NOT NULL DEFAULT 'saved_facts',
    content TEXT NOT NULL,
    summary TEXT,
    source_conversation_id TEXT,
    confidence DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    user_approval_status TEXT NOT NULL DEFAULT 'approved',
    archive_status TEXT NOT NULL DEFAULT 'active',
    project_id TEXT REFERENCES projects(id) ON DELETE SET NULL,
    is_superseded_by BIGINT REFERENCES personal_memories(id) ON DELETE SET NULL,
    expiration_at TIMESTAMPTZ,
    last_accessed_at TIMESTAMPTZ,
    scope TEXT NOT NULL DEFAULT 'global',
    source_type TEXT NOT NULL DEFAULT 'explicit_user',
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    legacy_id TEXT,
    content_hash TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_pg_pm_category_status ON personal_memories(category, archive_status, user_approval_status);
CREATE INDEX IF NOT EXISTS idx_pg_pm_content_hash ON personal_memories(content_hash);

CREATE TABLE IF NOT EXISTS semantic_chunks (
    id TEXT PRIMARY KEY,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    parent_id TEXT,
    chunk_index INTEGER NOT NULL DEFAULT 0,
    chunk_text TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    embedding_model TEXT NOT NULL DEFAULT 'text-embedding-004',
    embedding vector(768),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_pg_semantic_entity ON semantic_chunks(entity_type, entity_id);

CREATE TABLE IF NOT EXISTS paired_devices (
    device_id TEXT PRIMARY KEY,
    device_name TEXT NOT NULL,
    platform TEXT NOT NULL,
    created_at TEXT NOT NULL,
    last_seen_at TEXT,
    credential_hash TEXT NOT NULL,
    credential_version INTEGER NOT NULL DEFAULT 1,
    credential_expires_at DOUBLE PRECISION NOT NULL,
    permission_scopes JSONB NOT NULL DEFAULT '[]'::jsonb,
    status TEXT NOT NULL DEFAULT 'active',
    revoked_at TEXT,
    revoked_reason TEXT,
    paired_via_challenge_id TEXT
);

CREATE TABLE IF NOT EXISTS cloud_agent_tunnels (
    agent_id TEXT PRIMARY KEY,
    device_name TEXT NOT NULL,
    platform TEXT NOT NULL,
    app_version TEXT NOT NULL DEFAULT '1.0.0',
    capabilities_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    status TEXT NOT NULL DEFAULT 'offline',
    connected_at_utc TIMESTAMPTZ,
    last_heartbeat_utc TIMESTAMPTZ,
    disconnected_at_utc TIMESTAMPTZ,
    rtt_ms DOUBLE PRECISION
);

CREATE TABLE IF NOT EXISTS companion_push_tokens (
    device_id TEXT PRIMARY KEY REFERENCES paired_devices(device_id) ON DELETE CASCADE,
    fcm_token TEXT NOT NULL,
    platform TEXT NOT NULL DEFAULT 'android',
    app_version TEXT NOT NULL DEFAULT '1.0.0',
    updated_at_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_push_status TEXT,
    last_push_at_utc TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS companion_event_outbox (
    event_id TEXT PRIMARY KEY,
    device_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at_epoch DOUBLE PRECISION NOT NULL,
    delivered_at_utc TIMESTAMPTZ,
    acked_at_utc TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_pg_outbox_device_status ON companion_event_outbox(device_id, status, created_at_epoch);

CREATE TABLE IF NOT EXISTS cross_device_sync_state (
    domain TEXT NOT NULL,
    record_id TEXT NOT NULL,
    device_id TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    last_modified_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_modified_epoch DOUBLE PRECISION NOT NULL,
    checksum TEXT NOT NULL,
    payload_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    conflict_status TEXT NOT NULL DEFAULT 'synced',
    PRIMARY KEY(domain, record_id)
);

CREATE TABLE IF NOT EXISTS cross_device_offline_queue (
    queue_id TEXT PRIMARY KEY,
    device_id TEXT NOT NULL,
    domain TEXT NOT NULL,
    action_type TEXT NOT NULL,
    payload_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    idempotency_key TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL DEFAULT 'queued',
    retry_count INTEGER NOT NULL DEFAULT 0,
    max_retries INTEGER NOT NULL DEFAULT 5,
    last_error TEXT NOT NULL DEFAULT '',
    queued_at_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_attempt_at_utc TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS smart_reminders (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    due_at_utc TIMESTAMPTZ NOT NULL,
    local_time_spec TEXT NOT NULL DEFAULT '09:00',
    timezone TEXT NOT NULL DEFAULT 'UTC',
    recurrence_type TEXT NOT NULL DEFAULT 'once',
    recurrence_config_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    priority TEXT NOT NULL DEFAULT 'normal',
    status TEXT NOT NULL DEFAULT 'active',
    snoozed_until_utc TIMESTAMPTZ,
    snooze_count INTEGER NOT NULL DEFAULT 0,
    last_fired_at_utc TIMESTAMPTZ,
    last_fired_slot_key TEXT,
    next_fire_at_utc TIMESTAMPTZ NOT NULL,
    source_channel TEXT NOT NULL DEFAULT 'web',
    created_by_device_id TEXT,
    project_id TEXT,
    task_id TEXT,
    confirmed_by_user BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS security_audit_events (
    event_id TEXT PRIMARY KEY,
    event_type TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    scope_required TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    method TEXT NOT NULL,
    status TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_pg_audit_created ON security_audit_events(created_at DESC);
