"""Takes soltos: um arquivo por cena selecionada, para entregar ou montar à mão.

qualidade:
  original   o trecho copiado do arquivo do drone, sem recodificar: mesma imagem, mesma cor, mesmo tamanho por segundo.
             Look, LUT, ajustes de cor e recorte não entram
  4k         com cor e enquadramento, em H.265 de 10 bits, até 4K (nunca maior que o original)
  1080       com cor e enquadramento, em H.264 1080p (padrão da linha de comando)

formato:
  original   cada take na sua orientação   (padrão)
  vertical   tudo em 9:16 (horizontais recortados pelo plano da etapa 3, ou girados inteiros quando a câmera olhou
             reto para baixo; não vale na qualidade original)
  horizontal tudo em 16:9: as horizontais e as verticais com a câmera reta para baixo, giradas inteiras (estas não
             na qualidade original, que não recodifica)

Cada arquivo leva o nome do voo e o número da cena ("Paraty 047.mp4" é a c047). O que já foi exportado fica anotado em
_edicao/takes.json: exportar de novo só refaz o que mudou, e um arquivo que não é nosso nunca é substituído.
"""
from __future__ import annotations

import hashlib
import os
import sys
import time
from dataclasses import dataclass, replace
from fractions import Fraction
from pathlib import Path

from . import cor, cor_cena, girar, hiperlapse, midia, montagem, perfil_cor, progresso, projeto, recortes, vertical
from .cor_preview import balanco_branco, carregar_triagem, gamas_normalizacao

QUALIDADES = ("original", "4k", "1080")
PASTA = "takes"              # dentro da _saida, se você não escolher outro lugar
MBPS = {"4k": 60, "1080": 30}   # folga para calcular o espaço (o normal é uns 35 e 20)
RESERVA = 1.0e9              # bytes que ficam livres no disco


def arq_feitos(pasta: Path) -> Path:
    """{"pastas": {pasta de destino: {arquivo: assinatura}}, "ultima": pasta}"""
    return projeto.dir_edicao(pasta) / "takes.json"


# --------------------------------------------------------------------------- o que exportar

def escolher_cenas(pasta: Path, doc: dict, formato: str, ids: list[str] | None = None,
                   recorte: str | None = None, gira: bool = True) -> list[dict]:
    """`ids`: só essas cenas; `recorte`: as cenas do recorte (sem as ⛔); sem nenhum dos dois, as selecionadas na
    triagem. No 16:9 (`formato` horizontal), as horizontais e, com `gira`, as verticais que entram giradas (girar.py)."""
    if recorte and not ids:
        rec = recortes.carregar(pasta, recorte)
        ids = [c["id"] for c in recortes.cenas_do_recorte(rec, doc["cenas"]) if not c.get("nunca")]
        if not ids:
            raise midia.ErroMidia(f"o recorte '{rec.get('nome', recorte)}' não tem cenas")
    cenas = [c for c in doc["cenas"] if (c["id"] in ids if ids else c["selecionada"])]
    if formato == "horizontal":
        planos_v = vertical.carregar_planos(projeto.arq_enquadramento(pasta)) if gira else {}
        cenas = [c for c in cenas if c["orientacao"] == "horizontal"
                 or (gira and girar.para(c, vertical.plano_da_cena(planos_v, c), "horizontal"))]
    if not cenas:
        raise midia.ErroMidia("nenhuma cena para exportar")
    return cenas


def _com_video(pasta: Path, cenas: list[dict]) -> tuple[list[dict], list[str]]:
    """(cenas com o vídeo na pasta, arquivos que não estão mais lá). Um hiperlapse é refeito das fotos."""
    faltam = {a for a in {c["arquivo"] for c in cenas} if not (pasta / a).exists()}
    ok = [c for c in cenas if c["arquivo"] not in faltam]
    if not ok:
        raise midia.ErroMidia("os vídeos originais destas cenas não estão mais na pasta do voo")
    return ok, sorted(faltam)


def nome_padrao(pasta: Path, recorte: str | None = None) -> str:
    nome = projeto.nome_do_voo(pasta)
    return f"{nome} {recortes.carregar(pasta, recorte).get('nome') or recorte}" if recorte else nome


