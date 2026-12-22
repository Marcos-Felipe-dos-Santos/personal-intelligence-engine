# ADR-0009: Captura do diário pelo Telegram, com long polling

- Status: Aceita
- Data: 2026-12-22

## Contexto
O usuário quer mandar mensagens por um chat e deixar o PIE guardar. O servidor não abre portas para a internet.

## Decisão
- Um bot do Telegram consulta a API com `getUpdates` (long polling). Só há conexões de saída.
- O bot aceita apenas o id configurado, em conversa privada, tanto em mensagens quanto em toques de botão.
- Cada mensagem é salva e deduplicada antes de ser confirmada ao Telegram.
- Token e id ficam em `$PIE_HOME/.env`. O token faz parte da URL da API, então nenhum erro ou log pode conter a URL.
- Só biblioteca padrão, sem dependência nova.

## Consequências
- As mensagens passam pelos servidores do Telegram, inclusive as marcadas com `privado:`. Conversas com bots não têm criptografia de ponta a ponta.
- O Telegram guarda mensagens não lidas por até 24 horas. Um bot parado por mais tempo perde mensagens, então `pie doctor` mostra o último contato.
- O canal é uma camada separada: outro chat pode ser acrescentado sem mudar a fila.

## Alternativas
- WhatsApp Cloud API: exige um endereço HTTPS público para receber mensagens, e os termos restringem assistentes de IA de uso geral.
- Bibliotecas não oficiais de WhatsApp: risco de bloqueio da conta.
- Webhook do Telegram: também exige endereço público.
