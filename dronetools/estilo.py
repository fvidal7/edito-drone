"""Estilos: estilos/<nome>.json, com as opções que um vídeo novo assume.

Um estilo só preenche os campos da aba Gerar vídeo (duração, planos, quadros por segundo, ordem, cor, título); depois
de aplicado, tudo continua editável. Valem os arquivos da pasta estilos/ do programa e os da pasta estilos ao lado do
config.json do usuário, onde "Salvar como meu padrão" grava o meu-padrao.json. O que falta no arquivo vem de PADROES;
chave desconhecida ou valor fora do limite dá erro com o nome do campo (chaves que começam com "_" são comentários).
Veja estilos/README.md."""
from __future__ import annotations

import copy
import json
from pathlib import Path

from . import config, cor, faixas, midia, montagem, projeto, titulo

PASTA_ESTILOS = Path(__file__).resolve().parent.parent / "estilos"
MEU = "meu-padrao"
ORDEM = (MEU, "cinematografico", "batida", "viagem")
# vertical = 9:16, 4:5 e 1:1; horizontal = YouTube
LIMITES_DURACAO = {"vertical": (10, 180), "horizontal": (20, 240)}
LIMITES_PLANO = (1, 8)

PADROES: dict = {
    "titulo": "", "descricao": "",
    "duracao": {"vertical": 20, "horizontal": 60},
    "planos": {"vertical": [1.5, 3.5], "horizontal": [3, 6]},
    "fps": "30", "conform": False, "camera_lenta": True, "rampa": False, "zoom_lento": True, "trios": 0, "ordem": "musica",
    "cor": {"look": "natural", "intensidade": 1, "lut": "", "lut_intensidade": 0.7},
    "modelo_titulo": "aviao",
}


def _numero(v, a: float, b: float) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and a <= v <= b


def _validar(e: dict) -> list[str]:
    erros = []
    for k, (a, b) in LIMITES_DURACAO.items():
        if not _numero(e["duracao"][k], a, b):
            erros.append(f"duracao.{k}: segundos entre {a} e {b}")
        v = e["planos"][k]
        if not (isinstance(v, list) and len(v) == 2 and all(_numero(x, *LIMITES_PLANO) for x in v) and v[0] <= v[1]):
            erros.append(f"planos.{k}: [mais curto, mais longo], em segundos entre {LIMITES_PLANO[0]} e {LIMITES_PLANO[1]}")
    for k, opcoes in (("fps", montagem.FPS_SAIDA), ("ordem", montagem.ORDENS), ("modelo_titulo", titulo.MODELOS)):
        if not isinstance(e[k], str) or e[k] not in opcoes:
            erros.append(f"{k}: use {', '.join(opcoes)}")
    for k in ("conform", "camera_lenta", "rampa", "zoom_lento"):
        if not isinstance(e[k], bool):
            erros.append(f"{k}: true ou false")
    if not _numero(e["trios"], 0, faixas.MAX_POR_VIDEO) or e["trios"] != int(e["trios"]):
        erros.append(f"trios: cenas com 3 takes juntos, de 0 a {faixas.MAX_POR_VIDEO}")
    c = e["cor"]
    if not cor.look_existe(c["look"]):
        erros.append(f"cor.look: use {', '.join(cor.nomes_looks())}")
    if not _numero(c["intensidade"], 0, 2):
        erros.append("cor.intensidade: entre 0 e 2")
    if not isinstance(c["lut"], str):
        erros.append("cor.lut: nome do arquivo .cube sem a extensão, ou vazio")
    if not _numero(c["lut_intensidade"], 0, 1):
        erros.append("cor.lut_intensidade: entre 0 e 1")
    if not isinstance(e["titulo"], str) or not isinstance(e["descricao"], str):
        erros.append("titulo e descricao: texto")
    return erros


def de_dict(nome: str, dados, base: dict = PADROES) -> tuple[dict, list[str]]:
    """(estilo completo, erros). O que falta em `dados` vem de `base`."""
    e = copy.deepcopy({k: base[k] for k in PADROES})
    if not isinstance(dados, dict):
        return e, ["o estilo precisa ser um objeto JSON { … }"]
    erros = []
    for k, v in dados.items():
        if k.startswith("_"):
            continue
        if k not in PADROES:
            erros.append(f"chave desconhecida '{k}'")
        elif isinstance(PADROES[k], dict):
            if not isinstance(v, dict):
                erros.append(f"{k}: use um objeto com {', '.join(PADROES[k])}")
                continue
            for kk, vv in v.items():
                if kk in PADROES[k]:
                    e[k][kk] = vv
                elif not kk.startswith("_"):
                    erros.append(f"{k}: chave desconhecida '{kk}'")
        else:
            e[k] = v
    e["titulo"] = e["titulo"] or nome
    return e, erros + _validar(e)


def pasta_do_usuario() -> Path:
    return config.arquivo().parent / "estilos"


def _ler(arq: Path) -> dict:
    try:
        dados = json.loads(arq.read_text(encoding="utf-8"))
    except (OSError, ValueError) as ex:
        e, erros = de_dict(arq.stem, {})[0], [f"não é um JSON válido: {ex}"]
    else:
        e, erros = de_dict(arq.stem, dados)
    return {"nome": arq.stem, **e, "erro": "; ".join(erros) or None}


def listar() -> list[dict]:
    """Todos os estilos, o seu primeiro. Um arquivo com problema vem com "erro", e os outros continuam valendo."""
    arqs = {f.stem: f for d in (PASTA_ESTILOS, pasta_do_usuario()) if d.is_dir() for f in d.glob("*.json")}
    ordem = {n: i for i, n in enumerate(ORDEM)}
    return [_ler(arqs[n]) for n in sorted(arqs, key=lambda n: (ordem.get(n, len(ORDEM)), n))]


def padrao(estilos: list[dict] | None = None) -> str:
    """O estilo em que um voo novo abre: o das configurações ou, se ele sumiu ou tem erro, o primeiro que servir."""
    bons = [e["nome"] for e in (listar() if estilos is None else estilos) if not e["erro"]]
    nome = config.carregar()["estilo"]
    return nome if nome in bons else (bons[0] if bons else "")


def salvar_meu_padrao(dados: dict) -> None:
    """Grava as opções da tela como meu-padrao.json e passa a abrir os voos novos nele. O que a tela não manda (a
    duração do outro formato, por exemplo) continua como está no seu padrão atual."""
    estilos = listar()
    atual = padrao(estilos)
    base = next((e for e in estilos if e["nome"] == atual), PADROES)
    e, erros = de_dict(MEU, {**dados, "titulo": "Meu padrão", "descricao": "o que você salvou"}, base)
    if erros:
        raise midia.ErroMidia("estilo inválido: " + "; ".join(erros))
    projeto.gravar_json(pasta_do_usuario() / f"{MEU}.json", e)
    config.salvar({"estilo": MEU})
