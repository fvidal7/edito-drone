"""Mede quanto a linha do horizonte está torta num trecho do take, para o botão "medir" do storyboard.

O gimbal às vezes fica um pouco fora do nível sem que a telemetria mostre. A medida procura, em cinco quadros, a reta
quase horizontal que mais colunas da imagem apoiam (o degrau entre água e céu). Margem em perspectiva, encosta e fila
de telhados também dão retas, e não são horizonte: por isso ela só responde quando a reta atravessa o quadro inteiro,
os quadros concordam e o ângulo é pequeno. Nos outros casos, quem decide é o olho: o nível se ajusta à mão."""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from . import assunto, midia

QUADROS = 5
CONCORDAM = 4          # quantos deles precisam dar o mesmo ângulo
MAX_GRAUS = 1.2        # acima disso é margem ou encosta, não gimbal
APOIO = 0.25           # fração das colunas que a reta precisa ter...
APOIO_TERCO = 0.12     # ...e em cada terço da largura, para atravessar o quadro
ACORDO = 0.2           # graus entre os quadros
MIN_DEGRAU = 0.4       # níveis de cinza por pixel


def reta(g: np.ndarray) -> tuple[float, float] | None:
    """(graus, fração das colunas que apoiam) da reta quase horizontal mais marcada de um quadro em cinza. Graus
    positivos: o lado direito está mais baixo."""
    g = cv2.GaussianBlur(g, (0, 0), 1.0).astype(np.float32)
    h, w = g.shape
    d = cv2.blur(np.abs(np.gradient(g, axis=0)), (5, 1))
    xs = np.arange(2, w - 2, 2)
    col = d[:, xs].copy()
    pts = []
    for _ in range(4):     # os degraus mais fortes de cada coluna: o horizonte nem sempre é o primeiro
        y = col.argmax(0)
        v = col[y, np.arange(len(xs))]
        m = (v >= MIN_DEGRAU) & (y > 1) & (y < h - 2)
        # posição com fração de pixel: o topo da parábola pelos três vizinhos
        a, b, c = (d[np.clip(y + k, 0, h - 1), xs] for k in (-1, 0, 1))
        fr = np.clip(0.5 * (a - c) / np.minimum(a - 2 * b + c, -1e-6), -0.5, 0.5)
        pts.append(np.stack([xs, y + fr], 1)[m])
        for k in range(-4, 5):
            col[np.clip(y + k, 0, h - 1), np.arange(len(xs))] = 0
    P = np.concatenate(pts).astype(np.float64)
    if len(P) < 20:
        return None
    rng = np.random.default_rng(1)
    i, j = rng.integers(0, len(P), (2, 4000))
    dx = P[j, 0] - P[i, 0]
    bom = np.abs(dx) > w * 0.3
    a = (P[j, 1] - P[i, 1])[bom] / dx[bom]
    b = P[i, 1][bom] - a * P[i, 0][bom]
    perto = np.abs(a) < np.tan(np.radians(6))
    a, b = a[perto], b[perto]
    if not len(a):
        return None
    votos = [(np.abs(P[:, 1] - k * P[:, 0] - c) < 0.8).sum() for k, c in zip(a, b)]
    k, c = a[int(np.argmax(votos))], b[int(np.argmax(votos))]
    for _ in range(4):
        m = np.abs(P[:, 1] - k * P[:, 0] - c) < 0.8
        if m.sum() < 10:
            return None
        k, c = np.polyfit(P[m, 0], P[m, 1], 1)
    com = np.isin(xs, P[np.abs(P[:, 1] - k * P[:, 0] - c) < 0.8][:, 0])
    if min(t.mean() for t in np.array_split(com, 3)) < APOIO_TERCO:
        return None
    return float(np.degrees(np.arctan(k))), float(com.mean())


def medir(pasta: Path, arquivo: str, inicio: float, fim: float) -> float:
    """Graus que o horizonte está torto no trecho, ou ErroMidia se não houver uma linha confiável."""
    _, qs = assunto.quadros(midia.caminho_take(pasta, arquivo), inicio, fim)
    rs = [reta(qs[k]) for k in np.unique(np.linspace(0, len(qs) - 1, QUADROS).astype(int))]
    gs = np.array([r[0] for r in rs if r and r[1] >= APOIO])
    if len(gs) >= CONCORDAM:
        meio = float(np.median(gs))
        if (np.abs(gs - meio) <= ACORDO).sum() >= CONCORDAM and abs(meio) <= MAX_GRAUS:
            return round(meio, 1) + 0.0
    raise midia.ErroMidia("não achei uma linha do horizonte clara neste trecho: ajuste os graus à mão, pela prévia")
