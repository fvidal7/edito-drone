# Edito Drone

Edição automática de vídeos de drone (DJI Mini 4 Pro, perfil Normal, D-Log M ou HLG) para Reels/Shorts e YouTube.
Roda no Windows com ffmpeg + Python. Os originais **nunca** são alterados: as suas escolhas vão para
`<pasta>\_edicao\` (não apague) e o resto para `<pasta>\_saida\` (pode apagar quando quiser espaço).

**Stack:** Python 3.12 · ffmpeg (NVENC/QuickSync/AMF) · Flask · PySceneDetect · OpenCV · librosa  
**Status:** em uso nos meus voos com o DJI Mini 4 Pro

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
restante, e assistir ao resultado. Abrir de novo com o programa já aberto leva à mesma página, sem abrir outro.
Para encerrar, feche a janela preta do servidor (se ela já estava aberta antes de atualizar o código, feche e abra
de novo).

**Triagem interativa.** Clique numa cena para incluir/tirar; passe o mouse sobre a miniatura para percorrer o
trecho (scrub pelas miniaturas 1/s da triagem); **▶** abre o player (uma versão leve de 540p, gerada na
primeira vez que você abre o take, em `triagem\proxy\`) com a linha do tempo do arquivo, onde dá para tocar
o trecho em loop e mudar início e fim ("⇤ aqui" / "aqui ⇥"). **★** marca a cena como obrigatória: entra em
todos os vídeos do voo (a de maior nota entre as ★ costuma abrir). **⛔** nunca usar: fica fora e não aparece
nem nas sugestões do storyboard. Ordene por ordem do voo, nota ou manobra; filtre só as ★. Tudo isso é escolha
manual: rodar a triagem de novo mantém. O pedaço que você corta de uma cena vira uma cena "fora: cortado à
mão", para não voltar como aprovado.

**Recortes (vídeo de um assunto só).** Para um vídeo só com algumas cenas do voo — por exemplo, só os takes de
um motoqueiro no Trilhão — escolha "Escolhendo para: + novo recorte…" na Triagem e dê um nome. Com o recorte
escolhido, o clique põe/tira a cena **do recorte** (borda azul; **Shift**+clique pega todas as cenas do mesmo
arquivo; o player também tem "✂ Pôr no recorte"), sem mexer no usar/não usar, nas ★ nem no gabarito. Em Gerar
vídeo e Takes soltos, "Cenas: ✂ <recorte>" monta e renderiza só com as cenas dele — inclusive as que a
triagem descartou (um take "rápido" pode ser o melhor da moto); as ⛔ continuam de fora. O recorte tem
storyboard, prévia, versões (v2, v3…) e "postados" próprios, e o vídeo pronto leva o nome dele
(`<voo>_<recorte>_<musica>_reels.mp4`). A tela avisa quando o material do recorte é pouco para a duração
pedida (o vídeo sai mais curto). Num voo que passou por mais de um lugar (GPS), a Triagem sugere um recorte para cada
um: clique, dê o nome, e ele já vem com as cenas boas dali. Se a triagem rodar de novo, o recorte reencontra as cenas
pelo trecho do arquivo.

**Takes soltos (entregar só os takes).** Um arquivo por cena selecionada (ou do recorte escolhido), com o nome que você
der e o número da cena: `Saquarema 047.mp4`. Três qualidades:

- **original**: o trecho é copiado do arquivo do drone sem recodificar: mesma imagem, mesma cor, 4K, em poucos segundos.
  Look, LUT, ajustes e recorte 9:16 não entram. Ocupa uns 11 MB por segundo de take. Take em D-Log M sai com a cor
  lavada (a tela avisa).
- **4K com a cor** (H.265 10 bits): look, LUT e ajustes de cada cena; verticais em 2160x3840, horizontais em 3840x2160,
  nunca maior que o original. Leva uns 15 s ou mais por take e usa mais de 1 GB de memória.
- **1080p com a cor** (H.264): o mais leve.

Formato **tudo 16:9**: as horizontais e as verticais com a câmera reta para baixo, giradas inteiras (só em 4K ou
1080p: a qualidade original não recodifica).

Sem "Salvar em", os arquivos caem em `_saida\takes\`; com uma pasta escolhida, vão para uma subpasta com o nome e a
qualidade (`Saquarema - qualidade original`), que apagar a `_saida` não atinge. Exportar de novo só refaz o que mudou, e
arquivo que já estava ali e não saiu do programa nunca é trocado.

**Melhores takes (compilado de vários voos).** O **♥** na cena, ou no player, guarda uma cópia do trecho na biblioteca, na
qualidade e cor originais: `2026-08-30 Saquarema 047.mp4`. Ela fica fora dos voos (`Documentos\Drone\melhores takes`, ou
onde as Configurações mandarem), então apagar a `_saida`, ou o voo inteiro, não mexe nela. O botão **♥ Melhores takes**
embaixo do voo abre a biblioteca como se fosse um voo: tudo o que existe para um voo vale para ela, com um look só para
todos os takes. A Triagem dela não corta nada, só mede os takes novos, e sugere um compilado por mês e por ano; quando você
guarda mais takes de um mês que já virou recorte, ela oferece pôr os novos nele. Clicar no ♥ de novo apaga a cópia (pergunta
antes, e avisa se o original não existe mais). O trecho guardado é o do momento do clique: se mudar o início ou o fim da
cena depois, tire e guarde de novo.

**Storyboard (Gerar vídeo).** "Montar storyboard" planeja em segundos, sem renderizar, e mostra os planos
na ordem (com o recorte 9:16 de cada um no Reels). Arraste um plano pela imagem para mudar a ordem. Clicar no
plano abre o painel dele, com:

- **− batida / + batida**: a duração, em batidas da música. O vídeo fica mais curto ou mais longo.
- **Travar**: "Outra versão" não mexe nele.
- **Trecho**: a tira mostra a cena inteira, e a janela clara é o pedaço usado. Arraste (ou Alt + setas, 0,5 s por vez)
  para escolher outro; a duração e as batidas não mudam, e o início escolhido por você não é mais mexido sozinho.
- **Sugerir outra cena** e **Trocar por**: as cenas que cabem no plano, com o motivo da sugerida. Passar o mouse toca a
  cena, clicar troca.
- **Dividir**: corta o plano em dois numa batida. **Inserir cena**: divide e põe outra cena na segunda metade.
- **Tirar**: o plano vizinho ocupa o tempo. Nos três casos o final da música não muda.
- **⛔ Nunca usar**: troca a cena e a tira de todas as gerações.
- **Zoom lento**: plano quase parado ganha até 6% de aproximação (ou de afastamento, se a câmera já recua), sem perder
  nitidez. O automático cuida disso; dá para escolher em cada plano ou desligar tudo em Mais opções.
- **Nivelar**: endireita o horizonte, em graus, com um corte leve nas bordas. **medir** sugere o valor quando a linha do
  horizonte é clara; nos outros casos, acerte no olho pelas linhas que aparecem sobre a prévia.
- **Enquadrar…** (take horizontal em vídeo 9:16, 4:5 ou 1:1, ou take vertical numa faixa de **3 takes juntos**): mostra o
  take inteiro com o recorte por cima (no vertical, a tira da altura que aparece na faixa). **Seguir um
  assunto**: pare onde ele aparece bem e clique nele; o recorte anda junto na cena inteira. **Marcar à mão**: arraste o
  recorte em vários momentos e ele vai de um ponto ao outro. Vale para a cena em todos os formatos e fica fora do Ctrl+Z:
  para desfazer, **Voltar ao automático**.
- **Take para baixo entra girado**: o take gravado com a câmera reta para baixo (sem horizonte) entra girado 90° e
  inteiro, em vez de recortado: o horizontal no vídeo 9:16 ou 4:5, o vertical numa faixa de **3 takes juntos** e no vídeo
  do YouTube (16:9), onde nenhum outro vertical entra. O lado é o que faz a imagem andar para a direita ou para cima. Em
  **Enquadrar…**, **Girar 90°** troca o lado, gira qualquer outra cena ou desliga (**não girar**; um vertical assim fica
  fora do 16:9), e **Automático** volta à escolha do programa. Vale para a cena em todos os vídeos.
- **Juntar 3 takes** (vídeo 9:16 ou 4:5): a tela se divide em três faixas, uma em cima da outra, cada uma com um take,
  tocando ao mesmo tempo. A cena do plano fica no meio, com o mesmo trecho, e o programa escolhe as outras duas entre as
  que ainda não estão no vídeo, os takes gravados na horizontal antes. Clique numa das três imagens para escolher em qual
  mexer: trecho, troca, ⛔, nível e cor valem só para ela. **↑ Subir** e **↓ Descer** mudam a ordem, e **Separar: fica só
  este** volta a um plano comum. Batidas, legenda e trava são do plano. No 9:16 um take horizontal aparece quase inteiro
  (perde uns 5% nas laterais); no 4:5 a faixa é mais baixa e corta um quarto da altura. De um take vertical aparece uma
  tira da altura, na largura toda: a do meio, ou a que você escolher em **Enquadrar…** com a faixa selecionada (arrastando
  ou seguindo um assunto, como nas cenas horizontais; vale para a cena em todos os vídeos). Um vertical em que a imagem sobe
  ou desce depressa só entra se não houver outro: na faixa ela passaria voando, e a lista de troca avisa "corre na faixa".
  Sem speed ramp nem zoom lento. Para o programa já montar assim, escolha quantas em **Cenas com 3 takes juntos** (Mais
  opções): elas vão para os planos mais longos do vídeo, que dão tempo de olhar os três.
- **Ilusão**: transforma o plano numa das quatro ilusões da aba **Ilusões** (veja abaixo). **Mesmo céu** e **virada** usam
  outra cena: no mesmo céu o programa escolhe a que mais combina entre as que ainda não estão no vídeo; a virada junta este
  plano com o seguinte. Clique numa das duas imagens para escolher em qual mexer: trecho, troca, nível e cor valem só para
  ela. **Trocar de lugar** inverte as duas e **Desfazer** volta ao plano comum (na virada, aos dois planos). Na virada, dá para
  mudar em que batida a câmera passa de um lugar para o outro. Sem speed ramp nem zoom lento.
- **Legenda**: um texto que se desenha na tela enquanto o plano passa. **Lugar** marca o ponto com a lente da marca e
  sublinha o nome; embaixo cabe uma linha sua. A **hora** da gravação e a **altura** do drone, que muda com o voo, só
  aparecem se você marcar.
  **Frase** entra palavra por palavra e sublinha a última. Onde o GPS diz que o vídeo muda de lugar, o card avisa. A
  legenda anda com o plano, vai junto com a cena em **Montar storyboard** e **Outra versão**, espera o título sair e dura de
  2 a 4 s; se não couber, ou se a cena mudar depois, a conferência avisa. Apague o texto (ou ✕) para tirar.
- **Cor desta cena**: exposição, contraste, partes claras, sombras, temperatura, verde ↔ magenta e saturação só daquela
  cena, com a prévia mudando enquanto você arrasta. Dá também para pôr outro look nela, ou deixá-la sem look, e mudar a
  **força do look**. **Segure: sem o ajuste** mostra como ela estava, **Tirar o ajuste** volta à cor do vídeo e dois
  cliques num controle o zeram. O ajuste é da cena: vale nos outros vídeos, formatos e takes soltos do voo, continua ao
  mudar o trecho ou rodar a triagem de novo e entra no Ctrl+Z. Os outros planos não mudam nem são refeitos.

"Outra versão" sorteia de novo só os planos não travados (com nenhum travado, é uma
versão nova inteira) sem apagar os vídeos já gerados. "prévia em arquivo" (em Mais opções) ainda renderiza em 540p com a
música em ~15–25 s, para quem quiser o arquivo; "Gerar vídeo" renderiza o storyboard em qualidade final. Se você mudar música, duração ou planos
depois de montar, o storyboard avisa. Se faltarem cenas para a duração pedida, o vídeo sai mais curto, sem repetir
nenhuma, e um botão oferece repetir para chegar ao tempo todo; sem edições suas, ele é montado de novo sozinho ao gerar. O plano que
abre o vídeo leva a etiqueta **gancho**, o que entra no salto de energia da música leva **drop**, o que fecha leva
**final** (cena calma, de preferência se afastando, subindo ou vista de cima), e os planos em câmera lenta mostram a velocidade (0,8x, 0,5x…).

**Ilusões.** Vídeos curtos e sem som, para posts soltos, feitos das cenas do voo. A aba já sugere as combinações que ficam
melhores; escolha uma, troque as cenas, o trecho, a duração e o formato (9:16, 4:5, 1:1 ou 16:9) e veja a amostra. **Ver em
movimento** faz uma versão rápida; **Exportar vídeo** faz a final, na pasta `ilusoes` dos vídeos prontos. Usam a cor da aba Cor.
- **Mesmo céu**: dois lugares com o mesmo céu no meio, um deles de ponta-cabeça. Pode ser um chão em cima e outro embaixo,
  ou um de cada lado (assim um take horizontal entra inteiro num vídeo em pé). Com a mesma cena nos dois, o mundo se dobra
  sobre ele mesmo; com dois pores do sol, eles dividem o sol.
- **Virada de mundo**: a câmera sobe para o céu, dá meia-volta e pousa em outro lugar, num movimento só. O ritmo pode ser
  suave ou rápido.
- **Espelho**: metade do take e o reflexo dela: um lugar simétrico que não existe.
- **Planetinha**: o chão vira uma bola girando no céu.

As duas primeiras precisam de cenas em que o céu apareça; onde ele é pouco, a conferência avisa.

**Pixel art.** Um quadro do voo vira uma cena de videogame em movimento: 12 s em pé (9:16), em loop perfeito e sem som.
Funciona com a câmera olhando reto para baixo; esses takes aparecem primeiro na lista quando o voo já foi triado.
1. Escolha o take, o momento e o enquadre (recortado em pé ou girado inteiro) e clique em **Usar este quadro**.
2. Marque o que há na foto. Comece pela **água** e depois a **areia**, passando um pouco por cima dela: o que é marcado depois
   cobre o que veio antes. **Áreas** (areia, mata, grama, rua, telhado…) são contornadas com cliques ou desenhando sem
   soltar; **linhas** (píer, trilha) vão ponto a ponto; **objetos** (barcos, caiaques, carros, pessoas, árvores,
   guarda-sóis, garças) entram com um clique ou arrastando. O que ficar sem marca vira a própria foto em poucas cores.
3. A cena aparece ao lado a cada marca. As cores e a direção das ondas saem da foto; dá para trocar a cor de cada coisa e
   deixar a água mais viva ou mais clara. Se uma espuma ou sombra estragar a cor da água, use **Ignorar na água**.
4. **Ver em movimento** toca o loop, e **Exportar** grava o MP4 (1080x1920) e o GIF na pasta `pixel art` dos vídeos prontos.

As cenas ficam guardadas no voo, e a Ctrl+Z desfaz. Roda do mouse aproxima a foto; arrastar o fundo anda nela.

**Desfazer e atalhos.** **Ctrl+Z** e **Ctrl+Y** (ou os botões) voltam e refazem as últimas 50 edições do storyboard,
inclusive montar de novo e a marca ⛔ posta por ali, mesmo depois de fechar o programa. Cada formato e cada recorte tem o
seu histórico. **Espaço** toca, **← →** mudam de plano, **+ −** mudam as batidas, **T** trava, **Del** tira e **?**
mostra a lista. Dentro de um campo de texto, as teclas são do campo.

**Estilos.** O campo Estilo preenche de uma vez duração, planos, fps, câmera lenta, speed ramp, ordem, cor e modelo do
título. Vêm três: **Cinematográfico** (35 s, planos de 3 a 8 s, 24 fps, look dramático com a LUT CityScape; é o padrão),
**Batida** (20 s, planos curtos, 30 fps) e **Viagem** (por lugar). Mudou algum campo? Ele mostra "ajustado à mão", e
**Salvar como meu padrão** faz os voos novos abrirem assim. Voo que já tem storyboard abre com as opções dele. Como criar
outros: [estilos/README.md](estilos/README.md).

**Cor.** A aba mostra uma galeria de looks em cima de quadros do próprio voo (até 8 cenas, escolhidas para serem bem
diferentes em luz e cor). Vêm 21, em dois grupos: **Suaves** (Natural, Dramático, Golden hour, Tropical, Filme…) e
**Exagerados**, de cores fortes de propósito (Vívido, Fogo no céu, Céu magenta, Caribe, Teal & orange, Outono, Esmeralda,
Infravermelho, Neon, Noite dourada). As LUTs da sua pasta aparecem embaixo e somam com o look. Segurar a imagem mostra o
original. **Criar um look a partir deste** abre os controles de luz, cor geral, cada cor (clique na imagem para escolher a
daquele ponto) e tinta das sombras e das partes claras, com a imagem mudando na hora; o look salvo aparece em **Meus
looks** em todos os voos e pode ser editado, renomeado, apagado e exportado como `.cube` para o DaVinci ou o Premiere.
Editou um look? O próximo vídeo refaz só os planos com ele. Uma cena só ficou escura ou azulada? Acerte no painel do plano,
em **Cor desta cena**. O formato dos arquivos: [looks/README.md](looks/README.md).

**Prévia ao vivo.** Ao lado do storyboard o vídeo toca na hora, sem renderizar: as versões leves dos takes na
ordem dos planos, com a música, a cor (look e LUT, aplicados pela mesma conta do render), o recorte 9:16, o
título, as legendas, a marca d'água e o escurecimento do fim. Trocar uma cena, mudar a ordem ou o look na aba Cor muda a
prévia e ela continua do mesmo ponto (ou do plano que você mexeu). **Espaço** toca/pausa. A fita embaixo mostra
os planos proporcionais à duração (clicar toca dali; travados e planos com aviso aparecem marcados) e a
**conferência** lista o que costuma estragar um vídeo — cena ou vista repetida, cena ⛔, material que acaba antes
do plano, título fora da área livre, duração além do formato, speed ramp que não entrou, disco —, cada aviso
levando ao plano. A abertura e o encerramento em vídeo não tocam na prévia (ela avisa que entram). As versões
leves são feitas em segundo plano depois da triagem, começando pelos takes do storyboard (uns 3 min num voo como o
Paraty); somando os voos, ficam até 2 GB, e as usadas há mais tempo saem primeiro.

**Música.** Abaixo da música aparece a forma de onda com as seções (letras iguais = partes que se repetem, como
o refrão; a cor indica a energia), as marcas de frase e os acentos, e o trecho que vai para o vídeo. Arraste o
trecho (ou clique em outro ponto) para mudar onde ele começa — ele encaixa no início de frase mais perto e o
fim é recalculado para fechar uma frase; duplo clique ou **automático** volta à escolha sozinha. **▶ ouvir o
trecho** toca só ele.

**Configurações (⚙).** Logo da marca d'água (posição, tamanho, opacidade, com prévia num quadro 9:16),
vinheta de abertura/encerramento, LUT D-Log M, pastas (voos, LUTs, músicas, vídeos prontos) e fontes. Valem para
todos os voos e ficam em `%APPDATA%\Edito Drone\config.json` (`drone.py config` mostra e muda pela linha de
comando). Em Gerar vídeo, **Marca d'água** e **Vinheta** ligam/desligam o que foi configurado; o **modelo do
título** (avião, mínimo, cinematográfico ou legenda inferior) e **📍 local** (cidade · UF pelo GPS do voo) ficam junto
do título. A vinheta é um arquivo só nas Configurações; para ter uma feita para cada formato, deixe as outras na
mesma pasta, com o mesmo nome e o final do formato: `fim_9x16.mp4`, `fim_4x5.mp4`, `fim_1x1.mp4`, `fim_16x9.mp4`.
O programa escolhe sozinho; sem a do formato, usa a configurada, inteira no quadro sobre fundo preto.

**Traçado do voo (✈).** O caminho que o drone fez no ar, desenhado pelo GPS dos takes: um cartão por voo do dia (takes
com mais de 30 min ou 2 km entre eles são voos diferentes). **Salvar pôster** faz uma imagem 4:5 na hora; **Criar
filme** faz 7 s em 9:16, sem som, em que o avião desenha o voo e termina no símbolo da marca. Escreva o nome do lugar
ou deixe em branco. A altura é exagerada para aparecer, e o pontilhado liga uma gravação à outra: ali o caminho é
estimado. São arquivos separados, para posts de apoio, e vão para a pasta de vídeos prontos. Takes sem GPS (ou do
drone parado) ficam de fora.

**Terminar o vídeo com o traçado.** Em Gerar vídeo › Mais opções, **Terminar com o traçado do voo** põe o desenho no fim
do vídeo, no lugar da vinheta de encerramento: 7 s no formato do vídeo, com o nome do lugar pequeno em cima, o símbolo, o
letreiro "blue loop" e o @, e a música por baixo. Vem desmarcada e vale só para o vídeo que você está fazendo. O app usa o voo de onde veio a maior parte do
vídeo; com mais de um voo na pasta, dá para trocar. O nome é o da aba Traçado do voo ou, sem ele, o lugar do título.

**Capa com a linha azul.** Nos vídeos do Instagram (Reels, 4:5 e 1:1) a capa pode levar a linha da marca, que dá uma
volta em torno do assunto e emenda de uma capa na outra na grade do perfil. A caixinha em Gerar vídeo › Mais opções diz
se o próximo vídeo sai com ela. Em **Vídeos prontos**, abra **capa**: ali dá para ligar, desligar, trocar o nome escrito
e **clicar onde a volta deve ficar**, sem gerar o vídeo de novo; desligar devolve a capa com o título.

**Vídeos prontos.** Cada vídeo mostra formato, música, versão, duração, planos e onde o trecho começa e
termina. Marque dois para **Comparar lado a lado** (tocam juntos; o som vem do lado escolhido) ou para o
**Teste cego** (a ordem é sorteada e os nomes só aparecem depois do seu voto, que fica no gabarito). **★ postado**
marca o vídeo que você publicou: os próximos vídeos do voo (qualquer formato e música) preferem outras cenas.
**apagar** tira o vídeo, a capa e a pasta da versão (vídeo postado fica protegido). Pode renomear o vídeo e guardá-lo em subpastas da pasta
de vídeos prontos: ele leva um identificador dentro do MP4 e continua na lista. Gerar de novo refaz a versão por
cima, menos se ela está ★ postada, foi renomeada por você ou está aberta no player: aí sai como a versão seguinte,
com um aviso. **Liberar espaço…** mostra quanto cada
coisa ocupa na `_saida` do voo e apaga só o que você marcar.

## Fluxo pela linha de comando

```powershell
$voo = "C:\Users\felipevidal\Documents\Drone\capturas\saopedro-saquarema"
$mus = "C:\...\musica.mp3"

