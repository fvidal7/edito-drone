"""Looks por receita: cada look é um JSON com ajustes de luz e de cor, que vira uma LUT 3D (.cube).

Os que vêm com o programa ficam em looks/ (suaves e exagerados); os criados na aba Cor, em
%APPDATA%\\Edito Drone\\looks. A conta é uma só, `aplicar()`: ela faz a tabela da galeria e do criador, a LUT que o
ffmpeg usa no render (e na prévia ao vivo) e o .cube exportado para outros programas.

Todos os ajustes vão de -100 a 100 (0 = nada). A luz mexe só na luminância e a cor só na crominância; o que passa do
que a tela mostra perde saturação em vez de mudar de cor, para um look exagerado não estourar em manchas.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path

import numpy as np

from . import config, midia, projeto

PASTA_LOOKS = Path(__file__).resolve().parent.parent / "looks"
PASTA_CACHE = Path(__file__).resolve().parent.parent / "cache" / "looks"   # fora do git; refeita sozinha
VERSAO = 1             # muda quando a conta de `aplicar` muda: as LUTs prontas são refeitas
TAM_CUBO = 33
GRUPOS = ("suave", "exagerado", "meu")
DIAS_CACHE = 14

LUMA = np.array([0.2126, 0.7152, 0.0722])
# matiz (graus) do centro de cada cor; entre dois centros o ajuste passa de um para o outro aos poucos
CORES = {"vermelho": 0, "laranja": 28, "amarelo": 52, "verde": 110, "ciano": 180, "azul": 215, "roxo": 275, "magenta": 320}
AJUSTES = ("exposicao", "contraste", "altas", "sombras", "pretos", "temperatura", "matiz", "saturacao", "vibracao")
AJUSTES_COR = ("matiz", "saturacao", "luz")
TONS = ("tom_sombras", "tom_altas")
ANGULO_VINHETA = 0.6   # ângulo do filtro vignette com o ajuste em 100

TITULOS_DE_ANTES = {"neutro": "Sem look", "natural": "Natural", "quente": "Quente", "dramatico": "Dramático"}
# os três looks de antes das receitas continuam com a conta deles (cor.LOOKS); estas receitas, as mais parecidas que
# um ajuste numérico achou (diferença média de 1 a 3 em 255), servem de ponto de partida para criar um look a partir deles
PARECIDAS: dict[str, dict] = {
    "natural": {"contraste": 19, "saturacao": 16, "tom_sombras": {"matiz": 119, "forca": 5}, "tom_altas": {"matiz": 91, "forca": 6}},
    "quente": {"contraste": 47, "sombras": 28, "altas": -32, "temperatura": 9, "matiz": -10, "saturacao": 20,
               "tom_sombras": {"matiz": 55, "forca": 19}, "tom_altas": {"matiz": 42, "forca": 8}},
    "dramatico": {"contraste": 52, "temperatura": 18, "matiz": -34, "saturacao": 21, "tom_sombras": {"matiz": 199, "forca": 17},
                  "tom_altas": {"matiz": 0, "forca": 11}, "vinheta": 50},
}


# --------------------------------------------------------------------------- receita

def _num(v, a: float, b: float) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and a <= v <= b


def normalizar(dados) -> tuple[dict, list[str]]:
    """(receita só com o que não é zero, erros)."""
    if not isinstance(dados, dict):
        return {}, ["a receita precisa ser um objeto { … }"]
    r: dict = {}
    erros = []
    for k, v in dados.items():
        if k.startswith("_"):
            continue
        if k in AJUSTES or k == "vinheta":
            a = 0 if k == "vinheta" else -100
            if not _num(v, a, 100):
                erros.append(f"{k}: número entre {a} e 100")
            elif v:
                r[k] = v
        elif k == "cores":
            if not isinstance(v, dict):
                erros.append(f"cores: use um objeto com {', '.join(CORES)}")
                continue
            for c, aj in v.items():
                if c not in CORES or not isinstance(aj, dict):
                    erros.append(f"cores.{c}: use {', '.join(CORES)}, cada uma com {', '.join(AJUSTES_COR)}")
                    continue
                for kk, vv in aj.items():
                    if kk not in AJUSTES_COR or not _num(vv, -100, 100):
                        erros.append(f"cores.{c}.{kk}: {', '.join(AJUSTES_COR)}, entre -100 e 100")
                    elif vv:
                        r.setdefault("cores", {}).setdefault(c, {})[kk] = vv
        elif k in TONS:
            if not isinstance(v, dict) or not _num(v.get("matiz", 0), 0, 360) or not _num(v.get("forca", 0), 0, 100) \
                    or set(v) - {"matiz", "forca"}:
                erros.append(f"{k}: matiz (0 a 360) e forca (0 a 100)")
            elif v.get("forca"):
                r[k] = {"matiz": v.get("matiz", 0), "forca": v["forca"]}
        else:
            erros.append(f"ajuste desconhecido '{k}'")
    return r, erros


# --------------------------------------------------------------------------- a conta

def _suave(x):
    x = np.clip(x, 0, 1)
    return x * x * (3 - 2 * x)


def _matiz(c: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(matiz em graus, croma = maior canal - menor canal) de uma crominância ou de um RGB."""
    r, g, b = c[..., 0], c[..., 1], c[..., 2]
    mx, mn = c.max(-1), c.min(-1)
    d = mx - mn
    dd = np.where(d < 1e-9, 1, d)
    h = np.where(mx == r, ((g - b) / dd) % 6, np.where(mx == g, (b - r) / dd + 2, (r - g) / dd + 4)) * 60
    return np.where(d < 1e-9, 0, h), d


