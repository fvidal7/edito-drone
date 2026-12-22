"""Ilusões: dois takes que dividem o mesmo céu, a virada de um mundo para o outro, a praia espelhada e o planetinha.

  ceu       dois mundos com o mesmo céu: um take normal e o outro de ponta-cabeça, juntos por um degradê no céu. Em pé
            (um em cima do outro) ou deitado (a tela inteira virada 90°, um chão de cada lado). Com a mesma cena nos
            dois, o mundo se dobra sobre ele mesmo
  virada    a passagem de um lugar para outro: a câmera sobe pelo céu do primeiro, gira 180° e desce no segundo
  espelho   metade do take e o reflexo dela, com o eixo onde você quiser: a areia com mar dos dois lados
  planeta   o take enrolado: o chão vira uma bola no meio, com o céu em volta

Aqui ficam as medidas do céu, as contas de onde cada take entra (`arranjo`) e a montagem quadro a quadro
(`compositor`), que servem para o render, a amostra parada e, traduzidas, para a prévia ao vivo (web/ilusoes.js).
Pôr, trocar e tirar do storyboard é em ilusoes_cenas.py; o post solto, em soltas.py.

O horizonte sai da telemetria (a inclinação da câmera diz em que altura do quadro ele cai) ou, sem ela, da imagem. A cor
dos dois céus é aproximada na emenda, e a correção vai sumindo até o chão de cada um. Medidas em fração da altura (0 = em
cima) do take já em pé."""
from __future__ import annotations

import functools
import math
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from . import midia

VERSAO = 1             # mude quando a montagem mudar: invalida os planos guardados no cache


@dataclass(frozen=True)
class Tipo:
    nome: str
    takes: int
    posicoes: tuple[str, ...]      # como chamar cada take, a começar pelo do plano


TIPOS = {
    "ceu": Tipo("mesmo céu", 2, ("de pé", "de ponta-cabeça")),
    "virada": Tipo("virada de mundo", 2, ("de onde sai", "aonde chega")),
    "espelho": Tipo("espelho", 1, ("o take",)),
    "planeta": Tipo("planetinha", 1, ("o take",)),
}
# (padrão, mínimo, máximo) do que se ajusta em cada uma
FAIXAS_DOS_AJUSTES = {
    "ceu": {"ceu": (0.36, 0.20, 0.60)},
    "virada": {},
    "espelho": {"eixo": (0.5, 0.05, 0.95)},
    "planeta": {"tamanho": (0.30, 0.18, 0.42)},
}
OPCOES = {
    "ceu": {"deitado": (None, False, True)},           # None: como o take do plano foi gravado
    "virada": {"ritmo": ("suave", "rapido")},
    "espelho": {"lado": ("dir", "esq")},
    "planeta": {},
}


def normalizar(dados: dict | None) -> dict:
    """Os ajustes de uma ilusão, com os padrões e dentro dos limites."""
    d = dict(dados or {})
    tipo = d.get("tipo")
    if tipo not in TIPOS:
        raise midia.ErroMidia(f"ilusão: use {', '.join(TIPOS)}")
    out = {"tipo": tipo}
    for k, (padrao, menor, maior) in FAIXAS_DOS_AJUSTES[tipo].items():
        try:
            v = float(d.get(k, padrao))
        except (TypeError, ValueError):
            v = padrao
        out[k] = round(min(maior, max(menor, v if math.isfinite(v) else padrao)), 4)
    for k, valores in OPCOES[tipo].items():
        out[k] = v if (v := d.get(k, valores[0])) in valores else valores[0]
    return out


# --------------------------------------------------------------------------- o céu de um take

MEIO_LADO = 0.697      # tangente de meio ângulo de visão no lado maior do quadro (câmera de 24 mm da DJI: 82° na diagonal)
MIN_CEU = 0.24         # céu livre, em fração da altura do quadro: com menos, os dois mundos quase se encostam
ESCURO = 0.68          # morro, árvore, prédio: mais escuro que isso, em relação ao céu da mesma coluna


def horizonte_da_camera(graus: float, proporcao: float) -> float:
    """Altura do horizonte no quadro com a câmera inclinada `graus` (0 = reta, negativo = para baixo). `proporcao`:
    largura / altura."""
    meia = MEIO_LADO if proporcao < 1 else MEIO_LADO / proporcao
    return 0.5 + math.tan(math.radians(max(-89.0, min(89.0, graus)))) / (2 * meia)


def horizonte_da_imagem(im: np.ndarray) -> float:
    """Sem telemetria: a linha que melhor separa o quadro em duas partes lisas e diferentes, com a de cima clara."""
    p = cv2.resize(im, (64, 96), interpolation=cv2.INTER_AREA)
    lab = cv2.cvtColor(p, cv2.COLOR_BGR2LAB).astype(np.float32)
    g = lab[..., 0]
    textura = cv2.blur(np.abs(np.gradient(cv2.resize(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY), (256, 384)).astype(np.float32), axis=1)),
                       (9, 9))[::4, ::4]
    x = np.concatenate([lab.reshape(96, -1), 3.0 * textura.reshape(96, -1)], 1)
    melhor, onde = -1e18, 0.5
    for y in range(14, 86):
        a, b = x[:y], x[y:]
        dentro = a.var(0).sum() * y + b.var(0).sum() * (96 - y)
        claro = g[:y].mean() - g[y:].mean() + 8 * (textura[y:].mean() - textura[:y].mean())
        v = -dentro + (0 if claro > 0 else -1e12)
        if v > melhor:
            melhor, onde = v, y / 96
    return float(onde)


