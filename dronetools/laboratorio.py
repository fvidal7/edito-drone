"""Laboratório de acerto: reavalia um voo já triado a partir do cache, sem decodificar vídeo (segundos).

Serve para testar limites e pesos novos antes de virarem padrão, e como regressão: com os mesmos
parâmetros, a reavaliação tem que reproduzir o triagem.json. Também mede o acerto contra o gabarito
(as suas escolhas registradas em escolhas.jsonl) e confere o movimento medido pela imagem contra o da
telemetria nos takes da DJI. Nada é gravado.
"""
from __future__ import annotations

import collections
import json
from dataclasses import asdict, fields
from pathlib import Path

import numpy as np

from . import gabarito, midia, projeto, telemetria, triagem, vista


def _info_do_resumo(pasta: Path, a: dict) -> midia.InfoVideo:
    """InfoVideo do original (ffprobe, só metadados); se o original sumiu, do resumo gravado na triagem
    (a duração ali é arredondada, então as pontas podem variar um quadro de análise)."""
    video = midia.caminho_take(pasta, a["arquivo"])
    if video.exists():
        try:
            return midia.probe(video)
        except midia.ErroMidia:
            pass
    w, h = (int(x) for x in a["resolucao"].split("x"))
    return midia.InfoVideo(caminho=video, largura=w, altura=h, fps=float(a["fps"]),
                           duracao=float(a["duracao"]), rotacao=0, codec=a.get("codec", "?"),
                           pix_fmt="?", transfer="?")


def reavaliar(pasta: Path, mudancas: dict | None = None, manter_manuais: bool = True,
              arq_pesos: Path | None = None) -> dict:
    """Reaplica a avaliação sobre o cache com os parâmetros do triagem.json (+ `mudancas`) e os pesos
    padrão (+ `arq_pesos`). Devolve {"doc_atual", "cenas", "arquivos", "ids", "parametros",
    "sem_cache", "medicoes", "tels"}."""
    pasta = pasta.resolve()
    saida = pasta / midia.PASTA_SAIDA / "triagem"
    arq = projeto.arq_triagem(pasta)
    if not arq.exists():
        raise midia.ErroMidia(f"voo ainda não triado: {pasta}")
    doc = json.loads(arq.read_text(encoding="utf-8"))
    validos = {f.name for f in fields(triagem.Parametros)}
    p = triagem.Parametros(**{k: v for k, v in {**doc.get("parametros", {}), **(mudancas or {})}.items()
                              if k in validos})
    infos, resultados, tels, sem_cache, hls = {}, {}, {}, [], {}
    for a in doc["arquivos"]:
        if a.get("erro"):
            continue
        if a.get("hiperlapse") is not None:
            hls[a["arquivo"]] = a["hiperlapse"]
        info = _info_do_resumo(pasta, a)
        # sem o original (voo movido/arquivado) ainda dá para usar o cache, só não dá para validá-lo
        existe = info.caminho.exists()
        dados = triagem.ler_cache(info, saida / "cache", p.limiar_cena, validar=existe)
        infos[a["arquivo"]] = info
        tels[a["arquivo"]] = telemetria.carregar(info.caminho, saida / "cache", validar=existe)
        if dados is None:
            sem_cache.append(a["arquivo"])
        else:
            resultados[a["arquivo"]] = dados
    cenas, arquivos, ids = triagem.avaliar_voo(infos, resultados, p, doc, manter_manuais, tels,
                                               triagem.carregar_pesos(arq_pesos), hiperlapses=hls)
    return {"doc_atual": doc, "cenas": [asdict(c) for c in cenas], "arquivos": arquivos, "ids": ids,
            "parametros": asdict(p), "sem_cache": sem_cache, "medicoes": resultados, "tels": tels}


