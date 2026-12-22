"""Prévia ao vivo: o storyboard como dados para o navegador tocar as versões leves dos takes (proxy.py) na
ordem, com a música por cima, sem renderizar nada (web/previa.js).

Tudo sai das mesmas funções e números do render (montagem.renderizar_montagem): o trecho de cada take, a
velocidade (câmera lenta, conform, speed ramp), o recorte 9:16 que anda com a cena (ou o take girado), o título, as legendas, a marca
d'água e o escurecimento do fim. A cor vai como uma tabela 3D por plano, feita passando uma imagem com todas as cores pela
própria `cor.cadeia_cor` (brilho e balanço de branco do plano, ajuste da cena, LUT e look); o escurecimento das bordas do look
dramático depende da posição no quadro e é aplicado à parte pela página. As vinhetas de abertura e encerramento
não tocam: a prévia só avisa que elas entram.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import threading
from collections import OrderedDict
from dataclasses import asdict
from pathlib import Path

import numpy as np

from . import (config, cor, faixas, girar, hiperlapse, legenda, marca, midia, montagem, proxy, revisao, ritmo, titulo, tracado,
               vertical)

TAM_TABELA = 25           # pontos por canal da tabela de cor (25³ ≈ 15 mil cores: 0,1 s para gerar)


# --------------------------------------------------------------------------- tabela de cor

# RGB (como o navegador decodifica o proxy, BT.709 faixa limitada) -> YUV
IDA = "scale=out_color_matrix=bt709:out_range=tv:flags=accurate_rnd+full_chroma_int,format=yuv444p"


def _cadeia_tabela(trat: cor.Tratamento | None, gama: float, wb) -> str:
    """RGB -> YUV -> a cadeia do render sem a vinheta -> RGB de novo."""
    volta = "scale=in_color_matrix=bt709:in_range=tv:out_range=pc:flags=accurate_rnd+full_chroma_int,format=rgb24"
    return f"{IDA},{cor.cadeia_cor(trat, gama, 'yuv444p', None, wb, vinheta=False)},{volta}"


def identidade(n: int = TAM_TABELA) -> np.ndarray:
    """Todas as cores da grade n³, na ordem da textura 3D (r varia mais rápido, depois g, depois b)."""
    v = np.round(np.arange(n) * 255 / (n - 1)).astype(np.uint8)
    b, g, r = np.meshgrid(v, v, v, indexing="ij")
    return np.stack([r, g, b], -1).reshape(-1, 3)


def passar(cores: np.ndarray, vf: str, saida: str = "rgb24") -> np.ndarray:
    """As cores (N, 3), em 8 ou 16 bits, passadas pelos filtros `vf` do ffmpeg."""
    entrada, prof = ("rgb24", np.uint8) if cores.dtype == np.uint8 else ("rgb48le", np.uint16)
    n = len(cores)
    w = next(k for k in range(int(n ** 0.5) + 1, n + 1) if n % k == 0)   # um retângulo sem sobra
    r = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-f", "rawvideo", "-pix_fmt", entrada, "-s", f"{w}x{n // w}",
                        "-i", "-", "-vf", vf, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", saida, "-"],
                       input=cores.astype(prof).tobytes(), capture_output=True)
    out = np.frombuffer(r.stdout, np.uint8 if saida == "rgb24" else np.uint16) if r.returncode == 0 else np.empty(0)
    if out.size != n * 3:
        raise midia.ErroMidia(f"falha na tabela de cor da prévia: {r.stderr.decode(errors='replace')[-300:]}")
    return out.reshape(-1, 3)


def tabela(trat: cor.Tratamento | None, gama: float = 1.0, wb=None, n: int = TAM_TABELA) -> bytes:
    """A tabela de cor (n³ x RGB, 8 bits) que leva a cor do proxy à cor do vídeo final."""
    ident = identidade(n)
    if trat is None and abs(gama - 1) < 1e-3 and cor.neutro(wb):
        return ident.tobytes()
    return passar(ident, _cadeia_tabela(trat, gama, wb)).tobytes()


def aplicar_tabela(rgb: np.ndarray, tab: bytes, n: int = TAM_TABELA) -> np.ndarray:
    """A tabela aplicada a uma imagem RGB 8 bits com interpolação trilinear (o que a placa de vídeo faz na
    página). Para os testes compararem a prévia com o render."""
    t = np.frombuffer(tab, np.uint8).reshape(n, n, n, 3).astype(np.float32)   # [b][g][r]
    x = rgb.astype(np.float32) * (n - 1) / 255
    i0 = np.clip(np.floor(x).astype(int), 0, n - 2)
    f = x - i0
    r0, g0, b0 = i0[..., 0], i0[..., 1], i0[..., 2]
    fr, fg, fb = f[..., 0:1], f[..., 1:2], f[..., 2:3]
    out = 0
    for db, wb_ in ((0, 1 - fb), (1, fb)):
        for dg, wg in ((0, 1 - fg), (1, fg)):
            for dr, wr in ((0, 1 - fr), (1, fr)):
                out = out + t[b0 + db, g0 + dg, r0 + dr] * wb_ * wg * wr
    return np.clip(np.round(out), 0, 255).astype(np.uint8)


# --------------------------------------------------------------------------- calibração do navegador

# O navegador não entrega o vídeo com os mesmos valores do ffmpeg: no Chrome desta máquina as sombras dos proxies
# saem clareadas (1 vira 10, 28 vira 40), sempre do mesmo jeito para cada valor. A página compara um quadro de
# um proxy com o mesmo quadro decodificado aqui e desfaz a diferença, por canal, antes da tabela de cor.

def quadro_rgb(video: Path, t: float) -> tuple[int, int, bytes]:
    """(largura, altura, RGB 8 bits) do quadro que está na tela no instante `t` (como o navegador escolhe: o
    último que começou até `t`), na conversão BT.709 do render."""
    info = midia.probe(video)
    r = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{max(0.0, t - 0.002):.4f}", "-i", str(video),
                        "-vf", "scale=in_color_matrix=bt709:in_range=tv:out_range=pc:flags=accurate_rnd+full_chroma_int,"
                        "format=rgb24", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True)
    w, h = info.largura_exib, info.altura_exib
    if r.returncode != 0 or len(r.stdout) != w * h * 3:
        raise midia.ErroMidia(f"falha ao ler o quadro de {video.name}: {r.stderr.decode(errors='replace')[-200:]}")
    return w, h, r.stdout


class _Tabelas:
    """As tabelas pedidas pela página, por chave (o servidor guarda as receitas; a tabela sai na hora)."""

    def __init__(self, maximo: int = 256):
        self._receitas: OrderedDict[str, tuple] = OrderedDict()
        self._prontas: OrderedDict[str, bytes] = OrderedDict()
        self._trava = threading.Lock()
        self.maximo = maximo

    def chave(self, trat: cor.Tratamento | None, gama: float, wb) -> str:
        lut = None
        if trat and trat.lut:
            st = trat.lut.stat()
            lut = [str(trat.lut), st.st_size, st.st_mtime_ns]
        # a vinheta não entra na tabela: ela é aplicada à parte. O ajuste da cena já tem a receita no nome
        desc = [asdict(trat) | {"lut": lut, "vinheta": 0} if trat else None, round(float(gama), 4),
                [round(float(v), 4) for v in wb] if not cor.neutro(wb) else None, TAM_TABELA]
        k = hashlib.sha1(json.dumps(desc, default=str).encode()).hexdigest()[:20]
        with self._trava:
            self._receitas[k] = (trat, gama, wb)
            self._receitas.move_to_end(k)
            while len(self._receitas) > self.maximo:
                self._receitas.popitem(last=False)
        return k

    def bytes(self, k: str) -> bytes | None:
        with self._trava:
            if k in self._prontas:
                self._prontas.move_to_end(k)
                return self._prontas[k]
            receita = self._receitas.get(k)
        if receita is None:
            return None
        dados = tabela(*receita)
        with self._trava:
            self._prontas[k] = dados
            while len(self._prontas) > 64:
                self._prontas.popitem(last=False)
        return dados


TABELAS = _Tabelas()


# --------------------------------------------------------------------------- título e marca

def _png_titulo(pasta: Path, modelo: str, w: int, h: int, texto: str, sub: str | None) -> Path:
    """O título num PNG transparente do tamanho do vídeo (_saida/previa), igual ao da capa."""
    fontes = [str(config.fonte(t)) for t in ("titulo", "texto", "fina")]
    k = hashlib.sha1(json.dumps([modelo, w, h, texto, sub, fontes]).encode()).hexdigest()[:16]
    destino = pasta / midia.PASTA_SAIDA / "previa" / f"titulo_{k}.png"
    if not destino.exists():
        destino.parent.mkdir(parents=True, exist_ok=True)
        for velho in destino.parent.glob("titulo_*.png"):   # um título por vez basta
            velho.unlink(missing_ok=True)
        tmp = destino.with_suffix(".tmp.png")
        titulo.camada(modelo, w, h, texto, sub).save(tmp)
        tmp.replace(destino)
    return destino


LADO_TELA = 960           # maior lado da prévia na página (web/previa.js)


class _Folhas:
    """As legendas pedidas pela página, por chave: a prévia abre na hora e cada folha de quadros é desenhada quando a
    página busca a imagem."""

    def __init__(self, maximo: int = 24):
        self._folhas: OrderedDict[str, legenda.Folha] = OrderedDict()
        self._png: dict[str, bytes] = {}
        self._trava = threading.Lock()
        self.maximo = maximo

    def folha(self, tr: legenda.Trecho, fps: float, w: int, h: int) -> tuple[str, legenda.Folha]:
        # o instante em que ela entra não muda os quadros: mexer num plano de antes não desenha tudo de novo
        desc = [legenda.VERSAO, tr.conteudo, tr.dur, tr.hora, tr.altura, legenda.arquivo_fonte(), round(fps, 4), w, h]
        k = hashlib.sha1(json.dumps(desc).encode()).hexdigest()[:20]
        with self._trava:
            f = self._folhas.get(k)
        f = f or legenda.Folha(tr, fps, w, h)
        with self._trava:
            self._folhas[k] = f
            self._folhas.move_to_end(k)
            while len(self._folhas) > self.maximo:
                self._png.pop(self._folhas.popitem(last=False)[0], None)
        return k, f

    def png(self, k: str) -> bytes | None:
        with self._trava:
            f, pronto = self._folhas.get(k), self._png.get(k)
        if f is None or pronto:
            return pronto
        dados = f.png()
        with self._trava:
            if k in self._folhas:
                self._png[k] = dados
        return dados


FOLHAS = _Folhas()


def _legendas(trechos: list[legenda.Trecho], fps: float, W: int, H: int) -> list[dict]:
    """Onde e quando cada legenda aparece, e que quadro da folha dela está na tela (`indices`, um por quadro do vídeo)."""
    esc = min(1.0, LADO_TELA / max(W, H))
    w, h = round(W * esc), round(H * esc)
    out = []
    for tr in trechos:
        k, f = FOLHAS.folha(tr, fps, w, h)
        out.append({"n": tr.n, "chave": k, "inicio": round(round(tr.inicio * fps) / fps, 4), "y": f.y, "w": w, "h": f.altura,
                    "tela": [w, h], "colunas": f.COLUNAS, "indices": f.indices})
    return out


def _rel(pasta: Path, arq: Path) -> str:
    return arq.resolve().relative_to(pasta).as_posix()


# --------------------------------------------------------------------------- as peças

def _recorte(fmt: montagem.Formato, info: midia.InfoVideo, pv: dict | None, p: montagem.Plano) -> dict:
    """Que pedaço do quadro do take vai para a tela, como em vertical.filtro_vertical e montagem._filtro_16x9:
    "faixa" = faixa vertical de largura `w` (fração) com o centro em `pontos` [[s do arquivo, x]]; "cobrir" =
    ampliar até cobrir o quadro e cortar o que sobra, centrado."""
    if fmt.recortado and not info.vertical:
        W, H = info.largura_exib, info.altura_exib
        w_rec = vertical.largura_recorte(W, H, fmt.largura, fmt.altura)
        pts = (pv or {}).get("pontos") or []
        if len(pts) < 2:
            pts = [[p.inicio_fonte, vertical.posicao(pv or {}, p.inicio_fonte)]]
        return {"tipo": "faixa", "w": round(w_rec / W, 5), "pontos": [[round(t, 3), round(x, 4)] for t, x in pts]}
    return {"tipo": "cobrir"}


def _recorte_junto(info: midia.InfoVideo, pv: dict | None, p: montagem.Plano) -> dict:
    """Numa faixa de 3 takes juntos, "cobrir"; de um take vertical com a tira escolhida, com o centro dela na altura em
    `pontos` [[s do arquivo, y]] (montagem._entrada_da_faixa)."""
    if not pv or not info.vertical:
        return {"tipo": "cobrir"}
    pts = pv.get("pontos") or []
    if len(pts) < 2:
        pts = [[p.inicio_fonte, vertical.posicao(pv, p.inicio_fonte)]]
    return {"tipo": "cobrir", "pontos": [[round(t, 3), round(x, 4)] for t, x in pts]}


def montar(pasta: Path, doc: dict, trat: cor.Tratamento | None, titulo_txt: str | None = None,
           subtitulo: str | None = None, modelo_titulo: str = "minimo", com_marca: bool = True,
           com_vinheta: bool = True, fade_final: float = 0.6, final_tracado: bool = False) -> dict:
    """O que a página precisa para tocar o storyboard `doc` como o vídeo final vai sair."""
    pasta = pasta.resolve()
    fmt = montagem.FORMATOS[doc["formato"]]
    planos = [montagem.plano_de(p) for p in doc["planos"]]
    hiperlapse.exigir_videos(pasta, [q.arquivo for p in planos for q in montagem.partes(p)])
    modo = doc.get("opcoes", {}).get("modo", "fixo")
    enq = montagem._enquadramentos(pasta, fmt, planos, modo)
    pecas, arquivos = [], []

    def peca(p: montagem.Plano, trat_p: cor.Tratamento | None, pv: dict | None, junto: bool = False) -> dict:
        # o take que entra girado (girar.py): largura e altura já giradas; quem desenha gira o quadro da versão leve
        g = (pv or {}).get("girado") or 0
        info = girar.info_girada(midia.probe(midia.caminho_take(pasta, p.arquivo)), g)
        arquivos.append(p.arquivo)
        px = proxy.pronto(pasta, p.arquivo)
        if px:
            proxy._usado(px)
        return {
            "n": p.n, "cena": p.cena, "arquivo": p.arquivo, "curto": midia.nome_curto(p.arquivo),
            "inicio": round(p.inicio_fonte, 4), "dur_fonte": round(p.dur_fonte, 4),
            "duracao": round(p.dur_saida, 4), "no_video": round(p.inicio_saida, 4),
            "fator": p.fator, "rampa": p.rampa, "zoom": p.zoom, "giro": p.giro, "papel": p.papel, "travado": p.travado,
            "orientacao": p.orientacao, "largura": info.largura_exib, "altura": info.altura_exib,
            "dur_arquivo": round(info.duracao, 3),
            "recorte": {**(_recorte_junto(info, pv, p) if junto else _recorte(fmt, info, pv, p)), **({"girar": g} if g else {})},
            "cor": TABELAS.chave(trat_p, p.gama, p.wb), "vinheta": round(cor.vinheta_de(trat_p), 4),
            "proxy": {"rel": _rel(pasta, px), "v": int(px.stat().st_mtime)} if px else None,
        }

    def ilusao(p: montagem.Plano, trats, pv: dict) -> dict:
        """A peça de uma ilusão: onde cada take entra (ilusoes.arranjo, com o ritmo da virada) e, se são dois, os dois em
        "faixas". Fora da virada, o take vai inteiro para a página, que tira dele os pedaços."""
        cada = []
        for k, (q, t) in enumerate(zip(montagem.partes(p), trats if p.faixas else [trats])):
            pq = (pv.get("faixas") or [None] * 2)[k]
            d = {**peca(q, t, pq), "faixa": k, "atraso": q.atraso, "duracao": round(q.tela or p.dur_saida, 4)}
            if p.ilusao["tipo"] != "virada":
                d["recorte"] = {"tipo": "inteiro"}
            cada.append(d)
        junto = {**cada[0], "duracao": round(p.dur_saida, 4), "ilusao": pv["ilusao"]}
        return {**{k: v for k, v in junto.items() if k not in ("faixa", "atraso")}, **({"faixas": cada} if p.faixas else {})}

    for p, pv, trat_p in zip(planos, enq, montagem.cores_dos_planos(pasta, planos, trat)):
        if p.ilusao:
            pecas.append(ilusao(p, trat_p, pv))
            continue
        if not p.faixas:
            pecas.append(peca(p, trat_p, pv))
            continue
        # 3 takes juntos: a peça é a do meio, com as três em "faixas", de cima para baixo, e onde cada uma fica (px)
        hs = faixas.alturas(fmt.altura)
        cada = [{**peca(q, t, pq, True), "faixa": k, "y": sum(hs[:k]), "h": hs[k]}
                for k, (q, pq, t) in enumerate(zip(montagem.partes(p), (pv or {}).get("faixas") or [None] * faixas.QUANTAS,
                                                   trat_p))]
        pecas.append({**{k: v for k, v in cada[faixas.MEIO].items() if k not in ("faixa", "y", "h")}, "faixas": cada})
    dur = float(doc["duracao"])
    W, H = fmt.largura, fmt.altura
    tit = None
    modelo = modelo_titulo if modelo_titulo in titulo.MODELOS else "minimo"
    if titulo_txt and modelo != "aviao":      # o avião vem com as legendas, quadro a quadro
        jn = titulo.janela(modelo)
        png = _png_titulo(pasta, modelo, W, H, titulo_txt, subtitulo or None)
        tit = {"rel": _rel(pasta, png), "inicio": jn.inicio, "fim": jn.fim, "fade": jn.fade}
    mc = None
    m_ = marca.configurada(pasta / midia.PASTA_SAIDA / "marca") if com_marca else None
    if m_:
        x, y, w, h = marca.geometria(m_, W, H)
        mc = {"rel": _rel(pasta, m_.png), "x": x, "y": y, "w": w, "h": h, "opacidade": m_.opacidade}
    num, den = montagem.fps_de(doc)
    trechos, _ = legenda.do_video(pasta, doc["planos"], dur, titulo_txt, subtitulo, modelo)
    vinhetas = {k: round(v.duracao, 2) for k, v in marca.configuradas(montagem.fps_de(doc), W, H).items()} \
        if com_vinheta else {}
    if final_tracado:                          # no lugar da vinheta de encerramento, como em montagem
        vinhetas.pop("encerramento", None)
        vinhetas["tracado"] = tracado.Filme.DUR
    fade_a = ritmo.fade_audio((doc.get("trecho") or {}).get("final"), dur)
    return {
        "formato": fmt.nome, "saida": [W, H], "duracao": round(dur, 3), "fps": doc.get("fps"),
        "versao": doc.get("versao_montagem", 1), "planejado_em": doc.get("planejado_em"),
        "musica": {"caminho": doc["musica"], "inicio": float(doc["musica_inicio"]), "fade": round(fade_a, 3)},
        "pecas": pecas, "faltam": [a for a in dict.fromkeys(arquivos) if proxy.pronto(pasta, a) is None],
        "tabela_n": TAM_TABELA, "fade_final": float(fade_final),
        "titulo": tit, "marca": mc, "vinhetas": vinhetas, "legendas": _legendas(trechos, num / den, W, H), "fps_v": num / den,
        "conferencia": revisao.antes(pasta, doc, titulo_txt, subtitulo, modelo_titulo, vinhetas),
    }
