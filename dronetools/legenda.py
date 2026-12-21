"""Legendas animadas da Blue Loop, desenhadas aqui (Pillow e numpy) com o traço da marca.

  aviao  — abertura: o avião de papel da assinatura atravessa a tela e deixa o título grande atrás dele. É um dos
           modelos de título (titulo.MODELOS)
  loop   — legenda de um plano do storyboard (`legenda` no plano): a linha azul entra pela borda, dá a volta (o loop
           da marca marca o lugar) e sublinha o nome. Uma frase entra palavra por palavra e ganha o traço na última

`camada` é função pura do tempo, e o render (um .mov transparente por plano, `filtros`) e a prévia ao vivo (uma folha
com os quadros, `Folha`) usam os mesmos quadros. Entre a entrada e a saída a legenda fica parada: o quadro só é
desenhado de novo se a altura do drone mudar. Medidas em 1/1080 do lado menor do vídeo.

Legenda do plano: {"tipo": "lugar" | "frase", "texto", "sub", "hora": bool, "altura": bool, "cena"}. A hora sai do nome
do arquivo da DJI e a altura (sobre a decolagem) da telemetria, no instante do take que está na tela.
"""
from __future__ import annotations

import io
import math
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from . import config, midia, telemetria, titulo

VERSAO = 1                                   # mude quando o desenho mudar: refaz os planos com legenda
AZUL, BRANCO = (20, 121, 255), (255, 255, 255)
FONTE = Path("C:/Windows/Fonts/GOTHICB.TTF")  # Century Gothic Bold: a da assinatura; sem ela, a do título
SS = 3                                       # desenha 3x maior e reduz: borda lisa (2x no 4K)
TIPOS = ("lugar", "frase")
MAX_TEXTO, MAX_SUB = 48, 60
# área livre: no 9:16 a do Reels, já sem a coluna de botões da direita; nos outros formatos, 5% de margem
ZONA_916, ZONA = (0.06, 0.14, 0.85, 0.65), (0.05, 0.05, 0.95, 0.93)

AVIAO_INICIO, AVIAO_DUR = 0.2, 3.6           # s no vídeo
ATRASO = 0.12                                # s depois do corte em que a legenda do plano começa a entrar
DUR_MIN, DUR_BOA, DUR_MAX = 1.7, 2.6, 4.2    # abaixo da mínima não dá para ler: ela não entra
SAIDA = 0.42                                 # s da animação de saída


def prende(x, a=0.0, b=1.0):
    return a if x < a else b if x > b else x


def sai(x):
    return 1 - (1 - prende(x)) ** 3


def suave(x):
    x = prende(x)
    return x * x * x * (x * (6 * x - 15) + 10)


def mix(a, b, p):
    return a + (b - a) * p


# --------------------------------------------------------------------------- texto

@lru_cache(maxsize=64)
def _fonte(arq: str, px: int):
    try:
        return ImageFont.truetype(arq, px) if arq else ImageFont.load_default(size=px)
    except OSError:
        return ImageFont.load_default(size=px)


def arquivo_fonte() -> str:
    return str(FONTE if FONTE.is_file() else config.fonte("titulo") or "")


def fonte(px: int):
    return _fonte(arquivo_fonte(), px)


def largura(txt: str, tam: float) -> float:
    return fonte(round(tam * SS)).getlength(txt) / SS


def caber(txt: str, tam: float, larg: float) -> float:
    return min(tam, tam * larg / max(1.0, largura(txt, tam)))


def quebra(txt: str, tam: float, larg: float, minimo: float = 0.74) -> tuple[list[str], float]:
    """(linhas, tamanho): uma linha se couber sem encolher demais; senão duas, as mais parecidas."""
    um = caber(txt, tam, larg)
    ps = txt.split()
    if um >= tam * minimo or len(ps) < 2:
        return [txt], um
    i = min(range(1, len(ps)), key=lambda k: max(largura(" ".join(ps[:k]), tam), largura(" ".join(ps[k:]), tam)))
    ls = [" ".join(ps[:i]), " ".join(ps[i:])]
    return ls, min(caber(x, tam, larg) for x in ls)


