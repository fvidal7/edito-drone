"""Etapa 4a — análise da música: BPM, batidas, compassos, estrutura (seções e frases), acentos e o trecho
para o vídeo.

Estrutura (análise v2):
  - compasso verificado: 3 ou 4 tempos e a fase do tempo 1 pelos ataques (bateria) e pelas trocas de acorde
    (o acorde costuma mudar no tempo 1); músicas acima de 160 BPM são lidas no meio-tempo (o pulso que se
    sente), senão compassos e frases ficam curtos demais;
  - seções (intro, verso, refrão, ponte…) pela novidade na matriz de semelhança entre compassos (timbre e
    harmonia) somada aos saltos de volume, alinhadas à grade de frases de 4 compassos; seções parecidas
    recebem a mesma letra (A, B…) e um nível de energia (calma, média, forte);
  - frases: blocos de 4 compassos a partir do início de cada seção;
  - acentos: ataques bem acima do entorno (viradas, pancadas) e as entradas de seção com salto de volume
    (o "drop").

O trecho do vídeo começa no início de uma seção (de preferência com salto de energia: o gancho cai no
drop) e termina no fim de uma frase — fade só quando não há um final natural.
"""
from __future__ import annotations

import hashlib
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import midia

SR = 22050
HOP = 512
FRASE = 4                # compassos por frase
FPS_FORMA = 20           # pontos por segundo da forma de onda guardada (interface)


def _vazio() -> np.ndarray:
    return np.zeros(0)


@dataclass
class Musica:
    caminho: Path
    duracao: float
    bpm: float
    batidas: np.ndarray      # s
    compassos: np.ndarray    # s: tempo 1 de cada compasso
    energia: np.ndarray      # RMS normalizado por quadro de análise
    t_energia: np.ndarray    # s
    # estrutura (análise v2); vazios numa análise sem estrutura: as funções abaixo caem num padrão
    secoes: np.ndarray = field(default_factory=lambda: np.zeros((0, 2)))  # [início, fim] s
    sec_grupo: np.ndarray = field(default_factory=_vazio)    # seções parecidas têm o mesmo número
    sec_energia: np.ndarray = field(default_factory=_vazio)  # 0-1 (1 = a seção mais forte)
    sec_salto: np.ndarray = field(default_factory=_vazio)    # dB a mais que o fim da seção anterior
    frases: np.ndarray = field(default_factory=_vazio)       # s: inícios de frase (inclui os de seção)
    acentos: np.ndarray = field(default_factory=_vazio)      # s: ataques fortes e entradas de seção
    forca_acentos: np.ndarray = field(default_factory=_vazio)  # 0-1
    ataques: np.ndarray = field(default_factory=_vazio)      # s: todos os ataques (densidade = agito)
    forma: np.ndarray = field(default_factory=_vazio)        # pico 0-1 a cada 1/FPS_FORMA s (interface)
    metro: int = 4           # tempos por compasso
    fim_som: float = 0.0     # s: onde o som acaba de fato (0 = desconhecido)

    @property
    def periodo(self) -> float:
        return 60.0 / self.bpm

    @property
    def tem_estrutura(self) -> bool:
        return len(self.secoes) > 0


def carregar_audio(caminho: Path, sr: int = SR) -> np.ndarray:
    """Decodifica qualquer áudio (mp3, m4a, wav...) para mono float32 via ffmpeg."""
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-i", str(caminho), "-vn", "-ac", "1", "-ar", str(sr),
           "-f", "f32le", "-"]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0 or not r.stdout:
        raise midia.ErroMidia(f"não consegui ler o áudio {caminho.name}: {r.stderr.decode(errors='replace')[-300:]}")
    return np.frombuffer(r.stdout, np.float32).copy()


VERSAO_ANALISE = 2  # 2: compasso verificado, meio-tempo, seções, frases, acentos, ataques, forma de onda
# cache da análise (a música fica onde está; o cache vai para a pasta do projeto, fora do git)
PASTA_CACHE = Path(__file__).resolve().parent.parent / "cache" / "musica"
_CAMPOS_CACHE = ("duracao", "bpm", "batidas", "compassos", "energia", "t_energia", "secoes", "sec_grupo",
                 "sec_energia", "sec_salto", "frases", "acentos", "forca_acentos", "ataques", "forma", "metro",
                 "fim_som")


