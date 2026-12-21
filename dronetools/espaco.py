"""Liberar espaço: o que a _saida de um voo ocupa, por tipo, e apagar só o que você marcar.

Tudo aqui pode ser refeito. O que não pode (escolhas, storyboards, ★ postado) fica em _edicao, e os vídeos
prontos ficam na pasta deles: nada disso passa por este módulo.
"""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from . import midia


@dataclass(frozen=True)
class Item:
    rotulo: str
    detalhe: str
    marcado: bool               # já vem marcado na janela
    padroes: tuple[str, ...]    # dentro de _saida


ITENS = {
    "clipes": Item("Planos soltos para o CapCut", "só servem para montar no CapCut", True,
                   ("*/*/clipes", "recortes/*/*/*/clipes")),
    "cache_planos": Item("Planos guardados", "aceleram gerar de novo; o próximo vídeo demora mais", True,
                         ("cache_planos",)),
    "previas": Item("Prévias rápidas", "é só pedir a prévia de novo", True,
                    ("planos/*_previa.mp4", "recortes/*/planos/*_previa.mp4")),
    "proxy": Item("Players da triagem", "refeitos quando você abre o take", True, ("triagem/proxy",)),
    "cor": Item("Comparações de cor", "é só comparar de novo", True, ("cor",)),
    "takes": Item("Takes soltos exportados", "confira se já usou: você exportou à mão", False,
                  ("takes", "vertical/takes")),
    "analise": Item("Análise da triagem", "miniaturas e medições; a triagem precisa rodar de novo", False,
                    ("triagem/cache", "triagem/miniaturas")),
    "hiperlapse": Item("Vídeos dos hiperlapses", "refeitos das fotos (2 a 6 min cada) na triagem ou ao gerar um vídeo",
                       False, (midia.PASTA_HIPERLAPSE,)),
}


def _alvos(pasta: Path, item: str) -> list[Path]:
    saida = pasta / midia.PASTA_SAIDA
    return [p for padrao in ITENS[item].padroes for p in sorted(saida.glob(padrao))]


def _arquivos(pasta: Path, item: str) -> list[os.stat_result]:
    out = []
    for alvo in _alvos(pasta, item):
        for f in alvo.rglob("*") if alvo.is_dir() else [alvo]:
            if f.is_file():
                out.append(os.stat(f))
    return out


def medir(pasta: Path, escolhidos: list[str] | None = None) -> dict:
    """Tamanho de cada item e quanto os `escolhidos` (padrão: os já marcados) liberam de fato. O mesmo plano pode
    estar em dois itens sem ocupar o dobro (hardlink): só é liberado quando sai dos dois."""
    por_item = {k: _arquivos(pasta, k) for k in ITENS}
    if escolhidos is None:
        escolhidos = [k for k, i in ITENS.items() if i.marcado]
    vistos: dict[tuple, int] = {}
    livre = 0
    for k in dict.fromkeys(escolhidos):
        for st in por_item.get(k, []):
            chave = (st.st_dev, st.st_ino)
            vistos[chave] = vistos.get(chave, 0) + 1
            if vistos[chave] == max(1, st.st_nlink):
                livre += st.st_size
    return {"itens": [{"item": k, "rotulo": i.rotulo, "detalhe": i.detalhe, "marcado": i.marcado,
                       "mb": round(sum({(st.st_dev, st.st_ino): st.st_size for st in por_item[k]}.values()) / 1e6, 1)} for k, i in ITENS.items()],
            "liberavel_mb": round(livre / 1e6, 1)}


def liberar(pasta: Path, escolhidos: list[str]) -> list[str]:
    """Apaga os itens escolhidos. Devolve o que não deu para apagar (aberto em outro programa)."""
    presos = []
    for k in escolhidos:
        for alvo in _alvos(pasta, k):
            if alvo.is_dir():
                shutil.rmtree(alvo, ignore_errors=True)
            else:
                try:
                    alvo.unlink(missing_ok=True)
                except OSError:
                    pass
            if alvo.exists():
                presos.append(alvo.name)
    return presos
