<p align="center"><img src="docs/assets/banner.svg" alt="PIE: a chat message becomes an organized diary card" width="100%"></p>

<p align="center">
  <a href="https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/actions/workflows/ci.yml"><img src="https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
  <img src="https://img.shields.io/badge/Python-3.13%20%7C%203.14-3776AB?logo=python&logoColor=white" alt="Python 3.13 and 3.14">
  <img src="https://img.shields.io/badge/SQLite-FTS5-003B57?logo=sqlite&logoColor=white" alt="SQLite with FTS5">
  <img src="https://img.shields.io/badge/MCP-stdio-5A45FF" alt="MCP over stdio">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-2ea44f" alt="MIT license"></a>
</p>

<p align="center">
  <a href="README.pt-BR.md">Português</a> · <b>English</b><br>
  <a href="#what-it-does">Features</a> · <a href="#how-it-works">How it works</a> · <a href="#installation">Installation</a> · <a href="#usage">Usage</a> · <a href="#privacy">Privacy</a> · <a href="#engineering">Engineering</a>
</p>

**PIE** keeps what you think and what you read, in two separate spaces:

- **Diary.** You send a Telegram message or type in the terminal. An AI suggests a type, a life area and a project, and you correct it with a tap.
- **Second brain.** Your notes and documents become an index that Claude can look things up in, citing the file and the passage behind each answer.

Everything lives in SQLite, on your computer or server. The text you wrote is never changed, and every change leaves a trail.

