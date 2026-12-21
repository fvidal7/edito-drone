"""Perfil de cor de cada take: Normal (Rec.709), D-Log M ou HLG — e a conversão para Rec.709.

D-Log M e HLG (Mini 4 Pro: só em 10 bits) saem lavados de propósito; antes de qualquer look a imagem
passa pela conversão (D-Log M: a LUT oficial da DJI; HLG: tone mapping) e a triagem já mede a imagem
convertida — um voo em D-Log M fica com a mesma cara (e as mesmas notas) de um voo em perfil Normal.

Detecção: HLG pela marcação do arquivo (arib-std-b67); D-Log M = 10 bits sem HLG, conferido pelo
histograma (pretos levantados e brancos baixos). A decisão fica em _saida/perfil_cor.json; o perfil
pode ser forçado por voo em _edicao/projeto.json ("perfil_cor": normal | dlogm | hlg | auto).
"""
from __future__ import annotations

import functools
import re
import subprocess
import threading
from pathlib import Path

import numpy as np

from . import config, midia, projeto

PERFIS = {"normal": "Normal (Rec.709)", "dlogm": "D-Log M", "hlg": "HLG"}
ARQ_CACHE = "perfil_cor.json"
_trava = threading.Lock()


def dez_bits(info: midia.InfoVideo) -> bool:
    return bool(re.search(r"10|p010|12", info.pix_fmt or ""))


def medir(info: midia.InfoVideo, n: int = 3) -> dict:
    """Luma (p1, p99) e saturação média de `n` quadros, já em RGB 0-1 (faixa limitada expandida)."""
    l1, l99, sat = [], [], []
    for k in range(n):
        t = info.duracao * (k + 1) / (n + 1)
        vf = ("scale=192:108:flags=area,scale=in_color_matrix=bt709:in_range=tv:out_range=pc,format=rgb48le")
        r = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{t:.2f}", "-i", str(info.caminho),
                            "-frames:v", "1", "-vf", vf, "-f", "rawvideo", "-"], capture_output=True)
        if r.returncode != 0 or not r.stdout:
            continue
        px = np.frombuffer(r.stdout, "<u2").reshape(-1, 3).astype(np.float32) / 65535
        y = px @ np.array([0.2126, 0.7152, 0.0722], np.float32)
        l1.append(float(np.percentile(y, 1)))
        l99.append(float(np.percentile(y, 99)))
        sat.append(float(np.mean(px.max(1) - px.min(1))))
    if not l1:
        return {}
    return {"p1": round(float(np.median(l1)), 3), "p99": round(float(np.median(l99)), 3),
            "sat": round(float(np.median(sat)), 3)}


def parece_log(med: dict) -> bool:
    """Histograma comprimido: pretos levantados e brancos longe do topo (ou cor muito lavada)."""
    if not med:
        return False
    return (med["p1"] > 0.05 and med["p99"] < 0.85) or (med["p99"] - med["p1"] < 0.55 and med["sat"] < 0.12)


def detectar(info: midia.InfoVideo) -> tuple[str, dict]:
    """(perfil, medidas). Arquivo de 8 bits sem marcação HLG é Normal sem decodificar nada."""
    tr = (info.transfer or "").lower()
    if tr in ("arib-std-b67", "hlg"):
        return "hlg", {"motivo": f"marcação {tr}"}
    if not dez_bits(info):
        return "normal", {}
    med = medir(info)
    if not med or parece_log(med) or not (med["p1"] < 0.03 and med["p99"] > 0.9):
        return "dlogm", {**med, "motivo": "10 bits" + (", histograma comprimido" if parece_log(med) else "")}
    return "normal", {**med, "motivo": "10 bits com contraste de Rec.709"}


def _arq_cache(pasta: Path) -> Path:
    return pasta / midia.PASTA_SAIDA / ARQ_CACHE


def forcado(pasta: Path) -> str | None:
    """Perfil escolhido à mão para o voo (projeto.json), ou None = automático."""
    try:
        p = (projeto.ler_json(projeto.arq_projeto(pasta)) or {}).get("perfil_cor")
    except ValueError:
        return None
    return p if p in PERFIS else None


def _de_hiperlapse(arq: Path) -> bool:
    """O vídeo de um hiperlapse, montado por nós a partir de JPGs: tem 10 bits, mas é sempre Rec.709."""
    return arq.parent.name == midia.PASTA_HIPERLAPSE and arq.parent.parent.name == midia.PASTA_SAIDA


