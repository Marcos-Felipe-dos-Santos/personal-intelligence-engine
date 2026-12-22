-- PIE -- Personal Intelligence Engine
-- Migration 009: capture queue.
--
-- A message from a channel (such as a chat bot) is saved as a raw entry and
-- queued here in the same transaction. A worker categorizes it later. The
-- text itself stays only in raw_entries.

CREATE TABLE captures (
    raw_entry_id TEXT PRIMARY KEY REFERENCES raw_entries(id),
    channel TEXT NOT NULL CHECK (length(trim(channel)) > 0),
    -- Id of the message in the channel: receiving it twice changes nothing.
    external_id TEXT NOT NULL CHECK (length(trim(external_id)) > 0),
    state TEXT NOT NULL DEFAULT 'queued' CHECK (state IN ('queued', 'working', 'done', 'failed')),
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TEXT NOT NULL,
    -- Who is working on it and until when; after that, another worker may take it.
    lease_id TEXT,
    lease_until TEXT,
    last_error TEXT,
    -- Where the channel should answer (its own ids, never the text).
    reply_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (channel, external_id)
);

CREATE INDEX ix_captures_state_next ON captures(state, next_attempt_at);

-- Last contact with each channel, to notice a capture that stopped.
CREATE TABLE channel_state (
    channel TEXT PRIMARY KEY,
    last_ok_at TEXT,
    last_error_at TEXT,
    last_error TEXT
);
