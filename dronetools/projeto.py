"""Arquivos do projeto de um voo: leitura e gravação dos JSONs com versão de schema e migração automática, e as
edições que a interface faz na triagem.

Cada voo tem duas pastas. <pasta>/_edicao guarda o que só você pode refazer (~1 MB) e nunca é apagada pelo
programa; <pasta>/_saida guarda o que ele refaz sozinho e pode ser apagada inteira. Nos voos de antes dessa
divisão, `preparar` leva os arquivos para a _edicao. Dentro da _edicao:

  triagem/triagem.json      cenas, notas, curvas (gerado pela triagem; editável)
  planos/<formato>.json     rascunho da montagem (storyboard): o plano que o render lê
  <formato>/<musica>/montagem.json   o plano que gerou cada vídeo pronto
  projeto.json              ajustes do voo na interface (título, música, cor)
  cor_cenas.json            a cor própria de cada cena (ver cor_cena.py)
  recortes/<recorte>/       um recorte (só algumas cenas, ex.: um motoqueiro): recorte.json, planos/<formato>.json
                            e as versões geradas em <formato>/<musica>/ (ver recortes.py)
  takes.json                o que já foi exportado em Takes soltos e para onde (ver takes.py)
  ilusoes.json              as ilusões exportadas como posts soltos (ver soltas.py)
  pixel/<id>.json           as cenas em pixel art: o quadro de onde vieram e o que foi marcado (ver pixel/obras.py)
  melhores.json             só na biblioteca dos melhores takes: de onde veio cada um (ver melhores.py)
"""
from __future__ import annotations

import json
import os
import re
import shutil
import threading
from pathlib import Path

from . import finais, midia

SCHEMA_MONTAGEM = 2   # 2: planos com batidas e trava (storyboard)
PASTA_RECORTES = "recortes"
SLUG_RECORTE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")


# --------------------------------------------------------------------------- JSON

def em_uso(acao):
    """Insiste por até 2 s enquanto o arquivo está aberto em outro pedido da página: no Windows não dá para trocar um
    arquivo que alguém está lendo, e a prévia lê a triagem e o storyboard enquanto você edita."""
    return finais.insistir(acao, 40, 0.05)


def ler_json(arq: Path) -> dict | None:
    if not arq.exists():
        return None
    return json.loads(em_uso(lambda: arq.read_text(encoding="utf-8")))


def ler_json_ou_nada(arq: Path) -> dict | None:
    """Como `ler_json`, mas um arquivo ilegível conta como inexistente."""
    try:
        return ler_json(arq)
    except (OSError, ValueError):
        return None


def gravar_json(arq: Path, dados: dict, compacto: bool = False) -> None:
    """Grava num temporário e troca: um arquivo nunca fica pela metade."""
    arq.parent.mkdir(parents=True, exist_ok=True)
    tmp = arq.with_name(arq.name + ".tmp")
    tmp.write_text(json.dumps(dados, ensure_ascii=False, indent=None if compacto else 2), encoding="utf-8")
    em_uso(lambda: os.replace(tmp, arq))


# --------------------------------------------------------------------------- pastas do voo

# o que não se refaz, como ficava na _saida; na _edicao o caminho é o mesmo
DA_EDICAO = ("projeto.json", "triagem/triagem.json", "triagem/triagem.anterior.json", "triagem/triagem.ilegivel.json",
             "triagem/escolhas.jsonl", "vertical/enquadramento.json", "planos/*.json", "*/*/montagem.json",
             "recortes/*/recorte.json", "recortes/*/planos/*.json", "recortes/*/*/*/montagem.json")
LEIA_ME = "LEIA-ME.txt"
NOTAS = {
    midia.PASTA_EDICAO: """NÃO APAGUE ESTA PASTA.

Aqui estão as suas escolhas deste voo: cenas aceitas e recusadas, estrelas, recortes, storyboards e quais
vídeos você já postou. Ocupa cerca de 1 MB e não dá para refazer.

Se mover ou copiar o voo, leve esta pasta junto.
""",
    midia.PASTA_SAIDA: """PODE APAGAR ESTA PASTA INTEIRA quando precisar de espaço.

Tudo aqui é refeito pelo Edito Drone. Depois de apagar, rode a triagem uma vez para refazer as miniaturas e as
medições: as suas escolhas continuam, porque ficam na pasta _edicao.

Antes de apagar, confira só se existem estas duas pastas:
  final    vídeos prontos de versões antigas do programa (os de hoje ficam na pasta de vídeos prontos)
  takes    takes soltos que você exportou

A pasta hiperlapse tem o vídeo montado de cada hiperlapse; ele é refeito das fotos, que ficam na pasta do voo.
""",
}
_conferidas: set[str] = set()
_trava_pastas = threading.RLock()


