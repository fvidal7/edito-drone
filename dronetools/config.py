"""Configurações do Edito Drone (pastas, fontes, LUT D-Log M, marca d'água, vinheta), num arquivo só.

Ficam em %APPDATA%\\Edito Drone\\config.json (a variável EDITO_CONFIG troca o arquivo) e valem para todos
os voos — o que é de um voo só (título, música, look, perfil de cor) fica em <pasta>\\_edicao\\projeto.json.
A interface edita pela aba Configurações; quem não mexer fica com os padrões abaixo. As variáveis antigas
DRONE_LUTS e DRONE_PASTA_FINAIS continuam valendo (têm prioridade sobre o arquivo).
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

_DOCS = Path.home() / "Documents"
_FONTES = Path("C:/Windows/Fonts")

POSICOES_MARCA = ("sup-esq", "sup-dir", "inf-esq", "inf-dir", "inf-centro")

PADRAO: dict = {
    "pasta_voos": str(_DOCS / "Drone"),
    "pastas_musicas": [str(_DOCS / "baixarmp3"), str(Path.home() / "Music")],
    "pasta_luts": str(_DOCS / "Drone" / "LUT"),
    "pasta_finais": str(_DOCS / "Drone" / "videos prontos IA"),
    # a biblioteca dos melhores takes de todos os voos (melhores.py); pode ficar num HD externo
    "pasta_melhores": str(_DOCS / "Drone" / "melhores takes"),
    "fonte_titulo": str(_FONTES / "segoeuib.ttf"),
    "fonte_texto": str(_FONTES / "segoeui.ttf"),
    "fonte_fina": str(_FONTES / "segoeuil.ttf"),
    # LUT oficial D-Log M -> Rec.709; vazio = procura na pasta de LUTs ("D-Log M to Rec.709")
    "lut_dlogm": "",
    # marca d'água: PNG com transparência, ou imagem/vídeo sem transparência (o preto vira transparente)
    "marca": {"arquivo": "", "posicao": "sup-dir", "tamanho": 0.16, "opacidade": 0.75},
    # vinheta: vídeo (ou imagem) de abertura e de encerramento, adaptado a cada formato (fundo preto); versões
    # com final _9x16, _4x5, _1x1 e _16x9 ao lado do arquivo são usadas no formato delas (marca.do_formato)
    "vinheta": {"abertura": "", "encerramento": "", "max_s": 6.0},
    # cada plano solto, sem título nem marca, em clipes\ (para montar no CapCut): ocupa mais que o próprio vídeo
    "clipes_limpos": False,
    # estilo em que um voo novo abre (estilo.py; "Salvar como meu padrão" troca para meu-padrao)
    "estilo": "cinematografico",
}


def arquivo() -> Path:
    env = os.environ.get("EDITO_CONFIG")
    if env:
        return Path(env)
    base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    return base / "Edito Drone" / "config.json"


_cache: tuple[float, dict] | None = None


def _mesclar(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if k not in base:
            continue  # chave desconhecida (versão antiga/nova do programa) é ignorada
        if isinstance(base[k], dict) and isinstance(v, dict):
            out[k] = {**base[k], **{kk: vv for kk, vv in v.items() if kk in base[k]}}
        elif isinstance(base[k], list) and isinstance(v, list):
            out[k] = [str(x) for x in v]
        elif isinstance(base[k], bool):
            out[k] = bool(v)
        elif isinstance(base[k], (int, float)) and isinstance(v, (int, float)):
            out[k] = float(v)
        elif isinstance(base[k], str) and isinstance(v, str):
            out[k] = v.strip()
    return out


def carregar() -> dict:
    """Configuração atual (padrões + arquivo). Relida quando o arquivo muda."""
    global _cache
    arq = arquivo()
    try:
        mt = arq.stat().st_mtime
    except OSError:
        mt = -1.0
    if _cache is not None and _cache[0] == mt:
        return copy.deepcopy(_cache[1])
    dados = {}
    if mt >= 0:
        try:
            dados = json.loads(arq.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            dados = {}
    cfg = _mesclar(PADRAO, dados if isinstance(dados, dict) else {})
    _cache = (mt, cfg)
    return copy.deepcopy(cfg)


def salvar(mudancas: dict) -> dict:
    """Aplica `mudancas` (só chaves conhecidas, com o tipo do padrão) e grava. Devolve a configuração."""
    global _cache
    cfg = _mesclar(carregar(), mudancas)
    m = cfg["marca"]
    m["posicao"] = m["posicao"] if m["posicao"] in POSICOES_MARCA else PADRAO["marca"]["posicao"]
    m["tamanho"] = min(0.6, max(0.03, float(m["tamanho"])))
    m["opacidade"] = min(1.0, max(0.05, float(m["opacidade"])))
    cfg["vinheta"]["max_s"] = min(15.0, max(1.0, float(cfg["vinheta"]["max_s"])))
    arq = arquivo()
    arq.parent.mkdir(parents=True, exist_ok=True)
    tmp = arq.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, arq)
    _cache = None
    return carregar()


# --------------------------------------------------------------------------- atalhos

def pasta_luts() -> Path:
    return Path(os.environ.get("DRONE_LUTS") or carregar()["pasta_luts"])


def pasta_finais() -> Path:
    return Path(os.environ.get("DRONE_PASTA_FINAIS") or carregar()["pasta_finais"])


def pasta_melhores() -> Path:
    return Path(carregar()["pasta_melhores"])


def pasta_voos() -> Path:
    return Path(carregar()["pasta_voos"])


def pastas_musicas() -> list[Path]:
    return [Path(p) for p in carregar()["pastas_musicas"] if p]


def fonte(tipo: str = "titulo") -> Path | None:
    """Fonte configurada (titulo, texto ou fina); se faltar, a mais parecida que existir."""
    cfg = carregar()
    candidatas = {"titulo": [cfg["fonte_titulo"], _FONTES / "segoeuib.ttf", _FONTES / "arialbd.ttf"],
                  "texto": [cfg["fonte_texto"], _FONTES / "segoeui.ttf", _FONTES / "arial.ttf"],
                  "fina": [cfg["fonte_fina"], _FONTES / "segoeuil.ttf", cfg["fonte_texto"], _FONTES / "segoeui.ttf"]}
    for c in candidatas.get(tipo, candidatas["texto"]):
        if c and Path(c).is_file():
            return Path(c)
    return None


def arquivo_existente(caminho: str | None) -> Path | None:
    if caminho and Path(caminho).is_file():
        return Path(caminho)
    return None
