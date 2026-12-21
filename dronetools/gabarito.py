"""Gabarito: registro das suas escolhas (incluir/tirar cena, recorte manual…) para medir o acerto da
triagem e calibrar a nota. Uma linha JSON por evento em _edicao/triagem/escolhas.jsonl; o arquivo fica
fora do triagem.json, então sobrevive a rodar a triagem de novo."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from . import faixas, projeto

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
    return [{k: v for k, v in _cena(p).items() if k != "nota"} for p in faixas.todas(doc_planos)]


def trocas(antes: list[dict], depois: list[dict]) -> list[dict]:
    """O que mudou de cena entre duas versões dos planos: posição, papel, a cena que saiu e a que entrou (com
    arquivo e trecho, que continuam valendo se a triagem renumerar as cenas) e as notas das duas."""
    return [{"n": p["n"], "de": len(antes), "papel": p.get("papel") or "", "saiu": _cena(a), "entrou": _cena(b)}
            for p, r in zip(antes, depois) for a, b in zip(faixas.partes(p), faixas.partes(r)) if a["cena"] != b["cena"]]


def validas(eventos: list[dict]) -> list[dict]:
    """Sem as edições do storyboard que você desfez (Ctrl+Z): o que não ficou no vídeo não conta como preferência."""
    feitas: dict[tuple, list[int]] = {}
    desfeitas: dict[tuple, list[int]] = {}
    for i, e in enumerate(eventos):
        nome = str(e.get("evento", ""))
        if not nome.startswith("storyboard_"):
            continue
        k = (e.get("formato"), e.get("recorte"))
        f, d = feitas.setdefault(k, []), desfeitas.setdefault(k, [])
        if nome == "storyboard_desfazer":
            if f:
                d.append(f.pop())
        elif nome == "storyboard_refazer":
            if d:
                f.append(d.pop())
        else:
            f.append(i)
            fora = desfeitas.setdefault(("fora", *k), [])   # editar depois de desfazer: não dá mais para refazer
            fora += d
            d.clear()
    fora = {i for v in desfeitas.values() for i in v}
    return [e for i, e in enumerate(eventos) if i not in fora]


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
