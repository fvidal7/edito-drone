"""Etapa 2 — cor: looks nomeados, LUT .cube opcional e normalização leve.

Os três looks mais antigos (natural, quente, dramatico) são filtros do ffmpeg (eq/curves/colorbalance); os outros,
do programa ou criados na aba Cor, são receitas que viram uma LUT (looks.py).

O núcleo é `cadeia_cor()`, que devolve um trecho de filtergraph do ffmpeg (1 entrada, 1 saída)
usado pelas etapas de render. Aplique-o DEPOIS de recortar/redimensionar: o resultado é igual e
fica muito mais rápido que tratar o 4K inteiro.
"""
from __future__ import annotations

import math
import os
import re
import shutil
import threading
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from . import config, projeto


def pasta_luts() -> Path:
    """Pasta das LUTs .cube (Configurações; a variável DRONE_LUTS tem prioridade)."""
    return config.pasta_luts()


PASTA_LUTS_PADRAO = pasta_luts()  # nome antigo (valor na hora do import)

# conversões explícitas em BT.709 (DJI Normal = Rec.709, faixa limitada)
_PARA_RGB = "scale=in_color_matrix=bt709:in_range=tv:out_range=pc:flags=accurate_rnd+full_chroma_int,format=gbrp16le"


def _para_yuv(pix_fmt: str) -> str:
    return (f"scale=in_range=pc:out_color_matrix=bt709:out_range=tv:flags=accurate_rnd,"
            f"format={pix_fmt}")


@dataclass(frozen=True)
class Look:
    descricao: str
    contraste: float = 1.0
    saturacao: float = 1.0
    gama: float = 1.0
    curva: tuple = ()              # pontos (x, y) da curva master, 0-1
    balanco: dict = field(default_factory=dict)  # colorbalance: rs gs bs (sombras) rm gm bm (meios) rh gh bh (altas)
    vinheta: float = 0.0           # ângulo do filtro vignette (0 = sem)


S_SUAVE = ((0, 0), (0.25, 0.235), (0.5, 0.5), (0.75, 0.765), (1, 1))
S_FORTE = ((0, 0.01), (0.2, 0.165), (0.5, 0.5), (0.8, 0.84), (1, 0.99))

LOOKS: dict[str, Look] = {
    "neutro": Look("a cor como saiu da câmera"),
    "natural": Look("leve: um pouco mais de contraste e saturação", contraste=1.03, saturacao=1.10,
                    curva=S_SUAVE),
    "quente": Look("tons quentes, sombras levemente âmbar", contraste=1.04, saturacao=1.12,
                   curva=S_SUAVE,
                   balanco=dict(rs=0.02, bs=-0.03, rm=0.04, gm=0.01, bm=-0.04, rh=0.03, bh=-0.04)),
    "dramatico": Look("contraste forte, sombras frias e bordas escuras",
                      contraste=1.06, saturacao=1.05, gama=0.97, curva=S_FORTE,
                      balanco=dict(rs=-0.04, gs=0.01, bs=0.05, rh=0.05, gh=0.01, bh=-0.05),
                      vinheta=0.3),
}


def nomes_looks() -> list[str]:
    """Todos os looks que valem, na ordem da tela."""
    from . import looks

    return [*LOOKS, *(i["nome"] for i in looks.listar() if not i["erro"])]


def look_existe(nome) -> bool:
    from . import looks

    return isinstance(nome, str) and (nome in LOOKS or looks.obter(nome) is not None)


def _f(x: float) -> str:
    return f"{x:.4f}".rstrip("0").rstrip(".")


def _filtros_look(look: Look, k: float, vinheta: bool = True) -> tuple[list[str], list[str]]:
    """(filtros em YUV, filtros em RGB) com intensidade k (0 = nada, 1 = preset). `vinheta` False deixa o
    escurecimento das bordas de fora (a prévia ao vivo aplica à parte: ele depende da posição no quadro)."""
    yuv, rgb = [], []
    c, s, g = 1 + (look.contraste - 1) * k, 1 + (look.saturacao - 1) * k, 1 + (look.gama - 1) * k
    if (c, s, g) != (1, 1, 1):
        yuv.append(f"eq=contrast={_f(c)}:saturation={_f(s)}:gamma={_f(g)}")
    if look.curva and k:
        pts = " ".join(f"{_f(x)}/{_f(min(1, max(0, x + (y - x) * k)))}" for x, y in look.curva)
        rgb.append(f"curves=master='{pts}'")
    if look.balanco and k:
        rgb.append("colorbalance=" + ":".join(f"{n}={_f(v * k)}" for n, v in look.balanco.items()))
    if look.vinheta and k and vinheta:
        rgb.append(f"vignette=angle={_f(look.vinheta * k)}")
    return yuv, rgb


