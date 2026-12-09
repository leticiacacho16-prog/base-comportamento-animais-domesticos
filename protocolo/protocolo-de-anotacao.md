# Protocolo de anotação

Documento de referência da base. Descreve como o material foi captado, como os rótulos foram atribuídos e quais decisões de projeto determinam o que a base afirma e o que ela se recusa a afirmar.

---

## 1. Aquisição

| Parâmetro | Valor |
|---|---|
| Câmera | IP fixa, no alto do cômodo, em vista oblíqua |
| Resolução de captura | 1280 × 720 |
| Taxa de gravação | 10 quadros/s (122 arquivos) e 15 quadros/s (23 arquivos) |
| Detector | YOLOv12, pesos pré-treinados no conjunto COCO, classes `dog` (16) e `cat` (15) |
| Resolução de entrada do detector | 640 px (letterbox) |
| Intervalo entre inferências | 0,6 s |
| Confiança mínima | 0,40 |
| Encerramento da gravação | 15 s sem detecção |
| Intervalo de escrita do registro | 0,5 s |
| Zonas mapeadas | sofá e cama, coordenadas fixas durante toda a coleta |

A gravação é seletiva: o arquivo abre na primeira detecção válida e fecha 15 s depois da última. Por isso a duração de cada arquivo corresponde à duração da permanência do animal em cena, e não a um intervalo de relógio: a mediana é de 23,4 s e o maior arquivo tem 16 min 16 s.

**Observação sobre o posicionamento da câmera.** A montagem no teto maximiza a área coberta por um único dispositivo, mas implica que a altura do animal em relação ao piso se projeta sobre a direção de observação e não aparece na imagem. É dessa escolha que decorre a limitação descrita na Seção 5.1.

## 2. Por que os rótulos não vêm do registro automático

O sistema de aquisição produz, em tempo real, um registro estruturado com a classe atribuída pelo detector e uma estimativa de postura. Esse registro **não** foi usado como fonte dos rótulos.

A razão é de método. O registro automático é precisamente o objeto que a base permite avaliar. Se os rótulos derivassem dele, qualquer medida de acurácia obtida por comparação entre os dois seria circular: o sistema estaria sendo avaliado contra si mesmo, e a acurácia resultante seria, por construção, próxima de 100 %.

Os rótulos derivam, portanto, de um procedimento independente, descrito a seguir.

## 3. Procedimento de anotação

### 3.1 Varredura independente

Os 102 vídeos acompanhados de registro foram reprocessados a intervalos de 0,5 s, fora do regime de tempo real, sobre o quadro em resolução integral e sem reaproveitamento de caixas entre inferências. Total: **10.758 quadros analisados**.

As três diferenças em relação ao processamento em tempo real são deliberadas:

- **sem restrição de tempo**, para que nenhuma detecção seja perdida por orçamento de processamento;
- **quadro em resolução integral**, porque a redução aplicada em tempo real suprime o animal pequeno junto às bordas;
- **sem memória de caixa**, para que cada posição registrada corresponda a uma detecção efetiva daquele instante, e não a uma detecção anterior reaproveitada.

### 3.2 Agrupamento por situação

Os trechos resultantes foram agrupados segundo a posição no cômodo e o formato da caixa delimitadora, produzindo **28 grupos de animal parado** e **14 grupos de animal em movimento**.

O agrupamento é o que torna a anotação exequível: converte a inspeção de dezenas de milhares de quadros na inspeção de 42 imagens.

### 3.3 Conferência visual

O quadro representante de cada um dos **42 grupos** foi examinado individualmente. Dele saiu o rótulo de postura, propagado a todos os trechos do grupo. A espécie de cada recorte veio da regra de aparência descrita na Seção 5.2, calibrada nas situações conferidas. Os 42 quadros acompanham a base, em `quadros_anotados/`, para que a anotação possa ser reconferida.

### 3.4 Corte e indexação

Cada trecho rotulado originou um clipe, com **1,5 s de folga em cada extremidade**, acompanhado de uma linha no índice registrando o vídeo de origem e os instantes inicial e final.

A folga existe para que o clipe contenha o contexto imediato da ação; em contrapartida, implica que o comportamento rotulado não ocupa necessariamente toda a duração do clipe. Um clipe de `09_caes_andando` foi assim rotulado porque o animal se desloca **em algum momento** do trecho, não em todos os quadros.

