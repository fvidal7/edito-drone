"""Etapa 1 — triagem de um voo.

Para cada vídeo: decodifica uma versão reduzida (480 px), mede por frame brilho, contraste,
nitidez (variância do Laplaciano), movimento global (correlação de fase) e cor; detecta cortes
de cena com PySceneDetect; corta o início/fim de cada arquivo onde há tranco ou o drone ainda está
parado antes de mover (análise do movimento, não tempo fixo); descarta trechos tremidos, borrados,
rápidos demais, com solavanco ou escuros; dá nota aos trechos bons (inclui quão constante é o
movimento), guarda uma curva de qualidade por cena e gera JSON editável + contact sheet.
"""
from __future__ import annotations

import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from scenedetect import ContentDetector, FrameTimecode

from . import midia

VERSAO_ANALISE = 1
LADO_ANALISE = 480          # px do lado maior dos frames analisados
FPS_ALVO = 15.0             # frames/s efetivamente analisados
INTERVALO_MINIATURA = 1.0   # s entre miniaturas guardadas em cache


@dataclass
class Parametros:
    corte_inicio: float = 0.5      # s descartados sempre no início de cada arquivo (mínimo)
    corte_fim: float = 0.5         # s descartados sempre no fim (mínimo)
    corte_auto: bool = True        # além do mínimo, corta arranque/parada detectados pelo movimento
    busca_corte: float = 6.0       # até quantos s de cada ponta o corte automático pode tirar
    acel_max: float = 40.0         # solavanco: aceleração do movimento em % do quadro/s²
    dur_min: float = 2.0           # duração mínima de um trecho aproveitável
    limiar_cena: float = 27.0      # ContentDetector do PySceneDetect
    brilho_min: float = 40.0       # luma média 0-255 abaixo disso = escuro
    brilho_max: float = 235.0      # acima disso = estourado
    tremor_max: float = 0.30       # RMS do tremor, em % do lado maior do quadro
    velocidade_max: float = 70.0   # movimento global em % do quadro por segundo
    nitidez_min_rel: float = 0.35  # nitidez relativa (vs p90 do arquivo) p/ considerar borrado
    folga: float = 0.2             # s de margem em volta de cada trecho ruim


# --------------------------------------------------------------------------- análise (cara, em cache)

def _colorido(bgr: np.ndarray) -> float:
    """Métrica de 'colorfulness' de Hasler & Süsstrunk."""
    b, g, r = [c.astype(np.float32) for c in cv2.split(bgr[::2, ::2])]
    rg = r - g
    yb = 0.5 * (r + g) - b
    return float(np.hypot(rg.std(), yb.std()) + 0.3 * np.hypot(rg.mean(), yb.mean()))


def _chave_cache(info: midia.InfoVideo) -> dict:
    st = info.caminho.stat()
    return {"versao": VERSAO_ANALISE, "tamanho": st.st_size, "mtime": int(st.st_mtime),
            "lado": LADO_ANALISE, "fps_alvo": FPS_ALVO}


def ler_cache(info: midia.InfoVideo, dir_cache: Path, limiar_cena: float, validar: bool = True) -> dict | None:
    """Medições guardadas de um arquivo, ou None se não houver (ou se o arquivo mudou, com `validar`).
    Não decodifica nada: é o que permite reavaliar um voo inteiro em segundos (laboratório, testes)."""
    arq_npz = dir_cache / f"{info.caminho.stem}.npz"
    arq_meta = dir_cache / f"{info.caminho.stem}.json"
    if not (arq_npz.exists() and arq_meta.exists()):
        return None
    try:
        meta = json.loads(arq_meta.read_text(encoding="utf-8"))
        if validar and meta.get("chave") != {**_chave_cache(info), "limiar_cena": limiar_cena}:
            return None
        dados = dict(np.load(arq_npz))
        dados["cortes"] = meta["cortes"]
        dados["fps_analise"] = meta["fps_analise"]
        dados["do_cache"] = True
        return dados
    except Exception:  # noqa: BLE001 — cache ilegível = sem cache
        return None


