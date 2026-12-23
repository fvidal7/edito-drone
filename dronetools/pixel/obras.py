"""As cenas em pixel art de um voo: criar a partir de um quadro, guardar as marcas, mostrar e exportar.

Cada uma é um arquivo em <pasta>\\_edicao\\pixel\\<id>.json (de que take e instante veio, o que foi marcado e o que já foi
exportado). O quadro fica em _saida\\pixel e é refeito do take quando falta. O vídeo e o GIF vão para a subpasta "pixel art"
dos vídeos prontos.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import re
import subprocess
import threading
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image

from .. import cor, finais, girar, marca, midia, progresso, projeto
from . import marcas
from .base import FPS, H, W, Z, byte
from .motor import Cena

PASTA = "pixel art"                 # dentro da pasta de vídeos prontos
VERSAO = 1                          # muda o desenho do motor = muda a assinatura do que já foi exportado
LARG, ALT = W * Z, H * Z            # 1080x1920
ZOOM_GIF = 3
LIVRE_MIN = 300e6
_ID = re.compile(r"[a-z0-9]{12}")
_trava = threading.Lock()
_montadas: OrderedDict[str, Cena] = OrderedDict()


# --------------------------------------------------------------------------- arquivos

def _arq(pasta: Path, id_: str) -> Path:
    if not _ID.fullmatch(str(id_)):
        raise midia.ErroMidia("cena de pixel art inválida")
    return projeto.dir_edicao(pasta) / "pixel" / f"{id_}.json"


def ler(pasta: Path, id_: str) -> dict:
    doc = projeto.ler_json_ou_nada(_arq(pasta, id_))
    if not doc:
        raise midia.ErroMidia("esta cena de pixel art não existe mais")
    return doc


def listar(pasta: Path) -> list[dict]:
    """As do voo, da mexida por último para a mais antiga."""
    base = projeto.dir_edicao(pasta) / "pixel"
    docs = [d for f in base.glob("*.json") if _ID.fullmatch(f.stem) and (d := projeto.ler_json_ou_nada(f))] if base.is_dir() else []
    return sorted(docs, key=lambda d: d.get("mexido", ""), reverse=True)


def _agora() -> str:
    return datetime.now().isoformat(timespec="seconds")


def criar(pasta: Path, arquivo: str, t: float, giro: int = 0, x: float = 0.5, nome: str = "") -> dict:
    """Uma cena nova do quadro em `t` s do take. Take deitado: recortado em pé em volta de `x` (0 a 1) ou, com `giro`
    (90 ou -90), girado inteiro."""
    info = midia.probe(midia.caminho_take(pasta, arquivo))
    doc = {"id": finais.novo_id(), "nome": _nome(nome) or midia.nome_curto(arquivo).lstrip("#"), "arquivo": arquivo,
           "t": round(min(max(0.0, float(t)), max(0.0, info.duracao - 0.2)), 2), "girar": girar.normalizar(giro),
           "x": round(min(1.0, max(0.0, float(x))), 4), "marcas": [], "ajustes": marcas.ajustes_validos(None), "criado": _agora(),
           "mexido": _agora(), "feitas": []}
    foto(pasta, doc)
    projeto.gravar_json(_arq(pasta, doc["id"]), doc, compacto=True)
    return doc


def _nome(txt) -> str:
    return re.sub(r"\s+", " ", str(txt or "")).strip()[:60]


def salvar(pasta: Path, id_: str, mudancas: dict) -> dict:
    with _trava:
        doc = ler(pasta, id_)
        if "marcas" in mudancas:
            doc["marcas"] = marcas.normalizar(mudancas["marcas"])
        if "ajustes" in mudancas:
            doc["ajustes"] = marcas.ajustes_validos(mudancas["ajustes"])
        if _nome(mudancas.get("nome")):
            doc["nome"] = _nome(mudancas["nome"])
        doc["mexido"] = _agora()
        projeto.gravar_json(_arq(pasta, id_), doc, compacto=True)
    return doc


def apagar(pasta: Path, id_: str) -> None:
    """Tira a cena e o quadro dela. Os vídeos já exportados ficam."""
    arq = _arq(pasta, id_)
    projeto.em_uso(lambda: arq.unlink(missing_ok=True))
    for f in (arq_foto(pasta, id_), arq_mini(pasta, id_)):
        f.unlink(missing_ok=True)


def arq_foto(pasta: Path, id_: str) -> Path:
    return projeto.dir_saida(pasta) / "pixel" / f"{id_}.jpg"


def arq_mini(pasta: Path, id_: str) -> Path:
    return projeto.dir_saida(pasta) / "pixel" / f"{id_}_mini.png"


def foto(pasta: Path, doc: dict) -> Path:
    """O quadro em pé (1080x1920) sobre o qual a cena é marcada; refeito do take se a _saida foi apagada."""
    destino = arq_foto(pasta, doc["id"])
    if destino.is_file():
        return destino
    from .. import cor_preview

    take = midia.caminho_take(pasta, doc["arquivo"])
    if not take.is_file():
        raise midia.ErroMidia(f"o take {doc['arquivo']} não está mais na pasta do voo, e o quadro desta cena vem dele")
    info = midia.probe(take)
    deitado = info.largura_exib > info.altura_exib
    altura = info.altura_exib if deitado and not doc["girar"] else round(info.altura_exib * min(1.0, 2160 / info.altura_exib) / 2) * 2
    im = em_pe(cor_preview._quadro(info, doc["t"], None, altura), doc["girar"], doc["x"])
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_suffix(f".{threading.get_ident()}.tmp")
    im.save(tmp, "JPEG", quality=94, subsampling=0)
    projeto.em_uso(lambda: tmp.replace(destino))
    return destino


def em_pe(im: Image.Image, giro: int, x: float) -> Image.Image:
    if giro:
        im = im.transpose(Image.Transpose.ROTATE_270 if giro > 0 else Image.Transpose.ROTATE_90)
    w, h = im.size
    lw, lh = min(w, round(h * LARG / ALT)), min(h, round(w * ALT / LARG))
    x0, y0 = round((w - lw) * x), round((h - lh) / 2)
    return im.crop((x0, y0, x0 + lw, y0 + lh)).resize((LARG, ALT), Image.LANCZOS)


# --------------------------------------------------------------------------- mostrar

def _montar(pasta: Path, doc: dict) -> Cena:
    """A cena pronta para pintar; as duas últimas ficam na memória, para a tela pedir quadro atrás de quadro."""
    arq = foto(pasta, doc)
    dados = marcas.cena(doc["marcas"], doc["ajustes"], doc["nome"])
    chave = hashlib.sha1(json.dumps([str(arq), arq.stat().st_mtime_ns, {**dados, "nome": ""}]).encode()).hexdigest()
    c = _montadas.pop(chave, None) or Cena(dados, arq)
    _montadas[chave] = c
    while len(_montadas) > 2:
        _montadas.popitem(last=False)
    return c


def amostra(pasta: Path, id_: str, lista=None, ajustes=None, n: int = 0, quantos: int = 1) -> bytes:
    """PNG com `quantos` quadros do loop a partir do `n`, um embaixo do outro, no tamanho da grade (a tela amplia)."""
    doc = ler(pasta, id_)
    if lista is not None:
        doc["marcas"] = lista
    if ajustes is not None:
        doc["ajustes"] = ajustes
    quantos = min(24, max(1, int(quantos)))
    with _trava:
        c = _montar(pasta, doc)
        q = np.concatenate([byte(c.frame(int(n) + i)) for i in range(quantos)])
    b = io.BytesIO()
    Image.fromarray(q).save(b, "PNG", compress_level=1)
    if quantos == 1:
        try:
            arq_mini(pasta, id_).write_bytes(b.getvalue())
        except OSError:
            pass
    return b.getvalue()


# --------------------------------------------------------------------------- exportar

def feitas(doc: dict) -> list[dict]:
    """Os vídeos desta cena que ainda existem, do mais novo ao mais velho, mesmo se você os renomeou."""
    lista = doc.get("feitas") or []
    faltam = {f["id"] for f in lista if not Path(f["arquivo"]).is_file()}
    achados = {}
    if faltam and midia.PASTA_FINAIS.is_dir():
        achados = {i: a for a in midia.PASTA_FINAIS.rglob("*.mp4") if ".tmp" not in a.name and (i := finais.id_do_video(a)) in faltam}
    out = []
    for f in reversed(lista):
        arq = achados.get(f["id"]) if f["id"] in faltam else Path(f["arquivo"])
        if arq:
            gif = Path(f["gif"]) if f.get("gif") else None
            out.append({**f, "arquivo": str(arq), "gif": str(gif) if gif and gif.is_file() else None})
    return out


def _gravar_video(quadros, total: int, destino: Path, extras: list[str], id_: str) -> None:
    """Quadros RGB da grade -> MP4 de 1080x1920 a 30 q/s, BT.709. Ampliar repetindo o pixel mantém a borda dura."""
    vf = f"scale={LARG}:{ALT}:flags=neighbor:out_color_matrix=bt709:out_range=tv,setsar=1,fps=30,format=yuv420p" + "".join(extras)
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
                          "-i", "-", "-vf", vf + ",format=yuv420p", *midia.args_encoder("libx264", 18), "-metadata",
                          f"comment={finais.PREFIXO}{id_}", "-movflags", "+faststart", str(destino)],
                         stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        for i, q in enumerate(quadros):
            p.stdin.write(q.tobytes())
            progresso.evento(0.04 + 0.8 * (i + 1) / total, "desenhando")
        p.stdin.close()
        erro = p.stderr.read().decode(errors="replace")
        if p.wait() != 0:
            raise midia.ErroMidia(f"não consegui gravar o vídeo: {erro[-400:]}")
    except BaseException as e:
        p.kill()
        p.wait()
        if isinstance(e, OSError):
            raise midia.ErroMidia(f"não consegui gravar o vídeo: {e}") from e
        raise
    finally:
        p.stderr.close()


def _gravar_gif(quadros: list[np.ndarray], destino: Path) -> None:
    n = len(quadros)
    pal = Image.fromarray(np.concatenate(quadros[::max(1, n // 5)])).quantize(256, Image.MEDIANCUT, dither=0)
    g = [Image.fromarray(x).quantize(palette=pal, dither=0).resize((W * ZOOM_GIF, H * ZOOM_GIF), 0) for x in quadros]
    g[0].save(destino, "GIF", save_all=True, append_images=g[1:], duration=([80, 80, 90] * (n // 3 + 1))[:n], loop=0)


def exportar(pasta: Path, id_: str, com_marca: bool = True, com_gif: bool = True) -> Path:
    """O loop em MP4 (1080x1920, 12 s, sem som) e, se pedido, em GIF."""
    pasta = Path(pasta).resolve()
    midia.exigir_ffmpeg()
    doc = ler(pasta, id_)
    if not marcas.normalizar(doc["marcas"]):
        raise midia.ErroMidia("esta cena ainda não tem nada marcado: marque pelo menos a água ou a mata")
    dados = marcas.cena(doc["marcas"], doc["ajustes"], doc["nome"])
    mc = marca.configurada(projeto.dir_saida(pasta) / "marca") if com_marca else None
    quadro = foto(pasta, doc)
    sig = hashlib.sha1(json.dumps([VERSAO, {**dados, "nome": ""}, hashlib.sha1(quadro.read_bytes()).hexdigest(),
                                   mc.assinatura() if mc else None]).encode()).hexdigest()
    pronta = next((f for f in feitas(doc) if f.get("sig") == sig and (f["gif"] or not com_gif)), None)
    if pronta:
        print(f"esta cena já estava pronta\nFINAL: {pronta['arquivo']}", flush=True)
        progresso.evento(1.0, "pronto")
        return Path(pronta["arquivo"])
    base = midia.PASTA_FINAIS / PASTA / f"{cor.slug(projeto.nome_do_voo(pasta))}_pixel_{cor.slug(doc['nome']) or id_}.mp4"
    destino, n = base, 2
    while destino.exists() or destino.with_suffix(".gif").exists():
        destino, n = base.with_name(f"{base.stem}_v{n}.mp4"), n + 1
    destino.parent.mkdir(parents=True, exist_ok=True)
    for resto in destino.parent.glob("*_pixel_*.tmp.*"):              # de uma exportação cancelada no meio
        with contextlib.suppress(OSError):
            resto.unlink()
    if (livre := midia.espaco_livre(destino.parent)) < LIVRE_MIN:
        raise midia.ErroMidia(f"disco quase cheio: libere pelo menos {(LIVRE_MIN - livre) / 1e6:.0f} MB para gravar com folga")
    print(f"Pixel art: {doc['nome']}, {len(doc['marcas'])} marcas, {dados['quadros'] / FPS:.0f} s, {LARG}x{ALT}", flush=True)
    progresso.evento(0.01, "desenhando")
    c, vid, guardados = Cena(dados, quadro), finais.novo_id(), []

    def desenha():
        for i in range(c.N):
            q = byte(c.frame(i))
            if com_gif:
                guardados.append(q)
            yield q

    tmp, tmpg = destino.with_name(destino.stem + ".tmp.mp4"), destino.with_name(destino.stem + ".tmp.gif")
    gif = destino.with_suffix(".gif") if com_gif else None
    try:
        _gravar_video(desenha(), c.N, tmp, [marca.filtro(mc, LARG, ALT, cor.escapar_caminho)] if mc else [], vid)
        if gif:
            progresso.evento(0.87, "fazendo o GIF")
            _gravar_gif(guardados, tmpg)
            finais.trocar_arquivo(tmpg, gif)
        finais.trocar_arquivo(tmp, destino)
    finally:
        tmp.unlink(missing_ok=True)
        tmpg.unlink(missing_ok=True)
    with _trava:                                                      # relido: você pode ter mexido na cena enquanto gravava
        doc = ler(pasta, id_)
        doc["feitas"] = [*(doc.get("feitas") or []), {"id": vid, "arquivo": str(destino), "gif": str(gif) if gif else None, "sig": sig,
                                                       "quando": _agora()}][-50:]
        projeto.gravar_json(_arq(pasta, id_), doc, compacto=True)
    print(f"FINAL: {destino}" + (f"\nGIF: {gif}" if gif else ""), flush=True)
    progresso.evento(1.0, "pronto")
    return destino
