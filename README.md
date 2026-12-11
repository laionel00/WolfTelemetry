# Wolf Telemetry v0.9 — pista, replay e gráficos sincronizados

## Instalar
1. Extraia esta versão em uma nova pasta.
2. Com o gravador **fechado**, copie `data/wolf_telemetry.db` do Wolf Telemetry anterior para a pasta `data` desta versão. Se houver arquivos `.db-wal` e `.db-shm`, feche também todos os programas que usam o banco e copie o conjunto de arquivos; o ideal é fazer um backup do banco antes de prosseguir.
3. Execute `dist/WolfTelemetry.exe` para abrir o painel desktop.
4. No painel, use **Iniciar** para começar a procurar o LMU e gravar quando a telemetria estiver disponível. A opção **Iniciar gravação ao abrir o Wolf Telemetry** salva sua preferência; ela vem desativada inicialmente. Fechar a janela para o gravador e salva as amostras pendentes.

## Aplicativo desktop para Windows
1. Em um Windows com Python 3 instalado, execute `BUILD_WINDOWS.bat`. O primeiro build cria um ambiente virtual local e baixa as dependências necessárias.
2. O executável será criado em `dist/WolfTelemetry.exe`; ele abre o painel em uma janela nativa, sem iniciar o navegador.
3. Use uma pasta gravável para o executável. Na primeira execução, se houver um banco em `data` na pasta da instalação acima do executável, ele será reutilizado; caso contrário, o banco fica em `data/wolf_telemetry.db` ao lado do executável. O banco nunca é embutido no executável.
4. O Windows precisa do Microsoft Edge WebView2 Runtime, normalmente já disponível em versões atuais do Windows 10 e 11.

A imagem da marca derivada do wordmark existente no painel está em `assets/wolf_telemetry.svg`; o build gera os arquivos PNG e ICO usados pelo aplicativo. Os launchers antigos `INICIAR_DASHBOARD.bat` e `INICIAR_GRAVADOR.bat` foram substituídos pelos controles do aplicativo. Os scripts de inicialização automática no login do Windows continuam disponíveis; se estiverem ativos, o painel informa que o gravador é gerenciado por eles e evita iniciar uma cópia duplicada.

## Alterações
- Gráficos com tooltip por ponto; tempo de volta formatado `m:ss.mmm`; melhor volta roxa no gráfico e na tabela.
- Média dos pneus dianteiros, traseiros e geral; o mesmo para freios. Valores de carcaça fora de -20 a 180 °C são ignorados na visualização (sem alterar o banco).
- Combustível: combustível restante e consumo por volta, média de consumo válido. Energia virtual: histórico percentual quando disponível na nova coleta. Energia virtual é percentual disponível, **não mede consumo elétrico em kWh**.
- Aerodinâmica: downforce em newtons (média/pico) e módulo da aceleração local em g (mínima/máxima), quando disponíveis em novas coletas. **Não representa o peso estático do carro**, que não é informado de modo confiável pela API atual.
- Sessões ordenadas por data mais recente, favoritas marcadas com estrela, exclusão confirmada. A exclusão é permanente: mantenha cópia de segurança.
- As sessões antigas continuam acessíveis; novos campos sem amostras aparecem como traço.

## Importante
Este pacote **não contém seu banco pessoal**. Conserve o banco existente. O gravador é Python com biblioteca `pyLMUSharedMemory` incluída nesta distribuição. O histórico antigo não adquire retroativamente novos sinais. A leitura de downforce é força aerodinâmica simulada; G mostrado é o módulo da aceleração local, não a componente lateral isolada.


## v0.5 — Traçado e histórico de setup
- A nova coleta armazena `position_m` (X/Y/Z) e cambagem/toe instantâneos e deslocamento da suspensão por roda. O desenho em planta usa X/Z, com pontos e tooltip por volta. Não é um mapa oficial nem traçado de sessões anteriores.
- Adicionada seção de setup para registrar o **valor anterior**, **novo valor** e **diferença** por peça, com vigência a partir da volta informada. O histórico é gravado em `setup_changes` no mesmo SQLite. Não se trata de leitura automática dos cliques de setup da garagem: o layout disponível não expõe valores estáticos de asa, molas ou cambagem configurada.
- Registros manuais de setup persistem junto ao banco; mantenha backup. Ao importar um banco antigo o painel cria a nova tabela automaticamente.
- O pacote distribuído **não inclui seu banco**: mantenha o `data/wolf_telemetry.db` original, que deve ser copiado com o gravador e painel parados.

## v0.6 — Inicialização automática e gravação em segundo plano (Windows)

1. Extraia o pacote em **uma pasta definitiva** (ex.: `C:\WolfTelemetry`). Não mova a pasta após ativar a inicialização automática.
2. Faça backup e copie seu banco anterior para `data\wolf_telemetry.db` **com gravador e painel desligados**.
3. Execute **`ATIVAR_INICIALIZACAO_AUTOMATICA.bat`** uma vez. A ação cria `Wolf Telemetry.vbs` na pasta Inicializar **da conta atual**, sem pedir administrador, e inicia o serviço imediatamente.
4. Depois de entrar no Windows, o gravador continua aguardando o LMU em segundo plano. Para visualizar os dados, abra `dist/WolfTelemetry.exe`; a janela desktop detecta o supervisor e evita iniciar uma gravação duplicada.
5. Execute **`PARAR_WOLF.bat`** para encerrar apenas o serviço atual. Ele voltará no próximo login, se a inicialização continuar habilitada.
6. Execute **`DESINSTALAR_INICIALIZACAO_AUTOMATICA.bat`** para parar e remover a inicialização automática.

