"""Utilitários de ffmpeg/ffprobe: verificação, probe, aceleração por hardware e leitura de frames."""
from __future__ import annotations

import functools
import json
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import config

EXTENSOES_VIDEO = {".mp4", ".mov", ".m4v"}
PASTA_SAIDA = "_saida"     # só o que pode ser refeito: dá para apagar inteira
PASTA_EDICAO = "_edicao"   # escolhas, storyboards, ★ postado: não se refaz (ver projeto.py)
PASTA_HIPERLAPSE = "hiperlapse"  # dentro da _saida: o vídeo montado de cada pasta de fotos (ver hiperlapse.py)
# vídeos prontos (e capas) de todos os voos vão para uma pasta só, fora da pasta das imagens;
# a pasta vem das Configurações (DRONE_PASTA_FINAIS ainda tem prioridade). Triagem, caches e prévias
# continuam em <pasta>/_saida.
PASTA_FINAIS = config.pasta_finais()


def dir_final_antigo(pasta: Path) -> Path:
    """Onde ficavam os vídeos prontos antes (<pasta>/_saida/final): ainda listados, apagáveis e marcáveis."""
    return pasta / PASTA_SAIDA / "final"


class ErroMidia(RuntimeError):
    pass


def exigir_ffmpeg() -> None:
    faltando = [exe for exe in ("ffmpeg", "ffprobe") if not shutil.which(exe)]
    if faltando:
        raise ErroMidia(
            f"{', '.join(faltando)} não encontrado no PATH. Instale com:\n"
            "  winget install Gyan.FFmpeg\n"
            "e abra um terminal novo."
        )


def versao_ffmpeg() -> str:
    out = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True).stdout
    return out.splitlines()[0] if out else "?"


def chave_natural(nome: str) -> list:
    """Ordenação natural: 'voo-2' antes de 'voo-10' (nomes da DJI têm data/hora e já ficam em ordem)."""
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", nome)]


def nome_curto(arquivo: str) -> str:
    """Rótulo curto de um arquivo: o número da DJI (DJI_..._0123_D.MP4 -> 0123), senão o número
    final do nome (trilhao-12.mp4 -> #12), senão o começo do nome. Na biblioteca dos melhores, o voo e a cena
    ("2026-08-27 Paraty 047.mp4" -> "Paraty 047")."""
    if m := re.match(r"\d{4}-\d\d-\d\d (.+)\.\w+$", arquivo):
        return m.group(1)[:28]
    m = re.search(r"_(\d{4})_[A-Z]?\.", arquivo)
    if m:
        return m.group(1)
    stem = Path(arquivo).stem
    m = re.search(r"(\d+)$", stem)
    if m:
        return f"#{m.group(1)}"
    return stem[:16]


def sobreposicao(a0: float, a1: float, b0: float, b1: float) -> float:
    """Segundos em comum entre os intervalos [a0, a1] e [b0, b1]."""
    return max(0.0, min(a1, b1) - max(a0, b0))


def iou(a0: float, a1: float, b0: float, b1: float) -> float:
    """Sobreposição / união de dois intervalos (1 = iguais, 0 = disjuntos)."""
    inter = sobreposicao(a0, a1, b0, b1)
    uniao = max(a1, b1) - min(a0, b0)
    return inter / uniao if uniao > 0 else 0.0


def caminho_take(pasta: Path, arquivo: str) -> Path:
    """O vídeo de um take do voo. Quase sempre o próprio arquivo; num hiperlapse, o take se chama como a pasta de
    fotos, e o vídeo montado dela fica em _saida/hiperlapse/<pasta>.mp4 (hiperlapse.renderizar)."""
    original = Path(pasta) / arquivo
    if original.is_dir():
        return Path(pasta) / PASTA_SAIDA / PASTA_HIPERLAPSE / f"{original.name}.mp4"
    return original


