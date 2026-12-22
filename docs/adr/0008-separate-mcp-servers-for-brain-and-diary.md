# ADR-0008: Servidores MCP separados para o segundo cérebro e o diário

- Status: Aceita
- Data: 2026-12-22
- Altera: [ADR-0005](0005-mcp-stdio-over-ssh-read-only.md)

## Contexto
A ADR-0005 criou um servidor único com seis ferramentas. Quem conecta o PIE para consultar documentos expõe também o diário em qualquer conversa. O usuário quer o segundo cérebro sempre ligado e o diário só quando pedir.

## Decisão
- `build_server` recebe um escopo:
  - `brain`: `search_docs` e `get_chunk`;
  - `diary`: `search_memory`, `get_entry`, `list_entries` e `report`.
- Sem escopo explícito, abre só o `brain`.
- Cada escopo tem o seu wrapper e a sua chave SSH com comando forçado. Uma chave do cérebro não consegue abrir o diário.
- Os dois gravam no mesmo `mcp_access_log`, que fica no `pie.db`. O servidor do cérebro abre esse banco só para o log e não registra nenhuma ferramenta do diário.
- As demais decisões da ADR-0005 continuam: stdio por SSH, nenhuma porta aberta, HMAC da consulta e fail-closed.

## Consequências
- O cliente configura duas conexões; a do diário fica desligada por padrão.
- Quem já usava `pie-mcp` com as seis ferramentas precisa configurar a segunda conexão.

## Alternativas
- Um servidor só, confiando em instruções para não abrir o diário: não é uma barreira.
- Dois bancos de log: mais isolamento, mas a auditoria ficaria espalhada.
