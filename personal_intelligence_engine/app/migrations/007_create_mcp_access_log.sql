-- PIE — Migration 007: MCP access log.
--
-- One row per MCP tool call (and per `pie audit prune`). The text of a search
-- is never stored: only an HMAC-SHA256 under a local key ($PIE_HOME/secrets/
-- audit.key) and its length, so the same query can be recognised without
-- being readable. params_json holds filters, limits and ids, never free text.
-- Kept apart from audit_logs, whose rows reference raw entries.

CREATE TABLE IF NOT EXISTS mcp_access_log (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    session_id TEXT,
    tool TEXT NOT NULL CHECK (length(trim(tool)) > 0),
    params_json TEXT NOT NULL DEFAULT '{}',
    query_hmac TEXT CHECK (query_hmac IS NULL OR length(query_hmac) = 64),
    query_len INTEGER CHECK (query_len IS NULL OR query_len >= 0),
    returned_ids_json TEXT NOT NULL DEFAULT '[]',
    chars_returned INTEGER NOT NULL DEFAULT 0 CHECK (chars_returned >= 0),
    status TEXT NOT NULL CHECK (status IN ('success', 'error')),
    error_code TEXT,
    duration_ms INTEGER CHECK (duration_ms IS NULL OR duration_ms >= 0)
);

CREATE INDEX IF NOT EXISTS ix_mcp_access_log_created ON mcp_access_log(created_at);
