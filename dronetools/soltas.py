"""Ilusões como posts soltos: um vídeo curto, sem som, só com a ilusão (ilusoes.py), feito das cenas do voo.

A página sugere as combinações (céus parecidos, vistas diferentes, nota alta), mostra na hora como fica, com os quadros
que a triagem já tirou, e exporta em <vídeos prontos>/ilusoes. O pedido (`normalizar`) é um só para a amostra, a prévia em
movimento e o arquivo final. O que já foi feito fica anotado em _edicao/ilusoes.json."""
from __future__ import annotations

import functools
import io
import itertools
import math
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import numpy as np

from . import cor, finais, ilusoes, marca, midia, montagem, projeto, vertical, vista
from .cor_preview import balanco_branco, gamas_normalizacao

PASTA = "ilusoes"                  # dentro da pasta de vídeos prontos
FORMATOS = ("reels", "feed45", "quadrado", "youtube1080")
DUR, DUR_MIN, DUR_MAX = 6.0, 2.0, 30.0
PASSAGEM = (0.5, 0.25, 0.75)       # na virada: em que parte do vídeo ela acontece (padrão, mínimo, máximo)
SLUGS = {"ceu": "mesmo-ceu", "virada": "virada", "espelho": "espelho", "planeta": "planetinha"}
LIVRE_MIN = 100e6                  # bytes que têm de sobrar no disco: o arquivo é pequeno (~2 MB por segundo)
POR_CENA = 2                       # em quantas sugestões a mesma cena aparece
SUGESTOES = 12


def _cenas(pasta: Path) -> dict[str, dict]:
    return {c["id"]: c for c in projeto.carregar_triagem(pasta)["cenas"]}


# --------------------------------------------------------------------------- o pedido

def _numero(v, padrao: float, menor: float, maior: float) -> float:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return padrao
    return min(maior, max(menor, v)) if math.isfinite(v) else padrao


def _tempos(tipo: str, dur: float, passagem: float) -> list[float]:
    """Por quantos segundos cada take aparece."""
    if tipo != "virada":
        return [dur] * ilusoes.TIPOS[tipo].takes
    sai, chega = ilusoes.na_tela(dur * passagem, dur)
    return [sai, dur - chega]


def cabe(tipo: str, cenas: list[dict], passagem: float = PASSAGEM[0]) -> float:
    """A maior duração que as cenas aguentam (de meio em meio segundo)."""
    dur = DUR_MAX
    while dur > 0 and any(t > float(c["duracao"]) + 0.05 for t, c in zip(_tempos(tipo, dur, passagem), cenas)):
        dur -= 0.5
    return dur


def normalizar(pasta: Path, d: dict, cenas: dict[str, dict] | None = None) -> dict:
    """O pedido da página ou da linha de comando, conferido: {"tipo", "cenas": [ids], "inicios": [s dentro da cena],
    "dur", "formato", "passagem", "ajustes"}."""
    il = ilusoes.normalizar({**(d.get("ajustes") or {}), "tipo": d.get("tipo")})
    tipo, precisa = il.pop("tipo"), ilusoes.TIPOS[d.get("tipo")].takes
    cenas = _cenas(pasta) if cenas is None else cenas
    ids = [str(i) for i in d.get("cenas") or []][:precisa]
    if len(ids) < precisa:
        raise midia.ErroMidia("escolha " + ("as duas cenas" if precisa == 2 else "a cena"))
    for i in ids:
        if i not in cenas:
            raise midia.ErroMidia(f"a cena {i} não está mais na triagem")
    passagem = _numero(d.get("passagem"), *PASSAGEM)
    maior = cabe(tipo, [cenas[i] for i in ids], passagem)
    if maior < DUR_MIN:
        raise midia.ErroMidia(f"cena curta demais: com {' e '.join(ids)} só dá para {maior:.1f} s de vídeo")
    dur = min(maior, _numero(d.get("dur"), DUR, DUR_MIN, DUR_MAX))
    inicios = list(d.get("inicios") or [])[:precisa]
    out = []
    for i, t, pede in itertools.zip_longest(ids, inicios, _tempos(tipo, dur, passagem)):
        sobra = max(0.0, float(cenas[i]["duracao"]) - pede)
        out.append(round(sobra / 2 if t is None else _numero(t, sobra / 2, 0.0, sobra), 2))
    formato = d.get("formato") if d.get("formato") in FORMATOS else "reels"
    return {"tipo": tipo, "cenas": ids, "inicios": out, "dur": round(dur, 2), "formato": formato, "passagem": round(passagem, 3),
            "ajustes": il}


