"""Gabarito: registro das suas escolhas (incluir/tirar cena, recorte manual…) para medir o acerto da
triagem e calibrar a nota. Uma linha JSON por evento em _saida/triagem/escolhas.jsonl; o arquivo fica
fora do triagem.json, então sobrevive a rodar a triagem de novo."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from . import midia

CAMPOS_CENA = ("id", "arquivo", "inicio", "fim", "duracao", "orientacao", "nota", "motivo")


def arquivo(pasta: Path) -> Path:
    return pasta / midia.PASTA_SAIDA / "triagem" / "escolhas.jsonl"


def registrar(pasta: Path, evento: str, cena: dict | None = None, **extra) -> None:
    linha: dict = {"quando": datetime.now().isoformat(timespec="seconds"), "evento": evento}
    if cena:
        linha.update({k: cena.get(k) for k in CAMPOS_CENA})
        linha["componentes"] = (cena.get("metricas") or {}).get("componentes")
    linha.update(extra)
    arq = arquivo(pasta)
    arq.parent.mkdir(parents=True, exist_ok=True)
    with arq.open("a", encoding="utf-8") as f:
        f.write(json.dumps(linha, ensure_ascii=False) + "\n")


def ler(pasta: Path) -> list[dict]:
    arq = arquivo(pasta)
    if not arq.exists():
        return []
    eventos = []
    for ln in arq.read_text(encoding="utf-8").splitlines():
        try:
            eventos.append(json.loads(ln))
        except ValueError:
            pass  # linha cortada (queda de energia etc.): ignora
    return eventos
