# Edito Drone — plano de ação

> 13/12/2026. Reúne num plano só tudo o que a análise de estilo e interface encontrou.
> **Situação (21/12/2026):** Etapa 1 pronta e testada (1.0 a 1.14). Etapas 2 a 5 feitas e medidas em cópias
> (resultados no fim de cada uma); falta o seu teste das quatro num vídeo de verdade. Etapas 7 (looks) e 8 (cor
> por cena) feitas e medidas; falta o seu teste das duas.
> A ordem abaixo substitui a das Fases F, G e H de [analise-e-plano.md](analise-e-plano.md); o diagnóstico e o
> histórico das Fases A a E continuam lá. Os nomes de funções são os da versão da Fase E.

## Resumo

São cinco etapas. A primeira protege o que já existe e corrige os dez problemas confirmados. A segunda põe uma
prévia ao vivo ao lado do storyboard, e com ela as seguintes ficam mais rápidas de avaliar. Depois vêm a escolha das
cenas, a edição à mão e, por último, o movimento e o enquadramento.

| Etapa | O que muda para você | Sessões |
|---|---|---|
| 1. Base segura | A Fase E fica guardada, os dez problemas somem e você pode apagar a `_saida` sem perder escolhas | 2 |
| 2. Ver antes de gerar | O vídeo toca ao lado do storyboard, com música e cor, e muda na hora quando você troca uma cena | 2–3 |
| 3. Escolher melhor | Sem vista repetida, com plano de fechamento e menos pulos entre lugares | 1–2 |
| 4. Editar à vontade | Ajustar trecho, tirar, inserir, dividir, desfazer; o seu estilo como padrão; tela enxuta | 2–3 |
| 5. Movimento e enquadramento | Zoom lento nos planos parados e recorte que segue o assunto (Fase F revista) | 1–2 |
| 6. Hiperlapse (pedida depois) | As pastas de fotos do hiperlapse viram takes estáveis, prontos para a montagem | 1–2 |
| 7. Looks (pedida depois) | Galeria com quadros do seu voo, looks suaves e exagerados, e um criador para fazer os seus | 1–2 |
| 8. Cor por cena (pedida depois) | Acertar luz, cor e look de uma cena só, vendo o resultado ao lado | 1 |
| 10. Três takes na mesma cena (pedida depois) | No vídeo vertical, três takes tocando juntos, um em cada terço da tela, nos planos mais longos; os horizontais antes, e de um vertical aparece uma tira da altura. Take com a câmera para baixo entra girado, inteiro | 1 + 1 + 1 |
| 11. Ilusões (pedida depois) | Dois lugares com o mesmo céu, virada de mundo, espelho e planetinha, como post solto ou no meio de um vídeo | 1 |

São 8 a 12 sessões no total. Uma sessão é uma conversa de trabalho como as que fizeram as Fases A a E, mais o seu
teste num vídeo de verdade. É estimativa: as Etapas 2 e 4 têm mais tela do que qualquer fase anterior.

## Decisões

Sigo com a coluna do meio se você não disser o contrário. Só a primeira precisa do seu ok antes de começar.

| Assunto | O que vou fazer | Alternativa |
|---|---|---|
| Fase E (21 arquivos sem commit) | Commit na branch dela e entrada na `main` | Nenhuma boa: as etapas partem dessa versão |
| Vídeo marcado ★ postado | Nunca é sobrescrito; gerar de novo cria a versão seguinte | Perguntar a cada vez |
| Vídeo não postado | Continua sendo sobrescrito, porque o disco tem só 8,4 GB livres | Guardar todas as versões |
| Vista repetida | O automático evita; se foi você quem pôs a cena, só aviso | Bloquear sempre |
| Faltam cenas para a duração pedida | Proponho um vídeo mais curto; repetir cena só se você pedir | Repetir sem avisar, como hoje |
| Estilo padrão | O que você usa: 35 s, planos de 3 a 8 s, 24 fps, look dramático com a LUT CityScape a 0,7 | Sem a LUT (ela só entrou no vídeo mais recente) |
| Tamanho do storyboard | Lista fechada: ordem, troca, trava, duração, trecho, tirar, inserir, dividir, desfazer | Editor de linha do tempo completo |

---

## Etapa 1 — Base segura · 2 sessões

**1.0 Guardar a Fase E.** Está pronta e testada (112 testes), mas só existe como arquivos sem commit na worktree
`fase-d-plano-3f5981`. Rodar os testes, fazer o commit na branch dela, juntar com a `main` (a simulação não deu
conflito) e enviar. Este plano vai junto, e `analise-e-plano.md` ganha um aviso apontando para cá.

A primeira sessão vai de 1.0 a 1.11; a segunda cuida do resto.

> **Feito em 13/12/2026:** 1.0 a 1.11. Os testes estão em `tests/test_etapa1.py` e `tests/test_interface.py`: dos 24
> novos, 19 falham no código anterior. O sincronismo do formulário (1.3) e a tarefa interrompida (1.9) foram conferidos
> no navegador, numa cópia do Paraty, e não têm teste automático. No Paraty, o speed ramp passou de 0 para 6 cenas
> possíveis e os três vídeos renomeados voltaram à lista. O `tests/test_interface.py` adianta parte do 1.13.

### Os dez problemas

| # | Hoje | Correção | Onde |
|---|---|---|---|
| 1.1 | "Gerar vídeo" de novo sobrescreve o vídeo ★ postado e apaga a marca | Versão postada não é refeita: salva como a próxima e avisa | `montagem.renderizar_montagem`, `montagem.proxima_versao` |
| 1.2 | Com acento na pasta ou no nome do take, não há miniaturas nem comparação entre cenas | Ler e gravar imagens com `np.fromfile` e `tofile`, que aceitam acento; refazer as miniaturas dos voos já triados | `triagem.analisar`, `montagem._hist`, `vertical._quadros_da_cena` |
| 1.3 | O formulário ignora o storyboard salvo; se ele não tem edição sua, "Gerar vídeo" remonta tudo sem avisar | Ao abrir o voo, o formulário assume música, trecho, duração, planos, fps e rampa do storyboard | `app.js`: `carregarStoryboard`, `aplicarFormato` |
| 1.4 | "Vídeos prontos" perde o vídeo que você renomeia ou muda de pasta | Identificador dentro do MP4 e no `montagem.json`; os antigos são achados pela data e pela duração | `montagem.juntar`, `app._arqs_finais`, `app._montagens_por_final` |
| 1.5 | Dois botões com o mesmo `id`: "Comparar todos os looks" não compara os looks e "Comparar lado a lado" não responde | Um `id` para cada; teste que acusa repetição | `index.html`, `app.js` |
| 1.6 | Speed ramp ligado não faz nada: nenhuma das 44 cenas aprovadas do Paraty passa no limite | Limite relativo ao voo, e o storyboard diz quantos planos ganharam a rampa | `montagem._lenta`, `montagem._pico` |
| 1.7 | Com o vídeo antigo aberto no player, a troca final falha com a pasta de trabalho já trocada | Trocar o vídeo primeiro, com novas tentativas; se continuar preso, salvar como versão nova. "Apagar" avisa em vez de dar erro | `montagem.renderizar_montagem`, `app.api_final_apagar` |
| 1.8 | Plano que passa do fim do arquivo sai curto e sem erro | Contar os quadros de cada plano; se faltar, erro com o número do plano e a cena | `montagem.renderizar_plano` |
| 1.9 | Se o programa fecha no meio de uma tarefa, a página continua mostrando o tempo restante | Depois de três consultas sem resposta, a tarefa aparece como interrompida; quando ele volta, a página se atualiza | `app.js`: `acompanhar` |
| 1.10 | Um `triagem.json` corrompido derruba a página do voo | Usar o `triagem.anterior.json` e avisar; erro inesperado responde com mensagem legível | `projeto.carregar_triagem`, `app.erro` |