def plano(pasta: Path, r: dict, cenas: dict[str, dict] | None = None, fps: tuple[int, int] = (montagem.FPS_NUM, montagem.FPS_DEN),
          igualar: bool = True) -> montagem.Plano:
    """O pedido como um plano da montagem: o render, a cor e o cache são os mesmos do storyboard."""
    cenas = _cenas(pasta) if cenas is None else cenas
    quadros = round(r["dur"] * fps[0] / fps[1])
    dur = quadros * fps[1] / fps[0]
    il = ilusoes.normalizar({**r["ajustes"], "tipo": r["tipo"]})
    if r["tipo"] == "virada":
        il["em"] = round(dur * r["passagem"], 3)
    tempos = _tempos(r["tipo"], dur, r["passagem"])
    todas = list(cenas.values())
    gamas = gamas_normalizacao(todas) if igualar else {}
    wbs = balanco_branco(todas, pasta / midia.PASTA_SAIDA / "triagem" / "cache") if igualar else {}
    takes = []
    for i, ini, t in zip(r["cenas"], r["inicios"], tempos):
        c = cenas[i]
        takes.append({"cena": i, "arquivo": c["arquivo"], "orientacao": c["orientacao"], "nota": c["nota"],
                      "inicio_fonte": round(float(c["inicio"]) + ini, 3), "dur_fonte": round(t, 3), "velocidade": "1x",
                      "gama": round(gamas.get(i, 1.0), 4), "wb": wbs.get(i),
                      **({"tela": round(t, 3)} if r["tipo"] == "virada" else {})})
    if r["tipo"] == "virada":
        takes[1]["atraso"] = round(dur - tempos[1], 3)
    return montagem.Plano(n=1, **takes[0], dur_saida=dur, quadros=quadros, inicio_saida=0.0, musica_inicio=0.0, ilusao=il,
                          faixas=takes[1:] or None)


# --------------------------------------------------------------------------- sugestões

def _boas(cenas: dict[str, dict], tipo: str) -> list[dict]:
    """As cenas que podem entrar: não ⛔, com tempo e, menos no espelho, com a câmera olhando para a frente."""
    return [c for c in cenas.values() if not c.get("nunca") and float(c["duracao"]) >= DUR_MIN + 0.5
            and (tipo == "espelho" or ilusoes.pode_ter_ceu(c))]


def _medida(pasta: Path, c: dict) -> dict | None:
    try:
        return ilusoes.medir_cena(pasta, c)
    except (midia.ErroMidia, OSError):
        return None


def _valor(c: dict) -> float:
    return float(c["nota"]) + (1.5 if c.get("estrela") else 0) - (0 if c.get("selecionada") else 1.5) \
        - (1.5 if float(c["duracao"]) < DUR - 1 else 0)