def resumo(cenas: list[dict]) -> dict:
    sel = [c for c in cenas if c["selecionada"]]
    notas = sorted(c["nota"] for c in sel)

    def rotulo(c: dict) -> str:
        if c["motivo"].startswith(("início", "fim")):
            return c["motivo"].split(":")[0]
        return c["motivo"] or "tirada à mão"
    motivos = collections.Counter(rotulo(c) for c in cenas if not c["selecionada"])
    manobras = collections.Counter((c.get("manobra") or "?") for c in sel)
    return {"selecionadas": len(sel), "descartadas": len(cenas) - len(sel),
            "duracao_selecionada_s": round(sum(c["duracao"] for c in sel), 1),
            "nota_min": notas[0] if notas else None, "nota_max": notas[-1] if notas else None,
            "nota_p10": round(float(np.percentile(notas, 10)), 1) if notas else None,
            "nota_p90": round(float(np.percentile(notas, 90)), 1) if notas else None,
            "motivos": dict(motivos.most_common()), "manobras": dict(manobras.most_common())}


def _decisoes(pasta: Path) -> dict[tuple, bool]:
    """Última decisão sua por trecho: (arquivo, início, fim) -> incluir?"""
    decisoes: dict[tuple, bool] = {}
    for e in gabarito.ler(pasta):
        if e.get("evento") in ("incluir", "tirar") and e.get("arquivo"):
            decisoes[(e["arquivo"], round(e["inicio"], 1), round(e["fim"], 1))] = e["evento"] == "incluir"
    return decisoes


def _estrelas(pasta: Path) -> list[tuple]:
    """Trechos com ★ hoje, pelo último evento de cada um no gabarito: (arquivo, início, fim)."""
    estado: dict[tuple, bool] = {}
    for e in gabarito.ler(pasta):
        if e.get("evento") in ("estrela", "sem_estrela", "nunca", "tirar") and e.get("arquivo"):
            k = (e["arquivo"], round(e["inicio"], 1), round(e["fim"], 1))
            if e["evento"] == "estrela":
                estado[k] = True
            elif k in estado:
                estado[k] = False
    return [k for k, v in estado.items() if v]


def _erro_de_corte(pasta: Path) -> dict | None:
    """Quanto você moveu o início/fim das cenas (eventos "ajuste"), em segundos."""
    d = [abs(e["inicio_novo"] - e["inicio_antes"]) + abs(e["fim_novo"] - e["fim_antes"])
         for e in gabarito.ler(pasta) if e.get("evento") == "ajuste" and "inicio_novo" in e]
    return {"ajustes": len(d), "media_s": round(float(np.mean(d)), 2)} if d else None


def _aprovado_auto(cenas: list[dict], arquivo: str, ini: float, fim: float) -> bool:
    """O automático "incluiria" o trecho se a maior parte dele cai em cenas aprovadas."""
    auto = [c for c in cenas if c["arquivo"] == arquivo and not c.get("manual")]
    aprovado = sum(midia.sobreposicao(ini, fim, c["inicio"], c["fim"]) for c in auto if c["selecionada"])
    return aprovado >= 0.5 * (fim - ini)


def confronto_gabarito(pasta: Path, cenas: list[dict]) -> dict | None:
    """Acerto do automático (estas cenas, sem reaplicar as suas escolhas) contra as suas decisões.
    Compara pela sobreposição no arquivo, então vale mesmo depois de re-triar.
      falsos positivos: o automático aprova e você tirou;
      falsos negativos: o automático descarta e você incluiu (inclui pontas cortadas que você reativou);
      topo: das cenas que você incluiu à mão, quantas estão entre as 10 maiores notas."""
    decisoes = _decisoes(pasta)
    if not decisoes and not _estrelas(pasta):
        return None
    fp = fn = concorda = 0
    for (arquivo, ini, fim), incluir in decisoes.items():
        auto = _aprovado_auto(cenas, arquivo, ini, fim)
        concorda += auto == incluir
        fp += auto and not incluir
        fn += incluir and not auto
    aprovadas = [c for c in cenas if c["selecionada"]]
    top10 = sorted(aprovadas, key=lambda c: -c["nota"])[:10]
    incluidas = [k for k, v in decisoes.items() if v]
    no_topo = sum(1 for (arq, ini, fim) in incluidas
                  if any(c["arquivo"] == arq and midia.sobreposicao(ini, fim, c["inicio"], c["fim"]) > 0.5 * (fim - ini)
                         for c in top10))
    tiradas = len(decisoes) - len(incluidas)
    estrelas = _estrelas(pasta)
    estrelas_topo = sum(1 for (arq, ini, fim) in estrelas
                        if any(c["arquivo"] == arq and midia.sobreposicao(ini, fim, c["inicio"], c["fim"])
                               > 0.5 * (fim - ini) for c in top10))
    return {"decisoes": len(decisoes), "concorda": concorda, "incluidas_a_mao": len(incluidas),
            "tiradas_a_mao": tiradas, "falsos_positivos": fp, "falsos_negativos": fn,
            "falsos_positivos_pct": round(100 * fp / max(len(aprovadas), 1), 1),
            "incluidas_no_top10": no_topo, "estrelas": len(estrelas), "estrelas_no_top10": estrelas_topo,
            "erro_de_corte": _erro_de_corte(pasta)}