### 3.5 Conferência um a um (versão 1.1.0)

Os 191 trechos distintos da versão 1.0.0 foram conferidos visualmente, um a um, em oito quadros igualmente espaçados de cada trecho, anotando os animais em cena, a espécie do animal rotulado, a postura observada e a presença de pessoa. O resultado por trecho está em `conferencia_trechos.csv`, nesta pasta.

| Dimensão | Trechos | Corretos | Corrigidos ou retirados |
|---|---:|---:|---:|
| Espécie | 190 | 146 (76,8 %) | 44 |
| Postura (trechos com rótulo de postura) | 170 | 147 (86,5 %) | 19 retirados (4 ambíguos mantidos) |
| Presença de pessoa | 191 | 191 | 0 |

Correções: 42 recortes movidos para a pasta correta e 35 retirados (19 trechos, 15 deles por completo), o que levou a base de 405 para 370 recortes. A conferência atribuiu ainda a cada recorte o rótulo fino de postura (`postura_observada` no índice: `em_pe`, `sentado`, `deitado` ou `andando`) e os animais em cena (`animais_em_cena`). Nos 30 recortes de `sentado ou em pé`, o animal está em pé em 28 e sentado em 2.

Os erros encontrados têm quatro origens: trocas de espécie entre o gato branco e um dos cães nos trechos de animal andando (16), gato deitado na borda inferior não contado em trechos rotulados "só cachorro" (9), trechos "cão e gato" sem gato (8) ou sem cão (8), e trechos de "andando" em que nenhum animal se desloca (o animal levanta e gira no lugar, ou ambos estão deitados).

## 4. Critério de exclusão de pessoas

A coleta ocorreu em residência habitada, e parte das gravações contém pessoas.

Uma varredura específica apontou **1.061 instantes** com suspeita de presença humana. Uma segunda passada, com modelo de maior capacidade sobre esses mesmos quadros, confirmou **576 instantes**, distribuídos em **32 vídeos**. A diferença entre as duas passadas deve-se, em boa parte, ao cão de porte alongado visto de cima, cuja silhueta escura foi confundida com membros humanos.

**Adotou-se a exclusão integral do vídeo**, e não apenas do trecho correspondente. A exclusão por janela temporal foi testada e descartada: em uma das gravações a pessoa foi confirmada aos 38 s, mas encontrava-se sentada no enquadramento desde o início, de modo que os trechos anteriores escapariam ao filtro.

| | Vídeos | Duração |
|---|---:|---:|
| Com registro utilizável | 102 | 89,7 min |
| Removidos por conter pessoa | 32 | 44,9 min |
| **Material isento, base dos recortes** | **70** | **44,8 min** |

O critério custa cerca de metade do material, mas é o único que garante que nenhuma imagem de pessoa integre o conjunto publicado.

## 5. Decisões de rotulagem

### 5.1 Por que o rótulo é "sentado ou em pé"

Os grupos de animal parado foram rotulados como **`sentado ou em pé`**, sem separação entre as duas categorias. O rótulo significa *animal parado e não deitado*.

A inspeção visual distingue as três posturas de repouso. O sistema de aquisição, porém, infere a postura pela razão de aspecto da caixa delimitadora, e essa grandeza, na vista alta e oblíqua da câmera, depende da orientação do animal tanto quanto de sua postura; a altura, que é o atributo que distingue as posturas de repouso, projeta-se pouco na imagem.

Na comparação com a inspeção visual, 11 das 21 situações de animal deitado foram registradas pelo sistema como sentado, e 1 das 7 situações de animal sentado ou em pé foi registrada como deitado (ver `quadros_anotados/acuracia_representantes.json`).

Como em pé e sentado somam apenas 7 das 28 situações de animal parado e o sistema não as separa, o rótulo publicado reúne as duas; o rótulo `deitado` foi mantido porque a inspeção o atribui com segurança. O rótulo adotado é o que a inspeção sustenta e o sistema consegue avaliar.

### 5.2 Como a espécie foi determinada

A classe devolvida pelo detector não é confiável neste cenário: medida sobre as situações conferidas, acerta 84,6 % nos cães e 52,0 % nos gatos, com o gato sendo registrado como cão e quase nunca o contrário. O erro concentra-se no gato laranja deitado junto à borda inferior do quadro, onde o corpo aparece cortado e alongado.

