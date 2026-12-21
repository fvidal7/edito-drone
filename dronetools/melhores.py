"""Biblioteca dos melhores takes: uma pasta com cópias dos takes mais bonitos de todos os voos, para montar um
compilado do mês ou do ano sem depender de um voo só.

Cada take guardado é o trecho copiado do original sem recodificar (midia.copiar_trecho), na cor da câmera: o look do
compilado é escolhido na hora de montar. A pasta abre como qualquer voo (triagem, recortes, storyboard, vídeos). A
diferença é que cada take já é uma escolha sua: a triagem só mede e dá nota, sem cortar as pontas nem dividir.

  <data> <voo> <nº da cena>.mp4   o take (ex.: "2026-08-27 Paraty 047.mp4"); pelo nome, já ficam em ordem de data
  _edicao/melhores.json           de onde veio cada um: voo, arquivo, trecho, cena, data, perfil de cor
  _edicao/telemetria/<take>.npz   a telemetria do trecho (a cópia não leva a trilha da DJI)

A pasta vem das Configurações (pasta_melhores) e não depende dos voos: dá para mover para outro disco ou apagar os
originais. Por isso a cópia, e não um atalho.
"""
from __future__ import annotations

import os
import re
import subprocess
import threading
from datetime import datetime
from pathlib import Path

from . import config, finais, hiperlapse, midia, perfil_cor, projeto, telemetria

RESERVA = 1.0e9   # bytes que ficam livres no disco
MESES = ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
         "novembro", "dezembro")
_trava = threading.RLock()


def eh(pasta: Path) -> bool:
    """A pasta é uma biblioteca? Vale onde ela estiver, mesmo fora do lugar das Configurações."""
    return projeto.arq_melhores(pasta).is_file()


def ler(base: Path) -> dict[str, dict]:
    """{arquivo: de onde veio}, só dos que estão na pasta (um take pode ter sido apagado no Explorer)."""
    takes = (projeto.ler_json_ou_nada(projeto.arq_melhores(base)) or {}).get("takes") or {}
    return {n: t for n, t in takes.items() if (Path(base) / n).is_file()}


def _gravar(base: Path, takes: dict[str, dict]) -> None:
    projeto.gravar_json(projeto.arq_melhores(base), {"versao": 1, "takes": takes})


# --------------------------------------------------------------------------- o que está guardado

def _tamanho(origem: Path) -> int:
    return origem.stat().st_size if origem.is_file() else 0


def _e_deste_trecho(t: dict, pasta: Path, c: dict, tamanho: int) -> bool:
    """O take guardado saiu desta cena? O mesmo arquivo (o voo pode ter mudado de pasta: basta o tamanho bater) e
    metade ou mais do trecho em comum, para valer também depois de aparar a cena ou refazer a triagem."""
    mesmo = t.get("pasta") == str(pasta) or (tamanho > 0 and t.get("tamanho") == tamanho)
    if t.get("arquivo") != c["arquivo"] or not mesmo:
        return False
    return midia.iou(float(t["inicio"]), float(t["fim"]), float(c["inicio"]), float(c["fim"])) >= 0.5


def achar(base: Path, pasta: Path, c: dict) -> str | None:
    """O arquivo da biblioteca que veio desta cena."""
    tam = _tamanho(Path(pasta) / c["arquivo"])
    return next((n for n, t in ler(base).items() if _e_deste_trecho(t, pasta, c, tam)), None)


def estado(pasta: Path, cenas: list[dict]) -> dict:
    """O que a tela mostra: quantos takes há na biblioteca e quais cenas deste voo já estão nela."""
    pasta, dentro = Path(pasta), eh(pasta)
    base = pasta if dentro else config.pasta_melhores()
    takes = ler(base)
    out = {"biblioteca": dentro, "pasta": str(base), "total": len(takes),
           "gb": round(sum((base / n).stat().st_size for n in takes) / 1e9, 1)}
    if dentro:
        return {**out, "ids": [c["id"] for c in cenas if c["arquivo"] in takes],
                "takes": {n: {"voo": t.get("voo"), "cena": t.get("cena"), "data": t.get("data"),
                              "original": (Path(t.get("pasta", "")) / t.get("arquivo", "")).exists()}
                          for n, t in takes.items()}}
    por_arquivo: dict[str, list[dict]] = {}
    for t in takes.values():
        por_arquivo.setdefault(t.get("arquivo"), []).append(t)
    tamanhos = {a: _tamanho(pasta / a) for a in {c["arquivo"] for c in cenas} & set(por_arquivo)}
    return {**out, "ids": [c["id"] for c in cenas if any(_e_deste_trecho(t, pasta, c, tamanhos[c["arquivo"]])
                                                         for t in por_arquivo.get(c["arquivo"], []))]}


