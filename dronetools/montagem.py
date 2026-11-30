"""Etapas 4 e 5 — montagem na batida da música e entrega final (Reels 9:16 ou YouTube 16:9).

Planejar e renderizar são separados: `montar_plano` escolhe cenas, cortes e trechos e devolve o plano
(um documento editável — o storyboard da interface); `renderizar_montagem` só lê o plano. Entre os
dois, o plano pode ser editado: mudar a ordem (`mover`), trocar a cena de um plano (`trocar`),
mudar a duração em batidas (`mudar_batidas`), travar planos (`travar`) e sortear de novo só os que
não estão travados (`regerar`). O rascunho fica em _saida/planos/<formato>.json.

Cada plano renderizado vai para um cache (_saida/cache_planos, pela assinatura: arquivo, trecho,
recorte, cor, formato, título): mudar só o título refaz só os planos com título; a prévia rápida
(540p, encoder no modo mais rápido) também reaproveita o que não mudou. Dois planos por vez.

Saídas:
  _saida/final/<voo>_<musica>_<formato>.mp4   vídeo pronto para postar
  _saida/final/<voo>_<musica>_<formato>_capa.jpg
  _saida/<formato>/<musica>/clipes/NN_cXXX.mp4   planos limpos (sem título), se quiser ajustar no CapCut
  _saida/<formato>/<musica>/storyboard.jpg, montagem.json (o plano que gerou o vídeo)
  _saida/planos/<formato>.json, <formato>_previa.mp4   rascunho do storyboard e a prévia rápida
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
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, fields, replace
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from . import cor, midia, progresso, projeto, ritmo, vertical
from .cor_preview import gamas_normalizacao
from .projeto import carregar_triagem

FPS_NUM, FPS_DEN = 30000, 1001
FPS = FPS_NUM / FPS_DEN
FONTES = Path("C:/Windows/Fonts")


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


FORMATOS = {
    "reels": Formato("reels", 1080, 1920, "reels", 15, 60, 1.5, 3.5, False),
    "youtube": Formato("youtube", 3840, 2160, "youtube4k", 20, 600, 3.0, 6.0, True),
    "youtube1080": Formato("youtube1080", 1920, 1080, "youtube1080", 20, 600, 3.0, 6.0, True),
}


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


def plano_de(d: dict) -> Plano:
    nomes = {f.name for f in fields(Plano)}
    return Plano(**{k: v for k, v in d.items() if k in nomes})


# --------------------------------------------------------------------------- escolha das cenas

def _hist(arq: Path) -> np.ndarray | None:
    img = cv2.imread(str(arq)) if arq.exists() else None
    if img is None:
        return None
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    h = cv2.calcHist([hsv], [0, 1, 2], None, [12, 6, 6], [0, 180, 0, 256, 0, 256])
    return cv2.normalize(h, h).flatten()


def _fator_rampa(pico: float) -> float:
    """Material consumido / duração na tela de uma rampa 1x→pico→1x (velocidade linear por metade)."""
    return 1.0 if pico <= 1.0 else (pico - 1) / math.log(pico)


BONUS_ESTRELA = 3.0  # cena com ★ entra sempre e, entre as obrigatórias, a de maior nota abre o vídeo


def ranking(cenas: list[dict], dur_min: float, dir_triagem: Path, rng: np.random.Generator | None = None,
            variacao: float = 0.0, usos_anteriores: dict[str, int] | None = None,
            agito: float | None = None, similaridade_max: float = 0.92) -> list[dict]:
    """Cenas em ordem de preferência: as com ★ primeiro, depois nota alta, evitando repetir arquivo e
    cenas parecidas. Numa versão alternativa (`variacao` > 0) a nota ganha ruído e perde pontos quem já
    foi usado. Com `agito` (0-1, da música), ganha até +0,5 quem tem o movimento no tom da música."""
    cand = [c for c in cenas if c["duracao"] >= dur_min + 0.1 and not c.get("nunca")]
    if not cand:
        raise midia.ErroMidia(f"nenhuma cena selecionada tem {dur_min + 0.1:.1f}s ou mais")
    usos = usos_anteriores or {}
    ruido = {c["id"]: (rng.normal(0, 0.8 * variacao) if rng is not None and variacao > 0 else 0.0) for c in cand}
    afinidade = {c["id"]: 0.0 for c in cand}
    if agito is not None:
        for c, r in zip(cand, _rank01([_intensidade(c) for c in cand])):
            afinidade[c["id"]] = 0.5 - abs(r - agito)
    nota = {c["id"]: c["nota"] - 2.5 * usos.get(c["id"], 0) + ruido[c["id"]] + afinidade[c["id"]]
            + (BONUS_ESTRELA if c.get("estrela") else 0.0) for c in cand}
    cand.sort(key=lambda c: -nota[c["id"]])
    hists = {c["id"]: _hist(dir_triagem / c["miniatura"]) if c.get("miniatura") else None for c in cand}

    def parecida(c, escolhidas):
        h = hists[c["id"]]
        return h is not None and any(
            hists[e["id"]] is not None and cv2.compareHist(h, hists[e["id"]], cv2.HISTCMP_CORREL) > similaridade_max
            for e in escolhidas)

    ordem: list[dict] = [c for c in cand if c.get("estrela")]  # obrigatórias passam por cima das regras
    for c in cand:  # 1ª passada: arquivos diferentes e visual diferente
        if c not in ordem and all(e["arquivo"] != c["arquivo"] for e in ordem) and not parecida(c, ordem):
            ordem.append(c)
    for c in cand:  # 2ª: aceita parecidas de arquivos diferentes
        if c not in ordem and all(e["arquivo"] != c["arquivo"] for e in ordem):
            ordem.append(c)
    for c in cand:  # 3ª: mesmo arquivo, mas visual diferente
        if c not in ordem and not parecida(c, ordem):
            ordem.append(c)
    for c in ordem:
        c["_nota_ef"] = nota[c["id"]]
    return ordem


def usos_anteriores(cenas: list[dict], montagens: list[dict]) -> dict[str, int]:
    """Quantas vezes cada cena atual já apareceu nas montagens dadas: cada plano conta para a cena do
    mesmo arquivo que cobre a maior parte do material usado (≥ 50 %)."""
    usos: dict[str, int] = {}
    for j in montagens:
        for pl in j.get("planos", []):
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
    longas = sorted(rank, key=lambda c: -c["duracao"])
    i = 0
    while len(escolhidas) < k:
        escolhidas.append(longas[i % len(longas)])
        i += 1
    return escolhidas


def _cronologica(c: dict) -> tuple:
    return midia.chave_natural(c["arquivo"]), c["inicio"]


def _ordenar(escolhidas: list[dict], sorteio_gancho: int = 0) -> list[dict]:
    """Gancho (melhor nota; numa versão alternativa, uma das 3 melhores) primeiro, resto em ordem do voo."""
    por_nota = sorted(range(len(escolhidas)), key=lambda j: -escolhidas[j]["_nota_ef"])
    j_gancho = por_nota[min(sorteio_gancho, len(por_nota) - 1)]
    resto = sorted((c for j, c in enumerate(escolhidas) if j != j_gancho), key=_cronologica)
    return [escolhidas[j_gancho]] + resto


def _intensidade(c: dict) -> float:
    """Quanto a cena "anda": a energia do movimento da triagem v2 (0-1: imagem + telemetria, então voo
    rápido olhando o horizonte conta como rápido); em triagens antigas, o movimento do quadro (%/s) em
    escala log (0,5 / 5 / 50 bem distintos), levado à mesma escala."""
    m = c["metricas"]
    if m.get("energia") is not None:
        return float(m["energia"])
    return float(np.clip(np.log1p(m.get("velocidade_pct_s", 0.0)) / np.log1p(40.0), 0, 1))


def _lenta(c: dict, lento: float) -> bool:
    """Cena candidata ao speed ramp: a imagem anda pouco e, se há telemetria, o drone também."""
    m = c["metricas"]
    return m.get("velocidade_pct_s", 0.0) < lento and m.get("velocidade_m_s", 0.0) < 4.0 \
        and m.get("giro_graus_s", 0.0) < 8.0


def _rank01(x) -> np.ndarray:
    """Posição de cada valor entre 0 (menor) e 1 (maior); empates dividem a posição."""
    from scipy.stats import rankdata
    x = np.asarray(x, np.float64)
    return (rankdata(x) - 1) / max(len(x) - 1, 1) if len(x) else x


def agito_musica(m: ritmo.Musica) -> float:
    """0 = música calma, 1 = agitada, pelo andamento (dobrado/cortado ao meio para caber em 70-140 BPM)."""
    bpm = m.bpm
    while bpm < 70:
        bpm *= 2
    while bpm > 140:
        bpm /= 2
    return float(np.clip((bpm - 70) / 70, 0, 1))


def _energia_trecho(m: ritmo.Musica, a: float, b: float) -> float:
    sel = (m.t_energia >= a) & (m.t_energia < b)
    return float(m.energia[sel].mean()) if sel.any() else 0.0


def _atribuir(escolhidas: list[dict], slots: list[tuple[float, float]], m: ritmo.Musica, gancho: bool,
              sorteio_gancho: int = 0, rng: np.random.Generator | None = None,
              variacao: float = 0.0) -> list[dict]:
    """Distribui as cenas pelos trechos da música (`slots`, mesma quantidade): com `gancho`, a melhor nota
    vai para o primeiro; as demais casam intensidade com a música — trechos mais fortes ganham as cenas
    com mais movimento, os calmos as tomadas lentas; entre cenas de intensidade parecida, mantém a
    ordem do voo; evita pôr cena curta num plano longo."""
    from scipy.optimize import linear_sum_assignment

    primeiro: list[dict] = []
    resto = list(escolhidas)
    slots_r = list(slots)
    if gancho and escolhidas:
        por_nota = sorted(range(len(escolhidas)), key=lambda j: -escolhidas[j]["_nota_ef"])
        j_gancho = por_nota[min(sorteio_gancho, len(por_nota) - 1)]
        primeiro = [escolhidas[j_gancho]]
        resto = [c for j, c in enumerate(escolhidas) if j != j_gancho]
        slots_r = slots_r[1:]
    resto.sort(key=_cronologica)
    if len(resto) < 2 or len(slots_r) != len(resto):
        return primeiro + resto

    e = _rank01([_energia_trecho(m, a, b) for a, b in slots_r])
    v = _rank01([_intensidade(c) for c in resto])
    cron = np.linspace(0, 1, len(resto))   # posição da cena na ordem do voo
    pos = np.linspace(0, 1, len(slots_r))  # posição do plano no vídeo
    dur = np.array([b - a for a, b in slots_r])
    material = np.array([c["duracao"] - 0.1 for c in resto])
    custo = ((e[:, None] - v[None, :]) ** 2
             + 0.08 * np.abs(pos[:, None] - cron[None, :])
             + 5.0 * (material[None, :] < dur[:, None]))
    if rng is not None and variacao > 0:
        custo = custo + rng.normal(0, 0.04 * variacao, custo.shape)
    linhas, colunas = linear_sum_assignment(custo)
    return primeiro + [resto[j] for _, j in sorted(zip(linhas, colunas))]


def _casar(escolhidas: list[dict], cortes: list[float], m: ritmo.Musica, sorteio_gancho: int = 0,
           rng: np.random.Generator | None = None, variacao: float = 0.0) -> list[dict]:
    """Gancho primeiro; os demais planos recebem as cenas casando intensidade com a música."""
    return _atribuir(escolhidas, list(zip(cortes[:-1], cortes[1:])), m, True, sorteio_gancho, rng, variacao)


def planejar(cenas: list[dict], m: ritmo.Musica, m_ini: float, m_fim: float, dur_min: float, dur_max: float,
             dir_triagem: Path, rng: np.random.Generator | None = None, variacao: float = 0.0,
             usos_anteriores: dict[str, int] | None = None, casar: bool = True) -> tuple[list[dict], list[float]]:
    """Escolhe as cenas e os cortes juntos: cada plano dura entre dur_min e dur_max, cai na batida
    e não passa do material bom que a sua cena tem. Com `casar`, a música também influencia quais
    cenas entram (música agitada favorece cenas com mais movimento) e em que ordem."""
    # menor plano possível de verdade: n batidas inteiras >= dur_min (a 92 BPM, 1,5 s vira 1,95 s)
    menor = math.ceil(dur_min / m.periodo - 0.05) * m.periodo
    if menor > dur_max + 0.05:
        menor = dur_min
    agito = agito_musica(m) if casar else None
    try:
        rank = ranking(cenas, menor, dir_triagem, rng, variacao, usos_anteriores, agito=agito)
    except midia.ErroMidia:
        rank = ranking(cenas, dur_min, dir_triagem, rng, variacao, usos_anteriores, agito=agito)
    sorteio_gancho = int(rng.integers(0, 3)) if rng is not None and variacao > 0 else 0
    semente = int(rng.integers(1 << 30)) if rng is not None and variacao > 0 else None

    def grade(limites):  # mesmo sorteio a cada tentativa, para a iteração convergir
        g = np.random.default_rng(semente) if semente is not None else None
        return ritmo.grade_variavel(m, m_ini, m_fim, dur_min, dur_max, limites, g, variacao)

    def ordenar(escolhidas, cortes):
        if casar:
            g = np.random.default_rng(semente + 1) if semente is not None else None
            return _casar(escolhidas, cortes, m, sorteio_gancho, g, variacao)
        return _ordenar(escolhidas, sorteio_gancho)

    cortes = grade(None)
    for _ in range(10):  # cenas dependem dos cortes (energia de cada plano) e cortes das cenas (material)
        ordem = ordenar(_completar(rank, len(cortes) - 1), cortes)
        novos = grade([c["duracao"] - 0.1 for c in ordem])
        if novos == cortes:
            break
        cortes = novos
    if len(ordem) != len(cortes) - 1:
        ordem = ordenar(_completar(rank, len(cortes) - 1), cortes)
    return ordem, cortes


def posicionar(ordem: list[dict], duracoes: list[float], rampa: float, lento: float,
               rng: np.random.Generator | None = None) -> list[tuple[dict, float, float]]:
    """(cena, início no arquivo, pico da rampa) para cada plano."""
    usados: dict[str, list[float]] = {}
    saida = []
    for c, d in zip(ordem, duracoes):
        pico = _pico(c, d, rampa, lento)
        L = d * _fator_rampa(pico)
        ja = usados.setdefault(c["id"], [])
        ini = _melhor_inicio(c, L, ja, rng)
        ja.append(ini)
        saida.append((c, round(ini, 3), pico))
    return saida


def _pico(c: dict, d: float, rampa: float, lento: float) -> float:
    """Pico da rampa de velocidade deste plano: só em cena lenta com material para a rampa."""
    if rampa > 1 and _lenta(c, lento) and c["duracao"] >= d * _fator_rampa(rampa) + 0.1:
        return rampa
    return 1.0


def _melhor_inicio(c: dict, L: float, ja: list[float], rng: np.random.Generator | None) -> float:
    """Início do pedaço de L s dentro da cena: o de maior qualidade média pela curva da triagem
    (estável, movimento constante, nítido), evitando repetir um pedaço já usado. Numa versão
    alternativa, sorteia entre os pedaços quase tão bons quanto o melhor."""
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
    if ja:  # pedaço já usado: penaliza a sobreposição
        sobrep = np.array([max(max(0.0, min(x, u) + L - max(x, u)) / L for u in ja) for x in inicios])
        nota = nota - 1.0 * sobrep
    if rng is not None:
        bons = np.flatnonzero(nota >= nota.max() - 0.03)
        return float(inicios[int(rng.choice(bons))])
    return float(inicios[int(np.argmax(nota))])


# --------------------------------------------------------------------------- plano (documento editável)

def indice_batida(m: ritmo.Musica, t: float) -> int:
    return int(np.argmin(np.abs(m.batidas - t)))


def _velocidade(pico: float) -> str:
    return "1x" if pico <= 1 else f"rampa 1x→{pico:g}x→1x"


def _dir_formato(pasta: Path, fmt: Formato) -> Path:
    return pasta / midia.PASTA_SAIDA / fmt.nome


def _anteriores(dir_fmt: Path) -> dict[Path, dict]:
    """montagem.json dos vídeos já gerados deste voo neste formato (qualquer música)."""
    out: dict[Path, dict] = {}
    for arq in dir_fmt.glob("*/montagem.json") if dir_fmt.is_dir() else []:
        try:
            out[arq.parent] = json.loads(arq.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    return out


def _nomes(pasta: Path, fmt: Formato, musica: Path, n_versao: int) -> tuple[str, Path, str]:
    """(slug da música, pasta de trabalho da versão, nome base do vídeo final)."""
    slug = cor.slug(musica.stem)[:40] or "musica"
    sufixo = "" if n_versao == 1 else f"_v{n_versao}"
    return slug, _dir_formato(pasta, fmt) / f"{slug}{sufixo}", f"{cor.slug(pasta.name)}_{slug}_{fmt.nome}{sufixo}"


def proxima_versao(pasta: Path, fmt: Formato, musica: Path, rascunho: dict | None = None) -> int:
    """Número da próxima versão do voo neste formato: a numeração é do voo, não da música, então "outra
    versão" sempre varia (o rascunho do storyboard também conta, mesmo ainda sem vídeo)."""
    anteriores = _anteriores(_dir_formato(pasta, fmt))
    usados = [int(j.get("versao_montagem", 1)) for j in anteriores.values()]
    if rascunho and rascunho.get("formato") == fmt.nome:
        usados.append(int(rascunho.get("versao_montagem", 1)))
    n = max(usados, default=0) + 1
    dir_final = pasta / midia.PASTA_SAIDA / "final"
    while True:
        _, dir_trab, base = _nomes(pasta, fmt, musica, n)
        if not (dir_final / f"{base}.mp4").exists() and not dir_trab.exists():
            return n
        n += 1


