"""Etapas 4 e 5 — montagem na batida da música e entrega final (Reels 9:16 ou YouTube 16:9).

Planejar e renderizar são separados: `montar_plano` escolhe cenas, cortes e trechos e devolve o plano
(um documento editável — o storyboard da interface); `renderizar_montagem` só lê o plano. Entre os
dois, o plano pode ser editado: mudar a ordem (`mover`), trocar a cena de um plano (`trocar`),
mudar a duração em batidas (`mudar_batidas`), travar planos (`travar`) e sortear de novo só os que
não estão travados (`regerar`). O rascunho fica em _edicao/planos/<formato>.json.

Cada plano renderizado vai para um cache (_saida/cache_planos, pela assinatura: arquivo, trecho,
recorte, cor, formato, título): mudar só o título refaz só os planos com título; a prévia rápida
(540p, encoder no modo mais rápido) também reaproveita o que não mudou. Dois planos por vez.

Saídas:
  <PASTA_FINAIS>/<voo>_<musica>_<formato>.mp4   vídeo pronto para postar (Documents/Drone/videos prontos IA)
  <PASTA_FINAIS>/<voo>_<musica>_<formato>_capa.jpg
  _edicao/planos/<formato>.json                  rascunho do storyboard
  _edicao/<formato>/<musica>/montagem.json       o plano que gerou o vídeo (e o ★ postado)
  _saida/<formato>/<musica>/storyboard.jpg       folha da versão
  _saida/<formato>/<musica>/clipes/NN_cXXX.mp4   planos soltos para o CapCut, só se ligados nas Configurações
  _saida/planos/<formato>_previa.mp4             a prévia rápida
  _edicao e _saida /recortes/<recorte>/...       o mesmo para um recorte (só algumas cenas; ver recortes.py)
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import time
import zlib
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, fields, replace
from datetime import datetime
from functools import partial
from pathlib import Path

import cv2
import numpy as np

from . import (config, cor, cor_cena, faixas, finais, girar, hiperlapse, ilusoes, legenda, marca, midia, movimento,
               perfil_cor, progresso, projeto, recortes, revisao, ritmo, titulo, tracado, vertical, vista)
from .cor_preview import balanco_branco, gamas_normalizacao
from .projeto import carregar_triagem

FPS_NUM, FPS_DEN = 30000, 1001
FPS = FPS_NUM / FPS_DEN
# quadros por segundo da saída: 30 (29,97, padrão), 25 ou 24 (23,976, o "cinema" do seu conform 30 → 24)
FPS_SAIDA = {"30": (30000, 1001), "25": (25, 1), "24": (24000, 1001)}


def fps_de(doc: dict | None) -> tuple[int, int]:
    """(numerador, denominador) do fps de saída gravado no plano (planos antigos: 29,97)."""
    txt = str((doc or {}).get("fps") or f"{FPS_NUM}/{FPS_DEN}")
    try:
        a, b = (int(x) for x in txt.split("/")) if "/" in txt else (int(float(txt)), 1)
        if a > 0 and b > 0:
            return a, b
    except ValueError:
        pass
    return FPS_NUM, FPS_DEN


def fator_velocidade(fps_fonte: float | None, fps_saida: float, conform: bool, camera_lenta: bool) -> float:
    """Material do original por segundo na tela (1 = velocidade normal). Take de 50 fps ou mais em câmera
    lenta: cada quadro gravado vira um quadro na tela (60 → 30 = 0,5x; 60 → 24 = 0,4x). Com `conform`, o
    mesmo vale para qualquer take mais rápido que a saída (30 → 24 = 0,8x, como nas suas anotações)."""
    if not fps_fonte or fps_fonte <= 0:
        return 1.0
    if (camera_lenta and fps_fonte >= 47) or (conform and fps_fonte > fps_saida * 1.05):
        return round(min(1.0, fps_saida / fps_fonte), 4)
    return 1.0


@dataclass(frozen=True)
class Formato:
    nome: str
    largura: int
    altura: int
    perfil: str              # midia.ENTREGA
    dur_min: float
    dur_max: float
    plano_min: float         # duração padrão dos planos: mínimo e máximo (s)
    plano_max: float
    so_horizontais: bool

    @property
    def recortado(self) -> bool:
        """9:16, 4:5 e 1:1: cada cena horizontal é recortada (posição do recorte da etapa 3)."""
        return self.altura >= self.largura


# presets de destino (EN1): Reels/Shorts/TikTok aceitam até 3 min; o feed do Instagram, 4:5 ou 1:1
FORMATOS = {
    "reels": Formato("reels", 1080, 1920, "reels", 15, 180, 1.5, 3.5, False),
    "feed45": Formato("feed45", 1080, 1350, "reels", 10, 180, 1.5, 3.5, False),
    "quadrado": Formato("quadrado", 1080, 1080, "reels", 10, 180, 1.5, 3.5, False),
    "youtube": Formato("youtube", 3840, 2160, "youtube4k", 20, 600, 3.0, 6.0, True),
    "youtube1080": Formato("youtube1080", 1920, 1080, "youtube1080", 20, 600, 3.0, 6.0, True),
}
ROTULOS = {"reels": "Reels / Shorts / TikTok", "feed45": "Feed 4:5", "quadrado": "Feed 1:1",
           "youtube": "YouTube 4K", "youtube1080": "YouTube 1080p"}


@dataclass
class Plano:
    n: int
    cena: str
    arquivo: str
    orientacao: str
    nota: float
    inicio_fonte: float      # s no arquivo original
    dur_fonte: float         # s de material usado
    dur_saida: float         # s na linha do tempo
    quadros: int
    inicio_saida: float      # s no vídeo final
    musica_inicio: float     # s na música onde o plano começa
    velocidade: str
    rampa: float = 1.0
    gama: float = 1.0        # ajuste de exposição para igualar o brilho entre as cenas (1 = nada)
    batidas: int = 0         # duração em batidas da música (o storyboard edita isso)
    travado: bool = False    # "regerar" não mexe neste plano
    fator: float = 1.0       # material do original por segundo na tela (<1 = câmera lenta / conform)
    papel: str = ""          # "gancho" (abre o vídeo), "drop" (entra no salto de energia da música) ou "final"
    wb: list | None = None   # ganhos R, G, B para igualar o balanço de branco entre as cenas (None = nada)
    zoom: list | None = None # zoom lento [no primeiro quadro, no último] (None = sem; ver movimento.py)
    giro: float = 0.0        # graus que o horizonte está torto no take (positivo = lado direito mais baixo)
    legenda: dict | None = None   # texto na tela enquanto este plano passa (legenda.py)
    faixas: list | None = None    # numa cena com 3 takes juntos, os outros dois: [em cima, embaixo] (faixas.py); numa
                                  # ilusão com dois takes, o outro
    ilusao: dict | None = None    # {"tipo", ajustes}: mesmo céu, virada, espelho ou planetinha (ilusoes.py)
    tela: float = 0.0             # s em que o take aparece, se não for o plano todo (só na virada)
    atraso: float = 0.0           # ...e quanto depois do começo do plano ele entra


def plano_de(d: dict) -> Plano:
    nomes = {f.name for f in fields(Plano)}
    return Plano(**{k: v for k, v in d.items() if k in nomes})


def partes(p: Plano) -> list[Plano]:
    """O plano como os takes que aparecem nele, na ordem de `faixas.partes` (num plano comum, só ele)."""
    if not p.faixas:
        return [replace(p, ilusao=None)] if p.ilusao else [p]
    nomes = {f.name for f in fields(Plano)} & {*faixas.CAMPOS, "tela", "atraso"}
    um = replace(p, faixas=None, ilusao=None, zoom=None, rampa=1.0)
    outros = [replace(um, **{"giro": 0.0, "wb": None, "tela": 0.0, "atraso": 0.0, **{k: v for k, v in q.items() if k in nomes}})
              for q in p.faixas]
    return [um, *outros] if p.ilusao else [outros[0], um, outros[1]]


def nome_das_cenas(p: Plano) -> str:
    return "+".join(q.cena for q in partes(p))


# --------------------------------------------------------------------------- escolha das cenas

def _fator_rampa(pico: float) -> float:
    """Material consumido / duração na tela de uma rampa 1x→pico→1x (velocidade linear por metade)."""
    return 1.0 if pico <= 1.0 else (pico - 1) / math.log(pico)


def _fator(c: dict) -> float:
    """Material por segundo na tela desta cena (câmera lenta / conform), marcado em `aplicar_fatores`."""
    return float(c.get("_fator", 1.0))


def _tela(c: dict) -> float:
    """Quantos segundos de tela o material bom da cena rende (câmera lenta rende mais)."""
    return float(c["duracao"]) / _fator(c)


def aplicar_fatores(triagem: dict, fps_saida: float, conform: bool, camera_lenta: bool) -> None:
    """Marca em cada cena (`_fator`, não gravado) quanto material ela gasta por segundo na tela."""
    fps = {a.get("arquivo"): a.get("fps") for a in triagem.get("arquivos", [])}
    for c in triagem["cenas"]:
        c["_fator"] = fator_velocidade(fps.get(c["arquivo"]), fps_saida, conform, camera_lenta)


BONUS_ESTRELA = 3.0  # cena com ★ entra sempre e, entre as obrigatórias, a de maior impacto abre o vídeo
DIVERSIDADE = 0.25   # pontos a menos por manobra igual já escolhida (a partir da 2ª)


def ranking(cenas: list[dict], dur_min: float, dir_triagem: Path, rng: np.random.Generator | None = None,
            variacao: float = 0.0, usos_anteriores: dict[str, int] | None = None,
            agito: float | None = None, penalidade: dict[str, float] | None = None,
            vistas: vista.Vistas | None = None, ja: list[dict] | None = None) -> list[dict]:
    """Cenas em ordem de preferência: as com ★ primeiro, depois nota alta, evitando repetir arquivo e
    vista (vista.py), inclusive a das cenas `ja`, que já estão no vídeo. Numa versão alternativa (`variacao` > 0) a nota ganha ruído e perde pontos quem já
    foi usado. Com `agito` (0-1, da música), ganha até +0,5 quem tem o movimento no tom da música.
    `penalidade` = pontos a tirar por cena (as já usadas em vídeos postados, por exemplo)."""
    cand = [c for c in cenas if _tela(c) >= dur_min + 0.1 and not c.get("nunca")]
    if not cand:
        raise midia.ErroMidia(f"nenhuma cena selecionada tem {dur_min + 0.1:.1f}s ou mais")
    usos = usos_anteriores or {}
    pen = penalidade or {}
    ruido = {c["id"]: (rng.normal(0, 0.8 * variacao) if rng is not None and variacao > 0 else 0.0) for c in cand}
    afinidade = {c["id"]: 0.0 for c in cand}
    if agito is not None:
        for c, r in zip(cand, _rank01([_intensidade(c) for c in cand])):
            afinidade[c["id"]] = 0.5 - abs(r - agito)
    nota = {c["id"]: c["nota"] - 2.5 * usos.get(c["id"], 0) - pen.get(c["id"], 0.0) + ruido[c["id"]]
            + afinidade[c["id"]] + (BONUS_ESTRELA if c.get("estrela") else 0.0) for c in cand}
    cand.sort(key=lambda c: -nota[c["id"]])
    vistas = vistas or vista.Vistas(dir_triagem)

    def parecida(c, escolhidas):
        return any(vistas.iguais(c, e) for e in [*(ja or []), *escolhidas])

    ordem: list[dict] = [c for c in cand if c.get("estrela")]  # obrigatórias passam por cima das regras
    usadas = {id(c) for c in ordem}

    def passada(regra) -> None:
        """Escolhe, entre as que passam na regra, a de maior nota descontada a repetição de manobra
        (variedade: a 3ª órbita precisa de nota bem maior que uma subida para entrar antes dela)."""
        while True:
            ok = [c for c in cand if id(c) not in usadas and regra(c)]
            if not ok:
                return
            conta: dict[str, int] = {}
            for e in ordem:
                conta[manobra_base(e)] = conta.get(manobra_base(e), 0) + 1
            c = max(ok, key=lambda c: nota[c["id"]] - DIVERSIDADE * max(0, conta.get(manobra_base(c), 0) - 1)
                    * bool(manobra_base(c)))
            ordem.append(c)
            usadas.add(id(c))

    def outro_arquivo(c):
        return all(e["arquivo"] != c["arquivo"] for e in ordem)
    # arquivo e vista diferentes primeiro. Com telemetria a vista é confiável: antes de repetir uma, vale outro
    # pedaço do mesmo arquivo, e as repetidas fecham a lista. Pela cor, que erra mais, arquivo diferente vale mais
    passada(lambda c: outro_arquivo(c) and not parecida(c, ordem))
    if any(vistas.trecho(c) for c in cand):
        passada(lambda c: not parecida(c, ordem))
        passada(outro_arquivo)
        passada(lambda c: True)
    else:
        passada(outro_arquivo)
        passada(lambda c: not parecida(c, ordem))
    for c in ordem:
        c["_nota_ef"] = nota[c["id"]]
    return ordem


def usos_anteriores(cenas: list[dict], montagens: list[dict]) -> dict[str, int]:
    """Quantas vezes cada cena atual já apareceu nas montagens dadas: cada plano conta para a cena do
    mesmo arquivo que cobre a maior parte do material usado (≥ 50 %)."""
    usos: dict[str, int] = {}
    for j in montagens:
        for pl in faixas.todas(j.get("planos", [])):
            c = cena_do_plano(cenas, pl)
            if c is not None:
                usos[c["id"]] = usos.get(c["id"], 0) + 1
    return usos


def cena_do_plano(cenas: list[dict], pl: dict) -> dict | None:
    """A cena (da triagem atual) de onde vem o material de um plano: pelo ID, se ainda cobre o trecho;
    senão a do mesmo arquivo que cobre a maior parte dele (≥ 50 %) — vale mesmo depois de re-triar."""
    a = float(pl.get("inicio_fonte", 0.0))
    b = a + float(pl.get("dur_fonte", 0.0))
    if b <= a:
        return None
    for c in cenas:
        if c["id"] == pl.get("cena") and c["arquivo"] == pl.get("arquivo") \
                and midia.sobreposicao(a, b, c["inicio"], c["fim"]) >= 0.5 * (b - a):
            return c
    melhor = max((c for c in cenas if c["arquivo"] == pl.get("arquivo")),
                 key=lambda c: midia.sobreposicao(a, b, c["inicio"], c["fim"]), default=None)
    if melhor is not None and midia.sobreposicao(a, b, melhor["inicio"], melhor["fim"]) >= 0.5 * (b - a):
        return melhor
    return None


def _completar(rank: list[dict], k: int) -> list[dict]:
    """As k primeiras do ranking; faltando, reaproveita as mais longas em outro trecho."""
    escolhidas = rank[:k]
    longas = sorted(rank, key=lambda c: -_tela(c))
    i = 0
    while len(escolhidas) < k:
        escolhidas.append(longas[i % len(longas)])
        i += 1
    return escolhidas


def _cronologica(c: dict) -> tuple:
    return midia.chave_natural(c["arquivo"]), c["inicio"]


# --------------------------------------------------------------------------- gancho, manobra e continuidade

def manobra_base(c: dict) -> str:
    """Tipo de plano sem o " rápido" (avanço, órbita, revelação…); "" em triagens antigas."""
    return (c.get("manobra") or c.get("metricas", {}).get("manobra") or "").replace(" rápido", "").strip()


# abrir com revelação ou avanço prende mais que com pairando; o vídeo não deve abrir parado
BONUS_ABERTURA = {"revelação": 0.15, "avanço": 0.10, "órbita": 0.06, "subida": 0.06, "recuo": 0.04,
                  "lateral": 0.03, "top-down": 0.03, "pairando": -0.15}


def impacto(c: dict) -> float:
    """Força da cena para abrir o vídeo (gancho) ou entrar no drop: nota + movimento + ponto de interesse
    + contraste, com bônus para manobras que "abrem" bem. A ★ continua mandando."""
    comp = c.get("metricas", {}).get("componentes") or {}
    nota = float(c.get("_nota_ef", c.get("nota", 0.0))) / 10
    return (0.45 * nota + 0.20 * _intensidade(c) + 0.15 * float(comp.get("interesse", 0.5))
            + 0.10 * float(comp.get("contraste", 0.5)) + BONUS_ABERTURA.get(manobra_base(c), 0.0)
            + (1.0 if c.get("estrela") else 0.0))


def _gancho(escolhidas: list[dict], sorteio: int = 0) -> int:
    """Índice da cena que abre o vídeo: a de maior impacto (numa versão alternativa, uma das 3 maiores)."""
    por_impacto = sorted(range(len(escolhidas)), key=lambda j: -impacto(escolhidas[j]))
    return por_impacto[min(sorteio, len(por_impacto) - 1)]


# manobras que encerram: afastar, subir ou olhar de cima
BONUS_FECHO = {"recuo": 0.15, "subida": 0.12, "top-down": 0.12, "hiperlapse": 0.10, "revelação": 0.05,
               "descida": 0.05}


def fechamento(c: dict) -> float:
    """Força da cena para fechar o vídeo: nota + calma, com bônus para as manobras que encerram. (Nos vídeos do
    Paraty o último plano foi quase sempre trocado à mão, de uma tomada rápida para uma vista de cima lenta.)"""
    nota = float(c.get("_nota_ef", c.get("nota", 0.0))) / 10
    return 0.45 * nota + 0.30 * (1 - _intensidade(c)) + BONUS_FECHO.get(manobra_base(c), 0.0)


def _ordenar(escolhidas: list[dict], sorteio_gancho: int = 0) -> list[dict]:
    """Gancho (maior impacto; numa versão alternativa, um dos 3 maiores) primeiro, resto em ordem do voo."""
    j_gancho = _gancho(escolhidas, sorteio_gancho)
    resto = sorted((c for j, c in enumerate(escolhidas) if j != j_gancho), key=_cronologica)
    return [escolhidas[j_gancho]] + resto


def _escala(c: dict) -> str:
    """Plano aberto (alto) ou fechado (baixo), pela altura da telemetria; "" quando não se sabe."""
    h = c.get("metricas", {}).get("altura_m")
    if h is None:
        return ""
    return "aberto" if h >= 60 else "fechado" if h < 20 else ""


# pesos da continuidade (comparáveis ao custo do casamento com a música, que vai de 0 a ~1)
CUSTO_INVERSAO = 0.25        # a imagem corria para um lado e passa a correr para o outro
CUSTO_INVERSAO_ZOOM = 0.10   # avanço seguido de recuo (ou o contrário)
CUSTO_MESMA_MANOBRA = 0.06   # duas órbitas seguidas…
CUSTO_TRES_IGUAIS = 0.40     # …três seguidas
CUSTO_MESMO_ARQUIVO = 0.15   # dois pedaços do mesmo take colados parecem um pulo
CUSTO_MESMA_ESCALA = 0.03    # aberto-aberto / fechado-fechado (alternar é melhor)
CUSTO_MESMA_VISTA = 0.40     # a mesma vista em planos seguidos (se precisar repetir, que seja longe)
CUSTO_LUGAR = 0.12           # pular de um lugar para outro
CUSTO_LUGAR_ALTO = 0.60      # …com a ordem "por lugar" (vídeo de viagem)


def custo_vizinhos(a: dict, b: dict, peso_lugar: float = CUSTO_LUGAR, vistas: vista.Vistas | None = None) -> float:
    """Custo de pôr a cena `b` logo depois da `a`: inversão brusca do sentido do movimento, mesma manobra,
    mesmo take, mesma escala de plano, mesma vista, outro lugar."""
    ma, mb = a.get("metricas", {}), b.get("metricas", {})
    custo = 0.0
    fa, fb = ma.get("fluxo_x"), mb.get("fluxo_x")
    if fa is not None and fb is not None and fa * fb < 0 and min(abs(fa), abs(fb)) >= 2.0:
        custo += CUSTO_INVERSAO
    za, zb = ma.get("zoom"), mb.get("zoom")
    if za is not None and zb is not None and za * zb < 0 and min(abs(za), abs(zb)) >= 1.0:
        custo += CUSTO_INVERSAO_ZOOM
    if manobra_base(a) and manobra_base(a) == manobra_base(b):
        custo += CUSTO_MESMA_MANOBRA
    if a["arquivo"] == b["arquivo"]:
        custo += CUSTO_MESMO_ARQUIVO
    if _escala(a) and _escala(a) == _escala(b):
        custo += CUSTO_MESMA_ESCALA
    if a.get("_lugar") is not None and b.get("_lugar") is not None and a["_lugar"] != b["_lugar"]:
        custo += peso_lugar
    elif vistas is not None and vistas.iguais(a, b):
        custo += CUSTO_MESMA_VISTA
    return custo


def custo_sequencia(seq: list[dict], adjacente: list[bool] | None = None, peso_lugar: float = CUSTO_LUGAR,
                    vistas: vista.Vistas | None = None) -> float:
    """Custo de continuidade de uma sequência de cenas (`adjacente[k]`: a k e a k+1 são vizinhas no vídeo)."""
    total = 0.0
    for k in range(len(seq) - 1):
        if adjacente is None or adjacente[k]:
            total += custo_vizinhos(seq[k], seq[k + 1], peso_lugar, vistas)
    for k in range(len(seq) - 2):
        if (adjacente is None or (adjacente[k] and adjacente[k + 1])) and manobra_base(seq[k]) \
                and manobra_base(seq[k]) == manobra_base(seq[k + 1]) == manobra_base(seq[k + 2]):
            total += CUSTO_TRES_IGUAIS
    return total


def _intensidade(c: dict) -> float:
    """Quanto a cena "anda": a energia do movimento da triagem v2 (0-1: imagem + telemetria, então voo
    rápido olhando o horizonte conta como rápido); em triagens antigas, o movimento do quadro (%/s) em
    escala log (0,5 / 5 / 50 bem distintos), levado à mesma escala."""
    m = c["metricas"]
    if m.get("energia") is not None:
        return float(m["energia"])
    return float(np.clip(np.log1p(m.get("velocidade_pct_s", 0.0)) / np.log1p(40.0), 0, 1))


def _lenta(c: dict, lento: float) -> bool:
    """Cena candidata ao speed ramp pelo movimento real: a imagem anda pouco, a energia do movimento
    (imagem + telemetria) é baixa e, se há telemetria, o drone também está devagar."""
    m = c["metricas"]
    return m.get("velocidade_pct_s", 0.0) < lento and m.get("velocidade_m_s", 0.0) < 4.0 \
        and m.get("giro_graus_s", 0.0) < 8.0 and (m.get("energia") is None or m["energia"] < 0.35)


def limite_lento(cenas: list[dict]) -> float:
    """Até que movimento (% do quadro por segundo) uma cena é "lenta" NESTE voo: os 30% mais calmos, entre 1 e 5.
    Um limite fixo não serve: no Paraty nenhuma das 44 cenas aprovadas fica abaixo de 1."""
    vs = [float(c["metricas"].get("velocidade_pct_s", 0.0)) for c in cenas]
    return round(float(np.clip(np.percentile(vs, 30), 1.0, 5.0)), 2) if vs else 1.0


def _rank01(x) -> np.ndarray:
    """Posição de cada valor entre 0 (menor) e 1 (maior); empates dividem a posição."""
    from scipy.stats import rankdata
    x = np.asarray(x, np.float64)
    return (rankdata(x) - 1) / max(len(x) - 1, 1) if len(x) else x


def agito_musica(m: ritmo.Musica, a: float | None = None, b: float | None = None) -> float:
    """0 = música calma, 1 = agitada. Pelo andamento (dobrado/cortado ao meio para caber em 70-140 BPM) e,
    com o trecho [a, b] e a análise v2, também pela densidade de ataques e pela energia do trecho — uma
    balada a 120 BPM não é tão agitada quanto um rock a 120 BPM."""
    bpm = m.bpm
    while bpm < 70:
        bpm *= 2
    while bpm > 140:
        bpm /= 2
    pelo_bpm = float(np.clip((bpm - 70) / 70, 0, 1))
    if a is None or b is None:
        return pelo_bpm
    dens = ritmo.densidade_ataques(m, a, b)
    if dens is None:
        return pelo_bpm
    pela_densidade = float(np.clip((dens - 1.5) / 3.0, 0, 1))
    ref = float(np.percentile(m.energia, 90)) if len(m.energia) else 1.0
    pela_energia = float(np.clip((_energia_trecho(m, a, b) / max(ref, 1e-6) - 0.5) / 0.5, 0, 1))
    return round(0.45 * pelo_bpm + 0.35 * pela_densidade + 0.20 * pela_energia, 3)


def _energia_trecho(m: ritmo.Musica, a: float, b: float) -> float:
    sel = (m.t_energia >= a) & (m.t_energia < b)
    return float(m.energia[sel].mean()) if sel.any() else 0.0


BONUS_DROP = 0.35   # quanto a cena de mais impacto "puxa" o plano que entra no drop


def _refinar(custo: np.ndarray, atual: list[int], itens: list[dict], primeiro: dict | None,
             adjacente: list[bool], ultimo: dict | None = None, peso_lugar: float = CUSTO_LUGAR,
             vistas: vista.Vistas | None = None) -> list[int]:
    """Melhora a atribuição trocando pares de planos enquanto o custo total (casamento com a música +
    continuidade entre vizinhos) cair. `atual[k]` = item no slot k; `adjacente[k]` = slot k e k+1 são
    vizinhos no vídeo (com `primeiro`, o slot 0 também é vizinho dele; com `ultimo`, o slot n-1 é vizinho dele
    se `adjacente[n-1]`)."""
    n = len(atual)
    adj = ([True] if primeiro is not None else []) + list(adjacente[:n if ultimo is not None else max(0, n - 1)])

    # o mesmo que custo_sequencia, com o custo de cada par calculado uma vez só (são milhares de trocas)
    cenas = [*itens, *([primeiro] if primeiro is not None else []), *([ultimo] if ultimo is not None else [])]
    antes = [len(itens)] if primeiro is not None else []
    depois = [len(cenas) - 1] if ultimo is not None else []
    par = [[custo_vizinhos(a, b, peso_lugar, vistas) if a is not b else 0.0 for b in cenas] for a in cenas]
    manobra = [manobra_base(c) for c in cenas]
    casa = custo.tolist()

    def total(perm: list[int]) -> float:
        seq = antes + perm + depois
        t = 0.0
        for k in range(len(seq) - 1):
            if adj[k]:
                t += par[seq[k]][seq[k + 1]]
                if k + 2 < len(seq) and adj[k + 1] and manobra[seq[k]] \
                        and manobra[seq[k]] == manobra[seq[k + 1]] == manobra[seq[k + 2]]:
                    t += CUSTO_TRES_IGUAIS
        return sum(casa[k][j] for k, j in enumerate(perm)) + t

    melhor = total(atual)
    for _ in range(25):
        mudou = False
        for i in range(n):
            for j in range(i + 1, n):
                atual[i], atual[j] = atual[j], atual[i]
                t = total(atual)
                if t < melhor - 1e-9:
                    melhor, mudou = t, True
                else:
                    atual[i], atual[j] = atual[j], atual[i]
        if not mudou:
            break
    return atual


def _atribuir(escolhidas: list[dict], slots: list[tuple[float, float]], m: ritmo.Musica, gancho: bool,
              sorteio_gancho: int = 0, rng: np.random.Generator | None = None,
              variacao: float = 0.0, adjacente: list[bool] | None = None,
              drop: float | None = None, fim: dict | None = None, peso_lugar: float = CUSTO_LUGAR,
              vistas: vista.Vistas | None = None) -> list[dict]:
    """Distribui as cenas pelos trechos da música (`slots`, mesma quantidade): com `gancho`, a de maior
    impacto vai para o primeiro; as demais casam intensidade com a música — trechos mais fortes ganham as
    cenas com mais movimento, os calmos as tomadas lentas; entre cenas de intensidade parecida, mantém a
    ordem do voo; evita pôr cena curta num plano longo. O plano que entra no `drop` puxa uma cena de
    impacto. Depois, troca pares para evitar inverter o sentido do movimento entre vizinhos, repetir
    três manobras iguais seguidas, colar dois pedaços do mesmo take ou pular de lugar. `fim`: a cena que
    fecha o vídeo vai para o último trecho."""
    from scipy.optimize import linear_sum_assignment

    primeiro: list[dict] = []
    resto = list(escolhidas)
    slots_r = list(slots)
    adj = list(adjacente) if adjacente is not None else [True] * max(0, len(slots) - 1)
    if gancho and escolhidas:
        abrem = [c for c in escolhidas if c is not fim] or escolhidas
        primeiro = [abrem[_gancho(abrem, sorteio_gancho)]]
        j_gancho = next(j for j, c in enumerate(escolhidas) if c is primeiro[0])
        resto = [c for j, c in enumerate(escolhidas) if j != j_gancho]
        slots_r = slots_r[1:]
        adj = adj[1:]
    ultimo: list[dict] = []
    j_fim = next((j for j, c in enumerate(resto) if c is fim), None) if fim is not None else None
    if j_fim is not None and len(resto) >= 2 and len(slots_r) == len(resto):
        ultimo = [resto.pop(j_fim)]
        slots_r = slots_r[:-1]
    resto.sort(key=_cronologica)
    if len(resto) < 2 or len(slots_r) != len(resto):
        return primeiro + resto + ultimo

    e = _rank01([_energia_trecho(m, a, b) for a, b in slots_r])
    v = _rank01([_intensidade(c) for c in resto])
    cron = np.linspace(0, 1, len(resto))   # posição da cena na ordem do voo
    pos = np.linspace(0, 1, len(slots_r))  # posição do plano no vídeo
    dur = np.array([b - a for a, b in slots_r])
    material = np.array([_tela(c) - 0.1 for c in resto])
    custo = ((e[:, None] - v[None, :]) ** 2
             + 0.08 * np.abs(pos[:, None] - cron[None, :])
             + 5.0 * (material[None, :] < dur[:, None]))
    if drop is not None:
        k_drop = [k for k, (a, _) in enumerate(slots_r) if abs(a - drop) < 0.06]
        if k_drop:
            imp = _rank01([impacto(c) for c in resto])
            custo[k_drop[0], :] -= BONUS_DROP * imp
    if rng is not None and variacao > 0:
        custo = custo + rng.normal(0, 0.04 * variacao, custo.shape)
    linhas, colunas = linear_sum_assignment(custo)
    atual = [int(j) for _, j in sorted(zip(linhas, colunas))]
    abre, fecha = primeiro[0] if primeiro else None, ultimo[0] if ultimo else None
    if peso_lugar >= CUSTO_LUGAR_ALTO:
        atual = _por_lugar(atual, resto, abre, fecha)
    atual = _refinar(custo, atual, resto, abre, adj, fecha, peso_lugar, vistas)
    return primeiro + [resto[j] for j in atual] + ultimo


def _por_lugar(atual: list[int], itens: list[dict], primeiro: dict | None, ultimo: dict | None) -> list[int]:
    """Junta os planos por lugar: começa pelo da abertura, termina no do fechamento; os outros na ordem em que
    apareceriam, em média. Trocar planos aos pares não chegaria aqui sozinho."""
    onde = {j: itens[j].get("_lugar", -1) for j in atual}
    media = {g: float(np.mean([k for k, j in enumerate(atual) if onde[j] == g])) for g in set(onde.values())}
    if ultimo is not None and ultimo.get("_lugar") in media:
        media[ultimo["_lugar"]] = float("inf")
    if primeiro is not None and primeiro.get("_lugar") in media:
        media[primeiro["_lugar"]] = -1.0
    return sorted(atual, key=lambda j: (media[onde[j]], atual.index(j)))


def _casar(escolhidas: list[dict], cortes: list[float], m: ritmo.Musica, sorteio_gancho: int = 0,
           rng: np.random.Generator | None = None, variacao: float = 0.0, fim: dict | None = None,
           peso_lugar: float = CUSTO_LUGAR, vistas: vista.Vistas | None = None) -> list[dict]:
    """Gancho primeiro e o fechamento por último; os demais planos recebem as cenas casando intensidade com a
    música."""
    return _atribuir(escolhidas, list(zip(cortes[:-1], cortes[1:])), m, True, sorteio_gancho, rng, variacao,
                     drop=ritmo.drop_em(m, cortes[0], cortes[-1]), fim=fim, peso_lugar=peso_lugar, vistas=vistas)


def _selecionar(rank: list[dict], k: int, fechar: bool, vistas: vista.Vistas,
                para_fechar: list[dict] | None = None, sorteio: int = 0) -> tuple[list[dict], dict | None]:
    """(as k cenas do vídeo, a que fecha). A do fechamento entra mesmo com nota menor que a das outras (numa versão
    alternativa, é uma das 3 melhores para isso); as demais seguem o ranking, deixando por último as que repetem
    uma vista já escolhida. Faltando, as longas repetem. `para_fechar`: as que cabem no último plano (todas, se
    não vier)."""
    estrelas = [c for c in rank if c.get("estrela")]
    fim = None
    if fechar and k >= 3:
        podem = rank if para_fechar is None else para_fechar
        if len(estrelas) >= k:
            podem = [c for c in podem if c.get("estrela")]
        podem = sorted(podem, key=fechamento, reverse=True)
        fim = podem[min(sorteio, len(podem) - 1)] if podem else None
    ordem = [c for c in ([fim] if fim is not None else []) + estrelas]
    ordem = list({c["id"]: c for c in ordem}.values())
    postas = {c["id"] for c in ordem}
    com_tel = any(vistas.trecho(c) for c in rank)
    repetidas = []
    for c in rank:
        if c["id"] in postas:
            continue
        if com_tel and any(vistas.iguais(c, e) for e in ordem):
            repetidas.append(c)
        else:
            ordem.append(c)
    return _completar(ordem + repetidas, k), fim


def planejar(cenas: list[dict], m: ritmo.Musica, m_ini: float, m_fim: float, dur_min: float, dur_max: float,
             dir_triagem: Path, rng: np.random.Generator | None = None, variacao: float = 0.0,
             usos_anteriores: dict[str, int] | None = None, casar: bool = True,
             penalidade: dict[str, float] | None = None, vistas: vista.Vistas | None = None,
             peso_lugar: float = CUSTO_LUGAR) -> tuple[list[dict], list[float]]:
    """Escolhe as cenas e os cortes juntos: cada plano dura entre dur_min e dur_max, cai na batida
    e não passa do material bom que a sua cena tem. Com `casar`, a música também influencia quais
    cenas entram (música agitada favorece cenas com mais movimento) e em que ordem."""
    # menor plano possível de verdade: n batidas inteiras >= dur_min (a 92 BPM, 1,5 s vira 1,95 s)
    menor = math.ceil(dur_min / m.periodo - 0.05) * m.periodo
    if menor > dur_max + 0.05:
        menor = dur_min
    agito = agito_musica(m, m_ini, m_fim) if casar else None
    vistas = vistas or vista.Vistas(dir_triagem)
    try:
        rank = ranking(cenas, menor, dir_triagem, rng, variacao, usos_anteriores, agito, penalidade, vistas)
    except midia.ErroMidia:
        rank = ranking(cenas, dur_min, dir_triagem, rng, variacao, usos_anteriores, agito, penalidade, vistas)
    sorteio_gancho, sorteio_fim = (int(x) for x in rng.integers(0, 3, 2)) if rng is not None and variacao > 0 \
        else (0, 0)
    semente = int(rng.integers(1 << 30)) if rng is not None and variacao > 0 else None

    def grade(limites):  # mesmo sorteio a cada tentativa, para a iteração convergir
        g = np.random.default_rng(semente) if semente is not None else None
        return ritmo.grade_variavel(m, m_ini, m_fim, dur_min, dur_max, limites, g, variacao)

    def ordenar(cortes):
        escolhidas, fim = _selecionar(rank, len(cortes) - 1, casar, vistas, sorteio=sorteio_fim)
        if casar:
            g = np.random.default_rng(semente + 1) if semente is not None else None
            return _casar(escolhidas, cortes, m, sorteio_gancho, g, variacao, fim, peso_lugar, vistas)
        return _ordenar(escolhidas, sorteio_gancho)

    cortes = grade(None)
    melhor: tuple[float, list[dict], list[float]] | None = None
    for _ in range(10):  # cenas dependem dos cortes (energia de cada plano) e cortes das cenas (material)
        ordem = ordenar(cortes)
        novos = grade([_tela(c) - 0.1 for c in ordem])
        # pode não chegar a um acordo (as cenas alternam a cada rodada): fica a rodada em que tudo coube
        for cs in (cortes, novos):
            if len(cs) - 1 == len(ordem) and (melhor is None or _falta(ordem, cs) < melhor[0] - 1e-6):
                melhor = _falta(ordem, cs), ordem, cs
        if novos == cortes:
            melhor = _falta(ordem, cortes), ordem, cortes
            break
        cortes = novos
    _, ordem, cortes = melhor
    return _encaixar_material(ordem, cortes, rank), cortes


def _falta(ordem: list[dict], cortes: list[float]) -> float:
    """Quanto falta de material (s de tela) no plano mais apertado; 0 = todas as cenas enchem o seu plano."""
    return max([0.0, *(b - a - _tela(c) for c, a, b in zip(ordem, cortes[:-1], cortes[1:]))])


def _encaixar_material(ordem: list[dict], cortes: list[float], rank: list[dict]) -> list[dict]:
    """Cena mais curta que o seu plano: troca de lugar com outra do vídeo, se as duas couberem, ou dá a vez à
    melhor de fora que caiba. Sem isso o render pararia no meio."""
    ordem, durs = list(ordem), [b - a for a, b in zip(cortes[:-1], cortes[1:])]

    def cabe(c: dict, d: float) -> bool:
        return d <= _tela(c) - 0.05
    for k, d in enumerate(durs):
        if d <= _tela(ordem[k]):
            continue
        # de preferência sem mexer na abertura nem no fechamento
        pares = [j for j in range(len(ordem)) if j != k and cabe(ordem[j], d) and cabe(ordem[k], durs[j])]
        j = min(pares, key=lambda j: (j in (0, len(ordem) - 1), abs(j - k)), default=None)
        if j is not None:
            ordem[k], ordem[j] = ordem[j], ordem[k]
            continue
        usadas = {c["id"] for c in ordem}
        outra = next((c for c in rank if c["id"] not in usadas and cabe(c, d)), None)
        if outra is not None:
            ordem[k] = outra
    return ordem


def posicionar(ordem: list[dict], duracoes: list[float], rampa: float, lento: float,
               rng: np.random.Generator | None = None, papeis: list[str] | None = None
               ) -> list[tuple[dict, float, float]]:
    """(cena, início no arquivo, pico da rampa) para cada plano."""
    usados: dict[str, list[float]] = {}
    saida = []
    for k, (c, d) in enumerate(zip(ordem, duracoes)):
        pico = _pico(c, d, rampa, lento)
        L = d * _fator(c) * _fator_rampa(pico)
        ja = usados.setdefault(c["id"], [])
        ini = _melhor_inicio(c, L, ja, rng, papeis[k] if papeis else "")
        ja.append(ini)
        saida.append((c, round(ini, 3), pico))
    return saida


def _pico(c: dict, d: float, rampa: float, lento: float) -> float:
    """Pico da rampa de velocidade deste plano: só em cena lenta, em velocidade normal (câmera lenta não
    acelera) e com material para a rampa. Hiperlapse não: o tempo dele já está acelerado."""
    if manobra_base(c) == "hiperlapse":
        return 1.0
    if rampa > 1 and _fator(c) >= 1.0 and _lenta(c, lento) and c["duracao"] >= d * _fator_rampa(rampa) + 0.1:
        return rampa
    return 1.0


# onde fica o melhor pedaço de cada manobra (além da qualidade pela curva): a revelação termina no fim do
# movimento do gimbal (o que é revelado aparece no fim), a órbita pega o meio, o avanço a parte constante
PREFERENCIA_PEDACO = {"revelação": ("fim", 0.06), "subida": ("fim", 0.05), "recuo": ("fim", 0.04),
                      "inclina": ("fim", 0.03), "órbita": ("meio", 0.04), "giro": ("meio", 0.03),
                      "lateral": ("meio", 0.02), "avanço": ("meio", 0.02), "descida": ("meio", 0.02)}


def _preferencia(c: dict, inicios: np.ndarray, papel: str) -> np.ndarray:
    """Bônus por posição do pedaço dentro da cena (0 = começo da cena, 1 = colado no fim). O gancho começa
    no início da manobra: os primeiros segundos do vídeo já mostram o movimento acontecendo."""
    if len(inicios) < 2:
        return np.zeros(len(inicios))
    pos = (inicios - inicios[0]) / max(inicios[-1] - inicios[0], 1e-6)
    if papel == "gancho":
        return 0.06 * (1 - pos)
    onde, peso = PREFERENCIA_PEDACO.get(manobra_base(c), ("", 0.0))
    if onde == "fim":
        return peso * pos
    if onde == "meio":
        return peso * (1 - np.abs(2 * pos - 1))
    return np.zeros(len(inicios))


def _melhor_inicio(c: dict, L: float, ja: list[float], rng: np.random.Generator | None, papel: str = "",
                   evitar: Callable[[float], bool] | None = None) -> float:
    """Início do pedaço de L s (do original) dentro da cena: o de maior qualidade média pela curva da
    triagem (estável, movimento constante, nítido), com a preferência da manobra (revelação no fim, órbita
    no meio; gancho no começo), evitando repetir um pedaço já usado. Numa versão alternativa, sorteia
    entre os pedaços quase tão bons quanto o melhor."""
    a, b = c["inicio"], max(c["inicio"], c["fim"] - L)
    inicios = np.arange(a, b + 1e-6, 0.1) if b > a else np.array([a])
    curva = np.asarray(c.get("curva") or [], np.float64)
    passo = 0.25
    if len(curva):
        t0 = float(c.get("curva_t0", c["inicio"]))
        acum = np.concatenate([[0.0], np.cumsum(curva)])

        def qualidade(s0: float) -> float:
            i = int(np.clip(np.floor((s0 - t0) / passo), 0, len(curva) - 1))
            j = int(np.clip(np.ceil((s0 + L - t0) / passo), i + 1, len(curva)))
            return float((acum[j] - acum[i]) / (j - i))
        nota = np.array([qualidade(x) for x in inicios])
    else:  # triagem antiga, sem curva: prefere o meio da cena
        meio = (a + b) / 2
        nota = 1 - np.abs(inicios - meio) / max(b - a, 1e-6) * 0.2
    nota = nota + _preferencia(c, inicios, papel)
    if ja:  # pedaço já usado: penaliza a sobreposição
        sobrep = np.array([max(max(0.0, min(x, u) + L - max(x, u)) / L for u in ja) for x in inicios])
        nota = nota - 1.0 * sobrep
    if evitar is not None:  # pedaço com a mesma vista de outro plano: só se não houver outro
        nota = nota - 1.5 * np.array([evitar(float(x)) for x in inicios])
    if rng is not None:
        bons = np.flatnonzero(nota >= nota.max() - 0.03)
        return float(inicios[int(rng.choice(bons))])
    return float(inicios[int(np.argmax(nota))])


# --------------------------------------------------------------------------- plano (documento editável)

@dataclass
class Pedaco:
    """Um plano ainda em escolha: a cena, onde começa no arquivo, o pico da rampa e a duração na tela."""
    cena: dict
    inicio: float
    pico: float
    tela: float

    @property
    def fonte(self) -> float:
        return self.tela * _fator(self.cena) * _fator_rampa(self.pico)


def pares_de_vista(pedacos: list[Pedaco | None], vistas: vista.Vistas) -> list[tuple[int, int]]:
    """Índices (i < j) dos planos que mostram a mesma vista, olhando só o pedaço usado de cada cena."""
    return [(i, j) for j in range(len(pedacos)) for i in range(j) if pedacos[i] and pedacos[j]
            and vistas.pedacos_iguais(pedacos[i].cena, pedacos[i].inicio, pedacos[i].fonte,
                                      pedacos[j].cena, pedacos[j].inicio, pedacos[j].fonte)]


def _evitador(c: dict, L: float, outros: list[Pedaco], vistas: vista.Vistas | None) -> Callable[[float], bool] | None:
    """Teste "começando aqui, o pedaço repete a vista de outro plano?", ou None sem telemetria da cena."""
    if vistas is None or vistas.trecho(c) is None:
        return None
    perto = [o for o in outros if vistas.trecho(o.cena) is not None]
    return (lambda x: any(vistas.pedacos_iguais(c, x, L, o.cena, o.inicio, o.fonte) for o in perto)) if perto else None


def separar_vistas(pedacos: list[Pedaco], papeis: list[str], reserva: list[dict], rampa: float, lento: float,
                   vistas: vista.Vistas, rng: np.random.Generator | None = None) -> None:
    """Segunda checagem, no pedaço usado de cada cena: onde dois planos mostram a mesma vista, procura outro
    pedaço da mesma cena; não havendo, outra cena da `reserva` (em ordem de preferência) que caiba no plano.
    O que não tem saída fica como está e a conferência avisa."""
    tentados: set[int] = set()
    while True:
        # mexe de preferência no plano sem papel (o gancho e o final foram escolhidos a dedo)
        alvo = next((k for i, j in pares_de_vista(pedacos, vistas) for k in sorted((j, i), key=lambda k: bool(papeis[k]))
                     if k not in tentados), None)
        if alvo is None:
            return
        tentados.add(alvo)
        p = pedacos[alvo]
        outros = [q for k, q in enumerate(pedacos) if k != alvo]
        usadas = {q.cena["id"] for q in outros}
        trocaveis = [] if p.cena.get("estrela") or papeis[alvo] else [c for c in reserva if c["id"] not in usadas]
        for c in [p.cena, *(c for c in trocaveis if c is not p.cena)]:
            novo = Pedaco(c, 0.0, _pico(c, p.tela, rampa, lento), p.tela)
            evitar = _evitador(c, novo.fonte, outros, vistas)
            if evitar is None or c["duracao"] < novo.fonte + 0.05:
                continue
            ja = [q.inicio for q in outros if q.cena["id"] == c["id"]]
            novo.inicio = round(_melhor_inicio(c, novo.fonte, ja, rng, papeis[alvo], evitar), 3)
            if not evitar(novo.inicio):
                pedacos[alvo] = novo
                break


def indice_batida(m: ritmo.Musica, t: float) -> int:
    return int(np.argmin(np.abs(m.batidas - t)))


def _velocidade(pico: float, fator: float = 1.0) -> str:
    if fator < 0.999:
        return f"câmera lenta {fator:.2g}x"
    return "1x" if pico <= 1 else f"rampa 1x→{pico:g}x→1x"


def _dir_formato(pasta: Path, fmt: Formato, recorte: str | None = None) -> Path:
    """Versões geradas do formato (montagem.json): as do voo em _edicao/<formato>, as de um recorte na dele."""
    return projeto.dir_edicao(pasta, recorte or None) / fmt.nome


def _dir_obra(pasta: Path, dir_versao: Path) -> Path:
    """O par na _saida de uma pasta da _edicao: folha da versão e planos soltos, que se refazem."""
    return projeto.dir_saida(pasta) / dir_versao.relative_to(projeto.dir_edicao(pasta))


def apagar_versao(pasta: Path, dir_versao: Path) -> None:
    for d in (_dir_obra(pasta, dir_versao), dir_versao):
        shutil.rmtree(d, ignore_errors=True)


def _anteriores(dir_fmt: Path) -> dict[Path, dict]:
    """montagem.json dos vídeos já gerados deste voo neste formato (qualquer música)."""
    out: dict[Path, dict] = {}
    for arq in dir_fmt.glob("*/montagem.json") if dir_fmt.is_dir() else []:
        if arq.parent.name.endswith(SUFIXO_TMP):
            continue  # render em andamento ou interrompido
        try:
            out[arq.parent] = json.loads(arq.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    return out


def _nomes(pasta: Path, fmt: Formato, musica: Path, n_versao: int,
           recorte: str | None = None) -> tuple[str, Path, str]:
    """(slug da música, pasta da versão na _edicao, nome base do vídeo final). O vídeo de um recorte leva
    o nome dele: <voo>_<recorte>_<musica>_<formato>."""
    slug = cor.slug(musica.stem)[:40] or "musica"
    sufixo = "" if n_versao == 1 else f"_v{n_versao}"
    voo = cor.slug(pasta.name) + (f"_{recorte}" if recorte else "")
    return slug, _dir_formato(pasta, fmt, recorte) / f"{slug}{sufixo}", f"{voo}_{slug}_{fmt.nome}{sufixo}"


def proxima_versao(pasta: Path, fmt: Formato, musica: Path, rascunho: dict | None = None,
                   recorte: str | None = None) -> int:
    """Número da próxima versão do voo (ou do recorte) neste formato: a numeração é do voo, não da música,
    então "outra versão" sempre varia (o rascunho do storyboard também conta, mesmo ainda sem vídeo)."""
    anteriores = _anteriores(_dir_formato(pasta, fmt, recorte))
    usados = [int(j.get("versao_montagem", 1)) for j in anteriores.values()]
    if rascunho and rascunho.get("formato") == fmt.nome:
        usados.append(int(rascunho.get("versao_montagem", 1)))
    n = max(usados, default=0) + 1
    dir_final = midia.PASTA_FINAIS
    while True:
        _, dir_trab, base = _nomes(pasta, fmt, musica, n, recorte)
        if not (dir_final / f"{base}.mp4").exists() and not dir_trab.exists():
            return n
        n += 1


def serve(fmt: Formato, c: dict) -> bool:
    """A cena entra num vídeo deste formato? No 16:9, as horizontais e as verticais que entram giradas, inteiras (câmera
    reta para baixo, ou escolha sua na tela de Enquadrar: girar.py; a escolha vem de `marcar_giros`)."""
    return not fmt.so_horizontais or c["orientacao"] == "horizontal" or girar.vira(c)


def _cenas_formato(doc_triagem: dict, fmt: Formato, ids: set[str] | None = None) -> list[dict]:
    """Cenas que a montagem pode usar: as selecionadas na triagem; num recorte (`ids`), as do recorte,
    selecionadas ou não. ⛔ fica sempre de fora."""
    return [c for c in doc_triagem["cenas"]
            if (c["id"] in ids if ids is not None else c["selecionada"]) and not c.get("nunca") and serve(fmt, c)]


def montagens_do_voo(pasta: Path) -> dict[Path, dict]:
    """montagem.json de todos os vídeos já gerados do voo (todos os formatos, recortes incluídos)."""
    out: dict[Path, dict] = {}
    base = recortes.dir_recortes(pasta)
    nomes: list[str | None] = [None]
    if base.is_dir():
        nomes += sorted(d.name for d in base.iterdir() if d.is_dir() and projeto.SLUG_RECORTE.fullmatch(d.name))
    for rec in nomes:
        for fmt in FORMATOS.values():
            out.update(_anteriores(_dir_formato(pasta, fmt, rec)))
    return out


PENALIDADE_POSTADA = 0.8  # por vez que a cena apareceu num vídeo marcado como postado (de leve: ainda pode entrar)


def penalidade_postadas(cenas: list[dict], pasta: Path, excluir: Path | None = None,
                        recorte: str | None = None) -> dict[str, float]:
    """Pontos a tirar das cenas já usadas em vídeos postados deste voo (qualquer formato e música): um vídeo
    novo do mesmo voo puxa outras cenas, sem proibir as boas. Num recorte só contam os vídeos dele: o vídeo
    do motoqueiro não deve fugir das cenas dele só porque apareceram no vídeo geral."""
    postadas = [j for d, j in montagens_do_voo(pasta).items() if j.get("postado") and d != excluir
                and (recorte is None or j.get("recorte") == recorte)]
    return {k: PENALIDADE_POSTADA * n for k, n in usos_anteriores(cenas, postadas).items()}


def trecho_para(m: ritmo.Musica, fmt: Formato, duracao: float, inicio: float | None = None) -> ritmo.Trecho:
    """O trecho da música que a montagem usa para este formato e duração (a interface mostra o mesmo)."""
    dur_alvo = min(fmt.dur_max, max(fmt.dur_min, duracao))
    if dur_alvo > m.duracao - 1:
        dur_alvo = m.duracao - 1
    return ritmo.trecho(m, dur_alvo, min(fmt.dur_min, dur_alvo), min(fmt.dur_max, m.duracao), inicio=inicio)


def _papeis(cortes: list[float], m: ritmo.Musica, fechar: bool = True) -> list[str]:
    """Papel de cada plano: o 1º é o gancho; o que começa no drop da música é o "drop"; o último é o "final"
    (a partir de 3 planos; sem `fechar`, na ordem do voo, não há cena escolhida para fechar)."""
    drop = ritmo.drop_em(m, cortes[0], cortes[-1])
    n = len(cortes) - 1
    return ["gancho" if k == 0 else "final" if fechar and n >= 3 and k == n - 1
            else "drop" if drop is not None and abs(a - drop) < 0.06 else "" for k, a in enumerate(cortes[:-1])]


ORDENS = ("musica", "voo", "lugar")


SO_16X9 = " horizontal (ou vertical com a câmera reta para baixo, que entra girada)"


def montar_plano(pasta: Path, formato: str, musica: Path, duracao: float, inicio_musica: float | None = None,
                 rampa: float = 1.0, lento: float | None = None, plano_min: float | None = None,
                 plano_max: float | None = None, modo: str = "fixo", versao: int | str = 1,
                 ordem_takes: str = "musica", normalizar: bool = True, rascunho: dict | None = None,
                 fps: str = "30", conform: bool = False, camera_lenta: bool = True,
                 recorte: str | None = None, repetir: bool = False, zoom_lento: bool = True, trios: int = 0) -> dict:
    """Planeja a montagem (sem renderizar nada) e devolve o plano. `rampa`: pico do speed ramp (1 = sem), só nas
    cenas lentas; `lento`: até que movimento (%/s) a cena conta como lenta (None = pelo voo). `recorte`: só as cenas desse recorte
    (selecionadas na triagem ou não; ver recortes.py). `versao`: 1 = a montagem padrão
    (sempre a mesma para as mesmas opções e os mesmos vídeos postados); 2, 3… = alternativas sorteadas que
    evitam as cenas das outras versões; "nova" = próximo número livre (contando o `rascunho` atual).
    `fps`: "30", "25" ou "24" na saída; `conform`: cada quadro do original vira um quadro na tela (30 → 24 =
    0,8x); `camera_lenta`: takes de 50 fps ou mais entram em câmera lenta. `ordem_takes`: "musica", "voo" ou
    "lugar" (casa com a música, juntando os planos de cada lugar). Faltando cenas para a duração pedida, o vídeo
    sai mais curto, na maior duração em que nenhuma cena volta; com `repetir`, mantém a duração. `zoom_lento`: as
    cenas quase paradas ganham uma aproximação leve ao longo do plano. `trios`: em quantas cenas do vídeo vertical entram 3
    takes juntos, um em cada terço da tela (faixas.py; os horizontais antes), se houver takes para isso."""
    fmt = FORMATOS[formato]
    trios = min(max(0, int(trios)), faixas.MAX_POR_VIDEO) if faixas.aceita(fmt) else 0
    p_min = plano_min if plano_min is not None else fmt.plano_min
    p_max = plano_max if plano_max is not None else fmt.plano_max
    if p_min <= 0 or p_max <= 0:
        raise midia.ErroMidia("a duração dos planos precisa ser positiva")
    p_min, p_max = min(p_min, p_max), max(p_min, p_max)
    pasta = pasta.resolve()
    if not musica.is_file():
        raise midia.ErroMidia(f"música não encontrada: {musica}")
    if ordem_takes not in ORDENS:
        raise midia.ErroMidia(f"ordem dos takes: {', '.join(ORDENS)}")
    if str(fps) not in FPS_SAIDA:
        raise midia.ErroMidia(f"fps de saída: {', '.join(FPS_SAIDA)}")
    num, den = FPS_SAIDA[str(fps)]
    fps_v = num / den
    doc = carregar_triagem(pasta)
    aplicar_fatores(doc, fps_v, conform, camera_lenta)
    marcar_giros(pasta, doc["cenas"])      # antes de escolher as cenas: no 16:9 a vertical que gira também entra
    rec = recortes.carregar(pasta, recorte) if recorte else None
    ids = {c["id"] for c in recortes.cenas_do_recorte(rec, doc["cenas"])} if rec else None
    cenas = _cenas_formato(doc, fmt, ids)
    if not cenas:
        if rec:
            raise midia.ErroMidia(f"o recorte '{rec.get('nome', recorte)}' não tem nenhuma cena"
                                  + (SO_16X9 if fmt.so_horizontais else "") + " que possa entrar (sem ⛔)")
        raise midia.ErroMidia("nenhuma cena selecionada" + (SO_16X9 if fmt.so_horizontais else "")
                              + " no triagem.json")

    lento_auto = lento is None
    if lento is None:
        lento = limite_lento(cenas)
    m = ritmo.analisar(musica)
    if versao == "nova":
        n_versao = proxima_versao(pasta, fmt, musica, rascunho, recorte)
    else:
        n_versao = int(versao)
        if n_versao < 1:
            raise midia.ErroMidia("a versão começa em 1")
    slug, dir_trab, _ = _nomes(pasta, fmt, musica, n_versao, recorte)

    usos: dict[str, int] = {}
    if n_versao > 1:
        # cenas já usadas nos outros vídeos deste voo (pelo trecho do arquivo, não pelo ID: vale mesmo
        # se a triagem rodou de novo depois)
        anteriores = _anteriores(_dir_formato(pasta, fmt, recorte))
        usos = usos_anteriores(doc["cenas"], [j for d, j in anteriores.items() if d != dir_trab])
    penal = penalidade_postadas(doc["cenas"], pasta, dir_trab, recorte)

    dir_triagem = pasta / midia.PASTA_SAIDA / "triagem"
    vistas = vista.Vistas(dir_triagem)
    n_lugares = vista.marcar_lugares(doc["cenas"], vistas)
    casar = ordem_takes != "voo"
    peso_lugar = peso_do_lugar(ordem_takes)

    def tentar(alvo: float) -> dict:
        """O vídeo inteiro para uma duração: o mesmo sorteio a cada tentativa."""
        rng = np.random.default_rng([n_versao, zlib.crc32(slug.encode())]) if n_versao > 1 else None
        tr = trecho_para(m, fmt, alvo, inicio_musica)
        ordem, cortes = planejar(cenas, m, tr.inicio, tr.fim, p_min, p_max, dir_triagem, rng,
                                 1.0 if n_versao > 1 else 0.0, usos, casar, penal, vistas, peso_lugar)
        pos = [round((c - tr.inicio) * fps_v) for c in cortes]  # arredonda posições, não durações: sem desvio
        duracoes = [(b - a) / fps_v for a, b in zip(pos[:-1], pos[1:])]
        papeis = _papeis(cortes, m, casar)
        pedacos = [Pedaco(c, ini, pico, d) for (c, ini, pico), d in
                   zip(posicionar(ordem, duracoes, rampa, lento, rng, papeis), duracoes)]
        ids = [c["id"] for c in ordem]
        if len(set(ids)) == len(ids):  # repetindo cena, a conferência já aponta: não há o que separar
            separar_vistas(pedacos, papeis, sorted(cenas, key=lambda c: -c.get("_nota_ef", 0.0)), rampa, lento,
                           vistas, rng)
            repete = "vista" if pares_de_vista(pedacos, vistas) else ""
        else:
            repete = "cena"
        return {"tr": tr, "cortes": cortes, "pos": pos, "papeis": papeis, "pedacos": pedacos, "repete": repete}

    escolha = tentar(duracao)
    encurtado, sem_repetir = False, None
    if escolha["repete"]:
        # a maior duração sem cena repetida (é a que vale, salvo pedido) e a maior sem nem vista repetida
        # cada cena enche no máximo um plano: acima do que todas juntas enchem, nem adianta tentar
        cabe = sum(min(_tela(c), p_max + m.periodo) for c in cenas) if escolha["repete"] == "cena" else duracao
        alvo = min(duracao, fmt.dur_max, max(cabe + 2, fmt.dur_min + 1)) - 1
        vistos = {(escolha["tr"].inicio, escolha["tr"].fim)}
        while alvo >= fmt.dur_min:
            t = trecho_para(m, fmt, alvo, inicio_musica)
            alvo -= 1
            if (t.inicio, t.fim) in vistos or t.fim - t.inicio > duracao:
                continue
            vistos.add((t.inicio, t.fim))
            outra = tentar(alvo + 1)
            if outra["repete"] != "cena" and escolha["repete"] == "cena" and not repetir:
                escolha, encurtado = outra, True
                if outra["repete"]:
                    break  # já é o vídeo mais longo sem repetir cena; a conferência avisa da vista
            if not outra["repete"]:
                sem_repetir = round(outra["tr"].fim - outra["tr"].inicio, 1)
                break
    tr, cortes, pos, papeis = (escolha[k] for k in ("tr", "cortes", "pos", "papeis"))
    m_ini, m_fim = tr.inicio, tr.fim
    idx = [indice_batida(m, c) for c in cortes]
    gamas = gamas_normalizacao(doc["cenas"]) if normalizar else {}
    wbs = balanco_branco(doc["cenas"], dir_triagem / "cache") if normalizar else {}
    planos = []
    for k, (pc, pa, pb, mc, ka, kb) in enumerate(
            zip(escolha["pedacos"], pos[:-1], pos[1:], cortes, idx[:-1], idx[1:]), 1):
        c, pico, d, f = pc.cena, pc.pico, pc.tela, _fator(pc.cena)
        planos.append(Plano(
            n=k, cena=c["id"], arquivo=c["arquivo"], orientacao=c["orientacao"], nota=c["nota"],
            inicio_fonte=pc.inicio, dur_fonte=round(pc.fonte, 3), dur_saida=round(d, 3), quadros=pb - pa,
            inicio_saida=round(pa / fps_v, 3), musica_inicio=round(mc, 3), velocidade=_velocidade(pico, f),
            rampa=pico, gama=round(gamas.get(c["id"], 1.0), 4), batidas=max(1, kb - ka), fator=f,
            papel=papeis[k - 1], wb=wbs.get(c["id"]), zoom=movimento.zoom(c, d, pico, None, zoom_lento)))
    _herdar_legendas(rascunho, planos)
    plano = {
        "versao": projeto.SCHEMA_MONTAGEM, "formato": fmt.nome, "pasta": str(pasta), "musica": str(musica),
        "bpm": round(m.bpm, 2), "musica_inicio": round(m_ini, 3), "musica_fim": round(m_fim, 3),
        "duracao": round(m_fim - m_ini, 3), "plano_min": p_min, "plano_max": p_max,
        "versao_montagem": n_versao, "ordem_takes": ordem_takes, "fps": f"{num}/{den}",
        "normalizar": normalizar,
        "opcoes": {"rampa": rampa, "lento": lento, "lento_auto": lento_auto, "modo": modo, "normalizar": normalizar, "fps": str(fps),
                   "conform": bool(conform), "camera_lenta": bool(camera_lenta), "repetir": bool(repetir),
                   "zoom_lento": bool(zoom_lento), **({"trios": trios} if trios else {})},
        "usos_evitados": len(usos), "postadas_evitadas": len(penal),
        "agito": agito_musica(m, m_ini, m_fim) if casar else None,
        "trecho": {"final": tr.final, "descricao": tr.descrever(), "drop": ritmo.drop_em(m, m_ini, m_fim)},
        "fade_audio": round(ritmo.fade_audio(tr.final, m_fim - m_ini), 3),
        "pedido": {"duracao": duracao, "inicio_musica": inicio_musica},
        "encurtado": encurtado, "sem_repetir_s": sem_repetir, "lugares": n_lugares,
        "recorte": recorte, "recorte_nome": rec.get("nome", recorte) if rec else None,
        "material_s": round(sum(_tela(c) for c in cenas), 1), "cenas_disponiveis": len(cenas),
        "editado": False, "planejado_em": datetime.now().isoformat(timespec="seconds"),
        "planos": [asdict(p) for p in planos],
    }
    if trios:
        rng = np.random.default_rng([n_versao, zlib.crc32(slug.encode()), 3]) if n_versao > 1 else None
        por_trios(Contexto(pasta, fmt, doc, cenas, m, ids, vistas), plano, trios, rng, _descontos(usos, penal))
        plano["editado"] = False
    return plano


def peso_do_lugar(ordem_takes: str | None) -> float:
    return CUSTO_LUGAR_ALTO if ordem_takes == "lugar" else CUSTO_LUGAR


def resumo_plano(doc: dict) -> str:
    durs = [p["dur_saida"] for p in doc["planos"]]
    tr = sum(1 for p in doc["planos"] if p.get("travado"))
    lentas = sum(1 for p in doc["planos"] if float(p.get("fator", 1.0)) < 0.999)
    rampas = sum(1 for p in doc["planos"] if float(p.get("rampa", 1.0)) > 1)
    juntos, ilusoes_ = sum(1 for p in doc["planos"] if faixas.trio(p)), sum(1 for p in doc["planos"] if p.get("ilusao"))
    pediu_rampa = float((doc.get("opcoes") or {}).get("rampa", 1.0)) > 1
    num, den = fps_de(doc)
    trecho = (doc.get("trecho") or {}).get("descricao")
    return ((f"  recorte {doc.get('recorte_nome') or doc['recorte']} ({doc.get('cenas_disponiveis', '?')} cenas, "
             f"{doc.get('material_s', 0):.0f} s de material)\n" if doc.get("recorte") else "")
            + f"  {doc['bpm']:.1f} BPM · trecho {doc['musica_inicio']:.2f}–{doc['musica_fim']:.2f}s "
            f"({doc['duracao']:.1f}s{'; ' + trecho if trecho else ''}) · {len(durs)} planos de {min(durs):.2f} a "
            f"{max(durs):.2f}s (pedido {doc['plano_min']:g}–{doc['plano_max']:g}s) · versão {doc['versao_montagem']}"
            + (f" (evitando {doc['usos_evitados']} cenas já usadas)" if doc.get("usos_evitados") else "")
            + (f" · {doc['postadas_evitadas']} cenas de vídeos postados pesam menos" if doc.get("postadas_evitadas")
               else "")
            + (f" · cenas casadas com a música (agito {doc['agito']:.2f})" if doc.get("agito") is not None
               else " · ordem do voo")
            + (" · planos juntos por lugar" if doc.get("ordem_takes") == "lugar" else "")
            + (f" · mais curto que os {doc['pedido']['duracao']:g} s pedidos: faltam cenas para não repetir"
               if doc.get("encurtado") else "")
            + (f" · {num / den:.3f} fps" if (num, den) != (FPS_NUM, FPS_DEN) else "")
            + (f" · {lentas} em câmera lenta" if lentas else "")
            + (f" · 3 takes juntos em {juntos} {'plano' if juntos == 1 else 'planos'}" if juntos else "")
            + (f" · ilusão em {ilusoes_} {'plano' if ilusoes_ == 1 else 'planos'}" if ilusoes_ else "")
            + (f" · speed ramp em {rampas} {'plano' if rampas == 1 else 'planos'}" if rampas else
               " · speed ramp: nenhuma cena lenta o bastante para ele" if pediu_rampa else "")
            + (f" · {tr} planos travados" if tr else "") + (" · editado à mão" if doc.get("editado") else ""))


# --------------------------------------------------------------------------- edição do plano

@dataclass
class Contexto:
    """O que as edições do plano precisam: a triagem atual, as cenas do formato e a música (em cache)."""
    pasta: Path
    fmt: Formato
    triagem: dict
    cenas: list[dict]
    m: ritmo.Musica
    ids: set[str] | None = None   # cenas do recorte do plano (None = storyboard geral do voo)
    vistas: vista.Vistas | None = None   # comparação de vistas entre as cenas

    def escolhida(self, c: dict) -> bool:
        """Está entre as cenas "da casa": no recorte, ou (storyboard geral) selecionada na triagem."""
        return c["id"] in self.ids if self.ids is not None else bool(c["selecionada"])

    @property
    def por_id(self) -> dict[str, dict]:
        return {c["id"]: c for c in self.triagem["cenas"]}


def contexto(pasta: Path, doc: dict) -> Contexto:
    pasta = Path(pasta).resolve()
    fmt = FORMATOS[doc["formato"]]
    tri = carregar_triagem(pasta)
    musica = Path(doc["musica"])
    if not musica.is_file():
        raise midia.ErroMidia(f"música do plano não encontrada: {musica}")
    num, den = fps_de(doc)
    op = doc.get("opcoes", {})
    # planos de antes da Fase D não tinham câmera lenta: continuam sem
    aplicar_fatores(tri, num / den, bool(op.get("conform", False)), bool(op.get("camera_lenta", False)))
    ids = recortes.ids_do_recorte(pasta, doc["recorte"], tri["cenas"]) if doc.get("recorte") else None
    vistas = vista.Vistas(pasta / midia.PASTA_SAIDA / "triagem")
    vista.marcar_lugares(tri["cenas"], vistas)
    marcar_giros(pasta, tri["cenas"])
    return Contexto(pasta, fmt, tri, _cenas_formato(tri, fmt, ids), ritmo.analisar(musica), ids, vistas)


def marcar_giros(pasta: Path, cenas: list[dict]) -> None:
    """A escolha de girar de cada cena, feita na tela de Enquadrar (girar.py), para quem escolhe as cenas das faixas."""
    try:
        planos = vertical.carregar_planos(projeto.arq_enquadramento(pasta))
    except midia.ErroMidia:      # o render avisa do JSON quebrado; escolher as cenas não precisa parar
        planos = {}
    girar.marcar(cenas, planos)


def _cena_atual(ctx: Contexto, p: dict) -> dict | None:
    c = ctx.por_id.get(p["cena"])
    if c is not None and c["arquivo"] == p["arquivo"]:
        return c
    return cena_do_plano(ctx.triagem["cenas"], p)


def _material(c: dict) -> float:
    """Segundos de tela que a cena rende (material bom do original ÷ fator da câmera lenta)."""
    return (float(c["fim"]) - float(c["inicio"])) / _fator(c)


def _pedacos(ctx: Contexto, doc: dict, fora: dict | None = None) -> list[tuple[int, Pedaco]]:
    """(número do plano, pedaço usado) dos planos com cena conhecida, sem o plano `fora`."""
    out = []
    for p in doc["planos"]:
        for q in faixas.partes(p):
            c = _cena_atual(ctx, q) if q is not fora and q["cena"] else None
            if c is not None:
                out.append((p["n"], Pedaco(c, float(q["inicio_fonte"]), float(q.get("rampa", 1.0)),
                                           faixas.na_tela({**q, "dur_saida": p["dur_saida"]}))))
    return out


def _dentro(c: dict, ini: float, L: float) -> float:
    """O início mais perto de `ini` em que um pedaço de L s cabe na cena."""
    return max(float(c["inicio"]), min(ini, float(c["fim"]) - L))


def _encaixar(ctx: Contexto, doc: dict, p: dict, c: dict | None, refazer_inicio: bool) -> None:
    """Acerta o trecho do arquivo de um plano depois de mudar a duração ou a cena: mantém o início se o
    pedaço ainda cabe na cena; senão (ou com `refazer_inicio`) escolhe o melhor pedaço pela curva. O início
    escolhido à mão (`deslizar`) só recua ou avança o que for preciso para caber. `p` pode ser também um dos takes de uma
    cena com 3 (faixas.py): ali não entram speed ramp nem zoom lento, que já são três movimentos na tela."""
    d = faixas.na_tela(p)
    junto = faixas.em_faixa(p)
    if c is None:  # cena sumiu da triagem: mantém o trecho, só não deixa passar do fim do arquivo
        p["dur_fonte"] = round(d * float(p.get("fator", 1.0)) * _fator_rampa(p.get("rampa", 1.0)), 3)
        dur_arq = projeto.duracao_arquivo(ctx.triagem, p["arquivo"])
        if dur_arq:
            p["inicio_fonte"] = round(max(0.0, min(p["inicio_fonte"], dur_arq - p["dur_fonte"] - 0.05)), 3)
        return  # o zoom fica como estava
    op = doc.get("opcoes", {})
    f = _fator(c)
    pico = float(p.get("rampa", 1.0))
    if refazer_inicio and not junto:
        pico = _pico(c, d, float(op.get("rampa", 1.0)), float(op.get("lento", 1.0)))
    elif pico > 1 and (junto or f < 1.0 or c["fim"] - c["inicio"] < d * _fator_rampa(pico) + 0.1):
        pico = 1.0  # não cabe mais a rampa (ou a cena agora é câmera lenta)
    L = d * f * _fator_rampa(pico)
    ini = float(p["inicio_fonte"])
    cabe = c["inicio"] - 0.05 <= ini and ini + L <= c["fim"] + 0.1
    if p.get("trecho_manual") and not refazer_inicio:
        ini = _dentro(c, ini, L)
    elif refazer_inicio or not cabe:
        ja = [float(q["inicio_fonte"]) for q in faixas.todas(doc["planos"]) if q is not p and q["cena"] == c["id"]]
        evitar = _evitador(c, L, [o for _, o in _pedacos(ctx, doc, p)], ctx.vistas) if refazer_inicio else None
        ini = _melhor_inicio(c, L, ja, None, p.get("papel", ""), evitar)
    if refazer_inicio:
        p.pop("trecho_manual", None)
        p.pop("zoom_modo", None)
        p.pop("giro", None)
    dur_arq = projeto.duracao_arquivo(ctx.triagem, c["arquivo"])
    if dur_arq:
        ini = max(0.0, min(ini, dur_arq - L - 0.05))
    p.update(cena=c["id"], arquivo=c["arquivo"], orientacao=c["orientacao"], nota=c["nota"],
             inicio_fonte=round(ini, 3), dur_fonte=round(L, 3), rampa=pico, velocidade=_velocidade(pico, f),
             fator=f)
    if p.get("zoom_modo") != "dividido":   # os dois pedaços de um plano dividido continuam o mesmo zoom
        p["zoom"] = None if junto else movimento.zoom(c, d, pico, p.get("zoom_modo"), bool(op.get("zoom_lento")))


def recalcular(ctx: Contexto, doc: dict) -> dict:
    """Refaz a linha do tempo a partir das batidas de cada plano (cortes sempre na batida, posições
    arredondadas em quadros sem deriva), o tipo de final da música (fade só sem final natural) e o papel
    de cada plano, e encaixa o trecho de cada plano na sua cena. O final fora da batida (o vídeo que termina com a
    música) fica onde está enquanto o total de batidas não mudar."""
    num, den = fps_de(doc)
    fps_v = num / den
    bt = ctx.m.batidas
    k = indice_batida(ctx.m, doc["musica_inicio"])
    t0 = float(bt[k])
    fim = float(doc.get("musica_fim") or 0.0)
    k_fim = k + sum(int(p["batidas"]) for p in doc["planos"])
    if k_fim < len(bt) and indice_batida(ctx.m, fim) != k_fim:
        fim = float(bt[k_fim])
    cortes = [t0]
    for i, p in enumerate(doc["planos"], 1):
        k2 = k + int(p["batidas"])
        if k2 >= len(bt):
            raise midia.ErroMidia("a música acaba antes: tire batidas de algum plano")
        corte = fim if i == len(doc["planos"]) else float(bt[k2])
        qa, qb = round((float(bt[k]) - t0) * fps_v), round((corte - t0) * fps_v)
        p.update(n=i, quadros=qb - qa, dur_saida=round((qb - qa) / fps_v, 3), inicio_saida=round(qa / fps_v, 3),
                 musica_inicio=round(float(bt[k]), 3))
        k = k2
        cortes.append(corte)
    doc["musica_inicio"], doc["musica_fim"] = round(t0, 3), round(fim, 3)
    doc["duracao"] = round(doc["musica_fim"] - doc["musica_inicio"], 3)
    if ctx.m.tem_estrutura or "fade_audio" in doc:  # planos de antes da Fase D ficam como eram
        tr = ritmo.trecho_de(ctx.m, doc["musica_inicio"], doc["musica_fim"])
        doc["trecho"] = {"final": tr.final, "descricao": tr.descrever(),
                         "drop": ritmo.drop_em(ctx.m, doc["musica_inicio"], doc["musica_fim"])}
        doc["fade_audio"] = round(ritmo.fade_audio(tr.final, doc["duracao"]), 3)
        for p, papel in zip(doc["planos"], _papeis(cortes, ctx.m, doc.get("ordem_takes") != "voo")):
            p["papel"] = papel
    for p in doc["planos"]:
        _tempo_da_ilusao(ctx, p)
        for q in faixas.partes(p):
            q["dur_saida"] = p["dur_saida"]
            _encaixar(ctx, doc, q, _cena_atual(ctx, q), refazer_inicio=False)
    return doc


def _tempo_da_ilusao(ctx: Contexto, p: dict) -> None:
    """Numa virada de mundo, o instante da passagem (na batida `corte` do plano) e quanto tempo cada take aparece."""
    for q in faixas.partes(p):
        q.pop("tela", None)
        q.pop("atraso", None)
    il = p.get("ilusao")
    if not il or il["tipo"] != "virada":
        return
    b, dur = int(p["batidas"]), float(p["dur_saida"])
    il["corte"] = max(1, min(b - 1, int(il.get("corte") or round(b / 2)))) if b > 1 else 0
    k = indice_batida(ctx.m, p["musica_inicio"])
    il["em"] = round(float(ctx.m.batidas[k + il["corte"]] - ctx.m.batidas[k]), 3) if b > 1 else round(dur * 0.48, 3)
    sai, chega = ilusoes.na_tela(il["em"], dur)
    p["tela"] = round(sai, 3)
    p["faixas"][0].update(tela=round(dur - chega, 3), atraso=round(chega, 3))


def _plano_n(doc: dict, n: int) -> dict:
    if not 1 <= n <= len(doc["planos"]):
        raise midia.ErroMidia(f"plano {n} não existe")
    return doc["planos"][n - 1]


def parte_n(doc: dict, n: int, faixa: int | None = None) -> dict:
    """O take do plano `n` em que uma edição mexe: numa cena com 3, o da posição `faixa` (0 = em cima, 1 = no meio, 2 =
    embaixo; None = no meio); numa ilusão com dois, 0 = o do plano e 1 = o outro; num plano comum, ele mesmo."""
    p = _plano_n(doc, n)
    if not p.get("faixas") or faixa is None:
        return p
    takes = faixas.partes(p)
    if not 0 <= faixa < len(takes):
        raise midia.ErroMidia(f"faixa: de 0 a {len(takes) - 1}")
    return takes[faixa]


def mover(ctx: Contexto, doc: dict, de: int, para: int) -> dict:
    """Muda a ordem: o plano `de` vai para a posição `para` (1 = abre o vídeo), com a sua duração."""
    _plano_n(doc, de)
    _plano_n(doc, para)
    doc["planos"].insert(para - 1, doc["planos"].pop(de - 1))
    doc["editado"] = True
    return recalcular(ctx, doc)


MAX_BATIDAS = 32


def _que_crescem(p: dict) -> list[tuple[dict, float]]:
    """Os takes que ficam mais tempo na tela quando o plano ganha batidas, e por quantos segundos do plano cada um não
    aparece: todos, menos o que sai numa virada de mundo (a passagem não muda de lugar)."""
    takes = faixas.partes(p)
    if (p.get("ilusao") or {}).get("tipo") == "virada":
        takes = takes[1:]
    d = float(p["dur_saida"])
    return [(q, d - faixas.na_tela({**q, "dur_saida": d})) for q in takes]


def mudar_batidas(ctx: Contexto, doc: dict, n: int, batidas: int) -> dict:
    """Duração de um plano em batidas da música. O vídeo fica mais longo ou mais curto."""
    p = _plano_n(doc, n)
    batidas = int(batidas)
    if not 1 <= batidas <= MAX_BATIDAS:
        raise midia.ErroMidia(f"um plano tem de 1 a {MAX_BATIDAS} batidas")
    periodo = 60.0 / float(doc["bpm"])
    for q, fora in _que_crescem(p):
        c = _cena_atual(ctx, q)
        if c is not None and batidas > p["batidas"] and batidas * periodo - fora > _material(c) + 0.1:
            raise midia.ErroMidia(f"a cena {c['id']} só tem {_material(c):.1f} s; {batidas} batidas pedem "
                                  f"{batidas * periodo:.1f} s — troque a cena ou ajuste o trecho dela na triagem")
    total = sum(q["batidas"] for q in doc["planos"]) - p["batidas"] + batidas
    if total * periodo > ctx.fmt.dur_max + 0.5:
        raise midia.ErroMidia(f"o {ctx.fmt.nome} vai até {ctx.fmt.dur_max:g} s")
    antes = p["batidas"]
    p["batidas"] = batidas
    try:
        recalcular(ctx, doc)
    except midia.ErroMidia:
        p["batidas"] = antes
        recalcular(ctx, doc)
        raise
    doc["editado"] = True
    return doc


def deslizar(ctx: Contexto, doc: dict, n: int, inicio: float, faixa: int | None = None) -> dict:
    """Usa outro pedaço da mesma cena no plano `n`, começando em `inicio` (s do take): a duração e os cortes não
    mudam. O início fica marcado como escolhido à mão, para as próximas edições não o trocarem."""
    p = parte_n(doc, n, faixa)
    c = _cena_atual(ctx, p)
    if c is None:
        raise midia.ErroMidia(f"a cena {p['cena']} saiu da triagem: troque a cena do plano {n}")
    if not math.isfinite(inicio):
        raise ValueError("início inválido")
    p["inicio_fonte"], p["trecho_manual"] = round(_dentro(c, inicio, float(p["dur_fonte"])), 3), True
    doc["editado"] = True
    return recalcular(ctx, doc)


def nivelar(doc: dict, n: int, graus: float, faixa: int | None = None) -> dict:
    """Gira a imagem do plano `n` para endireitar o horizonte, que no take está `graus` torto (positivo = lado
    direito mais baixo; 0 = como veio)."""
    p = parte_n(doc, n, faixa)
    if not abs(graus) <= movimento.GIRO_MAX:
        raise midia.ErroMidia(f"nivelar: use de -{movimento.GIRO_MAX:g} a {movimento.GIRO_MAX:g} graus")
    p.pop("giro", None)
    if round(graus, 2):
        p["giro"] = round(graus, 2)
    doc["editado"] = True
    return doc


def legendar(doc: dict, n: int, dados: dict | None) -> dict:
    """Escreve (ou, sem texto, tira) a legenda do plano `n`. Ela anda com o plano e guarda para que cena foi escrita."""
    p = _plano_n(doc, n)
    p.pop("legenda", None)
    if leg := legenda.normalizar(dados):
        p["legenda"] = {**leg, "cena": p["cena"]}
    doc["editado"] = True
    return doc


def _legendas_por_cena(doc: dict | None) -> dict[str, dict]:
    """A legenda de cada cena do storyboard (a primeira, se ela aparece em mais de um plano)."""
    out: dict[str, dict] = {}
    for p in (doc or {}).get("planos", []):
        leg = p.get("legenda")
        if leg and any(leg.get("cena") == q["cena"] for q in faixas.partes(p)):
            out.setdefault(leg["cena"], leg)
    return out


def _herdar_legendas(antes: dict | None, planos: list[Plano]) -> None:
    """Montar de novo não perde o que você escreveu: a legenda segue a cena, no primeiro plano em que ela aparecer."""
    por_cena = _legendas_por_cena(antes)
    for p in planos:
        p.legenda = por_cena.pop(p.cena, None)


def mudar_zoom(ctx: Contexto, doc: dict, n: int, modo: str) -> dict:
    """Zoom lento do plano `n`: "aproximar", "afastar", "nao" ou "auto" (só se a cena for quase parada e a opção
    estiver ligada)."""
    p = _plano_n(doc, n)
    if modo not in movimento.MODOS:
        raise midia.ErroMidia(f"zoom: use {', '.join(movimento.MODOS)}")
    if faixas.em_faixa(p):
        raise midia.ErroMidia("o zoom lento não entra numa " + ("ilusão" if p.get("ilusao") else "cena com 3 takes juntos"))
    if _cena_atual(ctx, p) is None:
        raise midia.ErroMidia(f"a cena {p['cena']} saiu da triagem: troque a cena do plano {n}")
    p.pop("zoom_modo", None)
    if modo != "auto":
        p["zoom_modo"] = modo
    doc["editado"] = True
    return recalcular(ctx, doc)


def _sobra(ctx: Contexto, doc: dict, p: dict) -> int:
    """Quantas batidas o plano ainda pode ganhar com o material da cena dele (numa cena com 3 takes, da mais curta)."""
    cs = [(_cena_atual(ctx, q), fora) for q, fora in _que_crescem(p)]
    if any(c is None for c, _ in cs):
        return 0
    cabem = int((min(_material(c) + fora for c, fora in cs) + 0.1) / (60.0 / float(doc["bpm"])) + 1e-6)
    return max(0, min(MAX_BATIDAS, cabem) - int(p["batidas"]))


def tirar(ctx: Contexto, doc: dict, n: int) -> dict:
    """Tira o plano `n`. O tempo dele passa a um vizinho e o vídeo não muda de tamanho nem de final da música: fica
    com o vizinho não travado mais curto que tiver material; se nenhum tiver para tudo, reparte do mais perto para
    o mais longe."""
    p = _plano_n(doc, n)
    planos = doc["planos"]
    if len(planos) == 1:
        raise midia.ErroMidia("é o único plano do vídeo: troque a cena dele em vez de tirar")
    faltam = int(p["batidas"])
    outros = [(abs(k - (n - 1)), q) for k, q in enumerate(planos) if q is not p]
    ordem = sorted(outros, key=lambda o: (bool(o[1].get("travado")), o[0], o[1]["batidas"]))
    inteiro = next((q for d, q in ordem if d == 1 and _sobra(ctx, doc, q) >= faltam
                    and not q.get("travado")), None)
    ganhos = []
    for q in [inteiro] if inteiro else [q for _, q in ordem]:
        g = min(faltam, _sobra(ctx, doc, q))
        ganhos.append((q, g))
        faltam -= g
    if faltam:
        raise midia.ErroMidia(f"as outras cenas não têm material para ocupar o tempo do plano {n}: troque a cena dele "
                              "ou tire batidas dele, que encurta o vídeo")
    for q, g in ganhos:
        q["batidas"] = int(q["batidas"]) + g
    planos.remove(p)
    doc["editado"] = True
    return recalcular(ctx, doc)


def _onde_dividir(ctx: Contexto, p: dict, em: float | None) -> int:
    """Batidas do primeiro pedaço: a batida mais perto de `em` (s do vídeo), se cair dentro do plano; senão a do
    meio, de preferência no começo de um compasso."""
    b = int(p["batidas"])
    k0 = indice_batida(ctx.m, p["musica_inicio"])
    bt = ctx.m.batidas[k0:k0 + b + 1] - ctx.m.batidas[k0]
    if em is not None:
        k = int(np.argmin(np.abs(bt - (em - float(p["inicio_saida"])))))
        if 1 <= k < b:
            return k
    comp = np.asarray(ctx.m.compassos, np.float64) - ctx.m.batidas[k0]
    fortes = [k for k in range(2, b - 1) if abs(k - b / 2) <= b / 4 and len(comp) and np.min(np.abs(comp - bt[k])) < 0.05]
    return min(fortes or range(1, b), key=lambda k: abs(k - b / 2))


def dividir(ctx: Contexto, doc: dict, n: int, em: float | None = None) -> dict:
    """Divide o plano `n` em dois com a mesma cena, o segundo continuando de onde o primeiro parou (a imagem não
    muda até você mexer num deles). `em`: instante do vídeo onde cortar (s); sem ele, no meio."""
    p = _plano_n(doc, n)
    if (p.get("ilusao") or {}).get("tipo") == "virada":
        raise midia.ErroMidia(f"o plano {n} é uma virada de mundo, entre duas cenas: desfaça a virada antes de dividir")
    b = int(p["batidas"])
    if b < 2:
        raise midia.ErroMidia("o plano só tem uma batida: não dá para dividir")
    k = _onde_dividir(ctx, p, em)
    zoom, dur = p.get("zoom"), float(p["dur_saida"])
    if float(p.get("rampa", 1.0)) > 1:   # meia rampa em cada pedaço daria um tranco no corte
        p["rampa"] = 1.0
    novo = json.loads(json.dumps(p))
    novo.pop("legenda", None)      # fica no primeiro pedaço
    p["batidas"], novo["batidas"] = k, b - k
    doc["planos"].insert(n, novo)
    pares = list(zip(faixas.partes(p), faixas.partes(novo)))
    soltos = [q for a, c in pares if not a.get("trecho_manual") for q in (a, c)]
    for q in (q for par in pares for q in par):
        q["trecho_manual"] = True   # os dois pedaços ficam onde estão
    recalcular(ctx, doc)
    for a, c in pares:
        c["inicio_fonte"] = round(float(a["inicio_fonte"]) + float(a["dur_fonte"]), 3)
    recalcular(ctx, doc)
    for q in soltos:
        del q["trecho_manual"]
    if zoom:
        p["zoom"], novo["zoom"] = movimento.dividir(zoom, float(p["dur_saida"]) / dur)
        p["zoom_modo"] = novo["zoom_modo"] = "dividido"
    doc["editado"] = True
    return doc


def inserir(ctx: Contexto, doc: dict, n: int, id_cena: str | None = None, em: float | None = None) -> tuple[dict, str]:
    """Põe um plano novo depois do `n`, no tempo dele: divide o plano em dois e o segundo recebe a cena pedida ou,
    sem ela, a sugerida. Devolve (cena que entrou, motivo)."""
    modo = _plano_n(doc, n).get("zoom_modo")
    dividir(ctx, doc, n, em)
    p, novo = doc["planos"][n - 1:n + 1]
    novo.update(travado=False, faixas=None, ilusao=None)
    novo.pop("evitar", None)
    motivo = ""
    if id_cena is None:
        c, motivo = sugerida(ctx, doc, n + 1)
        if c is None:
            raise midia.ErroMidia(f"nenhuma outra cena tem material para os {novo['dur_saida']:.1f} s do plano novo")
        id_cena = c["id"]
    trocar(ctx, doc, n + 1, id_cena)
    novo.pop("evitar", None)
    if p.get("zoom_modo") == "dividido" and modo != "dividido":   # ficou sozinho: zoom próprio outra vez
        mudar_zoom(ctx, doc, n, modo or "auto")
    return ctx.por_id[id_cena], motivo


def _por_cena(ctx: Contexto, doc: dict, p: dict, c: dict) -> None:
    """A cena `c` no take `p` (um plano ou uma das faixas), no melhor pedaço dela e com o brilho igualado."""
    _encaixar(ctx, doc, p, c, refazer_inicio=True)
    normalizar = doc.get("opcoes", {}).get("normalizar", True)
    gamas = gamas_normalizacao(ctx.triagem["cenas"]) if normalizar else {}
    p["gama"] = round(gamas.get(c["id"], 1.0), 4)
    p["wb"] = _wbs(ctx, normalizar).get(c["id"])


def ceu_da_cena(ctx: Contexto, dono: dict, c: dict) -> bool:
    """A cena tem o céu que a ilusão do plano `dono` pede?"""
    if dono["ilusao"]["tipo"] == "espelho":
        return True
    try:
        return ilusoes.pode_ter_ceu(c) and ilusoes.tem_ceu(ilusoes.medir_cena(ctx.pasta, c))
    except midia.ErroMidia:
        return False


def serve_no_plano(ctx: Contexto, dono: dict, c: dict) -> bool:
    """A cena serve para o plano `dono`? Numa ilusão que não seja a virada, a orientação não importa (o take vertical
    entra inteiro num 16:9 deitado, por exemplo), mas é preciso ter céu."""
    il = dono.get("ilusao")
    if not il:
        return serve(ctx.fmt, c)
    return (il["tipo"] != "virada" or serve(ctx.fmt, c)) and ceu_da_cena(ctx, dono, c)


def trocar(ctx: Contexto, doc: dict, n: int, id_cena: str, faixa: int | None = None) -> dict:
    """Põe outra cena no plano `n` (mesma duração), no melhor pedaço dela. Numa cena com 3 takes, `faixa` diz qual."""
    dono, p = _plano_n(doc, n), parte_n(doc, n, faixa)
    c = ctx.por_id.get(id_cena)
    if c is None:
        raise midia.ErroMidia(f"cena {id_cena} não existe na triagem")
    if c.get("nunca"):
        raise midia.ErroMidia(f"a cena {id_cena} está marcada como ⛔ nunca usar")
    if ctx.ids is not None and id_cena not in ctx.ids:
        raise midia.ErroMidia(f"a cena {id_cena} não está no recorte (inclua na aba Triagem)")
    if not serve_no_plano(ctx, dono, c):
        if dono.get("ilusao") and not ceu_da_cena(ctx, dono, c):
            raise midia.ErroMidia(f"a cena {id_cena} quase não tem céu: esta ilusão pede a câmera olhando para a frente")
        raise midia.ErroMidia(f"o {ctx.fmt.nome} só usa cenas horizontais e as verticais que entram giradas (câmera reta "
                              "para baixo, ou girar em Enquadrar…)")
    if faixas.trio(dono) and any(q["cena"] == id_cena for q in faixas.partes(dono) if q is not p):
        raise midia.ErroMidia(f"a cena {id_cena} já está neste plano, em outra faixa")
    if _material(c) < faixas.na_tela(p) - 0.05:
        raise midia.ErroMidia(f"a cena {id_cena} tem {_material(c):.1f} s; o plano pede {faixas.na_tela(p):.1f} s")
    saiu = p["cena"]
    _por_cena(ctx, doc, p, c)
    if saiu and saiu != c["id"]:  # a sugestão deste plano não volta para a cena que acabou de sair
        p["evitar"] = [i for i in p.get("evitar", []) if i not in (saiu, c["id"])][-(MAX_EVITAR - 1):] + [saiu]
    doc["editado"] = True
    return doc


def _wbs(ctx: Contexto, normalizar: bool) -> dict[str, list[float]]:
    if not normalizar:
        return {}
    return balanco_branco(ctx.triagem["cenas"], Path(ctx.pasta) / midia.PASTA_SAIDA / "triagem" / "cache")


def travar(doc: dict, n: int, travado: bool) -> dict:
    _plano_n(doc, n)["travado"] = bool(travado)
    return doc


MAX_EVITAR = 12  # cenas que já passaram por um plano e a sugestão não repete (até esgotar as outras)


def _candidatas(ctx: Contexto, p: dict, dono: dict | None = None) -> list[dict]:
    """Cenas que cabem no plano `p`: não ⛔, do formato (e do recorte), com material para a duração dele,
    não a atual. `dono`: o plano, quando `p` é uma das faixas dele; numa cena com 3 takes, só as que ainda não estão
    nela."""
    dono = dono or p
    ja = {q["cena"] for q in ([p] if dono.get("ilusao") else faixas.partes(dono))}   # o mesmo céu aceita a cena duas vezes
    return [c for c in ctx.triagem["cenas"] if not c.get("nunca") and c["id"] not in ja
            and (ctx.ids is None or c["id"] in ctx.ids) and _material(c) >= faixas.na_tela(p) - 0.05
            and serve_no_plano(ctx, dono, c)]


def _planos_com_a_vista(ctx: Contexto, doc: dict, p: dict, cenas: list[dict]) -> dict[str, int]:
    """{cena: número do plano} das `cenas` que, no plano `p`, repetiriam a vista de outro plano, qualquer que fosse
    o pedaço usado."""
    if ctx.vistas is None:
        return {}
    outros = _pedacos(ctx, doc, p)
    out = {}
    for c in cenas:
        n = next((n for n, o in outros if o.cena["id"] != c["id"] and ctx.vistas.iguais(c, o.cena)), None)
        L = faixas.na_tela(p) * _fator(c)
        evitar = _evitador(c, L, [o for _, o in outros], ctx.vistas) if n is not None else None
        if evitar is not None:  # as cenas se parecem; ainda pode haver um pedaço diferente
            x = _melhor_inicio(c, L, [], None, p.get("papel", ""), evitar)
            n = n if evitar(x) else None
        if n is not None:
            out[c["id"]] = n
    return out


def sugerida(ctx: Contexto, doc: dict, n: int, cand: list[dict] | None = None,
             faixa: int | None = None) -> tuple[dict | None, str]:
    """A melhor cena para pôr no plano `n` no lugar da atual, e o porquê em poucas palavras.
    Prefere as selecionadas que ainda não estão no vídeo e não passaram por este plano; entre elas, a que
    casa a intensidade do movimento com a energia do trecho da música (o gancho e o drop pedem impacto),
    não quebra a continuidade com os vizinhos e tem nota alta (★ primeiro). Numa cena com 3 takes (`faixa` diz qual),
    conta combinar com os outros dois (`_custo_junto`)."""
    dono, p = _plano_n(doc, n), parte_n(doc, n, faixa)
    cand = _candidatas(ctx, p, dono) if cand is None else cand
    if not cand:
        return None, ""
    usadas = {q["cena"] for q in faixas.todas(doc["planos"]) if q is not p}
    evitar = set(p.get("evitar", []))
    atual = _cena_atual(ctx, p)
    # do melhor grupo para o pior: o primeiro com alguma cena ganha
    grupos = [lambda c: ctx.escolhida(c) and c["id"] not in usadas and c["id"] not in evitar,
              lambda c: c["id"] not in usadas and c["id"] not in evitar,
              lambda c: ctx.escolhida(c) and c["id"] not in evitar,
              lambda c: c["id"] not in evitar,
              lambda c: True]
    grupo = next(g for g in ([c for c in cand if f(c)] for f in grupos) if g)

    if dono.get("faixas"):
        irmas = [c for q in faixas.partes(dono) if q is not p and (c := _cena_atual(ctx, q)) is not None]
        repetem = _planos_com_a_vista(ctx, doc, p, grupo)
        if dono.get("ilusao"):
            melhor = min(grupo, key=lambda c: custo_do_ceu(ctx, c, irmas, c["id"] in repetem))
            combina = "o céu combina com o do outro take"
        else:
            melhor = min(grupo, key=lambda c: _custo_junto(c, irmas, c["id"] in repetem))
            combina = "combina com os outros dois takes"
        motivo = (["★ obrigatória"] if melhor.get("estrela") else []) + [
            f"mesma vista do plano {repetem[melhor['id']]:02d}" if melhor["id"] in repetem else combina]
        motivo += ["já está no vídeo"] if melhor["id"] in usadas else [] if ctx.escolhida(melhor) else ["fora da seleção"]
        return melhor, " · ".join([*motivo, f"nota {float(melhor['nota']):.1f}".replace(".", ",")])

    def pos_em(valores: np.ndarray, x: float) -> float:  # posição de x entre os valores (0 a 1)
        return float(np.searchsorted(np.sort(valores), x, side="right") / max(len(valores), 1))
    base = ctx.cenas or cand
    intens = np.array([_intensidade(c) for c in base])
    imps = np.array([impacto(c) for c in base])
    notas = np.array([float(c["nota"]) for c in base])
    energias = np.array([_energia_trecho(ctx.m, q["musica_inicio"], q["musica_inicio"] + q["dur_saida"])
                         for q in doc["planos"]])
    e = float(_rank01(energias)[n - 1]) if len(energias) > 1 else 0.5
    papel = p.get("papel") or ("gancho" if n == 1 else "")
    ant = _cena_atual(ctx, doc["planos"][n - 2]) if n > 1 else None
    prox = _cena_atual(ctx, doc["planos"][n]) if n < len(doc["planos"]) else None

    fechos = np.array([fechamento(c) for c in base])
    peso = peso_do_lugar(doc.get("ordem_takes"))
    repetem = _planos_com_a_vista(ctx, doc, p, grupo)

    def custo(c: dict) -> float:
        v, imp, nota = pos_em(intens, _intensidade(c)), pos_em(imps, impacto(c)), pos_em(notas, float(c["nota"]))
        k = 0.6 * (1 - imp) if papel == "gancho" else 0.6 * (1 - pos_em(fechos, fechamento(c))) if papel == "final" \
            else (e - v) ** 2 - (BONUS_DROP * imp if papel == "drop" else 0)
        k += (custo_vizinhos(ant, c, peso) if ant else 0) + (custo_vizinhos(c, prox, peso) if prox else 0)
        k += 0.60 if c["id"] in repetem else 0
        k += 0.10 if atual is not None and c["arquivo"] == atual["arquivo"] else 0
        return k - 0.30 * nota - (0.30 if c.get("estrela") else 0)
    melhor = min(grupo, key=custo)

    motivo = []
    if melhor.get("estrela"):
        motivo.append("★ obrigatória")
    if papel == "gancho":
        motivo.append("forte para abrir o vídeo")
    elif papel == "drop":
        motivo.append("de impacto para o drop")
    elif papel == "final":
        motivo.append("boa para fechar o vídeo")
    else:
        v = pos_em(intens, _intensidade(melhor))
        if abs(e - v) <= 0.25:
            motivo.append("movimento agitado para um trecho forte" if e >= 0.6 else
                          "movimento calmo para um trecho calmo" if e <= 0.4 else "movimento na medida do trecho")
    if melhor["id"] in usadas:
        motivo.append("já está no vídeo")
    elif not ctx.escolhida(melhor):
        motivo.append("fora da seleção")
    if melhor["id"] in repetem:
        motivo.append(f"mesma vista do plano {repetem[melhor['id']]:02d}")
    motivo.append(f"nota {float(melhor['nota']):.1f}".replace(".", ","))
    return melhor, " · ".join(motivo)


def sugerir_e_trocar(ctx: Contexto, doc: dict, n: int, faixa: int | None = None) -> tuple[str, dict, str]:
    """Troca o plano `n` pela cena sugerida (cliques seguidos vão passando por outras cenas).
    Devolve (cena que saiu, cena que entrou, motivo)."""
    p = parte_n(doc, n, faixa)
    saiu = p["cena"]
    c, motivo = sugerida(ctx, doc, n, faixa=faixa)
    if c is None:
        raise midia.ErroMidia(f"nenhuma outra cena {'horizontal ' if faixas.em_faixa(p) else ''}tem material para os "
                              f"{p['dur_saida']:.1f} s do plano {n}")
    trocar(ctx, doc, n, c["id"], faixa)
    return saiu, c, motivo


def tirar_cena(ctx: Contexto, doc: dict, id_cena: str) -> list[tuple[int, str | None]]:
    """A cena `id_cena` acabou de ser marcada ⛔ (o `ctx` já tem a triagem nova): cada plano que a usava
    recebe a cena sugerida e é destravado. Devolve [(plano, cena nova ou None se nada coube)]."""
    trocas = []
    for p in doc["planos"]:
        for k, q in enumerate(faixas.partes(p)):
            if q["cena"] != id_cena:
                continue
            c, _ = sugerida(ctx, doc, p["n"], faixa=k)
            if c is not None:
                trocar(ctx, doc, p["n"], c["id"], k)
                p["travado"] = False
            trocas.append((p["n"], c["id"] if c else None))
    return trocas


# --------------------------------------------------------------------------- 3 takes juntos (faixas.py)

MIN_JUNTOS = 1.2             # s: num plano mais curto que isso não dá tempo de olhar os três
LONGA_JUNTOS = 0.85          # o "Montar storyboard" põe os 3 takes num dos planos mais longos: até 15 % mais curto que o
                             # mais longo que pode (o gancho e o final não entram)
CUSTO_VISTA_JUNTO = 0.60     # duas faixas (ou a faixa e outro plano) com a mesma vista
CUSTO_PARECE_JUNTO = 0.25   # a cena se parece com outra do vídeo, mesmo com um pedaço diferente: só se faltar opção
CUSTO_ARQUIVO_JUNTO = 0.20   # dois pedaços do mesmo take, lado a lado
CUSTO_MANOBRA_JUNTO = 0.05   # movimentos diferentes prendem mais o olho
CUSTO_VERTICAL_JUNTO = 0.45  # take vertical, de que só aparece uma tira: um horizontal 3 pontos pior ainda entra antes
                             # (o vertical com a câmera para baixo entra girado, inteiro: conta como horizontal)
CUSTO_CORRE_JUNTO = 0.60     # ...e a imagem dele sobe ou desce depressa (faixas.corre_na_altura): só se faltar opção
PESO_NOTA_JUNTO = 0.15       # por ponto da nota


def _custo_junto(c: dict, irmas: list[dict], repete: bool, desconto: float = 0.0) -> float:
    """Quanto a cena `c` combina mal com as `irmas` que dividem a tela com ela (menor = melhor): vista diferente, do mesmo
    lugar, com nota alta e, de preferência, horizontal. `desconto`: pontos a tirar da nota."""
    k = -PESO_NOTA_JUNTO * (float(c["nota"]) - desconto) - (0.30 if c.get("estrela") else 0)
    k += CUSTO_VISTA_JUNTO if repete else 0
    if c["orientacao"] == "vertical" and not girar.vira(c):
        k += CUSTO_VERTICAL_JUNTO + (CUSTO_CORRE_JUNTO if faixas.corre_na_altura(c) else 0)
    for i in irmas:
        k += CUSTO_ARQUIVO_JUNTO if i["arquivo"] == c["arquivo"] else 0
        k += CUSTO_MANOBRA_JUNTO if manobra_base(i) == manobra_base(c) else 0
        k += CUSTO_LUGAR if None not in (i.get("_lugar"), c.get("_lugar")) and i["_lugar"] != c["_lugar"] else 0
    return k


PESO_CEU = 0.030             # por ponto de diferença entre os dois céus (ilusoes.diferenca): 30 pontos valem 6 da nota


def custo_do_ceu(ctx: Contexto, c: dict, irmas: list[dict], repete: bool, desconto: float = 0.0) -> float:
    """Quanto a cena `c` combina mal com a outra de uma ilusão com dois takes (menor = melhor): céu da mesma cor, vista
    diferente, a mesma orientação e nota alta."""
    k = -PESO_NOTA_JUNTO * (float(c["nota"]) - desconto) - (0.30 if c.get("estrela") else 0) + (CUSTO_VISTA_JUNTO if repete else 0)
    for i in irmas:
        k += PESO_CEU * ilusoes.diferenca(ilusoes.medir_cena(ctx.pasta, c), ilusoes.medir_cena(ctx.pasta, i))
        k += 0.30 if i["orientacao"] != c["orientacao"] else 0
        k += CUSTO_VISTA_JUNTO if ctx.vistas is not None and i["id"] != c["id"] and ctx.vistas.iguais(c, i) else 0
    return k


def _descontos(usos: dict[str, int], penal: dict[str, float]) -> dict[str, float]:
    """Pontos a tirar da nota de cada cena já usada em outras versões e em vídeos postados (como em `ranking`)."""
    return {k: 2.5 * usos.get(k, 0) + penal.get(k, 0.0) for k in {*usos, *penal}}


def _escolher_juntas(ctx: Contexto, doc: dict, p: dict, fixas: list[dict], quantas: int,
                     rng: np.random.Generator | None, desconto: dict[str, float], da_casa: bool) -> list[dict]:
    """As cenas que faltam para o plano `p` ter 3 takes, contando com as `fixas`: de preferência selecionadas e que
    ainda não estão no vídeo (com `da_casa`, só essas); entre elas, as horizontais antes (`_custo_junto`)."""
    usadas = {q["cena"] for q in faixas.todas(doc["planos"]) if q is not p}
    cabem = [c for c in ctx.triagem["cenas"] if not c.get("nunca") and serve(ctx.fmt, c)
             and (ctx.ids is None or c["id"] in ctx.ids) and _material(c) >= float(p["dur_saida"]) - 0.05
             and c["id"] not in {f["id"] for f in fixas}]
    grupos = [lambda c: ctx.escolhida(c) and c["id"] not in usadas]
    if not da_casa:
        grupos += [lambda c: c["id"] not in usadas, ctx.escolhida, lambda c: True]
    repetem = _planos_com_a_vista(ctx, doc, p, cabem)     # a vista dos outros planos do vídeo
    outras = [o.cena for _, o in _pedacos(ctx, doc, p)]
    parecem = {c["id"] for c in cabem if ctx.vistas is not None and any(ctx.vistas.iguais(c, o) for o in outras if o["id"] != c["id"])}
    ruido = {c["id"]: float(rng.normal(0, 0.08)) if rng is not None else 0.0 for c in cabem}
    novas: list[dict] = []
    while len(novas) < quantas:
        restam = [c for c in cabem if all(c is not e for e in novas)]
        grupo = next((g for g in ([c for c in restam if f(c)] for f in grupos) if g), None)
        if grupo is None:
            break
        irmas = [*fixas, *novas]

        def custo(c: dict) -> float:
            igual = c["id"] in repetem or (ctx.vistas is not None and any(ctx.vistas.iguais(c, i) for i in irmas))
            parece = CUSTO_PARECE_JUNTO if not igual and c["id"] in parecem else 0
            return _custo_junto(c, irmas, igual, desconto.get(c["id"], 0.0)) + parece + ruido[c["id"]]
        novas.append(min(grupo, key=custo))
    if len(novas) < quantas:
        tem = len(cabem) + len(fixas)
        raise midia.ErroMidia(f"para juntar 3 takes faltam cenas com {float(p['dur_saida']):.1f} s ou mais "
                              f"({'nenhuma serve' if not tem else 'só uma serve' if tem == 1 else f'só {tem} servem'}): "
                              "encurte o plano ou ponha mais na triagem")
    return novas


def juntar_takes(ctx: Contexto, doc: dict, n: int, rng: np.random.Generator | None = None,
           desconto: dict[str, float] | None = None, da_casa: bool = False) -> dict:
    """O plano `n` vira uma cena com 3 takes, um em cada terço da tela, na mesma duração. A cena dele fica no meio com o
    mesmo trecho, a não ser que seja vertical com a imagem subindo ou descendo depressa (`faixas.cabe`); as outras são
    escolhidas (horizontais e verticais com a câmera para baixo, que entram girados, antes; nota alta, vistas diferentes). A melhor das que entram vai em cima, porque o texto do
    Instagram cobre a parte de baixo."""
    p = _plano_n(doc, n)
    if not faixas.aceita(ctx.fmt):
        raise midia.ErroMidia("3 takes juntos: só nos vídeos verticais (9:16 e 4:5)")
    if faixas.em_faixa(p):
        raise midia.ErroMidia(f"o plano {n} " + ("é uma ilusão: desfaça antes" if p.get("ilusao") else "já tem 3 takes juntos"))
    c = _cena_atual(ctx, p)
    fica = c if c is not None and faixas.cabe(c) and not c.get("nunca") else None
    novas = _escolher_juntas(ctx, doc, p, [fica] if fica else [], faixas.QUANTAS - bool(fica), rng, desconto or {}, da_casa)
    novas.sort(key=lambda c: -float(c["nota"]))
    meio = fica or novas.pop(0)
    p["faixas"] = [faixas.nova(p["dur_saida"]) for _ in novas]
    p.pop("zoom_modo", None)
    for q, nova in ([] if fica else [(p, meio)]) + list(zip(p["faixas"], novas)):
        _por_cena(ctx, doc, q, nova)
    doc["editado"] = True
    return recalcular(ctx, doc)


def separar_takes(ctx: Contexto, doc: dict, n: int, faixa: int | None = None) -> dict:
    """A cena com 3 takes volta a ser um plano comum, com o take da `faixa` (sem dizer, o do meio) na tela inteira."""
    p, q = _plano_n(doc, n), parte_n(doc, n, faixa)
    if not faixas.trio(p):
        raise midia.ErroMidia(f"o plano {n} não tem 3 takes juntos")
    c = faixas.conteudo(q)
    p["faixas"] = None
    faixas.por_conteudo(p, c)
    doc["editado"] = True
    return recalcular(ctx, doc)


def inverter(doc: dict, n: int, de: int, para: int) -> dict:
    """Troca de lugar dois takes de uma cena com 3 (0 = em cima, 1 = no meio, 2 = embaixo)."""
    if not faixas.trio(_plano_n(doc, n)):
        raise midia.ErroMidia(f"o plano {n} não tem 3 takes juntos")
    a, b = parte_n(doc, n, int(de)), parte_n(doc, n, int(para))
    ca, cb = faixas.conteudo(a), faixas.conteudo(b)
    faixas.por_conteudo(a, cb)
    faixas.por_conteudo(b, ca)
    doc["editado"] = True
    return doc


def por_trios(ctx: Contexto, doc: dict, quantos: int, rng: np.random.Generator | None = None,
              desconto: dict[str, float] | None = None) -> int:
    """Põe 3 takes juntos em até `quantos` planos do storyboard e devolve em quantos deu. Vão para os planos mais longos
    do vídeo (`LONGA_JUNTOS`: três takes ao mesmo tempo pedem tempo para olhar), longe uns dos outros; entre os longos,
    prefere o drop da música e os que já têm cena horizontal (ou que entra girada). O gancho e o final ficam como estão,
    e um plano com ★ ou legenda numa cena que não cabe numa faixa não perde a cena."""
    planos, tentados = doc["planos"], set()
    maior = max(float(p["dur_saida"]) for p in planos)

    def pode(p: dict) -> bool:
        c = _cena_atual(ctx, p)
        sai = c is None or not faixas.cabe(c)
        return (p["n"] not in tentados and not faixas.em_faixa(p) and not p.get("travado") and p["dur_saida"] >= MIN_JUNTOS
                and not (len(planos) >= 3 and p.get("papel") in ("gancho", "final"))
                and not (sai and (p.get("legenda") or (c or {}).get("estrela"))))

    def pontos(p: dict, topo: float) -> tuple:
        perto = min((abs(p["n"] - q["n"]) for q in planos if q.get("faixas")), default=4)
        c = _cena_atual(ctx, p)
        inteira = p["orientacao"] == "horizontal" or (c is not None and girar.vira(c))
        return (float(p["dur_saida"]) >= LONGA_JUNTOS * topo - 1e-6, perto > 1,
                0.5 * min(perto, 4) / 4 + 0.4 * float(p["dur_saida"]) / maior + (0.3 if p.get("papel") == "drop" else 0)
                + (0.2 if inteira else 0) + (float(rng.normal(0, 0.15)) if rng is not None else 0))
    feitos = 0
    while feitos < quantos and (cand := [p for p in planos if pode(p)]):
        topo = max(float(q["dur_saida"]) for q in cand)
        p = max(cand, key=lambda q: pontos(q, topo))
        tentados.add(p["n"])
        try:
            juntar_takes(ctx, doc, p["n"], rng, desconto, da_casa=True)
        except midia.ErroMidia:
            continue
        feitos += 1
    return feitos


def sugestoes(ctx: Contexto, doc: dict, n: int, limite: int = 24, faixa: int | None = None) -> list[dict]:
    """Cenas para trocar no plano `n`: a sugerida primeiro; depois as selecionadas que ainda não estão no
    vídeo e têm material para a duração dele, pela nota (as com ★ primeiro e, por último, as que repetem a vista de
    outro plano); depois as já usadas e as descartadas (não ⛔)."""
    p, dono = parte_n(doc, n, faixa), _plano_n(doc, n)
    usadas = {q["cena"] for q in faixas.todas(doc["planos"])}
    cand = _candidatas(ctx, p, dono)
    sug, motivo = sugerida(ctx, doc, n, cand, faixa)
    repetem = _planos_com_a_vista(ctx, doc, p, cand)
    corre = {c["id"] for c in cand if faixas.trio(dono) and not faixas.cabe(c)}   # numa faixa, a imagem passaria voando
    onde = "horizontal" if faixas.trio(dono) else girar.destino(ctx.fmt)
    gira = {} if dono.get("ilusao") else {c["id"]: g for c in cand if (g := girar.para(c, None, onde))}    # entra girada, inteira
    if len(dono.get("faixas") or []) == 1:     # ilusão com dois takes: quanto o céu de cada uma combina com o do outro
        irmas = [i for q in faixas.partes(dono) if q is not p and (i := _cena_atual(ctx, q)) is not None]
        custo = {c["id"]: custo_do_ceu(ctx, c, irmas, c["id"] in repetem) for c in cand}
        cand.sort(key=lambda c: custo[c["id"]])
        ordem_ceu = {c["id"]: k for k, c in enumerate(cand)}
    else:
        ordem_ceu = {}
    cand.sort(key=lambda c: (c is not sug, not ctx.escolhida(c), c["id"] in usadas, not c.get("estrela"),
                             c["id"] in repetem, c["id"] in corre, ordem_ceu.get(c["id"], 0), -c["nota"]))
    return [{k: c.get(k) for k in ("id", "arquivo", "inicio", "fim", "duracao", "nota", "manobra", "miniatura",
                                   "estrela", "orientacao")}
            | {"selecionada": ctx.escolhida(c), "usada": c["id"] in usadas, "saiu": c["id"] in p.get("evitar", []),
               "vista": repetem.get(c["id"]), "sugerida": c is sug, "motivo": motivo if c is sug else "",
               "corre": c["id"] in corre, "girar": gira.get(c["id"], 0)}
            for c in cand[:limite]]


def regerar(ctx: Contexto, doc: dict, rascunho_atual: dict | None = None) -> dict:
    """Outra versão do plano: os planos travados e as ilusões ficam como estão (cena, trecho e duração) e os demais
    recebem outras cenas, sorteadas como numa versão alternativa e casadas com a música. Sem nenhum
    plano travado, é uma versão nova inteira (cortes também mudam). Ganha um número de versão novo."""
    musica = Path(doc["musica"])
    op = doc.get("opcoes", {})
    fica = [bool(p.get("travado") or p.get("ilusao")) for p in doc["planos"]]    # as ilusões você pôs à mão: ficam
    travados = [p for p, f in zip(doc["planos"], fica) if f]
    if not travados:
        pedido = doc.get("pedido") or {"duracao": doc["duracao"], "inicio_musica": doc["musica_inicio"]}
        num, den = fps_de(doc)
        fps = next((k for k, v in FPS_SAIDA.items() if v == (num, den)), "30")
        # tantas cenas com 3 takes quantas há agora, inclusive as que você juntou à mão
        trios = max(sum(1 for p in doc["planos"] if p.get("faixas")), 0 if doc.get("editado") else int(op.get("trios", 0)))
        return montar_plano(ctx.pasta, doc["formato"], musica, pedido["duracao"], pedido.get("inicio_musica"),
                            float(op.get("rampa", 1.0)), None if op.get("lento_auto") else float(op.get("lento", 1.0)),
                            doc["plano_min"],
                            doc["plano_max"], op.get("modo", "fixo"), "nova", doc.get("ordem_takes", "musica"),
                            bool(op.get("normalizar", True)), rascunho_atual or doc, fps,
                            bool(op.get("conform", False)), bool(op.get("camera_lenta", "fps" in op)),
                            doc.get("recorte"), bool(op.get("repetir", False)), bool(op.get("zoom_lento", True)), trios)
    rec = doc.get("recorte")
    novo = json.loads(json.dumps(doc))
    n_versao = proxima_versao(ctx.pasta, ctx.fmt, musica, rascunho_atual or doc, rec)
    slug, dir_trab, _ = _nomes(ctx.pasta, ctx.fmt, musica, n_versao, rec)
    rng = np.random.default_rng([n_versao, zlib.crc32(slug.encode()), 1])
    anteriores = _anteriores(_dir_formato(ctx.pasta, ctx.fmt, rec))
    usos = usos_anteriores(ctx.triagem["cenas"], [j for d, j in anteriores.items() if d != dir_trab])
    penal = penalidade_postadas(ctx.triagem["cenas"], ctx.pasta, dir_trab, rec)
    ids_travados = {q["cena"] for q in faixas.todas(travados)}
    idx_livres = [k for k, f in enumerate(fica) if not f]
    if not idx_livres:
        raise midia.ErroMidia("todos os planos estão travados ou são ilusões: não sobra nenhum para mudar")
    livres = [novo["planos"][k] for k in idx_livres]
    adjacente = [b == a + 1 for a, b in zip(idx_livres, idx_livres[1:])]
    cand = [c for c in ctx.cenas if c["id"] not in ids_travados] or ctx.cenas
    menor = min(p["dur_saida"] for p in livres)
    casar = doc.get("ordem_takes", "musica") != "voo"
    agito = agito_musica(ctx.m, doc["musica_inicio"], doc["musica_fim"]) if casar else None
    vistas = ctx.vistas or vista.Vistas(ctx.pasta / midia.PASTA_SAIDA / "triagem")
    ja = [c for q in faixas.todas(travados) if (c := _cena_atual(ctx, q))]
    dir_triagem = ctx.pasta / midia.PASTA_SAIDA / "triagem"
    try:
        rank = ranking(cand, menor, dir_triagem, rng, 1.0, usos, agito, penal, vistas, ja)
    except midia.ErroMidia:
        rank = ranking(ctx.cenas, 0.0, dir_triagem, rng, 1.0, usos, agito, penal, vistas, ja)
    fecha = casar and not fica[-1]
    cabem = [c for c in rank if _tela(c) >= livres[-1]["dur_saida"] + 0.1]
    escolhidas, fim = _selecionar(rank, len(livres), fecha, vistas, cabem, int(rng.integers(0, 3)))
    slots = [(p["musica_inicio"], p["musica_inicio"] + p["dur_saida"]) for p in livres]
    abre = not fica[0]
    drop = ritmo.drop_em(ctx.m, doc["musica_inicio"], doc["musica_fim"])
    ordem = _atribuir(escolhidas, slots, ctx.m, abre, int(rng.integers(0, 3)), rng, 1.0, adjacente, drop, fim,
                      peso_do_lugar(doc.get("ordem_takes")), vistas)
    gamas = gamas_normalizacao(ctx.triagem["cenas"]) if op.get("normalizar", True) else {}
    wbs = _wbs(ctx, op.get("normalizar", True))
    legendas = _legendas_por_cena({"planos": livres})
    juntos = [p["n"] for p in livres if p.get("faixas")]
    for p in livres:
        p["cena"], p["faixas"] = "", None  # o encaixe não deve evitar o pedaço da cena que saiu
        p.pop("evitar", None)
        p.pop("legenda", None)
    for p, c in zip(livres, ordem):
        _encaixar(ctx, novo, p, c, refazer_inicio=True)
        p["gama"] = round(gamas.get(c["id"], 1.0), 4)
        p["wb"] = wbs.get(c["id"])
        if leg := legendas.pop(c["id"], None):
            p["legenda"] = leg
    for n in juntos:   # a cena com 3 takes continua sendo uma, com outros takes (se ainda houver)
        try:
            juntar_takes(ctx, novo, n, rng, _descontos(usos, penal), da_casa=True)
        except midia.ErroMidia:
            pass
    novo.update(versao_montagem=n_versao, editado=True, usos_evitados=len(usos), postadas_evitadas=len(penal),
                planejado_em=datetime.now().isoformat(timespec="seconds"))
    for k in ("final", "renderizado_em", "postado", "id"):
        novo.pop(k, None)
    return novo


# --------------------------------------------------------------------------- filtros

def _expr_rampa(pico: float, L: float) -> str:
    """setpts para rampa 1x→pico→1x (velocidade linear no tempo do original), U = s desde o início."""
    H, a = L / 2, pico - 1
    U = "(T-STARTT)"
    sobe = f"{H:.4f}/{a:.4f}*log(1+{a:.4f}*{U}/{H:.4f})"
    desce = (f"{H:.4f}/{a:.4f}*log({pico:.4f})+{H:.4f}/{a:.4f}*"
             f"log({pico:.4f}/max({pico:.4f}-{a:.4f}*({U}-{H:.4f})/{H:.4f},0.5))")
    return f"if(lt({U},{H:.4f}),{sobe},{desce})/TB"


def _filtro_16x9(info: midia.InfoVideo, fmt: Formato, metodo: str) -> tuple[list[str], str]:
    if fmt.largura >= info.largura_exib:
        pre, vf = midia.entrada_completa(info, metodo)
    else:
        pre, vf, _ = midia.entrada_reduzida(info, fmt.largura, metodo)
    vf += (f",scale={fmt.largura}:{fmt.altura}:force_original_aspect_ratio=increase:flags=lanczos,"
           f"crop={fmt.largura}:{fmt.altura},setsar=1")
    return pre, vf


TITULO_MEIO = titulo.MEIO  # nome antigo


@dataclass
class Titulo:
    """Título do vídeo: textos, modelo (titulo.MODELOS) e os arquivos de texto que o drawtext lê."""
    texto: str | None = None
    subtitulo: str | None = None
    modelo: str = "minimo"
    arquivos: dict | None = None

    def linhas(self, fmt: Formato) -> list[titulo.Linha]:
        if not self.texto:
            return []
        return titulo.layout(self.modelo, fmt.largura, fmt.altura, self.texto, self.subtitulo)

    def preparar(self, dir_trab: Path, fmt: Formato) -> None:
        """Grava cada linha (já em maiúsculas/espaçada, conforme o modelo) num arquivo de texto."""
        self.arquivos = {}
        for ln in self.linhas(fmt):
            arq = dir_trab / f"{ln.campo}.txt"
            arq.write_text(ln.texto, encoding="utf-8")
            self.arquivos[ln.campo] = arq


def _drawtext(t: Titulo, fmt: Formato, offset: float, dur: float) -> list[str]:
    """drawtext do título para um plano que começa em `offset` no vídeo final."""
    if not t.texto or not t.arquivos:
        return []
    return titulo.drawtext(t.modelo, t.linhas(fmt), t.arquivos, offset, dur, cor.escapar_caminho)


def _timescale(fps: tuple[int, int]) -> int:
    """Escala de tempo do MP4 de cada plano (igual em todos, para juntar sem recodificar)."""
    num, den = fps
    return num if den == 1001 else num * 1000


FOLGA_FIM = 0.2   # s que um plano no fim do arquivo pode completar repetindo o último quadro


def contar_quadros(video: Path) -> int:
    """Quadros de um MP4 sem decodificar (~60 ms por plano)."""
    r = subprocess.run(["ffprobe", "-v", "error", "-count_packets", "-select_streams", "v:0", "-show_entries",
                        "stream=nb_read_packets", "-of", "default=nw=1:nk=1", str(video)], capture_output=True, text=True)
    try:
        return int(r.stdout.strip().splitlines()[0])
    except (ValueError, IndexError):
        return 0


def _entrada_do_plano(info: midia.InfoVideo, p: Plano, fmt: Formato, pv: dict | None, metodo: str,
                      lado_maior: int | None, fps: tuple[int, int]) -> tuple[list[str], str, str]:
    """(args antes do -i, filtros até o fps, filtros logo depois dele) que põem o take no formato da saída, em
    yuv420p. Os de depois são o movimento: zoom lento, recorte que anda e horizonte nivelado."""
    saida = (fmt.largura, fmt.altura)
    if fmt.recortado and not info.vertical:
        if lado_maior:
            pre, vf, (W, H) = midia.entrada_reduzida(info, lado_maior, metodo)
        else:
            pre, vf = midia.entrada_completa(info, metodo)
            W, H = info.largura_exib, info.altura_exib
        if cam := movimento.caminho((pv or {}).get("pontos"), p, fps[0] / fps[1], W):
            antes, depois = movimento.filtro_caminho(cam, p.zoom, p.quadros, W, H,
                                                     vertical.largura_recorte(W, H, *saida), *saida, p.giro)
            return pre, f"{vf},{antes},format=yuv420p", depois
    mexe = bool(p.zoom or p.giro)
    le = movimento.tamanho(info, *saida) if mexe and not lado_maior else saida
    if fmt.recortado:
        pre, vf = vertical.filtro_vertical(info, pv, p.inicio_fonte, metodo, None, "yuv420p", le, lado_maior)
    else:
        pre, vf = _filtro_16x9(info, replace(fmt, largura=le[0], altura=le[1]), metodo)
        vf += ",format=yuv420p"
    return pre, vf, movimento.filtro_zoom(p.zoom, p.quadros, *saida, p.giro) if mexe else ""


def _entrada_da_faixa(info: midia.InfoVideo, p: Plano, w: int, h: int, metodo: str,
                      pv: dict | None = None) -> tuple[list[str], str, str]:
    """Como `_entrada_do_plano`, para um dos takes de uma cena com 3: já lido no tamanho da faixa (três 4K abertos ao
    mesmo tempo não cabem na memória), cobrindo a faixa toda. Centrado; de um take vertical, a tira da altura que o
    enquadramento `pv` da cena diz (sem ele, a do meio)."""
    lw, lh = movimento.tamanho(info, w, h) if p.giro else (w, h)
    W, H = info.largura_exib, info.altura_exib
    pre, vf, _ = midia.entrada_reduzida(info, math.ceil(max(W, H) * max(lw / W, lh / H)), metodo)
    onde = ""
    if pv and H * lw > W * lh:   # sobra altura: a tira escolhida (o ffmpeg ainda segura o y dentro do quadro)
        onde = f":(iw-ow)/2:'{vertical.expr_recorte(pv, p.inicio_fonte, round(H * lw / W), lh)}'"
    vf += (f",scale={lw}:{lh}:force_original_aspect_ratio=increase:flags=lanczos,crop={lw}:{lh}{onde},setsar=1,"
           "format=yuv420p")
    return pre, vf, movimento.filtro_zoom(None, p.quadros, w, h, p.giro) if p.giro else ""


def _entrada_da_ilusao(info: midia.InfoVideo, p: Plano, lt: ilusoes.Leitura, metodo: str) -> tuple[list[str], str, str]:
    """Como `_entrada_do_plano`, para o pedaço do take que a ilusão mostra (só as linhas dela), já no tamanho final."""
    x, y, jw, jh = lt.janela
    de, ate = lt.linhas
    W, H = info.largura_exib, info.altura_exib
    pre, vf, (W, H) = midia.entrada_reduzida(info, math.ceil(max(W, H) * min(1.0, max(lt.w / (jw * W), lt.h / (jh * H)))), metodo)
    cw, ch = max(2, min(W, round(jw * W))), max(2, min(H, round(jh * H * (ate - de) / lt.h)))
    cx, cy = round(x * W), round((y + jh * de / lt.h) * H)
    corta = (f"crop={cw}:{ch}:{max(0, min(W - cw, cx))}:{max(0, min(H - ch, cy))}:exact=1,"
             f"scale={lt.w}:{ate - de}:flags=lanczos,setsar=1")
    if not p.giro:
        return pre, f"{vf},{corta},format=yuv420p", ""
    return pre, f"{vf},format=yuv420p", f"{movimento.filtro_zoom(None, p.quadros, W, H, p.giro)},{corta}"


def _filtros_do_take(info: midia.InfoVideo, p: Plano, entrada: tuple[list[str], str, str], trat: cor.Tratamento | None,
                     inter: str, fps: tuple[int, int], vinheta: bool = True) -> tuple[list[str], str]:
    """(args do take até o -i, filtros do tamanho até a cor) de um take do plano."""
    pre, vf, anda = entrada
    if p.rampa > 1:
        vf += f",setpts='{_expr_rampa(p.rampa, p.dur_fonte)}'"
    elif p.fator < 0.999:  # câmera lenta / conform: cada segundo do original ocupa 1/fator na tela
        vf += f",setpts=(PTS-STARTPTS)/{p.fator:.6f}"
    else:
        vf += ",setpts=PTS-STARTPTS"
    vf += f",fps={fps[0]}/{fps[1]}"
    vf += f",tpad=stop_mode=clone:stop_duration={FOLGA_FIM}"  # faltou um nada no fim: repete o último quadro
    vf += f",{anda}" if anda else ""
    # D-Log M/HLG -> Rec.709 antes de tudo; depois brilho, balanço de branco, LUT e look
    vf += "," + cor.cadeia_cor(trat, p.gama, inter, perfil_cor.filtro_de(info), p.wb, vinheta)
    return [*pre, "-ss", f"{p.inicio_fonte:.3f}", "-t", f"{p.dur_fonte + 0.4:.3f}", "-i", str(info.caminho)], vf


def arranjo_da_ilusao(pasta: Path, p: Plano, fmt: Formato, graus: list[float | None] | None = None) -> dict:
    """Onde cada take da ilusão entra na tela (ilusoes.arranjo), pelo céu do trecho usado. `graus`: a inclinação da câmera
    anotada na cena de cada um, para quando a telemetria não estiver mais no cache."""
    medidas, aspectos = [], []
    for q, g in zip(partes(p), graus or [None] * 2):
        info = midia.probe(midia.caminho_take(pasta, q.arquivo))
        W, H = info.largura_exib, info.altura_exib
        m = ilusoes.medir(pasta, q.arquivo, q.inicio_fonte, q.inicio_fonte + q.dur_fonte, g)
        w, h = (fmt.largura, fmt.altura) if p.ilusao["tipo"] == "virada" else (W, H)   # onde o giro é aplicado
        medidas.append(ilusoes.nivelada(m, q.giro, w, h))
        aspectos.append(W / H)
    return ilusoes.arranjo(p.ilusao, medidas, aspectos, fmt.largura, fmt.altura, p.dur_saida)


def _renderizar_ilusao(pasta: Path, p: Plano, fmt: Formato, pv: dict | None, trats: list[cor.Tratamento | None],
                       extras: list[str], inter: str, enc_args: tuple[str, list[str], str], lado_maior: int | None,
                       fps: tuple[int, int], destino: Path, avisa=None) -> tuple[int, bytes]:
    """(código do ffmpeg, mensagens) da ilusão gravada em `destino`. O escurecimento das bordas do look entra depois da
    montagem, na tela inteira."""
    _, args, pix = enc_args
    fps_v = fps[0] / fps[1]
    pv = pv or {}
    arr = pv.get("ilusao") or arranjo_da_ilusao(pasta, p, fmt)
    comp = ilusoes.compositor(arr, fmt.largura, fmt.altura, fps_v)
    fontes = []
    for q, lt, t, pq in zip(partes(p), comp.leituras, trats, pv.get("faixas") or [None] * 2):
        info = girar.info_girada(midia.probe(midia.caminho_take(pasta, q.arquivo)), (pq or {}).get("girado") if lt.janela is None else 0)
        metodo = midia.decodificador_para(info)
        entrada = _entrada_do_plano(info, q, fmt, pq, metodo, lado_maior, fps) if lt.janela is None else \
            _entrada_da_ilusao(info, q, lt, metodo)
        a, vf = _filtros_do_take(info, q, entrada, t, "bgr24", fps, vinheta=False)
        de, ate = lt.linhas
        fontes.append(ilusoes.Fonte(a, vf, lt.w, ate - de, max(1, min(p.quadros, round((q.tela or p.dur_saida) * fps_v))),
                                    round(q.atraso * fps_v)))
    angulo = cor.vinheta_de(trats[0])
    vf = (f"format=gbrp,vignette=angle={angulo:.5f}," if angulo else "") + cor._para_yuv(inter)
    for e in extras:
        vf += e if e.startswith("[") else "," + e
    try:
        with ilusoes.UMA_POR_VEZ:
            return ilusoes.gravar(fontes, comp, fmt.largura, fmt.altura, fps, p.quadros, f"{vf},format={pix}",
                                  [*args, "-video_track_timescale", str(_timescale(fps)), "-f", "mp4", str(destino)], avisa)
    except ilusoes.Acabou as e:
        q = partes(p)[e.qual]
        raise midia.ErroMidia(f"plano {p.n}: o take da cena {q.cena} acaba antes do fim do trecho (saíram {e.leu} de "
                              f"{fontes[e.qual].quadros} quadros). Troque a cena ou ajuste o trecho dela na Triagem") from None


SEM_MEMORIA = ilusoes.SEM_MEMORIA
ESPERA_MEMORIA = 5.0   # s antes de tentar de novo


def renderizar_plano(pasta: Path, p: Plano, fmt: Formato, plano_vert: dict | None,
                     trat: cor.Tratamento | list[cor.Tratamento | None] | None, destino: Path, extras: list[str], enc_args: tuple[str, list[str], str],
                     lado_maior: int | None = None, fps: tuple[int, int] = (FPS_NUM, FPS_DEN), avisa=None) -> None:
    """Um plano já no formato final. `extras` = filtros aplicados depois da cor (título, legenda, marca, fade);
    `lado_maior` = decodificar reduzido (prévia); `fps` = quadros por segundo da saída. Numa cena com 3 takes, `trat` é a
    lista com a cor de cada um, e eles saem empilhados numa passada só. Uma ilusão é montada aqui, quadro a quadro
    (ilusoes.py); `avisa` recebe quanto dela já foi (0 a 1)."""
    enc, args, pix = enc_args
    # cor sai em yuv 10 bits planar (drawtext/fade trabalham nele); converte para o encoder no fim
    inter = "yuv420p10le" if pix in ("p010le", "yuv420p10le") else "yuv420p"
    if p.ilusao:
        def rodar() -> tuple[int, bytes]:
            return _renderizar_ilusao(pasta, p, fmt, plano_vert, trat if isinstance(trat, list) else [trat] * len(partes(p)), extras,
                                      inter, enc_args, lado_maior, fps, destino, avisa)
        return _rodar_plano(rodar, p, enc, destino, 4)
    if p.faixas:
        takes, cadeias = [], []
        pvs = (plano_vert or {}).get("faixas") or [None] * faixas.QUANTAS
        for k, (q, t, h) in enumerate(zip(partes(p), trat or [None] * faixas.QUANTAS, faixas.alturas(fmt.altura))):
            info = girar.info_girada(midia.probe(midia.caminho_take(pasta, q.arquivo)), (pvs[k] or {}).get("girado"))
            entrada = _entrada_da_faixa(info, q, fmt.largura, h, midia.decodificador_para(info), pvs[k])
            a, v = _filtros_do_take(info, q, entrada, t, inter, fps)
            takes += a
            cadeias.append(f"[{k}:v]{v}[faixa{k}]")
        # shortest: um take que acaba antes encurta o plano, e a contagem de quadros lá embaixo avisa
        vf = ";".join(cadeias) + ";" + "".join(f"[faixa{k}]" for k in range(len(cadeias))) \
            + f"vstack=inputs={len(cadeias)}:shortest=1"
    else:
        info = girar.info_girada(midia.probe(midia.caminho_take(pasta, p.arquivo)), (plano_vert or {}).get("girado"))
        entrada = _entrada_do_plano(info, p, fmt, plano_vert, midia.decodificador_para(info), lado_maior, fps)
        takes, vf = _filtros_do_take(info, p, entrada, trat, inter, fps)

    for e in extras:  # a legenda e a marca d'água começam com um rótulo ([a];movie=...): sem vírgula antes
        vf += e if e.startswith("[") else "," + e
    vf += f",format={pix}"
    filtro = ["-filter_complex", f"{vf}[tela]", "-map", "[tela]"] if p.faixas else ["-vf", vf]
    cmd = ["ffmpeg", "-v", "error", "-y", "-nostdin", *takes, *filtro, "-frames:v", str(p.quadros),
           "-an", *args, "-video_track_timescale", str(_timescale(fps)), "-f", "mp4", str(destino)]

    def rodar_ffmpeg() -> tuple[int, bytes]:
        r = subprocess.run(cmd, capture_output=True)
        return r.returncode, r.stderr
    _rodar_plano(rodar_ffmpeg, p, enc, destino)


def _rodar_plano(rodar: Callable[[], tuple[int, bytes]], p: Plano, enc: str, destino: Path, tentativas: int = 2) -> None:
    """Roda o render de um plano, insiste se faltar memória e confere o que saiu."""
    codigo, dito = rodar()
    for k in range(1, tentativas):  # costuma ser um aperto passageiro: 4K usa mais de 1 GB
        if codigo == 0 or SEM_MEMORIA not in dito:
            break
        time.sleep(k * ESPERA_MEMORIA)
        codigo, dito = rodar()
    if codigo != 0:
        destino.unlink(missing_ok=True)  # não deixa arquivo pela metade
        if SEM_MEMORIA in dito:
            raise midia.ErroMidia(f"faltou memória no computador para a cena {nome_das_cenas(p)}: feche programas pesados (o "
                                  "navegador com muitas abas, por exemplo) e rode de novo. O que já ficou pronto é aproveitado")
        raise midia.ErroMidia(f"falha no plano {p.n} ({nome_das_cenas(p)}, {enc}): {dito.decode(errors='replace')[-900:]}")
    # o ffmpeg não reclama quando o trecho passa do fim do arquivo: só grava menos quadros
    n = contar_quadros(destino)
    if n < p.quadros:
        destino.unlink(missing_ok=True)
        raise midia.ErroMidia(f"plano {p.n} ({nome_das_cenas(p)}): {'um dos takes' if p.faixas else p.arquivo} acaba antes do fim do trecho (saíram {n} de "
                              f"{p.quadros} quadros). Troque a cena ou ajuste o trecho dela na Triagem")


# --------------------------------------------------------------------------- áudio e junção

FADE_NO_FIM = 4.5       # s, no máximo, da saída da música por baixo do encerramento


def audio_final(musica: Path, m_ini: float, dur: float, destino: Path, lufs: float = -14.0,
                fade: float | None = None, antes: float = 0.0, depois: float = 0.0) -> dict:
    """Trecho da música com fades e loudness normalizado em 2 passadas (padrão Instagram/YouTube). `fade`
    = fade de saída (s); padrão: o de ritmo.fade_audio (1,5 s). `antes`/`depois`: segundos de vinheta de
    abertura/encerramento — a música começa antes (os cortes continuam na batida) e segue por baixo do
    encerramento, que leva o fade."""
    fade = ritmo.fade_audio(None, dur) if fade is None else max(0.02, min(float(fade), dur / 2))
    total = antes + dur + depois
    if depois > 0:
        fade = max(fade, min(depois + 0.5, FADE_NO_FIM, total / 2))    # final comprido: a música segue e só baixa no fim
    ini = m_ini - antes
    atraso = max(0.0, -ini)
    ini = max(0.0, ini)
    pre = f"adelay={int(round(atraso * 1000))}:all=1," if atraso > 0.001 else ""
    base = (f"{pre}afade=t=in:st={atraso:.3f}:d=0.03,apad,atrim=0:{total:.3f},"
            f"afade=t=out:st={total - fade:.3f}:d={fade:.3f}")
    alvo = f"I={lufs}:TP=-1.5:LRA=11"
    entrada = ["-ss", f"{ini:.3f}", "-t", f"{total - atraso:.3f}", "-i", str(musica)]
    # -vn: a capa embutida num MP3 é uma faixa de vídeo, que não pode ir para o arquivo de áudio
    r = subprocess.run(["ffmpeg", "-v", "info", "-nostdin", *entrada, "-vn",
                        "-af", f"{base},loudnorm={alvo}:print_format=json", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    blocos = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", r.stderr)
    if not blocos:
        raise midia.ErroMidia(f"falha ao medir o volume da música: {r.stderr[-400:]}")
    med = json.loads(blocos[-1])
    ln = (f"loudnorm={alvo}:measured_I={med['input_i']}:measured_TP={med['input_tp']}:"
          f"measured_LRA={med['input_lra']}:measured_thresh={med['input_thresh']}:"
          f"offset={med['target_offset']}:linear=true")
    # o AAC cria picos acima do que o loudnorm entregou (um dos vídeos saiu com +0,8 dB): mede depois de
    # comprimir e, se passou do limite, refaz com um limitador abaixo dele
    teto, medido = None, {}
    for _ in range(4):
        lim = "" if teto is None else (f",alimiter=limit={10 ** (teto / 20):.4f}:attack=5:release=60:"
                                       f"level=0:asc=1")
        r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-nostdin", *entrada, "-vn", "-af",
                            f"{base},{ln}{lim},aresample=48000", "-c:a", "aac", "-b:a", "256k", "-ac", "2",
                            "-f", "mp4", str(destino)], capture_output=True)
        if r.returncode != 0:
            raise midia.ErroMidia(f"falha no áudio: {r.stderr.decode(errors='replace')[-400:]}")
        medido = revisao.medir_audio(destino)
        pico = medido.get("pico")
        if pico is None or pico <= revisao.PICO_MAX:
            break
        teto = (revisao.PICO_MAX - 0.5 if teto is None else teto) - (pico - revisao.PICO_MAX) - 0.2
        teto = max(teto, -12.0)
    return {"lufs_original": float(med["input_i"]), "lufs_final": lufs,
            "lufs_medido": medido.get("lufs"), "pico": medido.get("pico"),
            "limitador_db": round(teto, 2) if teto is not None else None}


def _linha_concat(c: Path) -> str:
    return "file '" + c.resolve().as_posix().replace("'", "'\\''") + "'\n"


def juntar(dir_trab: Path, clipes: list[Path], audio: Path, dur: float, destino: Path,
           id_video: str | None = None) -> None:
    lista = dir_trab / "lista.txt"
    lista.write_text("".join(_linha_concat(c) for c in clipes), encoding="utf-8")
    cmd = ["ffmpeg", "-v", "error", "-y", "-nostdin", "-f", "concat", "-safe", "0", "-i", str(lista),
           "-i", str(audio), "-map", "0:v", "-map", "1:a", "-c", "copy", "-t", f"{dur:.3f}",
           *(["-metadata", f"comment={finais.PREFIXO}{id_video}"] if id_video else []),
           "-movflags", "+faststart", "-f", "mp4", str(destino)]
    r = subprocess.run(cmd, capture_output=True)
    lista.unlink(missing_ok=True)
    if r.returncode != 0:
        raise midia.ErroMidia(f"falha ao juntar: {r.stderr.decode(errors='replace')[-800:]}")


def capa(video: Path, t: float, destino: Path, largura: int) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.3f}", "-i", str(video), "-frames:v", "1",
                    "-vf", f"scale={largura}:-2:flags=lanczos", "-q:v", "2", str(destino)], capture_output=True)


def _quadro_png(video: Path, t: float, largura: int):
    from PIL import Image
    r = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{max(0.0, t):.3f}", "-i", str(video),
                        "-frames:v", "1", "-vf", f"scale={largura}:-2:flags=lanczos", "-f", "image2pipe",
                        "-c:v", "png", "-"], capture_output=True)
    if r.returncode != 0 or not r.stdout:
        return None
    import io
    return Image.open(io.BytesIO(r.stdout)).convert("RGB")


def _livre_de_legenda(p: Plano, legendas: list[legenda.Trecho] | None) -> float | None:
    """Instante do vídeo perto do meio do plano em que nenhuma legenda está na tela, ou None."""
    meio, fim = p.inicio_saida + p.dur_saida / 2, p.inicio_saida + p.dur_saida - 0.05
    na_tela = [tr for tr in legendas or [] if tr.inicio < fim + 0.05 and tr.fim > p.inicio_saida]
    for t in (meio, *(tr.fim + 0.05 for tr in na_tela)):
        if p.inicio_saida <= t <= fim and not any(tr.inicio <= t < tr.fim for tr in na_tela):
            return t
    return None


def plano_da_capa(planos: list[Plano], cenas: list[dict] | None, evitar_ate: float = 0.0,
                  legendas: list[legenda.Trecho] | None = None) -> int:
    """Índice do plano que vira capa (EN2): nota, ponto de interesse, foco e cor/contraste da cena, pela
    posição entre os planos do vídeo. Fora o último (escurece) e, se possível, os que têm título ou legenda do começo
    ao fim."""
    if len(planos) == 1:
        return 0
    por_id = {c["id"]: c for c in cenas or []}
    met = [(por_id.get(p.cena) or {}).get("metricas", {}) for p in planos]
    nota = _rank01([p.nota for p in planos])
    inter = _rank01([m.get("interesse") or 0 for m in met])
    foco = _rank01([m.get("foco") or 0 for m in met])
    cor_ = _rank01([(m.get("cor") or 0) * (m.get("contraste") or 0) for m in met])
    pont = 0.35 * nota + 0.25 * inter + 0.2 * foco + 0.2 * cor_
    for k, p in enumerate(planos):
        if k == len(planos) - 1:
            pont[k] -= 2
        if p.inicio_saida < evitar_ate or _livre_de_legenda(p, legendas) is None:
            pont[k] -= 0.5
        if p.rampa > 1:
            pont[k] -= 0.1
        # três imagens pequenas não seguram uma capa, nem o meio de uma virada: só se não houver outra
        if (p.ilusao or {}).get("tipo") == "virada" or (p.faixas and not p.ilusao):
            pont[k] -= 1.5
    return int(np.argmax(pont))


CAPA_BASE, CAPA_NORMAL = "capa_base.jpg", "capa_normal.jpg"   # na pasta da versão em _saida, com o storyboard.jpg


def _quadro_da_capa(planos: list[Plano], cenas: list[dict] | None, fmt: Formato, video: Path, limpos: dict[int, Path],
                    tit: Titulo, antes: float, legendas: list[legenda.Trecho] | None, k: int | None = None,
                    direto=None):
    """(quadro, informações, já tem o título escrito?) do plano que vira capa — `k`, ou o melhor. `direto(k)` tira o
    quadro do take quando não há o plano limpo."""
    largura = fmt.largura if fmt.largura <= 1080 else 1280
    jn = titulo.janela(tit.modelo)
    legendas = [tr for tr in legendas or [] if tr.n is not None]     # a abertura é o título
    if k is None:
        k = plano_da_capa(planos, cenas, jn.fim if tit.texto else 0.0, legendas)
    p = planos[k]
    img, limpo, ja_escrito = None, False, False
    if k in limpos and limpos[k].exists():
        img = _quadro_png(limpos[k], p.dur_saida / 2, largura)
    elif direto:
        img = direto(k)
    limpo = img is not None
    if img is None:  # sem o plano limpo: o quadro do vídeo final (já com a marca d'água)
        t = _livre_de_legenda(p, legendas) or p.inicio_saida + p.dur_saida / 2
        if tit.texto and t < jn.fim:  # o vídeo tem o título aqui: pega depois dele, se o plano deixar
            t = min(p.inicio_saida + p.dur_saida - 0.05, jn.fim + 0.05)
        ja_escrito = bool(tit.texto) and t < jn.fim
        img = _quadro_png(video, antes + t, largura)
    return img, {"plano": p.n, "cena": p.cena, "limpo": limpo}, ja_escrito


def _quadro_do_take(pasta: Path, p: Plano, fmt: Formato, trat: cor.Tratamento | None, modo: str, dir_tmp: Path):
    """O quadro do meio do plano, com o recorte e a cor dele, sem título, legenda nem marca d'água. None se não der."""
    um = replace(p, inicio_fonte=p.inicio_fonte + p.dur_fonte / 2, dur_fonte=0.2, quadros=1, rampa=1.0, fator=1.0, zoom=None, tela=0.0,
                 faixas=[{**q, "inicio_fonte": q["inicio_fonte"] + q["dur_fonte"] / 2, "dur_fonte": 0.2, "fator": 1.0}
                         for q in p.faixas] if p.faixas else None)
    enc = ("libx264", ["-c:v", "libx264", "-preset", "veryfast", "-crf", "6", *midia._cauda("libx264")], "yuv420p")
    arq = dir_tmp / f"capa{SUFIXO_TMP}.mp4"
    try:
        renderizar_plano(pasta, um, fmt, _enquadramentos(pasta, fmt, [p], modo)[0], cores_dos_planos(pasta, [p], trat)[0],
                         arq, [], enc)
        return _quadro_png(arq, 0, fmt.largura if fmt.largura <= 1080 else 1280)
    except (OSError, midia.ErroMidia):
        return None
    finally:
        arq.unlink(missing_ok=True)