def pasta_de_saida(pasta: Path, qualidade: str, formato: str, rotulo_cor: str, recorte: str | None,
                   destino: Path | None, nome: str) -> Path:
    """Uma pasta por jeito de exportar, para a versão com cor não substituir a original."""
    if destino is None:
        base = "qualidade-original" if qualidade == "original" else \
            f"{formato}_{'4k_' if qualidade == '4k' else ''}{cor.slug(rotulo_cor)}"
        return projeto.dir_saida(pasta) / PASTA / ((f"{recorte}_" if recorte else "") + base)
    jeito = "qualidade original" if qualidade == "original" else \
        f"{'4K' if qualidade == '4k' else '1080p'} {rotulo_cor}" + (" 9x16" if formato == "vertical" else "")
    return destino / midia.nome_de_arquivo(f"{nome} - {jeito}", 140)


def _bytes_da_cena(pasta: Path, c: dict, qualidade: str) -> float:
    dur = float(c["duracao"])
    if qualidade != "original":
        return dur * MBPS[qualidade] * 1e6 / 8
    try:  # a cópia leva até 1 s a mais, do quadro-chave anterior
        return (dur + 1) * midia.bytes_por_segundo(midia.probe(midia.caminho_take(pasta, c["arquivo"])))
    except (midia.ErroMidia, OSError):
        return (dur + 1) * 90e6 / 8


def estimar(pasta: Path, qualidade: str, formato: str, recorte: str | None = None,
            destino: Path | None = None) -> dict:
    """Quantos takes, quanto tempo e quanto espaço, para a tela mostrar antes de exportar."""
    cenas, faltam = _com_video(pasta, escolher_cenas(pasta, carregar_triagem(pasta), formato, None, recorte,
                                                     qualidade != "original"))
    return {"takes": len(cenas), "sem_video": len(faltam), "duracao_s": round(sum(float(c["duracao"]) for c in cenas), 1),
            "gb": round(sum(_bytes_da_cena(pasta, c, qualidade) for c in cenas) / 1e9, 1),
            "livre_gb": round(midia.espaco_livre(destino or pasta) / 1e9, 1), "reserva_gb": RESERVA / 1e9}


# --------------------------------------------------------------------------- um take

@dataclass
class Take:
    cena: dict
    nome: str
    sig: str
    gravar: object   # função(destino)


def _fps_do_take(info: midia.InfoVideo) -> tuple[int, int]:
    """O fps do original: um take solto não precisa casar com os outros."""
    f = Fraction(info.fps).limit_denominator(1001)
    return (f.numerator, f.denominator) if f > 0 else (montagem.FPS_NUM, montagem.FPS_DEN)


def _tamanho_4k(fmt: montagem.Formato, info: midia.InfoVideo, em_916: bool) -> montagem.Formato:
    """O formato em 4K, ou no tamanho do original se ele for menor. Um horizontal recortado em 9:16 só tem 1215
    pixels de largura: fica em 1080x1920."""
    if em_916 and not info.vertical:
        return fmt
    larg, alt = (2160, 3840) if em_916 else (3840, 2160)
    k = min(1.0, info.largura_exib / larg, info.altura_exib / alt)
    if k * larg <= fmt.largura:
        return fmt
    return replace(fmt, largura=round(larg * k / 2) * 2, altura=round(alt * k / 2) * 2)


def _copia(pasta: Path, c: dict, nome: str) -> Take:
    origem = midia.caminho_take(pasta, c["arquivo"])
    st = origem.stat()
    ini, dur = float(c["inicio"]), float(c["duracao"])
    sig = hashlib.sha1(f"copia1|{c['arquivo']}|{st.st_size}|{int(st.st_mtime)}|{ini:.3f}|{dur:.3f}".encode()).hexdigest()
    return Take(c, nome, sig, lambda destino: midia.copiar_trecho(origem, destino, ini, dur))


