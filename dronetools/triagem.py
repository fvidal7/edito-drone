"""Etapa 1 — triagem de um voo.

Para cada vídeo: decodifica uma versão reduzida (480 px, ~15 fps) e mede por frame brilho, contraste,
nitidez (variância do Laplaciano), áreas estouradas/empastadas, cor, ponto de interesse (saliência) e
o movimento completo do quadro (fluxo óptico + modelo de similaridade: deslizamento, giro e escala,
isto é, avanço/recuo). Nos originais da DJI lê também a telemetria (velocidade real, altura, rumo,
gimbal, WB, ISO), que vira a fonte principal do movimento e do tipo de manobra.

Depois: corta o início/fim de cada arquivo onde há tranco ou o drone ainda está parado; divide as
tomadas longas por manobra (avanço → giro → subida…); descarta trechos tremidos, borrados, rápidos
demais, com solavanco ou escuros (tremor e solavanco contra o normal do próprio voo); dá a nota v2
(componentes relativos ao voo, foco em vez de textura, manobra, pesos em pesos_nota.json); guarda uma
curva de qualidade por cena; aponta alertas de captação; gera JSON editável + contact sheet.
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

from . import hiperlapse, melhores, midia, perfil_cor, progresso, projeto, telemetria

VERSAO_ANALISE = 2          # 2: fluxo óptico (giro/escala), estouro/empastado, interesse; quadros pulados no ffmpeg
VERSAO_NOTA = 2
LADO_ANALISE = 480          # px do lado maior dos frames analisados
FPS_ALVO = 15.0             # frames/s efetivamente analisados
INTERVALO_MINIATURA = 1.0   # s entre miniaturas guardadas em cache
ARQ_PESOS = Path(__file__).with_name("pesos_nota.json")


@dataclass
class Parametros:
    corte_inicio: float = 0.5      # s descartados sempre no início de cada arquivo (mínimo)
    corte_fim: float = 0.5         # s descartados sempre no fim (mínimo)
    corte_auto: bool = True        # além do mínimo, corta arranque/parada detectados pelo movimento
    busca_corte: float = 6.0       # até quantos s de cada ponta o corte automático pode tirar
    acel_max: float = 40.0         # solavanco: aceleração do movimento em % do quadro/s² (teto)
    dur_min: float = 2.0           # duração mínima de um trecho aproveitável
    limiar_cena: float = 27.0      # ContentDetector do PySceneDetect (só em material sem telemetria)
    brilho_min: float = 40.0       # luma média 0-255 abaixo disso = escuro
    brilho_max: float = 235.0      # acima disso = estourado
    tremor_max: float = 0.30       # RMS do tremor, em % do lado maior do quadro (teto)
    velocidade_max: float = 70.0   # movimento global em % do quadro por segundo
    nitidez_min_rel: float = 0.35  # nitidez relativa (vs p90 do arquivo) p/ considerar borrado
    folga: float = 0.2             # s de margem em volta de cada trecho ruim
    limites_adaptativos: bool = True  # tremor/solavanco contra o normal do próprio voo (os de cima são o teto)
    manobra_min: float = 3.0       # s: manobra que dura ao menos isso vira cena própria (0 = não dividir)


# --------------------------------------------------------------------------- análise (cara, em cache)

def _colorido(bgr: np.ndarray) -> float:
    """Métrica de 'colorfulness' de Hasler & Süsstrunk."""
    b, g, r = [c.astype(np.float32) for c in cv2.split(bgr[::2, ::2])]
    rg = r - g
    yb = 0.5 * (r + g) - b
    return float(np.hypot(rg.std(), yb.std()) + 0.3 * np.hypot(rg.mean(), yb.mean()))


def _interesse(bgr: np.ndarray) -> float:
    """Força do ponto de interesse: fração da saliência concentrada nos 5 % de pixels mais salientes
    (0,05 = espalhada, como textura uniforme; perto de 1 = um objeto que chama o olho)."""
    from .vertical import saliencia

    s = saliencia(bgr).ravel()
    tot = float(s.sum())
    if tot <= 0:
        return 0.0
    k = max(1, len(s) // 20)
    return float(np.partition(s, len(s) - k)[-k:].sum() / tot)


def _movimento_lk(anterior: np.ndarray, atual: np.ndarray) -> tuple[float, float, float, float, int]:
    """Movimento do quadro anterior para o atual por fluxo óptico esparso (Lucas-Kanade) e modelo de
    similaridade com RANSAC: (desloc. x e y do centro em px, giro em rad, log da escala, pontos bons).
    Escala > 0 = a imagem "cresce" (avanço); giro > 0 = horário na tela."""
    pts = cv2.goodFeaturesToTrack(anterior, maxCorners=250, qualityLevel=0.01, minDistance=8, blockSize=7)
    if pts is None or len(pts) < 8:
        return 0.0, 0.0, 0.0, 0.0, 0
    nxt, st, _ = cv2.calcOpticalFlowPyrLK(anterior, atual, pts, None, winSize=(21, 21), maxLevel=3)
    ok = st.ravel() == 1
    if ok.sum() < 8:
        return 0.0, 0.0, 0.0, 0.0, 0
    M, inl = cv2.estimateAffinePartial2D(pts[ok], nxt[ok], method=cv2.RANSAC, ransacReprojThreshold=1.0,
                                         maxIters=500, confidence=0.99)
    if M is None:
        return 0.0, 0.0, 0.0, 0.0, 0
    h, w = anterior.shape
    cx, cy = w / 2, h / 2
    a, b = float(M[0, 0]), float(M[1, 0])
    mx = a * cx - b * cy + float(M[0, 2]) - cx
    my = b * cx + a * cy + float(M[1, 2]) - cy
    return mx, my, float(np.arctan2(b, a)), float(np.log(max(np.hypot(a, b), 1e-6))), int(inl.sum())


def _chave_cache(info: midia.InfoVideo) -> dict:
    st = info.caminho.stat()
    ch = {"versao": VERSAO_ANALISE, "tamanho": st.st_size, "mtime": int(st.st_mtime),
          "lado": LADO_ANALISE, "fps_alvo": FPS_ALVO}
    perfil = perfil_cor.de(info)
    if perfil != "normal":  # D-Log M/HLG: medido já convertido para Rec.709 (Normal: chave de sempre)
        ch["perfil"] = perfil
    return ch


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


def _arq_miniatura(dir_thumbs: Path, quadro: int, fps: float) -> Path:
    return dir_thumbs / f"{int(round(quadro / fps)):04d}.jpg"


def _refazer_miniaturas(info: midia.InfoVideo, dir_thumbs: Path, metodo: str) -> None:
    """As mesmas miniaturas que a análise grava, sem medir nada de novo."""
    dir_thumbs.mkdir(parents=True, exist_ok=True)
    passo = max(1, round(info.fps / FPS_ALVO))
    passo *= max(1, round(INTERVALO_MINIATURA * info.fps / passo))
    for i, bgr in midia.ler_frames(info, LADO_ANALISE, metodo, passo, perfil_cor.filtro_de(info)):
        midia.gravar_jpg(_arq_miniatura(dir_thumbs, i, info.fps), bgr)


def analisar(info: midia.InfoVideo, dir_cache: Path, metodo: str, limiar_cena: float,
             detectar_cortes: bool = True) -> dict:
    """Mede tudo por frame (≈15 fps) e guarda em cache. Retorna dict de arrays. `detectar_cortes`:
    procurar cortes de cena (PySceneDetect); dentro de um take original do drone não há cortes."""
    arq_npz = dir_cache / f"{info.caminho.stem}.npz"
    arq_meta = dir_cache / f"{info.caminho.stem}.json"
    dir_thumbs = dir_cache / info.caminho.stem
    chave = {**_chave_cache(info), "limiar_cena": limiar_cena}
    dados = ler_cache(info, dir_cache, limiar_cena)
    if dados is not None:
        if not any(dir_thumbs.glob("*.jpg")):  # medido antes, mas sem miniaturas (acento no nome, pasta apagada)
            _refazer_miniaturas(info, dir_thumbs, metodo)
        return dados

    dir_thumbs.mkdir(parents=True, exist_ok=True)
    passo = max(1, round(info.fps / FPS_ALVO))
    fps_an = info.fps / passo
    passo_thumb = max(1, round(INTERVALO_MINIATURA * fps_an))

    det = ContentDetector(threshold=limiar_cena, min_scene_len=max(2, int(round(fps_an)))) if detectar_cortes else None
    campos = ("t", "luma", "contraste", "nitidez", "dx", "dy", "resp", "cor",
              "mx", "my", "giro", "escala", "pontos", "estouro", "empastado", "interesse")
    m: dict[str, list] = {k: [] for k in campos}
    cortes: list[float] = []
    anterior = anterior_u8 = None
    janela = None
    j = 0
    conversao = perfil_cor.filtro_de(info)
    for i, bgr in midia.ler_frames(info, LADO_ANALISE, metodo, passo, conversao):
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        g32 = gray.astype(np.float32)
        if janela is None:
            janela = cv2.createHanningWindow(g32.shape[::-1], cv2.CV_32F)
        if anterior is None:
            (px, py), rsp = (0.0, 0.0), 1.0
            lk = (0.0, 0.0, 0.0, 0.0, 0)
        else:
            (px, py), rsp = cv2.phaseCorrelate(anterior, g32, janela)
            lk = _movimento_lk(anterior_u8, gray)
        anterior, anterior_u8 = g32, gray

        hist = cv2.calcHist([gray], [0], None, [256], [0, 256]).ravel()
        tot = float(hist.sum()) or 1.0
        for k, v in (("t", i / info.fps), ("luma", float(gray.mean())), ("contraste", float(gray.std())),
                     ("nitidez", float(cv2.Laplacian(gray, cv2.CV_32F).var())), ("dx", px), ("dy", py),
                     ("resp", rsp), ("cor", _colorido(bgr)), ("mx", lk[0]), ("my", lk[1]), ("giro", lk[2]),
                     ("escala", lk[3]), ("pontos", lk[4]), ("estouro", float(hist[250:].sum()) / tot),
                     ("empastado", float(hist[:7].sum()) / tot), ("interesse", _interesse(bgr))):
            m[k].append(v)

        if det is not None:
            for c in det.process_frame(FrameTimecode(j, fps_an), bgr):
                cortes.append(c.get_seconds())
        if j % passo_thumb == 0:
            midia.gravar_jpg(_arq_miniatura(dir_thumbs, i, info.fps), bgr)
        j += 1
    if j and det is not None:
        for c in det.post_process(FrameTimecode(j - 1, fps_an)):
            cortes.append(c.get_seconds())

    dados = {k: np.asarray(v, np.float32) for k, v in m.items()}
    np.savez_compressed(arq_npz, **dados)
    arq_meta.write_text(json.dumps({"chave": chave, "cortes": cortes, "fps_analise": fps_an,
                                    "detectar_cortes": detectar_cortes}), encoding="utf-8")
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
    manobra: str = ""        # tipo de plano (avanço, órbita, revelação…; + " rápido")
    estrela: bool = False    # ★ obrigatória nos vídeos (marcada à mão)
    nunca: bool = False      # ⛔ nunca usar, nem como sugestão no storyboard (marcada à mão)


def foi_manual(c: dict) -> bool:
    """A cena foi mexida à mão? Marcada pela interface, ou deduzida de triagens antigas: o automático
    sempre aprova sem motivo e descarta com motivo, então aprovada com motivo (reativada) ou fora sem
    motivo (tirada) só pode ser escolha sua; início diferente do início da curva = editado no JSON."""
    if c.get("manual") or c.get("estrela") or c.get("nunca"):
        return True
    if bool(c.get("selecionada")) == bool(c.get("motivo")):
        return True
    return "curva_t0" in c and abs(float(c["inicio"]) - float(c["curva_t0"])) > 0.05


MOTIVOS = {"escuro": "escuro", "estourado": "estourado", "tremido": "tremido",
           "rapido": "movimento rápido", "borrado": "borrado", "solavanco": "solavanco"}
ACEL_REF = 15.0      # % do quadro/s²: aceleração a partir da qual o movimento já não parece "constante"
PASSO_CURVA = 0.25   # s entre pontos da curva de qualidade guardada em cada cena

# tipos de plano; a ordem é o código guardado por frame
MANOBRAS = ("pairando", "avanço", "recuo", "lateral", "subida", "descida", "giro", "órbita",
            "revelação", "inclina", "top-down", "vertical", "hiperlapse")
_COD = {m: k for k, m in enumerate(MANOBRAS)}
VEL_RAPIDA = 8.0         # m/s: a partir daqui a manobra é "rápida" (o Mini 4 Pro faz 12 m/s no modo normal)
VEL_RAPIDA_IMG = 25.0    # %/s: idem, só pela imagem
# limites adaptativos: típico do voo + K desvios robustos, entre o piso e o teto (Parametros)
K_ADAPT = 6.0
# pisos calibrados nos voos de Saquarema (gimbal) e Trilhão (reencodado): abaixo disso a "cauda" do tremor
# medido é ruído de medição (entardecer sobre a água), não tremor que se vê
PISO_TREMOR = 0.20
PISO_ACEL = 30.0


def carregar_pesos(arq: Path | None = None) -> dict:
    """Pesos da nota v2 (pesos_nota.json); `arq` sobrepõe só o que trouxer."""
    base = json.loads(ARQ_PESOS.read_text(encoding="utf-8"))
    if arq:
        extra = json.loads(Path(arq).read_text(encoding="utf-8"))
        for k, v in extra.items():
            base[k] = {**base[k], **v} if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return base


def _preencher(x: np.ndarray, ok: np.ndarray) -> np.ndarray:
    """Valores onde ok=False interpolados dos vizinhos confiáveis."""
    x = np.asarray(x, np.float64).copy()
    if ok.all():
        return x
    if ok.sum() < 2:
        return np.zeros_like(x)
    idx = np.arange(len(x))
    x[~ok] = np.interp(idx[~ok], idx[ok], x[ok])
    return x


def movimento_imagem(dados: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """(dx, dy, giro, escala) por frame: deslocamento do centro em px, giro em rad e log da escala.
    Fluxo óptico quando há pontos suficientes; senão a correlação de fase (só deslocamento); céu liso
    ou água sem nenhum dos dois -> interpola o movimento vizinho."""
    n = len(dados["t"])
    pc_ok = np.asarray(dados["resp"]) >= 0.02
    if n:
        pc_ok[0] = True
    if "pontos" in dados:  # análise v2
        lk_ok = np.asarray(dados["pontos"]) >= 12
        if n:
            lk_ok[0] = True
        dx = np.where(lk_ok, dados["mx"], dados["dx"])
        dy = np.where(lk_ok, dados["my"], dados["dy"])
        ok = lk_ok | pc_ok
        return (_preencher(dx, ok), _preencher(dy, ok), _preencher(dados["giro"], lk_ok),
                _preencher(dados["escala"], lk_ok))
    z = np.zeros(n)
    return _preencher(dados["dx"], pc_ok), _preencher(dados["dy"], pc_ok), z, z.copy()


def translacao_fase(dados: dict) -> tuple[np.ndarray, np.ndarray]:
    """Deslocamento por frame pela correlação de fase (px), para tremor e solavanco: nos dois voos de
    referência ela é bem menos ruidosa que a translação do fluxo óptico. Onde a fase não é confiável
    (céu liso, água), usa o fluxo óptico; sem nenhum dos dois, interpola."""
    pc_ok = np.asarray(dados["resp"]) >= 0.02
    if len(pc_ok):
        pc_ok[0] = True
    dx, dy = np.asarray(dados["dx"], np.float64), np.asarray(dados["dy"], np.float64)
    ok = pc_ok
    if "pontos" in dados:
        lk_ok = np.asarray(dados["pontos"]) >= 12
        dx = np.where(pc_ok, dx, dados["mx"])
        dy = np.where(pc_ok, dy, dados["my"])
        ok = pc_ok | lk_ok
    return _preencher(dx, ok), _preencher(dy, ok)


def _energia_tel(tl: dict) -> np.ndarray:
    """0-1 por frame: quanto o drone está se mexendo de verdade (velocidade, giro, gimbal, subida)."""
    return np.clip(np.maximum.reduce([tl["vel"] / 12, np.abs(tl["giro"]) / 30, np.abs(tl["tilt"]) / 15,
                                      np.abs(tl["subida"]) / 5]), 0, 1)


def _manobras_tel(tl: dict) -> tuple[np.ndarray, np.ndarray]:
    """Tipo de plano por frame pela telemetria (no referencial da câmera) e se é rápido."""
    fr, la, su, gi, ti, gb = tl["frente"], tl["lado"], tl["subida"], tl["giro"], tl["tilt"], tl["gimbal"]
    h = np.hypot(fr, la)
    # órbita: anda de lado (ou na diagonal) girando para dentro da curva — giro com sinal oposto ao do
    # deslocamento lateral. Nos voos reais as órbitas têm 60-310 m de raio, ou seja, 2 a 9°/s a 10 m/s.
    orbita = (np.abs(la) >= 1.0) & (np.abs(la) >= 0.5 * np.abs(fr)) & (gi * la < 0) & (np.abs(gi) >= 1.5)
    cod = np.select(
        [np.abs(ti) >= 4, gb <= -70, orbita,
         (np.abs(gi) >= 6) & (h < 1.5) & (np.abs(su) < 0.8), (np.abs(su) >= 0.8) & (np.abs(su) >= 0.6 * h),
         (h >= 1.0) & (np.abs(fr) >= np.abs(la)), h >= 1.0, np.abs(gi) >= 6],
        [np.where(ti > 0, _COD["revelação"], _COD["inclina"]), _COD["top-down"], _COD["órbita"], _COD["giro"],
         np.where(su > 0, _COD["subida"], _COD["descida"]), np.where(fr > 0, _COD["avanço"], _COD["recuo"]),
         _COD["lateral"], _COD["giro"]],
        _COD["pairando"])
    return cod.astype(np.int16), tl["vel"] >= VEL_RAPIDA


def _manobras_img(rx: np.ndarray, ry: np.ndarray, rz: np.ndarray, rg: np.ndarray,
                  vel: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Idem só pela imagem (material sem telemetria): rx/ry deslizamento (%/s), rz escala (%/s),
    rg giro na tela (°/s). Não distingue panorâmica de voo lateral nem inclinação de subida."""
    tr = np.hypot(rx, ry)
    ze = 0.5 * np.abs(rz)  # deslocamento da borda do quadro causado pela escala, em %/s
    cod = np.select(
        [(ze >= 1.0) & (ze >= 0.5 * tr), np.abs(rg) >= 4, (tr >= 3) & (np.abs(rx) >= np.abs(ry)), tr >= 3],
        [np.where(rz > 0, _COD["avanço"], _COD["recuo"]), _COD["giro"], _COD["lateral"], _COD["vertical"]],
        _COD["pairando"])
    return cod.astype(np.int16), vel >= VEL_RAPIDA_IMG