### Também nesta etapa

**1.11 Gabarito que ensina.** Quando você troca uma cena, hoje só fica registrada a que entrou. Passa a registrar
também a que saiu, a posição, o papel do plano e as duas notas. Vem cedo porque o que não é registrado se perde.
`app.api_plano_editar`, `gabarito.registrar`.

**1.12 Duas pastas por voo.** A ideia era guardar uma cópia das escolhas em `%APPDATA%`. Mudou em 14/12/2026: a
`_saida` era apagada de propósito, por causa do espaço, e o problema era misturar o que se refaz com o que não se
refaz. Agora `_edicao` guarda triagem, escolhas, storyboards e montagens (menos de 1 MB) e `_saida` pode ser apagada
inteira. Voos antigos são arrumados ao abrir (`projeto.preparar`). Os planos soltos para o CapCut, que ocupavam 930 MB
de 1,1 GB no Paraty, ficam desligados, com opção nas Configurações, e "Liberar espaço" mostra e apaga por item
(`espaco.py`).

> **Feito em 14/12/2026.** Testes em `tests/test_pastas.py`. Conferido numa cópia do Paraty: a `_saida` inteira foi
> apagada, e as escolhas, os recortes, os storyboards e os vídeos prontos continuaram lá.

**1.13 Testes que faltam.** A interface não tem nenhum. Trazer o modelo de `tests/test_interface.py` do Edito Games
(rotas com um voo temporário, sem ffmpeg) e conferir `id` repetido ou inexistente na página. O teste com voos reais
está sendo pulado, porque os dois voos de referência perderam a `_saida`: passa a usar o Paraty.

**1.14 Acertos pequenos.** Enquadramento gravado com segurança (`vertical.salvar_planos`); "Salvar trecho" liberado
durante o render; abrir o programa duas vezes leva à janela que já existe; Takes soltos não refaz o que já exportou; a
cor de um voo não vaza para o próximo.

> **Feito em 14/12/2026:** 1.13 e 1.14. O teste com voos reais usa o Paraty e confere que não grava nada nele; os
> testes de `id` na página já tinham vindo com o 1.5. Testes novos em `tests/test_acertos.py`: os seis falham no código
> anterior. Ajustes de cada um:
> - "Salvar trecho": o servidor já aceitava durante o render, mas a página travava o botão. Agora fica livre.
> - Abrir de novo: em vez de subir outro servidor na porta seguinte, abre a página do que já está rodando.
> - Takes soltos: guarda a assinatura de cada take em `exportados.json`; um take interrompido não fica pela metade.
> - Cor: um voo sem cor própria começa com a última cor que você escolheu, e não com a do voo aberto antes. Um ajuste
>   pendente é gravado no voo de onde saiu.
>
> Conferidos no navegador, numa cópia do Paraty: "Salvar trecho" com render rodando, cor ao trocar de voo e a
> segunda abertura (sai em meio segundo).

*Pronto quando:* cada um dos dez problemas tem um teste que falha hoje e passa depois; os vídeos renomeados do Paraty
aparecem na lista; e apagar a `_saida` de um voo não perde nenhuma escolha.

---

## Etapa 2 — Ver antes de gerar · 2 a 3 sessões

Nos quatro últimos vídeos do Paraty você renderizou 20 prévias e esperou mais de 8 minutos por elas. A meta é zero.

**2.1 Prévia ao vivo.** O navegador toca as versões leves dos takes na ordem do storyboard, com a música por cima.
Mudou um plano, a prévia muda na hora e continua do mesmo ponto.

- O servidor manda a lista pronta (take, início, duração, velocidade, recorte, cor e título), calculada pelas mesmas
  funções do render. A página só toca, e assim a prévia e o vídeo final não divergem. Rota `/api/previa`, módulo novo
  `previa.py`.
- O player vem do Edito Games (`web/app.js`, objeto `PV`): dois vídeos que se revezam, um tocando e o outro já parado
  no próximo plano. Aqui quem manda no tempo é a música, porque os cortes são na batida.
- A cor é a do render: uma tabela gerada pela própria `cor.cadeia_cor` em 0,1 s e aplicada por WebGL. No teste, a
  diferença média ficou abaixo de 1 em 255. O escurecimento das bordas é aplicado à parte.
- Trocar o look ou a LUT passa a aparecer na hora no vídeo (era o item CO4 do plano antigo).
- As versões leves são geradas em segundo plano depois da triagem, começando pelos takes do storyboard: cerca de
  3 min e 0,2 a 0,3 GB num voo como o Paraty. Limite de 2 GB somando os voos, apagando as mais antigas.
- A abertura e o encerramento em vídeo ficam de fora; a prévia só avisa que eles entram.

**2.2 Fita do vídeo.** Uma faixa com os planos proporcionais à duração. Clicar toca dali; planos travados e planos com
aviso aparecem marcados.

**2.3 Candidatas à vista.** Ao selecionar um plano, as opções aparecem logo abaixo, com miniatura e motivo. Passar o
mouse toca, clicar troca. `montagem.sugestoes` já devolve até 24, a melhor primeiro: falta a tela. Hoje a troca é às
cegas (no último vídeo, seis cliques em ↻ em 14 segundos no mesmo plano).

**2.4 Conferência antes de gerar.** Lista curta em que cada aviso leva ao plano: cena repetida, vista repetida, cena ⛔,
plano parado, material curto, título fora da área segura, duração além do limite do formato, rampa pedida e não
aplicada, espaço em disco. Aproveita `gametools/revisao.py` do Edito Games.

**2.5 Conferência depois de gerar.** Duração, quadros, volume, pico de som e trechos pretos ou congelados, com o
resultado no cartão do vídeo. Corrige também o pico: um dos 14 vídeos passou de 0 dB (+0,8). Entra um limitador em
`montagem.audio_final`, medido depois da compressão.

**2.6 Storyboard em cima.** A prévia e o storyboard sobem para o topo da aba, e as opções descem para grupos que abrem
e fecham. O restante da tela fica para a Etapa 4.

**Testes:** as peças de `/api/previa` batem com o plano renderizado; a cor fica a menos de 2 em 255 do render; os
cortes tocados no navegador ficam a menos de 80 ms da batida; a conferência acusa um vídeo defeituoso de propósito.

*Pronto quando:* você monta, ouve, troca cenas e aprova um vídeo do Paraty sem renderizar nenhuma prévia, e o vídeo
final sai igual ao que tocou.

**Feito (14/12/2026), medido numa cópia do Paraty:**

- `previa.py` monta a lista em 1,3 s (14 planos), com `montagem._enquadramentos` e a chave da tabela de cor de cada
  plano; `/api/previa`, `/api/previa/cor` e `/api/previa/quadro`. As 14 versões leves saíram em ~1,5 min em segundo
  plano (`proxy.Fila`, pausa durante um render; `proxy.podar` com limite de 2 GB).
- Cor: tabela 25³ contra a cadeia do render num take real, sem cor 0,0; natural 0,8; dramático + CityScape 0,7 com
  brilho e balanço igualados 0,7; quente 0,9 (em 255). No navegador, o WebGL contra o mesmo quadro decodificado
  pelo ffmpeg + tabela: 0,3. Contra o vídeo final gerado, a média de cada canal ficou a até 1,1 de diferença em três
  pontos. O erro por pixel foi 5,8 (aos 12 s), 7,6 (30 s) e 13,2 (45 s); entre dois renders do mesmo plano, 6,9
  (12 s) e 9,6 (30 s). Nos dois primeiros pontos é do mesmo tamanho; o de 45 s não foi comparado nem explicado.
  A página confere a decodificação do navegador num quadro de verdade ao abrir e corrige se precisar (aqui, 0,07).
