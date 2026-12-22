# Referência de comandos do PIE

Uso detalhado de cada comando `pie`, do extrator local opcional com LLM e da configuração. Para a visão geral, veja o [README](../README.pt-BR.md); para instalar num servidor Debian 24/7, veja [deploy-homelab.md](deploy-homelab.md). English: [cli-reference.md](cli-reference.md).

## Definir a pasta dos dados

Antes de capturar entradas, defina uma raiz fixa. No PowerShell:

```powershell
$env:PIE_HOME = Join-Path $env:USERPROFILE '.pie'
pie doctor
```

No Linux/macOS:

```bash
export PIE_HOME="$HOME/.pie"
pie doctor
```

Sem `PIE_HOME`, os caminhos relativos usam a pasta atual e executar o PIE em outra pasta pode selecionar outro banco. Caminhos absolutos definidos em `PIE_DATABASE_PATH`, `PIE_NOTES_DIR`, `PIE_REPORTS_DIR`, `PIE_BACKUP_DIR` e `PIE_EXPORT_DIR` têm precedência sobre essa raiz. Confira os caminhos exibidos por `doctor`. Para o primeiro ensaio isolado, use os comandos do [checklist](test_readiness.pt-BR.md).

## Uso

### Adicionar uma entrada

```bash
pie add "Eu decidi usar SQLite para o projeto"
```

Saída:
```
✅ Entry created successfully!
   Entry ID:      a1b2c3d4-...
   Structured ID: e5f6g7h8-...
   Type:          decision
   Confidence:    60%
   Validation:    needs_review
   Note:          notes/e5f6g7h8-....md
```

O `FakeExtractor` usa regras determinísticas; a confiança não representa probabilidade de acerto. Use `--project`, `--type` e `--tag` para informar campos explicitamente e revise entradas com `needs_review`.

### Fila de captura

```bash
pie queue status
pie queue run          # categoriza tudo o que já pode ser processado e sai
pie queue run --once
```

Canais que não podem esperar a IA (o bot do Telegram) salvam o texto primeiro e o colocam na fila: o texto bruto, o id único da mensagem e a linha da fila são gravados numa só transação, então uma mensagem não se perde nem entra duas vezes. Depois, um worker categoriza um item por vez. Se ele morrer, o item é retomado após 15 minutos; se o extrator falhar, o item espera de 1 minuto a 6 horas entre as tentativas, por cerca de seis dias, e então aparece como falho. O `pie entries retry <id>` continua valendo para qualquer um deles, menos enquanto um worker está com o item. O status nunca mostra o texto.

### Bot do Telegram

```bash
pie bot whoami     # escreva antes para o bot; mostra o seu id numérico
pie bot check      # configuração e token
pie-bot            # o mesmo que: pie bot run
```

