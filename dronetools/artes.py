"""Artes da Blue Loop: a capa com a linha azul e o que ela divide com o traçado do voo (tracado.py).

Capa: a linha entra pela esquerda, dá a volta no assunto da foto e sai pela direita, sempre na mesma altura do recorte
3:4 que a grade do perfil mostra: lado a lado, uma capa emenda na outra. O nome do lugar vai embaixo dela.

`sugerir` acha um assunto provável na foto; um clique na capa, na aba Vídeos prontos, troca o lugar da volta. A foto é
aproximada um pouco quando o assunto está alto ou baixo demais: uma volta pequena e longe da linha vira o laço das
campanhas de saúde. Medidas em 1/1080 da largura do recorte 3:4.
"""
from __future__ import annotations

import math
import re
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from . import legenda, local

AZUL, NOITE, BRANCO = legenda.AZUL, (10, 26, 56), legenda.BRANCO
DADOS = Path(__file__).resolve().parent / "blueloop"
SS = 2                                       # desenha 2x maior e reduz
LARG, ALT = 1080, 1440                       # o recorte 3:4 da grade
LINHA_Y = 1090                               # altura em que a linha entra e sai
RAIO, TRACO = 215, 24
APROXIMA = 1.28                              # o quanto a foto pode ser aproximada
CY_MIN, CY_BOM = 586, (643, 758)             # centro da volta: o mais alto que vai e a faixa em que a foto fica como está
AVIAO = legenda.ASAS                         # o mesmo da assinatura e da abertura
_UF = re.compile(r"\s*[·•|,/–-]\s*(" + "|".join(sorted(set(local.UF_IBGE.values()))) + r")\s*$", re.I)


def nome_do_titulo(txt: str | None) -> str:
    """"Saquarema · RJ" -> "Saquarema": na capa e no traçado vai só o lugar."""
    return _UF.sub("", (txt or "").strip()).strip()


# --------------------------------------------------------------------------- linhas

def reamostra(p, n: int | None = None, passo: float | None = None) -> np.ndarray:
    p = np.asarray(p, float)
    s = np.r_[0, np.cumsum(np.hypot(*np.diff(p, axis=0).T))]
    m = np.r_[True, np.diff(s) > 1e-9]
    p, s = p[m], s[m]
    q = np.linspace(0, s[-1], n or max(2, int(s[-1] / passo) + 1))
    return np.c_[np.interp(q, s, p[:, 0]), np.interp(q, s, p[:, 1])]


def bezier(a, b, c, d, n: int = 80) -> np.ndarray:
    t = np.linspace(0, 1, n)[:, None]
    a, b, c, d = (np.asarray(v, float) for v in (a, b, c, d))
    return (1 - t) ** 3 * a + 3 * (1 - t) ** 2 * t * b + 3 * (1 - t) * t ** 2 * c + t ** 3 * d


def alisa(p: np.ndarray, sigma: float) -> np.ndarray:
    """Suaviza a linha sem encolher as pontas."""
    n = min(int(sigma * 3), len(p) - 1)
    if n < 1:
        return p
    k = np.exp(-0.5 * (np.arange(-n, n + 1) / sigma) ** 2)
    k /= k.sum()
    q = np.vstack([2 * p[0] - p[1:n + 1][::-1], p, 2 * p[-1] - p[-n - 1:-1][::-1]])
    return np.c_[np.convolve(q[:, 0], k, "valid"), np.convolve(q[:, 1], k, "valid")]


# --------------------------------------------------------------------------- desenho

def fixo(p) -> np.ndarray:
    """Pontos do quadro -> coordenadas do OpenCV, com 4 bits de fração, já no tamanho ampliado."""
    return np.round(np.asarray(p, float) * SS * 16).astype(np.int32)


def risco(m: np.ndarray, p, esp: float, cor=255) -> None:
    """Traço de pontas e juntas redondas."""
    cv2.polylines(m, [fixo(p)], False, cor, max(1, round(esp * SS)), cv2.LINE_AA, 4)