def _arquivo_cache(caminho: Path) -> Path:
    st = caminho.stat()
    chave = f"{VERSAO_ANALISE}|{caminho.resolve()}|{st.st_size}|{int(st.st_mtime)}|{SR}|{HOP}"
    return PASTA_CACHE / f"{hashlib.sha1(chave.encode('utf-8')).hexdigest()[:20]}.npz"


def analisar(caminho: Path) -> Musica:
    """BPM, batidas, compassos, energia e estrutura. Guardado em cache: a mesma música (mesmo arquivo,
    tamanho e data) não é analisada de novo — a interface consulta a cada mudança de duração."""
    arq = _arquivo_cache(caminho)
    if arq.exists():
        try:
            d = np.load(arq)
            v = {k: d[k] for k in _CAMPOS_CACHE}
            return Musica(caminho, float(v.pop("duracao")), float(v.pop("bpm")), v.pop("batidas"),
                          v.pop("compassos"), v.pop("energia"), v.pop("t_energia"), metro=int(v.pop("metro")),
                          fim_som=float(v.pop("fim_som")), **v)
        except (OSError, KeyError, ValueError):
            pass  # cache corrompido ou de outra versão: analisa de novo
    m = _analisar(caminho)
    try:
        PASTA_CACHE.mkdir(parents=True, exist_ok=True)
        tmp = arq.with_name(arq.stem + ".tmp.npz")
        np.savez_compressed(tmp, **{k: getattr(m, k) for k in _CAMPOS_CACHE})
        os.replace(tmp, arq)
    except OSError:
        pass  # sem cache não é erro
    return m


# --------------------------------------------------------------------------- análise

def _z(x) -> np.ndarray:
    x = np.asarray(x, np.float64)
    return (x - x.mean()) / (x.std() + 1e-9) if len(x) else x


def _metro(forca: np.ndarray, troca: np.ndarray) -> tuple[int, int]:
    """(tempos por compasso, fase do tempo 1) pelos ataques e trocas de acorde em cada batida. 3/4 só
    quando ganha com folga: na dúvida, 4/4 (quase toda música pop)."""
    s = _z(forca) + _z(troca)
    if len(s) < 12:
        return 4, 0
    notas = {(n, f): float(s[f::n].mean()) for n in (3, 4) for f in range(n)}
    n4 = max((f for f in range(4)), key=lambda f: notas[(4, f)])
    n3 = max((f for f in range(3)), key=lambda f: notas[(3, f)])
    if notas[(3, n3)] > notas[(4, n4)] + 0.35:
        return 3, n3
    return 4, n4


def _novidade(F: np.ndarray, L: int = 4) -> np.ndarray:
    """Novidade de Foote (núcleo xadrez de 2L compassos) na matriz de semelhança dos compassos `F`
    (colunas). Valor i = mudança entre o compasso i-1 e o i, 0-1."""
    n = F.shape[1]
    if n < 2:
        return np.zeros(n)
    Fz = (F - F.mean(axis=1, keepdims=True)) / (F.std(axis=1, keepdims=True) + 1e-9)
    Fn = Fz / (np.linalg.norm(Fz, axis=0, keepdims=True) + 1e-9)
    S = Fn.T @ Fn
    k = np.ones((2 * L, 2 * L))
    k[:L, L:] = k[L:, :L] = -1
    jan = np.hanning(2 * L + 2)[1:-1]
    k *= np.outer(jan, jan)
    Sp = np.pad(S, L, mode="edge")
    nov = np.array([float(np.sum(Sp[i:i + 2 * L, i:i + 2 * L] * k)) for i in range(n)])
    nov = np.maximum(nov, 0)
    return nov / (nov.max() + 1e-9)


