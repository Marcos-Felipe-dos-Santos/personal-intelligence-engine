# ADR-0006: Banco do índice separado e reconstruível

- Status: Proposta
- Data: 2026-12-18

## Contexto
O índice de documentos (chunks, FTS5, vetores) pode chegar a centenas de MB. É dado derivado das fontes. O diário é pequeno e insubstituível. Hoje o backup copia o `pie.db` inteiro pela API de backup do SQLite (`repositories/database.py:135-143`), e toda escrita do diário compete pelo mesmo lock WAL.

## Decisão
- O índice fica em `$PIE_HOME/index.db`, com migrations próprias em `index/migrations/`, executadas pelo mesmo runner (`Database` desacoplado de `Config`).
- O `pie.db` continua com diário, audit e `mcp_access_log`. O audit nunca vai para um banco descartável.
- O backup cobre só o `pie.db`. O `index.db` é reconstruído com `pie ingest`, ou copiado de outra máquina com a mesma versão.

## Consequências
- Backup pequeno, reindexação trivial (apagar o arquivo) e locks independentes entre o indexador e o diário.
- Uma eventual extensão de SQLite (sqlite-vec) só é carregada no `index.db`.
- São dois arquivos e duas séries de migrations. O `pie doctor` passa a mostrar as duas.

## Alternativas
- Tudo no `pie.db`: backup grande, disputa de lock e extensão carregada no diário.
- Vetores num serviço externo (Qdrant): mais um serviço 24/7 sem necessidade no volume previsto.
