"""Laboratório de acerto: reavalia um voo já triado a partir do cache, sem decodificar vídeo (segundos).

Serve para testar limites e pesos novos antes de virarem padrão, e como regressão: com os mesmos
parâmetros, a reavaliação tem que reproduzir o triagem.json. Também confronta o resultado com o
gabarito (as suas escolhas registradas em escolhas.jsonl). Nada é gravado.
"""
from __future__ import annotations

import collections
import json
from dataclasses import asdict, fields
from pathlib import Path

from . import gabarito, midia, triagem


def _info_do_resumo(pasta: Path, a: dict) -> midia.InfoVideo:
    """InfoVideo do original (ffprobe, só metadados); se o original sumiu, do resumo gravado na triagem
    (a duração ali é arredondada, então as pontas podem variar um quadro de análise)."""
    if (pasta / a["arquivo"]).exists():
        try:
            return midia.probe(pasta / a["arquivo"])
        except midia.ErroMidia:
            pass
    w, h = (int(x) for x in a["resolucao"].split("x"))
    return midia.InfoVideo(caminho=pasta / a["arquivo"], largura=w, altura=h, fps=float(a["fps"]),
                           duracao=float(a["duracao"]), rotacao=0, codec=a.get("codec", "?"),
                           pix_fmt="?", transfer="?")


def reavaliar(pasta: Path, mudancas: dict | None = None, manter_manuais: bool = True) -> dict:
    """Reaplica a avaliação sobre o cache com os parâmetros do triagem.json (+ `mudancas`).
    Devolve {"doc_atual", "cenas", "arquivos", "ids", "parametros", "sem_cache"}."""
    pasta = pasta.resolve()
    saida = pasta / midia.PASTA_SAIDA / "triagem"
    arq = saida / "triagem.json"
    if not arq.exists():
        raise midia.ErroMidia(f"voo ainda não triado: {pasta}")
    doc = json.loads(arq.read_text(encoding="utf-8"))
    validos = {f.name for f in fields(triagem.Parametros)}
    p = triagem.Parametros(**{k: v for k, v in {**doc.get("parametros", {}), **(mudancas or {})}.items()
                              if k in validos})
    infos, resultados, sem_cache = {}, {}, []
    for a in doc["arquivos"]:
        if a.get("erro"):
            continue
        info = _info_do_resumo(pasta, a)
        # sem o original (voo movido/arquivado) ainda dá para usar o cache, só não dá para validá-lo
        dados = triagem.ler_cache(info, saida / "cache", p.limiar_cena, validar=info.caminho.exists())
        infos[a["arquivo"]] = info
        if dados is None:
            sem_cache.append(a["arquivo"])
        else:
            resultados[a["arquivo"]] = dados
    cenas, arquivos, ids = triagem.avaliar_voo(infos, resultados, p, doc, manter_manuais)
    return {"doc_atual": doc, "cenas": [asdict(c) for c in cenas], "arquivos": arquivos, "ids": ids,
            "parametros": asdict(p), "sem_cache": sem_cache}


def resumo(cenas: list[dict]) -> dict:
    sel = [c for c in cenas if c["selecionada"]]
    notas = sorted(c["nota"] for c in sel)
    def rotulo(c: dict) -> str:
        if c["motivo"].startswith(("início", "fim")):
            return c["motivo"].split(":")[0]
        return c["motivo"] or "tirada à mão"
    motivos = collections.Counter(rotulo(c) for c in cenas if not c["selecionada"])
    return {"selecionadas": len(sel), "descartadas": len(cenas) - len(sel),
            "duracao_selecionada_s": round(sum(c["duracao"] for c in sel), 1),
            "nota_min": notas[0] if notas else None, "nota_max": notas[-1] if notas else None,
            "motivos": dict(motivos.most_common())}


def confronto_gabarito(pasta: Path, cenas: list[dict]) -> dict | None:
    """Última decisão sua por trecho (incluir/tirar) contra o que o automático faria com esses parâmetros.
    Compara pela sobreposição no arquivo, então vale mesmo depois de re-triar."""
    decisoes: dict[tuple, bool] = {}
    for e in gabarito.ler(pasta):
        if e.get("evento") in ("incluir", "tirar") and e.get("arquivo"):
            decisoes[(e["arquivo"], round(e["inicio"], 1), round(e["fim"], 1))] = e["evento"] == "incluir"
    if not decisoes:
        return None
    concorda = 0
    for (arquivo, ini, fim), incluir in decisoes.items():
        auto = [c for c in cenas if c["arquivo"] == arquivo and not c.get("manual")
                and midia.sobreposicao(ini, fim, c["inicio"], c["fim"]) > 0]
        # o automático "incluiria" o trecho se a maior parte dele cai em cenas aprovadas
        aprovado = sum(midia.sobreposicao(ini, fim, c["inicio"], c["fim"]) for c in auto if c["selecionada"])
        if (aprovado >= 0.5 * (fim - ini)) == incluir:
            concorda += 1
    return {"decisoes": len(decisoes), "concorda": concorda,
            "incluidas_a_mao": sum(decisoes.values()), "tiradas_a_mao": len(decisoes) - sum(decisoes.values())}


def executar(pasta: Path, mudancas: dict, manter_manuais: bool = True) -> int:
    r = reavaliar(pasta, mudancas, manter_manuais)
    atual = r["doc_atual"]
    novo = resumo(r["cenas"])
    antes = resumo(atual["cenas"])
    print(f"voo: {pasta.name}  ({len(atual['arquivos'])} arquivos, {len(r['cenas'])} cenas na reavaliação)")
    if r["sem_cache"]:
        print(f"AVISO: {len(r['sem_cache'])} arquivos sem cache válido (rode a triagem): {', '.join(r['sem_cache'][:5])}")
    if mudancas:
        print("mudanças: " + ", ".join(f"{k}={v}" for k, v in mudancas.items()))
    for rotulo, x in (("triagem.json", antes), ("reavaliação", novo)):
        print(f"  {rotulo:<13} {x['selecionadas']:>3} aprovadas ({x['duracao_selecionada_s']}s) · "
              f"{x['descartadas']:>3} fora · notas {x['nota_min']}–{x['nota_max']}")
    print("  motivos de descarte (reavaliação): "
          + (", ".join(f"{k} {v}" for k, v in novo["motivos"].items()) or "nenhum"))
    # o confronto é com o automático puro (sem reaplicar as suas escolhas, senão concordaria sempre)
    g = confronto_gabarito(pasta, reavaliar(pasta, mudancas, manter_manuais=False)["cenas"])
    if g:
        print(f"gabarito: {g['concorda']} de {g['decisoes']} escolhas suas batem com o automático "
              f"({g['incluidas_a_mao']} incluídas e {g['tiradas_a_mao']} tiradas à mão)")
    else:
        print("gabarito: nenhuma escolha registrada ainda (incluir/tirar cenas na interface vai registrando)")
    return 0