- Tempo: medido a cada quadro mostrado (913 quadros), o vídeo fica a 12 ms da música na mediana, 33 ms no p95 e
  65 ms no pior caso; o plano seguinte começa a tocar escondido 0,35 s antes do corte. No plano com speed ramp, pior
  caso 126 ms (o navegador demora a mudar a velocidade).
- Conferência antes (`revisao.antes`) e depois (`revisao.depois`, guardada no `montagem.json` e mostrada no cartão).
  No Paraty, trocar o plano 06 pela c003 acusou, no plano 09, "vista parecida com a do plano 06". O vídeo gerado na cópia: duração
  57,1 s, -13,9 LUFS, pico -5,7 dB, tudo certo. Limitador em `audio_final`: mede o pico depois do AAC e refaz com
  `alimiter` se passar de -1 dB.
- A troca de cena (`<dialog id="trocar">`) virou a lista de candidatas embaixo do storyboard; música, título, planos
  e fps foram para grupos que abrem e fecham.
- 13 testes novos (`tests/test_etapa2.py`): tabela contra a cadeia de cor, peças contra o plano, rota, conferência
  antes e depois (vídeo com trecho preto, congelado e pico), vídeo gerado com a conferência, limitador e fila.
- "Plano parado" usa `velocidade_pct_s` < 1 e não acusou nenhum plano no Paraty: o limite certo fica para a Etapa 5,
  junto com o zoom lento.

---

## Etapa 3 — Escolher melhor · 1 a 2 sessões

A meta é você trocar menos cenas à mão. Os itens 3.1 a 3.5 foram testados no Paraty. Como é um voo só, antes de fixar os
pesos convém triar de novo Saquarema (34 takes) e Trilhão (33), em cópias.

**3.1 Sem vista repetida.** Hoje a semelhança vem da cor da miniatura e erra para os dois lados. Passa a vir da
telemetria: posição, altura, direção e inclinação da câmera. Em seis versões de cada recorte, o "cachu" caiu de 5 pares
repetidos para 2 e o "praia" de 3 para nenhum, com a nota média das cenas praticamente igual. Uma segunda checagem, só
no pedaço usado de cada cena, cuida dos que sobram. Sem telemetria, como no Trilhão, vale a comparação de hoje. Módulo
novo `vista.py`, usado por `montagem.ranking`, `montagem.sugestoes` e pela conferência.

**3.2 Poucas cenas, vídeo mais curto.** Quando faltam cenas, `montagem._completar` repete sem avisar. Passa a propor a
maior duração que não repete. Com a regra nova, o "praia" não enche 35 s sem repetir cena em nenhuma de seis versões;
perto de 32 s uma repete, e com 23 s nenhuma. Só alongar os planos não basta: no "praia", cinco das seis ainda repetem.

**3.3 Plano de fechamento.** O último plano ganha papel próprio, como o gancho: cena calma, de boa nota e com manobra
que encerra (recuo, subida, vista de cima). Em três dos quatro vídeos do Paraty que você editou, o final foi mexido à
mão e terminou na mesma cena, a c056. Com uma nota simples de fechamento, ela fica em 3º entre 43 candidatas. É uma
cena só: os pesos se confirmam com os seus próximos vídeos. `montagem._papeis`, `montagem._atribuir`.

**3.4 Menos pulos entre lugares.** O GPS separa o Paraty em quatro lugares, e em quatro versões automáticas o vídeo
muda de lugar em 33 de 53 cortes. Um custo pequeno em `montagem.custo_vizinhos` baixa para 25 quase sem mexer no
casamento com a música; um custo alto baixa para 16, mas piora esse casamento. Por isso o padrão usa o pequeno, e a
opção "por lugar" usa o alto, para vídeo de viagem.

**3.5 Recortes sugeridos.** Cada lugar vira uma sugestão de recorte, criada com um clique (`recortes.criar`). O seu
"cachu" é um dos lugares, e o "praia" são 5 dos 6 takes de outro.

**3.6 Luz entre vizinhos.** Custo pequeno para salto de brilho e de temperatura de cor entre planos seguidos. Ainda não
foi testado: medir antes de ligar.

**3.7 Laboratório que lê o storyboard.** Com os registros do 1.11, medir quantas das suas trocas cada regra nova teria
evitado. `laboratorio.confronto_gabarito`.

*Pronto quando:* seis versões do voo inteiro e de cada recorte saem sem vista repetida, ou com aviso; e você mantém o
último plano sugerido em pelo menos 2 de 3 vídeos.

**Feito (19/12/2026), medido em cópias do Paraty, de Saquarema e do Trilhão.** Seis versões de cada vídeo, antes
(main, a5de711) e depois:

| Paraty | Pares com a mesma vista, pela regra nova | Pela minha anotação à mão | Pulos de lugar |
|---|---|---|---|
| Voo inteiro, 60 s | 5 → 0 | 8 → 5 | 51 → 36 |
| Voo inteiro, 35 s | 0 → 0 | 0 → 0 | 28 → 20 |
| cachu, 35 s | 4 → 0 | 4 → 3 | – |
| praia, 35 s | 6 → 1, com aviso | 16 → 18 | – |

- **Como ler as duas colunas.** A anotação foi feita olhando a cena inteira, antes de existir a regra; a regra olha só o
  pedaço usado. Conferi os quadros de uma rodada quase igual a esta: nos pares do canal (c034, c035 e c037) e da praia
  (c039, c069 e c070) os pedaços mostram quadros diferentes. Em c073–c074, da cachoeira, as margens ainda se parecem, e
  a regra não acusa.
- **3.1.** `vista.py`: câmera a menos de 30° de diferença, perto (35% da distância do que se filma) e em altura
  parecida, em pelo menos metade de um dos trechos. Do alto, olhando o horizonte, só a posição não separa: com a
  distância folgada, as cores dos quadros também precisam bater (0,90). Dos 24 pares anotados entre cenas inteiras, a
  regra da telemetria acha 19 e acusa outros 15; a da cor achava 9 e acusava outros 16. Os limites foram escolhidos no
  Paraty. Em Saquarema, que não usei para isso, os pares caíram de 10 para 0 pela regra. O Trilhão não tem telemetria.
- **3.2.** O vídeo sai na maior duração sem cena repetida, com um botão para repetir e chegar à pedida ("praia" com 60 s
  pedidos: 34,7 s). Se nem o mínimo do formato couber sem repetir, ele repete e avisa. Montar leva até 1,3 s nos
  recortes; o pior caso medido, um Reels de 3 min do voo inteiro, levou de 8 a 9 s.
- **3.3.** Papel "final". A c056 ficou em 4º entre as selecionadas, e o automático não a pôs no fim em nenhuma das 24
  versões. Este critério só se confirma com os seus vídeos.
- **3.4.** Peso 0,12. O casamento com a música no voo inteiro caiu de 0,82 para 0,66 (correlação de postos): cerca de
  metade por causa deste peso, metade pelas outras regras. Em Saquarema o peso não compensou: 35 pulos antes, 38
  depois (46 sem ele), porque o fechamento costuma ficar num lugar e a música pede o outro. Com a ordem "por lugar",
  o Paraty vai a 35 pulos, contra 56 no padrão.
- **3.5.** Sugestões na Triagem, com as cenas boas do lugar. Pede só o nome; some quando o lugar já tem recorte.
- **3.6. Medido e não ligado.** Nenhum corte salta mais de 25 pontos de brilho em 100, antes ou depois.
- **3.7.** `laboratorio.confronto_trocas`. Há uma troca sua registrada com as duas cenas, e sem os planos vizinhos: não
  dá para concluir nada ainda. A partir de agora cada troca guarda o storyboard inteiro.
- **Defeito antigo corrigido.** Quando escolha e cortes não chegavam a um acordo, um plano podia pedir mais material do
  que a cena tem, e o render pararia com erro (2 de 224 planos antes, 0 de 908 depois).