def analisar(info: midia.InfoVideo, dir_cache: Path, metodo: str, limiar_cena: float) -> dict:
    """Mede tudo por frame (≈15 fps) e guarda em cache. Retorna dict de arrays."""
    arq_npz = dir_cache / f"{info.caminho.stem}.npz"
    arq_meta = dir_cache / f"{info.caminho.stem}.json"
    dir_thumbs = dir_cache / info.caminho.stem
    chave = {**_chave_cache(info), "limiar_cena": limiar_cena}
    dados = ler_cache(info, dir_cache, limiar_cena)
    if dados is not None:
        return dados

    dir_thumbs.mkdir(parents=True, exist_ok=True)
    passo = max(1, round(info.fps / FPS_ALVO))
    fps_an = info.fps / passo
    passo_thumb = max(1, round(INTERVALO_MINIATURA * fps_an))

    det = ContentDetector(threshold=limiar_cena, min_scene_len=max(2, int(round(fps_an))))
    t, luma, contraste, nitidez, dx, dy, resp, cor = ([] for _ in range(8))
    cortes: list[float] = []
    anterior = None
    janela = None
    j = 0
    for i, bgr in midia.ler_frames(info, LADO_ANALISE, metodo):
        if i % passo:
            continue
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        g32 = gray.astype(np.float32)
        if janela is None:
            janela = cv2.createHanningWindow(g32.shape[::-1], cv2.CV_32F)
        if anterior is None:
            (mx, my), rsp = (0.0, 0.0), 1.0
        else:
            (mx, my), rsp = cv2.phaseCorrelate(anterior, g32, janela)
        anterior = g32

        t.append(i / info.fps)
        luma.append(float(gray.mean()))
        contraste.append(float(gray.std()))
        nitidez.append(float(cv2.Laplacian(gray, cv2.CV_32F).var()))
        dx.append(mx)
        dy.append(my)
        resp.append(rsp)
        cor.append(_colorido(bgr))

        for c in det.process_frame(FrameTimecode(j, fps_an), bgr):
            cortes.append(c.get_seconds())
        if j % passo_thumb == 0:
            cv2.imwrite(str(dir_thumbs / f"{int(round(i / info.fps)):04d}.jpg"), bgr,
                        [cv2.IMWRITE_JPEG_QUALITY, 88])
        j += 1
    if j:
        for c in det.post_process(FrameTimecode(j - 1, fps_an)):
            cortes.append(c.get_seconds())

    dados = {k: np.asarray(v, np.float32) for k, v in dict(
        t=t, luma=luma, contraste=contraste, nitidez=nitidez, dx=dx, dy=dy, resp=resp, cor=cor).items()}
    np.savez_compressed(arq_npz, **dados)
    arq_meta.write_text(json.dumps({"chave": chave, "cortes": cortes, "fps_analise": fps_an}),
                        encoding="utf-8")
    dados["cortes"] = cortes
    dados["fps_analise"] = fps_an
    dados["do_cache"] = False
    return dados


# --------------------------------------------------------------------------- avaliação (barata)

def _media_movel(x: np.ndarray, n: int) -> np.ndarray:
    n = max(1, int(n) | 1)
    if n == 1 or len(x) < 2:
        return x.copy()
    pad = n // 2
    xp = np.pad(x, pad, mode="edge")
    return np.convolve(xp, np.ones(n) / n, mode="valid")


def _savgol2(x: np.ndarray, m: int) -> np.ndarray:
    """Suavização Savitzky-Golay de ordem 2, janela 2m+1 (preserva acelerações suaves)."""
    if len(x) < 3 or m < 1:
        return x.copy()
    m = min(m, (len(x) - 1) // 2) or 1
    k = np.arange(-m, m + 1)
    c = (3 * (3 * m * m + 3 * m - 1) - 15 * k * k) / ((2 * m - 1) * (2 * m + 1) * (2 * m + 3))
    xp = np.pad(x, m, mode="reflect", reflect_type="odd")
    return np.convolve(xp, c[::-1], mode="valid")


def _dilatar(mask: np.ndarray, n: int) -> np.ndarray:
    if n <= 0 or not mask.any():
        return mask
    return np.convolve(mask.astype(np.int32), np.ones(2 * n + 1, np.int32), mode="same") > 0


def _corridas(mask: np.ndarray) -> list[tuple[int, int]]:
    """Intervalos [a, b) onde mask é True."""
    d = np.diff(np.concatenate([[0], mask.astype(np.int8), [0]]))
    return list(zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1)))


