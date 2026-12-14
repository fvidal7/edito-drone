"""Proxy leve (540p, H.264 no modo mais rápido do encoder, sem áudio) de um take, sob demanda, para o
player da triagem: o navegador não toca HEVC 4K de forma confiável e o proxy deixa o scrub instantâneo.
Fica em _saida/triagem/proxy/<nome>.mp4 e é refeito se o original mudar."""
from __future__ import annotations

import os
import subprocess
import threading
from pathlib import Path

from . import cor, midia, perfil_cor

LADO = 960
_travas: dict[str, threading.Lock] = {}
_trava_geral = threading.Lock()


def caminho(pasta: Path, arquivo: str) -> Path:
    return pasta / midia.PASTA_SAIDA / "triagem" / "proxy" / f"{Path(arquivo).stem}.mp4"


def _mudou_perfil(pasta: Path) -> float:
    """Quando o perfil de cor do voo foi mudado à mão (projeto.json): o proxy é refeito depois disso."""
    arq = pasta / midia.PASTA_SAIDA / "projeto.json"
    return arq.stat().st_mtime if arq.exists() and perfil_cor.forcado(pasta) else 0.0


def gerar(pasta: Path, arquivo: str) -> Path:
    """Devolve o proxy do take, gerando se faltar (alguns segundos por take com aceleração por hardware)."""
    original = pasta / arquivo
    if not original.is_file() or original.parent.resolve() != pasta.resolve():
        raise midia.ErroMidia(f"vídeo não encontrado: {arquivo}")
    destino = caminho(pasta, arquivo)
    with _trava_geral:
        trava = _travas.setdefault(str(destino), threading.Lock())
    with trava:
        if destino.exists() and destino.stat().st_mtime >= max(original.stat().st_mtime, _mudou_perfil(pasta)) \
                and destino.stat().st_size:
            return destino
        destino.parent.mkdir(parents=True, exist_ok=True)
        info = midia.probe(original)
        metodo = midia.decodificador_para(info)
        enc = midia.escolher_encoder("h264")
        pix = midia.pix_fmt_encoder(enc)
        tmp = destino.with_name(destino.stem + ".tmp.mp4")
        conv = perfil_cor.filtro_de(info)  # D-Log M/HLG: o player mostra já em Rec.709
        saida = f"{conv},{cor._para_yuv(pix)}" if conv else f"format={pix}"

        def rodar(met: str) -> subprocess.CompletedProcess:
            pre, vf, _ = midia.entrada_reduzida(info, LADO, met)
            return subprocess.run(["ffmpeg", "-v", "error", "-y", "-nostdin", *pre, "-i", str(original),
                                   "-vf", f"{vf},{saida}", "-an", *midia.args_rapido(enc),
                                   "-movflags", "+faststart", "-f", "mp4", str(tmp)], capture_output=True)
        r = rodar(metodo)
        if r.returncode != 0 and metodo != "cpu":
            r = rodar("cpu")
        if r.returncode != 0:
            tmp.unlink(missing_ok=True)
            raise midia.ErroMidia(f"falha no proxy de {arquivo}: {r.stderr.decode(errors='replace')[-400:]}")
        os.replace(tmp, destino)
        return destino