def listar_videos(pasta: Path) -> list[Path]:
    """Vídeos da pasta do voo em ordem natural (não recursivo; ignora _saida e arquivos ocultos)."""
    return sorted(
        (p for p in pasta.iterdir()
         if p.is_file() and p.suffix.lower() in EXTENSOES_VIDEO and not p.name.startswith(".")),
        key=lambda p: chave_natural(p.name),
    )


@dataclass
class InfoVideo:
    caminho: Path
    largura: int          # dimensões como gravadas no arquivo
    altura: int
    fps: float
    duracao: float
    rotacao: int          # 0/90/180/270, anti-horário (convenção do ffprobe)
    codec: str
    pix_fmt: str
    transfer: str

    @property
    def largura_exib(self) -> int:
        return self.altura if self.rotacao in (90, 270) else self.largura

    @property
    def altura_exib(self) -> int:
        return self.largura if self.rotacao in (90, 270) else self.altura

    @property
    def vertical(self) -> bool:
        return self.altura_exib > self.largura_exib

    @property
    def orientacao(self) -> str:
        return "vertical" if self.vertical else "horizontal"


def _fracao(txt: str | None) -> float:
    if not txt or txt in ("0/0", "N/A"):
        return 0.0
    if "/" in txt:
        n, d = txt.split("/")
        return float(n) / float(d) if float(d) else 0.0
    return float(txt)


_probes: dict[tuple, InfoVideo] = {}


def probe(caminho: Path) -> InfoVideo:
    """Dimensões, fps, duração, rotação, codec e cor do vídeo (memorizado enquanto o arquivo não mudar)."""
    try:
        st = Path(caminho).stat()
        chave = (str(Path(caminho).resolve()), st.st_size, st.st_mtime_ns)
    except FileNotFoundError:
        raise ErroMidia(f"o vídeo {Path(caminho).name} não está mais na pasta {Path(caminho).parent.name}") from None
    except OSError:
        chave = None
    if chave in _probes:
        return _probes[chave]
    info = _probe(caminho)
    if chave is not None:
        _probes[chave] = info
    return info


