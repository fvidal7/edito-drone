"""Marca d'água e vinheta (N6), configuradas uma vez nas Configurações e aplicadas em todo vídeo.

Marca d'água: PNG com transparência; ou imagem/vídeo sem transparência, em que o preto vira transparente
(o "WATERMARK INSTA.mp4", texto cinza sobre preto, vira o texto em branco translúcido — o mesmo que o
modo "tela" do CapCut). Fica num canto dentro da zona segura do formato, com tamanho e opacidade das
Configurações. A imagem preparada vai para _saida/marca/ e entra no filtro de cada plano.

Vinheta: vídeo (ou imagem) de abertura e/ou encerramento, adaptado a cada formato — cabe inteiro no quadro
sobre fundo preto (a sua é 16:9; no 9:16 fica no meio) — e codificado igual aos planos para juntar sem
recodificar. A música começa antes (abertura) e continua com fade por baixo do encerramento. As Configurações
guardam um arquivo só; versões próprias de cada formato ficam ao lado dele, com o final _9x16, _4x5, _1x1 ou
_16x9 no nome (fim_9x16.mp4, fim_4x5.mp4…), e são escolhidas sozinhas. Sem a do formato, vai a configurada.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

from . import config, midia, titulo

EXT_IMAGEM = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
VERSAO = 2  # mude quando a preparação mudar (refaz as imagens em _saida/marca)


def _hash(*partes) -> str:
    return hashlib.sha1(json.dumps(partes, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]


def _assinatura_arquivo(arq: Path) -> list:
    st = arq.stat()
    return [str(arq.resolve()), st.st_size, int(st.st_mtime)]


# --------------------------------------------------------------------------- marca d'água

def _imagem_fonte(arq: Path) -> Image.Image:
    if arq.suffix.lower() in EXT_IMAGEM:
        return Image.open(arq)
    info = midia.probe(arq)  # vídeo: um quadro do meio
    r = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{info.duracao / 2:.2f}", "-i", str(arq),
                        "-frames:v", "1", "-vf", "format=rgb24", "-f", "rawvideo", "-"], capture_output=True)
    w, h = info.largura_exib, info.altura_exib
    if r.returncode != 0 or len(r.stdout) != w * h * 3:
        raise midia.ErroMidia(f"não consegui ler a marca d'água {arq.name}")
    return Image.frombytes("RGB", (w, h), r.stdout)


def _sem_fundo_claro(rgba: np.ndarray) -> np.ndarray:
    """Logo com um fundo branco/claro opaco em volta (comum em logos gerados por IA, mesmo em PNG): se a
    borda do que é opaco for quase toda clara e sem cor, o claro vira transparente (suave nas bordas)."""
    a = rgba[..., 3]
    ys, xs = np.nonzero(a > 0.5)
    if len(xs) < 100:
        return rgba
    y0, y1, x0, x1 = ys.min(), ys.max(), xs.min(), xs.max()
    borda = np.concatenate([rgba[y0, x0:x1 + 1], rgba[y1, x0:x1 + 1], rgba[y0:y1 + 1, x0], rgba[y0:y1 + 1, x1]])
    borda = borda[borda[:, 3] > 0.5]
    if len(borda) < 20:
        return rgba
    claro = (borda[:, :3].min(1) > 0.85) & (borda[:, :3].max(1) - borda[:, :3].min(1) < 0.08)
    if claro.mean() < 0.7:
        return rgba
    rgb = rgba[..., :3]
    branco = np.clip((rgb.min(axis=2) - 0.78) / 0.17, 0, 1) * (rgb.max(axis=2) - rgb.min(axis=2) < 0.12)
    novo_a = a * (1 - branco)
    # tira o branco misturado das bordas (a cor que sobra é a do desenho, não o halo claro)
    k = np.clip(1 - branco, 1e-3, 1)[..., None]
    rgb = np.clip((rgb - branco[..., None]) / k, 0, 1)
    return np.dstack([rgb, novo_a])


def preparar(arq: Path, dir_saida: Path) -> Path:
    """PNG RGBA recortado no conteúdo, pronto para o overlay. Sem transparência útil, o preto vira
    transparente (alfa = canal mais claro; a cor é "desmultiplicada": cinza vira branco translúcido)."""
    dir_saida.mkdir(parents=True, exist_ok=True)
    destino = dir_saida / f"marca_{_hash(VERSAO, _assinatura_arquivo(arq))}.png"
    if destino.exists():
        return destino
    im = _imagem_fonte(arq)
    rgba = np.asarray(im.convert("RGBA"), np.float32) / 255
    alfa = rgba[..., 3]
    if alfa.min() > 0.98:  # opaca: chave de luminância (fundo preto some)
        rgb = rgba[..., :3]
        alfa = rgb.max(axis=2)
        alfa = np.clip((alfa - 0.04) / 0.96, 0, 1)
        rgb = np.clip(rgb / np.maximum(rgb.max(axis=2, keepdims=True), 1e-3), 0, 1)
        rgba = np.dstack([rgb, alfa])
    rgba = _sem_fundo_claro(rgba)
    ys, xs = np.nonzero(rgba[..., 3] > 0.03)
    if len(xs) == 0:
        raise midia.ErroMidia(f"a marca d'água {arq.name} ficou vazia (imagem toda transparente ou preta)")
    pad = 2
    y0, y1 = max(0, ys.min() - pad), min(rgba.shape[0], ys.max() + pad + 1)
    x0, x1 = max(0, xs.min() - pad), min(rgba.shape[1], xs.max() + pad + 1)
    out = Image.fromarray(np.round(np.clip(rgba[y0:y1, x0:x1], 0, 1) * 255).astype(np.uint8), "RGBA")
    tmp = destino.with_suffix(".tmp.png")
    out.save(tmp)
    tmp.replace(destino)
    return destino


@dataclass
class Marca:
    png: Path
    posicao: str
    tamanho: float     # fração do lado menor do quadro (logo quadrado); logos largos crescem até 40% da largura
    opacidade: float

    def assinatura(self) -> list:
        return [self.png.name, self.posicao, round(self.tamanho, 3), round(self.opacidade, 3)]


def configurada(dir_saida: Path) -> Marca | None:
    """A marca d'água das Configurações, preparada, ou None se não houver."""
    cfg = config.carregar()["marca"]
    arq = config.arquivo_existente(cfg.get("arquivo"))
    if not arq:
        return None
    return Marca(preparar(arq, dir_saida), cfg["posicao"], float(cfg["tamanho"]), float(cfg["opacidade"]))