---

## Etapa 4 — Editar à vontade · 2 a 3 sessões

**4.1 Ajustar o trecho.** Deslizar o pedaço usado dentro da cena, arrastando ou com Alt + setas (0,5 s). A duração e a
batida não mudam. O início escolhido por você precisa ficar marcado como manual, senão `montagem._encaixar` pode
desfazê-lo na edição seguinte.

**4.2 Tirar, inserir e dividir.** `montagem.recalcular` já refaz a linha do tempo a partir das batidas de cada plano,
então são ações novas em `app.api_plano_editar`. Ao tirar, o plano vizinho ocupa o tempo, e o final da música não muda.
Inserir é dividir um plano em dois e escolher a cena do segundo.

**4.3 Desfazer e refazer.** Ctrl+Z e Ctrl+Y nas últimas 50 edições, guardadas ao lado do storyboard. Continuam valendo
depois de fechar o programa.

**4.4 Estilos.** Arquivos em `estilos/` com duração, planos, fps, look, LUT, rampa, ordem e modelo de título, conferidos
na leitura como em `gametools/estilo.py` do Edito Games. Saem três: Cinematográfico (o que você usa), Batida (o padrão
de hoje) e Viagem (por lugar), além do botão "Salvar como meu padrão". Hoje um voo novo abre com 20 s, planos de 1,5 a
3,5 s e 30 fps; os seus três últimos vídeos têm 35 a 60 s, planos de 2 a 8 s e 24 fps.

**4.5 Tela enxuta.** A aba tem 31 controles fixos e mais 6 botões por plano: 121 num vídeo de 15 planos. Ficam à vista
cenas, formato, estilo, música, duração e título; o resto vai para "Mais opções". Os botões do plano ganham nome e
aparecem só no plano selecionado. As miniaturas seguem a proporção do vídeo.

**4.6 Atalhos.** Espaço toca, setas mudam de plano, + e − mudam as batidas, T trava, Del tira, `?` mostra a lista.

*Pronto quando:* você edita um vídeo inteiro sem sair da aba, qualquer ação volta com Ctrl+Z e um voo novo abre no seu
estilo.

**Feito (19/12/2026), conferido em cópias do Paraty, de Saquarema e do Trilhão.** Falta você editar um vídeo de verdade.

| Aba Gerar vídeo, Paraty | Antes (main, a63e016) | Depois |
|---|---|---|
| Controles à vista, 15 planos | 128 | 25 |
| Com um plano selecionado | 128 | 34, mais as cenas candidatas numa faixa |
| Um voo novo abre com | 20 s, planos de 1,5 a 3,5 s, 30 fps | 35 s, planos de 3 a 8 s, 24 fps, dramático com a CityScape |
| Lista de candidatas (mediana de 28 pedidos) | 1,8 s | 1,8 s |

- **4.1 e 4.2.** `montagem.deslizar`, `tirar`, `dividir` e `inserir`. Cada edição responde em cerca de 0,3 s. Em 1.379
  edições sorteadas sobre três storyboards seus, nenhuma deixou buraco na linha do tempo e só mudar as batidas mexeu no
  final da música. Um storyboard de 15 planos com trecho ajustado, plano dividido, cena inserida e plano tirado
  renderizou (em 540p) com a conta exata de quadros.
- **4.3.** `historico.py`: um arquivo por formato em `_edicao/planos/historico/`. "Montar storyboard", "Outra versão" e a
  ⛔ posta pelo storyboard também voltam. A troca desfeita deixa de contar no gabarito.
- **4.4.** `estilo.py` e `estilos/`. O seu padrão fica em `%APPDATA%\Edito Drone\estilos\meu-padrao.json`. Voo que já tem
  storyboard continua abrindo com as opções dele.
- **4.5 e 4.6.** `web/editar.js` e `web/estilos.js`. Edições seguidas no teclado entram numa fila, nenhuma se perde.
- **Três defeitos antigos corrigidos.** Editar um vídeo que termina com a música puxava o final para a batida e encurtava
  o último plano (0,25 s no Paraty). Gravar um arquivo enquanto a prévia o lia dava "acesso negado" no Windows; agora
  espera até 2 s. Um teste da Etapa 2 apagava as versões leves de todos os voos da pasta configurada.

---

## Etapa 5 — Movimento e enquadramento · 1 a 2 sessões

A Fase F original previa um detector de objetos pesado. Os voos mudaram a conta: 93 dos 110 takes já são verticais, e
neles não há recorte a seguir. Os 17 horizontais são todos de Saquarema. Se você for continuar filmando na vertical, os
itens 5.2 e 5.3 podem esperar.

**5.1 Zoom lento nos planos parados.** Cerca de um em cada quatro planos quase não se move. Entra uma aproximação de até
6% ao longo do plano, sem perda, porque o 4K vertical tem o dobro da resolução do Reels. Das três formas testadas no
ffmpeg, o filtro `perspective` foi a mais suave e custa uns 4,5 s a mais por plano de 4 s. Liga e desliga por plano, e a
prévia ao vivo mostra.

**5.2 Seguir o assunto.** Para takes horizontais em formato vertical. Você clica no assunto, o programa acompanha e
suaviza o caminho. Sem rede neural: aproveita a suavização de `gametools/acompanhar.py` do Edito Games e grava em
`pontos`, que `vertical._expr_x` já sabe renderizar.

**5.3 Espaço à frente e pontos à mão.** O recorte se desloca para o lado em que a imagem anda (RC2), e você pode marcar
no player onde fica o centro em cada momento (RC3).

**5.4 Nivelar o horizonte: medir antes.** A telemetria não mostra inclinação em nenhuma das 44 cenas aprovadas (no
máximo 0,1°), mas ela não enxerga um gimbal descalibrado. Medir a linha do horizonte na imagem de dez cenas; se nenhuma
passar de 0,5°, o item sai do plano.

*Pronto quando:* um plano parado ganha movimento sem tremor visível, e nos takes horizontais de Saquarema o assunto
marcado não sai do quadro 9:16.

**Feito (20/12/2026), conferido em cópias de Saquarema e do Paraty.** Falta você editar um vídeo de verdade.

| Medida | Resultado |
|---|---|
| Tremor do zoom lento num take parado (Reels) | 0,03 px entre quadros na vertical, 0,04 px no recorte do horizontal |
| Tremor do recorte que anda | 0,11 px; o `crop` de antes dava 1,12 px |
| Assunto marcado num Reels de seis takes horizontais | Sempre entre 47% e 54% da largura, com zoom e com speed ramp |
| 13 assuntos seguidos na cena inteira | Dentro do 9:16 em todas, menos onde o assunto encosta na borda do próprio take ou sai dele (3) |
| Tempo para seguir um assunto | 3 a 11 s por cena |
| Prévia contra o vídeo pronto (21 quadros, 4:5) | Até 2 px de diferença em 1080 |
| Custo no render | 2 a 4 s a mais num plano de 4 s |

- **5.1.** `movimento.py`. Entra sozinho nas cenas em que a imagem anda menos de 2,5% por segundo, 1,5% de zoom por
  segundo até 6%; se a cena já recua, afasta em vez de aproximar. Storyboards de antes desta etapa continuam sem zoom. A
  conferência agora avisa só do plano parado que ficou sem ele.
- **5.2.** `assunto.py` segue o ponto clicado para a frente e para trás, por fluxo óptico, sem rede neural. Não aproveitei
  o acompanhamento do Edito Games: um barco pequeno na água era arrastado pelas ondas, e foi preciso comparar com o
  movimento do quadro inteiro. A tela é a janela **Enquadrar…** (`web/enquadrar.js`), aberta pelo plano ou pela aba
  Recorte 9:16.
- **5.3.** O recorte automático abre até 15% da largura para o lado em que a câmera vai. Na mesma janela, arrastar o
  recorte marca pontos. O recorte é da cena, não do plano: vale em todos os formatos e não entra no Ctrl+Z.
