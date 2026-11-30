# Edito Drone

Edição automática de vídeos de drone (DJI Mini 4 Pro, perfil Normal) para Reels/Shorts e YouTube.
Roda no Windows com ffmpeg + Python. Os originais **nunca** são alterados: tudo vai para `<pasta>\_saida\`.

## Instalação

```powershell
winget install Gyan.FFmpeg
py -3.12 -m venv .venv
.venv\Scripts\pip install -r requirements.lock
.venv\Scripts\python drone.py checar
```

`checar` mostra os encoders escolhidos (NVENC se houver GPU NVIDIA, senão Intel QuickSync, AMD AMF ou software) e
confere as bibliotecas. `requirements.lock` tem as versões testadas; `requirements.txt` só as faixas.

## Interface (recomendado)

Dê dois cliques em **`Edito Drone.bat`**. Abre no navegador uma página local (http://127.0.0.1:8765, só
acessível neste PC) com tudo: escolher o voo, triagem interativa, looks e LUTs, ajuste do recorte 9:16
arrastando, storyboard da montagem, prévia rápida, gerar Reels/YouTube/takes com barra de progresso e tempo
restante, e assistir ao resultado. Para encerrar, feche a janela preta do servidor (se ela já estava aberta
antes de atualizar o código, feche e abra de novo).

**Triagem interativa.** Clique numa cena para incluir/tirar; passe o mouse sobre a miniatura para percorrer o
trecho (scrub pelas miniaturas 1/s da triagem); **▶** abre o player (uma versão leve de 540p, gerada na
primeira vez que você abre o take, em `triagem\proxy\`) com a linha do tempo do arquivo, onde dá para tocar
o trecho em loop e mudar início e fim ("⇤ aqui" / "aqui ⇥"). **★** marca a cena como obrigatória: entra em
todos os vídeos do voo (a de maior nota entre as ★ costuma abrir). **⛔** nunca usar: fica fora e não aparece
nem nas sugestões do storyboard. Ordene por ordem do voo, nota ou manobra; filtre só as ★. Tudo isso é escolha
manual: rodar a triagem de novo mantém. O pedaço que você corta de uma cena vira uma cena "fora: cortado à
mão", para não voltar como aprovado.

**Storyboard (Gerar vídeo).** "Montar storyboard" planeja em segundos, sem renderizar, e mostra os planos
na ordem (com o recorte 9:16 de cada um no Reels). Arraste um plano pela imagem para mudar a ordem; **−/+**
muda a duração em batidas da música; **⇄** troca a cena (sugestões com material para a duração, pela nota);
**🔓/🔒** trava o plano. "Outra versão" sorteia de novo só os planos não travados (com nenhum travado, é uma
versão nova inteira) sem apagar os vídeos já gerados. "Prévia rápida" renderiza em 540p com a música em
~15–25 s; "Gerar vídeo" renderiza o storyboard em qualidade final. Se você mudar música, duração ou planos
depois de montar, o storyboard avisa; sem edições suas, ele é montado de novo sozinho ao gerar.

## Fluxo pela linha de comando

```powershell
$voo = "C:\Users\felipevidal\Documents\Drone\capturas\saopedro-saquarema"
$mus = "C:\...\musica.mp3"

# 1. triagem: cenas boas, contact sheet e JSON editável
.venv\Scripts\python drone.py triagem $voo

# 2. (opcional) comparar looks/LUTs
.venv\Scripts\python drone.py cor $voo --lut "Colorfull Scape" --antes-depois

# 3. (opcional) revisar o recorte 9:16
.venv\Scripts\python drone.py vertical $voo

# vídeos finais (planeja e renderiza de uma vez)
.venv\Scripts\python drone.py reels   $voo --musica $mus --look natural --titulo "Saquarema · RJ"

