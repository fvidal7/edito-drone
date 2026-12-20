"""Movimento dentro do quadro: o zoom lento dos planos parados, o recorte que anda com o assunto e o horizonte nivelado.

Nos três casos, cada quadro da saída mostra uma janela do take, e a janela muda um pouco de um quadro para o
outro. O crop do ffmpeg só anda de pixel em pixel (de dois em dois, por causa da cor), o que num movimento lento
aparece como tremor; o filtro perspective lê posições fracionárias. Ele roda depois do fps, quadro a quadro da
saída, então a câmera lenta e o speed ramp não mudam a velocidade do zoom. Plano sem movimento não passa por aqui.

A prévia ao vivo (web/previa.js, pvFonte) faz a mesma conta."""
from __future__ import annotations

import math

import numpy as np

from . import midia

ZOOM_MAX = 0.06        # aproximação máxima num plano
ZOOM_POR_S = 0.015     # ...e por segundo: num plano curto, menos zoom, para a velocidade ser a mesma
PARADO = 2.5           # %/s: até que movimento da imagem a cena ganha o zoom lento (1 em cada 4 planos dos seus vídeos)
RECUA = -0.3           # %/s de zoom da própria cena abaixo do qual ela está se afastando
FOLGA = 1.25           # tamanho em que a janela é recortada, sobre o da saída: o zoom não amplia pixel
GIRO_MAX = 5.0         # graus: nivelar mais do que isso custaria um pedaço grande da imagem
MODOS = ("auto", "aproximar", "afastar", "nao")
VERSAO = 1             # mude quando a conta daqui mudar: invalida os planos com movimento guardados no cache


# --------------------------------------------------------------------------- zoom lento

def quanto(dur: float) -> float:
    return round(min(ZOOM_MAX, ZOOM_POR_S * max(0.0, dur)), 4)


def parada(cena: dict) -> bool:
    v = (cena.get("metricas") or {}).get("velocidade_pct_s")
    return v is not None and float(v) < PARADO


def sentido(cena: dict) -> str:
    """Para o mesmo lado do movimento que a cena já tem: aproximar num recuo anularia o recuo."""
    return "afastar" if float((cena.get("metricas") or {}).get("zoom") or 0.0) < RECUA else "aproximar"


def zoom(cena: dict, dur: float, rampa: float = 1.0, modo: str | None = None, ligado: bool = True) -> list[float] | None:
    """[zoom no primeiro quadro, zoom no último] do plano, ou None. Sem `modo` escolhido por você, só as cenas quase
    paradas e sem speed ramp, se a opção estiver `ligado`."""
    if modo == "nao":
        return None
    if modo not in ("aproximar", "afastar"):
        if not ligado or rampa > 1 or not parada(cena):
            return None
        modo = sentido(cena)
    q = quanto(dur)
    return [1.0, round(1 + q, 4)] if modo == "aproximar" else [round(1 + q, 4), 1.0]


def dividir(z: list[float] | None, parte: float) -> tuple[list[float] | None, list[float] | None]:
    """O zoom de cada pedaço de um plano cortado na fração `parte`: a imagem continua de onde estava."""
    if not z:
        return None, None
    meio = round(z[0] + (z[1] - z[0]) * parte, 4)
    return [z[0], meio], [meio, z[1]]


# --------------------------------------------------------------------------- tempo

def instante(inicio: float, dur_fonte: float, rampa: float, fator: float, tau: np.ndarray) -> np.ndarray:
    """Segundo do take na tela `tau` s depois do começo do plano (o inverso de montagem._expr_rampa; na página,
    pvSrc)."""
    tau = np.maximum(np.asarray(tau, np.float64), 0.0)
    if rampa > 1:
        H, a = dur_fonte / 2, rampa - 1
        t_h = H / a * math.log(rampa)
        u = np.where(tau < t_h, H / a * (np.exp(np.minimum(tau, t_h) * a / H) - 1),
                     H + H / a * (rampa - rampa * np.exp(-(np.maximum(tau, t_h) - t_h) * a / H)))
        return inicio + np.minimum(u, dur_fonte)
    return inicio + np.minimum(tau * (fator or 1.0), dur_fonte)


def simplificar(t: np.ndarray, x: np.ndarray, tol: float) -> list[int]:
    """Índices que ficam (Ramer–Douglas–Peucker): o resto está a menos de `tol` da reta entre eles."""
    manter = {0, len(t) - 1}
    pilha = [(0, len(t) - 1)]
    while pilha:
        a, b = pilha.pop()
        if b - a < 2:
            continue
        reta = x[a] + (x[b] - x[a]) * (t[a + 1:b] - t[a]) / (t[b] - t[a])
        d = np.abs(x[a + 1:b] - reta)
        j = int(np.argmax(d))
        if d[j] > tol:
            m = a + 1 + j
            manter.add(m)
            pilha += [(a, m), (m, b)]
    return sorted(manter)


