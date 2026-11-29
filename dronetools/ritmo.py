"""Etapa 4a — análise da música: BPM, batidas, compassos e o trecho mais forte para o reel."""
from __future__ import annotations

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


def analisar(caminho: Path) -> Musica:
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
        # penaliza começar colado no início da faixa (intro costuma ser fraca para gancho)
        nota = energia - (0.15 if a < 2.0 else 0.0)
        if nota > melhor_nota:
            melhor, melhor_nota = (float(a), float(b)), nota
    if melhor is None:
        raise midia.ErroMidia(f"a música ({m.duracao:.0f}s) não comporta um trecho de {minimo:g}-{maximo:g}s")
    return melhor


def batidas_por_corte(m: Musica, alvo_plano: float = 2.0) -> int:
    """Quantas batidas por plano (1, 2, 4 ou 8) para cada take durar perto de `alvo_plano` segundos."""
    return min((1, 2, 4, 8), key=lambda n: (abs(n * m.periodo - alvo_plano), -n))


def grade_de_cortes(m: Musica, inicio: float, fim: float, n_batidas: int) -> list[float]:
    """Instantes de corte (s, na música) de `inicio` a `fim`, a cada n batidas."""
    b = m.batidas[(m.batidas >= inicio - 0.02) & (m.batidas <= fim + 0.02)]
    k0 = int(np.argmin(np.abs(b - inicio)))
    cortes = [float(t) for t in b[k0::n_batidas]]
    cortes[0] = inicio
    if fim - cortes[-1] < 0.5 * n_batidas * m.periodo:  # último plano curto demais: funde
        cortes = cortes[:-1]
    return cortes + [fim]