def escapar_caminho(p: Path) -> str:
    """Caminho para usar dentro de um filtergraph do ffmpeg no Windows."""
    s = str(Path(p).resolve()).replace("\\", "/").replace(":", r"\:")
    if "'" in s:
        raise ValueError(f"caminho com apóstrofo não suportado pelo ffmpeg: {p}")
    return f"'{s}'"


def resolver_lut(nome: str) -> Path:
    """Aceita caminho de .cube ou nome (parcial) de um arquivo da pasta de LUTs."""
    p = Path(nome)
    if p.suffix.lower() == ".cube" and p.exists():
        return p.resolve()
    pasta = pasta_luts()
    if pasta.is_dir():
        alvo = slug(nome)
        cands = sorted(pasta.glob("*.cube"))
        exatos = [c for c in cands if slug(c.stem) == alvo]
        parciais = [c for c in cands if alvo in slug(c.stem)]
        if exatos or len(parciais) == 1:
            return (exatos or parciais)[0]
        if len(parciais) > 1:
            raise ValueError(f"LUT '{nome}' ambígua: {', '.join(c.stem for c in parciais)}")
    disponiveis = ", ".join(c.stem for c in sorted(pasta.glob("*.cube"))) or "nenhuma"
    raise ValueError(f"LUT '{nome}' não encontrada. Em {pasta}: {disponiveis}")


def slug(txt: str) -> str:
    """Texto só com a-z, 0-9 e hífen (nomes de arquivo e de pasta)."""
    txt = unicodedata.normalize("NFKD", txt).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", txt.lower()).strip("-")


_slug = slug  # nome antigo


def preparar_lut(lut: Path, dir_saida: Path) -> Path:
    """Copia a LUT para _saida/luts com nome ASCII simples (o ffmpeg engasga com acentos/aspas)."""
    dir_saida.mkdir(parents=True, exist_ok=True)
    destino = dir_saida / f"{slug(lut.stem) or 'lut'}.cube"
    if not destino.exists() or destino.stat().st_size != lut.stat().st_size:
        # num temporário e troca: outro pedido da galeria pode estar lendo a mesma LUT
        tmp = destino.with_suffix(f".{os.getpid()}_{threading.get_ident()}.tmp")
        shutil.copyfile(lut, tmp)
        projeto.em_uso(lambda: os.replace(tmp, destino))
    return destino


def lut_parece_log(lut: Path) -> bool:
    return bool(re.search(r"d-?log|log.?to.?rec|slog|vlog", lut.stem, re.I))


def ajuste_exposicao(brilho: float, alvo: float, forca: float = 0.5) -> float:
    """Gama (eq) que aproxima parcialmente o brilho médio da cena do alvo do voo. 1 = nada."""
    if not (5 < brilho < 250) or not (5 < alvo < 250):
        return 1.0
    g = math.log(brilho / 255) / math.log(alvo / 255)  # eq: saída = entrada^(1/gama)
    g = 1 + (g - 1) * forca
    return min(1.12, max(0.9, g))


# --------------------------------------------------------------------------- balanço de branco

_XYZ_PARA_RGB = ((3.2406, -1.5372, -0.4986), (-0.9689, 1.8758, 0.0415), (0.0557, -0.2040, 1.0570))


def branco_kelvin(k: float) -> tuple[float, float, float]:
    """RGB linear (sRGB/Rec.709, G = 1) da luz de temperatura `k`: Planck abaixo de 4000 K (Kim et al.),
    luz do dia (CIE) acima."""
    k = min(25000.0, max(1700.0, float(k)))
    if k < 4000:
        x = -0.2661239e9 / k ** 3 - 0.2343589e6 / k ** 2 + 0.8776956e3 / k + 0.179910
    elif k <= 7000:
        x = -4.6070e9 / k ** 3 + 2.9678e6 / k ** 2 + 0.09911e3 / k + 0.244063
    else:
        x = -2.0064e9 / k ** 3 + 1.9018e6 / k ** 2 + 0.24748e3 / k + 0.237040
    if k < 4000:
        y = (-1.1063814 * x ** 3 - 1.34811020 * x ** 2 + 2.18555832 * x - 0.20219683) if k < 2222 else             (-0.9549476 * x ** 3 - 1.37418593 * x ** 2 + 2.09137015 * x - 0.16748867)
    else:
        y = -3.000 * x ** 2 + 2.870 * x - 0.275
    X, Y, Z = x / y, 1.0, (1 - x - y) / y
    r, g, b = (m[0] * X + m[1] * Y + m[2] * Z for m in _XYZ_PARA_RGB)
    return r / g, 1.0, b / g