def sugerir(pasta: Path, tipo: str, limite: int = SUGESTOES) -> dict:
    """{"cenas": as que servem, da melhor para a pior, "combinacoes": [[ids]] para começar}. Nas de dois takes, céu da
    mesma cor, vistas diferentes e a mesma orientação; a mesma cena duas vezes também vale (o mundo dobrado)."""
    if tipo not in ilusoes.TIPOS:
        raise midia.ErroMidia("ilusão desconhecida")
    cenas = _cenas(pasta)
    boas = sorted(_boas(cenas, tipo), key=lambda c: -_valor(c))
    if tipo != "espelho":
        medidas = {c["id"]: m for c in boas if (m := _medida(pasta, c)) and ilusoes.tem_ceu(m)}
        boas = [c for c in boas if c["id"] in medidas]
    ids = [c["id"] for c in boas]
    if ilusoes.TIPOS[tipo].takes == 1:
        return {"cenas": ids, "combinacoes": [[i] for i in ids[:limite]]}
    vistas = vista.Vistas(pasta / midia.PASTA_SAIDA / "triagem")

    def custo(a: dict, b: dict) -> float:
        k = 0.15 * ilusoes.diferenca(medidas[a["id"]], medidas[b["id"]]) - (_valor(a) + _valor(b)) / 2
        k += 2.0 if a["orientacao"] != b["orientacao"] else 0
        return k + (1.0 if a["arquivo"] == b["arquivo"] else 0)
    pares = sorted(itertools.combinations(boas[:40], 2), key=lambda p: custo(*p))
    usos, out = dict.fromkeys(ids, 0), []
    for a, b in pares:
        if len(out) >= limite - (tipo == "ceu"):
            break
        if max(usos[a["id"]], usos[b["id"]]) >= POR_CENA or vistas.iguais(a, b):
            continue
        usos[a["id"]] += 1
        usos[b["id"]] += 1
        out.append([a["id"], b["id"]])
    if tipo == "ceu" and boas:
        out.insert(min(3, len(out)), [ids[0], ids[0]])     # o mundo dobrado sobre ele mesmo
    return {"cenas": ids, "combinacoes": out}


# --------------------------------------------------------------------------- a amostra

AMOSTRA = 480                      # px no lado maior
GIRA_S, GIRA_FPS = 3.0, 15         # a amostra animada (virada e planetinha)
PARADA_EM = 0.26                   # a parada: em que ponto da virada (os dois mundos na tela)


@functools.lru_cache(maxsize=64)
def _quadro(pasta: Path, arquivo: str, t: float) -> np.ndarray:
    return ilusoes.quadros(pasta, arquivo, t, t, 1)[0]


def _com_cor(im: np.ndarray, trat, gama: float, wb) -> np.ndarray:
    from . import previa

    tab = previa.TABELAS.bytes(previa.TABELAS.chave(trat, gama, wb))
    return previa.aplicar_tabela(im[:, :, ::-1], tab)[:, :, ::-1] if tab else im


def amostra(pasta: Path, r: dict, trat: cor.Tratamento | None = None, cenas: dict[str, dict] | None = None,
            lado: int = AMOSTRA, parada: bool = False) -> tuple[bytes, str]:
    """(imagem, tipo) de como fica o pedido `r`; ver `imagem`."""
    return imagem(pasta, montagem.FORMATOS[r["formato"]], plano(pasta, r, cenas), trat, lado, parada)


def imagem(pasta: Path, fmt: montagem.Formato, p: montagem.Plano, trat: cor.Tratamento | None, lado: int = AMOSTRA,
           parada: bool = False, modo: str = "fixo") -> tuple[bytes, str]:
    """(imagem, tipo) da ilusão do plano `p`, dos quadros da triagem e com a cor da tela. Na virada e no planetinha, a
    câmera anda sobre quadros parados, a não ser que você peça a imagem `parada`."""
    from PIL import Image

    k = lado / max(fmt.largura, fmt.altura)
    f = replace(fmt, largura=round(fmt.largura * k / 2) * 2, altura=round(fmt.altura * k / 2) * 2)
    tipo, pv = p.ilusao["tipo"], montagem._enquadramentos(pasta, f, [p], modo)[0]
    arr, trats = pv["ilusao"], montagem.cores_dos_planos(pasta, [p], trat)[0]
    comp = ilusoes.compositor(arr, f.largura, f.altura, 1e6 if parada else GIRA_FPS)       # parada: sem borrão
    ims = []
    for q, lt, t, pq in zip(montagem.partes(p), comp.leituras, trats if p.faixas else [trats], pv["faixas"] or [None] * 2):
        im = _quadro(pasta, q.arquivo, round(q.inicio_fonte + q.dur_fonte / 2, 1))
        ims.append(_com_cor(_recortado(im, pq, q, lt, f) if lt.janela is None else lt.de_quadro(im, 1.0), t, q.gama, q.wb))
    b = io.BytesIO()
    if parada or tipo in ("ceu", "espelho"):
        Image.fromarray(comp(ims, 0, ilusoes.instante(arr, PARADA_EM) if tipo == "virada" else 0.0)[:, :, ::-1]).save(b, "JPEG", quality=88)
        return b.getvalue(), "image/jpeg"
    # na virada, só em volta da passagem; no planetinha, a volta vai e vem, para a amostra não dar tranco ao recomeçar
    n = round(GIRA_S * GIRA_FPS)
    ts = [(max(0.0, arr["em"] - 1.3) if tipo == "virada" else 0.0) + i / GIRA_FPS for i in range(n)]
    qs = [Image.fromarray(comp(ims, i, t)[:, :, ::-1]) for i, t in enumerate(ts)]
    if tipo == "planeta":
        qs += qs[-2:0:-1]
    qs[0].save(b, "WEBP", save_all=True, append_images=qs[1:], duration=round(1000 / GIRA_FPS), loop=0, quality=72, method=0)
    return b.getvalue(), "image/webp"