@lru_cache(maxsize=512)
def _letra(arq: str, ch: str, px: int):
    """(máscara, margem, linha de base dentro dela) de uma letra."""
    f, m = _fonte(arq, px), px // 3
    asc, desc = f.getmetrics()
    im = Image.new("L", (math.ceil(f.getlength(ch)) + 2 * m, asc + desc + 2 * m), 0)
    ImageDraw.Draw(im).text((m, m + asc), ch, font=f, fill=255, anchor="ls")
    return im, m, m + asc


# --------------------------------------------------------------------------- desenho

class Pano:
    """Faixa horizontal do quadro (y0 a y1) onde a legenda é montada, em cor pré-multiplicada e alfa."""

    def __init__(self, w, h, y0, y1, ss):
        self.w, self.ss, self.y0 = w, ss, max(0, int(y0))
        self.h = min(h, math.ceil(y1)) - self.y0
        self.cor = np.zeros((self.h, w, 3), np.float32)
        self.alfa = np.zeros((self.h, w), np.float32)

    def mascara(self):
        return Image.new("L", (self.w * self.ss, self.h * self.ss), 0)

    def pinta(self, mascara, cor, menos=None):
        cx = mascara.getbbox()
        if not cx:
            return
        s = self.ss
        x0, y0, x1, y1 = cx[0] // s, cx[1] // s, -(-cx[2] // s), -(-cx[3] // s)
        cx = (x0 * s, y0 * s, x1 * s, y1 * s)
        m = np.asarray(mascara.crop(cx).reduce(s), np.float32) / 255
        if menos is not None:
            m = m * (1 - np.asarray(menos.crop(cx).reduce(s), np.float32) / 255)
        r = (slice(y0, y1), slice(x0, x1))
        self.cor[r] = self.cor[r] * (1 - m[..., None]) + np.array(cor, np.float32) * m[..., None]
        self.alfa[r] = self.alfa[r] * (1 - m) + m

    def risco(self, m, pts, esp):
        """Traço de pontas redondas."""
        if len(pts) < 2:
            return
        q = [(x * self.ss, (y - self.y0) * self.ss) for x, y in pts]
        d, r = ImageDraw.Draw(m), esp * self.ss / 2
        d.line(q, fill=255, width=round(esp * self.ss), joint="curve")
        for x, y in (q[0], q[-1]):
            d.ellipse((x - r, y - r, x + r, y + r), fill=255)

    def disco(self, m, x, y, r):
        x, y, r = x * self.ss, (y - self.y0) * self.ss, r * self.ss
        ImageDraw.Draw(m).ellipse((x - r, y - r, x + r, y + r), fill=255)

    def apaga_acima(self, m, y):
        ImageDraw.Draw(m).rectangle((0, 0, m.width, round((y - self.y0) * self.ss)), fill=0)

    def texto(self, m, txt, x, base, tam, sobe=None, corte=None):
        """Letra a letra. sobe(i) = quanto a letra i está abaixo do lugar (None = não entrou); corte(i) = y abaixo do
        qual ela não aparece."""
        px, arq = round(tam * self.ss), arquivo_fonte()
        f = _fonte(arq, px)
        for i, ch in enumerate(txt):
            dy = sobe(i) if sobe else 0.0
            if ch == " " or dy is None:
                continue
            a, b = f.getlength(txt[:i + 1]) / self.ss, f.getlength(ch) / self.ss
            if ch == "·":                          # o da fonte fica fora do meio: um disco entre os espaços
                self.disco(m, x + a - b / 2, base + dy - tam * 0.27, tam * 0.075)
                continue
            im, mg, bs = _letra(arq, ch, px)
            X, Y = round((x + a - b) * self.ss) - mg, round((base + dy - self.y0) * self.ss) - bs
            if corte is not None:
                lim = round((corte(i) - self.y0) * self.ss) - Y
                if lim <= 0:
                    continue
                im = im.crop((0, 0, im.width, min(im.height, lim)))
            m.paste(255, (X, Y), im)

    def contorno(self, m, txt, x, base, tam, folga):
        """O texto engordado em folga(i): abre o vão no traço que passa por uma perna de letra."""
        f, d = fonte(round(tam * self.ss)), ImageDraw.Draw(m)
        for i, ch in enumerate(txt):
            e = round(folga(i) * self.ss)
            if e > 0 and ch != " ":
                d.text((x * self.ss + f.getlength(txt[:i + 1]) - f.getlength(ch), (base - self.y0) * self.ss), ch, font=f,
                       fill=255, anchor="ls", stroke_width=e)

    def pronto(self, perto, longe, u):
        """Junta a sombra (uma justa e uma larga) por baixo de tudo."""
        a = Image.fromarray((self.alfa * 255).astype(np.uint8))
        s1 = np.asarray(a.filter(ImageFilter.GaussianBlur(3.5 * u)), np.float32) / 255 * perto
        p = a.resize((max(1, self.w // 6), max(1, self.h // 6)), Image.BILINEAR).filter(ImageFilter.GaussianBlur(5.5 * u))
        s2 = np.asarray(p.resize(a.size, Image.BICUBIC), np.float32) / 255 * longe
        s = 1 - (1 - s1) * (1 - s2)
        return self.y0, self.cor, self.alfa + s * (1 - self.alfa)


def pedaco(pts, a, b):
    """Pedaço [a, b] (em comprimento) de uma linha de pontos."""
    out, s = [], 0.0
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        n = math.hypot(x1 - x0, y1 - y0)
        if n and s + n >= a and s <= b:
            p, q = prende((a - s) / n), prende((b - s) / n)
            if not out:
                out.append((mix(x0, x1, p), mix(y0, y1, p)))
            out.append((mix(x0, x1, q), mix(y0, y1, q)))
        s += n
    return out


def comprimento(pts):
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:]))


