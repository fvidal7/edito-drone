"""Vista e lugar de cada cena, pela telemetria da DJI: de onde a câmera olha, para onde e de que altura.

Duas cenas mostram a mesma vista quando, na maior parte de uma delas, existe na outra um instante com a câmera
perto, virada para o mesmo lado e numa altura parecida. "Perto" depende da distância do que se filma: 10 m mudam
tudo rente ao chão e nada a 80 m de altura. Do alto, olhando o horizonte, o que se vê está a quilômetros e a
posição sozinha não basta: ali a distância folga, mas as cores dos dois quadros também precisam bater. Sem telemetria (material reencodado, outras câmeras), vale a comparação
antiga, pela cor da miniatura.

Os lugares são grupos de cenas separadas por mais de 800 m das outras. Nada aqui é gravado: sai das medições que a
triagem já deixou em _saida/triagem/cache.
"""
from __future__ import annotations

import functools
from pathlib import Path

import cv2
import numpy as np

from . import midia

ANGULO = 30.0         # graus entre as direções da câmera: num vídeo em pé, mais de 1/3 do quadro em comum
PERTO = 0.35          # distância entre as câmeras, em fração da distância do que se filma
ALTURAS = 1.8         # razão máxima entre as alturas (mais alto que isso, é outro plano)
PARTE = 0.5           # parte da cena (ou do pedaço) que precisa coincidir
SIMILARIDADE = 0.92   # sem telemetria: correlação das cores das miniaturas
COR_LONGE = 0.90      # com a distância folgada, a correlação que confirma a mesma vista
LUGAR_M = 800.0       # cenas a menos disso, uma da outra, são do mesmo lugar
GRAU_M = 111320.0     # metros por grau de latitude


@functools.lru_cache(maxsize=512)
def _trilha(arq: str, mtime: int) -> dict | None:
    """Telemetria do take em passos de 0,5 s, ou None sem posição."""
    with np.load(arq) as d:
        t, lat, lon = d["t"], d["lat"], d["lon"]
        ok = np.isfinite(lat) & np.isfinite(lon) & (np.abs(lat) + np.abs(lon) > 1e-6)
        if ok.sum() < 2:
            return None
        passo = np.arange(float(t[0]), float(t[-1]) + 1e-6, 0.5)
        rumo = np.unwrap(np.radians(d["a_rumo"]))   # o rumo do gimbal tem deslocamento próprio: vale o da aeronave
        rumo, incl = np.interp(passo, t, rumo), np.radians(np.interp(passo, t, d["g_incl"]))
        alt = np.interp(passo, t, d["altura"])
        return {"t": passo, "lat": np.interp(passo, t[ok], lat[ok]), "lon": np.interp(passo, t[ok], lon[ok]),
                "altura": np.maximum(alt, 0.0) + 8.0,  # rente ao chão, 1 m e 3 m são a mesma altura
                "dir": np.stack([np.cos(incl) * np.cos(rumo), np.cos(incl) * np.sin(rumo), np.sin(incl)], 1),
                # até o que se filma: a altura, olhando para baixo; bem mais longe, olhando o horizonte
                "dist": _distancia(alt, incl, 8, 250), "folga": _distancia(alt, incl, 4, 600)}


def _distancia(alt: np.ndarray, incl: np.ndarray, graus_min: float, teto: float) -> np.ndarray:
    return np.clip(np.maximum(alt, 3.0) / np.sin(np.clip(-incl, np.radians(graus_min), np.pi / 2)), 30, teto)


def histograma(arq: Path) -> np.ndarray | None:
    img = midia.ler_imagem(arq)
    if img is None:
        return None
    h = cv2.calcHist([cv2.cvtColor(img, cv2.COLOR_BGR2HSV)], [0, 1, 2], None, [12, 6, 6], [0, 180, 0, 256, 0, 256])
    return cv2.normalize(h, h).flatten()


def coincidencia(a: dict, b: dict, dist: str = "dist") -> float:
    """Parte (0-1) de um dos trechos que tem vista igual no outro; vale a maior das duas. `dist`: "dist" ou "folga"."""
    norte = (a["lat"][:, None] - b["lat"]) * GRAU_M
    leste = (a["lon"][:, None] - b["lon"]) * GRAU_M * np.cos(np.radians(a["lat"][0]))
    alturas = a["altura"][:, None] / b["altura"]
    igual = ((a["dir"] @ b["dir"].T > np.cos(np.radians(ANGULO)))
             & (np.hypot(norte, leste) < PERTO * np.minimum(a[dist][:, None], b[dist]))
             & (np.maximum(alturas, 1 / alturas) < ALTURAS))
    return float(max(igual.any(1).mean(), igual.any(0).mean()))


def _cores(a: np.ndarray | None, b: np.ndarray | None) -> float:
    return 0.0 if a is None or b is None else float(cv2.compareHist(a, b, cv2.HISTCMP_CORREL))


