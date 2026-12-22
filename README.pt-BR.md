# PIE — Personal Intelligence Engine

**Memória pessoal local-first e auditável: um diário curado com revisão humana e um índice das suas notas e documentos, consultáveis pelo Claude via MCP, sem nuvem obrigatória.**

[![CI](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/actions/workflows/ci.yml)
![Python 3.13 | 3.14](https://img.shields.io/badge/Python-3.13%20%7C%203.14-blue)
![licença MIT](https://img.shields.io/badge/licen%C3%A7a-MIT-blue)

O PIE é uma CLI em Python 3.13 + Click + SQLite + Pydantic com duas partes separadas. O **diário** captura texto curto, extrai tipo, projeto e tags, passa por revisão humana e projeta notas Markdown. O **índice de documentos** lê pastas sincronizadas (Markdown, TXT e PDF), corta em trechos e busca com FTS5, devolvendo de onde veio cada trecho. Um servidor MCP via stdio deixa o Claude consultar as duas partes, iniciado por SSH, sem nenhuma porta aberta.

> Software alpha, de uso pessoal. Guarda dados pessoais em arquivos locais sem criptografia própria: nunca versione `pie.db`, `index.db`, `notes/`, `reports/`, `backups/`, `exports/`, `secrets/` ou `.env`. Os exemplos do repositório são sintéticos. English: [README.md](README.md).

## O que está acontecendo no GitHub

**Retrato da `main` em 20/12/2026, até o commit [`02be44c`](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/commit/02be44c).** Só conta como entregue o que está mergeado; trabalho local não entra aqui.

| Frente | Situação publicada | Evidência |
|---|---|---|
| Correções do núcleo | Integradas: caminhos fixos, `.env` só do `PIE_HOME`, arquivos 0600, `BEGIN IMMEDIATE`, reprocess que preserva edições humanas, Ollama carregado só quando escolhido | PRs [#13](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pull/13)–[#18](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pull/18) |
| Base de build | Integrada: piso Python 3.13, `uv.lock`, CI Ubuntu e Windows com 3.13 e 3.14 | [#19](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pull/19), [#20](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pull/20) |
| Busca do diário | Integrada: FTS5 sem acento e sem caixa, ranking e índices SQL; camada `storage/` sem `Config` | [#22](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pull/22), [#23](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pull/23) |
| Plano do RAG local | Integrado: plano, sequência de PRs e 6 ADRs | [#21](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pull/21), [#24](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pull/24) · [Plano](docs/plans/rag-homelab.md) |
| Índice de documentos | Integrado: schema, chunker, ingestão incremental, busca com evidence spans, avaliação, saúde no `doctor` e PDF | [#25](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pull/25)–[#29](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pull/29), [#34](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pull/34) |
| MCP | Integrado: log de acesso sem o texto das consultas e servidor stdio com 6 ferramentas | [#30](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pull/30), [#31](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pull/31) |
| Operação 24/7 | Integrada: poda de backups, wrappers, timers do systemd e guia de instalação. **O guia ainda não rodou num servidor de verdade** | [#32](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pull/32), [#33](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pull/33) · [Guia](docs/deploy-homelab.md) |

**Próximo passo registrado:** o piloto no servidor do homelab (Debian 13, sem GPU), seguindo o [guia de instalação](docs/deploy-homelab.md): instalar, indexar as pastas reais, medir RAM, tempo e disco, conectar o Claude por SSH e avaliar a busca com perguntas sobre as próprias notas.

O badge de CI mostra o estado atual; esta tabela é um retrato datado. Acompanhe pelos [commits da main](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/commits/main/) e pelos [pull requests](https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/pulls?q=is%3Apr).

## O que já existe

- **Diário curado:** `pie add` → extração (palavras-chave por padrão; Claude Haiku ou modelo local opcionais, em cadeia) → validação Pydantic → SQLite → nota Markdown. O texto original (`raw_entries.content`) é imutável.
- **Bot do Telegram:** mensagens viram entradas do diário, salvas antes de qualquer outra coisa e categorizadas por uma fila durável; botões corrigem tipo, área e projeto, ou apagam com desfazer. Responde a uma só pessoa e não abre porta.
- **Tipos e áreas da vida:** cada entrada tem até três tipos e três áreas, de uma lista que o usuário edita com `pie areas`; filtros e relatórios enxergam todos.
- **Revisão humana:** aprovar, rejeitar e editar com histórico de revisões; o reprocess não sobrescreve edições, aprovações nem os overrides do `pie add`.
- **Relatórios:** diário, semanal, por projeto, de decisões e de tarefas.
- **Busca do diário:** FTS5 que ignora acentos e caixa, exige todas as palavras, trata a última como prefixo e cai na busca por trecho quando não acha nada.
- **Índice de documentos:** `index.db` separado e reconstruível; ingestão incremental por hash que detecta arquivos movidos, apagados e duplicados, respeita `.pieignore` e ignora temporários do Syncthing; PDF com uma seção por página.
- **Evidence spans:** cada resultado traz fonte, arquivo, seção, posição do trecho e da palavra encontrada no texto, com limites de tamanho para caber no contexto do Claude.
- **Servidor MCP:** `search_memory`, `get_entry`, `list_entries`, `report`, `search_docs` e `get_chunk`, com leitura somente leitura; se o acesso não puder ser registrado, o resultado não é devolvido.
- **Auditoria:** toda ação relevante gera audit log; cada chamada MCP fica em `mcp_access_log` com HMAC e tamanho da consulta, nunca o texto, e retenção de 180 dias.
- **Operação:** `pie doctor`, backup com retenção, export JSON e Markdown, recuperação de capturas que falharam, timers do systemd e wrappers para SSH.

## Arquitetura

```text
 Syncthing ──► pastas (notas, documentos)
                    │
   systemd timer ──► pie index ingest ──rw──► index.db   (derivado, reconstruível)
                      parse → normaliza → chunk → FTS5      documents · chunks · chunks_fts

   você ──► pie add / review / report ──rw──► pie.db     (fonte de verdade)
                                               diário · audit · mcp_access_log

   Claude (Desktop / Code)
      │ ssh -T   (uma chave dedicada por escopo, command= forçado, sem porta aberta)
      ├──► pie-mcp --scope brain ──ro──► index.db   (sempre ligado)
      └──► pie-mcp --scope diary ──ro──► pie.db     (só quando você quiser)
           os dois gravam o log de acesso no pie.db; o diário também grava relatórios
```

O diário e o índice não se importam: `storage/` é a base compartilhada (SQLite, migrations, conexão somente leitura, permissões 0600), e só a CLI e o servidor MCP conhecem os dois lados. Uma IA pode categorizar as entradas do diário, se o usuário ligar ([ADR-0007](docs/adr/0007-ai-categorization-swappable-backends.md)); quem gera respostas é o Claude, via MCP. As decisões estão nas [ADRs](docs/adr/).

| Camada | Tecnologias |
|---|---|
| Linguagem e ambiente | Python 3.13 (piso) e 3.14, `uv` com `uv.lock` |
| CLI | Click |
| Contratos | Pydantic |
| Persistência e busca | SQLite (WAL, `BEGIN IMMEDIATE`), FTS5 com `unicode61 remove_diacritics 2` |
| Extras opcionais | `mcp` (SDK MCP 2.4) e `pdf` (pypdf 7.4) |
| Servidor de destino | Debian 13, systemd, SSH, Tailscale e Syncthing |
| Verificação | pytest, Ruff, smoke do wheel instalado, CI GitHub Actions |

## Plano de evolução

O PIE caminha para dois usos separados: um **diário** alimentado por mensagens do Telegram, que uma IA categoriza, e um **segundo cérebro** consultado pelo Claude. O [plano atual](docs/plans/diario-e-cerebro.md) define a ordem dos PRs e continua o [plano do RAG](docs/plans/rag-homelab.md); as [ADRs](docs/adr/) registram as decisões estruturais.

| Etapa | Objetivo | Estado |
|---|---|---|
| Base | Correções do núcleo, busca, índice de documentos, MCP, operação e PDF | Integrada |
| Busca e acesso | Responder a perguntas inteiras; separar o MCP do segundo cérebro e o do diário | Implementada |
| Diário pelo Telegram | Vários tipos e áreas por entrada, fila de captura, Haiku ou modelo local, bot com correção pelo chat | Implementado; falta medir modelos locais |
| Piloto | Instalar no servidor, usar por uma ou duas semanas e avaliar com perguntas reais | Próximo passo |
| Escrita do Claude | Pasta própria no segundo cérebro, com notas substituídas em vez de apagadas | Depois do piloto |
| Embeddings | Embeddings locais na CPU (e5-small) e busca híbrida com RRF | Condicional: só se a avaliação mostrar ganho nas perguntas com outras palavras |

## Limitações e trabalho pendente

- **Sem piloto ainda.** O guia de instalação e os timers foram testados por sintaxe e no CI, não num Debian rodando 24/7. As metas de RAM e tempo são estimativas até o piloto medir.
- **A busca é lexical.** No corpus sintético, o FTS5 acerta 100% das perguntas literais e sem acento, com palavras-chave ou pergunta inteira, e de 30% a 70% das paráfrases. Embeddings só entram se a avaliação com notas reais justificar.
- **Extrator heurístico.** O extrator padrão classifica por palavras-chave; a confiança dele não mede qualidade real. Use `--project`, `--type`, `--area` e `--tag` no `pie add`, ou ligue o backend do Claude, que envia o texto à Anthropic (F1 de 0,93 nos tipos e 0,89 nas áreas em 32 mensagens inventadas; palavras-chave: 0,20 e 0,00).
- **Sem criptografia em repouso.** Os arquivos ficam em texto claro, protegidos por permissões 0600 e pelo sistema operacional. Criptografia de backups (age) não foi implementada.
- **Concorrência não testada de ponta a ponta.** Ingestão, MCP e `pie add` ao mesmo tempo usam `BEGIN IMMEDIATE` e timeout, mas o teste combinado previsto no plano ainda não existe.
- **Módulos grandes.** `cli/commands.py` e `main.py` passam de mil linhas; são divididos só quando um PR precisa mexer neles.

## Como o desenvolvimento é coordenado

Cada mudança é um PR pequeno e reversível, numa branch própria. O primeiro commit é um teste `xfail(strict=True)` que prova o problema ou a ausência; o segundo é a correção, que remove a marca. Antes de commitar: ruff, a suíte completa e, quando muda pacote ou entrypoint, o smoke do wheel instalado. Commits em inglês no padrão Conventional Commits, merge com merge commit para preservar o teste de base, e push sempre manual.

O planejamento e a revisão usam agentes separados do Claude Code: um arquiteto para o desenho, um revisor sênior somente leitura antes de cada entrega e executores para a implementação. Decisões que mudam a tese do projeto ficam com o mantenedor. As [instruções para agentes](CLAUDE.md) e o [plano](docs/plans/rag-homelab.md) são a referência.

## Instalação e execução local

Requer Python 3.13 ou 3.14. O 3.15 ainda não é suportado porque o `onnxruntime`, necessário para os embeddings planejados, não tem wheels para ele. A instalação recomendada usa as versões fixadas no `uv.lock`:

```bash
git clone https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine.git
cd personal-intelligence-engine
uv sync --frozen --extra dev            # + --extra mcp --extra pdf para o servidor MCP e PDFs
export PIE_HOME="$HOME/.pie"            # PowerShell: $env:PIE_HOME = Join-Path $env:USERPROFILE '.pie'
uv run pie doctor
```

Sem `uv`: `python -m venv .venv`, ative e rode `pip install -e ".[dev]"`. Defina sempre o `PIE_HOME`: sem ele, os dados ficam na pasta atual e outra pasta pode abrir outro banco. Primeiros passos:

```bash
pie add "Decidi usar SQLite como fonte de verdade" --project pie
pie review list
pie search "sqlite"
pie index ingest ~/Sync/notas --source notas
pie index search "backup do servidor"
pie-mcp                                  # MCP do segundo cérebro (extra mcp); --scope diary para o diário
```

| Comando | Para quê |
|---|---|
| `pie add`, `pie review`, `pie entries` | Capturar, revisar, editar, listar, apagar, restaurar e reprocessar entradas |
| `pie bot`, `pie-bot` | Bot do Telegram que captura entradas do diário |
| `pie queue` | Mostra e roda a fila de mensagens capturadas |
| `pie areas` | Lista, cria, renomeia e arquiva áreas da vida |
| `pie search` | Buscar no diário |
| `pie report` | Relatórios diário, semanal, de projeto, de decisões e de tarefas |
| `pie index` | Ingerir pastas, ver estatísticas, buscar documentos e reparar o índice |
| `pie evaluate` | Avaliar a extração e a busca de documentos (recall@5, MRR) |
| `pie mcp serve`, `pie-mcp` | Servidor MCP via stdio |
| `pie audit` | Listar e podar o log de acesso do MCP |
| `pie backup`, `pie export` | Backup com retenção e exportação JSON e Markdown |
| `pie doctor` | Caminhos, migrations, extrator e saúde dos índices |

A referência completa de cada comando, do extrator Ollama opcional e da configuração está em [docs/cli-reference.pt-BR.md](docs/cli-reference.pt-BR.md). Para o servidor 24/7, use o [guia do homelab](docs/deploy-homelab.md).

## Testes e evidências

Na `main` de 20/12/2026, a suíte local em Windows com Python 3.13 registrou **526 testes passando e 7 pulados** com os extras `mcp` e `pdf`, e **519 passando e 14 pulados** sem eles. Os pulados são testes só de POSIX (permissões, links simbólicos, scripts sh) ou que dependem de um extra; eles rodam no CI do Ubuntu. Esses números são um retrato, não uma medição automática deste README.

```bash
uv run --frozen python -m pytest -q
uv run --frozen ruff check .
uv build --wheel && uv run --frozen --with pip python tests/smoke_installed_wheel.py dist/*.whl
uv run --frozen pie evaluate retrieval tests/fixtures/rag_eval/questions.json --corpus tests/fixtures/rag_eval/corpus
```

O [CI](.github/workflows/ci.yml) roda Ubuntu e Windows com Python 3.13 e 3.14, instalando pelo `uv.lock` com os extras: ruff, pytest, compilação, build do wheel e smoke do wheel instalado fora do repositório. A suíte também falha se o FTS5 cair abaixo de 0,8 de recall@5 nas perguntas literais ou sem acento do corpus sintético.

Testes verdes não substituem o piloto: o comportamento no servidor, o uso de memória e a qualidade da busca com notas reais só se medem lá.

## Mapa da documentação

- [Plano do RAG no homelab](docs/plans/rag-homelab.md) — direção, decisões, schema e sequência de PRs com status.
- [Decisões arquiteturais (ADRs)](docs/adr/) — diário separado do índice, categorização por IA com backend trocável, embeddings na CPU, FTS5 antes do híbrido, MCP via SSH e `index.db` separado.
- [Guia de instalação no homelab](docs/deploy-homelab.md) — Debian 13, systemd, SSH e checklist do piloto.
- [Referência de comandos](docs/cli-reference.pt-BR.md) — uso detalhado e configuração.
- [Privacidade](docs/privacy.md) e [solução de problemas](docs/troubleshooting.md).
- [Estado atual](docs/current_state.md), [arquitetura](docs/architecture.md), [modelo de dados](docs/data_model.md) e [roadmap](docs/roadmap.md).
- [Checklist de teste controlado](docs/test_readiness.pt-BR.md) e [playbook de uso de 7 dias](docs/usage_playbook.md).

Desenvolvido por **Marcos Felipe dos Santos**, como projeto de engenharia de software e estudo de sistemas de memória pessoal local-first.

## Licença

MIT. Veja [LICENSE](LICENSE).