def _volta(cx, cy, R, passo):
    return [(cx + R * math.cos(a), cy + R * math.sin(a)) for a in np.radians(np.arange(90, -271, -passo))]


def area(w, h):
    """(x0, y0, x1, y1) livre para a legenda e a unidade (1/1080 do lado menor)."""
    z = ZONA_916 if h / w > 1.6 else ZONA
    return w * z[0], h * z[1], w * z[2], h * z[3], min(w, h) / 1080


def _entra_sai(t, dur, i, t0, passo, tempo):
    """0 → 1 na entrada da letra i, 1 → 0 na saída."""
    return sai((t - t0 - i * passo) / tempo) * (1 - suave((t - (dur - 0.40) - i * 0.008) / 0.30))


def _sub(c, p, m, x, base, tam, larg, meio=False):
    """A linha de baixo. O tamanho sai do texto mais largo que ela vai ter (a altura muda durante a legenda)."""
    tam = caber(c.get("sub_largo") or c["sub"], tam, larg)
    p.texto(m, c["sub"], x - largura(c["sub"], tam) / 2 if meio else x, base, tam)


def _passo(txt: str) -> float:
    """Atraso entre uma letra e a seguinte: nome comprido não demora mais para entrar."""
    return min(0.022, 0.40 / max(1, len(txt)))


def _passo_palavra(txt: str) -> float:
    return min(0.17, 0.60 / max(1, len(txt.split())))


def lugar(c, t, dur, w, h, ss):
    x0, _, x1, y1, u = area(w, h)
    esp, fim, R = 11 * u, dur - SAIDA, 33 * u
    cx = x0 + R + esp / 2
    tx = cx + R + esp / 2 + 24 * u
    linhas, tam = quebra(c["texto"], 92 * u, x1 - tx)
    yl = y1 - 74 * u
    base = [yl - esp / 2 - 11 * u - tam * 1.1 * (len(linhas) - 1 - i) for i in range(len(linhas))]
    xe = tx + max(largura(linhas[-1], tam), 200 * u)
    p = Pano(w, h, base[0] - tam * 1.5, yl + 130 * u, ss)
    pts = [(-40 * u, yl), (cx, yl)] + _volta(cx, yl - R, R, 5) + [(xe, yl)]
    L = comprimento(pts)
    cabeca, cauda = L * mix(suave(t / 0.85), sai(t / 0.85), 0.55), L * suave((t - fim) / 0.40)
    m, vao, n = p.mascara(), p.mascara(), 0
    for ln, b in zip(linhas, base):
        q = [_entra_sai(t, dur, n + i, 0.36, _passo(c["texto"]), 0.42) for i in range(len(ln))]
        p.texto(m, ln, tx, b, tam, lambda i: None if q[i] <= 0 else (1 - q[i]) * tam * 1.05,
                lambda i: b + mix(9 * u, tam * 0.36, q[i]))
        if b == base[-1]:
            p.contorno(vao, ln, tx, b, tam, lambda i: 9 * u * prende((q[i] - 0.75) / 0.25))
        n += len(ln)
    r = p.mascara()
    if cabeca > cauda and t < fim + 0.40:
        p.risco(r, pedaco(pts, cauda, cabeca), esp)
    p.pinta(r, AZUL, menos=vao)
    p.pinta(m, BRANCO)
    v = sai((t - 0.62) / 0.24) * (1 - suave((t - fim) / 0.2))      # a lente dentro do loop
    if v > 0:
        m = p.mascara()
        p.disco(m, cx, yl - R, 13.5 * u * v)
        p.pinta(m, BRANCO)
    s = sai((t - 0.62) / 0.42) * (1 - suave((t - fim) / 0.28))
    if s > 0 and c.get("sub"):
        m = p.mascara()
        _sub(c, p, m, tx, yl + 50 * u - (1 - s) * 52 * u, 41 * u, x1 - tx)
        p.apaga_acima(m, yl + esp / 2 + 3 * u)
        p.pinta(m, BRANCO)
    return p.pronto(0.48, 0.56, u)