def series(dados: dict, p: Parametros, lim: dict | None = None, tel: dict | None = None) -> dict:
    """Séries derivadas por frame: tremor, velocidade, nitidez relativa, flags, tipo de manobra e
    energia do movimento. `lim` = limites de tremor/solavanco do voo (padrão: os tetos de `p`);
    `tel` = telemetria bruta do arquivo (telemetria.carregar), se houver."""
    t = dados["t"].astype(np.float64)
    fa = float(dados["fps_analise"])
    lado = float(LADO_ANALISE)
    dx, dy, giro, escala = movimento_imagem(dados)

    tr_pct = np.hypot(dx, dy) / lado * 100.0
    # avanço/recuo (escala) e giro movem a borda do quadro: 50 % do lado por unidade
    passo_pct = np.sqrt(tr_pct ** 2 + (50 * escala) ** 2 + (50 * giro) ** 2)
    velocidade = _media_movel(passo_pct, round(0.5 * fa)) * fa
    fx, fy = translacao_fase(dados)
    x, y = np.cumsum(fx), np.cumsum(fy)
    m = max(1, int(round(0.5 * fa)))  # janela ~1 s
    res = np.hypot(x - _savgol2(x, m), y - _savgol2(y, m)) / lado * 100.0
    tremor = np.sqrt(_media_movel(res ** 2, round(0.5 * fa)))
    # aceleração do movimento suavizado: alta = tranco, correção de manche, arrancada/freada
    vx = _savgol2(fx, m) / lado * 100.0 * fa
    vy = _savgol2(fy, m) / lado * 100.0 * fa
    aceleracao = _media_movel(np.hypot(np.gradient(vx), np.gradient(vy)) * fa, round(0.5 * fa)) if len(t) > 1 \
        else np.zeros_like(t)

    nit = dados["nitidez"].astype(np.float64)
    ref = np.percentile(nit, 90) if len(nit) else 1.0
    nit_rel = nit / max(ref, 1e-6)

    lim = lim or {"tremor": p.tremor_max, "acel": p.acel_max}
    flags = {
        "escuro": dados["luma"] < p.brilho_min,
        "estourado": dados["luma"] > p.brilho_max,
        "tremido": tremor > lim["tremor"],
        "rapido": velocidade > p.velocidade_max,
        "solavanco": aceleracao > lim["acel"],
        "borrado": (nit_rel < p.nitidez_min_rel)
                   & ((velocidade > 0.5 * p.velocidade_max) | (tremor > 0.5 * lim["tremor"])),
    }

    n1 = round(fa)
    tl = None
    if tel is not None and len(t):
        tl = telemetria.no_tempo(telemetria.derivar(tel), t)
    e_img = np.clip(np.log1p(velocidade) / np.log1p(40.0), 0, 1)
    # sentido do movimento na tela (%/s; escala > 0 = avanço): a montagem evita inverter de um plano para outro
    rx = _media_movel(dx, n1) / lado * 100.0 * fa
    ry = _media_movel(dy, n1) / lado * 100.0 * fa
    rz = _media_movel(escala, n1) * 100.0 * fa
    rg = np.degrees(_media_movel(giro, n1)) * fa
    if tl is not None:
        manobra, rapido = _manobras_tel(tl)
        e_tel = _energia_tel(tl)
        energia = np.maximum(e_img, e_tel)
    else:
        manobra, rapido = _manobras_img(rx, ry, rz, rg, velocidade)
        e_tel = None
        energia = e_img
    return dict(t=t, fa=fa, velocidade=velocidade, tremor=tremor, aceleracao=aceleracao, nit_rel=nit_rel,
                flags=flags, lim=lim, tel=tl, manobra=manobra, rapido=rapido, energia=energia, energia_tel=e_tel,
                fluxo_x=rx, fluxo_y=ry, zoom=rz)


