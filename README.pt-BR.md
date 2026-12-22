<p align="center"><img src="docs/assets/banner.pt-BR.svg" alt="PIE: uma mensagem de chat vira uma ficha organizada do diário" width="100%"></p>

<p align="center">
  <a href="https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/actions/workflows/ci.yml"><img src="https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
  <img src="https://img.shields.io/badge/Python-3.13%20%7C%203.14-3776AB?logo=python&logoColor=white" alt="Python 3.13 e 3.14">
  <img src="https://img.shields.io/badge/SQLite-FTS5-003B57?logo=sqlite&logoColor=white" alt="SQLite com FTS5">
  <img src="https://img.shields.io/badge/MCP-stdio-5A45FF" alt="MCP via stdio">
  <a href="LICENSE"><img src="https://img.shields.io/badge/licen%C3%A7a-MIT-2ea44f" alt="Licença MIT"></a>
</p>

<p align="center">
  <b>Português</b> · <a href="README.md">English</a><br>
  <a href="#o-que-ele-faz">Funções</a> · <a href="#como-funciona">Como funciona</a> · <a href="#instalação">Instalação</a> · <a href="#como-usar">Como usar</a> · <a href="#privacidade">Privacidade</a> · <a href="#engenharia">Engenharia</a>
</p>

O **PIE** guarda o que você pensa e o que você lê, em dois espaços separados:

- **Diário.** Você manda uma mensagem pelo Telegram ou digita no terminal. Uma IA sugere tipo, área da vida e projeto, e você corrige com um toque.
- **Segundo cérebro.** Suas notas e documentos viram um índice que o Claude consulta, citando o arquivo e o trecho de onde tirou cada resposta.

Tudo fica em SQLite, no seu computador ou servidor. O texto que você escreveu nunca é alterado, e toda mudança deixa rastro.