def _pesos(h: np.ndarray) -> dict[str, np.ndarray]:
    """Quanto cada cor de CORES vale em cada matiz (a soma é sempre 1)."""
    nomes = list(CORES)
    centros = [*CORES.values(), 360]
    w = {n: np.zeros_like(h) for n in nomes}
    for i, n in enumerate(nomes):
        a, b = centros[i], centros[i + 1]
        dentro = (h >= a) & (h < b)
        t = _suave((h - a) / (b - a))
        w[n] = np.where(dentro, 1 - t, w[n])
        prox = nomes[(i + 1) % len(nomes)]
        w[prox] = np.where(dentro, t, w[prox])
    return w


def graus_matiz(v: float) -> float:
    """Giro do matiz de uma cor: fino perto de zero (10 = 6 graus) e a volta inteira nas pontas (100 = 180 graus)."""
    return float(np.sign(v) * 180 * (abs(v) / 100) ** 1.5)


def _girar(c: np.ndarray, graus: np.ndarray) -> np.ndarray:
    """Gira a crominância em torno do cinza sem mudar a luminância."""
    a = np.deg2rad(graus)
    co, si = np.cos(a), np.sin(a)
    k, q = 1 / 3, np.sqrt(1 / 3)
    A, B, C = co + k * (1 - co), k * (1 - co) - q * si, k * (1 - co) + q * si
    r, g, b = c[..., 0], c[..., 1], c[..., 2]
    o = np.stack([A * r + B * g + C * b, C * r + A * g + B * b, B * r + C * g + A * b], -1)
    return o - (o @ LUMA)[..., None]


def _croma_de(graus: float) -> np.ndarray:
    """Crominância (luminância zero) da cor pura de um matiz."""
    h = (graus % 360) / 60
    x = 1 - abs(h % 2 - 1)
    rgb = np.array([(1, x, 0), (x, 1, 0), (0, 1, x), (0, x, 1), (x, 0, 1), (1, 0, x)][int(h) % 6], float)
    return rgb - rgb @ LUMA


def _aproveitado(y: np.ndarray, c: np.ndarray) -> np.ndarray:
    """Quanto da saturação possível nessa luminância a cor usa (1 = no limite; mais que isso não cabe na tela)."""
    y = y[..., None]
    folga = np.where(c > 0, 1 - y, y)
    return (np.abs(c) / np.maximum(folga, 1e-6)).max(-1)


def _curva(r: dict) -> np.ndarray:
    """Curva de luminância (1024 pontos): exposição, sombras, altas-luzes, contraste e pretos fundos."""
    y = np.linspace(0, 1, 1024)
    g = lambda k: r.get(k, 0) / 100  # noqa: E731
    y = y ** (2 ** (-0.8 * g("exposicao")))
    s, a, c, p = g("sombras"), g("altas"), g("contraste"), g("pretos")
    y = y + s * (0.11 if s > 0 else 0.08) * (y * (1 - y) ** 3) / 0.1055 \
          + a * (0.08 if a > 0 else 0.11) * (y ** 3 * (1 - y)) / 0.1055
    y = np.clip(y, 0, 1)
    y = y + (1.3 * c * (_suave(y) - y) if c > 0 else c * 0.45 * (y - 0.5))
    if p < 0:
        y = y + 0.07 * p * (1 - y) ** 4
    return np.maximum.accumulate(np.clip(y, 0, 1))


