# ADR-0005: MCP via stdio por SSH, só leitura

- Status: Aceita, alterada pela [ADR-0008](0008-separate-mcp-servers-for-brain-and-diary.md) (dois servidores)
- Data: 2026-12-18

## Contexto
Os clientes (Claude Desktop e Code, no PC Windows/WSL e no MacBook M1) precisam consultar o PIE que roda no servidor, sem abrir porta de rede. O SDK atual é `mcp` 2.3.0: `from mcp.server import MCPServer` (o FastMCP foi renomeado) e `run()` usa stdio por padrão. Hoje o PIE não tem servidor MCP nem API.

## Decisão
- Entrypoint `pie-mcp` (com alias `pie mcp serve`), iniciado pelo cliente com `ssh -T -o BatchMode=yes mac-homelab /opt/pie/bin/pie-mcp-wrapper`.
- O wrapper fixa `umask 077` e `PIE_HOME` e roda o venv. No `authorized_keys`, uma chave dedicada com `restrict,command=...`.
- Na v1, as ferramentas só leem os dados do usuário: `search_memory`, `get_entry`, `list_entries`, `search_docs` e `get_chunk`. A exceção é `report`, que grava como a CLI (arquivo `.md`, linha em `reports` e audit), por decisão de 2026-12-18.
- Toda chamada grava metadados em `mcp_access_log` no `pie.db`: ferramenta, parâmetros sem texto livre, HMAC-SHA256 e tamanho da consulta (nunca o texto), IDs devolvidos, caracteres devolvidos, status e duração. Retenção de 180 dias. Política fail-closed: se o audit falhar, nenhum dado é devolvido.
- Leitura por conexão `file:...?mode=ro`, que nunca cria nem altera o banco. Uma conexão rw separada serve só ao audit.
- stdout reservado ao JSON-RPC: logging vai para stderr antes de qualquer import do PIE.
- Erros de domínio viram `ToolError` (`is_error`). Falhas de protocolo ou de inicialização, como migrations pendentes, viram `MCPError`.

## Consequências
- Zero portas abertas. A autenticação é a do SSH.
- Cada sessão do cliente abre um processo (cold start de cerca de 0,5 s, medido no Windows), que vive enquanto a sessão durar.
- Várias sessões são processos concorrentes no mesmo SQLite. Isso exige `BEGIN IMMEDIATE` (Fase 0): em WAL, uma transação deferred promovida a escrita recebe `SQLITE_BUSY` sem esperar o timeout padrão de 5 s do `sqlite3.connect`.
- Escrita (`add_entry`) fica para o PR final, com Elicitation no formato `Resolve`/`Elicit` da spec 2026-07-28.

## Alternativas
- HTTP (streamable) via Tailscale: abre uma porta e exige autenticação própria.
- `ssh host pie <subcomando>` sem MCP: não dá esquemas nem ferramentas ao Claude.
