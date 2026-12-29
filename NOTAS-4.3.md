# Wolf Telemetry 4.3

Versão de testes para Le Mans Ultimate no Windows x64. Requer Microsoft Edge WebView2.

## Downloads

- [Instalador para Windows](https://github.com/laionel00/WolfTelemetry/releases/download/v4.3.0/WolfTelemetry-Setup-4.3.exe)
- [ZIP portátil](https://github.com/laionel00/WolfTelemetry/releases/download/v4.3.0/WolfTelemetry-Portable-4.3.zip)

Feche o Wolf antes de atualizar. Para usar a versão portátil, extraia o ZIP em uma pasta com permissão de escrita e abra `WolfTelemetry.exe`. Uma pasta nova começa sem histórico. Para manter as sessões, preserve a pasta `data` da instalação anterior.

## Integridade do carro

Em **Overlays → Integridade → Configurar**, escolha quais indicadores exibir e ative o modo avançado para ver o carro de cima.

- O modo normal mostra ícones, barras e porcentagens de integridade restante. As cores vão do verde ao vermelho conforme a integridade diminui.
- O desenho mostra pneus e suspensão por roda quando há dados individuais. A marca na lataria indica a direção aproximada do último impacto. Ela não representa todos os danos acumulados.
- Você pode ocultar aerodinâmica, lataria, suspensão e pneus separadamente. Aerodinâmica e suspensão dependem da interface REST do LMU. Um traço indica leitura indisponível.

## Outras mudanças desde a 4.0

- A estratégia de combustível calcula o consumo até a chegada e permite simular a divisão dos stints.
- O painel de centro de gravidade permite guardar referências por modelo de carro.
- Os gráficos de telemetria permitem selecionar rodas. A captura básica dispensa canais de dinâmica quando a captura dinâmica está desligada.

## Verificação SHA-256

| Arquivo | SHA-256 |
| --- | --- |
| WolfTelemetry-Setup-4.3.exe | `CAF19065B340525AC033565E006DF0A4C79E96E6AEA45F7D7A93E75F20364E35` |
| WolfTelemetry-Portable-4.3.zip | `A138902A87C7D8373176422D2F941DBE60155C7459E764C993BAE452C505C434` |