def _recortado(im: np.ndarray, pv: dict | None, q: montagem.Plano, lt: ilusoes.Leitura, fmt: montagem.Formato) -> np.ndarray:
    """O take de uma virada no recorte dele (o de sempre do plano)."""
    if g := (pv or {}).get("girado"):
        im = ilusoes._girada(im, g)
    h, w = im.shape[:2]
    jw, jh = min(1.0, h * fmt.largura / fmt.altura / w), min(1.0, w * fmt.altura / fmt.largura / h)
    x = vertical.posicao(pv, q.inicio_fonte + q.dur_fonte / 2) if jw < 1 and pv and pv.get("modo") not in (None, "nativo", "girado") else 0.5
    return ilusoes.ladrilho(im, [min(1 - jw, max(0.0, x - jw / 2)), (1 - jh) / 2, jw, jh], lt.w, lt.h)


# --------------------------------------------------------------------------- exportar

def arq_feitas(pasta: Path) -> Path:
    return projeto.dir_edicao(pasta) / "ilusoes.json"


def arq_previa(pasta: Path) -> Path:
    return projeto.dir_saida(pasta) / "planos" / "ilusao_previa.mp4"


def feitas(pasta: Path) -> list[dict]:
    """As já exportadas deste voo que ainda existem, da mais nova para a mais velha, mesmo se você as renomeou."""
    lista = (projeto.ler_json_ou_nada(arq_feitas(pasta)) or {}).get("feitas", [])
    if not lista:
        return []
    faltam = {f["id"] for f in lista if not Path(f["arquivo"]).is_file()}
    por_id = {}
    if faltam and midia.PASTA_FINAIS.is_dir():
        por_id = {i: a for a in midia.PASTA_FINAIS.rglob("*.mp4") if ".tmp" not in a.name and (i := finais.id_do_video(a)) in faltam}
    out = []
    for f in reversed(lista):
        arq = por_id.get(f["id"]) if f["id"] in faltam else Path(f["arquivo"])
        if arq:
            out.append({**f, "arquivo": str(arq)})
    return out


def _nome(pasta: Path, r: dict) -> str:
    fmt = montagem.FORMATOS[r["formato"]]
    sufixo = {"reels": "", "feed45": "_4x5", "quadrado": "_1x1", "youtube1080": "_16x9"}[fmt.nome]
    cs = r["cenas"][:1] if len(set(r["cenas"])) == 1 else r["cenas"]
    return f"{cor.slug(projeto.nome_do_voo(pasta))}_{SLUGS[r['tipo']]}_{'-'.join(cs)}{sufixo}"


