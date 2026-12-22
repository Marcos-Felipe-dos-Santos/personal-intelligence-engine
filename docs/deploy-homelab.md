# Instalação no homelab (Debian 13)

Guia para rodar o PIE 24/7 num servidor Debian sem GPU (referência: MacBook Pro 2015, i7-4770HQ, 16 GB), com o Claude Desktop e o Claude Code acessando via MCP por SSH. Nenhuma porta de rede é aberta: o cliente inicia o servidor MCP pelo SSH a cada conexão.

Os arquivos citados estão em `deploy/`:

| Arquivo | Para quê |
|---|---|
| `deploy/bin/pie` | CLI com `umask 077` e `PIE_HOME` fixo (também via `ssh host pie ...`) |
| `deploy/bin/pie-mcp-brain`, `deploy/bin/pie-mcp-diary` | Entradas do MCP via SSH, uma por escopo; não escrevem nada no stdout |
| `deploy/bin/pie-ingest-all` | Ingere cada pasta listada em `$PIE_HOME/sources.conf` |
| `deploy/systemd/pie-ingest.{service,timer}` | Ingestão incremental a cada 15 min, com limites de CPU, RAM e I/O |
| `deploy/systemd/pie-backup.{service,timer}` | Backup diário do `pie.db` (mantém 14) e poda do log de acesso (180 dias) |

## 1. Usuário, pastas e código

Há dois jeitos de rodar. O mais simples é **com a sua própria conta**: pule a criação do usuário, troque `pie` pela sua conta nos comandos e em `User=`/`Group=` das units, e o `ssh mac-homelab /opt/pie/bin/pie ...` funciona direto. O mais isolado é uma **conta `pie` dedicada**, mostrada abaixo.

```sh
# --shell /bin/sh: o sshd roda até comandos forçados pelo shell de login, e o
# /usr/sbin/nologin de um usuário --system recusaria o MCP.
sudo adduser --system --group --shell /bin/sh --home /home/pie pie
sudo install -d -o pie -g pie -m 0700 /srv/pie /home/pie/.ssh
sudo install -d -m 0755 /opt/pie /opt/pie/bin
sudo git clone https://github.com/<você>/personal-intelligence-engine /opt/pie/src
sudo chown -R pie:pie /opt/pie
```

Com a conta `pie`, o `/srv/pie` (0700) só é acessível por ela: os comandos manuais abaixo usam `sudo -u pie`.

## 2. Ambiente travado com uv

O Debian 13 traz Python 3.13, o piso do projeto.

O `pip install` no Python do sistema é bloqueado no Debian (PEP 668, "externally managed"). Instale o `uv` com o `pipx` do Debian, global em `/usr/local/bin`:

```sh
sudo apt install pipx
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

## 7. Piloto: medir no servidor

Faça antes de confiar no uso diário. Anote os números no plano (`docs/plans/rag-homelab.md`, seção de orçamento).

| O que | Como medir | Meta |
|---|---|---|
| RAM e tempo da ingestão inicial | `/usr/bin/time -v /opt/pie/bin/pie-ingest-all` → `Maximum resident set size`, `Elapsed` | RSS < 150 MB |
| Ingestão incremental sem mudanças | `/usr/bin/time -v /opt/pie/bin/pie-ingest-all` de novo | segundos |
| Tamanho em disco | `du -h /srv/pie/*.db*` | — |
| Latência da busca | `pie evaluate retrieval perguntas.json` → p95 | ≤ 1,5 s |
| Qualidade da busca | `pie evaluate retrieval perguntas.json` com ~30 perguntas sobre as suas notas | recall@5 ≥ 0,8 |
| Saúde | `pie doctor` | sem `[ERROR]` |
| Acesso do Claude | `pie audit list --since 1` depois de usar o Claude | uma linha por chamada, sem texto da consulta |

O arquivo de perguntas com as suas notas é pessoal: guarde em `/srv/pie/`, nunca no repositório. O formato é o de `tests/fixtures/rag_eval/questions.json`. O resultado das paráfrases decide se vale implementar embeddings (PR 21 do plano).