def _limites_secao(tot: np.ndarray, minimo: int = 4) -> list[int]:
    """Compassos onde começa uma seção: picos da novidade, alinhados à grade de frases (4 compassos) quando
    o vizinho da grade é quase tão forte, com pelo menos `minimo` compassos entre eles."""
    n = len(tot)
    if n < 2 * minimo:
        return [0]
    # grade de frases: a fase (0-3) que concentra mais novidade
    o = int(np.argmax([tot[f::FRASE].sum() for f in range(FRASE)]))
    picos = [i for i in range(1, n - 1) if tot[i] >= tot[max(0, i - 3):i + 4].max() and tot[i] > 0.25]
    ajust = []
    for i in picos:
        grade = [j for j in (i - 1, i, i + 1) if 0 < j < n and (j - o) % FRASE == 0]
        if grade and grade[0] != i and tot[grade[0]] >= 0.6 * tot[i]:
            i = grade[0]
        ajust.append(i)
    sel: list[int] = []
    for i in sorted(set(ajust), key=lambda i: -tot[i]):
        if all(abs(i - j) >= minimo for j in sel) and minimo <= i <= n - 2:
            sel.append(i)
    return [0] + sorted(sel)


def _grupos(F: np.ndarray, lim: list[int], n: int, limiar: float = 0.55) -> list[int]:
    """Seções parecidas (timbre e harmonia médios) recebem o mesmo número: o refrão volta como o mesmo grupo."""
    Fz = (F - F.mean(axis=1, keepdims=True)) / (F.std(axis=1, keepdims=True) + 1e-9)
    medias = []
    for a, b in zip(lim, lim[1:] + [n]):
        v = Fz[:, a:b].mean(axis=1)
        medias.append(v / (np.linalg.norm(v) + 1e-9))
    grupos: list[int] = []
    reps: list[np.ndarray] = []
    for v in medias:
        sim = [float(v @ r) for r in reps]
        if sim and max(sim) >= limiar:
            grupos.append(int(np.argmax(sim)))
        else:
            reps.append(v)
            grupos.append(len(reps) - 1)
    return grupos


def _acentos(forca: np.ndarray, batidas: np.ndarray, ib: np.ndarray, metro: int) -> tuple[np.ndarray, np.ndarray]:
    """Batidas com ataque bem acima das vizinhas (±2 compassos): viradas, pancadas, entradas — no máximo
    uma por compasso (a mais forte). Força 0-1. Numa música em que toda batida é forte, sobra pouca coisa."""
    from scipy.ndimage import median_filter

    if len(forca) < 16:
        return _vazio(), _vazio()
    ref = median_filter(forca, size=4 * metro + 1, mode="nearest") + 1e-9
    contraste = forca / ref
    t, f = [], []
    for a, b in zip(ib, list(ib[1:]) + [len(forca)]):
        if b <= a:
            continue
        k = a + int(np.argmax(contraste[a:b]))
        if contraste[k] >= 1.8 and batidas[k] >= 1.0:
            t.append(float(batidas[k]))
            f.append(float(np.clip((contraste[k] - 1.8) / 2.0, 0, 1) * 0.7 + 0.3))
    return np.array(t), np.array(f)


