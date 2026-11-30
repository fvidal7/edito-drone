"""Etapa 4a — análise da música: BPM, batidas, compassos e o trecho mais forte para o reel."""
from __future__ import annotations

import hashlib
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import midia

SR = 22050
HOP = 512


@dataclass
class Musica:
    caminho: Path
    duracao: float
    bpm: float
    batidas: np.ndarray      # s
    compassos: np.ndarray    # s (estimativa: 1 a cada 4 batidas, na fase de maior ataque)
    energia: np.ndarray      # RMS normalizado por quadro de análise
    t_energia: np.ndarray    # s

    @property
    def periodo(self) -> float:
        return 60.0 / self.bpm


def carregar_audio(caminho: Path, sr: int = SR) -> np.ndarray:
    """Decodifica qualquer áudio (mp3, m4a, wav...) para mono float32 via ffmpeg."""
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-i", str(caminho), "-vn", "-ac", "1", "-ar", str(sr),
           "-f", "f32le", "-"]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0 or not r.stdout:
        raise midia.ErroMidia(f"não consegui ler o áudio {caminho.name}: {r.stderr.decode(errors='replace')[-300:]}")
    return np.frombuffer(r.stdout, np.float32).copy()


VERSAO_ANALISE = 1
# cache da análise (a música fica onde está; o cache vai para a pasta do projeto, fora do git)
PASTA_CACHE = Path(__file__).resolve().parent.parent / "cache" / "musica"


def _arquivo_cache(caminho: Path) -> Path:
    st = caminho.stat()
    chave = f"{VERSAO_ANALISE}|{caminho.resolve()}|{st.st_size}|{int(st.st_mtime)}|{SR}|{HOP}"
    return PASTA_CACHE / f"{hashlib.sha1(chave.encode('utf-8')).hexdigest()[:20]}.npz"


def analisar(caminho: Path) -> Musica:
    """BPM, batidas, compassos e energia. Guardado em cache: a mesma música (mesmo arquivo, tamanho e
    data) não é analisada de novo — a interface consulta a cada mudança de duração."""
    arq = _arquivo_cache(caminho)
    if arq.exists():
        try:
            d = np.load(arq)
            return Musica(caminho, float(d["duracao"]), float(d["bpm"]), d["batidas"], d["compassos"],
                          d["energia"], d["t_energia"])
        except (OSError, KeyError, ValueError):
            pass  # cache corrompido: analisa de novo
    m = _analisar(caminho)
    try:
        PASTA_CACHE.mkdir(parents=True, exist_ok=True)
        tmp = arq.with_name(arq.stem + ".tmp.npz")
        np.savez_compressed(tmp, duracao=m.duracao, bpm=m.bpm, batidas=m.batidas, compassos=m.compassos,
                            energia=m.energia, t_energia=m.t_energia)
        os.replace(tmp, arq)
    except OSError:
        pass  # sem cache não é erro
    return m


def _analisar(caminho: Path) -> Musica:
    import librosa

    y = carregar_audio(caminho)
    onset = librosa.onset.onset_strength(y=y, sr=SR, hop_length=HOP)
    tempo, quadros = librosa.beat.beat_track(onset_envelope=onset, sr=SR, hop_length=HOP, trim=False)
    bpm = float(np.atleast_1d(tempo)[0])
    batidas = librosa.frames_to_time(quadros, sr=SR, hop_length=HOP)
    if len(batidas) < 8 or bpm <= 0:
        raise midia.ErroMidia(f"não encontrei batida regular em {caminho.name}")

    # compasso 4/4: escolhe a fase (0-3) cujas batidas têm mais ataque (graves/bateria no tempo 1)
    forca = onset[np.clip(quadros, 0, len(onset) - 1)]
    fase = int(np.argmax([forca[f::4].mean() for f in range(4)]))
    compassos = batidas[fase::4]

    rms = librosa.feature.rms(y=y, hop_length=HOP)[0]
    rms = rms / (rms.max() + 1e-9)
    t_rms = librosa.frames_to_time(np.arange(len(rms)), sr=SR, hop_length=HOP)
    return Musica(caminho, len(y) / SR, bpm, batidas, compassos, rms, t_rms)