def confronto_trocas(pasta: Path, cenas: list[dict]) -> dict | None:
    """As cenas que você trocou no storyboard contra as regras da escolha automática: em quantas trocas a regra já
    apontava para o seu lado. `vista`: a que saiu repetia a vista de outro plano e a que entrou não; `final`: no
    último plano, a que entrou fecha melhor; `lugar`: a troca tirou pulos entre lugares. `para_tras`: trocas em que
    alguma regra apontava para o lado contrário. Eventos antigos, sem os planos vizinhos, só contam no `final`."""
    from . import montagem

    vistas = vista.Vistas(pasta / midia.PASTA_SAIDA / "triagem")
    vista.marcar_lugares(cenas, vistas)

    def achar(e: dict) -> dict | None:
        return montagem.cena_do_plano(cenas, {"cena": e["id"], "arquivo": e["arquivo"], "inicio_fonte": e["inicio"],
                                              "dur_fonte": e["fim"] - e["inicio"]})

    r = {"trocas": 0, "com_vizinhos": 0, "vista": 0, "final": 0, "lugar": 0, "alguma": 0, "para_tras": 0}
    for ev in gabarito.validas(gabarito.ler(pasta)):
        for t in ev.get("trocas") or []:
            if not isinstance(t.get("saiu"), dict):
                continue
            a, b = achar(t["saiu"]), achar(t["entrou"])
            if a is None or b is None:
                continue
            r["trocas"] += 1
            saldo: dict[str, int] = {}
            if t["n"] == t.get("de"):
                saldo["final"] = int(np.sign(montagem.fechamento(b) - montagem.fechamento(a)))
            planos = ev.get("planos_antes") or []
            if planos:
                r["com_vizinhos"] += 1
                k = t["n"] - 1

                def repete(c: dict, e: dict) -> bool:
                    return any(vistas.pedacos_iguais(c, e["inicio"], e["fim"] - e["inicio"], o, p["inicio"],
                                                     p["fim"] - p["inicio"])
                               for j, p in enumerate(planos) if j != k and (o := achar(p)) is not None)

                def pulos(c: dict) -> int:
                    viz = [achar(planos[j]) for j in (k - 1, k + 1) if 0 <= j < len(planos)]
                    return sum(v is not None and v.get("_lugar") != c.get("_lugar") for v in viz)
                saldo["vista"] = int(repete(a, t["saiu"])) - int(repete(b, t["entrou"]))
                saldo["lugar"] = int(np.sign(pulos(a) - pulos(b)))
            for regra, v in saldo.items():
                r[regra] += v > 0
            r["alguma"] += any(v > 0 for v in saldo.values())
            r["para_tras"] += any(v < 0 for v in saldo.values())
    return r if r["trocas"] else None


def correlacao_movimento(r: dict) -> dict | None:
    """Velocidade da imagem (por cena aprovada, %/s) contra a da telemetria, por correlação de postos
    (Spearman): contra a velocidade do drone (m/s) e contra a velocidade angular estimada da cena
    (°/s, telemetria.angular — o que a câmera de fato vê). Mede quanto a imagem sozinha acompanha o voo."""
    from scipy.stats import spearmanr

    img, vel, ang = [], [], []
    for c in r["cenas"]:
        m = c["metricas"]
        if c["selecionada"] and "velocidade_m_s" in m and "angular_graus_s" in m:
            img.append(m["velocidade_pct_s"])
            vel.append(m["velocidade_m_s"])
            ang.append(m["angular_graus_s"])
    if len(img) < 5:
        return None
    return {"cenas": len(img), "imagem_x_velocidade": round(float(spearmanr(img, vel).statistic), 2),
            "imagem_x_angular": round(float(spearmanr(img, ang).statistic), 2)}