def frase(c, t, dur, w, h, ss):
    x0, _, x1, y1, u = area(w, h)
    esp, fim = 11 * u, dur - SAIDA
    linhas, tam = quebra(c["texto"], 104 * u, x1 - x0 - 90 * u, 0.95 if h > w else 0.8)   # 90: o loop passa da palavra
    yl = y1 - 26 * u
    base = [yl - 26 * u - tam * 1.16 * (len(linhas) - 1 - i) for i in range(len(linhas))]
    p = Pano(w, h, base[0] - tam * 1.5, yl + 60 * u, ss)
    ult = linhas[-1]
    dq = ult.split(" ")[-1]
    xa = x0 + largura(ult[:len(ult) - len(dq)], tam)
    m, vao, k, passo = p.mascara(), p.mascara(), 0, _passo_palavra(c["texto"])
    for ln, b in zip(linhas, base):
        ps = ln.split(" ")
        for i, pal in enumerate(ps):
            q = _entra_sai(t, dur, 0, 0.06 + passo * k, 0, 0.34)
            p.texto(m, pal, x0 + largura(" ".join(ps[:i]) + (" " if i else ""), tam), b, tam,
                    lambda _: (1 - q) * tam * 1.1, lambda _: b + mix(2 * u, tam * 0.36, q))
            k += 1
    p.contorno(vao, ult, x0, base[-1], tam, lambda _: 9 * u)      # aqui o traço só chega depois da palavra
    t0, R = 0.06 + passo * (k - 1) + 0.16, 26 * u
    cx = xa + largura(dq, tam) + R + esp + 8 * u                  # o traço corre por baixo da palavra e fecha com o loop
    pts = [(xa, yl), (cx, yl)] + _volta(cx, yl - R, R, 6) + [(cx + R * 2.1, yl)]
    L = comprimento(pts)
    if t0 < t < fim + 0.36:
        r = p.mascara()
        p.risco(r, pedaco(pts, L * suave((t - fim) / 0.36), L * sai((t - t0) / 0.55)), esp)
        p.pinta(r, AZUL, menos=vao)
    p.pinta(m, BRANCO)
    return p.pronto(0.48, 0.56, u)


ASAS = [[(-1, -76), (-60, 48), (-5, 27)], [(5, -64), (3, 30), (46, 47)]]     # o avião da assinatura, nariz para cima


def _nariz(t, w, u):
    return mix(-120 * u, w + 200 * u, mix(suave(t), prende(t), 0.65))


@lru_cache(maxsize=512)
def _passou(xm, w, u):
    """Instante em que o rabo do avião passa por xm."""
    a, b = 0.0, 1.0
    for _ in range(24):
        m = (a + b) / 2
        if _nariz(m, w, u) - 90 * u < xm:
            a = m
        else:
            b = m
    return a