def detectado(info: midia.InfoVideo) -> str:
    """Perfil detectado (com cache em _saida/perfil_cor.json; refeito se o arquivo mudar)."""
    if _de_hiperlapse(info.caminho):
        return "normal"
    if not dez_bits(info) and (info.transfer or "").lower() not in ("arib-std-b67", "hlg"):
        return "normal"  # 8 bits sem HLG: nada a medir nem a guardar
    pasta = info.caminho.parent
    guardado = (projeto.take_guardado(pasta, info.caminho.name) or {}).get("perfil")
    if guardado in PERFIS:  # biblioteca dos melhores: o perfil com que o take era usado no voo dele
        return guardado
    st = info.caminho.stat()
    chave = [st.st_size, int(st.st_mtime)]
    arq = _arq_cache(pasta)
    with _trava:
        try:
            doc = projeto.ler_json(arq) or {}
        except ValueError:
            doc = {}
        item = doc.get(info.caminho.name)
        if item and item.get("chave") == chave and item.get("perfil") in PERFIS:
            return item["perfil"]
    perfil, med = detectar(info)
    with _trava:
        try:
            doc = projeto.ler_json(arq) or {}
        except ValueError:
            doc = {}
        doc[info.caminho.name] = {"chave": chave, "perfil": perfil, **med}
        arq.parent.mkdir(parents=True, exist_ok=True)
        projeto.gravar_json(arq, doc)
    return perfil


def de(info: midia.InfoVideo) -> str:
    """Perfil usado para o take: o forçado no voo ou o detectado."""
    return forcado(info.caminho.parent) or detectado(info)


def resumo_voo(pasta: Path, videos: list[Path] | None = None) -> dict:
    """{perfil: n de takes} detectados + o forçado, para a interface."""
    cont: dict[str, int] = {}
    for v in videos if videos is not None else midia.listar_videos(pasta):
        try:
            p = detectado(midia.probe(v))
        except (midia.ErroMidia, OSError):
            continue
        cont[p] = cont.get(p, 0) + 1
    return {"detectado": cont, "forcado": forcado(pasta)}


# --------------------------------------------------------------------------- conversão

def lut_dlogm() -> Path | None:
    """A LUT D-Log M -> Rec.709: a das configurações ou a da pasta de LUTs com esse nome."""
    cfg = config.carregar().get("lut_dlogm")
    if cfg and Path(cfg).is_file():
        return Path(cfg)
    pasta = config.pasta_luts()
    if not pasta.is_dir():
        return None
    cands = [p for p in pasta.glob("*.cube")
             if re.search(r"d-?log.?m", p.stem, re.I) and re.search(r"709", p.stem)]
    cands.sort(key=lambda p: (not re.search(r"mini.?4", p.stem, re.I), p.name))
    return cands[0] if cands else None


@functools.cache
def _zscale() -> bool:
    r = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True)
    return bool(re.search(r"\bzscale\b", r.stdout)) and bool(re.search(r"\btonemap\b", r.stdout))


_PARA_RGB = "scale=in_color_matrix=bt709:in_range=tv:out_range=pc:flags=accurate_rnd+full_chroma_int,format=gbrp16le"


def filtro_709(perfil: str, dir_luts: Path | None = None) -> str | None:
    """Trecho de filtergraph (YUV do arquivo -> RGB gbrp16le Rec.709, faixa total) ou None para Normal.
    `dir_luts`: onde copiar a LUT com nome simples (o ffmpeg engasga com acentos e pontos no nome)."""
    if perfil == "dlogm":
        lut = lut_dlogm()
        if lut is None:
            raise midia.ErroMidia("take em D-Log M, mas a LUT oficial (D-Log M to Rec.709) não foi encontrada: "
                                  "baixe-a no site da DJI e ponha na pasta de LUTs (ou indique nas Configurações)")
        from . import cor
        if dir_luts is not None:
            lut = cor.preparar_lut(lut, dir_luts)
        return f"{_PARA_RGB},lut3d=file={cor.escapar_caminho(lut)}:interp=tetrahedral"
    if perfil == "hlg":
        if not _zscale():
            raise midia.ErroMidia("take em HLG, mas este ffmpeg não tem zscale/tonemap (instale o build 'full')")
        # mobius: mantém os meios-tons e só comprime os realces (o hable escurecia ~1/3 a imagem); num HLG
        # feito de um take Normal (branco a 203 nits, BT.2408), volta com erro médio de ~4/255
        return ("format=yuv420p10le,zscale=tin=arib-std-b67:min=bt2020nc:pin=bt2020:rin=tv:t=linear:npl=100,"
                "format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=mobius:desat=0,"
                "zscale=t=bt709:m=bt709:r=pc,format=gbrp16le")
    return None


def filtro_de(info: midia.InfoVideo) -> str | None:
    """Conversão para Rec.709 do take (None = já é Rec.709)."""
    return filtro_709(de(info), info.caminho.parent / midia.PASTA_SAIDA / "luts")
