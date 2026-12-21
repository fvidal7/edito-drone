"""Telemetria dos MP4 originais da DJI (trilha de dados "djmd", protobuf dvtm_*.proto).

Lida sem decodificar o vídeo (o ffmpeg só copia a trilha: segundos por arquivo). Um pacote por quadro
de vídeo. Campos mapeados no Mini 4 Pro (firmware 01.00.11) e conferidos contra o GPS e contra
manobras conhecidas (revelação, top-down, órbitas) do voo de Saquarema:

    3.2.7.1   ISO                              3.2.24.1  temperatura de cor (K)
    3.3.2.1-3 velocidade norte/leste/baixo m/s 3.3.3.1-3 aeronave: inclinação/rolagem/rumo (0,1°)
    3.3.4.1.2-3 latitude/longitude (rad)       3.3.5.1   altura sobre a decolagem (mm)
    3.4.3.1-3 gimbal: inclinação/rolagem/rumo (0,1°; o rumo tem deslocamento próprio)

O protobuf omite campos com valor zero, então campo ausente = 0. Sem a trilha (material reencodado,
outras câmeras), `ler` devolve None e a triagem usa só a imagem.
"""
from __future__ import annotations

import json
import struct
import subprocess
from pathlib import Path

import numpy as np

from . import midia

VERSAO_TELEMETRIA = 1

# caminhos dos campos usados (número do campo em cada nível da mensagem)
CAMPOS = {
    "iso": (3, 2, 7, 1), "kelvin": (3, 2, 24, 1),
    "vn": (3, 3, 2, 1), "ve": (3, 3, 2, 2), "vd": (3, 3, 2, 3),
    "a_incl": (3, 3, 3, 1), "a_rol": (3, 3, 3, 2), "a_rumo": (3, 3, 3, 3),
    "lat": (3, 3, 4, 1, 2), "lon": (3, 3, 4, 1, 3), "altura": (3, 3, 5, 1),
    "g_incl": (3, 4, 3, 1), "g_rol": (3, 4, 3, 2), "g_rumo": (3, 4, 3, 3),
}
CAMPOS_INFO = {"modelo": (1, 1, 10), "largura": (2, 3, 1), "altura_px": (2, 3, 2), "fps": (2, 3, 3),
               "bits": (2, 3, 5)}


# --------------------------------------------------------------------------- protobuf mínimo

def _varint(b: bytes, i: int) -> tuple[int, int]:
    v = s = 0
    while True:
        x = b[i]
        i += 1
        v |= (x & 0x7F) << s
        s += 7
        if x < 0x80:
            return v, i


def campos(b: bytes) -> dict[int, list]:
    """Campos de uma mensagem protobuf: {número: [valores]}. varint -> int (com sinal de 64 bits),
    fixo de 64 bits -> double, de 32 -> float, delimitado -> bytes (submensagem ou texto)."""
    out: dict[int, list] = {}
    i, n = 0, len(b)
    while i < n:
        chave, i = _varint(b, i)
        num, tipo = chave >> 3, chave & 7
        if tipo == 0:
            v, i = _varint(b, i)
            if v >= 1 << 63:
                v -= 1 << 64
        elif tipo == 1:
            v = struct.unpack_from("<d", b, i)[0]
            i += 8
        elif tipo == 5:
            v = struct.unpack_from("<f", b, i)[0]
            i += 4
        elif tipo == 2:
            tam, i = _varint(b, i)
            v = b[i:i + tam]
            i += tam
        else:
            raise ValueError(f"tipo protobuf {tipo} não suportado")
        out.setdefault(num, []).append(v)
    return out


def pegar(b: bytes, caminho: tuple[int, ...]):
    """Valor do primeiro campo no caminho, ou None se faltar algum nível."""
    for k, num in enumerate(caminho):
        try:
            vals = campos(b).get(num)
        except (ValueError, IndexError, struct.error):
            return None
        if not vals:
            return None
        if k == len(caminho) - 1:
            return vals[0]
        b = vals[0]
        if not isinstance(b, (bytes, bytearray)):
            return None
    return None


def _decodificar(pacote: bytes) -> dict:
    """Valores de um pacote. Navega a árvore uma vez só (os campos compartilham prefixos)."""
    cache: dict[tuple, dict | None] = {}

    def no(prefixo: tuple) -> dict | None:
        if prefixo in cache:
            return cache[prefixo]
        if not prefixo:
            r = campos(pacote)
        else:
            pai = no(prefixo[:-1])
            vals = pai.get(prefixo[-1]) if pai else None
            r = None
            if vals and isinstance(vals[0], (bytes, bytearray)):
                try:
                    r = campos(vals[0])
                except (ValueError, IndexError, struct.error):
                    r = None
        cache[prefixo] = r
        return r

    out = {}
    for nome, cam in {**CAMPOS, **CAMPOS_INFO}.items():
        pai = no(cam[:-1])
        vals = pai.get(cam[-1]) if pai else None
        out[nome] = vals[0] if vals else None
    return out


# --------------------------------------------------------------------------- leitura do arquivo

