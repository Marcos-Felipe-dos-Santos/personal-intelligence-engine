-- PIE — Personal Intelligence Engine
-- Migration 006: lookup indexes and FTS5 full-text search for the journal
--
-- entries_fts is a standalone FTS5 table (a copy, not external content): the
-- journal tables use TEXT primary keys, so their implicit rowids are not stable
-- enough for external-content FTS. Triggers keep it in sync with
-- structured_entries; raw_entries.content is immutable, so raw needs no trigger.
-- Any future migration that rebuilds structured_entries must recreate the three
-- structured_entries_fts_* triggers (tests/test_journal_fts.py checks them).

CREATE INDEX IF NOT EXISTS ix_structured_entries_raw_entry_id ON structured_entries(raw_entry_id);
CREATE INDEX IF NOT EXISTS ix_structured_entries_deleted_created ON structured_entries(deleted_at, created_at);
CREATE INDEX IF NOT EXISTS ix_structured_entries_project ON structured_entries(project);
CREATE INDEX IF NOT EXISTS ix_structured_entries_validation_status ON structured_entries(validation_status);
CREATE INDEX IF NOT EXISTS ix_audit_logs_raw_entry_id ON audit_logs(raw_entry_id);
CREATE INDEX IF NOT EXISTS ix_generated_files_raw_entry_id ON generated_files(raw_entry_id);
CREATE INDEX IF NOT EXISTS ix_revisions_structured_entry_id ON structured_entry_revisions(structured_entry_id);

CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(
    structured_entry_id UNINDEXED,
    summary,
    project,
    tags,
    content,
    tokenize = 'unicode61 remove_diacritics 2'
);

CREATE TRIGGER IF NOT EXISTS structured_entries_fts_ai
AFTER INSERT ON structured_entries
BEGIN
    INSERT INTO entries_fts (structured_entry_id, summary, project, tags, content)
    VALUES (
        NEW.id,
        NEW.summary,
        coalesce(NEW.project, ''),
        (SELECT coalesce(group_concat(value, ' '), '') FROM json_each(NEW.structured_json, '$.tags')),
        (SELECT content FROM raw_entries WHERE id = NEW.raw_entry_id)
    );
END;

CREATE TRIGGER IF NOT EXISTS structured_entries_fts_au
AFTER UPDATE OF summary, project, structured_json ON structured_entries
BEGIN
    DELETE FROM entries_fts WHERE structured_entry_id = OLD.id;
    INSERT INTO entries_fts (structured_entry_id, summary, project, tags, content)
    VALUES (
        NEW.id,
        NEW.summary,
        coalesce(NEW.project, ''),
        (SELECT coalesce(group_concat(value, ' '), '') FROM json_each(NEW.structured_json, '$.tags')),
        (SELECT content FROM raw_entries WHERE id = NEW.raw_entry_id)
    );
END;

CREATE TRIGGER IF NOT EXISTS structured_entries_fts_ad
AFTER DELETE ON structured_entries
BEGIN
    DELETE FROM entries_fts WHERE structured_entry_id = OLD.id;
END;

-- Backfill entries created before this migration.
INSERT INTO entries_fts (structured_entry_id, summary, project, tags, content)
SELECT
    s.id,
    s.summary,
    coalesce(s.project, ''),
    (SELECT coalesce(group_concat(value, ' '), '') FROM json_each(s.structured_json, '$.tags')),
    r.content
FROM structured_entries s
JOIN raw_entries r ON r.id = s.raw_entry_id;