def aviao(c, t, dur, w, h, ss):
    _, zy0, _, zy1, u = area(w, h)
    fim = dur - 0.40
    linhas, tam = quebra(c["texto"], 176 * u, w * 0.88, 0.62)
    meio = zy0 + (zy1 - zy0) * 0.56 if h > w * 1.2 else h * 0.5
    base = [meio - (tam * 1.06 * len(linhas) + 90 * u) / 2 + tam * 0.86 + tam * 1.06 * i for i in range(len(linhas))]
    yl = base[-1] + tam * 0.30 + 18 * u
    p = Pano(w, h, base[0] - tam * 1.4, yl + 150 * u, ss)
    ax = _nariz(t, w, u)
    ay = yl - 26 * u * math.sin(math.pi * prende((ax + 100 * u) / (w + 200 * u)))
    m, f = p.mascara(), fonte(round(tam * SS))
    for ln, b in zip(linhas, base):
        xi = w / 2 - largura(ln, tam) / 2

        def sobe(i, ln=ln, xi=xi):                # a letra sobe quando o avião passa por ela
            e = sai((t - _passou(xi + f.getlength(ln[:i + 1]) / SS, w, u)) / 0.42) \
                * (1 - suave((t - fim - 0.008 * i) / 0.28))
            return None if e <= 0 else (1 - e) * tam * 1.15
        p.texto(m, ln, xi, b, tam, sobe, lambda i, b=b: b + tam * 0.27)
    p.pinta(m, BRANCO)
    # o rastro vai até o avião e depois recolhe para o traço curto do meio
    k = suave((t - 0.62) / 0.55)
    a = mix(-60 * u, w / 2 - 62 * u, k)
    b = mix(min(ax - 60 * u, w + 60 * u), w / 2 + 62 * u, suave((t - 0.86) / 0.45))
    a = mix(a, b, suave((t - fim) / 0.30))
    if b > a + 1 and t < fim + 0.30:
        r = p.mascara()
        p.risco(r, [(x, yl - 26 * u * math.sin(math.pi * prende((x + 100 * u) / (w + 200 * u))) * (1 - k))
                    for x in np.linspace(a, b, 40)], 13 * u)
        p.pinta(r, AZUL)
    if ax < w + 190 * u:
        m = p.mascara()
        d, esc, g = ImageDraw.Draw(m), 1.25 * u, math.radians(90 - 5 * math.cos(math.pi * prende(ax / w)))
        for asa in ASAS:
            d.polygon([((ax - 70 * u + (X * math.cos(g) - Y * math.sin(g)) * esc) * ss,
                        (ay + (X * math.sin(g) + Y * math.cos(g)) * esc - p.y0) * ss) for X, Y in asa], fill=255)
        p.pinta(m, BRANCO)
    s = sai((t - 0.95) / 0.40) * (1 - suave((t - fim) / 0.30))
    if s > 0 and c.get("sub"):
        m = p.mascara()
        _sub(c, p, m, w / 2, yl + 66 * u - (1 - s) * 60 * u, 46 * u, w * 0.88, True)
        p.apaga_acima(m, yl + 10 * u)
        p.pinta(m, BRANCO)
    return p.pronto(0.42, 0.55, u)


DESENHO = {"lugar": lugar, "frase": frase, "aviao": aviao}


def camada(c: dict, t: float, dur: float, w: int, h: int, ss: int | None = None) -> tuple[int, np.ndarray, np.ndarray]:
    """(y da faixa, cor pré-multiplicada, alfa) da legenda `c` em `t` segundos depois de começar a entrar."""
    return DESENHO[c["tipo"]](c, t, dur, w, h, ss or (SS if min(w, h) <= 1200 else 2))


def rgba(cor: np.ndarray, alfa: np.ndarray) -> np.ndarray:
    """RGBA de 8 bits com a cor não multiplicada pelo alfa (o que PNG, navegador e overlay esperam)."""
    out = np.zeros((*alfa.shape, 4), np.uint8)
    sel = alfa > 1 / 512
    out[sel, :3] = np.clip(cor[sel] / alfa[sel][:, None] + 0.5, 0, 255)
    out[..., 3] = np.clip(alfa * 255 + 0.5, 0, 255)
    return out


def _entrou(c: dict) -> float:
    """Segundos até a entrada terminar: daí até a saída a legenda não se mexe."""
    if c["tipo"] == "aviao":
        return 1.45
    if c["tipo"] == "frase":
        return 0.06 + _passo_palavra(c["texto"]) * (len(c["texto"].split()) - 1) + 0.16 + 0.56
    return max(1.05, 0.36 + _passo(c["texto"]) * (len(c["texto"]) - 1) + 0.43)