@dataclass
class Cena:
    id: str
    arquivo: str
    inicio: float
    fim: float
    duracao: float
    orientacao: str
    selecionada: bool
    nota: float
    motivo: str
    metricas: dict = field(default_factory=dict)
    miniatura: str = ""
    curva_t0: float = 0.0    # s no arquivo do 1º ponto da curva
    curva: list = field(default_factory=list)  # qualidade 0-1 a cada PASSO_CURVA s (melhor pedaço na montagem)
    manual: bool = False     # escolhida/ajustada à mão: rodar a triagem de novo mantém como está


def foi_manual(c: dict) -> bool:
    """A cena foi mexida à mão? Marcada pela interface, ou deduzida de triagens antigas: o automático
    sempre aprova sem motivo e descarta com motivo, então aprovada com motivo (reativada) ou fora sem
    motivo (tirada) só pode ser escolha sua; início diferente do início da curva = editado no JSON."""
    if c.get("manual"):
        return True
    if bool(c.get("selecionada")) == bool(c.get("motivo")):
        return True
    return "curva_t0" in c and abs(float(c["inicio"]) - float(c["curva_t0"])) > 0.05


MOTIVOS = {"escuro": "escuro", "estourado": "estourado", "tremido": "tremido",
           "rapido": "movimento rápido", "borrado": "borrado", "solavanco": "solavanco"}
ACEL_REF = 15.0      # % do quadro/s²: aceleração a partir da qual o movimento já não parece "constante"
PASSO_CURVA = 0.25   # s entre pontos da curva de qualidade guardada em cada cena


def series(dados: dict, p: Parametros) -> dict:
    """Séries derivadas por frame: tremor, velocidade, nitidez relativa e flags."""
    t = dados["t"].astype(np.float64)
    fa = float(dados["fps_analise"])
    lado = float(LADO_ANALISE)
    dx = dados["dx"].astype(np.float64)
    dy = dados["dy"].astype(np.float64)
    # correlação de fase pouco confiável (céu liso, água) -> interpola o movimento vizinho
    ruim = dados["resp"] < 0.02
    ruim[0] = False
    if ruim.any() and (~ruim).sum() >= 2:
        idx = np.arange(len(t))
        dx[ruim] = np.interp(idx[ruim], idx[~ruim], dx[~ruim])
        dy[ruim] = np.interp(idx[ruim], idx[~ruim], dy[~ruim])

    passo_pct = np.hypot(dx, dy) / lado * 100.0
    velocidade = _media_movel(passo_pct, round(0.5 * fa)) * fa
    x, y = np.cumsum(dx), np.cumsum(dy)
    m = max(1, int(round(0.5 * fa)))  # janela ~1 s
    res = np.hypot(x - _savgol2(x, m), y - _savgol2(y, m)) / lado * 100.0
    tremor = np.sqrt(_media_movel(res ** 2, round(0.5 * fa)))
    # aceleração do movimento suavizado: alta = tranco, correção de manche, arrancada/freada
    vx = _savgol2(dx, m) / lado * 100.0 * fa
    vy = _savgol2(dy, m) / lado * 100.0 * fa
    aceleracao = _media_movel(np.hypot(np.gradient(vx), np.gradient(vy)) * fa, round(0.5 * fa)) if len(t) > 1         else np.zeros_like(t)

    nit = dados["nitidez"].astype(np.float64)
    ref = np.percentile(nit, 90) if len(nit) else 1.0
    nit_rel = nit / max(ref, 1e-6)

    flags = {
        "escuro": dados["luma"] < p.brilho_min,
        "estourado": dados["luma"] > p.brilho_max,
        "tremido": tremor > p.tremor_max,
        "rapido": velocidade > p.velocidade_max,
        "solavanco": aceleracao > p.acel_max,
        "borrado": (nit_rel < p.nitidez_min_rel)
                   & ((velocidade > 0.5 * p.velocidade_max) | (tremor > 0.5 * p.tremor_max)),
    }
    return dict(t=t, fa=fa, velocidade=velocidade, tremor=tremor, aceleracao=aceleracao, nit_rel=nit_rel,
                flags=flags)