def aplicar(rgb: np.ndarray, receita: dict) -> np.ndarray:
    """A receita aplicada a cores RGB 0-1 (Rec.709 codificado), em qualquer formato (..., 3)."""
    x = np.asarray(rgb, np.float64)
    if not receita:
        return np.clip(x, 0, 1)
    g = lambda k: receita.get(k, 0) / 100  # noqa: E731
    y0 = x @ LUMA
    antes = _aproveitado(y0, x - y0[..., None])
    t, m = g("temperatura"), g("matiz")
    if t or m:
        x = x * np.array([1 + 0.2 * t, 1 - 0.1 * m, 1 - 0.24 * t])
        x = x * (y0 / np.maximum(x @ LUMA, 1e-6))[..., None]
    c = x - y0[..., None]
    # luz: a cor acompanha a luminância (clarear não desbota), com limite para não aumentar o ruído das sombras
    y = np.interp(y0, np.linspace(0, 1, 1024), _curva(receita))
    c = c * np.clip(y / np.maximum(y0, 1e-4), 0, 2.5)[..., None]

    h, cr = _matiz(x)
    ganho = np.full_like(y, max(0.0, 1 + g("saturacao")))
    ganho *= 1 + g("vibracao") * (1 - _suave(cr * 1.6))
    cores = receita.get("cores")
    if cores:
        firme = _suave(cr / 0.07)      # quase cinza: o matiz é ruído, então o ajuste entra aos poucos
        w = _pesos(h)
        giro = sum(w[n] * graus_matiz(a.get("matiz", 0)) for n, a in cores.items()) * firme
        ganho *= np.maximum(0, 1 + sum(w[n] * a.get("saturacao", 0) for n, a in cores.items()) / 100 * firme)
        luz = sum(w[n] * a.get("luz", 0) for n, a in cores.items()) / 100 * firme * _suave(cr * 2.2)
        c = _girar(c, giro) if np.any(giro) else c
        ny = np.where(luz > 0, y + 0.55 * luz * y * (1 - y) * 1.8, y * (1 + 0.6 * luz))
        c = c * np.clip(ny / np.maximum(y, 1e-4), 0, 2)[..., None]
        y = ny
    c = c * ganho[..., None]

    for nome, peso in (("tom_sombras", (1 - y) ** 2), ("tom_altas", y ** 1.5)):
        tom = receita.get(nome)
        if tom:
            f = tom["forca"] / 100
            c = c + (_croma_de(tom["matiz"]) * 0.32 * f) * peso[..., None]
            # um pouco de luz na sombra (ou a menos na alta) para a cor aparecer
            y = y + 0.05 * f * (1 - y) ** 3 * _suave(y / 0.1) if nome == "tom_sombras" else y - 0.12 * f * y ** 3
    p = g("pretos")
    if p > 0:       # desbotado: preto vira cinza escuro e branco desce um pouco
        y = 0.15 * p + y * (1 - 0.19 * p)
        c = c * (1 - 0.19 * p)

    # o que não cabe na tela perde saturação; quanto mais o look forçou a cor, mais cedo ela começa a ceder
    y = np.clip(y, 0, 1)
    uso = np.maximum(_aproveitado(y, c), 1e-9)
    duro = np.minimum(1, 1 / uso)
    j = 0.75
    macio = np.where(uso > j, (j + (1 - j) * (1 - np.exp(-(uso - j) / (1 - j)))) / uso, 1.0)
    forcado = _suave((uso / np.maximum(antes, 0.3) - 1) * 3)
    c = c * (duro + (np.minimum(macio, duro) - duro) * forcado)[..., None]
    return np.clip(y[..., None] + c, 0, 1)


def grade(n: int) -> np.ndarray:
    """As cores de uma tabela n³ (vermelho anda mais rápido, como no .cube), (n³, 3) em 0-1."""
    g = np.linspace(0, 1, n)
    b, v, r = np.meshgrid(g, g, g, indexing="ij")
    return np.stack([r, v, b], -1).reshape(-1, 3)


def tabela(receita: dict, n: int = TAM_CUBO, intensidade: float = 1.0) -> np.ndarray:
    """(n³, 3) em 0-1 com a receita na `intensidade` pedida (0 = nada, 1 = a receita, mais que 1 exagera)."""
    ident = grade(n)
    t = aplicar(ident, receita)
    return t if intensidade == 1 else np.clip(ident + (t - ident) * intensidade, 0, 1)


