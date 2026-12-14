"""Vídeos prontos: reconhecer cada um mesmo depois de renomeado ou movido, e nunca perder o que já foi postado.

Todo vídeo novo leva um identificador na etiqueta "comment" do MP4, o mesmo que fica no montagem.json da versão.
Você pode renomear o arquivo ou arrumá-lo em subpastas da pasta de vídeos prontos: ele é achado pelo
identificador. Vídeos de antes disso são achados pela data (gravado na hora do "renderizado_em") e pela duração.
"""
from __future__ import annotations

import os
import subprocess
import time
import uuid
from datetime import datetime
from pathlib import Path

from . import midia

PREFIXO = "edito-drone:"
TOLERANCIA_DATA = 60.0      # s entre a data do arquivo e o "renderizado_em" (medido: 3 a 8 s)
TOLERANCIA_DURACAO = 0.1    # s

_ids: dict[tuple, str | None] = {}


def novo_id() -> str:
    return uuid.uuid4().hex[:12]


def id_do_video(arq: Path) -> str | None:
    """Identificador gravado no MP4 (memorizado enquanto o arquivo não mudar), ou None."""
    try:
        st = arq.stat()
    except OSError:
        return None
    chave = (str(arq), st.st_size, st.st_mtime_ns)
    if chave not in _ids:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags=comment", "-of",
                            "default=nw=1:nk=1", str(arq)], capture_output=True, text=True, encoding="utf-8",
                           errors="replace")
        txt = (r.stdout or "").strip()
        _ids[chave] = txt[len(PREFIXO):] if txt.startswith(PREFIXO) else None
    return _ids[chave]


def _do_mesmo_render(arq: Path, dir_versao: Path, j: dict) -> float | None:
    """Vídeo sem identificador: distância (s) entre a data dele e a do render, se a duração também bate."""
    try:
        quando = datetime.fromisoformat(j["renderizado_em"]).timestamp() if j.get("renderizado_em") \
            else (dir_versao / "montagem.json").stat().st_mtime
        dt = abs(arq.stat().st_mtime - quando)
        dur = float(j.get("duracao_total") or j.get("duracao") or 0)
        if dt > TOLERANCIA_DATA or dur <= 0 or abs(midia.probe(arq).duracao - dur) > TOLERANCIA_DURACAO:
            return None
    except (OSError, ValueError, TypeError, midia.ErroMidia):
        return None
    return dt


def localizar(montagens: dict[Path, dict]) -> dict[Path, Path]:
    """Onde está hoje o vídeo de cada montagem (pasta da versão -> arquivo). Fica de fora quem não existe mais."""
    onde: dict[Path, Path] = {}
    faltam: dict[Path, dict] = {}
    for d, j in montagens.items():
        if not j.get("final"):
            continue
        f = Path(j["final"])
        if f.is_file() and id_do_video(f) in (j.get("id"), None):
            onde[d] = f
        else:
            faltam[d] = j
    if not faltam or not midia.PASTA_FINAIS.is_dir():
        return onde
    usados = {f.resolve() for f in onde.values()}
    soltos = [f for f in midia.PASTA_FINAIS.rglob("*.mp4") if ".tmp" not in f.name and f.resolve() not in usados]
    por_id = {i: f for f in soltos if (i := id_do_video(f))}
    sem_id = [f for f in soltos if not id_do_video(f)]
    pares = []
    for d, j in faltam.items():
        if j.get("id"):
            if j["id"] in por_id:
                onde[d] = por_id[j["id"]]
        else:
            pares += [(dt, str(f), d, f) for f in sem_id if (dt := _do_mesmo_render(f, d, j)) is not None]
    pegos: set[Path] = set()
    for _, _, d, f in sorted(pares, key=lambda x: x[:2]):  # a data mais próxima primeiro, um vídeo por versão
        if d not in onde and f not in pegos:
            onde[d] = f
            pegos.add(f)
    return onde


def insistir(acao, tentativas: int = 6, espera: float = 0.5):
    """Roda `acao` de novo enquanto o Windows disser que o arquivo está em uso (player, antivírus, OneDrive)."""
    for k in range(tentativas):
        try:
            return acao()
        except PermissionError:
            if k == tentativas - 1:
                raise
            time.sleep(espera)


def trocar_arquivo(novo: Path, destino: Path) -> None:
    insistir(lambda: os.replace(novo, destino))