def escolher_trecho(m: Musica, alvo: float, minimo: float = 15.0, maximo: float = 30.0,
                    inicio: float | None = None) -> tuple[float, float]:
    """Trecho [início, fim] alinhado a compassos, com duração perto do alvo e a maior energia média
    (normalmente o refrão). Com `inicio`, só ajusta o fim."""
    c = m.compassos
    melhor, melhor_nota = None, -1.0
    candidatos = range(len(c)) if inicio is None else [int(np.argmin(np.abs(c - inicio)))]
    for i in candidatos:
        a = c[i]
        fins = [b for b in c[i + 1:] if minimo - 0.01 <= b - a <= maximo + 0.01]
        if not fins:
            continue
        b = min(fins, key=lambda x: abs((x - a) - alvo))
        sel = (m.t_energia >= a) & (m.t_energia < b)
        energia = float(m.energia[sel].mean()) if sel.any() else 0.0
        # penaliza começar colado no início da faixa (intro costuma ser fraca para gancho) e trechos
        # bem mais curtos/longos que o pedido (senão um fim de música forte "encolhe" o vídeo)
        nota = energia - (0.15 if a < 2.0 else 0.0) - abs((b - a) - alvo) / max(alvo, 1.0)
        if nota > melhor_nota:
            melhor, melhor_nota = (float(a), float(b)), nota
    if melhor is None:
        raise midia.ErroMidia(f"a música ({m.duracao:.0f}s) não comporta um trecho de {minimo:g}-{maximo:g}s")
    return melhor


# penalidade por número de batidas num plano: grupos de 2/4/8 soam "no tempo", 7 ou 5 soam soltos
PENALIDADE_BATIDAS = {1: 0.4, 2: 0.0, 3: 0.5, 4: 0.0, 6: 0.4, 8: 0.0, 12: 0.6, 16: 0.2}


def grade_variavel(m: Musica, inicio: float, fim: float, dur_min: float, dur_max: float,
                   limites: list[float] | None = None, rng: np.random.Generator | None = None,
                   variacao: float = 0.0) -> list[float]:
    """Instantes de corte (s, na música) de `inicio` a `fim`, sempre na batida, com planos entre
    `dur_min` e `dur_max` s. Música mais forte -> planos mais curtos; mais calma -> mais longos.
    `limites[i]` = duração máxima do plano i (material disponível na cena), quando conhecida.
    `variacao` > 0 sorteia (com `rng`) entre escolhas quase tão boas, para gerar outra versão."""
    if dur_max < dur_min:
        dur_min, dur_max = dur_max, dur_min
    per = m.periodo
    b = m.batidas[(m.batidas > inicio + 0.05) & (m.batidas < fim - 0.05)]
    pontos = np.concatenate([[inicio], b, [fim]])
    N = len(pontos) - 1
    compassos = m.compassos

    def no_compasso(t: float) -> bool:
        return len(compassos) > 0 and float(np.min(np.abs(compassos - t))) < 0.05

    trecho = (m.t_energia >= inicio) & (m.t_energia < fim)
    e_lo, e_hi = (np.percentile(m.energia[trecho], [10, 90]) if trecho.any() else (0.0, 1.0))
    janela = (dur_min + dur_max) / 2

    def alvo(t: float) -> float:
        sel = (m.t_energia >= t) & (m.t_energia < t + janela)
        e = float(m.energia[sel].mean()) if sel.any() else (e_lo + e_hi) / 2
        forca = np.clip((e - e_lo) / max(e_hi - e_lo, 1e-6), 0, 1)
        return dur_max - forca * (dur_max - dur_min)

    cortes = [float(inicio)]
    j = i = 0
    while j < N:
        lim = limites[i] if limites is not None and i < len(limites) else float("inf")
        t_alvo = alvo(pontos[j])

        def opcoes(regra_sobra: bool) -> list[tuple[tuple, int]]:
            saida = []
            for n in range(1, 17):
                if j + n > N:
                    break
                d = pontos[j + n] - pontos[j]
                sobra = pontos[N] - pontos[j + n]
                if regra_sobra and 0 < sobra < 0.95 * dur_min:  # o que sobra também tem que caber num plano
                    continue
                fora = max(0.0, dur_min - d, d - dur_max) / per
                nota = (0.7 * abs(d - t_alvo) / per + PENALIDADE_BATIDAS.get(n, 1.5)
                        - (0.5 if no_compasso(pontos[j + n]) else 0.0))
                if rng is not None and variacao > 0:
                    nota += rng.normal(0, 0.6 * variacao)
                # prioridades: não passar do material da cena > ficar dentro do range > nota (com sorteio);
                # fora do range (ou range de um valor só) vale a duração mais próxima dele
                if d > lim:
                    chave = (2, d - lim)
                elif fora > 0:
                    chave = (1, fora)
                else:
                    chave = (0, nota)
                saida.append((chave, n))
            return saida

        candidatos = opcoes(True) or opcoes(False)
        n = min(candidatos)[1] if candidatos else N - j
        j += n
        i += 1
        cortes.append(float(pontos[j]))
    cortes[-1] = float(fim)
    return cortes
