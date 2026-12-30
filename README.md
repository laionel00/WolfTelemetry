# Wolf Telemetry 4.4

A versão 4.4 registra pausas nos overlays e no gravador para ajudar a investigar engasgos em sessões longas. [Veja as notas da atualização](NOTAS-4.4.md).

Versão de testes para Le Mans Ultimate no Windows x64. Requer Microsoft Edge WebView2.

- [Baixar instalador 4.4](https://github.com/laionel00/WolfTelemetry/releases/download/v4.4.0/WolfTelemetry-Setup-4.4.exe) e iniciar pelo menu Iniciar.
- [Baixar ZIP portátil 4.4](https://github.com/laionel00/WolfTelemetry/releases/download/v4.4.0/WolfTelemetry-Portable-4.4.zip), extrair em uma pasta nova com permissão de escrita e abrir WolfTelemetry.exe.

Os dois pacotes criam o banco vazio no primeiro uso em uma pasta nova. Atualizar na mesma pasta preserva os dados existentes. Feche outras versões antes de abrir.

[Comente e envie sugestões no GitHub](https://github.com/laionel00/WolfTelemetry/issues/1). No aplicativo, use ⓘ no topo do menu para enviar sugestões ou copiar o endereço de doação em Solana.

## Overlays

Em **Configurações**, escolha a fonte dos overlays e o contorno das letras sem fundo (0, 1 ou 2 px). O padrão é 1 px.

O radar prioriza a telemetria, usando a classificação como alternativa. A opção de ocultar sem carros no alcance funciona com posições travadas ou destravadas.

O painel Conexão mostra ping, FPS e todos os sensores selecionados em uma única linha. O ping vem da sincronização do LMU, inclusive em servidores protegidos. Após 30 segundos, aparece a idade da medição. Sem medição válida, aparece um traço.

Em **Overlays → Configurar**, cada painel tem seu próprio **Mostrar fundo**, ligado por padrão. A preferência global antiga deixa de valer. O modo compacto do Lift and coast controla o tamanho separadamente.

O **Radar de proximidade** começa desligado. Ative **Mostrar só quando houver carro no alcance** para ocultá-lo automaticamente. Na edição de posições ele continua visível. Ao ativar, escolha o alcance de 8 a 60 metros (padrão de 20 m) e as cores das classes. O carro branco central representa você, com a frente para cima. Os alertas nas laterais ficam amarelos e depois vermelhos conforme a distância diminui. Os carros têm tamanho ilustrativo e as posições são suavizadas entre atualizações do LMU. A gravação do radar é opcional em Dinâmica Veicular.

Na Marcha, o estilo Racing mantém o arco e percorre azul, ciano, verde, amarelo, laranja e vermelho até a rotação de troca da marcha atual.

## Histórico e manutenção

Em **Suas sessões**, procure pelo modelo, equipe, pista ou número da sessão. Combine a pesquisa com o filtro de data ou de favoritas. A estrela ajuda a localizar uma sessão e não a protege contra a limpeza.

Em **Configurações**, consulte o tamanho do executável atual, o banco local e a soma dos dois. Na seção **Limpar banco de dados**, escolha uma opção. O recorde é a volta válida mais rápida de cada combinação de pista e modelo, incluindo treinos e classificações. Em empate, fica a primeira sessão e a primeira volta nessa ordem.

- **Manter as melhores corridas** guarda as sessões completas dos recordes, incluindo voltas parciais e setups.
- **Manter só as melhores voltas** guarda os recordes com telemetria e a identificação das sessões. Remove todos os setups.
- **Limpar tudo** esvazia o banco.

Todas as opções apagam as marcações de favoritas, a biblioteca de referências e as preferências do Coach. Confira a prévia, pare o gravador e digite **LIMPAR** para confirmar. O Wolf tenta compactar o banco depois da exclusão. As configurações da interface e dos overlays ficam em arquivos separados.

## Gravar

Clique em **Iniciar** para gravar quando o LMU disponibilizar telemetria. A gravação automática é opcional. Fechar o painel encerra o gravador iniciado por ele e salva as amostras pendentes.

## Desenvolvimento

Execute BUILD_WINDOWS.bat para compilar a partir do código com Python no Windows. Para gerar os dois pacotes, siga o [guia do instalador](INSTALADOR.md). Ao executar diretamente em dist na árvore do projeto, o Wolf pode reutilizar o banco de desenvolvimento.

Consulte os guias de [dinâmica veicular](RELATORIO-DINAMICA.md) e [Racing Coach](RACING-COACH.md).

## Diagnóstico de sessões longas

Use apenas uma versão do Wolf por vez. Os arquivos ficam em `data/logs` junto ao banco usado pelo aplicativo.

- `desktop-health.log` acompanha a janela e soma a memória residente dos descendentes (inclui WebView e gravador, com possível dupla contagem de páginas compartilhadas).
- `recorder-health.log` acompanha o gravador. `recorder-desktop.log` registra as mensagens de console dele.
- `dashboard-health.log` acompanha o servidor quando iniciado separadamente.

Cada um desses logs tem rotação em 2 MiB mais três cópias. As amostras são locais, a cada 30 segundos. O primeiro valor de CPU é de inicialização. CPU de processo pode superar 100% com vários núcleos. Sem psutil os campos de processo e RAM ficam indisponíveis. Valores de tamanho -1 indicam arquivo ausente ou inacessível.

Compare private_mb, rss_mb, children_rss_mb, handles e threads com a carga em repouso e durante a corrida. available_mb indica RAM livre para uso. wal_mb mede o arquivo auxiliar do SQLite. WARNING sinaliza RAM do sistema a partir de 90%, menos de 1 GiB de disco, 30 s sem sinal do loop do gravador ou consulta periódica da interface, ou operação monitorada de pelo menos 2 s. Uma janela suspensa pode atrasar esse sinal. A ausência de exit pode indicar interrupção abrupta. Travamento total pode impedir a última escrita.

Se o PC começar a ficar lento, encerre o Wolf assim que for seguro. Anote horário e painéis ativos, preserve os logs e cópias numeradas antes de novas sessões. Revise caminhos e mensagens antes de compartilhar. Os logs não são enviados automaticamente.

### Pausas curtas na corrida

Procure `stall` em `overlay-health.log` e `recorder-health.log`. O detector compara intervalos com a cadência esperada e registra também etapas individuais a partir de 50 ms. A fila guarda até 256 observações por processo. Uma thread resume o pico por segundo, com instante Unix (peak_at), duração (ms), intervalo esperado (budget_ms) e etapas observadas (stages). O mesmo atraso pode aparecer em várias etapas. Os tempos incluem espera pelo sistema operacional. Esses valores não medem os quadros apresentados pelo jogo.