def executar(pasta: Path, mudancas: dict, manter_manuais: bool = True, arq_pesos: Path | None = None) -> int:
    r = reavaliar(pasta, mudancas, manter_manuais, arq_pesos)
    atual = r["doc_atual"]
    novo = resumo(r["cenas"])
    antes = resumo(atual["cenas"])
    print(f"voo: {pasta.name}  ({len(atual['arquivos'])} arquivos, {len(r['cenas'])} cenas na reavaliação)")
    if r["sem_cache"]:
        print(f"AVISO: {len(r['sem_cache'])} arquivos sem cache válido (rode a triagem): {', '.join(r['sem_cache'][:5])}")
    if mudancas:
        print("mudanças: " + ", ".join(f"{k}={v}" for k, v in mudancas.items()))
    if arq_pesos:
        print(f"pesos: {arq_pesos}")
    for rotulo, x in (("triagem.json", antes), ("reavaliação", novo)):
        print(f"  {rotulo:<13} {x['selecionadas']:>3} aprovadas ({x['duracao_selecionada_s']}s) · "
              f"{x['descartadas']:>3} fora · notas {x['nota_min']}–{x['nota_max']} "
              f"(p10–p90 {x['nota_p10']}–{x['nota_p90']})")
    print("  motivos de descarte (reavaliação): "
          + (", ".join(f"{k} {v}" for k, v in novo["motivos"].items()) or "nenhum"))
    print("  manobras (aprovadas): " + (", ".join(f"{k} {v}" for k, v in novo["manobras"].items()) or "—"))
    lim = r["ids"]["limites"]
    print(f"  limites: tremor {lim['tremor']:g}% · solavanco {lim['acel']:g}%/s²"
          + (" (adaptados ao voo)" if lim.get("adaptativo") else ""))
    mov = correlacao_movimento(r)
    if mov:
        print(f"movimento: imagem × telemetria em {mov['cenas']} cenas — velocidade ρ={mov['imagem_x_velocidade']}, "
              f"velocidade angular ρ={mov['imagem_x_angular']}")
    top = sorted((c for c in r["cenas"] if c["selecionada"]), key=lambda c: -c["nota"])[:5]
    if top:
        print("top 5: " + " · ".join(f"{c['id']} {midia.nome_curto(c['arquivo'])} {c['nota']} "
                                     f"({c.get('manobra') or '?'})" for c in top))
    # o confronto é com o automático puro (sem reaplicar as suas escolhas, senão concordaria sempre)
    g = confronto_gabarito(pasta, reavaliar(pasta, mudancas, False, arq_pesos)["cenas"])
    if g:
        print(f"gabarito: {g['concorda']} de {g['decisoes']} escolhas suas batem com o automático "
              f"({g['incluidas_a_mao']} incluídas e {g['tiradas_a_mao']} tiradas à mão)")
        print(f"  falsos positivos {g['falsos_positivos']} ({g['falsos_positivos_pct']}% das aprovadas) · "
              f"falsos negativos {g['falsos_negativos']} · incluídas por você no top-10: "
              f"{g['incluidas_no_top10']} de {g['incluidas_a_mao']}")
        if g["estrelas"]:
            print(f"  ★ no top-10 das notas: {g['estrelas_no_top10']} de {g['estrelas']} (meta: 7 de 10)")
        if g["erro_de_corte"]:
            print(f"  erro de corte: você moveu início/fim {g['erro_de_corte']['ajustes']} vezes, "
                  f"{g['erro_de_corte']['media_s']} s em média")
    t = confronto_trocas(pasta, r["cenas"])
    if t:
        print(f"trocas no storyboard: {t['trocas']}; as regras já apontavam para a sua escolha em {t['alguma']} "
              f"(vista repetida {t['vista']}, plano final {t['final']}, menos pulos {t['lugar']}) e para o lado "
              f"contrário em {t['para_tras']}"
              + (f" · {t['trocas'] - t['com_vizinhos']} antigas, sem os planos vizinhos"
                 if t["com_vizinhos"] < t["trocas"] else ""))
    if not g:
        print("gabarito: nenhuma escolha registrada ainda (incluir/tirar cenas na interface vai registrando)")
    return 0
