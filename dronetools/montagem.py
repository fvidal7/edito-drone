"""Etapas 4 e 5 — montagem na batida da música e entrega final (Reels 9:16 ou YouTube 16:9).

Saídas:
  _saida/final/<voo>_<musica>_<formato>.mp4   vídeo pronto para postar
  _saida/final/<voo>_<musica>_<formato>_capa.jpg
  _saida/<formato>/<musica>/clipes/NN_cXXX.mp4   planos limpos (sem título), se quiser ajustar no CapCut
  _saida/<formato>/<musica>/storyboard.jpg, montagem.json
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import time
import zlib
from dataclasses import asdict, dataclass
from pathlib import Path

import cv2
import numpy as np

from . import cor, midia, ritmo, vertical
from .cor_preview import carregar_triagem, gamas_normalizacao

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


def ranking(cenas: list[dict], dur_min: float, dir_triagem: Path, rng: np.random.Generator | None = None,
            variacao: float = 0.0, usos_anteriores: dict[str, int] | None = None,
            agito: float | None = None, similaridade_max: float = 0.92) -> list[dict]:
    """Cenas em ordem de preferência: nota alta primeiro, evitando repetir arquivo e cenas parecidas.
    Numa versão alternativa (`variacao` > 0) a nota ganha ruído e perde pontos quem já foi usado.
    Com `agito` (0-1, da música), ganha até +0,5 quem tem o movimento no tom da música."""
    cand = [c for c in cenas if c["duracao"] >= dur_min + 0.1]
    if not cand:
        raise midia.ErroMidia(f"nenhuma cena selecionada tem {dur_min + 0.1:.1f}s ou mais")
    usos = usos_anteriores or {}
    ruido = {c["id"]: (rng.normal(0, 0.8 * variacao) if rng is not None and variacao > 0 else 0.0) for c in cand}
    afinidade = {c["id"]: 0.0 for c in cand}
    if agito is not None:
        for c, r in zip(cand, _rank01([_intensidade(c) for c in cand])):
            afinidade[c["id"]] = 0.5 - abs(r - agito)
    nota = {c["id"]: c["nota"] - 2.5 * usos.get(c["id"], 0) + ruido[c["id"]] + afinidade[c["id"]] for c in cand}
    cand.sort(key=lambda c: -nota[c["id"]])
    hists = {c["id"]: _hist(dir_triagem / c["miniatura"]) if c.get("miniatura") else None for c in cand}

    def parecida(c, escolhidas):
        h = hists[c["id"]]
        return h is not None and any(
            hists[e["id"]] is not None and cv2.compareHist(h, hists[e["id"]], cv2.HISTCMP_CORREL) > similaridade_max
            for e in escolhidas)

    ordem: list[dict] = []
    for c in cand:  # 1ª passada: arquivos diferentes e visual diferente
        if all(e["arquivo"] != c["arquivo"] for e in ordem) and not parecida(c, ordem):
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
            a = float(pl.get("inicio_fonte", 0.0))
            b = a + float(pl.get("dur_fonte", 0.0))
            if b <= a:
                continue
            melhor = max((c for c in cenas if c["arquivo"] == pl.get("arquivo")),
                         key=lambda c: midia.sobreposicao(a, b, c["inicio"], c["fim"]), default=None)
            if melhor is not None and midia.sobreposicao(a, b, melhor["inicio"], melhor["fim"]) >= 0.5 * (b - a):
                usos[melhor["id"]] = usos.get(melhor["id"], 0) + 1
    return usos


def _completar(rank: list[dict], k: int) -> list[dict]:
    """As k primeiras do ranking; faltando, reaproveita as mais longas em outro trecho."""
    escolhidas = rank[:k]
    longas = sorted(rank, key=lambda c: -c["duracao"])
    i = 0
    while len(escolhidas) < k:
        escolhidas.append(longas[i % len(longas)])
        i += 1
    return escolhidas


def _ordenar(escolhidas: list[dict], sorteio_gancho: int = 0) -> list[dict]:
    """Gancho (melhor nota; numa versão alternativa, uma das 3 melhores) primeiro, resto em ordem do voo."""
    por_nota = sorted(range(len(escolhidas)), key=lambda j: -escolhidas[j]["_nota_ef"])
    j_gancho = por_nota[min(sorteio_gancho, len(por_nota) - 1)]
    resto = sorted((c for j, c in enumerate(escolhidas) if j != j_gancho), key=lambda c: (midia.chave_natural(c["arquivo"]), c["inicio"]))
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
    return m.get("velocidade_pct_s", 0.0) < lento and m.get("velocidade_m_s", 0.0) < 4.0         and m.get("giro_graus_s", 0.0) < 8.0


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


def _casar(escolhidas: list[dict], cortes: list[float], m: ritmo.Musica, sorteio_gancho: int = 0,
           rng: np.random.Generator | None = None, variacao: float = 0.0) -> list[dict]:
    """Gancho primeiro; os demais planos recebem as cenas casando intensidade com a música: trechos
    mais fortes ganham as cenas com mais movimento, os calmos as tomadas lentas. Entre cenas de
    intensidade parecida, mantém a ordem do voo. Evita pôr cena curta num plano longo."""
    from scipy.optimize import linear_sum_assignment

    por_nota = sorted(range(len(escolhidas)), key=lambda j: -escolhidas[j]["_nota_ef"])
    j_gancho = por_nota[min(sorteio_gancho, len(por_nota) - 1)]
    resto = sorted((c for j, c in enumerate(escolhidas) if j != j_gancho), key=lambda c: (midia.chave_natural(c["arquivo"]), c["inicio"]))
    slots = list(zip(cortes[1:-1], cortes[2:]))
    if len(resto) < 2 or len(slots) != len(resto):
        return [escolhidas[j_gancho]] + resto

    def energia(a, b):
        sel = (m.t_energia >= a) & (m.t_energia < b)
        return float(m.energia[sel].mean()) if sel.any() else 0.0

    e = _rank01([energia(a, b) for a, b in slots])
    v = _rank01([_intensidade(c) for c in resto])
    cron = np.linspace(0, 1, len(resto))   # posição da cena na ordem do voo
    pos = np.linspace(0, 1, len(slots))    # posição do plano no vídeo
    dur = np.array([b - a for a, b in slots])
    material = np.array([c["duracao"] - 0.1 for c in resto])
    custo = ((e[:, None] - v[None, :]) ** 2
             + 0.08 * np.abs(pos[:, None] - cron[None, :])
             + 5.0 * (material[None, :] < dur[:, None]))
    if rng is not None and variacao > 0:
        custo = custo + rng.normal(0, 0.04 * variacao, custo.shape)
    linhas, colunas = linear_sum_assignment(custo)
    return [escolhidas[j_gancho]] + [resto[j] for _, j in sorted(zip(linhas, colunas))]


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
        pico = 1.0
        if rampa > 1 and _lenta(c, lento) and c["duracao"] >= d * _fator_rampa(rampa) + 0.1:
            pico = rampa
        L = d * _fator_rampa(pico)
        ja = usados.setdefault(c["id"], [])
        ini = _melhor_inicio(c, L, ja, rng)
        ja.append(ini)
        saida.append((c, round(ini, 3), pico))
    return saida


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
                     destino: Path, extras: list[str], enc_args: tuple[str, list[str], str]) -> None:
    """Um plano já no formato final. `extras` = filtros aplicados depois da cor (título, fade)."""
    enc, args, pix = enc_args
    info = midia.probe(pasta / p.arquivo)
    metodo = midia.escolher_decodificador(info.caminho)
    if fmt.altura > fmt.largura:
        pre, vf = vertical.filtro_vertical(info, plano_vert, p.inicio_fonte, metodo, None, "yuv420p")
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
           "-an", *args, "-video_track_timescale", "30000", str(destino)]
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
                        "-ac", "2", str(destino)], capture_output=True)
    if r.returncode != 0:
        raise midia.ErroMidia(f"falha no áudio: {r.stderr.decode(errors='replace')[-400:]}")
    return {"lufs_original": float(med["input_i"]), "lufs_final": lufs}


def juntar(dir_trab: Path, clipes: list[Path], audio: Path, dur: float, destino: Path) -> None:
    lista = dir_trab / "lista.txt"
    lista.write_text("".join(f"file '{c.relative_to(dir_trab).as_posix()}'\n" for c in clipes), encoding="utf-8")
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


# --------------------------------------------------------------------------- comando

def executar(pasta: Path, formato: str, musica: Path, duracao: float, inicio_musica: float | None,
             trat: cor.Tratamento | None, rampa: float = 1.0, lento: float = 1.0,
             plano_min: float | None = None, plano_max: float | None = None,
             modo: str = "fixo", titulo: str | None = None, subtitulo: str | None = None,
             fade_final: float = 0.6, versao: int | str = 1, ordem_takes: str = "musica",
             normalizar: bool = True) -> Path:
    """`versao`: 1 = a montagem padrão (sempre a mesma para as mesmas opções); 2, 3… = alternativas
    sorteadas que evitam as cenas das outras versões; "nova" = próximo número livre. `normalizar`
    aproxima o brilho das cenas entre si (sem saltos de exposição entre planos)."""
    fmt = FORMATOS[formato]
    p_min = plano_min if plano_min is not None else fmt.plano_min
    p_max = plano_max if plano_max is not None else fmt.plano_max
    if p_min <= 0 or p_max <= 0:
        raise midia.ErroMidia("a duração dos planos precisa ser positiva")
    p_min, p_max = min(p_min, p_max), max(p_min, p_max)
    pasta = pasta.resolve()
    midia.exigir_ffmpeg()
    if not musica.is_file():
        raise midia.ErroMidia(f"música não encontrada: {musica}")
    doc = carregar_triagem(pasta)
    cenas = [c for c in doc["cenas"] if c["selecionada"] and (not fmt.so_horizontais or c["orientacao"] == "horizontal")]
    if not cenas:
        raise midia.ErroMidia("nenhuma cena selecionada" + (" horizontal" if fmt.so_horizontais else "")
                              + " no triagem.json")

    t0 = time.time()
    print(f"analisando {musica.name}...", flush=True)
    m = ritmo.analisar(musica)
    dur_alvo = min(fmt.dur_max, max(fmt.dur_min, duracao))
    if dur_alvo > m.duracao - 1:
        dur_alvo = m.duracao - 1
    m_ini, m_fim = ritmo.escolher_trecho(m, dur_alvo, min(fmt.dur_min, dur_alvo), min(fmt.dur_max, m.duracao),
                                         inicio=inicio_musica)
    dur = m_fim - m_ini

    slug = cor._slug(musica.stem)[:40] or "musica"
    dir_fmt = pasta / midia.PASTA_SAIDA / fmt.nome
    dir_final = pasta / midia.PASTA_SAIDA / "final"
    base_nome = f"{cor._slug(pasta.name)}_{slug}_{fmt.nome}"
    sufixo = lambda n: "" if n == 1 else f"_v{n}"  # noqa: E731
    limpar_temporarios(dir_fmt, dir_final)  # sobras de um render interrompido
    # vídeos já gerados deste voo neste formato (qualquer música): versão e cenas usadas
    anteriores: dict[Path, dict] = {}
    for arq in dir_fmt.glob("*/montagem.json"):
        try:
            anteriores[arq.parent] = json.loads(arq.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    if versao == "nova":  # a numeração é do voo, não da música: "outra versão" sempre varia
        n_versao = max((int(j.get("versao_montagem", 1)) for j in anteriores.values()), default=0) + 1
        while (dir_final / f"{base_nome}{sufixo(n_versao)}.mp4").exists() or (dir_fmt / f"{slug}{sufixo(n_versao)}").exists():
            n_versao += 1
    else:
        n_versao = int(versao)
        if n_versao < 1:
            raise midia.ErroMidia("a versão começa em 1")
    dir_trab = dir_fmt / f"{slug}{sufixo(n_versao)}"

    rng, variacao, usos = None, 0.0, {}
    if n_versao > 1:
        rng, variacao = np.random.default_rng([n_versao, zlib.crc32(slug.encode())]), 1.0
        # cenas já usadas nos outros vídeos deste voo (pelo trecho do arquivo, não pelo ID: vale mesmo
        # se a triagem rodou de novo depois)
        usos = usos_anteriores(doc["cenas"], [j for d, j in anteriores.items() if d != dir_trab])

    dir_triagem = pasta / midia.PASTA_SAIDA / "triagem"
    if ordem_takes not in ("musica", "voo"):
        raise midia.ErroMidia("ordem dos takes: 'musica' ou 'voo'")
    casar = ordem_takes == "musica"
    ordem, cortes = planejar(cenas, m, m_ini, m_fim, p_min, p_max, dir_triagem, rng, variacao, usos, casar)

    pos = [round((c - m_ini) * FPS) for c in cortes]  # arredonda posições, não durações: sem desvio
    quadros = [b - a for a, b in zip(pos[:-1], pos[1:])]
    duracoes = [q / FPS for q in quadros]
    escolha = posicionar(ordem, duracoes, rampa, lento, rng)
    print(f"  {m.bpm:.1f} BPM · trecho {m_ini:.2f}–{m_fim:.2f}s ({dur:.1f}s) · {len(duracoes)} planos de "
          f"{min(duracoes):.2f} a {max(duracoes):.2f}s (pedido {p_min:g}–{p_max:g}s) · versão {n_versao}"
          + (f" (evitando {len(usos)} cenas já usadas)" if usos else "")
          + (f" · cenas casadas com a música (agito {agito_musica(m):.2f})" if casar else " · ordem do voo"))

    arq_planos = pasta / midia.PASTA_SAIDA / "vertical" / "enquadramento.json"
    existentes = vertical.carregar_planos(arq_planos)
    gamas = gamas_normalizacao(doc["cenas"]) if normalizar else {}
    planos, enquadramentos = [], []
    for k, ((c, ini, pico), q, d, mc, ps) in enumerate(zip(escolha, quadros, duracoes, cortes, pos), 1):
        pv = None
        if fmt.altura > fmt.largura:
            pv = vertical.plano_da_cena(existentes, c) or vertical.planejar(
                c, midia.probe(pasta / c["arquivo"]), dir_triagem / "cache", modo)
        enquadramentos.append(pv)
        planos.append(Plano(
            n=k, cena=c["id"], arquivo=c["arquivo"], orientacao=c["orientacao"], nota=c["nota"],
            inicio_fonte=ini, dur_fonte=round(d * _fator_rampa(pico), 3), dur_saida=round(d, 3), quadros=q,
            inicio_saida=round(ps / FPS, 3), musica_inicio=round(mc, 3),
            velocidade="1x" if pico <= 1 else f"rampa 1x→{pico:g}x→1x", rampa=pico,
            gama=round(gamas.get(c["id"], 1.0), 4)))

    # tudo é feito numa pasta temporária e só troca de lugar no fim: um render que falha ou é cancelado
    # não apaga a versão anterior nem deixa pasta pela metade
    dir_final.mkdir(parents=True, exist_ok=True)
    nome = f"{base_nome}{sufixo(n_versao)}"
    video = dir_final / f"{nome}.mp4"
    trab = dir_trab.with_name(dir_trab.name + SUFIXO_TMP)
    video_tmp = video.with_name(video.name + SUFIXO_TMP)
    if trab.exists():
        shutil.rmtree(trab)
    (trab / "clipes").mkdir(parents=True)

    cfg = midia.ENTREGA[fmt.perfil]
    estimado = dur * cfg["maximo"] * 1e6 / 8 * 2.2  # planos + final
    livre = midia.espaco_livre(trab)
    if estimado > livre - 1.0e9:
        shutil.rmtree(trab, ignore_errors=True)
        raise midia.ErroMidia(f"espaço insuficiente: ~{estimado / 1e9:.1f} GB necessários, {livre / 1e9:.1f} GB livres")
    try:
        _renderizar_tudo(pasta, fmt, planos, enquadramentos, trat, titulo, subtitulo, fade_final, musica, m_ini,
                         dur, trab, video_tmp, m, n_versao, p_min, p_max, ordem_takes, normalizar, video)
        if dir_trab.exists():
            shutil.rmtree(dir_trab)
        os.replace(trab, dir_trab)
        os.replace(video_tmp, video)
    except BaseException:
        shutil.rmtree(trab, ignore_errors=True)
        video_tmp.unlink(missing_ok=True)
        raise

    t_capa = TITULO_MEIO if titulo else planos[0].dur_saida / 2
    capa(video, t_capa, dir_final / f"{nome}_capa.jpg", 1080 if fmt.altura > fmt.largura else 1280)
    tam = video.stat().st_size / 1e6
    print(f"\nFINAL: {video}  ({tam:.0f} MB, {dur:.1f}s, {time.time() - t0:.0f}s)")
    print(f"capa:  {dir_final / f'{nome}_capa.jpg'}")
    print(f"planos limpos p/ CapCut: {dir_trab / 'clipes'}")
    return video


def _renderizar_tudo(pasta, fmt, planos, enquadramentos, trat, titulo, subtitulo, fade_final, musica, m_ini, dur,
                     dir_trab, video, m, n_versao, p_min, p_max, ordem_takes, normalizar, video_final) -> None:
    """Planos, áudio, junção, storyboard e montagem.json dentro de `dir_trab` (temporária); o vídeo
    vai para `video` (temporário) e o montagem.json já aponta para `video_final`."""
    dir_clipes = dir_trab / "clipes"

    tit = Titulo(None, None)
    if titulo:
        (dir_trab / "titulo.txt").write_text(titulo, encoding="utf-8")
        tit.texto = dir_trab / "titulo.txt"
        if subtitulo:
            (dir_trab / "subtitulo.txt").write_text(subtitulo, encoding="utf-8")
            tit.subtitulo = dir_trab / "subtitulo.txt"

    enc_args = midia.args_entrega(fmt.perfil)
    gs = [p.gama for p in planos]
    print(f"renderizando {len(planos)} planos {fmt.largura}x{fmt.altura} com {enc_args[0]}"
          + (f", cor: {trat.rotulo()}" if trat else "") + (f", título: {titulo!r}" if titulo else "")
          + (f", brilho igualado (γ {min(gs):.2f}–{max(gs):.2f})" if normalizar else ""))

    # planos com título/fade (vídeo final) e, se houver título, também a versão limpa para o CapCut
    finais, limpos = [], []
    for p, pv in zip(planos, enquadramentos):
        extras = _drawtext(tit, fmt, p.inicio_saida, p.dur_saida)
        if fade_final > 0 and p is planos[-1]:
            extras.append(f"fade=t=out:st={max(0.0, p.dur_saida - fade_final):.3f}:d={fade_final:.3f}")
        limpo = dir_clipes / f"{p.n:02d}_{p.cena}.mp4"
        tp = time.time()
        renderizar_plano(pasta, p, fmt, pv, trat, limpo, [], enc_args)
        limpos.append(limpo)
        if extras:
            com = dir_trab / f"final_{p.n:02d}.mp4"
            renderizar_plano(pasta, p, fmt, pv, trat, com, extras, enc_args)
            finais.append(com)
        else:
            finais.append(limpo)
        print(f"  {p.n:02d} {p.cena} {Path(p.arquivo).stem[-8:]} @{p.inicio_fonte:6.2f}s  {p.dur_saida:.2f}s  "
              f"{p.velocidade}  ({time.time() - tp:.0f}s)", flush=True)

    audio = dir_trab / "audio.m4a"
    info_audio = audio_final(musica, m_ini, dur, audio)
    juntar(dir_trab, finais, audio, dur, video)
    for f in dir_trab.glob("final_*.mp4"):
        f.unlink()

    storyboard(planos, video, fmt, dir_trab / "storyboard.jpg",
               f"{pasta.name} · {musica.stem} · {m.bpm:.0f} BPM · {dur:.1f}s · {fmt.nome} · versão {n_versao}")
    # montagem.json por último: a pasta só "conta" como versão gerada quando ele existe
    (dir_trab / "montagem.json").write_text(json.dumps({
        "versao": 1, "formato": fmt.nome, "pasta": str(pasta), "musica": str(musica), "bpm": round(m.bpm, 2),
        "musica_inicio": round(m_ini, 3), "musica_fim": round(m_ini + dur, 3), "duracao": round(dur, 3),
        "plano_min": p_min, "plano_max": p_max, "versao_montagem": n_versao, "ordem_takes": ordem_takes,
        "fps": f"{FPS_NUM}/{FPS_DEN}", "cor": trat.rotulo() if trat else None, "normalizar": normalizar,
        "titulo": titulo, "subtitulo": subtitulo, "audio": info_audio, "encoder": enc_args[0],
        "final": str(video_final),
        "dica_capcut": (f"clipes/ sem título, em ordem; comece a música em "
                        f"{int(m_ini // 60)}:{m_ini % 60:05.2f} para os cortes caírem na batida"),
        "planos": [asdict(p) for p in planos],
    }, ensure_ascii=False, indent=2), encoding="utf-8")


SUFIXO_TMP = ".tmp"


def limpar_temporarios(dir_fmt: Path, dir_final: Path) -> None:
    """Apaga o que sobrou de renders interrompidos (pastas e vídeos com sufixo .tmp)."""
    for d in dir_fmt.glob(f"*{SUFIXO_TMP}") if dir_fmt.is_dir() else []:
        if d.is_dir():
            shutil.rmtree(d, ignore_errors=True)
    for f in dir_final.glob(f"*.mp4{SUFIXO_TMP}") if dir_final.is_dir() else []:
        f.unlink(missing_ok=True)