def preparar(pasta: Path) -> int:
    """Leva para a _edicao o que um voo antigo guardava na _saida e deixa o LEIA-ME nas duas pastas. Nunca
    grava por cima do que já está na _edicao. Devolve quantos arquivos mudaram de lugar."""
    pasta = Path(pasta)
    saida, edicao = pasta / midia.PASTA_SAIDA, pasta / midia.PASTA_EDICAO
    movidos = 0
    with _trava_pastas:
        for padrao in DA_EDICAO if saida.is_dir() else ():
            for f in sorted(saida.glob(padrao)):
                rel = f.relative_to(saida)
                destino = edicao / rel
                if destino.exists() or any(p.endswith(".tmp") for p in rel.parts):
                    continue
                destino.parent.mkdir(parents=True, exist_ok=True)
                try:
                    os.replace(f, destino)
                except FileNotFoundError:
                    continue  # outro processo do programa acabou de levar
                except PermissionError:  # aberto em outro programa: copia, e o antigo fica sem uso
                    shutil.copy2(f, destino)
                movidos += 1
        for nome, texto in NOTAS.items():
            nota = pasta / nome / LEIA_ME
            if nota.parent.is_dir() and not nota.exists():
                try:
                    nota.write_text(texto, encoding="utf-8-sig")
                except OSError:
                    pass
        _conferidas.add(str(pasta))
    return movidos


def dir_edicao(pasta: Path, recorte: str | None = None) -> Path:
    """Pasta do que não se refaz: a do voo ou a de um recorte."""
    if str(pasta) not in _conferidas:
        preparar(pasta)
    base = Path(pasta) / midia.PASTA_EDICAO
    return base if recorte is None else base / _rel_recorte(recorte)


def dir_saida(pasta: Path, recorte: str | None = None) -> Path:
    """Pasta do que o programa refaz: a do voo ou a de um recorte."""
    base = Path(pasta) / midia.PASTA_SAIDA
    return base if recorte is None else base / _rel_recorte(recorte)


def nome_do_voo(pasta: Path) -> str:
    """Nome para mostrar e para os arquivos: o da pasta, com o do voo de cima quando ela fica dentro de outro
    (terrafirm\\sol -> "terrafirm sol")."""
    pasta = Path(pasta)
    return f"{pasta.parent.name} {pasta.name}" if foi_triado(pasta.parent) else pasta.name


def arq_melhores(pasta: Path) -> Path:
    return Path(pasta) / midia.PASTA_EDICAO / "melhores.json"


def take_guardado(pasta: Path, arquivo: str) -> dict | None:
    """De onde veio um take da biblioteca dos melhores (None num voo comum)."""
    return ((ler_json_ou_nada(arq_melhores(pasta)) or {}).get("takes") or {}).get(arquivo)


def arq_projeto(pasta: Path) -> Path:
    return dir_edicao(pasta) / "projeto.json"


def arq_enquadramento(pasta: Path) -> Path:
    return dir_edicao(pasta) / "vertical" / "enquadramento.json"


# --------------------------------------------------------------------------- triagem

def arq_triagem(pasta: Path) -> Path:
    return dir_edicao(pasta) / "triagem" / "triagem.json"


def foi_triado(pasta: Path) -> bool:
    """Sem mexer em nada: serve para listar os voos."""
    return any((pasta / p / "triagem" / "triagem.json").exists() for p in (midia.PASTA_EDICAO, midia.PASTA_SAIDA))


def falta_analise(pasta: Path) -> bool:
    """A triagem existe, mas as miniaturas e medições foram apagadas."""
    cache = dir_saida(pasta) / "triagem" / "cache"
    return arq_triagem(pasta).exists() and not (cache.is_dir() and any(cache.glob("*.npz")))


def migrar_triagem(doc: dict) -> dict:
    """Triagens antigas ganham os campos novos com o valor padrão."""
    for c in doc.get("cenas", []):
        c.setdefault("manual", False)
        c.setdefault("manobra", "")
        c.setdefault("estrela", False)
        c.setdefault("nunca", False)
    return doc


def triagem_valida(doc) -> bool:
    return isinstance(doc, dict) and isinstance(doc.get("cenas"), list)


def ler_triagem(pasta: Path, avisos: list[str] | None = None) -> dict | None:
    """A triagem do voo (None = ainda não rodou). Se o triagem.json estiver ilegível, usa a cópia da triagem
    anterior e acrescenta a explicação em `avisos`; sem cópia que sirva, ErroMidia."""
    arq = arq_triagem(pasta)
    if not arq.exists():
        return None
    doc = ler_json_ou_nada(arq)
    if triagem_valida(doc):
        return migrar_triagem(doc)
    copia = ler_json_ou_nada(arq.with_name("triagem.anterior.json"))
    if not triagem_valida(copia):
        raise midia.ErroMidia("o triagem.json deste voo está ilegível e não há cópia: rode a triagem de novo")
    if avisos is not None:
        avisos.append("o triagem.json deste voo está ilegível; usando a cópia da triagem anterior. Rode a triagem "
                      "de novo para atualizar (o que já foi medido é reaproveitado)")
    return migrar_triagem(copia)


