# Wolf Racing Coach · 3.0

## Primeiros passos

1. Grave uma volta lançada, válida, sem passar pelos boxes. Se possível, habilite a gravação de dinâmica antes de sair para a pista.
2. Em **Voltas de Referência**, confira a pista, o carro, a resolução e os canais presentes. Clique em **Usar como referência** ou aplique uma seleção automática. Se usar outra marca, confira a classe e confirme a diferença de carro.
3. Em **Treinador e áudio**, ajuste os limiares e a tolerância. Os tons vêm desligados. Para ouvir, ative cada aviso desejado, ligue o Corner Coach em **Overlays** e fixe os painéis. O aviso é uma referência de pilotagem. Pneus, pista, carga e tráfego podem alterar o ponto adequado.
4. Abra **Análise por curva** e deixe **Seguir última volta** ligado para atualizar após uma nova volta com tempo oficial. Valores positivos indicam perda de tempo. Se a seleção automática escolher a própria volta, o relatório tenta a próxima compatível. Para comparar dois setups, use referência manual e preencha Max Brake Pressure com unidade na biblioteca. O campo é uma anotação do usuário.
5. Excluir uma referência local oculta a entrada e preserva as amostras da sessão. Excluir uma importada remove seus dados. **Configurações → Banco de dados** permite preservar as sessões dos recordes ou apenas as melhores voltas. Todos os modos apagam a biblioteca e as marcações de favoritas. Exporte suas referências antes de limpar.

## Leituras e limites

