"""Título na tela (modelos), zonas seguras de Reels/Shorts e a capa inteligente.

Modelos (EN4):
  aviao     — o da Blue Loop: o avião de papel da assinatura atravessa a tela e deixa o título grande (legenda.py)
  minimo    — o de sempre: negrito branco com sombra, centralizado (9:16) ou à esquerda embaixo (16:9)
  cinema    — maiúsculas espaçadas, fonte fina e grande, no meio da tela, fade mais lento
  legenda   — "lower third": à esquerda, embaixo, sobre uma faixa escura translúcida

Zonas seguras (EN3): no 9:16 a interface do Reels/Shorts cobre o topo (~14%), a base (~35%: legenda,
música, nome) e uma coluna de botões à direita na metade de baixo. Título, marca d'água e capa ficam
dentro da área livre. O mesmo desenho do título é usado no vídeo (drawtext do ffmpeg) e na capa (Pillow),
medindo o texto com a própria fonte para nunca passar da largura útil.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from . import config

MODELOS = {
    "aviao": "avião — o avião de papel traz o título",
    "minimo": "mínimo — negrito com sombra",
    "cinema": "cinematográfico — maiúsculas espaçadas no meio",
    "legenda": "legenda inferior — faixa escura à esquerda",
}

# área livre do 9:16 (frações da largura/altura): topo, base, lados e a coluna de botões à direita
ZONA_916 = {"topo": 0.14, "base": 0.35, "lados": 0.06, "botoes": 0.15}
ESPACO_FINO = " "


def e_916(w: int, h: int) -> bool:
    return h / w > 1.6


def zona_segura(w: int, h: int, evitar_botoes: bool = False) -> tuple[int, int, int, int]:
    """(x0, y0, x1, y1) em pixels da área que nenhuma interface cobre. 9:16: a do Reels/Shorts; 4:5, 1:1 e
    16:9: margem de 5% (title safe). `evitar_botoes`: tira também a coluna de botões do 9:16."""
    if e_916(w, h):
        z = ZONA_916
        x1 = w * (1 - (z["botoes"] if evitar_botoes else z["lados"]))
        return round(w * z["lados"]), round(h * z["topo"]), round(x1), round(h * (1 - z["base"]))
    m = 0.05
    return round(w * m), round(h * m), round(w * (1 - m)), round(h * (1 - m))


@dataclass
class Linha:
    campo: str          # "titulo" ou "subtitulo"
    texto: str          # já transformado (maiúsculas, espaçado)
    fonte: Path | None
    tam: int
    x: int | None       # None = centralizado
    y: int
    caixa: int = 0      # borda da faixa escura (0 = sem faixa)


def _medir(fonte: Path | None, tam: int, texto: str) -> float:
    try:
        f = ImageFont.truetype(str(fonte), tam) if fonte else ImageFont.load_default(size=tam)
    except OSError:
        f = ImageFont.load_default(size=tam)
    return f.getlength(texto)


def _caber(fonte: Path | None, tam: int, texto: str, largura: float) -> int:
    """Maior tamanho <= `tam` em que o texto cabe em `largura`."""
    for _ in range(6):  # a largura não é exatamente proporcional ao tamanho (hinting): confere de novo
        larg = _medir(fonte, tam, texto)
        if larg <= largura or largura <= 0 or tam <= 10:
            break
        tam = min(tam - 1, int(tam * largura / larg))
    return max(10, tam)


def _espacar(txt: str) -> str:
    return "  ".join(ESPACO_FINO.join(p) for p in txt.upper().split())


def layout(modelo: str, w: int, h: int, titulo: str, subtitulo: str | None = None) -> list[Linha]:
    """Posição, fonte e tamanho de cada linha do título no quadro w x h."""
    modelo = modelo if modelo in MODELOS else "minimo"
    if modelo == "aviao":     # desenhado quadro a quadro em legenda.py
        return []
    x0, y0, x1, y1 = zona_segura(w, h)
    util = x1 - x0
    vert = h > w
    base = min(w, h)  # tamanhos pelo lado menor: 9:16, 4:5, 1:1 e 16:9 ficam proporcionais
    out: list[Linha] = []
    if modelo == "cinema":
        f_t, f_s = config.fonte("fina"), config.fonte("texto")
        t, s = _espacar(titulo), _espacar(subtitulo) if subtitulo else None
        tam = _caber(f_t, round(base * (0.085 if vert else 0.075)), t, util)
        meio = (y0 + y1) / 2 if vert else h * 0.46
        out.append(Linha("titulo", t, f_t, tam, None, round(meio - tam * 0.6)))
        if s:
            tam2 = _caber(f_s, round(tam * 0.32), s, util)
            out.append(Linha("subtitulo", s, f_s, tam2, None, round(meio + tam * 0.65)))
        return out
    if modelo == "legenda":
        f_t, f_s = config.fonte("titulo"), config.fonte("texto")
        x0b, _, x1b, y1b = zona_segura(w, h, evitar_botoes=True)
        tam = round(base * (0.055 if vert else 0.05))
        pad = round(tam * 0.35)
        tam = _caber(f_t, tam, titulo, x1b - x0b - 2 * pad)
        tam2 = _caber(f_s, round(tam * 0.6), subtitulo, x1b - x0b - 2 * pad) if subtitulo else 0
        fundo = y1b - pad
        y_s = fundo - round(tam2 * 1.25)
        y_t = (y_s - pad - round(tam * 1.2)) if subtitulo else fundo - round(tam * 1.25)
        out.append(Linha("titulo", titulo, f_t, tam, x0b + pad, y_t, pad))
        if subtitulo:
            out.append(Linha("subtitulo", subtitulo, f_s, tam2, x0b + pad, y_s, pad))
        return out
    # mínimo
    f_t, f_s = config.fonte("titulo"), config.fonte("texto")
    if vert:
        tam = _caber(f_t, round(base * 0.075), titulo, util)
        tam2 = _caber(f_s, round(base * 0.043), subtitulo, util) if subtitulo else 0
        bloco = tam + (round(tam2 * 1.35) if subtitulo else 0)
        y = min(round(h * 0.55), y1 - bloco - round(base * 0.01))
        out.append(Linha("titulo", titulo, f_t, tam, None, y))
        if subtitulo:
            out.append(Linha("subtitulo", subtitulo, f_s, tam2, None, y + round(tam * 1.38)))
    else:
        tam = _caber(f_t, round(h * 0.065), titulo, util)
        tam2 = _caber(f_s, round(h * 0.035), subtitulo, util) if subtitulo else 0
        out.append(Linha("titulo", titulo, f_t, tam, x0 + round(w * 0.01), round(h * 0.70)))
        if subtitulo:
            out.append(Linha("subtitulo", subtitulo, f_s, tam2, x0 + round(w * 0.01), round(h * 0.70 + h * 0.085)))
    return out


# --------------------------------------------------------------------------- no vídeo (drawtext)

@dataclass
class Janela:
    inicio: float = 0.4
    fim: float = 3.6
    fade: float = 0.5


JANELAS = {"minimo": Janela(), "legenda": Janela(0.5, 4.0, 0.4), "cinema": Janela(0.6, 4.4, 0.9),
           "aviao": Janela(0.2, 3.8, 0.4)}
MEIO = 2.0  # meio do título na tela (s): a capa antiga usava esse quadro


def janela(modelo: str) -> Janela:
    return JANELAS.get(modelo, JANELAS["minimo"])


def drawtext(modelo: str, linhas: list[Linha], arquivos: dict[str, Path], offset: float, dur: float,
             escapar) -> list[str]:
    """Filtros drawtext para um plano que começa em `offset` (s) no vídeo final. `arquivos`: campo ->
    arquivo de texto com o texto já transformado (evita escapar acentos e dois-pontos no ffmpeg)."""
    jn = janela(modelo)
    if not linhas or offset >= jn.fim or offset + dur <= jn.inicio:
        return []
    T = f"(t+{offset:.4f})"
    a, b, f = jn.inicio, jn.fim, jn.fade
    alfa = f"if(lt({T},{a + f:.3f}),({T}-{a:.3f})/{f:.3f},if(gt({T},{b - f:.3f}),({b:.3f}-{T})/{f:.3f},1))"
    comum = f"expansion=none:alpha='max(0,min(1,{alfa}))':enable='between({T},{a},{b})'"
    out = []
    for ln in linhas:
        x = "(w-text_w)/2" if ln.x is None else str(ln.x)
        s = f"drawtext=textfile={escapar(arquivos[ln.campo])}"
        if ln.fonte:
            s += f":fontfile={escapar(ln.fonte)}"
        s += f":fontsize={ln.tam}:x={x}:y={ln.y}:fontcolor=white"
        if ln.caixa:
            s += f":box=1:boxcolor=black@0.45:boxborderw={ln.caixa}"
        else:
            sh = max(2, ln.tam // 28)
            s += f":shadowcolor=black@0.55:shadowx={sh}:shadowy={sh}"
        out.append(f"{s}:{comum}")
    return out


# --------------------------------------------------------------------------- na capa (Pillow)

def camada(modelo: str, w: int, h: int, titulo: str | None, subtitulo: str | None = None) -> Image.Image:
    """O título (sombra e faixa incluídas) sobre um quadro transparente w x h: a capa cola sobre a imagem e a
    prévia ao vivo põe por cima do vídeo."""
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    if not titulo:
        return out
    if modelo == "aviao":
        from . import legenda
        return legenda.imagem_parada(legenda.abertura(titulo, subtitulo), w, h)
    camada_ = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    sombra = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d, ds = ImageDraw.Draw(camada_), ImageDraw.Draw(sombra)
    for ln in layout(modelo, w, h, titulo, subtitulo):
        try:
            f = ImageFont.truetype(str(ln.fonte), ln.tam) if ln.fonte else ImageFont.load_default(size=ln.tam)
        except OSError:
            f = ImageFont.load_default(size=ln.tam)
        larg = f.getlength(ln.texto)
        x = (w - larg) / 2 if ln.x is None else ln.x
        if ln.caixa:
            asc, desc = f.getmetrics()
            d.rectangle([x - ln.caixa, ln.y - ln.caixa, x + larg + ln.caixa, ln.y + asc + desc + ln.caixa],
                        fill=(0, 0, 0, 115))
        else:
            sh = max(2, ln.tam // 28)
            ds.text((x + sh, ln.y + sh), ln.texto, font=f, fill=(0, 0, 0, 140))
        d.text((x, ln.y), ln.texto, font=f, fill=(255, 255, 255, 255))
    out = Image.alpha_composite(out, sombra.filter(ImageFilter.GaussianBlur(1)))
    return Image.alpha_composite(out, camada_)


def desenhar(img: Image.Image, modelo: str, titulo: str | None, subtitulo: str | None = None) -> Image.Image:
    """Desenha o título (mesmo modelo do vídeo) sobre `img` (RGB). Devolve a imagem nova."""
    if not titulo:
        return img
    w, h = img.size
    return Image.alpha_composite(img.convert("RGBA"), camada(modelo, w, h, titulo, subtitulo)).convert("RGB")
