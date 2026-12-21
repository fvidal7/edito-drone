"""Hiperlapse da DJI: a pasta de fotos (HYPERLAPSE_0001.JPG…) vira um take do voo.

O Mini 4 Pro salva cada hiperlapse como uma pasta de fotos, uma a cada 2 s (ou o intervalo escolhido no app). Uma
subpasta do voo com essas fotos entra na triagem como um take que se chama como a pasta ("001_0094"). O vídeo dele
é montado aqui, em <voo>/_saida/hiperlapse/<pasta>.mp4, e refeito a partir das fotos quando falta ou quando as
escolhas mudam. As escolhas de cada hiperlapse ficam em <voo>/_edicao/hiperlapse.json.

O vídeo sai na resolução das fotos (até 4096 px no lado maior), a 30 fps. A régua é o vídeo que o próprio drone faz
das mesmas fotos (3840x2160, uma foto por quadro):
- uma foto por quadro, como no drone; mais lento só se a pessoa pedir ou se ficasse curto demais para a montagem;
- estabilização: com o drone parado, cada foto é alinhada direto à do meio por um modelo da câmera (o gimbal gira um
  pouco e o drone balança sobre um chão plano; o céu só gira). Com ele andando, o caminho medido foto a foto é
  suavizado. O que se mede é o que não se move: abaixo do horizonte, achado pela inclinação do gimbal. Um corte fixo
  nas bordas, o menor possível, esconde a correção;
- cintilação: os tons de cada foto (do preto ao branco, em cada cor) passam a seguir uma curva suave no tempo. Uma ou
  duas fotos bem mais claras que as vizinhas (um raio) ficam fora da conta e continuam lá;
- quadros intermediários: os detalhes vêm de UMA foto só, levada pelo fluxo óptico. Misturar as duas borra, e a
  nitidez passa a pulsar de um quadro para o outro;
- nitidez realçada como a do drone, poupando o ruído do céu, e compressão que não transforma as nuvens em blocos.

Tudo o que é lido das fotos fica guardado em _saida/hiperlapse/<pasta>.fotos.json, e o que o vídeo usou em
<pasta>.json (refazer só quando as fotos, as escolhas ou VERSAO mudam).
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from . import faixas, midia, projeto

PADRAO_FOTO = re.compile(r"^HYPERLAPSE_(\d+)\.jpe?g$", re.I)
MIN_FOTOS = 10            # menos que isso não é um hiperlapse (nem 1 s de vídeo)
FPS = 30
QUADROS = (1, 2, 3, 4)    # quadros de vídeo por foto (1 = só as fotos; 2 = um intermediário entre cada par…)
DUR_ALVO = 2.0            # s: o padrão é o menor número de quadros por foto que dê pelo menos isto (a triagem
                          # descarta cenas mais curtas); com 60 fotos ou mais, é uma foto por quadro
LADO_MAX = 4096           # px: fotos maiores são reduzidas (HEVC por hardware e o resto do programa)
ZOOM_MAX = 1.10           # corte máximo para esconder a estabilização; passou disso, suaviza em vez de travar
SIGMA_CAMINHO = 5.0       # fotos: suavização do caminho com o drone andando
SIGMA_CAMERA = 3.0        # fotos: suavização dos tons (tira a cintilação)
TOM_MAX = 20.0            # níveis (de 255): o máximo que a correção da cintilação muda um tom
LIMITE_CLARAO = 0.06      # log do brilho (~6%): foto isolada mais clara ou escura que isso é um clarão (raio)
NITIDEZ = 0.55            # realce de nitidez (raio de 1,1 px): deixa como a do vídeo do drone…
NITIDEZ_LIMIAR = 3.0      # …sem realçar o que varia menos que isto (níveis), que é o ruído do céu
VERSAO = 5                # mude quando a montagem do vídeo mudar: os vídeos são refeitos na próxima triagem
ARQ_OPCOES = "hiperlapse.json"  # dentro da _edicao
PADRAO_OPCOES = {"quadros_por_foto": None, "estabilizar": True, "corrigir_camera": True}


# --------------------------------------------------------------------------- achar

def fotos(d: Path) -> list[Path]:
    """Fotos de um hiperlapse da DJI na pasta, na ordem do número."""
    try:
        fs = [f for f in Path(d).iterdir() if PADRAO_FOTO.match(f.name) and f.is_file()]
    except OSError:
        return []
    return sorted(fs, key=lambda f: int(PADRAO_FOTO.match(f.name).group(1)))


def eh_hiperlapse(d: Path) -> bool:
    d = Path(d)
    return d.is_dir() and not d.name.startswith((".", "_")) and len(fotos(d)) >= MIN_FOTOS


def listar(pasta: Path) -> list[str]:
    """Subpastas do voo que são hiperlapses, em ordem natural (as _saida/_edicao ficam de fora)."""
    try:
        subs = [d for d in Path(pasta).iterdir() if not d.name.startswith((".", "_")) and d.is_dir()]
    except OSError:
        return []
    return sorted((d.name for d in subs if eh_hiperlapse(d)), key=midia.chave_natural)


def eh_take(pasta: Path, arquivo: str) -> bool:
    """O take `arquivo` do voo é um hiperlapse (uma pasta de fotos)?"""
    return (Path(pasta) / arquivo).is_dir()


def video(pasta: Path, nome: str) -> Path:
    """Onde fica o vídeo do hiperlapse (o mesmo que midia.caminho_take devolve para a pasta de fotos)."""
    return Path(pasta) / midia.PASTA_SAIDA / midia.PASTA_HIPERLAPSE / f"{nome}.mp4"


def _arq_meta(pasta: Path, nome: str) -> Path:
    return video(pasta, nome).with_suffix(".json")


def _arq_fotos(pasta: Path, nome: str) -> Path:
    return video(pasta, nome).with_name(f"{nome}.fotos.json")


# --------------------------------------------------------------------------- dados das fotos

_XMP = re.compile(rb'drone-dji:(\w+)="([^"]*)"')
_NUM_XMP = {"GpsLatitude": "lat", "GpsLongitude": "lon", "RelativeAltitude": "altura",
            "GimbalPitchDegree": "g_incl", "GimbalRollDegree": "g_rol", "GimbalYawDegree": "g_rumo",
            "FlightPitchDegree": "a_incl", "FlightRollDegree": "a_rol", "FlightYawDegree": "a_rumo",
            "FlightXSpeed": "vn", "FlightYSpeed": "ve", "FlightZSpeed": "vd", "WhiteBalanceCCT": "kelvin"}


def _num(v) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def ler_foto(arq: Path) -> dict:
    """Hora, exposição, tamanho e o XMP da DJI (GPS, gimbal, aeronave, velocidade, temperatura de cor) de uma foto.
    Campo que a foto não tem fica None."""
    from PIL import Image

    with Image.open(arq) as im:
        largura, altura = im.size
        ex = im.getexif()
    sub = ex.get_ifd(0x8769)
    if ex.get(0x0112, 1) in (5, 6, 7, 8):  # foto deitada no arquivo: o OpenCV gira ao ler
        largura, altura = altura, largura
    t_exp, iso, f = _num(sub.get(0x829A)), _num(sub.get(0x8827)), _num(sub.get(0x829D))
    hora = sub.get(0x9003) or ex.get(0x0132)
    try:
        hora = datetime.strptime(str(hora).strip("\x00 "), "%Y:%m:%d %H:%M:%S").isoformat()
    except ValueError:
        hora = None
    with open(arq, "rb") as fh:
        cab = fh.read(256 * 1024)  # o XMP da DJI fica no começo do arquivo
    xmp = {k.decode(): v.decode("utf-8", "replace") for k, v in _XMP.findall(cab)}
    st = arq.stat()
    d = {"nome": arq.name, "tamanho": st.st_size, "mtime": int(st.st_mtime), "largura_px": largura, "altura_px": altura,
         "hora": hora, "t_exp": t_exp, "iso": iso, "f": f, "foco35": _num(sub.get(0xA405)),
         "modelo": xmp.get("ProductName") or str(ex.get(0x0110) or "").strip("\x00 ")}
    d["ev"] = round(math.log2(t_exp * iso / f ** 2), 4) if t_exp and iso and f else None
    for k, nome in _NUM_XMP.items():
        d[nome] = _num(xmp.get(k))
    return d


def metadados(pasta: Path, nome: str) -> list[dict]:
    """ler_foto de cada foto do hiperlapse, guardado em _saida/hiperlapse/<nome>.fotos.json (relê só as que mudaram)."""
    fs = fotos(Path(pasta) / nome)
    arq = _arq_fotos(pasta, nome)
    antigos = {}
    try:
        doc = json.loads(arq.read_text(encoding="utf-8"))
        if doc.get("versao") == VERSAO:
            antigos = {d["nome"]: d for d in doc.get("fotos", [])}
    except (OSError, ValueError):
        pass
    out, mudou = [], len(antigos) != len(fs)
    for f in fs:
        st = f.stat()
        d = antigos.get(f.name)
        if d is None or d["tamanho"] != st.st_size or d["mtime"] != int(st.st_mtime):
            d, mudou = ler_foto(f), True
        out.append(d)
    if mudou:
        try:
            arq.parent.mkdir(parents=True, exist_ok=True)
            arq.write_text(json.dumps({"versao": VERSAO, "fotos": out}, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass  # sem cache, lê de novo da próxima vez
    return out


def intervalo(meta: list[dict]) -> float | None:
    """Segundos entre uma foto e a seguinte, pelo relógio das fotos (que só tem segundos inteiros)."""
    horas = [datetime.fromisoformat(d["hora"]) for d in meta if d.get("hora")]
    if len(horas) < 2:
        return None
    total = (horas[-1] - horas[0]).total_seconds()
    return round(total / (len(horas) - 1), 2) if total > 0 else None


def _assinatura(meta: list[dict]) -> str:
    h = hashlib.sha1()
    for d in meta:
        h.update(f"{d['nome']}|{d['tamanho']}|{d['mtime']};".encode())
    return h.hexdigest()[:16]


# --------------------------------------------------------------------------- escolhas

def duracao(n_fotos: int, k: int) -> float:
    """Segundos de vídeo com `k` quadros por foto: as fotos e os intermediários entre elas, a FPS."""
    return round(((max(n_fotos, 1) - 1) * k + 1) / FPS, 2)


def quadros_auto(n_fotos: int) -> int:
    for k in QUADROS:
        if duracao(n_fotos, k) >= DUR_ALVO:
            return k
    return QUADROS[-1]


def _arq_opcoes(pasta: Path) -> Path:
    return projeto.dir_edicao(pasta) / ARQ_OPCOES


def opcoes(pasta: Path, nome: str, n_fotos: int | None = None) -> dict:
    """Escolhas do hiperlapse, com o padrão no que falta. Com `n_fotos`, "quadros_por_foto" já vem resolvido (o
    automático vira um número) e "automatico" diz se foi escolha sua."""
    doc = projeto.ler_json_ou_nada(_arq_opcoes(pasta)) or {}
    o = {**PADRAO_OPCOES, **{k: v for k, v in (doc.get(nome) or {}).items() if k in PADRAO_OPCOES}}
    if n_fotos is not None:
        o["automatico"] = o["quadros_por_foto"] not in QUADROS
        if o["automatico"]:
            o["quadros_por_foto"] = quadros_auto(n_fotos)
    return o


def salvar_opcoes(pasta: Path, nome: str, mudancas: dict) -> dict:
    """Grava escolhas de um hiperlapse (só as conhecidas e válidas). `quadros_por_foto` None = automático."""
    if not eh_hiperlapse(Path(pasta) / nome):
        raise midia.ErroMidia(f"hiperlapse não encontrado: {nome}")
    arq = _arq_opcoes(pasta)
    doc = projeto.ler_json_ou_nada(arq) or {}
    atual = {k: v for k, v in (doc.get(nome) or {}).items() if k in PADRAO_OPCOES}
    for k, v in mudancas.items():
        if k == "quadros_por_foto":
            if v not in (None, *QUADROS):
                raise ValueError(f"quadros por foto: de 1 a {QUADROS[-1]}, ou automático")
            atual[k] = v
        elif k in ("estabilizar", "corrigir_camera"):
            if not isinstance(v, bool):
                raise ValueError(f"{k}: sim ou não")
            atual[k] = v
    doc[nome] = atual
    projeto.gravar_json(arq, doc)
    return opcoes(pasta, nome)


def _efetivas(pasta: Path, nome: str, n_fotos: int) -> dict:
    o = opcoes(pasta, nome, n_fotos)
    return {k: o[k] for k in ("quadros_por_foto", "estabilizar", "corrigir_camera")}


def render_feito(pasta: Path, nome: str) -> dict | None:
    """O que o vídeo atual usou (quadros por foto, estabilização, corte…), ou None se não há vídeo."""
    if not video(pasta, nome).is_file():
        return None
    return projeto.ler_json_ou_nada(_arq_meta(pasta, nome))


def atualizado(pasta: Path, nome: str, meta: list[dict] | None = None) -> bool:
    """O vídeo existe e foi feito com estas fotos, estas escolhas e esta versão da montagem?"""
    feito = render_feito(pasta, nome)
    if not feito:
        return False
    meta = meta if meta is not None else metadados(pasta, nome)
    return (feito.get("versao") == VERSAO and feito.get("fotos") == _assinatura(meta)
            and feito.get("opcoes") == _efetivas(pasta, nome, len(meta)))


def resumo(pasta: Path, nome: str) -> dict:
    """Para a tela: fotos, intervalo, tempo real, escolhas, durações possíveis e o estado do vídeo."""
    meta = metadados(pasta, nome)
    n = len(meta)
    o = opcoes(pasta, nome, n)
    iv = intervalo(meta)
    feito = render_feito(pasta, nome) or {}
    return {"nome": nome, "fotos": n, "intervalo_s": iv, "tempo_real_s": round(iv * (n - 1), 1) if iv else None,
            "largura": meta[0]["largura_px"] if meta else None, "altura": meta[0]["altura_px"] if meta else None,
            "opcoes": o, "duracoes": {str(k): duracao(n, k) for k in QUADROS}, "quadros_auto": quadros_auto(n),
            "pronto": atualizado(pasta, nome, meta), "duracao_s": feito.get("duracao"),
            "estabilizacao": feito.get("estabilizacao"), "zoom": feito.get("zoom"),
            "camera": feito.get("camera")}


def resumo_triagem(pasta: Path, nome: str) -> dict:
    """O que a triagem guarda do hiperlapse no resumo do arquivo (para o laboratório e a tela saberem o que é)."""
    feito = render_feito(pasta, nome) or {}
    return {"fotos": feito.get("n_fotos"), "intervalo_s": feito.get("intervalo_s"),
            "quadros_por_foto": (feito.get("opcoes") or {}).get("quadros_por_foto"),
            "estabilizacao": (feito.get("estabilizacao") or {}).get("modo"), "zoom": feito.get("zoom")}


def _arqs_planos(pasta: Path) -> list[Path]:
    """Storyboards do voo e dos recortes (só os que existem)."""
    ed = Path(pasta) / midia.PASTA_EDICAO
    return sorted(ed.glob("planos/*.json")) + sorted(ed.glob(f"{projeto.PASTA_RECORTES}/*/planos/*.json"))


def reescalar(pasta: Path, nomes: list[str]) -> dict[str, tuple[float, float]]:
    """Mudou a duração de um hiperlapse (outro número de quadros por foto): as cenas da triagem e os planos dos
    storyboards que usavam o vídeo antigo são levados para os mesmos instantes do vídeo novo, isto é, para as
    mesmas fotos. Assim os IDs, as escolhas à mão e os storyboards continuam valendo. Devolve {nome: (antes,
    agora)} dos que mudaram."""
    pasta = Path(pasta)
    doc = projeto.ler_triagem(pasta)
    if not doc:
        return {}
    mudou: dict[str, tuple[float, float]] = {}
    for nome in nomes:
        antes = projeto.duracao_arquivo(doc, nome)
        agora = (render_feito(pasta, nome) or {}).get("duracao")
        if antes and agora and abs(antes - agora) > 0.02:
            mudou[nome] = (float(antes), float(agora))
    if not mudou:
        return {}

    def escala(x, f: float) -> float:
        return round(float(x) * f, 3)

    for c in doc.get("cenas", []):
        if c.get("arquivo") in mudou:
            a, b = mudou[c["arquivo"]]
            f = b / a
            c["inicio"], c["fim"] = escala(c["inicio"], f), min(escala(c["fim"], f), b)
            c["duracao"] = round(c["fim"] - c["inicio"], 3)
            if "curva_t0" in c:
                c["curva_t0"] = escala(c["curva_t0"], f)
    for a in doc.get("arquivos", []):
        if a.get("arquivo") in mudou:
            a["duracao"] = mudou[a["arquivo"]][1]
    projeto.salvar_triagem(pasta, doc)
    for arq in _arqs_planos(pasta):
        sb = projeto.ler_json_ou_nada(arq)
        if not sb or not isinstance(sb.get("planos"), list):
            continue
        tocou = False
        for p in faixas.todas(sb["planos"]):
            if p.get("arquivo") in mudou and "inicio_fonte" in p:
                a, b = mudou[p["arquivo"]]
                p["inicio_fonte"] = escala(p["inicio_fonte"], b / a)
                tocou = True
        if tocou:
            projeto.gravar_json(arq, sb)
    return mudou


# --------------------------------------------------------------------------- estabilização

def _par(x: float) -> int:
    return max(2, int(round(x / 2)) * 2)


def _tamanho(meta: list[dict]) -> tuple[int, int]:
    w, h = int(meta[0]["largura_px"]), int(meta[0]["altura_px"])
    e = min(1.0, LADO_MAX / max(w, h))
    return _par(w * e), _par(h * e)


def linha_horizonte(g_incl: float | None, altura: int, diag: float, foco35: float | None) -> float | None:
    """Linha (px a partir do topo) onde fica o horizonte, pela inclinação do gimbal (positivo = olhando para cima),
    ou None sem a inclinação. A distância focal em pixels sai da equivalente em 35 mm (diagonal de 43,27 mm)."""
    if g_incl is None:
        return None
    f_px = diag * (foco35 or 24.0) / 43.27
    return altura / 2 + f_px * math.tan(math.radians(max(-80.0, min(80.0, g_incl))))


def _mascara_chao(meta: list[dict], w: int, h: int) -> np.ndarray | None:
    """Onde medir o movimento: abaixo do horizonte (as nuvens andam). None = a imagem toda (olhando para baixo, ou
    sem o gimbal na foto)."""
    incl = [d["g_incl"] for d in meta if d.get("g_incl") is not None]
    y = linha_horizonte(float(np.median(incl)) if incl else None, h, math.hypot(w, h), meta[0].get("foco35"))
    if y is None or y < 0.08 * h or y > 0.85 * h:
        return None
    m = np.zeros((h, w), np.uint8)
    m[int(y + 0.04 * h):] = 255
    return m


def _passo(a: tuple, b: tuple) -> np.ndarray | None:
    """Matriz 3x3 (semelhança) que leva a foto anterior na seguinte, pelos pontos ORB, ou None se não deu."""
    (ka, da), (kb, db) = a, b
    if da is None or db is None or len(ka) < 12 or len(kb) < 12:
        return None
    pares = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True).match(da, db)
    if len(pares) < 12:
        return None
    pa = np.float32([ka[p.queryIdx].pt for p in pares])
    pb = np.float32([kb[p.trainIdx].pt for p in pares])
    M, inl = cv2.estimateAffinePartial2D(pa, pb, method=cv2.RANSAC, ransacReprojThreshold=2.0, maxIters=4000,
                                         confidence=0.999)
    if M is None or inl is None or int(inl.sum()) < 12:
        return None
    return np.vstack([M, [0, 0, 1]])


def _params(C: np.ndarray, cx: float, cy: float) -> np.ndarray:
    """(deslocamento x, y do centro, ângulo, log da escala) de uma semelhança, em torno do centro."""
    a, b = C[0, 0], C[1, 0]
    tx = C[0, 0] * cx + C[0, 1] * cy + C[0, 2] - cx
    ty = C[1, 0] * cx + C[1, 1] * cy + C[1, 2] - cy
    return np.array([tx, ty, math.atan2(b, a), math.log(max(math.hypot(a, b), 1e-9))])


def _matriz(p: np.ndarray, cx: float, cy: float) -> np.ndarray:
    s, th = math.exp(p[3]), p[2]
    a, b = s * math.cos(th), s * math.sin(th)
    return np.array([[a, -b, cx + p[0] - a * cx + b * cy], [b, a, cy + p[1] - b * cx - a * cy], [0, 0, 1.0]])


def _gauss(x: np.ndarray, sigma: float) -> np.ndarray:
    """Média gaussiana ao longo do eixo 0, repetindo as pontas (não puxa o começo e o fim para o meio)."""
    if sigma <= 0 or len(x) < 2:
        return x.copy()
    r = int(math.ceil(3 * sigma))
    k = np.exp(-np.arange(-r, r + 1) ** 2 / (2 * sigma ** 2))
    k /= k.sum()
    pad = np.pad(x, [(r, r)] + [(0, 0)] * (x.ndim - 1), mode="edge")
    if x.ndim == 1:
        return np.convolve(pad, k, mode="valid")
    return np.stack([np.convolve(pad[:, j], k, mode="valid") for j in range(x.shape[1])], 1)


_QUANTIS = np.linspace(0.01, 0.99, 50)


def tons_de(img: np.ndarray) -> np.ndarray:
    """Os tons da foto: 50 quantis (de 1% a 99%) de cada canal BGR, em níveis com fração. Forma (50, 3)."""
    out = np.empty((len(_QUANTIS), 3))
    for c in range(3):
        hist = np.bincount(img[..., c].ravel(), minlength=256).astype(np.float64)
        acum = np.concatenate([[0.0], np.cumsum(hist)]) / hist.sum()
        out[:, c] = np.interp(_QUANTIS, acum + np.arange(257) * 1e-12, np.arange(257) - 0.5)
    return np.clip(out, 0, 255)


_REDUZIDA = {1: cv2.IMREAD_COLOR, 2: cv2.IMREAD_REDUCED_COLOR_2, 4: cv2.IMREAD_REDUCED_COLOR_4,
             8: cv2.IMREAD_REDUCED_COLOR_8}
LADO_MEDIDA = 640  # px: a medida é feita na maior redução (1/2, 1/4, 1/8) que ainda deixa isto de largura


def medir(arqs: list[Path], meta: list[dict], w: int, h: int, estabilizar: bool = True,
          prog: Callable[[float], None] | None = None) -> tuple[np.ndarray | None, int, np.ndarray]:
    """Uma passada pelas fotos reduzidas (a 1/4 nas de 12 MP). Devolve o caminho da câmera (matriz 3x3 que leva a
    primeira foto em cada uma, em px do vídeo; None sem `estabilizar`), quantos passos não deram para medir (ficaram
    parados) e os tons de cada foto (n, 50, 3; ver `tons_de`), para a cintilação."""
    cv2.setRNGSeed(0)  # o RANSAC sorteia: assim, as mesmas fotos dão sempre o mesmo vídeo
    orb = cv2.ORB_create(3000)
    mascara = tam = None
    escala = 1.0
    reducao = max(r for r in _REDUZIDA if r == 1 or int(meta[0].get("largura_px") or w) / r >= LADO_MEDIDA)
    ant, acum, falhas, tons = None, [np.eye(3)], 0, []
    for i, f in enumerate(arqs):
        cor = cv2.imdecode(np.fromfile(str(f), np.uint8), _REDUZIDA[reducao])
        if cor is None:
            raise midia.ErroMidia(f"não consegui ler a foto {f.name}")
        if tam is None:
            tam = (cor.shape[1], cor.shape[0])
            escala = w / tam[0]
            mascara = _mascara_chao(meta, *tam)
        elif (cor.shape[1], cor.shape[0]) != tam:
            cor = cv2.resize(cor, tam, interpolation=cv2.INTER_AREA)
        img = cv2.cvtColor(cor, cv2.COLOR_BGR2GRAY)
        if i == 0 and len(orb.detect(img, mascara)) < 80:
            # chão de pouco contraste (fim de tarde, névoa, água): um detector mais sensível; se nem assim, a
            # imagem toda (as nuvens também andam, mas é melhor que nada)
            sensivel = cv2.ORB_create(3000, fastThreshold=6)
            if len(sensivel.detect(img, mascara)) >= 80:
                orb = sensivel
            elif mascara is not None:
                mascara = None
                if len(orb.detect(img, None)) < 80:
                    orb = sensivel
        tons.append(tons_de(cor))
        if estabilizar:
            pts = orb.detectAndCompute(img, mascara)
            if ant is not None:
                T = _passo(ant, pts)
                if T is None:
                    T, falhas = np.eye(3), falhas + 1
                else:  # de px reduzidos para px do vídeo
                    S = np.diag([escala, escala, 1.0])
                    T = S @ T @ np.linalg.inv(S)
                acum.append(T @ acum[-1])
            ant = pts
        if prog:
            prog((i + 1) / len(arqs))
    return (np.array(acum) if estabilizar else None), falhas, np.array(tons)


def parado(caminho: np.ndarray, meta: list[dict], w: int, h: int) -> bool:
    """O drone ficou no lugar (hiperlapse pairando)? Pela imagem (o quadro anda pouco no total) e, se as fotos
    trazem a velocidade, por ela."""
    p = np.array([_params(C, w / 2, h / 2) for C in caminho])
    faixa = p.max(0) - p.min(0)
    pela_imagem = faixa[0] < 0.05 * w and faixa[1] < 0.05 * h and faixa[2] < math.radians(1.5) and faixa[3] < 0.03
    vel = [math.sqrt(sum((d.get(k) or 0.0) ** 2 for k in ("vn", "ve", "vd"))) for d in meta]
    return pela_imagem and max(vel, default=0.0) < 0.5


def correcoes(caminho: np.ndarray, travar: bool, w: int, h: int) -> tuple[np.ndarray, float, str]:
    """Matriz que leva cada foto ao caminho desejado, o corte (zoom fixo) que esconde as bordas e o modo usado
    ("travado" ou "suavizado"). Se travar pede corte demais, suaviza."""
    cx, cy = w / 2, h / 2
    p = np.array([_params(C, cx, cy) for C in caminho])
    for modo in (("travado", "suavizado") if travar else ("suavizado",)):
        alvo = np.repeat(p.mean(0, keepdims=True), len(p), 0) if modo == "travado" else _gauss(p, SIGMA_CAMINHO)
        corr = np.array([_matriz(alvo[i], cx, cy) @ np.linalg.inv(caminho[i]) for i in range(len(p))])
        z = corte_necessario(corr, w, h)
        if z <= ZOOM_MAX or modo == "suavizado":
            return corr, min(z, ZOOM_MAX), modo
    raise AssertionError("inalcançável")


def _leva(M: np.ndarray, p: np.ndarray) -> np.ndarray:
    """Pontos (n, 2) levados pela matriz 3x3, com a divisão da perspectiva."""
    q = np.c_[p, np.ones(len(p))] @ M.T
    return q[:, :2] / q[:, 2:]


def corte_necessario(corr: np.ndarray, w: int, h: int, chao: np.ndarray | None = None,
                     linha: float | None = None) -> float:
    """O menor zoom (em torno do centro) com que nenhum quadro mostra borda vazia depois da correção. Com `chao` e
    `linha`, `corr` vale do topo até a linha do horizonte e `chao` daí para baixo."""
    cx, cy = w / 2, h / 2
    partes = [(np.linalg.inv(corr), 0.0, h - 1.0)]
    if chao is not None and linha is not None:
        meio = min(max(linha, 0.0), h - 1.0)
        partes = [(np.linalg.inv(corr), 0.0, meio), (np.linalg.inv(chao), meio, h - 1.0)]

    def cabe(z: float) -> bool:
        for inversas, topo, base in partes:
            # a borda da saída, levada de volta para antes do zoom (o horizonte já está nessa grade)
            y0 = cy + (topo - cy) / z if topo == 0.0 else topo
            y1 = cy + (base - cy) / z if base == h - 1.0 else base
            x0, x1 = cx - cx / z, cx + (w - 1 - cx) / z
            cantos = np.array([[x0, y0], [x1, y0], [x0, y1], [x1, y1]])
            for ci in inversas:
                q = _leva(ci, cantos)
                if q.min() < -0.5 or q[:, 0].max() > w - 0.5 or q[:, 1].max() > h - 0.5:
                    return False
        return True

    if cabe(1.0):
        return 1.0
    lo, hi = 1.0, 1.5
    if not cabe(hi):
        return hi
    for _ in range(24):
        mid = (lo + hi) / 2
        lo, hi = (lo, mid) if cabe(mid) else (mid, hi)
    return round(hi + 1e-4, 4)


class Camera:
    """Como a imagem muda quando a câmera quase parada gira (3 ângulos) e se desloca (3 distâncias) sobre um chão
    plano. O deslocamento só mexe com o chão, tanto mais quanto mais perto; no horizonte ele some, e o céu só gira.
    É por isso que uma semelhança (deslocar, girar no plano, zoom) não basta: ela acerta o longe ou o perto."""

    def __init__(self, w: int, h: int, foco35: float | None, incl: float | None):
        f = math.hypot(w, h) * (foco35 or 24.0) / 43.27
        self.h = h
        self.K = np.array([[f, 0, w / 2], [0, f, h / 2], [0, 0, 1.0]])
        self.Ki = np.linalg.inv(self.K)
        # sem a inclinação do gimbal: um plano de frente para a câmera (vale como deslocar + zoom)
        a = math.radians(-90.0 if incl is None else max(-90.0, min(80.0, incl)))
        self.normal = np.array([0.0, math.cos(a), -math.sin(a)])
        self.horizonte = None if incl is None or incl <= -80 else linha_horizonte(incl, h, math.hypot(w, h), foco35)

    def matrizes(self, v: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """(céu, chão): 3x3 que levam a foto de referência a uma foto com a câmera em `v`."""
        R = cv2.Rodrigues(np.asarray(v[:3], np.float64))[0]
        return self.K @ R @ self.Ki, self.K @ (R + np.outer(v[3:], self.normal)) @ self.Ki

    def ajustar(self, p: np.ndarray, q: np.ndarray, v0: np.ndarray, livres: int) -> tuple[np.ndarray, float]:
        """A posição `v` que melhor leva os pontos `p` (referência) em `q` (foto) e o erro típico em px. Mínimos
        quadrados com peso menor para o que se mexe sozinho (carros, folhas). `livres`: 6, ou 3 = só o giro."""
        v = np.array(v0, np.float64)
        v[livres:] = 0.0
        erro = np.inf
        for _ in range(15):
            r = _leva(self.matrizes(v)[1], p) - q
            d = np.hypot(*r.T)
            erro = float(np.median(d))
            peso = 1 / np.sqrt(1 + (d / 0.3) ** 2)
            J = np.empty((r.size, livres))
            for j in range(livres):
                dv = v.copy()
                dv[j] += 1e-5
                J[:, j] = ((_leva(self.matrizes(dv)[1], p) - q - r) / 1e-5).ravel()
            pp = np.repeat(np.sqrt(peso), 2)
            passo = np.linalg.lstsq(J * pp[:, None], -r.ravel() * pp, rcond=None)[0]
            v[:livres] += passo
            if np.abs(passo).max() < 1e-7:
                break
        return v, erro


def _textura(g: np.ndarray) -> np.ndarray:
    """Cinza com a média e o contraste de cada vizinhança igualados: uma sombra de nuvem, um raio ou a exposição que
    mudou não atrapalham o acompanhamento dos pontos."""
    g = g.astype(np.float32)
    m = cv2.blur(g, (31, 31))
    s = np.sqrt(np.maximum(cv2.blur(g * g, (31, 31)) - m * m, 0))
    return np.clip((g - m) / (s + 8) * 48 + 128, 0, 255).astype(np.uint8)


def alinhar(arqs: list[Path], meta: list[dict], w: int, h: int,
            prog: Callable[[float], None] | None = None) -> tuple[np.ndarray, np.ndarray, float | None, int] | None:
    """Drone parado: alinha cada foto direto à do meio (o erro não se acumula de foto em foto). Devolve (céu, chão,
    linha, falhas): as matrizes 3x3 que levam cada foto à posição média da câmera, em px do vídeo, acima e abaixo da
    linha do horizonte (None = a mesma para tudo), e quantas fotos não deram para medir (ficam entre as vizinhas).
    None se há pouco em que se apoiar: aí vale o caminho medido foto a foto."""
    n = len(arqs)
    reducao = 2 if int(meta[0].get("largura_px") or w) / 2 >= LADO_MEDIDA else 1

    def ler(i: int, tam: tuple[int, int] | None = None) -> np.ndarray:
        cor = cv2.imdecode(np.fromfile(str(arqs[i]), np.uint8), _REDUZIDA[reducao])
        if cor is None:
            raise midia.ErroMidia(f"não consegui ler a foto {arqs[i].name}")
        if tam and (cor.shape[1], cor.shape[0]) != tam:
            cor = cv2.resize(cor, tam, interpolation=cv2.INTER_AREA)
        return _textura(cv2.cvtColor(cor, cv2.COLOR_BGR2GRAY))

    ref = n // 2
    g0 = ler(ref)
    hs, ws = g0.shape
    incl = [d["g_incl"] for d in meta if d.get("g_incl") is not None]
    cam = Camera(ws, hs, meta[0].get("foco35"), float(np.median(incl)) if incl else None)
    livres = 3 if cam.horizonte is not None and cam.horizonte > 0.85 * hs else 6  # quase só céu: só o giro
    mascara = _mascara_chao(meta, ws, hs)
    faixa, pts = max(8, hs // 16), []
    for y in range(0, hs - faixa + 1, faixa):  # por faixas: o longe pesa tanto quanto o perto
        if mascara is None or mascara[y].min() > 0:
            c = cv2.goodFeaturesToTrack(g0[y:y + faixa], 200, 0.01, 14)
            if c is not None:
                pts.append(c.reshape(-1, 2) + np.float32([0, y]))
    pts = np.concatenate(pts).astype(np.float32) if pts else np.empty((0, 2), np.float32)
    if len(pts) < 80:
        return None
    lk = dict(winSize=(31, 31), maxLevel=4, criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 40, 0.001))
    V = np.full((n, 6), np.nan)
    V[ref] = 0.0
    feitas = 1
    for ordem in (range(ref + 1, n), range(ref - 1, -1, -1)):
        v = np.zeros(6)
        for i in ordem:
            g = ler(i, (ws, hs))
            q, ok1, _ = cv2.calcOpticalFlowPyrLK(g0, g, pts, None, **lk)
            volta, ok2, _ = cv2.calcOpticalFlowPyrLK(g, g0, q, None, **lk)
            bons = (ok1.ravel() == 1) & (ok2.ravel() == 1) & (np.hypot(*(volta - pts).T) < 0.3)
            if bons.sum() >= max(40, 0.2 * len(pts)):
                novo, erro = cam.ajustar(pts[bons].astype(np.float64), q[bons].astype(np.float64), v, livres)
                if erro < 1.5:
                    V[i] = v = novo
            feitas += 1
            if prog:
                prog(feitas / n)
    ruins = np.isnan(V[:, 0])
    if ruins.sum() > 0.2 * n:
        return None
    idx = np.arange(n)
    for j in range(6):
        V[ruins, j] = np.interp(idx[ruins], idx[~ruins], V[~ruins, j])
    S = np.diag([w / ws, h / hs, 1.0])  # de px da medida para px do vídeo
    Si = np.linalg.inv(S)
    # a referência vira a posição média (corte menor que o da foto do meio, que pode ser um extremo)
    ceu_m, chao_m = cam.matrizes(V.mean(0))
    ceu, chao = [], []
    for v in V:
        a, b = cam.matrizes(v)
        ceu.append(S @ ceu_m @ np.linalg.inv(a) @ Si)
        chao.append(S @ chao_m @ np.linalg.inv(b) @ Si)
    linha = None
    if cam.horizonte is not None and 0 < cam.horizonte < hs:
        linha = float(_leva(S @ ceu_m, np.array([[ws / 2, cam.horizonte]]))[0, 1])
    elif cam.horizonte is not None and cam.horizonte >= hs:
        chao = ceu
    return np.array(ceu if linha is not None else chao), np.array(chao), linha, int(ruins.sum())


@dataclass
class Correcao:
    """A estabilização pronta para aplicar: matrizes foto -> vídeo (acima e, se há `linha`, abaixo do horizonte)."""
    modo: str = "sem"            # sem, travado, suavizado ou falhou
    falhas: int = 0
    zoom: float = 1.0
    corr: np.ndarray | None = None
    chao: np.ndarray | None = None
    linha: float | None = None

    def aplicar(self, img: np.ndarray, i: int) -> np.ndarray:
        if self.corr is None:
            return img
        h, w = img.shape[:2]
        z = self.zoom
        Z = np.array([[z, 0, w / 2 * (1 - z)], [0, z, h / 2 * (1 - z)], [0, 0, 1]])

        def parte(M: np.ndarray, y0: int, y1: int) -> np.ndarray:
            T = np.array([[1, 0, 0], [0, 1, -y0], [0, 0, 1.0]])
            return cv2.warpPerspective(img, T @ Z @ M, (w, y1 - y0), flags=cv2.INTER_LANCZOS4,
                                       borderMode=cv2.BORDER_REFLECT)

        y = int(round(h / 2 + (self.linha - h / 2) * z)) if self.linha is not None else 0
        if self.chao is None or not 0 < y < h:
            return parte(self.corr[i], 0, h)
        # no horizonte as duas dão o mesmo lugar: a emenda não aparece
        return np.vstack([parte(self.corr[i], 0, y), parte(self.chao[i], y, h)])


def estabilizacao(arqs: list[Path], meta: list[dict], caminho: np.ndarray | None, falhas: int, w: int, h: int,
                  prog: Callable[[float], None] | None = None) -> Correcao:
    """Escolhe como estabilizar: trava (drone parado) pelo modelo da câmera ou, se ele não se aplica, pelo caminho;
    com o drone andando, suaviza o caminho."""
    if caminho is None:
        return Correcao()
    parou = falhas <= (len(arqs) - 1) / 2 and parado(caminho, meta, w, h)
    if parou:
        r = alinhar(arqs, meta, w, h, prog)
        if r is not None:
            ceu, chao, linha, ruins = r
            z = corte_necessario(ceu, w, h, chao, linha)
            if z <= ZOOM_MAX:
                return Correcao("travado", ruins, z, ceu, chao, linha)
    if falhas > (len(arqs) - 1) / 2:  # pouca textura (água, névoa): não mexe
        return Correcao("falhou", falhas)
    corr, zoom, modo = correcoes(caminho, parou, w, h)
    return Correcao(modo, falhas, zoom, corr)


# --------------------------------------------------------------------------- câmera (exposição e cor)

def _log_brilho(niveis: np.ndarray) -> np.ndarray:
    """Níveis sRGB (0-255) -> log do brilho linear. A folga de 2% impede que o ruído dos pretos pareça variação."""
    x = np.asarray(niveis, np.float64) / 255
    return np.log(np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4) + 0.02)


def claroes(x: np.ndarray) -> np.ndarray:
    """Fotos (uma ou duas seguidas) bem mais claras ou escuras que as vizinhas dos dois lados, que concordam entre
    si: um raio, um flash. `x` = log do brilho de cada foto."""
    n = len(x)
    out = np.zeros(n, bool)
    for largura in (1, 2):
        for i in range(1, n - largura):
            a, b = x[i - 1], x[i + largura]
            meio = x[i:i + largura]
            base = (a + b) / 2
            desvio = meio - base
            if abs(a - b) < 0.5 * LIMITE_CLARAO and np.all(np.abs(desvio) > LIMITE_CLARAO) \
                    and (np.all(desvio > 0) or np.all(desvio < 0)):
                out[i:i + largura] = True
    return out


def curvas_camera(tons: np.ndarray) -> tuple[np.ndarray, dict]:
    """Tabela (n, 256, 3) BGR de cada foto que tira a cintilação: cada tom, do preto ao branco, passa a seguir uma
    curva suave no tempo (a exposição, o branco e o contraste automáticos mudam em degraus, e o céu não muda igual ao
    chão). Um clarão de uma ou duas fotos (raio) fica de fora da conta e recebe a tabela da vizinha: continua
    aparecendo. A medida é da imagem, porque o EXIF não serve: no Mini 4 Pro a exposição registrada muda até 0,4 EV e
    a foto não muda de brilho."""
    q = np.asarray(tons, np.float64)                     # (n, quantis, 3)
    n, idx = len(q), np.arange(len(q))
    # um raio pode clarear só as nuvens: procura em cinco faixas de tom, das sombras às luzes
    faixas = np.stack([_log_brilho(f).mean((1, 2)) for f in np.array_split(q, 5, axis=1)], 1)
    evento = np.any([claroes(faixas[:, j]) for j in range(faixas.shape[1])], axis=0)
    if (~evento).sum() < 2:
        evento[:] = False
    bons = idx[~evento]
    base = q.reshape(n, -1).copy()
    for j in range(base.shape[1]):  # no lugar do clarão, o que as vizinhas indicam
        base[evento, j] = np.interp(idx[evento], bons, base[bons, j])
    delta = np.clip(_gauss(base, SIGMA_CAMERA) - base, -TOM_MAX, TOM_MAX).reshape(q.shape)
    niveis = np.arange(256, dtype=np.float64)
    tabelas = np.empty((n, 256, 3), np.float32)
    for i in idx:
        j = i if not evento[i] else bons[np.abs(bons - i).argmin()]
        for c in range(3):
            xs, u = np.unique(np.concatenate([[0.0], base[j].reshape(q.shape[1:])[:, c], [255.0]]), return_index=True)
            d = np.interp(niveis, xs, np.concatenate([[0.0], delta[j, :, c], [0.0]])[u])
            d = np.convolve(np.pad(d, 8, mode="edge"), np.ones(17) / 17, mode="valid")
            tabelas[i, :, c] = np.maximum.accumulate(np.clip(niveis + d, 0, 255))

    def degrau(v: np.ndarray) -> float:  # cintilação: diferença média de cada foto para a média das vizinhas
        v = v[~evento].mean(1)
        return round(float(np.abs(v[1:-1] - (v[:-2] + v[2:]) / 2).mean() * 100), 2) if len(v) >= 3 else 0.0

    depois = np.stack([np.stack([np.interp(q[i, :, c], niveis, tabelas[i, :, c]) for c in range(3)], 1) for i in idx])
    faixas2 = np.stack([_log_brilho(f).mean((1, 2)) for f in np.array_split(depois, 5, axis=1)], 1)
    return tabelas, {"cintilacao_antes_pct": degrau(faixas), "cintilacao_depois_pct": degrau(faixas2),
                     "maior_ajuste": round(float(np.abs(tabelas - niveis[None, :, None]).max()), 1),
                     "claroes": [int(i) + 1 for i in np.flatnonzero(evento)]}


def acabamento(img: np.ndarray, tabela: np.ndarray | None) -> np.ndarray:
    """Aplica a tabela de tons e realça a nitidez no brilho, poupando o que varia pouco (o ruído do céu)."""
    f = cv2.LUT(img, tabela[None].astype(np.float32)) if tabela is not None else img.astype(np.float32)
    g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
    g -= cv2.GaussianBlur(g, (0, 0), 1.1)
    g *= NITIDEZ * np.minimum(1.0, (g / NITIDEZ_LIMIAR) ** 2)
    f += g[..., None]
    f += 0.5
    return np.clip(f, 0, 255, out=f).astype(np.uint8)


# --------------------------------------------------------------------------- quadros intermediários

class Intermediarios:
    """Quadros entre duas fotos pelo fluxo óptico nos dois sentidos, calculado a 1/4 e ampliado. Os detalhes vêm só
    da foto mais próxima no tempo; o que se mistura é o borrado (luz e forma das nuvens), para não haver degrau."""

    def __init__(self, w: int, h: int):
        self.w, self.h = w, h
        self.ws, self.hs = max(64, w // 4), max(64, h // 4)
        self.dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
        self.gx = self.gy = None  # grade de pixels, feita só quando há intermediários (~100 MB em 12 MP)

    def _pequena(self, img: np.ndarray) -> np.ndarray:
        """Cinza reduzida e normalizada (média e contraste iguais): um clarão não vira movimento."""
        g = cv2.cvtColor(cv2.resize(img, (self.ws, self.hs), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        g = g.astype(np.float32)
        g = (g - g.mean()) / max(float(g.std()), 1.0)
        return np.clip(g * 40 + 128, 0, 255).astype(np.uint8)

    def entre(self, a: np.ndarray, b: np.ndarray, k: int):
        """Os k-1 quadros entre a e b (k = quadros por foto)."""
        if k <= 1:
            return
        if self.gx is None:
            self.gx, self.gy = np.meshgrid(np.arange(self.w, dtype=np.float32), np.arange(self.h, dtype=np.float32))
        pa, pb = self._pequena(a), self._pequena(b)
        ampl = self.w / self.ws
        fab, fba = self.dis.calc(pa, pb, None), self.dis.calc(pb, pa, None)  # em px da reduzida
        ca, cb = (cv2.resize(x, (self.ws, self.hs), interpolation=cv2.INTER_AREA).astype(np.float32) for x in (a, b))
        sx, sy = self.gx[:self.hs, :self.ws], self.gy[:self.hs, :self.ws]

        def mover(img, gx, gy, f, modo):
            return cv2.remap(img, gx + f[..., 0], gy + f[..., 1], modo, borderMode=cv2.BORDER_REPLICATE)

        for j in range(1, k):
            t = j / k
            # a diferença de luz entre as duas, já no lugar deste instante, sem os detalhes
            dif = mover(cb, sx, sy, (1 - t) * fab, cv2.INTER_LINEAR) - mover(ca, sx, sy, t * fba, cv2.INTER_LINEAR)
            dif = cv2.resize(cv2.GaussianBlur(dif, (0, 0), 6), (self.w, self.h), interpolation=cv2.INTER_LINEAR)
            perto_a = t <= 0.5
            fluxo = cv2.resize(t * fba if perto_a else (1 - t) * fab, (self.w, self.h)) * ampl
            q = mover(a if perto_a else b, self.gx, self.gy, fluxo, cv2.INTER_LANCZOS4)
            dif *= t if perto_a else t - 1
            dif += q
            dif += 0.5
            yield np.clip(dif, 0, 255, out=dif).astype(np.uint8)


# --------------------------------------------------------------------------- vídeo

def _ler(arq: Path, w: int, h: int) -> np.ndarray:
    img = cv2.imdecode(np.fromfile(str(arq), np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise midia.ErroMidia(f"não consegui ler a foto {arq.name}")
    if img.shape[1] != w or img.shape[0] != h:
        img = cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA)
    return img


def renderizar(pasta: Path, nome: str, prog: Callable[[float], None] | None = None,
               quadros: int | None = None) -> Path:
    """Monta o vídeo do hiperlapse `nome` (subpasta do voo) em _saida/hiperlapse/<nome>.mp4 com as escolhas
    atuais (`quadros` troca o número de quadros por foto escolhido). Grava num temporário e troca no fim: um vídeo
    nunca fica pela metade."""
    pasta = Path(pasta)
    arqs = fotos(pasta / nome)
    if len(arqs) < MIN_FOTOS:
        raise midia.ErroMidia(f"{nome}: precisa de pelo menos {MIN_FOTOS} fotos HYPERLAPSE_*.JPG")
    meta = metadados(pasta, nome)
    o = _efetivas(pasta, nome, len(arqs))
    if quadros in QUADROS:
        o["quadros_por_foto"] = quadros
    k = int(o["quadros_por_foto"])
    w, h = _tamanho(meta)
    destino = video(pasta, nome)
    destino.parent.mkdir(parents=True, exist_ok=True)
    n_quadros = (len(arqs) - 1) * k + 1
    estimado = n_quadros * w * h * 0.2  # bytes: os de 12 MP deram ~0,7 bit por pixel; folga de ~2x
    if midia.espaco_livre(destino.parent) - estimado < 1.0e9:
        raise midia.ErroMidia(f"espaço insuficiente para o hiperlapse {nome}: ~{estimado / 1e9:.1f} GB")

    def avisar(frac: float) -> None:
        if prog:
            prog(min(1.0, max(0.0, frac)))

    # 1. caminho da câmera e tons de cada foto (10% do tempo); alinhamento direto com o drone parado (mais 10%)
    caminho, falhas, tons = medir(arqs, meta, w, h, o["estabilizar"], lambda f: avisar(0.1 * f))
    est = estabilizacao(arqs, meta, caminho, falhas, w, h, lambda f: avisar(0.1 + 0.1 * f))
    tabelas, cam = curvas_camera(tons) if o["corrigir_camera"] else (None, None)

    pix, args = midia.args_mestre()
    tmp = destino.with_name(destino.stem + ".tmp.mp4")
    cmd = ["ffmpeg", "-v", "error", "-y", "-nostdin", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}",
           "-r", str(FPS), "-i", "-", "-vf", f"scale=out_color_matrix=bt709:out_range=tv,format={pix}",
           *args, "-g", str(FPS), "-an",
           "-metadata", f"comment=hiperlapse {nome}: {len(arqs)} fotos, {k} quadros por foto",
           "-movflags", "+faststart", str(tmp)]
    inter = Intermediarios(w, h)
    feitos = 0
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=err)
        escrito = False
        try:
            ant = None
            for i, f in enumerate(arqs):
                img = acabamento(est.aplicar(_ler(f, w, h), i), tabelas[i] if tabelas is not None else None)
                if ant is not None:
                    for q in inter.entre(ant, img, k):
                        proc.stdin.write(np.ascontiguousarray(q).data)
                        feitos += 1
                proc.stdin.write(np.ascontiguousarray(img).data)
                feitos += 1
                ant = img
                avisar(0.2 + 0.8 * feitos / n_quadros)
            escrito = True
        except BrokenPipeError:
            pass  # o ffmpeg parou: o erro dele vai na mensagem abaixo
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass
            if not escrito and proc.poll() is None:  # erro do nosso lado (foto ilegível…): nada de vídeo pela metade
                proc.kill()
            proc.wait()
            if not escrito:
                tmp.unlink(missing_ok=True)
        if proc.returncode != 0 or not tmp.is_file():
            err.seek(0)
            msg = err.read().decode(errors="replace").strip()
            tmp.unlink(missing_ok=True)
            raise midia.ErroMidia(f"falha ao gravar o hiperlapse {nome}: {msg[-400:]}")
    projeto.em_uso(lambda: os.replace(tmp, destino))
    projeto.gravar_json(_arq_meta(pasta, nome), {
        "versao": VERSAO, "fotos": _assinatura(meta), "opcoes": o, "n_fotos": len(arqs), "quadros": feitos,
        "fps": FPS, "duracao": duracao(len(arqs), k), "largura": w, "altura": h, "zoom": round(est.zoom, 4),
        "estabilizacao": {"modo": est.modo, "falhas": est.falhas}, "camera": cam, "intervalo_s": intervalo(meta),
        "feito_em": datetime.now().isoformat(timespec="seconds")})
    return destino


def garantir(pasta: Path, nomes: list[str] | None = None,
             prog: Callable[[float, str], None] | None = None, log: Callable[[str], None] = print) -> list[str]:
    """Monta os vídeos que faltam ou estão desatualizados (todos os hiperlapses do voo, ou só `nomes`). Devolve os
    que foram refeitos. `prog(fração, nome)`: andamento de todos juntos."""
    nomes = listar(pasta) if nomes is None else [n for n in nomes if eh_hiperlapse(Path(pasta) / n)]
    falta = [n for n in nomes if not atualizado(pasta, n)]
    for j, n in enumerate(falta):
        meta = metadados(pasta, n)
        k = opcoes(pasta, n, len(meta))["quadros_por_foto"]
        log(f"hiperlapse {n}: {len(meta)} fotos, {k} quadro{'s' if k > 1 else ''} por foto "
            f"-> {duracao(len(meta), k):.1f} s de vídeo")
        renderizar(pasta, n, (lambda f, j=j, n=n: prog((j + f) / len(falta), n)) if prog else None)
    return falta


def refazer_faltando(pasta: Path, arquivos: list[str], log: Callable[[str], None] = print) -> list[str]:
    """Para quem usa os vídeos sem passar pela triagem (render da montagem, takes soltos): refaz só os hiperlapses
    entre `arquivos` cujo vídeo sumiu (a _saida foi apagada), com o mesmo número de quadros por foto da última
    triagem, para as cenas e os planos continuarem nas mesmas fotos. Escolhas mudadas desde então ficam para a
    próxima triagem. Devolve os refeitos."""
    pasta = Path(pasta)
    falta = sorted({a for a in arquivos if eh_take(pasta, a) and not video(pasta, a).is_file()})
    if not falta:
        return []
    doc = projeto.ler_triagem(pasta) or {}
    usados = {a.get("arquivo"): (a.get("hiperlapse") or {}).get("quadros_por_foto") for a in doc.get("arquivos", [])}
    for n in falta:
        log(f"hiperlapse {n}: o vídeo foi apagado com a _saida; montando de novo das fotos")
        renderizar(pasta, n, quadros=usados.get(n))
    return falta


def exigir_videos(pasta: Path, arquivos: list[str]) -> None:
    """Erro claro quando um hiperlapse ainda não virou vídeo (para o que precisa responder logo, como a prévia)."""
    falta = sorted({a for a in arquivos if eh_take(pasta, a) and not video(pasta, a).is_file()})
    if falta:
        raise midia.ErroMidia(f"o hiperlapse {', '.join(falta)} ainda não virou vídeo (a pasta _saida foi apagada?): "
                              "rode a triagem")


# --------------------------------------------------------------------------- telemetria

def telemetria(pasta: Path, nome: str) -> dict | None:
    """As fotos como telemetria (o formato de telemetria.ler), no tempo do vídeo: a foto i aparece em i*k/FPS s.
    Posição, altura, rumo e gimbal são os de cada foto; as velocidades, as que o drone registrou. None se as fotos
    não trazem o XMP da DJI."""
    meta = metadados(pasta, nome)
    if not meta or all(d.get("lat") is None and d.get("g_incl") is None for d in meta):
        return None
    feito = render_feito(pasta, nome) or {}
    k = int((feito.get("opcoes") or {}).get("quadros_por_foto") or opcoes(pasta, nome, len(meta))["quadros_por_foto"])
    dados: dict = {"t": np.arange(len(meta), dtype=np.float64) * k / FPS}
    for campo in ("iso", "kelvin", "vn", "ve", "vd", "a_incl", "a_rol", "a_rumo", "lat", "lon", "altura",
                  "g_incl", "g_rol", "g_rumo"):
        vazio = np.nan if campo in ("lat", "lon") else 0.0
        dados[campo] = np.array([vazio if d.get(campo) is None else float(d[campo]) for d in meta], np.float64)
    dados["info"] = {"modelo": meta[0].get("modelo") or "", "hiperlapse": True}
    return dados