# 1. triagem: cenas boas, contact sheet e JSON editável
.venv\Scripts\python drone.py triagem $voo

# 2. (opcional) comparar looks/LUTs (todos os nomes: drone.py looks)
.venv\Scripts\python drone.py cor $voo --lut "Colorfull Scape" --antes-depois

# 3. (opcional) revisar o recorte 9:16
.venv\Scripts\python drone.py vertical $voo

# vídeos finais (planeja e renderiza de uma vez)
.venv\Scripts\python drone.py reels   $voo --musica $mus --look natural --titulo "Saquarema · RJ"

# ou em duas etapas: só planejar (storyboard em _edicao\planos\reels.json, editável) e depois renderizar
.venv\Scripts\python drone.py plano   $voo --formato reels --musica $mus
.venv\Scripts\python drone.py plano   $voo --formato reels --regerar      # outra versão, mantém os travados
.venv\Scripts\python drone.py plano   $voo --formato reels --musica $mus --trios 2   # 2 cenas com 3 takes juntos
.venv\Scripts\python drone.py reels   $voo --do-storyboard --previa --look natural   # prévia 540p
.venv\Scripts\python drone.py reels   $voo --do-storyboard --look natural --titulo "Saquarema · RJ"
.venv\Scripts\python drone.py youtube $voo --musica $mus --look natural --titulo "Saquarema · RJ" --duracao 60
.venv\Scripts\python drone.py takes   $voo --look natural
# só os takes, para entregar: cópia sem recodificar, ou em 4K com a cor
.venv\Scripts\python drone.py takes   $voo --qualidade original --destino "D:\Entregas" --nome "Cliente Ana"
.venv\Scripts\python drone.py takes   $voo --qualidade 4k --look natural
# ilusões para posts soltos: sem --cenas, lista as combinações sugeridas (tipos: ceu, virada, espelho, planeta)
.venv\Scripts\python drone.py ilusao  $voo
.venv\Scripts\python drone.py ilusao  $voo --tipo virada --cenas c012,c047 --duracao 6 --look natural
# pixel art: exporta uma cena marcada na aba (sem --cena, lista as do voo); --sem-gif, --sem-marca
.venv\Scripts\python drone.py pixel   $voo --cena 14431c1e177d
# biblioteca Melhores takes: guardar cenas do voo; sem nada, lista o que há nela
.venv\Scripts\python drone.py melhores $voo --cenas c012,c047
.venv\Scripts\python drone.py melhores
# feed do Instagram (4:5 ou 1:1), título cinematográfico, sem a vinheta
.venv\Scripts\python drone.py reels   $voo --destino feed45 --musica $mus --look natural --titulo "Saquarema" --modelo-titulo cinema --sem-vinheta
# capa sem a linha azul: --sem-capa-linha (reels, 4:5 e 1:1)
# traçado do voo pelo GPS: sem --voo, lista os voos; pôster 4:5 e, com --filme, o filme de 7 s
.venv\Scripts\python drone.py tracado $voo
.venv\Scripts\python drone.py tracado $voo --voo 20260830_1659 --nome "Saquarema" --filme
# vídeo que termina com o traçado, no lugar da vinheta de encerramento (sem dizer o voo, o da maior parte do vídeo)
.venv\Scripts\python drone.py reels   $voo --do-storyboard --look natural --titulo "Saquarema · RJ" --final-tracado
# configurações (marca d'água, vinheta…) e local pelo GPS
.venv\Scripts\python drone.py config marca.arquivo "C:\Users\felipevidal\Documents\Drone\WATERMARK INSTA.mp4"
.venv\Scripts\python drone.py config vinheta.encerramento "C:\Users\felipevidal\Documents\Drone\WATERMARK INSTA.mp4"
.venv\Scripts\python drone.py local   $voo
# recortes (criados na interface): reels/youtube/plano/takes aceitam --recorte <nome>
.venv\Scripts\python drone.py recortes $voo
.venv\Scripts\python drone.py plano   $voo --formato reels --musica $mus --recorte motoqueiro-azul
.venv\Scripts\python drone.py reels   $voo --do-storyboard --look natural --recorte motoqueiro-azul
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
escolhas manuais" nos ajustes). A triagem anterior fica em `triagem.anterior.json`
(usada sozinha, com aviso, se o `triagem.json` se corromper), e cada escolha sua fica
registrada em `triagem\escolhas.jsonl` (o gabarito usado para medir o acerto).