> [!NOTE]
> Personal project, in alpha. It works end to end in tests, but has not been through its pilot on a real server yet. See [the current status](#current-status).

## What it does

<table>
<tr>
<td width="46%"><img src="docs/assets/telegram-bot.svg" alt="Illustrative chat, in Portuguese: the bot files a message as a decision and a task, offers buttons to correct it, and treats another one as private" width="100%"></td>
<td valign="top">

### A diary through Telegram

- Saves the message **before** calling the AI. If the AI is down, the message waits in a queue.
- Files it under up to three types and three life areas.
- Has buttons to correct the type, area and project, or to delete and undo.
- Asks only when it is in doubt.
- Answers a single person and opens no port.
- A leading `privado:` keeps the text away from the cloud AI.
- `/hoje` (today), `/buscar` (search) and `/pendentes` (pending) look up the diary from the chat.

<sub>Illustration, with the bot's real wording. The bot speaks Brazilian Portuguese.</sub>

</td>
</tr>
</table>

| | Feature | What you get |
|---|---|---|
| ✍️ | **Capture** | From Telegram or `pie add`, with optional project, types, areas and tags |
| 🧠 | **Categorization** | Keywords (the default, no AI), Claude Haiku or a local model, alone or in a chain |
| ✅ | **Human review** | Approve, reject and edit, with history. Reprocessing never undoes your correction |
| 🔎 | **Search** | Ignores accents and case and accepts whole questions, in the diary and in documents |
| 📚 | **Document index** | Markdown, TXT and PDF. Notices changed, moved, deleted and duplicate files |
| 🤖 | **Claude over MCP** | One connection for the second brain and another, optional, for the diary |
| 📊 | **Reports** | Daily, weekly, by project, decisions and tasks |
| 🗂️ | **Markdown notes** | Each entry becomes a file you can read in any editor |
| 🛡️ | **Audit** | A record of every change and of every lookup by Claude, without the query text |
| 💾 | **Operation** | Backups with retention, export, trash, diagnostics and services to run 24/7 |

## How it works

```mermaid
flowchart LR
    you(["You"]) -->|Telegram| bot["pie-bot"]
    you -->|terminal| cli["pie add"]
    bot --> queue["Durable queue"]
    queue --> ai{"Categorization<br/>Haiku · local · keywords"}
    cli --> ai
    ai --> diary[("pie.db<br/>diary")]
    diary --> notes["Notes .md<br/>and reports"]

    docs["Notes, PDFs and<br/>project docs"] -->|pie index ingest| index[("index.db<br/>documents")]

    index -->|MCP brain, always on| claude(["Claude"])
    diary -.->|MCP diary, only when you turn it on| claude
```

Four decisions hold the design together:

1. **The original is immutable.** The AI suggests a classification next to the text and never rewrites it.
2. **SQLite is the source of truth.** Markdown notes are reading copies, and `index.db` can be deleted and rebuilt.
3. **The diary and the documents never mix.** They have different databases, connections and keys. Whoever opens the second brain cannot reach the diary.
4. **When in doubt, a person decides.** Low confidence, a missing area or an unknown project sends the entry to review.

The reasoning behind each choice is in the [ADRs](docs/adr/) (in Portuguese).

## Installation

**You need** Git, Python 3.13 or 3.14 and [`uv`](https://docs.astral.sh/uv/getting-started/installation/). The bot and Claude are optional.

### 1. Download and install

```bash
git clone https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine.git
cd personal-intelligence-engine
uv sync --frozen --extra mcp --extra pdf
```

The `mcp` extra connects PIE to Claude, and `pdf` reads PDFs. Everything else works without them.

### 2. Activate the environment and choose where the data lives

<table>
<tr><th>Linux and macOS</th><th>Windows (PowerShell)</th></tr>
<tr><td>

```bash
source .venv/bin/activate
export PIE_HOME="$HOME/.pie"
```

</td><td>

```powershell
.venv\Scripts\Activate.ps1
$env:PIE_HOME = "$env:USERPROFILE\.pie"
```

</td></tr>
</table>

These commands last for the open terminal only. Set `PIE_HOME` for good in your shell profile: without it, the data goes to whatever folder you are in.

### 3. Add your first entry

```bash
pie add "Decided to use SQLite for the diary" --project PIE --area projetos --type decision
pie doctor
```

`pie doctor` shows the paths, the state of the databases and what is left to configure. The default life areas have Portuguese ids; see them with `pie areas list` and add your own with `pie areas add`.

<details>
<summary><b>Turn on the Telegram bot</b></summary>

<br>

1. In Telegram, talk to [@BotFather](https://t.me/BotFather), send `/newbot` and copy the token. Treat it like a password.
2. Create a `.env` file inside `PIE_HOME`:

   ```text
   PIE_TELEGRAM_BOT_TOKEN=...
   PIE_TELEGRAM_ALLOWED_USER_ID=
   PIE_EXTRACTOR_BACKEND=fake
   ```

3. Send the bot a message, run `pie bot whoami` and put the number in `PIE_TELEGRAM_ALLOWED_USER_ID`.
4. Check it with `pie bot check` and start it with `pie-bot`.

</details>

<details>
<summary><b>Choose the AI that categorizes</b></summary>

<br>

| `PIE_EXTRACTOR_BACKEND` | Who categorizes | Does the text leave the machine? |
|---|---|---|
| `fake` (default) | Keywords, no AI | No |
| `claude` | Claude Haiku, through Claude Code and your subscription | Yes, to Anthropic |
| `local` | A model on your computer, via `llama-server` or compatible | No |
| `claude,local` | Claude; if it fails, the local model | Yes, except private entries |

To use Haiku, install [Claude Code](https://code.claude.com/docs/en/setup) and sign in to your account. `pie doctor --deep` makes a real test call. Ollama is accepted too, as `ollama`. Details are in the [command reference](docs/cli-reference.md).

</details>

<details>
<summary><b>Connect Claude</b></summary>

<br>

In Claude Code, with PIE on the same computer (Linux or macOS):

```bash
claude mcp add pie-brain --scope user -e PIE_HOME="$PIE_HOME" -- "$PWD/.venv/bin/pie-mcp"
```

On Windows, use `.venv\Scripts\pie-mcp.exe` as the path. This is the second brain. The diary is another connection, with `--scope diary` at the end of the command, best turned on only when you need it.

With PIE on a server, Claude starts it over SSH, with no extra port. The [server guide](docs/deploy-homelab.md) (in Portuguese) shows the keys and the Claude Desktop settings.

</details>

<details>
<summary><b>Run it 24/7 on a server</b></summary>

<br>

The [homelab guide](docs/deploy-homelab.md) (in Portuguese) covers a Debian 13 from scratch: a dedicated user, systemd services for the bot, indexing and backups, restricted SSH keys, updates and measurements.

</details>

## Usage

### Capture and review

```bash
pie add "Replace the router, still have to buy it" --type decision --type candidate_task --area casa
pie review list
pie review edit <id> --summary "Replace the router" --area casa
pie review approve <id>
```

### Find

```bash
pie search "router" --area casa
pie entries list --type decision
pie report weekly --date 2026-12-22
pie report tasks
```

### Look things up in documents

```bash
pie index ingest ~/Documents/notes --source notes
pie index search "How long do we keep backups?"
```

Each result shows the file, the section, the exact position and a passage around the match. With Claude connected, just ask: *"What do my notes say about how long we keep backups?"*

### Every command

| Command | What for |
|---|---|
| `pie add` | Add an entry |
| `pie review` | `list`, `show`, `approve`, `reject`, `edit`, `history` |
| `pie entries` | `list`, `show`, `delete`, `restore`, `purge`, `failed`, `retry`, `reprocess`, `rebuild-note`, `rebuild-search-index` |
| `pie search` | Search the diary |
| `pie areas` | `list`, `add`, `rename`, `archive` |
| `pie report` | `daily`, `weekly`, `project`, `decisions`, `tasks` |
| `pie index` | `ingest`, `search`, `stats`, `remove`, `rebuild-search-index` |
| `pie bot` | `whoami`, `check`, `run` (same as `pie-bot`) |
| `pie queue` | `status`, `run` |
| `pie mcp` | `serve` (same as `pie-mcp`) |
| `pie audit` | `list`, `prune` |
| `pie backup` | `create`, `prune` |
| `pie export` | `json`, `markdown` |
| `pie evaluate` | `extraction`, `retrieval` |
| `pie doctor` | Diagnostics |

Each one accepts `--help`. The [full reference](docs/cli-reference.md) has examples and every option.

## Privacy

By default, nothing leaves your machine. Each connected feature changes that in its own way:

| If you turn on | What leaves | Where to |
|---|---|---|
| The Telegram bot | Every message, private ones included | Telegram |
| Categorization by Claude | Entries that are not private | Anthropic |
| The second brain MCP | The document passages Claude looks up | Anthropic |
| The diary MCP | The non-private entries Claude looks up | Anthropic |

Files are readable by their owner only on Linux and macOS, but **PIE does not encrypt them**: use an encrypted disk. Do not send passwords through the chat. More in [privacy](docs/privacy.md).

## Engineering

| Measurement | Result |
|---|---|
| Automated tests | 676, on Ubuntu and Windows, with Python 3.13 and 3.14 |
| Categorization by Haiku | F1 of 0.93 for types and 0.89 for areas (keywords: 0.20 and 0.00) |
| Search with whole questions | recall@5 of 1.00 for literal and accent-free questions, and 0.70 for paraphrases |

<sub>Measured on 2026-12-22 with invented Portuguese data: 32 messages for categorization, and 40 notes with 30 questions for search. Results with real data may differ.</sub>

**Stack:** Python, Click, Pydantic, SQLite (WAL and FTS5), MCP SDK, pypdf, pytest, Ruff, uv, GitHub Actions and systemd. The bot uses only the standard library.

**Some of the problems solved here:**

- **No message lost or repeated:** the text, its id and the queue row are written in one transaction, and Telegram gets the confirmation only afterwards.
- **A slow AI does not lock the database:** the call runs outside the transaction. If you correct the entry meanwhile, your version wins.
- **Citations you can check:** each passage keeps its exact position in the text extracted from the document.
- **A log that does not leak:** Claude's queries are recorded as an HMAC. If the record fails, the answer is withheld.

**Process:** each change is a PR that starts with a failing test and ends with the fix. Development uses Claude Code, with a read-only reviewer agent; project decisions are the author's.

```bash
uv sync --frozen --extra dev --extra mcp --extra pdf
uv run --frozen pytest -q
uv run --frozen ruff check .
```

## Current status

- [x] Diary with review, search, reports and audit
- [x] Markdown, TXT and PDF index, citing the passage
- [x] Separate MCP connections for the second brain and the diary
- [x] Telegram bot with a queue and corrections from the chat
- [ ] Pilot on a Debian server, with Telegram and real data
- [ ] Measuring local models
- [ ] Claude saving what it learns in the second brain
- [ ] Search by meaning, if the pilot shows it is needed

**Limits today:** the bot understands only text and speaks only Portuguese, search compares words and not meanings, and scanned PDFs need OCR first. The [plan](docs/plans/diario-e-cerebro.md) (in Portuguese) explains the next steps.

## Documentation

| To use it | To understand it |
|---|---|
| [Command reference](docs/cli-reference.md) | [Architecture decisions](docs/adr/) (pt-BR) |
| [Server installation](docs/deploy-homelab.md) (pt-BR) | [Architecture](docs/architecture.md) and [data model](docs/data_model.md) |
| [Troubleshooting](docs/troubleshooting.md) | [Diary and second brain plan](docs/plans/diario-e-cerebro.md) (pt-BR) |
| [Privacy](docs/privacy.md) | [Local RAG plan](docs/plans/rag-homelab.md) (pt-BR) |

---

<p align="center">Made by <a href="https://github.com/Marcos-Felipe-dos-Santos"><b>Marcos Felipe dos Santos</b></a> · <a href="LICENSE">MIT</a> license</p>
