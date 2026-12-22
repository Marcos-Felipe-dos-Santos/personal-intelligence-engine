# Instalação no homelab (Debian 13)

Guia para rodar o PIE 24/7 num servidor Debian sem GPU (referência: MacBook Pro 2015, i7-4770HQ, 16 GB), com o Claude Desktop e o Claude Code acessando via MCP por SSH. Nenhuma porta de rede é aberta: o cliente inicia o servidor MCP pelo SSH a cada conexão.

Os arquivos citados estão em `deploy/`:

| Arquivo | Para quê |
|---|---|
| `deploy/bin/pie` | CLI com `umask 077` e `PIE_HOME` fixo (também via `ssh host pie ...`) |
| `deploy/bin/pie-mcp-brain`, `deploy/bin/pie-mcp-diary` | Entradas do MCP via SSH, uma por escopo; não escrevem nada no stdout |
| `deploy/bin/pie-ingest-all` | Ingere cada pasta listada em `$PIE_HOME/sources.conf` |
| `deploy/systemd/pie-ingest.{service,timer}` | Ingestão incremental a cada 15 min, com limites de CPU, RAM e I/O |
| `deploy/systemd/pie-bot.service` | Bot do Telegram, sempre ligado |
| `deploy/systemd/pie-llm.service` | Modelo local opcional, só em 127.0.0.1 |
| `deploy/systemd/pie-backup.{service,timer}` | Backup diário do `pie.db` (mantém 14) e poda do log de acesso (180 dias) |

## 1. Usuário, pastas e código

Há dois jeitos de rodar. O mais simples é **com a sua própria conta**: pule a criação do usuário, troque `pie` pela sua conta nos comandos e em `User=`/`Group=` das units, e o `ssh mac-homelab /opt/pie/bin/pie ...` funciona direto. O mais isolado é uma **conta `pie` dedicada**, mostrada abaixo.

```sh
# --shell /bin/sh: o sshd roda até comandos forçados pelo shell de login, e o
# /usr/sbin/nologin de um usuário --system recusaria o MCP.
sudo adduser --system --group --shell /bin/sh --home /home/pie pie
sudo install -d -o pie -g pie -m 0700 /srv/pie /home/pie/.ssh
sudo install -d -m 0755 /opt/pie /opt/pie/bin
sudo apt install git curl gpg time pipx
sudo git clone https://github.com/<você>/personal-intelligence-engine /opt/pie/src
sudo chown -R pie:pie /opt/pie
```

Com a conta `pie`, o `/srv/pie` (0700) só é acessível por ela: os comandos manuais abaixo usam `sudo -u pie`.

## 2. Ambiente travado com uv

O Debian 13 traz Python 3.13, o piso do projeto.

O `pip install` no Python do sistema é bloqueado no Debian (PEP 668, "externally managed"). Instale o `uv` com o `pipx` do Debian, global em `/usr/local/bin`:

```sh
sudo pipx install --global uv
cd /opt/pie/src
sudo -u pie env UV_PROJECT_ENVIRONMENT=/opt/pie/.venv UV_CACHE_DIR=/opt/pie/.cache/uv \
    uv sync --frozen --python /usr/bin/python3 --extra mcp --extra pdf
sudo install -m 0755 deploy/bin/pie deploy/bin/pie-mcp-brain deploy/bin/pie-mcp-diary deploy/bin/pie-ingest-all /opt/pie/bin/
```

`--python /usr/bin/python3` usa o Python do Debian em vez de baixar outro, e `UV_CACHE_DIR` mantém o cache fora do `PIE_HOME`.

`--extra mcp` instala o SDK do MCP (sem ele, a CLI funciona mas `pie-mcp` não) e `--extra pdf` a leitura de PDF. Para atualizar: `git pull` e o mesmo comando (`uv sync --frozen --extra mcp --extra pdf`, com as mesmas variáveis). PDFs digitalizados sem OCR ficam como pulados; o Paperless faz o OCR deles.

Os wrappers aceitam `PIE_HOME` e `PIE_VENV` do ambiente; o padrão é `/srv/pie` e `/opt/pie/.venv`.

## 3. Primeira execução

```sh
sudo -u pie /opt/pie/bin/pie doctor
sudo -u pie /opt/pie/bin/pie add "Primeira entrada no homelab" --project homelab
sudo -u pie chmod -R go-rwx /srv/pie
```