O leitor identifica o piloto por mIsPlayer e mID no instantâneo da memória compartilhada. A referência vem de SQLite no computador. Não há chamadas externas para calcular o Coach. A consulta de referência roda fora do Tk. O gravador convencional solicita 5 Hz por padrão. A dinâmica tenta capturar até 100 Hz e o HUD solicita até 60 quadros/s. São frequências do Wolf. A publicação do LMU varia por canal, sessão e configuração. A frequência de gravação nativa descrita no [guia do LMU](https://guide.lemansultimate.com/hc/en-gb/articles/14524956311695-Telemetry-Recording) é configurável e não garante a taxa da memória compartilhada.

| Informação | Origem e tratamento |
|---|---|
| Distância e tempo | mLapDist do piloto em m e do circuito para comprimento. mCurrentET menos mLapStartET em s. Gravações antigas usam mElapsedTime com correção aproximada para o primeiro ponto. |
| Velocidade, marcha, pedais | Norma de mLocalVel em m/s convertida em km/h. mGear discreto. mUnfilteredBrake e mUnfilteredThrottle como frações. Demanda do pedal não mede pressão hidráulica. |
| Pressão, bias e ABS | mBrakePressure de cada roda na faixa normalizada 0 a 1. Valores fora dela ficam indisponíveis. Bias dianteiro por 1 − mRearBrakeBias. mABS e mTC são níveis publicados. mABSActive e mTCActive são estados globais, sem o filtro visual do histórico de pedais. |
| Rotação e slip | mRotation em rad/s, mStaticUndeflectedRadius em cm e mLongitudinalGroundVel em m/s. Slip estimado por velocidade periférica absoluta dividida pela velocidade de solo absoluta menos 1. Ignora menos de 15 km/h, solo abaixo de 3 m/s, raio ausente e carga abaixo de 100 N. O raio estático difere do raio dinâmico. |
| Temperaturas | mTireCarcassTemperature e mBrakeTemp com conversão de K para °C. O comentário local de mBrakeTemp menciona Celsius, mas os valores frios em torno de 308 e o [adaptador LMU do TinyPedal](https://github.com/TinyPedal/TinyPedal/blob/master/tinypedal/adapter/lmu_reader.py) sustentam a conversão já usada pelo HUD. |
| Dinâmica | mLocalAccel.x e −mLocalAccel.z divididos por 9,80665 dão g lateral e longitudinal. Desaceleração usa sinal oposto. mLocalRot.y passa de rad/s para °/s. Esterço é a entrada normalizada vezes meia faixa física, com faixa de setup ou visual quando disponível. |

O amarelo indica módulo do slip acima de 12% e o vermelho acima de 25%. Trava provável exige slip abaixo de −85% com pedal acima de 8%. São heurísticas para investigar. O Wolf não calcula percentual de redução por ABS nem atribui intervenção a uma roda. Para validar isso seria preciso observar por veículo a pressão de base sem ABS sob o mesmo bias, migração, regeneração e carga e confrontar a estimativa com sinais independentes. Uma pressão menor isolada não identifica a causa.

## Comparações

A seleção exige pista e comprimento compatíveis (diferença máxima de 0,5 m), além de layout explícito quando fornecido. Se o simulador publicar dois layouts com nome e extensão idênticos sem identificador adicional, não há como garantir a distinção. Gravações sem piloto ou modelo têm limitações para a escolha automática. O carro de equipe pode servir como identificador em gravações antigas.

O interpolador usa metros, interpolação linear para canais contínuos e o último estado para marcha, ABS, TC, mapa e trava. Ele rejeita saltos grandes, retrocessos, tempo incoerente, falta de cobertura e passagens nos boxes. As pontas menores que 35 m são completadas com o tempo oficial e o valor de canal mais próximo. Quando há dinâmica, a distância entre atualizações de scoring é interpolada no tempo. O espaçamento mostrado é o dos pontos de scoring. Uma tolerância de 3 m não implica precisão de 3 m.

A frenagem começa em 8%, termina em 3% e exige 120 ms por padrão. O início do esterço usa 8° ou 0,3 g lateral como aproximação. Trail considera o trecho entre esse início e a liberação. Os tempos de ABS e trava são integrais dos estados amostrados. O valor médio de desaceleração usa a diferença de velocidades dividida pelo intervalo e pela gravidade.

A numeração das curvas é local. Zonas laterais com pelo menos 0,35 s e 12 m permitem reconhecer curvas sem frenagem. O ápice **estimado** usa o pico de aceleração lateral absoluta dividido pela velocidade ao quadrado com piso de velocidade. A velocidade mínima é calculada separadamente. Curvas compostas podem se agrupar. A perda em cada janela é a diferença entre os tempos de travessia nas mesmas duas posições. A soma das janelas pode excluir retas. A tabela registra todas as frenagens detectadas. As observações de yaw, TC, ABS e esterço não provam instabilidade nem uma causa mecânica.

## Intercâmbio e verificação

CSV UTF-8 e JSON seguem os campos exportados pelo Wolf. JSON contém meta e rows. CSV traz meta em JSON na primeira linha de dados. Os campos essenciais são track, car, length, duration e os canais d, t, v. Use voltas válidas de fontes confiáveis. Confira os dados de piloto e setup antes de compartilhar. A importação aceita até 128 MB.

DuckDB é lido em modo somente leitura, com acesso externo e instalação automática de extensões desativados. O leitor experimental reconhece tabelas por canal, channelsList, GPS Time, Lap Time, Lap Dist e Ground Speed. Use o índice entre voltas completas e confirme o traçado e o carro. O exportador gera tabelas compatíveis com esse subconjunto e uma tabela wolf_lap para preservar o original. Não há garantia de reimportação pelo jogo. MoTeC .ld permanece sem suporte. O teste nativo é sintético e precisa de validação com arquivo real.

Referências funcionais consultadas para a implementação própria, sem copiar os widgets GPL

- [TinyPedal](https://github.com/TinyPedal/TinyPedal) e [guia](https://github.com/TinyPedal/TinyPedal/wiki/User-Guide)
- [NeoPedal](https://github.com/Keenny38/NeoPedal), [Overlays](https://github.com/Keenny38/NeoPedal/blob/master/docs/wiki/Overlays.md) e [Telemetry Viewer](https://github.com/Keenny38/NeoPedal/wiki/Telemetry-Viewer)
- [pyLMUSharedMemory](https://github.com/TinyPedal/pyLMUSharedMemory) e as estruturas já presentes no Wolf
- [Observações sobre tabelas DuckDB do LMU](https://github.com/Dumb-dog-is-dumb/lmu_telemetry_viewer/blob/master/CLAUDE.md)

Execute no Windows

    .venv\Scripts\python.exe -m unittest test_coach test_dynamics test_overlay_windows test_overlays
    .venv\Scripts\python.exe test_overlay_windows.py

O log de diagnóstico dos overlays fica desativado por padrão. Para diagnóstico local, use WOLF_OVERLAY_DEBUG=1 antes de abrir o Wolf.

