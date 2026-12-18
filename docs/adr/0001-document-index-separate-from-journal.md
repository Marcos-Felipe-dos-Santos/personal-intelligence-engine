# ADR-0001: Índice de documentos separado do diário

- Status: Proposta
- Data: 2026-12-18

## Contexto
O diário é a fonte de verdade: `raw_entries.content` é imutável e cada entrada passa por extração, validação, nota Markdown e revisão humana (`personal_intelligence_engine/app/main.py:107-293`). Notas do Obsidian e documentos vêm de fontes externas (Syncthing, Karakeep, Paperless), mudam no disco e existem em volume muito maior. Passá-los pela fila de revisão a tornaria inviável.

## Decisão
Criar um pacote novo `personal_intelligence_engine/index/` para documentos: ingestão, chunking, FTS5 e, opcionalmente, vetores. Documentos não passam por extração nem por revisão. `index` não importa `app`, e `app` não importa `index`. Só a CLI e o servidor MCP conhecem os dois.

## Consequências
- O núcleo do diário e seus 405 testes ficam intocados, exceto pelas correções da Fase 0.
- O índice é dado derivado: pode ser apagado e reconstruído das fontes (ver ADR-0006).
- Duas buscas distintas (`search_memory` e `search_docs`). Uma busca unificada fica para quando houver necessidade comprovada.

## Alternativas
- Tratar cada documento como `raw_entry`: viola a imutabilidade (documentos mudam) e inunda a revisão.
- Um módulo só, com flag de tipo: acopla modelos de dados com ciclos de vida diferentes.
