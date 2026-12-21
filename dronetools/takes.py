"""Takes soltos tratados (cor + enquadramento), um arquivo por cena selecionada.

formato:
  original   horizontais em 16:9 (1080p ou 4K), verticais em 9:16 1080x1920   (padrão)
  vertical   tudo em 9:16 (horizontais recortados pelo plano da etapa 3)
  horizontal só as horizontais, em 16:9
"""
from __future__ import annotations

import os
import time
from pathlib import Path

from . import cor, cor_cena, hiperlapse, midia, montagem, progresso, projeto, recortes, vertical
from .cor_preview import balanco_branco, carregar_triagem, gamas_normalizacao


FEITOS = "exportados.json"  # nome do take -> assinatura do que foi renderizado (igual = não refaz)


def executar(pasta: Path, formato: str, ids: list[str] | None, trat: cor.Tratamento | None, uhd: bool,
             normalizar: bool = True, recorte: str | None = None) -> Path:
    """`ids`: só essas cenas; `recorte`: as cenas do recorte (sem as ⛔); sem nenhum dos dois, as
    selecionadas na triagem."""
    pasta = pasta.resolve()
    midia.exigir_ffmpeg()
    doc = carregar_triagem(pasta)
    if recorte and not ids:
        rec = recortes.carregar(pasta, recorte)
        ids = [c["id"] for c in recortes.cenas_do_recorte(rec, doc["cenas"]) if not c.get("nunca")]
        if not ids:
            raise midia.ErroMidia(f"o recorte '{rec.get('nome', recorte)}' não tem cenas")
    cenas = [c for c in doc["cenas"] if (c["id"] in ids if ids else c["selecionada"])]
    if formato == "horizontal":
        cenas = [c for c in cenas if c["orientacao"] == "horizontal"]
    if not cenas:
        raise midia.ErroMidia("nenhuma cena para exportar")

    sufixo = cor.slug(trat.rotulo()) if trat else "sem-cor"
    destino_dir = pasta / midia.PASTA_SAIDA / "takes" / ((f"{recorte}_" if recorte else "") + f"{formato}_{sufixo}")
    destino_dir.mkdir(parents=True, exist_ok=True)

    fmt_v = montagem.FORMATOS["reels"]
    fmt_h = montagem.FORMATOS["youtube" if uhd else "youtube1080"]
    enc_h264 = midia.escolher_encoder("h264")
    q_v = (enc_h264, midia.args_encoder(enc_h264, 18), midia.pix_fmt_encoder(enc_h264))
    if uhd:  # 4K em H.265 10 bits (H.264 4K fica enorme)
        enc_hevc = midia.escolher_encoder("hevc")
        q_h = (enc_hevc, midia.args_encoder(enc_hevc, 20), midia.pix_fmt_encoder(enc_hevc, 10))
    else:
        q_h = q_v

    total = sum(c["duracao"] for c in cenas)
    estimado = total * (60e6 if uhd else 30e6) / 8
    livre = midia.espaco_livre(destino_dir)
    if estimado > livre - 1.0e9:
        raise midia.ErroMidia(f"espaço insuficiente: ~{estimado / 1e9:.1f} GB estimados, {livre / 1e9:.1f} GB livres. "
                              f"Use --cenas para exportar menos.")

    hiperlapse.refazer_faltando(pasta, [c["arquivo"] for c in cenas])
    planos_v = vertical.carregar_planos(projeto.arq_enquadramento(pasta))
    cores = cor_cena.ler(pasta)
    cache = pasta / midia.PASTA_SAIDA / "triagem" / "cache"
    gamas = gamas_normalizacao(doc["cenas"]) if normalizar else {}
    wbs = balanco_branco(doc["cenas"], cache) if normalizar else {}
    arq_feitos = destino_dir / FEITOS
    feitos = projeto.ler_json_ou_nada(arq_feitos) or {}
    pulados = 0
    print(f"exportando {len(cenas)} takes ({total:.0f}s, ~{estimado / 1e9:.1f} GB) em {destino_dir}"
          + (f", cor: {trat.rotulo()}" if trat else ""))
    t0 = time.time()
    for k, c in enumerate(cenas, 1):
        q = round(c["duracao"] * montagem.FPS)
        p = montagem.Plano(n=k, cena=c["id"], arquivo=c["arquivo"], orientacao=c["orientacao"], nota=c["nota"],
                           inicio_fonte=c["inicio"], dur_fonte=c["duracao"], dur_saida=q / montagem.FPS,
                           quadros=q, inicio_saida=0.0, musica_inicio=0.0, velocidade="1x",
                           gama=round(gamas.get(c["id"], 1.0), 4), wb=wbs.get(c["id"]))
        em_916 = formato == "vertical" or c["orientacao"] == "vertical"
        fmt = fmt_v if em_916 else fmt_h
        pv = None
        if em_916:
            pv = vertical.plano_da_cena(planos_v, c) or vertical.planejar(c, midia.probe(midia.caminho_take(pasta, c["arquivo"])), cache, "fixo")
        nome = f"{c['id']}_{Path(c['arquivo']).stem}_{'9x16' if em_916 else '16x9'}.mp4"
        q = q_v if em_916 else q_h
        trat_c = cor_cena.tratamento(trat, cor_cena.da_cena(cores, c))
        sig = montagem.assinatura(pasta, p, fmt, pv, trat_c, q, None, None)
        destino = destino_dir / nome
        if feitos.get(nome) == sig and destino.is_file() and destino.stat().st_size:
            pulados += 1
            print(f"  [{k:>2}/{len(cenas)}] {nome}  já exportado", flush=True)
        else:
            tp = time.time()
            tmp = destino.with_name(destino.stem + montagem.SUFIXO_TMP + ".mp4")
            try:
                montagem.renderizar_plano(pasta, p, fmt, pv, trat_c, tmp, [], q)
                os.replace(tmp, destino)
            finally:
                tmp.unlink(missing_ok=True)
            feitos[nome] = sig
            projeto.gravar_json(arq_feitos, feitos)
            print(f"  [{k:>2}/{len(cenas)}] {nome}  {c['duracao']:5.1f}s  ({time.time() - tp:.0f}s)", flush=True)
        progresso.evento(k / len(cenas), "takes", feitos=k, total=len(cenas))
    print(f"takes em {destino_dir}  ({time.time() - t0:.0f}s"
          + (f"; {pulados} já estavam prontos e iguais" if pulados else "") + ")")
    return destino_dir
