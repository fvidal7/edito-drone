# Edito Drone

Edição automática de vídeos de drone (DJI Mini 4 Pro, perfil Normal) para Reels/Shorts e YouTube.
Roda no Windows com ffmpeg + Python. Os originais **nunca** são alterados: tudo vai para `<pasta>\_saida\`.

## Instalação

```powershell
winget install Gyan.FFmpeg
py -3.12 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python drone.py checar
```

`checar` mostra os encoders escolhidos: NVENC se houver GPU NVIDIA, senão Intel QuickSync, AMD AMF ou software.

## Interface (recomendado)

Dê dois cliques em **`Edito Drone.bat`**. Abre no navegador uma página local (http://127.0.0.1:8765, só
acessível neste PC) com tudo: escolher o voo, triagem com clique para incluir/tirar cenas, looks e LUTs,
ajuste do recorte 9:16 arrastando, gerar Reels/YouTube/takes com barra de progresso e assistir ao resultado.
Para encerrar, feche a janela preta do servidor.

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

# vídeos finais
.venv\Scripts\python drone.py reels   $voo --musica $mus --look natural --titulo "Saquarema · RJ"
.venv\Scripts\python drone.py youtube $voo --musica $mus --look natural --titulo "Saquarema · RJ" --duracao 60
.venv\Scripts\python drone.py takes   $voo --look natural
```

## Onde fica cada coisa (`<pasta>\_saida\`)

| pasta | conteúdo |
|---|---|
| `final\` | **vídeos prontos para postar** + capa JPG |
| `triagem\` | `contact_sheet.jpg`, `triagem.json` (edite `selecionada`, `inicio`, `fim`) |
| `cor\` | comparações de looks e clipe antes/depois |
| `vertical\` | `enquadramento.json` (edite `x` e ponha `"manual": true`), folha do recorte |
| `reels\<musica>\`, `youtube\<musica>\` | planos limpos (sem título) para ajustes no CapCut, storyboard, `montagem.json` |
| `takes\` | takes soltos tratados |

## Entrega

| formato | vídeo | áudio |
|---|---|---|
| reels | 1080x1920 H.264 High, 29,97 fps, ~16 Mbit/s | AAC 256k, -14 LUFS |
| youtube | 3840x2160 (ou `--resolucao 1080`) H.265 Main10, ~45 Mbit/s | AAC 256k, -14 LUFS |

Cortes na batida da música (BPM via librosa), trecho mais forte da música escolhido automaticamente
(ou `--inicio-musica`), gancho com a melhor cena, `--speed-ramp` para rampa 1x→2x→1x em takes lentos,
título opcional com fade, fade de saída (`--sem-fade` desliga).
