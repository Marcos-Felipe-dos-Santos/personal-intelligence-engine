# Incidente do banco de produção

O banco de produção caiu às 14h por falta de espaço em disco depois que os logs cresceram sem rotação.
Restauramos em 40 minutos. Ação do postmortem: alerta de disco em 80% e rotação diária de logs.
