# ADR-0002: Sem LLM dentro do PIE

- Status: Substituída pela [ADR-0007](0007-ai-categorization-swappable-backends.md)
- Data: 2026-12-18

## Contexto
O servidor (MacBook Pro 2015, sem GPU) não roda LLM com qualidade e latência aceitáveis. O Claude já acessa o PIE via MCP e pode gerar respostas e fazer extração estruturada. O Ollama já é opcional e vem desligado por padrão (`PIE_EXTRACTOR_BACKEND=fake`, `personal_intelligence_engine/app/config.py:53`). Mesmo assim, o adaptador é sempre importado (`main.py:12`, `cli/commands.py:14`).

## Decisão
- O PIE não chama LLM no fluxo padrão. A CLI usa o extrator heurístico (`adapters/fake_extractor.py`).
- O adaptador Ollama continua no código como opção desligada, com import lazy. Não é removido: tem testes, usa só stdlib e não pesa em dependências.
- Respostas e sínteses são feitas pelo Claude sobre os resultados das ferramentas MCP. Escrita pelo Claude (`add_entry`) só no fim, com confirmação via Elicitation e sempre em `needs_review`.

## Consequências
- Nenhum dado sai do servidor por iniciativa do PIE. Sai apenas o que o Claude pede via MCP, e isso fica registrado em `mcp_access_log`.
- A extração heurística continua fraca (avaliação: média 0,52, 0/9 aprovados), o que é aceitável porque há revisão humana.

## Alternativas
- Remover o Ollama: perde a opção sem ganho real de dependências.
- LLM pequeno local na CPU: lento e de qualidade baixa em pt-BR nesse hardware.