def capa_inteligente(planos: list[Plano], cenas: list[dict] | None, fmt: Formato, video: Path,
                     limpos: dict[int, Path], tit: Titulo, mc: marca.Marca | None, antes: float,
                     destino: Path, legendas: list[legenda.Trecho] | None = None, obra: Path | None = None,
                     direto=None) -> dict:
    """Capa (EN2): o melhor quadro do vídeo — tirado do plano limpo ou direto do take, sem título nem marca —
    com o título no modelo escolhido e a marca d'água, desenhados por cima. Em `obra` ficam o quadro sem nada e esta
    capa, para `trocar_capa` pôr e tirar a linha azul sem gerar o vídeo de novo."""
    img, info, ja_escrito = _quadro_da_capa(planos, cenas, fmt, video, limpos, tit, antes, legendas, direto=direto)
    if img is None:
        return {}
    if obra is not None:
        img.save(obra / CAPA_BASE, quality=95)
    if tit.texto and not ja_escrito:
        img = titulo.desenhar(img, tit.modelo, tit.texto, tit.subtitulo)
    if mc and info["limpo"]:
        img = marca.aplicar_pil(img, mc)
    img.save(destino, quality=92)
    if obra is not None:
        shutil.copyfile(destino, obra / CAPA_NORMAL)
    return info