def topo_do_terreno(im: np.ndarray, hz: float) -> float:
    """Até onde o que não é céu sobe acima do horizonte (morro, árvore, prédio). Igual a `hz` quando é tudo plano."""
    g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY).astype(np.float32)
    h = g.shape[0]
    y1 = min(h - 1, max(0, int(round(hz * h)) - 1))
    if y1 < 8:
        return max(0.0, hz)
    ceu = np.percentile(g[:max(6, int(y1 * 0.75))], 40, axis=0)
    escuro = cv2.blur(g[:y1], (3, 3)) < ESCURO * ceu
    # do horizonte para cima, coluna a coluna, enquanto continuar escuro (com folga para a névoa rente à linha)
    folga = max(2, int(0.02 * h))
    ate = np.zeros(g.shape[1], int)
    for y in range(y1 - 1, -1, -1):
        d = y1 - y
        sobe = escuro[y] & (d - ate <= folga)
        ate[sobe] = d
        if d - ate.max() > folga:
            break
    return float(max(0.0, hz - np.percentile(ate, 96) / h))


def _inclinacao(dir_triagem: Path, arquivo: str, ini: float, fim: float) -> float | None:
    """Graus da câmera no trecho, pela telemetria que a triagem guardou."""
    arq = dir_triagem / "cache" / f"{Path(arquivo).stem}.tel.npz"
    try:
        with np.load(arq) as d:
            t, g = d["t"], d["g_incl"]
    except (OSError, KeyError, ValueError):
        return None
    sel = (t >= ini - 0.2) & (t <= fim + 0.2) & np.isfinite(g)
    return float(np.median(g[sel])) if sel.any() else None


def quadros(pasta: Path, arquivo: str, ini: float, fim: float, maximo: int = 4) -> list[np.ndarray]:
    """Alguns quadros pequenos do trecho: as miniaturas que a triagem tirou de 1 em 1 s ou, sem elas, lidos do vídeo."""
    pasta_th = pasta / midia.PASTA_SAIDA / "triagem" / "cache" / Path(arquivo).stem
    arqs = sorted((f for f in pasta_th.glob("*.jpg") if f.stem.isdigit()), key=lambda f: int(f.stem)) if pasta_th.is_dir() else []
    dentro = [f for f in arqs if ini - 0.5 <= int(f.stem) <= fim + 0.5] or \
        sorted(arqs, key=lambda f: abs(int(f.stem) - (ini + fim) / 2))[:1]
    if dentro:
        ks = np.unique(np.linspace(0, len(dentro) - 1, min(maximo, len(dentro))).round().astype(int))
        ims = [im for k in ks if (im := midia.ler_imagem(dentro[k])) is not None]
        if ims:
            return ims
    from . import assunto

    ims = [cv2.cvtColor(q, cv2.COLOR_GRAY2BGR) if q.ndim == 2 else q
           for q in assunto.quadros(midia.caminho_take(pasta, arquivo), ini, fim)[1]]
    return [ims[k] for k in np.unique(np.linspace(0, len(ims) - 1, min(maximo, len(ims))).round().astype(int))]


def _girada(im: np.ndarray, g: int) -> np.ndarray:
    return im if not g else cv2.rotate(im, cv2.ROTATE_90_CLOCKWISE if g > 0 else cv2.ROTATE_90_COUNTERCLOCKWISE)


@functools.lru_cache(maxsize=1024)
def _medir(pasta: Path, arquivo: str, ini: float, fim: float, graus: float | None, marca_: float) -> dict:
    ims = quadros(pasta, arquivo, ini, fim)
    if not ims:
        raise midia.ErroMidia(f"não consegui ler {arquivo}")
    h, w = ims[0].shape[:2]
    tel = _inclinacao(pasta / midia.PASTA_SAIDA / "triagem", arquivo, ini, fim)
    tel = graus if tel is None else tel
    hz = horizonte_da_camera(tel, w / h) if tel is not None else float(np.median([horizonte_da_imagem(im) for im in ims]))
    hz = min(1.0, max(0.0, hz))
    topo = min(topo_do_terreno(im, hz) for im in ims)
    alto = max(2, int(topo * h * 0.92))
    faixa = np.concatenate([im[int(alto * 0.15):alto].reshape(-1, 3) for im in ims]) if topo > 0.03 else np.zeros((1, 3))
    lab = cv2.cvtColor(np.uint8([[np.median(faixa, 0)]]), cv2.COLOR_BGR2LAB)[0, 0].astype(float)
    return {"hz": round(hz, 4), "topo": round(topo, 4), "cor": [round(float(v), 1) for v in lab], "telemetria": tel is not None}