def cortes_pontas(s: dict, duracao: float, p: Parametros) -> tuple[float, float, str, str]:
    """Quanto cortar no início e no fim do arquivo, e por quê. Além do mínimo fixo, avança enquanto
    houver tranco (aceleração bem acima do normal do arquivo) ou o drone estiver parado num take
    que depois se move, até achar 1,5 s limpos seguidos (no máximo `busca_corte` s)."""
    ci = min(p.corte_inicio, 0.25 * duracao)
    cf = min(p.corte_fim, 0.25 * duracao)
    t = s["t"]
    if not p.corte_auto or len(t) < 4:
        return ci, cf, "", ""
    busca = max(ci, cf, min(p.busca_corte, 0.3 * duracao))
    acc, vel = s["aceleracao"], s["velocidade"]
    meio = (t > busca) & (t < duracao - busca)
    if not meio.any():
        meio = np.ones_like(t, bool)
    lim = max(8.0, 3.0 * float(np.median(acc[meio])))
    se_move = float(np.median(vel[meio])) > 4.0
    tranco = acc > lim
    parado = (vel < 1.0) & se_move
    ruim = tranco | parado
    acum = np.concatenate([[0], np.cumsum(ruim)])
    janela = 1.5

    def limpo(a: int, b: int) -> bool:
        return acum[b] - acum[a] == 0

    def motivo(a: int, b: int) -> str:
        if b <= a:
            return ""
        n_tr, n_pa = int(tranco[a:b].sum()), int(parado[a:b].sum())
        if not n_tr and not n_pa:
            return ""
        return "arranque brusco" if n_tr >= n_pa else "parado antes de mover"

    # início: primeiro instante >= mínimo com 1,5 s limpos pela frente
    novo_ci = busca
    for k in np.flatnonzero((t >= ci) & (t <= busca)):
        fimj = int(np.searchsorted(t, t[k] + janela))
        if fimj <= len(t) and limpo(k, fimj):
            novo_ci = float(t[k])
            break
    a0, a1 = int(np.searchsorted(t, ci)), int(np.searchsorted(t, novo_ci))
    m_ini = motivo(a0, a1) if novo_ci > ci + 0.2 else ""
    if not m_ini:
        novo_ci = ci

    # fim: último instante <= duração - mínimo com 1,5 s limpos para trás
    novo_fim = duracao - busca
    for k in np.flatnonzero((t <= duracao - cf) & (t >= duracao - busca))[::-1]:
        ini_j = int(np.searchsorted(t, t[k] - janela))
        if limpo(ini_j, k + 1):
            novo_fim = float(t[k])
            break
    b0, b1 = int(np.searchsorted(t, novo_fim)), int(np.searchsorted(t, duracao - cf))
    novo_cf = duracao - novo_fim
    m_fim = motivo(b0, b1) if novo_cf > cf + 0.2 else ""
    if not m_fim:
        novo_cf = cf
    m_fim = {"arranque brusco": "freada/tranco", "parado antes de mover": "parado depois de mover"}.get(m_fim, m_fim)
    return round(novo_ci, 2), round(novo_cf, 2), m_ini, m_fim


def _qualidade_frames(dados: dict, s: dict, p: Parametros, nit_ref: float) -> np.ndarray:
    """Nota 0-1 por frame (estabilidade, movimento constante, nitidez, exposição, ritmo do movimento):
    usada para escolher o melhor pedaço de cada cena na montagem."""
    estab = np.clip(1 - s["tremor"] / p.tremor_max, 0, 1)
    suav = np.clip(1 - s["aceleracao"] / ACEL_REF, 0, 1)
    nit = np.clip(dados["nitidez"].astype(np.float64) / max(nit_ref, 1e-6), 0, 1)
    luma = dados["luma"].astype(np.float64)
    expo = np.where(luma < 60, np.clip((luma - p.brilho_min) / (60 - p.brilho_min), 0, 1),
                    np.where(luma > 180, np.clip((240 - luma) / 60, 0, 1), 1.0))
    vel = s["velocidade"]
    mov = np.where(vel < 5, 0.75 + 0.25 * vel / 5,
                   np.where(vel <= 40, 1.0, np.clip(1 - (vel - 40) / max(p.velocidade_max * 1.25 - 40, 1), 0, 1)))
    q = 0.30 * estab + 0.30 * suav + 0.15 * nit + 0.10 * expo + 0.15 * mov
    ruim = np.zeros(len(q), bool)
    for v in s["flags"].values():
        ruim |= v
    return np.where(ruim, 0.3 * q, q)