def limites_voo(series_voo: list[dict], p: Parametros) -> dict:
    """Limites de tremor e solavanco do voo: o típico do próprio voo + K desvios robustos (MAD), entre
    um piso e o teto dos parâmetros. Material de gimbal (tremor ~0,01 %) passa a ter filtro de verdade;
    o teto nunca é afrouxado."""
    teto = {"tremor": p.tremor_max, "acel": p.acel_max}
    if not p.limites_adaptativos or not series_voo:
        return {**teto, "adaptativo": False}
    out = {"adaptativo": True}
    for k, chave, piso in (("tremor", "tremor", PISO_TREMOR), ("acel", "aceleracao", PISO_ACEL)):
        x = np.concatenate([s[chave] for s in series_voo if len(s[chave])])
        if not len(x):
            out[k] = teto[k]
            continue
        med = float(np.median(x))
        mad = 1.4826 * float(np.median(np.abs(x - med)))
        out[k] = round(float(np.clip(med + K_ADAPT * mad, min(piso, teto[k]), teto[k])), 3)
    return out


def segmentos_manobra(cod: np.ndarray, fa: float, minimo_s: float) -> list[int]:
    """Onde a manobra muda (índices relativos a `cod`), sem pedaços mais curtos que `minimo_s`:
    rótulos suavizados por maioria (~1,5 s) e trechos curtos absorvidos pelo vizinho."""
    n = len(cod)
    if n < 2 or minimo_s <= 0:
        return []
    w = max(1, int(round(1.5 * fa)) | 1)
    contagens = np.stack([np.convolve((cod == k).astype(np.float32), np.ones(w), mode="same")
                          for k in range(len(MANOBRAS))])
    lab = contagens.argmax(axis=0)
    trocas = np.flatnonzero(np.diff(lab)) + 1
    runs = [[int(lab[a]), int(a), int(b)] for a, b in zip([0, *trocas], [*trocas, n])]
    min_n = minimo_s * fa

    def juntar():
        k = 0
        while k < len(runs) - 1:
            if runs[k][0] == runs[k + 1][0]:
                runs[k][2] = runs[k + 1][2]
                del runs[k + 1]
            else:
                k += 1

    while len(runs) > 1:
        k = min(range(len(runs)), key=lambda j: runs[j][2] - runs[j][1])
        if runs[k][2] - runs[k][1] >= min_n:
            break
        esq = runs[k - 1] if k > 0 else None
        dir_ = runs[k + 1] if k < len(runs) - 1 else None
        if esq and dir_ and esq[0] == dir_[0]:
            alvo = esq
        elif esq and dir_:
            alvo = esq if esq[2] - esq[1] >= dir_[2] - dir_[1] else dir_
        else:
            alvo = esq or dir_
        runs[k][0] = alvo[0]
        juntar()
    return [r[1] for r in runs[1:]]


