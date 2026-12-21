"""Traçado do voo: o caminho que o drone fez no ar, pelo GPS dos takes, desenhado em 3D no fundo da marca.

  poster  — imagem 4:5 para o feed
  Filme   — 9:16, 7 s, sem som: o avião desenha o voo, a parede se recolhe e ele sai dali para desenhar o símbolo
  Final   — para terminar um vídeo no lugar da vinheta de encerramento, em qualquer formato: o nome do lugar fica pequeno
            em cima do voo, e embaixo entram o letreiro da marca e o @

Os takes da pasta são separados em voos (`voos`): um intervalo grande sem gravar, ou uma distância grande, começa outro.
A parede azul vai do chão à altura do drone, exagerada até EXAGERO vezes para aparecer. Entre uma gravação e outra o
drone não registra por onde passou: ali a ligação é uma curva estimada, pontilhada. Só entra take com GPS; parado ou só
girando não desenha nada. Os arquivos vão para a pasta de vídeos prontos: <pasta>_voo_<dia>_<hora>_poster.jpg e _filme.mp4.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from . import artes, cor, legenda, marca, midia, progresso, projeto, telemetria
from .artes import AZUL, BRANCO, NOITE, SS, alisa, bezier, fixo, reamostra

INTERVALO, LONGE = 30 * 60, 2000.0           # s sem gravar e m de distância que começam outro voo
TAKE_MIN, VOO_MIN = 12.0, 60.0               # m: take que não saiu do lugar e voo curto demais para desenhar
EXAGERO = 4.0
INCLINA = 38                                 # graus da câmera acima do horizonte
FAIXAS = 18                                  # degraus do degradê da parede
FPS = 30
VERSAO = 2                                   # mude quando o desenho mudar: o final guardado no cache deixa de valer
ARROBA, CLARO = "@blueloop.drone", (168, 190, 226)      # como na assinatura
_DATA = re.compile(r"(20\d{6})_?(\d{6})")


# --------------------------------------------------------------------------- os voos da pasta

@dataclass
class Take:
    arquivo: str
    inicio: datetime
    fim: datetime
    lat: np.ndarray
    lon: np.ndarray
    altura: np.ndarray


@dataclass
class Voo:
    id: str                                  # AAAAMMDD_HHMM do primeiro take
    takes: list[Take]
    arquivos: set[str] = field(default_factory=set)   # também os takes que não entram no desenho (parados)

    @property
    def inicio(self) -> datetime:
        return self.takes[0].inicio


def _take(arq: Path, dir_cache: Path) -> Take | None:
    m = _DATA.search(arq.name)
    try:
        ini = datetime.strptime("".join(m.groups()), "%Y%m%d%H%M%S") if m else None
    except ValueError:
        ini = None
    d = telemetria.carregar(arq, dir_cache) if ini else None
    if not d or "lat" not in d:
        return None
    lat, lon, alt = (np.asarray(d[k], float) for k in ("lat", "lon", "altura"))
    ok = np.isfinite(lat) & np.isfinite(lon) & np.isfinite(alt) & ((np.abs(lat) > 1e-3) | (np.abs(lon) > 1e-3))
    if ok.sum() < 2:
        return None
    return Take(arq.name, ini, ini + timedelta(seconds=float(d["t"][-1])), lat[ok], lon[ok], alt[ok])


def _metros(lat, lon, lat0: float, lon0: float) -> np.ndarray:
    """(leste, sul) em metros de um ponto de partida: y cresce para baixo, como na tela."""
    return np.c_[(np.asarray(lon) - lon0) * 111320 * math.cos(math.radians(lat0)), -(np.asarray(lat) - lat0) * 111320]


def anda(t: Take) -> float:
    p = _metros(t.lat, t.lon, t.lat[0], t.lon[0])
    return float(np.hypot(*np.diff(p, axis=0).T).sum())


def voos(pasta: Path) -> list[Voo]:
    """Os voos da pasta com caminho para desenhar, na ordem."""
    cache = pasta / midia.PASTA_SAIDA / "triagem" / "cache"
    tri = projeto.ler_triagem(pasta) or {}
    nomes = {a["arquivo"] for a in tri.get("arquivos", []) if a.get("arquivo")} or {a.name for a in midia.listar_videos(pasta)}
    takes = [t for n in nomes if (t := _take(midia.caminho_take(pasta, n), cache))]
    grupos: list[list[Take]] = []
    for t in sorted(takes, key=lambda t: t.inicio):
        ant = grupos[-1][-1] if grupos else None
        if ant is None or (t.inicio - ant.fim).total_seconds() > INTERVALO \
                or math.hypot(*_metros(t.lat[:1], t.lon[:1], ant.lat[-1], ant.lon[-1])[0]) > LONGE:
            grupos.append([])
        grupos[-1].append(t)
    out = []
    for todos in grupos:
        g = [t for t in todos if anda(t) >= TAKE_MIN]
        if g and sum(map(anda, g)) >= VOO_MIN:
            out.append(Voo(f"{g[0].inicio:%Y%m%d_%H%M}", g, {t.arquivo for t in todos}))
    return out


def achar(pasta: Path, id_voo: str) -> Voo:
    for v in voos(pasta):
        if v.id == id_voo:
            return v
    raise midia.ErroMidia(f"voo {id_voo} não encontrado nesta pasta")


Parte = tuple[np.ndarray, np.ndarray, bool]    # (pontos em metros, altura, gravado?)


def partes(voo: Voo, passo: float = 2.0) -> list[Parte]:
    """Os caminhos gravados, na ordem, com as ligações entre eles."""
    lat0, lon0 = float(voo.takes[0].lat[0]), float(voo.takes[0].lon[0])
    grav = []
    for t in voo.takes:
        p = _metros(t.lat, t.lon, lat0, lon0)
        s = np.r_[0, np.cumsum(np.hypot(*np.diff(p, axis=0).T))]
        q = reamostra(p, passo=passo)
        grav.append((alisa(q, 7), np.interp(np.linspace(0, s[-1], len(q)), s, np.maximum(0, t.altura))))
    out: list[Parte] = []
    for i, (p, h) in enumerate(grav):
        if i:
            a, ha = grav[i - 1]
            dist = math.hypot(*(p[0] - a[-1]))
            if dist > 1:
                n = min(12, len(a) - 1, len(p) - 1)
                ta, tb = (v / max(1e-6, math.hypot(*v)) * dist * 0.42 for v in (a[-1] - a[-1 - n], p[n] - p[0]))
                c = reamostra(bezier(a[-1], a[-1] + ta, p[0] - tb, p[0]), passo=passo)
                out.append((c, np.linspace(ha[-1], h[0], len(c)), False))
        out.append((p, h, True))
    return out


# --------------------------------------------------------------------------- o voo em 3D

def tela_nova(w: int, h: int) -> np.ndarray:
    return np.full((h * SS, w * SS, 3), NOITE, np.uint8)


def pronta(im: np.ndarray) -> np.ndarray:
    return cv2.resize(im, (im.shape[1] // SS, im.shape[0] // SS), interpolation=cv2.INTER_AREA)


def pinta(im: np.ndarray, m: np.ndarray, cor_=BRANCO) -> None:
    """A cor pela máscara ampliada."""
    ys, xs = np.nonzero(m.any(1))[0], np.nonzero(m.any(0))[0]
    if len(ys):
        r = slice(ys[0], ys[-1] + 1), slice(xs[0], xs[-1] + 1)
        a = m[r].astype(np.float32)[..., None] / 255
        im[r] = np.round(im[r] * (1 - a) + np.array(cor_, np.float32) * a).astype(np.uint8)


class Fita:
    """A parede azul do chão até a altura do drone, com a linha branca em cima; onde não gravou, pontilhado."""

    def __init__(self, ps: list[Parte]):
        t = np.vstack([p for p, _, _ in ps])
        meio = (t.min(0) + t.max(0)) / 2
        raio = float(np.hypot(*(t - meio).T).max())
        alt = max(1.0, max(float(h.max()) for _, h, g in ps if g))
        k = min(EXAGERO, max(1.0, 0.46 * raio / alt))
        self.partes, s0 = [], 0.0
        for p, h, g in ps:
            q = reamostra(p - meio, passo=max(raio / 160, 0.5))
            z = np.interp(np.linspace(0, 1, len(q)), np.linspace(0, 1, len(h)), h) * k
            s = s0 + np.r_[0, np.cumsum(np.hypot(*np.diff(q, axis=0).T))]
            s0 = float(s[-1])
            self.partes.append((q, z, s, g))
        self.total, self.zmax = s0, alt * k
        self.chao = np.vstack([q for q, _, _, _ in self.partes])
        self.alto = np.concatenate([z for _, z, _, _ in self.partes])
        self.dist = np.concatenate([s for _, _, s, _ in self.partes]) / self.total

    def tela(self, q, z, az, el, k, cx, cy):
        """(x, y, profundidade) no quadro; perto = profundidade maior."""
        c, s = math.cos(az), math.sin(az)
        x, y = q[:, 0] * c - q[:, 1] * s, q[:, 0] * s + q[:, 1] * c
        return cx + x * k, cy + (y * math.sin(el) - (z - self.zmax * 0.45) * math.cos(el)) * k, y

    def escala(self, az, el, larg, alt):
        """(escala em que o voo inteiro cabe na caixa nesta vista, centro x, centro y)."""
        x, y, _ = self.tela(self.chao, self.alto, az, el, 1, 0, 0)
        _, c, _ = self.tela(self.chao, self.alto * 0, az, el, 1, 0, 0)
        y0, y1 = min(y.min(), c.min()), max(y.max(), c.max())
        return min(larg / max(1e-6, np.ptp(x)), alt / max(1e-6, y1 - y0)), (x.min() + x.max()) / 2, (y0 + y1) / 2

    def melhor_vista(self, el, larg, alt) -> float:
        """O giro em que o voo preenche melhor a caixa, com as paredes de frente."""
        grav = max(1.0, sum(s[-1] - s[0] for _, _, s, g in self.partes if g))

        def nota(g):
            az = math.radians(g)
            frente = sum(np.abs(np.diff(self.tela(q, z, az, el, 1, 0, 0)[0])).sum() for q, z, _, gr in self.partes if gr)
            return self.escala(az, el, larg, alt)[0] * (0.35 + frente / grav)
        return math.radians(max(range(0, 360, 6), key=nota))

    def desenha(self, im: np.ndarray, az, el, k, cx, cy, u: float, ate=1.0, de=0.0, parede=1.0):
        """Pinta a fita do mais longe para o mais perto. `ate`/`de`: o pedaço do voo que aparece; `parede` de 1 a 0
        recolhe a fita do chão até a linha. Devolve a ponta (x, y, rumo) ou None."""
        lim, ini = ate * self.total, de * self.total
        pecas, ponta = [], None
        cinza = tuple(int(round(b * 0.62 + n * 0.38)) for b, n in zip(BRANCO, NOITE))
        azul, noite = np.array(AZUL, float), np.array(NOITE, float)
        fr = np.linspace(0, 1, FAIXAS + 1)
        forca = (0.90 * (1 - (fr[:-1] + fr[1:]) / 2) ** 1.15 + 0.07)[None, :, None]
        for q, z, s, g in self.partes:
            if s[0] >= lim:
                break
            if s[-1] > lim:                                # a ponta anda sem pular de ponto em ponto
                i = int(np.searchsorted(s, lim, "right"))
                t = (lim - s[i - 1]) / max(1e-9, s[i] - s[i - 1])
                q = np.vstack([q[:i], q[i - 1] + (q[i] - q[i - 1]) * t])
                z, s = np.r_[z[:i], z[i - 1] + (z[i] - z[i - 1]) * t], np.r_[s[:i], lim]
            if len(q) < 2 or s[-1] <= ini:
                continue
            x, y, pr = self.tela(q, z, az, el, k, cx, cy)
            n = min(6, len(x) - 1)
            ponta = x[-1], y[-1], math.atan2(y[-1] - y[-1 - n], x[-1] - x[-1 - n])
            if not g:                                      # pontilhado de passo fixo, contado do começo do voo
                e = 17 * u / k
                v = np.arange(math.ceil(max(s[0], ini) / e) * e, s[-1], e)
                c = fixo(np.c_[np.interp(v, s, x), np.interp(v, s, y)])
                pecas += [(2 * float(d), 1, i, c, None, None) for i, d in enumerate(np.interp(v, s, pr))]
                continue
            _, ch, _ = self.tela(q, z * (1 - parede), az, el, k, cx, cy)
            luz = np.abs(np.diff(x)) / np.maximum(1e-6, np.hypot(np.diff(x), np.diff(ch) / math.sin(el)))
            base = azul * (0.42 + 0.58 * luz)[:, None] + noite * (0.348 * (1 - luz))[:, None]
            cores = np.round(base[:, None] * forca + noite * (1 - forca)).astype(int).tolist()
            niveis = fixo(np.stack([np.repeat(x[:, None], FAIXAS + 1, 1), y[:, None] + (ch - y)[:, None] * fr], -1))
            for i in range(int(np.searchsorted(s, ini)), len(x) - 1):
                pecas.append((float(pr[i] + pr[i + 1]), 0, i, niveis, cores, None))
        pecas.sort(key=lambda v: v[0])
        esp, bola = max(1, round(7.5 * u * SS)), round(2.9 * u * SS * 16)
        for _, ponto, i, pts, cores, _ in pecas:
            if ponto:
                cv2.circle(im, (int(pts[i][0]), int(pts[i][1])), bola, cinza, -1, cv2.LINE_AA, 4)
                continue
            if parede > 0:
                a, b = pts[i], pts[i + 1]
                for j in range(FAIXAS):
                    cv2.fillConvexPoly(im, np.array((a[j], b[j], b[j + 1], a[j + 1])), cores[i][j], cv2.LINE_8, 4)
            cv2.line(im, (int(pts[i][0][0]), int(pts[i][0][1])), (int(pts[i + 1][0][0]), int(pts[i + 1][0][1])), BRANCO, esp, cv2.LINE_AA, 4)
        return ponta


# --------------------------------------------------------------------------- pôster

def poster(voo: Voo, nome: str, w: int = 1080, h: int = 1350) -> Image.Image:
    u, el = w / 1080, math.radians(INCLINA)
    im = tela_nova(w, h)
    f = Fita(partes(voo))
    base = h - 96 * u
    ls, tam = artes.nome_em(nome, 120 * u, w - 330 * u, 100 * u) if nome else ([], 100 * u)
    x0, y0, x1, y1 = 96 * u, 120 * u, w - 96 * u, base - tam * (0.74 + 1.06 * max(0, len(ls) - 1)) - 110 * u
    az = f.melhor_vista(el, x1 - x0, y1 - y0)
    k, mx, my = f.escala(az, el, x1 - x0, y1 - y0)
    x, y, r = f.desenha(im, az, el, k, (x0 + x1) / 2 - mx * k, (y0 + y1) / 2 - my * k, u)
    artes.aviao(im, x, y, r, 0.62 * u, BRANCO, NOITE)
    m = np.zeros(im.shape[:2], np.uint8)
    for i, ln in enumerate(ls):
        artes.escreve(m, ln, 76 * u, base - tam * 1.06 * (len(ls) - 1 - i), tam)
    lado = round(150 * u * SS)
    artes.cola(m, artes.simbolo(lado), round((w - 66 * u) * SS) - lado, round((base + 14 * u) * SS) - lado)
    pinta(im, m)
    return Image.fromarray(pronta(im))


# --------------------------------------------------------------------------- filme

prende, suave, sai = legenda.prende, legenda.suave, legenda.sai


@lru_cache(maxsize=1)
def _simbolo_linhas() -> dict:
    return json.loads((artes.DADOS / "simbolo.json").read_text(encoding="utf-8"))


@dataclass(frozen=True)
class Arranjo:
    """Onde fica cada coisa, em 1/1080 do lado menor do quadro; na horizontal, tudo centrado."""
    meia: int                                # o voo cabe nesta largura para cada lado do meio...
    topo: int                                # ...e entre estas alturas
    base: int
    lado: int                                # o símbolo, com o centro nesta altura
    cy: int
    nome: int                                # linha de base do nome do lugar; no final, a do letreiro
    letra: tuple[int, int] = (0, 0)          # o tamanho do nome (o normal e o menor)
    raio: int = 0                            # no final: o das letras do letreiro, e a linha de base do lugar
    lugar: int = 0


AVULSO = Arranjo(460, 450, 1170, 700, 820, 1350, (132, 104))
NO_FINAL = {"9x16": Arranjo(460, 380, 900, 530, 655, 1075, raio=41, lugar=318),      # entre o que o Reels cobre em cima e embaixo
            "4x5": Arranjo(460, 245, 860, 560, 555, 1000, raio=41, lugar=180),
            "1x1": Arranjo(460, 190, 690, 460, 425, 810, raio=38, lugar=132),
            "16x9": Arranjo(760, 190, 690, 460, 425, 810, raio=38, lugar=132)}


class Filme:
    """`quadro(t)` pinta o instante t, sem guardar nada de um quadro para o outro. `final`: para terminar um vídeo, com
    o lugar pequeno em cima, o letreiro e o @ embaixo, e o arranjo do formato dele."""
    DUR = 7.0
    VOA, MUDA, NOME = (0.0, 3.3), (4.15, 5.55), 2.85      # o avião voa, vai desenhar o símbolo, o nome sobe (s)
    LUGAR, ASSINA = 0.35, 5.30                            # no final: o lugar sobe, o @ sobe (e em NOME o letreiro é escrito)

    def __init__(self, voo: Voo, nome: str, w: int = 1080, h: int = 1920, final: bool = False):
        self.reduz = w * h < 3e6                          # em 4K sai o próprio desenho ampliado, sem reduzir
        if not self.reduz:
            w, h = w // 2, h // 2
        self.w, self.h, self.u, self.nome, self.final = w, h, min(w, h) / 1080, nome, final
        self.f, self.el = Fita(partes(voo)), math.radians(INCLINA)
        u, a = self.u, NO_FINAL[marca.proporcao(w, h)] if final else AVULSO
        self.arranjo = a
        self.caixa = w / 2 - a.meia * u, a.topo * u, w / 2 + a.meia * u, a.base * u
        self.az = self.f.melhor_vista(self.el, self.caixa[2] - self.caixa[0], self.caixa[3] - self.caixa[1])
        d = _simbolo_linhas()
        self.lado = a.lado * u
        self.canto = np.array([w / 2 - self.lado / 2, a.cy * u - self.lado / 2])
        e = self.lado / d["lado"]
        self.simb = reamostra(np.vstack([np.array(p) for p in d["linhas"]]) * e + self.canto, passo=3 * u)
        self.traco, self.centro, self.raio = d["traco"] * e, np.array(d["centro"]) * e, d["raio"] * e

    def voado(self, t: float) -> float:
        v = prende((t - self.VOA[0]) / (self.VOA[1] - self.VOA[0]))
        return 0.03 + 0.97 * (0.45 * v + 0.55 * suave(v))

    def vista(self, t: float):
        """A câmera sai de perto do avião, gira em volta do voo e se afasta até ele caber inteiro."""
        f = self.f
        az = self.az - 0.85 * (1 - suave((t + 0.6) / 4.9))
        el = self.el - 0.20 * (1 - suave(t / 3.6))
        x0, y0, x1, y1 = self.caixa
        k, mx, my = f.escala(az, el, x1 - x0, y1 - y0)
        perto = 1 - suave((t + 0.3) / 3.5)
        onde = max(0.0, self.voado(t) - 0.02)
        q = np.array([[np.interp(onde, f.dist, f.chao[:, 0]), np.interp(onde, f.dist, f.chao[:, 1])]])
        px, py, _ = f.tela(q, np.array([np.interp(onde, f.dist, f.alto)]), az, el, 1, 0, 0)
        fx, fy = mx + (px[0] - mx) * perto, my + (py[0] - my) * perto
        k *= 1 + 1.3 * perto
        return az, el, k, (x0 + x1) / 2 - fx * k, (y0 + y1) / 2 - fy * k

    def quadro(self, t: float) -> np.ndarray:
        """O instante t, em RGB (altura, largura, 3)."""
        u, im = self.u, tela_nova(self.w, self.h)
        if self.final:                                     # atrás de tudo: o avião passa pela frente dele ao ir embora
            self._linha(im, self.nome, self.arranjo.lugar, t - self.LUGAR)
        muda = prende((t - self.MUDA[0]) / (self.MUDA[1] - self.MUDA[0]))
        vista = self.vista(min(t, self.MUDA[0]))
        some = suave(muda / 0.62)
        if some < 1:
            ponta = self.f.desenha(im, *vista, u, self.voado(t), some, 1 - suave((t - self.MUDA[0] + 0.38) / 0.40))
            if ponta and muda <= 0:
                artes.aviao(im, *ponta, 0.86 * u, BRANCO)
        if muda > 0:
            self._simbolo(im, t, muda, vista)
        if self.final:
            self._assina(im, t)
        elif self.nome and t > self.NOME:                  # o nome sobe de trás da linha de base
            a, m = self.arranjo, np.zeros(im.shape[:2], np.uint8)
            ls, tam = artes.nome_em(self.nome, a.letra[0] * u, self.w - 160 * u, a.letra[1] * u)
            bases = [a.nome * u + tam * 1.06 * i for i in range(len(ls))]
            for i, (ln, b) in enumerate(zip(ls, bases)):
                sobe = tam * 1.15 * (1 - sai((t - self.NOME - 0.08 * i) / 0.55))
                artes.escreve(m, ln, self.w / 2, b + sobe, tam, meio=True, ate=b + tam * 0.27)
            pinta(im, m)
        return pronta(im) if self.reduz else im

    def _linha(self, im: np.ndarray, txt: str, base: float, t: float) -> None:
        """Uma linha pequena, no meio, que sobe de trás da linha de base; encolhe se não couber."""
        if txt and t > 0:
            m, tam, base = np.zeros(im.shape[:2], np.uint8), 46 * self.u, base * self.u
            tam = min(tam, tam * (self.w - 160 * self.u) / artes.largura(txt, tam))
            artes.escreve(m, txt, self.w / 2, base + tam * 1.3 * (1 - sai(t / 0.5)), tam, meio=True, ate=base + tam * 0.3)
            pinta(im, m, CLARO)

    def _assina(self, im: np.ndarray, t: float) -> None:
        """O letreiro da marca, escrito letra por letra como na assinatura, e o @."""
        u, a, r = self.u, self.arranjo, self.arranjo.raio * self.u
        self._linha(im, ARROBA, a.nome + 3.4 * a.raio, t - self.ASSINA)
        letras, larg = artes.letreiro()
        for i, (p, cor_) in enumerate(letras):
            v = sai((t - self.NOME - 0.07 * i) / 0.5)
            if v > 0:
                m = np.zeros(im.shape[:2], np.uint8)
                artes.risco(m, artes.ate(p, v) * r + [self.w / 2 - larg * r / 2, a.nome * u - r], artes.LETRA_TRACO * r)
                pinta(im, m, cor_)

    def _simbolo(self, im: np.ndarray, t: float, muda: float, vista) -> None:
        """O avião sai do fim do voo, faz a curva e desenha o símbolo; a linha engrossa atrás dele."""
        u, f = self.u, self.f
        x, y, _ = f.tela(f.chao[-6:], f.alto[-6:], *vista)
        a, b = np.array([x[-1], y[-1]]), self.simb[0]
        da = a - np.array([x[0], y[0]])
        volta = 0.9 * max(math.hypot(*(b - a)), 420 * u)
        ponte = reamostra(bezier(a, a + da / max(1e-6, math.hypot(*da)) * volta * 0.55, b + np.array([volta * 0.62, 0]), b), passo=3 * u)
        p = np.vstack([ponte[:-1], self.simb])
        s = np.r_[0, np.cumsum(np.hypot(*np.diff(p, axis=0).T))]
        lp = s[len(ponte) - 1]
        eng = 0.24 * (s[-1] - lp)                          # o traço chega à grossura certa a esta distância do avião
        v = 0.05 + 0.95 * muda                             # sai do voo já andando e só freia um pouco no fim
        cab = (0.55 * v + 0.45 * suave(v)) * (s[-1] + eng)
        cauda = lp * suave((muda - 0.35) / 0.45)
        fino, fim = 7.5 * u, suave((t - self.MUDA[1]) / 0.12)
        m = np.zeros(im.shape[:2], np.uint8)
        if fim < 1:
            pts = fixo(p)
            for j in np.nonzero((s <= cab) & (s >= cauda))[0]:
                g = fino if s[j] < lp else fino + (self.traco - fino) * suave((cab - s[j]) / eng)
                cv2.circle(m, (int(pts[j][0]), int(pts[j][1])), round(g * SS * 8), 255, -1, cv2.LINE_AA, 4)
        if fim > 0:
            cheio = self._pronto(t)
            m2 = np.zeros_like(m)
            artes.cola(m2, cheio, *(int(round(c * SS)) for c in self.canto))
            m = m2 if fim >= 1 else cv2.addWeighted(m, 1 - fim, m2, fim, 0)
        pinta(im, m)
        foi = max(0.0, cab - s[-1]) + 2200 * u * max(0.0, t - self.MUDA[1]) ** 1.2
        if foi < 1500 * u:                                 # o avião na ponta; depois do topo, sobe e some
            c = min(cab, s[-1])
            q = np.interp(c, s, p[:, 0]), np.interp(c, s, p[:, 1]) - foi
            w = np.interp(c - 14 * u, s, p[:, 0]), np.interp(c - 14 * u, s, p[:, 1])
            artes.aviao(im, *q, math.atan2(q[1] - w[1], q[0] - w[0]), 0.86 * u, BRANCO, NOITE if lp < cab < s[-1] + eng else None)

    def _pronto(self, t: float) -> np.ndarray:
        """O símbolo, com a lente abrindo dentro da volta (com um leve repique)."""
        s = artes.simbolo(round(self.lado * SS)).copy()
        (cx, cy), r = self.centro * SS, (self.raio - self.traco / 2) * SS - 4
        n = 2 * int(r)
        x, y = int(round(cx - n / 2)), int(round(cy - n / 2))
        furo = np.zeros((n, n), np.uint8)
        cv2.circle(furo, (n // 2, n // 2), n // 2 - 1, 255, -1)
        lente = np.minimum(s[y:y + n, x:x + n], furo)
        s[y:y + n, x:x + n][furo > 0] = 0
        h = prende((t - self.MUDA[1] - 0.04) / 0.5)
        g = round(n * sai(h / 0.8) * (1 + 0.12 * math.sin(math.pi * h)))
        if g > 2:
            artes.cola(s, cv2.resize(lente, (g, g), interpolation=cv2.INTER_AREA), int(round(cx - g / 2)), int(round(cy - g / 2)))
        return s


# --------------------------------------------------------------------------- arquivos

def _arquivo(pasta: Path, voo_id: str, tipo: str) -> Path:
    fim = {"poster": "poster.jpg", "filme": "filme.mp4"}[tipo]
    return midia.PASTA_FINAIS / f"{cor.slug(pasta.name)}_voo_{voo_id}_{fim}"


def prontos(pasta: Path, voo_id: str) -> dict[str, Path]:
    return {t: a for t in ("poster", "filme") if (a := _arquivo(pasta, voo_id, t)).is_file()}


def salvar_poster(pasta: Path, voo_id: str, nome: str) -> Path:
    arq = _arquivo(pasta, voo_id, "poster")
    im = poster(achar(pasta, voo_id), nome)
    arq.parent.mkdir(parents=True, exist_ok=True)
    tmp = arq.with_name(arq.stem + ".tmp.jpg")
    im.save(tmp, quality=95, subsampling=0)
    os.replace(tmp, arq)
    return arq


def _gravar(f: Filme, w: int, h: int, quadros: int, fps: tuple[int, int], saida: list[str], pix: str, avisa=None) -> None:
    """Desenha os quadros e manda para o ffmpeg, um lote por vez: em 4K, um lote inteiro na memória já é muito."""
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}",
                          "-r", f"{fps[0]}/{fps[1]}", "-i", "-",
                          "-vf", f"setsar=1,scale=out_color_matrix=bt709:out_range=tv,format={pix}", *saida],
                         stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    lote = min(24, max(3, int(150e6 / (w * h * 3))))
    try:
        with ThreadPoolExecutor(3) as ex:
            for a in range(0, quadros, lote):
                for q in ex.map(lambda i: f.quadro(i * fps[1] / fps[0]), range(a, min(quadros, a + lote))):
                    p.stdin.write(q.tobytes())
                if avisa:
                    avisa(min(1.0, (a + lote) / quadros))
        p.stdin.close()
        with p.stderr:
            erro = p.stderr.read().decode(errors="replace")
        if p.wait() != 0:
            raise midia.ErroMidia(f"não consegui gravar o filme: {erro[-400:]}")
    except BaseException as e:
        p.kill()
        p.wait()
        if isinstance(e, OSError):
            raise midia.ErroMidia(f"não consegui gravar o filme: {e}") from e
        raise


def salvar_filme(pasta: Path, voo_id: str, nome: str, w: int = 1080, h: int = 1920, dur: float | None = None) -> Path:
    from . import finais

    midia.exigir_ffmpeg()
    f = Filme(achar(pasta, voo_id), nome, w, h)
    arq = _arquivo(pasta, voo_id, "filme")
    arq.parent.mkdir(parents=True, exist_ok=True)
    tmp = arq.with_name(arq.stem + ".tmp.mp4")
    _, args, pix = midia.args_entrega("reels")
    try:
        _gravar(f, w, h, round((dur or f.DUR) * FPS), (FPS, 1), [*args, "-movflags", "+faststart", str(tmp)], pix,
                lambda x: progresso.evento(x * 0.98, "desenhando o voo"))
        finais.trocar_arquivo(tmp, arq)
    except PermissionError as e:
        raise midia.ErroMidia("o filme deste voo está aberto em outro programa: feche e tente de novo") from e
    finally:
        tmp.unlink(missing_ok=True)
    progresso.evento(1.0, "pronto")
    return arq


# --------------------------------------------------------------------------- no final de um vídeo

AUTO = "auto"                                # o voo de onde veio a maior parte do vídeo


@dataclass
class Final:
    """O traçado no lugar da vinheta de encerramento (tem o que marca.Vinheta tem para quem monta o vídeo)."""
    voo: Voo
    nome: str
    duracao: float
    quadros: int

    def assinatura(self) -> list:
        """Muda o desenho = muda a assinatura (o cache dos planos guarda o final também)."""
        h = hashlib.sha1()
        for t in self.voo.takes:
            for v in (t.lat, t.lon, t.altura):
                h.update(np.ascontiguousarray(v).tobytes())
        return ["tracado", VERSAO, self.voo.id, h.hexdigest()[:16], self.nome, self.quadros]

    def descricao(self) -> dict:
        return {"tracado": self.voo.id, "nome": self.nome, "duracao": round(self.duracao, 3)}

    def renderizar(self, w: int, h: int, fps: tuple[int, int], enc_args: tuple[str, list[str], str], timescale: int,
                   destino: Path) -> None:
        _, args, pix = enc_args
        try:
            _gravar(Filme(self.voo, self.nome, w, h, final=True), w, h, self.quadros, fps,
                    ["-an", *args, "-video_track_timescale", str(timescale), "-f", "mp4", str(destino)], pix)
        except BaseException:
            destino.unlink(missing_ok=True)
            raise


def nome_do_lugar(pasta: Path, voo_id: str, titulo: str | None) -> str:
    """O nome escrito na aba Traçado do voo (que pode ser nenhum); sem ele, o lugar do título."""
    nomes = (projeto.ler_json_ou_nada(projeto.arq_projeto(pasta)) or {}).get("tracado") or {}
    n = nomes.get(voo_id)
    return artes.nome_do_titulo(titulo) if n is None else str(n).strip()[:60]


def para_o_final(pasta: Path, planos: list, escolha: str, titulo: str | None, fps: tuple[int, int]) -> Final:
    """O final do vídeo com os `planos` (montagem.Plano). `escolha`: o id do voo ou AUTO."""
    todos = voos(pasta)
    if not todos:
        raise midia.ErroMidia("os takes deste voo não têm GPS para desenhar o traçado: desmarque \"Terminar com o traçado do voo\"")
    if escolha == AUTO:
        voo = max(todos, key=lambda v: sum(p.dur_saida for p in planos if p.arquivo in v.arquivos))
    else:
        voo = achar(pasta, escolha)
    q = round(Filme.DUR * fps[0] / fps[1])
    return Final(voo, nome_do_lugar(pasta, voo.id, titulo), q * fps[1] / fps[0], q)