def _analisar(caminho: Path) -> Musica:
    import librosa

    y = carregar_audio(caminho)
    onset = librosa.onset.onset_strength(y=y, sr=SR, hop_length=HOP)
    tempo, quadros = librosa.beat.beat_track(onset_envelope=onset, sr=SR, hop_length=HOP, trim=False)
    bpm = float(np.atleast_1d(tempo)[0])
    quadros = np.asarray(quadros)
    if len(quadros) < 8 or bpm <= 0:
        raise midia.ErroMidia(f"não encontrei batida regular em {caminho.name}")
    forca = onset[np.clip(quadros, 0, len(onset) - 1)]
    if bpm > 160:  # meio-tempo: o pulso que se sente; fica a metade das batidas com mais ataque
        f = int(np.argmax([forca[0::2].mean(), forca[1::2].mean()]))
        quadros, forca, bpm = quadros[f::2], forca[f::2], bpm / 2
    batidas = librosa.frames_to_time(quadros, sr=SR, hop_length=HOP)
    nb = len(batidas)

    S = np.abs(librosa.stft(y, n_fft=2048, hop_length=HOP))
    chroma = librosa.feature.chroma_stft(S=S ** 2, sr=SR)
    mfcc = librosa.feature.mfcc(S=librosa.power_to_db(librosa.feature.melspectrogram(S=S ** 2, sr=SR)), n_mfcc=13)
    rms = librosa.feature.rms(S=S)[0]
    # por batida (coluna k+1 = trecho que começa na batida k)
    Cb = librosa.util.sync(chroma, quadros, aggregate=np.median)[:, 1:nb + 1]
    Mb = librosa.util.sync(mfcc, quadros, aggregate=np.mean)[1:, 1:nb + 1]  # sem o c0 (volume)
    Rb = librosa.util.sync(rms[None], quadros, aggregate=np.mean)[0, 1:nb + 1]
    Cn = Cb / (np.linalg.norm(Cb, axis=0, keepdims=True) + 1e-9)
    troca = np.r_[0.0, 1 - np.sum(Cn[:, 1:] * Cn[:, :-1], axis=0)]

    metro, fase = _metro(forca, troca)
    ib = np.arange(fase, nb, metro)            # batida onde começa cada compasso
    compassos = batidas[ib]
    rms_n = rms / (rms.max() + 1e-9)
    t_rms = librosa.frames_to_time(np.arange(len(rms)), sr=SR, hop_length=HOP)
    m = Musica(caminho, len(y) / SR, bpm, batidas, compassos, rms_n, t_rms, metro=metro)

    # compassos inteiros: timbre + harmonia médios e volume
    inteiros = ib[ib + metro <= nb]
    if len(inteiros) >= 8:
        F = np.vstack([Cb, Mb / 10.0])
        Fbar = np.array([F[:, a:a + metro].mean(axis=1) for a in inteiros]).T
        Rbar = np.array([Rb[a:a + metro].mean() for a in inteiros])
        db = 20 * np.log10(Rbar / (Rbar.max() + 1e-9) + 1e-6)
        salto = np.r_[0.0, np.diff(db)]
        tot = _novidade(Fbar) + 0.5 * np.clip(np.abs(salto) / 6, 0, 1)
        lim = _limites_secao(tot)
        nbar = len(inteiros)
        t_bar = np.r_[batidas[inteiros], batidas[min(inteiros[-1] + metro, nb - 1)]]
        grupos = _grupos(Fbar, lim, nbar)
        secoes, energ, saltos, frases = [], [], [], []
        for k, (a, b) in enumerate(zip(lim, lim[1:] + [nbar])):
            secoes.append((float(t_bar[a]), float(t_bar[b])))
            energ.append(float(Rbar[a:b].mean()))
            antes = db[max(0, a - 2):a]
            saltos.append(float(db[a:min(b, a + 2)].mean() - antes.mean()) if len(antes) else 0.0)
            frases.extend(float(t_bar[j]) for j in range(a, b, FRASE))
        e = np.array(energ)
        m.secoes = np.array(secoes)
        m.sec_grupo = np.array(grupos, np.int16)
        m.sec_energia = e / (e.max() + 1e-9)
        m.sec_salto = np.array(saltos)
        m.frases = np.array(frases)

    # acentos: ataques fortes + entradas de seção com salto de volume (drop)
    ta, fa = _acentos(forca, batidas, ib, metro)
    for (a, _), s in zip(m.secoes, m.sec_salto):
        if s >= 3.0:
            ta, fa = np.r_[ta, a], np.r_[fa, min(1.0, 0.5 + s / 12)]
    if len(ta):
        o = np.argsort(ta)
        ta, fa = ta[o], fa[o]
        manter = np.r_[True, np.diff(ta) > 0.05]
        # mesma batida vinda dos dois lados: fica a maior força
        for i in np.flatnonzero(~manter):
            fa[i - 1] = max(fa[i - 1], fa[i])
        m.acentos, m.forca_acentos = ta[manter], fa[manter]
    m.ataques = librosa.onset.onset_detect(onset_envelope=onset, sr=SR, hop_length=HOP, units="time")

    passo = SR // FPS_FORMA
    n = len(y) // passo
    pico = np.abs(y[:n * passo]).reshape(n, passo).max(axis=1) if n else _vazio()
    m.forma = (pico / (pico.max() + 1e-9)).astype(np.float32) if n else _vazio()
    alto = np.flatnonzero(20 * np.log10(rms_n + 1e-9) > -30)
    m.fim_som = float(t_rms[alto[-1]]) if len(alto) else m.duracao
    return m


# --------------------------------------------------------------------------- estrutura (com padrão)

LETRAS = "ABCDEFGHIJ"