def aceita_linha(formato: str | None) -> bool:
    """A linha azul é para a grade do perfil: só nos formatos de Reels e feed."""
    return bool(formato in FORMATOS and FORMATOS[formato].recortado)


def trocar_capa(pasta: Path, dir_versao: Path, video: Path, destino: Path, com_linha: bool,
                clique: tuple[float, float] | None = None, nome: str | None = None) -> dict:
    """Refaz a capa de um vídeo pronto com a linha azul (artes.capa) ou sem ela, e guarda a escolha no montagem.json.
    `clique`: ponto da capa que está na tela, de 0 a 1, onde a volta deve ficar. `nome`: o que vai embaixo da linha
    ("" = nada); None mantém o escolhido antes ou, sem escolha, o lugar do título. Devolve j["capa"]."""
    from PIL import Image

    from . import artes

    j = projeto.ler_json(dir_versao / "montagem.json") or {}
    if com_linha and not aceita_linha(j.get("formato")):
        raise midia.ErroMidia("a linha azul é só para os formatos de Reels e feed")
    fmt, info = FORMATOS[j["formato"]], dict(j.get("capa") or {})
    antiga = info.get("linha") or info.get("linha_guardada") or {}
    obra = _dir_obra(pasta, dir_versao)
    obra.mkdir(parents=True, exist_ok=True)
    base, normal = obra / CAPA_BASE, obra / CAPA_NORMAL
    if not info.get("linha") and destino.is_file():        # a capa na pasta de prontos é a normal: guarda antes de trocar
        shutil.copyfile(destino, normal)
    if (com_linha and not base.is_file()) or (not com_linha and not normal.is_file()):
        # vídeo de antes desta opção, ou a _saida foi apagada: o quadro sai do próprio vídeo
        planos = [plano_de(p) for p in j.get("planos", [])]
        if not planos or not video.is_file():
            raise midia.ErroMidia("não achei o quadro da capa: gere o vídeo de novo")
        tit = Titulo(j.get("titulo"), j.get("subtitulo"), j.get("modelo_titulo") or "minimo")
        legendas, _ = legenda.do_video(pasta, j["planos"], float(j["duracao"]), tit.texto, tit.subtitulo, tit.modelo)
        k = next((i for i, p in enumerate(planos) if p.n == info.get("plano")), None)
        antes = float(((j.get("vinheta") or {}).get("abertura") or {}).get("duracao") or 0)
        img, novo, ja_escrito = _quadro_da_capa(planos, None, fmt, video, {}, tit, antes, legendas, k)
        if img is None:
            raise midia.ErroMidia("não consegui ler o vídeo para fazer a capa")
        info = {**info, **novo}
        img.save(base, quality=95)
        if not normal.is_file():
            if tit.texto and not ja_escrito:
                img = titulo.desenhar(img, tit.modelo, tit.texto, tit.subtitulo)
            img.save(normal, quality=92)
    tmp = destino.with_name(destino.stem + f"{SUFIXO_TMP}.jpg")
    if com_linha:
        with Image.open(base) as im:
            foto = im.convert("RGB")
        if clique is not None:
            x, y = artes.ponto_na_foto(*clique, antiga.get("janela") if info.get("linha") else None, *foto.size)
        elif "x" in antiga:
            x, y = antiga["x"], antiga["y"]
        else:
            x, y = artes.sugerir(foto)
        escrito = antiga.get("nome") if nome is None else nome.strip()[:60]
        # marca d'água já no quadro (vídeo de antes desta opção): sem aproximar, ou ela sairia cortada
        limite = 1.0 if j.get("marca") and not info.get("limpo") else artes.APROXIMA
        img, janela = artes.capa(foto, artes.nome_do_titulo(j.get("titulo")) if escrito is None else escrito, x, y, limite)
        img.save(tmp, quality=93, subsampling=0)
        info.update(linha={"x": round(x, 4), "y": round(y, 4), "nome": escrito, "janela": [round(v, 4) for v in janela]})
        info.pop("linha_guardada", None)
    else:
        shutil.copyfile(normal, tmp)
        info.update(linha=None, linha_guardada=antiga or None)     # religar devolve a volta ao mesmo lugar
    try:
        finais.trocar_arquivo(tmp, destino)
    except PermissionError as e:
        tmp.unlink(missing_ok=True)
        raise midia.ErroMidia("a capa está aberta em outro programa: feche e tente de novo") from e
    j["capa"] = info
    projeto.gravar_json(dir_versao / "montagem.json", j)
    return info