# --------------------------------------------------------------------------- guardar e tirar

def data_do_take(origem: Path) -> str:
    """Dia da filmagem (AAAA-MM-DD): do nome da DJI, do que o arquivo diz ou da data dele."""
    if m := re.search(r"_(20\d\d)([01]\d)([0-3]\d)\d{6}", origem.name):
        return "-".join(m.groups())
    if origem.is_dir():  # hiperlapse: a primeira foto
        fotos = sorted(f for f in origem.iterdir() if f.suffix.lower() in (".jpg", ".jpeg"))
        origem = fotos[0] if fotos else origem
    else:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags=creation_time", "-of",
                            "default=nw=1:nk=1", str(origem)], capture_output=True, text=True)
        if m := re.match(r"(20\d\d-\d\d-\d\d)T", r.stdout.strip()):
            return m.group(1)
    return f"{datetime.fromtimestamp(origem.stat().st_mtime):%Y-%m-%d}"


def _nome_livre(base: Path, nome: str) -> str:
    livre, k = f"{nome}.mp4", 2
    while (base / livre).exists():
        livre, k = f"{nome} ({k}).mp4", k + 1
    return livre


def guardar(pasta: Path, c: dict) -> str:
    """Copia a cena para a biblioteca e devolve o nome do arquivo (o que já existe, se ela já estava lá)."""
    pasta, base = Path(pasta).resolve(), config.pasta_melhores()
    if eh(pasta):
        raise midia.ErroMidia("este take já está na biblioteca dos melhores")
    if not base.is_absolute() or not Path(base.anchor).exists():
        raise midia.ErroMidia(f"não achei a pasta dos melhores takes, {base}. O HD está ligado? (Dá para trocar a "
                              "pasta nas Configurações)")
    video = midia.caminho_take(pasta, c["arquivo"])
    if not video.is_file():
        raise midia.ErroMidia(f"o vídeo do hiperlapse {c['arquivo']} foi apagado: rode a triagem para refazê-lo"
                              if hiperlapse.eh_take(pasta, c["arquivo"]) else
                              f"o vídeo original {c['arquivo']} não está mais na pasta do voo")
    ini, dur = float(c["inicio"]), float(c["duracao"])
    with _trava:
        if nome := achar(base, pasta, c):
            return nome
        info = midia.probe(video)
        precisa, livre = (dur + 1) * midia.bytes_por_segundo(info), midia.espaco_livre(base)
        if precisa > livre - RESERVA:
            raise midia.ErroMidia(f"espaço insuficiente em {base.anchor}: o take ocupa {precisa / 1e9:.1f} GB e há "
                                  f"{livre / 1e9:.1f} GB livres (1 GB fica de reserva). Dá para levar a biblioteca para "
                                  "outro disco nas Configurações")
        base.mkdir(parents=True, exist_ok=True)
        voo = projeto.nome_do_voo(pasta)
        data = data_do_take(pasta / c["arquivo"])
        nome = _nome_livre(base, f"{data} {midia.nome_de_arquivo(voo, 60)} {c['id'].removeprefix('c')}")
        destino = base / nome
        tmp = destino.with_name(destino.stem + ".tmp")  # sem .mp4: a triagem não o vê pela metade
        try:
            midia.copiar_trecho(video, tmp, ini, dur)
            os.replace(tmp, destino)
        finally:
            tmp.unlink(missing_ok=True)
        if hiperlapse.eh_take(pasta, c["arquivo"]):  # vem das fotos, não do vídeo montado
            tel = hiperlapse.telemetria(pasta, c["arquivo"])
        else:
            tel = telemetria.carregar(video, pasta / midia.PASTA_SAIDA / "triagem" / "cache")
        telemetria.guardar_ao_lado(destino, telemetria.trecho(tel, ini, ini + dur))
        item = {"voo": voo, "pasta": str(pasta), "arquivo": c["arquivo"], "tamanho": _tamanho(pasta / c["arquivo"]),
                "cena": c["id"], "inicio": round(ini, 2), "fim": round(ini + dur, 2), "duracao": round(dur, 2),
                "data": data, "perfil": perfil_cor.de(info),
                "guardado_em": datetime.now().isoformat(timespec="seconds")}
        if hiperlapse.eh_take(pasta, c["arquivo"]):
            item["hiperlapse"] = hiperlapse.resumo_triagem(pasta, c["arquivo"])
        _gravar(base, {**ler(base), nome: item})
        projeto.preparar(base)  # o LEIA-ME da _edicao
    return nome