LUMA = (0.2126, 0.7152, 0.0722)
LIMITE_GANHO = (0.9, 1.12)


def _ganhos_codificados(lin: tuple[float, float, float], forca: float) -> tuple[float, float, float]:
    """Ganhos lineares (com `forca`) -> ganhos no sinal codificado (gama ~2,2), luminância preservada."""
    g = [max(1e-3, v) ** forca for v in lin]
    y = sum(a * b for a, b in zip(LUMA, g))
    g = [v / y for v in g]
    return tuple(round(min(LIMITE_GANHO[1], max(LIMITE_GANHO[0], v ** (1 / 2.2))), 4) for v in g)


def ganhos_kelvin(k_cena: float, k_alvo: float, forca: float = 0.6) -> tuple[float, float, float]:
    """Ganhos RGB (no sinal codificado) para um take gravado com o balanço `k_cena` parecer gravado com
    `k_alvo`: balanço mais alto que o alvo deixou a imagem quente demais e é esfriado, e vice-versa."""
    a, b = branco_kelvin(k_cena), branco_kelvin(k_alvo)
    return _ganhos_codificados(tuple(x / y for x, y in zip(a, b)), forca)


def ganhos_cinza(rgb_cena: tuple[float, float, float], rgb_alvo: tuple[float, float, float],
                 forca: float = 0.5) -> tuple[float, float, float]:
    """Ganhos para levar o cinza médio (linear) da cena para o do voo (sem telemetria de balanço)."""
    return _ganhos_codificados(tuple(b / max(a, 1e-4) for a, b in zip(rgb_cena, rgb_alvo)), forca)


def neutro(wb) -> bool:
    return not wb or all(abs(float(v) - 1) < 2e-3 for v in wb)


@dataclass
class Tratamento:
    look: str = "natural"
    intensidade: float = 1.0
    lut: Path | None = None           # já preparada (nome ASCII)
    lut_intensidade: float = 0.7
    cubo: Path | None = None          # look por receita: a LUT dele, já na intensidade pedida (looks.cubo)
    vinheta: float = 0.0              # ...e o ângulo do escurecimento das bordas, também com a intensidade
    ajuste: Path | None = None        # correção só desta cena (.cube), antes da LUT e do look (cor_cena.py)

    def rotulo(self) -> str:
        partes = [] if self.look == "neutro" and self.lut else [self.look]
        if self.intensidade != 1 and self.look != "neutro":
            partes[-1] += f" {self.intensidade:g}"
        if self.lut:
            partes.append(f"LUT {self.lut.stem} {self.lut_intensidade:g}")
        return " + ".join(partes)


def tratamento(look: str | None, intensidade: float = 1.0, lut: str | None = None, lut_intensidade: float = 0.7,
               dir_luts: Path | None = None) -> Tratamento | None:
    """O tratamento das opções da tela/linha de comando (None = sem cor). A LUT é procurada por nome e
    copiada para `dir_luts` com nome simples (o ffmpeg engasga com acentos). Erro em ValueError."""
    if not look and not lut:
        return None
    from . import looks

    look = look or "neutro"
    receita = None
    if look not in LOOKS:
        item = looks.obter(look)
        if item is None:
            raise ValueError(f"look '{look}' não existe. Opções: {', '.join(nomes_looks())}")
        receita = item["receita"]
    pronta = None
    if lut:
        origem = resolver_lut(lut)
        pronta = preparar_lut(origem, dir_luts) if dir_luts is not None else origem
    k = float(intensidade)
    if receita is None:
        return Tratamento(look, k, pronta, float(lut_intensidade))
    return Tratamento(look, k, pronta, float(lut_intensidade), looks.cubo(look, receita, k) if k else None,
                      looks.angulo_vinheta(receita, k))


_contador = 0


def vinheta_de(t: Tratamento | None) -> float:
    """Ângulo do filtro vignette do look (0 = sem), já com a intensidade."""
    if t is None:
        return 0.0
    return LOOKS[t.look].vinheta * t.intensidade if t.look in LOOKS else t.vinheta


def _filtros_receita(t: Tratamento, vinheta: bool) -> list[str]:
    rgb = [f"lut3d=file={escapar_caminho(t.cubo)}:interp=tetrahedral"] if t.cubo else []
    return rgb + ([f"vignette=angle={_f(t.vinheta)}"] if t.vinheta and vinheta else [])