> [!NOTE]
> Projeto pessoal em fase alpha. Funciona de ponta a ponta nos testes, mas ainda não passou pelo piloto num servidor real. Veja [o estado atual](#estado-atual).

## O que ele faz

<table>
<tr>
<td width="46%"><img src="docs/assets/telegram-bot.svg" alt="Conversa ilustrativa: o bot arquiva uma mensagem como decisão e tarefa, oferece botões para corrigir, e trata outra como privada" width="100%"></td>
<td valign="top">

### Diário pelo Telegram

- Salva a mensagem **antes** de chamar a IA. Se ela cair, a mensagem espera na fila.
- Classifica com até três tipos e três áreas da vida.
- Tem botões para corrigir tipo, área e projeto, ou apagar e desfazer.
- Só pergunta quando está em dúvida.
- Responde a uma única pessoa e não abre nenhuma porta.
- `privado:` no começo mantém o texto longe da IA na nuvem.
- `/hoje`, `/buscar` e `/pendentes` consultam o diário no próprio chat.

<sub>Imagem ilustrativa, com os textos reais do bot.</sub>

</td>
</tr>
</table>

| | Função | O que você ganha |
|---|---|---|
| ✍️ | **Captura** | Pelo Telegram ou por `pie add`, com projeto, tipos, áreas e tags opcionais |
| 🧠 | **Categorização** | Palavras-chave (padrão, sem IA), Claude Haiku ou modelo local, sozinhos ou em cadeia |
| ✅ | **Revisão humana** | Aprovar, rejeitar e editar, com histórico. Reprocessar nunca desfaz uma correção sua |
| 🔎 | **Busca** | Ignora acento e maiúscula e aceita perguntas inteiras, no diário e nos documentos |
| 📚 | **Índice de documentos** | Markdown, TXT e PDF. Percebe arquivo mudado, movido, apagado ou repetido |
| 🤖 | **Claude via MCP** | Uma conexão para o segundo cérebro e outra, opcional, para o diário |
| 📊 | **Relatórios** | Do dia, da semana, por projeto, de decisões e de tarefas |
| 🗂️ | **Notas em Markdown** | Cada entrada vira um arquivo legível em qualquer editor |
| 🛡️ | **Auditoria** | Registro de cada mudança e de cada consulta do Claude, sem o texto da consulta |
| 💾 | **Operação** | Backup com retenção, exportação, lixeira, diagnóstico e serviços para rodar 24/7 |

## Como funciona

```mermaid
flowchart LR
    voce(["Você"]) -->|Telegram| bot["pie-bot"]
    voce -->|terminal| cli["pie add"]
    bot --> fila["Fila durável"]
    fila --> ia{"Categorização<br/>Haiku · local · palavras-chave"}
    cli --> ia
    ia --> diario[("pie.db<br/>diário")]
    diario --> notas["Notas .md<br/>e relatórios"]

    docs["Notas, PDFs e<br/>docs de projetos"] -->|pie index ingest| indice[("index.db<br/>documentos")]

    indice -->|MCP brain, sempre ligado| claude(["Claude"])
    diario -.->|MCP diary, só quando você ligar| claude
```

Quatro decisões sustentam o desenho:

1. **O original é imutável.** A IA sugere uma classificação ao lado do texto e nunca o reescreve.
2. **O SQLite é a fonte de verdade.** As notas em Markdown são cópias para leitura, e o `index.db` pode ser apagado e refeito.
3. **Diário e documentos não se misturam.** São bancos, conexões e chaves diferentes. Quem abre o segundo cérebro não alcança o diário.
4. **Na dúvida, uma pessoa decide.** Confiança baixa, área ausente ou projeto desconhecido mandam a entrada para revisão.

O raciocínio por trás de cada escolha está nas [ADRs](docs/adr/).

## Instalação

**Você precisa de** Git, Python 3.13 ou 3.14 e [`uv`](https://docs.astral.sh/uv/getting-started/installation/). O bot e o Claude são opcionais.

### 1. Baixe e instale

```bash
git clone https://github.com/Marcos-Felipe-dos-Santos/personal-intelligence-engine.git
cd personal-intelligence-engine
uv sync --frozen --extra mcp --extra pdf
```

O extra `mcp` liga o PIE ao Claude, e o `pdf` lê PDFs. Sem eles, o resto funciona igual.

### 2. Ative o ambiente e escolha onde guardar os dados

<table>
<tr><th>Linux e macOS</th><th>Windows (PowerShell)</th></tr>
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

Esses comandos valem só para o terminal aberto. Deixe o `PIE_HOME` fixo no perfil do seu shell: sem ele, os dados ficam na pasta em que você estiver.

### 3. Faça o primeiro registro

```bash
pie add "Decidi usar SQLite no diário" --project PIE --area projetos --type decision
pie doctor
```

O `pie doctor` mostra os caminhos, o estado dos bancos e o que falta configurar.

<details>
<summary><b>Ligar o bot do Telegram</b></summary>

<br>

1. No Telegram, fale com o [@BotFather](https://t.me/BotFather), mande `/newbot` e copie o token. Trate-o como senha.
2. Crie o arquivo `.env` dentro do `PIE_HOME`:

   ```text
   PIE_TELEGRAM_BOT_TOKEN=...
   PIE_TELEGRAM_ALLOWED_USER_ID=
   PIE_EXTRACTOR_BACKEND=fake
   ```

3. Mande uma mensagem ao bot, rode `pie bot whoami` e ponha o número em `PIE_TELEGRAM_ALLOWED_USER_ID`.
4. Confira com `pie bot check` e ligue com `pie-bot`.

</details>

<details>
<summary><b>Escolher a IA que categoriza</b></summary>

<br>

| `PIE_EXTRACTOR_BACKEND` | Quem categoriza | O texto sai da máquina? |
|---|---|---|
| `fake` (padrão) | Palavras-chave, sem IA | Não |
| `claude` | Claude Haiku, pelo Claude Code e com a sua assinatura | Sim, para a Anthropic |
| `local` | Modelo no seu computador, via `llama-server` ou compatível | Não |
| `claude,local` | Claude; se falhar, o modelo local | Sim, menos as entradas privadas |

Para usar o Haiku, instale o [Claude Code](https://code.claude.com/docs/en/setup) e entre na sua conta. O `pie doctor --deep` faz uma chamada real de teste. O Ollama também é aceito, com `ollama`. Os detalhes estão na [referência de comandos](docs/cli-reference.pt-BR.md#claude-haiku-com-a-sua-assinatura-opcional).

</details>

<details>
<summary><b>Conectar o Claude</b></summary>

<br>

No Claude Code, com o PIE no mesmo computador (Linux ou macOS):

```bash
claude mcp add pie-brain --scope user -e PIE_HOME="$PIE_HOME" -- "$PWD/.venv/bin/pie-mcp"
```

No Windows, troque o caminho por `.venv\Scripts\pie-mcp.exe`. Esse é o segundo cérebro. O diário é outra conexão, com `--scope diary` no fim do comando, e o melhor é ligá-la só quando precisar.

Com o PIE num servidor, o Claude o inicia por SSH, sem porta extra. O [guia do servidor](docs/deploy-homelab.md) mostra as chaves e a configuração do Claude Desktop.

</details>

<details>
<summary><b>Rodar 24/7 num servidor</b></summary>

<br>

O [guia de instalação no homelab](docs/deploy-homelab.md) cobre um Debian 13 do zero: usuário próprio, serviços do systemd para o bot, a indexação e os backups, chaves SSH restritas, atualização e medição.

</details>

## Como usar

### Registrar e revisar

```bash
pie add "Trocar o roteador, falta comprar" --type decision --type candidate_task --area casa
pie review list
pie review edit <id> --summary "Trocar o roteador" --area casa
pie review approve <id>
```

### Encontrar

```bash
pie search "roteador" --area casa
pie entries list --type decision
pie report weekly --date 2026-12-22
pie report tasks
```

### Consultar documentos

```bash
pie index ingest ~/Documentos/notas --source notas
pie index search "Qual é a retenção do backup?"
```

```text
Document results (1):
No result has every word of the query; showing the ones with some of them.

notas:backup.md  (chunk 1, chars 22-66)
   title:   Backup do servidor
   section: Backup do servidor
   snippet: O restic guarda 7 dias, 4 semanas e 6 meses.
```

Com o Claude conectado, basta perguntar: *"O que as minhas notas dizem sobre a retenção do backup?"*

### Todos os comandos

| Comando | Para quê |
|---|---|
| `pie add` | Registrar uma entrada |
| `pie review` | `list`, `show`, `approve`, `reject`, `edit`, `history` |
| `pie entries` | `list`, `show`, `delete`, `restore`, `purge`, `failed`, `retry`, `reprocess`, `rebuild-note`, `rebuild-search-index` |
| `pie search` | Buscar no diário |
| `pie areas` | `list`, `add`, `rename`, `archive` |
| `pie report` | `daily`, `weekly`, `project`, `decisions`, `tasks` |
| `pie index` | `ingest`, `search`, `stats`, `remove`, `rebuild-search-index` |
| `pie bot` | `whoami`, `check`, `run` (o mesmo que `pie-bot`) |
| `pie queue` | `status`, `run` |
| `pie mcp` | `serve` (o mesmo que `pie-mcp`) |
| `pie audit` | `list`, `prune` |
| `pie backup` | `create`, `prune` |
| `pie export` | `json`, `markdown` |
| `pie evaluate` | `extraction`, `retrieval` |
| `pie doctor` | Diagnóstico |

Cada um aceita `--help`. A [referência completa](docs/cli-reference.pt-BR.md) tem exemplos e todas as opções.

## Privacidade

Por padrão, nada sai da sua máquina. Cada recurso conectado muda isso de um jeito:

| Se você ligar | O que sai | Para onde |
|---|---|---|
| Bot do Telegram | Todas as mensagens, inclusive as privadas | Telegram |
| Categorização pelo Claude | As entradas que não são privadas | Anthropic |
| MCP do segundo cérebro | Os trechos de documentos que o Claude consultar | Anthropic |
| MCP do diário | As entradas não privadas que o Claude consultar | Anthropic |

Os arquivos usam permissão só do dono no Linux e no macOS, mas **não são criptografados pelo PIE**: use um disco criptografado. Não mande senhas pelo chat. O detalhamento está em [privacidade](docs/privacy.md).

## Engenharia

| Medição | Resultado |
|---|---|
| Testes automatizados | 676, em Ubuntu e Windows, com Python 3.13 e 3.14 |
| Categorização pelo Haiku | F1 de 0,93 nos tipos e 0,89 nas áreas (palavras-chave: 0,20 e 0,00) |
| Busca com perguntas inteiras | recall@5 de 1,00 nas literais e nas sem acento, e de 0,70 nas paráfrases |

<sub>Medido em 22/12/2026 com dados inventados: 32 mensagens para a categorização e 40 notas com 30 perguntas para a busca. O resultado com dados reais pode ser diferente.</sub>

**Stack:** Python, Click, Pydantic, SQLite (WAL e FTS5), SDK MCP, pypdf, pytest, Ruff, uv, GitHub Actions e systemd. O bot usa só a biblioteca padrão.

**Alguns problemas resolvidos aqui:**

- **Nenhuma mensagem perdida ou repetida:** o texto, o id e a fila são gravados numa só transação, e o Telegram só recebe a confirmação depois.
- **IA lenta sem travar o banco:** a chamada roda fora da transação. Se você corrigir a entrada nesse meio-tempo, a sua versão vence.
- **Citação verificável:** cada trecho guarda a posição exata no texto extraído do documento.
- **Log que não vaza:** as consultas do Claude são registradas por HMAC. Se o registro falhar, a resposta não sai.

**Processo:** cada mudança é um PR que começa por um teste que falha e termina com a correção. O desenvolvimento usa o Claude Code, com um agente revisor somente leitura; as decisões do projeto são do autor.

```bash
uv sync --frozen --extra dev --extra mcp --extra pdf
uv run --frozen pytest -q
uv run --frozen ruff check .
```

## Estado atual

- [x] Diário com revisão, busca, relatórios e auditoria
- [x] Índice de Markdown, TXT e PDF, com citação do trecho
- [x] Conexões MCP separadas para o segundo cérebro e o diário
- [x] Bot do Telegram com fila e correção pelo chat
- [ ] Piloto num servidor Debian, com Telegram e dados reais
- [ ] Medição de modelos locais
- [ ] Claude guardando o que aprende no segundo cérebro
- [ ] Busca por significado, se o piloto mostrar que faz falta

**Limites de hoje:** o bot só entende texto e só fala português, a busca compara palavras e não significados, e PDFs digitalizados precisam de OCR antes. O [plano](docs/plans/diario-e-cerebro.md) explica os próximos passos.

## Documentação

| Para usar | Para entender |
|---|---|
| [Referência de comandos](docs/cli-reference.pt-BR.md) | [Decisões de arquitetura](docs/adr/) |
| [Instalação no servidor](docs/deploy-homelab.md) | [Arquitetura](docs/architecture.md) e [modelo de dados](docs/data_model.md) |
| [Solução de problemas](docs/troubleshooting.md) | [Plano do diário e do segundo cérebro](docs/plans/diario-e-cerebro.md) |
| [Privacidade](docs/privacy.md) | [Plano do RAG local](docs/plans/rag-homelab.md) |

---

<p align="center">Feito por <a href="https://github.com/Marcos-Felipe-dos-Santos"><b>Marcos Felipe dos Santos</b></a> · Licença <a href="LICENSE">MIT</a></p>