class Vistas:
    """Comparações entre cenas de um voo, guardadas em memória enquanto o objeto existe."""

    def __init__(self, dir_triagem: Path):
        self.dir = Path(dir_triagem)
        self._hist: dict[object, np.ndarray | None] = {}
        self._quadros: dict[str, list[Path]] = {}
        self._pares: dict[tuple, bool] = {}
        self._trilhas: dict[str, dict | None] = {}
        self._cruzam: dict[tuple, bool] = {}

    def trecho(self, c: dict, ini: float | None = None, fim: float | None = None) -> dict | None:
        """Amostras da câmera na cena (ou no pedaço de `ini` a `fim`, em segundos do arquivo)."""
        if c["arquivo"] not in self._trilhas:
            arq = self.dir / "cache" / f"{Path(c['arquivo']).stem}.tel.npz"
            try:
                self._trilhas[c["arquivo"]] = _trilha(str(arq), arq.stat().st_mtime_ns)
            except (OSError, KeyError, ValueError):
                self._trilhas[c["arquivo"]] = None
        tr = self._trilhas[c["arquivo"]]
        if tr is None:
            return None
        ini, fim = float(c["inicio"] if ini is None else ini), float(c["fim"] if fim is None else fim)
        sel = (tr["t"] >= ini - 0.25) & (tr["t"] <= fim + 0.25)
        return {k: v[sel] for k, v in tr.items()} if sel.any() else None

    def _quadro(self, c: dict, ini: float | None, fim: float | None) -> np.ndarray | None:
        """Cores do quadro do meio da cena (ou do pedaço), das miniaturas de 1 em 1 s da triagem."""
        take = Path(c["arquivo"]).stem
        if take not in self._quadros:
            self._quadros[take] = [f for f in (self.dir / "cache" / take).glob("*.jpg") if f.stem.isdigit()]
        meio = ((c["inicio"] if ini is None else ini) + (c["fim"] if fim is None else fim)) / 2
        arq = min(self._quadros[take], key=lambda f: abs(int(f.stem) - meio), default=None)
        if arq not in self._hist:
            self._hist[arq] = histograma(arq) if arq else None
        return self._hist[arq]

    def _miniatura(self, c: dict) -> np.ndarray | None:
        if c["id"] not in self._hist:
            self._hist[c["id"]] = histograma(self.dir / c["miniatura"]) if c.get("miniatura") else None
        return self._hist[c["id"]]

    def _separadas(self, a: dict, pa: tuple, b: dict, pb: tuple) -> bool:
        """Cenas que não coincidem em instante nenhum: nenhum pedaço de dentro delas coincide (poupa a conta)."""
        if any(p[0] is None or p[0] < c["inicio"] or p[1] > c["fim"] for c, p in ((a, pa), (b, pb))):
            return False
        k = (a["id"], b["id"])
        if k not in self._cruzam:
            ta, tb = self.trecho(a), self.trecho(b)
            self._cruzam[k] = self._cruzam[k[::-1]] = not (ta and tb) or coincidencia(ta, tb, "folga") > 0
        return not self._cruzam[k]

    def _comparar(self, a: dict, pa: tuple, b: dict, pb: tuple) -> bool:
        k = (a["id"], *pa, b["id"], *pb)
        if k not in self._pares:
            if self._separadas(a, pa, b, pb):
                self._pares[k] = self._pares[(b["id"], *pb, a["id"], *pa)] = False
                return False
            ta, tb = self.trecho(a, *pa), self.trecho(b, *pb)
            if not (ta and tb):
                r = a["id"] == b["id"] or _cores(self._miniatura(a), self._miniatura(b)) > SIMILARIDADE
            else:
                r = coincidencia(ta, tb) >= PARTE or (
                    coincidencia(ta, tb, "folga") >= PARTE
                    and _cores(self._quadro(a, *pa), self._quadro(b, *pb)) > COR_LONGE)
            self._pares[k] = self._pares[(b["id"], *pb, a["id"], *pa)] = r
        return self._pares[k]

    def iguais(self, a: dict, b: dict) -> bool:
        """As duas cenas inteiras mostram a mesma vista?"""
        return self._comparar(a, (None, None), b, (None, None))

    def pedacos_iguais(self, a: dict, ini_a: float, dur_a: float, b: dict, ini_b: float, dur_b: float) -> bool:
        """Os pedaços usados (início e duração no arquivo) mostram a mesma vista?"""
        return self._comparar(a, (round(ini_a, 2), round(ini_a + dur_a, 2)), b, (round(ini_b, 2), round(ini_b + dur_b, 2)))

    def posicao(self, c: dict) -> tuple[float, float] | None:
        tr = self.trecho(c)
        return (float(np.median(tr["lat"])), float(np.median(tr["lon"]))) if tr else None

    def lugares(self, cenas: list[dict]) -> list[list[dict]]:
        """Cenas agrupadas por lugar, na ordem em que aparecem no voo. As sem posição ficam de fora."""
        com = [(c, p) for c in sorted(cenas, key=lambda c: (midia.chave_natural(c["arquivo"]), c["inicio"]))
               if (p := self.posicao(c))]
        grupo = list(range(len(com)))
        for i, (_, (la, lo)) in enumerate(com):
            for j in range(i):
                la2, lo2 = com[j][1]
                if grupo[i] != grupo[j] and np.hypot((la - la2) * GRAU_M,
                                                     (lo - lo2) * GRAU_M * np.cos(np.radians(la))) < LUGAR_M:
                    de, para = max(grupo[i], grupo[j]), min(grupo[i], grupo[j])
                    grupo = [para if g == de else g for g in grupo]
        return [[c for (c, _), g in zip(com, grupo) if g == k] for k in dict.fromkeys(grupo)]


def marcar_lugares(cenas: list[dict], vistas: Vistas) -> int:
    """Anota em cada cena o número do seu lugar (`_lugar`; ausente sem posição). Devolve quantos são."""
    grupos = vistas.lugares(cenas)
    for k, g in enumerate(grupos):
        for c in g:
            c["_lugar"] = k
    return len(grupos)