def secoes_de(m: Musica) -> list[dict]:
    """Seções com rótulo para a interface e o resumo: letra (as parecidas repetem), nível de energia."""
    if not m.tem_estrutura:
        a = float(m.compassos[0]) if len(m.compassos) else 0.0
        return [{"inicio": a, "fim": float(m.duracao), "rotulo": "A", "nivel": "média", "energia": 0.5,
                 "salto": 0.0}]
    out = []
    for k, ((a, b), g, e, s) in enumerate(zip(m.secoes, m.sec_grupo, m.sec_energia, m.sec_salto)):
        db = 20 * np.log10(max(float(e), 1e-6))
        nivel = "forte" if db >= -2.0 else "média" if db >= -5.0 else "calma"
        rot = LETRAS[int(g) % len(LETRAS)]
        if k == 0 and nivel != "forte" and a < 20:
            rot = "intro"
        out.append({"inicio": round(float(a), 3), "fim": round(float(b), 3), "rotulo": rot, "nivel": nivel,
                    "energia": round(float(e), 2), "salto": round(float(s), 1)})
    return out


def limites_frase(m: Musica) -> np.ndarray:
    """Onde uma frase começa ou termina (s): inícios de frase e de seção e o fim da última seção. Sem
    estrutura, a cada 4 compassos."""
    if m.tem_estrutura:
        return np.unique(np.r_[m.frases, m.secoes[:, 0], m.secoes[-1, 1]])
    return np.asarray(m.compassos[::FRASE], np.float64)


def _perto(x: np.ndarray, t: float, tol: float = 0.06) -> bool:
    return len(x) > 0 and float(np.min(np.abs(x - t))) < tol


def acento_em(m: Musica, t: float, tol: float = 0.06) -> float:
    """Força (0-1) do acento na batida `t`; 0 se não há."""
    if not len(m.acentos):
        return 0.0
    k = int(np.argmin(np.abs(m.acentos - t)))
    return float(m.forca_acentos[k]) if abs(m.acentos[k] - t) < tol else 0.0


def drop_em(m: Musica, a: float, b: float) -> float | None:
    """Instante do maior salto de energia (entrada de seção ≥ 3 dB) dentro de (a, b), se houver."""
    if not m.tem_estrutura:
        return None
    cand = [(s, t) for (t, _), s in zip(m.secoes, m.sec_salto) if a + 0.05 < t < b - 0.05 and s >= 3.0]
    return float(max(cand)[1]) if cand else None


# --------------------------------------------------------------------------- trecho do vídeo

@dataclass
class Trecho:
    inicio: float
    fim: float
    final: str = "compasso"   # musica (o som acaba ali), secao, frase ou compasso (sem final natural)
    secao_inicio: bool = False
    drop: bool = False        # começa numa entrada de seção com salto de energia
    frase_inicio: bool = False

    def descrever(self) -> str:
        ini = "começa no drop" if self.drop else "começa no início de uma seção" if self.secao_inicio \
            else "começa no início de uma frase" if self.frase_inicio else "começa num compasso"
        fim = {"musica": "termina com a música", "secao": "termina no fim de uma seção",
               "frase": "termina no fim de uma frase", "compasso": "termina num compasso (com fade)"}[self.final]
        return f"{ini}, {fim}"


def _energia_media(m: Musica, a: float, b: float) -> float:
    sel = (m.t_energia >= a) & (m.t_energia < b)
    return float(m.energia[sel].mean()) if sel.any() else 0.0


def escolher_trecho(m: Musica, alvo: float, minimo: float = 15.0, maximo: float = 30.0,
                    inicio: float | None = None) -> tuple[float, float]:
    t = trecho(m, alvo, minimo, maximo, inicio)
    return t.inicio, t.fim