# --------------------------------------------------------------------------- a legenda do plano e a linha do tempo

def normalizar(d) -> dict | None:
    """A legenda de um plano só com o que se usa, ou None se ficou sem texto."""
    if not isinstance(d, dict):
        return None

    def txt(k, maximo):
        return " ".join(str(d.get(k) or "").split())[:maximo].strip()
    texto, tipo = txt("texto", MAX_TEXTO), d.get("tipo")
    if not texto:
        return None
    out = {"tipo": tipo if tipo in TIPOS else "lugar", "texto": texto}
    if out["tipo"] == "lugar":
        out.update(sub=txt("sub", MAX_SUB), hora=bool(d.get("hora")), altura=bool(d.get("altura")))
    return out


@dataclass
class Trecho:
    """Uma legenda na linha do tempo do vídeo."""
    conteudo: dict
    inicio: float                                # s do vídeo
    dur: float
    n: int | None = None                         # plano dela (None = a abertura)
    hora: str = ""                               # "17h23"
    altura: list = field(default_factory=list)   # [(s da legenda, metros)]; vazio = sem altura

    @property
    def fim(self) -> float:
        return self.inicio + self.dur

    def em(self, t: float) -> dict:
        """O conteúdo no instante `t` da legenda, com a hora e a altura escritas."""
        if self.conteudo["tipo"] == "frase":
            return self.conteudo
        partes = [x for x in (self.conteudo.get("sub"), self.hora) if x]
        if not self.altura:
            return {**self.conteudo, "sub": " · ".join(partes)}
        ts, ms = zip(*self.altura)
        largo = " · ".join([*partes, "0" * len(str(round(max(ms)))) + " m"])
        return {**self.conteudo, "sub": " · ".join([*partes, f"{round(float(np.interp(t, ts, ms)))} m"]), "sub_largo": largo}


def abertura(texto: str, sub: str | None = None) -> Trecho:
    return Trecho({"tipo": "aviao", "texto": " ".join(texto.split()), "sub": " ".join((sub or "").split())},
                  AVIAO_INICIO, AVIAO_DUR)


def _hora_do_arquivo(nome: str) -> int | None:
    """Segundos do dia em que o take começou, pelo nome da DJI (DJI_20260829172324_0096_D.MP4)."""
    m = re.search(r"(?<!\d)20\d{6}[_-]?([01]\d|2[0-3])([0-5]\d)([0-5]\d)(?!\d)", nome)
    return int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]) if m else None


def _hora(ini: int | None, s: float) -> str | None:
    if ini is None:
        return None
    m = int(ini + s) // 60 % 1440
    return f"{m // 60}h{m % 60:02d}"


def _alturas(pasta: Path, arquivo: str) -> tuple[np.ndarray, np.ndarray] | None:
    """(s do take, metros sobre a decolagem) pela telemetria que a triagem guardou."""
    arq = midia.caminho_take(pasta, arquivo)
    try:
        mudou = arq.stat().st_mtime_ns
    except OSError:
        return None
    return _alturas_lidas(arq, pasta / midia.PASTA_SAIDA / "triagem" / "cache", mudou)


@lru_cache(maxsize=64)
def _alturas_lidas(arq: Path, dir_cache: Path, _mudou: int):
    tel = telemetria.carregar(arq, dir_cache)
    if tel is None or len(tel["t"]) < 2 or not np.any(tel["altura"]):
        return None
    return tel["t"], tel["altura"]


def _s_do_take(p: dict, no_plano: float) -> float:
    """Instante do take que está na tela `no_plano` segundos depois do corte (na speed ramp, aproximado)."""
    x = prende(no_plano / max(0.001, float(p["dur_saida"])))
    return float(p["inicio_fonte"]) + x * float(p["dur_fonte"])


def dados_do_voo(pasta: Path, p: dict) -> dict:
    """{"hora": "17h23" ou None, "altura": metros ou None} no começo do plano: o que a tela oferece para a legenda."""
    s, alt = _s_do_take(p, 0.0), _alturas(pasta, p["arquivo"])
    return {"hora": _hora(_hora_do_arquivo(p["arquivo"]), s),
            "altura": round(float(np.interp(s, *alt))) if alt else None}


