"""Recortes: listas nomeadas de cenas de um voo para vídeos específicos (ex.: só os takes de um motoqueiro).

Um recorte não mexe na triagem: o usar/não usar, ★ e ⛔ continuam valendo para os vídeos gerais. Ao gerar
"do recorte", a montagem usa só as cenas dele — marcadas como usar ou não (a triagem pode ter descartado
uma cena por "rápido" que, num vídeo de moto, é das melhores); as ⛔ continuam de fora.

  _edicao/recortes/<recorte>/recorte.json                        {"nome", "recorte", "criado_em", "cenas": [...]}
  _edicao/recortes/<recorte>/planos/<formato>.json               storyboard do recorte
  _edicao/recortes/<recorte>/<formato>/<musica>/montagem.json    o plano que gerou cada versão
  _saida/recortes/<recorte>/…                                    prévia rápida e o resto que se refaz

Cada cena entra com o ID e o trecho do arquivo (arquivo, início, fim): se a triagem rodar de novo e os
IDs mudarem, o recorte reencontra as cenas pelo trecho (inclusive se uma cena virou duas).
"""
from __future__ import annotations

import shutil
from datetime import datetime
from pathlib import Path

from . import cor, girar, melhores, midia, projeto, vista

ARQ = "recorte.json"


def dir_recortes(pasta: Path) -> Path:
    return projeto.dir_edicao(pasta) / projeto.PASTA_RECORTES


def _arq(pasta: Path, recorte: str) -> Path:
    return projeto.dir_edicao(pasta, recorte) / ARQ


def listar(pasta: Path) -> list[dict]:
    """Recortes do voo, na ordem em que foram criados."""
    out = []
    base = dir_recortes(pasta)
    for d in base.iterdir() if base.is_dir() else []:
        if d.is_dir() and projeto.SLUG_RECORTE.fullmatch(d.name) and (d / ARQ).is_file():
            try:
                out.append(projeto.ler_json(d / ARQ))
            except ValueError:
                continue
    return sorted(out, key=lambda r: (r.get("criado_em", ""), r.get("recorte", "")))


def carregar(pasta: Path, recorte: str) -> dict:
    arq = _arq(pasta, recorte)
    try:
        doc = projeto.ler_json(arq)
    except ValueError:
        doc = None
    if not doc:
        raise midia.ErroMidia(f"recorte '{recorte}' não existe neste voo")
    doc.setdefault("cenas", [])
    return doc


def salvar(pasta: Path, doc: dict) -> None:
    projeto.gravar_json(_arq(pasta, doc["recorte"]), doc)


def criar(pasta: Path, nome: str, cenas: list[dict] | None = None, ids: list[str] | None = None) -> dict:
    """Recorte novo, vazio ou já com as cenas `ids` (das `cenas` da triagem)."""
    nome = " ".join((nome or "").split())[:60]
    base = cor.slug(nome)[:36].strip("-")
    if not base:
        raise midia.ErroMidia("dê um nome ao recorte (ex.: motoqueiro azul)")
    existentes = {r["recorte"] for r in listar(pasta)}
    if any(r.get("nome", "").lower() == nome.lower() for r in listar(pasta)):
        raise midia.ErroMidia(f"já existe um recorte chamado '{nome}'")
    recorte, k = base, 2
    while recorte in existentes or projeto.dir_edicao(pasta, recorte).exists():
        recorte, k = f"{base}-{k}", k + 1
    doc = {"nome": nome, "recorte": recorte, "criado_em": datetime.now().isoformat(timespec="seconds"), "cenas": []}
    if ids:
        doc = alterar(doc, cenas or [], ids, True)
    salvar(pasta, doc)
    return doc


def apagar(pasta: Path, recorte: str) -> None:
    """Apaga o recorte e o storyboard dele. Versões já geradas (montagem.json e planos limpos) ficam, para
    os vídeos prontos continuarem ligados ao plano que os gerou; sem elas, a pasta some inteira."""
    d = projeto.dir_edicao(pasta, recorte)
    if not (d / ARQ).is_file():
        raise midia.ErroMidia(f"recorte '{recorte}' não existe neste voo")
    (d / ARQ).unlink()
    s = projeto.dir_saida(pasta, recorte)
    for x in (d / "planos", s / "planos"):
        shutil.rmtree(x, ignore_errors=True)
    if not any(d.rglob("montagem.json")):
        for x in (d, s):
            shutil.rmtree(x, ignore_errors=True)


# --------------------------------------------------------------------------- cenas

