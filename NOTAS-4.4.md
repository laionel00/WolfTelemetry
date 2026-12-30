# Wolf Telemetry 4.4

Versão de testes para Le Mans Ultimate no Windows x64. Requer Microsoft Edge WebView2.

## Downloads

- [Instalador para Windows](https://github.com/laionel00/WolfTelemetry/releases/download/v4.4.0/WolfTelemetry-Setup-4.4.exe)
- [ZIP portátil](https://github.com/laionel00/WolfTelemetry/releases/download/v4.4.0/WolfTelemetry-Portable-4.4.zip)

Feche o Wolf antes de atualizar. Para usar a versão portátil, extraia o ZIP em uma pasta com permissão de escrita e abra `WolfTelemetry.exe`. Uma pasta nova começa sem histórico. Para manter as sessões, preserve a pasta `data` da instalação anterior.

## Diagnóstico de pausas durante a corrida

- Os overlays e o gravador registram atrasos de pelo menos 50 ms além do intervalo esperado. O resumo identifica a etapa mais lenta e o horário do pico sem escrever no disco a cada quadro.
- A cada 30 segundos, o Wolf registra CPU, memória, threads, handles, espaço livre e tamanho do banco e do arquivo WAL.
- O painel aguarda o retorno da consulta de estado do gravador antes de agendar a próxima. Consultas monitoradas que levam dois segundos ou mais geram avisos.
- Os logs de diagnóstico e o console do gravador desktop têm rotação automática de 2 MiB por arquivo, com até três cópias anteriores.

## Se perceber engasgos

Anote o horário e os overlays ativos. Consulte `overlay-health.log`, `recorder-health.log` e `desktop-health.log` em `data/logs`. Procure `stall` perto do horário anotado. Os registros ficam no computador. Revise caminhos e mensagens antes de compartilhá-los.

Esta versão ajuda a investigar pausas do Wolf. A medição não indica o FPS do LMU. A causa dos travamentos após várias horas e a falha ao desligar o Windows continuam em investigação. Feche o Wolf antes de desligar o PC.

## Verificação SHA-256

| Arquivo | SHA-256 |
|---|---|
| WolfTelemetry-Setup-4.4.exe | `10897C2DB49AFC7FFFAAFEFF0AEC8B60291835D168AE6F3AB739E726C389DD68` |
| WolfTelemetry-Portable-4.4.zip | `DE8F5EF04F7D2DC822475E91DC5935061D5F20AC78226B0F69F9B527D5ACB109` |