def salvar_triagem(pasta: Path, doc: dict) -> None:
    """Grava a triagem editada; um triagem.json ilegível fica guardado ao lado, para conferência."""
    arq = arq_triagem(pasta)
    if arq.exists() and not triagem_valida(ler_json_ou_nada(arq)):
        os.replace(arq, arq.with_name("triagem.ilegivel.json"))
    gravar_json(arq, doc)


def carregar_triagem(pasta: Path) -> dict:
    doc = ler_triagem(pasta)
    if doc is None:
        raise midia.ErroMidia(f"rode a triagem antes: python drone.py triagem \"{pasta}\"")
    return doc


def atualizar_resumo(doc: dict) -> dict:
    sel = [c for c in doc["cenas"] if c["selecionada"]]
    r = doc.setdefault("resumo", {})
    r["cenas_selecionadas"] = len(sel)
    r["duracao_selecionada_s"] = round(sum(c["duracao"] for c in sel), 1)
    r["cenas_descartadas"] = len(doc["cenas"]) - len(sel)
    r["cenas_manuais"] = sum(1 for c in doc["cenas"] if c.get("manual"))
    r["estrelas"] = sum(1 for c in doc["cenas"] if c.get("estrela"))
    return r


def duracao_arquivo(doc: dict, arquivo: str) -> float | None:
    for a in doc.get("arquivos", []):
        if a.get("arquivo") == arquivo and a.get("duracao"):
            return float(a["duracao"])
    return None


MOTIVO_CORTE = "cortado à mão"


def novo_id(doc: dict) -> str:
    usados = {c["id"] for c in doc["cenas"]}
    n = max([int(doc.get("proximo_id", 1))]
            + [int(i[1:]) + 1 for i in usados if len(i) > 1 and i[0] == "c" and i[1:].isdigit()])
    while f"c{n:03d}" in usados:
        n += 1
    doc["proximo_id"] = n + 1
    return f"c{n:03d}"


def _pedaco(base: dict, doc: dict, ini: float, fim: float) -> dict:
    """Cena "fora" com o trecho que você cortou: fica registrada como escolha manual, então rodar a triagem
    de novo não traz esse pedaço de volta como cena aprovada."""
    return {**base, "id": novo_id(doc), "inicio": round(ini, 2), "fim": round(fim, 2), "duracao": round(fim - ini, 2),
            "selecionada": False, "motivo": MOTIVO_CORTE, "manual": True, "estrela": False, "nunca": False,
            "curva": [], "curva_t0": round(ini, 2)}


def _novo_trecho(doc: dict, cena: dict, ini: float, fim: float) -> None:
    """Muda o trecho da cena e mantém o arquivo sem sobreposições: o que saiu vira cena "cortado à mão";
    vizinhas que o trecho novo invadiu são aparadas (ou somem, se ficarem com menos de 0,5 s)."""
    velho_ini, velho_fim = float(cena["inicio"]), float(cena["fim"])
    cena["inicio"], cena["fim"], cena["duracao"] = ini, fim, round(fim - ini, 2)
    novas = []
    for a, b in ((velho_ini, min(ini, velho_fim)), (max(fim, velho_ini), velho_fim)):
        if b - a >= 0.5:
            novas.append(_pedaco(cena, doc, a, b))
    manter = []
    for o in doc["cenas"]:
        if o is cena or o["arquivo"] != cena["arquivo"] or midia.sobreposicao(o["inicio"], o["fim"], ini, fim) <= 0:
            manter.append(o)
            continue
        partes = [(a, b) for a, b in ((o["inicio"], min(o["fim"], ini)), (max(o["inicio"], fim), o["fim"]))
                  if b - a >= 0.5]
        if not partes:
            continue  # coberta pelo trecho novo: sai da lista
        (a, b), resto = partes[0], partes[1:]
        o.update(inicio=round(a, 2), fim=round(b, 2), duracao=round(b - a, 2), manual=True)
        manter.append(o)
        for a2, b2 in resto:  # a cena editada caiu no meio desta: a outra metade vira cena própria
            novas.append({**o, "id": novo_id(doc), "inicio": round(a2, 2), "fim": round(b2, 2),
                          "duracao": round(b2 - a2, 2), "curva": [], "curva_t0": round(a2, 2)})
    ordem_arq = {}
    for c in doc["cenas"]:
        ordem_arq.setdefault(c["arquivo"], len(ordem_arq))
    doc["cenas"] = sorted(manter + novas, key=lambda c: (ordem_arq.get(c["arquivo"], 1 << 30), c["inicio"]))