O `pie doctor` deve mostrar `PIE_HOME: /srv/pie`, nenhum caminho `[relative]` e `Document Index: not created yet`.

## 4. Fontes do índice (Syncthing)

Liste as pastas sincronizadas em `/srv/pie/sources.conf`, uma por linha: nome estável e pasta (a pasta pode ter espaços).

```text
# nome      pasta
notas       /srv/sync/notas
documentos  /srv/sync/documentos
```

O usuário `pie` precisa de leitura nessas pastas. Em cada pasta, um `.pieignore` na raiz exclui o que não deve entrar (um padrão por linha; termine com `/` para pastas):

```text
Privado/
*.excalidraw.md
Templates/
```

Temporários e conflitos do Syncthing, `.obsidian/`, `.git` e arquivos ocultos já são ignorados. Teste uma vez à mão:

```sh
sudo -u pie /opt/pie/bin/pie-ingest-all
sudo -u pie /opt/pie/bin/pie index stats
sudo -u pie /opt/pie/bin/pie index search "backup"
```

## 5. Timers

```sh
sudo cp /opt/pie/src/deploy/systemd/pie-*.service /opt/pie/src/deploy/systemd/pie-*.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now pie-ingest.timer pie-backup.timer
systemctl list-timers 'pie-*'
journalctl -u pie-ingest.service -n 50
```

O `pie-ingest.service` roda com `Nice=10`, `IOSchedulingClass=idle`, `CPUQuota=200%` e `MemoryMax=1.5G`, para conviver com os contêineres. As units usam `ProtectHome=read-only`: se as pastas sincronizadas ficarem fora de `/home` e de `/srv/pie`, inclua-as em `ReadOnlyPaths=` ou relaxe `ProtectSystem`.

O backup cobre só o `pie.db`. O `index.db` é derivado: se ele se perder, `pie-ingest-all` o reconstrói a partir das pastas.

## 6. Acesso do Claude via SSH

São duas conexões separadas ([ADR-0008](adr/0008-separate-mcp-servers-for-brain-and-diary.md)): o **segundo cérebro** (documentos), sempre ligado, e o **diário**, só quando você quiser. Cada uma tem a sua chave, e é a chave que decide o que abre.

No PC e no notebook:

```sh
ssh-keygen -t ed25519 -f ~/.ssh/pie_brain -C "pie-brain"
ssh-keygen -t ed25519 -f ~/.ssh/pie_diary -C "pie-diary"
```

No servidor, em `/home/pie/.ssh/authorized_keys` (0600, dono `pie`; ou no da sua conta), prenda cada chave ao seu wrapper:

```text
restrict,command="/opt/pie/bin/pie-mcp-brain" ssh-ed25519 AAAA... pie-brain
restrict,command="/opt/pie/bin/pie-mcp-diary" ssh-ed25519 AAAA... pie-diary
```

No cliente, em `~/.ssh/config`, crie **aliases só para o MCP**. Não mude o `Host mac-homelab` que você já usa: com uma chave restrita nele, todo `ssh mac-homelab` cairia no MCP.

```text
Host pie-brain
    HostName mac-homelab          # o mesmo destino: nome do MagicDNS do Tailscale, ou o IP
    User pie                      # ou a sua conta
    IdentityFile ~/.ssh/pie_brain
    IdentitiesOnly yes

Host pie-diary
    HostName mac-homelab
    User pie
    IdentityFile ~/.ssh/pie_diary
    IdentitiesOnly yes
```

**Claude Code.** O segundo cérebro vale em todos os projetos:

```sh
claude mcp add --scope user pie-brain -- ssh -T -o BatchMode=yes pie-brain
```

O diário fica numa pasta só dele. No escopo `local`, o servidor só carrega quando você abre o Claude Code ali:

```sh
mkdir -p ~/pie-diario && cd ~/pie-diario
claude mcp add --scope local pie-diary -- ssh -T -o BatchMode=yes pie-diary
```

Dá também para desligar um servidor no painel `/mcp`; essa escolha vale por projeto.

**Claude Desktop** (`claude_desktop_config.json`): deixe só o segundo cérebro. Para usar o diário, acrescente uma entrada `pie-diary` igual, com o outro alias, reinicie o aplicativo e remova-a depois.

