# Edito Drone — análise do sistema e plano de evolução

> **Base:** commit `7f70879` (29/11/2026) e os dados reais dos voos `capturas\saopedro-saquarema` (34 takes originais da DJI) e `trilhao_padroeira` (33 takes reencodados).
> **Escopo:** só análise e planejamento — nada foi implementado. O roteiro anterior (fases 1–2 feitas, 3–4 pendentes) está incorporado: a antiga Fase 3 virou a **Fase C** e a antiga Fase 4 virou a **Fase G**.

## Sumário

1. [Resumo](#1-resumo)
2. [O que o sistema entrega hoje](#2-o-que-o-sistema-entrega-hoje)
3. [Diagnóstico com os voos reais](#3-diagnóstico-com-os-voos-reais)
4. [Melhorias nas ferramentas atuais](#4-melhorias-nas-ferramentas-atuais)
5. [Ferramentas novas](#5-ferramentas-novas)
6. [Plano de implementação](#6-plano-de-implementação)
7. [Como medir o acerto](#7-como-medir-o-acerto)
8. [Riscos e o que não fazer agora](#8-riscos-e-o-que-não-fazer-agora)
- [Apêndice A — telemetria encontrada nos MP4 da DJI](#apêndice-a--telemetria-encontrada-nos-mp4-da-dji)
- [Apêndice B — números dos dois voos](#apêndice-b--números-dos-dois-voos)

---

## 1. Resumo

O Edito Drone já fecha o ciclo inteiro — triagem automática, cor, recorte 9:16, montagem cortada na batida e
entrega pronta para Reels e YouTube — sem tocar nos originais e com uma interface local simples. A base é boa e
vale preservar: cache da análise, aceleração por hardware testada de verdade, cor tratada com rigor (BT.709),
cortes sempre na batida e escolha cena↔música por otimização.

Os dados dos dois voos já processados mostram onde o acerto trava:

1. **A nota não separa as cenas boas.** Em Saquarema as 34 cenas aprovadas ficaram entre 8,2 e 9,7. Exposição,
   estabilidade e suavidade dão quase o mesmo valor para todas; quem decide o ranking (e o gancho) é saturação de
   cor e "nitidez" — que mede a textura da paisagem, não o foco.
2. **Voo para frente parece parado.** O take `…_0120` foi medido como quase imóvel (0,4 % do quadro por segundo);
   a telemetria do próprio arquivo mostra o drone a ~15 m/s (≈ 54 km/h) a 62 m de altura. A análise de imagem só
   enxerga o quadro deslizando de lado — avanço, recuo e giro ficam de fora — e isso contamina o casamento com a
   música e o speed ramp.
3. **Cada arquivo vira uma cena só.** O detector de cortes achou 1 corte em 67 arquivos; tomadas de até 50 s com
   várias manobras contam como um bloco.
4. **Rodar a triagem de novo quebra vínculos.** Os IDs são renumerados (0 de 34 cenas iguais entre as duas
   triagens de Saquarema): seleções e recortes manuais se perdem e "Gerar outra versão" passa a evitar as cenas
   erradas.
5. **A telemetria da DJI está nos arquivos e não é usada:** GPS, altitude, velocidade, balanço de branco, ISO e
   atitude do gimbal, quadro a quadro.
6. **Seu jeito de filmar ainda não é suportado:** suas anotações pedem D-Log M e conform 30 → 24 fps; o sistema
   assume perfil Normal e sai sempre em 29,97 fps. Arquivos renomeados (Trilhão) também quebram a ordem do voo e
   aparecem todos com o mesmo nome na tela.

**Plano proposto** — 8 fases; as três primeiras atacam diretamente acerto e controle:

| Fase | Foco | Esforço | Prioridade |
|---|---|---|---|
| A | Fundamentos e correções rápidas | 8–11 dias | fazer primeiro |
| B | Enxergar o voo: telemetria, movimento real, manobras, nota v2 | 12–17 dias | alta |
| C | Controle: planejar ≠ renderizar, storyboard, prévia (antiga Fase 3) | 15–20 dias | alta |
| D | Montagem mais musical | 12–17 dias | média |
| E | Cor, marca e entrega | 10–15 dias | média |
| F | Recorte 9:16 inteligente | 7–11 dias | média |
| G | IA e aprendizado com as suas escolhas (antiga Fase 4) | 7–11 dias | opcional |
| H | Extras sob demanda | 18–28 dias | escolher um a um |

Dias = trabalho focado de uma pessoa, incluindo testar nos voos reais (escala na seção 4).
**Núcleo (A–F): ~64–91 dias.** O primeiro mês (Fase A + maior parte da B) concentra o maior salto de acerto.

---

## 2. O que o sistema entrega hoje

### 2.1 Ferramentas

| Etapa | Comando · aba | Módulo | O que faz | Saídas em `_saida\` |
|---|---|---|---|---|
| 1. Triagem | `triagem` · Triagem | `triagem.py`, `contato.py` | Decodifica uma versão de 480 px a ~15 fps (QSV/D3D11/CPU) e mede por quadro brilho, contraste, nitidez (Laplaciano), cor (Hasler–Süsstrunk) e movimento global (correlação de fase). Corta as pontas por arranque/parada, descarta trechos tremidos, borrados, rápidos, com solavanco ou escuros, dá nota 0–10 e guarda uma curva de qualidade a cada 0,25 s. | `triagem\triagem.json`, `contact_sheet.jpg`, `cache\` (medições + miniaturas 1/s) |
| 2. Cor | `cor` · Cor | `cor.py`, `cor_preview.py` | 4 looks (neutro, natural, quente, dramático) + LUT `.cube` com mistura; folha comparativa em quadros reais e clipe antes/depois. Normalização de brilho só na comparação. | `cor\` |
| 3. Recorte 9:16 | `vertical` · Recorte 9:16 | `vertical.py` | Saliência (resíduo espectral + contraste de cor), modos fixo/seguir/centro, ajuste manual arrastando. | `vertical\enquadramento.json`, folha, takes 9:16 |
| Música | (interno) | `ritmo.py` | BPM e batidas (librosa), compasso 4/4 estimado, energia RMS, trecho mais forte alinhado a compassos, grade de cortes com planos entre o mínimo e o máximo. | — |
| 4. Gerar vídeo | `reels`, `youtube` · Gerar vídeo | `montagem.py` | Ranking (nota, uma cena por arquivo, sem cenas parecidas), casamento movimento↔energia da música (algoritmo húngaro), melhor pedaço de cada cena pela curva, speed ramp opcional, título com fade, fade final, áudio a −14 LUFS, versões v2, v3… evitando cenas já usadas. | `final\*.mp4` + capa; `reels\` ou `youtube\<música>\` (planos limpos, storyboard, `montagem.json`) |
| 5. Takes soltos | `takes` · Takes soltos | `takes.py` | Um arquivo por cena, com cor e enquadramento. | `takes\` |
| Interface | `Edito Drone.bat` | `app.py`, `web\` | Servidor Flask só em 127.0.0.1; roda os comandos do CLI um por vez com barra de progresso; incluir/tirar cena com um clique; ajuste do recorte; players dos resultados. | — |

Tamanho: ~3,3 mil linhas de Python e ~0,8 mil de interface web; dependências enxutas (ffmpeg, OpenCV, numpy,
librosa, scipy, PySceneDetect, Pillow, Flask).

### 2.2 Fluxo

```
pasta do voo (.MP4 originais, só leitura)
   │
   ▼
[triagem] ──► cache\ (medições por quadro + miniaturas 1/s)
   │          triagem.json (cenas, notas, curvas) + contact sheet
   ├──► [cor]      comparação de looks/LUT, antes/depois
   ├──► [vertical] enquadramento.json (recorte 9:16)
   ├──► [takes]    um arquivo por cena
   ▼
música ──► [ritmo] BPM, batidas, energia, trecho
   │
   ▼
[montagem] ranking ─► grade de cortes ⇄ casamento cena↔música ─► melhor pedaço
           ─► render por plano (recorte + cor + título) ─► áudio −14 LUFS ─► junção
   │
   ▼
final\*.mp4 + capa      reels\ ou youtube\<música>\ (planos limpos, storyboard, montagem.json)
```

### 2.3 Pontos fortes (preservar)

- **Não destrutivo:** originais só lidos; tudo vai para `<voo>\_saida`.
- **Cache inteligente:** medições por arquivo (chave: tamanho + data + versão da análise). Re-triar com outros
  limites leva segundos, e as miniaturas 1/s já servem para o scrub da Fase C.
- **Vídeo bem tratado:** encoder e decoder por hardware testados de verdade; rotação aplicada no filtro com
  `display_rotation 0`; metadados BT.709 gravados no próprio bitstream (QSV/AMF ignoram as flags); cor aplicada
  depois do recorte (mais rápido, mesmo resultado).
- **Ritmo:** todo corte cai na batida; grupos de 2/4/8 batidas; planos curtos nas partes fortes; posições
  arredondadas em quadros sem deriva.
- **Escolha ótima:** casamento cena↔trecho da música por atribuição ótima (scipy), com custo de cronologia e de
  material disponível.
- **Reversível:** pontas cortadas aparecem como cenas "fora", com o motivo; um clique reativa.
- **Versões reprodutíveis:** a v1 é sempre igual para as mesmas opções; v2, v3… usam semente própria.
- **Código pequeno e legível**, comentado em português.

---

## 3. Diagnóstico com os voos reais

Cada achado traz a evidência e o efeito no resultado. Os IDs (D1…) são citados nas melhorias.

**D1 — A nota não discrimina entre as cenas boas.**
Saquarema: 34 cenas aprovadas, notas 8,2–9,7. Componentes: exposição 1,00 em todas; estabilidade 0,93–0,99;
suavidade 0,82–0,99; contraste 0,72–1,00. Só variam de verdade **cor** (0,31–0,99) e **nitidez** (0,14–1,00).
*Efeito:* o ranking e o gancho tendem a favorecer a cena mais saturada e com mais textura (cidade e vegetação
ganham de mar e céu, mesmo perfeitamente nítidos), porque a variância do Laplaciano mede o detalhe da paisagem,
não o foco.

**D2 — Voo para frente é medido como "parado".**
Take `DJI_20260830171001_0120_D` (cena c035): a triagem mediu 0,4 %/s. A telemetria do mesmo arquivo mostra
~7 m/s para o norte e ~13 m/s para o leste (≈ 15 m/s, ≈ 54 km/h) a ~62 m de altura — confirmado pelo
deslocamento do GPS (~170 m em 12 s). A correlação de fase só mede translação do quadro; avanço e recuo (o quadro
"expande"), giro e parallax escapam.
*Efeito:* (a) no casamento com a música, um voo rápido vai para a parte calma; (b) com speed ramp ligado, ele seria
acelerado 2× por ser "lento" (< 1 %/s); (c) o corte "parado antes de mover" pode tirar o começo de um take que
começa avançando e depois gira; (d) o componente movimento da nota fica ~0,8 em quase tudo (mediana de 0,75 %/s
em Saquarema).

**D3 — Uma cena por arquivo; tomadas longas viram um bloco.**
O PySceneDetect achou **1 corte em 67 arquivos** (dentro de um take de drone não há cortes). Em Saquarema,
34 arquivos → 34 cenas boas, de 4,7 s a 49,7 s. A montagem usa uma cena por arquivo antes de repetir.
*Efeito:* uma tomada com três manobras boas rende no máximo um plano, e o "melhor pedaço" (escolhido por
estabilidade e nitidez) não sabe onde está o clímax — por exemplo, o fim de uma revelação.

**D4 — Limites absolutos fora da escala do Mini 4 Pro.**
Tremor nas cenas de Saquarema: mediana 0,01 %, máximo 0,02 %; o limite é 0,30 % (15–30× acima). No Trilhão
(material reencodado), o mesmo limite foi o filtro de qualidade que mais descartou (15 trechos com "tremido").
*Efeito:* no material do gimbal o filtro nunca atua e os componentes de estabilidade e suavidade saturam em ~1;
em outras fontes ele corta forte.

**D5 — Re-triar desfaz o trabalho manual e confunde as versões.**
Os IDs são sequenciais (c001, c002…). Entre as duas últimas triagens de Saquarema (18:35 e 21:06), **0 de 34**
cenas manteve o mesmo (arquivo, início); no Trilhão, 15 de 46. O recorte manual é procurado pela chave
(arquivo, início, fim) e o "evitar cenas já usadas" pelos IDs gravados nos `montagem.json` — e os três vídeos de
Saquarema (19:26–19:49) e o `enquadramento.json` (19:47) são anteriores à triagem atual.
*Efeito:* seleções manuais voltam ao automático (o README avisa, a tela não), recortes manuais somem em silêncio e
"Gerar outra versão" evita cenas erradas.

**D6 — Arquivos renomeados quebram a ordem e a identificação.**
Trilhão (`trilhao_padroeira-1 … -33.mp4`): a ordem usada é 1, 10, 11, …, 19, 2, 20…; o nome curto procura o
padrão da DJI (`_0123_`) e cai no plano B, mostrando `trilhao_padroe` para os 33 arquivos (cards, contact sheet,
storyboard).
*Efeito:* "ordem do voo" e o termo cronológico do casamento ficam errados; não dá para distinguir os arquivos na
tela.

**D7 — Igualar o brilho só existe na comparação de cor.**
`--normalizar` existe só no comando `cor`; Reels, YouTube e takes usam gama 1,0. Brilho médio das cenas aprovadas:
101–147 (Saquarema) e 92–137 (Trilhão).
*Efeito:* saltos de exposição entre planos seguidos no vídeo final.

**D8 — A telemetria da DJI está nos arquivos e é ignorada.**
Todo MP4 original do Mini 4 Pro tem a trilha `djmd` ("DJI meta", protobuf `dvtm_Mini4_Pro.proto`, ~370 bytes
por quadro). A decodificação preliminar ([Apêndice A](#apêndice-a--telemetria-encontrada-nos-mp4-da-dji))
mostra GPS (−22,9239; −42,4855 = Saquarema), altitude (~62 m), velocidade norte/leste, temperatura de cor
(5735 → 5666 K em 12 s: WB automático variando), ISO 100 e um quatérnio de atitude.
*Efeito:* o sistema tenta adivinhar pela imagem o que o drone já registrou com precisão — e perde de graça a
localização para o título, o tipo de manobra e os alertas de captação.

**D9 — Descompasso com o seu jeito de filmar.**
Suas anotações (`Drone\config cinema drone.txt`) pedem D-Log M, ISO 100, obturador 1/60, WB manual e conform
30 → 24 fps (80 % de câmera lenta). O sistema assume perfil Normal, rotula a LUT oficial "DJI Mini 4 Pro D-Log M to
Rec.709" da sua pasta como "não usar", entrega sempre em 29,97 fps e só tem speed ramp para acelerar.
*Efeito:* quando os voos vierem em D-Log M, a triagem (contraste e cor) e os looks vão errar; o 24p continua sendo
feito à mão.

**D10 — A marca pessoal fica fora do fluxo.**
Há uma vinheta (`WATERMARK INSTA.mp4`, 3 s, 2560×1440) e logos (`icones\`) na pasta Drone; o sistema não aplica
marca d'água nem vinheta.

**D11 — Fricções de operação.**
- Título, subtítulo e música ficam guardados no navegador de forma global: ao trocar de voo, o título do anterior
  continua preenchido.
- A música é analisada de novo a cada mexida no slider de duração e a cada render (sem cache).
- Render interrompido deixa pasta órfã (ex.: `reels\muse-supermassive-black-hole\` só com `clipes\`); as pastas de
  planos de Saquarema já somam ~0,5 GB, o mesmo que os vídeos finais.
- Uma tarefa por vez, sem fila; os vídeos prontos não podem ser comparados nem apagados pela interface.
- Na v1, músicas diferentes tendem a repetir a seleção: no Trilhão, dois Reels gerados antes do casamento com a
  música usaram as mesmas 17 cenas na mesma ordem; o casamento atual mexe só ±0,5 na nota.
- Sem testes automatizados; dependências sem versão fixa; `opencv-python` e `opencv-python-headless` instalados
  juntos no `.venv` (conflito conhecido).

---

## 4. Melhorias nas ferramentas atuais

**Escala de esforço** — dias de trabalho focado de uma pessoa, incluindo testar nos voos reais:

| Tamanho | Dias |
|---|---|
| P | até 1 |
| M | 2–3 |
| G | 4–6 |
| GG | 7 ou mais |

Com o Claude Code escrevendo a maior parte do código, a programação encolhe; validar com voos reais e ajustar ao
seu olho continua com o mesmo peso.

Colunas: **Acerto** = quanto melhora a escolha/montagem automática; **Prática** = quanto poupa trabalho ou cliques
(●●● alto, ●● médio, ● baixo, — nenhum).

### 4.1 Triagem

| ID | Melhoria | Resolve | Acerto | Prática | Esforço |
|---|---|---|---|---|---|
| TR1 | **Movimento completo pela imagem:** fluxo óptico esparso (Lucas–Kanade) + `estimateAffinePartial2D` com RANSAC por quadro → deslizamento, giro **e escala** (avanço/recuo). A correlação de fase vira reserva. | D2 | ●●● | ● | M |
| TR2 | **Usar a telemetria quando existir** (velocidade real, subida/descida, giro, inclinação do gimbal) como fonte principal do movimento — ver N1. | D2, D8 | ●●● | ● | P–M |
| TR3 | **Segmentar por manobra:** pontos de mudança nas séries de movimento quebram tomadas longas em cenas ("avança" → "gira" → "sobe"). PySceneDetect só para material editado (hoje custa CPU e achou 1 corte em 67 arquivos). | D3 | ●●● | ●● | M |
| TR4 | **Nota v2:** componentes relativos ao voo (percentil) para separar as boas; nitidez como **foco** (quadro vs. melhor quadro do próprio take), não textura; novos componentes — área estourada/empastada (histograma), força do ponto de interesse (saliência já calculada no 9:16), tipo de manobra; pesos num arquivo de configuração, calibrados com o gabarito (N3). | D1 | ●●● | ● | M |
| TR5 | **Limites adaptativos:** tremor e solavanco medidos como desvio da mediana do próprio voo (MAD), com piso absoluto; os valores atuais viram teto. | D4 | ●● | ● | P |
| TR6 | **IDs estáveis e edições preservadas:** marcar o que foi escolhido à mão; ao re-triar, reaplicar seleção, ★, ajustes e recorte por sobreposição de tempo no mesmo arquivo; `montagem.json` grava (arquivo, trecho) e o "evitar cenas usadas" compara por sobreposição. Avisar na tela o que mudou. | D5 | ●● | ●●● | M |
| TR7 | **Ordem real do voo:** `creation_time` do MP4, com desempate por ordenação natural do nome (1, 2, …, 10); nome curto robusto (número final do nome; senão, a posição). | D6 | ●● | ●● | P |
| TR8 | **Triagem mais rápida:** reduzir para ~15 fps dentro do ffmpeg (hoje todos os quadros são convertidos e enviados ao Python, que descarta metade); nº de tarefas pelo nº de núcleos. | — | — | ●● | P |
| TR9 | **Alertas de captação:** WB automático variando, ISO alto, take curto demais, manobra rápida demais (alimenta o relatório N8). | D8, D9 | ● | ●● | P (com N1) |
| TR10 | **Triagem interativa** (antiga Fase 3): scrub ao passar o mouse (miniaturas 1/s já em cache), player do trecho, ajuste de início/fim, ★ obrigatória / ⛔ nunca usar, ordenar por nota, tempo ou manobra. | D11 | ●● | ●●● | M–G |

### 4.2 Música

| ID | Melhoria | Resolve | Acerto | Prática | Esforço |
|---|---|---|---|---|---|
| MU1 | **Cache da análise** (caminho + tamanho + data) e lista das músicas já analisadas, com BPM e energia. | D11 | — | ●● | P |
| MU2 | **Estrutura da música:** seções (intro, verso, refrão, drop) por novidade espectral e matriz de recorrência (librosa), compasso real verificado; o trecho começa em início de seção e termina em fim de frase (8/16 compassos) — fade só quando não houver final natural. | — | ●●● | ● | M |
| MU3 | **Acentos:** ataques fortes (drop, virada) recebem cortes e o gancho; o "agito" passa a vir da energia e da densidade de ataques do trecho, não só do BPM. | — | ●● | ● | M |
| MU4 | **Forma de onda na interface**, com batidas, seções e o trecho sugerido arrastável. | — | ● | ●●● | M |

### 4.3 Montagem

| ID | Melhoria | Resolve | Acerto | Prática | Esforço |
|---|---|---|---|---|---|
| MO1 | **Planejar ≠ renderizar** (antiga Fase 3): o plano (`montagem.json`) vira documento editável; o render só lê o plano. | — | ● | ●●● | M |
| MO2 | **Storyboard reordenável:** arrastar, trocar cena (com sugestões do ranking), travar plano, duração em batidas, "regerar só o que não está travado". | — | ●● | ●●● | G |
| MO3 | **Prévia rápida** em 540p (preset ultrarrápido, com música) antes do render final. | — | — | ●●● | M |
| MO4 | **Continuidade de movimento:** termo no custo do casamento que evita inversão brusca de direção entre planos seguidos e alterna planos abertos e fechados. | D2 | ●● | — | P–M |
| MO5 | **Variedade de manobras:** não repetir três órbitas seguidas; abrir com revelação ou avanço. | D3 | ●● | — | P (após N2) |
| MO6 | **Gancho por impacto:** movimento + ponto de interesse + contraste nos primeiros 1–2 s, começando no início da manobra (hoje é só a maior nota). | D1 | ●●● | — | P |
| MO7 | **Melhor pedaço por manobra:** revelação termina no fim do tilt, órbita pega o meio, avanço pega a parte constante. | D3 | ●● | — | P (após N2) |
| MO8 | **Velocidade:** speed ramp decidido pelo movimento real; câmera lenta em takes de 60/100 fps; saída em 24/25/30 fps e conform 30 → 24 opcional. | D2, D9 | ●● | ●● | M |
| MO9 | **Cache de planos renderizados** (assinatura: arquivo, trecho, recorte, cor, formato) + 2 planos em paralelo. | — | — | ●●● | M |
| MO10 | **Render seguro:** trabalhar numa pasta temporária e trocar no fim; limpar órfãos. | D11 | — | ●● | P |
| MO11 | **Transições opcionais** no acento (flash curto, whip/zoom blur, fusão em música calma); o corte seco continua padrão. | — | ● | ● | M–G |
| MO12 | **Variedade entre vídeos do mesmo voo:** música nova penaliza de leve as cenas já usadas em vídeos marcados como postados. | D11 | ●● | ●● | P |

### 4.4 Cor

| ID | Melhoria | Resolve | Acerto | Prática | Esforço |
|---|---|---|---|---|---|
| CO1 | **Fluxo D-Log M / HLG:** detectar (metadado da DJI, se trouxer o modo de cor; senão 10 bits + histograma comprimido), aplicar a LUT oficial D-Log M → Rec.709 como conversão **antes** do look e medir a triagem já convertida. | D9 | ●●● | ●● | M |
| CO2 | **Igualar exposição nos vídeos finais** reaproveitando `gamas_normalizacao` e `ajuste_exposicao` (hoje só na comparação), ligado por padrão. | D7 | ●● | ●● | P |
| CO3 | **Igualar balanço de branco** entre planos (cinza médio das miniaturas ou Kelvin da telemetria). | D7, D8 | ●● | ● | M |
| CO4 | **Prévia de look instantânea:** um quadro por clique na interface, em vez de gerar uma folha. | — | — | ●● | M |
| CO5 | **Sugestão de look** pelo contexto (golden hour pelo Kelvin, pela hora e pela posição do sol via GPS). | D8 | ● | ● | P (após N1) |

### 4.5 Recorte 9:16

| ID | Melhoria | Resolve | Acerto | Prática | Esforço |
|---|---|---|---|---|---|
| RC1 | **Detector de objetos leve** (pessoas, motos, carros, barcos) em ONNX, combinado com a saliência: mantém o sujeito no quadro — essencial em eventos como o Trilhão. | — | ●●● | ●● | G |
| RC2 | **Espaço à frente:** deslocar a janela no sentido do movimento. | D2 | ●● | — | P |
| RC3 | **Editor de keyframes** do recorte com scrub (hoje a interface só ajusta um x fixo). | — | ● | ●● | M |
| RC4 | **Proporção real do arquivo** na interface (hoje fixa em 4K 16:9) e saídas 4:5 / 1:1 para o feed. | — | ● | ●● | P |

### 4.6 Entrega, título e capa

| ID | Melhoria | Resolve | Acerto | Prática | Esforço |
|---|---|---|---|---|---|
| EN1 | **Presets de destino:** Reels/Shorts/TikTok (9:16, até 3 min — hoje o limite é 60 s), Feed 4:5, 1:1, YouTube 4K/1080; 24/25/30 fps. | D9 | — | ●●● | M |
| EN2 | **Capa inteligente:** melhor quadro (nitidez + ponto de interesse + cor) com título e prévia do recorte do grid. | — | ● | ●● | P–M |
| EN3 | **Zonas seguras** de Reels/Shorts na prévia e no posicionamento do título. | — | — | ●● | P |
| EN4 | **Modelos de título** (mínimo, cinematográfico, legenda inferior) e **local automático** pelo GPS ("Saquarema · RJ"), sem internet. | D8 | — | ●● | M |

### 4.7 Interface e operação

| ID | Melhoria | Resolve | Acerto | Prática | Esforço |
|---|---|---|---|---|---|
| UI1 | **Ajustes por voo** (título, música, look) em `_saida\projeto.json`, não no navegador. | D11 | — | ●●● | P |
| UI2 | **Configurações** (pastas de voos, músicas, LUTs, logo, fontes) num arquivo/página, sem caminhos fixos no código. | — | — | ●● | P |
| UI3 | **Fila de tarefas** e "gerar pacote" (Reels + YouTube + capa + takes de uma vez). | D11 | — | ●●● | M |
| UI4 | **Progresso estruturado** (eventos JSON em vez de ler o log por regex), com tempo restante. | — | — | ●● | P |
| UI5 | **Vídeos prontos:** comparar versões lado a lado, marcar a escolhida/postada, apagar versões, "liberar espaço". | D11 | ● | ●●● | P–M |
| UI6 | **Servidor local mais fechado:** conferir o cabeçalho Host (evita DNS rebinding) e aceitar só áudio em `/api/musica`. | — | — | ● | P |

### 4.8 Engenharia

| ID | Melhoria | Resolve | Acerto | Prática | Esforço |
|---|---|---|---|---|---|
| EG1 | **Testes:** funções puras (grade de cortes, corte das pontas, melhor pedaço, casamento, expressões do ffmpeg) + regressão da triagem a partir do cache (segundos, sem decodificar vídeo). | — | ●● | ● | M |
| EG2 | **Refatoração leve:** `projeto.py` para ler/gravar os JSONs com versão de schema e migração; tornar públicas as funções usadas entre módulos (`_chave`, `_slug`, `carregar_triagem`); dividir `montagem.executar` (~165 linhas). Pré-requisito de MO1. | — | — | ● | M |
| EG3 | **Higiene:** versões fixadas (lock), um só pacote OpenCV, `checar` cobrindo librosa/scipy/flask, log de cada tarefa salvo em `_saida\logs\`. | D11 | — | ● | P |

---

## 5. Ferramentas novas

| ID | Ferramenta | O que faz | Por que encaixa | Esforço |
|---|---|---|---|---|
| N1 | **Telemetria DJI** | Lê a trilha `djmd` sem decodificar o vídeo (segundos por arquivo): GPS, altitude, velocidade, gimbal, WB e ISO por quadro; cache junto da triagem. | Base de TR2, TR9, N2, CO3, CO5, EN4, N8 e N9. Os dados já estão em todo original. | P (spike) + M |
| N2 | **Classificador de manobras** | Rotula cada cena: avanço, recuo, subida, descida, giro, órbita, revelação (tilt), top-down, lateral, pairando, hyperlapse. | Variedade, gancho, melhor pedaço e filtros na triagem ("só órbitas"). | M |
| N3 | **Gabarito e laboratório de acerto** | Registra as suas escolhas (incluir/tirar, ★, ajustes, reordenações, versão postada) e mede a triagem contra elas; reavalia pesos em segundos sobre o cache. | Transforma "ficou melhor" em número; calibra TR4 e treina N5. | M |
| N4 | **Embeddings visuais e nota estética** | Vetor CLIP/SigLIP (ONNX) por miniatura 1/s: cenas parecidas de verdade (melhor que o histograma de cor atual), busca por texto ("pôr do sol", "igreja") e componente estético na nota. | Antiga Fase 4. | G |
| N5 | **Nota personalizada** | Modelo simples (regressão/ranking) que aprende com o gabarito o que você prefere. | Antiga Fase 4. | M |
| N6 | **Marca d'água e vinheta** | Logo PNG (posição, opacidade, tamanho) e vinheta de abertura/encerramento adaptada a cada formato (a sua é 16:9). | Você já tem os arquivos. | P–M |
| N7 | **Importador do cartão SD** | Copia do cartão para pastas por data e local (GPS), ignora duplicados e guarda os `.LRF` (versões leves que a DJI grava junto, se houver) como proxy. | Começa o fluxo sem trabalho manual; acelera triagem e scrub. | M |
| N8 | **Relatório do voo** | % aproveitado, motivos de descarte, WB/ISO, manobras rápidas ou com tranco; dicas com base nas suas anotações de captação. | Fecha o ciclo filmagem → edição. | P–M |
| N9 | **Mapa do voo** | Trajeto GPS animado (abertura do vídeo do YouTube ou miniatura no canto). | Material de YouTube; usa N1. | M–G |
| N10 | **Hyperlapse** | Acelera tomadas longas e estáveis (8–20×) com mistura de quadros. | Estilo comum em drone; aproveita takes longos que hoje sobram. | P–M |
| N11 | **Legenda e hashtags** (opcional) | Texto do post, hashtags e título/descrição/capítulos do YouTube via API do Claude, a partir de miniaturas, local e data. | Prático; opt-in (envia miniaturas para a API). | P–M |
| N12 | **Exportar linha do tempo** | FCPXML/OTIO com os originais, entradas/saídas e a música, para acabar no DaVinci Resolve. | Só se você usar DaVinci/Premiere (o CapCut não importa linha do tempo). | M |
| N13 | **Estabilização extra** | `vidstab` em duas passadas só nos planos escolhidos de material não-DJI. | Resgata takes como os do Trilhão, que hoje caem por "tremido". | M |

---

## 6. Plano de implementação

### 6.1 Princípios

1. **Proteger o trabalho manual antes de mudar a análise** — IDs estáveis primeiro (Fase A).
2. **Medir antes de mexer na nota** — gabarito e regressão pelo cache (A) antes da nota v2 (B).
3. **Mudanças de análise num pacote só** — cada mudança em `VERSAO_ANALISE` obriga a decodificar todos os voos de
   novo; agrupar TR1, TR3 e TR8 numa única versão.
4. **Validar sempre nos dois voos**, em cópias (hardlinks + cache), sem sobrescrever o `triagem.json` real.
5. **Compatibilidade:** `triagem.json` e `montagem.json` antigos continuam abrindo (migração automática).
6. **Dependências pesadas só com ganho comprovado** no gabarito; preferir ONNX Runtime a PyTorch.

### 6.2 Fases

> **Desde 13/12/2026**, o que falta segue [plano-de-acao.md](plano-de-acao.md): as Etapas 1 a 5 substituem as Fases F, G
> e H abaixo.

#### Fase A — Fundamentos e correções rápidas · 8–11 dias

> **Status (29/11/2026): implementada.** Validada numa cópia de Saquarema (re-triar com outros limites manteve as
> escolhas e o recorte manuais e os 45 IDs antigos; render cancelado preservou a versão anterior) e com 22 testes
> automáticos (~6 s), incluindo a regressão que reproduz o `triagem.json` dos dois voos a partir do cache.
> Decisão de implementação: em vez de remover o `opencv-python`, ficou só ele (o PySceneDetect exige esse
> pacote) e saiu o `opencv-python-headless`.

| Item | Entrega | Esforço |
|---|---|---|
| TR6 | IDs estáveis; escolhas, ★ e recortes manuais sobrevivem a re-triar; "cenas usadas" por sobreposição | M |
| TR7 | Ordem cronológica/natural e nome curto robusto | P |
| CO2 | Exposição igualada nos vídeos finais | P |
| MU1 | Cache da música | P |
| UI1 | Ajustes por voo | P |
| MO10 · EG3 · UI6 | Render seguro, limpeza de órfãos, dependências fixadas, OpenCV único, `checar` completo, logs, servidor fechado | P–M |
| EG1 | Testes + regressão pelo cache | M |
| N3 (parte 1) | Começar a registrar as suas escolhas, para o gabarito ir enchendo | P |

*Pronto quando:* re-triar Saquarema mantém seleções e recortes manuais; o Trilhão aparece na ordem 1, 2, 3…; os
testes rodam em menos de 1 minuto.

#### Fase B — Enxergar o voo · 12–17 dias

> **Status (29/11/2026): implementada**, validada em cópias dos dois voos (hardlinks; os `triagem.json` reais não
> foram tocados) e com 30 testes automáticos.
> - **N1:** leitor próprio da trilha `djmd` (protobuf mínimo em Python, sem dependência nova; o telemetry-parser
>   não foi necessário), ~0,3 s por arquivo, com cache. Campos confirmados: velocidade N/L/baixo, altura, rumo e
>   inclinação da aeronave, inclinação do gimbal, GPS, Kelvin e ISO (ver docstring de `telemetria.py`). O rumo do
>   gimbal tem um deslocamento próprio por voo e não é usado.
> - **TR1 · TR8:** fluxo óptico + similaridade (deslizamento, giro, escala); o ffmpeg descarta os quadros pulados;
>   PySceneDetect só sem telemetria; tarefas em paralelo pelo nº de núcleos. Saquarema inteiro em 144 s.
>   Decisão: tremor e solavanco continuam pela correlação de fase — nos dois voos ela é bem menos ruidosa que a
>   translação do fluxo óptico.
> - **TR3 · N2:** manobra por quadro (telemetria; imagem como reserva), tomadas divididas onde a manobra muda
>   (≥ 3 s). Órbita = deslocamento lateral girando para dentro da curva (raios de 60–310 m nos voos reais).
> - **TR4 · TR5:** nota v2 com pesos em `dronetools/pesos_nota.json`; limites adaptativos com piso calibrado
>   (0,20 % / 30 %/s²) — com "mediana + 6 desvios" puro, o entardecer sobre a água virava "tremido".
> - **TR9 · N3 (parte 2):** alertas de captação; laboratório com faixa das notas, manobras, top 5, correlação
>   imagem × telemetria e falsos positivos/negativos contra o gabarito.
>
> *Resultado contra o "pronto quando":* o `0120` sai como **avanço rápido** (15 m/s); notas das aprovadas de
> Saquarema em 5,4–8,5 (p10–p90 6,5–8,2; antes 8,2–9,7), mesmas ~600 s aprovadas; 9 órbitas, revelação e top-down
> reconhecidas. Correlação imagem × telemetria: 0,50 contra a velocidade em m/s (v1: 0,25) e 0,69 contra a
> velocidade angular estimada (v1: 0,61) — abaixo da meta de 0,8, mas a imagem só precisa valer para material sem
> telemetria. O acerto do top-10 contra as suas ★ ainda não dá para medir: não há ★ (Fase C) nem escolhas no gabarito.

| Item | Entrega | Esforço |
|---|---|---|
| N1 | Spike (mapear os campos em 3–4 takes conhecidos; checar se a biblioteca telemetry-parser, do projeto Gyroflow, já lê o Mini 4 Pro) + módulo de telemetria | P + M |
| TR2 | Triagem usa a telemetria quando houver | P–M |
| TR1 · TR8 | Movimento completo pela imagem (reserva para material sem telemetria) + triagem mais rápida — na mesma versão de análise | M |
| TR3 · N2 | Segmentação por manobra e rótulo do tipo de plano | M–G |
| TR4 · TR5 | Nota v2 e limites adaptativos, calibrados no laboratório | M |
| TR9 | Alertas de captação | P |
| N3 (parte 2) | Relatório de acerto contra as suas escolhas | P |

*Pronto quando:* o take `0120` aparece como "avanço rápido"; a velocidade medida pela imagem acompanha a da
telemetria nos takes DJI; as notas das cenas aprovadas se espalham (não mais 8,2–9,7) e o top-10 bate melhor com as
suas ★.

#### Fase C — Controle: planejar e renderizar (antiga Fase 3) · 15–20 dias

> **Status (29/11/2026): implementada**, validada em cópias dos dois voos (triadas na v2; os voos reais não
> foram tocados) e com 46 testes automáticos.
> - **EG2 · MO1:** `projeto.py` (JSONs com versão de schema e migração, edição de cenas); `montagem.py` dividido
>   em `montar_plano` (só planeja) e `renderizar_montagem` (só lê o plano). O plano novo é idêntico ao antigo
>   em todos os casos testados (2 voos × 2 músicas × 2 formatos × v1/v2 × com e sem rampa). Rascunho em
>   `_saida\planos\<formato>.json`; comando `plano` e `--do-storyboard` / `--previa` no CLI.
> - **TR10:** scrub pelas miniaturas 1/s; player com proxy 540p sob demanda (~5 s por take); início/fim pelo
>   player; ★ obrigatória (entra sempre; bônus no ranking) e ⛔ nunca usar; ordenar por voo/nota/manobra;
>   filtro ★. Decisão: o pedaço cortado de uma cena vira cena "fora: cortado à mão" — senão re-triar o traria
>   de volta aprovado; estender um trecho apara as vizinhas.
> - **MO2:** storyboard com arrastar (eventos de ponteiro, funciona com toque), −/+ batidas, trocar cena
>   (sugestões com material para a duração), travar e "Outra versão" só dos não travados.
> - **MO3 · MO9 · UI4:** cache de planos por assinatura (hardlink para `clipes\`), 2 planos em paralelo (3 na
>   prévia), decodificador testado uma vez por tipo de vídeo, progresso estruturado com etapa e tempo restante.
> - **N3:** o laboratório passa a contar as ★ no top-10 e o erro de corte (quanto você move início/fim); o
>   storyboard registra montar/mover/trocar/batidas/travar/regerar no gabarito.
>
> *Resultado contra o "pronto quando"* (Reels de 20 s, Saquarema): reordenar, travar e gerar outra versão só do
> resto funcionam pela interface; prévia 540p em 13–22 s (3 s sem mudanças); render final 38–42 s; mudar só o
> título refez 2 de 13 planos (14 s). Correção de brinde: em janela estreita a barra lateral cobria o conteúdo.

| Item | Entrega | Esforço |
|---|---|---|
| EG2 · MO1 | Refatoração; plano editável | M + M |
| TR10 | Triagem interativa: scrub, player do trecho (proxy 540p sob demanda), início/fim, ★/⛔ | M–G |
| MO2 | Storyboard reordenável | G |
| MO3 | Prévia rápida em 540p | M |
| MO9 · UI4 | Cache de planos, 2 em paralelo, progresso com tempo restante | M |

*Pronto quando:* dá para reordenar, travar 3 planos, gerar outra versão só do resto e ver a prévia em menos de
30 s; mudar só o título não renderiza tudo de novo.

#### Fase D — Montagem mais musical · 12–17 dias

> **Status (30/11/2026): implementada**, validada nas cópias dos dois voos (re-triadas pelo cache em 4–7 s,
> IDs mantidos; os voos reais não foram tocados) com 3 músicas, e com 68 testes automáticos (22 novos).
> - **MU2:** análise da música v2 (cache novo): compasso verificado (3/4 × 4/4 e fase do tempo 1 por ataque +
>   troca de acorde), meio-tempo acima de 160 BPM (Santeria: 185 → 92 BPM), seções pela novidade de Foote na
>   matriz de semelhança dos compassos + saltos de volume, alinhadas à grade de frases; seções parecidas com a
>   mesma letra. Trecho começa em início de seção (drop vale mais) e termina em fim de frase/seção; fade de
>   áudio de ~0,3 s no fim de frase, nenhum quando a música acaba, 1,2 s só se o fim cair no meio da frase.
> - **MU3:** acentos = batida com ataque ≥ 1,8× a mediana de ±2 compassos (no máximo 1 por compasso: 7 a 26
>   por música) + entradas de seção com ≥ 3 dB (o drop). Cortes preferem acento e início de frase; a grade é
>   dividida no drop, que sempre recebe um corte e puxa uma cena de impacto. Agito = BPM + densidade de
>   ataques + energia do trecho.
> - **MO4 · MO5 · MO6 · MO7:** sentido do movimento na tela gravado pela triagem (`fluxo_x`, `zoom`, sem
>   mudar a versão da análise); depois do casamento húngaro, troca de pares minimiza inversões, mesmo take
>   colado e três manobras iguais; o ranking desconta manobra repetida. Gancho por impacto (nota, movimento,
>   interesse, contraste, bônus revelação/avanço) começando no início da manobra; pedaço por manobra
>   (revelação no fim, órbita no meio).
> - **MO8:** saída 30/25/24 fps, conform (30 → 24 = 0,8x, quadro a quadro, sem duplicar) e câmera lenta
>   automática em takes ≥ 50 fps; speed ramp também exige energia baixa.
> - **UI5 · MO12:** vídeos prontos com metadados, comparar lado a lado, teste cego (voto no gabarito), ★
>   postado (cenas de vídeos postados perdem 0,8 por uso em qualquer vídeo novo do voo), apagar versão (postado
>   protegido) e liberar espaço.
> - **MU4:** forma de onda com seções, frases, acentos e drop; trecho arrastável (encaixa no início de frase)
>   e botão para ouvir só o trecho.
>
> *Resultado nos voos de referência* (9 combinações voo × música × formato, plano antigo × novo): o fim do
> trecho caía no meio da frase em 4 de 9 casos, agora em nenhum; 3 manobras iguais seguidas caíram de 0–7 para
> 0 (inclusive no Trilhão, quase todo "avanço"); no YouTube, 5–6 cortes por vídeo caem em início de frase
> (antes 0–4). Planejar leva ~0,1 s. Render final do Reels 30–40 s; a versão 24 fps com conform saiu com 516
> quadros distintos em 21,5 s. *Falta o "pronto quando" de verdade:* o teste cego A/B é seu — a aba Vídeos
> prontos já registra cada voto no gabarito.

| Item | Entrega | Esforço |
|---|---|---|
| MU2 | Estrutura: seções, frases, início e fim musicais | M |
| MU3 | Acentos, gancho no drop, agito pela energia | M |
| MO4 · MO5 · MO6 · MO7 | Continuidade de movimento, variedade de manobras, gancho por impacto, melhor pedaço por manobra | M |
| MO8 | Velocidade: ramp pelo movimento real, câmera lenta, 24/25/30 fps | M |
| UI5 · MO12 | Comparar versões, marcar a postada; variedade entre vídeos do mesmo voo | P–M |
| MU4 | Forma de onda e trecho arrastável | M |

*Pronto quando:* em teste cego A/B você prefere a montagem nova na maioria dos voos; nenhum vídeo termina com fade
no meio de uma frase musical.

#### Fase E — Cor, marca e entrega · 10–15 dias

> **Status (30/11/2026): implementada**, com 30 testes automáticos novos (112 no total) e renders reais numa
> cópia de Saquarema (Reels 9:16 e Feed 4:5; os voos reais e a pasta de vídeos prontos não foram tocados).
> - **CO1:** perfil por take (HLG pela marcação; D-Log M = 10 bits com histograma comprimido; forçável por voo).
>   Conversão para Rec.709 antes do look em todo lugar que lê o original (triagem, player, looks, takes, 9:16,
>   montagem): D-Log M pela LUT oficial da DJI, HLG por tone mapping *mobius* (o *hable* escurecia ~1/3).
>   QuickSync de 10 bits passa a descer como p010. *Sem material D-Log M/HLG seu*, a validação foi com takes
>   sintéticos: um HLG feito de um take Normal volta com brilho 121 × 123 e erro médio de 4/255.
> - **CO3:** ganhos RGB por cena pela temperatura de cor da telemetria (Saquarema: balanço automático de 4.900 a
>   9.600 K), 60% até a mediana do voo; sem telemetria, pelo cinza das miniaturas (Trilhão: ajustes de até ~4%).
> - **N6 · UI2:** marca d'água (PNG, ou imagem/vídeo sobre preto; fundo claro em volta do logo removido), vinheta
>   de abertura/encerramento em qualquer formato (música por baixo), aba Configurações + `drone.py config`
>   (%APPDATA%\Edito Drone\config.json); caminhos fixos saíram do código.
> - **EN1 · EN3:** presets Reels/Shorts/TikTok (até 3 min), Feed 4:5 e 1:1, YouTube 4K/1080; zonas seguras do
>   9:16 no posicionamento de título e marca e por cima da prévia/vídeos prontos.
> - **EN2 · EN4:** capa pelo melhor plano (nota, interesse, foco, cor), do plano limpo, com título e marca; prévia
>   do recorte 3:4 da grade. Modelos de título mínimo/cinematográfico/legenda. Local pelo GPS (município mais
>   próximo) — *falta a base de municípios* (`dronetools/dados/municipios.csv`, lista do IBGE), que depende de
>   download autorizado.
>
> *Pronto quando:* o Reels com logo e vinheta sai sem CapCut (feito: 61 s para um Reels de 22 s com marca,
> título e vinheta). "D-Log M com a mesma cara do Normal" só fica provado com um voo seu em D-Log M.

| Item | Entrega | Esforço |
|---|---|---|
| CO1 | D-Log M/HLG com a LUT oficial | M |
| CO3 | Balanço de branco igualado | M |
| N6 · UI2 | Marca d'água, vinheta e configurações (caminho do logo etc.) | P–M |
| EN1 · EN3 | Presets de destino e zonas seguras | M |
| EN2 · EN4 | Capa inteligente; modelos de título e local automático | M |

*Pronto quando:* um voo em D-Log M sai com a mesma cara de um voo em perfil Normal; um Reels sai com logo e vinheta
sem passar pelo CapCut.

#### Fase F — Recorte 9:16 inteligente · 7–11 dias

| Item | Entrega | Esforço |
|---|---|---|
| RC1 | Detector de objetos + saliência | G |
| RC2 | Espaço à frente do movimento | P |
| RC3 | Editor de keyframes | M |
| RC4 | Proporção real; 4:5 e 1:1 | P |

*Pronto quando:* nos takes do Trilhão a moto não sai do quadro 9:16.

#### Fase G — IA e aprendizado (antiga Fase 4, opcional) · 7–11 dias

| Item | Entrega | Esforço |
|---|---|---|
| N4 | Embeddings, cenas parecidas, busca por texto, componente estético | G |
| N5 | Nota personalizada | M |
| N11 | Legenda e hashtags (opt-in) | P–M |

*Pronto quando:* o gabarito mostra ganho mensurável sobre a nota v2 — senão, não adotar.

#### Fase H — Extras sob demanda · 18–28 dias no total

Escolher um a um: N7 importador (M) · N8 relatório do voo (P–M) · N10 hyperlapse (P–M) · N9 mapa do voo (M–G) ·
N13 estabilização (M) · N12 exportar linha do tempo (M) · UI3 fila e pacote (M) · MO11 transições (M–G) ·
CO4 prévia de look (M) · CO5 sugestão de look (P).

### 6.3 Ordem e dependências

```
A ──► B ──► D
│     ├───► F   (RC2 usa o movimento real)
│     └───► G   (N5 usa o gabarito)
├───► C         (independente de B)
└───► E         (CO3, CO5 e EN4 ficam melhores com N1)
```

- **Caminho recomendado:** A → B → C → D → E → F → G, com H sob demanda.
- **Se o controle manual for mais urgente que o acerto automático:** A → C → B (B e C só dependem de A).
- **Encaixáveis a qualquer momento:** N6 (marca d'água e vinheta), UI3 (fila), N10 (hyperlapse).

### 6.4 Ganhos rápidos (até ~1 dia cada)

| Item | Ganho |
|---|---|
| TR7 ordem real e nome curto | o Trilhão volta a ter ordem e nomes distinguíveis |
| CO2 exposição igualada | fim dos saltos de brilho entre planos |
| MU1 cache da música | a interface responde na hora ao mexer na duração |
| UI1 ajustes por voo | acaba o risco de título de um voo em outro |
| TR5 limites adaptativos | o filtro de tremor passa a valer para o gimbal |
| MO6 gancho por impacto | abertura mais forte já com os dados atuais |
| N1 spike | tira o risco da Fase B em 1 dia |

### 6.5 Matriz ganho × esforço

| | Esforço baixo (P) | Esforço médio/alto (M–G) |
|---|---|---|
| **Ganho alto** | TR7, CO2, MU1, UI1, TR5, MO6, MO12, spike N1 | TR1, TR3 + N2, TR4, TR6, N1, N3, MO1–MO3, MU2, CO1, RC1 |
| **Ganho médio** | RC2, RC4, EN3, MO10, EG3, UI6 | MU3, MO4, MO8, MO9, CO3, EN1, EN4, N6, UI3, UI5, EG1 |
| **Ganho incerto ou baixo** | CO5 | N4, N5, N9, N12, N13, MO11 |

---

## 7. Como medir o acerto

"Mais certeiro" precisa virar número; senão cada ajuste de peso é chute.

- **Gabarito por voo** (`_saida\triagem\escolhas.jsonl`, só acrescenta linhas): cada incluir/tirar, ajuste de
  início/fim, ★/⛔, reordenação no storyboard e versão marcada como postada. Fica fora do `triagem.json`, então
  sobrevive a re-triar.
- **Métricas da triagem**
  - falsos positivos: cenas que o sistema aprovou e você tirou;
  - falsos negativos: descartadas que você reativou (inclui pontas cortadas);
  - acerto do topo: quantas das suas ★ estão entre as 10 maiores notas;
  - erro de corte: quanto você moveu início/fim, em segundos.
- **Métricas da montagem**
  - % de planos trocados ou reordenados antes do render;
  - quantas vezes "Gerar outra versão" foi usado até aceitar;
  - preferência em teste cego A/B (a interface mostra duas versões sem dizer qual é a nova).
- **Laboratório:** script que reaplica `avaliar()` sobre o cache de todos os voos com outros pesos e limites e
  imprime as métricas — segundos por voo, sem decodificar vídeo. Toda mudança de nota passa por ele antes de virar
  padrão.
- **Movimento:** correlação entre a velocidade medida pela imagem (atual e TR1) e a da telemetria nos takes DJI.

Metas sugeridas para o fim da Fase B: ≥ 7 das suas ★ no top-10; falsos positivos < 10 %; correlação
imagem × telemetria > 0,8.

---

## 8. Riscos e o que não fazer agora

| Risco | Mitigação |
|---|---|
| A trilha `djmd` não é documentada e pode mudar com firmware | Spike com voos conhecidos; campos validados por teste; TR1 sempre como reserva; material reencodado (Trilhão) não tem a trilha |
| Mudar a análise recalcula o cache de todos os voos | Agrupar as mudanças numa versão; deixar rodar em segundo plano |
| IA pesada (PyTorch passa de 1 GB) e lenta no CPU | ONNX Runtime, miniaturas 1/s; adotar só com ganho no gabarito |
| Detectores tipo YOLO têm licença AGPL | OK para uso pessoal; para distribuir, preferir modelos de licença permissiva |
| O storyboard virar um editor completo e não terminar | Escopo fechado: reordenar, trocar, travar, duração em batidas |

**Não recomendo agora:**
- publicar direto no Instagram/YouTube (exige conta comercial e OAuth; ganho pequeno);
- editor de linha do tempo completo no navegador (o storyboard cobre o essencial; para acabamento fino, N12 +
  DaVinci);
- interpolação de quadros por IA para câmera lenta (pesada; melhor filmar em 60/100 fps quando quiser slow);
- estabilização por giroscópio no material DJI (o gimbal do Mini 4 Pro já resolve);
- modelos dedicados de batida/compasso (ex.: beat_this, em PyTorch) — só se o gabarito mostrar que o librosa erra
  o compasso com frequência.

---

## Apêndice A — telemetria encontrada nos MP4 da DJI

Arquivo `DJI_20260830171001_0120_D.MP4` (Saquarema). Trilhas: vídeo HEVC 3840×2160 8 bits 29,97 fps; `djmd`
"DJI meta" (~67 kbit/s, ~370 bytes por quadro); `dbgi` "DJI dbgi" (~2,4 Mbit/s, depuração); miniatura MJPEG
1280×720. Decodificação **sem schema** feita nesta análise; as interpretações são confirmadas no spike da Fase B.

| Campo protobuf | t = 0 s | t = 6 s | t = 12 s | Interpretação provável | Confiança |
|---|---|---|---|---|---|
| 1.1.1 · 1.1.10 | `dvtm_Mini4_Pro.proto` · "DJI Mini4 Pro" | | | schema e modelo | certa |
| 2.3.1 · 2.3.2 · 2.3.3 | 3840 · 2160 · 29,97 | | | resolução e fps | certa |
| 3.2.7.1 | 100 | 100 | 100 | ISO | alta |
| 3.2.24.1 | 5735 | 5706 | 5666 | temperatura de cor (K) — WB automático variando | alta |
| 3.3.4.1.2 · 3.3.4.1.3 | −0,400098 · −0,741511 | −0,400092 · −0,741500 | −0,400085 · −0,741486 | latitude · longitude em radianos (−22,924° · −42,485° = Saquarema) | alta |
| 3.3.2.1 · 3.3.2.2 | 6,9 · 12,6 | 7,2 · 13,3 | 7,5 · 13,9 | velocidade norte · leste (m/s) — bate com o GPS (~83 m N e ~147 m L em 12 s) | média-alta |
| 3.3.5.1 | 62100 | 62100 | 62200 | altitude relativa em mm (~62 m) | média |
| 3.3.4.2 | 114890 | 114890 | 114990 | altitude absoluta em mm? | baixa |
| 3.4.4.1–4 | 0,3046 · 0,0524 · −0,0168 · 0,9509 | ≈ igual | ≈ igual | quatérnio de atitude (gimbal ou aeronave) | média |

Os takes do Trilhão (reencodados, H.264 1440×2560 com áudio AAC) **não** têm essas trilhas — para eles vale só a
análise por imagem.

## Apêndice B — números dos dois voos

| | Saquarema | Trilhão |
|---|---|---|
| Material | 34 originais DJI: 17 em 3840×2160 e 17 em 2160×3840, HEVC 8 bits, 29,97 fps | 33 reencodados: 1440×2560, H.264, 30 fps |
| Duração bruta | 657,6 s | 700,1 s |
| Cenas aprovadas / fora | 34 / 11 | 46 / 52 |
| Notas das aprovadas | 8,2–9,7 | 6,7–9,5 |
| Duração das aprovadas | 4,7–49,7 s (mediana 13,6 s) | 2,2–39,5 s (mediana 9,8 s) |
| Motivos de descarte (um trecho pode ter dois) | pontas: 10 · tremido/borrado: 1 | pontas: 24 · tremido: 15 · solavanco: 8 · curto: 6 · borrado: 5 |
| Velocidade (mediana) | 0,75 %/s | 5,9 %/s |
| Tremor (mediana / máximo) | 0,01 % / 0,02 % | 0,03 % / 0,11 % |
| Brilho médio | 101–147 | 92–137 |
| Cortes achados pelo PySceneDetect | 1 | 0 |
| Cenas iguais entre as duas últimas triagens | 0 de 34 | 15 de 46 |
| Vídeos gerados | 2 Reels + 1 YouTube | 3 Reels (um v2) |
| Planos com speed ramp | 0 | 0 |
