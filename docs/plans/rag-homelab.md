# Plano: PIE como RAG local no homelab

Status: **proposta** (nenhum código implementado). Data: 2026-12-18.
Base do código analisado: `main` após o merge de `chore/docs-sync-and-cleanup` (commit `56268ad`).

Convenção deste documento:

- **[V]** VERIFICADO no código ou rodando comandos (com `arquivo:linha`, caminhos relativos a `personal_intelligence_engine/app/`).
- **[P]** PROPOSTA deste plano.
- **[S]** SUPOSIÇÃO ainda não medida; precisa de confirmação.

Decisões estruturais estão registradas como ADRs em [`docs/adr/`](../adr/).

---

## Status e numeração vigente (atualizado em 2026-12-18)

Esta tabela substitui a numeração da seção "Sequência de PRs" (o conteúdo técnico de cada PR continua valendo).

| PR | Título | Branch | Status |
|---|---|---|---|
| 1 | `fix(config): anchor relative data paths to the startup directory` | `fix/absolute-data-paths` | mergeado (#13) |
| 2 | `fix(config): load .env explicitly and scope it to PIE_HOME` | `fix/scope-dotenv-to-pie-home` | mergeado (#14) |
| 3 | `fix(security): create personal data files as owner-only (0600)` | `fix/owner-only-permissions` | mergeado (#15) |
| 4 | `fix(db): take the write lock at transaction start` | `fix/begin-immediate` | mergeado (#16) |
| 5 | `fix(reprocess): preserve human edits, review decisions and add overrides` | `fix/reprocess-preserves-human-decisions` | mergeado (#17) |
| 6 | `perf(cli): import the Ollama adapter only when it is selected` | `perf/lazy-ollama-import` | mergeado (#18) |
| 7a | `build: require Python 3.13 and test on 3.13 and 3.14` | `build/python-313-floor` | mergeado (#19) |
| 7b | `build: add uv.lock and install CI dependencies from it` | `build/uv-lock` | mergeado (#20) |
| 8 | `feat(search): add SQL indexes and FTS5 to journal search` | `feat/journal-fts` | mergeado (#22) |
| 9 | `refactor(storage): move SQLite access to a config-free storage package` | `refactor/storage-database` | mergeado (#23) |
| 10 | `docs: sync project state after core fixes` | `docs/sync-project-state` | mergeado (#24) |
| 11 | `feat(index): add document index schema and Markdown/TXT chunker` | — | mergeado (#25) |
| 12 | `feat(index): add pie ingest with incremental reconciliation` | — | mergeado (#26) |
| 13 | `feat(index): add pie index search with FTS5 and evidence spans` | `feat/index-search-docs` | mergeado (#27) |
| 14 | `test(eval): add retrieval evaluation harness and synthetic corpus` | `test/retrieval-eval` | mergeado (#28) — baseline sintético: FTS5 recall@5 1,00 (literais e acento), 0,00 (paráfrases); LIKE 1,00 / 0,00 / 0,00 |
| 15 | `feat(doctor): report index database and search index health` | `feat/doctor-index-health` | mergeado (#29) |
| 16 | `feat(audit): add MCP access log with HMAC queries and retention` | `feat/mcp-access-log` | mergeado (#30) |
| 17 | `feat(mcp): add stdio MCP server with access audit` | `feat/mcp-server` | mergeado (#31) — SDK `mcp` 2.4, pacote `mcp_server/`; `report` via ReportService (sem PIEApp); `test_concurrent_ingest_mcp_and_add` ainda não escrito |
| 18 | `feat(backup): prune old backups with a retention policy` | `feat/backup-prune` | mergeado (#32) |
| 19 | `deploy: add Debian homelab wrappers, systemd units and install guide` | `deploy/debian-homelab` | mergeado (#33) — piloto no servidor pendente |
| 20 | `feat(index): parse PDF with pypdf` | `feat/index-pdf` | mergeado (#34) — pypdf 7.4 no extra `pdf` |
| 21 | `feat(index): add local embeddings and RRF hybrid search` | — | condicional (PR 14) |
| 22 | `feat(sources): add Karakeep connector` | — | fora do plano atual |
| 23 | `feat(sources): add Paperless-ngx connector` | — | fora do plano atual |
| 24 | `feat(mcp): add add_entry tool with elicitation` | — | substituído pelo bot do Telegram e pela escrita do Claude no segundo cérebro |

A continuação está em [Diário pelo Telegram e segundo cérebro do Claude](diario-e-cerebro.md), que revê as ADRs 0002 e 0005.

Decisões tomadas depois da primeira versão do plano:

- Piso **Python 3.13** (Debian 13 e PC), CI em 3.13 e 3.14; 3.15 aguarda wheels do `onnxruntime`.
- `mcp_access_log` grava **só HMAC-SHA256 + tamanho** da consulta (chave em `$PIE_HOME/secrets/audit.key`), nunca o texto; **retenção de 180 dias** com `pie audit prune`.
- A ferramenta MCP `report` **grava como a CLI** (arquivo `.md`, linha em `reports`, audit `report_generated`). O refactor que separava renderização de persistência saiu do plano; o MCP escreve audit e relatórios, e nada mais.
- Backups ganham retenção (`pie backup prune --keep N`) e timers systemd (PRs 18–19), porque um servidor 24/7 acumularia cópias sem limite.

Perguntas que continuam abertas: vetores numpy × sqlite-vec (decidir no PR 21), fonte canônica Syncthing × Paperless (PR 23), pastas do Syncthing e `.pieignore` inicial (PR 19).

---

## a. Crítica das decisões

| # | Decisão | Posição | Motivo |
|---|---|---|---|
| 1 | Diário curado fica como está | **Manter** | É a tese. Mas três correções do núcleo são pré-requisito para expor o diário via MCP: reprocess sobrescreve curadoria humana [V] `services/reprocess_service.py:124-133`; purge com caminho relativo [V] `adapters/markdown_writer.py:61` + `repositories/entries_repository.py:548-550`; `BEGIN` deferred [V] `repositories/database.py:157`. |
| 2 | RAG de documentos como camada separada | **Manter** | O modelo de dados do diário (raw imutável + structured + revisão) não serve para documentos que mudam no disco. Documentos são dados **derivados** de fontes externas; o diário é **fonte de verdade**. Misturar os dois quebraria o princípio "SQLite é fonte de verdade". Ver [ADR-0001](../adr/0001-document-index-separate-from-journal.md). |
| 3 | Sem LLM dentro do PIE | **Manter, com ajuste de escopo** | O Ollama **já** é desligado por padrão [V] `config.py:53` (`PIE_EXTRACTOR_BACKEND=fake`). O adaptador usa só stdlib (`urllib`) [V] `adapters/local_llm_extractor.py`, então não pesa em dependências. O que sobra é import incondicional [V] `main.py:12`, `cli/commands.py:14` — vira import lazy. Não proponho remover o código do Ollama (perderia testes e a opção). Ver [ADR-0002](../adr/0002-no-llm-inside-pie.md). |
| 4 | FastEmbed + `multilingual-e5-small` + sqlite-vec, modelo descarregado na ociosidade | **Manter o modelo; mudar o armazenamento vetorial e o descarregamento** | (i) O e5-small **não** está na lista embutida do FastEmbed 0.10; exige `TextEmbedding.add_custom_model(..., pooling=MEAN, normalization=True, dim=384, model_file="onnx/model.onnx")` [V, documentação do FastEmbed]. Ainda assim é melhor que o `paraphrase-multilingual-MiniLM-L12-v2` embutido, que é de paráfrase simétrica e trunca em 128 tokens [S, model card]. (ii) sqlite-vec está em 0.1.9 (pré-1.0) e exige `enable_load_extension`; para um corpus pessoal (≤100k chunks × 384 float32 ≈ 150 MB) força bruta em numpy sobre BLOBs é exata e rápida [S, medir]. Proposta: interface `VectorStore` com implementação numpy na v1 e sqlite-vec como alternativa. (iii) Liberar a sessão ONNX nem sempre devolve RSS ao SO [S]; o descarregamento confiável é o processo terminar → indexador como processo oneshot. (iv) FastEmbed exige Python ≥3.11 e o `numpy` atual ≥3.12 [V, PyPI]; decidido piso **3.13** (Python do Debian 13 e do PC), CI em 3.13 e 3.14; 3.15 fica de fora porque o `onnxruntime` 1.32 não tem wheels cp315 [V, PyPI]. Ver [ADR-0003](../adr/0003-local-cpu-embeddings-fastembed-e5-small.md). |
| 5 | FTS5 antes do híbrido | **Manter** | Verificado que `unicode61 remove_diacritics 2` encontra "AÇÃO rápida" buscando `acao` [V, teste local, SQLite 3.50.4]. O critério de adoção do híbrido precisa ser numérico e definido antes (seção h). Ver [ADR-0004](../adr/0004-fts5-before-hybrid-search.md). |
| 6 | MCP stdio só leitura por SSH | **Manter, precisando "só leitura"** | "Só leitura" = nenhuma escrita em dados do usuário; o servidor **grava** o audit de acesso (decisão tomada nesta sessão). SDK atual: `mcp` 2.3.0, `from mcp.server import MCPServer` (FastMCP foi renomeado) [V, PyPI/docs]. Ver [ADR-0005](../adr/0005-mcp-stdio-over-ssh-read-only.md). |
| 7 | Fontes: Syncthing, depois Karakeep/Paperless guardando só texto + link | **Manter** | Acrescentar: arquivos de conflito/temporários do Syncthing precisam ser ignorados; PDF via `pypdf` (BSD) e não `pymupdf` (AGPL, conflita com a licença MIT do projeto). |
| 8 | Mac 2015 24/7, PIE_HOME, umask 077 | **Manter** | Acrescentar: sem PIE_HOME o banco vai para o CWD [V] `config.py:78-85` — com `ssh host pie …` isso é `~/pie.db`. O PR 1 passa a avisar. |
| 9 | Audit de leituras MCP só com metadados | **Manter, com pergunta aberta** | O texto da busca é conteúdo pessoal. Proposta: gravar `query_len` + HMAC-SHA256 com chave local, não o texto. Custo: não dá para montar o conjunto de avaliação a partir do log. Política **fail-closed**: se o INSERT do audit falhar, a ferramenta devolve erro e nenhum dado sai. |

**Ordem dos PRs:** mantenho a sua, com dois ajustes: (1) as "6 correções" viram 6 PRs pequenos independentes (um commit lógico cada), e (2) entra um PR de build (Python 3.13) e outro com `uv.lock` antes do primeiro que traz dependência nova.

---

## b. Arquitetura

### Limites de módulos [P]

```
personal_intelligence_engine/
  storage/          Database(db_path, migrations_dir, on_connect)   <- extraído de app/repositories/database.py
  app/              diário (existente)                --> storage
  index/            índice de documentos (novo)       --> storage
    sources/  parsers/  chunking.py  ingest.py  search.py  embeddings.py  vectors.py  migrations/
  mcp/              servidor (novo)                   --> app.repositories, index.search, storage
```

Regras:

- `index` **não** importa `app`, e `app` **não** importa `index`. Só `mcp` e a CLI conhecem os dois.
- O servidor MCP **não** instancia `PIEApp`: o construtor cria diretórios, roda migrations e monta o extrator [V] `main.py:48-63`. Também **não** reaproveita `Database.connection` para leitura: ela cria diretório e arquivo e executa `PRAGMA journal_mode=WAL` [V] `repositories/database.py:33-38` — contra um `pie.db` ausente criaria um banco vazio. O MCP abre `file:{path}?mode=ro` (URI) para leitura, uma conexão rw separada só para `INSERT` em `mcp_access_log`, e **recusa iniciar** se o banco não existir ou houver migration pendente (lida em modo ro).
- `Database` hoje depende de `Config` [V] `repositories/database.py:23-26,69`. A extração para `storage/` mantém `Database.from_config(config)` para não mexer nos chamadores.
- CLI nova em `cli/index_commands.py` e `cli/mcp_commands.py`, registrados no grupo `cli` [V] `cli/commands.py:98`. **Não** dividir `commands.py`/`main.py` além disso.

### Um banco ou dois? → `index.db` separado e reconstruível [P]

| Critério | Mesmo `pie.db` | `index.db` separado |
|---|---|---|
| Backup | Backup [V] `repositories/database.py:135` copiaria índice + vetores (centenas de MB) | `pie.db` continua pequeno; índice se regenera das fontes |
| Tamanho/VACUUM | Diário pequeno misturado com índice grande | Independentes |
| Concorrência WAL | Indexador disputa o lock com `pie add` e com o audit do MCP | Locks separados |
| Extensão (sqlite-vec) | Carregada em toda conexão do diário | Só no `index.db` |
| Reindexar | DROP de tabelas com migration | Apagar o arquivo |
| Simplicidade | Um arquivo | Dois arquivos, duas séries de migrations |

O **audit de acesso MCP fica no `pie.db`**, porque um banco descartável não pode guardar audit. Fica numa tabela própria `mcp_access_log`, e não em `audit_logs`, porque: a tabela atual tem FK em `raw_entry_id` e colunas de hash de extração [V] `migrations/001_initial_schema.sql`, e cada ação nova exige migration de rebuild do CHECK [V] `migrations/002_*.sql`, `005_*.sql`.

### Fluxo [P]

```
 Syncthing ──► ~/Sync/{obsidian,docs}            Karakeep / Paperless (fase 9)
                    │                                   │ API (token em $PIE_HOME/.env)
                    ▼                                   ▼
   systemd timer ──► pie ingest (oneshot, nice, MemoryMax) ──rw──► index.db
                        parse → normaliza → chunk → FTS5 [→ embed]     (documents, chunks,
                                                                        chunks_fts, vectors)
   você ──► pie add / review / report ──rw──► pie.db (diário, audit, mcp_access_log)

   Claude (Desktop/Code, PC/M1)
      │ ssh -T mac-homelab  (chave dedicada, command= forçado)
      ▼
   pie-mcp (stdio) ──ro──► index.db
                   ──ro──► pie.db  (+1 conexão rw só para INSERT em mcp_access_log)
```

---

## c. Schema

### c.1 Diário (`app/migrations/`)

**006_add_indexes_and_fts.sql** [P]

- Índices: `structured_entries(raw_entry_id)`, `structured_entries(deleted_at, created_at)`, `structured_entries(project)`, `structured_entries(validation_status)`, `audit_logs(raw_entry_id)`, `generated_files(raw_entry_id)`, `structured_entry_revisions(structured_entry_id)`. Hoje não há nenhum `CREATE INDEX` [V] migrations 001-005.
- FTS: as PKs são `TEXT` [V] `001_initial_schema.sql:11,23`, então o `rowid` implícito não é estável para FTS5 *external content*. Proposta: tabela FTS5 **autônoma** (cópia; o diário é pequeno):

```sql
CREATE VIRTUAL TABLE entries_fts USING fts5(
  structured_entry_id UNINDEXED, summary, project, tags, content,
  tokenize = 'unicode61 remove_diacritics 2'
);
-- triggers AFTER INSERT / UPDATE / DELETE em structured_entries;
-- 'content' vem de raw_entries por subselect (raw é imutável: sem trigger de UPDATE no raw)
```

- `tags` não é coluna: o trigger lê `json_extract(NEW.structured_json, '$.tags')`. O subselect de `raw_entries` no trigger de INSERT funciona porque o raw é commitado antes do structured [V] `main.py:135` vs `main.py:203-218`.
- Escritas que os triggers precisam cobrir: criação, `review edit` [V] `main.py:669`, reprocess [V] `services/reprocess_service.py:159`, purge [V] `repositories/entries_repository.py:579+`. Soft-delete é filtrado no JOIN.
- A própria migration faz **backfill** (`INSERT INTO entries_fts SELECT ...`) das entradas existentes; `pie fts rebuild` fica para reparo.
- Mudança de comportamento: FTS casa termos, não substrings ("proj" não acha "projeto"). Mitigação: prefixo automático no último termo (`"proj"*`); `match_source` é recalculado em Python sobre os campos devolvidos.
- Risco: migrations que recriam tabelas (padrão da 005) apagam triggers. Teste obrigatório: `test_fts_triggers_exist_after_all_migrations`.

**007_create_mcp_access_log.sql** [P]

```sql
CREATE TABLE mcp_access_log (
  id TEXT PRIMARY KEY,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  session_id TEXT,
  tool TEXT NOT NULL,
  params_json TEXT NOT NULL,          -- filtros, top_k, IDs; nunca texto livre
  query_hmac TEXT, query_len INTEGER, -- texto da busca não é gravado (pergunta aberta)
  returned_ids_json TEXT NOT NULL DEFAULT '[]',
  chars_returned INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL CHECK (status IN ('success','error')),
  error_code TEXT,
  duration_ms INTEGER
);
CREATE INDEX ix_mcp_log_created ON mcp_access_log(created_at);
```

### c.2 Índice (`index/migrations/001_index_schema.sql`) [P]

```sql
CREATE TABLE sources (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('folder','karakeep','paperless')),
  name TEXT NOT NULL UNIQUE,
  root TEXT, base_url TEXT,
  config_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE documents (
  id INTEGER PRIMARY KEY,
  source_id INTEGER NOT NULL REFERENCES sources(id),
  rel_path TEXT, url TEXT, external_id TEXT, title TEXT,
  mime TEXT NOT NULL,
  content_hash TEXT NOT NULL CHECK (length(content_hash) = 64),
  norm_version INTEGER NOT NULL DEFAULT 1,
  mtime_ns INTEGER, size INTEGER,
  meta_json TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL CHECK (status IN ('active','duplicate','error','deleted','skipped')),
  duplicate_of INTEGER REFERENCES documents(id),
  error TEXT, deleted_at TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at TEXT NOT NULL DEFAULT (datetime('now')),
  CHECK (rel_path IS NOT NULL OR external_id IS NOT NULL)
);
CREATE UNIQUE INDEX ux_doc_path ON documents(source_id, rel_path)   WHERE rel_path IS NOT NULL;
CREATE UNIQUE INDEX ux_doc_ext  ON documents(source_id, external_id) WHERE external_id IS NOT NULL;
CREATE INDEX ix_doc_hash   ON documents(content_hash);
CREATE INDEX ix_doc_status ON documents(status, source_id);

CREATE TABLE chunks (
  id INTEGER PRIMARY KEY,                 -- rowid estável para FTS5 external content
  document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  ordinal INTEGER NOT NULL,
  text TEXT NOT NULL,                     -- verbatim do texto normalizado (sem trocar wikilinks)
  heading_path TEXT NOT NULL DEFAULT '',  -- "H1 > H2" ou "p. 3"
  char_start INTEGER NOT NULL,
  char_end INTEGER NOT NULL CHECK (char_end > char_start),
  token_estimate INTEGER NOT NULL,
  hash TEXT NOT NULL,
  UNIQUE (document_id, ordinal)
);
CREATE INDEX ix_chunk_hash ON chunks(hash);

CREATE VIRTUAL TABLE chunks_fts USING fts5(
  text, heading_path,                     -- só colunas que existem em chunks (external content lê por nome)
  content = 'chunks', content_rowid = 'id',
  tokenize = 'unicode61 remove_diacritics 2'
);
-- título vem por JOIN com documents na consulta
-- triggers AFTER INSERT / DELETE / UPDATE OF text, heading_path (padrão 'delete' do external content)

CREATE TABLE embedding_models (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL, dim INTEGER NOT NULL,
  onnx_sha256 TEXT NOT NULL, revision TEXT,
  query_prefix TEXT NOT NULL DEFAULT 'query: ',
  passage_prefix TEXT NOT NULL DEFAULT 'passage: ',
  active INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (name, onnx_sha256)
);

CREATE TABLE chunk_vectors (
  chunk_hash TEXT NOT NULL,               -- endereçado pelo conteúdo: sobrevive a re-chunk e a move
  model_id INTEGER NOT NULL REFERENCES embedding_models(id),
  vec BLOB NOT NULL,                      -- float32 little-endian, dim do modelo
  PRIMARY KEY (chunk_hash, model_id)
) WITHOUT ROWID;
-- vetores órfãos (hash sem chunk) removidos ao fim de cada ingest run

CREATE TABLE ingest_runs (
  id INTEGER PRIMARY KEY,
  source_id INTEGER REFERENCES sources(id),
  started_at TEXT NOT NULL, finished_at TEXT,
  status TEXT NOT NULL CHECK (status IN ('running','ok','error','aborted')),
  scanned INTEGER DEFAULT 0, added INTEGER DEFAULT 0, updated INTEGER DEFAULT 0,
  moved INTEGER DEFAULT 0, deleted INTEGER DEFAULT 0, skipped INTEGER DEFAULT 0,
  errors INTEGER DEFAULT 0, error TEXT
);
```

Notas:

- Offsets (`char_start`/`char_end`) referem-se ao texto **normalizado** do documento, `normalize_v{norm_version}`: NFC, `\r\n`→`\n`, sem BOM. Determinístico e versionado; mudar a normalização incrementa `norm_version` e força reindexação. Invariante testada: `chunk.text == normalized[char_start:char_end]`.
- `mtime_ns` diverge entre NTFS e ext4; um `index.db` copiado de outra máquina só custa um rehash completo no primeiro run.
- Se o sqlite-vec for adotado, a tabela `vec0` é criada **em runtime** ao registrar o modelo (a dimensão é configurável, não cabe numa migration estática), e sincronizada no código, **sem triggers** referenciando `vec0` (um DELETE vindo de conexão sem a extensão falharia).
- Re-chunk é **upsert por `(document_id, ordinal)`** (UPDATE do texto quando muda, DELETE só dos ordinais excedentes), para preservar `chunks.id` — IDs já devolvidos ao Claude e gravados em `mcp_access_log.returned_ids_json` continuam válidos enquanto o trecho existir.
- `PRAGMA foreign_keys=ON` é obrigatório nas conexões do índice para o `ON DELETE CASCADE` funcionar (o runner atual já liga [V] `repositories/database.py:38`).
- Mudança de modelo: nova linha em `embedding_models` como `active`, reembedding em fila; vetores do modelo antigo apagados ao final.
- Migrations do índice num diretório próprio, reaproveitando `Database` com outro `migrations_dir` [V: o runner só depende de `migrations_dir`, `repositories/database.py:69-70`]. Incluir `index/migrations/*.sql` em package-data [V] `pyproject.toml:47-48`.

---

## d. Ingestão [P]

**Parsers**

- Markdown: frontmatter YAML → `meta_json` (title, tags); o primeiro chunk começa depois do frontmatter, mas os offsets continuam relativos ao texto normalizado completo. Wikilinks ficam **verbatim** no chunk (o `unicode61` já separa `[`, `]` e `|`, então alvo e alias são indexados); alvos também vão para `meta_json.links`.
- TXT: `utf-8` estrito → `utf-8-sig` → `cp1252`; registrar encoding em `meta_json`.
- PDF (PR 16): `pypdf`; texto por página, `heading_path="p. N"`. PDF sem camada de texto → `status='skipped'` (sem OCR; o Paperless já faz OCR).

**Chunking**

- Divisão hierárquica: títulos (`heading_path`) → parágrafos → frases.
- Alvo ~350 tokens, máximo 480 (e5 aceita 512 incluindo prefixo e tokens especiais [S, model card]). Overlap ~50 tokens **apenas** quando uma seção é cortada no meio.
- `token_estimate`: tokenizer do modelo quando disponível; senão `ceil(len/3.2)` (conservador para pt-BR) [S].

**Detecção incremental**

1. `lstat`: `(mtime_ns, size)` igual ao registrado → pula.
2. Diferente → sha256 do conteúdo; hash igual → só atualiza `mtime_ns`.
3. Hash novo → reparse, re-chunk, reindexa (FTS por trigger; vetores marcados obsoletos por `chunk_hash`).

**Apagado / movido / duplicado** — reconciliação em duas fases

1. **Scan completo** primeiro: coleta `vistos` (caminho → hash) sem alterar `documents`.
2. **Reconciliação** depois, sobre os conjuntos:
   - `sumidos` = ativos no banco que não estão em `vistos`; `novos` = caminhos em `vistos` sem linha ativa.
   - Hash de um `novo` igual ao de um `sumido` → **move**: atualiza `rel_path` da linha existente, preserva chunks.
   - `novo` cujo `rel_path` tem lápide (`status='deleted'`) → **reativa** a lápide (evita violar `ux_doc_path`).
   - Hash de um `novo` igual ao de um documento ativo que continua presente → `status='duplicate'`, `duplicate_of`, sem chunks.
   - `sumido` sem par → `status='deleted'`, `deleted_at`, chunks removidos; se tinha duplicados, o mais antigo é **promovido** a canônico e indexado.
- Rename do Syncthing aplicado em dois runs (apaga num, cria no outro) vira delete + add: custa reindexar aquele arquivo, nada se perde.

**Filtros e segurança**

- `.pieignore` (padrões estilo gitignore via `fnmatch`) na raiz de cada fonte.
- Sempre ignorados: `.stfolder`, `.stversions/`, `*.sync-conflict-*`, `.syncthing.*.tmp`, `~syncthing~*.tmp`, dotfiles, `.obsidian/`, `.trash/`.
- Janela de estabilidade: arquivo com mtime < 30 s fica para o próximo run (Syncthing ainda escrevendo).
- Limites: 5 MB texto, 50 MB PDF.
- `os.walk(followlinks=False)`, symlinks ignorados; `resolved.is_relative_to(root.resolve())` obrigatório; `rel_path` POSIX, sem `..`.

---

## e. Busca [P]

**Sanitização da query FTS5** (nunca passar texto cru ao `MATCH`): extrair termos `\w+` (Unicode), envolver cada um em aspas duplas (`"` → `""`), juntar com espaço (AND implícito). Se 0 resultados, repetir com `OR`. Isso neutraliza `NEAR`, `-`, `^`, `:` e aspas soltas. Query sem nenhum termo (só pontuação) → `ToolError`/erro de CLI, nunca `MATCH ''`.

**Ranqueamento**

- Documentos: `bm25(chunks_fts, 1.0, 2.0)` (peso maior em `heading_path`), `ORDER BY rank`.
- Diário: `bm25(entries_fts, 0, 3.0, 2.0, 2.0, 1.0)` (summary > project/tags > conteúdo).
- Trecho: `snippet(chunks_fts, 0, '«', '»', '…', 24)`.

**Resultado com evidence span**

```json
{
  "document_id": 42, "chunk_id": 1337,
  "source": "obsidian", "rel_path": "Projetos/PIE.md", "url": null,
  "title": "PIE", "heading_path": "Arquitetura > Banco",
  "char_start": 1820, "char_end": 3105,
  "score": 7.31,
  "snippet": "… decidi usar «SQLite» como fonte de verdade …"
}
```

`get_chunk(chunk_id, context_chars)` devolve o texto integral do chunk mais contexto montado a partir dos chunks vizinhos (`ordinal ± 1`, recortado em `context_chars`) — o texto normalizado completo não é guardado. Para o diário, o span é a entrada inteira (`structured_entry_id`, `raw_entry_id`, campo que casou).

**Limites de contexto**

| Item | Padrão | Máximo |
|---|---|---|
| `top_k` | 8 | 20 |
| `snippet` por resultado | — | 400 caracteres |
| `get_chunk` | — | 4.000 caracteres |
| Resposta MCP total | — | 12.000 caracteres (`truncated: true`) |

**Fase híbrida (condicional)**: top 50 do FTS + top 50 por cosseno; fusão RRF `score(d) = Σ 1 / (60 + rank_i(d))`; empate resolvido pelo rank FTS.

---

## f. Embeddings [P]

- `Embedder` lazy: `TextEmbedding.add_custom_model("intfloat/multilingual-e5-small", pooling=MEAN, normalization=True, dim=384, model_file="onnx/model.onnx")` e depois `TextEmbedding(model_name=..., cache_dir=$PIE_HOME/models, threads=$PIE_EMBED_THREADS, local_files_only=True)` [V: parâmetros documentados no FastEmbed 0.10].
- Download só com comando explícito `pie models fetch` (único comando com rede). Depois disso, `local_files_only=True` sempre.
- Fixação: gravar sha256 do `model.onnx` em `embedding_models.onnx_sha256`; na carga, hash divergente → aborta.
- Prefixos `passage: ` / `query: ` aplicados **pelo PIE** (o FastEmbed não aplica) [V, docs FastEmbed], lidos de `embedding_models`.
- Batch 32; `threads=2` padrão (4 núcleos físicos, convivendo com Docker).
- Descarregamento: no indexador, o processo termina ao esvaziar a fila (oneshot). No MCP (só na fase híbrida, para embutir a query), carga lazy e unload após 300 s ociosos — aceitando que o RSS pode não voltar ao SO [S, medir].
- Reindexação: `pie index reembed [--model]`; vetores com `chunk_hash` divergente são regenerados incrementalmente.

---

## g. MCP [P]

**SDK**: `mcp>=2.3,<3` (2.3.0 é a atual [V, PyPI]); `from mcp.server import MCPServer`; `run()` usa stdio por padrão [V, docs do SDK]. Exige `pydantic>=2.12` [V, guia de migração] — o PIE declara `pydantic>=2.0` [V] `pyproject.toml:30`.

**Ferramentas** (entradas por type hints/`Field`, saídas Pydantic com structured output):

| Ferramenta | Entrada | Saída |
|---|---|---|
| `search_memory` | `query: str (1..200)`, `project?`, `entry_type?`, `top_k: int = 8 (≤20)` | `list[EntryHit]` (`structured_entry_id`, `raw_entry_id`, `entry_type`, `project`, `summary`, `validation_status`, `created_at`, `snippet`, `score`) |
| `get_entry` | `structured_entry_id: str` | `Entry` (campos estruturados + `raw_content` ≤ 4.000 + `note_name` (só o nome do arquivo, sem a estrutura do home) + revisões resumidas) |
| `list_entries` | `status?`, `project?`, `entry_type?`, `since?: date`, `limit: int = 20 (≤50)` | `list[EntrySummary]` |
| `report` | `kind: daily\|weekly\|project\|decisions\|tasks`, `date?`, `project?` | `Report` (Markdown ≤ 12.000) — **grava como a CLI** (decisão de dez/2026): arquivo `.md`, linha em `reports` e audit `report_generated`, reutilizando o `ReportService` atual [V] `services/report_service.py:56` e `:69`. O refactor de separar renderização e persistência saiu do plano. |
| `search_docs` | `query: str (1..200)`, `source?`, `top_k: int = 8 (≤20)` | `list[DocHit]` (formato da seção e) |
| `get_chunk` | `chunk_id: int`, `context_chars: int = 0 (≤1000)` | `Chunk` (texto + evidence span) |

**Erros**

- `ToolError` (vira `is_error=True`, o modelo pode corrigir): ID inexistente, filtro inválido, query vazia.
- `MCPError`: falha de inicialização/protocolo (migrations pendentes, banco ausente).
- Exceção inesperada: traceback em stderr; ao cliente só `ToolError("internal error")`, sem conteúdo.
- Toda chamada passa por um decorator que grava `mcp_access_log` (sucesso ou erro). **Fail-closed**: se o INSERT falhar (ex.: lock além do timeout de 5 s), a ferramenta devolve `ToolError` e o resultado não é enviado.

**stdout limpo (crítico em stdio)**: no entrypoint, `logging.basicConfig(stream=sys.stderr)` antes de importar o PIE; hoje o `run_migrations` loga [V] `repositories/database.py:79` e o `config.py` carrega `.env` no import [V] `config.py:11-15`.

**Entrada e SSH**

- Script `pie-mcp` em `[project.scripts]` + alias `pie mcp serve`.
- Wrapper no servidor (`deploy/pie-mcp-wrapper`): `umask 077; export PIE_HOME=/srv/pie; exec /opt/pie/.venv/bin/pie-mcp`.
- `authorized_keys`: chave dedicada com `restrict,command="/opt/pie/bin/pie-mcp-wrapper"` — uma chave vazada só abre o MCP.
- Cliente (Claude Desktop/Code):

```json
{ "mcpServers": { "pie": {
    "command": "ssh",
    "args": ["-T", "-o", "BatchMode=yes", "mac-homelab", "/opt/pie/bin/pie-mcp-wrapper"]
} } }
```

- Cuidado: o bash sob sshd pode ler `.bashrc` mesmo sem TTY; qualquer `echo` ali corrompe o protocolo. Guardar com `[[ $- != *i* ]] && return`.
- Pela mesma razão, `ssh mac-homelab pie add …` **não** herda `PIE_HOME` exportado no `.bashrc` (o guard retorna antes). Instalar também um wrapper `/opt/pie/bin/pie` (mesmo padrão do `pie-mcp-wrapper`) no PATH do usuário, ou definir `PIE_HOME` em `~/.ssh/environment`/`/etc/environment`.

**Testes**

- Unitários: `Client` em memória do SDK contra fixtures de `pie.db`/`index.db` temporários; verificam esquema, limites, e uma linha em `mcp_access_log` por chamada.
- `test_stdout_only_jsonrpc`: subprocesso do `pie-mcp`, `initialize` + `tools/list`, toda linha do stdout é JSON válido.
- Fumaça manual: `printf '<initialize>\n<tools/list>\n' | ssh -T mac-homelab /opt/pie/bin/pie-mcp-wrapper`.

---

## h. Avaliação [P]

- Corpus sintético versionado em `tests/fixtures/rag_eval/`: ~40 documentos MD/TXT em pt-BR (nada pessoal).
- `questions.yaml`: 30 perguntas com `expected_doc` e `expected_heading`, divididas em 1/3 lexicais, 1/3 com variação de acento/caixa, 1/3 paráfrases sem sobreposição lexical (sem estas o FTS vence trivialmente).
- Métricas: recall@5 e MRR@10, globais e por categoria.
- Baseline: LIKE (busca atual) × FTS5 × híbrido.
- CI: LIKE e FTS5 sempre, com piso (FTS5 recall@5 ≥ 0,8 nas categorias lexical e acento). Híbrido marcado `@pytest.mark.embeddings`, só com `PIE_EVAL_EMBEDDINGS=1` (não baixa modelo no CI).
- **Critério para adotar o híbrido**: ganho ≥ 0,10 em recall@5 **ou** ≥ 0,08 em MRR sobre o FTS5, **e** p95 de busca ≤ 1,5 s com modelo quente no Mac.
- Reaproveitar o padrão de runner/relatório de `evaluation/` [V] `evaluation/runner.py`, `evaluation/report.py`.

---

## i. Orçamento de recursos no Mac

Metas [S — a confirmar por medição; o benchmark atual é só do diário: 200 docs em 0,61 s, pico 39 MB, no Windows [V]]:

| Item | Meta | Como medir |
|---|---|---|
| `pie-mcp` parado (só FTS) | RSS < 80 MB | `ps -o rss`, `systemd-cgtop` |
| Busca FTS5 (100k chunks) | p95 < 100 ms | harness de avaliação com timer |
| `pie ingest` só FTS | RSS < 150 MB | `/usr/bin/time -v` (Maximum resident set size) |
| `pie ingest` com e5-small | RSS < 1,2 GB | idem |
| Indexação inicial (10k notas MD, só FTS) | < 10 min | `pie ingest --stats` (lê `ingest_runs`) |
| Embeddings iniciais (50k chunks, 2 threads) | < 3 h | idem |
| Disco por chunk (texto + FTS + vetor 384) | ~5 KB | `du -h $PIE_HOME/*.db*`, `sqlite3_analyzer index.db` |
| Cache de modelos | ~0,5 GB | `du -sh $PIE_HOME/models` |

Indexação pesada inicial: dá para rodar `pie ingest` no PC (mesma versão, mesmo `uv.lock`) e copiar o `index.db` para o Mac, porque `documents.rel_path` é relativo à raiz da fonte e o conteúdo é o mesmo (Syncthing). Cuidados: copiar com `pie index export` (backup API do SQLite, não `cp` com WAL aberto); `sources.root` é por máquina, então o comando de importação reescreve `root` (o caminho do Windows não serve no Debian). Nada depende do PC depois disso.

Execução no Mac via systemd: `pie-ingest.service` (oneshot) + `pie-ingest.timer` (15 min), com `MemoryMax=1.5G`, `CPUQuota=200%`, `Nice=10`, `IOSchedulingClass=idle`, `UMask=0077`.

---

## j. Dependências [P]

- **uv + `uv.lock` versionado**: lock multiplataforma; o uv instala Pythons standalone com carga de extensão SQLite habilitada [S]. Produção: `uv sync --frozen --extra rag --extra mcp`.
- `requires-python >= 3.13` (**decidido**): é o Python do Debian 13 (3.13.5) e do PC de desenvolvimento; 3.10 já saiu de suporte; FastEmbed exige ≥3.11 e o `numpy` atual ≥3.12. CI em 3.13 e 3.14. Python 3.15 ainda não: o `onnxruntime` 1.32 publica wheels só até cp314.
- Extras entram no PR que os usa (`mcp` no PR 14, `pdf` no PR 16, `rag` no PR 17), para não declarar dependência sem uso.
- Extras:

```toml
[project.optional-dependencies]
rag = ["fastembed>=0.10,<0.11", "numpy"]
mcp = ["mcp>=2.3,<3", "pydantic>=2.12"]
pdf = ["pypdf>=7.4,<8"]
vec = ["sqlite-vec==0.1.9"]   # só se a medição pedir
dev = ["pytest>=7.0", "ruff>=0.4"]
```

- O núcleo continua `click`, `pydantic`, `python-dotenv`, `tzdata` [V] `pyproject.toml:28-33`. Nenhum import de extra no caminho da CLI do diário (teste: `test_core_cli_imports_no_optional_deps`).

---

## k. Riscos e perguntas em aberto

**Riscos** (ordem de gravidade)

1. Reprocess apagando curadoria humana antes de o diário ser exposto via MCP → PR 5 vem antes do MCP.
2. Triggers do FTS perdidos em migrations futuras de rebuild de tabela → teste dedicado.
3. `add_custom_model` quebrar em versão menor do FastEmbed → pin `<0.11` + hash do ONNX.
4. stdout poluído no stdio (logs, `.bashrc`) → teste `test_stdout_only_jsonrpc` + wrapper.
5. Corrida Syncthing × indexador → janela de estabilidade + ignorar temporários.
6. SSD de 256 GB → limites de tamanho; Paperless guarda só texto.
7. `mcp_access_log` crescendo sem limite → `pie audit prune --older-than`.
8. Tokens de Karakeep/Paperless → `$PIE_HOME/.env` 0600, nunca logados.
9. Liberação de RSS do ONNX não confiável → indexador oneshot.
10. Concorrência real (indexador + 2 sessões MCP + `pie add`) nunca testada → teste de stress no PR 14 e medição no Mac.
11. `mcp_access_log` está no `pie.db`, portanto **entra** no backup e no `export json` — documentar e revisar se o export deve incluí-lo.

**Perguntas em aberto** — ver o resumo no fim da seção de PRs.

---

## Sequência de PRs

Tamanho: P < 150 linhas, M 150-400, G > 400 (código + testes).
Cada PR: um branch, testes verdes, `ruff check .`, um commit por mudança lógica. O teste de base entra primeiro como `xfail(strict=True)` e o PR o torna verde.

### Fase 0 — Correções do núcleo (independentes entre si)

**PR 1 — `fix(config): use absolute data paths and warn when PIE_HOME is unset`**
- Escopo: `Config._resolve_path` devolve sempre caminho absoluto (`Path.cwd()` resolvido na construção); aviso em stderr quando `PIE_HOME` não está definido; purge aceita registros antigos relativos tentando `notes_dir / Path(path).name`.
- Arquivos: `config.py:78-85`, `repositories/entries_repository.py:545-552`, `cli/commands.py` (aviso), testes.
- Teste de base: `test_purge_removes_note_after_cwd_change` — cria entrada sem PIE_HOME, `monkeypatch.chdir(outro)`, soft-delete + purge, `assert not note_path.exists()`.
- Aceite: notas novas gravadas com caminho absoluto em `generated_files.path`; aviso visível em `pie doctor`.
- Tamanho: M.

**PR 2 — `fix(config): do not load the repository .env when PIE_HOME is set in the environment`**
- Escopo: tirar `load_dotenv` do import (`config.py:11-15`) e fazer em `Config()`: se `PIE_HOME` vier do **ambiente**, ler só `$PIE_HOME/.env`; se não vier, ler o `.env` do projeto como hoje (preserva o uso documentado de `PIE_HOME` dentro do `.env` [V] `docs/troubleshooting.md:42`). Anotar a mudança em `docs/troubleshooting.md`.
- Testes de base: `test_repo_env_ignored_when_pie_home_set` (`.env` falso com `PIE_DATABASE_PATH` absoluto; com PIE_HOME no ambiente, `Config().database_path` fica sob PIE_HOME); `test_pie_home_from_project_env_still_works`.
- Aceite: importar `config` não lê nenhum arquivo.
- Tamanho: P.

**PR 3 — `fix(security): create database and generated artifacts with 0600 permissions`**
- Escopo: `os.umask(0o077)` no início do entrypoint da CLI (cobre também o arquivo criado por `sqlite3.connect(dest)` no backup, `repositories/database.py:137-138`, sem janela entre criar e `chmod`); `chmod 0o600` defensivo em `pie.db`/`-wal`/`-shm` (`:35`), relatórios (`services/report_service.py:56,216,345,487,553`), `evaluation/report.py:81` e exports (`services/backup_export_service.py`); diretórios 0700. Notas já são 0600 via `NamedTemporaryFile` [S, POSIX] `adapters/markdown_writer.py:48-51`.
- Teste de base: `test_generated_artifacts_are_owner_only` (`skipif win32`): `stat.S_IMODE(p.stat().st_mode) == 0o600` para db, backup, export e relatório.
- Aceite: teste verde no job Ubuntu do CI.
- Tamanho: P.

**PR 4 — `fix(db): take the write lock at BEGIN with BEGIN IMMEDIATE`**
- Escopo: `BEGIN IMMEDIATE` em `transaction()` (`repositories/database.py:157`). Motivo: em WAL, uma transação deferred que lê e depois tenta escrever recebe `SQLITE_BUSY` **sem esperar** o busy handler; o timeout padrão de 5 s do `sqlite3.connect` (`:35`) já existe, então `busy_timeout` explícito é desnecessário.
- Teste de base: `test_transaction_takes_write_lock_at_begin` — dentro de `db.transaction()` sem escrita, uma 2ª conexão (`timeout=0`) executando `BEGIN IMMEDIATE` levanta `sqlite3.OperationalError`.
- Aceite: suíte verde.
- Tamanho: P.

**PR 5 — `fix(reprocess): preserve human edits and add-time overrides`**
- Escopo:
  - Persistir overrides do `pie add` em `raw_entries.metadata_json`, gravado só no INSERT [V] `repositories/entries_repository.py:30-40` (não viola a imutabilidade, que é de `content`) (`main.py:136`, `services/ingestion_service.py`).
  - Reprocess reaplica overrides e preserva campos alterados por revisões com `actor='user'` (`main.py:687,694`).
  - Approve/reject são decisão humana: hoje só gravam audit [V] `main.py:472-545` e o reprocess recalcula `validation_status` [V] `services/reprocess_service.py:133,172`. O reprocess passa a manter `validation_status` quando houver `REVIEW_APPROVED`/`REVIEW_REJECTED` no audit da entrada.
  - `retry_raw_entry` (`main.py:151-156`) passa a ler os overrides de `metadata_json` (hoje os perde).
  - Entradas antigas sem overrides gravados: o reprocess mantém `project` e `tags` atuais quando não houver como distinguir (conservador).
  - Dry-run mostra "preservado (decisão humana)".
- Arquivos: `main.py`, `services/ingestion_service.py`, `services/reprocess_service.py:60-175`, `cli/commands.py` (dry-run).
- Testes de base: `test_reprocess_preserves_user_edited_summary`; `test_reprocess_reapplies_add_project_override`; `test_reprocess_keeps_human_approval`; `test_retry_applies_add_overrides`.
- Aceite: no cenário do diagnóstico (`--project PIE --tag arq` + `review edit`), o dry-run não mostra mais `Project 'PIE' -> -`.
- Tamanho: M/G (~350).

**PR 6 — `perf(cli): import the Ollama adapter lazily`**
- Escopo: o Ollama já está desligado por padrão [V] `config.py:53`; falta não importá-lo sempre (`main.py:12`, `cli/commands.py:14`). Docs: marcar Ollama como opcional/legado.
- Teste de base: `test_cli_import_does_not_load_llm_adapter` (subprocesso: `"...local_llm_extractor" not in sys.modules` após importar a CLI).
- Tamanho: P.

### Fase 1 — Base de build e busca do diário

**PR 7a — `build: require Python 3.13 and test on 3.13 and 3.14`** (feito na branch `build/python-313-floor`)
- Arquivos: `pyproject.toml` (piso, classifiers, ruff `py313` com UP042 ignorado), `.github/workflows/ci.yml` (matriz + passo que imprime suporte a `enable_load_extension`), READMEs e docs; troca mecânica `timezone.utc` → `datetime.UTC` (UP017).
- Teste de base: não se aplica (build); aceite = suíte e ruff verdes no CI em 3.13 e 3.14.
- Tamanho: P (mecânico).

**PR 7b — `build: add uv.lock`** (precisa do `uv` instalado)
- Arquivos: `uv.lock`, CI com `uv sync --frozen --extra dev`, README (instalação com uv).
- Aceite: `uv sync --frozen` no CI e localmente.
- Tamanho: P.

**PR 8 — `feat(search): add SQL indexes and FTS5 to journal search`**
- Arquivos: `migrations/006_add_indexes_and_fts.sql` (com backfill), `repositories/entries_repository.py:330-385`, `cli/commands.py` (`pie fts rebuild`), testes.
- Testes de base: `test_search_matches_without_accents` ("acao" encontra "Decisão: ação X"); `test_search_is_case_insensitive_for_non_ascii`; `test_fts_triggers_exist_after_all_migrations`; `test_migration_006_backfills_existing_entries`.
- Aceite: mesmas opções de `pie search`; `match_source` recalculado; prefixo no último termo; mudança "termo vs substring" documentada.
- Tamanho: M.

### Fase 2 — Índice de documentos

**PR 9 — `refactor(storage): decouple Database from Config`**
- Escopo: `storage/sqlite.py` com `Database(db_path, migrations_dir, on_connect=None)` e `Database.from_config(config)`; `app/repositories/database.py` reexporta para não mexer nos chamadores; helper `connect_readonly(path)` (URI `mode=ro`, sem criar arquivo).
- Teste de base: `test_readonly_connect_does_not_create_file` (hoje `Database(...).connection` cria o arquivo [V] `repositories/database.py:33-35`).
- Aceite: suíte inteira verde sem alterar testes existentes.
- Tamanho: M.

**PR 10 — `feat(index): add document index schema and pie ingest for Markdown and TXT`**
- Arquivos: `index/` (novo), `index/migrations/001_index_schema.sql`, `cli/index_commands.py`, `pyproject.toml` (package-data), `pie doctor` (mostra `index.db`, migrations e `INSERT INTO chunks_fts(chunks_fts) VALUES('integrity-check')`), testes.
- Testes de base: `test_ingest_is_idempotent`; `test_ingest_detects_move_by_hash` (mesmo `document_id`, novo `rel_path`, mesmo `chunks.id`); `test_ingest_reactivates_tombstone_on_same_path`; `test_ingest_promotes_duplicate_when_canonical_deleted`; `test_ingest_rejects_symlink_escape`; `test_ingest_ignores_syncthing_conflicts`; `test_chunk_offsets_slice_normalized_text`; `test_rechunk_preserves_chunk_ids_of_unchanged_ordinals`.
- Aceite: 2º run sem mudanças → `added=updated=0`; `pie doctor` mostra o índice.
- Tamanho: G.

**PR 11 — `feat(index): add pie search-docs with FTS5 and evidence spans`**
- Arquivos: `index/search.py`, `cli/index_commands.py`.
- Testes de base: `test_fts_query_sanitizes_operators` (`'foo" OR NEAR('` não levanta erro); `test_search_docs_returns_evidence_span`.
- Tamanho: M.

**PR 12 — `test(eval): add retrieval evaluation harness and synthetic corpus`**
- Arquivos: `tests/fixtures/rag_eval/`, `evaluation/retrieval.py`, `pie evaluate retrieval`.
- Teste de base: não se aplica como xfail (o PR 11 já estará mergeado, viraria XPASS com `strict=True`). Este PR **é** o teste: `test_fts_recall_at_5_meets_floor` (≥ 0,8 nas categorias lexical e acento) e `test_like_baseline_is_recorded`.
- Aceite: relatório LIKE × FTS5 em Markdown.
- Tamanho: M.

**PR 13 — `refactor(report): separate report rendering from persistence`**
- Escopo: `ReportService` ganha `render_*` (puro, devolve Markdown + IDs) e os métodos atuais passam a chamar `render_*` + gravar arquivo + `insert` (comportamento da CLI inalterado). Necessário para o `report` em memória do MCP [V] `services/report_service.py:56,69`.
- Teste de base: `test_render_daily_report_writes_nothing` (nenhum arquivo em `reports_dir` e nenhuma linha em `reports`).
- Tamanho: M.

### Fase 3 — MCP

**PR 14 — `feat(mcp): add read-only stdio server with access audit`**
- Arquivos: `mcp/` (novo), `migrations/007_create_mcp_access_log.sql`, `cli/mcp_commands.py`, `pyproject.toml` (script `pie-mcp`, extra `mcp`), `deploy/pie-mcp-wrapper`, `deploy/systemd/` (exemplos), `docs/mcp.md`.
- Testes de base: `test_every_tool_call_writes_access_log`; `test_tool_fails_closed_when_audit_insert_fails`; `test_stdout_only_jsonrpc`; `test_server_refuses_missing_db_without_creating_it`; `test_server_refuses_pending_migrations`; `test_report_tool_does_not_write_files`; `test_concurrent_ingest_mcp_and_add` (stress com processos).
- Aceite: fumaça via `ssh` documentada e executada no Mac; wrappers `pie-mcp-wrapper` e `pie` em `deploy/`.
- Tamanho: G.

**PR 15 — `feat(audit): add pie audit list and prune for MCP access log`** — `pie audit list --since`, `pie audit prune --older-than N` (com confirmação, audit da própria poda). Teste de base: `test_audit_prune_removes_only_older_rows`. P.

### Fase 4 — Expansões

**PR 16 — `feat(index): parse PDF with pypdf`** — teste de base `test_pdf_chunks_have_page_heading`; `test_pdf_without_text_is_skipped`. M.

**PR 17 — `feat(index): add local embeddings and RRF hybrid search`** (só se o PR 12 mostrar o critério da seção h) — `index/embeddings.py`, `index/vectors.py`, `pie models fetch`, `pie index reembed`. Testes de base: `test_hybrid_beats_fts_on_paraphrases` (marker `embeddings`); `test_embedder_refuses_mismatched_onnx_hash`; `test_query_and_passage_prefixes_applied`. G.

**PR 18 — `feat(sources): add Karakeep and Paperless-ngx connectors`** — `index/sources/karakeep.py`, `paperless.py`. Testes de base (HTTP falso): `test_connector_stores_text_and_link_only`; `test_connector_incremental_by_modified_since`. G.

**PR 19 — `feat(mcp): add add_entry tool with elicitation`** — usa `Resolve`/`Elicit` da spec 2026-07-28 (o `ctx.elicit` só funciona em conexões legadas [V, docs do SDK]); `source='mcp'`, `actor='claude'`, sempre `needs_review`. Teste de base: `test_add_entry_requires_confirmation`. M.

### Perguntas em aberto (só o dono do projeto responde)

1. ~~Gravar o texto das buscas no `mcp_access_log` ou só HMAC + tamanho?~~ Decidido: só HMAC + tamanho.
2. ~~Subir o piso para Python 3.11?~~ Decidido: piso 3.13, CI 3.13 e 3.14.
3. Vetores: numpy em força bruta na v1 (proposta) ou sqlite-vec desde o início (decisão original)?
4. ~~`report` via MCP pode ser gerado em memória sem registrar em `reports`/arquivo?~~ Decidido: grava como a CLI.
5. Mesmo documento no Syncthing e no Paperless: qual fonte é canônica?
6. Quais pastas do Syncthing entram e quais ficam de fora (`.pieignore` inicial)?
7. ~~Retenção do `mcp_access_log` (ex.: 180 dias)?~~ Decidido: 180 dias.