**Observações:** esta configuração inicia **ao fazer login no Windows**, e não antes do login; não grava com o computador desligado. Os logs de operação e erros ficam em `data\logs\`. Se o LMU não estiver aberto, o gravador apenas aguarda. O gravador faz gravações em lotes; use **Parar** no aplicativo para salvar as amostras pendentes.


## v0.7 — Comparação, setores, pedais e setup via API REST LMU
- Comparação de volta selecionada vs. volta ideal teórica (combinação dos melhores setores gravados) ou volta escolhida no topo do painel; traçados sobrepostos, zoom com a roda do mouse e botões, filtro de setor, linhas vermelhas para freio, verdes para acelerador e cinza para neutro. Intensidade exata de cada pedal aparece ao passar o mouse sobre um segmento (a cor identifica o pedal predominante, não codifica continuamente a intensidade).
- Resumo acima do traçado: clima/chuva, temperatura de pista, umidade do asfalto, combustível e energia virtual consumidos na volta ou setor quando presentes nas amostras. O cálculo por setor usa o primeiro e último ponto coletados, não é uma medição oficial do LMU.
- A leitura automática do setup agora usa **somente GET** da API REST local do LMU (porta 6397, podendo usar `WOLF_LMU_REST_PORT`). Consulta `/rest/garage/UIScreen/CarSetupOverview` e, como alternativa, `/rest/garage/getPlayerGarageData`, cerca de uma vez a cada cinco segundos quando o carro está ativo. O primeiro snapshot é uma referência inicial, e os seguintes registram mudanças dos campos numéricos com valor anterior, novo valor e texto formatado do jogo. Dados de combustível e energia são excluídos dos diffs de setup porque mudam durante o uso.
- Snapshots completos são gravados na tabela `setup_snapshots`, e mudanças numéricas detectadas também em `setup_changes`. O painel exibe parâmetros/valores atuais de cada snapshot e identifica mudanças REST. Ajustes manuais continuam disponíveis.
- A disponibilidade dos campos depende da versão do LMU e da sessão; não é possível provar sem testar na sua instalação que cada regulagem da garagem aparece na API, nem capturar necessariamente cada clique intermediário. O snapshot é associado à volta em que o novo estado foi observado.
- Confira **Settings → Gameplay → Enable Plugins** no LMU e o `WebUI port` em `Le Mans Ultimate\UserData\player\Settings.JSON`; a API costuma estar em `127.0.0.1:6397`. Se a porta for diferente, ajuste `WOLF_LMU_REST_PORT` no ambiente antes de iniciar o Wolf.
- Funcionalidades da v0.6 preservadas: segundo plano ao login do Windows, opção de parar/desinstalar, painel localhost e banco SQLite local.
- Esta versão **não contém o banco pessoal**; não substitua nem exclua o seu banco ao atualizar.

Referências de implementação (documentação pública):
- https://github.com/TinyPedal/TinyPedal
- https://github-wiki-see.page/m/TinyPedal/TinyPedal/wiki/User-Guide
- https://github.com/Alexander-Gro/race-engineer/blob/main/docs/03-LMU-INTEGRATION.md


## v0.8 - Replay do traçado
- Reprodução do traçado como vídeo, com play/pause/reinício.
- Dois pontos animados: volta selecionada e referência/ideal.
- Controle de velocidade: 0.5x, 1x, 2x e 4x.
- Barra de progresso manual.
- Mantidas as melhorias de segundo plano (v0.6) e integração REST / comparador (v0.7).


## v0.9 – Pista e gráficos sincronizados
- Desenho aproximado do asfalto com largura por trás dos traçados X/Z gravados. Não é um mapa oficial da geometria completa da pista: a largura é ilustrativa.
- Gráficos de velocidade, acelerador e freio por distância relativa, comparando volta selecionada e referência.
- Arraste/clique/posicione o mouse nos gráficos: move os dois marcadores na pista.
- Replay, barra de progresso e zoom continuam funcionando.
- Comparação espacial sincronizada por progresso de distância, e não por tempo absoluto.
- A volta ideal continua sendo uma composição teórica de setores, não um replay de uma volta física.
- O painel exige sessões gravadas com coordenadas de telemetria; sessões antigas não podem recuperar posições passadas.


## Correção v0.9.1
- Corrigido carregamento do traçado ao abrir uma sessão e ao trocar a volta selecionada.
- Mensagem mais útil para voltas antigas sem coordenadas X/Z.
- Banco existente não é alterado nem incluído no pacote.


## Correção de conexão local (WinError 10053)
- Cancelamentos de requisições pelo navegador não são mais interpretados como erro de leitura SQLite; o servidor não tenta escrever uma segunda resposta em uma conexão fechada.
- Ao selecionar uma sessão, se a conexão falhar antes da resposta, o dashboard tenta novamente uma vez.
- Em erros reais de consulta, o terminal mostrará o motivo para diagnóstico.
- Caso o navegador tenha uma requisição antiga pendente, feche a aba, reinicie o painel e abra http://127.0.0.1:8765 novamente.
- Sua base de dados **não é modificada** por esta correção; preserve a pasta data existente.