def _cenas_formato(doc_triagem: dict, fmt: Formato) -> list[dict]:
    return [c for c in doc_triagem["cenas"] if c["selecionada"] and not c.get("nunca")
            and (not fmt.so_horizontais or c["orientacao"] == "horizontal")]


def montar_plano(pasta: Path, formato: str, musica: Path, duracao: float, inicio_musica: float | None = None,
                 rampa: float = 1.0, lento: float = 1.0, plano_min: float | None = None,
                 plano_max: float | None = None, modo: str = "fixo", versao: int | str = 1,
                 ordem_takes: str = "musica", normalizar: bool = True, rascunho: dict | None = None) -> dict:
    """Planeja a montagem (sem renderizar nada) e devolve o plano. `versao`: 1 = a montagem padrão
    (sempre a mesma para as mesmas opções); 2, 3… = alternativas sorteadas que evitam as cenas das
    outras versões; "nova" = próximo número livre (contando o `rascunho` atual)."""
    fmt = FORMATOS[formato]
    p_min = plano_min if plano_min is not None else fmt.plano_min
    p_max = plano_max if plano_max is not None else fmt.plano_max
    if p_min <= 0 or p_max <= 0:
        raise midia.ErroMidia("a duração dos planos precisa ser positiva")
    p_min, p_max = min(p_min, p_max), max(p_min, p_max)
    pasta = pasta.resolve()
    if not musica.is_file():
        raise midia.ErroMidia(f"música não encontrada: {musica}")
    if ordem_takes not in ("musica", "voo"):
        raise midia.ErroMidia("ordem dos takes: 'musica' ou 'voo'")
    doc = carregar_triagem(pasta)
    cenas = _cenas_formato(doc, fmt)
    if not cenas:
        raise midia.ErroMidia("nenhuma cena selecionada" + (" horizontal" if fmt.so_horizontais else "")
                              + " no triagem.json")

    m = ritmo.analisar(musica)
    dur_alvo = min(fmt.dur_max, max(fmt.dur_min, duracao))
    if dur_alvo > m.duracao - 1:
        dur_alvo = m.duracao - 1
    m_ini, m_fim = ritmo.escolher_trecho(m, dur_alvo, min(fmt.dur_min, dur_alvo), min(fmt.dur_max, m.duracao),
                                         inicio=inicio_musica)

    if versao == "nova":
        n_versao = proxima_versao(pasta, fmt, musica, rascunho)
    else:
        n_versao = int(versao)
        if n_versao < 1:
            raise midia.ErroMidia("a versão começa em 1")
    slug, dir_trab, _ = _nomes(pasta, fmt, musica, n_versao)

    rng, variacao, usos = None, 0.0, {}
    if n_versao > 1:
        rng, variacao = np.random.default_rng([n_versao, zlib.crc32(slug.encode())]), 1.0
        # cenas já usadas nos outros vídeos deste voo (pelo trecho do arquivo, não pelo ID: vale mesmo
        # se a triagem rodou de novo depois)
        anteriores = _anteriores(_dir_formato(pasta, fmt))
        usos = usos_anteriores(doc["cenas"], [j for d, j in anteriores.items() if d != dir_trab])

    dir_triagem = pasta / midia.PASTA_SAIDA / "triagem"
    casar = ordem_takes == "musica"
    ordem, cortes = planejar(cenas, m, m_ini, m_fim, p_min, p_max, dir_triagem, rng, variacao, usos, casar)

    pos = [round((c - m_ini) * FPS) for c in cortes]  # arredonda posições, não durações: sem desvio
    quadros = [b - a for a, b in zip(pos[:-1], pos[1:])]
    duracoes = [q / FPS for q in quadros]
    escolha = posicionar(ordem, duracoes, rampa, lento, rng)
    idx = [indice_batida(m, c) for c in cortes]
    gamas = gamas_normalizacao(doc["cenas"]) if normalizar else {}
    planos = []
    for k, ((c, ini, pico), q, d, mc, ps, ka, kb) in enumerate(
            zip(escolha, quadros, duracoes, cortes, pos, idx[:-1], idx[1:]), 1):
        planos.append(Plano(
            n=k, cena=c["id"], arquivo=c["arquivo"], orientacao=c["orientacao"], nota=c["nota"],
            inicio_fonte=ini, dur_fonte=round(d * _fator_rampa(pico), 3), dur_saida=round(d, 3), quadros=q,
            inicio_saida=round(ps / FPS, 3), musica_inicio=round(mc, 3), velocidade=_velocidade(pico),
            rampa=pico, gama=round(gamas.get(c["id"], 1.0), 4), batidas=max(1, kb - ka)))
    return {
        "versao": projeto.SCHEMA_MONTAGEM, "formato": fmt.nome, "pasta": str(pasta), "musica": str(musica),
        "bpm": round(m.bpm, 2), "musica_inicio": round(m_ini, 3), "musica_fim": round(m_fim, 3),
        "duracao": round(m_fim - m_ini, 3), "plano_min": p_min, "plano_max": p_max,
        "versao_montagem": n_versao, "ordem_takes": ordem_takes, "fps": f"{FPS_NUM}/{FPS_DEN}",
        "normalizar": normalizar, "opcoes": {"rampa": rampa, "lento": lento, "modo": modo, "normalizar": normalizar},
        "usos_evitados": len(usos), "agito": round(agito_musica(m), 2) if casar else None,
        "pedido": {"duracao": duracao, "inicio_musica": inicio_musica},
        "editado": False, "planejado_em": datetime.now().isoformat(timespec="seconds"),
        "planos": [asdict(p) for p in planos],
    }


