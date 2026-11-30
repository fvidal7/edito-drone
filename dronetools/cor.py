"""Etapa 2 — cor: looks nomeados (eq/curves/colorbalance), LUT .cube opcional e normalização leve.

O núcleo é `cadeia_cor()`, que devolve um trecho de filtergraph do ffmpeg (1 entrada, 1 saída)
usado pelas etapas de render. Aplique-o DEPOIS de recortar/redimensionar: o resultado é igual e
fica muito mais rápido que tratar o 4K inteiro.
"""
from __future__ import annotations

import os
import re
import shutil
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

PASTA_LUTS_PADRAO = Path(os.environ.get("DRONE_LUTS", Path.home() / "Documents" / "Drone" / "LUT"))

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
    "neutro": Look("sem look (só LUT/normalização, se pedidos)"),
    "natural": Look("leve: um pouco mais de contraste e saturação", contraste=1.03, saturacao=1.10,
                    curva=S_SUAVE),
    "quente": Look("golden hour: tons quentes, sombras levemente âmbar", contraste=1.04, saturacao=1.12,
                   curva=S_SUAVE,
                   balanco=dict(rs=0.02, bs=-0.03, rm=0.04, gm=0.01, bm=-0.04, rh=0.03, bh=-0.04)),
    "dramatico": Look("contraste forte, sombras frias e altas quentes (teal & orange), vinheta",
                      contraste=1.06, saturacao=1.05, gama=0.97, curva=S_FORTE,
                      balanco=dict(rs=-0.04, gs=0.01, bs=0.05, rh=0.05, gh=0.01, bh=-0.05),
                      vinheta=0.3),
}


def _f(x: float) -> str:
    return f"{x:.4f}".rstrip("0").rstrip(".")


def _filtros_look(look: Look, k: float) -> tuple[list[str], list[str]]:
    """(filtros em YUV, filtros em RGB) com intensidade k (0 = nada, 1 = preset)."""
    yuv, rgb = [], []
    c, s, g = 1 + (look.contraste - 1) * k, 1 + (look.saturacao - 1) * k, 1 + (look.gama - 1) * k
    if (c, s, g) != (1, 1, 1):
        yuv.append(f"eq=contrast={_f(c)}:saturation={_f(s)}:gamma={_f(g)}")
    if look.curva and k:
        pts = " ".join(f"{_f(x)}/{_f(min(1, max(0, x + (y - x) * k)))}" for x, y in look.curva)
        rgb.append(f"curves=master='{pts}'")
    if look.balanco and k:
        rgb.append("colorbalance=" + ":".join(f"{n}={_f(v * k)}" for n, v in look.balanco.items()))
    if look.vinheta and k:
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
    if PASTA_LUTS_PADRAO.is_dir():
        alvo = slug(nome)
        cands = sorted(PASTA_LUTS_PADRAO.glob("*.cube"))
        exatos = [c for c in cands if slug(c.stem) == alvo]
        parciais = [c for c in cands if alvo in slug(c.stem)]
        if exatos or len(parciais) == 1:
            return (exatos or parciais)[0]
        if len(parciais) > 1:
            raise ValueError(f"LUT '{nome}' ambígua: {', '.join(c.stem for c in parciais)}")
    disponiveis = ", ".join(c.stem for c in sorted(PASTA_LUTS_PADRAO.glob("*.cube"))) or "nenhuma"
    raise ValueError(f"LUT '{nome}' não encontrada. Em {PASTA_LUTS_PADRAO}: {disponiveis}")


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
        shutil.copyfile(lut, destino)
    return destino


def lut_parece_log(lut: Path) -> bool:
    return bool(re.search(r"d-?log|log.?to.?rec|slog|vlog", lut.stem, re.I))


def ajuste_exposicao(brilho: float, alvo: float, forca: float = 0.5) -> float:
    """Gama (eq) que aproxima parcialmente o brilho médio da cena do alvo do voo. 1 = nada."""
    if not (5 < brilho < 250) or not (5 < alvo < 250):
        return 1.0
    import math
    g = math.log(brilho / 255) / math.log(alvo / 255)  # eq: saída = entrada^(1/gama)
    g = 1 + (g - 1) * forca
    return min(1.12, max(0.9, g))


@dataclass
class Tratamento:
    look: str = "natural"
    intensidade: float = 1.0
    lut: Path | None = None           # já preparada (nome ASCII)
    lut_intensidade: float = 0.7

    def rotulo(self) -> str:
        partes = [] if self.look == "neutro" and self.lut else [self.look]
        if self.intensidade != 1 and self.look != "neutro":
            partes[-1] += f" {self.intensidade:g}"
        if self.lut:
            partes.append(f"LUT {self.lut.stem} {self.lut_intensidade:g}")
        return " + ".join(partes)


_contador = 0


def cadeia_cor(t: Tratamento, gama_cena: float = 1.0, pix_fmt: str = "yuv420p") -> str:
    """Filtergraph (1 entrada -> 1 saída) com normalização, LUT e look. Entrada/saída em YUV BT.709."""
    global _contador
    if t.look not in LOOKS:
        raise ValueError(f"look '{t.look}' não existe. Opções: {', '.join(LOOKS)}")
    yuv, rgb = _filtros_look(LOOKS[t.look], t.intensidade)
    if abs(gama_cena - 1) > 1e-3:
        yuv.insert(0, f"eq=gamma={_f(gama_cena)}")

    partes = list(yuv) + [_PARA_RGB]
    if t.lut and t.lut_intensidade > 0:
        lut = f"lut3d=file={escapar_caminho(t.lut)}:interp=tetrahedral"
        if t.lut_intensidade >= 0.999:
            partes.append(lut)
        else:
            _contador += 1
            a, b, c = (f"lut{_contador}{x}" for x in "abc")
            # ffmpeg não permite label no meio de uma cadeia: fecha a cadeia antes do split
            partes[-1] += f",split[{a}][{b}];[{b}]{lut}[{c}];[{a}][{c}]blend=all_mode=normal:all_opacity={_f(t.lut_intensidade)}"
    partes += rgb
    partes.append(f"format={pix_fmt}" if pix_fmt.startswith(("rgb", "bgr")) else _para_yuv(pix_fmt))
    return ",".join(partes)