def medir(pasta: Path, arquivo: str, ini: float, fim: float, graus: float | None = None) -> dict:
    """O céu do trecho: {"hz": altura do horizonte, "topo": até onde o terreno sobe, "cor": Lab do céu}. `graus`: a
    inclinação da câmera anotada na cena, se a telemetria não estiver mais no cache."""
    try:
        marca_ = midia.caminho_take(pasta, arquivo).stat().st_mtime
    except OSError:
        marca_ = 0.0
    return _medir(pasta, arquivo, round(ini, 1), round(fim, 1), graus, marca_)


def medir_cena(pasta: Path, c: dict) -> dict:
    return medir(pasta, c["arquivo"], float(c["inicio"]), float(c["fim"]), (c.get("metricas") or {}).get("gimbal_graus"))


def tem_ceu(m: dict) -> bool:
    return m["topo"] >= MIN_CEU


def pode_ter_ceu(c: dict) -> bool:
    """Pela inclinação da câmera anotada na cena (sem abrir nada): False quando ela olha demais para baixo."""
    g = (c.get("metricas") or {}).get("gimbal_graus")
    return g is None or horizonte_da_camera(float(g), 9 / 16 if c.get("orientacao") == "vertical" else 16 / 9) >= MIN_CEU


def diferenca(a: dict, b: dict) -> float:
    """Quanto dois céus destoam (0 = iguais; acima de uns 35 a emenda já se nota). A cor pesa mais que a claridade, que
    a emenda corrige melhor."""
    (la, aa, ba), (lb, ab, bb) = a["cor"], b["cor"]
    return math.sqrt((0.45 * (la - lb)) ** 2 + (1.3 * (aa - ab)) ** 2 + (1.3 * (ba - bb)) ** 2)


# --------------------------------------------------------------------------- onde cada take entra

EMENDA_CEU = 0.30      # altura do degradê entre os dois céus, no máximo, em fração da tela
EMENDA_MIN = 0.06
DISTANCIA = 0.48       # na virada: do horizonte de um mundo ao do outro, em alturas de tela
CEU_MINIMO = 0.10      # quem escolhe as cenas barra as sem céu; se uma passar, a conta segue com isto e não quebra


def _emenda(lo: float, hi: float, chao_lo: float, chao_hi: float, maxima: float) -> tuple[float, float]:
    """O degradê dentro de [lo, hi] (onde os dois takes têm imagem), de preferência só no céu livre, entre `chao_lo` e
    `chao_hi`."""
    a, b = max(lo, chao_lo), min(hi, chao_hi)
    if b - a < EMENDA_MIN:
        m = min(max((a + b) / 2, lo + EMENDA_MIN / 2), hi - EMENDA_MIN / 2)
        return m - EMENDA_MIN / 2, m + EMENDA_MIN / 2
    m, r = (a + b) / 2, min(maxima, b - a) / 2
    return m - r, m + r


def _janela(asp: float, hz: float, W: int, H: int, onde: float, precisa: float) -> tuple[list[float], float]:
    """(pedaço [x, y, largura, altura] do take que ocupa a tela W x H com o horizonte na altura `onde` dela, altura do
    take em telas). O take cobre a largura, o chão abaixo e `precisa` (fração da tela) de céu acima do horizonte."""
    k = max(W / asp / H, (1 - onde) / max(1 - hz, 1e-3), precisa / hz)
    w, h = W / (asp * k * H), 1 / k
    return [0.5 - w / 2, hz - onde * h, w, h], k


def nivelada(m: dict, giro: float, w: int, h: int) -> dict:
    """As medidas do take depois de endireitar o horizonte, que amplia a imagem um pouco."""
    if not giro:
        return m
    from . import movimento

    z = movimento.com_giro(None, giro, w, h)[0]
    return {**m, "hz": 0.5 + (m["hz"] - 0.5) * z, "topo": 0.5 + (m["topo"] - 0.5) * z}


def arranjo(ilusao: dict, medidas: list[dict], aspectos: list[float], W: int, H: int, dur: float) -> dict:
    """Onde cada take entra na tela W x H. `medidas` (de `medir`) e `aspectos` (largura / altura) dos takes, a começar pelo
    do plano; `dur`: segundos na tela. Tudo o que muda a imagem está aqui: vai na assinatura do cache e para a página."""
    ilusao = {**normalizar(ilusao), **({"em": ilusao["em"]} if ilusao.get("em") is not None else {})}
    tipo = ilusao["tipo"]
    medidas = [{**m, "hz": max(CEU_MINIMO, m["hz"])} for m in medidas] if tipo != "espelho" else medidas
    if tipo == "ceu":
        return _arranjo_ceu(ilusao, medidas, aspectos, W, H)
    if tipo == "virada":
        return _arranjo_virada(ilusao, medidas, aspectos, W, H, dur)
    m, asp = medidas[0], aspectos[0]
    if tipo == "espelho":
        x, dir_ = ilusao["eixo"], ilusao["lado"] == "dir"
        sobra = max(0.02, 1 - x if dir_ else x)
        k = max(1.0, W / 2 / (sobra * asp * H))       # altura do take em telas
        w, h = W / 2 / (asp * k * H), 1 / k
        y = (m["hz"] if tem_ceu(m) else 0.5) * (1 - h)
        return {"tipo": tipo, "lado": ilusao["lado"], "janela": _r([min(x, 1 - w) if dir_ else max(0.0, x - w), y, w, h])}
    return {"tipo": tipo, "hz": m["hz"], "raio": round(ilusao["tamanho"] * min(W, H) / H, 4), "volta": VOLTA}