# ou em duas etapas: só planejar (storyboard em _saida\planoseels.json, editável) e depois renderizar
.venv\Scripts\python drone.py plano   $voo --formato reels --musica $mus
.venv\Scripts\python drone.py plano   $voo --formato reels --regerar      # outra versão, mantém os travados
.venv\Scripts\python drone.py reels   $voo --do-storyboard --previa --look natural   # prévia 540p
.venv\Scripts\python drone.py reels   $voo --do-storyboard --look natural --titulo "Saquarema · RJ"
.venv\Scripts\python drone.py youtube $voo --musica $mus --look natural --titulo "Saquarema · RJ" --duracao 60
.venv\Scripts\python drone.py takes   $voo --look natural
```

## Triagem

Cada arquivo perde sempre 0,5s nas pontas (`--corte-inicio`/`--corte-fim`) e, além disso, o início e o fim são
cortados pela análise do movimento: tranco/arrancada brusca, freada, ou drone parado antes de começar (ou depois
de terminar) um movimento, até no máximo 6s por ponta (`--sem-corte-auto` desliga). Esses trechos aparecem na
triagem como cenas "fora" com o motivo (ex.: `início: parado antes de mover`) — um clique reativa se o corte errou.
Cada cena guarda uma curva de qualidade que a montagem usa para pegar o **melhor pedaço** da cena.

**Telemetria e manobras.** Nos MP4 originais da DJI a triagem lê a telemetria gravada pelo drone (trilha `djmd`:
velocidade, altura, rumo, gimbal, GPS, balanço de branco e ISO, quadro a quadro — leva menos de 1 s por arquivo) e
classifica cada cena pelo tipo de plano: avanço, recuo, lateral, subida, descida, giro, órbita, revelação (gimbal
subindo), inclina, top-down ou pairando, com "rápido" a partir de 8 m/s. Sem telemetria (material reencodado ou de
outra câmera), o movimento vem só da imagem: fluxo óptico que mede deslizamento, giro **e escala** (avanço/recuo).
Tomadas longas são divididas onde a manobra muda (avanço → giro → subida), em pedaços de pelo menos 3 s
(`--manobra-min`, `0` desliga). A montagem usa essa "energia" do movimento para casar as cenas com a música — um voo
rápido olhando o horizonte, que quase não mexe a imagem, conta como rápido — e o speed ramp não acelera mais cena
em que o drone está rápido.

**Nota v2.** Estabilidade, suavidade, foco (nitidez comparada ao melhor quadro do próprio take, não a textura da
paisagem), exposição (com penalidade para área estourada/empastada), contraste, cor, ponto de interesse e o tipo de
manobra; parte de cada componente é a posição da cena entre as do próprio voo, para separar as boas quando todas
medem parecido. Os pesos ficam em `dronetools\pesos_nota.json`. Tremor e solavanco são medidos contra o normal do
próprio voo, com os valores de `--tremor-max`/`--acel-max` como teto (`--sem-limites-adaptativos` desliga).

**Alertas de captação** (no fim da triagem, no `triagem.json` e na interface): balanço de branco automático
variando, ISO alto, giro ou gimbal rápido demais, take curto.

Rodar a triagem de novo **mantém as suas escolhas**: cenas que você incluiu ou tirou à mão (e trechos com
`"manual": true` no JSON) ficam como estão, as cenas mantêm o ID quando o trecho é praticamente o mesmo e o
recorte 9:16 manual acompanha a cena. Para refazer tudo do zero: `--ignorar-manuais` (ou desmarque "Manter minhas
escolhas manuais" nos ajustes). A triagem anterior fica em `triagem.anterior.json`, e cada escolha sua fica
registrada em `triagem\escolhas.jsonl` (o gabarito usado para medir o acerto).

Os arquivos entram na ordem natural do nome (`voo-2` antes de `voo-10`).

### Laboratório

`drone.py laboratorio <pasta> [--tremor-max 0.15 ...] [--pesos outros.json]` reavalia um voo já triado pelo cache,
em segundos e sem gravar nada: mostra quantas cenas passariam com outros limites ou pesos, a faixa das notas, as
manobras, o top 5, quanto a velocidade medida pela imagem acompanha a telemetria e o acerto contra as suas
escolhas (falsos positivos e negativos, quantas das cenas que você incluiu estão no top 10).

## Testes

```powershell
.venv\Scripts\python -m unittest discover -s tests -t .
```

Inclui uma regressão com os voos reais (reavaliar o cache tem que reproduzir o `triagem.json`); outros voos via
variável `EDITO_VOOS` (pastas separadas por `;`).

## Onde fica cada coisa (`<pasta>\_saida\`)

| pasta | conteúdo |
|---|---|
| `final\` | **vídeos prontos para postar** + capa JPG |
| `triagem\` | `contact_sheet.jpg`, `triagem.json` (edite `selecionada`, `inicio`, `fim`) |
| `cor\` | comparações de looks e clipe antes/depois |
| `vertical\` | `enquadramento.json` (edite `x` e ponha `"manual": true`), folha do recorte |
| `reels\<musica>\`, `youtube\<musica>\` | planos limpos (sem título) para ajustes no CapCut, storyboard, `montagem.json` (o plano que gerou o vídeo) |
| `planos\` | storyboard de cada formato (`reels.json`…) e a prévia rápida (`reels_previa.mp4`) |
| `cache_planos\` | planos já renderizados, reaproveitados quando nada mudou (até ~3 GB; os mais antigos saem primeiro) |
| `triagem\proxy\` | versões leves (540p) dos takes para o player da triagem |
| `takes\` | takes soltos tratados |
| `logs\` | log completo de cada tarefa rodada pela interface |
| `projeto.json` | título, música e cor deste voo (a interface preenche sozinha) |

## Entrega

| formato | vídeo | áudio |
|---|---|---|
| reels | 1080x1920 H.264 High, 29,97 fps, ~16 Mbit/s | AAC 256k, -14 LUFS |
| youtube | 3840x2160 (ou `--resolucao 1080`) H.265 Main10, ~45 Mbit/s | AAC 256k, -14 LUFS |

Cortes na batida da música (BPM via librosa), trecho mais forte da música escolhido automaticamente
(ou `--inicio-musica`), gancho com a melhor cena, `--speed-ramp` para rampa 1x→2x→1x em takes lentos,
título opcional com fade, fade de saída (`--sem-fade` desliga). O brilho das cenas é aproximado da mediana do
voo para não haver saltos de exposição entre planos (`--sem-normalizar` desliga; vale também para `takes`).
Um render que falha ou é cancelado não apaga a versão anterior: tudo é feito numa pasta temporária.
Cada plano renderizado fica em cache pela sua assinatura (arquivo, trecho, recorte, cor, formato, título):
mudar só o título refaz só os planos com título (um Reels de 20 s: ~14 s em vez de ~40 s); dois planos são
renderizados ao mesmo tempo (três na prévia). Os planos limpos em `clipes\` são hardlinks do cache (não
ocupam espaço de novo).

Reels de 15 a 60s. Cada plano dura entre `--plano-min` e `--plano-max` (padrão 1,5–3,5s no Reels e 3–6s no
YouTube; `--plano 2` fixa): partes fortes da música ganham planos curtos, partes calmas planos longos, e
nenhum plano passa do trecho bom da sua cena. `--versao nova` (botão **Gerar outra versão**) monta uma
alternativa com outras cenas e cortes, salva como `..._v2.mp4`, `..._v3.mp4` sem apagar as anteriores
(a numeração é do voo: evita as cenas de todos os vídeos já gerados dele, com qualquer música).

Escolha das cenas: ranking pela nota da triagem, uma cena por arquivo e sem cenas visualmente parecidas;
a de maior nota abre o vídeo (gancho). Com `--ordem musica` (padrão) a música também conta: música agitada
favorece cenas com mais movimento (até +0,5 na nota) e os trechos fortes da música recebem as cenas que mais
andam, os calmos as tomadas lentas. `--ordem voo` mantém a ordem cronológica.
