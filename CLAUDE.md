# PIE — Personal Intelligence Engine

Engine local-first de inteligência pessoal: captura, estrutura, revisa, busca,
reprocessa, exporta e transforma informações pessoais em memória auditável.
Python 3.13+ + Click + SQLite + Pydantic. Sem nuvem obrigatória. Dependências travadas em `uv.lock`.

## Comandos
- Ambiente travado: `uv sync --frozen --extra dev --extra mcp --extra pdf` (use `UV_PROJECT_ENVIRONMENT` fora do `.venv` para não alterá-lo)
- Testes: `python -m pytest -q` (ou `uv run --frozen python -m pytest -q`)
- Teste único: `python -m pytest tests/test_arquivo.py::test_nome -v`
- Lint: `ruff check .`
- Format: `ruff format .`
- CLI: `pie doctor`, `pie add`, `pie entries list`, `pie search`, `pie review`,
  `pie review edit`, `pie areas`, `pie queue`, `pie bot` (`pie-bot`), `pie report`, `pie report decisions`, `pie report tasks`,
  `pie backup create`, `pie backup prune`, `pie export`, `pie entries reprocess`,
  `pie entries rebuild-search-index`, `pie index ingest/search/stats/remove/rebuild-search-index`,
  `pie audit list/prune`, `pie evaluate extraction/retrieval`, `pie mcp serve` (`pie-mcp`)
- Referência completa: `docs/cli-reference.pt-BR.md`

## Arquitetura (camadas)
CLI (cli/commands.py) -> PIEApp (main.py) -> Services -> Repositories -> storage (SQLite)
                                                      Adapters (extractor, markdown)

`personal_intelligence_engine/storage/` e a base compartilhada (SQLite, migrations,
conexao somente leitura, FTS, permissoes 0600) e NAO importa `app`. O indice de documentos
(`index/`, banco `index.db`) tambem NAO importa `app`. So a CLI e o servidor MCP
(`mcp_server/`) conhecem os dois lados; o bot (`telegram_bot/`) so conhece o diario. Planos em `docs/plans/` (atual:
`diario-e-cerebro.md`) e decisoes nas ADRs em `docs/adr/`.

Modulos principais:
- app/cli/commands.py — entrypoint Click (~1300 linhas, god module a dividir; comandos novos em arquivo proprio)
- app/main.py — PIEApp, orquestrador (~1070 linhas, god module a dividir; logica nova em services/)
- app/domain/schemas.py — contratos Pydantic
- app/services/ — ingestion, extraction, validation, report, reprocess, backup_export, audit
- app/repositories/ — database (Database(config) sobre storage), entries (busca FTS5), audit, reports, revisions
- storage/ — sqlite (SQLiteDatabase, connect_readonly), filesystem (umask 077, restrict_to_owner), fts
- index/ — ingestao incremental de pastas (Markdown, TXT, PDF), chunking, busca com evidence spans, avaliacao
- telegram_bot/ — bot do diario (long polling, stdlib): receiver salva, worker categoriza e responde; o token nunca
  pode aparecer em log ou erro
- mcp_server/ — servidor MCP stdio; toda chamada vai para `mcp_access_log` (HMAC, nunca o texto)
- app/adapters/ — fake_extractor, local_llm_extractor (Ollama), markdown_writer
- app/config.py — Config a partir de env vars; `.env` só via load_environment() (CLI), escopo PIE_HOME
- app/evaluation/ — avaliacao sintetica de extracao

## Principios inegociaveis
- local-first, privacy-first
- raw_entries.content e IMUTAVEL — nunca editar
- SQLite e fonte de verdade; Markdown e PROJECAO (saida humana)
- human-in-the-loop — sem automacao silenciosa
- auditabilidade — toda acao relevante gera audit log
- sem acao externa silenciosa

## Estado atual
- 676 testes passando com os extras `mcp` e `pdf` (666 sem eles; os POSIX ficam em skip no Windows),
  ruff limpo, Python 3.13/3.14 no CI
- PIE Core alpha funcional; indice, MCP, bot do Telegram e guia do homelab prontos, piloto no servidor pendente
- Em andamento: diario pelo Telegram e segundo cerebro do Claude (`docs/plans/diario-e-cerebro.md`)
- Proporcao teste/producao ~1.2:1

## Gargalos conhecidos (abertos)
5. FakeExtractor e heuristico — confidence nao e qualidade real. Usar --project/--type/--tag.
   Aviso documentado no codigo (fake_extractor.py), comportamento esperado.

## Gargalos resolvidos (rodada homelab, PRs 1-9 do plano RAG)
- Caminhos de dados fixados no diretorio de partida; purge apaga notas mesmo apos chdir.
- `.env` carregado explicitamente pela CLI; com PIE_HOME exportado so `$PIE_HOME/.env`.
- Arquivos pessoais 0600 (umask 077 na CLI; db/WAL/backups/exports).
- Transacoes com BEGIN IMMEDIATE.
- Reprocess preserva overrides do `pie add`, edicoes humanas e approve/reject.
- Adaptador Ollama importado so quando selecionado.
- Piso Python 3.13 + uv.lock; busca do diario com FTS5 (acentos/caixa, ranking) e indices SQL.
- Camada storage/ sem Config; conexao somente leitura.

## Gargalos resolvidos (PRs 7-11)
1. Ollama remoto bloqueado por padrao — PIE_ALLOW_REMOTE_OLLAMA=true como override.
   Implementado em local_llm_extractor._validate_base_url (PR 7).
2. PIE_HOME implementado — raiz fixa configuravel, todos os paths resolvidos sob ela.
   Sem PIE_HOME, comportamento original (CWD) preservado (PR 9).
3. Purge remove .md do disco — generated_files consultado antes do DELETE,
   unlink(missing_ok=True) por arquivo, falhas reportadas sem abortar (PR 8).
4. pie review edit implementado — structured_entry_revisions com snapshot before/after,
   audit log REVIEW_EDITED, transacao atomica (PR 10).
5. Relatorios focados: pie report decisions e pie report tasks (PR 11).

## Dados sensiveis — NUNCA tocar
- .env, pie.db, notes/, reports/, backups/, exports/ contem dados pessoais reais
- Nunca ler, imprimir ou commitar esses caminhos
- backups/ e exports/ ja estao no .gitignore

## Git
- Conventional commits: feat/fix/test/docs/refactor/chore
- Um commit por mudanca logica
- Testes devem passar antes de qualquer commit
- Nunca git push sem aprovacao explicita
