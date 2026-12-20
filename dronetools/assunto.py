"""Seguir o assunto: você clica nele num quadro e o recorte anda junto pela cena toda. Sem rede neural.

1. Onde ele está (`medir`): do quadro clicado para a frente e para trás, pontos de textura em volta do clique são
   seguidos por fluxo óptico. A cada passo, o pedaço de imagem guardado no último quadro bom confirma o lugar, para
   o erro não ir somando. Quando ele some (uma onda, uma árvore na frente), vale o movimento do quadro inteiro, que
   é o certo para o que está parado no chão.
2. O caminho do recorte (`caminho`): suaviza, deixa mais espaço para o lado em que o assunto anda e nunca solta
   ele: o centro do recorte fica sempre a menos de SOLTO da metade da largura dele.
3. Vira `pontos` [[s do take, centro 0-1]] no enquadramento.json, como os pontos marcados à mão (`das_marcas`).
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import cv2
import numpy as np

from . import midia, movimento, proxy

FPS = 10.0             # quadros por segundo da busca
LARGURA = 640          # px da largura do quadro na busca
RAIOS = (16, 26, 42)   # px em volta do clique: abre até achar textura
POUCOS = 6             # pontos de textura para o fluxo valer
NOTA = 0.60            # o pedaço guardado ainda é o mesmo
INCERTA = 0.45         # abaixo disso, pode já não ser o assunto
NOTA_BOA = 0.80        # bom o bastante para virar o pedaço de referência
SOLTO = 0.70           # quanto da meia largura do recorte o assunto pode se afastar do centro
SUAVE_S = 0.9          # sigma da suavização do caminho
ESPACO = 0.12          # espaço à frente: fração da largura do recorte, no máximo
ESPACO_VEL = 0.06      # ...alcançado quando o assunto atravessa essa fração da tela por segundo
TOLERANCIA = 0.0008    # fração da largura: pontos do caminho mais perto que isso da reta saem


# --------------------------------------------------------------------------- 1. onde o assunto está

def quadros(video: Path, inicio: float, fim: float) -> tuple[np.ndarray, np.ndarray]:
    """(instantes, quadros em cinza) do trecho, na grade de FPS."""
    info = midia.probe(video)
    metodo = "cpu" if max(info.largura, info.altura) <= 2 * LARGURA else midia.decodificador_para(info)
    pre, vf, (w, h) = midia.entrada_reduzida(info, LARGURA, metodo)
    r = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", *pre, "-ss", f"{inicio:.3f}", "-t", f"{fim - inicio:.3f}",
                        "-i", str(video), "-an", "-vf", f"{vf},fps={FPS:g},format=gray", "-f", "rawvideo", "-"],
                       capture_output=True)
    n = len(r.stdout) // (w * h)
    if n < 2:
        raise midia.ErroMidia(f"não consegui ler {video.name}: {r.stderr.decode(errors='replace')[-300:]}")
    return inicio + np.arange(n) / FPS, np.frombuffer(r.stdout, np.uint8, n * w * h).reshape(n, h, w)


def _textura(g: np.ndarray, c: np.ndarray | None, raio: int) -> np.ndarray | None:
    """Pontos fáceis de seguir em volta de `c` (None = no quadro inteiro)."""
    masc = None
    if c is not None:
        masc = np.zeros_like(g)
        cv2.circle(masc, (int(round(c[0])), int(round(c[1]))), raio, 255, -1)
    return cv2.goodFeaturesToTrack(g, 60 if c is not None else 300, 0.01, 3 if c is not None else 10, mask=masc,
                                   blockSize=5)


def _fluxo(a: np.ndarray, b: np.ndarray, pts: np.ndarray | None) -> np.ndarray | None:
    """Matriz 2x3 (giro, escala e deslocamento) que leva os pontos de `a` para `b`, ou None."""
    if pts is None or len(pts) < POUCOS:
        return None
    op = dict(winSize=(21, 21), maxLevel=3)
    q, st, _ = cv2.calcOpticalFlowPyrLK(a, b, pts, None, **op)
    v, st2, _ = cv2.calcOpticalFlowPyrLK(b, a, q, None, **op)
    ok = (st.ravel() == 1) & (st2.ravel() == 1) & (np.linalg.norm((v - pts).reshape(-1, 2), axis=1) < 1.0)
    if ok.sum() < POUCOS:
        return None
    M, dentro = cv2.estimateAffinePartial2D(pts[ok], q[ok], method=cv2.RANSAC, ransacReprojThreshold=1.5)
    if M is None or dentro.sum() < max(POUCOS, 0.4 * ok.sum()) or not 0.8 < np.hypot(M[0, 0], M[1, 0]) < 1.25:
        return None
    return M


def _pedaco(g: np.ndarray, c: np.ndarray, raio: float, escala: float = 1.0) -> np.ndarray:
    """O quadrado em volta de `c`, com lado 2*raio+1; `escala` amplia o que se vê (o assunto cresceu tanto)."""
    n = 2 * int(round(raio)) + 1
    M = np.float64([[escala, 0, c[0] - escala * (n // 2)], [0, escala, c[1] - escala * (n // 2)]])
    return cv2.warpAffine(g, M, (n, n), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE)


def _confirmar(g: np.ndarray, ref: np.ndarray, c: np.ndarray, raio: int, escala: float, busca: int = 8
               ) -> tuple[np.ndarray, float]:
    """(lugar corrigido, nota) procurando o pedaço de referência perto de `c`."""
    area = _pedaco(g, c, raio + busca, escala)
    r = cv2.matchTemplate(area, ref, cv2.TM_CCOEFF_NORMED)
    _, nota, _, (x, y) = cv2.minMaxLoc(np.nan_to_num(r))

    def fino(v: np.ndarray, k: int) -> float:   # vértice da parábola pelos três valores em volta do máximo
        if not 0 < k < len(v) - 1:
            return 0.0
        d = v[k - 1] - 2 * v[k] + v[k + 1]
        return float(np.clip(0.5 * (v[k - 1] - v[k + 1]) / d, -0.5, 0.5)) if d < -1e-9 else 0.0
    d = np.array([x + fino(r[y], x) - busca, y + fino(r[:, x], y) - busca])
    return c + d * escala, float(nota)


def _tentar(g: np.ndarray, ref: np.ndarray, c: np.ndarray, raio: int, esc: float, M: np.ndarray | None
            ) -> tuple[np.ndarray, float, float]:
    """(lugar, escala, nota) do assunto depois do movimento `M`, corrigido pelo pedaço de referência se for ele."""
    if M is not None:
        c = M[:, :2] @ c + M[:, 2]
        esc *= float(np.hypot(M[0, 0], M[1, 0]))
    novo, q = _confirmar(g, ref, c, raio, esc)
    return (novo if q >= NOTA else c), esc, q


def seguir(qs: np.ndarray, k0: int, x: float, y: float) -> tuple[np.ndarray, np.ndarray]:
    """(posições (n, 2) em fração do quadro, NaN depois que saiu dele; nota 0-1 de cada uma) a partir do clique
    (x, y) no quadro `k0`."""
    n, h, w = qs.shape
    tam = np.array([w, h], np.float64)
    pos, nota = np.full((n, 2), np.nan), np.zeros(n)
    c0 = np.array([x, y]) * tam
    pos[k0], nota[k0] = c0, 1.0
    raio = RAIOS[-1]
    for r in RAIOS:
        p = _textura(qs[k0], c0, r)
        if p is not None and len(p) >= 2 * POUCOS:
            raio = r
            break
    for passo in (1, -1):
        c, esc = c0.copy(), 1.0            # esc: quanto o assunto cresceu desde a referência
        ref = _pedaco(qs[k0], c0, raio)
        k = k0 + passo
        while 0 <= k < n:
            a, b = qs[k - passo], qs[k]
            M = _fluxo(a, b, _textura(a, c, int(raio * 1.3)))
            local = M is not None
            lugar, e, q = _tentar(b, ref, c, raio, esc, M)
            if q < NOTA_BOA:     # em volta dele pode ser água ou folha mexendo: o movimento do quadro inteiro serve mais?
                lugar2, e2, q2 = _tentar(b, ref, c, raio, esc, _fluxo(a, b, _textura(a, None, 0)))
                if not local or q2 > max(q, NOTA):
                    lugar, e, q = lugar2, e2, q2
            c, esc = lugar, e
            if not (-0.02 * w <= c[0] <= 1.02 * w and -0.02 * h <= c[1] <= 1.02 * h):
                break
            pos[k], nota[k] = c, q
            # a referência só muda quando a confirmação é boa e a escala já mudou bastante: trocar a cada quadro
            # somaria o erro de cada troca
            if q >= NOTA_BOA and abs(np.log(esc)) > 0.18:
                ref, esc = _pedaco(b, c, raio), 1.0
            k += passo
    return pos / tam, nota


def medir(pasta: Path, arquivo: str, inicio: float, fim: float, t: float, x: float, y: float
          ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(instantes, posições, notas) do assunto que está em (x, y) no instante `t` do take."""
    video = proxy.pronto(pasta, arquivo) or midia.caminho_take(pasta, arquivo)
    ts, qs = quadros(video, inicio, fim)
    pos, nota = seguir(qs, int(np.argmin(np.abs(ts - t))), x, y)
    return ts, pos, nota


