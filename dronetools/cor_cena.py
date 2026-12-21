"""Cor de uma cena só: correção de luz e de cor, look próprio e força do look, por cima da cor do vídeo.

Fica em _edicao/cor_cenas.json e vale para a cena, como o enquadramento: em todos os vídeos, versões, formatos e takes
soltos do voo. Cada ajuste é guardado com o take e o trecho da cena, então resiste a rodar a triagem de novo e a mudar
o começo ou o fim dela.

A correção usa a mesma conta dos looks (looks.aplicar) e entra antes da LUT e do look, depois de igualar brilho e
balanço de branco entre as cenas: a cena é acertada primeiro e recebe o look como as outras.
"""
from __future__ import annotations

import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import numpy as np

from . import cor, looks, midia, projeto

CONTROLES = ("exposicao", "contraste", "altas", "sombras", "temperatura", "matiz", "saturacao")
FORCA_MAX = 1.5            # a força do look na cena: 1 = como no resto do vídeo
INTENSIDADE_MAX = 2.0      # força da cena x intensidade do vídeo não passa disso
COBRE = 0.5                # parte em comum (da menor das duas) para um ajuste valer para um trecho que mudou


# --------------------------------------------------------------------------- arquivo

def arquivo(pasta: Path) -> Path:
    return projeto.dir_edicao(pasta) / "cor_cenas.json"


def normalizar(dados) -> tuple[dict, list[str]]:
    """({"ajuste", "look", "forca"} só com o que muda alguma coisa, erros). Vazio = a cena segue o vídeo."""
    if dados is None:
        return {}, []
    if not isinstance(dados, dict):
        return {}, ["a cor da cena precisa ser um objeto { … }"]
    ajuste, erros = looks.normalizar(dados.get("ajuste") or {})
    fora = sorted(set(ajuste) - set(CONTROLES))
    if fora:
        erros.append(f"numa cena só valem {', '.join(CONTROLES)} (veio {', '.join(fora)})")
    look, forca = dados.get("look") or None, dados.get("forca", 1)
    if look is not None and not isinstance(look, str):
        erros.append("look: o nome de um look")
    if isinstance(forca, bool) or not isinstance(forca, (int, float)) or not 0 <= forca <= FORCA_MAX:
        erros.append(f"forca: número entre 0 e {FORCA_MAX:g}")
    if erros:
        return {}, erros
    return {**({"ajuste": ajuste} if ajuste else {}), **({"look": look} if look else {}),
            **({"forca": round(float(forca), 2)} if round(float(forca), 2) != 1 else {})}, []


def ler(pasta: Path) -> list[dict]:
    """Os ajustes do voo: [{"cena", "arquivo", "inicio", "fim", "cor"}]. Um item estragado à mão fica de fora."""
    arq = arquivo(pasta)
    try:
        doc = projeto.ler_json(arq)
    except ValueError as e:
        raise midia.ErroMidia(f"{arq.name} com erro de JSON: corrija ou apague o arquivo ({e})")
    out = []
    for e in (doc.get("cenas") if isinstance(doc, dict) else None) or []:
        try:
            item = {"cena": str(e.get("cena") or ""), "arquivo": str(e["arquivo"]), "inicio": round(float(e["inicio"]), 2),
                    "fim": round(float(e["fim"]), 2)}
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        c, erros = normalizar(e.get("cor"))
        if not erros:
            out.append({**item, "cor": c})
    return out


def _gravar(pasta: Path, itens: list[dict]) -> None:
    projeto.gravar_json(arquivo(pasta), {
        "versao": 1,
        "instrucoes": ("a cor de cada cena, por cima da cor do vídeo. ajuste: " + ", ".join(CONTROLES) + " (-100 a 100); "
                       f"look: outro look só nesta cena; forca: de 0 a {FORCA_MAX:g} (1 = como no resto do vídeo)"),
        "cenas": sorted(itens, key=lambda e: (midia.chave_natural(e["arquivo"]), e["inicio"]))})


# --------------------------------------------------------------------------- de que cena é cada ajuste