- **5.4. O item ficou.** Em 12 cenas de Saquarema, três passaram de 0,5°: c029 (0,8° em todos os quadros), c004 (0,7 a
  0,8° no começo) e c028 (0,4 a 0,8°). Só que uma margem em perspectiva também parece horizonte torto (a c039 daria
  2,9°). Por isso nada é nivelado sozinho: cada plano tem o campo **Nivelar** e um botão **medir** (`horizonte.py`), que
  só responde quando a linha atravessa o quadro e quatro de cinco quadros concordam. Em 62 cenas dos dois voos ele
  respondeu em 11; nas outras, inclusive na c028 e na c029, onde as nuvens têm mais contraste que a água, o ajuste é no
  olho. Cada grau custa uns 3% de aproximação num 9:16.

---

## Etapa 6 — Hiperlapse · 1 a 2 sessões

Pedida em 20/12/2026, depois do plano. O Mini 4 Pro salva cada hiperlapse como uma pasta de fotos
(`HYPERLAPSE_0001.JPG`…, 4032x3024, uma a cada 2 s), e o programa não sabia o que fazer com elas. Material de teste:
`Documents\Drone\hiperlapse\001_0093` (38 fotos) e `001_0094` (125), tempestade sobre a cidade, drone pairando,
gravados minutos antes do voo `terrafirm`.