def _probe(caminho: Path) -> InfoVideo:
    cmd = [
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries",
        "stream=codec_name,width,height,r_frame_rate,avg_frame_rate,pix_fmt,color_transfer,duration"
        ":stream_side_data=rotation:stream_tags=rotate:format=duration",
        "-of", "json", str(caminho),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise ErroMidia(f"ffprobe falhou em {caminho.name}: {r.stderr.strip()}")
    j = json.loads(r.stdout)
    if not j.get("streams"):
        raise ErroMidia(f"{caminho.name} não tem stream de vídeo")
    s = j["streams"][0]
    rot = 0.0
    for sd in s.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = float(sd["rotation"])
    if not rot and s.get("tags", {}).get("rotate"):
        rot = -float(s["tags"]["rotate"])  # tag legada é horária
    fps = _fracao(s.get("avg_frame_rate")) or _fracao(s.get("r_frame_rate")) or 30.0
    dur = float(j.get("format", {}).get("duration") or s.get("duration") or 0)
    return InfoVideo(
        caminho=caminho,
        largura=int(s["width"]),
        altura=int(s["height"]),
        fps=fps,
        duracao=dur,
        rotacao=int(round(rot)) % 360,
        codec=s.get("codec_name", "?"),
        pix_fmt=s.get("pix_fmt", "?"),
        transfer=s.get("color_transfer", "?"),
    )


# --------------------------------------------------------------------------- hardware

def _roda_ok(cmd: list[str], timeout: float = 30) -> bool:
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
        return r.returncode == 0
    except (subprocess.TimeoutExpired, OSError):
        return False


@functools.cache
def encoder_disponivel(nome: str) -> bool:
    """Testa de verdade (o build pode listar nvenc mesmo sem GPU NVIDIA)."""
    return _roda_ok([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=640x360:d=0.2",
        "-frames:v", "3", "-c:v", nome, "-f", "null", "-",
    ])


def escolher_encoder(codec: str = "h264") -> str:
    """Melhor encoder disponível: NVENC > QuickSync > AMF > software."""
    ordem = {
        "h264": ["h264_nvenc", "h264_qsv", "h264_amf", "libx264"],
        "hevc": ["hevc_nvenc", "hevc_qsv", "hevc_amf", "libx265"],
    }[codec]
    for enc in ordem:
        if encoder_disponivel(enc):
            return enc
    return ordem[-1]


DECODIFICADORES = ("qsv", "d3d11va", "cpu")


@functools.cache
def escolher_decodificador(amostra: Path) -> str:
    """Testa decodificação acelerada num trecho do primeiro vídeo do voo."""
    for metodo in ("qsv", "d3d11va"):
        cmd = ["ffmpeg", "-v", "error", "-nostdin", "-noautorotate", *_pre_entrada(metodo),
               "-t", "0.5", "-i", str(amostra), "-vf", _filtro_escala(metodo, 320, 180),
               "-pix_fmt", "bgr24", "-f", "null", "-"]
        if _roda_ok(cmd, timeout=60):
            return metodo
    return "cpu"


_dec_por_tipo: dict[tuple, str] = {}


def decodificador_para(info: InfoVideo) -> str:
    """Como escolher_decodificador, mas testa uma vez por tipo de vídeo (codec, formato de pixel) em vez
    de uma vez por arquivo: no render de vários planos o teste pesava ~0,5 s por arquivo novo."""
    chave = (info.codec, info.pix_fmt)
    if chave not in _dec_por_tipo:
        _dec_por_tipo[chave] = escolher_decodificador(info.caminho)
    return _dec_por_tipo[chave]


def _pre_entrada(metodo: str) -> list[str]:
    if metodo == "qsv":
        return ["-hwaccel", "qsv", "-hwaccel_output_format", "qsv"]
    if metodo == "d3d11va":
        return ["-hwaccel", "d3d11va"]
    return []


# A rotação é aplicada nos filtros (transpose). -display_rotation 0 zera a matriz de exibição da
# entrada para ela não ser copiada para a saída — senão o player/CapCut giraria de novo.
_SEM_ROTACAO = ["-noautorotate", "-display_rotation", "0"]


def _dez_bits(info: InfoVideo | None) -> bool:
    return bool(info and re.search(r"10|p010|12", info.pix_fmt or ""))


def _filtro_escala(metodo: str, w: int, h: int, dez_bits: bool = False) -> str:
    if metodo == "qsv":  # superfícies de 10 bits (D-Log M/HLG) só descem como p010
        return f"vpp_qsv=w={w}:h={h},hwdownload,format={'p010le' if dez_bits else 'nv12'}"
    return f"scale={w}:{h}:flags=area"


_FILTRO_ROTACAO = {90: "transpose=cclock", 270: "transpose=clock", 180: "hflip,vflip"}


def entrada_reduzida(info: InfoVideo, lado_maior: int, metodo: str) -> tuple[list[str], str, tuple[int, int]]:
    """(args antes do -i, filtro inicial, (w, h) de exibição) para ler o vídeo reduzido e já
    girado para a orientação de exibição. Inclui -noautorotate: a rotação vai no filtro."""
    escala = min(1.0, lado_maior / max(info.largura, info.altura))
    w = max(2, int(round(info.largura * escala / 2)) * 2)
    h = max(2, int(round(info.altura * escala / 2)) * 2)
    vf = _filtro_escala(metodo, w, h, _dez_bits(info))
    if info.rotacao in _FILTRO_ROTACAO:
        vf += "," + _FILTRO_ROTACAO[info.rotacao]
    fw, fh = (h, w) if info.rotacao in (90, 270) else (w, h)
    return [*_SEM_ROTACAO, *_pre_entrada(metodo)], vf, (fw, fh)


def entrada_completa(info: InfoVideo, metodo: str) -> tuple[list[str], str]:
    """(args antes do -i, filtro inicial) para ler em resolução total, já na orientação de exibição.
    O filtro devolvido termina em quadros de sistema (nv12/yuv420p) prontos para crop/scale."""
    filtros = []
    if metodo == "qsv":
        filtros.append(f"hwdownload,format={'p010le' if _dez_bits(info) else 'nv12'}")
    if info.rotacao in _FILTRO_ROTACAO:
        filtros.append(_FILTRO_ROTACAO[info.rotacao])
    return [*_SEM_ROTACAO, *_pre_entrada(metodo)], ",".join(filtros) or "null"


def espaco_livre(pasta: Path) -> int:
    """Bytes livres no disco da pasta (que ainda pode não existir)."""
    p = Path(pasta)
    while not p.exists() and p != p.parent:
        p = p.parent
    return shutil.disk_usage(p).free


def nome_de_arquivo(txt: str, maximo: int = 80) -> str:
    """O texto sem o que o Windows não aceita em nome de arquivo ou pasta (acentos e espaços ficam)."""
    limpo = " ".join(re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", txt or "").split())
    return limpo[:maximo].strip(" .")


# --------------------------------------------------------------------------- corte sem recodificar

def bytes_por_segundo(info: InfoVideo) -> float:
    return info.caminho.stat().st_size / max(info.duracao, 0.1)


def copiar_trecho(origem: Path, destino: Path, inicio: float, dur: float) -> None:
    """O trecho do vídeo, com os mesmos bytes de imagem do original (nada é recodificado). A cópia só pode começar num
    quadro-chave (1 por segundo na DJI): o que vem antes do início vai junto, marcado no MP4 para não ser mostrado.
    A trilha de telemetria não vai (o ffmpeg não a grava em MP4)."""
    info = probe(origem)
    marca = ["-tag:v", "hvc1"] if info.codec == "hevc" else []  # sem ela o QuickTime e o iPhone não abrem
    cmd = ["ffmpeg", "-v", "error", "-y", "-nostdin", "-ss", f"{inicio:.3f}", "-i", str(origem), "-t", f"{dur:.3f}",
           "-map", "0:v:0", "-c", "copy", *marca, "-f", "mp4", str(destino)]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0:
        destino.unlink(missing_ok=True)
        raise ErroMidia(f"falha ao copiar um trecho de {origem.name}: {r.stderr.decode(errors='replace')[-600:]}")
    try:
        saiu = _probe(destino).duracao
    except ErroMidia:
        saiu = 0.0
    if saiu < dur - 0.25:
        destino.unlink(missing_ok=True)
        raise ErroMidia(f"{origem.name} acaba antes do fim do trecho (saíram {saiu:.1f} de {dur:.1f} s)")


# --------------------------------------------------------------------------- encoders

TAGS_709 = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
            "-color_range", "tv"]


def args_encoder(enc: str, qualidade: int = 20) -> list[str]:
    """Argumentos de qualidade constante por encoder (qualidade ~ CRF: menor = melhor)."""
    if enc.endswith("_nvenc"):
        a = ["-c:v", enc, "-preset", "p6", "-rc", "vbr", "-cq", str(qualidade), "-b:v", "0"]
    elif enc.endswith("_qsv"):
        a = ["-c:v", enc, "-preset", "slower", "-global_quality", str(qualidade)]
    elif enc.endswith("_amf"):
        a = ["-c:v", enc, "-quality", "quality", "-rc", "qvbr", "-qvbr_quality_level", str(qualidade)]
    elif enc == "libx265":
        a = ["-c:v", enc, "-preset", "medium", "-crf", str(qualidade + 2)]
    else:
        a = ["-c:v", enc, "-preset", "medium", "-crf", str(qualidade - 2)]
    return a + _cauda(enc)


def args_mestre() -> tuple[str, list[str]]:
    """(pix_fmt, argumentos) de um take feito por nós, que ainda vai ser editado: HEVC de 10 bits que preserva a
    textura fina. Num céu liso, os encoders da placa apagam o ruído e deixam blocos e faixas mesmo gastando mais bits;
    por isso o x265, ajustado para não alisar, vem primeiro. Sem quadros B nem espiada à frente: em 12 MP eles
    levavam o ffmpeg a 3,5 GB de memória; assim fica em 1,7 GB (e ~0,8 s por quadro)."""
    if encoder_disponivel("libx265"):
        x265 = ("log-level=error:aq-mode=3:no-sao=1:deblock=-1,-1:psy-rd=2.5:psy-rdoq=4:rdoq-level=1"
                ":bframes=0:rc-lookahead=1:cutree=0:ref=1:frame-threads=1:scenecut=0")
        return "yuv420p10le", ["-c:v", "libx265", "-preset", "fast", "-crf", "18", "-x265-params", x265,
                               *_cauda("libx265")]
    enc = escolher_encoder("hevc")
    return pix_fmt_encoder(enc, 10), args_encoder(enc, 12)


def _cauda(enc: str) -> list[str]:
    hevc = "hevc" in enc or enc == "libx265"
    a = ["-tag:v", "hvc1"] if hevc else []
    # QSV/AMF ignoram -color_primaries/-color_trc: grava o VUI BT.709 direto no bitstream
    bsf = "hevc_metadata" if hevc else "h264_metadata"
    a += ["-bsf:v", f"{bsf}=colour_primaries=1:transfer_characteristics=1:matrix_coefficients=1"
                    ":video_full_range_flag=0"]
    return a + TAGS_709


# perfis de entrega (bitrate alvo / máximo em Mbit/s). Instagram recomprime tudo: 16 Mbit/s em
# 1080x1920 dá folga sem arquivo gigante. YouTube: valores da recomendação para SDR 30 fps.
ENTREGA = {
    "reels":       dict(codec="h264", bits=8,  alvo=16, maximo=24),
    "youtube4k":   dict(codec="hevc", bits=10, alvo=45, maximo=60),
    "youtube1080": dict(codec="hevc", bits=10, alvo=16, maximo=24),
}


def args_entrega(perfil: str) -> tuple[str, list[str], str]:
    """(encoder, argumentos, pix_fmt) do perfil de entrega, no melhor encoder disponível."""
    cfg = ENTREGA[perfil]
    enc = escolher_encoder(cfg["codec"])
    alvo, maxi = f"{cfg['alvo']}M", f"{cfg['maximo']}M"
    buf = f"{cfg['maximo'] * 2}M"
    hevc = cfg["codec"] == "hevc"
    perfil_codec = (["-profile:v", "main10"] if cfg["bits"] == 10 else ["-profile:v", "main"]) if hevc \
        else ["-profile:v", "high"]
    if enc.endswith("_qsv"):
        a = ["-c:v", enc, "-preset", "slower", "-b:v", alvo, "-maxrate", maxi, "-bufsize", buf, *perfil_codec]
    elif enc.endswith("_nvenc"):
        a = ["-c:v", enc, "-preset", "p6", "-rc", "vbr", "-cq", "19", "-b:v", alvo, "-maxrate", maxi,
             "-bufsize", buf, *perfil_codec]
    elif enc.endswith("_amf"):
        a = ["-c:v", enc, "-quality", "quality", "-rc", "vbr_peak", "-b:v", alvo, "-maxrate", maxi,
             *([] if hevc else perfil_codec)]
    elif enc == "libx265":
        a = ["-c:v", enc, "-preset", "medium", "-crf", "20", "-x265-params",
             f"vbv-maxrate={cfg['maximo'] * 1000}:vbv-bufsize={cfg['maximo'] * 2000}", *perfil_codec]
    else:
        a = ["-c:v", enc, "-preset", "slow", "-crf", "18", "-maxrate", maxi, "-bufsize", buf, *perfil_codec]
    a += ["-g", "60"]
    return enc, a + _cauda(enc), pix_fmt_encoder(enc, cfg["bits"])


def args_rapido(enc: str) -> list[str]:
    """Encoder no modo mais rápido, qualidade só para conferir (prévia, player da triagem)."""
    if enc.endswith("_nvenc"):
        a = ["-c:v", enc, "-preset", "p1", "-rc", "vbr", "-cq", "30", "-b:v", "0"]
    elif enc.endswith("_qsv"):
        a = ["-c:v", enc, "-preset", "veryfast", "-global_quality", "28"]
    elif enc.endswith("_amf"):
        a = ["-c:v", enc, "-quality", "speed", "-rc", "cqp", "-qp_i", "28", "-qp_p", "30"]
    else:
        a = ["-c:v", enc, "-preset", "ultrafast", "-crf", "28"]
    return a + ["-g", "15"] + _cauda(enc)


def pix_fmt_encoder(enc: str, bits: int = 8) -> str:
    if enc.endswith("_qsv"):
        return "p010le" if bits == 10 else "nv12"
    return "yuv420p10le" if bits == 10 else "yuv420p"


def ler_imagem(arq: Path) -> np.ndarray | None:
    """Como cv2.imread, mas aceita acento no caminho (no Windows, o OpenCV falha calado). None = não deu."""
    import cv2

    try:
        dados = np.fromfile(str(arq), np.uint8)
    except OSError:
        return None
    return cv2.imdecode(dados, cv2.IMREAD_COLOR) if len(dados) else None


def gravar_jpg(arq: Path, bgr: np.ndarray, qualidade: int = 88) -> None:
    """Como cv2.imwrite, mas aceita acento no caminho."""
    import cv2

    ok, buf = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, qualidade])
    if not ok:
        raise ErroMidia(f"não consegui gerar a imagem {arq.name}")
    buf.tofile(str(arq))