def resumo_plano(doc: dict) -> str:
    durs = [p["dur_saida"] for p in doc["planos"]]
    tr = sum(1 for p in doc["planos"] if p.get("travado"))
    return (f"  {doc['bpm']:.1f} BPM · trecho {doc['musica_inicio']:.2f}–{doc['musica_fim']:.2f}s "
            f"({doc['duracao']:.1f}s) · {len(durs)} planos de {min(durs):.2f} a {max(durs):.2f}s "
            f"(pedido {doc['plano_min']:g}–{doc['plano_max']:g}s) · versão {doc['versao_montagem']}"
            + (f" (evitando {doc['usos_evitados']} cenas já usadas)" if doc.get("usos_evitados") else "")
            + (f" · cenas casadas com a música (agito {doc['agito']:.2f})" if doc.get("agito") is not None
               else " · ordem do voo")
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
    return Contexto(pasta, fmt, tri, _cenas_formato(tri, fmt), ritmo.analisar(musica))


def _cena_atual(ctx: Contexto, p: dict) -> dict | None:
    c = ctx.por_id.get(p["cena"])
    if c is not None and c["arquivo"] == p["arquivo"]:
        return c
    return cena_do_plano(ctx.triagem["cenas"], p)


def _material(c: dict) -> float:
    return float(c["fim"]) - float(c["inicio"])


def _encaixar(ctx: Contexto, doc: dict, p: dict, c: dict | None, refazer_inicio: bool) -> None:
    """Acerta o trecho do arquivo de um plano depois de mudar a duração ou a cena: mantém o início se o
    pedaço ainda cabe na cena; senão (ou com `refazer_inicio`) escolhe o melhor pedaço pela curva."""
    d = float(p["dur_saida"])
    if c is None:  # cena sumiu da triagem: mantém o trecho, só não deixa passar do fim do arquivo
        p["dur_fonte"] = round(d * _fator_rampa(p.get("rampa", 1.0)), 3)
        dur_arq = projeto.duracao_arquivo(ctx.triagem, p["arquivo"])
        if dur_arq:
            p["inicio_fonte"] = round(max(0.0, min(p["inicio_fonte"], dur_arq - p["dur_fonte"] - 0.05)), 3)
        return
    op = doc.get("opcoes", {})
    pico = float(p.get("rampa", 1.0))
    if refazer_inicio:
        pico = _pico(c, d, float(op.get("rampa", 1.0)), float(op.get("lento", 1.0)))
    elif pico > 1 and _material(c) < d * _fator_rampa(pico) + 0.1:
        pico = 1.0  # não cabe mais a rampa
    L = d * _fator_rampa(pico)
    ini = float(p["inicio_fonte"])
    cabe = c["inicio"] - 0.05 <= ini and ini + L <= c["fim"] + 0.1
    if refazer_inicio or not cabe:
        ja = [float(q["inicio_fonte"]) for q in doc["planos"] if q is not p and q["cena"] == c["id"]]
        ini = _melhor_inicio(c, L, ja, None)
    dur_arq = projeto.duracao_arquivo(ctx.triagem, c["arquivo"])
    if dur_arq:
        ini = max(0.0, min(ini, dur_arq - L - 0.05))
    p.update(cena=c["id"], arquivo=c["arquivo"], orientacao=c["orientacao"], nota=c["nota"],
             inicio_fonte=round(ini, 3), dur_fonte=round(L, 3), rampa=pico, velocidade=_velocidade(pico))


def recalcular(ctx: Contexto, doc: dict) -> dict:
    """Refaz a linha do tempo a partir das batidas de cada plano (cortes sempre na batida, posições
    arredondadas em quadros sem deriva) e encaixa o trecho de cada plano na sua cena."""
    bt = ctx.m.batidas
    k = indice_batida(ctx.m, doc["musica_inicio"])
    t0 = float(bt[k])
    for i, p in enumerate(doc["planos"], 1):
        k2 = k + int(p["batidas"])
        if k2 >= len(bt):
            raise midia.ErroMidia("a música acaba antes: tire batidas de algum plano")
        qa, qb = round((float(bt[k]) - t0) * FPS), round((float(bt[k2]) - t0) * FPS)
        p.update(n=i, quadros=qb - qa, dur_saida=round((qb - qa) / FPS, 3), inicio_saida=round(qa / FPS, 3),
                 musica_inicio=round(float(bt[k]), 3))
        k = k2
    doc["musica_inicio"], doc["musica_fim"] = round(t0, 3), round(float(bt[k]), 3)
    doc["duracao"] = round(doc["musica_fim"] - doc["musica_inicio"], 3)
    for p in doc["planos"]:
        _encaixar(ctx, doc, p, _cena_atual(ctx, p), refazer_inicio=False)
    return doc


def _plano_n(doc: dict, n: int) -> dict:
    if not 1 <= n <= len(doc["planos"]):
        raise midia.ErroMidia(f"plano {n} não existe")
    return doc["planos"][n - 1]


def mover(ctx: Contexto, doc: dict, de: int, para: int) -> dict:
    """Muda a ordem: o plano `de` vai para a posição `para` (1 = abre o vídeo), com a sua duração."""
    _plano_n(doc, de)
    _plano_n(doc, para)
    doc["planos"].insert(para - 1, doc["planos"].pop(de - 1))
    doc["editado"] = True
    return recalcular(ctx, doc)


def mudar_batidas(ctx: Contexto, doc: dict, n: int, batidas: int) -> dict:
    """Duração de um plano em batidas da música. O vídeo fica mais longo ou mais curto."""
    p = _plano_n(doc, n)
    batidas = int(batidas)
    if not 1 <= batidas <= 32:
        raise midia.ErroMidia("um plano tem de 1 a 32 batidas")
    c = _cena_atual(ctx, p)
    periodo = 60.0 / float(doc["bpm"])
    if c is not None and batidas > p["batidas"] and batidas * periodo > _material(c) + 0.1:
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


def trocar(ctx: Contexto, doc: dict, n: int, id_cena: str) -> dict:
    """Põe outra cena no plano `n` (mesma duração), no melhor pedaço dela."""
    p = _plano_n(doc, n)
    c = ctx.por_id.get(id_cena)
    if c is None:
        raise midia.ErroMidia(f"cena {id_cena} não existe na triagem")
    if c.get("nunca"):
        raise midia.ErroMidia(f"a cena {id_cena} está marcada como ⛔ nunca usar")
    if ctx.fmt.so_horizontais and c["orientacao"] != "horizontal":
        raise midia.ErroMidia(f"o {ctx.fmt.nome} só usa cenas horizontais")
    if _material(c) < p["dur_saida"] - 0.05:
        raise midia.ErroMidia(f"a cena {id_cena} tem {_material(c):.1f} s; o plano pede {p['dur_saida']:.1f} s")
    _encaixar(ctx, doc, p, c, refazer_inicio=True)
    gamas = gamas_normalizacao(ctx.triagem["cenas"]) if doc.get("opcoes", {}).get("normalizar", True) else {}
    p["gama"] = round(gamas.get(c["id"], 1.0), 4)
    doc["editado"] = True
    return doc


def travar(doc: dict, n: int, travado: bool) -> dict:
    _plano_n(doc, n)["travado"] = bool(travado)
    return doc


def sugestoes(ctx: Contexto, doc: dict, n: int, limite: int = 24) -> list[dict]:
    """Cenas para trocar no plano `n`: as selecionadas que ainda não estão no vídeo e têm material para
    a duração dele, pela nota (as com ★ primeiro); depois as já usadas e as descartadas (não ⛔)."""
    p = _plano_n(doc, n)
    usadas = {q["cena"] for q in doc["planos"]}
    cand = [c for c in ctx.triagem["cenas"] if not c.get("nunca") and c["id"] != p["cena"]
            and (not ctx.fmt.so_horizontais or c["orientacao"] == "horizontal")
            and _material(c) >= p["dur_saida"] - 0.05]
    cand.sort(key=lambda c: (not c["selecionada"], c["id"] in usadas, not c.get("estrela"), -c["nota"]))
    return [{k: c.get(k) for k in ("id", "arquivo", "inicio", "fim", "duracao", "nota", "manobra", "miniatura",
                                   "selecionada", "estrela", "orientacao")} | {"usada": c["id"] in usadas}
            for c in cand[:limite]]


def regerar(ctx: Contexto, doc: dict, rascunho_atual: dict | None = None) -> dict:
    """Outra versão do plano: os planos travados ficam como estão (cena, trecho e duração) e os demais
    recebem outras cenas, sorteadas como numa versão alternativa e casadas com a música. Sem nenhum
    plano travado, é uma versão nova inteira (cortes também mudam). Ganha um número de versão novo."""
    musica = Path(doc["musica"])
    op = doc.get("opcoes", {})
    travados = [p for p in doc["planos"] if p.get("travado")]
    if not travados:
        pedido = doc.get("pedido") or {"duracao": doc["duracao"], "inicio_musica": doc["musica_inicio"]}
        return montar_plano(ctx.pasta, doc["formato"], musica, pedido["duracao"], pedido.get("inicio_musica"),
                            float(op.get("rampa", 1.0)), float(op.get("lento", 1.0)), doc["plano_min"],
                            doc["plano_max"], op.get("modo", "fixo"), "nova", doc.get("ordem_takes", "musica"),
                            bool(op.get("normalizar", True)), rascunho_atual or doc)
    novo = json.loads(json.dumps(doc))
    n_versao = proxima_versao(ctx.pasta, ctx.fmt, musica, rascunho_atual or doc)
    slug, dir_trab, _ = _nomes(ctx.pasta, ctx.fmt, musica, n_versao)
    rng = np.random.default_rng([n_versao, zlib.crc32(slug.encode()), 1])
    anteriores = _anteriores(_dir_formato(ctx.pasta, ctx.fmt))
    usos = usos_anteriores(ctx.triagem["cenas"], [j for d, j in anteriores.items() if d != dir_trab])
    ids_travados = {p["cena"] for p in travados}
    livres = [p for p in novo["planos"] if not p.get("travado")]
    cand = [c for c in ctx.cenas if c["id"] not in ids_travados] or ctx.cenas
    menor = min(p["dur_saida"] for p in livres)
    agito = agito_musica(ctx.m) if doc.get("ordem_takes", "musica") == "musica" else None
    dir_triagem = ctx.pasta / midia.PASTA_SAIDA / "triagem"
    try:
        rank = ranking(cand, menor, dir_triagem, rng, 1.0, usos, agito=agito)
    except midia.ErroMidia:
        rank = ranking(ctx.cenas, 0.0, dir_triagem, rng, 1.0, usos, agito=agito)
    escolhidas = _completar(rank, len(livres))
    slots = [(p["musica_inicio"], p["musica_inicio"] + p["dur_saida"]) for p in livres]
    abre = not novo["planos"][0].get("travado")
    ordem = _atribuir(escolhidas, slots, ctx.m, abre, int(rng.integers(0, 3)), rng, 1.0)
    gamas = gamas_normalizacao(ctx.triagem["cenas"]) if op.get("normalizar", True) else {}
    for p in livres:
        p["cena"] = ""  # o encaixe não deve evitar o pedaço da cena que saiu
    for p, c in zip(livres, ordem):
        _encaixar(ctx, novo, p, c, refazer_inicio=True)
        p["gama"] = round(gamas.get(c["id"], 1.0), 4)
    novo.update(versao_montagem=n_versao, editado=True, usos_evitados=len(usos),
                planejado_em=datetime.now().isoformat(timespec="seconds"))
    for k in ("final", "renderizado_em"):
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


TITULO_MEIO = 2.0  # meio do título na tela (s, entre Titulo.inicio e Titulo.fim): a capa usa esse quadro


@dataclass
class Titulo:
    texto: Path | None       # arquivos de texto (evita escapar acentos e dois-pontos no ffmpeg)
    subtitulo: Path | None
    inicio: float = 0.4
    fim: float = 3.6
    fade: float = 0.5


def _drawtext(t: Titulo, fmt: Formato, offset: float, dur: float) -> list[str]:
    """drawtext do título para um plano que começa em `offset` no vídeo final."""
    if not t.texto or offset >= t.fim or offset + dur <= t.inicio:
        return []
    T = f"(t+{offset:.4f})"
    a, b, f = t.inicio, t.fim, t.fade
    alfa = f"if(lt({T},{a + f:.3f}),({T}-{a:.3f})/{f:.3f},if(gt({T},{b - f:.3f}),({b:.3f}-{T})/{f:.3f},1))"
    vertical_ = fmt.altura > fmt.largura
    H = fmt.altura
    if vertical_:
        tam, x, y = round(H * 0.042), "(w-text_w)/2", round(H * 0.60)
        tam2, y2 = round(H * 0.024), round(H * 0.60 + H * 0.058)
    else:
        tam, x, y = round(H * 0.065), f"{round(fmt.largura * 0.06)}", round(H * 0.70)
        tam2, y2 = round(H * 0.035), round(H * 0.70 + H * 0.085)
    sombra = f"shadowcolor=black@0.55:shadowx={max(2, tam // 28)}:shadowy={max(2, tam // 28)}"
    comum = f"fontcolor=white:{sombra}:expansion=none:alpha='max(0,min(1,{alfa}))':enable='between({T},{a},{b})'"
    fonte_b = cor.escapar_caminho(FONTES / "segoeuib.ttf") if (FONTES / "segoeuib.ttf").exists() else None
    fonte_r = cor.escapar_caminho(FONTES / "segoeui.ttf") if (FONTES / "segoeui.ttf").exists() else None
    filtros = [f"drawtext=textfile={cor.escapar_caminho(t.texto)}"
               + (f":fontfile={fonte_b}" if fonte_b else "")
               + f":fontsize={tam}:x={x}:y={y}:{comum}"]
    if t.subtitulo:
        filtros.append(f"drawtext=textfile={cor.escapar_caminho(t.subtitulo)}"
                       + (f":fontfile={fonte_r}" if fonte_r else "")
                       + f":fontsize={tam2}:x={x}:y={y2}:{comum}")
    return filtros


def renderizar_plano(pasta: Path, p: Plano, fmt: Formato, plano_vert: dict | None, trat: cor.Tratamento | None,
                     destino: Path, extras: list[str], enc_args: tuple[str, list[str], str],
                     lado_maior: int | None = None) -> None:
    """Um plano já no formato final. `extras` = filtros aplicados depois da cor (título, fade);
    `lado_maior` = decodificar reduzido (prévia)."""
    enc, args, pix = enc_args
    info = midia.probe(pasta / p.arquivo)
    metodo = midia.decodificador_para(info)
    if fmt.altura > fmt.largura:
        pre, vf = vertical.filtro_vertical(info, plano_vert, p.inicio_fonte, metodo, None, "yuv420p",
                                           (fmt.largura, fmt.altura), lado_maior)
    else:
        pre, vf = _filtro_16x9(info, fmt, metodo)
        vf += ",format=yuv420p"
    vf += f",setpts='{_expr_rampa(p.rampa, p.dur_fonte)}'" if p.rampa > 1 else ",setpts=PTS-STARTPTS"
    vf += f",fps={FPS_NUM}/{FPS_DEN}"
    # cor sai em yuv 10 bits planar (drawtext/fade trabalham nele); converte para o encoder no fim
    inter = "yuv420p10le" if pix in ("p010le", "yuv420p10le") else "yuv420p"
    if trat:
        vf += "," + cor.cadeia_cor(trat, p.gama, inter)
    elif abs(p.gama - 1) > 1e-3:
        vf += f",eq=gamma={p.gama:.4f},format={inter}"
    else:
        vf += f",format={inter}"

    for e in extras:
        vf += "," + e
    vf += f",format={pix}"
    cmd = ["ffmpeg", "-v", "error", "-y", "-nostdin", *pre, "-ss", f"{p.inicio_fonte:.3f}",
           "-t", f"{p.dur_fonte + 0.4:.3f}", "-i", str(info.caminho), "-vf", vf, "-frames:v", str(p.quadros),
           "-an", *args, "-video_track_timescale", "30000", "-f", "mp4", str(destino)]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0:
        destino.unlink(missing_ok=True)  # não deixa arquivo pela metade
        raise midia.ErroMidia(f"falha no plano {p.n} ({p.cena}, {enc}): {r.stderr.decode(errors='replace')[-900:]}")


# --------------------------------------------------------------------------- áudio e junção

def audio_final(musica: Path, m_ini: float, dur: float, destino: Path, lufs: float = -14.0) -> dict:
    """Trecho da música com fades e loudness normalizado em 2 passadas (padrão Instagram/YouTube)."""
    fade = min(1.2, dur / 5)
    base = f"afade=t=in:d=0.03,afade=t=out:st={dur - fade:.3f}:d={fade:.3f}"
    alvo = f"I={lufs}:TP=-1.5:LRA=11"
    r = subprocess.run(["ffmpeg", "-v", "info", "-nostdin", "-ss", f"{m_ini:.3f}", "-t", f"{dur:.3f}", "-i", str(musica),
                        "-af", f"{base},loudnorm={alvo}:print_format=json", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    blocos = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", r.stderr)
    if not blocos:
        raise midia.ErroMidia(f"falha ao medir o volume da música: {r.stderr[-400:]}")
    med = json.loads(blocos[-1])
    ln = (f"loudnorm={alvo}:measured_I={med['input_i']}:measured_TP={med['input_tp']}:"
          f"measured_LRA={med['input_lra']}:measured_thresh={med['input_thresh']}:"
          f"offset={med['target_offset']}:linear=true")
    r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-nostdin", "-ss", f"{m_ini:.3f}", "-t", f"{dur:.3f}",
                        "-i", str(musica), "-af", f"{base},{ln},aresample=48000", "-c:a", "aac", "-b:a", "256k",
                        "-ac", "2", "-f", "mp4", str(destino)], capture_output=True)
    if r.returncode != 0:
        raise midia.ErroMidia(f"falha no áudio: {r.stderr.decode(errors='replace')[-400:]}")
    return {"lufs_original": float(med["input_i"]), "lufs_final": lufs}


def _linha_concat(c: Path) -> str:
    return "file '" + c.resolve().as_posix().replace("'", "'\\''") + "'\n"


def juntar(dir_trab: Path, clipes: list[Path], audio: Path, dur: float, destino: Path) -> None:
    lista = dir_trab / "lista.txt"
    lista.write_text("".join(_linha_concat(c) for c in clipes), encoding="utf-8")
    cmd = ["ffmpeg", "-v", "error", "-y", "-nostdin", "-f", "concat", "-safe", "0", "-i", str(lista),
           "-i", str(audio), "-map", "0:v", "-map", "1:a", "-c", "copy", "-t", f"{dur:.3f}",
           "-movflags", "+faststart", "-f", "mp4", str(destino)]
    r = subprocess.run(cmd, capture_output=True)
    lista.unlink(missing_ok=True)
    if r.returncode != 0:
        raise midia.ErroMidia(f"falha ao juntar: {r.stderr.decode(errors='replace')[-800:]}")


def capa(video: Path, t: float, destino: Path, largura: int) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.3f}", "-i", str(video), "-frames:v", "1",
                    "-vf", f"scale={largura}:-2:flags=lanczos", "-q:v", "2", str(destino)], capture_output=True)


