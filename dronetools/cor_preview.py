"""Comando `cor`: compara looks/LUT em quadros reais do voo e gera um clipe antes/depois."""
from __future__ import annotations

import json
import statistics
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageDraw

from . import cor, midia
from .contato import BRANCO, CINZA, FUNDO, _fonte, _nome_curto


def carregar_triagem(pasta: Path) -> dict:
    arq = pasta / midia.PASTA_SAIDA / "triagem" / "triagem.json"
    if not arq.exists():
        raise midia.ErroMidia(f"rode a triagem antes: python drone.py triagem \"{pasta}\"")
    return json.loads(arq.read_text(encoding="utf-8"))


def gamas_normalizacao(cenas: list[dict], forca: float = 0.5) -> dict[str, float]:
    """Gama por cena para aproximar o brilho do voo (mediana das selecionadas)."""
    sel = [c for c in cenas if c["selecionada"]]
    if not sel:
        return {}
    alvo = statistics.median(c["metricas"]["brilho"] for c in sel)
    return {c["id"]: cor.ajuste_exposicao(c["metricas"]["brilho"], alvo, forca) for c in cenas}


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


def _quadro(info: midia.InfoVideo, t: float, cadeia: str | None, altura: int) -> Image.Image:
    w = int(round(info.largura_exib * altura / info.altura_exib / 2)) * 2
    vf = f"scale={w}:{altura}:flags=lanczos"
    # original pela mesma conversão precisa (a direta yuv420p->rgb24 do swscale escurece ~2 níveis)
    vf += f",{cadeia}" if cadeia else f",{cor._PARA_RGB},format=rgb24"
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{t:.3f}", "-i", str(info.caminho),
           "-frames:v", "1", "-vf", vf, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0 or len(r.stdout) != w * altura * 3:
        raise midia.ErroMidia(f"falha ao extrair quadro de {info.caminho.name}: "
                              f"{r.stderr.decode(errors='replace')[-400:]}")
    return Image.frombytes("RGB", (w, altura), r.stdout)


def folha_comparativa(pasta: Path, amostras: list[dict], variantes: list[tuple[str, cor.Tratamento | None]],
                      gamas: dict[str, float], destino: Path) -> None:
    infos = {c["arquivo"]: midia.probe(pasta / c["arquivo"]) for c in amostras}
    tarefas = []
    for c in amostras:
        t = (c["inicio"] + c["fim"]) / 2
        for rotulo, trat in variantes:
            cadeia = cor.cadeia_cor(trat, gamas.get(c["id"], 1.0), "rgb24") if trat else None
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
                       segundos: float = 6.0) -> None:
    """Metade esquerda original, direita tratada, 1080p, com o encoder real (NVENC/QSV/x264)."""
    info = midia.probe(pasta / cena["arquivo"])
    metodo = midia.escolher_decodificador(info.caminho)
    pre, vf_in, (w, h) = midia.entrada_reduzida(info, 1920, metodo)
    enc = midia.escolher_encoder("h264")
    pix = midia.pix_fmt_encoder(enc)
    cadeia = cor.cadeia_cor(trat, gama, "yuv420p")
    grafo = (f"[0:v]{vf_in},format=yuv420p,split=2[o][g0];[g0]{cadeia}[g];"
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
        if cor.lut_parece_log(origem):
            print(f"AVISO: '{origem.stem}' parece LUT de conversão Log→Rec.709; seus takes são perfil "
                  f"Normal (já Rec.709) e vão ficar estourados/saturados com ela.")
        lut_pronta = cor.preparar_lut(origem, pasta / midia.PASTA_SAIDA / "luts")
        print(f"LUT: {origem.name} (intensidade {lut_intensidade:g})")

    for n in looks or []:
        if n not in cor.LOOKS:
            raise midia.ErroMidia(f"look '{n}' não existe. Opções: {', '.join(cor.LOOKS)}")
    nomes = looks or [n for n in cor.LOOKS if n != "neutro"]
    variantes: list[tuple[str, cor.Tratamento | None]] = [("original", None)]
    for n in nomes:
        # sem --look: presets puros + uma coluna só com a LUT; com --look: look + LUT combinados
        t = cor.Tratamento(n, intensidade, lut_pronta if looks else None, lut_intensidade)
        variantes.append((t.rotulo(), t))
    if lut_pronta and not looks:
        t = cor.Tratamento("neutro", 1.0, lut_pronta, lut_intensidade)
        variantes.append((t.rotulo(), t))

    gamas = gamas_normalizacao(doc["cenas"]) if normalizar else {}
    amostras = escolher_amostras(doc["cenas"], n_cenas)
    if not amostras:
        raise midia.ErroMidia("nenhuma cena selecionada no triagem.json")

    t0 = time.time()
    sufixo = "_".join(cor._slug(r) for r, t in variantes[1:]) if looks else "todos"
    if lut_pronta and not looks:
        sufixo += f"_{lut_pronta.stem}"
    destino = saida / f"comparacao_{sufixo[:80]}.jpg"
    folha_comparativa(pasta, amostras, variantes, gamas, destino)
    print(f"{len(amostras)} cenas x {len(variantes)} variantes em {time.time() - t0:.0f}s")
    print(f"comparação: {destino}")

    if amostra:
        rotulo, trat = variantes[1]
        horiz = [c for c in amostras if c["orientacao"] == "horizontal"] or amostras
        cena = max(horiz, key=lambda c: c["nota"])
        nome = cor._slug(rotulo) or "look"
        clipe_antes_depois(pasta, cena, trat, gamas.get(cena["id"], 1.0), saida / f"antes_depois_{nome}.mp4")