def ler_frames(info: InfoVideo, lado_maior: int = 480, metodo: str = "cpu", passo: int = 1,
               conversao: str | None = None):
    """Gera (indice, frame_bgr) para um a cada `passo` frames (índice no arquivo original), reduzidos e
    já na orientação de exibição. Os frames pulados são descartados dentro do ffmpeg, antes de
    redimensionar e converter — não chegam ao Python.

    `conversao`: filtro para Rec.709 (take em D-Log M/HLG; ver perfil_cor), aplicado depois de reduzir.
    Os originais são só lidos; nada é escrito ao lado deles.
    """
    pre, vf, (fw, fh) = entrada_reduzida(info, lado_maior, metodo)
    if conversao:
        vf += "," + conversao
    tamanho = fw * fh * 3
    passo = max(1, int(passo))
    if passo > 1:
        vf = f"select=not(mod(n\\,{passo})),{vf}"

    cmd = ["ffmpeg", "-v", "error", "-nostdin", *pre,
           "-i", str(info.caminho), "-vf", vf, "-fps_mode", "passthrough",
           "-pix_fmt", "bgr24", "-f", "rawvideo", "-"]
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err, bufsize=tamanho * 2)
        i = 0
        try:
            while True:
                buf = proc.stdout.read(tamanho)
                if len(buf) < tamanho:
                    break
                yield i * passo, np.frombuffer(buf, np.uint8).reshape(fh, fw, 3)
                i += 1
        finally:
            proc.stdout.close()
            if proc.poll() is None:
                proc.kill()
            proc.wait()
        if i == 0:
            err.seek(0)
            msg = err.read().decode(errors="replace").strip()
            raise ErroMidia(f"não consegui decodificar {info.caminho.name} ({metodo}): {msg[-500:]}")