Os arquivos entram na ordem natural do nome (`voo-2` antes de `voo-10`).

### Hiperlapse

O Mini 4 Pro salva cada hiperlapse como uma pasta de fotos (`HYPERLAPSE_0001.JPG`…, uma a cada 2 s). Uma subpasta do
voo com pelo menos 10 dessas fotos entra na triagem como um take, com o nome da pasta (ex.: `001_0094`): ponha as
pastas dentro do voo para misturar com as outras cenas, ou abra uma pasta só de hiperlapses como voo. A triagem
monta o vídeo de cada um (`hiperlapse.py`, 2 a 6 min por hiperlapse de 12 MP) em `_saida\hiperlapse\`:

- **uma foto por quadro**, como no vídeo que o drone faz: 125 fotos viram 4,2 s. Com menos de 60 fotos daria menos de
  2 s, que a triagem descarta; aí o automático põe quadros intermediários (38 fotos viram 2,5 s). Para ficar mais
  lento, escolha até 4 quadros por foto. Os do meio saem por fluxo óptico, com os detalhes de uma foto só, porque
  misturar as duas borra;
- **estável:** com o drone pairando, cada foto é alinhada à do meio da série por um modelo da câmera (o gimbal gira um
  pouco e o drone balança sobre o chão; o céu só gira) e a imagem fica travada. Com o drone andando, o caminho é
  suavizado. A medida é feita abaixo do horizonte, calculado pela inclinação do gimbal gravada na foto, porque as
  nuvens andam. Um corte fixo nas bordas, o menor possível, esconde a correção (1% a 2% nos de teste);
- **sem cintilação:** a exposição e o branco automáticos mudam em degraus de uma foto para outra; cada tom, das sombras
  às luzes, passa a seguir uma curva suave. Uma ou duas fotos bem mais claras que as vizinhas dos dois lados (um raio)
  ficam de fora da conta e continuam aparecendo;
- **nítido:** um realce como o do drone, que poupa o ruído do céu, e HEVC de 10 bits pelo x265, que não transforma as
  nuvens em blocos. Usa ~1,7 GB de memória enquanto monta, e o arquivo fica com 30 a 35 MB por segundo de vídeo.

Na aba Triagem, o quadro 🎞 dos hiperlapses mostra cada um (fotos, tempo real, como ficou o vídeo) e deixa escolher a
duração e desligar a estabilização ou a correção da cintilação. A escolha fica em `_edicao\hiperlapse.json`; rodar a
triagem refaz só aquele vídeo, e as cenas e os planos que já usavam o hiperlapse são levados para as mesmas fotos.
Na triagem um hiperlapse não perde as pontas nem é dividido por manobra (a manobra é "hiperlapse"); a posição e o
gimbal das fotos viram telemetria (📍 local, lugares). Na montagem ele não ganha speed ramp (o tempo já está
acelerado) e conta como bom fechamento; zoom lento e Enquadrar valem como em qualquer take. Apagou a `_saida`? A
triagem, o render e a exportação de takes montam de novo das fotos.

### Laboratório

`drone.py laboratorio <pasta> [--tremor-max 0.15 ...] [--pesos outros.json]` reavalia um voo já triado pelo cache,
em segundos e sem gravar nada: mostra quantas cenas passariam com outros limites ou pesos, a faixa das notas, as
manobras, o top 5, quanto a velocidade medida pela imagem acompanha a telemetria e o acerto contra as suas
escolhas (falsos positivos e negativos, quantas das cenas que você incluiu estão no top 10). Também confronta as suas trocas no storyboard com as regras da
montagem: em quantas a regra já apontava para a cena que você escolheu.

## Testes

```powershell
.venv\Scripts\python -m unittest discover -s tests -t .
```

Inclui uma regressão com o Paraty (reavaliar o cache tem que reproduzir o `triagem.json`, sem gravar nada no voo);
outros voos via variável `EDITO_VOOS` (pastas separadas por `;`).

## Onde fica cada coisa

Cada voo tem duas pastas, e cada uma traz um `LEIA-ME.txt` dizendo se pode ser apagada. Os vídeos prontos ficam fora
das duas, na pasta de vídeos prontos das Configurações.

### `<pasta>\_edicao\` — não apague (~1 MB)

O que só você pode refazer. Se mover ou copiar o voo, leve esta pasta junto.

| pasta | conteúdo |
|---|---|
| `triagem\` | `triagem.json` (edite `selecionada`, `inicio`, `fim`), a triagem anterior e `escolhas.jsonl` (o que você incluiu, tirou e trocou) |
| `planos\` | storyboard de cada formato (`reels.json`…) e, em `historico\`, as últimas 50 edições de cada um |
| `reels\<musica>\`, `youtube\<musica>\` | `montagem.json`: o plano que gerou cada vídeo e se ele está ★ postado |
| `recortes\<recorte>\` | `recorte.json` (as cenas do recorte) e os storyboards e montagens dele |
| `vertical\enquadramento.json` | recorte 9:16 de cada cena, com o assunto seguido e os pontos marcados (ou edite `x` e ponha `"manual": true`), e o giro escolhido (`"girar"`: 90, -90 ou 0) |
| `projeto.json` | título, música, cor, modelo do título e perfil de cor (se forçado) deste voo (a interface preenche sozinha) |
| `cor_cenas.json` | a cor própria de cada cena: ajustes, look e força (só as que você mudou) |
| `takes.json` | os takes soltos já exportados e para onde foram (para só refazer o que mudou) |
| `ilusoes.json` | as ilusões já exportadas: cenas, trechos e ajustes de cada uma |
| `pixel\` | cada cena em pixel art: o quadro de onde veio, o que você marcou e o que já foi exportado |
| `melhores.json`, `telemetria\` | só na biblioteca Melhores takes: de que voo e cena veio cada take, e os dados de voo dele |
| `hiperlapse.json` | duração, estabilizar e tirar a cintilação de cada hiperlapse do voo |

### `<pasta>\_saida\` — pode apagar inteira

Tudo aqui é refeito. Depois de apagar, rode a triagem uma vez: ela refaz as miniaturas e as medições e mantém as suas
escolhas. Antes, confira só `takes\`, se você exportou takes soltos, e `final\`, que guarda vídeos prontos de versões
antigas do programa.

| pasta | conteúdo |
|---|---|
| `triagem\` | `contact_sheet.jpg`, miniaturas, medições (`cache\`) e versões leves (960 px no lado maior) dos takes para o player e a prévia ao vivo (`proxy\`) |
| `previa\` | imagem do título para a prévia ao vivo |
| `cache_planos\` | planos já renderizados, reaproveitados quando nada mudou (até ~3 GB; os mais antigos saem primeiro) |
| `reels\<musica>\`, `youtube\<musica>\` | folha do storyboard de cada versão e o quadro da capa (`capa_base.jpg` e `capa_normal.jpg`, para ligar e desligar a linha azul); `clipes\` com os planos soltos para o CapCut, só se ligados nas Configurações |
| `planos\` | prévia rápida de cada formato (`reels_previa.mp4`) e da aba Ilusões (`ilusao_previa.mp4`) |
| `pixel\` | o quadro e a miniatura de cada cena em pixel art, refeitos do take |
| `recortes\<recorte>\` | o mesmo, para cada recorte |
| `cor\`, `vertical\` | quadros da galeria de looks (`cor\quadros\`), clipe antes/depois e folha do recorte 9:16 |
| `takes\` | takes soltos exportados sem escolher outra pasta: `qualidade-original\` ou `<formato>_[4k_]<cor>\` (os de um recorte começam com o nome dele); exportar de novo só refaz os que mudaram |
| `logs\` | log completo de cada tarefa rodada pela interface |
| `hiperlapse\` | o vídeo montado de cada hiperlapse (`<pasta>.mp4`), o que ele usou (`.json`) e os dados lidos das fotos (`.fotos.json`); refeito das fotos |
| `perfil_cor.json` | perfil de cor detectado de cada take de 10 bits (D-Log M / HLG) |
| `luts\`, `marca\` | cópias com nome simples da LUT e da marca d'água já preparada (o ffmpeg engasga com acentos) |

Os looks que você cria ficam em `%APPDATA%\Edito Drone\looks\`, fora dos voos: apagar a `_saida` não mexe neles.

Voos feitos antes dessa divisão são arrumados sozinhos na primeira vez que você os abre.

## Entrega

| formato | vídeo | áudio |
|---|---|---|
| reels | 1080x1920 H.264 High, 29,97 fps, ~16 Mbit/s | AAC 256k, -14 LUFS |
| feed45 / quadrado (`reels --destino`) | 1080x1350 / 1080x1080 H.264 High | AAC 256k, -14 LUFS |
| youtube | 3840x2160 (ou `--resolucao 1080`) H.265 Main10, ~45 Mbit/s | AAC 256k, -14 LUFS |

Cortes na batida da música (BPM via librosa), trecho escolhido pela estrutura da música (ou `--inicio-musica`),
gancho com a cena de mais impacto, `--speed-ramp` para rampa 1x→2x→1x em takes lentos, título opcional com
fade, escurecer no final (`--sem-fade` desliga). O brilho das cenas é aproximado da mediana do
voo para não haver saltos de exposição entre planos (`--sem-normalizar` desliga; vale também para `takes`).
Um render que falha ou é cancelado não apaga a versão anterior: tudo é feito numa pasta temporária.
O volume é medido depois da compressão do áudio e, se o pico passar de -1 dB, o áudio é refeito com um limitador.
No fim, o vídeo pronto é conferido (duração, quadros, volume, pico, trechos pretos ou congelados) e o resultado
aparece no cartão dele em Vídeos prontos.
Cada plano renderizado fica em cache pela sua assinatura (arquivo, trecho, recorte, cor, formato, título):
mudar só o título refaz só os planos com título (um Reels de 20 s: ~14 s em vez de ~40 s); dois planos são
renderizados ao mesmo tempo (três na prévia). Os planos soltos para o CapCut ficam
desligados; ligados nas Configurações, dividem o espaço com o cache, mas continuam no disco depois que ele é limpo.

Reels/Shorts/TikTok e feed de 10–15 s a 3 min. Cada plano dura entre `--plano-min` e `--plano-max` (padrão 1,5–3,5s no Reels e 3–6s no
YouTube; `--plano 2` fixa): partes fortes da música ganham planos curtos, partes calmas planos longos, e
nenhum plano passa do trecho bom da sua cena. `--versao nova` (botão **Gerar outra versão**) monta uma
alternativa com outras cenas e cortes, salva como `..._v2.mp4`, `..._v3.mp4` sem apagar as anteriores
(a numeração é do voo: evita as cenas de todos os vídeos já gerados dele, com qualquer música).

Escolha das cenas: ranking pela nota da triagem, uma cena por arquivo e sem vista repetida (pela telemetria: posição,
altura e direção da câmera no pedaço usado; sem telemetria, pela cor da miniatura); a de maior impacto abre o vídeo
(gancho) e uma cena calma fecha (final). Com `--ordem musica` (padrão) a música também conta: música agitada
favorece cenas com mais movimento (até +0,5 na nota) e os trechos fortes da música recebem as cenas que mais
andam, os calmos as tomadas lentas. Pular de um lugar para outro tem um custo pequeno; com
`--ordem lugar` ele é alto, e os planos de cada lugar ficam juntos (vídeo de viagem). `--ordem voo` mantém a ordem
cronológica. Faltando cenas, o vídeo sai mais curto; `--repetir` repete cenas para chegar à duração pedida.

### Montagem musical

- **Estrutura da música:** o compasso é verificado (3 ou 4 tempos e onde cai o tempo 1, pelos ataques e pelas
  trocas de acorde); músicas acima de 160 BPM são lidas no meio-tempo. A música é dividida em seções (intro,
  verso, refrão…) pela mudança de timbre, harmonia e volume, e cada seção em frases de 4 compassos.
- **Trecho:** começa no início de uma seção — de preferência no drop (entrada com salto de energia), para o
  gancho cair nele — e termina no fim de uma frase ou seção, perto da duração pedida (por isso um Reels de 20 s
  pode sair com 21,5 s). Fadeout de áudio de 1,5 s (até 1/5 do vídeo), também no fim
  de frase ou seção; só não tem fade quando o trecho vai até o fim da música.
- **Cortes:** preferem o tempo 1, o início das frases e os acentos (viradas, pancadas); o drop sempre recebe
  um corte. O "agito" da música vem do andamento, da densidade de ataques e da energia do trecho.
- **Gancho por impacto:** nota + movimento + ponto de interesse + contraste, com bônus para revelação e
  avanço (o vídeo não abre com o drone pairando); o pedaço do gancho começa no início da manobra.
- **Continuidade e variedade:** evita inverter o sentido do movimento entre planos vizinhos, avanço seguido de
  recuo, dois pedaços do mesmo take colados e três manobras iguais seguidas; a escolha das cenas também
  desconta a repetição de manobra (a 3ª órbita precisa de nota bem maior para entrar).
- **Melhor pedaço por manobra:** revelação, subida e recuo terminam no fim do movimento (o que é revelado
  aparece); órbita e giro pegam o meio; o resto segue a curva de qualidade da triagem.
- **Velocidade:** `--fps 30|25|24` (24 = 23,976); `--conform` faz cada quadro gravado virar um quadro na tela
  (30 → 24 = câmera lenta de 0,8x, como nas suas anotações); takes de 50 fps ou mais entram em câmera lenta
  (`--sem-camera-lenta` desliga). O speed ramp só acelera as cenas mais calmas do voo
  (imagem e telemetria); o storyboard diz quantos planos ganharam a rampa, ou que nenhum serviu.
- **Zoom lento:** entra sozinho nos planos em que a imagem quase não anda (menos de 2,5% por segundo) e que não têm speed
  ramp, a 1,5% por segundo. `--sem-zoom-lento` desliga.

A continuidade usa o sentido do movimento na tela, gravado pela triagem: rode a triagem de novo nos voos já
triados (leva segundos, pelo cache, e mantém as suas escolhas) para ativá-la.

### Cor, marca e entrega

- **D-Log M e HLG:** cada take de 10 bits tem o perfil detectado (HLG pela marcação do arquivo; D-Log M = 10 bits
  com o histograma comprimido) e é convertido para Rec.709 **antes** do look — D-Log M pela LUT oficial da DJI
  (`DJI Mini 4 Pro D-Log M to Rec.709`, achada sozinha na pasta de LUTs), HLG por tone mapping. A triagem também
  mede a imagem convertida, então notas, brilho e miniaturas ficam iguais às de um voo em perfil Normal. Na aba
  Cor dá para forçar o perfil do voo (rode a triagem de novo depois: só os takes que mudaram são reanalisados).
  O player da triagem, a comparação de looks, os takes soltos e o recorte 9:16 também convertem.
- **Balanço de branco igualado:** com a telemetria da DJI (balanço de branco de cada take), cada cena é puxada
  60% para a mediana do voo — o balanço automático variou de 4.900 K a 9.600 K em Saquarema. Sem telemetria, pelo
  cinza médio dos pixels quase neutros das miniaturas (50%). Ganhos limitados a ±12%. Vai junto com "Igualar
  brilho e cor entre as cenas" (`--sem-normalizar` desliga os dois).
- **Marca d'água:** PNG com transparência, ou imagem/vídeo sobre preto (o preto vira transparente: o
  `WATERMARK INSTA.mp4` vira o texto branco translúcido); um fundo claro opaco em volta do logo também some.
  Fica num canto dentro da zona segura. Se você ligar "Guardar os planos soltos para
  montar no CapCut" nas Configurações, cada plano com marca é renderizado duas vezes (com e sem).
- **Vinheta:** abertura e/ou encerramento (vídeo ou imagem), inteira no quadro sobre preto em qualquer formato.
  A música começa antes da abertura (os cortes continuam na batida) e continua com fade por baixo do encerramento.
  O traçado do voo pode entrar no lugar do encerramento, vídeo por vídeo.
- **Presets de destino:** Reels/Shorts/TikTok 9:16 (até 3 min), Feed 4:5 (1080x1350) e 1:1 — o recorte de cada
  cena horizontal usa a mesma posição da etapa 3 —, YouTube 4K e 1080p (só horizontais, e as verticais com a câmera
  reta para baixo, giradas).
- **Zonas seguras:** no 9:16 a interface do Reels cobre ~14% em cima, ~35% embaixo e a coluna de botões à
  direita. Título e marca ficam fora dela, e a prévia e os vídeos prontos mostram as zonas (dá para esconder).
- **Modelos de título:** avião (o padrão: o avião de papel da marca atravessa a tela e traz o título), mínimo, cinematográfico (maiúsculas espaçadas, fonte fina, no meio) e
  legenda inferior (faixa escura à esquerda). O texto é medido com a própria fonte e encolhe para caber.
- **Capa inteligente:** o melhor quadro do vídeo (nota, ponto de interesse, foco e cor/contraste da cena; nunca o
  último plano, que escurece), tirado do plano limpo, com o título e a marca desenhados por cima. Em Vídeos
  prontos a capa do Reels aparece com o recorte 3:4 que a grade do perfil mostra.
- **Linha azul na capa:** entra e sai na mesma altura do recorte 3:4, qualquer que seja o formato, para emendar na
  capa do lado. O programa sugere a volta no sol ou no que mais destoa na foto; o lugar escolhido fica no `montagem.json`.
- **Local automático:** "📍 local" (ou `drone.py local`) põe "Cidade · UF" pelo município mais perto do GPS do voo,
  sem internet, a partir de `dronetools\dados\municipios.csv` (lista do IBGE). Perto de divisa pode dar o vizinho.
