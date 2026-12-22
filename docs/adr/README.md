# Architecture Decision Records

Registro curto das decisões estruturais do PIE. Formato: Contexto → Decisão → Consequências → Alternativas.
Status possíveis: Proposta, Aceita, Substituída.

| ADR | Título | Status |
|---|---|---|
| [0001](0001-document-index-separate-from-journal.md) | Índice de documentos separado do diário | Proposta |
| [0002](0002-no-llm-inside-pie.md) | Sem LLM dentro do PIE | Substituída pela 0007 |
| [0003](0003-local-cpu-embeddings-fastembed-e5-small.md) | Embeddings locais em CPU com FastEmbed e multilingual-e5-small | Proposta |
| [0004](0004-fts5-before-hybrid-search.md) | FTS5 antes da busca híbrida | Proposta |
| [0005](0005-mcp-stdio-over-ssh-read-only.md) | MCP via stdio por SSH, só leitura | Aceita, alterada pela 0008 |
| [0006](0006-separate-rebuildable-index-database.md) | Banco do índice separado e reconstruível | Proposta |
| [0007](0007-ai-categorization-swappable-backends.md) | IA categoriza o diário, com backend trocável | Aceita |
| [0008](0008-separate-mcp-servers-for-brain-and-diary.md) | Servidores MCP separados para o segundo cérebro e o diário | Aceita |
| [0009](0009-telegram-long-polling-capture.md) | Captura do diário pelo Telegram, com long polling | Aceita |

Planos: [RAG do homelab](../plans/rag-homelab.md) e [diário pelo Telegram e segundo cérebro](../plans/diario-e-cerebro.md).
