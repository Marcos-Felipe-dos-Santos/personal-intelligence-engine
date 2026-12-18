# Notas sobre SQLite

No modo WAL os leitores não bloqueiam o escritor.
O checkpoint copia o WAL de volta para o banco; VACUUM reconstrói o arquivo e recupera espaço.
BEGIN IMMEDIATE pega o lock de escrita logo no começo da transação.