def storyboard(planos: list[Plano], video: Path, fmt: Formato, destino: Path, titulo: str) -> None:
    from PIL import Image, ImageDraw

    from .contato import BRANCO, CINZA, FUNDO, _fonte, _nome_curto

    vert = fmt.recortado
    TW, TH = (216, round(216 * fmt.altura / fmt.largura / 2) * 2) if vert else (384, 216)
    M, COLS = 12, 6 if vert else 4
    linhas = (len(planos) + COLS - 1) // COLS
    folha = Image.new("RGB", (M + COLS * (TW + M), 70 + linhas * (TH + 64 + M)), FUNDO)
    d = ImageDraw.Draw(folha)
    d.text((M, 14), titulo, font=_fonte(22, True), fill=BRANCO)
    f_id, f_txt = _fonte(15, True), _fonte(13)
    for k, p in enumerate(planos):
        lin, col = divmod(k, COLS)
        x, y = M + col * (TW + M), 70 + lin * (TH + 64 + M)
        t = p.inicio_saida + p.dur_saida / 2
        r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", str(video), "-frames:v", "1",
                            "-vf", f"scale={TW}:{TH}", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"], capture_output=True)
        if len(r.stdout) == TW * TH * 3:
            folha.paste(Image.frombytes("RGB", (TW, TH), r.stdout), (x, y))
        papel = p.papel or ("gancho" if k == 0 else "")
        d.text((x, y + TH + 4), f"{p.n:02d} · {nome_das_cenas(p)}" + (f"  ({papel})" if papel else ""), font=f_id, fill=BRANCO)
        d.text((x, y + TH + 24), f"{ilusoes.TIPOS[p.ilusao['tipo']].nome if p.ilusao else '3 takes juntos' if p.faixas else f'{_nome_curto(p.arquivo)} {p.inicio_fonte:.1f}s'} · {p.dur_saida:.2f}s",
               font=f_txt, fill=CINZA)
        d.text((x, y + TH + 42), f"{p.velocidade} · nota {p.nota:.1f}", font=f_txt, fill=CINZA)
    folha.save(destino, quality=88)


