-- PIE -- Personal Intelligence Engine
-- Migration 008: life areas, and several types and areas per entry.
--
-- The lists live in structured_entries.structured_json ($.types, $.areas), so
-- revisions, exports and reprocessing already carry them. The entry_type
-- column stays as the main type (always $.types[0]). Entries created before
-- this migration have no lists and count as a single type; nothing is rewritten.

CREATE TABLE areas (
    id TEXT PRIMARY KEY CHECK (length(id) BETWEEN 1 AND 16),
    name TEXT NOT NULL CHECK (length(trim(name)) > 0),
    description TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

INSERT INTO areas (id, name, description) VALUES
    ('saude', 'Saúde', 'corpo, mente, sono, exercício, consultas'),
    ('trabalho', 'Trabalho', 'emprego, clientes, carreira'),
    ('estudos', 'Estudos', 'cursos, leituras, aprendizado'),
    ('financas', 'Finanças', 'gastos, contas, orçamento, compras importantes'),
    ('pessoas', 'Pessoas', 'família, amigos, relacionamentos'),
    ('casa', 'Casa', 'moradia, tarefas domésticas, consertos'),
    ('lazer', 'Lazer', 'hobbies, viagens, filmes, jogos, passeios'),
    ('projetos', 'Projetos', 'projetos pessoais, inclusive de programação');

-- One definition of what is searchable, used by the triggers, by the backfill
-- below and by EntriesRepository.rebuild_search_index.
CREATE VIEW entries_fts_source AS
SELECT
    s.id AS structured_entry_id,
    s.summary AS summary,
    coalesce(s.project, '') AS project,
    (SELECT coalesce(group_concat(value, ' '), '') FROM json_each(s.structured_json, '$.tags'))
        || ' ' ||
    (SELECT coalesce(group_concat(j.value || ' ' || coalesce(a.name, ''), ' '), '')
       FROM json_each(s.structured_json, '$.areas') AS j LEFT JOIN areas AS a ON a.id = j.value) AS tags,
    r.content AS content
FROM structured_entries AS s
JOIN raw_entries AS r ON r.id = s.raw_entry_id;

DROP TRIGGER structured_entries_fts_ai;
DROP TRIGGER structured_entries_fts_au;

CREATE TRIGGER structured_entries_fts_ai
AFTER INSERT ON structured_entries
BEGIN
    INSERT INTO entries_fts (structured_entry_id, summary, project, tags, content)
    SELECT structured_entry_id, summary, project, tags, content
    FROM entries_fts_source WHERE structured_entry_id = NEW.id;
END;

CREATE TRIGGER structured_entries_fts_au
AFTER UPDATE OF summary, project, structured_json ON structured_entries
BEGIN
    DELETE FROM entries_fts WHERE structured_entry_id = OLD.id;
    INSERT INTO entries_fts (structured_entry_id, summary, project, tags, content)
    SELECT structured_entry_id, summary, project, tags, content
    FROM entries_fts_source WHERE structured_entry_id = NEW.id;
END;

-- New audit action 'area_changed'. SQLite cannot alter CHECK constraints in
-- place, so audit_logs is recreated with every row, and its index with it.
CREATE TABLE audit_logs_new (
    id TEXT PRIMARY KEY,
    raw_entry_id TEXT,
    action TEXT NOT NULL
        CHECK (action IN (
            'entry_created',
            'extraction_completed',
            'validation_completed',
            'structured_entry_created',
            'markdown_generated',
            'report_generated',
            'low_confidence',
            'validation_failed',
            'review_approved',
            'review_rejected',
            'review_edited',
            'entry_deleted',
            'entry_restored',
            'entries_purged',
            'area_changed'
        )),
    actor TEXT NOT NULL CHECK (length(trim(actor)) > 0),
    method TEXT,
    model_name TEXT,
    prompt_version TEXT,
    input_hash TEXT,
    output_hash TEXT,
    status TEXT NOT NULL CHECK (status IN ('success', 'warning', 'error')),
    error_message TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (raw_entry_id) REFERENCES raw_entries(id)
);

INSERT INTO audit_logs_new (
    id,
    raw_entry_id,
    action,
    actor,
    method,
    model_name,
    prompt_version,
    input_hash,
    output_hash,
    status,
    error_message,
    created_at
)
SELECT
    id,
    raw_entry_id,
    action,
    actor,
    method,
    model_name,
    prompt_version,
    input_hash,
    output_hash,
    status,
    error_message,
    created_at
FROM audit_logs;

DROP TABLE audit_logs;
ALTER TABLE audit_logs_new RENAME TO audit_logs;

CREATE INDEX IF NOT EXISTS ix_audit_logs_raw_entry_id ON audit_logs(raw_entry_id);