def cortes_pontas(s: dict, duracao: float, p: Parametros) -> tuple[float, float, str, str]:
    """Quanto cortar no início e no fim do arquivo, e por quê. Além do mínimo fixo, avança enquanto
    houver tranco (aceleração bem acima do normal do arquivo) ou o drone estiver parado num take
    que depois se move, até achar 1,5 s limpos seguidos (no máximo `busca_corte` s). Com telemetria,
    "parado" exige o drone parado de verdade (voo para frente olhando o horizonte quase não mexe a
    imagem, mas não é parado)."""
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
    tranco = acc > lim
    if s.get("energia_tel") is not None:
        e = s["energia_tel"]
        se_move = float(np.median(e[meio])) > 0.15
        parado = (e < 0.06) & (vel < 1.0) & se_move
    else:
        se_move = float(np.median(vel[meio])) > 4.0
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


def _expo(luma):
    """Exposição 0-1 pela luma média (escalar ou array)."""
    luma = np.asarray(luma, np.float64)
    return np.where(luma < 60, np.clip((luma - 40.0) / 20.0, 0, 1),
                    np.where(luma > 180, np.clip((240 - luma) / 60, 0, 1), 1.0))


def _qualidade_frames(dados: dict, s: dict, p: Parametros) -> np.ndarray:
    """Nota 0-1 por frame (estabilidade, movimento constante, foco, exposição, ritmo do movimento):
    usada para escolher o melhor pedaço de cada cena na montagem."""
    estab = np.clip(1 - s["tremor"] / max(s["lim"]["tremor"], 1e-6), 0, 1)
    suav = np.clip(1 - s["aceleracao"] / ACEL_REF, 0, 1)
    nit = np.clip(s["nit_rel"] / 0.8, 0, 1)
    expo = _expo(dados["luma"])
    vel = s["velocidade"]
    mov = np.where(vel < 5, 0.75 + 0.25 * vel / 5,
                   np.where(vel <= 40, 1.0, np.clip(1 - (vel - 40) / max(p.velocidade_max * 1.25 - 40, 1), 0, 1)))
    if s.get("energia_tel") is not None:  # voo rápido olhando longe: a imagem anda pouco, mas não é parado
        mov = np.maximum(mov, 0.75 + 0.25 * s["energia_tel"])
    q = 0.30 * estab + 0.30 * suav + 0.15 * nit + 0.10 * expo + 0.15 * mov
    ruim = np.zeros(len(q), bool)
    for v in s["flags"].values():
        ruim |= v
    return np.where(ruim, 0.3 * q, q)