def _nota(dados: dict, s: dict, a: int, b: int, p: Parametros, nit_ref: float) -> tuple[float, dict]:
    luma = float(dados["luma"][a:b].mean())
    contr = float(dados["contraste"][a:b].mean())
    cor = float(dados["cor"][a:b].mean())
    tremor = float(s["tremor"][a:b].mean())
    vel = float(s["velocidade"][a:b].mean())
    acel = float(s["aceleracao"][a:b].mean())
    nit = float(np.median(dados["nitidez"][a:b]))
    dur = (b - a) / s["fa"]

    estab = np.clip(1 - tremor / p.tremor_max, 0, 1)
    if luma < 60:
        expo = np.clip((luma - p.brilho_min) / (60 - p.brilho_min), 0, 1)
    elif luma > 180:
        expo = np.clip((240 - luma) / 60, 0, 1)
    else:
        expo = 1.0
    c_contr = np.clip(contr / 55, 0, 1)
    c_nit = np.clip(nit / max(nit_ref, 1e-6), 0, 1)
    c_cor = np.clip(cor / 50, 0, 1)
    if vel < 5:
        c_mov = 0.75 + 0.25 * vel / 5
    elif vel <= 40:
        c_mov = 1.0
    else:
        c_mov = np.clip(1 - (vel - 40) / max(p.velocidade_max * 1.25 - 40, 1), 0, 1)
    c_suav = np.clip(1 - acel / ACEL_REF, 0, 1)  # movimento constante (sem trancos/correções)
    base = (0.25 * estab + 0.20 * expo + 0.10 * c_contr + 0.10 * c_nit + 0.15 * c_cor + 0.05 * c_mov
            + 0.15 * c_suav)
    nota = 10 * base * (0.85 + 0.15 * min(dur / 6, 1))
    metricas = {
        "brilho": round(luma, 1), "contraste": round(contr, 1), "cor": round(cor, 1),
        "tremor_pct": round(tremor, 3), "velocidade_pct_s": round(vel, 1), "aceleracao_pct_s2": round(acel, 1),
        "nitidez": round(nit, 1),
        "componentes": {"estabilidade": round(float(estab), 2), "exposicao": round(float(expo), 2),
                        "contraste": round(float(c_contr), 2), "nitidez": round(float(c_nit), 2),
                        "cor": round(float(c_cor), 2), "movimento": round(float(c_mov), 2),
                        "suavidade": round(float(c_suav), 2)},
    }
    return round(float(nota), 1), metricas