def _cobre(e: dict, c: dict) -> bool:
    """A entrada `e` do recorte corresponde à cena `c` da triagem atual? Mesmo ID cobrindo o trecho; ou
    (triagem refeita) o mesmo arquivo com metade ou mais do menor dos dois trechos em comum. Os pedaços que
    você cortou de uma cena ("cortado à mão") não entram por sobreposição: saíram de propósito."""
    if c["arquivo"] != e.get("arquivo"):
        return False
    s = midia.sobreposicao(float(e["inicio"]), float(e["fim"]), float(c["inicio"]), float(c["fim"]))
    if s <= 0:
        return False
    if c["id"] == e.get("id"):
        return True
    if c.get("motivo") == projeto.MOTIVO_CORTE:
        return False
    return s >= 0.5 * min(float(e["fim"]) - float(e["inicio"]), float(c["fim"]) - float(c["inicio"]))


def cenas_do_recorte(doc: dict, cenas: list[dict]) -> list[dict]:
    """As cenas da triagem atual que estão no recorte, na ordem da triagem (as ⛔ também: quem filtra é a
    montagem)."""
    entradas = doc.get("cenas", [])
    return [c for c in cenas if any(_cobre(e, c) for e in entradas)]


def ids_do_recorte(pasta: Path, recorte: str, cenas: list[dict]) -> set[str]:
    return {c["id"] for c in cenas_do_recorte(carregar(pasta, recorte), cenas)}


def _entrada(c: dict) -> dict:
    return {"id": c["id"], "arquivo": c["arquivo"], "inicio": round(float(c["inicio"]), 2),
            "fim": round(float(c["fim"]), 2)}


def alterar(doc: dict, cenas: list[dict], ids: list[str], incluir: bool) -> dict:
    """Põe (ou tira) as cenas `ids` no recorte. As entradas são regravadas a partir das cenas atuais, então
    o recorte acompanha os trechos ajustados à mão na triagem."""
    por_id = {c["id"]: c for c in cenas}
    faltando = [i for i in ids if i not in por_id]
    if faltando:
        raise midia.ErroMidia(f"cena {faltando[0]} não existe na triagem")
    atuais = cenas_do_recorte(doc, cenas)
    alvo = {i for i in ids}
    if incluir:
        novas = atuais + [por_id[i] for i in ids if all(c["id"] != i for c in atuais)]
    else:
        novas = [c for c in atuais if c["id"] not in alvo]
    ordem = {c["id"]: k for k, c in enumerate(cenas)}
    novas.sort(key=lambda c: ordem[c["id"]])
    doc["cenas"] = [_entrada(c) for c in novas]
    doc["alterado_em"] = datetime.now().isoformat(timespec="seconds")
    return doc


def resumo(doc: dict, cenas: list[dict]) -> dict:
    """O que a interface mostra de um recorte: nome, cenas atuais e quanto material bom elas somam ("horizontais": as
    que entram no 16:9, contando as verticais que giram; ver montagem.marcar_giros)."""
    cs = cenas_do_recorte(doc, cenas)
    validas = [c for c in cs if not c.get("nunca")]
    return {"recorte": doc["recorte"], "nome": doc.get("nome") or doc["recorte"], "ids": [c["id"] for c in cs],
            "cenas": len(validas), "nunca": len(cs) - len(validas),
            "horizontais": sum(1 for c in validas if c["orientacao"] == "horizontal" or girar.vira(c)),
            "duracao_s": round(sum(float(c["duracao"]) for c in validas), 1),
            "duracao_horizontais_s": round(sum(float(c["duracao"]) for c in validas
                                               if c["orientacao"] == "horizontal" or girar.vira(c)), 1)}


def sugestoes(pasta: Path, cenas: list[dict]) -> list[dict]:
    """Um recorte por lugar do voo: [{nome, ids, miniatura, duracao_s}], só com as cenas selecionadas. Vazio num voo
    de um lugar só. Sai da lista o lugar que já tem um recorte (metade das cenas dele num recorte só dali). Na
    biblioteca dos melhores takes, por mês e ano em vez de lugar (melhores.periodos)."""
    if melhores.eh(pasta):
        return melhores.periodos(pasta, cenas, [(r, {c["id"] for c in cenas_do_recorte(r, cenas)}) for r in listar(pasta)])
    vistas = vista.Vistas(pasta / midia.PASTA_SAIDA / "triagem")
    boas = [[c for c in g if c["selecionada"] and not c.get("nunca")] for g in vistas.lugares(cenas)]
    boas = [g for g in boas if len(g) >= 2]
    if len(boas) < 2:
        return []
    feitos = [ids_do_recorte(pasta, r["recorte"], cenas) for r in listar(pasta)]
    out = []
    for k, g in enumerate(boas, 1):
        ids = {c["id"] for c in g}
        if any(len(ids & f) >= 0.5 * len(ids) and len(ids & f) >= 0.5 * len(f) for f in feitos):
            continue
        melhor = max(g, key=lambda c: c["nota"])
        out.append({"nome": f"lugar {k}", "ids": [c["id"] for c in g], "miniatura": melhor.get("miniatura"),
                    "duracao_s": round(sum(float(c["duracao"]) for c in g), 1)})
    return out