**6.1 A pasta de fotos vira um take.** Uma subpasta do voo com fotos `HYPERLAPSE_*.JPG` entra na triagem como um take,
com o nome da pasta. Dá para pôr as pastas dentro do voo (para misturar com as outras cenas) ou abrir uma pasta só de
hiperlapses como voo. O vídeo do take fica em `_saida\hiperlapse\` e é refeito a partir das fotos se for apagado; as
escolhas de cada hiperlapse ficam em `_edicao\hiperlapse.json`.

**6.2 Como o vídeo é montado.** Na resolução das fotos, 30 fps, HEVC:
- estabilização pelo que não se move (abaixo do horizonte, calculado pela inclinação do gimbal): com o drone parado a
  imagem fica travada; com o drone andando, o caminho é suavizado;
- exposição e balanço de branco: a câmera muda obturador, ISO e temperatura em degraus; os tons de cada foto, das
  sombras às luzes, passam a seguir uma curva suave. Uma ou duas fotos bem mais claras que as vizinhas (um raio) ficam fora da
  conta e continuam aparecendo;
- de 1 a 4 quadros por foto, com os do meio por fluxo óptico. O padrão é uma foto por quadro, como o vídeo do drone, ou
  o menor número que dê pelo menos 2 s.

**6.3 Triagem e montagem sabem que é hiperlapse.** Sem corte automático das pontas e sem divisão por manobra; a manobra
é "hiperlapse". A posição, o rumo e o gimbal de cada foto viram telemetria, para o 📍 local, os lugares e a vista
repetida. Na montagem, sem câmera lenta e sem speed ramp; o zoom lento e o Enquadrar valem como em qualquer take.

**6.4 Tela.** Na Triagem, um quadro com os hiperlapses do voo: fotos, intervalo, duração escolhida (com as outras
possíveis), estabilizar e corrigir a câmera. Mudou? A triagem refaz só aquele vídeo, e as cenas e os planos que já usam
o hiperlapse continuam na mesma foto.

*Pronto quando:* as duas pastas de teste viram takes estáveis, sem degrau de exposição, e entram num Reels junto com o
take do `terrafirm`.

**Feito (20/12/2026), conferido em cópias das duas pastas e de quatro takes do `terrafirm`.** Falta você usar com o voo
de verdade: ponha as pastas `001_0093` e `001_0094` dentro de `capturas\terrafirm` (ou abra `Drone\hiperlapse`, que
agora aparece na lista de voos) e rode a triagem.

| Medida | Resultado |
|---|---|
| Tremor entre fotos (px numa tela de 1920) | 001_0094: 0,82 → 0,20 em média, pior 4,7 → 0,9. 001_0093: 1,12 → 0,22, pior 4,2 → 0,6 |
| Corte para esconder a estabilização | 1,4% e 0,8% (imagem travada: drone pairando) |
| Cintilação (brilho do chão contra as vizinhas) | 0,2% → 0,01%; nestas pastas já era pequena |
| Raios | nenhum captado nestas pastas; nos testes, clarões de 1 e 2 fotos continuam no vídeo |
| Vídeo do take (4032x3024, HEVC) | 8,3 s com 125 fotos em ~2 min (65 MB); 5,0 s com 38 fotos em ~1 min (28 MB) |
| Voo misturado (4 takes + 2 hiperlapses) | triagem em 73 s; Reels de 16 s com os dois (★) abrindo e fechando, speed ramp só no take comum |

- **6.1.** `hiperlapse.py`; `midia.caminho_take` diz onde está o vídeo de qualquer take, e os ~25 lugares que abriam
  `pasta / arquivo` passam por ele. A `_saida` apagada é refeita pela triagem, pelo render e pela exportação de takes,
  com o mesmo número de quadros por foto da última triagem; a prévia ao vivo pede para rodar a triagem.
- **6.2. A correção pela câmera não funcionou.** O plano era desfazer os degraus de exposição pelo EXIF (obturador, ISO,
  abertura). Só que no Mini 4 Pro a exposição gravada muda até 0,4 EV de uma foto para outra e o brilho da foto não
  muda: a câmera compensa em outro lugar. Corrigindo pelo EXIF, a cintilação piorou (degrau médio 0,09 → 0,49 nível, até
  6,8). Ficou a medida do próprio chão, suavizada, com os clarões de 1 ou 2 fotos fora da conta. A estabilização mede a
  1/4 nas fotos de 12 MP (mínimo de 640 px) e, em chão de pouco contraste, usa um detector mais sensível antes de
  desistir; se não der para medir, o vídeo sai sem estabilizar e a tela avisa.
- **6.3.** Também: hiperlapse fora dos limites de tremor do voo, sem os alertas de take curto e giro rápido, peso 0,9 na
  nota e bônus de fechamento. Mudou a duração: as cenas da triagem e os planos dos storyboards vão para as mesmas fotos
  (`hiperlapse.reescalar`), e as escolhas à mão e os IDs continuam.
- **6.4.** Quadro 🎞 na Triagem; o cartão mostra 4:3 e, no rótulo da manobra, fotos, intervalo e estabilização. Os vídeos
  entram em Liberar espaço (desmarcado: refazer leva minutos). Testes em `tests/test_hiperlapse.py` (23), com fotos
  sintéticas que levam o EXIF e o XMP da DJI.

**6.5 Alcançar o vídeo do próprio drone (21/12/2026).** Você testou e a nossa versão saiu pior que a do Mini 4 Pro. Até
aí eu só tinha comparado com as fotos. A régua passou a ser o vídeo que o drone faz das mesmas fotos (`hiper2.MP4` =
`001_0094`: 3840x2160, uma foto por quadro, 157 Mbit/s), medido nas mesmas regiões da imagem:

| 001_0094 | Drone | Antes | Agora |
|---|---|---|---|
| Nitidez do chão | 125 | 95 nas fotos, 84 nos intermediários | 140 |
| Variação da nitidez de um quadro para o outro | 1,0 | 10,6 | 1,0 |
| Detalhe no céu | 7,8 | 4,5 | 7,2 |
| Cintilação do céu (níveis; média / pior) | 0,11 / 0,75 | 0,21 / 1,38 | 0,13 / 0,62 |
| Cintilação do chão (níveis; média / pior) | 0,06 / 0,55 | 0,10 / 0,44 | 0,04 / 0,24 |
| Tremor (px numa tela de 1920; média / pior) | 0,022 / 0,086 | 0,112 / 0,430 | 0,010 / 0,032 |
| Vídeo | 5,0 s, 98 MB | 8,3 s, 65 MB | 4,2 s, 127 MB |

- **Quadros intermediários.** Eram a causa principal: misturar duas fotos borra, e a imagem alternava entre nítida e
  borrada. O padrão agora é uma foto por quadro. Quando há intermediários, os detalhes vêm de uma foto só e apenas a luz
  se mistura. Com 38 fotos, uma por quadro daria 1,3 s, que a triagem descarta: o automático usa 2 (2,5 s).
- **Estabilização.** Deslocar, girar no plano e dar zoom não descreve um gimbal que gira: ou o longe ou o perto fica
  tremendo. Com o drone parado, cada foto é alinhada direto à do meio por um modelo da câmera (giro + balanço sobre um
  chão plano), e o céu só gira. Uma homografia livre chegava perto no chão, mas fazia o céu saltar (até 22 px). Com o drone
  andando continua o caminho suavizado de antes: não há material seu para conferir.
- **Cintilação.** O ganho único medido no chão quase não corrigia o céu. Agora cada tom tem a sua curva. Conferido com um
  raio de verdade (`raio.MP4`, um quadro a cada 2 s): o clarão de 10,5 níveis continua com 10,4.
- **Compressão.** O encoder da placa apaga o ruído do céu e deixa blocos, mesmo gastando 65% mais bits. Ficou o x265 em
  10 bits, ajustado para ~1,7 GB de memória (o primeiro ajuste levava 3,5 GB e esgotava a máquina). O vídeo do
  hiperlapse é sempre Rec.709, para os 10 bits não serem tomados por D-Log M.
- **Custo:** o `001_0094` leva ~4 min para montar (eram ~2), uma vez só.

---

## Etapa 7 — Looks · 1 a 2 sessões

Pedida em 20/12/2026: as opções de cor eram poucas. Medido em 8 quadros de voos reais, os três looks que existiam mudavam
pouco a imagem (diferença média de cor, em ΔE: natural 3,3, quente 6,6, dramático 8,4), e a LUT CityScape a 0,7 por cima
do dramático acrescentava só 2,1. A comparação era uma folha gerada à parte, sem os quadros que interessavam.

**7.1 Look por receita.** Um look passa a ser um JSON com ajustes de luz e cor (`looks/`), que vira uma LUT 3D. A mesma
conta faz a galeria, o criador, a prévia ao vivo, o render e o `.cube` exportado. Os três looks antigos continuam com a
conta deles: vídeos e planos prontos não mudam.

**7.2 Galeria.** Miniaturas com quadros do próprio voo, em dois grupos: suaves e exagerados (pedido: pôr do sol, praia,
noite e mata com cores bem fortes). São 17 looks novos, 7 suaves e 10 exagerados.

**7.3 Criador.** Controles de luz, cor geral, uma cor de cada vez, tinta nas sombras e nas partes claras e bordas, com a
imagem mudando na hora. Salvar com nome, editar, renomear, apagar, exportar.

*Pronto quando:* escolher um look exagerado ou criar um, e o vídeo gerado sair igual ao que a tela mostrou.

**Feito (21/12/2026), conferido em cópias dos voos `sol` e `saopedro-saquarema`.**

| Medida | Resultado |
|---|---|
| Render contra a receita (cores lisas, com a conversão do vídeo) | diferença média de 2,0 a 2,5 em 255 nos 4 looks medidos |
| Prévia de 38 s com Caribe e com um look criado | mesma cor da tela; o que sobra (3 a 7 em 255) é o ajuste de brilho e branco entre cenas |
| Degradê de céu, passo entre tons vizinhos | 0,8 a 1,5 vez o original: sem faixas |
| Uma LUT só em vez da cadeia do dramático + LUT (45 quadros 1080x1920) | 1,0 s contra 3,7 a 4,0 s |
| Galeria na primeira vez num voo | 1º quadro em 3 s, as 30 miniaturas em 5 s, as 8 cenas em 13 s; depois ficam guardadas |
| Mexer num controle do criador | 50 a 95 ms até a cor nova chegar |

- **Looks de noite** (Neon e Noite dourada) foram afinados numa cena sintética: nenhum voo gravado até agora é noturno.
- Renomear um look não muda o nome do arquivo, para os outros voos e estilos que o usam não o perderem. Apagar passa os
  estilos que o usavam para o natural; um voo que cita um look apagado abre no natural e avisa.
- O botão "Comparar todos os looks" saiu da aba (a galeria faz isso); `drone.py cor` continua. Testes em
  `tests/test_etapa7.py` (29).

**Ficou de fora, para quando você pedir:** look diferente por cena; importar `.cube` como look, tirar o look de uma
foto de referência; efeitos que uma LUT não faz (brilho difuso, grão, céu separado do chão).

---

## Etapa 8 — Cor por cena · 1 sessão

Pedida em 21/12/2026. A cor do vídeo é uma só, e uma cena escura, azulada ou forte demais obrigava a trocar o look de todas.

**8.1 O ajuste é da cena, não do plano.** Fica em `_edicao/cor_cenas.json`, por take e trecho, como o enquadramento: vale em
todos os vídeos, versões, formatos e takes soltos do voo, e continua valendo ao encurtar, dividir ou triar de novo (pelo
menos metade do trecho em comum). Quem não tem ajuste segue o vídeo, com a mesma cadeia de filtros de antes.

**8.2 Onde ele entra na conta.** Depois da conversão de D-Log/HLG e do brilho e branco igualados, e **antes** da LUT e do
look: corrige a imagem, e o look cai por cima dela corrigida. Um look próprio substitui o do vídeo naquela cena e entra sem
a LUT do vídeo, como na miniatura da galeria.

**8.3 Painel do plano.** Sete controles, look e força do look, com a prévia mudando durante o arrasto. Grava sozinho, meio
segundo depois do último movimento, e cada gravação é um passo do Ctrl+Z.

*Pronto quando:* acertar uma cena sem mexer nas outras, e o vídeo gerado sair igual ao que a tela mostrou.

**Feito (21/12/2026), conferido numa cópia do voo `sol`.**

| Medida | Resultado |
|---|---|
| Prévia em arquivo de 38 s, 9 planos (6 com cor própria) contra a tela | 1,0 a 1,6 em 255 em todos os planos, com e sem ajuste |
| Tabela durante o arrasto contra a do render | diferença média abaixo de 1 em 255, 3 no percentil 99 |
| Mexer num controle | 17 a 32 ms até a cor nova chegar (120 ms no primeiro toque) |
| Ajustar com a prévia tocando | não para nem pisca ao gravar |
| Planos refeitos depois de ajustar uma cena | só os dela; os outros saem do cache |

- Look próprio que foi apagado em Meus looks: a cena volta a usar o do vídeo, e o painel avisa.
- `cor_cenas.json` ilegível não é tratado como vazio: o programa avisa e não grava por cima.
- Pela linha de comando não há controle próprio: `drone.py reels`, `youtube`, `takes` e `vertical --render` aplicam o que
  estiver no arquivo.
- Testes em `tests/test_etapa8.py`.

## Etapa 10 — Três takes na mesma cena · 1 sessão

Pedida em 21/12/2026: num vídeo vertical, uma cena pode ser a junção de três takes gravados na horizontal, passando ao
mesmo tempo, cada um num terço da tela.

**10.1 Continua sendo um plano.** Uma duração, uma legenda, uma trava, um lugar na linha do tempo. A cena do plano é a do
meio, e `faixas` guarda a de cima e a de baixo, cada uma com cena, trecho, nível e cor. Storyboards antigos não mudam.

**10.2 À mão ou sozinho.** "Juntar 3 takes" no painel do plano, ou "Cenas com 3 takes juntos" (0 a 4) ao montar. Sozinho,
ele evita o gancho e o final, prefere o drop e os planos longos, não repete cena e foge de vistas parecidas.

**10.3 Uma passada só.** Os três são lidos já reduzidos, tratados e empilhados pelo ffmpeg de uma vez.

*Pronto quando:* o vídeo gerado sair igual ao que a prévia mostrou, com os três takes tocando juntos.

**Feito (21/12/2026), conferido numa cópia do voo `Saquarema`.**

| Medida | Resultado |
|---|---|
| Vídeo de 19 s, 5 planos, 2 com três takes | 63 s para gerar; o ffmpeg usou no máximo 1,1 GB |
| Prévia ao vivo, cada faixa contra o tempo da música | até 11 ms de diferença |
| 16 storyboards com 2 cenas triplas (20 e 38 s) | nenhuma cena repetida |

- "Outra versão" ignorava o zoom lento desligado; corrigido junto.
- Testes em `tests/test_faixas.py`.

**10.4 Takes verticais também** (pedida em 21/12/2026, depois de ver a amostra). Quase todo o material é vertical 4K, e
um terço da altura dele enche a faixa de 1080x640 sem perder nitidez. De um take vertical aparece a tira do meio, ou a
que você escolher no **Enquadrar…** da faixa (arrastando ou seguindo um assunto, como nas cenas horizontais); a escolha
vale para a cena em todos os vídeos e fica em `enquadramento.json`. Ao juntar, a cena do plano fica no meio mesmo sendo
vertical; as outras são os horizontais livres e, só se faltarem, os verticais (custo de 3 pontos de nota). Sai, ou fica
por último, o vertical em que a imagem sobe ou desce mais de 3 %/s (`fluxo_y` da triagem): numa tira de um terço da
altura, ela passaria voando. A lista de troca o marca como "corre na faixa".

**Feito (21/12/2026), conferido numa cópia do voo `Saquarema`.**

| Medida | Resultado |
|---|---|
| Sem pedir cenas triplas: planejamento, 48 casos (4 formatos, 2 durações, 3 versões, 2 ordens) | idêntico ao de antes |
| 5 storyboards com 2 a 4 cenas triplas | 8 de 54 takes verticais, só onde faltou horizontal livre; nenhuma cena repetida |
| Plano de 3,1 s com dois verticais (um com a tira escolhida à mão), em 1080x1920 | 9 s para gerar; o ffmpeg usou no máximo 0,72 GB |
| Prévia ao vivo contra o vídeo gerado, por faixa | nenhum deslocamento da tira; 3 níveis de diferença com os dois desfocados |

**10.5 Take para baixo entra girado; 3 takes nos planos longos** (pedida em 21/12/2026). Um take com a câmera reta
para baixo não tem horizonte: girado 90°, fica tão certo quanto gravado. Num vídeo 9:16 ou 4:5, o horizontal assim entra
girado e inteiro, em vez do recorte de um terço da largura; numa faixa de 3 takes juntos, o vertical entra deitado e
inteiro, em vez da tira de um terço da altura. Quem diz que estava para baixo é o gimbal: o mais levantado da cena
(`gimbal_max`, novo na triagem) até -80°, ou a média até -87° nas triagens de antes. Nos voos medidos, os top-down ficam em
-90° do começo ao fim, e os oblíquos, entre -54° e -76°. O lado é o que faz a imagem andar para a direita ou para cima;
parado, anti-horário. Em **Enquadrar…** dá para trocar o lado, girar outra cena ou não girar; a escolha fica em
`enquadramento.json` (campo `girar`) e vale para a cena em todos os vídeos. Na lista de troca, "entra girada".

A cena com 3 takes, montada pelo programa, vai para os planos mais longos: só concorrem os que têm pelo menos 85% da
duração do maior plano livre, e entre eles valem o drop, a distância das outras e o take horizontal (ou que entra
girado). Antes, nos storyboards dele, ela caía no 2º a 4º plano mais longo (4,4 s com um de 7,9 s livre).

**Feito (21/12/2026), conferido numa cópia de `melhores takes`.**

| Medida | Resultado |
|---|---|
| Take horizontal para baixo (`saquarema 009`) em 1080x1920, contra o original girado e reduzido | 1,6 a 2 níveis de diferença (girado para o outro lado: 40); 3 s para gerar; o ffmpeg usou no máximo 0,73 GB |
| Plano com dois verticais para baixo deitados nas faixas (`Paraty 035` e `056`) | 4 a 9,6 níveis por faixa (para o outro lado: 41 a 46); 10 s; no máximo 0,97 GB |
| Prévia ao vivo contra o vídeo gerado | correlação de 0,98 a 0,998 por faixa e na tela inteira girada com zoom lento, sem deslocamento |
| 5 versões com as opções do storyboard dele (45 s, Bitter Sweet Symphony) | cena tripla no plano mais longo em 4, no 3º na outra (antes: sempre o 4º) |
| Sem pedir cenas triplas: planejamento, 16 casos (4 formatos, 2 durações, 2 versões) | idêntico ao de antes |

- Testes em `tests/test_girar.py`.

**No 16:9 também** (pedido em 21/12/2026, depois de ver o resultado). O vídeo do YouTube só aceitava cenas horizontais;
agora a vertical com a câmera para baixo entra deitada e inteira, no storyboard, na lista de troca, na prévia e nos takes
soltos em "tudo 16:9" (em 4K ou 1080p; a qualidade original só copia, e copiar não gira). Em **Enquadrar…**, no 16:9, só
os dois lados: "não girar" ali tiraria a cena do vídeo. Se você escolher não girar num vídeo em pé e a cena já estiver
num storyboard 16:9, o card avisa "não entra no 16:9: troque".

| Medida (cópia de `melhores takes`) | Resultado |
|---|---|
| Storyboard 16:9 de 45 s | 6 cenas em vez de 4: as duas verticais para baixo de Paraty entram giradas |
| `Paraty 035` girada em 1920x1080, contra o original girado | 9 níveis (para o outro lado: 43); alinhando 3 quadros, 0,7 a 0,9. O mesmo deslocamento aparece sem girar (no 9:16, onde a vertical passa direto): vem da leitura do arquivo, não do giro |
| A mesma em 3840x2160 | 11 s para gerar; o ffmpeg chegou a 1,77 GB com o libx264 da conferência (o app usa o encoder da placa, que gasta menos) |
| Prévia ao vivo contra o vídeo gerado | correlação de 0,995 com 5 px de diferença no sentido do voo (2 quadros); girada para o outro lado, -0,26 |
| Takes soltos "tudo 16:9" | 6 takes em 1080p; 4 na qualidade original |

## Etapa 11 — Ilusões · 1 sessão

Pedida em 22/12/2026, a partir de um Reels em que dois takes "ao contrário" dividem o mesmo céu: exportar só isso, para
posts soltos, ou pôr no meio do vídeo de um voo, e outras ideias na mesma linha. Depois de ver sete amostras: "pode fazer
todas", com um ritmo mais fluido na virada.

**11.1 Quatro ilusões** (`dronetools/ilusoes.py`). *Mesmo céu* (em pé, deitado, com o mesmo sol ou com a mesma cena nos
dois), *virada de mundo*, *espelho* e *planetinha*. Onde está o horizonte sai da inclinação do gimbal ou, sem telemetria,
da imagem. A cor dos dois céus é aproximada só perto da emenda.

**11.2 Virada mais fluida.** O movimento é um só: acelera, passa pelo céu e desacelera, em vez de subir, girar e descer em
três tempos. O giro se concentra no meio, onde só há céu, e o borrão de movimento acompanha a velocidade.

**11.3 No storyboard.** Uma ilusão é um plano, com o seletor **Ilusão** no painel (`ilusoes_cenas.py`). A virada junta o plano
com o seguinte, e a passagem cai numa batida. Prévia ao vivo, conferência, troca de cena, cor por cena e Ctrl+Z valem.

**11.4 Posts soltos** (`soltas.py`, aba **Ilusões**, `drone.py ilusao`). Sugestões do voo, amostra, prévia em movimento e
exportação em 9:16, 4:5, 1:1 e 16:9, sem som.

*Pronto quando:* o vídeo gerado sair igual à prévia, e a virada passar sem tranco.

**Feito (22/12/2026), falta você testar.**

| Medida | Resultado |
|---|---|
| Maior tranco da virada (variação da velocidade entre quadros), antes e depois | 10,7 → 6,2, no meio, onde há borrão |
| Prévia ao vivo contra o vídeo gerado, 13 instantes das 4 ilusões, em 540p | 2,7 a 8,8 níveis de diferença em 255, sem deslocamento visível |
| Prévia tocando a virada | os dois takes a até 18 ms da música |
| Trechos de 2 a 4 s com takes reais, em 1080x1920 | 12 a 29 s para gerar; uns 460 MB de memória por render |
| Sugerir as combinações de um voo (Paraty) / uma amostra | 0,7 s / 0,1 a 1,4 s |

- Faltar memória no meio de uma ilusão derrubava o render; agora ele espera e tenta de novo, até 4 vezes.
- Renderiza uma ilusão por vez, porque duas ao mesmo tempo não cabem em 8 GB.
- Testes em `tests/test_ilusoes.py`.

## Depois: Fases G e H

| Item | Começa quando |
|---|---|
| Nota personalizada e cenas parecidas por IA (N4, N5) | O gabarito tiver umas 100 trocas com a cena que saiu. Só fica se o laboratório mostrar ganho |
| Fila de render e pacote de formatos (UI3) | Você gerar o mesmo vídeo em vários formatos com frequência |
| Importador do cartão SD (N7) | Houver espaço no disco |
| Legenda e hashtags (N11), relatório do voo (N8), mapa (N9), hyperlapse (N10), exportar a linha do tempo (N12), transições (MO11), sugestão de look (CO5) | Você pedir |
| Estabilização (N13) | Fora do plano: o gimbal já resolve |

## O que depende de você

- O ok para o commit da Fase E e, no fim de cada etapa, para a entrada na `main`.
- Editar um vídeo de verdade ao fim de cada etapa.
- Espaço no disco: restam 8,4 GB de 237. Em 30/11 havia um F: de 2 TB vazio, hoje desconectado; levar os voos antigos
  para ele resolve.
- Pendências da Fase E: um voo em D-Log M, para provar a cor, e o ok para baixar a lista de municípios do IBGE (botão
  📍).
- O teste cego da Fase D fica mais fácil depois da Etapa 2, porque não precisa renderizar as duas versões.

## Como cada etapa roda

1. Branch nova a partir da `main`.
2. Primeiro o teste que mostra o problema, depois a correção.
3. Validação numa cópia do Paraty; o voo real é só leitura.
4. Números antes e depois, na tabela abaixo.
5. Você edita um vídeo. Com o seu ok, commit, entrada na `main` e status atualizado aqui.

O padrão é uma etapa por vez. As Etapas 2 e 3 mexem quase só em partes diferentes (tela e motor) e podem andar juntas se
você tiver pressa.

## Como medir

| Medida | Hoje | Meta |
|---|---|---|
| Prévias renderizadas por vídeo pronto | 5 | 0 |
| Cenas trocadas à mão no storyboard | 18 em 4 vídeos | Metade |
| Final mexido à mão | 3 de 4 vídeos | 1 de 3 |
| Pares com a mesma vista em seis versões | 5 no "cachu", 3 no "praia" | 0, ou com aviso |
| Planos com speed ramp, quando pedido | 0 de 29 | Pelo menos 1 por vídeo, ou aviso do motivo |
| Controles à vista na aba, com 15 planos | 121 (25 depois da Etapa 4) | Até 40 |
| Vídeos com pico de som acima de 0 dB | 1 de 14 | 0 |
| Voos sem histórico | 2 de 3 | 0 |
| Planos quase parados sem movimento nenhum | 1 em cada 4 no Paraty | 0, ou por escolha sua |

## Riscos

| Risco | O que fazer |
|---|---|
| Disco cheio no meio de um render | Limite para as versões leves e checagem de espaço antes de gerar (2.1, 2.4) |
| Prévia diferente do vídeo final | As mesmas funções alimentam as duas, e um teste compara peça por peça. O zoom, o recorte e o nível são contas repetidas no navegador: mudou `movimento.py`, mude `pvFonte` |
| Pesos ajustados a um voo só | Triar de novo Saquarema e Trilhão antes de fixar os da Etapa 3 |
| O storyboard virar um editor completo e não terminar | A lista de ações das Decisões é o limite |
| `app.js` crescer demais (1.363 linhas) | O que é novo vai para arquivos próprios, como `web/previa.js` |

---

## Apêndice A — testes que embasam o plano

Feitos em 13/12/2026 com o código da Fase E, sobre uma cópia dos dados do Paraty; os takes originais só foram lidos.

| Pergunta | Resultado |
|---|---|
| A prévia ao vivo consegue mostrar a cor do render? | Sim. Tabela de 25³ em 0,1 s, com diferença média de 0,7 a 0,9 em 255; sem a cor, a diferença é de 10 a 14 |
| Quanto custam as versões leves? | 34 takes com cena aprovada somam 944 s: cerca de 3 min para gerar. Há um quadro-chave a cada 0,5 s, bom para saltar |
| A telemetria evita vista repetida? | Em seis versões: "cachu" de 5 para 2 pares, "praia" de 3 para 0, voo inteiro já em 0. Nota média entre −0,10 e +0,05 |
| Encurtar resolve a falta de cenas? | "Praia": 6 de 6 versões repetem cena com 35 s, 1 de 6 com 32 s e nenhuma com 23 s |
| Dá para prever o seu fechamento? | A c056 fica em 3º de 43 no voo e em 3º de 10 no recorte |
| Agrupar por lugar estraga a música? | Custo 0,1: de 33 para 25 trocas, e a correlação entre música e movimento cai no máximo 0,07. Custo 0,3: 16 trocas, e ela cai até 0,32 |
| Que limite faz o speed ramp funcionar? | Com 1 %/s (hoje), nenhuma cena; com 2, quatro; com 3, seis das 44 |
| Qual zoom lento é mais suave? | Variação entre quadros: `perspective` 0,04 px, escala por quadro 0,10, `zoompan` 0,21 |
| Dá para reconhecer vídeos renomeados? | Sim, 3 de 3: mesma duração e até 8 s de diferença na data. O segundo candidato fica a mais de 9 minutos |
| Quanto pesa o histórico de um voo? | 16 arquivos, 0,31 MB (0,03 compactado), mais 1,8 MB de análise e telemetria |
| Conferir o render atrasa muito? | Contar os quadros de um plano leva 0,06 s; ler o identificador do MP4, 0,05 s |

## Apêndice B — onde entrou cada ponto da análise

| Ponto | Itens |
|---|---|
| Dez problemas confirmados | 1.1 a 1.10 |
| Histórico, gabarito e testes de interface | 1.11 a 1.13, 3.7 |
| Prévia ao vivo, candidatas e conferências | 2.1 a 2.6 |
| Vista repetida | 2.4, 3.1 |
| Poucas cenas | 3.2 |
| Fechamento | 3.3 |
| Ordem por lugar e luz, recortes por GPS | 3.4 a 3.6 |
| Trecho, tirar, inserir, dividir e desfazer | 4.1 a 4.3 |
| Padrão diferente do seu estilo | 4.4 |
| Tela carregada e atalhos | 2.6, 4.5, 4.6 |
| Planos parados e Fase F | 5.1 a 5.4 |
| Fases G e H | Depois |