# --------------------------------------------------------------------------- filtro

def _par(v: float) -> int:
    return max(2, int(round(v / 2)) * 2)


def _expr(ns: np.ndarray, v: np.ndarray) -> str:
    """Expressão (retas por partes) do valor `v` nos quadros `ns`; N = quadro da saída, a partir de 0."""
    termos = [f"{v[0]:.4f}"]
    for a, b, va, vb in zip(ns[:-1], ns[1:], v[:-1], v[1:]):
        inc = (vb - va) / (b - a)
        if abs(inc) > 1e-7:
            termos.append(f"{inc:+.6f}*clip(on-{1 + a},0,{b - a})")   # o "on" do filtro começa em 1
    return "".join(termos)


def com_giro(z: list[float] | None, giro: float, w: int, h: int) -> list[float] | None:
    """O zoom `z` com o que falta para a janela girada não passar da borda (2,5% por grau num 9:16)."""
    if not giro:
        return z
    a = math.radians(abs(giro))
    k = math.cos(a) + max(w / h, h / w) * math.sin(a)
    return [v * k for v in z or (1.0, 1.0)]


def _perspectiva(largura: str, altura: str, cx: str, cy: str, giro: float = 0.0) -> str:
    """Janela largura x altura com o centro em (cx, cy), girada `giro` graus: o horizonte torto sai reto."""
    c, s = math.cos(math.radians(giro)), math.sin(math.radians(giro))
    cantos = []
    for i, (u, v) in enumerate(((-1, -1), (1, -1), (-1, 1), (1, 1))):
        x = f"({cx}){u * c / 2:+.8f}*({largura})" + (f"{-v * s / 2:+.8f}*({altura})" if s else "")
        y = f"({cy}){v * c / 2:+.8f}*({altura})" + (f"{u * s / 2:+.8f}*({largura})" if s else "")
        cantos.append(f"x{i}='{x}':y{i}='{y}'")
    return f"perspective={':'.join(cantos)}:interpolation=cubic:sense=source:eval=frame"


def _expr_zoom(z: list[float] | None, quadros: int) -> str:
    if not z:
        return "1"
    n = max(1, quadros - 1)
    return f"({z[0]:.5f}{(z[1] - z[0]) / n:+.8f}*min(on-1,{n}))"


def tamanho(info: midia.InfoVideo, w: int, h: int) -> tuple[int, int]:
    """Em que tamanho ler o plano com zoom: um pouco maior que a saída, até onde o take tem pixel para dar."""
    k = min(info.largura_exib / w, info.altura_exib / h)
    k = min(FOLGA, max(1.0, k))
    return _par(w * k), _par(h * k)


def filtro_zoom(z: list[float] | None, quadros: int, w: int, h: int, giro: float = 0.0) -> str:
    """Zoom no meio do quadro e horizonte nivelado, para depois do fps; a saída tem w x h."""
    e = _expr_zoom(com_giro(z, giro, w, h), quadros)
    return f"{_perspectiva(f'W/{e}', f'H/{e}', 'W/2', 'H/2', giro)},scale={w}:{h}:flags=lanczos,setsar=1"


def caminho(pontos: list, p, fps: float, largura: int) -> tuple[np.ndarray, np.ndarray] | None:
    """(quadros da saída, centro do recorte em px) do plano `p` (montagem.Plano), ou None se nele o recorte não
    anda."""
    if len(pontos or []) < 2:
        return None
    ns = np.arange(p.quadros)
    s = instante(p.inicio_fonte, p.dur_fonte, p.rampa, p.fator, ns / fps)
    ts, xs = zip(*pontos)
    x = np.interp(s, ts, xs) * largura
    if x.max() - x.min() < 1.0:
        return None
    i = simplificar(ns.astype(float), x, 0.05)
    return ns[i], x[i]


def filtro_caminho(cam: tuple[np.ndarray, np.ndarray], z: list[float] | None, quadros: int, W: int, H: int, w_rec: int,
                   w: int, h: int, giro: float = 0.0) -> tuple[str, str]:
    """(antes, depois do fps): primeiro um corte parado com tudo por onde o recorte passa; depois a janela anda
    dentro dele, com o zoom e o horizonte nivelado, e sai em w x h."""
    ns, x = cam
    x = np.clip(x, w_rec / 2, W - w_rec / 2)
    a = int(max(0, math.floor((x.min() - w_rec / 2 - 2) / 2) * 2))
    b = int(min(W, math.ceil((x.max() + w_rec / 2 + 2) / 2) * 2))
    e = _expr_zoom(com_giro(z, giro, w, h), quadros)
    anda = _perspectiva(f"{w_rec}/{e}", f"H/{e}", _expr(ns, x - a), "H/2", giro)
    return f"crop=w={b - a}:h={H}:x={a}:y=0", f"{anda},scale={w}:{h}:flags=lanczos,setsar=1"