def _r(v, casas: int = 5) -> list[float]:
    return [round(float(x), casas) for x in v]


def deita(ilusao: dict, aspectos: list[float], W: int, H: int) -> bool:
    """A tela inteira vira 90°: o que você escolheu ou, no automático, quando o take do plano foi gravado na outra
    orientação (assim ele entra inteiro)."""
    if ilusao.get("deitado") is not None:
        return bool(ilusao["deitado"])
    return W != H and (aspectos[0] > 1) != (W > H)


def _arranjo_ceu(il: dict, ms: list[dict], asps: list[float], W: int, H: int) -> dict:
    deitado = deita(il, asps, W, H)
    if deitado:
        W, H = H, W
    ceu, chao = il["ceu"], (1 - il["ceu"]) / 2
    cada, sobe, tem = [], [], []
    for m, asp in zip(ms, asps):         # os dois de pé: o segundo é virado na hora de montar
        j, k = _janela(asp, m["hz"], W, H, 1 - chao, ceu / 2 + EMENDA_MIN)
        cada.append(_r(j))
        sobe.append((m["hz"] - m["topo"]) * k)        # morro acima do horizonte, em telas
        tem.append(m["hz"] * k)                       # céu que o take tem acima do horizonte
    a, b = 1 - chao, chao                             # horizontes: o de pé e o de ponta-cabeça
    lo, hi = max(a - tem[0], 0), min(b + tem[1], 1)
    y0, y1 = _emenda(lo, hi, b + sobe[1], a - sobe[0], EMENDA_CEU)
    return {"tipo": "ceu", "deitado": deitado, "janelas": cada, "emenda": _r((y0, y1))}


# ritmo da virada: quanto a câmera demora para embalar e para pousar (s). A velocidade sobe e desce sem tranco
RITMOS = {"suave": (0.42, 0.58), "rapido": (0.24, 0.36)}
GIRO_JUNTO = 0.85      # o giro acontece mais perto do meio que a subida: o horizonte chega quase reto e pousa
PONTAS = 2.4           # quantas vezes o embalo cabe até a ponta do plano (senão ele encurta)


def _arranjo_virada(il: dict, ms: list[dict], asps: list[float], W: int, H: int, dur: float) -> dict:
    # cada take entra no recorte de sempre: o que aparece da altura dele (um 9:16 no 4:5 perde em cima e embaixo)
    ks = [min(1.0, asp * H / W) for asp in asps]
    hz = [max(CEU_MINIMO, (m["hz"] - (1 - k) / 2) / k) for m, k in zip(ms, ks)]
    sobe = [(m["hz"] - m["topo"]) / k for m, k in zip(ms, ks)]
    d = max(DISTANCIA, sobe[0] + sobe[1] + 0.12)
    d = min(d, hz[0] + hz[1] - EMENDA_MIN)
    # o meio do céu é o zero; o mundo de onde sai fica embaixo (horizonte em +d/2) e o de chegada, em cima e virado
    lo, hi = d / 2 - hz[0], -d / 2 + hz[1]
    v0, v1 = _emenda(lo, hi, -d / 2 + sobe[1], d / 2 - sobe[0], 0.42)
    em = min(max(float(il["em"]), 0.2 * dur), 0.8 * dur) if il.get("em") is not None else dur * 0.48
    entra, sai = RITMOS[il["ritmo"]]
    return {"tipo": "virada", "hz": _r(hz), "d": round(d, 5), "emenda": _r((v0, v1)), "em": round(em, 4), "dur": round(dur, 4),
            "w": _r((min(entra, em / PONTAS), min(sai, (dur - em) / PONTAS)))}


ANTES, DEPOIS = 1.1, 0.9   # s: o take que chega toca desde esse tanto antes da passagem; o que sai, até esse tanto depois


def na_tela(em: float, dur: float) -> tuple[float, float]:
    """Numa virada com a passagem em `em`: (até quando o take que sai aparece, desde quando o que chega aparece)."""
    return min(dur, em + DEPOIS), max(0.0, em - ANTES)


# --------------------------------------------------------------------------- a câmera da virada

def _sobe(x: float, w1: float, w2: float) -> float:
    """0 → 1 com a velocidade em sino (sech²): embala em `w1`, pousa em `w2`, e o pico é em x = 0."""
    w = w1 if x < 0 else w2
    return (w1 + w * math.tanh(x / w)) / (w1 + w2)


def passo(a: dict, t: float, junto: float = 1.0) -> float:
    """Quanto da virada já foi (0 a 1) em `t` s; nas pontas do plano é 0 e 1 em ponto. `junto` < 1: mais perto do pico."""
    w1, w2 = a["w"][0] * junto, a["w"][1] * junto
    p0, p1 = _sobe(-a["em"], w1, w2), _sobe(a["dur"] - a["em"], w1, w2)
    return min(1.0, max(0.0, (_sobe(t - a["em"], w1, w2) - p0) / (p1 - p0)))