def avaliar(info: midia.InfoVideo, dados: dict, p: Parametros, nit_ref: float,
            manuais: list[dict] | None = None) -> tuple[list[Cena], dict]:
    """Transforma as medições de um arquivo em trechos selecionados/descartados. `manuais` = cenas
    deste arquivo mexidas à mão numa triagem anterior (mantidas como estão)."""
    s = series(dados, p)
    t, fa = s["t"], s["fa"]
    n = len(t)
    nome = info.caminho.name
    if n == 0:
        return [], {"arquivo": nome, "erro": "sem frames"}

    ci, cf, motivo_ci, motivo_cf = cortes_pontas(s, info.duracao, p)
    dentro = (t >= ci) & (t < info.duracao - cf)
    qual = _qualidade_frames(dados, s, p, nit_ref)

    folga = int(round(p.folga * fa))
    flags = {k: _dilatar(v, folga) for k, v in s["flags"].items()}
    ruim = np.zeros(n, bool)
    for v in flags.values():
        ruim |= v

    # limites de cena (PySceneDetect) -> índices onde quebrar os trechos
    quebra = np.zeros(n, bool)
    for c in dados["cortes"]:
        k = int(np.searchsorted(t, c))
        if 0 < k < n:
            quebra[k] = True

    def tempo(k: int) -> float:
        return round(float(t[k]) if k < n else float(min(info.duracao, t[-1] + 1 / fa)), 2)

    cenas: list[Cena] = []
    passo_curva = max(1, int(round(PASSO_CURVA * fa)))

    def adicionar(a: int, b: int, ok: bool, motivo: str) -> Cena:
        nota, met = _nota(dados, s, a, b, p, nit_ref)
        # média por janela de PASSO_CURVA s; também nas descartadas (se você reativar, a montagem usa)
        curva = [round(float(qual[k:min(k + passo_curva, b)].mean()), 2) for k in range(a, b, passo_curva)]
        c = Cena(id="", arquivo=nome, inicio=tempo(a), fim=tempo(b),
                 duracao=round(tempo(b) - tempo(a), 2), orientacao=info.orientacao,
                 selecionada=ok, nota=nota, motivo=motivo, metricas=met,
                 curva_t0=tempo(a), curva=curva)
        cenas.append(c)
        return c

    # trechos escolhidos/ajustados à mão numa triagem anterior entram como estavam; as cenas
    # automáticas são recortadas em volta deles
    faixas_manuais = []
    for m in sorted(manuais or [], key=lambda c: c["inicio"]):
        a, b = int(np.searchsorted(t, m["inicio"])), int(np.searchsorted(t, m["fim"]))
        if b > a:
            faixas_manuais.append((a, b, m))

    def fora_dos_manuais(a: int, b: int) -> list[tuple[int, int]]:
        pedacos = [(a, b)]
        for ma, mb, _ in faixas_manuais:
            novos = []
            for x, y in pedacos:
                if mb <= x or ma >= y:
                    novos.append((x, y))
                    continue
                if x < ma:
                    novos.append((x, ma))
                if mb < y:
                    novos.append((mb, y))
            pedacos = novos
        return pedacos

    # pontas cortadas aparecem como cenas descartadas (dá para reativar na triagem se o corte errou)
    for lado_, (a0, b0), mot in (("início", (0, int(np.searchsorted(t, ci))), motivo_ci or "decolagem/arranque"),
                                 ("fim", (int(np.searchsorted(t, info.duracao - cf)), n), motivo_cf or "pouso/parada")):
        for a, b in fora_dos_manuais(a0, b0):
            if (b - a) / fa >= 1.0:
                adicionar(a, b, False, f"{lado_}: {mot}")

    # percorre cada cena detectada dentro da área útil
    limites = [0, *np.flatnonzero(quebra).tolist(), n]
    for a0, b0 in zip(limites[:-1], limites[1:]):
        bom = dentro.copy()
        bom[:a0] = False
        bom[b0:] = False
        ruim_aqui = ruim & bom
        bom &= ~ruim
        for a1, b1 in _corridas(bom):
            for a, b in fora_dos_manuais(a1, b1):
                if (b - a) / fa >= p.dur_min:
                    adicionar(a, b, True, "")
                elif (b - a) / fa >= 0.5:
                    adicionar(a, b, False, f"curto (<{p.dur_min:g}s)")
        for a1, b1 in _corridas(ruim_aqui):
            for a, b in fora_dos_manuais(a1, b1):
                if (b - a) / fa < 0.5:
                    continue
                contagem = {k: int(v[a:b].sum()) for k, v in flags.items()}
                principais = [MOTIVOS[k] for k, c in sorted(contagem.items(), key=lambda kv: -kv[1])
                              if c >= 0.3 * (b - a)]
                adicionar(a, b, False, ", ".join(principais[:2]) or "instável")

    for a, b, m in faixas_manuais:  # nota e curva recalculadas; limites, escolha e ID mantidos
        c = adicionar(a, b, bool(m["selecionada"]), m.get("motivo", ""))
        c.inicio, c.fim = round(float(m["inicio"]), 2), round(min(float(m["fim"]), info.duracao), 2)
        c.duracao = round(c.fim - c.inicio, 2)
        c.id, c.manual = m.get("id", ""), True

    cenas.sort(key=lambda c: c.inicio)
    resumo_arq = {
        "arquivo": nome,
        "duracao": round(info.duracao, 2),
        "orientacao": info.orientacao,
        "resolucao": f"{info.largura_exib}x{info.altura_exib}",
        "fps": round(info.fps, 3),
        "codec": info.codec,
        "cortes_de_cena": [round(c, 2) for c in dados["cortes"]],
        "descartado_inicio": round(ci, 2),
        "descartado_fim": round(cf, 2),
        "motivo_inicio": motivo_ci,
        "motivo_fim": motivo_cf,
    }
    return cenas, resumo_arq


# --------------------------------------------------------------------------- orquestração

def _miniatura_mais_proxima(dir_thumbs: Path, t: float) -> Path | None:
    candidatos = sorted(dir_thumbs.glob("*.jpg"))
    if not candidatos:
        return None
    return min(candidatos, key=lambda c: abs(int(c.stem) - t))


def _numero_id(i: str) -> int:
    return int(i[1:]) if len(i) > 1 and i[0] == "c" and i[1:].isdigit() else 0


