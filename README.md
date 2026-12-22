# PIE — Personal Intelligence Engine

**Local-first, auditable personal memory: a curated journal with human review and an index of your notes and documents, both queryable by Claude over MCP, with no required cloud.**

[![CI](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/actions/workflows/ci.yml)
![Python 3.13 | 3.14](https://img.shields.io/badge/Python-3.13%20%7C%203.14-blue)
![License MIT](https://img.shields.io/badge/license-MIT-blue)

PIE is a Python 3.13 + Click + SQLite + Pydantic CLI with two separate parts. The **journal** captures short text, extracts type, project and tags, goes through human review and projects Markdown notes. The **document index** reads synced folders (Markdown, TXT and PDF), splits them into chunks and searches them with FTS5, returning where every passage came from. A stdio MCP server lets Claude query both, started over SSH, with no open port.

> Alpha software for personal use. It stores personal data in local files with no encryption of its own: never commit `pie.db`, `index.db`, `notes/`, `reports/`, `backups/`, `exports/`, `secrets/` or `.env`. Repository examples are synthetic. Português: [README.pt-BR.md](README.pt-BR.md).

## What is happening on GitHub

**Snapshot of `main` on 2026-12-20, up to commit [`02be44c`](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/commit/02be44c).** Only merged work counts as delivered; local work is not listed here.

| Area | Published state | Evidence |
|---|---|---|
| Core fixes | Merged: anchored paths, `.env` scoped to `PIE_HOME`, 0600 files, `BEGIN IMMEDIATE`, reprocess that keeps human edits, Ollama loaded only when selected | PRs [#13](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pull/13)–[#18](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pull/18) |
| Build baseline | Merged: Python 3.13 floor, `uv.lock`, CI on Ubuntu and Windows with 3.13 and 3.14 | [#19](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pull/19), [#20](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pull/20) |
| Journal search | Merged: accent- and case-insensitive FTS5, ranking and SQL indexes; config-free `storage/` layer | [#22](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pull/22), [#23](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pull/23) |
| Local RAG plan | Merged: plan, PR sequence and 6 ADRs | [#21](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pull/21), [#24](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pull/24) · [Plan](docs/plans/rag-homelab.md) |
| Document index | Merged: schema, chunker, incremental ingest, search with evidence spans, evaluation, health in `doctor`, and PDF | [#25](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pull/25)–[#29](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pull/29), [#34](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pull/34) |
| MCP | Merged: access log without query text and a stdio server with 6 tools | [#30](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pull/30), [#31](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pull/31) |
| 24/7 operation | Merged: backup retention, wrappers, systemd timers and install guide. **The guide has not run on a real server yet** | [#32](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pull/32), [#33](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pull/33) · [Guide](docs/deploy-homelab.md) |

**Next recorded step:** the pilot on the homelab server (Debian 13, no GPU), following the [install guide](docs/deploy-homelab.md): install, index the real folders, measure RAM, time and disk, connect Claude over SSH and evaluate search with questions about your own notes.

The CI badge shows the current state; this table is a dated snapshot. Follow the [commits on main](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/commits/main/) and the [pull requests](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pulls?q=is%3Apr).

## What already exists

- **Curated journal:** `pie add` → extraction (keywords by default; optional Claude Haiku or a local model, in a chain) → Pydantic validation → SQLite → Markdown note. The original text (`raw_entries.content`) is immutable.
- **Telegram bot:** messages become diary entries, saved before anything else and categorized by a durable queue; buttons correct type, area and project, or delete with undo. It answers a single person and opens no port.
- **Types and life areas:** each entry has up to three types and three areas, from a list the user edits with `pie areas`; filters and reports see all of them.
- **Human review:** approve, reject and edit with revision history; reprocessing never overwrites edits, review decisions or `pie add` overrides.
- **Reports:** daily, weekly, per project, decisions and tasks.
- **Journal search:** FTS5 that ignores accents and case, requires every word, treats the last one as a prefix and falls back to substring search when nothing matches.
- **Document index:** a separate, rebuildable `index.db`; incremental ingest by hash that detects moved, deleted and duplicate files, honours `.pieignore` and skips Syncthing temporaries; PDFs with one section per page.
- **Evidence spans:** each hit carries source, file, section and the offsets of the passage and of the matched word, with size limits that fit Claude's context.
- **MCP server:** `search_memory`, `get_entry`, `list_entries`, `report`, `search_docs` and `get_chunk`, reading through read-only connections; if an access cannot be logged, the result is withheld.
- **Audit:** every relevant action is audit-logged; every MCP call goes to `mcp_access_log` with an HMAC and the length of the query, never its text, kept for 180 days.
- **Operations:** `pie doctor`, backups with retention, JSON and Markdown export, recovery of failed captures, systemd timers and SSH wrappers.

## Architecture

```text
 Syncthing ──► folders (notes, documents)
                    │
   systemd timer ──► pie index ingest ──rw──► index.db   (derived, rebuildable)
                      parse → normalize → chunk → FTS5      documents · chunks · chunks_fts

   you ──► pie add / review / report ──rw──► pie.db      (source of truth)
                                              journal · audit · mcp_access_log

   Claude (Desktop / Code)
      │ ssh -T   (one dedicated key per scope, forced command=, no open port)
      ├──► pie-mcp --scope brain ──ro──► index.db   (always on)
      └──► pie-mcp --scope diary ──ro──► pie.db     (only when wanted)
           both write the access log to pie.db; diary also writes reports
```

The journal and the index do not import each other: `storage/` is the shared base (SQLite, migrations, read-only connection, 0600 permissions), and only the CLI and the MCP server know both sides. An AI may categorize diary entries, if the user turns it on ([ADR-0007](docs/adr/0007-ai-categorization-swappable-backends.md)); answers come from Claude, over MCP. Decisions are recorded in the [ADRs](docs/adr/).

| Layer | Technology |
|---|---|
| Language and environment | Python 3.13 (floor) and 3.14, `uv` with `uv.lock` |
| CLI | Click |
| Contracts | Pydantic |
| Storage and search | SQLite (WAL, `BEGIN IMMEDIATE`), FTS5 with `unicode61 remove_diacritics 2` |
| Optional extras | `mcp` (MCP SDK 2.4) and `pdf` (pypdf 7.4) |
| Target server | Debian 13, systemd, SSH, Tailscale and Syncthing |
| Verification | pytest, Ruff, installed-wheel smoke test, GitHub Actions CI |

## Roadmap

PIE is heading towards two separate uses: a **diary** fed by Telegram messages that an AI categorizes, and a **second brain** that Claude consults. The [current plan](docs/plans/diario-e-cerebro.md) sets the PR order and continues the [RAG plan](docs/plans/rag-homelab.md) (both in Portuguese); the [ADRs](docs/adr/) record the structural decisions.

| Stage | Goal | State |
|---|---|---|
| Base | Core fixes, search, document index, MCP, operations and PDF | Merged |
| Search and access | Answer whole questions; separate the second-brain MCP from the diary MCP | Implemented |
| Telegram diary | Several types and life areas per entry, capture queue, Haiku or a local model, bot with corrections in the chat | Implemented; local models still to be measured |
| Pilot | Install on the server, use it for a week or two and evaluate with real questions | Next step |
| Claude writes | Its own folder in the second brain, with notes superseded rather than deleted | After the pilot |
| Embeddings | Local CPU embeddings (e5-small) and hybrid search with RRF | Conditional: only if evaluation shows a gain on reworded questions |

## Limitations and pending work

- **No pilot yet.** The install guide and timers were checked for syntax and in CI, not on a Debian machine running 24/7. RAM and time targets are estimates until the pilot measures them.
- **Search is lexical.** On the synthetic corpus, FTS5 finds 100% of literal and accent-free questions, with keywords or whole questions, and 30% to 70% of paraphrases. Embeddings only come in if evaluation on real notes justifies them.
- **Heuristic extractor.** The default extractor classifies by keywords; its confidence does not measure real quality. Use `--project`, `--type`, `--area` and `--tag` with `pie add`, or turn on the Claude backend, which sends the text to Anthropic (F1 0.93 for types and 0.89 for areas on 32 invented messages; keywords: 0.20 and 0.00).
- **No encryption at rest.** Files are plaintext, protected by 0600 permissions and the operating system. Backup encryption (age) is not implemented.
- **Concurrency not tested end to end.** Ingest, MCP and `pie add` at the same time rely on `BEGIN IMMEDIATE` and a timeout, but the combined test planned in the roadmap does not exist yet.
- **Large modules.** `cli/commands.py` and `main.py` exceed a thousand lines; they are split only when a PR needs to touch them.

## How development is coordinated

Every change is a small, reversible PR on its own branch. The first commit is an `xfail(strict=True)` test that proves the problem or the gap; the second is the fix, which removes the marker. Before committing: ruff, the full suite and, when packaging or entry points change, the installed-wheel smoke test. Commits are in English using Conventional Commits, PRs are merged with a merge commit to keep the baseline test, and pushes are always manual.

Planning and review use separate Claude Code agents: an architect for design, a read-only senior reviewer before each delivery, and executors for implementation. Decisions that change the project's thesis stay with the maintainer. The [agent instructions](CLAUDE.md) and the [plan](docs/plans/rag-homelab.md) are the reference.

## Install and run locally

Requires Python 3.13 or 3.14. 3.15 is not supported yet because `onnxruntime`, needed by the planned embeddings, has no wheels for it. The recommended install uses the versions pinned in `uv.lock`:

```bash
git clone https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine.git
cd personal-intelligence-engine
uv sync --frozen --extra dev            # + --extra mcp --extra pdf for the MCP server and PDFs
export PIE_HOME="$HOME/.pie"            # PowerShell: $env:PIE_HOME = Join-Path $env:USERPROFILE '.pie'
uv run pie doctor
```

Without `uv`: `python -m venv .venv`, activate it and run `pip install -e ".[dev]"`. Always set `PIE_HOME`: without it, data lives in the current directory and another directory may open another database. First steps:

```bash
pie add "Decided to use SQLite as the source of truth" --project pie
pie review list
pie search "sqlite"
pie index ingest ~/Sync/notes --source notes
pie index search "server backup"
pie-mcp                                  # second-brain MCP server (mcp extra); --scope diary for the diary
```

| Command | Purpose |
|---|---|
| `pie add`, `pie review`, `pie entries` | Capture, review, edit, list, delete, restore and reprocess entries |
| `pie bot`, `pie-bot` | Telegram bot that captures diary entries |
| `pie queue` | Show and run the queue of captured messages |
| `pie areas` | List, add, rename and archive life areas |
| `pie search` | Search the journal |
| `pie report` | Daily, weekly, project, decisions and tasks reports |
| `pie index` | Ingest folders, show stats, search documents and repair the index |
| `pie evaluate` | Evaluate extraction and document search (recall@5, MRR) |
| `pie mcp serve`, `pie-mcp` | stdio MCP server |
| `pie audit` | List and prune the MCP access log |
| `pie backup`, `pie export` | Backups with retention and JSON and Markdown export |
| `pie doctor` | Paths, migrations, extractor and index health |

The full reference for every command, the optional Ollama extractor and configuration is in [docs/cli-reference.md](docs/cli-reference.md). For a 24/7 server, follow the [homelab guide](docs/deploy-homelab.md).

## Tests and evidence

On `main` as of 2026-12-20, the local suite on Windows with Python 3.13 recorded **526 passed and 7 skipped** with the `mcp` and `pdf` extras, and **519 passed and 14 skipped** without them. Skipped tests are POSIX-only (permissions, symlinks, sh scripts) or need an extra; they run in the Ubuntu CI jobs. These numbers are a snapshot, not an automatic measurement by this README.

```bash
uv run --frozen python -m pytest -q
uv run --frozen ruff check .
uv build --wheel && uv run --frozen --with pip python tests/smoke_installed_wheel.py dist/*.whl
uv run --frozen pie evaluate retrieval tests/fixtures/rag_eval/questions.json --corpus tests/fixtures/rag_eval/corpus
```

[CI](.github/workflows/ci.yml) runs Ubuntu and Windows with Python 3.13 and 3.14, installing from `uv.lock` with the extras: ruff, pytest, compilation, wheel build and an installed-wheel smoke test outside the repository. The suite also fails if FTS5 drops below 0.8 recall@5 on the literal or accent-free questions of the synthetic corpus.

Green tests do not replace the pilot: server behaviour, memory use and search quality on real notes can only be measured there.

## Documentation map

- [Homelab RAG plan](docs/plans/rag-homelab.md) — direction, decisions, schema and PR sequence with status (Portuguese).
- [Architecture decisions (ADRs)](docs/adr/) — journal separate from the index, AI categorization with swappable backends, CPU embeddings, FTS5 before hybrid, MCP over SSH and a separate `index.db` (Portuguese).
- [Homelab install guide](docs/deploy-homelab.md) — Debian 13, systemd, SSH and pilot checklist (Portuguese).
- [Command reference](docs/cli-reference.md) — detailed usage and configuration.
- [Privacy](docs/privacy.md) and [troubleshooting](docs/troubleshooting.md).
- [Current state](docs/current_state.md), [architecture](docs/architecture.md), [data model](docs/data_model.md) and [roadmap](docs/roadmap.md).
- [Controlled test checklist (Portuguese)](docs/test_readiness.pt-BR.md) and [7-day usage playbook](docs/usage_playbook.md).

Built by **Marcos Felipe dos Santos**, as a software engineering project and a study of local-first personal memory systems.

## License

MIT. See [LICENSE](LICENSE).