def exportar(pasta: Path, pedido: dict, trat: cor.Tratamento | None, previa: bool = False, com_marca: bool = True,
             igualar: bool = True) -> Path:
    """Renderiza a ilusão: o arquivo final, ou (`previa`) uma versão rápida em 540p, para ver o movimento."""
    from . import progresso

    pasta = Path(pasta).resolve()
    midia.exigir_ffmpeg()
    cenas = _cenas(pasta)
    r = normalizar(pasta, pedido, cenas)
    fmt = montagem.FORMATOS[r["formato"]]
    if previa:
        k = 540 / min(fmt.largura, fmt.altura)
        fmt = replace(fmt, largura=round(fmt.largura * k / 2) * 2, altura=round(fmt.altura * k / 2) * 2)
        enc = midia.escolher_encoder("h264")
        q = (enc, midia.args_rapido(enc), midia.pix_fmt_encoder(enc))
    else:
        q = midia.args_entrega("reels" if fmt.recortado else fmt.perfil)
    p = plano(pasta, r, cenas, igualar=igualar)
    pv = montagem._enquadramentos(pasta, fmt, [p], "fixo")[0]
    trats = montagem.cores_dos_planos(pasta, [p], trat)[0]
    mc = marca.configurada(projeto.dir_saida(pasta) / "marca") if com_marca else None
    extras = [marca.filtro(mc, fmt.largura, fmt.altura, cor.escapar_caminho)] if mc else []
    sig = montagem.assinatura(pasta, p, fmt, pv, trats, q, {"marca": mc.assinatura()} if mc else None, None)
    destino = arq_previa(pasta)
    if not previa:
        pronta = next((f for f in feitas(pasta) if f.get("sig") == sig), None)
        if pronta:
            print(f"esta ilusão já estava pronta\nFINAL: {pronta['arquivo']}", flush=True)
            progresso.evento(1.0, "pronto")
            return Path(pronta["arquivo"])
        base, n = midia.PASTA_FINAIS / PASTA / f"{_nome(pasta, r)}.mp4", 2
        destino = base
        while destino.exists():
            destino, n = base.with_name(f"{base.stem}_v{n}.mp4"), n + 1
    destino.parent.mkdir(parents=True, exist_ok=True)
    pede = r["dur"] * (1e6 if previa else midia.ENTREGA["reels"]["maximo"] * 1e6 / 8)
    if (livre := midia.espaco_livre(destino.parent)) < pede + LIVRE_MIN:
        raise midia.ErroMidia(f"disco quase cheio: faltam {(pede + LIVRE_MIN - livre) / 1e6:.0f} MB para gravar o vídeo com folga")
    print(f"{ilusoes.TIPOS[r['tipo']].nome}: {montagem.nome_das_cenas(p)}, {p.dur_saida:.1f} s, {fmt.largura}x{fmt.altura}"
          + (" (prévia rápida)" if previa else "") + (f", cor: {trat.rotulo()}" if trat else ""), flush=True)
    progresso.evento(0.02, "planos")
    id_ = finais.novo_id()
    args = [*q[1], *([] if previa else ["-metadata", f"comment={finais.PREFIXO}{id_}"]), "-movflags", "+faststart"]
    tmp = destino.with_name(destino.stem + montagem.SUFIXO_TMP + ".mp4")
    try:
        montagem.renderizar_plano(pasta, p, fmt, pv, trats, tmp, extras, (q[0], args, q[2]), 1920 if previa else None,
                                  avisa=lambda f: progresso.evento(0.02 + 0.96 * f, "planos"))
        finais.trocar_arquivo(tmp, destino)
    except PermissionError:
        raise midia.ErroMidia(f"{destino.name} está aberto em outro programa: feche e tente de novo") from None
    finally:
        tmp.unlink(missing_ok=True)
    if not previa:
        lista = (projeto.ler_json_ou_nada(arq_feitas(pasta)) or {}).get("feitas", [])
        lista.append({"id": id_, "arquivo": str(destino), "sig": sig, "pedido": r, "cor": trat.rotulo() if trat else None,
                      "quando": datetime.now().isoformat(timespec="seconds")})
        projeto.gravar_json(arq_feitas(pasta), {"feitas": lista[-200:]})
    print(f"{'PRÉVIA' if previa else 'FINAL'}: {destino}", flush=True)
    progresso.evento(1.0, "pronto")
    return destino
