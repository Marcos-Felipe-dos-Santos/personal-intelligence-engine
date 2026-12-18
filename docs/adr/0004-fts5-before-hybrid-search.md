# ADR-0004: FTS5 antes da busca híbrida

- Status: Proposta
- Data: 2026-12-18

## Contexto
A busca atual usa `LIKE`, sem índice (`repositories/entries_repository.py:330-385`). O `LIKE` do SQLite só ignora caixa em ASCII: `'AÇÃO' LIKE '%ação%'` retorna 0. Já o FTS5 com `tokenize='unicode61 remove_diacritics 2'` encontra "AÇÃO rápida" ao buscar `acao` (verificado localmente, SQLite 3.50.4). FTS5 não tem dependências e custa pouco em RAM.

## Decisão
- Diário e índice de documentos usam FTS5 (`unicode61 remove_diacritics 2`, ranking `bm25`, `snippet`).
- A query do usuário é sempre sanitizada: termos entre aspas, AND e, se não houver resultado, OR.
- A busca híbrida (FTS5 + vetores, fusão RRF com k=60) só é implementada se o harness de avaliação mostrar ganho ≥ 0,10 em recall@5 ou ≥ 0,08 em MRR sobre o FTS5, com p95 ≤ 1,5 s no servidor.

## Consequências
- A primeira versão roda sem modelo, sem download e com RAM mínima.
- O conjunto de avaliação precisa de perguntas por paráfrase. Sem elas, o FTS5 vence trivialmente e a decisão fica viciada.

## Alternativas
- Híbrido desde o início: custo de RAM, CPU e complexidade sem evidência de necessidade.
- Só `LIKE` com `lower()`: não resolve acentos e não ranqueia.