A espécie dos recortes vem, por isso, da aparência do animal dentro da caixa delimitadora, medida sobre o miolo da região, descartando 20 % de cada borda para não medir o fundo, em cinco grandezas: brilho e saturação médios, fração de pixels alaranjados, fração de pixels escuros e variância do laplaciano, que mede a textura do pelo.

A regra identifica **qual dos quatro animais** está na caixa, e da identidade decorre a espécie:

| Animal | Assinatura | Confiabilidade |
|---|---|---|
| Gato laranja | fração alta de pixels alaranjados | alta |
| Dachshund | predominância de pixels escuros | alta |
| Poodle e gato branco | claros, separados por textura | **baixa** |

A regra acertou 38 de 38 nos trechos usados para calibrá-la, o que é acerto no próprio conjunto de ajuste. Para separar o poodle do gato branco, porém, nenhuma combinação de cor, textura, tamanho ou formato passou de 12 acertos em 16 (75 %) em validação por grupos sobre as 16 situações de animal claro conferidas a olho, contra 11 em 16 (68,8 %) da classe majoritária. São dois animais claros de porte semelhante vistos pela câmera.

Para os dois animais claros, a regra consulta a situação conferida mais próxima em posição e tamanho de caixa, de modo que a espécie passa a depender do lugar em que o animal está: vale enquanto os animais ocuparem os mesmos lugares da casa. A conferência um a um (Seção 3.5) mostrou o efeito, com 16 trocas entre o gato branco e um dos cães, corrigidas na versão 1.1.0.

**Consequência para quem usa a base:** a divisão cão/gato dentro das pastas de postura herda essa fragilidade em material novo. A postura em si não depende dela.

### 5.3 Sobreposição deliberada entre os conjuntos

Os doze conjuntos se sobrepõem. Um mesmo trecho de gato deitado aparece em `05_caes_e_gatos_deitado` e em `11_gatos_deitado`. Os 370 arquivos são entregas, não trechos distintos de vídeo.

Para obter os trechos únicos, agrupe o índice por `video_origem` somado a `t_inicio_s` e `t_fim_s`.

### 5.4 O desbalanceamento de `02_so_gato`

O conjunto "só gato" tem **dez recortes**. O critério aplicado foi estrito: nenhum cão detectado no trecho nem nos 10 s em torno dele.

Não é falha da seleção. Os cães circulam pelo cômodo quase o tempo todo, e quase não existe momento com gato sem nenhum cão por perto. O desbalanceamento descreve a residência observada, e quem usar a base deve tratá-lo como característica do material, não como ruído a corrigir.

## 6. Limitações conhecidas

1. **Sentado e deitado não são separáveis** nesta geometria de captura (Seção 5.1).
2. **Poodle e gato branco não são distinguíveis** por aparência (Seção 5.2).
3. **Um único ambiente e quatro animais.** A base serve para avaliar métodos nas condições em que operariam, não para treinar modelos que generalizem para outras residências.
4. **Enquadramento.** Em uma das gravações mais longas, 61 % das caixas delimitadoras encostam na borda do quadro. O animal permanece a maior parte do tempo junto à borda inferior da cena, região em que o erro de identificação de espécie se concentra.
5. **Dois dias de coleta.** Todo o material publicado vem de duas sessões: 27 de setembro de 2026, à tarde, com luz natural (35 gravações), e 28 de junho de 2026, à noite, com luz artificial (5 gravações).

## 7. Qualidade da anotação automática

Medida sobre 38 situações com animal confirmado, comparando o registro produzido em tempo real com a inspeção visual:

| Dimensão | Acertos | % | IC 95 % (Wilson) |
|---|---:|---:|---|
| Detecção de presença | 38 / 38 | 100,0 | 90,8 – 100 |
| Identificação de espécie | 24 / 38 | 63,2 | 47,3 – 76,6 |
| Estimativa de postura | 16 / 38 | 42,1 | 27,9 – 57,8 |

A identificação de interação com as zonas foi avaliada em separado, sobre 44 episódios inspecionados, dos quais 39 corresponderam a interações efetivas, precisão de 0,886.

**Esses números caracterizam o sistema de aquisição, não os rótulos publicados.** Os rótulos desta base vêm da inspeção visual descrita na Seção 3, e não do registro automático.

O intervalo de confiança adotado é o de Wilson, apropriado a proporções sobre amostras pequenas; a aproximação normal produziria, nesse regime, intervalos irreais.
