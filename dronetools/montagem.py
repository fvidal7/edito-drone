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
import re
import shutil
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import cv2
import numpy as np

from . import cor, midia, ritmo, vertical
from .cor_preview import carregar_triagem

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
    plano: float             # duração alvo de cada plano (s)
    so_horizontais: bool


FORMATOS = {
    "reels": Formato("reels", 1080, 1920, "reels", 15, 30, 2.0, False),
    "youtube": Formato("youtube", 3840, 2160, "youtube4k", 20, 600, 4.0, True),
    "youtube1080": Formato("youtube1080", 1920, 1080, "youtube1080", 20, 600, 4.0, True),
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


def escolher(cenas: list[dict], duracoes: list[float], dir_triagem: Path, rampa: float, lento: float,
             similaridade_max: float = 0.92) -> list[tuple[dict, float, float]]:
    """(cena, início no arquivo, pico da rampa) para cada plano. Prioriza nota, evita repetir arquivo
    e cenas parecidas; gancho (melhor nota) primeiro, o resto em ordem cronológica do voo."""
    k = len(duracoes)
    dmax = max(duracoes)
    cand = sorted((c for c in cenas if c["duracao"] >= dmax + 0.1), key=lambda c: -c["nota"])
    if not cand:
        raise midia.ErroMidia(f"nenhuma cena selecionada tem {dmax + 0.1:.1f}s ou mais")
    hists = {c["id"]: _hist(dir_triagem / c["miniatura"]) if c.get("miniatura") else None for c in cand}

    def parecida(c, escolhidas):
        h = hists[c["id"]]
        return h is not None and any(
            hists[e["id"]] is not None and cv2.compareHist(h, hists[e["id"]], cv2.HISTCMP_CORREL) > similaridade_max
            for e in escolhidas)

    escolhidas: list[dict] = []
    for c in cand:  # 1ª passada: arquivos diferentes e visual diferente
        if len(escolhidas) == k:
            break
        if all(e["arquivo"] != c["arquivo"] for e in escolhidas) and not parecida(c, escolhidas):
            escolhidas.append(c)
    for c in cand:  # 2ª: aceita parecidas de arquivos diferentes
        if len(escolhidas) == k:
            break
        if c not in escolhidas and all(e["arquivo"] != c["arquivo"] for e in escolhidas):
            escolhidas.append(c)
    longas = sorted(cand, key=lambda c: -c["duracao"])
    i = 0
    while len(escolhidas) < k:  # 3ª: reaproveita as cenas mais longas em outro trecho
        escolhidas.append(longas[i % len(longas)])
        i += 1

    j_gancho = max(range(len(escolhidas)), key=lambda j: escolhidas[j]["nota"])
    resto = sorted((c for j, c in enumerate(escolhidas) if j != j_gancho), key=lambda c: (c["arquivo"], c["inicio"]))
    ordem = [escolhidas[j_gancho]] + resto

    usados: dict[str, list[float]] = {}
    saida = []
    for c, d in zip(ordem, duracoes):
        pico = 1.0
        if rampa > 1 and c["metricas"]["velocidade_pct_s"] < lento and c["duracao"] >= d * _fator_rampa(rampa) + 0.1:
            pico = rampa
        L = d * _fator_rampa(pico)
        opcoes = np.linspace(c["inicio"], max(c["inicio"], c["fim"] - L), 9)
        ja = usados.setdefault(c["id"], [])
        ini = float(max(opcoes, key=lambda s: min(abs(s - u) for u in ja))) if ja else float(opcoes[4])
        ja.append(ini)
        saida.append((c, round(ini, 3), pico))
    return saida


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
    vf += "," + (cor.cadeia_cor(trat, 1.0, inter) if trat else f"format={inter}")
    for e in extras:
        vf += "," + e
    vf += f",format={pix}"
    cmd = ["ffmpeg", "-v", "error", "-y", "-nostdin", *pre, "-ss", f"{p.inicio_fonte:.3f}",
           "-t", f"{p.dur_fonte + 0.4:.3f}", "-i", str(info.caminho), "-vf", vf, "-frames:v", str(p.quadros),
           "-an", *args, "-video_track_timescale", "30000", str(destino)]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0:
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
           "-movflags", "+faststart", str(destino)]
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
             trat: cor.Tratamento | None, rampa: float = 1.0, lento: float = 1.0, alvo_plano: float | None = None,
             modo: str = "fixo", titulo: str | None = None, subtitulo: str | None = None,
             fade_final: float = 0.6) -> Path:
    fmt = FORMATOS[formato]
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
    n_bat = ritmo.batidas_por_corte(m, alvo_plano or fmt.plano)
    cortes = ritmo.grade_de_cortes(m, m_ini, m_fim, n_bat)
    dur = m_fim - m_ini
    print(f"  {m.bpm:.1f} BPM · trecho {m_ini:.2f}–{m_fim:.2f}s ({dur:.1f}s) · corte a cada {n_bat} batidas "
          f"(~{n_bat * m.periodo:.2f}s) · {len(cortes) - 1} planos")

    pos = [round((c - m_ini) * FPS) for c in cortes]  # arredonda posições, não durações: sem desvio
    quadros = [b - a for a, b in zip(pos[:-1], pos[1:])]
    duracoes = [q / FPS for q in quadros]

    dir_triagem = pasta / midia.PASTA_SAIDA / "triagem"
    escolha = escolher(cenas, duracoes, dir_triagem, rampa, lento)

    arq_planos = pasta / midia.PASTA_SAIDA / "vertical" / "enquadramento.json"
    existentes = {vertical._chave(p): p for p in vertical.carregar_planos(arq_planos).values()}
    planos, enquadramentos = [], []
    for k, ((c, ini, pico), q, d, mc, ps) in enumerate(zip(escolha, quadros, duracoes, cortes, pos), 1):
        pv = None
        if fmt.altura > fmt.largura:
            pv = existentes.get(vertical._chave(c)) or vertical.planejar(
                c, midia.probe(pasta / c["arquivo"]), dir_triagem / "cache", modo)
        enquadramentos.append(pv)
        planos.append(Plano(
            n=k, cena=c["id"], arquivo=c["arquivo"], orientacao=c["orientacao"], nota=c["nota"],
            inicio_fonte=ini, dur_fonte=round(d * _fator_rampa(pico), 3), dur_saida=round(d, 3), quadros=q,
            inicio_saida=round(ps / FPS, 3), musica_inicio=round(mc, 3),
            velocidade="1x" if pico <= 1 else f"rampa 1x→{pico:g}x→1x", rampa=pico))

    slug = cor._slug(musica.stem)[:40] or "musica"
    dir_trab = pasta / midia.PASTA_SAIDA / fmt.nome / slug
    dir_clipes = dir_trab / "clipes"
    dir_final = pasta / midia.PASTA_SAIDA / "final"
    if dir_trab.exists():
        shutil.rmtree(dir_trab)
    dir_clipes.mkdir(parents=True)
    dir_final.mkdir(parents=True, exist_ok=True)

    cfg = midia.ENTREGA[fmt.perfil]
    estimado = dur * cfg["maximo"] * 1e6 / 8 * 2.2  # planos + final
    livre = midia.espaco_livre(dir_trab)
    if estimado > livre - 1.0e9:
        raise midia.ErroMidia(f"espaço insuficiente: ~{estimado / 1e9:.1f} GB necessários, {livre / 1e9:.1f} GB livres")

    tit = Titulo(None, None)
    if titulo:
        (dir_trab / "titulo.txt").write_text(titulo, encoding="utf-8")
        tit.texto = dir_trab / "titulo.txt"
        if subtitulo:
            (dir_trab / "subtitulo.txt").write_text(subtitulo, encoding="utf-8")
            tit.subtitulo = dir_trab / "subtitulo.txt"

    enc_args = midia.args_entrega(fmt.perfil)
    print(f"renderizando {len(planos)} planos {fmt.largura}x{fmt.altura} com {enc_args[0]}"
          + (f", cor: {trat.rotulo()}" if trat else "") + (f", título: {titulo!r}" if titulo else ""))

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
    nome = f"{cor._slug(pasta.name)}_{slug}_{fmt.nome}"
    video = dir_final / f"{nome}.mp4"
    juntar(dir_trab, finais, audio, dur, video)
    for f in dir_trab.glob("final_*.mp4"):
        f.unlink()

    t_capa = (tit.inicio + tit.fim) / 2 if titulo else planos[0].dur_saida / 2
    capa(video, t_capa, dir_final / f"{nome}_capa.jpg", 1080 if fmt.altura > fmt.largura else 1280)
    storyboard(planos, video, fmt, dir_trab / "storyboard.jpg",
               f"{pasta.name} · {musica.stem} · {m.bpm:.0f} BPM · {dur:.1f}s · {fmt.nome}")
    (dir_trab / "montagem.json").write_text(json.dumps({
        "versao": 1, "formato": fmt.nome, "pasta": str(pasta), "musica": str(musica), "bpm": round(m.bpm, 2),
        "musica_inicio": round(m_ini, 3), "musica_fim": round(m_fim, 3), "duracao": round(dur, 3),
        "batidas_por_corte": n_bat, "fps": f"{FPS_NUM}/{FPS_DEN}", "cor": trat.rotulo() if trat else None,
        "titulo": titulo, "subtitulo": subtitulo, "audio": info_audio, "encoder": enc_args[0],
        "final": str(video),
        "dica_capcut": (f"clipes/ sem título, em ordem; comece a música em "
                        f"{int(m_ini // 60)}:{m_ini % 60:05.2f} para os cortes caírem na batida"),
        "planos": [asdict(p) for p in planos],
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    tam = video.stat().st_size / 1e6
    print(f"\nFINAL: {video}  ({tam:.0f} MB, {dur:.1f}s, {time.time() - t0:.0f}s)")
    print(f"capa:  {dir_final / f'{nome}_capa.jpg'}")
    print(f"planos limpos p/ CapCut: {dir_clipes}")
    return video