def _com_cor(pasta: Path, cenas: list[dict], doc: dict, nomes: list[str], qualidade: str, formato: str,
             trat: cor.Tratamento | None, normalizar: bool) -> list[Take]:
    if qualidade == "4k":  # H.264 em 4K fica enorme
        enc = midia.escolher_encoder("hevc")
        # um quadro por vez no encoder da Intel: 1,35 GB de memória por take em vez de 1,76, no mesmo tempo
        q = (enc, midia.args_encoder(enc, 20) + (["-async_depth", "1"] if enc.endswith("_qsv") else []),
             midia.pix_fmt_encoder(enc, 10))
    else:
        enc = midia.escolher_encoder("h264")
        q = (enc, midia.args_encoder(enc, 18), midia.pix_fmt_encoder(enc))
    planos_v = vertical.carregar_planos(projeto.arq_enquadramento(pasta))
    cores = cor_cena.ler(pasta)
    cache = pasta / midia.PASTA_SAIDA / "triagem" / "cache"
    gamas = gamas_normalizacao(doc["cenas"]) if normalizar else {}
    wbs = balanco_branco(doc["cenas"], cache) if normalizar else {}
    out = []
    for k, (c, nome) in enumerate(zip(cenas, nomes), 1):
        info = midia.probe(midia.caminho_take(pasta, c["arquivo"]))
        fps = _fps_do_take(info)
        quadros = round(c["duracao"] * fps[0] / fps[1])
        p = montagem.Plano(n=k, cena=c["id"], arquivo=c["arquivo"], orientacao=c["orientacao"], nota=c["nota"],
                           inicio_fonte=c["inicio"], dur_fonte=c["duracao"], dur_saida=quadros * fps[1] / fps[0],
                           quadros=quadros, inicio_saida=0.0, musica_inicio=0.0, velocidade="1x",
                           gama=round(gamas.get(c["id"], 1.0), 4), wb=wbs.get(c["id"]))
        deita = formato == "horizontal" and c["orientacao"] == "vertical"   # só as que giram chegam aqui
        em_916 = not deita and (formato == "vertical" or c["orientacao"] == "vertical")
        fmt = montagem.FORMATOS["reels" if em_916 else "youtube1080"]
        pv = None
        # na orientação dela (formato original) nunca gira; senão, a câmera para baixo entra girada e inteira: o horizontal
        # no 9:16 (no 4K, 2160x3840 de verdade) e o vertical no 16:9
        g = girar.para(c, vertical.plano_da_cena(planos_v, c), "vertical" if em_916 else "horizontal")
        if g:
            pv = {"modo": "girado", "girado": g}
        elif em_916:
            pv = vertical.plano_completo(planos_v, c, info, cache)
        if qualidade == "4k":
            fmt = _tamanho_4k(fmt, girar.info_girada(info, g), em_916)
        trat_c = cor_cena.tratamento(trat, cor_cena.da_cena(cores, c))
        sig = montagem.assinatura(pasta, p, fmt, pv, trat_c, q, None, None, fps)

        def gravar(destino, p=p, fmt=fmt, pv=pv, trat_c=trat_c, fps=fps):
            montagem.renderizar_plano(pasta, p, fmt, pv, trat_c, destino, [], q, fps=fps)

        out.append(Take(c, nome, sig, gravar))
    return out


def _livre(destino_dir: Path, nome: str, nossos: dict) -> str:
    """O nome do take, com (2), (3)… se já há ali um arquivo que não saiu daqui."""
    base, k = Path(nome).stem, 2
    while nome not in nossos and (destino_dir / nome).exists():
        nome, k = f"{base} ({k}).mp4", k + 1
    return nome


# --------------------------------------------------------------------------- comando

