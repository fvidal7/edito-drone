"""Desfazer e refazer do storyboard: as últimas 50 edições, ao lado do rascunho.

Fica em _edicao/planos/historico/<formato>.json (ou na pasta do recorte) e continua valendo depois de fechar o
programa. Cada passo guarda o storyboard inteiro de antes da edição (uns 8 KB), então qualquer ação volta igual,
inclusive montar de novo e "outra versão". Duas ações mexem fora do storyboard, e o passo guarda também isso: a ⛔ (as
marcas da cena na triagem) e a cor da cena (cor_cena.guardar)."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from . import midia, projeto

LIMITE = 50
DO_RENDER = ("final", "renderizado_em", "postado", "id")   # escritos ao gerar o vídeo, não por uma edição


def arquivo(pasta: Path, formato: str, recorte: str | None = None) -> Path:
    arq = projeto.arq_rascunho(pasta, formato, recorte)
    return arq.parent / "historico" / arq.name


def _ler(arq: Path) -> dict:
    try:
        h = projeto.ler_json(arq)
    except (ValueError, OSError):
        h = None   # ilegível: começa outro, sem impedir a edição
    h = h if isinstance(h, dict) else {}
    return {k: [e for e in h.get(k) or [] if isinstance(e, dict) and e.get("doc")] for k in ("desfazer", "refazer")}


def _gravar(arq: Path, h: dict) -> None:
    projeto.gravar_json(arq, {"versao": 1, **h}, compacto=True)


def guardar(pasta: Path, formato: str, antes: dict, texto: str, triagem: dict | None = None,
            cor: dict | None = None) -> None:
    """Anota uma edição já feita: `antes` é o storyboard como estava; `triagem`, as marcas da cena que a ação ⛔
    mudou ({"id", "arquivo", "antes", "depois"}); `cor`, a cor da cena que mudou (cor_cena.guardar)."""
    arq = arquivo(pasta, formato, antes.get("recorte"))
    h = _ler(arq)
    passo = {"texto": texto, "quando": datetime.now().isoformat(timespec="seconds"), "doc": antes}
    if triagem:
        passo["triagem"] = triagem
    if cor:
        passo["cor"] = cor
    _gravar(arq, {"desfazer": [*h["desfazer"], passo][-LIMITE:], "refazer": []})


def voltar(pasta: Path, formato: str, atual: dict, refazer: bool = False) -> tuple[dict, dict]:
    """Um passo para trás (ou para a frente). Devolve (storyboard, passo); quem chama grava o storyboard."""
    arq = arquivo(pasta, formato, atual.get("recorte"))
    h = _ler(arq)
    de, para = ("refazer", "desfazer") if refazer else ("desfazer", "refazer")
    if not h[de]:
        raise midia.ErroMidia("nada para refazer" if refazer else "nada para desfazer")
    passo = h[de].pop()
    h[para] = [*h[para], {**passo, "doc": atual}][-LIMITE:]
    doc = passo["doc"]
    if doc.get("versao_montagem") == atual.get("versao_montagem"):  # o vídeo gerado no meio continua ligado a ele
        doc.update({k: atual[k] for k in DO_RENDER if k in atual and k not in doc})
    _gravar(arq, h)
    return doc, passo


def resumo(pasta: Path, formato: str, recorte: str | None = None) -> dict:
    """Quantos passos há para cada lado e o que o próximo desfaz ou refaz."""
    h = _ler(arquivo(pasta, formato, recorte))
    d, r = h["desfazer"], h["refazer"]
    return {"desfazer": len(d), "refazer": len(r), "ultima": d[-1].get("texto", "") if d else "",
            "proxima": r[-1].get("texto", "") if r else ""}