def _trilha_djmd(caminho: Path) -> int | None:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=index,codec_tag_string",
                        "-of", "json", str(caminho)], capture_output=True, text=True)
    if r.returncode != 0:
        return None
    for s in json.loads(r.stdout or "{}").get("streams", []):
        if s.get("codec_tag_string") == "djmd":
            return int(s["index"])
    return None


def _pacotes(caminho: Path, idx: int) -> list[tuple[float, bytes]]:
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", str(idx), "-show_entries",
                        "packet=pts_time,size", "-of", "csv=p=0", str(caminho)], capture_output=True, text=True)
    linhas = [ln.split(",") for ln in r.stdout.split() if ln.strip()]
    bruto = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", str(caminho), "-map", f"0:{idx}",
                            "-c", "copy", "-f", "data", "-"], capture_output=True).stdout
    out, o = [], 0
    for pts, tam in linhas:
        n = int(tam)
        out.append((float(pts), bruto[o:o + n]))
        o += n
    if o != len(bruto):
        raise ValueError("tamanhos dos pacotes não batem com a trilha")
    return out


def ler(caminho: Path) -> dict | None:
    """Séries por quadro (arrays numpy) + "info" (modelo, resolução…), ou None sem telemetria."""
    idx = _trilha_djmd(caminho)
    if idx is None:
        return _ler_ao_lado(caminho)
    try:
        pacotes = _pacotes(caminho, idx)
    except (ValueError, OSError):
        return None
    if len(pacotes) < 2:
        return None
    linhas = []
    for _, b in pacotes:
        try:
            linhas.append(_decodificar(b))
        except (ValueError, IndexError, struct.error):
            linhas.append({})
    info = {k: v for k, v in linhas[0].items() if k in CAMPOS_INFO and v is not None}
    for k, v in info.items():
        if isinstance(v, (bytes, bytearray)):
            info[k] = v.decode("utf-8", "replace")
    dados = {"t": np.array([p[0] for p in pacotes], np.float64)}
    for nome in CAMPOS:
        vals = [ln.get(nome) for ln in linhas]
        if nome in ("lat", "lon"):  # sem GPS no pacote = desconhecido (não zero)
            x = np.array([np.nan if v is None else float(v) for v in vals])
            x = np.degrees(x)
        else:
            x = np.array([0.0 if v is None else float(v) for v in vals])
        dados[nome] = x
    for k in ("a_incl", "a_rol", "a_rumo", "g_incl", "g_rol", "g_rumo"):
        dados[k] = dados[k] / 10.0       # décimos de grau -> graus
    dados["altura"] = dados["altura"] / 1000.0  # mm -> m
    dados["info"] = info
    return dados


# --------------------------------------------------------------------------- telemetria de uma cópia

def arq_ao_lado(caminho: Path) -> Path:
    """Onde fica a telemetria de um take copiado sem a trilha da DJI (a biblioteca dos melhores)."""
    return caminho.parent / midia.PASTA_EDICAO / "telemetria" / f"{caminho.stem}.npz"


def _ler_ao_lado(caminho: Path) -> dict | None:
    try:
        with np.load(arq_ao_lado(caminho)) as z:
            dados = {k: z[k] for k in z.files}
        dados["info"] = json.loads(str(dados["info"]))
        return dados
    except (OSError, ValueError, KeyError):
        return None


def trecho(dados: dict | None, inicio: float, fim: float) -> dict | None:
    """A telemetria de um pedaço do arquivo, com o tempo contado do início dele."""
    if dados is None:
        return None
    dentro = (dados["t"] >= inicio - 1e-3) & (dados["t"] <= fim)
    if dentro.sum() < 2:
        return None
    out = {k: v[dentro] for k, v in dados.items() if k != "info"}
    out["t"] = out["t"] - inicio
    return {**out, "info": dados.get("info", {})}


def guardar_ao_lado(caminho: Path, dados: dict | None) -> None:
    arq = arq_ao_lado(caminho)
    if dados is None:
        arq.unlink(missing_ok=True)
        return
    arq.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(arq, **{k: v for k, v in dados.items() if k != "info"},
                        info=np.array(json.dumps(dados.get("info", {}), ensure_ascii=False)))


def _chave(caminho: Path) -> dict:
    st = caminho.stat()
    return {"versao": VERSAO_TELEMETRIA, "tamanho": st.st_size, "mtime": int(st.st_mtime)}


