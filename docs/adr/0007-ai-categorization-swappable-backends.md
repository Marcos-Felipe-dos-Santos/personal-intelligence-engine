# ADR-0007: IA categoriza o diário, com backend trocável

- Status: Aceita
- Data: 2026-12-22
- Substitui: [ADR-0002](0002-no-llm-inside-pie.md)

## Contexto
O diário passa a receber mensagens curtas pelo chat, e a IA precisa definir tipos, áreas, projeto, tags e resumo. O extrator por palavras-chave passa em 0 dos 9 casos de avaliação (média 0,52). A ADR-0002 deixava o LLM fora do PIE porque o servidor não roda um modelo grande; aqui a tarefa é pequena, e o usuário pediu suporte a Haiku e a um modelo local.

## Decisão
- O contrato `Extractor` continua sendo a fronteira. Backends: `fake` (palavras-chave), `claude` (Haiku via `claude -p`, com a assinatura do usuário) e `local` (servidor compatível com a API da OpenAI, só em localhost). O `ollama` antigo permanece.
- `PIE_EXTRACTOR_BACKEND` aceita uma cadeia (`claude,local`). O padrão do código continua `fake`: nada sai da máquina sem configuração explícita.
- O texto original é salvo **antes** de qualquer IA. Se todos os backends falharem, a entrada espera na fila.
- Entradas marcadas com `privado:` nunca vão para um backend remoto, nem em `retry` ou `reprocess`. Sem backend local, usam palavras-chave e ficam em revisão.
- O modelo roda sem ferramentas e a saída é validada por esquema. A auditoria registra o backend que de fato respondeu.
- Respostas e sínteses continuam fora do PIE: quem responde é o Claude, via MCP.

## Consequências
- Com o backend `claude`, cada mensagem comum passa pelos servidores da Anthropic e consome o limite da assinatura.
- A categoria pode chegar depois da captura; o diário precisa mostrar o que está pendente.
- Trocar de modelo não afeta o bot nem o banco. A escolha se apoia em `pie evaluate extraction`.

## Alternativas
- Só modelo local: mais privado, porém mais lento e com mais erros esperados no hardware do servidor.
- API paga da Anthropic: evita depender da assinatura, mas cria custo e outra credencial.
- Uma sessão do Claude Code lendo o chat: perde mensagens quando a sessão não está aberta.