def _moda(cod: np.ndarray) -> int:
    return int(np.bincount(cod.astype(np.int64), minlength=len(MANOBRAS)).argmax()) if len(cod) else 0


def _componentes(dados: dict, s: dict, a: int, b: int, pesos: dict) -> tuple[dict, dict, dict]:
    """(componentes absolutos 0-1, valores brutos para comparar com o voo, métricas) do trecho [a, b)."""
    sl = slice(a, b)
    luma = float(dados["luma"][sl].mean())
    contr = float(dados["contraste"][sl].mean())
    cor = float(dados["cor"][sl].mean())
    tremor = float(s["tremor"][sl].mean())
    vel = float(s["velocidade"][sl].mean())
    acel = float(s["aceleracao"][sl].mean())
    nit = float(np.median(dados["nitidez"][sl]))
    foco = float(np.median(s["nit_rel"][sl]))
    estouro = float(dados["estouro"][sl].mean()) if "estouro" in dados else 0.0
    empastado = float(dados["empastado"][sl].mean()) if "empastado" in dados else 0.0
    inter = float(np.median(dados["interesse"][sl])) if "interesse" in dados else None
    energia = float(np.mean(s["energia"][sl]))
    nome_man = MANOBRAS[_moda(s["manobra"][sl])]
    rapido = bool(np.mean(s["rapido"][sl]) >= 0.5)

    expo = float(_expo(luma)) * (1 - 0.6 * np.clip((estouro - 0.01) / 0.09, 0, 1)) \
        * (1 - 0.4 * np.clip((empastado - 0.02) / 0.13, 0, 1))
    c_man = min(1.0, pesos["manobras"].get(nome_man, 0.6) + (pesos.get("bonus_rapido", 0) if rapido else 0))
    comp = {
        "estabilidade": float(np.clip(1 - tremor / max(s["lim"]["tremor"], 1e-6), 0, 1)),
        "suavidade": float(np.clip(1 - acel / ACEL_REF, 0, 1)),
        "foco": float(np.clip(foco / 0.8, 0, 1)),
        "exposicao": float(expo),
        "contraste": float(np.clip(contr / 55, 0, 1)),
        "cor": float(np.clip(cor / 50, 0, 1)),
        "interesse": float(np.clip((inter - 0.08) / 0.25, 0, 1)) if inter is not None else 0.5,
        "manobra": float(c_man),
    }
    bruto = {"estabilidade": -tremor, "suavidade": -acel, "foco": foco, "exposicao": expo, "contraste": contr,
             "cor": cor, "interesse": inter if inter is not None else 0.0, "manobra": c_man}
    met = {
        "brilho": round(luma, 1), "contraste": round(contr, 1), "cor": round(cor, 1),
        "tremor_pct": round(tremor, 3), "velocidade_pct_s": round(vel, 1), "aceleracao_pct_s2": round(acel, 1),
        "nitidez": round(nit, 1), "foco": round(foco, 2), "estouro_pct": round(100 * estouro, 2),
        "empastado_pct": round(100 * empastado, 2),
        "interesse": round(inter, 3) if inter is not None else None,
        "manobra": nome_man + (" rápido" if rapido else ""), "energia": round(energia, 2),
        "fonte_movimento": "telemetria" if s["tel"] is not None else "imagem",
    }
    if "fluxo_x" in s:  # sentido do movimento na tela (continuidade entre planos na montagem)
        met.update({"fluxo_x": round(float(np.mean(s["fluxo_x"][sl])), 1),
                    "fluxo_y": round(float(np.mean(s["fluxo_y"][sl])), 1),
                    "zoom": round(float(np.mean(s["zoom"][sl])), 1)})
    tl = s["tel"]
    if tl is not None:
        met.update({
            "velocidade_m_s": round(float(np.mean(tl["vel"][sl])), 1),
            "altura_m": round(float(np.mean(tl["altura"][sl])), 1),
            "giro_graus_s": round(float(np.mean(np.abs(tl["giro"][sl]))), 1),
            "angular_graus_s": round(float(np.mean(tl["angular"][sl])), 1),
            "gimbal_graus": round(float(np.mean(tl["gimbal"][sl])), 0),
            "gimbal_max": round(float(np.max(tl["gimbal"][sl])), 0),   # o mais levantado: reto para baixo? (girar.py)
            "kelvin": round(float(np.median(tl["kelvin"][sl])), 0),
            "iso": round(float(np.max(tl["iso"][sl])), 0),
        })
    return comp, bruto, met


def nota_de(comp: dict, dur: float, pesos: dict) -> float:
    w = pesos["pesos"]
    tot = sum(w.values()) or 1.0
    base = sum(w[k] * comp.get(k, 0.5) for k in w) / tot
    return round(float(10 * base * (0.85 + 0.15 * min(dur / pesos.get("duracao_cheia_s", 6.0), 1))), 1)