def carregar(caminho: Path, dir_cache: Path, validar: bool = True) -> dict | None:
    """Telemetria do arquivo com cache em dir_cache/<nome>.tel.npz (+ .tel.json). Arquivo sem
    telemetria também fica em cache (só o .tel.json), para não perguntar ao ffprobe toda vez."""
    arq_npz = dir_cache / f"{caminho.stem}.tel.npz"
    arq_meta = dir_cache / f"{caminho.stem}.tel.json"
    if arq_meta.exists():
        try:
            meta = json.loads(arq_meta.read_text(encoding="utf-8"))
            if not validar or not caminho.exists() or meta.get("chave") == _chave(caminho):
                if not meta.get("tem"):
                    return None
                dados = dict(np.load(arq_npz))
                dados["info"] = meta.get("info", {})
                return dados
        except Exception:  # noqa: BLE001 — cache ilegível = lê de novo
            pass
    if not caminho.exists():
        return None
    dados = ler(caminho)
    dir_cache.mkdir(parents=True, exist_ok=True)
    if dados is not None:
        np.savez_compressed(arq_npz, **{k: v for k, v in dados.items() if k != "info"})
    arq_meta.write_text(json.dumps({"chave": _chave(caminho), "tem": dados is not None,
                                    "info": (dados or {}).get("info", {})}, ensure_ascii=False), encoding="utf-8")
    return dados


def gravar_cache(caminho: Path, dir_cache: Path, dados: dict | None) -> None:
    """Põe no cache de `caminho` uma telemetria vinda de outro lugar (o hiperlapse, que a tira das fotos), para
    quem lê o cache depois (a vista do voo, o laboratório) achá-la como a de um vídeo da DJI."""
    dir_cache.mkdir(parents=True, exist_ok=True)
    arq_npz = dir_cache / f"{caminho.stem}.tel.npz"
    if dados is not None:
        np.savez_compressed(arq_npz, **{k: v for k, v in dados.items() if k != "info"})
    else:
        arq_npz.unlink(missing_ok=True)
    (dir_cache / f"{caminho.stem}.tel.json").write_text(
        json.dumps({"chave": _chave(caminho), "tem": dados is not None, "info": (dados or {}).get("info", {})},
                   ensure_ascii=False), encoding="utf-8")


# --------------------------------------------------------------------------- grandezas derivadas

def _suavizar(x: np.ndarray, n: int) -> np.ndarray:
    n = max(1, int(n) | 1)
    if n == 1 or len(x) < 2:
        return x.copy()
    xp = np.pad(x, n // 2, mode="edge")
    return np.convolve(xp, np.ones(n) / n, mode="valid")


def derivar(tel: dict) -> dict:
    """Movimento no referencial da câmera, por quadro da telemetria: frente/lado (m/s, + = para
    frente/direita), subida (m/s), velocidade total, giro do rumo e da inclinação do gimbal (°/s)."""
    t = tel["t"]
    dt = float(np.median(np.diff(t))) if len(t) > 1 else 1 / 30
    n1s = max(1, int(round(1.0 / max(dt, 1e-3))))
    rumo = np.radians(tel["a_rumo"])
    vn, ve = tel["vn"], tel["ve"]
    frente = vn * np.cos(rumo) + ve * np.sin(rumo)
    lado = -vn * np.sin(rumo) + ve * np.cos(rumo)
    subida = -tel["vd"]
    rumo_cont = np.degrees(np.unwrap(rumo))
    giro = np.gradient(_suavizar(rumo_cont, n1s), t) if len(t) > 1 else np.zeros_like(t)
    tilt = np.gradient(_suavizar(tel["g_incl"], n1s), t) if len(t) > 1 else np.zeros_like(t)
    frente, lado, subida = _suavizar(frente, n1s), _suavizar(lado, n1s), _suavizar(subida, n1s)
    return {
        "t": t, "frente": frente, "lado": lado, "subida": subida,
        "vel": _suavizar(np.sqrt(vn ** 2 + ve ** 2 + tel["vd"] ** 2), n1s),
        "giro": giro, "tilt": tilt, "gimbal": tel["g_incl"], "altura": tel["altura"],
        "angular": angular(frente, lado, subida, giro, tilt, tel["g_incl"], tel["altura"]),
        "kelvin": tel["kelvin"], "iso": tel["iso"], "lat": tel["lat"], "lon": tel["lon"],
    }


def angular(frente, lado, subida, giro, tilt, gimbal, altura) -> np.ndarray:
    """Velocidade angular estimada da cena vista pela câmera (°/s): o que a imagem "enxerga" do voo.
    Distância até o que se filma ~ altura / seno da inclinação do gimbal (olhando o horizonte, longe;
    olhando para baixo, a altura). Deslocar de lado ou subir varre a cena; avançar só a expande."""
    g = np.radians(np.clip(-np.asarray(gimbal, np.float64), 5, 90))
    dist = np.clip(np.maximum(np.asarray(altura, np.float64), 5) / np.sin(g), 10, 600)
    w = (np.hypot(lado, np.asarray(subida) * np.cos(g)) + 0.5 * np.abs(frente)) / dist
    return np.degrees(w + np.radians(np.abs(giro)) + np.radians(np.abs(tilt)))


def no_tempo(der: dict, t: np.ndarray) -> dict:
    """Séries derivadas reamostradas nos instantes t (os quadros analisados da triagem)."""
    out = {"t": t}
    for k, v in der.items():
        if k == "t":
            continue
        ok = np.isfinite(v)
        out[k] = np.interp(t, der["t"][ok], v[ok]) if ok.sum() >= 2 else np.full(len(t), np.nan)
    return out