```json
{ "mcpServers": { "pie-brain": {
    "command": "ssh",
    "args": ["-T", "-o", "BatchMode=yes", "pie-brain"]
} } }
```

**O stdout é do protocolo.** Qualquer texto que o shell do servidor imprima ao conectar corrompe o MCP. A conta `pie` usa `/bin/sh`, que não lê `.bashrc`; se usar a sua conta com bash, ponha no topo do `~/.bashrc`:

```sh
[[ $- != *i* ]] && return
```

Teste do cliente, sem o Claude:

```sh
ssh -T -o BatchMode=yes pie-brain < /dev/null; echo "exit=$?"
```

Não deve aparecer nenhum texto no stdout. Erros de inicialização (por exemplo `pie.db not found`) vão para o stderr.

Pelo SSH comum (a sua chave de sempre, sem restrição), o wrapper `/opt/pie/bin/pie` garante `PIE_HOME` e `umask` mesmo sem `.bashrc`. Com a sua própria conta:

```sh
ssh mac-homelab /opt/pie/bin/pie add "Ideia para o homelab" --project homelab
```

Com a conta `pie` dedicada (o `/srv/pie` é dela), passe pelo `sudo`:

```sh
ssh -t mac-homelab sudo -u pie /opt/pie/bin/pie add "Ideia para o homelab" --project homelab
```

## 7. Diário pelo Telegram