def instante(a: dict, p: float) -> float:
    """Em que segundo a virada chega em `p` (0 a 1)."""
    lo, hi = 0.0, a["dur"]
    for _ in range(30):
        t = (lo + hi) / 2
        lo, hi = (t, hi) if passo(a, t) < p else (lo, t)
    return (lo + hi) / 2


ZOOM_GIRO = 0.20       # quanto a imagem se aproxima no meio do giro para o canto não faltar; o resto é espelhado, no céu


def camera(a: dict, t: float, asp: float) -> tuple[float, float, float]:
    """(altura do centro da câmera na tela alta, ângulo, zoom) da virada no instante `t`. Alturas em telas; `asp` =
    largura / altura da saída."""
    p, q = passo(a, t), passo(a, t, GIRO_JUNTO)
    de, para = a["d"] / 2 + 0.5 - a["hz"][0], -a["d"] / 2 - 0.5 + a["hz"][1]
    th = math.pi * q
    cobre = max(abs(math.cos(th)) + abs(math.sin(th)) / asp, 1.0) if asp < 1 else abs(math.cos(th)) + abs(math.sin(th)) / asp
    return de + (para - de) * p, th, 1 + (max(1.0, cobre) - 1) * ZOOM_GIRO


# --------------------------------------------------------------------------- montagem quadro a quadro

GANHO_MAX = 0.55       # ln do maior ajuste de cor na emenda (1,7x)
LONGE = 0.25           # quanto da correção sobra no chão de cada mundo
OBTURADOR = 0.62       # parte do quadro em que a câmera "fica aberta": o borrão do movimento na virada
PASSO_BORRAO = 8.0     # px entre uma amostra do borrão e a seguinte
PARADA = 0.0004        # antes disso (e no fim) a câmera andou menos de 1 px: o take limpo
VOLTA = 5.0            # graus por segundo do planetinha


def suave(a: float, b: float, x):
    t = np.clip((np.asarray(x, np.float32) - a) / max(b - a, 1e-6), 0, 1)
    return t * t * (3 - 2 * t)


FITA = 64              # linhas por vez: cabe no cache do processador e não estoura a memória em 4K


@functools.lru_cache(maxsize=4)
def _ruido(w: int) -> np.ndarray:
    """Um grão de menos de um nível: sem ele, o degradê do céu em 8 bits vira faixas."""
    r = np.random.default_rng(7).random((FITA, w + 97, 1), np.float32)
    return np.repeat(r, 3, 2)


def _u8(f: np.ndarray, out: np.ndarray, n: int = 0) -> None:
    """Uma tira de números quebrados para 8 bits."""
    d = n * 53 % 97
    cv2.add(f, _ruido(f.shape[1])[:f.shape[0], d:d + f.shape[1]], dst=f)
    np.clip(f, 0, 255, out=f)
    out[:] = f.astype(np.uint8)


def _para_u8(f: np.ndarray, n: int = 0) -> np.ndarray:
    out = np.empty(f.shape, np.uint8)
    for y in range(0, f.shape[0], FITA):
        _u8(f[y:y + FITA], out[y:y + FITA], n + y)
    return out


def ladrilho(im: np.ndarray, janela: list[float], w: int, h: int) -> np.ndarray:
    """O pedaço `janela` do quadro em w x h (fora do quadro, repete a borda)."""
    ih, iw = im.shape[:2]
    x, y, jw, jh = janela
    if jw * iw > w * 1.5:      # muito menor: reduz com média antes, para não serrilhar
        k = w / (jw * iw)
        im = cv2.resize(im, (max(1, round(iw * k)), max(1, round(ih * k))), interpolation=cv2.INTER_AREA)
        ih, iw = im.shape[:2]
    m = np.float32([[jw * iw / w, 0, x * iw], [0, jh * ih / h, y * ih]])
    return cv2.warpAffine(im, m, (w, h), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE)


@dataclass(frozen=True)
class Leitura:
    """O que o compositor quer receber de um take: o pedaço `janela` dele em w x h, só as linhas de `de` a `ate`. Sem
    janela, o take no recorte de sempre."""
    w: int
    h: int
    janela: tuple[float, ...] | None = None
    de: int = 0
    ate: int = 0

    @property
    def linhas(self) -> tuple[int, int]:
        return self.de, self.ate or self.h

    def de_quadro(self, im: np.ndarray, asp: float) -> np.ndarray:
        """O pedaço, tirado de um quadro inteiro (as miniaturas)."""
        j = self.janela
        if j is None:
            ih, iw = im.shape[:2]
            jw, jh = min(1.0, ih * asp / iw), min(1.0, iw / asp / ih)
            j = (0.5 - jw / 2, 0.5 - jh / 2, jw, jh)
        a, b = self.linhas
        return ladrilho(im, list(j), self.w, self.h)[a:b]