def trecho(m: Musica, alvo: float, minimo: float = 15.0, maximo: float = 30.0,
           inicio: float | None = None) -> Trecho:
    """Trecho [início, fim] para o vídeo: começa no início de uma seção (o drop vale mais) ou de uma frase
    e termina no fim de uma frase, com duração perto do alvo e a maior energia (normalmente o refrão).
    Com `inicio` (escolhido à mão), só o fim é escolhido, contando frases a partir dele. Sem nenhuma frase
    que caiba em [mínimo, máximo], cai para o compasso (e aí o fim tem fade)."""
    limites = limites_frase(m)
    sec_ini = m.secoes[:, 0] if m.tem_estrutura else np.zeros(0)
    sec_fim = m.secoes[:, 1] if m.tem_estrutura else np.zeros(0)
    fim_musica = m.fim_som or m.duracao
    c = np.asarray(m.compassos, np.float64)
    if inicio is not None:
        a0 = float(c[int(np.argmin(np.abs(c - inicio)))]) if len(c) else float(inicio)
        inicios = [a0]
    else:
        inicios = [float(x) for x in limites]

    def candidatos_fim(a: float, por_frase: bool) -> list[float]:
        if por_frase:
            fins = [float(b) for b in limites if b > a]
            if inicio is not None:  # frases contadas a partir do início escolhido à mão
                ka = int(np.argmin(np.abs(c - a)))
                fins += [float(c[k]) for k in range(ka + FRASE, len(c), FRASE)]
        else:
            fins = [float(b) for b in c if b > a]
        if fim_musica - a > 0:
            fins.append(min(float(m.duracao), fim_musica + 0.3))
        return [b for b in sorted(set(fins)) if minimo - 0.01 <= b - a <= maximo + 0.01]

    melhor: Trecho | None = None
    melhor_nota = -1e9
    for por_frase in (True, False):
        for a in inicios:
            fins = candidatos_fim(a, por_frase)
            if not fins:
                continue
            e_sec = _perto(sec_ini, a)
            salto = 0.0
            if e_sec:
                salto = float(m.sec_salto[int(np.argmin(np.abs(sec_ini - a)))])
            for b in fins:
                if b - a <= 0:
                    continue
                if b >= fim_musica - 0.5:
                    final = "musica"
                elif _perto(sec_fim, b):
                    final = "secao"
                elif por_frase and (_perto(limites, b) or inicio is not None):
                    final = "frase"
                else:
                    final = "compasso"
                energia = _energia_media(m, a, b)
                nota = (energia
                        - 0.15 * (a < 2.0)                       # intro costuma ser fraca para gancho
                        - abs((b - a) - alvo) / max(alvo, 1.0)   # perto da duração pedida
                        + (0.12 if e_sec else 0.0)
                        + (0.10 * min(salto / 6, 1.0) if salto >= 3 else 0.0)
                        + {"musica": 0.08, "secao": 0.06, "frase": 0.03, "compasso": 0.0}[final])
                if nota > melhor_nota:
                    melhor_nota = nota
                    melhor = Trecho(float(a), float(b), final, e_sec, salto >= 3.0, _perto(limites, a))
        if melhor is not None:
            break
    if melhor is None:
        raise midia.ErroMidia(f"a música ({m.duracao:.0f}s) não comporta um trecho de {minimo:g}-{maximo:g}s")
    return melhor


def final_de(m: Musica, inicio: float, fim: float) -> str:
    """Que tipo de final tem um trecho já escolhido (vale para um plano editado no storyboard)."""
    if fim >= (m.fim_som or m.duracao) - 0.5:
        return "musica"
    if m.tem_estrutura and _perto(m.secoes[:, 1], fim):
        return "secao"
    if _perto(limites_frase(m), fim):
        return "frase"
    # frases contadas a partir de um início escolhido à mão: 4, 8, 12… compassos depois dele
    c = np.asarray(m.compassos, np.float64)
    if len(c):
        ka, kb = int(np.argmin(np.abs(c - inicio))), int(np.argmin(np.abs(c - fim)))
        if abs(c[ka] - inicio) < 0.06 and abs(c[kb] - fim) < 0.06 and kb > ka and (kb - ka) % FRASE == 0:
            return "frase"
    return "compasso"


def trecho_de(m: Musica, inicio: float, fim: float) -> Trecho:
    """Descreve um trecho já definido (por exemplo, depois de mudar batidas no storyboard)."""
    e_sec, salto = False, 0.0
    if m.tem_estrutura:
        k = int(np.argmin(np.abs(m.secoes[:, 0] - inicio)))
        e_sec = abs(float(m.secoes[k, 0]) - inicio) < 0.06
        salto = float(m.sec_salto[k]) if e_sec else 0.0
    return Trecho(float(inicio), float(fim), final_de(m, inicio, fim), e_sec, salto >= 3.0,
                  _perto(limites_frase(m), inicio))