O bot salva cada mensagem de texto sua como uma entrada do diário e responde como ela foi arquivada. Crie-o com o [@BotFather](https://t.me/BotFather) e configure, só em `$PIE_HOME/.env`:

```text
PIE_TELEGRAM_BOT_TOKEN=...
PIE_TELEGRAM_ALLOWED_USER_ID=...
PIE_EXTRACTOR_BACKEND=claude,local
```

- Ele pergunta ao Telegram se há mensagens (long polling), então nenhuma porta é aberta. Só responde ao seu id, na sua conversa privada; qualquer outra pessoa é ignorada, sem resposta.
- A mensagem é salva antes de ser confirmada ao Telegram, então uma queda não perde nem repete nada. A categorização roda em outra thread; se a IA estiver fora, o bot avisa e arquiva depois.
- Cada entrada arquivada vem com botões: **Tipo** e **Área** (várias escolhas, salvas juntas com "Pronto"), **Projeto**, **Apagar** (com "Desfazer") e, quando a IA ficou em dúvida, **Está certo**. Correções contam como edição humana, então o reprocessamento as mantém, e tiram a entrada da revisão.
- `/hoje`, `/buscar palavras` e `/pendentes` consultam as entradas. As privadas só são contadas.
- Áudio, foto e edição não são guardados, e o bot avisa. Editar uma mensagem para começar com `privado:` marca a entrada como privada, e o bot diz se foi antes de a IA poder ler.
- `privado:` mandado sozinho vale para a próxima mensagem, por 10 minutos. O Telegram divide textos longos, então as partes que chegam até um minuto depois de uma mensagem privada longa também são privadas.
- As mensagens passam pelos servidores do Telegram, inclusive as que começam com `privado:`, e conversas com bots não têm criptografia de ponta a ponta. Nunca mande senhas. O Telegram descarta mensagens que esperam o bot por mais de 24 horas.

### Revisar e editar entradas

```bash
pie review list
pie review show <structured_entry_id>
pie review approve <structured_entry_id>
pie review reject <structured_entry_id>
pie review edit <structured_entry_id> --summary "Resumo corrigido" --project PIE
pie review edit <structured_entry_id> --type decision --type candidate_task --area casa --tag rede
pie review history <structured_entry_id>
```

A revisão mantém o texto bruto original. Edições registram a versão anterior e a nova, e aprovação, rejeição e edição atualizam a nota Markdown. Para limpar o projeto, use `--project " "`, que também funciona em terminais que descartam argumentos vazios. Tipos, áreas e tags novos substituem os atuais; `--clear-areas` e `--clear-tags` removem todos.

### Tipos e áreas da vida

```bash
pie add "Decidi trocar o roteador, falta comprar" --type decision --type candidate_task --area casa
pie areas list
pie areas add "Viagens" --description "roteiros, passagens, hospedagem"
pie areas rename saude "Bem-estar"
pie areas archive lazer
pie entries list --area casa
pie search "roteador" --type candidate_task --area casa
```

Uma entrada pode ter até três tipos e três áreas da vida. O primeiro tipo é o principal; filtros, relatórios e ferramentas MCP também encontram os outros, então uma decisão que também é tarefa aparece nos dois relatórios. As áreas vêm de uma lista fixa que só você altera: uma área desconhecida é erro na CLI, e uma sugerida por um extrator é descartada e registrada na entrada (`extra.unknown_areas`). Renomear mantém o id da área, e arquivar não muda as entradas existentes.

### Gerar relatório diário

```bash
pie report daily --date 2026-05-09
```

`--date` é interpretado como um dia local de calendário. Os timestamps continuam armazenados em UTC, e o timezone local padrão é `America/Sao_Paulo`. Configure `PIE_LOCAL_TIMEZONE` com outro timezone IANA se necessário.

Saída:
```
📊 Daily report generated!
   Report ID:    i9j0k1l2-...
   Date:         2026-05-09
   Entries:      3
   File:         reports/daily_2026-05-09.md
```

### Gerar relatório semanal

```bash
pie report weekly --date 2026-05-26
```

Gera um relatório Markdown da semana local que contém a data especificada (de segunda a domingo), agrupando as entradas por tipo e status de validação.

Saída:
```
[OK] Weekly report generated!
   Report ID:    w3x4y5z6-...
   Start Date:   2026-05-25
   End Date:     2026-05-31
   Entries:      8
   File:         reports/weekly_2026-05-25_to_2026-05-31.md
```

### Gerar relatório de projeto

```bash
pie report project --project PIE
```

Gera um relatório Markdown com entradas associadas ao nome exato do projeto especificado.

Saída:
```
[OK] Project report generated!
   Report ID:    p7q8r9s0-...
   Project:      PIE
   Entries:      12
   File:         reports/project_PIE.md
```

Os relatórios são salvos em `reports/`, citam IDs de entradas estruturadas/brutas usadas como fonte e são ignorados pelo Git.

Também há relatórios focados:

```bash
pie report decisions --project PIE --since 2026-01-01
pie report tasks --project PIE
```

O relatório de tarefas reúne entradas `candidate_task` com validação `valid` ou `needs_review`. Ainda não há um ciclo de conclusão de tarefas.

### Listar entradas

```bash
pie entries list
pie entries list --type decision
pie entries list --project PIE --limit 10
pie entries list --status needs_review
```

### Ver detalhes de uma entrada

```bash
pie entries show <structured_entry_id>
```

### Buscar entradas

```bash
pie search "SQLite"
pie search "SQLite" --type decision
pie search "pipeline" --project PIE
pie search "review" --status needs_review
```

A busca usa um índice SQLite FTS5 sobre resumo, projeto, tags e conteúdo bruto. Ela ignora acentos e maiúsculas (`acao` encontra `AÇÃO`), exige todas as palavras, trata a última como prefixo (`planej` encontra `planejamento`) e ordena resultados no resumo acima de projeto/tags e conteúdo. Se nada casar, cai na busca por trecho anterior e, por último, nas entradas com qualquer uma das palavras, então uma pergunta inteira ("Quantas cópias do backup eu guardo?") também acha resultado; nesse caso, a saída avisa que nenhum resultado tem todas as palavras. Pedaços de palavra continuam funcionando. Os resultados mostram um trecho em volta do primeiro match e a origem do match. O índice é mantido automaticamente; `pie entries rebuild-search-index` o repara se necessário.

### Índice de documentos (notas e documentos)

```bash
pie index ingest ~/Sync/notas --source notas
pie index stats
pie index rebuild-search-index   # só para reparo
pie index remove notas           # esquece uma fonte; os arquivos dela não mudam
pie index search "backup do servidor"
pie index search "acao" --source notas --top-k 5
```

Indexa arquivos Markdown, texto e PDF de uma pasta (por exemplo, sincronizada pelo Syncthing) num `index.db` separado e reconstruível dentro do `PIE_HOME`. A ingestão é incremental: arquivos sem mudança são pulados, arquivos movidos mantêm o id do documento, apagados são marcados como apagados e cópias idênticas são guardadas uma vez. Temporários e conflitos do Syncthing, `.obsidian/`, arquivos ocultos e padrões de um `.pieignore` na raiz da pasta são ignorados; arquivos modificados nos últimos 30 segundos ficam para a próxima execução. PDFs precisam do extra `pdf` (`uv sync --frozen --extra pdf`); cada página vira uma seção (`p. 3`) e os offsets do evidence span se referem ao texto extraído. Um PDF sem camada de texto (digitalizado) ou criptografado fica registrado como pulado, com o motivo, e um corrompido como erro; nenhum dos dois interrompe a ingestão. PDFs podem ter até 50 MB, arquivos de texto 5 MB. Notas e documentos não passam por extração nem revisão (veja `docs/adr/0001-document-index-separate-from-journal.md`).

`pie index search` segue as mesmas regras de FTS5 da busca do diário (ignora acentos e maiúsculas, exige todas as palavras, trata a última como prefixo; se nenhum trecho tiver todas, aceita qualquer uma, com aviso), dá mais peso a títulos que ao corpo e mostra, para cada resultado, a fonte, o arquivo, a seção e o evidence span: offsets de caracteres no texto normalizado do documento e um trecho em volta do match. Abre o `index.db` só para leitura e devolve no máximo 20 resultados. O `pie doctor` mostra o estado do índice (migrations, documentos, trechos, última ingestão) e confere se os índices de busca do diário e dos documentos batem com as tabelas; se não baterem, sai com erro e indica o comando de reparo.

`pie evaluate retrieval PERGUNTAS.json [--corpus PASTA] [--json]` mede a busca de documentos: para cada pergunta, roda a consulta curta num baseline ingênuo (`like`, palavra por palavra) e no FTS5 (`fts`), depois a pergunta inteira no FTS5 (`fts-question`), e mostra recall@5, MRR@10 e latência por categoria de pergunta. Com `--corpus`, indexa a pasta num índice temporário que é apagado no fim; sem ele, lê o `index.db`. Um conjunto sintético em português (40 notas, 30 perguntas) fica em `tests/fixtures/rag_eval/`, e a suíte de testes falha se o FTS5 cair abaixo de 0,8 de recall@5 nas perguntas literais ou com acento, com consulta curta ou pergunta inteira. Guarde fora do repositório o arquivo de perguntas feito a partir das suas próprias notas.

### Servidor MCP (Claude Desktop / Claude Code)

```bash
uv sync --frozen --extra mcp     # ou: pip install 'personal-intelligence-engine[mcp]'
pie-mcp                          # segundo cérebro; o mesmo que: pie mcp serve
pie-mcp --scope diary            # o diário, como servidor separado
```

O `pie-mcp` é um servidor MCP via stdio que atende um escopo por processo. O `brain` (padrão) tem `search_docs` e `get_chunk`, que leem o índice de documentos com evidence spans. O `diary` tem `search_memory`, `get_entry` e `list_entries`, que leem o diário, e `report`, que grava um relatório como o `pie report`, mas sem as entradas privadas, num arquivo separado `*_without_private.md`. Um cliente ligado ao cérebro não alcança o diário. As leituras usam conexões só leitura, então um banco ausente é informado em vez de criado; o servidor se recusa a iniciar sem `pie.db` ou com migration pendente. Toda chamada é gravada antes no log de acesso do MCP (fail-closed: se a linha não puder ser gravada, o resultado não é devolvido). Os resultados têm teto (20 resultados, 4.000 caracteres por entrada ou trecho, 12.000 por relatório). Nada fica escutando na rede: o cliente inicia o servidor, localmente ou via SSH:

```json
{ "mcpServers": { "pie-brain": {
    "command": "ssh",
    "args": ["-T", "-o", "BatchMode=yes", "pie-brain"]
} } }
```

O stdout carrega só o protocolo; os logs vão para o stderr. Um arquivo de inicialização do shell que imprima qualquer coisa quebra a conexão. Para um servidor Debian 24/7 (wrappers, timers do systemd para ingestão e backups, chave SSH dedicada e checklist do piloto), veja [docs/deploy-homelab.md](deploy-homelab.md).

### Log de acesso do MCP

```bash
pie audit list --since 30
pie audit prune              # apaga linhas com mais de 180 dias, pede confirmação
```

Cada chamada de ferramenta MCP fica registrada em `mcp_access_log` (ferramenta, filtros, ids devolvidos, caracteres devolvidos, status, duração). O texto de uma busca nunca é guardado: só um HMAC-SHA256 com uma chave local em `$PIE_HOME/secrets/audit.key` (criada só para o dono no primeiro uso) e o tamanho, então dá para ver o que o cliente leu e se uma consulta se repetiu sem que o log revele o que foi perguntado. O `pie audit prune` mantém 180 dias por padrão e registra a própria poda.

### Backup e Exportação

```bash
# Criar backup do banco de dados local
pie backup create

# Criar backup e manter só os 14 mais recentes
pie backup create --keep 14

# Apagar backups antigos (pede confirmação; só arquivos pie-backup-*.sqlite3)
pie backup prune --keep 14

# Exportar tabelas em formato JSON
pie export json

# Exportar resumo de entradas estruturadas agrupadas por tipo em Markdown
pie export markdown
```

Os backups são salvos em `backups/` e as exportações em `exports/` (ambos diretórios são ignorados pelo Git). Esses diretórios são configuráveis via `PIE_BACKUP_DIR` e `PIE_EXPORT_DIR`.

Backups SQLite e exportações JSON são snapshots completos do banco e podem incluir entradas soft-deleted. A exportação Markdown é um resumo legível de entradas ativas e exclui entradas soft-deleted.

### Excluir e restaurar entradas

```bash
pie entries delete <structured_entry_id>
pie entries restore <structured_entry_id>
pie entries purge --older-than 30
```

`delete` faz exclusão lógica reversível; `purge` remove definitivamente entradas excluídas há mais que o prazo informado e solicita confirmação. Backups, exportações e relatórios antigos podem conservar cópias do conteúdo.

### Recuperar capturas e notas

```bash
pie entries failed
pie entries retry <raw_entry_id>
pie entries rebuild-note <structured_entry_id>
```

`failed` lista IDs de entradas brutas pendentes/com erro que ainda não têm estruturação, sem mostrar seu conteúdo. `retry` retoma a extração preservando o texto e o ID originais. `rebuild-note` reconstrói a nota a partir do SQLite sem executar a extração novamente.

Quando uma edição, revisão ou reprocessamento salva o banco mas falha ao escrever a nota, a CLI mostra um aviso e o comando de reconstrução. No lote, essa entrada conta como aplicada, com a nota pendente de recuperação.

As migrações SQL são transacionais, incluindo o registro da versão e a verificação de integridade referencial. `pie doctor` informa migrações pendentes sem aplicá-las; as operações normais aplicam migrações ao inicializar.

### Reprocessando Entradas Armazenadas

```bash
# Visualizar alterações para uma entrada específica (dry-run)
pie entries reprocess <structured_entry_id> --dry-run

# Reprocessar uma entrada específica e aplicar alterações
pie entries reprocess <structured_entry_id>

# Visualizar alterações para entradas com status needs_review (dry-run)
pie entries reprocess --status needs_review --dry-run --limit 5

# Reprocessar entradas com status needs_review e aplicar alterações
pie entries reprocess --status needs_review
```

> [!IMPORTANT]
> Recomenda-se fortemente realizar um backup do banco de dados (ex: `pie backup create`) antes de executar o reprocessamento. O reprocessamento salva revisões no banco e regenera a nota Markdown de cada entrada reprocessada. A regeneração da nota ocorre após o commit no banco; se a escrita do arquivo falhar, a CLI informa que o banco foi atualizado, avisa que a nota está desatualizada e exibe o comando `pie entries rebuild-note <id>` para recuperá-la.
>
> O reprocessamento em lote usa transação por entrada, não all-or-nothing para o lote inteiro. Se uma entrada falhar antes do commit no banco, suas alterações sofrem rollback, enquanto entradas anteriores permanecem aplicadas. Falhas posteriores na escrita da nota são informadas separadamente e não desfazem os dados salvos. A saída do comando mostra total selecionado, total aplicado, total com falha, IDs aplicados, IDs com falha e erro resumido por ID com falha. `raw_entries.content` nunca é editado pelo reprocessamento.

## Extração local com LLM opcional

O PIE usa o `FakeExtractor` determinístico por padrão. Ele não exige Ollama, APIs de nuvem, nem qualquer serviço externo.

Para manter o comportamento padrão:

```bash
export PIE_EXTRACTOR_BACKEND=fake
```

O suporte experimental a Ollama está disponível como adapter local opcional:

```bash
export PIE_EXTRACTOR_BACKEND=ollama
export PIE_OLLAMA_BASE_URL=http://localhost:11434
export PIE_OLLAMA_MODEL='seu-modelo-instalado'
export PIE_LLM_TIMEOUT_SECONDS=30
export PIE_LLM_MAX_RETRIES=2
export PIE_LLM_RETRY_BACKOFF_SECONDS=1
```

No PowerShell, use `$env:PIE_EXTRACTOR_BACKEND = 'ollama'`, `$env:PIE_OLLAMA_MODEL = 'seu-modelo-instalado'` e a mesma sintaxe `$env:NOME = 'valor'` para as demais opções.

Depois execute:

```bash
pie add "Eu decidi testar a extração local com Ollama"
```

Se o Ollama não estiver rodando ou o modelo não estiver configurado, o PIE mostra um erro claro e não faz fallback silencioso para o `FakeExtractor`.

Verifique o extractor configurado sem criar entrada:

```bash
pie doctor
```

Execute a avaliação sintética de qualidade da extração sem criar entradas no banco:

```bash
pie evaluate extraction --backend fake
pie evaluate extraction --backend fake --output reports/evaluation/fake.md
pie evaluate extraction --backend fake --min-score 0.8
```

`--min-score` retorna erro quando a média sintética fica abaixo do limite, preservando o relatório caso `--output` seja informado. Na avaliação atual, o `FakeExtractor` tem média aproximada de 52,26% e nenhum dos nove casos atinge o corte de 80%; portanto, o último comando deve falhar. A pontuação é lexical, inclui expectativas de confiança diferentes da calibração heurística e não mede precisão semântica.

### Claude Haiku com a sua assinatura (opcional)

```bash
export PIE_EXTRACTOR_BACKEND=claude          # ou uma cadeia, tentada em ordem: claude,local
export PIE_CLAUDE_MODEL=haiku                # padrão
export PIE_CLAUDE_TIMEOUT_SECONDS=90         # padrão
pie doctor                                   # acha o comando; com --deep, faz uma chamada de teste real
```

Cada entrada vira uma chamada `claude -p` do [Claude Code](https://code.claude.com/docs), com a sua conta. Ela roda sem ferramentas, servidores MCP, configurações nem sessão salva, numa pasta vazia; o texto vai por stdin, e só passam as variáveis de que o comando precisa (nunca a `ANTHROPIC_API_KEY`, que cobraria pela API). Num servidor, `claude setup-token` cria o token para `CLAUDE_CODE_OAUTH_TOKEN` em `$PIE_HOME/.env`. **Toda entrada que não for privada vai para a Anthropic e consome o limite do seu plano.**

A resposta traz tipos, áreas, projeto, tags e resumo. A entrada vai para revisão quando o modelo fica em dúvida: confiança baixa, nenhuma área, tipo inválido ou projeto que o PIE nunca viu. A auditoria registra qual backend e qual modelo responderam.

### Modelo local (opcional)

```bash
llama-server -m modelo.gguf --host 127.0.0.1 --port 8080 --sleep-idle-seconds 300
export PIE_EXTRACTOR_BACKEND=claude,local    # Claude primeiro; se falhar, o modelo local
export PIE_LOCAL_BASE_URL=http://127.0.0.1:8080   # padrão
export PIE_LOCAL_TIMEOUT_SECONDS=300              # padrão
```

O backend `local` fala com qualquer servidor compatível com a API da OpenAI (`/v1/chat/completions`), como o `llama-server` do [llama.cpp](https://github.com/ggml-org/llama.cpp). Usa o mesmo prompt, esquema e conferências do Claude. Só aceita endereços desta máquina e ignora proxies do sistema para eles, então o texto que passa por ele nunca sai do computador. Nenhum modelo foi medido ainda; compare candidatos com `pie evaluate extraction --cases messages --backend local`.

### Cadeias e entradas privadas

Numa cadeia, o próximo backend só roda se o anterior falhar. Terminar com `fake` classifica a falha por palavras-chave na hora; sem o `fake`, a entrada espera na [fila](#fila-de-captura) até a IA voltar.

**Entradas privadas.** Comece o texto com `privado` (os dois-pontos são opcionais; em `privada`, obrigatórios) e ele nunca vai para um backend remoto, nem numa nova tentativa ou num reprocessamento. Se houver um backend local na cadeia, ele cuida; se não, a entrada é classificada por palavras-chave e espera revisão. Entradas privadas também ficam fora do servidor MCP do diário e dos relatórios que ele grava, e os projetos delas não são citados para o modelo.

A auditoria tem uma linha para cada backend que recebeu o texto, inclusive o que falhou antes de outro responder e a simulação (dry run) do reprocessamento. Enquanto a entrada espera na fila, as tentativas que falharam são só contadas ali.

Compare os backends em 32 mensagens inventadas, no estilo de chat:

```bash
pie evaluate extraction --cases messages
pie evaluate extraction --cases messages --backend claude --workers 4   # usa a sua assinatura
```

Medido em 22/12/2026: palavras-chave com F1 de 0,20 nos tipos e 0,00 nas áreas; Haiku (`claude-haiku-5-5`) com 0,93 e 0,89, cerca de 3,6 s por mensagem.

Veja [docs/troubleshooting.md](troubleshooting.md) para health check do Ollama, configuração de retry e mensagens de erro comuns.