def relativizar(cenas: list[Cena], pesos: dict) -> None:
    """Nota v2: mistura cada componente com a posição da cena entre as aprovadas do próprio voo
    (percentil), na proporção de pesos["relativo"]. Separa as boas quando todas medem parecido."""
    pop = [c for c in cenas if c.selecionada and "bruto" in c.metricas]
    if len(pop) < 3:
        return
    mix = pesos.get("relativo", {})
    ordenados = {k: np.sort([c.metricas["bruto"][k] for c in pop]) for k in mix}
    for c in cenas:
        br = c.metricas.get("bruto")
        if not br:
            continue
        comp = dict(c.metricas["componentes"])
        for k, m in mix.items():
            if m <= 0 or k not in comp:
                continue
            xs = ordenados[k]
            rel = (np.searchsorted(xs, br[k], "left") + np.searchsorted(xs, br[k], "right")) / (2 * len(xs))
            comp[k] = (1 - m) * comp[k] + m * float(rel)
        c.metricas["componentes"] = {k: round(v, 2) for k, v in comp.items()}
        c.nota = nota_de(comp, c.duracao, pesos)


def _alertas(info: midia.InfoVideo, s: dict, hiperlapse_: bool = False) -> list[str]:
    """Avisos de captação deste arquivo (para o relatório do voo). Num hiperlapse, duração e giros são do tempo
    acelerado: só valem o branco e o ISO."""
    out = []
    if info.duracao < 5 and not hiperlapse_:
        out.append(f"take curto ({info.duracao:.1f} s)")
    tl = s["tel"]
    if tl is None:
        return out
    k = tl["kelvin"][tl["kelvin"] > 0]
    if len(k) and k.max() - k.min() >= 250:
        out.append(f"balanço de branco automático variando ({k.min():.0f}–{k.max():.0f} K)")
    if len(tl["iso"]) and tl["iso"].max() > 400:
        out.append(f"ISO alto ({tl['iso'].max():.0f})")
    if hiperlapse_:
        return out
    if len(tl["giro"]) and np.abs(tl["giro"]).max() >= 40:
        out.append(f"giro rápido ({np.abs(tl['giro']).max():.0f}°/s)")
    if len(tl["tilt"]) and np.abs(tl["tilt"]).max() >= 20:
        out.append(f"gimbal rápido ({np.abs(tl['tilt']).max():.0f}°/s)")
    return out


def _como_hiperlapse(s: dict) -> None:
    """Num hiperlapse o tempo está acelerado: cada segundo de vídeo são dezenas de segundos de céu. Nuvem correndo
    não é movimento rápido nem solavanco, e o tipo de plano é um só."""
    s["manobra"] = np.full(len(s["t"]), _COD["hiperlapse"], np.int16)
    s["rapido"] = np.zeros(len(s["t"]), bool)
    for k in ("rapido", "solavanco"):
        s["flags"][k] = np.zeros(len(s["t"]), bool)


def avaliar(info: midia.InfoVideo, dados: dict, p: Parametros, lim: dict | None = None,
            manuais: list[dict] | None = None, tel: dict | None = None,
            pesos: dict | None = None, nome: str | None = None,
            hiperlapse_: dict | None = None) -> tuple[list[Cena], dict]:
    """Transforma as medições de um arquivo em trechos selecionados/descartados. `lim` = limites de
    tremor/solavanco do voo (limites_voo); `manuais` = cenas deste arquivo mexidas à mão numa triagem
    anterior (mantidas como estão); `tel` = telemetria do arquivo; `nome` = o take como o voo o chama (padrão: o
    nome do arquivo); `hiperlapse_` = o resumo do hiperlapse, se o take é um (sem corte das pontas nem divisão por
    manobra)."""
    pesos = pesos or carregar_pesos()
    s = series(dados, p, lim, tel)
    if hiperlapse_ is not None:
        _como_hiperlapse(s)
    t, fa = s["t"], s["fa"]
    n = len(t)
    nome = nome or info.caminho.name
    if n == 0:
        return [], {"arquivo": nome, "erro": "sem frames"}

    if hiperlapse_ is not None:  # as fotos já são o trecho escolhido: nada de decolagem, arranque ou parada
        ci, cf, motivo_ci, motivo_cf = 0.0, 0.0, "", ""
    else:
        ci, cf, motivo_ci, motivo_cf = cortes_pontas(s, info.duracao, p)
    dentro = (t >= ci) & (t < info.duracao - cf)
    qual = _qualidade_frames(dados, s, p)

    folga = int(round(p.folga * fa))
    flags = {k: _dilatar(v, folga) for k, v in s["flags"].items()}
    ruim = np.zeros(n, bool)
    for v in flags.values():
        ruim |= v

    # limites de cena (PySceneDetect) e mudanças de manobra -> índices onde quebrar os trechos
    quebra = np.zeros(n, bool)
    for c in dados["cortes"]:
        k = int(np.searchsorted(t, c))
        if 0 < k < n:
            quebra[k] = True
    trocas_manobra = []
    idx_dentro = np.flatnonzero(dentro)
    if p.manobra_min > 0 and len(idx_dentro) and hiperlapse_ is None:
        a0 = int(idx_dentro[0])
        for k in segmentos_manobra(s["manobra"][a0:int(idx_dentro[-1]) + 1], fa, p.manobra_min):
            quebra[a0 + k] = True
            trocas_manobra.append(round(float(t[a0 + k]), 2))

    def tempo(k: int) -> float:
        return round(float(t[k]) if k < n else float(min(info.duracao, t[-1] + 1 / fa)), 2)

    cenas: list[Cena] = []
    passo_curva = max(1, int(round(PASSO_CURVA * fa)))

    def adicionar(a: int, b: int, ok: bool, motivo: str) -> Cena:
        comp, bruto, met = _componentes(dados, s, a, b, pesos)
        met["componentes"] = {k: round(v, 2) for k, v in comp.items()}
        met["bruto"] = {k: round(float(v), 4) for k, v in bruto.items()}
        dur = tempo(b) - tempo(a)
        # média por janela de PASSO_CURVA s; também nas descartadas (se você reativar, a montagem usa)
        curva = [round(float(qual[k:min(k + passo_curva, b)].mean()), 2) for k in range(a, b, passo_curva)]
        c = Cena(id="", arquivo=nome, inicio=tempo(a), fim=tempo(b),
                 duracao=round(dur, 2), orientacao=info.orientacao,
                 selecionada=ok, nota=nota_de(comp, dur, pesos), motivo=motivo, metricas=met,
                 curva_t0=tempo(a), curva=curva, manobra=met["manobra"])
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
        c.estrela, c.nunca = bool(m.get("estrela")), bool(m.get("nunca"))

    cenas.sort(key=lambda c: c.inicio)
    resumo_arq = {
        "arquivo": nome,
        "duracao": round(info.duracao, 2),
        "orientacao": info.orientacao,
        "resolucao": f"{info.largura_exib}x{info.altura_exib}",
        "fps": round(info.fps, 3),
        "codec": info.codec,
        "cortes_de_cena": [round(c, 2) for c in dados["cortes"]],
        "trocas_de_manobra": trocas_manobra,
        "descartado_inicio": round(ci, 2),
        "descartado_fim": round(cf, 2),
        "motivo_inicio": motivo_ci,
        "motivo_fim": motivo_cf,
        "alertas": _alertas(info, s, hiperlapse_ is not None),
    }
    if hiperlapse_ is not None:
        resumo_arq["hiperlapse"] = hiperlapse_
    tl = s["tel"]
    if tl is not None:
        lat, lon = tl["lat"], tl["lon"]
        resumo_arq["telemetria"] = {
            "modelo": (tel or {}).get("info", {}).get("modelo", ""),
            "lat": round(float(np.nanmean(lat)), 5) if np.isfinite(lat).any() else None,
            "lon": round(float(np.nanmean(lon)), 5) if np.isfinite(lon).any() else None,
            "altura_max_m": round(float(np.max(tl["altura"])), 1),
            "velocidade_max_m_s": round(float(np.max(tl["vel"])), 1),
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
                anterior: dict | None = None, manter_manuais: bool = True,
                tels: dict[str, dict | None] | None = None,
                pesos: dict | None = None,
                hiperlapses: dict[str, dict] | None = None) -> tuple[list[Cena], list[dict], dict]:
    """Medições de todos os arquivos (por nome, na ordem do voo) -> cenas com nota e IDs estáveis.
    Só cálculo, sem ler vídeo: a triagem, o laboratório e os testes passam por aqui.
    `tels` = telemetria por arquivo (telemetria.carregar); `pesos` = pesos da nota (carregar_pesos);
    `hiperlapses` = resumo de cada take que é um hiperlapse (pasta de fotos), por nome."""
    tels = tels or {}
    hiperlapses = hiperlapses or {}
    pesos = pesos or carregar_pesos()
    # limites de tremor/solavanco pelo normal do próprio voo (sem os hiperlapses, onde o céu corre e não é o drone)
    lim = limites_voo([series(d, p) for n, d in resultados.items() if len(d["t"]) and n not in hiperlapses], p)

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
        cs, resumo = avaliar(info, resultados[nome], p, lim, manuais.get(nome), tels.get(nome), pesos, nome,
                             hiperlapses.get(nome))
        cenas.extend(cs)
        arquivos.append(resumo)

    relativizar(cenas, pesos)
    proximo_id, ids_mantidos = atribuir_ids(cenas, anterior)
    return cenas, arquivos, {"proximo_id": proximo_id, "ids_mantidos": ids_mantidos,
                             "manuais_antes": sum(len(v) for v in manuais.values()),
                             "manuais_mantidas": sum(1 for c in cenas if c.manual), "limites": lim}


