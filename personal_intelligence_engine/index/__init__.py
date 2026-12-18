"""Document index: ingestion, chunking and search over external sources.

Separate from the journal (ADR-0001): this package must not import
personal_intelligence_engine.app. Shared SQLite access lives in
personal_intelligence_engine.storage.
"""