def tirar(base: Path, arquivo: str) -> None:
    """Apaga o take da biblioteca (o voo de onde ele veio não muda) e as cenas dele na triagem dela."""
    base = Path(base)
    with _trava:
        if arquivo not in ler(base):
            raise midia.ErroMidia("este take não está na biblioteca")
        try:
            finais.insistir((base / arquivo).unlink)
        except PermissionError:
            raise midia.ErroMidia("o take está aberto em outro programa: feche e tente de novo") from None
        telemetria.arq_ao_lado(base / arquivo).unlink(missing_ok=True)
        _gravar(base, ler(base))
        try:
            doc = projeto.ler_triagem(base)
        except midia.ErroMidia:
            doc = None
        if doc:
            doc["cenas"] = [c for c in doc["cenas"] if c["arquivo"] != arquivo]
            doc["arquivos"] = [a for a in doc.get("arquivos", []) if a.get("arquivo") != arquivo]
            projeto.atualizar_resumo(doc)["arquivos"] = len(doc["arquivos"])
            projeto.salvar_triagem(base, doc)


# --------------------------------------------------------------------------- a biblioteca como um voo

def sem_triagem(base: Path, tri: dict | None) -> int:
    """Takes guardados depois da última triagem."""
    medidos = {a.get("arquivo") for a in (tri or {}).get("arquivos", [])}
    return sum(1 for n in ler(base) if n not in medidos)


def completar(pasta: Path, anterior: dict | None, duracoes: dict[str, float]) -> dict | None:
    """A triagem anterior mais uma cena inteira, escolhida à mão, para cada take guardado que ainda não tem cena: a
    triagem mede e dá nota, mas não corta nem divide. Num voo comum, a própria `anterior`."""
    takes = ler(pasta) if eh(pasta) else {}
    if not takes:
        return anterior
    doc = {**(anterior or {})}
    doc["cenas"] = list(doc.get("cenas", []))
    com_cena = {c["arquivo"] for c in doc["cenas"]}
    for nome in sorted(takes, key=midia.chave_natural):
        if nome in com_cena or nome not in duracoes:
            continue
        doc["cenas"].append({"id": projeto.novo_id(doc), "arquivo": nome, "inicio": 0.0,
                             "fim": round(duracoes[nome], 2), "selecionada": True, "motivo": "", "manual": True})
    return doc


def hiperlapses(pasta: Path) -> dict[str, dict]:
    """O resumo dos takes guardados que são hiperlapses, para a triagem medi-los como tal."""
    return {n: t["hiperlapse"] for n, t in ler(pasta).items() if t.get("hiperlapse")} if eh(pasta) else {}


def _rotulo(periodo: str) -> str:
    ano, _, mes = periodo.partition("-")
    return f"{MESES[int(mes) - 1]} de {ano}" if mes else ano


def periodos(pasta: Path, cenas: list[dict], recortes_: list[tuple[dict, set[str]]]) -> list[dict]:
    """Um recorte por mês e por ano de filmagem, do mais novo ao mais antigo, como os lugares de um voo
    (recortes.sugestoes). Mês ou ano único não aparece: seria a biblioteca toda. `recortes_` = (recorte, ids das cenas
    dele); se já há um com o nome do período, a sugestão é só com os takes guardados depois da última mudança nele."""
    takes = ler(pasta)
    grupos: dict[str, list[dict]] = {}
    for c in cenas:
        data = (takes.get(c["arquivo"]) or {}).get("data") or ""
        if c["selecionada"] and not c.get("nunca") and re.fullmatch(r"\d{4}-\d\d-\d\d", data):
            for p in (data[:7], data[:4]):
                grupos.setdefault(p, []).append(c)
    out = []
    for tam in (7, 4):
        iguais = sorted((p for p in grupos if len(p) == tam), reverse=True)
        for p in iguais if len(iguais) > 1 else []:
            g, nome = grupos[p], _rotulo(p)
            igual = next(((r, ids) for r, ids in recortes_ if r.get("nome", "").lower() == nome), None)
            if igual:
                r, ids = igual
                desde = r.get("alterado_em") or r.get("criado_em") or ""
                g = [c for c in g if c["id"] not in ids and takes[c["arquivo"]].get("guardado_em", "") > desde]
            if len(g) < (1 if igual else 2):
                continue
            melhor = max(g, key=lambda c: c["nota"])
            out.append({"nome": nome, "ids": [c["id"] for c in g], "miniatura": melhor.get("miniatura"),
                        "duracao_s": round(sum(float(c["duracao"]) for c in g), 1),
                        "recorte": igual[0]["recorte"] if igual else None})
    return out