def _ganhos(fa: np.ndarray, fb: np.ndarray) -> np.ndarray:
    """ln dos ganhos B, G, R que levam a cor da emenda dos dois à mesma, no meio do caminho."""
    ma, mb = (f[::4, ::4].reshape(-1, 3).mean(0) + 1.0 for f in (fa, fb))
    g = np.clip(0.5 * np.log(mb / ma), -GANHO_MAX / 2, GANHO_MAX / 2)
    return np.stack([g, -g]).astype(np.float32)


def _peso(dist: np.ndarray) -> np.ndarray:
    """Quanto da correção vale a uma distância da emenda (0 = nela, 1 = na ponta da tela)."""
    return (LONGE + (1 - LONGE) * (1 - suave(0, 1, dist)))[:, None, None]


def _juntar(cima: np.ndarray, baixo: np.ndarray, dc: int, emenda: tuple[int, int], pesos: tuple, ganhos: np.ndarray,
            linhas: tuple[int, int], n: int) -> np.ndarray:
    """As `linhas` da tela com um mundo em cima do outro. `cima` começa na linha 0; `baixo`, na `dc`."""
    y0, y1 = emenda
    a, b = linhas
    m = suave(y0, y1, np.arange(a, b, dtype=np.float32))[:, None, None]
    out = np.empty((b - a, cima.shape[1], 3), np.uint8)
    pc, pb = (np.exp(g * p[a:b]).astype(np.float32) for g, p in zip(ganhos, pesos))
    pc, pb = pc * (1 - m), pb * m
    for y in range(a, b, FITA):
        z = min(b, y + FITA)
        f = np.zeros((z - y, out.shape[1], 3), np.float32)
        if y < (zc := min(z, y1, cima.shape[0])):
            f[:zc - y] = cima[y:zc] * pc[y - a:zc - a]
        if z > (yb := max(y, y0, dc)):
            f[yb - y:] += baixo[yb - dc:z - dc] * pb[yb - a:z - a]
        _u8(f, out[y - a:z - a], n + y)
    return out


class _Ceu:
    def __init__(self, a: dict, W: int, H: int):
        self.deitado = a["deitado"]
        self.w, self.h = (H, W) if self.deitado else (W, H)
        self.y0, self.y1 = (int(round(v * self.h)) for v in a["emenda"])
        y = np.arange(self.h, dtype=np.float32)
        meio = (self.y0 + self.y1) / 2
        self.pesos = _peso((meio - y) / meio), _peso((y - meio) / (self.h - meio))
        self.leituras = [Leitura(self.w, self.h, tuple(a["janelas"][0]), self.y0),
                         Leitura(self.w, self.h, tuple(a["janelas"][1]), self.h - self.y1)]

    def __call__(self, ts: list[np.ndarray], n: int, t: float) -> np.ndarray:
        baixo, cima, y0, y1 = ts[0], ts[1][::-1, ::-1], self.y0, self.y1
        im = _juntar(cima, baixo, y0, (y0, y1), self.pesos, _ganhos(cima[y0:y1], baixo[:y1 - y0]), (0, self.h), n)
        return cv2.rotate(im, cv2.ROTATE_90_COUNTERCLOCKWISE) if self.deitado else im


class _Virada:
    def __init__(self, a: dict, W: int, H: int, fps: float = 30.0):
        self.a, self.w, self.h, self.fps = a, W, H, fps
        d, (ha, hb) = a["d"], a["hz"]
        self.topo = -d / 2 - (1 - hb)                                 # a altura do alto da tela comprida
        self.alt = int(round((d / 2 + (1 - ha) - self.topo) * H))
        self.ya = self.alt - H                                        # onde começa o mundo de saída (o de chegada: 0)
        self.y0, self.y1 = (int(round((v - self.topo) * H)) for v in a["emenda"])
        y = np.arange(self.alt, dtype=np.float32)
        meio = (self.y0 + self.y1) / 2
        self.pesos = _peso((meio - y) / (0.75 * H)), _peso((y - meio) / (0.75 * H))
        self.leituras = [Leitura(W, H), Leitura(W, H)]

    def matriz(self, t: float) -> np.ndarray:
        """Da saída para a tela comprida."""
        cy, th, z = camera(self.a, t, self.w / self.h)
        r = np.array([[math.cos(th), -math.sin(th)], [math.sin(th), math.cos(th)]]) / z
        c = np.array([self.w / 2, (cy - self.topo) * self.h])
        return np.concatenate([r, (c - r @ np.array([self.w / 2, self.h / 2]))[:, None]], 1)

    @property
    def _cantos(self) -> np.ndarray:
        return np.array([[0, 0, 1], [self.w, 0, 1], [0, self.h, 1], [self.w, self.h, 1]], float).T

    def emenda(self, p: float) -> tuple[int, int]:
        """O degradê com a virada em `p`: nas pontas ele está fora da vista, na borda do take que enche a tela, e desliza
        até o lugar dele. Assim o outro mundo entra com a câmera, sem aparecer de repente."""
        borda = self.ya if p < 0.5 else self.h
        s = 1 - (1 - min(1.0, min(p, 1 - p) / 0.35)) ** 2
        y0, y1 = (int(round(borda + (v - borda) * s)) for v in (self.y0, self.y1))
        return y0, max(y1, y0 + 1)

    def anda(self, ms: list[np.ndarray], z: float) -> float:
        """Quantos px da saída o canto da imagem anda entre duas matrizes."""
        return float(np.hypot(*(ms[1] @ self._cantos - ms[0] @ self._cantos)).max()) * z

    def __call__(self, ts: list[np.ndarray], n: int, t: float) -> np.ndarray:
        p = passo(self.a, t)
        if p < PARADA or p > 1 - PARADA:
            return ts[0] if p < 0.5 else ts[1]
        dt = OBTURADOR / self.fps
        q = min(32, int(self.anda([self.matriz(t - dt / 2), self.matriz(t + dt / 2)], camera(self.a, t, self.w / self.h)[2])
                        / (PASSO_BORRAO * self.w / 1080)) + 1)
        ms = [self.matriz(t + dt * ((k + 0.5) / q - 0.5)) for k in range(q)]
        # só as linhas que a câmera vê neste quadro
        ys = [(m @ self._cantos)[1] for m in (ms[0], ms[-1])]
        a, b = max(0, int(min(map(min, ys))) - 3), min(self.alt, int(max(map(max, ys))) + 4)
        sai, cima = ts[0], ts[1][::-1, ::-1]
        g = _ganhos(cima[self.y0:self.y1], sai[self.y0 - self.ya:self.y1 - self.ya])
        tela = _juntar(cima, sai, self.ya, self.emenda(p), self.pesos, g * float(suave(0, 0.3, p) * (1 - suave(0.7, 1, p))),
                       (a, b), 0)
        soma = np.zeros((self.h, self.w, 3), np.float32) if q > 1 else None
        for m in ms:
            m[1, 2] -= a
            im = cv2.warpAffine(tela, m, (self.w, self.h), borderMode=cv2.BORDER_REFLECT_101,
                                flags=(cv2.INTER_LINEAR if q > 3 else cv2.INTER_CUBIC) | cv2.WARP_INVERSE_MAP)
            if soma is None:
                return im
            cv2.accumulate(im, soma)
        soma /= q
        return _para_u8(soma, n)