def perdido(ts: np.ndarray, pos: np.ndarray, nota: np.ndarray) -> float | None:
    """O primeiro instante a partir do qual o assunto ficou incerto por 1 s ou mais (some, ou muda muito de aparência)
    dentro do quadro, ou None: a tela sugere conferir ali."""
    ruim = ~np.isnan(pos[:, 0]) & (nota < INCERTA)
    seguidos = 0
    for k, r in enumerate(ruim):
        seguidos = seguidos + 1 if r else 0
        if seguidos >= FPS:
            return round(float(ts[k - seguidos + 1]), 2)
    return None


# --------------------------------------------------------------------------- 2. o caminho do recorte

def _gauss(v: np.ndarray, sigma: float) -> np.ndarray:
    from scipy.ndimage import gaussian_filter1d
    return gaussian_filter1d(v, sigma, mode="nearest") if sigma > 0 and len(v) > 2 else v


def caminho(ts: np.ndarray, xs: np.ndarray, largura: float) -> list[list[float]]:
    """[[s do take, centro do recorte 0-1]] que acompanha o assunto em `xs`; onde ele saiu do quadro, o recorte
    segura o último lugar. `largura`: a do recorte, em fração do quadro."""
    ok = np.flatnonzero(~np.isnan(xs))
    if not len(ok):
        raise midia.ErroMidia("o assunto não aparece na cena")
    alvo = np.interp(np.arange(len(xs)), ok, xs[ok])
    meia = largura / 2
    sig = SUAVE_S * FPS
    liso = _gauss(alvo, sig)
    vel = _gauss(np.gradient(liso), sig) * FPS if len(liso) > 2 else np.zeros_like(liso)
    c = liso + ESPACO * largura * np.tanh(vel / ESPACO_VEL)
    # a suavização atrasa numa arrancada: puxa o que for preciso para não soltar e alisa de leve a emenda
    solto = SOLTO * meia
    for s in (sig / 3, sig / 6, 0):
        c = _gauss(np.clip(c, alvo - solto, alvo + solto), s)
    c = np.clip(c, min(meia, 0.5), max(1 - meia, 0.5))
    i = movimento.simplificar(ts, c, TOLERANCIA)
    return [[round(float(ts[k]), 3), round(float(c[k]), 5)] for k in i]


def das_marcas(marcas: list, largura: float) -> list[list[float]]:
    """O caminho que passa pelos pontos marcados à mão [[s do take, centro]], sem trancos entre eles."""
    meia = largura / 2
    m = sorted({round(float(t), 3): float(np.clip(x, min(meia, 0.5), max(1 - meia, 0.5))) for t, x in marcas}.items())
    if len(m) < 2:
        return [[t, round(x, 5)] for t, x in m]
    from scipy.interpolate import PchipInterpolator
    ts, xs = map(np.array, zip(*m))
    g = np.unique(np.concatenate([np.arange(ts[0], ts[-1], 1 / FPS), ts]))
    x = np.clip(PchipInterpolator(ts, xs)(g), min(meia, 0.5), max(1 - meia, 0.5))
    i = movimento.simplificar(g, x, TOLERANCIA)
    return [[round(float(g[k]), 3), round(float(x[k]), 5)] for k in i]