def _mesmo_trecho(e: dict, c: dict) -> bool:
    return e["arquivo"] == c["arquivo"] and abs(e["inicio"] - c["inicio"]) < 0.02 and abs(e["fim"] - c["fim"]) < 0.02


def _item(itens: list[dict], cena: dict) -> dict | None:
    """O ajuste que vale para a cena: o do trecho dela ou o do mesmo take que mais se parece com ele. Uma cena
    encurtada, ou cada metade de uma dividida, continua com a cor que tinha: a imagem é a mesma."""
    a, b = float(cena["inicio"]), float(cena["fim"])
    cand = [e for e in itens if e["arquivo"] == cena["arquivo"]
            and midia.sobreposicao(a, b, e["inicio"], e["fim"]) >= COBRE * max(0.01, min(b - a, e["fim"] - e["inicio"]))]
    return max(cand, key=lambda e: midia.iou(a, b, e["inicio"], e["fim"]), default=None)


def da_cena(itens: list[dict], cena: dict | None) -> dict:
    """A cor própria da cena ({} = segue o vídeo)."""
    e = _item(itens, cena) if cena else None
    return e["cor"] if e else {}


def guardar(pasta: Path, cena: dict, dados) -> dict | None:
    """Muda a cor da cena e devolve o que serve para desfazer (`restaurar`), ou None se nada mudou."""
    novo, erros = normalizar(dados)
    if erros:
        raise midia.ErroMidia("cor da cena: " + "; ".join(erros))
    if novo.get("look") and not cor.look_existe(novo["look"]):
        raise midia.ErroMidia(f"o look “{novo['look']}” não existe mais: escolha outro")
    itens = ler(pasta)
    if da_cena(itens, cena) == novo:
        return None
    trecho = {"cena": cena["id"], "arquivo": cena["arquivo"], "inicio": round(float(cena["inicio"]), 2),
              "fim": round(float(cena["fim"]), 2)}
    antes = next((e for e in itens if _mesmo_trecho(e, trecho)), None)
    outros = [e for e in itens if e is not antes]
    # de volta ao normal: some da lista, a não ser que ela herdasse a cor de um trecho parecido
    depois = {**trecho, "cor": novo} if novo or _item(outros, trecho) else None
    _gravar(pasta, outros + ([depois] if depois else []))
    return {**trecho, "antes": antes, "depois": depois}


def restaurar(pasta: Path, passo: dict, refazer: bool = False) -> None:
    """Desfaz (ou refaz) um `guardar`: o ajuste daquele trecho volta a ser o de antes (ou o de depois)."""
    alvo = passo.get("depois" if refazer else "antes")
    itens = [e for e in ler(pasta) if not _mesmo_trecho(e, passo)]
    _gravar(pasta, itens + ([alvo] if alvo else []))


# --------------------------------------------------------------------------- a cor que vai para o render e a prévia

def _com_look(trat: cor.Tratamento | None, c: dict) -> cor.Tratamento | None:
    """O tratamento do vídeo com o look e a força da cena. Um look próprio entra sozinho, sem a LUT do vídeo, como na
    miniatura dele; se ele foi apagado, vale o do vídeo."""
    forca = float(c.get("forca", 1))
    if c.get("look") and cor.look_existe(c["look"]):
        return cor.tratamento(c["look"], forca)
    if trat is None or forca == 1:
        return trat
    t = cor.tratamento(trat.look, round(min(INTENSIDADE_MAX, trat.intensidade * forca), 2))
    return replace(t, lut=trat.lut, lut_intensidade=round(min(1.0, trat.lut_intensidade * forca), 3))


def tratamento(trat: cor.Tratamento | None, c: dict | None) -> cor.Tratamento | None:
    """O tratamento de cor do vídeo (`trat`) com a cor própria `c` de uma cena por cima."""
    if not c:
        return trat
    t = _com_look(trat, c)
    if not c.get("ajuste"):
        return t
    return replace(t or cor.Tratamento("neutro"), ajuste=looks.cubo("ajuste", c["ajuste"]))