def aviao(m: np.ndarray, x: float, y: float, rumo: float, k: float, cor, contorno=None) -> None:
    """Avião de papel com o nariz apontado para `rumo` (radianos, na tela). `contorno`: cor da borda em volta dele."""
    c, s = math.cos(rumo + math.pi / 2), math.sin(rumo + math.pi / 2)
    asas = [fixo([(x + (c * a - s * b) * k, y + (s * a + c * b) * k) for a, b in asa]) for asa in AVIAO]
    if contorno is not None:
        cv2.polylines(m, asas, True, contorno, max(1, round(17 * k * SS)), cv2.LINE_AA, 4)
    for a in asas:
        cv2.fillPoly(m, [a], cor, cv2.LINE_AA, 4)


@lru_cache(maxsize=64)
def texto(txt: str, px: int) -> tuple[np.ndarray, int]:
    """(máscara, linha de base dentro dela) de uma linha de texto que começa na coluna 0."""
    from PIL import ImageDraw

    f = legenda.fonte(px)
    asc, desc = f.getmetrics()
    im = Image.new("L", (math.ceil(f.getlength(txt)) + px // 6, asc + desc), 0)
    ImageDraw.Draw(im).text((0, asc), txt, font=f, fill=255, anchor="ls")
    return np.asarray(im), asc


def largura(txt: str, tam: float) -> float:
    return legenda.fonte(round(tam * SS)).getlength(txt) / SS


def nome_em(txt: str, tam: float, larg: float, minimo: float) -> tuple[list[str], float]:
    """(linhas, tamanho) do nome na largura: uma linha se não encolher além de `minimo`, senão duas."""
    um = min(tam, tam * larg / max(1.0, largura(txt, tam)))
    ps = txt.split()
    if um >= minimo or len(ps) < 2:
        return [txt], um
    i = min(range(1, len(ps)), key=lambda k: max(largura(" ".join(ps[:k]), tam), largura(" ".join(ps[k:]), tam)))
    ls = [" ".join(ps[:i]), " ".join(ps[i:])]
    return ls, min(min(tam, tam * larg / largura(x, tam)) for x in ls)


def cola(m: np.ndarray, que: np.ndarray, x: int, y: int) -> None:
    """Junta a máscara `que` em `m` com o canto em (x, y); o que passa da borda some."""
    h, w = m.shape
    x0, y0, x1, y1 = max(0, x), max(0, y), min(w, x + que.shape[1]), min(h, y + que.shape[0])
    if x1 > x0 and y1 > y0:
        np.maximum(m[y0:y1, x0:x1], que[y0 - y:y1 - y, x0 - x:x1 - x], out=m[y0:y1, x0:x1])


def escreve(m: np.ndarray, txt: str, x: float, base: float, tam: float, meio: bool = False, ate: float | None = None) -> None:
    """Uma linha de texto na máscara ampliada; `ate`: y abaixo do qual nada aparece."""
    im, b = texto(txt, round(tam * SS))
    if meio:
        x -= largura(txt, tam) / 2
    X, Y = round(x * SS), round(base * SS) - b
    if ate is not None:
        im = im[:max(0, round(ate * SS) - Y)]
    cola(m, im, X, Y)


@lru_cache(maxsize=4)
def simbolo(lado: int) -> np.ndarray:
    im = Image.open(DADOS / "simbolo.png").convert("L")
    return np.asarray(im.resize((lado, lado), Image.LANCZOS))


# --------------------------------------------------------------------------- o letreiro "blue loop"

LETRA_TRACO, LETRA_ALTA = 0.44, 1.95         # espessura do traço e altura da haste, em raios da letra


@lru_cache(maxsize=1)
def letreiro() -> tuple[list[tuple[np.ndarray, tuple[int, int, int]]], float]:
    """([(pontos, cor) de cada letra], largura), em raios da letra: o mesmo desenho da assinatura, letras de um traço só
    com a construção do símbolo. O centro das letras fica em y = 0 e a linha de base em y = 1."""
    def arco(cx, a0, a1, n=72):
        a = np.radians(np.linspace(a0, a1, n + 1))
        return np.stack([cx + np.cos(a), np.sin(a)], 1)

    def canto(a0, a1):                                     # os dois cantos de baixo do u
        return (arco(0, a0, a1, 24) + [1, 0]) * 0.86 + [0, 0.14]
    letras = {"b": (2, [arco(1, 180, 540), [[0, -LETRA_ALTA]]]),
              "l": (0, [[[0, 1], [0, -LETRA_ALTA]]]),
              "u": (1.72, [[[0, -1]], canto(180, 90), canto(90, 0), [[1.72, -1]]]),
              "e": (2, [[[0, 0], [2, 0]], arco(1, 0, -312)]),
              "oo": (4, [arco(1, 0, 360), arco(3, 180, -180)]),          # os dois numa volta só, em oito
              "p": (2, [arco(1, 180, -180), [[0, LETRA_ALTA]]])}
    nome, x = [], -LETRA_TRACO
    for n, espaco, cor in (("b", 0, AZUL), ("l", 0.42, AZUL), ("u", 0.56, AZUL), ("e", 0.40, AZUL),
                           ("l", 1.25, BRANCO), ("oo", 0.42, BRANCO), ("p", 0.36, BRANCO)):
        avanco, pts = letras[n]
        x += espaco + LETRA_TRACO
        nome.append((np.vstack(pts) + [x, 0], cor))
        x += avanco
    return nome, x


def ate(p: np.ndarray, quanto: float) -> np.ndarray:
    """O começo da linha, até a fração `quanto` do comprimento dela."""
    s = np.r_[0, np.cumsum(np.hypot(*np.diff(p, axis=0).T))]
    c = s[-1] * quanto
    return np.vstack([p[s < c], [np.interp(c, s, p[:, 0]), np.interp(c, s, p[:, 1])]])


# --------------------------------------------------------------------------- onde está o assunto

def recorte34(w: int, h: int) -> tuple[float, float, float]:
    """(x, y, escala) do recorte 3:4 do meio, o que a grade do perfil mostra; escala = 1/1080 da largura dele."""
    alt = min(h, w * 4 / 3)
    return (w - alt * 0.75) / 2, (h - alt) / 2, alt / ALT


def _sol(luz: np.ndarray) -> tuple[float, float] | None:
    """(coluna, linha) do sol na imagem reduzida: uma mancha estourada, redonda e com o clarão em volta. O reflexo na
    água é comprido, e parede ou espuma branca não têm clarão."""
    n, _, dados, centros = cv2.connectedComponentsWithStats((luz >= 248).astype(np.uint8))
    H, W = luz.shape
    for i in sorted(range(1, n), key=lambda i: -dados[i][cv2.CC_STAT_AREA]):
        _, y, l, a, area = dados[i]
        if not 0.001 * H * W <= area <= 0.08 * H * W or not 0.6 < l / a < 1.7 or area < 0.6 * l * a or y == 0:
            continue
        cx, cy = centros[i]
        d = np.hypot(*np.meshgrid(np.arange(W) - cx, np.arange(H) - cy)) / (max(l, a) / 2)
        if float(np.median(luz[(d > 1.3) & (d < 2.0)])) > 175 and 0.12 * W < cx < 0.88 * W:
            return float(cx), float(cy)
    return None


def sugerir(foto: Image.Image) -> tuple[float, float]:
    """(x, y) de 0 a 1 do assunto mais provável: o sol; sem ele, o que destoa do resto em cor e em detalhe, perto do
    meio."""
    w, h = foto.size
    peq = np.asarray(foto.convert("RGB").resize((108, round(108 * h / w)), Image.BOX))
    lab = cv2.cvtColor(peq, cv2.COLOR_RGB2LAB).astype(np.float32)
    H, W = lab.shape[:2]
    if sol := _sol(lab[..., 0]):
        return round((sol[0] + 0.5) / W, 4), round((sol[1] + 0.5) / H, 4)
    solto = cv2.GaussianBlur(lab, (0, 0), 1.5)
    longe = cv2.GaussianBlur(lab, (0, 0), W * 0.30)
    cor = np.linalg.norm(solto - longe, axis=2)
    g = cv2.resize(lab[..., 0], (64, 64), interpolation=cv2.INTER_AREA)      # resíduo espectral (Hou e Zhang, 2007)
    f = np.fft.fft2(g)
    la = np.log(np.abs(f) + 1e-6)
    r = np.abs(np.fft.ifft2(np.exp(la - cv2.blur(la, (3, 3)) + 1j * np.angle(f)))) ** 2
    det = cv2.resize(cv2.GaussianBlur(r.astype(np.float32), (0, 0), 2.5), (W, H))
    mapa = sum(v / max(1e-6, float(np.percentile(v, 98))) for v in (cor, det))
    mapa = cv2.GaussianBlur(mapa, (0, 0), W * 0.07)
    x0, y0, u = recorte34(w, h)
    X = ((np.arange(W) + 0.5) / W * w - x0) / u / LARG                       # posição dentro do recorte da grade
    Y = ((np.arange(H) + 0.5) / H * h - y0) / u / ALT
    peso = np.exp(-0.5 * ((X - 0.5) / 0.26) ** 2)[None] * np.exp(-0.5 * ((Y - 0.50) / 0.16) ** 2)[:, None]
    peso = peso * ((X > 0.16) & (X < 0.84))[None] * ((Y > 0.24) & (Y < 0.74))[:, None]
    j, i = np.unravel_index(int(np.argmax(mapa * peso)), mapa.shape)
    return round((i + 0.5) / W, 4), round((j + 0.5) / H, 4)


# --------------------------------------------------------------------------- capa com a linha

def caminho_linha(cx: float, cy: float, r: float = RAIO) -> np.ndarray:
    """No recorte 1080x1440: entra em x = 0 na altura da linha, dá uma volta em (cx, cy) e sai em x = 1080 na mesma
    altura. Sobe para o lado direito da volta e desce do lado esquerdo dela: cruza-se logo abaixo, como o loop de uma
    manobra. A volta não encosta na altura da linha: ali ela desceria em cima do nome."""
    fora = 60
    r = min(max(r, (LINHA_Y - cy) / 1.95), LARG * 0.40)
    cx, cy = min(max(cx, r + 54), LARG - 54 - r), min(max(cy, 49 + r), LINHA_Y - r * 1.35)

    def lado(dx):
        """Inclinação com que a linha encosta na volta, vindo de `dx` de distância na horizontal."""
        return min(max(math.atan(1.6 * max(0, LINHA_Y - cy - r * 0.8) / dx), math.radians(24)), math.radians(46))
    a, b = lado(cx + fora), 2 * math.pi - lado(LARG + fora - cx)
    th = np.linspace(a, b, 240)
    volta = np.c_[cx + r * np.sin(th), cy + r * np.cos(th)]

    def ligar(ponta, ang, x):                      # da borda (na horizontal) até encostar na volta, nesta inclinação
        dx, s = abs(ponta[0] - x), 1 if ponta[0] > x else -1
        k = dx * 0.42
        return bezier((x, LINHA_Y), (x + s * dx * 0.5, LINHA_Y), (ponta[0] - s * k * math.cos(ang), ponta[1] + k * math.sin(ang)), ponta)
    p = np.vstack([[(-fora - 200, LINHA_Y)], ligar(volta[0], a, -fora)[:-1], volta,
                   ligar(volta[-1], 2 * math.pi - b, LARG + fora)[::-1][1:], [(LARG + fora + 200, LINHA_Y)]])
    return alisa(reamostra(p, passo=6), 7)


def _cruza(p: np.ndarray) -> tuple[int, int]:
    """(i, j) dos trechos em que a linha da capa se cruza."""
    a, d = p[:-1], np.diff(p, axis=0)
    for i in range(len(a) - 6):
        j = np.arange(i + 6, len(a))
        s, q = d[j], a[j] - a[i]
        den = d[i][0] * s[:, 1] - d[i][1] * s[:, 0]
        den = np.where(np.abs(den) > 1e-9, den, np.inf)
        t = (q[:, 0] * s[:, 1] - q[:, 1] * s[:, 0]) / den
        v = (q[:, 0] * d[i][1] - q[:, 1] * d[i][0]) / den
        k = np.nonzero((t >= 0) & (t < 1) & (v >= 0) & (v < 1) & np.isfinite(den))[0]
        if len(k):
            return i, int(j[k[0]])
    return -1, -1


def _aproxima(foto: Image.Image, cx: float, cy: float, limite: float = APROXIMA) -> tuple[Image.Image, float, tuple[float, float, float]]:
    """(foto, novo cy, janela) com o assunto numa altura boa para a volta. janela = (x, y, zoom): o ponto p da foto nova
    veio de (p + (x, y)) / zoom."""
    w, h = foto.size
    _, y0, u = recorte34(w, h)
    alto, baixo = y0 + CY_BOM[0] * u, y0 + CY_BOM[1] * u
    if cy < alto:
        z = min(limite, alto / max(1.0, cy))
        x, y, novo = cx * (z - 1), 0.0, cy * z
    elif cy > baixo:
        z = min(limite, (h - baixo) / max(1.0, h - cy))
        x, y, novo = cx * (z - 1), h * (z - 1), h - (h - cy) * z
    else:
        return foto, cy, (0.0, 0.0, 1.0)
    x = min(max(0.0, x), w * (z - 1))
    return foto.resize((w, h), Image.LANCZOS, box=(x / z, y / z, (x + w) / z, (y + h) / z)), novo, (x, y, z)


def _pinta(rgb: np.ndarray, m: np.ndarray, cor, sombra: float, raio: float, desce: float) -> None:
    """Pinta a máscara ampliada sobre a foto, com a sombra por baixo."""
    h, w = rgb.shape[:2]
    a = cv2.resize(m, (w, h), interpolation=cv2.INTER_AREA).astype(np.float32) / 255
    p = cv2.GaussianBlur(cv2.resize(a, (w // 4, h // 4), interpolation=cv2.INTER_AREA), (0, 0), max(0.5, raio / 4))
    s = np.roll(cv2.resize(p, (w, h), interpolation=cv2.INTER_CUBIC), round(desce), 0).clip(0, 1) * sombra
    rgb *= (1 - s)[..., None]
    rgb *= (1 - a)[..., None]
    rgb += a[..., None] * np.array(cor, np.float32)


def capa(foto: Image.Image, nome: str, x: float, y: float,
         limite: float = APROXIMA) -> tuple[Image.Image, tuple[float, float, float]]:
    """(capa, janela) com a volta da linha no ponto (x, y) da foto, de 0 a 1. A janela é a de `_aproxima`; `limite` = 1
    para não aproximar a foto (a marca d'água que já está nela sairia cortada)."""
    w, h = foto.size
    x0, y0, u = recorte34(w, h)
    foto, cy, jan = _aproxima(foto.convert("RGB"), x * w, y * h, limite)
    cx = x * w * jan[2] - jan[0]
    rgb = np.asarray(foto, np.float32).copy()
    linha_y = y0 + LINHA_Y * u
    t = np.clip((np.arange(h) - (linha_y - 420 * u)) / (660 * u), 0, 1)       # escurece para baixo: o nome sempre lê
    a = (t * t * (3 - 2 * t) * 0.62).astype(np.float32)[:, None, None]
    rgb = rgb * (1 - a) + np.array(NOITE, np.float32) * a
    # assunto alto demais: a volta fica mais baixa, com ele na metade de cima
    p = caminho_linha((cx - x0) / u, max(CY_MIN, (cy - y0) / u)) * u + (x0, y0)
    p[0, 0], p[-1, 0] = min(p[0, 0], -40), max(p[-1, 0], w + 40)
    m = np.zeros((h * SS, w * SS), np.uint8)
    risco(m, p, TRACO * u)
    i, j = _cruza(p)
    if j > 0:                                      # quem passa por cima abre um vão no que passa por baixo
        n = max(2, round(TRACO * 1.5 / 6))
        risco(m, p[max(0, j - n):j + n + 2], TRACO * 2.1 * u, 0)
        risco(m, p[max(0, j - n - 4):j + n + 6], TRACO * u)
    _pinta(rgb, m, AZUL, 0.55, 18 * u, 6 * u)
    if nome:
        ls, tam = nome_em(nome, 120 * u, (LARG - 140) * u, 104 * u)
        m = np.zeros((h * SS, w * SS), np.uint8)
        for k, ln in enumerate(ls):
            escreve(m, ln, x0 + 70 * u, linha_y + 60 * u + tam * (0.80 + k * 1.06), tam)
        _pinta(rgb, m, BRANCO, 0.35, 14 * u, 4 * u)
    return Image.fromarray(rgb.clip(0, 255).astype(np.uint8)), jan


def ponto_na_foto(x: float, y: float, janela, w: int, h: int) -> tuple[float, float]:
    """Um clique na capa (0 a 1) -> o mesmo ponto na foto de antes da aproximação."""
    jx, jy, z = janela or (0.0, 0.0, 1.0)
    return min(1.0, max(0.0, (x * w + jx) / z / w)), min(1.0, max(0.0, (y * h + jy) / z / h))
