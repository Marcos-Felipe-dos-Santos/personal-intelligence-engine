# PIE — Privacy Policy

## Philosophy

PIE is designed as a **local-first** application. Your data never leaves your machine unless you explicitly choose to share it.

PIE is experimental software. Treat the local database, generated notes, generated reports, and audit logs as sensitive personal-data artifacts.

## Data Storage

| Data Type | Location | Versioned? | Notes |
|-----------|----------|-----------|-------|
| SQLite database | `pie.db` (configurable) | ❌ No | Contains all raw and structured entries |
| Markdown notes | `notes/` | ❌ No | Human-readable projections |
| Reports | `reports/` | ❌ No | Generated summaries |
| Audit logs | Inside SQLite | ❌ No | Pipeline event trail |
| Configuration | `.env` | ❌ No | Local settings |
| Database Backups | `backups/` (configurable) | ❌ No | Copies of SQLite database |
| Data Exports | `exports/` (configurable) | ❌ No | Portable JSON and Markdown files |

### File permissions (Linux/macOS)

The `pie` CLI sets the process umask to `077`, so every file and directory it creates (database, WAL files, notes, reports, backups, exports) is readable by the owner only. When the database is opened, `pie.db`, `pie.db-wal` and `pie.db-shm` are set to `0600` even if an older version created them as `0644`; backups and exports are also set to `0600` when written. Directories created by older versions keep their mode: run `chmod -R go-rwx "$PIE_HOME"` once after upgrading. Windows ignores these POSIX modes; rely on the user profile ACLs there.

## Git Safety Rules

Never commit real runtime data to Git:

- `.env` or any `.env.*` file with local secrets or paths.
- SQLite databases such as `pie.db`, `*.db`, `*.sqlite`, and `*.sqlite3`.
- SQLite sidecar files such as `*-wal`, `*-shm`, and `*-journal`.
- Generated `notes/` and `reports/`.
- Local `backups/` and `exports/`.
- Runtime logs and local scratch files.

Only commit synthetic examples under `examples/` and synthetic fixtures under `tests/`.

## Privacy Risks

### Current Risks (Phase 1)

1. **SQLite is unencrypted**: The database file is a plain SQLite file. Anyone with file system access can read it.
   - *Mitigation*: Use OS-level disk encryption (BitLocker, FileVault, LUKS).

2. **Markdown files are plaintext**: Notes in `notes/` are human-readable.
   - *Mitigation*: Ensure `notes/` and `reports/` are in `.gitignore` (already configured).

3. **Content hashes are stored**: SHA-256 hashes of content are stored for deduplication.
   - *Risk level*: Low — hashes cannot be reversed to reconstruct content.

4. **Audit logs may contain metadata**: Action names, timestamps, and method names are logged.
   - *Risk level*: Low — no content is stored in audit logs.

### Optional Local LLM Risks

5. **Local LLM memory usage**: Running a local LLM can consume significant RAM/VRAM.
   - *Mitigation*: This is a resource concern, not a privacy concern.

6. **Prompt exposure to local services**: When `PIE_EXTRACTOR_BACKEND=ollama`, raw entry text is sent to the configured local Ollama server.
   - *Mitigation*: Use only trusted local models and endpoints. Do not point PIE at remote or shared servers unless you understand the privacy impact.

7. **Model output in structured_json**: Extracted data may contain sensitive interpretations.
   - *Mitigation*: All data stays local. Review `structured_entries` periodically.

8. **Chat exposure**: With the Telegram bot, every message passes through Telegram's servers, including those marked `privado:`. Bot chats are not end-to-end encrypted.
   - *Mitigation*: Do not send passwords or anything Telegram must not see; use `pie add` on the server for those. The bot answers a single configured user, and the token lives only in `$PIE_HOME/.env`.

9. **Cloud LLM risk**: Cloud AIs are not required by PIE and are off by default. With `PIE_EXTRACTOR_BACKEND=claude`, the text of every entry that is not private, the area list and the project names go to Anthropic.
   - *Mitigation*: Start sensitive entries with `privado:`; they never reach a remote backend, and the diary MCP server does not show them. Never store passwords in PIE. The default backend stays `fake`.

## Recommendations

1. **Enable disk encryption** on the machine running PIE.
2. **Never commit** `pie.db`, `notes/`, `reports/`, `backups/`, `exports/`, `.env`, or logs to version control.
3. **Back up** your SQLite database regularly to an encrypted location.
4. **Review** entries marked as `needs_review` — they may contain misclassified data.
5. **Do not use** cloud LLM APIs with PIE without understanding the privacy implications.
6. **Run a publication check** before creating a public repository. See [git_publication_checklist.md](git_publication_checklist.md).

## Data Deletion

### Entry-Level Deletion Controls

PIE provides granular CLI commands to manage local data deletion, distinguishing between temporary soft-deletion and permanent hard-purging:

1. **Soft-Delete (`pie entries delete <id>`)**:
   - Moves the entry to a deleted state by setting its `deleted_at` timestamp.
   - Soft-deleted entries are automatically filtered out from search results, listings, detail views, and new reports.
   - Can be reversed at any time via `pie entries restore`.
   - Preserves database integrity while allowing recovery.

2. **Restore (`pie entries restore <id>`)**:
   - Reverses a soft-delete, clearing the `deleted_at` timestamp and making the entry active again.

3. **Hard-Purge (`pie entries purge [--older-than <days>]`)**:
   - Permanently deletes entries that have been in soft-deleted state for more than `<days>` (defaults to 30 days; use `--older-than 0` to purge immediately).
   - This physically removes the `raw_entries`, `structured_entries`, `structured_entry_revisions`, and `generated_files` records from the SQLite database.
   - Corresponding entries in the `audit_logs` are kept to preserve the historic action audit trail, but they are safely orphaned (their `raw_entry_id` is set to `NULL` to comply with SQLite foreign key constraints).
   - *Note*: Hard-purging removes the database records but does not automatically delete corresponding physical Markdown files in `notes/` or `reports/`, nor older backups or exports that may already contain the data. These filesystem artifacts must be cleaned up manually if required.

### Full System Deletion

To completely wipe all PIE data from your machine:

1. Delete the SQLite database file (default: `pie.db`).
2. Delete the `notes/` directory.
3. Delete the `reports/` directory.
4. Delete the `backups/` directory.
5. Delete the `exports/` directory.

There is no cloud sync, no telemetry, and no analytics.