def _filtros(t: Tratamento | None, gama_cena: float, vinheta: bool) -> tuple[list[str], list[str]]:
    """(filtros em YUV: brilho da cena e a primeira parte dos looks de antes; filtros do look em RGB)."""
    if t is None:
        yuv, rgb = [], []
    elif t.look in LOOKS:
        yuv, rgb = _filtros_look(LOOKS[t.look], t.intensidade, vinheta)
    elif t.cubo or not t.intensidade:
        yuv, rgb = [], _filtros_receita(t, vinheta)
    else:       # Tratamento feito à mão com um look por receita: falta a LUT que `tratamento` prepara
        raise ValueError(f"look '{t.look}' não existe ou veio sem a LUT dele. Opções: {', '.join(nomes_looks())}")
    if abs(gama_cena - 1) > 1e-3:
        yuv.insert(0, f"eq=gamma={_f(gama_cena)}")
    return yuv, rgb


def _filtro_wb(wb) -> list[str]:
    if neutro(wb):
        return []
    r, g, b = (float(v) for v in wb)
    return [f"colorchannelmixer=rr={_f(r)}:gg={_f(g)}:bb={_f(b)}"]


def _por_lut(partes: list[str], lut: Path | None, mistura: float) -> None:
    """Põe a LUT no fim da cadeia `partes`, misturada com a imagem sem ela."""
    global _contador
    if not lut:
        return
    filtro = f"lut3d=file={escapar_caminho(lut)}:interp=tetrahedral"
    if mistura >= 0.999:
        partes.append(filtro)
        return
    _contador += 1
    a, b, c = (f"lut{_contador}{x}" for x in "abc")
    # ffmpeg não permite label no meio de uma cadeia: fecha a cadeia antes do split
    partes[-1] += f",split[{a}][{b}];[{b}]{filtro}[{c}];[{a}][{c}]blend=all_mode=normal:all_opacity={_f(mistura)}"


def metades(t: Tratamento | None, gama_cena: float = 1.0, wb=None) -> tuple[str, str]:
    """A cadeia de `cadeia_cor` (sem a vinheta) partida onde entra a correção da cena: (o que vem antes, de YUV para
    RGB de 16 bits; o que vem depois, em RGB de 16 bits, "" se nada)."""
    yuv, rgb = _filtros(t, gama_cena, False)
    depois = ["format=gbrp16le"]
    _por_lut(depois, t.lut if t and t.lut_intensidade > 0 else None, t.lut_intensidade if t else 0)
    depois += rgb
    return ",".join([*yuv, _PARA_RGB, *_filtro_wb(wb)]), ",".join(depois) if depois != ["format=gbrp16le"] else ""


def cadeia_cor(t: Tratamento | None, gama_cena: float = 1.0, pix_fmt: str = "yuv420p",
               conversao: str | None = None, wb=None, vinheta: bool = True) -> str:
    """Filtergraph (1 entrada -> 1 saída): conversão D-Log M/HLG -> Rec.709 (`conversao`, de perfil_cor),
    normalização de brilho (`gama_cena`) e de balanço de branco (`wb` = ganhos R, G, B), correção da cena, LUT e look.
    Entrada em YUV (do arquivo), saída em `pix_fmt` BT.709. `t` None = sem look nem LUT. `vinheta` False: sem
    o escurecimento das bordas (a tabela de cor da prévia ao vivo)."""
    yuv, rgb = _filtros(t, gama_cena, vinheta)
    lut = t.lut if t and t.lut and t.lut_intensidade > 0 else None
    ajuste = t.ajuste if t else None
    sai_rgb = pix_fmt.startswith(("rgb", "bgr"))
    if not conversao and neutro(wb) and not ajuste and not lut and not rgb and not sai_rgb:
        return ",".join(yuv + [f"format={pix_fmt}"])  # nada em RGB: evita a ida e volta

    if conversao:  # a conversão vem antes de tudo; o eq (só YUV 8 bits) trabalha na imagem já convertida
        partes = [conversao] + ([_para_yuv("yuv444p")] + yuv + [_PARA_RGB] if yuv else [])
    else:
        partes = list(yuv) + [_PARA_RGB]
    partes += _filtro_wb(wb)
    if ajuste:
        partes.append(f"lut3d=file={escapar_caminho(ajuste)}:interp=tetrahedral")
    _por_lut(partes, lut, t.lut_intensidade if t else 0)
    partes += rgb
    partes.append(f"format={pix_fmt}" if sai_rgb else _para_yuv(pix_fmt))
    return ",".join(partes)