def resumo_alertas(arquivos: list[dict]) -> list[str]:
    """Alertas de captação do voo, agrupados (ex.: "balanço de branco automático variando: 12 takes")."""
    grupos: dict[str, list[str]] = {}
    for a in arquivos:
        for al in a.get("alertas", []):
            grupos.setdefault(al.split(" (")[0], []).append(midia.nome_curto(a["arquivo"]))
    return [f"{k}: {len(v)} take{'s' if len(v) > 1 else ''} ({', '.join(v[:6])}{'…' if len(v) > 6 else ''})"
            for k, v in sorted(grupos.items(), key=lambda kv: -len(kv[1]))]


def local_do_voo(arquivos: list[dict]) -> dict | None:
    """Posição média do voo pelo GPS da telemetria (para título/local automático no futuro)."""
    pts = [(a["telemetria"]["lat"], a["telemetria"]["lon"]) for a in arquivos
           if (a.get("telemetria") or {}).get("lat") is not None]
    if not pts:
        return None
    return {"lat": round(float(np.mean([p[0] for p in pts])), 5), "lon": round(float(np.mean([p[1] for p in pts])), 5)}


def jobs_padrao() -> int:
    """Arquivos analisados em paralelo: 2 a 4, pelo número de núcleos (o decodificador de vídeo da GPU
    é dividido entre eles, então mais que isso não acelera)."""
    return max(2, min(4, (os.cpu_count() or 4) // 4))


def executar(pasta: Path, p: Parametros, jobs: int = 0, decodificador: str = "auto",
             manter_manuais: bool = True) -> Path:
    from . import contato

    pasta = pasta.resolve()
    if not pasta.is_dir():
        raise midia.ErroMidia(f"pasta não encontrada: {pasta}")
    midia.exigir_ffmpeg()
    videos = midia.listar_videos(pasta)
    hls = hiperlapse.listar(pasta)
    if not videos and not hls:
        dica = (": esta pasta é um hiperlapse; abra a pasta de cima, que tem esta como subpasta"
                if hiperlapse.eh_hiperlapse(pasta) else "")
        raise midia.ErroMidia(f"nenhum vídeo (.mp4/.mov) nem hiperlapse (pasta de fotos HYPERLAPSE_*.JPG) em {pasta}{dica}")

    saida = pasta / midia.PASTA_SAIDA / "triagem"
    dir_cache = saida / "cache"
    dir_thumbs = saida / "miniaturas"
    dir_cache.mkdir(parents=True, exist_ok=True)

    print(f"{len(videos)} vídeos" + (f" e {len(hls)} hiperlapse{'s' if len(hls) > 1 else ''}" if hls else "")
          + f" em {pasta}", flush=True)
    # hiperlapse: a pasta de fotos vira vídeo (só os que faltam ou mudaram). Se a duração mudou, as cenas e os
    # planos que já usavam o hiperlapse são levados para a mesma foto (ver hiperlapse.reescalar)
    frac_hl = 0.0
    if hls:
        pendentes = [n for n in hls if not hiperlapse.atualizado(pasta, n)]
        frac_hl = 0.6 if pendentes else 0.0
        for n in hiperlapse.garantir(pasta, pendentes,
                                     lambda f, n: progresso.evento(frac_hl * f, "hiperlapse", nome=n)):
            print(f"  hiperlapse {n}: vídeo pronto ({hiperlapse.render_feito(pasta, n)['duracao']:.1f} s)", flush=True)
        try:
            for n, (antes, agora) in hiperlapse.reescalar(pasta, hls).items():
                print(f"  hiperlapse {n}: duração {antes:.1f} -> {agora:.1f} s; cenas e planos levados para as "
                      "mesmas fotos", flush=True)
        except (OSError, ValueError, midia.ErroMidia) as e:
            print(f"AVISO: não consegui ajustar as cenas do hiperlapse à nova duração: {e}", file=sys.stderr)
    takes = videos + [pasta / n for n in hls]
    # um arquivo corrompido (cópia interrompida, cartão com defeito) não derruba a triagem do voo inteiro
    infos: dict[Path, midia.InfoVideo] = {}
    ignorados: list[dict] = []
    for v in takes:
        try:
            infos[v] = midia.probe(midia.caminho_take(pasta, v.name))
        except midia.ErroMidia as e:
            ignorados.append({"arquivo": v.name, "erro": str(e).splitlines()[0]})
    if ignorados:
        print(f"AVISO: {len(ignorados)} arquivo(s) ilegível(is) ficam de fora "
              "(provavelmente corrompidos; confira a cópia do cartão):", file=sys.stderr)
        for i in ignorados:
            print(f"  - {i['arquivo']}", file=sys.stderr)
    videos = [v for v in takes if v in infos]
    if not videos:
        raise midia.ErroMidia(f"nenhum vídeo legível em {pasta}")
    resumo_hl = {v.name: hiperlapse.resumo_triagem(pasta, v.name) for v in videos if v.name in hls}
    guardados = melhores.hiperlapses(pasta)  # na biblioteca dos melhores, um hiperlapse é um vídeo como os outros
    resumo_hl.update((v.name, guardados[v.name]) for v in videos if v.name in guardados)

    metodo = decodificador if decodificador != "auto" else midia.escolher_decodificador(infos[videos[0]].caminho)
    jobs = jobs if jobs and jobs > 0 else jobs_padrao()
    print(f"decodificação: {metodo} | análise a ~{FPS_ALVO:g} fps, {LADO_ANALISE}px | jobs: {jobs}")

    resultados: dict[Path, dict] = {}
    tels: dict[str, dict | None] = {}
    biblioteca = melhores.eh(pasta)
    t0 = time.time()

    def tarefa(v: Path):
        if v.name in hls:  # hiperlapse: a telemetria vem das fotos, e não há cortes de cena
            tel = hiperlapse.telemetria(pasta, v.name)
            telemetria.gravar_cache(infos[v].caminho, dir_cache, tel)
            tels[v.name] = tel
            return v, analisar(infos[v], dir_cache, metodo, p.limiar_cena, detectar_cortes=False)
        tel = telemetria.carregar(v, dir_cache)  # segundos; sem a trilha da DJI = None
        tels[v.name] = tel
        # dentro de um take original do drone não há cortes de cena: o PySceneDetect só roda sem telemetria
        return v, analisar(infos[v], dir_cache, metodo, p.limiar_cena, 
                           detectar_cortes=tel is None and not biblioteca)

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
            progresso.evento(frac_hl + (0.9 - frac_hl) * k / len(videos), "analise", feitos=k, total=len(videos))

    arq_json = projeto.arq_triagem(pasta)
    arq_json.parent.mkdir(parents=True, exist_ok=True)
    anterior = None
    avisos: list[str] = []
    try:
        anterior = projeto.ler_triagem(pasta, avisos)
    except midia.ErroMidia as e:
        print(f"AVISO: {e}; começando do zero", file=sys.stderr)
    if avisos:
        print("AVISO: o triagem.json estava ilegível; as suas escolhas vieram da cópia da triagem anterior",
              file=sys.stderr)
    # na biblioteca dos melhores, cada take novo entra inteiro, como escolha sua
    anterior = melhores.completar(pasta, anterior, {v.name: infos[v].duracao for v in resultados})

    cenas, arquivos, ids = avaliar_voo({v.name: infos[v] for v in videos},
                                       {v.name: d for v, d in resultados.items()}, p, anterior, manter_manuais,
                                       tels, hiperlapses=resumo_hl)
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
        "versao_nota": VERSAO_NOTA,
        "limites": ids["limites"],
        "proximo_id": proximo_id,
        "resumo": {
            "arquivos": len(videos),
            "duracao_total_s": round(sum(i.duracao for i in infos.values()), 1),
            "cenas_selecionadas": len(sel),
            "duracao_selecionada_s": round(sum(c.duracao for c in sel), 1),
            "cenas_descartadas": len(cenas) - len(sel),
            "cenas_manuais": n_mantidas,
            "estrelas": sum(1 for c in cenas if c.estrela),
        },
        "alertas": [] if biblioteca else resumo_alertas(arquivos),  # captação de voos antigos: nada a fazer
        "local": None if biblioteca else local_do_voo(arquivos),  # a média de vários voos não é um lugar
        "cenas": [asdict(c) for c in cenas],
        "arquivos": arquivos,
        "ignorados": ignorados,
    }
    if projeto.triagem_valida(projeto.ler_json_ou_nada(arq_json)):  # a ilegível não toma o lugar da cópia boa
        projeto.em_uso(lambda: os.replace(arq_json, arq_json.with_name("triagem.anterior.json")))
    tmp = arq_json.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    projeto.em_uso(lambda: os.replace(tmp, arq_json))

    projeto.preparar(pasta)  # o LEIA-ME das pastas recém-criadas
    arq_folha = saida / "contact_sheet.jpg"
    contato.gerar(doc, saida, arq_folha,
                  lambda arq, tt: _miniatura_mais_proxima(dir_cache / Path(arq).stem, tt))

    r = doc["resumo"]
    print(f"\n{r['cenas_selecionadas']} cenas selecionadas ({r['duracao_selecionada_s']}s de "
          f"{r['duracao_total_s']}s), {r['cenas_descartadas']} descartadas — {time.time() - t0:.0f}s")
    lim = ids["limites"]
    print(f"limites do voo: tremor {lim['tremor']:g}% · solavanco {lim['acel']:g}%/s²"
          + (" (adaptados ao voo)" if lim.get("adaptativo") else ""))
    manobras: dict[str, int] = {}
    for c in sel:
        manobras[c.manobra] = manobras.get(c.manobra, 0) + 1
    if manobras:
        print("manobras: " + ", ".join(f"{k} {v}" for k, v in sorted(manobras.items(), key=lambda kv: -kv[1])))
    for al in doc["alertas"]:
        print(f"alerta: {al}")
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
