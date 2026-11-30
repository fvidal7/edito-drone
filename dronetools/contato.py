"""Contact sheet: uma imagem JPG com miniatura, nota e status de cada cena da triagem."""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFont

from . import midia

COLUNAS = 5
LARG = 360
ALT_IMG = 203
ALT_TXT = 74
MARGEM = 14
FUNDO = (24, 24, 26)
VERDE = (64, 190, 110)
VERMELHO = (220, 80, 70)
CINZA = (150, 150, 155)
BRANCO = (235, 235, 235)


def _fonte(tamanho: int, negrito: bool = False):
    nomes = (["segoeuib.ttf", "arialbd.ttf"] if negrito else []) + ["segoeui.ttf", "arial.ttf"]
    for n in nomes:
        for base in (Path("C:/Windows/Fonts"), Path("/usr/share/fonts/truetype/dejavu")):
            if (base / n).exists():
                return ImageFont.truetype(str(base / n), tamanho)
    try:
        return ImageFont.truetype("DejaVuSans.ttf", tamanho)
    except OSError:
        return ImageFont.load_default(size=tamanho)


_nome_curto = midia.nome_curto  # mantido para os módulos que importam daqui


def _cor_nota(nota: float) -> tuple[int, int, int]:
    if nota >= 7:
        return VERDE
    if nota >= 5:
        return (230, 180, 60)
    return VERMELHO


def gerar(doc: dict, dir_base: Path, destino: Path, buscar_frame=None) -> None:
    """buscar_frame(arquivo, t) -> Path da miniatura em cache mais próxima do instante t."""
    cenas = doc["cenas"]
    f_titulo, f_sub = _fonte(30, True), _fonte(17)
    f_id, f_nota, f_txt = _fonte(19, True), _fonte(22, True), _fonte(15)

    linhas = max(1, (len(cenas) + COLUNAS - 1) // COLUNAS)
    alt_cab = 104
    W = MARGEM + COLUNAS * (LARG + MARGEM)
    H = alt_cab + linhas * (ALT_IMG + ALT_TXT + MARGEM) + MARGEM
    folha = Image.new("RGB", (W, H), FUNDO)
    d = ImageDraw.Draw(folha)

    r = doc["resumo"]
    p = doc["parametros"]
    d.text((MARGEM, 14), f"Triagem — {Path(doc['pasta']).name}", font=f_titulo, fill=BRANCO)
    d.text((MARGEM, 56),
           f"{r['arquivos']} arquivos · {r['duracao_total_s']:.0f}s brutos · "
           f"{r['cenas_selecionadas']} cenas selecionadas ({r['duracao_selecionada_s']:.0f}s) · "
           f"{r['cenas_descartadas']} descartadas",
           font=f_sub, fill=BRANCO)
    d.text((MARGEM, 78),
           f"corte início/fim {p['corte_inicio']:g}s/{p['corte_fim']:g}s · mín {p['dur_min']:g}s · "
           f"tremor máx {doc.get('limites', {}).get('tremor', p['tremor_max']):g}% · vel. máx {p['velocidade_max']:g}%/s · "
           f"brilho mín {p['brilho_min']:g}   |   verde = selecionada, vermelho = descartada (motivo)",
           font=_fonte(14), fill=CINZA)

    for k, c in enumerate(cenas):
        lin, col = divmod(k, COLUNAS)
        x = MARGEM + col * (LARG + MARGEM)
        y = alt_cab + lin * (ALT_IMG + ALT_TXT + MARGEM)
        ok = c["selecionada"]

        d.rectangle([x, y, x + LARG - 1, y + ALT_IMG - 1], fill=(8, 8, 8))
        if c["orientacao"] == "vertical" and buscar_frame:
            # vertical: início / meio / fim lado a lado (cabe 3x 9:16 num quadro 16:9)
            dur = c["fim"] - c["inicio"]
            tempos = [c["inicio"] + 0.1 * dur, c["inicio"] + 0.5 * dur, c["fim"] - 0.1 * dur]
            imgs = [buscar_frame(c["arquivo"], tt) for tt in tempos]
        else:
            imgs = [dir_base / c["miniatura"]] if c.get("miniatura") else []
        imgs = [Image.open(f).convert("RGB") for f in imgs if f and Path(f).exists()]
        if imgs:
            fatia = LARG // len(imgs)
            for n_img, im in enumerate(imgs):
                im.thumbnail((fatia - (2 if len(imgs) > 1 else 0), ALT_IMG), Image.LANCZOS)
                if not ok:
                    im = ImageEnhance.Brightness(ImageEnhance.Color(im).enhance(0.4)).enhance(0.55)
                x0 = x + n_img * fatia + (fatia - im.width) // 2
                folha.paste(im, (x0, y + (ALT_IMG - im.height) // 2))
        borda = VERDE if ok else VERMELHO
        d.rectangle([x, y, x + LARG - 1, y + ALT_IMG - 1], outline=borda, width=3)

        tag = "9:16" if c["orientacao"] == "vertical" else "16:9"
        tb = d.textbbox((0, 0), tag, font=f_txt)
        d.rectangle([x + 6, y + 6, x + 14 + tb[2], y + 10 + tb[3]], fill=(0, 0, 0))
        d.text((x + 10, y + 7), tag, font=f_txt, fill=BRANCO)

        ty = y + ALT_IMG + 6
        d.text((x, ty), c["id"], font=f_id, fill=BRANCO)
        nota_txt = f"{c['nota']:.1f}"
        nb = d.textbbox((0, 0), nota_txt, font=f_nota)
        d.text((x + LARG - nb[2], ty - 2), nota_txt, font=f_nota, fill=_cor_nota(c["nota"]))
        d.text((x + 58, ty + 2),
               f"{_nome_curto(c['arquivo'])}  {c['inicio']:.1f}–{c['fim']:.1f}s  ({c['duracao']:.1f}s)",
               font=f_txt, fill=CINZA)
        status = "selecionada" if ok else f"descartada: {c['motivo']}"
        m = c["metricas"]
        cor_st = VERDE if ok else VERMELHO
        d.ellipse([x + 1, ty + 34, x + 11, ty + 44], fill=cor_st)
        d.text((x + 17, ty + 28), status, font=f_txt, fill=cor_st)
        if c.get("manobra"):  # triagem v2: tipo de plano + velocidade real (telemetria) ou da imagem
            vel = (f"{m['velocidade_m_s']:.0f} m/s · {m['altura_m']:.0f} m" if "velocidade_m_s" in m
                   else f"vel {m['velocidade_pct_s']:.0f}%/s")
            linha = f"{c['manobra']} · {vel} · tremor {m['tremor_pct']:.2f}%"
        else:
            linha = f"brilho {m['brilho']:.0f} · tremor {m['tremor_pct']:.2f}% · vel {m['velocidade_pct_s']:.0f}%/s"
        d.text((x, ty + 48), linha, font=f_txt, fill=CINZA)

    folha.save(destino, quality=88, optimize=True)