**1. Crie o bot.** No Telegram, fale com o [@BotFather](https://t.me/BotFather), mande `/newbot` e copie o token. Trate-o como senha.

**2. Instale o Claude Code** pelo repositório oficial, que não se atualiza sozinho ([documentação](https://code.claude.com/docs/en/setup)):

```sh
sudo install -d -m 0755 /etc/apt/keyrings
sudo curl -fsSL https://downloads.claude.ai/keys/claude-code.asc -o /etc/apt/keyrings/claude-code.asc
gpg --show-keys /etc/apt/keyrings/claude-code.asc     # confira a impressão digital com a da documentação
echo "deb [signed-by=/etc/apt/keyrings/claude-code.asc] https://downloads.claude.ai/claude-code/apt/stable stable main" \
    | sudo tee /etc/apt/sources.list.d/claude-code.list
sudo apt update && sudo apt install claude-code
```

**3. Gere o token da sua assinatura** com `claude setup-token`, em qualquer computador com navegador. Ele vale um ano; anote a data para renovar.

**4. Preencha `/srv/pie/.env`**, só no servidor:

```sh
sudo -u pie install -m 0600 /dev/null /srv/pie/.env      # só na primeira vez: isto esvazia o arquivo
sudo -u pie install -d -m 0700 /srv/pie/claude-home
sudo -u pie nano /srv/pie/.env
```

```text
PIE_EXTRACTOR_BACKEND=claude
CLAUDE_CODE_OAUTH_TOKEN=...
PIE_TELEGRAM_BOT_TOKEN=...
PIE_TELEGRAM_ALLOWED_USER_ID=
```

**5. Descubra o seu id.** Mande qualquer mensagem ao bot, rode o comando e ponha o número em `PIE_TELEGRAM_ALLOWED_USER_ID`:

```sh
sudo -u pie /opt/pie/bin/pie bot whoami
sudo -u pie /opt/pie/bin/pie bot check
sudo -u pie /opt/pie/bin/pie doctor --deep      # faz uma chamada real ao Haiku, com um texto de teste
```

**6. Ligue o bot:**

```sh
sudo cp /opt/pie/src/deploy/systemd/pie-bot.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now pie-bot.service
journalctl -u pie-bot.service -n 20
```

O log não mostra o texto das mensagens. O `pie doctor` mostra a fila e o último contato com o Telegram, e sai com erro depois de 12 horas de silêncio: o Telegram descarta o que espera mais de 24 horas. Não rode o bot em duas máquinas com o mesmo token.

**Modelo local (opcional).** Baixe o `llama-server` das [versões do llama.cpp](https://github.com/ggml-org/llama.cpp/releases) para `/opt/pie/llama/` e um modelo GGUF para `/opt/pie/models/model.gguf`; copie e ligue a `pie-llm.service`, e use `PIE_EXTRACTOR_BACKEND=claude,local`. Ela só atende a própria máquina, não tem acesso à rede e libera a memória após 5 minutos parada. Sem ela, mensagens com `privado:` são classificadas por palavras-chave e esperam a sua revisão.

## 8. Documentação dos seus projetos no segundo cérebro

O Syncthing leva só a documentação do PC para o servidor; código e `.env` nem saem de lá. As quatro primeiras linhas excluem as notas e os relatórios do próprio PIE, se você já o usou dentro da pasta dos projetos.

1. No PC, crie um `.stignore` na raiz da pasta dos projetos. Vale o primeiro padrão que casar, e o próprio `.stignore` não é sincronizado, então faça isto **antes** de compartilhar a pasta:

    ```text
    notes
    reports
    exports
    backups
    .git
    .env*
    node_modules
    site-packages
    venv
    .venv
    !*.md
    *
    ```

2. Compartilhe a pasta com o servidor: **Send Only** no PC, **Receive Only** no servidor.
3. Confira no servidor que os arquivos `.md` das subpastas chegaram e que nada além deles veio. O segundo comando não deve mostrar nada:

    ```sh
    find /srv/sync/projetos -name '*.md' -not -path '*/.st*' | head
    find /srv/sync/projetos -type f -not -name '*.md' -not -path '*/.st*'
    ```

4. Acrescente `projetos    /srv/sync/projetos` ao `sources.conf`.

O `pie index ingest` recusa as pastas de notas, relatórios, exportações e backups do PIE: o segundo cérebro fica sempre aberto ao Claude, e o diário não pode entrar nele. Uma cópia dessas notas em outra pasta também é reconhecida e pulada. Para tirar uma fonte do índice, use `pie index remove <nome>`.

## 9. Atualizar

```sh
sudo systemctl stop pie-bot.service pie-ingest.timer pie-backup.timer
sudo -u pie /opt/pie/bin/pie backup create --keep 14
cd /opt/pie/src && sudo -u pie git pull --ff-only
sudo -u pie env UV_PROJECT_ENVIRONMENT=/opt/pie/.venv UV_CACHE_DIR=/opt/pie/.cache/uv \
    uv sync --frozen --python /usr/bin/python3 --extra mcp --extra pdf
sudo -u pie /opt/pie/bin/pie queue status        # aplica as migrations
sudo -u pie /opt/pie/bin/pie doctor
sudo systemctl start pie-bot.service pie-ingest.timer pie-backup.timer
```

Mensagens mandadas durante a atualização esperam no Telegram. Se arquivos de `deploy/` mudaram, copie-os de novo antes de religar. Conexões MCP abertas precisam ser reiniciadas no Claude. Para voltar atrás, restaure o backup junto com a versão anterior do código: uma versão antiga não conhece as migrations novas.

## 10. Piloto: medir no servidor

Faça antes de confiar no uso diário. Os critérios de decisão estão no [plano](plans/diario-e-cerebro.md#piloto-no-mac-1-a-2-semanas-de-uso).

| O que | Como medir | Meta |
|---|---|---|
| RAM e tempo da ingestão inicial | `sudo -u pie /usr/bin/time -v /opt/pie/bin/pie-ingest-all` → `Maximum resident set size`, `Elapsed` | RSS < 150 MB |
| Ingestão incremental sem mudanças | `sudo -u pie /usr/bin/time -v /opt/pie/bin/pie-ingest-all` de novo | segundos |
| Tamanho em disco | `du -h /srv/pie/*.db*` | — |
| Latência da busca | `pie evaluate retrieval perguntas.json` → p95 | ≤ 1,5 s |
| Qualidade da busca | `pie evaluate retrieval perguntas.json` com ~30 perguntas sobre as suas notas | recall@5 ≥ 0,8 |
| Saúde | `pie doctor` | sem `[ERROR]` |
| Mensagens perdidas | compare um dia de conversa com `pie entries list` | nenhuma |
| Acertos da IA | parte das entradas que você não precisou corrigir | ≥ 80% |
| Acesso do Claude | `pie audit list --since 1` depois de usar o Claude | uma linha por chamada, sem texto da consulta |

O arquivo de perguntas com as suas notas é pessoal: guarde em `/srv/pie/`, nunca no repositório. O formato é o de `tests/fixtures/rag_eval/questions.json`. O resultado das paráfrases decide se vale implementar embeddings (PR 21 do plano).
