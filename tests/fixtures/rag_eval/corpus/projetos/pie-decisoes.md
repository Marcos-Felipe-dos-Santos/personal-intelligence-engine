# PIE — decisões

## Banco de dados

Decisão: usar SQLite como fonte de verdade, com WAL e migrations versionadas.

## Busca

A busca usa FTS5 com remoção de acentos; embeddings só entram se a avaliação mostrar ganho.

## Nuvem

Nada depende de nuvem: o PIE roda local e o Claude acessa por MCP.