def atribuir_ids(cenas: list[Cena], anterior: dict | None) -> tuple[int, int]:
    """IDs estáveis entre triagens: a cena mantém o ID da cena anterior do mesmo arquivo com que mais se
    sobrepõe (≥ 50 %); as novas ganham números nunca usados neste voo. Devolve (próximo ID livre,
    quantas mantiveram o ID)."""
    antigas = (anterior or {}).get("cenas", [])
    proximo = max([int((anterior or {}).get("proximo_id", 1))] + [_numero_id(c["id"]) + 1 for c in antigas])
    usados = {c.id for c in cenas if c.id}  # manuais já vêm com o ID antigo
    mantidos = len(usados)
    por_arquivo: dict[str, list[dict]] = {}
    for c in antigas:
        por_arquivo.setdefault(c["arquivo"], []).append(c)
    pares = []  # (sobreposição, nova, id antigo): os melhores casamentos primeiro
    for k, c in enumerate(cenas):
        if c.id:
            continue
        for a in por_arquivo.get(c.arquivo, []):
            s = midia.iou(c.inicio, c.fim, a["inicio"], a["fim"])
            if s >= 0.5:
                pares.append((s, k, a["id"]))
    for _, k, id_antigo in sorted(pares, reverse=True):
        if not cenas[k].id and id_antigo not in usados:
            cenas[k].id = id_antigo
            usados.add(id_antigo)
            mantidos += 1
    for c in cenas:
        if not c.id:
            while f"c{proximo:03d}" in usados:
                proximo += 1
            c.id = f"c{proximo:03d}"
            usados.add(c.id)
            proximo += 1
    return proximo, mantidos


def avaliar_voo(infos: dict[str, midia.InfoVideo], resultados: dict[str, dict], p: Parametros,
                anterior: dict | None = None, manter_manuais: bool = True) -> tuple[list[Cena], list[dict], dict]:
    """Medições de todos os arquivos (por nome, na ordem do voo) -> cenas com nota e IDs estáveis.
    Só cálculo, sem ler vídeo: a triagem, o laboratório e os testes passam por aqui."""
    # referência de nitidez do voo todo (para a nota ser comparável entre arquivos)
    p90s = [np.percentile(d["nitidez"], 90) for d in resultados.values() if len(d["nitidez"])]
    nit_ref = float(np.median(p90s)) if p90s else 1.0

    manuais: dict[str, list[dict]] = {}
    if anterior and manter_manuais:
        for c in anterior.get("cenas", []):
            if foi_manual(c):
                manuais.setdefault(c["arquivo"], []).append(c)

    cenas: list[Cena] = []
    arquivos = []
    for nome, info in infos.items():
        if nome not in resultados:
            arquivos.append({"arquivo": nome, "erro": "falha na decodificação"})
            continue
        cs, resumo = avaliar(info, resultados[nome], p, nit_ref, manuais.get(nome))
        cenas.extend(cs)
        arquivos.append(resumo)

    proximo_id, ids_mantidos = atribuir_ids(cenas, anterior)
    return cenas, arquivos, {"proximo_id": proximo_id, "ids_mantidos": ids_mantidos,
                             "manuais_antes": sum(len(v) for v in manuais.values()),
                             "manuais_mantidas": sum(1 for c in cenas if c.manual)}