def editar_cena(doc: dict, id_: str, mudancas: dict) -> tuple[dict, list[tuple[str, dict]]]:
    """Aplica uma edição feita à mão numa cena (incluir/tirar, ★, ⛔, novo início/fim) e devolve
    (cena, eventos para o gabarito). A cena passa a ser "manual": rodar a triagem de novo a mantém.
      ★ (estrela)  = obrigatória nos vídeos: também inclui a cena;
      ⛔ (nunca)    = nunca usar, nem como sugestão no storyboard: também tira a cena."""
    cena = next((c for c in doc["cenas"] if c["id"] == id_), None)
    if cena is None:
        raise KeyError(id_)
    eventos: list[tuple[str, dict]] = []
    if "inicio" in mudancas or "fim" in mudancas:
        ini = round(float(mudancas.get("inicio", cena["inicio"])), 2)
        fim = round(float(mudancas.get("fim", cena["fim"])), 2)
        dur_arq = duracao_arquivo(doc, cena["arquivo"])
        ini = max(0.0, ini)
        if dur_arq:
            fim = min(fim, dur_arq)
        if fim - ini < 0.5:
            raise ValueError("o trecho precisa ter pelo menos 0,5 s")
        if (ini, fim) != (cena["inicio"], cena["fim"]):
            eventos.append(("ajuste", {"inicio_antes": cena["inicio"], "fim_antes": cena["fim"],
                                       "inicio_novo": ini, "fim_novo": fim}))
            _novo_trecho(doc, cena, ini, fim)
    if "selecionada" in mudancas:
        sel = bool(mudancas["selecionada"])
        if sel != cena["selecionada"]:
            eventos.append(("incluir" if sel else "tirar", {}))
        cena["selecionada"] = sel
        if sel:
            cena["nunca"] = False
        else:
            cena["estrela"] = False
    if "estrela" in mudancas:
        e = bool(mudancas["estrela"])
        if e != bool(cena.get("estrela")):
            eventos.append(("estrela" if e else "sem_estrela", {}))
        cena["estrela"] = e
        if e:
            if not cena["selecionada"]:
                eventos.append(("incluir", {}))
            cena["selecionada"], cena["nunca"] = True, False
    if "nunca" in mudancas:
        n = bool(mudancas["nunca"])
        if n != bool(cena.get("nunca")):
            eventos.append(("nunca" if n else "liberar", {}))
        cena["nunca"] = n
        if n:
            if cena["selecionada"]:
                eventos.append(("tirar", {}))
            cena["selecionada"], cena["estrela"] = False, False
    cena["manual"] = True
    atualizar_resumo(doc)
    return cena, eventos


# --------------------------------------------------------------------------- montagem (plano)

def _rel_recorte(recorte: str) -> Path:
    """O nome vem da interface: só a-z, 0-9 e hífen."""
    if not SLUG_RECORTE.fullmatch(recorte or ""):
        raise midia.ErroMidia(f"nome de recorte inválido: {recorte!r}")
    return Path(PASTA_RECORTES) / recorte


def arq_rascunho(pasta: Path, formato: str, recorte: str | None = None) -> Path:
    return dir_edicao(pasta, recorte or None) / "planos" / f"{formato}.json"


def arq_previa(pasta: Path, formato: str, recorte: str | None = None) -> Path:
    return dir_saida(pasta, recorte or None) / "planos" / f"{formato}_previa.mp4"


def migrar_montagem(doc: dict) -> dict:
    """montagem.json da versão 1 (sem batidas por plano) vira um plano editável da versão 2."""
    if int(doc.get("versao", 1)) >= SCHEMA_MONTAGEM:
        return doc
    bpm = float(doc.get("bpm") or 120.0)
    for p in doc.get("planos", []):
        p.setdefault("batidas", max(1, round(float(p["dur_saida"]) * bpm / 60)))
        p.setdefault("travado", False)
    doc.setdefault("opcoes", {"rampa": 1.0, "lento": 1.0, "modo": "fixo",
                              "normalizar": doc.get("normalizar", True)})
    doc["versao"] = SCHEMA_MONTAGEM
    return doc


def carregar_rascunho(pasta: Path, formato: str, recorte: str | None = None) -> dict | None:
    """Storyboard do formato: o geral do voo ou o de um recorte."""
    try:
        doc = ler_json(arq_rascunho(pasta, formato, recorte))
    except ValueError:
        return None
    return migrar_montagem(doc) if doc else None


def salvar_rascunho(pasta: Path, formato: str, doc: dict) -> None:
    """Grava no storyboard do recorte do plano (doc["recorte"]) ou no geral do voo."""
    gravar_json(arq_rascunho(pasta, formato, doc.get("recorte")), doc)