def linha_do_tempo(pasta: Path, planos: list[dict], dur: float, titulo_ate: float = 0.0) -> tuple[list[Trecho], list[int]]:
    """As legendas dos planos no tempo do vídeo, e os planos em que ela não teve tempo de aparecer. Cada uma entra logo
    depois do corte, fica enquanto o plano durar (até 4,2 s) e pode passar um pouco para o plano seguinte se o dela
    for curto. Espera o título sair (`titulo_ate`) e sai antes da próxima."""
    com = [(p, leg) for p in planos if (leg := normalizar(p.get("legenda")))]
    out, sem_tempo = [], []
    for k, (p, leg) in enumerate(com):
        corte = float(p["inicio_saida"])
        ini = max(corte + ATRASO, titulo_ate + 0.05 if titulo_ate else 0.0)
        limite = float(com[k + 1][0]["inicio_saida"]) if k + 1 < len(com) else dur - 0.25
        d = min(prende(corte + float(p["dur_saida"]) - 0.08 - ini, DUR_BOA, DUR_MAX), limite - ini)
        if d < DUR_MIN or ini > corte + float(p["dur_saida"]) - 0.5:   # sem tempo de ler ou já em outra imagem
            sem_tempo.append(p["n"])
            continue
        tr = Trecho(leg, round(ini, 4), round(d, 4), p["n"])
        if leg.get("hora"):
            tr.hora = _hora(_hora_do_arquivo(p["arquivo"]), _s_do_take(p, ini - corte)) or ""
        if leg.get("altura") and (alt := _alturas(pasta, p["arquivo"])):
            tr.altura = [(round(float(t), 3), round(float(np.interp(_s_do_take(p, ini - corte + t), *alt)), 2))
                         for t in np.arange(0, d + 0.25, 0.25)]
        out.append(tr)
    return out, sem_tempo


def do_video(pasta: Path, planos: list[dict], dur: float, titulo_txt: str | None = None, sub: str | None = None,
             modelo: str = "minimo") -> tuple[list[Trecho], list[int]]:
    """Tudo o que esta parte desenha num vídeo: o avião da abertura (com o modelo "aviao") e as legendas dos planos.
    Devolve (trechos, planos em que a legenda não teve tempo)."""
    trechos, sem_tempo = linha_do_tempo(pasta, planos, dur, titulo.janela(modelo).fim if titulo_txt else 0.0)
    return ([abertura(titulo_txt, sub)] if titulo_txt and modelo == "aviao" else []) + trechos, sem_tempo


def titulo_pequeno(txt: str, w: int, h: int) -> bool:
    """O título do avião é tão comprido que as letras saem com menos da metade do tamanho?"""
    tam = 176 * min(w, h) / 1080
    return quebra(txt, tam, w * 0.88, 0.62)[1] < tam * 0.5


# --------------------------------------------------------------------------- quadros

def _pedidos(tr: Trecho, fps: float) -> list[tuple[float, dict]]:
    """(instante, conteúdo) de cada quadro da legenda; os da parte parada têm o mesmo instante."""
    a, b = _entrou(tr.conteudo), tr.dur - SAIDA
    out = []
    for k in range(math.ceil(tr.dur * fps - 1e-6)):
        t = k / fps
        out.append((round(a if a <= t <= b else t, 4), tr.em(t)))
    return out


def _chave(pedido: tuple[float, dict]) -> tuple:
    return pedido[0], pedido[1].get("sub")


def no_plano(tr: Trecho, qa: int, n: int, fps: float) -> tuple[int, int, int]:
    """(1º quadro da legenda que aparece no plano, quantos, a partir de que quadro do plano). O plano começa no quadro
    `qa` do vídeo e tem `n`."""
    q0, total = round(tr.inicio * fps), math.ceil(tr.dur * fps - 1e-6)
    a, b = max(qa, q0), min(qa + n, q0 + total)
    return a - q0, max(0, b - a), a - qa


def assinatura(tr: Trecho, qa: int, n: int, fps: float) -> list:
    """O que muda a imagem da legenda num plano, para o cache de planos."""
    return [VERSAO, tr.conteudo, tr.dur, tr.hora, tr.altura, Path(arquivo_fonte()).name, *no_plano(tr, qa, n, fps)]