def geometria(m: Marca, w: int, h: int) -> tuple[int, int, int, int]:
    """(x, y, largura, altura) da marca num quadro w x h, dentro da zona segura."""
    with Image.open(m.png) as im:
        iw, ih = im.size
    asp = iw / max(ih, 1)
    lado = m.tamanho * min(w, h)
    larg = lado if asp <= 1.5 else min(lado * asp ** 0.5, 0.4 * w)
    larg = max(8, int(round(larg / 2)) * 2)
    alt = max(2, int(round(larg / asp / 2)) * 2)
    x0, y0, x1, y1 = titulo.zona_segura(w, h, evitar_botoes=m.posicao.startswith("inf"))
    if not titulo.e_916(w, h):  # fora do 9:16 a marca fica mais perto do canto (3,5% do lado menor)
        mg = round(0.035 * min(w, h))
        x0, y0, x1, y1 = mg, mg, w - mg, h - mg
    x = {"esq": x0, "dir": x1 - larg, "centro": (w - larg) // 2}[m.posicao.split("-")[1]]
    y = y0 if m.posicao.startswith("sup") else y1 - alt
    return int(x), int(y), larg, alt


_contador = 0


def filtro(m: Marca, w: int, h: int, escapar) -> str:
    """Trecho para pôr no fim de uma cadeia -vf (começa com um rótulo, sem vírgula antes)."""
    global _contador
    _contador += 1
    x, y, larg, alt = geometria(m, w, h)
    a, b = f"mb{_contador}", f"mw{_contador}"
    return (f"[{a}];movie=filename={escapar(m.png)},format=rgba,scale={larg}:{alt}:flags=lanczos,"
            f"colorchannelmixer=aa={m.opacidade:.3f}[{b}];[{a}][{b}]overlay=x={x}:y={y}:format=auto")


def aplicar_pil(img: Image.Image, m: Marca) -> Image.Image:
    """A mesma marca sobre uma imagem (capa)."""
    w, h = img.size
    x, y, larg, alt = geometria(m, w, h)
    with Image.open(m.png) as im:
        logo = im.convert("RGBA").resize((larg, alt), Image.LANCZOS)
    a = np.asarray(logo, np.float32)
    a[..., 3] *= m.opacidade
    logo = Image.fromarray(a.astype(np.uint8), "RGBA")
    base = img.convert("RGBA")
    base.alpha_composite(logo, (x, y))
    return base.convert("RGB")


# --------------------------------------------------------------------------- vinheta

@dataclass
class Vinheta:
    arquivo: Path
    duracao: float     # s na tela (já limitado e em quadros inteiros)
    quadros: int

    # o mesmo que tracado.Final tem: quem monta o vídeo não precisa saber qual dos dois é
    def assinatura(self) -> list:
        return assinatura_vinheta(self)

    def descricao(self) -> dict:
        return {"arquivo": str(self.arquivo), "duracao": round(self.duracao, 3)}

    def renderizar(self, *args) -> None:
        renderizar_vinheta(self, *args)


PROPORCOES = {"9x16": 9 / 16, "4x5": 4 / 5, "1x1": 1.0, "16x9": 16 / 9}   # final do nome do arquivo -> largura/altura


def _versao(arq: Path, final: str) -> Path:
    """O arquivo da mesma vinheta com outro final (fim_9x16.mp4 -> fim_4x5.mp4; fim.mp4 -> fim_4x5.mp4)."""
    base = re.sub(rf"_({'|'.join(PROPORCOES)})$", "", arq.stem, flags=re.I)
    return arq.with_name(f"{base}_{final}{arq.suffix}")


def proporcao(w: int, h: int) -> str:
    """A de PROPORCOES mais perto de w x h."""
    return min(PROPORCOES, key=lambda k: abs(math.log(PROPORCOES[k] * h / w)))


def do_formato(arq: Path, w: int, h: int) -> Path:
    """A versão da vinheta feita para a proporção w x h, se houver ao lado de `arq`; senão, o próprio `arq`."""
    v = _versao(arq, proporcao(w, h))
    return v if v.is_file() else arq


def formatos_proprios(arq: Path | None) -> list[str]:
    """Proporções que têm versão própria da vinheta, para a tela de Configurações: ["9:16", "4:5"...]."""
    return [k.replace("x", ":") for k in PROPORCOES if arq and _versao(arq, k).is_file()]


def configuradas(fps: tuple[int, int], w: int, h: int) -> dict[str, Vinheta]:
    """{"abertura": ..., "encerramento": ...} das Configurações (só as que existem), na versão do formato w x h."""
    cfg = config.carregar()["vinheta"]
    out = {}
    for k in ("abertura", "encerramento"):
        arq = config.arquivo_existente(cfg.get(k))
        if not arq:
            continue
        arq = do_formato(arq, w, h)
        dur = 2.5 if arq.suffix.lower() in EXT_IMAGEM else midia.probe(arq).duracao
        dur = min(float(cfg["max_s"]), dur)
        q = max(1, int(round(dur * fps[0] / fps[1])))
        out[k] = Vinheta(arq, q * fps[1] / fps[0], q)
    return out


def assinatura_vinheta(v: Vinheta) -> list:
    return [VERSAO, *_assinatura_arquivo(v.arquivo), v.quadros]


def imagem_sobre_preto(arq: Path, destino: Path) -> Path:
    """Imagem de vinheta pronta para o vídeo: transparência (e fundo claro em volta do logo) sobre preto."""
    if destino.exists():
        return destino
    rgba = _sem_fundo_claro(np.asarray(Image.open(arq).convert("RGBA"), np.float32) / 255)
    rgb = np.clip(rgba[..., :3] * rgba[..., 3:4], 0, 1)
    destino.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(np.round(rgb * 255).astype(np.uint8), "RGB").save(destino)
    return destino


def renderizar_vinheta(v: Vinheta, w: int, h: int, fps: tuple[int, int], enc_args: tuple[str, list[str], str],
                       timescale: int, destino: Path) -> None:
    """A vinheta no formato (inteira no quadro, fundo preto), com o encoder e a escala de tempo dos planos."""
    enc, args, pix = enc_args
    imagem = v.arquivo.suffix.lower() in EXT_IMAGEM
    fonte = v.arquivo
    if imagem:
        fonte = imagem_sobre_preto(v.arquivo, destino.parent / f"vinheta_{_hash(VERSAO, _assinatura_arquivo(v.arquivo))}.png")
    entrada = ["-loop", "1", "-t", f"{v.duracao + 0.2:.3f}"] if imagem else ["-t", f"{v.duracao + 0.2:.3f}"]
    vf = (f"scale={w}:{h}:force_original_aspect_ratio=decrease:flags=lanczos,"
          f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,fps={fps[0]}/{fps[1]}")
    if imagem:
        vf += f",fade=t=in:d=0.4,fade=t=out:st={max(0.0, v.duracao - 0.4):.3f}:d=0.4"
    vf += f",format={pix}"
    cmd = ["ffmpeg", "-v", "error", "-y", "-nostdin", *entrada, "-i", str(fonte), "-vf", vf,
           "-frames:v", str(v.quadros), "-an", *args, "-video_track_timescale", str(timescale), "-f", "mp4",
           str(destino)]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0:
        destino.unlink(missing_ok=True)
        raise midia.ErroMidia(f"falha na vinheta {v.arquivo.name} ({enc}): {r.stderr.decode(errors='replace')[-600:]}")
