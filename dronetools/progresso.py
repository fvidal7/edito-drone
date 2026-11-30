"""Progresso estruturado: os comandos imprimem linhas `@@progresso {json}` que a interface lê (em vez de
adivinhar pelo texto do log) para mostrar a barra e o tempo restante. No terminal elas só aparecem
como uma linha a mais."""
from __future__ import annotations

import json
import sys
import threading

PREFIXO = "@@progresso "
_trava = threading.Lock()


def evento(frac: float, etapa: str = "", **extra) -> None:
    """`frac` = fração concluída da tarefa inteira (0-1)."""
    dados = {"frac": round(min(1.0, max(0.0, float(frac))), 4), "etapa": etapa, **extra}
    with _trava:
        print(PREFIXO + json.dumps(dados, ensure_ascii=False), flush=True)
        sys.stdout.flush()


def ler(linha: str) -> dict | None:
    if not linha.startswith(PREFIXO):
        return None
    try:
        return json.loads(linha[len(PREFIXO):])
    except ValueError:
        return None
