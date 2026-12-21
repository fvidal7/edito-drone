"""Comando `cor`: compara looks/LUT em quadros reais do voo e gera um clipe antes/depois."""
from __future__ import annotations

import statistics
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from . import cor, midia, perfil_cor, projeto
from .contato import BRANCO, CINZA, FUNDO, _fonte, _nome_curto
from .projeto import carregar_triagem  # noqa: F401 — usado por outros módulos daqui


def gamas_normalizacao(cenas: list[dict], forca: float = 0.5) -> dict[str, float]:
    """Gama por cena para aproximar o brilho do voo (mediana das selecionadas)."""
    sel = [c for c in cenas if c["selecionada"]]
    if not sel:
        return {}
    alvo = statistics.median(c["metricas"]["brilho"] for c in sel)
    return {c["id"]: cor.ajuste_exposicao(c["metricas"]["brilho"], alvo, forca) for c in cenas}


FORCA_WB = 0.6           # quanto do desvio de balanço de branco é corrigido (telemetria)
FORCA_WB_CINZA = 0.5     # ...e pelo cinza médio das miniaturas (menos confiável: depende do assunto)
_cinzas: dict[tuple, tuple | None] = {}
_trava_cinzas = threading.Lock()


def _cinza_miniaturas(dir_thumbs: Path, inicio: float, fim: float) -> tuple[float, float, float] | None:
    """Cinza médio (RGB linear) dos pixels quase neutros das miniaturas 1/s do trecho, ou None."""
    if not dir_thumbs.is_dir():
        return None
    arqs = [f for f in sorted(dir_thumbs.glob("*.jpg"))
            if f.stem.isdigit() and inicio - 0.5 <= int(f.stem) <= fim + 0.5]
    chave = (str(dir_thumbs), tuple((f.name, f.stat().st_mtime_ns) for f in arqs))
    with _trava_cinzas:
        if chave in _cinzas:
            return _cinzas[chave]
    soma, n = np.zeros(3), 0
    for f in arqs[:: max(1, len(arqs) // 6)]:
        try:
            im = np.asarray(Image.open(f).convert("RGB").reduce(4), np.float32) / 255
        except OSError:
            continue
        px = im.reshape(-1, 3)
        lum = px @ np.array(cor.LUMA, np.float32)
        quase_neutro = (lum > 0.25) & (lum < 0.85) & (px.max(1) - px.min(1) < 0.12)
        if quase_neutro.sum() < 50:
            continue
        soma += (px[quase_neutro] ** 2.2).sum(0)
        n += int(quase_neutro.sum())
    r = tuple(float(v) for v in soma / n) if n >= 200 else None
    with _trava_cinzas:
        _cinzas[chave] = r
    return r


def balanco_branco(cenas: list[dict], dir_cache: Path | None = None) -> dict[str, list[float]]:
    """Ganhos RGB por cena para igualar o balanço de branco do voo (CO3). Com telemetria (balanço de
    branco gravado pela DJI), cada cena vai parcialmente para a mediana das selecionadas; sem ela, pelo
    cinza médio das miniaturas. Cenas já parecidas com o voo ficam sem ajuste."""
    sel = [c for c in cenas if c.get("selecionada")]
    ks = [c["metricas"].get("kelvin") for c in sel]
    out: dict[str, list[float]] = {}
    if sel and all(k and k > 1000 for k in ks):
        alvo = statistics.median(ks)
        for c in cenas:
            k = c["metricas"].get("kelvin")
            if k and k > 1000 and abs(k - alvo) > 150:
                g = cor.ganhos_kelvin(k, alvo, FORCA_WB)
                if not cor.neutro(g):
                    out[c["id"]] = list(g)
        return out
    if dir_cache is None or not sel:
        return out
    cinzas = {c["id"]: _cinza_miniaturas(dir_cache / Path(c["arquivo"]).stem, c["inicio"], c["fim"])
              for c in cenas}
    ref = [cinzas[c["id"]] for c in sel if cinzas.get(c["id"])]
    if len(ref) < 3:
        return out
    alvo = tuple(float(np.median([r[i] / r[1] for r in ref])) for i in range(3))
    for c in cenas:
        r = cinzas.get(c["id"])
        if r:
            g = cor.ganhos_cinza((r[0] / r[1], 1.0, r[2] / r[1]), alvo, FORCA_WB_CINZA)
            if not cor.neutro(g) and max(abs(v - 1) for v in g) > 0.01:
                out[c["id"]] = list(g)
    return out


def escolher_amostras(cenas: list[dict], n: int) -> list[dict]:
    """Melhor cena de cada arquivo, misturando horizontais e verticais."""
    melhor: dict[str, dict] = {}
    for c in cenas:
        if c["selecionada"] and (c["arquivo"] not in melhor or c["nota"] > melhor[c["arquivo"]]["nota"]):
            melhor[c["arquivo"]] = c
    ranking = sorted(melhor.values(), key=lambda c: -c["nota"])
    escolhidas = []
    for orient in ("horizontal", "vertical"):
        escolhidas += [c for c in ranking if c["orientacao"] == orient][: max(1, n // 3)]
    for c in ranking:
        if len(escolhidas) >= n:
            break
        if c not in escolhidas:
            escolhidas.append(c)
    return sorted(escolhidas[:n], key=lambda c: (midia.chave_natural(c["arquivo"]), c["inicio"]))


def quadros_variados(pasta: Path, n: int = 8) -> list[dict]:
    """Até `n` quadros do voo o mais diferentes possível em luz e cor, para ver um look em situações variadas:
    [{cena, arquivo, t}]. Sem triagem, o meio de alguns takes espalhados pelo voo."""
    tri = projeto.ler_triagem(pasta) or {}
    todas = [c for c in tri.get("cenas", []) if not c.get("nunca") and midia.caminho_take(pasta, c["arquivo"]).is_file()]
    cenas = [c for c in todas if c.get("selecionada")] or todas
    if not cenas:
        videos = midia.listar_videos(pasta)
        out = []
        for v in videos[:: max(1, -(-len(videos) // n))][:n]:
            try:
                out.append({"cena": None, "arquivo": v.name, "t": round(midia.probe(v).duracao / 2, 2)})
            except (midia.ErroMidia, OSError):
                continue
        return out
    med = np.array([[float(c["metricas"].get(k) or 0) for k in ("brilho", "contraste", "cor", "kelvin")] for c in cenas])
    med = (med - med.mean(0)) / np.maximum(med.std(0), 1e-6)
    ordem = [max(range(len(cenas)), key=lambda i: float(cenas[i].get("nota") or 0))]
    while len(ordem) < min(n, len(cenas)):
        usados = {cenas[i]["arquivo"] for i in ordem}
        dist = np.min([np.linalg.norm(med - med[i], axis=1) for i in ordem], axis=0)
        dist = dist + [0.0 if c["arquivo"] in usados else 0.7 for c in cenas]   # de preferência, outro take
        dist[ordem] = -1
        ordem.append(int(np.argmax(dist)))
    return [{"cena": cenas[i]["id"], "arquivo": cenas[i]["arquivo"],
             "t": round((cenas[i]["inicio"] + cenas[i]["fim"]) / 2, 2)} for i in ordem]


_trava_quadros = threading.Semaphore(3)


def quadro_jpg(pasta: Path, arquivo: str, t: float, lado: int = 960) -> Path:
    """Um quadro do take original (já em Rec.709) com `lado` px no lado maior, guardado em _saida/cor/quadros.
    A data do take vai no nome: o vídeo de um hiperlapse pode ser refeito, e o quadro antigo não vale mais."""
    info = midia.probe(midia.caminho_take(pasta, arquivo))
    t = min(max(0.0, t), max(0.0, info.duracao - 0.2))
    nome = f"{Path(arquivo).stem}_{round(t * 100)}_{perfil_cor.de(info)}_{int(info.caminho.stat().st_mtime)}.jpg"
    destino = pasta / midia.PASTA_SAIDA / "cor" / "quadros" / nome
    with _trava_quadros:
        if not destino.is_file():
            altura = round(lado * info.altura_exib / max(info.altura_exib, info.largura_exib) / 2) * 2
            im = _quadro(info, t, None, altura)
            destino.parent.mkdir(parents=True, exist_ok=True)
            tmp = destino.with_suffix(f".{threading.get_ident()}.tmp")
            im.save(tmp, "JPEG", quality=93, subsampling=0)
            projeto.em_uso(lambda: tmp.replace(destino))
    return destino


def _quadro(info: midia.InfoVideo, t: float, cadeia: str | None, altura: int) -> Image.Image:
    w = int(round(info.largura_exib * altura / info.altura_exib / 2)) * 2
    vf = f"scale={w}:{altura}:flags=lanczos"
    # original pela mesma conversão precisa (a direta yuv420p->rgb24 do swscale escurece ~2 níveis);
    # take em D-Log M/HLG: o "original" já é o convertido para Rec.709
    conv = perfil_cor.filtro_de(info)
    if cadeia:
        vf += f",{cadeia}"
    else:
        vf += f",{conv},format=rgb24" if conv else f",{cor._PARA_RGB},format=rgb24"
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{t:.3f}", "-i", str(info.caminho),
           "-frames:v", "1", "-vf", vf, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0 or len(r.stdout) != w * altura * 3:
        raise midia.ErroMidia(f"falha ao extrair quadro de {info.caminho.name}: "
                              f"{r.stderr.decode(errors='replace')[-400:]}")
    return Image.frombytes("RGB", (w, altura), r.stdout)


def folha_comparativa(pasta: Path, amostras: list[dict], variantes: list[tuple[str, cor.Tratamento | None]],
                      gamas: dict[str, float], destino: Path, wbs: dict[str, list] | None = None) -> None:
    wbs = wbs or {}
    infos = {c["arquivo"]: midia.probe(midia.caminho_take(pasta, c["arquivo"])) for c in amostras}
    tarefas = []
    for c in amostras:
        t = (c["inicio"] + c["fim"]) / 2
        for rotulo, trat in variantes:
            cadeia = cor.cadeia_cor(trat, gamas.get(c["id"], 1.0), "rgb24",
                                    perfil_cor.filtro_de(infos[c["arquivo"]]), wbs.get(c["id"])) if trat else None
            tarefas.append((c["id"], rotulo, infos[c["arquivo"]], t, cadeia))
    with ThreadPoolExecutor(max_workers=4) as ex:
        imgs = list(ex.map(lambda a: _quadro(a[2], a[3], a[4], 540), tarefas))
    quadros = {(a[0], a[1]): im for a, im in zip(tarefas, imgs)}

    LARG, ALT_H, ALT_V, M, ROT = 420, 236, 420, 10, 150
    f_cab, f_txt, f_tit = _fonte(18, True), _fonte(14), _fonte(26, True)
    alturas = [ALT_V if c["orientacao"] == "vertical" else ALT_H for c in amostras]
    W = ROT + len(variantes) * (LARG + M) + M
    H = 70 + 34 + sum(a + M for a in alturas) + M
    folha = Image.new("RGB", (W, H), FUNDO)
    d = ImageDraw.Draw(folha)
    d.text((M, 12), f"Cor — {pasta.name}", font=f_tit, fill=BRANCO)
    d.text((M, 46), "mesmo quadro de cada cena, extraído do original 4K com a cadeia de filtros real",
           font=f_txt, fill=CINZA)
    for k, (rotulo, _) in enumerate(variantes):
        d.text((ROT + k * (LARG + M), 76), rotulo, font=f_cab, fill=BRANCO)
    y = 70 + 34
    for c, alt in zip(amostras, alturas):
        d.text((M, y + 4), c["id"], font=f_cab, fill=BRANCO)
        d.text((M, y + 28), f"{_nome_curto(c['arquivo'])}  nota {c['nota']:.1f}", font=f_txt, fill=CINZA)
        d.text((M, y + 48), f"brilho {c['metricas']['brilho']:.0f}", font=f_txt, fill=CINZA)
        g = gamas.get(c["id"], 1.0)
        if abs(g - 1) > 1e-3:
            d.text((M, y + 68), f"normaliz. γ {g:.2f}", font=f_txt, fill=CINZA)
        for k, (rotulo, _) in enumerate(variantes):
            im = quadros[(c["id"], rotulo)].copy()
            im.thumbnail((LARG, alt), Image.LANCZOS)
            x = ROT + k * (LARG + M)
            folha.paste(im, (x + (LARG - im.width) // 2, y + (alt - im.height) // 2))
        y += alt + M
    folha.save(destino, quality=90, optimize=True)


def clipe_antes_depois(pasta: Path, cena: dict, trat: cor.Tratamento, gama: float, destino: Path,
                       segundos: float = 6.0, wb=None) -> None:
    """Metade esquerda original, direita tratada, 1080p, com o encoder real (NVENC/QSV/x264)."""
    info = midia.probe(midia.caminho_take(pasta, cena["arquivo"]))
    metodo = midia.escolher_decodificador(info.caminho)
    pre, vf_in, (w, h) = midia.entrada_reduzida(info, 1920, metodo)
    enc = midia.escolher_encoder("h264")
    pix = midia.pix_fmt_encoder(enc)
    conv = perfil_cor.filtro_de(info)
    cadeia = cor.cadeia_cor(trat, gama, "yuv420p", conv, wb)
    antes = f"{conv},{cor._para_yuv('yuv420p')}" if conv else "format=yuv420p"
    grafo = (f"[0:v]{vf_in},split=2[o0][g0];[o0]{antes}[o];[g0]{cadeia}[g];"
             f"[o]crop=iw/2:ih:0:0[l];[g]crop=iw/2:ih:iw/2:0[r];[l][r]hstack=inputs=2,"
             f"drawbox=x=iw/2-2:y=0:w=4:h=ih:color=white@0.85:t=fill,format={pix}[v]")
    dur = min(segundos, cena["fim"] - cena["inicio"])
    cmd = ["ffmpeg", "-v", "error", "-y", "-nostdin", *pre, "-ss", f"{cena['inicio']:.3f}", "-t", f"{dur:.3f}",
           "-i", str(info.caminho), "-filter_complex", grafo, "-map", "[v]", "-an",
           *midia.args_encoder(enc, 20), "-movflags", "+faststart", str(destino)]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0:
        raise midia.ErroMidia(f"falha no clipe antes/depois ({enc}): {r.stderr.decode(errors='replace')[-800:]}")
    print(f"clipe antes/depois: {destino}  ({w}x{h}, {enc}, {dur:.1f}s)")


def executar(pasta: Path, looks: list[str] | None, lut: str | None, lut_intensidade: float,
             intensidade: float, normalizar: bool, n_cenas: int, amostra: bool) -> None:
    pasta = pasta.resolve()
    midia.exigir_ffmpeg()
    doc = carregar_triagem(pasta)
    saida = pasta / midia.PASTA_SAIDA / "cor"
    saida.mkdir(parents=True, exist_ok=True)

    lut_pronta = None
    if lut:
        try:
            origem = cor.resolver_lut(lut)
        except ValueError as e:
            raise midia.ErroMidia(str(e))
        log_no_voo = any(perfil_cor.de(midia.probe(midia.caminho_take(pasta, a["arquivo"]))) != "normal"
                         for a in doc.get("arquivos", [])[:3] if midia.caminho_take(pasta, a["arquivo"]).is_file())
        if cor.lut_parece_log(origem) and not log_no_voo:
            print(f"AVISO: '{origem.stem}' parece LUT de conversão Log→Rec.709; seus takes são perfil "
                  f"Normal (já Rec.709) e vão ficar estourados/saturados com ela.")
        lut_pronta = cor.preparar_lut(origem, pasta / midia.PASTA_SAIDA / "luts")
        print(f"LUT: {origem.name} (intensidade {lut_intensidade:g})")

    nomes = looks or [n for n in cor.LOOKS if n != "neutro"]   # os outros: --look nome1,nome2 (ou a galeria da aba Cor)
    variantes: list[tuple[str, cor.Tratamento | None]] = [("original", None)]
    for n in nomes:
        # sem --look: presets puros + uma coluna só com a LUT; com --look: look + LUT combinados
        try:
            t = cor.tratamento(n, intensidade)
        except ValueError as e:
            raise midia.ErroMidia(str(e))
        if looks:
            t.lut, t.lut_intensidade = lut_pronta, lut_intensidade
        variantes.append((t.rotulo(), t))
    if lut_pronta and not looks:
        t = cor.Tratamento("neutro", 1.0, lut_pronta, lut_intensidade)
        variantes.append((t.rotulo(), t))

    gamas = gamas_normalizacao(doc["cenas"]) if normalizar else {}
    wbs = balanco_branco(doc["cenas"], pasta / midia.PASTA_SAIDA / "triagem" / "cache") if normalizar else {}
    amostras = escolher_amostras(doc["cenas"], n_cenas)
    if not amostras:
        raise midia.ErroMidia("nenhuma cena selecionada no triagem.json")

    t0 = time.time()
    sufixo = "_".join(cor.slug(r) for r, t in variantes[1:]) if looks else "todos"
    if lut_pronta and not looks:
        sufixo += f"_{lut_pronta.stem}"
    destino = saida / f"comparacao_{sufixo[:80]}.jpg"
    folha_comparativa(pasta, amostras, variantes, gamas, destino, wbs)
    print(f"{len(amostras)} cenas x {len(variantes)} variantes em {time.time() - t0:.0f}s")
    print(f"comparação: {destino}")

    if amostra:
        rotulo, trat = variantes[1]
        horiz = [c for c in amostras if c["orientacao"] == "horizontal"] or amostras
        cena = max(horiz, key=lambda c: c["nota"])
        nome = cor.slug(rotulo) or "look"
        clipe_antes_depois(pasta, cena, trat, gamas.get(cena["id"], 1.0), saida / f"antes_depois_{nome}.mp4",
                           wb=wbs.get(cena["id"]))