class _Espelho:
    def __init__(self, a: dict, W: int, H: int):
        self.dir = a["lado"] == "dir"
        self.leituras = [Leitura(W // 2, H, tuple(a["janela"]))]

    def __call__(self, ts: list[np.ndarray], n: int, t: float) -> np.ndarray:
        m = ts[0]
        return np.concatenate([m[:, ::-1], m] if self.dir else [m, m[:, ::-1]], 1)


def raios(r: np.ndarray, raio: float, borda: float, hz: float) -> np.ndarray:
    """Altura do take (0 a 1) mostrada à distância `r` do centro do planetinha de raio `raio`; o canto da tela é `borda`."""
    chao = 1 - (1 - hz) * np.clip(r / raio, 0, 1) ** 0.8
    ceu = hz * (1 - np.clip((r - raio) / (borda - raio), 0, 1) ** 0.85)
    return np.where(r < raio, chao, ceu)


class _Planeta:
    NIVEIS = 4             # no miolo da bola o take inteiro cabe em poucos pixels: ali ele é lido de cópias menores

    def __init__(self, a: dict, W: int, H: int):
        self.a = a
        self.tw, self.th = (W, H) if W < H else (H * 9 // 16 // 2 * 2, H)
        x, y = np.meshgrid(np.arange(W, dtype=np.float32) - (W - 1) / 2, np.arange(H, dtype=np.float32) - (H - 1) / 2)
        r = np.hypot(x, y)
        self.ang = np.arctan2(x, -y) + np.float32(4 * np.pi)
        self.v = raios(r, a["raio"] * H, math.hypot(W, H) / 2, a["hz"]).astype(np.float32)
        m = min(int(self.tw / np.pi) + 2, W // 2, H // 2)
        self.miolo = (slice(H // 2 - m, H // 2 + m), slice(W // 2 - m, W // 2 + m))
        nivel = np.clip(np.log2(self.tw / (np.pi * np.maximum(r[self.miolo], 1.0))), 0, self.NIVEIS - 1)
        self.pesos = [np.clip(1 - np.abs(nivel - k), 0, 1)[..., None].astype(np.float32) for k in range(self.NIVEIS)]
        self.leituras = [Leitura(self.tw, self.th, (0.0, 0.0, 1.0, 1.0))]

    def __call__(self, ts: list[np.ndarray], n: int, t: float) -> np.ndarray:
        # ida e volta em torno da bola (o lado de lá é o espelho): fecha sem emenda
        gira = np.float32(math.radians(self.a["volta"] * t))
        u = np.abs(np.mod(self.ang + gira, np.float32(2 * np.pi)) / np.float32(np.pi) - 1)

        def ler(im, *onde):
            ih, iw = im.shape[:2]
            return cv2.remap(im, u[onde] * iw - 0.5, self.v[onde] * ih - 0.5, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)

        im = ts[0]
        out = ler(im)
        soma = out[self.miolo] * self.pesos[0]
        for p in self.pesos[1:]:
            im = cv2.resize(im, (max(2, im.shape[1] // 2), max(2, im.shape[0] // 2)), interpolation=cv2.INTER_AREA)
            soma += ler(im, *self.miolo) * p
        out[self.miolo] = _para_u8(soma, n)
        return out


def compositor(a: dict, W: int, H: int, fps: float = 30.0):
    """O que junta os takes do arranjo `a` numa tela W x H: `.leituras` diz o que ele quer de cada um, e chamado com
    (quadros, número do quadro, segundo) devolve a imagem (BGR 8 bits)."""
    if a["tipo"] == "virada":
        return _Virada(a, W, H, fps)
    return {"ceu": _Ceu, "espelho": _Espelho, "planeta": _Planeta}[a["tipo"]](a, W, H)


def amostra(a: dict, ims: list[np.ndarray], W: int, H: int, t: float = 0.0) -> np.ndarray:
    """A ilusão num quadro só, a partir de um quadro inteiro de cada take."""
    c = compositor(a, W, H)
    return c([lt.de_quadro(im, W / H) for lt, im in zip(c.leituras, ims)], 0, t)


# --------------------------------------------------------------------------- do take ao arquivo

@dataclass(frozen=True)
class Fonte:
    """Um take a caminho do compositor: os args e filtros do ffmpeg que o deixam no tamanho pedido e já com a cor."""
    args: list[str]
    filtros: str
    w: int
    h: int
    quadros: int           # quantos ele tem para dar; depois, fica parado no último
    atraso: int = 0        # até este quadro da saída, fica parado no primeiro


class Acabou(Exception):
    """Um take deu menos quadros do que o plano pede."""

    def __init__(self, qual: int, leu: int):
        super().__init__(f"o take {qual} acabou no quadro {leu}")
        self.qual, self.leu = qual, leu


SEM_MEMORIA = b"Cannot allocate memory"        # como o ffmpeg diz
UMA_POR_VEZ = threading.Lock()                 # cada uma abre dois takes em 4K e um encoder: duas juntas estouram 8 GB


def _ler(proc: subprocess.Popen, f: Fonte) -> np.ndarray | None:
    n = f.w * f.h * 3
    b = proc.stdout.read(n)
    return np.frombuffer(b, np.uint8).reshape(f.h, f.w, 3) if len(b) == n else None


def gravar(fontes: list[Fonte], comp, W: int, H: int, fps: tuple[int, int], quadros: int, filtros: str,
           saida: list[str], avisa=None) -> tuple[int, bytes]:
    """Lê os takes, monta quadro a quadro e codifica. `filtros`: do quadro montado (RGB) ao que o encoder quer; `saida`: os
    args dele, com o destino. Devolve (código do ffmpeg, o que ele disse). Ler e gravar vão em paralelo com a montagem;
    `avisa` recebe a parte já feita (0 a 1)."""
    fps_v = fps[0] / fps[1]
    procs: list[subprocess.Popen] = []
    with tempfile.TemporaryFile() as err, ThreadPoolExecutor(len(fontes) + 1) as ex:
        def dito() -> bytes:
            err.seek(0)
            return err.read()
        try:
            for f in fontes:
                procs.append(subprocess.Popen(
                    ["ffmpeg", "-v", "error", "-nostdin", *f.args, "-vf", f.filtros, "-frames:v", str(f.quadros), "-an", "-sn",
                     "-dn", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], stdout=subprocess.PIPE, stderr=err))
            enc = subprocess.Popen(
                ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r",
                 f"{fps[0]}/{fps[1]}", "-i", "-", "-vf", filtros, "-frames:v", str(quadros), "-an", *saida],
                stdin=subprocess.PIPE, stderr=err)
            procs.append(enc)
            prox = [ex.submit(_ler, p, f) for p, f in zip(procs, fontes)]
            agora: list[np.ndarray | None] = [None] * len(fontes)
            lidos, gravando = [0] * len(fontes), None
            for n in range(quadros):
                for k, f in enumerate(fontes):
                    if agora[k] is not None and (n <= f.atraso or lidos[k] >= f.quadros):
                        continue
                    im = prox[k].result()
                    if im is None:
                        if procs[k].wait() != 0:
                            return procs[k].returncode, dito()
                        raise Acabou(k, lidos[k])
                    agora[k], lidos[k] = im, lidos[k] + 1
                    if lidos[k] < f.quadros:
                        prox[k] = ex.submit(_ler, procs[k], f)
                im = np.ascontiguousarray(comp(agora, n, n / fps_v))
                if gravando:
                    gravando.result()
                gravando = ex.submit(enc.stdin.write, im.data)
                if avisa and n % 10 == 9:
                    avisa((n + 1) / quadros)
            gravando.result()
            enc.stdin.close()
            return enc.wait(), dito()
        except MemoryError:
            return 1, SEM_MEMORIA
        except cv2.error as e:
            if e.code != cv2.Error.StsNoMem:
                raise
            return 1, SEM_MEMORIA
        except OSError:        # o encoder caiu no meio: o motivo está no que ele disse
            return procs[-1].wait() or 1, dito()
        finally:
            for p in procs:
                if p.poll() is None:
                    p.kill()
                p.wait()
                for cano in (p.stdin, p.stdout):
                    try:
                        if cano:
                            cano.close()
                    except OSError:
                        pass
