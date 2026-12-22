"""As ilusões (ilusoes.py) nas cenas do storyboard: pôr num plano, ajustar, trocar os dois mundos de lugar e desfazer.

O plano continua sendo um só na linha do tempo. A cena dele é o primeiro take e, quando a ilusão tem dois, `faixas` guarda
o outro, como nas cenas com 3 takes juntos (faixas.py). O que é da ilusão fica em `ilusao`: o tipo e os ajustes.

A virada é diferente: ela nasce de dois planos vizinhos. O segundo entra no primeiro, com as batidas dos dois somadas, e
a passagem cai na batida em que estava o corte (`corte`). Desfazer devolve os dois planos, com o corte onde a passagem
estiver. O vídeo não muda de duração em nenhum caso."""
from __future__ import annotations

import json

from . import faixas, ilusoes, midia, montagem

NOME = {"ceu": "o mesmo céu", "virada": "a virada", "espelho": "o espelho", "planeta": "o planetinha"}


def _conferir_ceu(ctx: montagem.Contexto, p: dict, tipo: str) -> dict:
    """A cena do plano, se ela serve para a ilusão."""
    c = montagem._cena_atual(ctx, p)
    if c is None:
        raise midia.ErroMidia(f"a cena {p['cena']} saiu da triagem: troque a cena do plano {p['n']}")
    if not montagem.ceu_da_cena(ctx, {"ilusao": {"tipo": tipo}}, c):
        raise midia.ErroMidia(f"a cena {c['id']} (plano {p['n']}) quase não tem céu, e {NOME[tipo]} pede a câmera olhando para a "
                              "frente: escolha outro plano ou troque a cena")
    return c


def par(ctx: montagem.Contexto, doc: dict, p: dict, c: dict, dur: float) -> dict:
    """A cena que melhor divide o céu com `c` no plano `p`: de preferência selecionada e fora do resto do vídeo; se
    nenhuma outra tiver céu, a própria `c`, e o mundo se dobra sobre ele mesmo."""
    dono = {"ilusao": {"tipo": "ceu"}}
    usadas = {q["cena"] for q in faixas.todas(doc["planos"]) if q is not p}
    cabem = [x for x in ctx.triagem["cenas"] if x["id"] != c["id"] and not x.get("nunca")
             and (ctx.ids is None or x["id"] in ctx.ids) and montagem._material(x) >= dur - 0.05
             and montagem.serve_no_plano(ctx, dono, x)]
    grupos = [lambda x: ctx.escolhida(x) and x["id"] not in usadas, lambda x: x["id"] not in usadas, ctx.escolhida]
    grupo = next((g for g in ([x for x in cabem if f(x)] for f in grupos) if g), None)
    if not grupo:
        return c
    repetem = montagem._planos_com_a_vista(ctx, doc, p, grupo)
    return min(grupo, key=lambda x: montagem.custo_do_ceu(ctx, x, [c], x["id"] in repetem))


def aplicar(ctx: montagem.Contexto, doc: dict, n: int, tipo: str, ajustes: dict | None = None) -> dict:
    """O plano `n` vira uma ilusão. No "mesmo céu", o outro mundo é escolhido pela cor do céu; na "virada", é a cena do
    plano seguinte. Se ele já era outra ilusão, ela é desfeita antes."""
    p = montagem._plano_n(doc, n)
    il = ilusoes.normalizar({**(ajustes or {}), "tipo": tipo})
    if p.get("ilusao"):
        if p["ilusao"]["tipo"] == tipo:
            raise midia.ErroMidia(f"o plano {n} já é uma ilusão desse tipo ({ilusoes.TIPOS[tipo].nome})")
        desfazer(ctx, doc, n)
        p = montagem._plano_n(doc, n)
    if p.get("faixas"):
        raise midia.ErroMidia(f"o plano {n} tem 3 takes juntos: separe antes")
    if tipo == "virada":
        return _virar(ctx, doc, n, il)
    c = _conferir_ceu(ctx, p, tipo)
    p["ilusao"] = il
    p.pop("zoom_modo", None)
    if tipo == "ceu":
        nova = faixas.nova(p["dur_saida"])
        outra = par(ctx, doc, p, c, float(p["dur_saida"]))
        p["faixas"] = [nova]
        montagem._por_cena(ctx, doc, nova, outra)
    doc["editado"] = True
    return montagem.recalcular(ctx, doc)