def executar(pasta: Path, formato: str, ids: list[str] | None, trat: cor.Tratamento | None, qualidade: str = "1080",
             normalizar: bool = True, recorte: str | None = None, destino: Path | None = None,
             nome: str | None = None) -> Path:
    """Exporta as cenas (ver `escolher_cenas`) para `destino`, numa pasta com o nome do voo, ou para _saida/takes."""
    pasta = pasta.resolve()
    midia.exigir_ffmpeg()
    if qualidade not in QUALIDADES:
        raise midia.ErroMidia(f"qualidade '{qualidade}' não existe. Opções: {', '.join(QUALIDADES)}")
    if qualidade == "original" and formato == "vertical":
        raise midia.ErroMidia("a qualidade original não recorta os horizontais: escolha 4K ou 1080p para tudo em 9:16")
    doc = carregar_triagem(pasta)
    cenas, faltam = _com_video(pasta, escolher_cenas(pasta, doc, formato, ids, recorte, qualidade != "original"))
    if faltam:
        print(f"AVISO: {len(faltam)} vídeo(s) não estão mais na pasta do voo, e as cenas deles ficam de fora: "
              + ", ".join(midia.nome_curto(a) for a in faltam[:8]) + ("…" if len(faltam) > 8 else ""), file=sys.stderr)
    if destino is not None:
        destino = Path(destino)
        if not destino.is_absolute() or not Path(destino.anchor).exists():
            raise midia.ErroMidia(f"não achei a pasta de destino {destino} (o HD está ligado?)")
        destino = destino.resolve()
    nome = midia.nome_de_arquivo(nome or "", 60) or midia.nome_de_arquivo(nome_padrao(pasta, recorte), 60)
    rotulo_cor = trat.rotulo() if trat else "sem cor"
    destino_dir = pasta_de_saida(pasta, qualidade, formato, rotulo_cor, recorte, destino, nome)
    destino_dir.mkdir(parents=True, exist_ok=True)

    hiperlapse.refazer_faltando(pasta, [c["arquivo"] for c in cenas])
    registro = projeto.ler_json_ou_nada(arq_feitos(pasta)) or {}
    # a pasta dentro do voo é anotada sem o caminho dele: o voo pode mudar de lugar
    chave = f"{PASTA}/{destino_dir.name}" if destino is None else str(destino_dir)
    feitos = registro.setdefault("pastas", {}).setdefault(chave, {})
    registro["ultima"] = chave
    nomes = [_livre(destino_dir, f"{nome} {c['id'].removeprefix('c')}.mp4", feitos) for c in cenas]
    if qualidade == "original":
        lista = [_copia(pasta, c, n) for c, n in zip(cenas, nomes)]
        _avisar_log(pasta, cenas)
    else:
        lista = _com_cor(pasta, cenas, doc, nomes, qualidade, formato, trat, normalizar)

    def pronto(t: Take) -> bool:
        arq = destino_dir / t.nome
        return feitos.get(t.nome) == t.sig and arq.is_file() and arq.stat().st_size > 0

    fazer = [t for t in lista if not pronto(t)]
    estimado = sum(_bytes_da_cena(pasta, t.cena, qualidade) for t in fazer)
    livre = midia.espaco_livre(destino_dir)
    if estimado > livre - RESERVA:
        raise midia.ErroMidia(f"espaço insuficiente em {destino_dir.anchor}: ~{estimado / 1e9:.1f} GB estimados, "
                              f"{livre / 1e9:.1f} GB livres (1 GB fica de reserva). Escolha outra pasta de destino, "
                              "ou exporte menos cenas com um recorte")
    total = sum(c["duracao"] for c in cenas)
    como = "sem recodificar, na cor original" if qualidade == "original" else f"cor: {rotulo_cor}"
    print(f"exportando {len(cenas)} takes ({total:.0f}s, ~{estimado / 1e9:.1f} GB) em {destino_dir}, {como}")
    t0 = time.time()
    for k, t in enumerate(lista, 1):
        arq = destino_dir / t.nome
        if t not in fazer:
            print(f"  [{k:>2}/{len(lista)}] {t.nome}  já exportado", flush=True)
        else:
            tp = time.time()
            tmp = arq.with_name(arq.stem + montagem.SUFIXO_TMP + ".mp4")
            try:
                t.gravar(tmp)
                projeto.em_uso(lambda: os.replace(tmp, arq))
            except PermissionError:
                raise midia.ErroMidia(f"{t.nome} está aberto em outro programa: feche e exporte de novo") from None
            finally:
                tmp.unlink(missing_ok=True)
            feitos[t.nome] = t.sig
            projeto.gravar_json(arq_feitos(pasta), registro)
            print(f"  [{k:>2}/{len(lista)}] {t.nome}  {t.cena['duracao']:5.1f}s  ({time.time() - tp:.0f}s)", flush=True)
        progresso.evento(k / len(lista), "takes", feitos=k, total=len(lista))
    projeto.gravar_json(arq_feitos(pasta), registro)

    agora = {t.nome for t in lista}
    sobras = sorted(n for n in feitos if n not in agora and (destino_dir / n).is_file())
    if sobras:
        print(f"AVISO: {len(sobras)} take(s) de uma exportação anterior continuam na pasta: {', '.join(sobras[:5])}"
              + ("…" if len(sobras) > 5 else ""), file=sys.stderr)
    prontos = len(lista) - len(fazer)
    print(f"takes em {destino_dir}  ({time.time() - t0:.0f}s"
          + (f"; {prontos} já estavam prontos e iguais" if prontos else "") + ")")
    return destino_dir


def _avisar_log(pasta: Path, cenas: list[dict]) -> None:
    """D-Log M e HLG sem conversão ficam lavados na tela de quem recebe."""
    nomes = {"dlogm": "D-Log M", "hlg": "HLG"}
    perfis = {perfil_cor.de(midia.probe(midia.caminho_take(pasta, a))) for a in sorted({c["arquivo"] for c in cenas})}
    for p in sorted(perfis & set(nomes)):
        print(f"AVISO: há takes em {nomes[p]}, que na qualidade original saem sem conversão (com a cor lavada). Para "
              "entregar com cor pronta, exporte em 4K", file=sys.stderr)


def ultima_pasta(pasta: Path) -> Path | None:
    """Onde ficaram os últimos takes exportados (para abrir no Explorer)."""
    ultima = (projeto.ler_json_ou_nada(arq_feitos(pasta)) or {}).get("ultima")
    if not ultima:
        return None
    p = Path(ultima)
    p = p if p.is_absolute() else projeto.dir_saida(pasta) / p
    return p if p.is_dir() else None
