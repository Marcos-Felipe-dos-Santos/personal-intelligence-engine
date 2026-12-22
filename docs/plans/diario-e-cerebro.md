# Diário pelo Telegram e segundo cérebro do Claude

Plano aprovado em 2026-12-22. Continua o [plano RAG do homelab](rag-homelab.md), cujos PRs 1 a 20 estão integrados.
Este repositório é público: todos os exemplos daqui são inventados.

## Contexto

O PIE passa a ter dois usos separados:

1. **Diário (do usuário):** mensagens mandadas pelo Telegram, categorizadas por uma IA e guardadas no PIE.
2. **Segundo cérebro (do Claude):** documentos indexados que o Claude consulta sempre e, mais tarde, onde ele guarda o que aprende.

A base já está na `main` (PRs #13 a #34): diário com revisão e auditoria, índice de Markdown/TXT/PDF, busca com citação, servidor MCP, backup e guia do Mac. O que falta:

- **Entrada pelo chat:** não existe.
- **Categorização:** só por palavras-chave; passa em 0 de 9 casos de teste.
- **Separação:** um único servidor MCP expõe diário e documentos juntos.
- **Busca:** uma pergunta inteira ("Qual é a retenção do backup?") volta vazia.

### Decisões
| Tema | Decisão |
|---|---|
| Claude lê o diário? | Só quando o usuário ligar. O segundo cérebro fica sempre conectado. |
| Depois de categorizar | Guarda e avisa, com botões de corrigir e apagar. Só pergunta em caso de dúvida. |
| Categorias | Tipo + área da vida, com **mais de um tipo e mais de uma área** por mensagem. |
| Fontes do cérebro | O que o Claude aprende, arquivos e PDFs do usuário, documentação dos projetos dele. |
| IA | Suportar as duas: Haiku (pelo Claude Code, com a assinatura do usuário) e modelo local. |

### Ordem
- **A separação do MCP vem antes do piloto:** um único servidor já exporia o diário a quem só quer o cérebro.
- **Tipos, áreas e IA vêm antes do bot**, porque os botões e a resposta dependem deles.

## Visão geral

```
Telegram ──► pie-bot: salva na hora ──► fila ──► Haiku ─► local ─► palavras-chave
 (só o dono)      │                               └─ "privado:" pula o Haiku
                  ▼                                        │
               pie.db (diário) ◄── tipos, áreas, projeto, resumo
                  ├──► resposta no chat: "Guardei como…" [Corrigir] [Apagar]
                  └──► MCP "diário" (desligado por padrão)

Syncthing: arquivos + docs dos projetos ──► index.db ──► MCP "cérebro" (sempre ligado)
                               pasta do Claude ──┘  (Bloco B)
```

## Bloco A: até o piloto

PRs empilhados, feitos em sequência. A coluna de estado é atualizada em cada PR.

| # | PR | Tam. | Estado |
|---|---|---|---|
| 1 | `docs: plan the Telegram diary and the second brain` | P | pronto |
| 2 | `fix(search): answer whole-question queries with an any-word fallback` | M | pronto |
| 3 | `fix(index): parse documents outside the write transaction` | P | pronto |
| 4 | `feat(mcp): split the server into brain and diary scopes` | M | pronto |
| 5 | `feat(journal): support multiple types and life areas per entry` | G | pronto |
| 6 | `feat(capture): save first and categorize from a durable queue` | G | pronto |
| 7 | `feat(extraction): add Claude Haiku backend, fallback chain and private entries` | G | pronto |
| 8 | `feat(extraction): add local OpenAI-compatible backend` | M | pronto (medição de modelos pendente) |
| 9 | `feat(bot): capture Telegram messages into the diary` | G | a fazer |
| 10 | `feat(bot): correct, delete and look up entries from the chat` | M | a fazer |
| 11 | `deploy: run the bot on the homelab and index project docs` | M | a fazer |

### PR 1. Documentação
- Novo `docs/plans/diario-e-cerebro.md`. O repositório é público, então só exemplos inventados.
- ADRs novas:
  - 0007: IA categoriza, com backend trocável (substitui a 0002, "sem LLM dentro do PIE").
  - 0008: dois servidores MCP (altera a 0005).
  - 0009: Telegram por long polling. O WhatsApp exige endereço HTTPS público e restringe assistentes de IA.
- `CLAUDE.md` atualizado (ainda diz 440 testes e não cita `index`, `mcp` e `audit`).

### PR 2. Busca com pergunta inteira
- **Documentos:** todas as palavras → qualquer palavra. **Diário:** todas → trecho (como hoje) → qualquer palavra, por último.
- Na etapa "qualquer palavra": sem prefixo na última palavra e sem palavras vazias ("qual", "é", "do"). Medir com e sem esse filtro.
- O resultado informa `match: all | any`, para o Claude saber que é aproximado.
- `pie evaluate retrieval` passa a medir também o campo `question`, que já existe no corpus.
- **Aceite:** recall@5 ≥ 0,8 com a pergunta inteira nas categorias literal e acento (hoje 0,00), sem piorar as consultas curtas.
- **Arquivos:** `storage/fts.py` (`build_fts_query`, `query_terms`, `find_first_match`), `index/search.py`, `index/evaluation.py`, `entries_repository.py::search_entries`.

### PR 3. PDF sem travar o banco
- `index/ingest.py::_store` lê e divide o arquivo antes de abrir a transação, que fica só com a gravação.
- **Teste de base:** outra conexão consegue escrever enquanto um arquivo está sendo lido.

### PR 4. Duas conexões MCP
- `build_server(config, scope)`:
  - **cérebro:** `search_docs`, `get_chunk`;
  - **diário:** `search_memory`, `get_entry`, `list_entries`, `report`.
- `pie-mcp` sem escopo abre só o cérebro (padrão seguro).
- Um wrapper e uma chave SSH com comando forçado para cada um. O guia mostra como ligar e desligar o diário no Claude Desktop e no Code.
- O cérebro continua gravando o `mcp_access_log`, que fica no `pie.db`, mas não registra nenhuma ferramenta do diário.
- **Teste de base:** a lista de ferramentas do cérebro não contém nenhuma do diário.

### PR 5. Vários tipos e várias áreas
- `types` e `areas` (até 3 cada) ficam em `structured_json`. A coluna `entry_type` continua como tipo principal, sempre igual a `types[0]`. Entradas antigas valem como um tipo só, sem reescrita.
- **Migration 008:**
  - tabela `areas` (id curto e estável, nome, descrição, ativa), já com saúde, trabalho, estudos, finanças, pessoas, casa, lazer e projetos;
  - triggers da busca recriados com as áreas, mais backfill;
  - ação de auditoria `area_changed`.
- `pie areas list | add | rename | archive`. Área desconhecida vinda da IA é descartada com aviso.
- `pie add` e `pie review edit` aceitam `--type` e `--area` repetidos; a edição também passa a aceitar tags.
- Filtros, relatórios, nota `.md`, exportação e MCP mostram e filtram por tipos e áreas.
- **Testes de base:**
  - `report tasks` e `report decisions` acham a entrada quando o tipo é secundário (sem isso, sumiria em silêncio);
  - o reprocess preserva áreas, tipos e tags corrigidos pelo usuário;
  - a busca acha pela área.
- **Arquivos:** `domain/schemas.py`, `services/curation.py` (`HUMAN_EDITABLE_FIELDS`, `encode_overrides`, `apply_overrides`), `reprocess_service.py`, `entries_repository.py`, `report_service.py`, `markdown_writer.py`, `mcp_server/tools.py`.

### PR 6. Salvar primeiro, categorizar depois
- Novo `app/services/capture_service.py`, extraído do `add_entry` (`main.py` já tem 1065 linhas). O `pie add` mantém o comportamento.
- **Migration 009:**
  - `captures`: canal, id externo com UNIQUE, tentativas, próxima tentativa, reserva com prazo e dados da resposta;
  - `channel_state`: último contato com o canal.
- Texto original e controle de duplicata são gravados na mesma transação.
- O worker reserva o item, chama a IA fora da transação e grava. Falha temporária espera cada vez mais (1 min até 6 h) sem encher a auditoria.
- `pie queue status` e `pie queue run --once`. `retry` respeita a mesma reserva; `purge` limpa a fila.
- **Testes de base:** a mesma mensagem duas vezes gera uma entrada; queda no meio não perde nem duplica; dois workers não pegam o mesmo item.

### PR 7. Haiku, cadeia e mensagens privadas
- **Primeiro passo:** uma chamada real com texto inventado, para provar que as opções funcionam juntas (até aqui, só conferidas na documentação).
- Adaptador `claude -p --model haiku` com resposta em JSON por esquema, sem ferramentas, sem MCP, sem sessão salva e em pasta vazia. O texto vai por stdin, nunca na linha de comando. O processo filho recebe só as variáveis necessárias, sem o token do Telegram, e tem tempo máximo.
- `PIE_EXTRACTOR_BACKEND` aceita uma cadeia, como `claude,local`. **O padrão do código continua `fake`**: nada sai da máquina sem configuração explícita.
- **`privado:` no começo da mensagem:**
  - fica gravado junto do original e vale também em `retry` e `reprocess`;
  - nunca vai para o Haiku; sem modelo local, usa palavras-chave e fica para revisão;
  - essas entradas não aparecem no MCP do diário nem no `report` pedido por ele.
- Prompt v2: tipos explicados em português, áreas cadastradas, projetos conhecidos, data do dia e regra de não inventar.
- A auditoria registra o modelo que **de fato** respondeu (hoje é fixo pela configuração).
- **"Em dúvida"** = confiança baixa, nenhuma área, tipo inválido ou projeto que ainda não existe. Não depende só da nota que o modelo se dá.
- **Comparação:** ~30 mensagens inventadas no estilo do Telegram. `scoring.py` passa a pontuar tipos e áreas. Comparar palavras-chave × Haiku, o que consome um pouco da assinatura.
- **Aceite:** Haiku com F1 ≥ 0,80 em tipos e em áreas. Abaixo disso, ajustar o prompt e registrar os números.

### PR 8. Modelo local
- Adaptador para `/v1/chat/completions` (llama.cpp; serve também para o Ollama), só em localhost. Reaproveita `_validate_base_url` e as classes de erro do `local_llm_extractor.py`.
- Testes com servidor falso, então não dependem do download.
- **Modelo escolhido por medição** no mesmo conjunto do PR 7, entre 2 ou 3 candidatos de 2 a 4 bilhões de parâmetros. Isso exige baixar o llama.cpp e modelos de ~3 GB, só com autorização do usuário. Sem ela, a sequência continua e a medição fica para depois.

### PR 9. Bot: receber e avisar
- Pacote `telegram_bot/` e comando `pie-bot`, só com biblioteca padrão (`urllib`, como o adaptador do Ollama). Nenhuma porta aberta.
- Recebimento e categorização em threads separadas, cada uma com a sua conexão ao banco. A mensagem só é confirmada ao Telegram **depois** de salva.
- Só aceita o id configurado, em conversa privada, em mensagens **e** em toques de botão. `pie bot whoami` mostra o id na instalação.
- Responde "Salvo" na hora e edita para "Guardei como Ideia, Decisão · Trabalho · projeto X".
- Áudio, foto e mensagem editada: avisa que não guardou ou não alterou, em vez de ignorar em silêncio.
- **Testes de base:** remetente estranho é ignorado; queda entre salvar e confirmar não duplica; o token não aparece em log nem em erro.

### PR 10. Bot: corrigir e consultar
- Botões **Tipo**, **Área**, **Projeto** e **Apagar** (com **Desfazer**). Tipo e área são de marcar vários, com "Pronto" no fim, para gerar uma revisão só.
- Correções usam `edit_review_entry` e contam como decisão humana (`actor="user"`), senão o reprocess as desfaria. Apagar é reversível (`delete_entry` / `restore_entry`).
- `/hoje`, `/buscar <texto>`, `/pendentes`, `/ajuda`. Entradas privadas não aparecem no chat, só a quantidade.

### PR 11. Mac
- `pie-bot.service` e, opcional, `pie-llm.service` (só em 127.0.0.1, descarrega o modelo quando ocioso). A configuração do Claude Code fica dentro de `/srv/pie`, porque as units bloqueiam o resto do disco.
- `pie doctor` mostra tamanho da fila, item mais antigo e último contato com o Telegram. O Telegram descarta mensagens após 24 h, então bot parado em silêncio é perda de dados.
- **Documentação dos projetos:** Syncthing do PC para o Mac com lista do que **pode** ir (`README`, `docs/`, `*.md`), para `.env` e código nunca saírem do PC. O índice passa a ignorar `node_modules`, `venv` e `site-packages`.
- Guia com roteiro de atualização: parar bot → backup → atualizar → migrar → subir.
- Teste de concorrência que ficou pendente: ingestão, MCP, bot e `pie add` ao mesmo tempo.

## Piloto no Mac (1 a 2 semanas de uso)

| Pergunta | Como medir | Decisão |
|---|---|---|
| Perde mensagem? | Conferir um dia de mensagens contra o PIE | Qualquer perda bloqueia o Bloco B |
| A IA acerta? | % de entradas que o usuário não corrigiu | ≥ 80% mantém; abaixo, ajustar prompt ou modelo |
| A busca basta? | 30 perguntas reais do usuário, sem versionar | Embeddings só com ganho ≥ 0,10 em recall@5 ou ≥ 0,08 em MRR, e p95 ≤ 1,5 s |
| gbrain ou PIE? | As mesmas 30 perguntas nos dois | Se o gbrain ganhar por ≥ 0,10 em recall@5, ele vira o cérebro e o PIE fica com o diário |

## Bloco B: depois do piloto

Cada item ganha um plano curto próprio antes do código.

1. **Claude escreve no segundo cérebro** (só se o PIE ganhar do gbrain):
   - pasta própria; o Claude nunca altera os arquivos do usuário;
   - só cria nota nova, com nome gerado pelo PIE. Para corrigir, cria outra que **substitui** a antiga, e a busca rebaixa a substituída;
   - toda escrita é auditada e listável, para o usuário podar.
2. **Embeddings**, se o critério acima for atingido (ADR-0003).
3. **Resumo semanal** no chat, com pendências de revisão.
4. **Áudio e foto**, com transcrição local.

**Fora do plano:** WhatsApp, links pelo Telegram, Karakeep e Paperless. O antigo PR 24 (`add_entry` via MCP) é substituído pelo bot e pelo item 1.

## O que depende do usuário
1. Enviar as branches ao GitHub.
2. Criar o bot no BotFather e pôr o token em `$PIE_HOME/.env`. O token nunca vai para o repositório nem para uma conversa.
3. No servidor, rodar `claude setup-token` (vale 1 ano) e pôr o resultado no mesmo `.env`.
4. Autorizar, ou não, o download do modelo local.
5. Instalar no servidor seguindo o [guia](../deploy-homelab.md) e escrever as 30 perguntas reais.

## Riscos
- **Privacidade:** o diário desligado no MCP não impede que cada mensagem comum passe por Telegram e Anthropic. `privado:` evita a Anthropic, **não o Telegram**. Senhas não devem ir pelo chat.
- **Limite da assinatura:** o Haiku divide o limite com o uso normal do Claude. Se acabar, entra o modelo local ou a fila espera.
- **Texto malicioso encaminhado:** a IA roda sem ferramentas e a resposta é validada; o pior caso é uma categoria errada.
- **Regras de uso da assinatura:** pela leitura de 2026-12-22, uso pessoal no próprio servidor é permitido. Se mudar, troca-se o backend sem mexer no bot.
- **Mac parado por mais de 24 h:** o Telegram descarta as mensagens desse período.

## Verificação
Em cada PR:
1. Teste de base commitado como `xfail(strict=True)`, conferido com `--runxfail` que falha pelo motivo certo; depois a implementação.
2. `ruff check .` e `pytest -q` com e sem os extras, num ambiente separado (`UV_PROJECT_ENVIRONMENT`), sem tocar no `.venv`.
3. `uv build --wheel` + `tests/smoke_installed_wheel.py` nos PRs 4 a 11.
4. CLI num `PIE_HOME` temporário com `PYTHON_DOTENV_DISABLED=1`. Migrations 008 e 009 testadas sobre um banco sintético criado na versão atual.
5. Telegram, Claude e modelo local sempre **falsos** nos testes; o CI não usa rede nem token.

No fim do bloco:
- Fumaça de ponta a ponta com Telegram falso: mensagem → salvo → categorizado → corrigido → reprocess mantém a correção → apagado → desfeito.
- Revisão do `senior-reviewer` com foco em privacidade (token, `privado:`, separação do MCP).

No GitHub: CI 8/8 em cada PR (Ubuntu e Windows, Python 3.13 e 3.14) antes do merge.
