# PIE command reference

Detailed usage of every `pie` command, the optional local LLM extractor and configuration. For an overview, see the [README](../README.md); for installing on a 24/7 Debian server, see [deploy-homelab.md](deploy-homelab.md). Portuguese: [cli-reference.pt-BR.md](cli-reference.pt-BR.md).

## Usage

### Add an entry

```bash
pie add "Eu decidi usar SQLite para o projeto"
```

Output:
```
✅ Entry created successfully!
   Entry ID:      a1b2c3d4-...
   Structured ID: e5f6g7h8-...
   Type:          decision
   Confidence:    60%
   Validation:    needs_review
   Note:          notes/e5f6g7h8-....md
```

`FakeExtractor` confidence reflects deterministic rules, not the probability of a correct classification. Use `--project`, `--type`, and `--tag` for explicit fields, and review entries marked `needs_review`.

### Review entries

```bash
pie review list
pie review show <structured_entry_id>
pie review approve <structured_entry_id>
pie review reject <structured_entry_id>
pie review history <structured_entry_id>
```

Approval and rejection update the Markdown note as well as the database. Raw text remains unchanged.

### Generate a daily report

```bash
pie report daily --date 2026-05-09
```

`--date` is interpreted as a local calendar day. Timestamps remain stored in UTC, and the default local timezone is `America/Sao_Paulo`. Set `PIE_LOCAL_TIMEZONE` to another IANA timezone if needed.

Output:
```
📊 Daily report generated!
   Report ID:    i9j0k1l2-...
   Date:         2026-05-09
   Entries:      3
   File:         reports/daily_2026-05-09.md
```

### Generate a weekly report

```bash
pie report weekly --date 2026-05-26
```

Generates a Markdown report of the local week containing the specified date (Monday to Sunday), grouping entries by type and validation status.

Output:
```
[OK] Weekly report generated!
   Report ID:    w3x4y5z6-...
   Start Date:   2026-05-25
   End Date:     2026-05-31
   Entries:      8
   File:         reports/weekly_2026-05-25_to_2026-05-31.md
```

### Generate a project report

```bash
pie report project --project PIE
```

Generates a Markdown report of entries associated with the exact project name.

Output:
```
[OK] Project report generated!
   Report ID:    p7q8r9s0-...
   Project:      PIE
   Entries:      12
   File:         reports/project_PIE.md
```

### Generate a decisions report

```bash
pie report decisions
pie report decisions --project PIE
pie report decisions --since 2026-01-01
```

Generates a Markdown list of all `decision` entries, grouped by project. Supports optional `--project` and `--since YYYY-MM-DD` filters. Output file: `decisions_all.md` or `decisions_<project>.md`.

### Generate a tasks report

```bash
pie report tasks
pie report tasks --project PIE
```

Generates a Markdown list of `candidate_task` entries with status `valid` or `needs_review`. Excludes invalid and soft-deleted entries. Output file: `tasks_pending.md` or `tasks_pending_<project>.md`.

Task completion is not tracked yet; the report uses validation status to select candidate tasks.

Reports are saved in `reports/`, cite structured/raw source entry IDs, and are ignored by Git.

### Capture queue

```bash
pie queue status
pie queue run          # categorize everything that is due, then exit
pie queue run --once
```

Channels that cannot wait for the AI (the Telegram bot) save the text first and queue it: the raw entry, a unique message id and the queue row are written in one transaction, so a message is neither lost nor saved twice. A worker then categorizes one item at a time. If it dies, the item is taken again after 15 minutes; if the extractor fails, the item waits from 1 minute up to 6 hours between tries, for about six days, and then shows up as failed. `pie entries retry <id>` still works for any of them, except while a worker has it. The status never shows the text.

### Telegram bot

```bash
pie bot whoami     # write to the bot first; shows your numeric id
pie bot check      # settings and token
pie-bot            # same as: pie bot run
```