def filtros(trechos: list[Trecho], qa: int, n: int, fps: tuple[int, int], w: int, h: int, dir_trab: Path, nome: str,
            escapar) -> list[str]:
    """Os pedaços da cadeia -vf que põem as legendas num plano. Grava um .mov transparente por legenda em `dir_trab`."""
    out = []
    for i, tr in enumerate(trechos):
        k0, qtd, desde = no_plano(tr, qa, n, fps[0] / fps[1])
        if not qtd:
            continue
        arq = dir_trab / f"{nome}_{i}.mov"
        y = _gravar_mov(tr, k0, qtd, fps, w, h, arq)
        a, b = f"lp{i}", f"lg{i}"
        out.append(f"[{a}];movie=filename={escapar(arq)},setpts=PTS-STARTPTS+{desde}*{fps[1]}/{fps[0]}/TB,"
                   f"scale=out_color_matrix=bt709:out_range=tv,format=yuva444p[{b}];"
                   f"[{a}][{b}]overlay=x=0:y={y}:eof_action=pass:format=auto")
    return out


def _gravar_mov(tr: Trecho, k0: int, qtd: int, fps: tuple[int, int], w: int, h: int, arq: Path) -> int:
    """Os quadros [k0, k0+qtd) da legenda num .mov transparente da faixa dela. Devolve o y da faixa."""
    proc, y, antes, dados, erro = None, 0, None, b"", b""
    try:
        for ped in _pedidos(tr, fps[0] / fps[1])[k0:k0 + qtd]:
            if _chave(ped) != antes:
                antes = _chave(ped)
                y, cor, alfa = camada(ped[1], ped[0], tr.dur, w, h)
                dados = rgba(cor, alfa).tobytes()
            if proc is None:
                proc = subprocess.Popen(
                    ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{w}x{alfa.shape[0]}",
                     "-r", f"{fps[0]}/{fps[1]}", "-i", "-", "-c:v", "png", "-compression_level", "1",
                     "-video_track_timescale", str(fps[0]), str(arq)], stdin=subprocess.PIPE, stderr=subprocess.PIPE)
            proc.stdin.write(dados)
        _, erro = proc.communicate()
    except OSError:              # o ffmpeg parou no meio (disco cheio, por exemplo)
        erro = proc.stderr.read()
        proc.wait()
    if proc.returncode != 0:
        raise midia.ErroMidia(f"falha na legenda \"{tr.conteudo['texto']}\": {erro.decode(errors='replace')[-300:]}")
    return y


class Folha:
    """Os quadros diferentes de uma legenda, para a prévia: `indices[k]` é o que está na tela no instante k/fps."""

    COLUNAS = 4

    def __init__(self, tr: Trecho, fps: float, w: int, h: int):
        self.trecho, self.w, self.h = tr, w, h
        self.pedidos, self.indices, vistos = [], [], {}
        for ped in _pedidos(tr, fps):
            if _chave(ped) not in vistos:
                vistos[_chave(ped)] = len(self.pedidos)
                self.pedidos.append(ped)
            self.indices.append(vistos[_chave(ped)])
        self.y, alfa = self._quadro(self.pedidos[0])
        self.altura = alfa.shape[0]

    def _quadro(self, ped) -> tuple[int, np.ndarray]:
        y, cor, alfa = camada(ped[1], ped[0], self.trecho.dur, self.w, self.h)
        return y, rgba(cor, alfa)

    def png(self) -> bytes:
        linhas = -(-len(self.pedidos) // self.COLUNAS)
        out = np.zeros((linhas * self.altura, self.COLUNAS * self.w, 4), np.uint8)
        with ThreadPoolExecutor(4) as ex:
            for k, (_, im) in enumerate(ex.map(self._quadro, self.pedidos)):
                y, x = k // self.COLUNAS * self.altura, k % self.COLUNAS * self.w
                out[y:y + self.altura, x:x + self.w] = im
        b = io.BytesIO()
        Image.fromarray(out, "RGBA").save(b, "PNG", compress_level=1)
        return b.getvalue()


def imagem_parada(tr: Trecho, w: int, h: int) -> Image.Image:
    """A legenda inteira na tela, num quadro transparente w x h (a capa)."""
    y, cor, alfa = camada(tr.em(0.0), _entrou(tr.conteudo), tr.dur, w, h)
    out = np.zeros((h, w, 4), np.uint8)
    out[y:y + alfa.shape[0]] = rgba(cor, alfa)
    return Image.fromarray(out, "RGBA")