def angulo_vinheta(receita: dict, intensidade: float = 1.0) -> float:
    return receita.get("vinheta", 0) / 100 * ANGULO_VINHETA * intensidade


# --------------------------------------------------------------------------- .cube

def _cube(tab: np.ndarray, titulo: str, n: int) -> str:
    from . import cor

    linhas = [f'TITLE "{cor.slug(titulo) or "look"}"', f"LUT_3D_SIZE {n}", "DOMAIN_MIN 0 0 0", "DOMAIN_MAX 1 1 1"]
    return "\n".join(linhas + ["%.6f %.6f %.6f" % tuple(v) for v in tab]) + "\n"


def texto_cube(receita: dict, titulo: str, intensidade: float = 1.0, n: int = TAM_CUBO) -> str:
    return _cube(tabela(receita, n, intensidade), titulo, n)


def cube_do_look(nome: str, intensidade: float = 1.0) -> tuple[str, str]:
    """(título, .cube) de qualquer look, para usar em outro programa. Os três de antes das receitas saem da própria
    cadeia de filtros. O escurecimento das bordas não cabe numa LUT e fica de fora."""
    from . import cor, previa

    item = obter(nome)
    if item:
        return item["titulo"], texto_cube(item["receita"], item["titulo"], intensidade)
    if nome not in cor.LOOKS or nome == "neutro":
        raise midia.ErroMidia("escolha um look para exportar")
    tab = np.frombuffer(previa.tabela(cor.Tratamento(nome, intensidade), n=TAM_CUBO), np.uint8).reshape(-1, 3) / 255
    return TITULOS_DE_ANTES[nome], _cube(tab, nome, TAM_CUBO)


def chave(receita: dict) -> str:
    """Muda quando a receita (ou a conta) muda."""
    return hashlib.sha1(json.dumps([VERSAO, TAM_CUBO, receita], sort_keys=True).encode()).hexdigest()[:12]


def cubo(nome: str, receita: dict, intensidade: float = 1.0) -> Path:
    """O .cube da receita na intensidade pedida, com nome simples, pronto para o ffmpeg."""
    arq = PASTA_CACHE / f"{nome}_{round(intensidade * 100)}_{chave(receita)}.cube"
    if arq.is_file():
        try:
            if time.time() - arq.stat().st_mtime > 86400:
                os.utime(arq)      # continua em uso: não entra na limpeza
        except OSError:
            pass
        return arq
    PASTA_CACHE.mkdir(parents=True, exist_ok=True)
    for velho in PASTA_CACHE.glob("*.cube"):
        try:
            if time.time() - velho.stat().st_mtime > DIAS_CACHE * 86400:
                velho.unlink()
        except OSError:
            pass
    # dois pedidos ao mesmo tempo (a galeria faz isso): cada um com o seu temporário
    tmp = arq.with_suffix(f".{os.getpid()}_{threading.get_ident()}.tmp")
    tmp.write_text(texto_cube(receita, nome, intensidade), encoding="ascii")
    projeto.em_uso(lambda: os.replace(tmp, arq))
    return arq


# --------------------------------------------------------------------------- arquivos

def pasta_do_usuario() -> Path:
    return config.arquivo().parent / "looks"


def _ler(arq: Path, meu: bool) -> dict:
    item = {"nome": arq.stem, "titulo": arq.stem, "descricao": "", "grupo": "meu" if meu else "suave", "receita": {},
            "erro": None}
    try:
        d = json.loads(arq.read_text(encoding="utf-8"))
        if not isinstance(d, dict):
            raise ValueError("precisa ser um objeto { … }")
    except (OSError, ValueError) as e:
        return {**item, "erro": f"não é um JSON válido: {e}"}
    item["receita"], erros = normalizar(d.get("receita", {}))
    item["titulo"] = str(d.get("titulo") or arq.stem)
    item["descricao"] = str(d.get("descricao") or "")
    if not meu and d.get("grupo") in GRUPOS:
        item["grupo"] = d["grupo"]
    item["erro"] = "; ".join(erros) or None
    return item