def dos_planos(pasta: Path, planos: list, trat: cor.Tratamento | None, cenas: list[dict]) -> list[cor.Tratamento | None]:
    """O tratamento de cada plano (montagem.Plano) do vídeo, lido na hora do render como o enquadramento."""
    from . import montagem

    itens = ler(pasta)
    if not itens:
        return [trat] * len(planos)
    prontos: dict[str, cor.Tratamento | None] = {}
    out = []
    for p in planos:
        trecho = {"cena": p.cena, "arquivo": p.arquivo, "inicio_fonte": p.inicio_fonte, "dur_fonte": p.dur_fonte}
        c = montagem.cena_do_plano(cenas, trecho) or {"id": p.cena, "arquivo": p.arquivo, "inicio": p.inicio_fonte,
                                                       "fim": p.inicio_fonte + p.dur_fonte}
        if c["id"] not in prontos:
            prontos[c["id"]] = tratamento(trat, da_cena(itens, c))
        out.append(prontos[c["id"]])
    return out


class _Metades:
    """O que vem antes e o que vem depois da correção, já calculado pelo ffmpeg, para arrastar um controle sem abri-lo
    de novo a cada passo."""

    def __init__(self, maximo: int = 24):
        self._prontas: OrderedDict[str, np.ndarray] = OrderedDict()
        self._trava = threading.Lock()
        self.maximo = maximo

    def pegar(self, chave: str, fazer) -> np.ndarray:
        with self._trava:
            if chave in self._prontas:
                self._prontas.move_to_end(chave)
                return self._prontas[chave]
        v = fazer()
        with self._trava:
            self._prontas[chave] = v
            while len(self._prontas) > self.maximo:
                self._prontas.popitem(last=False)
        return v


_METADES = _Metades()


def _interpolar(x: np.ndarray, tab: np.ndarray, n: int) -> np.ndarray:
    """Interpolação tetraédrica numa tabela n³ (a do lut3d do render), cores (N, 3) em 0-1."""
    p = np.clip(x, 0, 1) * (n - 1)
    i0 = np.minimum(p.astype(int), n - 2)
    f = p - i0
    ordem = np.argsort(-f, axis=1)
    f = np.take_along_axis(f, ordem, 1)
    passos = np.array([1, n, n * n])
    k = i0 @ passos
    out = tab[k] * (1 - f[:, :1])
    for j in range(3):
        k = k + passos[ordem[:, j]]
        out = out + tab[k] * (f[:, j] - (f[:, j + 1] if j < 2 else 0))[:, None]
    return out


def tabela_ao_vivo(trat: cor.Tratamento | None, c: dict, gama: float, wb) -> tuple[bytes, float]:
    """(tabela de cor, ângulo da vinheta) enquanto os controles andam: a mesma cadeia do render, com a correção feita
    aqui entre as duas metades dela."""
    from . import previa

    t = _com_look(trat, c)
    antes, depois = cor.metades(t, gama, wb)
    n = looks.TAM_CUBO

    def segunda() -> np.ndarray:
        if t.cubo and not (t.lut and t.lut_intensidade > 0):    # look por receita sozinho: a conta direta
            return looks.tabela(looks.obter(t.look)["receita"], n, t.intensidade)
        return previa.passar(np.round(looks.grade(n) * 65535).astype(np.uint16), depois, "rgb48le") / 65535
    with ThreadPoolExecutor(2) as ex:
        chave = previa.TABELAS.chave(t, 1.0, None)      # muda com o look, a força, a LUT e o arquivo dela
        b = ex.submit(_METADES.pegar, "depois" + chave, segunda) if depois else None
        x = _METADES.pegar("antes" + antes, lambda: previa.passar(previa.identidade(), f"{previa.IDA},{antes}", "rgb48le") / 65535)
        x = looks.aplicar(x, c.get("ajuste") or {})
        x = _interpolar(x, b.result(), n) if b else x
    return (np.clip(x, 0, 1) * 255 + 0.5).astype(np.uint8).tobytes(), cor.vinheta_de(t)
