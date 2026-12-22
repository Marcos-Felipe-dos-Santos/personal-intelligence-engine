# PIE Troubleshooting

## Extractor Health Check

Run:

```bash
pie doctor
```

With the default backend, the command should report:

```text
[OK] Extractor backend: fake
```

With Ollama enabled, `pie doctor` checks that the local server is reachable and that the configured model is installed. It does not create entries in the database.

`pie doctor` also prints the absolute paths currently used for the SQLite database, notes, reports, backups, and exports. Before real controlled use, confirm that the database path is the one you expect.

## Relative Path Warning

If `pie doctor` reports:

```text
Relative path detected. Running PIE from a different working directory may create/use a different database.
```

then one or more configured paths are relative. This is valid, but it can be confusing because running `pie` from another directory may point to a different `pie.db` or output folder. For real data, prefer absolute paths in `.env` when needed:

```env
PIE_DATABASE_PATH=C:\path\to\private\pie.db
PIE_NOTES_DIR=C:\path\to\private\notes
PIE_REPORTS_DIR=C:\path\to\private\reports
PIE_BACKUP_DIR=C:\path\to\private\backups
PIE_EXPORT_DIR=C:\path\to\private\exports
```

The recommended solution is to set `PIE_HOME` as a fixed root directory. When `PIE_HOME` is set, all relative paths resolve under it, regardless of the current working directory:

```env
PIE_HOME=C:\path\to\private\pie-data
```

With `PIE_HOME` set, `pie doctor` shows the resolved root and all paths underneath it. You can still override individual paths with absolute values in `.env` — absolute paths always take precedence over `PIE_HOME`.

Which `.env` is read (the CLI loads it once at startup; values already in the environment always win):

- `PIE_HOME` exported in the environment (recommended for servers and `ssh host pie ...`): only `$PIE_HOME/.env` is read. The repository `.env` is ignored, so a source checkout cannot redirect your data.
- `PIE_HOME` not exported: the repository `.env` is read as before (it may define `PIE_HOME`), followed by `$PIE_HOME/.env` if one exists.
- `PYTHON_DOTENV_DISABLED=1`: no `.env` file is read.

If you choose not to set `PIE_HOME`, keep path configuration explicit as shown above and always run `pie` from the same working directory.

## Default FakeExtractor

`FakeExtractor` remains the default and needs no external service:

```env
PIE_EXTRACTOR_BACKEND=fake
```

## Optional Ollama Backend

Ollama is experimental and opt-in:

```env
PIE_EXTRACTOR_BACKEND=ollama
PIE_OLLAMA_BASE_URL=http://localhost:11434
PIE_OLLAMA_MODEL=<your-local-model>
PIE_LLM_TIMEOUT_SECONDS=30
PIE_LLM_MAX_RETRIES=2
PIE_LLM_RETRY_BACKOFF_SECONDS=1
```

## Common Errors

| Message | Meaning | Suggested action |
|---------|---------|------------------|
| `Invalid extractor backend` | `PIE_EXTRACTOR_BACKEND` has an unknown name | Use `fake`, `claude`, `local`, `ollama`, or a list such as `claude,local` |
| `The local model server is not reachable` | `llama-server` is not running at `PIE_LOCAL_BASE_URL` | Start it and run `pie doctor` |
| `The 'claude' command was not found` | Claude Code is not installed for this user | Install it or set `PIE_CLAUDE_COMMAND` to its full path |
| `Claude failed ...` | Not signed in, or over the plan's limit | Run `claude` once as the same user; captures wait in `pie queue status` |
| `Ollama model is not configured` | `PIE_OLLAMA_MODEL` is empty | Set it to an installed local model |
| `Ollama base URL is invalid` | URL is missing `http://` or `https://` | Use `http://localhost:11434` |
| `Ollama is unavailable` | The local server cannot be reached | Start Ollama and run `pie doctor` again |
| `timed out` | Ollama did not answer before the timeout | Increase timeout or check local load |
| `not valid JSON` | The model returned text that is not JSON | Try a stronger local model or revise the prompt |
| `schema is invalid` | JSON was valid but did not match PIE's schema | Check `entry_type`, `confidence`, and required fields |

## Retry Behavior

PIE retries only transient transport failures such as timeout and local connection errors. It does not retry invalid JSON, schema errors, or empty responses because those are model/prompt output problems rather than transport problems.

Retries are intentionally small:

```env
PIE_LLM_MAX_RETRIES=2
PIE_LLM_RETRY_BACKOFF_SECONDS=1
```

## Privacy Notes

Audit logs record backend, model name, prompt version, status, and a short error summary. They do not store the full raw entry as an error message.