def storyboard(planos: list[Plano], video: Path, fmt: Formato, destino: Path, titulo: str) -> None:
    from PIL import Image, ImageDraw

    from .contato import BRANCO, CINZA, FUNDO, _fonte, _nome_curto

    vert = fmt.altura > fmt.largura
    TW, TH = (216, 384) if vert else (384, 216)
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
        d.text((x, y + TH + 4), f"{p.n:02d} · {p.cena}" + ("  (gancho)" if k == 0 else ""), font=f_id, fill=BRANCO)
        d.text((x, y + TH + 24), f"{_nome_curto(p.arquivo)} {p.inicio_fonte:.1f}s · {p.dur_saida:.2f}s",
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


def assinatura(pasta: Path, p: Plano, fmt: Formato, pv: dict | None, trat: cor.Tratamento | None,
               enc_args: tuple[str, list[str], str], extras: dict | None, lado_maior: int | None) -> str:
    """Tudo o que muda os quadros de um plano renderizado. Mesma assinatura = mesmo arquivo."""
    st = (pasta / p.arquivo).stat()
    lut = None
    if trat and trat.lut:
        lst = Path(trat.lut).stat()
        lut = [Path(trat.lut).name, lst.st_size, int(lst.st_mtime), trat.lut_intensidade]
    d = {
        "v": VERSAO_RENDER, "arq": p.arquivo, "tam": st.st_size, "mt": int(st.st_mtime),
        "ini": round(p.inicio_fonte, 3), "dur": round(p.dur_fonte, 3), "q": p.quadros, "rampa": p.rampa,
        "gama": round(p.gama, 4), "fmt": [fmt.largura, fmt.altura], "lado": lado_maior,
        "pv": {k: pv.get(k) for k in ("modo", "x", "pontos")} if pv else None,
        "cor": [trat.look, trat.intensidade, lut] if trat else None,
        "enc": [enc_args[0], enc_args[1], enc_args[2]], "extras": extras,
    }
    return hashlib.sha1(json.dumps(d, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:24]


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

def _enquadramentos(pasta: Path, fmt: Formato, planos: list[Plano], modo: str) -> list[dict | None]:
    """Recorte 9:16 de cada plano, lido na hora do render (um ajuste no passo 3 vale para o rascunho)."""
    if fmt.altura <= fmt.largura:
        return [None] * len(planos)
    existentes = vertical.carregar_planos(pasta / midia.PASTA_SAIDA / "vertical" / "enquadramento.json")
    try:
        tri = carregar_triagem(pasta)["cenas"]
    except midia.ErroMidia:
        tri = []
    dir_cache = pasta / midia.PASTA_SAIDA / "triagem" / "cache"
    out, calculados = [], {}
    for p in planos:
        c = cena_do_plano(tri, asdict(p)) or {"id": p.cena, "arquivo": p.arquivo, "orientacao": p.orientacao,
                                               "inicio": p.inicio_fonte, "fim": p.inicio_fonte + p.dur_fonte}
        pv = vertical.plano_da_cena(existentes, c)
        if pv is None:
            if c["id"] not in calculados:
                calculados[c["id"]] = vertical.planejar(c, midia.probe(pasta / p.arquivo), dir_cache, modo)
            pv = calculados[c["id"]]
        out.append(pv)
    return out


def renderizar_montagem(pasta: Path, doc: dict, trat: cor.Tratamento | None, titulo: str | None = None,
                        subtitulo: str | None = None, fade_final: float = 0.6, previa: bool = False,
                        paralelo: int = PARALELO) -> Path:
    """Renderiza o plano `doc` (só lê o plano). Final: vídeo em _saida/final, planos limpos, storyboard e
    montagem.json. `previa`: 540p no modo mais rápido do encoder, em _saida/planos/<formato>_previa.mp4."""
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
    for p in planos:
        if not (pasta / p.arquivo).is_file():
            raise midia.ErroMidia(f"arquivo do plano {p.n} não encontrado: {p.arquivo}")
    dur = float(doc["duracao"])
    n_versao = int(doc.get("versao_montagem", 1))
    modo = doc.get("opcoes", {}).get("modo", "fixo")

    if previa:
        fmt_r = replace(fmt, largura=540, altura=960) if fmt.altura > fmt.largura \
            else replace(fmt, largura=960, altura=540)
        lado = 1920 if fmt.altura > fmt.largura else None
        enc = midia.escolher_encoder("h264")
        enc_args = (enc, midia.args_rapido(enc), midia.pix_fmt_encoder(enc))
    else:
        fmt_r, lado = fmt, None
        enc_args = midia.args_entrega(fmt.perfil)

    dir_fmt = _dir_formato(pasta, fmt)
    dir_final = pasta / midia.PASTA_SAIDA / "final"
    dir_planos = projeto.arq_rascunho(pasta, fmt.nome).parent
    limpar_temporarios(dir_fmt, dir_final, pasta)
    _dir_cache(pasta).mkdir(parents=True, exist_ok=True)
    slug, dir_trab, nome = _nomes(pasta, fmt, musica, n_versao)
    if previa:
        video = dir_planos / f"{fmt.nome}_previa.mp4"
        trab = dir_planos / f"previa{SUFIXO_TMP}"
    else:
        video = dir_final / f"{nome}.mp4"
        trab = dir_trab.with_name(dir_trab.name + SUFIXO_TMP)
    video_tmp = video.with_name(video.stem + SUFIXO_TMP + ".mp4")
    if trab.exists():
        shutil.rmtree(trab)
    (trab / "clipes").mkdir(parents=True)
    video.parent.mkdir(parents=True, exist_ok=True)

    if not previa:
        cfg = midia.ENTREGA[fmt.perfil]
        estimado = dur * cfg["maximo"] * 1e6 / 8 * 2.2  # planos + final
        livre = midia.espaco_livre(trab)
        if estimado > livre - 1.0e9:
            shutil.rmtree(trab, ignore_errors=True)
            raise midia.ErroMidia(f"espaço insuficiente: ~{estimado / 1e9:.1f} GB necessários, "
                                  f"{livre / 1e9:.1f} GB livres")
    try:
        usados = _renderizar_tudo(pasta, doc, fmt_r, planos, trat, titulo, subtitulo, fade_final, trab, video_tmp,
                                  enc_args, lado, previa, modo, paralelo, video, t0)
        if previa:
            os.replace(video_tmp, video)
            shutil.rmtree(trab, ignore_errors=True)
        else:
            if dir_trab.exists():
                shutil.rmtree(dir_trab)
            os.replace(trab, dir_trab)
            os.replace(video_tmp, video)
    except BaseException:
        shutil.rmtree(trab, ignore_errors=True)
        video_tmp.unlink(missing_ok=True)
        raise
    podar_cache(pasta, manter=usados)

    tam = video.stat().st_size / 1e6
    if previa:
        print(f"\nPRÉVIA: {video}  ({tam:.0f} MB, {dur:.1f}s, {time.time() - t0:.0f}s)")
        progresso.evento(1.0, "pronto")
        return video
    t_capa = TITULO_MEIO if titulo else planos[0].dur_saida / 2
    capa(video, t_capa, dir_final / f"{nome}_capa.jpg", 1080 if fmt.altura > fmt.largura else 1280)
    print(f"\nFINAL: {video}  ({tam:.0f} MB, {dur:.1f}s, {time.time() - t0:.0f}s)")
    print(f"capa:  {dir_final / f'{nome}_capa.jpg'}")
    print(f"planos limpos p/ CapCut: {dir_trab / 'clipes'}")
    progresso.evento(1.0, "pronto")
    return video


def _renderizar_tudo(pasta, doc, fmt, planos, trat, titulo, subtitulo, fade_final, dir_trab, video, enc_args,
                     lado, previa, modo, paralelo, video_final, t0) -> set[Path]:
    """Planos (pelo cache, `paralelo` por vez), áudio e junção dentro de `dir_trab` (temporária); no
    vídeo final também storyboard e montagem.json. Devolve os arquivos do cache usados."""
    dir_cache = _dir_cache(pasta)
    tit = Titulo(None, None)
    if titulo:
        (dir_trab / "titulo.txt").write_text(titulo, encoding="utf-8")
        tit.texto = dir_trab / "titulo.txt"
        if subtitulo:
            (dir_trab / "subtitulo.txt").write_text(subtitulo, encoding="utf-8")
            tit.subtitulo = dir_trab / "subtitulo.txt"

    enquadramentos = _enquadramentos(pasta, fmt, planos, modo)
    gs = [p.gama for p in planos]
    print(f"renderizando {len(planos)} planos {fmt.largura}x{fmt.altura} com {enc_args[0]}"
          + (" (prévia rápida)" if previa else "")
          + (f", cor: {trat.rotulo()}" if trat else "") + (f", título: {titulo!r}" if titulo else "")
          + (f", brilho igualado (γ {min(gs):.2f}–{max(gs):.2f})" if any(abs(g - 1) > 1e-3 for g in gs) else ""),
          flush=True)

    # tarefas por assinatura: (plano, enquadramento, filtros extras). No final, cada plano tem a versão
    # limpa (CapCut) e, se tiver título/fade, a versão com eles; na prévia, só a que entra no vídeo.
    tarefas: dict[str, tuple] = {}
    limpos, finais = [], []
    for p, pv in zip(planos, enquadramentos):
        extras = _drawtext(tit, fmt, p.inicio_saida, p.dur_saida)
        desc = {"titulo": titulo, "subtitulo": subtitulo, "offset": p.inicio_saida} if extras else None
        if fade_final > 0 and p is planos[-1]:
            extras.append(f"fade=t=out:st={max(0.0, p.dur_saida - fade_final):.3f}:d={fade_final:.3f}")
            desc = {**(desc or {}), "fade": fade_final}
        k_limpo = assinatura(pasta, p, fmt, pv, trat, enc_args, None, lado)
        if not previa or not extras:
            tarefas.setdefault(k_limpo, (p, pv, []))
        limpos.append(k_limpo)
        if extras:
            k = assinatura(pasta, p, fmt, pv, trat, enc_args, desc, lado)
            tarefas.setdefault(k, (p, pv, extras))
            finais.append(k)
        else:
            finais.append(k_limpo)

    arquivos: dict[str, Path] = {}

    def fazer(chave: str) -> tuple[str, Path, bool, float]:
        p, pv, extras = tarefas[chave]
        tp = time.time()
        arq, veio = _no_cache(dir_cache, chave, ".mp4",
                              lambda dst: renderizar_plano(pasta, p, fmt, pv, trat, dst, extras, enc_args, lado))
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
                p, _, extras = tarefas[chave]
                print(f"  {p.n:02d} {p.cena} {Path(p.arquivo).stem[-8:]} @{p.inicio_fonte:6.2f}s  {p.dur_saida:.2f}s  "
                      f"{p.velocidade}{'  com título/fade' if extras else ''}  "
                      f"({'do cache' if veio else f'{seg:.0f}s'})", flush=True)
                progresso.evento(0.03 + 0.85 * feitos / total, "planos", feitos=feitos, total=total)
        except BaseException:
            for f in futuros:
                f.cancel()
            raise
    if reaproveitados:
        print(f"  {reaproveitados} de {total} planos reaproveitados do cache", flush=True)

    m_ini, dur = float(doc["musica_inicio"]), float(doc["duracao"])
    musica = Path(doc["musica"])
    st = musica.stat()
    k_audio = hashlib.sha1(json.dumps([str(musica), st.st_size, int(st.st_mtime), round(m_ini, 3),
                                       round(dur, 3), -14.0]).encode("utf-8")).hexdigest()[:24]
    info_audio: dict = {}

    def gerar_audio(dst):
        info_audio.update(audio_final(musica, m_ini, dur, dst))
    audio, _ = _no_cache(dir_cache, k_audio, ".m4a", gerar_audio)
    progresso.evento(0.92, "audio")
    juntar(dir_trab, [arquivos[k] for k in finais], audio, dur, video)
    progresso.evento(0.97, "juntar")
    usados = set(arquivos.values()) | {audio}
    if previa:
        return usados

    for p, k in zip(planos, limpos):  # planos limpos para o CapCut (hardlink do cache: sem gastar disco)
        _vincular(arquivos[k], dir_trab / "clipes" / f"{p.n:02d}_{p.cena}.mp4")
    storyboard(planos, video, fmt, dir_trab / "storyboard.jpg",
               f"{pasta.name} · {musica.stem} · {doc['bpm']:.0f} BPM · {dur:.1f}s · {fmt.nome} · "
               f"versão {doc.get('versao_montagem', 1)}")
    # montagem.json por último: a pasta só "conta" como versão gerada quando ele existe
    final = {**doc, "cor": trat.rotulo() if trat else None, "titulo": titulo, "subtitulo": subtitulo,
             "fade_final": fade_final, "audio": info_audio or doc.get("audio"), "encoder": enc_args[0],
             "final": str(video_final), "renderizado_em": datetime.now().isoformat(timespec="seconds"),
             "segundos_render": round(time.time() - t0, 1), "planos_do_cache": reaproveitados,
             "dica_capcut": (f"clipes/ sem título, em ordem; comece a música em "
                             f"{int(m_ini // 60)}:{m_ini % 60:05.2f} para os cortes caírem na batida"),
             "planos": [asdict(p) for p in planos]}
    (dir_trab / "montagem.json").write_text(json.dumps(final, ensure_ascii=False, indent=2), encoding="utf-8")
    return usados


# --------------------------------------------------------------------------- comando

def executar(pasta: Path, formato: str, musica: Path, duracao: float, inicio_musica: float | None,
             trat: cor.Tratamento | None, rampa: float = 1.0, lento: float = 1.0,
             plano_min: float | None = None, plano_max: float | None = None,
             modo: str = "fixo", titulo: str | None = None, subtitulo: str | None = None,
             fade_final: float = 0.6, versao: int | str = 1, ordem_takes: str = "musica",
             normalizar: bool = True) -> Path:
    """Planeja e renderiza de uma vez (o plano também vira o rascunho do storyboard deste formato).
    `versao`: 1 = a montagem padrão (sempre a mesma para as mesmas opções); 2, 3… = alternativas
    sorteadas que evitam as cenas das outras versões; "nova" = próximo número livre. `normalizar`
    aproxima o brilho das cenas entre si (sem saltos de exposição entre planos)."""
    pasta = pasta.resolve()
    midia.exigir_ffmpeg()
    print(f"analisando {musica.name}...", flush=True)
    doc = montar_plano(pasta, formato, musica, duracao, inicio_musica, rampa, lento, plano_min, plano_max, modo,
                       versao, ordem_takes, normalizar, projeto.carregar_rascunho(pasta, formato))
    print(resumo_plano(doc), flush=True)
    projeto.salvar_rascunho(pasta, formato, doc)
    video = renderizar_montagem(pasta, doc, trat, titulo, subtitulo, fade_final)
    doc.update(final=str(video), renderizado_em=datetime.now().isoformat(timespec="seconds"))
    projeto.salvar_rascunho(pasta, formato, doc)
    return video


def executar_rascunho(pasta: Path, formato: str, trat: cor.Tratamento | None, titulo: str | None = None,
                      subtitulo: str | None = None, fade_final: float = 0.6, previa: bool = False) -> Path:
    """Renderiza o rascunho do storyboard (o plano editado na interface) — final ou prévia rápida."""
    pasta = pasta.resolve()
    doc = projeto.carregar_rascunho(pasta, formato)
    if not doc:
        raise midia.ErroMidia(f"nenhum storyboard de {formato} para este voo: monte um antes")
    print(resumo_plano(doc), flush=True)
    video = renderizar_montagem(pasta, doc, trat, titulo, subtitulo, fade_final, previa,
                                PARALELO_PREVIA if previa else PARALELO)
    if not previa:  # o rascunho passa a apontar para o vídeo que gerou
        atual = projeto.carregar_rascunho(pasta, formato) or doc
        if atual.get("planos") == doc.get("planos"):  # não foi editado durante o render
            atual.update(final=str(video), renderizado_em=datetime.now().isoformat(timespec="seconds"))
            projeto.salvar_rascunho(pasta, formato, atual)
    return video


def limpar_temporarios(dir_fmt: Path, dir_final: Path, pasta: Path | None = None) -> None:
    """Apaga o que sobrou de renders interrompidos (pastas e arquivos com sufixo .tmp)."""
    for d in dir_fmt.glob(f"*{SUFIXO_TMP}") if dir_fmt.is_dir() else []:
        if d.is_dir():
            shutil.rmtree(d, ignore_errors=True)
    for f in dir_final.iterdir() if dir_final.is_dir() else []:
        if f.is_file() and (f.name.endswith(f".mp4{SUFIXO_TMP}") or f.name.endswith(f"{SUFIXO_TMP}.mp4")):
            f.unlink(missing_ok=True)
    if pasta is not None:
        for d in (_dir_cache(pasta), pasta / midia.PASTA_SAIDA / "planos"):
            for f in d.iterdir() if d.is_dir() else []:
                if SUFIXO_TMP not in f.name or f.name.endswith(".json.tmp"):
                    continue
                if f.is_dir():
                    shutil.rmtree(f, ignore_errors=True)
                else:
                    f.unlink(missing_ok=True)