def executar(pasta: Path, p: Parametros, jobs: int = 2, decodificador: str = "auto",
             manter_manuais: bool = True) -> Path:
    from . import contato

    pasta = pasta.resolve()
    if not pasta.is_dir():
        raise midia.ErroMidia(f"pasta não encontrada: {pasta}")
    midia.exigir_ffmpeg()
    videos = midia.listar_videos(pasta)
    if not videos:
        raise midia.ErroMidia(f"nenhum vídeo (.mp4/.mov) em {pasta}")

    saida = pasta / midia.PASTA_SAIDA / "triagem"
    dir_cache = saida / "cache"
    dir_thumbs = saida / "miniaturas"
    dir_cache.mkdir(parents=True, exist_ok=True)

    metodo = decodificador if decodificador != "auto" else midia.escolher_decodificador(videos[0])
    print(f"{len(videos)} vídeos em {pasta}")
    print(f"decodificação: {metodo} | análise a ~{FPS_ALVO:g} fps, {LADO_ANALISE}px | jobs: {jobs}")

    infos = {v: midia.probe(v) for v in videos}
    resultados: dict[Path, dict] = {}
    t0 = time.time()

    def tarefa(v: Path):
        return v, analisar(infos[v], dir_cache, metodo, p.limiar_cena)

    with ThreadPoolExecutor(max_workers=max(1, jobs)) as ex:
        futuros = [ex.submit(tarefa, v) for v in videos]
        for k, fut in enumerate(as_completed(futuros), 1):
            try:
                v, dados = fut.result()
            except midia.ErroMidia as e:
                print(f"  [{k}/{len(videos)}] ERRO: {e}", file=sys.stderr)
                continue
            resultados[v] = dados
            inf = infos[v]
            origem = "cache" if dados["do_cache"] else f"{time.time() - t0:5.0f}s"
            print(f"  [{k:>2}/{len(videos)}] {v.name}  {inf.duracao:5.1f}s  {inf.orientacao:<10} ({origem})",
                  flush=True)

    arq_json = saida / "triagem.json"
    anterior = None
    if arq_json.exists():
        try:
            anterior = json.loads(arq_json.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            print(f"AVISO: triagem.json anterior ilegível ({e}); começando do zero", file=sys.stderr)

    cenas, arquivos, ids = avaliar_voo({v.name: infos[v] for v in videos},
                                       {v.name: d for v, d in resultados.items()}, p, anterior, manter_manuais)
    proximo_id, ids_mantidos = ids["proximo_id"], ids["ids_mantidos"]
    n_manuais, n_mantidas = ids["manuais_antes"], ids["manuais_mantidas"]

    if dir_thumbs.exists():
        for velho in dir_thumbs.glob("*.jpg"):
            velho.unlink()
    dir_thumbs.mkdir(exist_ok=True)
    for c in cenas:
        origem = _miniatura_mais_proxima(dir_cache / Path(c.arquivo).stem, (c.inicio + c.fim) / 2)
        if origem:
            destino = dir_thumbs / f"{c.id}.jpg"
            destino.write_bytes(origem.read_bytes())
            c.miniatura = f"miniaturas/{c.id}.jpg"

    sel = [c for c in cenas if c.selecionada]
    doc = {
        "versao": 2,
        "gerado_em": datetime.now().isoformat(timespec="seconds"),
        "pasta": str(pasta),
        "instrucoes": ("Edite 'selecionada' (true/false), 'inicio' e 'fim' (segundos no arquivo original) "
                       "à vontade e ponha 'manual': true para a cena ser mantida quando a triagem rodar de "
                       "novo. As próximas etapas usam só as cenas com selecionada=true."),
        "parametros": asdict(p),
        "decodificador": metodo,
        "proximo_id": proximo_id,
        "resumo": {
            "arquivos": len(videos),
            "duracao_total_s": round(sum(i.duracao for i in infos.values()), 1),
            "cenas_selecionadas": len(sel),
            "duracao_selecionada_s": round(sum(c.duracao for c in sel), 1),
            "cenas_descartadas": len(cenas) - len(sel),
            "cenas_manuais": n_mantidas,
        },
        "cenas": [asdict(c) for c in cenas],
        "arquivos": arquivos,
    }
    if arq_json.exists():
        os.replace(arq_json, saida / "triagem.anterior.json")
    tmp = arq_json.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, arq_json)

    arq_folha = saida / "contact_sheet.jpg"
    contato.gerar(doc, saida, arq_folha,
                  lambda arq, tt: _miniatura_mais_proxima(dir_cache / Path(arq).stem, tt))

    r = doc["resumo"]
    print(f"\n{r['cenas_selecionadas']} cenas selecionadas ({r['duracao_selecionada_s']}s de "
          f"{r['duracao_total_s']}s), {r['cenas_descartadas']} descartadas — {time.time() - t0:.0f}s")
    if anterior:
        print(f"{ids_mantidos} de {len(cenas)} cenas mantiveram o ID da triagem anterior")
        if manter_manuais:
            perdidas = n_manuais - n_mantidas
            print(f"{n_mantidas} escolhas manuais mantidas"
                  + (f" ({perdidas} não couberam mais no arquivo e foram descartadas)" if perdidas > 0 else ""))
        else:
            print(f"escolhas manuais ignoradas a pedido ({n_manuais} na triagem anterior, que fica em triagem.anterior.json)")
    print(f"JSON:          {arq_json}")
    print(f"contact sheet: {arq_folha}")
    return arq_json