def _virar(ctx: montagem.Contexto, doc: dict, n: int, il: dict) -> dict:
    p = montagem._plano_n(doc, n)
    if n >= len(doc["planos"]):
        raise midia.ErroMidia("este é o último plano: a virada precisa de uma cena depois dele")
    prox = doc["planos"][n]
    if faixas.em_faixa(prox):
        raise midia.ErroMidia(f"o plano {n + 1} já é uma ilusão ou tem 3 takes juntos: a virada precisa de uma cena comum depois")
    if p.get("legenda") and prox.get("legenda"):
        raise midia.ErroMidia(f"os planos {n} e {n + 1} têm legenda, e a virada vira um plano só: tire uma delas")
    batidas = int(p["batidas"]) + int(prox["batidas"])
    if batidas > montagem.MAX_BATIDAS:
        raise midia.ErroMidia(f"os dois planos somam {batidas} batidas; um plano vai até {montagem.MAX_BATIDAS}")
    ca, cb = (_conferir_ceu(ctx, q, "virada") for q in (p, prox))
    dur, em = float(p["dur_saida"]) + float(prox["dur_saida"]), float(p["dur_saida"])
    sai, chega = ilusoes.na_tela(em, dur)
    for c, pede in ((ca, sai), (cb, dur - chega)):
        if montagem._material(c) < pede - 0.05:
            raise midia.ErroMidia(f"a cena {c['id']} tem {montagem._material(c):.1f} s; na virada ela aparece por {pede:.1f} s, porque "
                                  "o movimento mostra os dois takes: encurte os planos ou troque a cena")
    il["corte"] = int(p["batidas"])
    outro = faixas.conteudo(prox)
    # depois da passagem, o mesmo pedaço que passava depois do corte
    outro["inicio_fonte"] = float(prox["inicio_fonte"]) - (em - chega) * float(prox.get("fator", 1.0))
    for q in (p, outro):
        q["rampa"] = 1.0
    p.update(ilusao=il, faixas=[{**faixas.nova(dur), **outro}], batidas=batidas,
             travado=bool(p.get("travado") or prox.get("travado")), legenda=p.get("legenda") or prox.get("legenda"))
    p.pop("zoom_modo", None)
    del doc["planos"][n]
    doc["editado"] = True
    return montagem.recalcular(ctx, doc)


def _da_ilusao(doc: dict, n: int) -> dict:
    p = montagem._plano_n(doc, n)
    if not p.get("ilusao"):
        raise midia.ErroMidia(f"o plano {n} não é uma ilusão")
    return p


def ajustar(ctx: montagem.Contexto, doc: dict, n: int, ajustes: dict) -> dict:
    """Muda os ajustes da ilusão do plano `n` (ilusoes.FAIXAS_DOS_AJUSTES e OPCOES) ou, numa virada, a batida da
    passagem (`corte`)."""
    p = _da_ilusao(doc, n)
    antes = p["ilusao"]
    il = ilusoes.normalizar({**antes, **ajustes, "tipo": antes["tipo"]})
    if antes["tipo"] == "virada":
        il["corte"] = max(1, min(int(p["batidas"]) - 1, int(ajustes.get("corte", antes.get("corte", 1)))))
        if il["corte"] != antes.get("corte"):
            _conferir_material(ctx, doc, p, il["corte"])
    p["ilusao"] = il
    doc["editado"] = True
    return montagem.recalcular(ctx, doc)


def _conferir_material(ctx: montagem.Contexto, doc: dict, p: dict, corte: int) -> None:
    dur, em = float(p["dur_saida"]), corte * 60.0 / float(doc["bpm"])
    sai, chega = ilusoes.na_tela(em, dur)
    for q, pede in zip(faixas.partes(p), (sai, dur - chega)):
        c = montagem._cena_atual(ctx, q)
        if c is not None and montagem._material(c) < pede - 0.1:
            raise midia.ErroMidia(f"a cena {c['id']} só tem {montagem._material(c):.1f} s: a passagem não pode ir mais para esse lado")


def inverter(ctx: montagem.Contexto, doc: dict, n: int) -> dict:
    """Troca os dois mundos de lugar."""
    p = _da_ilusao(doc, n)
    if not p.get("faixas"):
        raise midia.ErroMidia("esta ilusão tem um take só")
    a, b = faixas.partes(p)
    ca, cb = faixas.conteudo(a), faixas.conteudo(b)
    if p["ilusao"]["tipo"] == "virada":
        for q, novo in ((a, cb), (b, ca)):
            c = montagem._cena_atual(ctx, novo)
            if c is not None and montagem._material(c) < faixas.na_tela(q) - 0.05:
                raise midia.ErroMidia(f"a cena {c['id']} só tem {montagem._material(c):.1f} s, e nesse lugar apareceria por "
                                      f"{faixas.na_tela(q):.1f} s")
    faixas.por_conteudo(a, cb)
    faixas.por_conteudo(b, ca)
    doc["editado"] = True
    return montagem.recalcular(ctx, doc)


def desfazer(ctx: montagem.Contexto, doc: dict, n: int, faixa: int | None = None) -> dict:
    """O plano volta a ser comum, com o take da `faixa` (sem dizer, o dele). A virada volta a ser dois planos."""
    p = _da_ilusao(doc, n)
    il, q = p["ilusao"], montagem.parte_n(doc, n, faixa)
    doc["editado"] = True
    if il["tipo"] == "virada" and int(p["batidas"]) > 1:
        outro = p["faixas"][0]
        novo = json.loads(json.dumps({k: v for k, v in p.items() if k not in (*faixas.CAMPOS, "faixas", "ilusao", "legenda", "tela")}))
        faixas.por_conteudo(novo, faixas.conteudo(outro))
        novo["inicio_fonte"] = float(outro["inicio_fonte"]) + (float(il["em"]) - float(outro.get("atraso") or 0)) * float(outro.get("fator", 1.0))
        leg = p.get("legenda")
        if leg and leg.get("cena") == outro["cena"] != p["cena"]:
            novo["legenda"], p["legenda"] = leg, None
        novo["batidas"] = int(p["batidas"]) - int(il["corte"])
        p.update(batidas=int(il["corte"]), faixas=None, ilusao=None)
        doc["planos"].insert(n, novo)
        return montagem.recalcular(ctx, doc)
    c = faixas.conteudo(q)
    p.update(faixas=None, ilusao=None)
    if q is not p:
        faixas.por_conteudo(p, c)
    return montagem.recalcular(ctx, doc)