def listar() -> list[dict]:
    """Os looks por receita: os do programa na ordem do nome do arquivo de ordem, depois os seus. Um arquivo com
    problema vem com "erro" e os outros continuam valendo."""
    ordem = {}
    try:
        ordem = {n: i for i, n in enumerate(json.loads((PASTA_LOOKS / "_ordem.json").read_text(encoding="utf-8")))}
    except (OSError, ValueError):
        pass
    doprog = sorted((a for a in PASTA_LOOKS.glob("*.json") if not a.stem.startswith("_")),
                    key=lambda a: (ordem.get(a.stem, 999), a.stem))
    out = [_ler(a, False) for a in doprog]
    meus = pasta_do_usuario()
    if meus.is_dir():
        nomes = {i["nome"] for i in out} | set(_de_antes())
        out += sorted((_ler(a, True) for a in meus.glob("*.json") if a.stem not in nomes),
                      key=lambda i: i["titulo"].lower())
    return out


def para_a_tela() -> list[dict]:
    """Todos os looks como a página usa: nome, título, descrição, grupo, receita (nos três de antes, a mais parecida)
    e `v`, que muda quando o look muda."""
    out = [{"nome": n, "titulo": TITULOS_DE_ANTES.get(n, n), "descricao": lk.descricao, "grupo": "suave",
            "receita": PARECIDAS.get(n, {}), "parecida": n in PARECIDAS, "erro": None, "v": "0"}
           for n, lk in _de_antes().items()]
    return out + [{**i, "parecida": False, "v": chave(i["receita"])} for i in listar()]


def _de_antes() -> dict:
    from . import cor

    return cor.LOOKS


def obter(nome: str) -> dict | None:
    """O look por receita com esse nome, ou None. Só abre o arquivo dele."""
    if not re.fullmatch(r"[a-z0-9-]+", nome or ""):
        return None
    for pasta, meu in ((PASTA_LOOKS, False), (pasta_do_usuario(), True)):
        if (pasta / f"{nome}.json").is_file():
            item = _ler(pasta / f"{nome}.json", meu)
            return None if item["erro"] else item
    return None


def salvar(titulo: str, receita, descricao: str = "", substituir: str | None = None) -> str:
    """Grava um look seu e devolve o nome. `substituir`: nome do look seu que está sendo editado; mudar o título não
    muda o nome, então os voos e estilos que usam o look continuam com ele. Título igual ao de outro look dá erro."""
    from . import cor

    titulo = " ".join(str(titulo or "").split())[:40]
    nome = cor.slug(titulo)
    if not nome:
        raise midia.ErroMidia("dê um nome ao look")
    r, erros = normalizar(receita)
    if erros:
        raise midia.ErroMidia("look inválido: " + "; ".join(erros))
    if not r:
        raise midia.ErroMidia("o look ainda está sem nenhum ajuste")
    pasta = pasta_do_usuario()
    if nome in cor.LOOKS or (PASTA_LOOKS / f"{nome}.json").is_file():
        raise midia.ErroMidia(f"já existe um look do programa chamado “{titulo}”: use outro nome")
    if any(i["grupo"] == "meu" and i["nome"] != substituir and cor.slug(i["titulo"]) == nome for i in listar()):
        raise midia.ErroMidia(f"você já tem um look chamado “{titulo}”: use outro nome ou edite aquele")
    if substituir and re.fullmatch(r"[a-z0-9-]+", substituir) and (pasta / f"{substituir}.json").is_file():
        nome = substituir
    else:       # o nome pode ser o de um look que você renomeou
        base, n = nome, 2
        while (pasta / f"{nome}.json").exists() or (PASTA_LOOKS / f"{nome}.json").exists():
            nome, n = f"{base}-{n}", n + 1
    projeto.gravar_json(pasta / f"{nome}.json", {"titulo": titulo, "descricao": descricao, "receita": r})
    return nome


def apagar(nome: str) -> None:
    """Apaga um look seu (os do programa ficam). Os estilos seus que usavam o look passam para o natural: com um look
    que não existe, o estilo inteiro deixaria de valer."""
    from . import estilo

    arq = pasta_do_usuario() / f"{nome}.json"
    if not re.fullmatch(r"[a-z0-9-]+", nome or "") or not arq.is_file():
        raise midia.ErroMidia("esse look não é seu ou já foi apagado")
    for f in estilo.pasta_do_usuario().glob("*.json"):
        d = projeto.ler_json(f)
        if d and isinstance(d.get("cor"), dict) and d["cor"].get("look") == nome:
            d["cor"].update(look="natural", intensidade=1.0)
            projeto.gravar_json(f, d)
    arq.unlink()


def receita_de_partida(nome: str) -> dict:
    """A receita de onde o criador parte: a do próprio look ou, nos três de antes, a mais parecida."""
    item = obter(nome)
    return copy.deepcopy(item["receita"] if item else PARECIDAS.get(nome, {}))
