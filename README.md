# Base de vídeo anotada de comportamento de animais domésticos

370 recortes de vídeo de dois cães e dois gatos em uma residência habitada, captados por uma câmera IP fixa no alto do cômodo, em vista oblíqua, e rotulados por espécie e por postura. Totalizam 60,4 minutos, derivados de 145 gravações originais (115,1 minutos) coletadas entre junho e setembro de 2026, com a maior parte do material concentrada em um único dia (27 de setembro). Versão 1.1.0: todos os recortes foram conferidos um a um e os rótulos corrigidos (ver [Conferência um a um](#conferência-um-a-um)).

A base foi construída no trabalho de conclusão de curso em Engenharia de Controle e Automação do CEFET/RJ, campus Nova Iguaçu, e destina-se ao desenvolvimento e à avaliação de métodos de análise automática de comportamento animal em ambiente doméstico, condição pouco representada nos conjuntos públicos disponíveis.

## Conteúdo

| Pasta ou arquivo | Conteúdo |
|---|---|
| `dados/` | os doze conjuntos de recortes (`.mp4`, 1280 × 720) e o índice `indice_clipes.csv` |
| `quadros_anotados/` | os quadros representantes usados na rotulagem, com os rótulos em JSON |
| `registros/` | os 103 registros (`.txt`) produzidos pelo sistema de aquisição, um por gravação |
| `protocolo/` | o protocolo de anotação |
| `codigo/` | sistema de aquisição, painel, resumo de registros e processamento offline |
| `CITATION.cff` | metadados de citação |
| `LICENSE` | CC BY 4.0, para os dados |
| `LICENSE-CODE` | MIT, para o código |

## Os doze conjuntos

| Pasta | Recortes | Minutos |
|---|---:|---:|
| `01_so_cachorro` | 46 | 7,5 |
| `02_so_gato` | 10 | 1,2 |
| `03_cachorro_e_gato` | 42 | 10,5 |
| `04_caes_e_gatos_sentado_ou_em_pe` | 15 | 2,2 |
| `05_caes_e_gatos_deitado` | 42 | 10,6 |
| `06_caes_e_gatos_andando` | 74 | 7,6 |
| `07_caes_sentado_ou_em_pe` | 11 | 1,7 |
| `08_caes_deitado` | 19 | 5,1 |
| `09_caes_andando` | 66 | 6,2 |
| `10_gatos_sentado_ou_em_pe` | 4 | 0,5 |
| `11_gatos_deitado` | 23 | 5,6 |
| `12_gatos_andando` | 18 | 1,8 |

Os conjuntos se sobrepõem: um mesmo trecho de gato deitado aparece em `05_caes_e_gatos_deitado` e em `11_gatos_deitado`. Os 370 arquivos correspondem a 176 trechos distintos (32,3 minutos) e, descontadas as sobreposições entre trechos, a 19,5 minutos de vídeo único, de 40 gravações: 35 de 27 de setembro de 2026 (126 trechos, luz natural) e 5 de 28 de junho de 2026 (50 trechos, à noite, luz artificial). A pasta `06` tem 74 recortes enquanto `09` e `12` somam 84 porque, ao cortar a pasta conjunta, trechos de cão e de gato separados por menos de 4 s foram fundidos.

Os nomes dos arquivos seguem o padrão `<conjunto>__<video_origem>__<inicio>-<fim>.mp4`; por exemplo, `09_caes_andando__recording_2__00030.5-00036.5.mp4` é o trecho de 30,5 s a 36,5 s de `recording_2.avi`. O índice `dados/indice_clipes.csv` tem uma linha por recorte, com as colunas `conjunto`, `arquivo_clipe`, `video_origem`, `t_inicio_s`, `t_fim_s`, `duracao_s`, `animais_em_cena` (`cao`, `gato` ou `cao,gato`, conforme a conferência visual) e `postura_observada` (`em_pe`, `sentado`, `deitado` ou `andando`: o rótulo fino de postura do animal que motivou o recorte, atribuído na conferência um a um).

## Como os rótulos foram produzidos

Os rótulos não derivam do registro gerado pelo sistema em tempo real, que é o objeto avaliado. O procedimento, descrito em `protocolo/protocolo-de-anotacao.md`:

1. **Varredura independente.** Os 102 vídeos com registro foram reprocessados a cada 0,5 s com o detector YOLOv12 (pesos COCO, confiança mínima 0,30), sobre o quadro em resolução integral e sem reaproveitamento de caixas: 10.758 quadros. A presença de pessoas foi confirmada em segunda passada, com um modelo maior e confiança mínima 0,45.
2. **Agrupamento por situação.** Os trechos foram agrupados por k-means sobre a posição e as dimensões da caixa delimitadora, por classe detectada: 14 grupos por classe para os trechos parados e 7 para os em movimento, 42 ao todo.
3. **Conferência visual.** O quadro representante de cada grupo foi examinado; 38 continham um animal. Dessa inspeção saiu o rótulo de postura, propagado aos trechos do grupo. A espécie veio da aparência do animal dentro da caixa, por uma regra de cor e textura calibrada nas situações conferidas; para os dois animais claros, 16 situações conferidas serviram de referência.
4. **Corte indexado.** Cada trecho rotulado virou um recorte, com 1,5 s de folga em cada extremidade.
5. **Conferência um a um.** Cada um dos 191 trechos distintos da versão 1.0.0 foi examinado em oito quadros igualmente espaçados; o resultado, por trecho, está em `protocolo/conferencia_trechos.csv`. Os rótulos errados foram corrigidos (recortes movidos de pasta) ou os recortes retirados, o que resultou na versão 1.1.0. Os números estão na seção [Conferência um a um](#conferência-um-a-um).

## Quadros anotados

| Arquivo | Conteúdo |
|---|---|
| `parado_dog_NN.jpg`, `parado_cat_NN.jpg` | representantes dos 28 grupos de animal parado |
| `movimento_dog_NN.jpg`, `movimento_cat_NN.jpg` | representantes dos 14 grupos de animal em movimento |
| `branco_bNN.jpg` | as 16 situações de animal claro |
| `rotulos_grupos.json`, `rotulos_movimento.json` | espécie, postura e observação de cada grupo; `detectado` é a classe atribuída pelo detector; `null` marca grupos sem animal |
| `rotulos_brancos.json` | espécie de cada situação de animal claro |
| `acuracia_representantes.json` | matrizes de confusão entre o registro do sistema e a inspeção, sobre as 38 situações |

Dois quadros (`parado_dog_13` e `movimento_cat_03`) continham pessoas e não são publicados; seus rótulos permanecem nos arquivos JSON.

## Registros

Um arquivo `recording_N.txt` (CSV) por gravação, com uma linha a cada 0,5 s por animal detectado. Colunas: `timestamp` (época Unix), `datetime`, `class` (`dog` ou `cat`), `confidence`, `x1, y1, x2, y2` (caixa no quadro de 1280 × 720), `window_x1 … window_y2` (a mesma caixa na janela de 640 × 360), `interaction_object` (`sofa`, `bed` ou vazio), `interaction_label` (por exemplo `dog_on_sofa`), `action` (`still`, `lying`, `moving`, `moving_slow`, `crouching`) e `verdict` (`permitido`, `proibido` ou vazio). `recording_1.txt` foi gravado por uma versão imediatamente anterior do código e não tem a coluna `verdict`.

Os registros são os da versão original do sistema, anterior aos ajustes descritos na monografia, e carregam a anomalia no descritor de movimento ali diagnosticada. Os 32 vídeos excluídos por conter pessoas também têm registro, porque o registro contém apenas coordenadas e rótulos; esses registros não têm vídeo correspondente na base.

## Código

Requer Python 3.10 ou superior e ffmpeg. Os pesos do detector são baixados automaticamente pela biblioteca `ultralytics` na primeira execução.

```bash
pip install -r codigo/requirements.txt
```

Copie `codigo/config.example.json` para `config.json` e preencha o endereço RTSP da câmera (usuário, senha e IP) e, se desejar alertas, o token e o `chat_id` do Telegram. Esses valores não ficam no código.

```bash
# aquisição ao vivo
python pet_monitoring_v2.py --config config.json

# reprocessamento de gravações existentes
python pet_monitoring_v2.py --config config.json --replay pasta_de_videos --saida logs_v2

# painel
streamlit run painel.py -- --db events.db

# resumo de registros
python resumo_logs.py caminho/para/recording_N.txt

# protocolo de anotação (etapas: varredura, pessoas, calibrar, agrupar, identificar, recortar, acuracia)
python classificador_pets.py varredura --videos pasta_de_videos --saida trabalho
```

Esta versão do sistema incorpora os ajustes descritos na monografia; os registros publicados foram produzidos pela versão original.

## Conferência um a um

Os 191 trechos distintos da versão 1.0.0 (405 arquivos) foram conferidos visualmente, um a um, em dezembro de 2026, em oito quadros igualmente espaçados de cada trecho. Resultado:

| Dimensão | Trechos conferidos | Corretos | Corrigidos ou retirados |
|---|---:|---:|---:|
| Espécie (presença e espécie do animal rotulado) | 190 | 146 (76,8 %) | 44 |
| Postura (nos 170 trechos com rótulo de postura) | 170 | 147 (86,5 %) | 19 retirados (4 ambíguos mantidos) |
| Presença de pessoa | 191 | 191 | 0 |

Os erros de espécie têm quatro origens: 16 trechos de animal andando em que a espécie atribuída era a do outro animal (o gato branco registrado como cão, ou um dos cães registrado como gato), 9 trechos de "só cachorro" com um gato deitado na borda inferior do quadro, 8 trechos de "cão e gato" sem gato na cena e 8 trechos de "cão e gato" sem cão na cena. Os erros de postura são, quase todos, trechos de "andando" em que nenhum animal se desloca: o animal levanta, gira no lugar e volta a deitar, ou os dois animais estão deitados. Correções aplicadas: 42 recortes movidos para a pasta correta (9 de `01` para `03`, 8 de `03` para `01`, 8 de `03` para `02`, 8 de `09` para `12`, 8 de `12` para `09`, 1 de `07` para `10`) e 35 recortes retirados (17 de `06`, 13 de `09`, 5 de `12`), de 19 trechos, 15 deles retirados por completo. Os recortes retirados não fazem parte da versão 1.1.0.

A conferência também atribuiu a cada trecho o rótulo fino de postura (`postura_observada` no índice). Nos 30 recortes de `sentado ou em pé`, o animal está em pé em 28 e sentado em 2, o que confirma que a junção das duas posturas se deve ao número pequeno de exemplos de animal sentado.

Quadros com artefato de decodificação ocorrem em `recording_2.avi` entre 18h40min24s e 18h41min39s de 28 de junho; os recortes correspondentes foram mantidos.

## Privacidade

Toda gravação com presença humana confirmada em qualquer instante foi excluída integralmente: 32 vídeos e 44,9 minutos. Os 370 recortes derivam exclusivamente dos 70 vídeos restantes, 44,8 minutos de material, e foram conferidos visualmente um a um; nenhum contém pessoa. As imagens foram captadas na residência da autora, com os animais ali residentes.

## Limitações

1. **Sentado e em pé não são separados.** O rótulo `sentado ou em pé` significa animal parado e não deitado. A inspeção visual distingue as posturas, mas o sistema de aquisição infere a postura pela razão de aspecto da caixa, que na vista alta e oblíqua não as separa: 11 das 21 situações de animal deitado foram registradas pelo sistema como sentado. Como em pé e sentado somam 7 das 28 situações de animal parado, o rótulo publicado as reúne.
2. **Poodle e gato branco não são distinguíveis por aparência.** Sobre as 16 situações de animal claro, nenhuma combinação de cor, textura, tamanho ou formato passou de 12 acertos em 16 (75 %) em validação por grupos, contra 11 em 16 (68,8 %) da classe majoritária. Para esses animais a regra consulta a situação conferida mais próxima em posição e tamanho, de modo que a espécie passa a depender do lugar em que o animal está. A conferência um a um mostrou o efeito: 16 dos 44 erros de espécie são trocas entre o gato branco e um dos cães. Na versão 1.1.0 esses erros estão corrigidos, mas a regra continua frágil para material novo.
3. **Um único ambiente e quatro animais.** A base serve para avaliar métodos nas condições em que operariam, não para treinar modelos que generalizem para outras residências.
4. **Desbalanceamento real.** `02_so_gato` tem dez recortes: os cães circulam pelo cômodo quase o tempo todo, e há poucos momentos com gato sem cão por perto.
5. **Dois dias de coleta.** Todo o material publicado vem de duas sessões: a tarde de 27 de setembro de 2026 (35 gravações, luz natural) e a noite de 28 de junho de 2026 (5 gravações, luz artificial). A diversidade de dias, iluminação e rotina é, portanto, pequena.

## Qualidade da anotação automática

Concordância entre o registro do sistema de aquisição e a inspeção visual, sobre 38 situações com animal confirmado:

| Dimensão | Acertos | % | IC 95 % (Wilson) |
|---|---:|---:|---|
| Detecção de presença | 38 / 38 | 100,0 | 90,8 a 100 |
| Identificação de espécie | 24 / 38 | 63,2 | 47,3 a 76,6 |
| Estimativa de postura | 16 / 38 | 42,1 | 27,9 a 57,8 |

O erro de espécie é assimétrico: 11 de 13 cães (84,6 %) contra 13 de 25 gatos (52,0 %), com o gato registrado como cão e quase nunca o contrário. Esses números descrevem o sistema de aquisição, não os rótulos publicados, que vêm da inspeção visual.

## Licença

Os dados estão sob licença [Creative Commons Atribuição 4.0 Internacional (CC BY 4.0)](https://creativecommons.org/licenses/by/4.0/deed.pt-br). O código em `codigo/` está sob licença MIT (`LICENSE-CODE`).

## Como citar

Versão 1.1.0 (rótulos conferidos um a um), DOI [10.5281/zenodo.25018516](https://doi.org/10.5281/zenodo.25018516). A versão 1.0.0, anterior à conferência, tem o DOI [10.5281/zenodo.24912227](https://doi.org/10.5281/zenodo.24912227).

```bibtex
@dataset{oliveira2026base,
  author    = {Cacho de Oliveira, Letícia},
  title     = {Base de vídeo anotada de comportamento de animais
               domésticos em ambiente residencial},
  year      = {2026},
  publisher = {Zenodo},
  version   = {1.1.0},
  doi       = {10.5281/zenodo.25018516},
  url       = {https://github.com/leticiacacho16-prog/base-comportamento-animais-domesticos}
}
```

## Contato

Letícia Cacho de Oliveira, Engenharia de Controle e Automação, CEFET/RJ, campus Nova Iguaçu. Orientadores: Prof. Wesley Lobato Passos, D.Sc., e Prof. Thiago de Moura Prego, D.Sc. As gravações originais íntegras podem ser disponibilizadas mediante solicitação.