The bot saves every text message you send it as a diary entry and answers with how it was filed. Create it with [@BotFather](https://t.me/BotFather) and set, in `$PIE_HOME/.env` only:

```text
PIE_TELEGRAM_BOT_TOKEN=...
PIE_TELEGRAM_ALLOWED_USER_ID=...
PIE_EXTRACTOR_BACKEND=claude,local
```

- It asks Telegram for updates (long polling), so no port is opened. It answers only your id, in your private chat; anyone else is ignored without a reply.
- A message is saved before it is confirmed to Telegram, so a crash neither loses nor repeats it. Categorization happens in another thread; if the AI is down, the bot says so and files the message later.
- Each filed entry has buttons: **Tipo** and **Área** (several choices, saved together with "Pronto"), **Projeto**, **Apagar** (with "Desfazer") and, when the AI was in doubt, **Está certo**. Corrections count as human edits, so reprocessing keeps them, and they take the entry out of review.
- `/hoje`, `/buscar words` and `/pendentes` look up entries. Private entries are only counted.
- Voice, photos and edits are not saved, and the bot says it. Editing a message to start with `privado:` marks the entry as private, and the bot says whether that was before the AI could read it.
- `privado:` sent alone covers the next message, for 10 minutes. Telegram splits long texts, so the parts that follow a long private message within a minute are private too.
- Messages pass through Telegram's servers, including the ones starting with `privado:`, and bot chats are not end-to-end encrypted. Never send passwords. Telegram drops messages that wait more than 24 hours for the bot.

### Edit an entry under review

```bash
pie review edit <structured_entry_id> --summary "New summary"
pie review edit <structured_entry_id> --project PIE
pie review edit <structured_entry_id> --entry-type decision
pie review edit <structured_entry_id> --type decision --type candidate_task --area casa --tag rede
```

Edits one or more structured fields (`summary`, `project`, types, areas, tags) while preserving `raw_entries.content` unchanged. Records a before/after revision in `structured_entry_revisions` and writes an audit log entry. Regenerates the Markdown note after a successful edit.

To clear the project, use `--project " "`; whitespace also works in shells that discard empty arguments. New types, areas and tags replace the current ones; `--clear-areas` and `--clear-tags` remove them all.

### Types and life areas

```bash
pie add "Decidi trocar o roteador, falta comprar" --type decision --type candidate_task --area casa
pie areas list
pie areas add "Viagens" --description "roteiros, passagens, hospedagem"
pie areas rename saude "Bem-estar"
pie areas archive lazer
pie entries list --area casa
pie search "roteador" --type candidate_task --area casa
```

An entry can have up to three types and three life areas. The first type is the main one; filters, reports and the MCP tools also match the others, so a decision that is also a task shows up in both reports. Areas come from a fixed list that only you change: an unknown area is an error in the CLI, and one suggested by an extractor is dropped and recorded in the entry (`extra.unknown_areas`). Renaming keeps the area id, and archiving leaves existing entries as they are.

### List entries

```bash
pie entries list
pie entries list --type decision
pie entries list --project PIE --limit 10
pie entries list --status needs_review
```

### Show entry details

```bash
pie entries show <structured_entry_id>
```

### Search entries

```bash
pie search "SQLite"
pie search "SQLite" --type decision
pie search "pipeline" --project PIE
pie search "review" --status needs_review
```

Search uses a SQLite FTS5 index over summary, project, tags and raw content. It ignores accents and case (`acao` finds `AÇÃO`), requires all words, treats the last word as a prefix (`planej` finds `planejamento`), and ranks summary matches above project/tags and raw content. If nothing matches, it falls back to the previous substring search, so word fragments still work, and finally to entries with any of the words, so a whole question ("How many copies of the backup do I keep?") still finds something. In that last case the output says that no result has every word. Results show a snippet around the first match and the match source. The index is kept in sync automatically; `pie entries rebuild-search-index` repairs it if needed.

### Document index (notes and documents)

```bash
pie index ingest ~/Sync/notes --source notes
pie index stats
pie index rebuild-search-index   # repair only
pie index remove notes           # forget a source; its files are not touched
pie index search "backup do servidor"
pie index search "acao" --source notes --top-k 5
```

Indexes Markdown, text and PDF files from a folder (for example one synced by Syncthing) into a separate, rebuildable `index.db` under `PIE_HOME`. Runs are incremental: unchanged files are skipped, moved files keep their document id, deleted files are marked as deleted, and identical copies are stored once. Syncthing temporaries and conflicts, `.obsidian/`, dotfiles and patterns listed in a `.pieignore` at the folder root are ignored; files modified in the last 30 seconds wait for the next run. PDFs need the `pdf` extra (`uv sync --frozen --extra pdf`); each page becomes a section (`p. 3`) and evidence offsets refer to the extracted text. A PDF without a text layer (a scan) or an encrypted one is recorded as skipped with the reason, a corrupt one as an error, and neither stops the run; PDFs may be up to 50 MB, text files 5 MB. Notes and documents do not go through extraction or review (see `docs/adr/0001-document-index-separate-from-journal.md`).

`pie index search` uses the same FTS5 rules as the journal search (accents and case ignored, all words required, last word as a prefix; if no passage has them all, any of the words, with a notice), ranks headings above body text, and shows for each hit the source, file, section and evidence span: character offsets into the normalized document text plus a snippet around the match. It opens `index.db` read-only and returns at most 20 results. `pie doctor` reports the index (migrations, documents, chunks, last ingest) and checks that both the journal and the document full-text indexes match their tables, exiting with an error and the repair command when they do not.

`pie evaluate retrieval QUESTIONS.json [--corpus FOLDER] [--json]` measures document search: for each question it runs the short query through a naive word-by-word LIKE baseline (`like`) and through FTS5 (`fts`), then the whole question through FTS5 (`fts-question`), and reports recall@5, MRR@10 and latency per question category. With `--corpus` it indexes the folder into a temporary index that is deleted afterwards; without it, it reads `index.db`. A synthetic pt-BR set (40 notes, 30 questions) lives in `tests/fixtures/rag_eval/`, and the test suite fails if FTS5 drops below 0.8 recall@5 on its lexical or accent questions, with short queries or whole questions. Keep a questions file built from your own notes outside the repository.

### MCP server (Claude Desktop / Claude Code)

```bash
uv sync --frozen --extra mcp     # or: pip install 'personal-intelligence-engine[mcp]'
pie-mcp                          # second brain; same as: pie mcp serve
pie-mcp --scope diary            # the diary, as a separate server
```

`pie-mcp` is a stdio MCP server that serves one scope per process. `brain` (the default) has `search_docs` and `get_chunk`, which read the document index with evidence spans. `diary` has `search_memory`, `get_entry` and `list_entries`, which read the journal, and `report`, which writes a report like `pie report` but without private entries, to a separate `*_without_private.md` file. A client connected to the brain cannot reach the diary. Reads use read-only connections, so a missing database is reported instead of created; the server refuses to start without `pie.db` or with pending migrations. Every call is written to the MCP access log first (fail-closed: if the row cannot be written, the result is withheld). Results are capped (20 hits, 4,000 characters per entry or chunk, 12,000 per report). Nothing listens on the network: the client starts the server, locally or over SSH:

```json
{ "mcpServers": { "pie-brain": {
    "command": "ssh",
    "args": ["-T", "-o", "BatchMode=yes", "pie-brain"]
} } }
```

stdout carries only the protocol; logs go to stderr. A shell startup file that prints anything breaks the connection. For a 24/7 Debian server (wrappers, systemd timers for ingest and backups, a dedicated SSH key, and a pilot checklist), see [docs/deploy-homelab.md](deploy-homelab.md).

### MCP access log

```bash
pie audit list --since 30
pie audit prune              # deletes rows older than 180 days, asks first
```

Every MCP tool call is recorded in `mcp_access_log` (tool, filters, returned ids, characters returned, status, duration). The text of a search is never stored: only an HMAC-SHA256 under a local key in `$PIE_HOME/secrets/audit.key` (created owner-only on first use) and its length, so you can see what the client read and whether a query repeated without the log revealing what was asked. `pie audit prune` keeps 180 days by default and records the prune itself.

### Backup and Export

```bash
# Create a local database backup
pie backup create

# Create a backup and keep only the newest 14
pie backup create --keep 14

# Delete old backups (asks first; only pie-backup-*.sqlite3 files)
pie backup prune --keep 14

# Export all database tables into a single JSON file
pie export json

# Export structured entries grouped by entry type as a Markdown summary
pie export markdown
```

Backups are saved in `backups/` and exports in `exports/` (both directories are ignored by Git). These directories are configurable via `PIE_BACKUP_DIR` and `PIE_EXPORT_DIR`.

SQLite backups and JSON exports are full database snapshots and may include soft-deleted entries. Markdown export is a human-readable active-entry summary and excludes soft-deleted entries.

### Delete and restore entries

```bash
pie entries delete <structured_entry_id>
pie entries restore <structured_entry_id>
pie entries purge --older-than 30
```

Deletion is reversible until purged. Purge permanently removes entries soft-deleted more than the specified number of days ago and asks for confirmation. Older backups, exports, and reports may retain copies.

### Recover failed captures and notes

```bash
pie entries failed
pie entries retry <raw_entry_id>
pie entries rebuild-note <structured_entry_id>
```

`failed` lists recoverable pending/error raw IDs without showing content. `retry` resumes extraction while preserving the original text and raw ID. `rebuild-note` reconstructs a note from SQLite without rerunning extraction.

If editing, reviewing, or reprocessing commits the database change but fails to write the note, the CLI displays a warning and a rebuild command. Batch summaries count that entry as applied with a note needing recovery.

SQL migrations are transactional, including version recording and foreign-key verification. `pie doctor` reports pending migrations without applying them; normal operations apply migrations during initialization.

### Reprocessing Stored Entries

```bash
# Preview changes for a specific entry (dry-run)
pie entries reprocess <structured_entry_id> --dry-run

# Reprocess a specific entry and apply changes
pie entries reprocess <structured_entry_id>

# Preview changes for entries with needs_review status (dry-run)
pie entries reprocess --status needs_review --dry-run --limit 5

# Reprocess entries with needs_review status and apply changes
pie entries reprocess --status needs_review
```

> [!IMPORTANT]
> Always create a backup (e.g. `pie backup create`) before running reprocessing to protect your SQLite database. Reprocessing saves revisions to the database and regenerates the Markdown note for each reprocessed entry. The note regeneration occurs after the database commit; if the file write fails, the CLI reports the database change as applied, warns that the note is stale, and provides a `pie entries rebuild-note <id>` recovery command.
>
> Batch reprocessing is transactional per entry, not all-or-nothing for the whole batch. If an entry fails before the database commit, its changes are rolled back while earlier successful entries remain applied. A subsequent note write failure is reported separately and does not undo committed data. The command output reports total selected, total applied, total failed, applied IDs, failed IDs, and a short error per failed ID. `raw_entries.content` is never edited by reprocessing.
>
> Reprocessing keeps human decisions: values given to `pie add --project/--type/--area/--tag` are reapplied, fields changed with `pie review edit` keep the edited value, and an approved or rejected entry keeps its validation status. The output lists what was kept on a `Preserved:` line. Entries created before add-time overrides were stored keep their current project, type and tags.

## Optional Local LLM Extraction

PIE uses the deterministic `FakeExtractor` by default. It does not require Ollama, cloud APIs, or any external service. The Ollama adapter is optional and is only imported when `PIE_EXTRACTOR_BACKEND=ollama` is selected.

To keep the default behavior:

```bash
export PIE_EXTRACTOR_BACKEND=fake
```

Experimental Ollama support is available as an optional local adapter:

```bash
export PIE_EXTRACTOR_BACKEND=ollama
export PIE_OLLAMA_BASE_URL=http://localhost:11434
export PIE_OLLAMA_MODEL='your-installed-model'
export PIE_LLM_TIMEOUT_SECONDS=30
export PIE_LLM_MAX_RETRIES=2
export PIE_LLM_RETRY_BACKOFF_SECONDS=1
```

For PowerShell, use `$env:PIE_EXTRACTOR_BACKEND = 'ollama'`, `$env:PIE_OLLAMA_MODEL = 'your-installed-model'`, and the same `$env:NAME = 'value'` syntax for the other settings.

Then run:

```bash
pie add "Eu decidi testar a extracao local com Ollama"
```

If Ollama is not running or the model is not configured, PIE reports a clear error and does not silently fall back to `FakeExtractor`.

Check the configured extractor without creating an entry:

```bash
pie doctor
```

Run the synthetic extraction quality evaluation without creating database entries:

```bash
pie evaluate extraction --backend fake
pie evaluate extraction --backend fake --output reports/evaluation/fake.md
pie evaluate extraction --backend fake --min-score 0.8
```

`--min-score` exits with an error if the synthetic average falls below the threshold, keeping the report when `--output` is supplied. The current fake backend averages approximately 52.26%, with 0/9 cases meeting the 80% passing score, so the last command is expected to fail. The lexical score includes confidence expectations that differ from the heuristic calibration and does not measure semantic accuracy.

### Claude Haiku through your subscription (opt-in)

```bash
export PIE_EXTRACTOR_BACKEND=claude          # or a chain tried in order: claude,local
export PIE_CLAUDE_MODEL=haiku                # default
export PIE_CLAUDE_TIMEOUT_SECONDS=90         # default
pie doctor                                   # finds the command; add --deep for a real test call
```

Each entry becomes one `claude -p` call of [Claude Code](https://code.claude.com/docs), signed in with your own account. It runs without tools, MCP servers, settings or a saved session, in an empty folder; the text goes through stdin, and only the variables the command needs are passed (never `ANTHROPIC_API_KEY`, which would bill the API). On a server, `claude setup-token` creates the token for `CLAUDE_CODE_OAUTH_TOKEN` in `$PIE_HOME/.env`. **Every entry that is not private goes to Anthropic and counts against your plan's limits.**

The answer has types, areas, project, tags and summary. It goes to review when the model is unsure: low confidence, no area, an invalid type or a project PIE has never seen. The audit log records which backend and model answered.

### Local model (opt-in)

```bash
llama-server -m model.gguf --host 127.0.0.1 --port 8080 --sleep-idle-seconds 300
export PIE_EXTRACTOR_BACKEND=claude,local    # Claude first, the local model if it fails
export PIE_LOCAL_BASE_URL=http://127.0.0.1:8080   # default
export PIE_LOCAL_TIMEOUT_SECONDS=300              # default
```

The `local` backend talks to any OpenAI-compatible server (`/v1/chat/completions`), such as `llama-server` from [llama.cpp](https://github.com/ggml-org/llama.cpp). It uses the same prompt, schema and checks as Claude. Only addresses of this machine are accepted, and system proxies are ignored for them, so text handled by it never leaves the computer. No model has been measured yet; compare candidates with `pie evaluate extraction --cases messages --backend local`.

### Chains and private entries

In a chain, the next backend runs only if the previous one fails. Ending it with `fake` means a failure is classified by keywords right away; leaving `fake` out keeps the entry in the [queue](#capture-queue) until the AI is back.

**Private entries.** Start the text with `privado` (the colon is optional; `privada` needs it) and it never goes to a remote backend, not even in a retry or a reprocess. A local backend in the chain handles it; without one, it is classified by keywords and waits for review. Private entries are also left out of the diary MCP server and of the reports it writes, and their projects are not named to the model.

The audit log has a row for every backend that got the text, including one that failed before another answered and a reprocess dry run. While an entry waits in the queue, failed attempts are only counted there.

Compare backends on 32 invented chat-style messages:

```bash
pie evaluate extraction --cases messages
pie evaluate extraction --cases messages --backend claude --workers 4   # uses your subscription
```

Measured on 2026-12-22: keywords F1 0.20 for types and 0.00 for areas; Haiku (`claude-haiku-5-5`) 0.93 and 0.89, about 3.6 s per message.

See [docs/troubleshooting.md](troubleshooting.md) for Ollama health checks, retry settings, and common error messages.

## Configuration

### PIE_HOME — fixed data root (recommended)

```bash
export PIE_HOME="$HOME/.pie"   # recommended before real use
```

In PowerShell:

```powershell
$env:PIE_HOME = Join-Path $env:USERPROFILE '.pie'
pie doctor
```

When `PIE_HOME` is set, all runtime paths (`pie.db`, `notes/`, `reports/`, `backups/`, `exports/`) are resolved under that directory. Without `PIE_HOME`, paths are resolved from the current working directory — running PIE from different directories creates separate databases.

Individual paths can still be overridden via their own env vars (`PIE_DATABASE_PATH`, `PIE_NOTES_DIR`, etc.), and an absolute path always wins over the `PIE_HOME`-relative default.
