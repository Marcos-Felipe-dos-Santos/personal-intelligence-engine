"""Repository for raw_entries and structured_entries tables."""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

from personal_intelligence_engine.app.domain.schemas import (
    GeneratedFile,
    RawEntry,
    StructuredEntry,
)
from personal_intelligence_engine.app.repositories.database import Database
from personal_intelligence_engine.storage.fts import (
    MATCH_ALL,
    MATCH_ANY,
    build_any_word_query,
    build_fts_query,
    content_words,
    fold,
    query_terms,
)

_log = logging.getLogger(__name__)

# Whether a list of the stored payload ($.types, $.areas) has a value.
_IN_LIST = "EXISTS (SELECT 1 FROM json_each(s.structured_json, '$.{key}') WHERE value = ?)"


def _fts_match_source(row: dict, terms: list[str]) -> str:
    """Report the highest-weighted field that contains a query term (same labels as the LIKE search)."""
    fields = (
        ("summary", row.get("summary")),
        ("project", row.get("project")),
        ("structured_json", row.pop("fts_tags", None)),
        ("raw_content", row.get("raw_content")),
    )
    for label, value in fields:
        folded = fold(value or "")
        if any(term in folded for term in terms):
            return label
    return "unknown"


class EntriesRepository:
    """Persistence operations for entries."""

    def __init__(self, db: Database, *, include_private: bool = True) -> None:
        self._db = db
        # False for readers that hand entries to a remote AI (the MCP diary server).
        self.include_private = include_private

    def _visible(self, raw_id_column: str) -> list[str]:
        """Extra WHERE clauses that hide private entries from this repository's readers."""
        if self.include_private:
            return []
        return [
            f"{raw_id_column} NOT IN (SELECT id FROM raw_entries WHERE json_extract(metadata_json, '$.private') = 1)"
        ]

    def known_projects(self, limit: int = 40) -> list[str]:
        """Names of the most used projects, without private entries or names the AI made up and nobody confirmed."""
        rows = self._db.fetchall(
            """
            SELECT s.project, COUNT(*) AS n
            FROM structured_entries s JOIN raw_entries r ON r.id = s.raw_entry_id
            WHERE s.project IS NOT NULL AND s.deleted_at IS NULL
              AND coalesce(json_extract(r.metadata_json, '$.private'), 0) = 0
              AND (s.validation_status = 'valid' OR NOT EXISTS (
                SELECT 1 FROM json_each(s.structured_json, '$.extra.doubts') d WHERE d.value = 'new_project'
              ))
            GROUP BY s.project ORDER BY n DESC, s.project LIMIT ?;
            """,
            (limit,),
        )
        return [row["project"] for row in rows]

    # --- Raw Entries ---

    def insert_raw_entry(self, entry: RawEntry) -> None:
        """Insert a new raw entry."""
        self._db.execute(
            """
            INSERT INTO raw_entries (id, content, source, status, created_at, updated_at, metadata_json, content_hash)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                entry.id,
                entry.content,
                entry.source,
                entry.status.value,
                entry.created_at,
                entry.updated_at,
                entry.metadata_json,
                entry.content_hash,
            ),
        )
        self._db.commit()

    def get_raw_entry(self, entry_id: str) -> RawEntry | None:
        """Fetch a raw entry by ID."""
        row = self._db.fetchone("SELECT * FROM raw_entries WHERE id = ?;", (entry_id,))
        if row is None:
            return None
        return RawEntry(**dict(row))

    def update_raw_entry_status(self, entry_id: str, status: str, updated_at: str) -> None:
        """Update the status of a raw entry."""
        self._db.execute(
            "UPDATE raw_entries SET status = ?, updated_at = ? WHERE id = ?;",
            (status, updated_at, entry_id),
        )
        self._db.commit()

    def list_retry_candidates(self, limit: int = 50) -> list[dict]:
        """List recoverable IDs without exposing stored text."""
        rows = self._db.fetchall(
            """
            SELECT r.id, r.status, r.created_at FROM raw_entries r
            WHERE r.deleted_at IS NULL AND r.status IN ('error', 'pending')
              AND NOT EXISTS (SELECT 1 FROM structured_entries s WHERE s.raw_entry_id = r.id)
            ORDER BY r.created_at LIMIT ?;
            """,
            (limit,),
        )
        return [dict(row) for row in rows]

    def get_retry_candidate(self, raw_entry_id: str) -> RawEntry | None:
        row = self._db.fetchone(
            """
            SELECT r.* FROM raw_entries r
            WHERE r.id = ? AND r.deleted_at IS NULL AND r.status IN ('error', 'pending')
              AND NOT EXISTS (SELECT 1 FROM structured_entries s WHERE s.raw_entry_id = r.id);
            """,
            (raw_entry_id,),
        )
        return RawEntry(**dict(row)) if row is not None else None

    # --- Structured Entries ---

    def insert_structured_entry(self, entry: StructuredEntry) -> None:
        """Insert a new structured entry."""
        self._db.execute(
            """
            INSERT INTO structured_entries
                (id, raw_entry_id, entry_type, project, summary, confidence,
                 structured_json, validation_status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                entry.id,
                entry.raw_entry_id,
                entry.entry_type.value,
                entry.project,
                entry.summary,
                entry.confidence,
                entry.structured_json,
                entry.validation_status.value,
                entry.created_at,
                entry.updated_at,
            ),
        )
        self._db.commit()

    def get_structured_entry(self, entry_id: str) -> StructuredEntry | None:
        """Fetch a structured entry by ID."""
        row = self._db.fetchone("SELECT * FROM structured_entries WHERE id = ?;", (entry_id,))
        if row is None:
            return None
        return StructuredEntry(**dict(row))

    def get_structured_entry_by_raw_id(self, raw_entry_id: str) -> StructuredEntry | None:
        """Fetch a structured entry by its raw_entry_id."""
        row = self._db.fetchone(
            "SELECT * FROM structured_entries WHERE raw_entry_id = ?;",
            (raw_entry_id,),
        )
        if row is None:
            return None
        return StructuredEntry(**dict(row))

    def get_structured_entries_by_date(self, date_str: str) -> list[StructuredEntry]:
        """Fetch all non-deleted structured entries created on a given date (YYYY-MM-DD)."""
        rows = self._db.fetchall(
            f"SELECT * FROM structured_entries WHERE created_at LIKE ? AND {' AND '.join(['deleted_at IS NULL', *self._visible('raw_entry_id')])} ORDER BY created_at;",
            (f"{date_str}%",),
        )
        return [StructuredEntry(**dict(row)) for row in rows]

    def list_entries_needing_review(self) -> list[dict]:
        """Fetch non-deleted structured entries whose raw entry is marked as needs_review."""
        rows = self._db.fetchall(
            """
            SELECT
                s.id AS structured_entry_id,
                s.raw_entry_id AS raw_entry_id,
                s.entry_type AS entry_type,
                s.project AS project,
                s.summary AS summary,
                s.confidence AS confidence,
                s.structured_json AS structured_json,
                s.validation_status AS validation_status,
                s.created_at AS created_at,
                r.content AS raw_content,
                r.status AS raw_status
            FROM structured_entries s
            JOIN raw_entries r ON r.id = s.raw_entry_id
            WHERE r.status = 'needs_review'
              AND s.deleted_at IS NULL
              AND r.deleted_at IS NULL
            ORDER BY s.created_at;
            """
        )
        return [dict(row) for row in rows]

    def get_review_entry(self, structured_entry_id: str) -> dict | None:
        """Fetch one structured entry in review by structured entry ID."""
        row = self._db.fetchone(
            """
            SELECT
                s.id AS structured_entry_id,
                s.raw_entry_id AS raw_entry_id,
                s.entry_type AS entry_type,
                s.project AS project,
                s.summary AS summary,
                s.confidence AS confidence,
                s.structured_json AS structured_json,
                s.validation_status AS validation_status,
                s.created_at AS created_at,
                r.content AS raw_content,
                r.status AS raw_status
            FROM structured_entries s
            JOIN raw_entries r ON r.id = s.raw_entry_id
            WHERE s.id = ? AND r.status = 'needs_review'
              AND s.deleted_at IS NULL
              AND r.deleted_at IS NULL;
            """,
            (structured_entry_id,),
        )
        if row is None:
            return None
        return dict(row)

    def get_review_candidate(self, structured_entry_id: str) -> dict | None:
        """Fetch one non-deleted structured entry with raw status for review decisions."""
        row = self._db.fetchone(
            """
            SELECT
                s.id AS structured_entry_id,
                s.raw_entry_id AS raw_entry_id,
                s.entry_type AS entry_type,
                s.project AS project,
                s.summary AS summary,
                s.confidence AS confidence,
                s.structured_json AS structured_json,
                s.validation_status AS validation_status,
                s.created_at AS created_at,
                s.updated_at AS updated_at,
                r.content AS raw_content,
                r.status AS raw_status
            FROM structured_entries s
            JOIN raw_entries r ON r.id = s.raw_entry_id
            WHERE s.id = ?
              AND s.deleted_at IS NULL
              AND r.deleted_at IS NULL;
            """,
            (structured_entry_id,),
        )
        if row is None:
            return None
        return dict(row)

    def mark_review_entry_approved(
        self,
        *,
        structured_entry_id: str,
        raw_entry_id: str,
        updated_at: str,
    ) -> None:
        """Mark a review entry as processed and valid."""
        self._db.execute(
            "UPDATE raw_entries SET status = ?, updated_at = ? WHERE id = ?;",
            ("processed", updated_at, raw_entry_id),
        )
        self._db.execute(
            "UPDATE structured_entries SET validation_status = ?, updated_at = ? WHERE id = ?;",
            ("valid", updated_at, structured_entry_id),
        )
        self._db.commit()

    def mark_review_entry_rejected(
        self,
        *,
        structured_entry_id: str,
        raw_entry_id: str,
        updated_at: str,
    ) -> None:
        """Mark a review entry as processed and invalid."""
        self._db.execute(
            "UPDATE raw_entries SET status = ?, updated_at = ? WHERE id = ?;",
            ("processed", updated_at, raw_entry_id),
        )
        self._db.execute(
            "UPDATE structured_entries SET validation_status = ?, updated_at = ? WHERE id = ?;",
            ("invalid", updated_at, structured_entry_id),
        )
        self._db.commit()

    # --- Entries List / Show / Search ---

    def list_entries(
        self,
        *,
        entry_type: str | None = None,
        project: str | None = None,
        area: str | None = None,
        validation_status: str | None = None,
        limit: int = 50,
    ) -> list[dict]:
        """List non-deleted structured entries with optional filters."""
        clauses, filter_params = self._filters(entry_type, project, area, validation_status)
        params: list[str | int] = [*filter_params]

        where = "WHERE " + " AND ".join(clauses)

        sql = f"""
            SELECT
                s.id              AS structured_entry_id,
                s.raw_entry_id    AS raw_entry_id,
                s.entry_type      AS entry_type,
                s.project         AS project,
                s.summary         AS summary,
                s.confidence      AS confidence,
                s.structured_json AS structured_json,
                s.validation_status AS validation_status,
                s.created_at      AS created_at
            FROM structured_entries s
            JOIN raw_entries r ON r.id = s.raw_entry_id
            {where}
            ORDER BY s.created_at DESC
            LIMIT ?;
        """
        params.append(limit)
        rows = self._db.fetchall(sql, tuple(params))
        return [dict(row) for row in rows]

    def get_entry_detail(self, structured_entry_id: str) -> dict | None:
        """Fetch full detail for one structured entry."""
        row = self._db.fetchone(
            f"""
            SELECT
                s.id              AS structured_entry_id,
                s.raw_entry_id    AS raw_entry_id,
                s.entry_type      AS entry_type,
                s.project         AS project,
                s.summary         AS summary,
                s.confidence      AS confidence,
                s.structured_json AS structured_json,
                s.validation_status AS validation_status,
                s.created_at      AS created_at,
                s.updated_at      AS updated_at,
                r.content         AS raw_content,
                r.metadata_json   AS raw_metadata_json
            FROM structured_entries s
            JOIN raw_entries r ON r.id = s.raw_entry_id
            WHERE {' AND '.join(['s.id = ?', *self._visible('s.raw_entry_id')])}
              AND s.deleted_at IS NULL
              AND r.deleted_at IS NULL;
            """,
            (structured_entry_id,),
        )
        if row is None:
            return None
        return dict(row)

    def search_entries(
        self,
        query: str,
        *,
        entry_type: str | None = None,
        project: str | None = None,
        area: str | None = None,
        validation_status: str | None = None,
        limit: int = 50,
    ) -> list[dict]:
        """Search non-deleted entries: every word, then substring (LIKE), then any word.

        FTS5 ignores accents and case (unicode61 remove_diacritics 2) and ranks
        summary > project/tags > raw content. When it finds nothing, or the query
        has no word characters, the substring search runs, so partial words
        ("ipelin" -> "pipeline") still match. The last resort is any content word
        of the query, which is what makes whole questions work; those rows carry
        match = "any" (the others, "all").
        """
        filters, filter_params = self._filters(entry_type, project, area, validation_status)
        match, terms, rows = MATCH_ALL, query_terms(query), []
        match_query = build_fts_query(query)
        if match_query is not None:
            rows = self._search_fts(match_query, filters, filter_params, limit)
        if not rows:
            substring_rows = self._search_like(query, filters, filter_params, limit)
            if substring_rows:
                return [{**row, "match": MATCH_ALL} for row in substring_rows]
            any_word_query = build_any_word_query(query)
            if any_word_query is not None:
                rows = self._search_fts(any_word_query, filters, filter_params, limit)
                match, terms = MATCH_ANY, [fold(word) for word in content_words(query)]
        for row in rows:
            row["match_source"] = _fts_match_source(row, terms)
            row["match"] = match
        return rows

    def _filters(
        self, entry_type: str | None, project: str | None, area: str | None, validation_status: str | None
    ) -> tuple[list[str], list[str]]:
        clauses = ["s.deleted_at IS NULL", "r.deleted_at IS NULL", *self._visible("s.raw_entry_id")]
        params: list[str] = []
        if entry_type is not None:
            # The column has the main type; the others are in the payload.
            clauses.append(f"(s.entry_type = ? OR {_IN_LIST.format(key='types')})")
            params.extend([entry_type, entry_type])
        if area is not None:
            clauses.append(_IN_LIST.format(key="areas"))
            params.append(area)
        if project is not None:
            clauses.append("s.project = ?")
            params.append(project)
        if validation_status is not None:
            clauses.append("s.validation_status = ?")
            params.append(validation_status)
        return clauses, params

    def _search_fts(self, match_query: str, filters: list[str], params: list[str], limit: int) -> list[dict]:
        where = " AND ".join(["entries_fts MATCH ?", *filters])
        sql = f"""
            SELECT
                s.id              AS structured_entry_id,
                s.raw_entry_id    AS raw_entry_id,
                s.entry_type      AS entry_type,
                s.project         AS project,
                s.summary         AS summary,
                s.confidence      AS confidence,
                s.structured_json AS structured_json,
                s.validation_status AS validation_status,
                s.created_at      AS created_at,
                r.content         AS raw_content,
                entries_fts.tags  AS fts_tags
            FROM entries_fts
            JOIN structured_entries s ON s.id = entries_fts.structured_entry_id
            JOIN raw_entries r ON r.id = s.raw_entry_id
            WHERE {where}
            ORDER BY bm25(entries_fts, 0.0, 3.0, 2.0, 2.0, 1.0), s.created_at DESC
            LIMIT ?;
        """
        rows = self._db.fetchall(sql, (match_query, *params, limit))
        return [dict(row) for row in rows]

    def _search_like(self, query: str, filters: list[str], filter_params: list[str], limit: int) -> list[dict]:
        like_pattern = f"%{query}%"
        clauses = [
            "(r.content LIKE ? OR s.summary LIKE ? OR s.project LIKE ? OR s.structured_json LIKE ?)",
            *filters,
        ]
        params: list[str | int] = [like_pattern, like_pattern, like_pattern, like_pattern, *filter_params]

        where = "WHERE " + " AND ".join(clauses)

        sql = f"""
            SELECT
                s.id              AS structured_entry_id,
                s.raw_entry_id    AS raw_entry_id,
                s.entry_type      AS entry_type,
                s.project         AS project,
                s.summary         AS summary,
                s.confidence      AS confidence,
                s.structured_json AS structured_json,
                s.validation_status AS validation_status,
                s.created_at      AS created_at,
                r.content         AS raw_content,
                CASE
                    WHEN s.summary LIKE ? THEN 'summary'
                    WHEN s.project LIKE ? THEN 'project'
                    WHEN s.structured_json LIKE ? THEN 'structured_json'
                    WHEN r.content LIKE ? THEN 'raw_content'
                    ELSE 'unknown'
                END AS match_source
            FROM structured_entries s
            JOIN raw_entries r ON r.id = s.raw_entry_id
            {where}
            ORDER BY s.created_at DESC
            LIMIT ?;
        """
        params_full = [like_pattern, like_pattern, like_pattern, like_pattern] + params + [limit]
        rows = self._db.fetchall(sql, tuple(params_full))
        return [dict(row) for row in rows]

    def search_index_problem(self) -> str | None:
        """Return None when entries_fts covers exactly the structured entries, else what is wrong.

        Runs FTS5's own integrity check, then compares the indexed ids with
        structured_entries (entries_fts is a copy, so drift is not caught by the
        integrity check alone). Returns None when the FTS migration is not applied.
        """
        exists = self._db.fetchone("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'entries_fts';")
        if exists is None:
            return None
        try:
            self._db.execute("INSERT INTO entries_fts (entries_fts) VALUES ('integrity-check');")
        except sqlite3.OperationalError:
            raise  # busy or locked: the caller reports "not checked", not a broken index
        except sqlite3.DatabaseError as exc:
            return str(exc)
        indexed = [row[0] for row in self._db.fetchall("SELECT structured_entry_id FROM entries_fts;")]
        entries = {row[0] for row in self._db.fetchall("SELECT id FROM structured_entries;")}
        missing = len(entries - set(indexed))
        extra = len(set(indexed) - entries) + (len(indexed) - len(set(indexed)))
        if missing or extra:
            return f"{missing} entries missing from the index, {extra} stale or duplicate rows"
        return None

    def rebuild_search_index(self) -> int:
        """Repopulate entries_fts from the journal tables; return the number of indexed entries."""
        with self._db.transaction():
            self._db.execute("DELETE FROM entries_fts;")
            self._db.execute(
                "INSERT INTO entries_fts (structured_entry_id, summary, project, tags, content) "
                "SELECT structured_entry_id, summary, project, tags, content FROM entries_fts_source;"
            )
        row = self._db.fetchone("SELECT COUNT(*) AS n FROM entries_fts;")
        return int(row["n"]) if row is not None else 0

    # --- Generated Files ---

    def insert_generated_file(self, gf: GeneratedFile) -> None:
        """Record a generated file."""
        self._db.execute(
            """
            INSERT INTO generated_files (id, raw_entry_id, file_type, path, content_hash, created_at)
            VALUES (?, ?, ?, ?, ?, ?);
            """,
            (gf.id, gf.raw_entry_id, gf.file_type, gf.path, gf.content_hash, gf.created_at),
        )
        self._db.commit()

    def update_structured_entry(
        self,
        *,
        structured_entry_id: str,
        entry_type: str,
        project: str | None,
        summary: str,
        confidence: float,
        structured_json: str,
        validation_status: str,
        updated_at: str,
    ) -> None:
        """Update a structured entry with new extraction results."""
        self._db.execute(
            """
            UPDATE structured_entries
            SET entry_type = ?,
                project = ?,
                summary = ?,
                confidence = ?,
                structured_json = ?,
                validation_status = ?,
                updated_at = ?
            WHERE id = ?;
            """,
            (
                entry_type,
                project,
                summary,
                confidence,
                structured_json,
                validation_status,
                updated_at,
                structured_entry_id,
            ),
        )
        self._db.commit()

    def list_entries_by_status(self, status: str, limit: int) -> list[str]:
        """Fetch non-deleted structured entry IDs where validation_status or raw status matches."""
        rows = self._db.fetchall(
            """
            SELECT s.id
            FROM structured_entries s
            JOIN raw_entries r ON r.id = s.raw_entry_id
            WHERE (s.validation_status = ? OR r.status = ?)
              AND s.deleted_at IS NULL
              AND r.deleted_at IS NULL
            ORDER BY s.created_at DESC
            LIMIT ?;
            """,
            (status, status, limit),
        )
        return [row["id"] for row in rows]

    def get_structured_entries_by_project(self, project: str) -> list[StructuredEntry]:
        """Fetch all non-deleted structured entries for a specific project."""
        rows = self._db.fetchall(
            f"SELECT * FROM structured_entries WHERE project = ? AND {' AND '.join(['deleted_at IS NULL', *self._visible('raw_entry_id')])} ORDER BY created_at DESC;",
            (project,),
        )
        return [StructuredEntry(**dict(row)) for row in rows]

    # --- Soft Delete / Restore / Purge ---

    def soft_delete_entry(self, structured_entry_id: str, deleted_at: str) -> str | None:
        """Soft-delete a structured entry and its linked raw entry.

        Returns the raw_entry_id if the entry was found, otherwise None.
        """
        row = self._db.fetchone(
            "SELECT raw_entry_id FROM structured_entries WHERE id = ? AND deleted_at IS NULL;",
            (structured_entry_id,),
        )
        if row is None:
            return None

        raw_entry_id = row["raw_entry_id"]

        self._db.execute(
            "UPDATE structured_entries SET deleted_at = ? WHERE id = ?;",
            (deleted_at, structured_entry_id),
        )
        self._db.execute(
            "UPDATE raw_entries SET deleted_at = ? WHERE id = ?;",
            (deleted_at, raw_entry_id),
        )
        self._db.commit()
        return raw_entry_id

    def restore_entry(self, structured_entry_id: str) -> str | None:
        """Restore a soft-deleted structured entry and its linked raw entry.

        Returns the raw_entry_id if the entry was found, otherwise None.
        """
        row = self._db.fetchone(
            "SELECT raw_entry_id FROM structured_entries WHERE id = ? AND deleted_at IS NOT NULL;",
            (structured_entry_id,),
        )
        if row is None:
            return None

        raw_entry_id = row["raw_entry_id"]

        self._db.execute(
            "UPDATE structured_entries SET deleted_at = NULL WHERE id = ?;",
            (structured_entry_id,),
        )
        self._db.execute(
            "UPDATE raw_entries SET deleted_at = NULL WHERE id = ?;",
            (raw_entry_id,),
        )
        self._db.commit()
        return raw_entry_id

    def purge_deleted_entries(self, before_date: str, notes_dir: Path | None = None) -> tuple[int, list[str]]:
        """Permanently delete entries that were soft-deleted before the given date.

        Deletes structured_entries, then raw_entries (respecting FK order).
        Returns (count_purged, failed_filenames) where failed_filenames are names
        of generated files that could not be removed from disk (best-effort).
        """
        # Find raw entry IDs to purge
        rows = self._db.fetchall(
            """
            SELECT DISTINCT r.id
            FROM raw_entries r
            WHERE r.deleted_at IS NOT NULL
              AND r.deleted_at < ?;
            """,
            (before_date,),
        )
        raw_ids = [row["id"] for row in rows]

        if not raw_ids:
            return 0, []

        placeholders = ",".join("?" for _ in raw_ids)

        # Collect .md paths before removing DB records (records are the only pointer to them)
        path_rows = self._db.fetchall(
            f"SELECT path FROM generated_files WHERE raw_entry_id IN ({placeholders});",
            tuple(raw_ids),
        )
        failed_filenames: list[str] = []
        for row in path_rows:
            file_path = Path(row["path"])
            if not file_path.is_absolute() and notes_dir is not None:
                # Legacy records stored paths relative to the CWD at creation time.
                file_path = notes_dir / file_path.name
            try:
                file_path.unlink(missing_ok=True)
            except OSError:
                _log.warning("Could not remove generated file during purge: %s", file_path.name)
                failed_filenames.append(file_path.name)

        # Delete structured_entry_revisions that reference these structured entries
        self._db.execute(
            f"""
            DELETE FROM structured_entry_revisions
            WHERE structured_entry_id IN (
                SELECT id FROM structured_entries WHERE raw_entry_id IN ({placeholders})
            );
            """,
            tuple(raw_ids),
        )

        # Delete generated files
        self._db.execute(
            f"DELETE FROM generated_files WHERE raw_entry_id IN ({placeholders});",
            tuple(raw_ids),
        )

        # Orphan audit logs (set raw_entry_id to NULL to prevent FK violation)
        self._db.execute(
            f"UPDATE audit_logs SET raw_entry_id = NULL WHERE raw_entry_id IN ({placeholders});",
            tuple(raw_ids),
        )

        # Delete structured entries
        self._db.execute(
            f"DELETE FROM structured_entries WHERE raw_entry_id IN ({placeholders});",
            tuple(raw_ids),
        )

        # Delete queue rows
        self._db.execute(f"DELETE FROM captures WHERE raw_entry_id IN ({placeholders});", tuple(raw_ids))

        # Delete raw entries
        self._db.execute(
            f"DELETE FROM raw_entries WHERE id IN ({placeholders});",
            tuple(raw_ids),
        )

        self._db.commit()
        return len(raw_ids), failed_filenames
