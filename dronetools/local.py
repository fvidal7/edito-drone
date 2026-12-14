"""Local do voo pelo GPS (EN4), sem internet: o município mais próximo do ponto médio do voo.

A base é um CSV com uma linha por município (sede): nome, UF, latitude e longitude — em
dronetools/dados/municipios.csv. Aceita também o formato da lista do IBGE publicada no GitHub
(kelvins/municipios-brasileiros: codigo_ibge, nome, latitude, longitude, capital, codigo_uf, ...), que é
convertida na primeira leitura. Pela sede, um voo perto da divisa pode cair no município vizinho: a
interface só sugere o título; você confirma.
"""
from __future__ import annotations

import csv
import functools
import math
from pathlib import Path

from . import midia, projeto

ARQ_BASE = Path(__file__).resolve().parent / "dados" / "municipios.csv"

# códigos de UF do IBGE (fixos)
UF_IBGE = {11: "RO", 12: "AC", 13: "AM", 14: "RR", 15: "PA", 16: "AP", 17: "TO", 21: "MA", 22: "PI", 23: "CE",
           24: "RN", 25: "PB", 26: "PE", 27: "AL", 28: "SE", 29: "BA", 31: "MG", 32: "ES", 33: "RJ", 35: "SP",
           41: "PR", 42: "SC", 43: "RS", 50: "MS", 51: "MT", 52: "GO", 53: "DF"}


@functools.cache
def base(arq: Path = ARQ_BASE) -> list[tuple[str, str, float, float]]:
    """[(nome, UF, lat, lon)] da base, ou [] se ela não existir."""
    if not arq.is_file():
        return []
    out = []
    with arq.open(encoding="utf-8-sig", newline="") as f:
        for ln in csv.DictReader(f):
            try:
                uf = ln.get("uf") or UF_IBGE.get(int(ln.get("codigo_uf") or 0), "")
                out.append((ln["nome"].strip(), uf, float(ln["latitude"]), float(ln["longitude"])))
            except (KeyError, ValueError):
                continue
    return out


def distancia_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(h))


def mais_proximo(lat: float, lon: float, lista: list | None = None) -> dict | None:
    lista = base() if lista is None else lista
    if not lista:
        return None
    nome, uf, la, lo = min(lista, key=lambda m: (m[2] - lat) ** 2 + ((m[3] - lon) * math.cos(math.radians(lat))) ** 2)
    return {"cidade": nome, "uf": uf, "titulo": f"{nome} · {uf}" if uf else nome,
            "distancia_km": round(distancia_km((lat, lon), (la, lo)), 1)}


def do_voo(pasta: Path) -> dict | None:
    """{"titulo": "Cidade · UF", "cidade", "uf", "lat", "lon", "distancia_km"} pelo GPS médio do voo
    (gravado pela triagem), ou None sem GPS ou sem a base de municípios."""
    try:
        tri = projeto.ler_json(pasta / midia.PASTA_SAIDA / "triagem" / "triagem.json") or {}
    except ValueError:
        return None
    pos = tri.get("local") or {}
    if pos.get("lat") is None or pos.get("lon") is None:
        return None
    r = mais_proximo(pos["lat"], pos["lon"])
    return {**r, "lat": pos["lat"], "lon": pos["lon"]} if r else None
