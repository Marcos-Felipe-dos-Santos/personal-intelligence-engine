-- PIE — document index (index.db)
-- Migration 001: sources, documents, chunks, FTS5, embeddings and ingest runs.
--
-- index.db is derived data: it can be deleted and rebuilt from the sources.
-- Offsets (char_start/char_end) refer to the document text normalized with
-- index.normalize (version stored in documents.norm_version).

CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('folder', 'karakeep', 'paperless')),
    name TEXT NOT NULL UNIQUE CHECK (length(trim(name)) > 0),
    root TEXT,
    base_url TEXT,
    config_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES sources(id),
    rel_path TEXT,
    url TEXT,
    external_id TEXT,
    title TEXT,
    mime TEXT NOT NULL,
    content_hash TEXT NOT NULL CHECK (length(content_hash) = 64),
    norm_version INTEGER NOT NULL DEFAULT 1,
    mtime_ns INTEGER,
    size INTEGER,
    meta_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL CHECK (status IN ('active', 'duplicate', 'error', 'deleted', 'skipped')),
    duplicate_of INTEGER REFERENCES documents(id),
    error TEXT,
    deleted_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    CHECK (rel_path IS NOT NULL OR external_id IS NOT NULL)
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_documents_path ON documents(source_id, rel_path) WHERE rel_path IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ux_documents_external ON documents(source_id, external_id) WHERE external_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_documents_hash ON documents(content_hash);
CREATE INDEX IF NOT EXISTS ix_documents_status ON documents(status, source_id);

-- INTEGER PRIMARY KEY gives a stable rowid for the external-content FTS table.
-- Re-chunking upserts by (document_id, ordinal) so chunk ids stay stable.
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY,
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
    text TEXT NOT NULL CHECK (length(text) > 0),
    heading_path TEXT NOT NULL DEFAULT '',
    char_start INTEGER NOT NULL CHECK (char_start >= 0),
    char_end INTEGER NOT NULL,
    token_estimate INTEGER NOT NULL CHECK (token_estimate > 0),
    hash TEXT NOT NULL,
    UNIQUE (document_id, ordinal),
    CHECK (char_end > char_start)
);

CREATE INDEX IF NOT EXISTS ix_chunks_hash ON chunks(hash);

-- External content: FTS5 reads columns from chunks by name, so only chunk
-- columns can be listed here. The document title comes from a JOIN.
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    text,
    heading_path,
    content = 'chunks',
    content_rowid = 'id',
    tokenize = 'unicode61 remove_diacritics 2'
);

CREATE TRIGGER IF NOT EXISTS chunks_fts_ai AFTER INSERT ON chunks
BEGIN
    INSERT INTO chunks_fts (rowid, text, heading_path) VALUES (NEW.id, NEW.text, NEW.heading_path);
END;

CREATE TRIGGER IF NOT EXISTS chunks_fts_ad AFTER DELETE ON chunks
BEGIN
    INSERT INTO chunks_fts (chunks_fts, rowid, text, heading_path) VALUES ('delete', OLD.id, OLD.text, OLD.heading_path);
END;

CREATE TRIGGER IF NOT EXISTS chunks_fts_au AFTER UPDATE OF text, heading_path ON chunks
BEGIN
    INSERT INTO chunks_fts (chunks_fts, rowid, text, heading_path) VALUES ('delete', OLD.id, OLD.text, OLD.heading_path);
    INSERT INTO chunks_fts (rowid, text, heading_path) VALUES (NEW.id, NEW.text, NEW.heading_path);
END;

CREATE TABLE IF NOT EXISTS embedding_models (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    dim INTEGER NOT NULL CHECK (dim > 0),
    onnx_sha256 TEXT NOT NULL CHECK (length(onnx_sha256) = 64),
    revision TEXT,
    query_prefix TEXT NOT NULL DEFAULT 'query: ',
    passage_prefix TEXT NOT NULL DEFAULT 'passage: ',
    active INTEGER NOT NULL DEFAULT 0 CHECK (active IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (name, onnx_sha256)
);

-- Keyed by chunk content, not chunk id: vectors survive re-chunking and moves.
-- Orphans (hash with no chunk) are removed at the end of each ingest run.
CREATE TABLE IF NOT EXISTS chunk_vectors (
    chunk_hash TEXT NOT NULL,
    model_id INTEGER NOT NULL REFERENCES embedding_models(id) ON DELETE CASCADE,
    vec BLOB NOT NULL,
    PRIMARY KEY (chunk_hash, model_id)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS ingest_runs (
    id INTEGER PRIMARY KEY,
    source_id INTEGER REFERENCES sources(id),
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL CHECK (status IN ('running', 'ok', 'error', 'aborted')),
    scanned INTEGER NOT NULL DEFAULT 0,
    added INTEGER NOT NULL DEFAULT 0,
    updated INTEGER NOT NULL DEFAULT 0,
    moved INTEGER NOT NULL DEFAULT 0,
    deleted INTEGER NOT NULL DEFAULT 0,
    skipped INTEGER NOT NULL DEFAULT 0,
    errors INTEGER NOT NULL DEFAULT 0,
    error TEXT
);