def fade_audio(m: Musica, final: str, dur: float) -> float:
    """Fade de saída do áudio: nenhum quando a música acaba ali; curto (meia batida, até 0,35 s) no fim de
    frase ou seção — só para não estalar; o fade longo (1,2 s) só quando o corte cai no meio da frase."""
    if final == "musica":
        return 0.03
    if final in ("secao", "frase"):
        return float(min(0.35, m.periodo / 2, dur / 5))
    return float(min(1.2, dur / 5))


# --------------------------------------------------------------------------- agito

def densidade_ataques(m: Musica, a: float, b: float) -> float | None:
    """Ataques por segundo no trecho (None sem análise de ataques)."""
    if not len(m.ataques) or b <= a:
        return None
    return float(np.sum((m.ataques >= a) & (m.ataques < b)) / (b - a))


# --------------------------------------------------------------------------- grade de cortes

# penalidade por número de batidas num plano: grupos de 2/4/8 soam "no tempo", 7 ou 5 soam soltos
PENALIDADE_BATIDAS = {1: 0.4, 2: 0.0, 3: 0.5, 4: 0.0, 6: 0.4, 8: 0.0, 12: 0.6, 16: 0.2}
BONUS_ACENTO = 0.8      # corte em cima de um acento forte (vezes a força)
BONUS_FRASE = 0.3       # corte no início de uma frase


def grade_variavel(m: Musica, inicio: float, fim: float, dur_min: float, dur_max: float,
                   limites: list[float] | None = None, rng: np.random.Generator | None = None,
                   variacao: float = 0.0) -> list[float]:
    """Instantes de corte (s, na música) de `inicio` a `fim`, sempre na batida, com planos entre
    `dur_min` e `dur_max` s. Música mais forte -> planos mais curtos; mais calma -> mais longos. Cortes
    preferem o tempo 1, o início das frases e os acentos (viradas, pancadas), e o drop sempre recebe um
    corte (quando sobra lugar para um plano de cada lado).
    `limites[i]` = duração máxima do plano i (material disponível na cena), quando conhecida.
    `variacao` > 0 sorteia (com `rng`) entre escolhas quase tão boas, para gerar outra versão."""
    if dur_max < dur_min:
        dur_min, dur_max = dur_max, dur_min
    drop = drop_em(m, inicio, fim)
    if drop is not None and drop - inicio >= 0.95 * dur_min and fim - drop >= 0.95 * dur_min:
        antes = _grade(m, inicio, drop, dur_min, dur_max, limites, rng, variacao, (inicio, fim))
        resto = limites[len(antes) - 1:] if limites is not None else None
        return antes + _grade(m, drop, fim, dur_min, dur_max, resto, rng, variacao, (inicio, fim))[1:]
    return _grade(m, inicio, fim, dur_min, dur_max, limites, rng, variacao, (inicio, fim))


def _grade(m: Musica, inicio: float, fim: float, dur_min: float, dur_max: float, limites: list[float] | None,
           rng: np.random.Generator | None, variacao: float, faixa: tuple[float, float]) -> list[float]:
    per = m.periodo
    b = m.batidas[(m.batidas > inicio + 0.05) & (m.batidas < fim - 0.05)]
    pontos = np.concatenate([[inicio], b, [fim]])
    N = len(pontos) - 1
    compassos = m.compassos
    frases = limites_frase(m) if m.tem_estrutura else np.zeros(0)
    bonus = np.zeros(N + 1)
    for j, t in enumerate(pontos):
        if _perto(compassos, t, 0.05):
            bonus[j] += 0.5
        if _perto(frases, t, 0.05):
            bonus[j] += BONUS_FRASE
        bonus[j] += BONUS_ACENTO * acento_em(m, t)

    # energia relativa ao trecho todo do vídeo (não só a esta metade)
    trecho_ = (m.t_energia >= faixa[0]) & (m.t_energia < faixa[1])
    e_lo, e_hi = (np.percentile(m.energia[trecho_], [10, 90]) if trecho_.any() else (0.0, 1.0))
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
                nota = 0.7 * abs(d - t_alvo) / per + PENALIDADE_BATIDAS.get(n, 1.5) - bonus[j + n]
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
