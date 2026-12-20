"""Gabarito: registro das suas escolhas (incluir/tirar cena, recorte manual…) para medir o acerto da
triagem e calibrar a nota. Uma linha JSON por evento em _edicao/triagem/escolhas.jsonl; o arquivo fica
fora do triagem.json, então sobrevive a rodar a triagem de novo."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from . import projeto

CAMPOS_CENA = ("id", "arquivo", "inicio", "fim", "duracao", "orientacao", "nota", "motivo")


def arquivo(pasta: Path) -> Path:
    return projeto.dir_edicao(pasta) / "triagem" / "escolhas.jsonl"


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


def _cena(p: dict) -> dict:
    return {"id": p["cena"], "arquivo": p["arquivo"], "inicio": p["inicio_fonte"],
            "fim": round(p["inicio_fonte"] + p["dur_fonte"], 3), "nota": p.get("nota")}


def planos(doc_planos: list[dict]) -> list[dict]:
    """As cenas do storyboard inteiro, para saber com quem a cena trocada dividia o vídeo."""
    return [{k: v for k, v in _cena(p).items() if k != "nota"} for p in doc_planos]


def trocas(antes: list[dict], depois: list[dict]) -> list[dict]:
    """O que mudou de cena entre duas versões dos planos: posição, papel, a cena que saiu e a que entrou (com
    arquivo e trecho, que continuam valendo se a triagem renumerar as cenas) e as notas das duas."""
    return [{"n": a["n"], "de": len(antes), "papel": a.get("papel") or "", "saiu": _cena(a), "entrou": _cena(b)}
            for a, b in zip(antes, depois) if a["cena"] != b["cena"]]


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