# --------------------------------------------------------------------------- cache de planos

VERSAO_RENDER = 1      # mude quando a cadeia de filtros mudar: invalida o cache de planos
PASTA_CACHE = "cache_planos"
LIMITE_CACHE = 3.0e9   # bytes; acima disso apaga os planos usados há mais tempo
FOLGA_DISCO = 1.5e9    # ...e também quando o disco ficaria com menos que isso livre
PARALELO = 2           # planos renderizados ao mesmo tempo (no render final)
PARALELO_PREVIA = 3    # na prévia (540p, encoder no modo rápido) cabe mais um
SUFIXO_TMP = ".tmp"


def _dir_cache(pasta: Path) -> Path:
    return pasta / midia.PASTA_SAIDA / PASTA_CACHE


def assinatura(pasta: Path, p: Plano, fmt: Formato, pv: dict | None, trat: cor.Tratamento | list[cor.Tratamento | None] | None,
               enc_args: tuple[str, list[str], str], extras: dict | None, lado_maior: int | None,
               fps: tuple[int, int] = (FPS_NUM, FPS_DEN)) -> str:
    """Tudo o que muda os quadros de um plano renderizado. Mesma assinatura = mesmo arquivo."""
    if p.ilusao:
        arr = (pv or {}).get("ilusao") or arranjo_da_ilusao(pasta, p, fmt)
        cada = [[assinatura(pasta, q, fmt, pq, t, enc_args, None, lado_maior, fps), q.tela, q.atraso, cor.vinheta_de(t)]
                for q, pq, t in zip(partes(p), (pv or {}).get("faixas") or [None] * 2, trat if isinstance(trat, list) else [trat] * 2)]
        return hashlib.sha1(json.dumps({"ilusao": [ilusoes.VERSAO, arr, *cada], "extras": extras}, sort_keys=True,
                                       ensure_ascii=False).encode("utf-8")).hexdigest()[:24]
    if p.faixas:
        cada = [assinatura(pasta, q, replace(fmt, altura=h), pq, t, enc_args, None, lado_maior, fps)
                for q, pq, t, h in zip(partes(p), (pv or {}).get("faixas") or [None] * faixas.QUANTAS,
                                       trat or [None] * faixas.QUANTAS, faixas.alturas(fmt.altura))]
        return hashlib.sha1(json.dumps({"faixas": [faixas.VERSAO, *cada], "extras": extras}, sort_keys=True,
                                       ensure_ascii=False).encode("utf-8")).hexdigest()[:24]
    st = midia.caminho_take(pasta, p.arquivo).stat()
    lut = None
    if trat and trat.lut:
        lst = Path(trat.lut).stat()
        lut = [Path(trat.lut).name, lst.st_size, int(lst.st_mtime), trat.lut_intensidade]
    d = {
        "v": VERSAO_RENDER, "arq": p.arquivo, "tam": st.st_size, "mt": int(st.st_mtime),
        "ini": round(p.inicio_fonte, 3), "dur": round(p.dur_fonte, 3), "q": p.quadros, "rampa": p.rampa,
        **({"fator": round(p.fator, 4), "fps": list(fps)} if p.fator < 0.999 or fps != (FPS_NUM, FPS_DEN) else {}),
        "gama": round(p.gama, 4), "fmt": [fmt.largura, fmt.altura], "lado": lado_maior,
        "pv": {k: pv.get(k) for k in ("modo", "x", "pontos")} if pv else None,
        "cor": [trat.look, trat.intensidade, lut, *([trat.cubo.name] if trat.cubo else [])] if trat else None,
        "enc": [enc_args[0], enc_args[1], enc_args[2]], "extras": extras,
    }
    perfil = perfil_cor.de(midia.probe(midia.caminho_take(pasta, p.arquivo))) if _dez_bits_ou_hlg(midia.caminho_take(pasta, p.arquivo)) else "normal"
    if perfil != "normal":  # chaves novas só quando valem: o cache dos planos já feitos continua valendo
        d["perfil"] = [perfil, str(perfil_cor.lut_dlogm()) if perfil == "dlogm" else None]
    if not cor.neutro(p.wb):
        d["wb"] = [round(float(v), 4) for v in p.wb]
    if trat and trat.ajuste:   # o nome do .cube muda com a correção
        d["ajuste"] = trat.ajuste.name
    if p.zoom:
        d["zoom"] = [movimento.VERSAO, *p.zoom]
    if p.giro:
        d["giro"] = [movimento.VERSAO, p.giro]
    if fmt.recortado and len((pv or {}).get("pontos") or []) > 1:
        d["anda"] = movimento.VERSAO
    if (pv or {}).get("girado"):
        d["girado"] = pv["girado"]
    return hashlib.sha1(json.dumps(d, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:24]


def _dez_bits_ou_hlg(arq: Path) -> bool:
    try:
        info = midia.probe(arq)
    except midia.ErroMidia:
        return False
    return perfil_cor.dez_bits(info) or (info.transfer or "").lower() in ("arib-std-b67", "hlg") \
        or perfil_cor.forcado(arq.parent) is not None


def _no_cache(dir_cache: Path, chave: str, ext: str, gerar) -> tuple[Path, bool]:
    """(arquivo do cache, se já existia). `gerar(destino)` cria o arquivo quando falta."""
    arq = dir_cache / f"{chave}{ext}"
    if arq.exists() and arq.stat().st_size > 0:
        os.utime(arq)  # usado agora: fica por último na fila de limpeza
        return arq, True
    tmp = dir_cache / f"{chave}{SUFIXO_TMP}{ext}"
    tmp.unlink(missing_ok=True)
    gerar(tmp)
    os.replace(tmp, arq)
    return arq, False


def _vincular(origem: Path, destino: Path) -> None:
    """Hardlink (não ocupa espaço de novo); se o disco não deixar, copia."""
    destino.unlink(missing_ok=True)
    try:
        os.link(origem, destino)
    except OSError:
        shutil.copyfile(origem, destino)


def podar_cache(pasta: Path, limite: float = LIMITE_CACHE, manter: set[Path] | None = None,
                folga_disco: float = FOLGA_DISCO) -> int:
    """Apaga os planos em cache usados há mais tempo até o total ficar abaixo do `limite` e o disco ficar
    com pelo menos `folga_disco` bytes livres."""
    d = _dir_cache(pasta)
    if not d.is_dir():
        return 0
    manter = {m.resolve() for m in (manter or set())}
    arqs = sorted((f for f in d.iterdir() if f.is_file()), key=lambda f: f.stat().st_mtime)
    total = sum(f.stat().st_size for f in arqs)
    # arquivos com hardlink em clipes/ não liberam espaço ao sair do cache, mas também não contam duas vezes
    limite = min(limite, total + midia.espaco_livre(d) - folga_disco)
    apagados = 0
    for f in arqs:
        if total <= limite:
            break
        if f.resolve() in manter:
            continue
        total -= f.stat().st_size
        f.unlink(missing_ok=True)
        apagados += 1
    return apagados


# --------------------------------------------------------------------------- render

def _cenas_ou_nada(pasta: Path) -> list[dict]:
    try:
        return carregar_triagem(pasta)["cenas"]
    except midia.ErroMidia:
        return []


def cores_dos_planos(pasta: Path, planos: list[Plano], trat: cor.Tratamento | None) -> list:
    """A cor de cada plano: a do vídeo com o ajuste da cena dele, lido na hora do render. Numa cena com 3 takes, a lista
    com a de cada um."""
    ts = iter(cor_cena.dos_planos(pasta, [q for p in planos for q in partes(p)], trat, _cenas_ou_nada(pasta)))
    return [[next(ts) for _ in partes(p)] if p.faixas else next(ts) for p in planos]


def _cena_ou_trecho(tri: list[dict], p: Plano) -> dict:
    """A cena da triagem de onde vem o take, ou o trecho dele no mesmo formato (para achar o enquadramento guardado)."""
    return cena_do_plano(tri, asdict(p)) or {"id": p.cena, "arquivo": p.arquivo, "orientacao": p.orientacao,
                                            "inicio": p.inicio_fonte, "fim": p.inicio_fonte + p.dur_fonte}


def _enquadramentos(pasta: Path, fmt: Formato, planos: list[Plano], modo: str) -> list[dict | None]:
    """O recorte de cada plano (`_recortes`) e, numa ilusão, {"ilusao": onde cada take entra (ilusoes.arranjo), "faixas":
    os recortes dos takes de uma virada, que entram na tela inteira}."""
    comuns = iter(_recortes(pasta, fmt, [p for p in planos if not p.ilusao], modo))
    tri, out = _cenas_ou_nada(pasta) if any(p.ilusao for p in planos) else [], []
    for p in planos:
        if not p.ilusao:
            out.append(next(comuns))
            continue
        graus = [(_cena_ou_trecho(tri, q).get("metricas") or {}).get("gimbal_graus") for q in partes(p)]
        pvs = _recortes(pasta, fmt, partes(p), modo) if p.ilusao["tipo"] == "virada" else None
        out.append({"ilusao": arranjo_da_ilusao(pasta, p, fmt, graus), "faixas": pvs})
    return out


def _recortes(pasta: Path, fmt: Formato, planos: list[Plano], modo: str) -> list[dict | None]:
    """Recorte 9:16 de cada plano, lido na hora do render (um ajuste no passo 3 vale para o rascunho). Numa cena com 3
    takes, {"faixas": [um por take]}: só os verticais têm o que enquadrar (a tira da altura que aparece). O take que vai
    para a outra orientação girado, inteiro (girar.py), recebe {"modo": "girado", "girado": 90 ou -90}. No 16:9 só esse
    caso: o take vertical que entra deitado."""
    if not fmt.recortado:
        if not any(p.orientacao == "vertical" and not p.faixas for p in planos):
            return [None] * len(planos)
        existentes, tri = vertical.carregar_planos(projeto.arq_enquadramento(pasta)), _cenas_ou_nada(pasta)
        out16 = []
        for p in planos:
            c = _cena_ou_trecho(tri, p) if p.orientacao == "vertical" and not p.faixas else None
            g = girar.para(c, vertical.plano_da_cena(existentes, c), "horizontal") if c else 0
            out16.append({"modo": "girado", "girado": g} if g else None)
        return out16
    existentes = vertical.carregar_planos(projeto.arq_enquadramento(pasta))
    tri = _cenas_ou_nada(pasta)
    dir_cache = pasta / midia.PASTA_SAIDA / "triagem" / "cache"
    onde = girar.destino(fmt)
    out, calculados = [], {}
    for p in planos:
        if p.faixas:       # o horizontal entra quase inteiro na faixa; o vertical, girado ou na tira escolhida (ou na do meio)
            pvs = [None] * faixas.QUANTAS
            for k, q in enumerate(partes(p)):
                c = _cena_ou_trecho(tri, q)
                pv = vertical.plano_da_cena(existentes, c)
                if g := girar.para(c, pv, "horizontal"):
                    pvs[k] = {"modo": "girado", "girado": g}
                elif q.orientacao == "vertical":
                    pvs[k] = pv if pv and pv.get("modo") not in (None, "nativo") else None
            out.append({"faixas": pvs} if any(pvs) else None)
            continue
        c = _cena_ou_trecho(tri, p)
        pv = vertical.plano_da_cena(existentes, c)
        if g := girar.para(c, pv, onde):
            out.append({"modo": "girado", "girado": g})
            continue
        if pv is None or "modo" not in pv:     # sem plano, ou só com a escolha de girar: o automático
            if c["id"] not in calculados:
                calculados[c["id"]] = vertical.planejar(c, midia.probe(midia.caminho_take(pasta, p.arquivo)), dir_cache, modo)
            pv = calculados[c["id"]]
        out.append(pv)
    return out


def renderizar_montagem(pasta: Path, doc: dict, trat: cor.Tratamento | None, titulo_txt: str | None = None,
                        subtitulo: str | None = None, fade_final: float = 0.6, previa: bool = False,
                        paralelo: int = PARALELO, modelo_titulo: str = "minimo", com_marca: bool = True,
                        com_vinheta: bool = True, capa_linha: bool = True, final_tracado: str | None = None) -> Path:
    """Renderiza o plano `doc`. Só muda nele o número da versão, quando a que existe não pode ser refeita por
    cima (★ postada, renomeada por você ou aberta em outro programa): aí sai a próxima.
    Final: vídeo na pasta de vídeos prontos, planos limpos, storyboard, capa e montagem.json.
    `previa`: 540p no modo mais rápido do encoder, em _saida/planos/<formato>_previa.mp4.
    `com_marca`/`com_vinheta`: usar a marca d'água e a vinheta das Configurações (se houver). `capa_linha`: a capa com
    a linha azul da marca, nos formatos de Reels e feed (dá para trocar depois, em `trocar_capa`). `final_tracado`: termina com o traçado
    deste voo (o id dele, ou "auto") no lugar da vinheta de encerramento."""
    pasta = pasta.resolve()
    midia.exigir_ffmpeg()
    t0 = time.time()
    fmt = FORMATOS[doc["formato"]]
    musica = Path(doc["musica"])
    if not musica.is_file():
        raise midia.ErroMidia(f"música não encontrada: {musica}")
    planos = [plano_de(p) for p in doc["planos"]]
    if not planos:
        raise midia.ErroMidia("o plano não tem nenhum plano de imagem")
    tomadas = [q for p in planos for q in partes(p)]
    hiperlapse.refazer_faltando(pasta, [q.arquivo for q in tomadas])
    for q in tomadas:
        if not midia.caminho_take(pasta, q.arquivo).is_file():
            raise midia.ErroMidia(f"arquivo do plano {q.n} não encontrado: {q.arquivo}")
    dur = float(doc["duracao"])
    n_versao = int(doc.get("versao_montagem", 1))
    modo = doc.get("opcoes", {}).get("modo", "fixo")

    if previa:  # lado menor em 540 (9:16 -> 540x960, 4:5 -> 540x676, 16:9 -> 960x540)
        if fmt.recortado:
            fmt_r = replace(fmt, largura=540, altura=int(round(540 * fmt.altura / fmt.largura / 2)) * 2)
        else:
            fmt_r = replace(fmt, largura=int(round(540 * fmt.largura / fmt.altura / 2)) * 2, altura=540)
        lado = 1920 if fmt.recortado else None
        enc = midia.escolher_encoder("h264")
        enc_args = (enc, midia.args_rapido(enc), midia.pix_fmt_encoder(enc))
    else:
        fmt_r, lado = fmt, None
        enc_args = midia.args_entrega(fmt.perfil)

    rec = doc.get("recorte")
    dir_final = midia.PASTA_FINAIS
    dir_planos = projeto.arq_previa(pasta, fmt.nome, rec).parent
    limpar_temporarios(_dir_obra(pasta, _dir_formato(pasta, fmt, rec)), dir_final, pasta, dir_planos)
    _dir_cache(pasta).mkdir(parents=True, exist_ok=True)
    _, dir_trab, nome = _nomes(pasta, fmt, musica, n_versao, rec)

    def outra_versao(motivo: str) -> tuple[Path, str]:
        antiga, doc["versao_montagem"] = doc.get("versao_montagem", 1), proxima_versao(pasta, fmt, musica, doc, rec)
        print(f"AVISO: a versão {antiga} {motivo}; este vídeo sai como versão {doc['versao_montagem']}", flush=True)
        return _nomes(pasta, fmt, musica, doc["versao_montagem"], rec)[1:]

    if not previa and (motivo := _motivo_para_guardar(dir_trab, dir_final / f"{nome}.mp4")):
        dir_trab, nome = outra_versao(motivo)
    if previa:
        video = projeto.arq_previa(pasta, fmt.nome, rec)
        trab = dir_planos / f"previa{SUFIXO_TMP}"
    else:
        video = dir_final / f"{nome}.mp4"
        obra = _dir_obra(pasta, dir_trab)
        trab = obra.with_name(obra.name + SUFIXO_TMP)
    video_tmp = video.with_name(video.stem + SUFIXO_TMP + ".mp4")
    if trab.exists():
        shutil.rmtree(trab)
    trab.mkdir(parents=True)
    video.parent.mkdir(parents=True, exist_ok=True)

    marca_ = marca.configurada(pasta / midia.PASTA_SAIDA / "marca") if com_marca else None
    vinhetas = marca.configuradas(fps_de(doc), fmt.largura, fmt.altura) if com_vinheta else {}
    if final_tracado:
        vinhetas["encerramento"] = tracado.para_o_final(pasta, planos, final_tracado, titulo_txt, fps_de(doc))
    tit = Titulo(titulo_txt or None, subtitulo or None, modelo_titulo if modelo_titulo in titulo.MODELOS else "minimo")
    legendas, sem_tempo = legenda.do_video(pasta, doc["planos"], dur, tit.texto, tit.subtitulo, tit.modelo)
    if sem_tempo:
        print("AVISO: sem tempo para a legenda "
              + ", ".join(f"do plano {n:02d}" for n in sem_tempo) + ": ela não aparece no vídeo", flush=True)

    if not previa:
        cfg = midia.ENTREGA[fmt.perfil]
        estimado = dur * cfg["maximo"] * 1e6 / 8 * 2.2  # planos + final
        livre = midia.espaco_livre(trab)
        if estimado > livre - 1.0e9:
            shutil.rmtree(trab, ignore_errors=True)
            raise midia.ErroMidia(f"espaço insuficiente: ~{estimado / 1e9:.1f} GB necessários, "
                                  f"{livre / 1e9:.1f} GB livres")
    capa_antes = (projeto.ler_json_ou_nada(dir_trab / "montagem.json") or {}).get("capa") or {}
    try:
        usados, limpos = _renderizar_tudo(pasta, doc, fmt_r, planos, trat, tit, fade_final, trab, video_tmp,
                                          enc_args, lado, previa, modo, paralelo, video, t0, marca_, vinhetas, legendas)
        if previa:
            os.replace(video_tmp, video)
            shutil.rmtree(trab, ignore_errors=True)
        else:
            try:
                _publicar(pasta, trab, dir_trab, video_tmp, video)
            except PermissionError:
                dir_trab, nome = outra_versao("está aberta em outro programa")
                video = dir_final / f"{nome}.mp4"
                j = projeto.ler_json(trab / "montagem.json")
                j.update(final=str(video), versao_montagem=doc["versao_montagem"])
                projeto.gravar_json(trab / "montagem.json", j)
                _folha_da_versao(pasta, doc, planos, video_tmp, fmt, trab,
                                 vinhetas["abertura"].duracao if "abertura" in vinhetas else 0.0)
                _publicar(pasta, trab, dir_trab, video_tmp, video)
    except BaseException:
        shutil.rmtree(trab, ignore_errors=True)
        video_tmp.unlink(missing_ok=True)
        raise
    podar_cache(pasta, manter=usados)

    tam = video.stat().st_size / 1e6
    total = dur + sum(v.duracao for v in vinhetas.values())
    if previa:
        print(f"\nPRÉVIA: {video}  ({tam:.0f} MB, {total:.1f}s, {time.time() - t0:.0f}s)")
        progresso.evento(1.0, "pronto")
        return video
    arq_capa = dir_final / f"{nome}_capa.jpg"
    try:
        cenas = carregar_triagem(pasta)["cenas"]
    except midia.ErroMidia:
        cenas = []
    info_capa = capa_inteligente(planos, cenas, fmt, video, limpos, tit, marca_,
                                 vinhetas["abertura"].duracao if "abertura" in vinhetas else 0.0, arq_capa, legendas,
                                 _dir_obra(pasta, dir_trab) if fmt.recortado else None,
                                 (lambda k: _quadro_do_take(pasta, planos[k], fmt, trat, modo, _dir_obra(pasta, dir_trab)))
                                 if fmt.recortado else None)
    if not info_capa:  # não conseguiu o quadro bom: a capa de antes
        antes = vinhetas["abertura"].duracao if "abertura" in vinhetas else 0.0
        capa(video, antes + (titulo.MEIO if tit.texto else planos[0].dur_saida / 2), arq_capa,
             1080 if fmt.recortado else 1280)
    arq_mont = dir_trab / "montagem.json"
    try:
        j = json.loads(arq_mont.read_text(encoding="utf-8"))
        j["capa"] = info_capa or None
        if info_capa and all(capa_antes.get(k) == info_capa[k] for k in ("plano", "cena")):   # o mesmo quadro de antes:
            info_capa["linha_guardada"] = capa_antes.get("linha") or capa_antes.get("linha_guardada")   # a volta fica lá
        arq_mont.write_text(json.dumps(j, ensure_ascii=False, indent=2), encoding="utf-8")
        if info_capa and capa_linha and fmt.recortado:
            trocar_capa(pasta, dir_trab, video, arq_capa, True)
    except (OSError, ValueError, midia.ErroMidia) as e:
        print(f"AVISO: a capa ficou sem a linha azul: {e}", flush=True)
    print(f"\nFINAL: {video}  ({tam:.0f} MB, {total:.1f}s, {time.time() - t0:.0f}s)")
    print(f"capa:  {arq_capa}" + (f" (plano {info_capa['plano']:02d})" if info_capa else ""))
    if (_dir_obra(pasta, dir_trab) / "clipes").is_dir():
        print(f"planos soltos p/ CapCut: {_dir_obra(pasta, dir_trab) / 'clipes'}")
    progresso.evento(1.0, "pronto")
    return video


def _folha_da_versao(pasta: Path, doc: dict, planos: list[Plano], video: Path, fmt: Formato, dir_trab: Path,
                     antes: float) -> None:
    """storyboard.jpg da versão (`antes`: segundos da vinheta de abertura)."""
    storyboard([replace(p, inicio_saida=p.inicio_saida + antes) for p in planos] if antes else planos, video, fmt,
               dir_trab / "storyboard.jpg",
               f"{pasta.name}{' · ' + (doc.get('recorte_nome') or doc['recorte']) if doc.get('recorte') else ''}"
               f" · {Path(doc['musica']).stem} · {doc['bpm']:.0f} BPM · {float(doc['duracao']):.1f}s · {fmt.nome} · "
               f"versão {doc.get('versao_montagem', 1)}")


SUFIXO_VELHO = f".velho{SUFIXO_TMP}"


def _motivo_para_guardar(dir_trab: Path, video: Path) -> str | None:
    """Por que a versão que já existe neste lugar não pode ser refeita por cima, ou None. Ficam guardados o
    vídeo ★ postado, o que você renomeou ou mudou de pasta e o que está sem o montagem.json (outro voo com o
    mesmo nome, ou a _saida foi apagada)."""
    j = projeto.ler_json_ou_nada(dir_trab / "montagem.json")
    if j is None:
        return "já tem um vídeo com esse nome, sem o storyboard dele" if video.exists() else None
    if j.get("postado"):
        return "está marcada como ★ postada"
    onde = finais.localizar({dir_trab: j}).get(dir_trab)
    if onde is not None and onde.resolve() != Path(j["final"]).resolve():
        return f"foi guardada por você como \"{onde.name}\""
    return None


def _publicar(pasta: Path, trab: Path, dir_versao: Path, video_tmp: Path, video: Path) -> None:
    """Põe a versão nova no lugar da antiga: o vídeo e a pasta de trabalho trocam juntos ou nenhum dos dois, e
    por último o montagem.json vai para a _edicao. PermissionError = o vídeo antigo está aberto em outro
    programa, e tudo fica como estava."""
    obra = _dir_obra(pasta, dir_versao)
    velho = obra.with_name(obra.name + SUFIXO_VELHO)
    tinha = obra.exists()
    if tinha:
        shutil.rmtree(velho, ignore_errors=True)
        finais.insistir(lambda: os.replace(obra, velho))
    try:
        finais.trocar_arquivo(video_tmp, video)
    except OSError:
        if tinha:
            os.replace(velho, obra)
        raise
    try:
        dir_versao.mkdir(parents=True, exist_ok=True)
        finais.trocar_arquivo(trab / "montagem.json", dir_versao / "montagem.json")
        finais.insistir(lambda: os.replace(trab, obra))
    except OSError as e:
        if tinha and not obra.exists():
            os.replace(velho, obra)
        raise midia.ErroMidia(f"o vídeo saiu em {video}, mas a pasta de trabalho não pôde ser trocada: {e}")
    shutil.rmtree(velho, ignore_errors=True)


def _renderizar_tudo(pasta, doc, fmt, planos, trat, tit: Titulo, fade_final, dir_trab, video, enc_args,
                     lado, previa, modo, paralelo, video_final, t0, marca_: marca.Marca | None = None,
                     vinhetas: dict | None = None,
                     legendas: list[legenda.Trecho] | None = None) -> tuple[set[Path], dict[int, Path]]:
    """Planos (pelo cache, `paralelo` por vez), vinhetas, áudio e junção dentro de `dir_trab` (temporária);
    no vídeo final também storyboard e montagem.json. Devolve (arquivos do cache usados, plano -> plano
    limpo do cache)."""
    dir_cache = _dir_cache(pasta)
    fps = fps_de(doc)
    vinhetas = vinhetas or {}
    legendas = legendas or []
    n_leg = sum(1 for tr in legendas if tr.n is not None)
    tit.preparar(dir_trab, fmt)
    # planos soltos para o CapCut: só se as Configurações pedirem (ocupam espaço e, com título ou marca, cada
    # plano é renderizado duas vezes)
    com_clipes = config.carregar()["clipes_limpos"] and not previa

    enquadramentos = _enquadramentos(pasta, fmt, planos, modo)
    trats = cores_dos_planos(pasta, planos, trat)
    tomadas = [q for p in planos for q in partes(p)]
    n_cor = sum(1 for t in trats if any(x != trat for x in (t if isinstance(t, list) else [t])))
    n_juntos = sum(1 for p in planos if p.faixas and not p.ilusao)
    n_ilusoes = sum(1 for p in planos if p.ilusao)
    gs = [q.gama for q in tomadas]
    n_wb = sum(1 for q in tomadas if not cor.neutro(q.wb))
    perfis = {perfil_cor.de(midia.probe(midia.caminho_take(pasta, q.arquivo))) for q in tomadas}
    print(f"renderizando {len(planos)} planos {fmt.largura}x{fmt.altura} com {enc_args[0]}"
          + (" (prévia rápida)" if previa else "")
          + (f", cor: {trat.rotulo()}" if trat else "") + (f", título: {tit.texto!r} ({tit.modelo})" if tit.texto else "")
          + (f", brilho igualado (γ {min(gs):.2f}–{max(gs):.2f})" if any(abs(g - 1) > 1e-3 for g in gs) else "")
          + (f", balanço de branco igualado em {n_wb}" if n_wb else "")
          + (f", cor própria em {n_cor}" if n_cor else "")
          + (f", 3 takes juntos em {n_juntos}" if n_juntos else "")
          + (f", {n_ilusoes} ilus{'ões' if n_ilusoes > 1 else 'ão'}" if n_ilusoes else "")
          + (f", legenda em {n_leg}" if n_leg else "")
          + (f", {'/'.join(perfil_cor.PERFIS[x] for x in sorted(perfis - {'normal'}))} -> Rec.709"
             if perfis - {"normal"} else "")
          + (f", marca d'água ({marca_.posicao})" if marca_ else "")
          + (f", vinheta: {', '.join(vinhetas)}" if vinhetas else "")
          + (f" (traçado do voo de {v.voo.inicio:%d/%m às %Hh%M})" if isinstance(v := vinhetas.get("encerramento"), tracado.Final) else ""),
          flush=True)

    # tarefas por assinatura: (plano, enquadramento, cor, filtros extras). No final, cada plano tem a versão
    # limpa (CapCut) e, se tiver título/marca/fade, a versão com eles; na prévia, só a que entra no vídeo.
    tarefas: dict[str, tuple] = {}
    limpos, com_extras = [], []
    for p, pv, trat_p in zip(planos, enquadramentos, trats):
        extras = _drawtext(tit, fmt, p.inicio_saida, p.dur_saida)
        desc = {"titulo": tit.texto, "subtitulo": tit.subtitulo, "offset": p.inicio_saida,
                **({"modelo": tit.modelo} if tit.modelo != "minimo" else {})} if extras else None
        qa, fps_v = round(p.inicio_saida * fps[0] / fps[1]), fps[0] / fps[1]
        if legs := [tr for tr in legendas if legenda.no_plano(tr, qa, p.quadros, fps_v)[1]]:
            # desenhadas só se o plano não estiver no cache
            extras.append(partial(legenda.filtros, legs, qa, p.quadros, fps, fmt.largura, fmt.altura))
            desc = {**(desc or {}), "legendas": [legenda.assinatura(tr, qa, p.quadros, fps_v) for tr in legs]}
        if marca_:
            extras.append(marca.filtro(marca_, fmt.largura, fmt.altura, cor.escapar_caminho))
            desc = {**(desc or {}), "marca": marca_.assinatura()}
        if fade_final > 0 and p is planos[-1]:
            extras.append(f"fade=t=out:st={max(0.0, p.dur_saida - fade_final):.3f}:d={fade_final:.3f}")
            desc = {**(desc or {}), "fade": fade_final}
        k_limpo = assinatura(pasta, p, fmt, pv, trat_p, enc_args, None, lado, fps)
        if not extras or com_clipes:
            tarefas.setdefault(k_limpo, (p, pv, trat_p, []))
            limpos.append(k_limpo)
        else:
            limpos.append(None)
        if extras:
            k = assinatura(pasta, p, fmt, pv, trat_p, enc_args, desc, lado, fps)
            tarefas.setdefault(k, (p, pv, trat_p, extras))
            com_extras.append(k)
        else:
            com_extras.append(k_limpo)

    arquivos: dict[str, Path] = {}

    def gerar_plano(chave: str, dst: Path) -> None:
        p, pv, trat_p, extras = tarefas[chave]
        try:
            prontos = [f for e in extras for f in (e(dir_trab, chave, cor.escapar_caminho) if callable(e) else [e])]
            renderizar_plano(pasta, p, fmt, pv, trat_p, dst, prontos, enc_args, lado, fps)
        finally:
            for f in dir_trab.glob(f"{chave}_*.mov"):
                f.unlink(missing_ok=True)

    def fazer(chave: str) -> tuple[str, Path, bool, float]:
        p = tarefas[chave][0]
        tp = time.time()
        pronto = dir_cache / f"{chave}.mp4"
        if pronto.exists() and contar_quadros(pronto) < p.quadros:
            pronto.unlink()  # plano curto guardado por uma versão antiga do programa
        arq, veio = _no_cache(dir_cache, chave, ".mp4", lambda dst: gerar_plano(chave, dst))
        return chave, arq, veio, time.time() - tp

    total, feitos, reaproveitados = len(tarefas), 0, 0
    progresso.evento(0.03, "planos", feitos=0, total=total)
    with ThreadPoolExecutor(max_workers=max(1, paralelo)) as ex:
        futuros = [ex.submit(fazer, k) for k in tarefas]
        try:
            for fut in as_completed(futuros):
                chave, arq, veio, seg = fut.result()
                arquivos[chave] = arq
                feitos += 1
                reaproveitados += veio
                p, *_, extras = tarefas[chave]
                print(f"  {p.n:02d} {nome_das_cenas(p)} {Path(p.arquivo).stem[-8:]} @{p.inicio_fonte:6.2f}s  {p.dur_saida:.2f}s  "
                      f"{p.velocidade}{'  com título/legenda/marca/fade' if extras else ''}  "
                      f"({'do cache' if veio else f'{seg:.0f}s'})", flush=True)
                progresso.evento(0.03 + 0.85 * feitos / total, "planos", feitos=feitos, total=total)
        except BaseException:
            for f in futuros:
                f.cancel()
            raise
    if reaproveitados:
        print(f"  {reaproveitados} de {total} planos reaproveitados do cache", flush=True)

    # vinhetas: no formato e com o encoder dos planos (juntam sem recodificar), também em cache
    arq_vinheta: dict[str, Path] = {}
    for tipo, v in vinhetas.items():
        k_v = hashlib.sha1(json.dumps(["vinheta", VERSAO_RENDER, v.assinatura(), fmt.largura,
                                       fmt.altura, list(fps), list(enc_args)], default=str)
                           .encode("utf-8")).hexdigest()[:24]
        arq_vinheta[tipo], _ = _no_cache(dir_cache, k_v, ".mp4", lambda dst, v=v: v.renderizar(
            fmt.largura, fmt.altura, fps, enc_args, _timescale(fps), dst))
    antes = vinhetas["abertura"].duracao if "abertura" in vinhetas else 0.0
    depois = vinhetas["encerramento"].duracao if "encerramento" in vinhetas else 0.0

    m_ini, dur = float(doc["musica_inicio"]), float(doc["duracao"])
    musica = Path(doc["musica"])
    st = musica.stat()
    # o fade sai da regra atual (não do valor salvo no storyboard, que pode ser de uma regra antiga)
    fade_a = ritmo.fade_audio((doc.get("trecho") or {}).get("final"), dur)
    doc["fade_audio"] = round(fade_a, 3)
    k_audio = hashlib.sha1(json.dumps([str(musica), st.st_size, int(st.st_mtime), round(m_ini, 3),
                                       round(dur, 3), -14.0, round(fade_a, 3), "limitador1"]
                                      + ([round(antes, 3), round(depois, 3), 3] if antes or depois else []))
                           .encode("utf-8")).hexdigest()[:24]
    info_audio: dict = {}

    def gerar_audio(dst):
        info_audio.update(audio_final(musica, m_ini, dur, dst, fade=fade_a, antes=antes, depois=depois))
    audio, _ = _no_cache(dir_cache, k_audio, ".m4a", gerar_audio)
    progresso.evento(0.92, "audio")
    sequencia = ([arq_vinheta["abertura"]] if antes else []) + [arquivos[k] for k in com_extras] \
        + ([arq_vinheta["encerramento"]] if depois else [])
    id_video = None if previa else finais.novo_id()
    juntar(dir_trab, sequencia, audio, antes + dur + depois, video, id_video)
    progresso.evento(0.97, "juntar")
    usados = set(arquivos.values()) | {audio} | set(arq_vinheta.values())
    limpos_por_plano = {k: arquivos[c] for k, c in enumerate(limpos) if c and c in arquivos}
    if previa:
        return usados, limpos_por_plano

    for p, k in zip(planos, limpos) if com_clipes else ():  # hardlink do cache: divide o espaço enquanto ele existir
        if k:
            (dir_trab / "clipes").mkdir(exist_ok=True)
            _vincular(arquivos[k], dir_trab / "clipes" / f"{p.n:02d}_{p.cena}.mp4")
    _folha_da_versao(pasta, doc, planos, video, fmt, dir_trab, antes)
    progresso.evento(0.98, "conferir")
    try:
        conf = revisao.depois(video, dur, fps, antes, depois, fade_final)
    except (OSError, subprocess.SubprocessError) as e:
        conf = [{"ok": None, "texto": f"não deu para conferir o vídeo: {e}", "n": None, "tipo": "arquivo"}]
    ruins = [c["texto"] for c in conf if c["ok"] is False]
    print("conferência: " + ("; ".join(ruins) if ruins else "tudo certo (" + ", ".join(
        c["texto"] for c in conf if c["tipo"] in ("duracao", "volume", "pico")) + ")"), flush=True)
    # montagem.json por último: a pasta só "conta" como versão gerada quando ele existe
    final = {**doc, "id": id_video, "cor": trat.rotulo() if trat else None,
             "titulo": tit.texto, "subtitulo": tit.subtitulo,
             "modelo_titulo": tit.modelo, "fade_final": fade_final, "audio": info_audio or doc.get("audio"),
             "encoder": enc_args[0], "final": str(video_final),
             "marca": marca_.assinatura() if marca_ else None,
             "vinheta": {k: v.descricao() for k, v in vinhetas.items()} or None, "duracao_total": round(antes + dur + depois, 3),
             "perfis_cor": sorted(perfis),
             "renderizado_em": datetime.now().isoformat(timespec="seconds"), "conferencia": conf,
             "segundos_render": round(time.time() - t0, 1), "planos_do_cache": reaproveitados,
             "dica_capcut": (f"clipes/ sem título, em ordem; comece a música em "
                             f"{int(m_ini // 60)}:{m_ini % 60:05.2f} para os cortes caírem na batida")
             if com_clipes else "planos soltos para o CapCut desligados nas Configurações",
             "planos": [asdict(p) for p in planos]}
    (dir_trab / "montagem.json").write_text(json.dumps(final, ensure_ascii=False, indent=2), encoding="utf-8")
    return usados, limpos_por_plano


# --------------------------------------------------------------------------- comando

def executar(pasta: Path, formato: str, musica: Path, duracao: float, inicio_musica: float | None,
             trat: cor.Tratamento | None, rampa: float = 1.0, lento: float | None = None,
             plano_min: float | None = None, plano_max: float | None = None,
             modo: str = "fixo", titulo_txt: str | None = None, subtitulo: str | None = None,
             fade_final: float = 0.6, versao: int | str = 1, ordem_takes: str = "musica",
             normalizar: bool = True, fps: str = "30", conform: bool = False, camera_lenta: bool = True,
             recorte: str | None = None, modelo_titulo: str = "minimo", com_marca: bool = True,
             com_vinheta: bool = True, repetir: bool = False, zoom_lento: bool = True,
             capa_linha: bool = True, final_tracado: str | None = None, trios: int = 0) -> Path:
    """Planeja e renderiza de uma vez (o plano também vira o rascunho do storyboard deste formato, ou do
    `recorte`, se for o vídeo de um recorte).
    `versao`: 1 = a montagem padrão (sempre a mesma para as mesmas opções); 2, 3… = alternativas
    sorteadas que evitam as cenas das outras versões; "nova" = próximo número livre. `normalizar`
    aproxima o brilho e o balanço de branco das cenas entre si (sem saltos entre planos)."""
    pasta = pasta.resolve()
    midia.exigir_ffmpeg()
    print(f"analisando {musica.name}...", flush=True)
    doc = montar_plano(pasta, formato, musica, duracao, inicio_musica, rampa, lento, plano_min, plano_max, modo,
                       versao, ordem_takes, normalizar, projeto.carregar_rascunho(pasta, formato, recorte), fps,
                       conform, camera_lenta, recorte, repetir, zoom_lento, trios=trios)
    print(resumo_plano(doc), flush=True)
    projeto.salvar_rascunho(pasta, formato, doc)
    video = renderizar_montagem(pasta, doc, trat, titulo_txt, subtitulo, fade_final,
                                modelo_titulo=modelo_titulo, com_marca=com_marca, com_vinheta=com_vinheta,
                                capa_linha=capa_linha, final_tracado=final_tracado)
    doc.update(final=str(video), renderizado_em=datetime.now().isoformat(timespec="seconds"))
    projeto.salvar_rascunho(pasta, formato, doc)
    return video


def executar_rascunho(pasta: Path, formato: str, trat: cor.Tratamento | None, titulo_txt: str | None = None,
                      subtitulo: str | None = None, fade_final: float = 0.6, previa: bool = False,
                      recorte: str | None = None, modelo_titulo: str = "minimo", com_marca: bool = True,
                      com_vinheta: bool = True, capa_linha: bool = True, final_tracado: str | None = None) -> Path:
    """Renderiza o rascunho do storyboard (o plano editado na interface) — final ou prévia rápida."""
    pasta = pasta.resolve()
    doc = projeto.carregar_rascunho(pasta, formato, recorte)
    if not doc:
        raise midia.ErroMidia(f"nenhum storyboard de {formato} para "
                              + (f"o recorte '{recorte}'" if recorte else "este voo") + ": monte um antes")
    print(resumo_plano(doc), flush=True)
    video = renderizar_montagem(pasta, doc, trat, titulo_txt, subtitulo, fade_final, previa,
                                PARALELO_PREVIA if previa else PARALELO, modelo_titulo, com_marca, com_vinheta,
                                capa_linha, final_tracado)
    if not previa:  # o rascunho passa a apontar para o vídeo que gerou
        atual = projeto.carregar_rascunho(pasta, formato, recorte) or doc
        if atual.get("planos") == doc.get("planos"):  # não foi editado durante o render
            atual.update(final=str(video), versao_montagem=doc["versao_montagem"],
                         renderizado_em=datetime.now().isoformat(timespec="seconds"))
            projeto.salvar_rascunho(pasta, formato, atual)
    return video


def limpar_temporarios(dir_fmt: Path, dir_final: Path, pasta: Path | None = None,
                       dir_planos: Path | None = None) -> None:
    """Apaga o que sobrou de renders interrompidos (pastas e arquivos com sufixo .tmp). Se a queda foi no meio
    da troca, a pasta da versão antiga volta para o lugar."""
    for d in dir_fmt.glob(f"*{SUFIXO_VELHO}") if dir_fmt.is_dir() else []:
        original = d.with_name(d.name[:-len(SUFIXO_VELHO)])
        if not original.exists():
            os.replace(d, original)
    for d in dir_fmt.glob(f"*{SUFIXO_TMP}") if dir_fmt.is_dir() else []:
        if d.is_dir():
            shutil.rmtree(d, ignore_errors=True)
    for f in dir_final.iterdir() if dir_final.is_dir() else []:
        if f.is_file() and (f.name.endswith(f".mp4{SUFIXO_TMP}") or f.name.endswith(f"{SUFIXO_TMP}.mp4")):
            f.unlink(missing_ok=True)
    if pasta is not None:
        for d in {_dir_cache(pasta), pasta / midia.PASTA_SAIDA / "planos", dir_planos or _dir_cache(pasta)}:
            for f in d.iterdir() if d.is_dir() else []:
                if SUFIXO_TMP not in f.name or f.name.endswith(".json.tmp"):
                    continue
                if f.is_dir():
                    shutil.rmtree(f, ignore_errors=True)
                else:
                    f.unlink(missing_ok=True)
