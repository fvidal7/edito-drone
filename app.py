"""Interface local do Edito Drone: http://127.0.0.1:8765 (só acessível neste PC).

Roda os comandos do drone.py como processos em segundo plano (um por vez), mostra o progresso,
serve miniaturas/vídeos de <pasta>/_saida e edita os JSONs de <pasta>/_edicao.
Os vídeos originais nunca são escritos.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from collections import deque
from pathlib import Path

from datetime import datetime

from flask import Flask, Response, abort, jsonify, request, send_file, send_from_directory
from werkzeug.exceptions import HTTPException

from dronetools import config, cor, faixas, gabarito, hiperlapse, ilusoes, midia, progresso, projeto

RAIZ = Path(__file__).resolve().parent
WEB = RAIZ / "web"
PYTHON = sys.executable
EXTENSOES_AUDIO = {".mp3", ".m4a", ".wav", ".flac", ".aac", ".ogg"}
# ajustes que a interface guarda por voo em <pasta>/_edicao/projeto.json
CHAVES_PROJETO = {"titulo": str, "subtitulo": str, "musica": str, "inicio_musica": str, "cor": dict,
                  "perfil_cor": str, "modelo_titulo": str, "estilo": str, "takes": dict, "tracado": dict}
PERFIS_COR = ("auto", "normal", "dlogm", "hlg")

app = Flask(__name__, static_folder=None)
app.json.sort_keys = False  # mantém a ordem dos looks


# --------------------------------------------------------------------------- utilidades

def _pasta(valor: str | None) -> Path:
    if not valor:
        abort(400, "pasta não informada")
    p = Path(valor)
    if not p.is_dir():
        abort(404, f"pasta não encontrada: {valor}")
    return p.resolve()


def _dentro(base: Path, alvo: Path) -> bool:
    try:
        alvo.resolve().relative_to(base.resolve())
        return True
    except ValueError:
        return False


_ler_json = projeto.ler_json
_gravar_json = projeto.gravar_json


def _rel(pasta: Path, arq: Path) -> str:
    """Caminho relativo à pasta do voo; absoluto para o que fica fora dela (vídeos prontos)."""
    try:
        return arq.resolve().relative_to(pasta).as_posix()
    except ValueError:
        return arq.resolve().as_posix()


# --------------------------------------------------------------------------- jobs

class Job:
    """Um comando do drone.py por vez, com log em memória."""

    def __init__(self):
        self.proc: subprocess.Popen | None = None
        self.comando = ""
        self.pasta = ""
        self.log: deque[str] = deque(maxlen=400)
        self.codigo: int | None = None
        self.inicio = 0.0
        self.fim = 0.0
        self.cancelado = False
        self.arq_log: Path | None = None
        self.prog: dict | None = None          # último evento de progresso estruturado
        self.prog_t0: tuple[float, float] | None = None  # (instante, fração) do primeiro evento
        self.trava = threading.Lock()

    @property
    def rodando(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def iniciar(self, comando: str, pasta: str, args: list[str]) -> None:
        with self.trava:
            if self.rodando:
                abort(409, f"já existe uma tarefa rodando ({self.comando})")
            self.comando, self.pasta = comando, pasta
            self.log.clear()
            self.codigo, self.inicio, self.fim = None, time.time(), 0.0
            self.cancelado = False
            self.arq_log = None
            self.prog = self.prog_t0 = None
            try:  # log completo da tarefa em <pasta>/_saida/logs (o da tela guarda só as últimas linhas)
                dir_logs = Path(pasta) / midia.PASTA_SAIDA / "logs"
                dir_logs.mkdir(parents=True, exist_ok=True)
                self.arq_log = dir_logs / f"{datetime.now():%Y%m%d-%H%M%S}_{comando}.log"
            except OSError:
                pass
            env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
            cmd = [PYTHON, "-u", str(RAIZ / "drone.py"), comando, pasta, *args]
            self._anotar("$ drone.py " + " ".join([comando, pasta, *args]))
            self.proc = subprocess.Popen(cmd, cwd=RAIZ, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            threading.Thread(target=self._ler, args=(self.proc,), daemon=True).start()

    def _ler(self, proc: subprocess.Popen) -> None:
        for linha in iter(proc.stdout.readline, b""):
            txt = linha.decode("utf-8", errors="replace").rstrip()
            ev = progresso.ler(txt)
            if ev is not None:  # progresso estruturado: vai para a barra, não para o log
                self.prog = {**ev, "t": time.time()}
                if self.prog_t0 is None:
                    self.prog_t0 = (time.time(), float(ev.get("frac", 0.0)))
                continue
            self._anotar(txt)
        proc.wait()
        self.codigo, self.fim = proc.returncode, time.time()
        self._anotar(f"[fim: código {self.codigo}, {self.fim - self.inicio:.0f}s]", so_arquivo=True)
        if self.comando == "triagem" and self.codigo == 0:
            _proxies_depois_da_triagem(Path(self.pasta))

    def _anotar(self, linha: str, so_arquivo: bool = False) -> None:
        if not so_arquivo:
            self.log.append(linha)
        if self.arq_log:
            try:
                with self.arq_log.open("a", encoding="utf-8") as f:
                    f.write(linha + "\n")
            except OSError:
                pass

    def cancelar(self) -> None:
        if self.rodando:
            self.cancelado = True
            # /T derruba também os ffmpeg filhos
            subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T", "/F"], capture_output=True)
            self._anotar("cancelado pelo usuário")

    def estado(self) -> dict:
        linhas = list(self.log)
        frac = float(self.prog["frac"]) if self.prog else _progresso(linhas)
        restante = None
        if self.prog and self.prog_t0 and self.rodando:
            t0, f0 = self.prog_t0
            feito = frac - f0
            if feito >= 0.04 and time.time() - t0 >= 2:  # ritmo já estável o bastante para estimar
                restante = round((time.time() - t0) / feito * (1 - frac))
        return {"rodando": self.rodando, "comando": self.comando, "pasta": self.pasta, "codigo": self.codigo,
                "inicio": self.inicio, "fim": self.fim, "cancelado": self.cancelado, "log": linhas[-200:],
                "progresso": frac, "etapa": (self.prog or {}).get("etapa"), "restante_s": restante}


def _progresso(linhas: list[str]) -> float | None:
    """Fração concluída pelo texto do log (reserva para comandos sem progresso estruturado): linhas
    '[ 3/34]' ou 'renderizando N planos' + '  NN cXXX'."""
    frac = None
    total = feitos = 0
    for ln in linhas:
        if m := re.search(r"\[\s*(\d+)/(\d+)\]", ln):
            frac = int(m.group(1)) / int(m.group(2))
        elif m := re.search(r"renderizando (\d+) planos", ln):
            total, feitos, frac = int(m.group(1)), 0, 0.0
        elif total and re.match(r"\s+\d{2} c\d{3} ", ln):
            feitos += 1
            frac = 0.95 * feitos / total  # falta juntar e o áudio
        if re.match(r"(FINAL:|PRÉVIA:|takes em|contact sheet:|comparação:|folha:|clipe antes)", ln.strip()):
            frac = 1.0
    return frac


JOB = Job()


def _fila_proxies():
    from dronetools import proxy

    global FILA
    if FILA is None:
        FILA = proxy.Fila(pausar=lambda: JOB.rodando)   # durante um render, a fila espera
    return FILA


FILA = None


def _proxies_depois_da_triagem(pasta: Path) -> None:
    """As versões leves da prévia ao vivo, em segundo plano: primeiro os takes dos storyboards do voo,
    depois os das cenas aprovadas."""
    try:
        tri = projeto.ler_triagem(pasta) or {}
        sb = []
        for arq in (pasta / midia.PASTA_EDICAO).rglob("planos/*.json"):
            try:
                sb += [p["arquivo"] for p in faixas.todas(projeto.ler_json(arq).get("planos", []))]
            except (ValueError, OSError, AttributeError):
                pass
        cenas = sorted(tri.get("cenas", []), key=lambda c: -float(c.get("nota", 0)))
        resto = [c["arquivo"] for c in cenas if c.get("selecionada") and not c.get("nunca")]
        fila = _fila_proxies()
        fila.pedir(pasta, sb, frente=True)
        fila.pedir(pasta, resto)
    except Exception:  # noqa: BLE001 — a fila é um extra: nunca derruba a tarefa
        traceback.print_exc()

COMANDOS = {"triagem", "cor", "vertical", "reels", "youtube", "takes", "tracado", "ilusao", "pixel"}


def _montar_args(comando: str, o: dict) -> list[str]:
    """Converte as opções da interface em argumentos do CLI (lista fechada, sem shell)."""
    a: list[str] = []

    def num(chave, flag):
        if o.get(chave) not in (None, ""):
            a.extend([flag, str(float(o[chave]))])

    def txt(chave, flag):
        if o.get(chave):
            a.extend([flag, str(o[chave])])

    def flag(chave, f):
        if o.get(chave):
            a.append(f)

    if comando == "triagem":
        for k, f in [("corte_inicio", "--corte-inicio"), ("corte_fim", "--corte-fim"), ("dur_min", "--dur-min"),
                     ("tremor_max", "--tremor-max"), ("velocidade_max", "--velocidade-max"),
                     ("brilho_min", "--brilho-min"), ("manobra_min", "--manobra-min")]:
            num(k, f)
        if o.get("corte_auto") is False:
            a.append("--sem-corte-auto")
        if o.get("limites_adaptativos") is False:
            a.append("--sem-limites-adaptativos")
        if o.get("manter_manuais") is False:
            a.append("--ignorar-manuais")
    if comando in ("cor", "vertical", "reels", "youtube", "takes", "ilusao"):
        if comando == "cor":
            txt("looks", "--look")
        else:
            txt("look", "--look")
        num("intensidade", "--intensidade")
        txt("lut", "--lut")
        num("lut_intensidade", "--lut-intensidade")
    if comando == "cor":
        flag("antes_depois", "--antes-depois")
        flag("normalizar", "--normalizar")
    if comando == "vertical":
        txt("modo", "--modo")
        flag("render", "--render")
    if comando in ("reels", "youtube"):
        if o.get("modelo_titulo") in ("aviao", "minimo", "cinema", "legenda"):
            a.extend(["--modelo-titulo", o["modelo_titulo"]])
        if o.get("marca") is False:
            a.append("--sem-marca")
        if o.get("vinheta") is False:
            a.append("--sem-vinheta")
        if o.get("capa_linha") is False:
            a.append("--sem-capa-linha")
        if re.fullmatch(r"auto|\d{8}_\d{4}", str(o.get("final_tracado") or "")):
            a.extend(["--final-tracado", o["final_tracado"]])
    if comando == "reels" and o.get("destino") in ("reels", "feed45", "quadrado"):
        a.extend(["--destino", o["destino"]])
    if comando in ("reels", "youtube") and (o.get("do_storyboard") or o.get("previa")):
        a.append("--do-storyboard")
        flag("previa", "--previa")
        txt("titulo", "--titulo")
        txt("subtitulo", "--subtitulo")
        flag("sem_fade", "--sem-fade")
    elif comando in ("reels", "youtube"):
        txt("musica", "--musica")
        num("duracao", "--duracao")
        num("inicio_musica", "--inicio-musica")
        num("plano_min", "--plano-min")
        num("plano_max", "--plano-max")
        if str(o.get("versao", "")).strip().lower() == "nova":
            a.extend(["--versao", "nova"])
        if o.get("ordem") in ("musica", "voo"):
            a.extend(["--ordem", o["ordem"]])
        txt("titulo", "--titulo")
        txt("subtitulo", "--subtitulo")
        flag("speed_ramp", "--speed-ramp")
        num("rampa", "--rampa")
        num("lento", "--lento")
        flag("sem_fade", "--sem-fade")
        if str(o.get("fps", "")) in ("30", "25", "24"):
            a.extend(["--fps", str(o["fps"])])
        flag("conform", "--conform")
        if o.get("camera_lenta") is False:
            a.append("--sem-camera-lenta")
        if o.get("zoom_lento") is False:
            a.append("--sem-zoom-lento")
        if comando == "reels":
            a.extend(["--trios", str(int(o.get("trios") or 0))])
    if comando in ("reels", "youtube", "takes") and o.get("normalizar") is False:
        a.append("--sem-normalizar")
    if comando in ("reels", "youtube", "takes") and o.get("recorte"):
        a.extend(["--recorte", _recorte(o["recorte"])])
    if comando == "reels" and not o.get("do_storyboard") and not o.get("previa"):
        txt("modo", "--modo")
    if comando == "youtube":
        txt("resolucao", "--resolucao")
    if comando == "takes":
        txt("formato", "--formato")
        if o.get("qualidade") in ("original", "4k", "1080"):
            a.extend(["--qualidade", o["qualidade"]])
        txt("destino", "--destino")
        txt("nome", "--nome")
    if comando == "tracado":  # o filme; o pôster sai na hora (api_tracado_poster)
        a.append("--filme")
        txt("voo", "--voo")
        txt("nome", "--nome")
    if comando == "ilusao":
        from dronetools import soltas

        p = o.get("pedido") or {}
        if p.get("tipo") not in ilusoes.TIPOS or not p.get("cenas") or p.get("formato") not in soltas.FORMATOS:
            abort(400, "pedido incompleto")
        a.extend(["--tipo", p["tipo"], "--cenas", ",".join(str(c) for c in p["cenas"]), "--destino", p["formato"],
                  "--duracao", str(float(p["dur"])), "--passagem", str(float(p.get("passagem") or 0.5)),
                  "--ajustes", json.dumps(p.get("ajustes") or {})])
        if p.get("inicios"):
            a.append("--inicios=" + ",".join("" if x is None else str(float(x)) for x in p["inicios"]))
        flag("previa", "--previa")
        if o.get("marca") is False:
            a.append("--sem-marca")
        if o.get("normalizar") is False:
            a.append("--sem-normalizar")
    if comando == "pixel":
        a.extend(["--cena", str(o.get("cena") or abort(400, "cena não informada"))])
        if o.get("marca") is False:
            a.append("--sem-marca")
        if o.get("gif") is False:
            a.append("--sem-gif")
    if comando in ("vertical", "takes") and o.get("cenas"):
        a.extend(["--cenas", ",".join(o["cenas"])])
    return a


# --------------------------------------------------------------------------- rotas: páginas e arquivos

@app.before_request
def so_local():
    """Só atende quem chama pelo próprio PC: um site externo que aponte seu domínio para 127.0.0.1
    (DNS rebinding) chega com outro cabeçalho Host e é recusado."""
    host = (request.host or "").rsplit(":", 1)[0].strip("[]").lower()
    if host not in ("127.0.0.1", "localhost", "::1"):
        abort(403, "acesso só pelo próprio computador")


@app.get("/")
def index():
    return send_from_directory(WEB, "index.html")


@app.get("/web/<path:nome>")
def estatico(nome):
    return send_from_directory(WEB, nome)


@app.get("/arquivo")
def arquivo():
    """Serve só arquivos dentro de <pasta>/_saida (miniaturas, folhas, prévias) ou da pasta de vídeos prontos."""
    pasta = _pasta(request.args.get("pasta"))
    alvo = (pasta / request.args.get("rel", "")).resolve()
    if not (_dentro(pasta / midia.PASTA_SAIDA, alvo) or _dentro(midia.PASTA_FINAIS, alvo)) or not alvo.is_file():
        abort(404)
    g = request.args.get("girar", "")
    if g in ("90", "-90") and alvo.suffix.lower() in (".jpg", ".jpeg", ".png"):   # a miniatura do take que entra girado
        from PIL import Image

        with Image.open(alvo) as im:
            im = im.convert("RGB").transpose(Image.Transpose.ROTATE_270 if g == "90" else Image.Transpose.ROTATE_90)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=88)
        buf.seek(0)
        return send_file(buf, mimetype="image/jpeg", max_age=0)
    return send_file(alvo, conditional=True, max_age=0)


# --------------------------------------------------------------------------- rotas: API

@app.get("/api/inicio")
def api_inicio():
    from dronetools import looks, melhores, montagem, titulo

    pasta_luts, pasta_voos = cor.pasta_luts(), config.pasta_voos()
    luts = [p.stem for p in sorted(pasta_luts.glob("*.cube"))] if pasta_luts.is_dir() else []
    voos = []
    base_melhores = config.pasta_melhores()
    if melhores.eh(base_melhores):
        voos.append({"pasta": str(base_melhores.resolve()), "nome": "Melhores takes", "videos": len(melhores.ler(base_melhores)),
                     "hiperlapses": 0, "triado": projeto.foi_triado(base_melhores), "melhores": True})
    if pasta_voos.is_dir():
        for d in sorted(pasta_voos.rglob("*")):
            if d.is_dir() and not {midia.PASTA_SAIDA, midia.PASTA_EDICAO} & set(d.parts) \
                    and not _dentro(midia.PASTA_FINAIS, d) and not _dentro(base_melhores, d):
                n = sum(1 for f in d.iterdir() if f.is_file() and f.suffix.lower() in midia.EXTENSOES_VIDEO)
                hls = len(hiperlapse.listar(d))  # um hiperlapse sozinho já é um voo: as fotos são da DJI
                if n >= 2 or hls:
                    voos.append({"pasta": str(d), "nome": d.relative_to(pasta_voos).as_posix(), "videos": n,
                                 "hiperlapses": hls, "triado": projeto.foi_triado(d)})
    return jsonify({
        "looks": looks.para_a_tela(),
        "luts": [{"nome": n, "log": cor.lut_parece_log(Path(n))} for n in luts],
        "voos": voos,
        "encoder_h264": midia.escolher_encoder("h264"),
        "encoder_hevc": midia.escolher_encoder("hevc"),
        "formatos": {k: {"rotulo": montagem.ROTULOS.get(k, k), "largura": f.largura, "altura": f.altura,
                         "dur_min": f.dur_min, "dur_max": f.dur_max, "plano_min": f.plano_min,
                         "plano_max": f.plano_max, "recortado": f.recortado}
                     for k, f in montagem.FORMATOS.items()},
        "modelos_titulo": titulo.MODELOS,
        "zona_916": titulo.ZONA_916,
        "marca": _resumo_marca(),
        **_estilos(),
    })


def _estilos() -> dict:
    from dronetools import estilo

    lista = estilo.listar()
    return {"estilos": lista, "estilo_padrao": estilo.padrao(lista)}


@app.post("/api/estilo/padrao")
def api_estilo_padrao():
    """"Salvar como meu padrão": as opções da tela viram o estilo em que os voos novos abrem."""
    from dronetools import estilo

    try:
        estilo.salvar_meu_padrao((request.get_json() or {}).get("estilo") or {})
    except midia.ErroMidia as e:
        abort(422, str(e))
    except OSError as e:
        abort(400, f"não consegui salvar: {e}")
    return jsonify(_estilos())


def _resumo_marca() -> dict:
    cfg = config.carregar()
    v = cfg["vinheta"]
    return {"marca": bool(config.arquivo_existente(cfg["marca"]["arquivo"])),
            "posicao": cfg["marca"]["posicao"],
            "abertura": bool(config.arquivo_existente(v["abertura"])),
            "encerramento": bool(config.arquivo_existente(v["encerramento"]))}


@app.get("/api/voo")
def api_voo():
    from dronetools import melhores

    pasta = _pasta(request.args.get("pasta"))
    saida = pasta / midia.PASTA_SAIDA
    avisos: list[str] = []
    projeto.preparar(pasta)  # voo de antes da divisão _edicao/_saida
    try:
        tri = projeto.ler_triagem(pasta, avisos)
    except midia.ErroMidia as e:  # o resto do voo (vídeos prontos, ajustes) continua abrindo
        tri = None
        avisos.append(str(e))
    if tri and projeto.falta_analise(pasta):
        avisos.append("as miniaturas e medições deste voo foram apagadas: rode a triagem para refazê-las. As suas "
                      "escolhas continuam guardadas")
    guardados = melhores.estado(pasta, (tri or {}).get("cenas", []))
    novos = guardados["novos"] = melhores.sem_triagem(pasta, tri) if guardados["biblioteca"] else 0
    if tri and novos:
        avisos.append(f"{novos} take{'s novos' if novos > 1 else ' novo'} na biblioteca: clique em Rodar triagem para "
                      f"{'eles aparecerem' if novos > 1 else 'ele aparecer'} aqui")
    finais = _finais(pasta)
    comparacoes = []
    if (saida / "cor").is_dir():
        for f in sorted((saida / "cor").glob("*"), key=lambda f: -f.stat().st_mtime):
            if f.is_file():     # quadros\ são da galeria de looks
                comparacoes.append({"nome": f.name, "rel": _rel(pasta, f), "mtime": f.stat().st_mtime})
    return jsonify({
        "avisos": avisos,
        "pasta": str(pasta), "nome": pasta.name,
        "videos": len(midia.listar_videos(pasta)),
        "hiperlapses": _hiperlapses(pasta, avisos),
        "triagem": tri, "finais": finais, "cor": comparacoes, "projeto": _ler_projeto(pasta),
        "recortes": _recortes(pasta, tri), "melhores": guardados,
        "miniaturas": _miniaturas(pasta, tri),
        "espaco_livre_gb": round(midia.espaco_livre(pasta) / 1e9, 1),
    })


def _hiperlapses(pasta: Path, avisos: list[str]) -> list[dict]:
    """Resumo de cada hiperlapse do voo (fotos, escolhas, durações possíveis, se o vídeo está em dia)."""
    out = []
    for n in hiperlapse.listar(pasta):
        try:
            out.append(hiperlapse.resumo(pasta, n))
        except (OSError, ValueError, midia.ErroMidia) as e:
            avisos.append(f"hiperlapse {n}: não consegui ler as fotos ({e})")
    if not out and hiperlapse.eh_hiperlapse(pasta):
        avisos.append("esta pasta é um hiperlapse (só fotos). Abra a pasta de cima: lá ele entra como um take do voo")
    return out


@app.post("/api/hiperlapse")
def api_hiperlapse():
    """Guarda as escolhas de um hiperlapse (quadros por foto, estabilizar, corrigir a câmera). O vídeo é refeito na
    próxima triagem, que a tela roda logo depois."""
    d = request.get_json() or {}
    pasta = _pasta(d.get("pasta"))
    if JOB.rodando and JOB.comando == "triagem":
        abort(409, "aguarde a triagem terminar")
    nome = str(d.get("nome") or "")
    if Path(nome).name != nome or nome.startswith((".", "_")) or not hiperlapse.eh_hiperlapse(pasta / nome):
        abort(404, "hiperlapse não encontrado")
    mudancas = {k: d[k] for k in ("quadros_por_foto", "estabilizar", "corrigir_camera") if k in d}
    try:
        hiperlapse.salvar_opcoes(pasta, nome, mudancas)
    except ValueError as e:
        abort(400, str(e))
    except OSError as e:
        abort(400, f"não consegui salvar: {e}")
    return jsonify(hiperlapse.resumo(pasta, nome))


def _montagens_por_final(pasta: Path) -> dict[str, tuple[Path, dict]]:
    """Nome atual do vídeo final -> (pasta da versão, montagem.json) — o plano que gerou cada vídeo pronto.
    "final" vem com o lugar onde o vídeo está hoje, mesmo renomeado ou movido (ver finais.py)."""
    from dronetools import finais, montagem

    todas = {d: j for d, j in montagem.montagens_do_voo(pasta).items() if j.get("final")}
    onde = finais.localizar(todas)
    out: dict[str, tuple[Path, dict]] = {}
    for d, j in sorted(todas.items(), key=lambda x: x[0] in onde):  # quem tem vídeo fica com o nome
        f = onde.get(d) or Path(j["final"])
        out[f.name] = (d, {**j, "final": str(f), "final_original": j["final"]})
    return out


def _capa_do_final(f: Path, j: dict | None) -> Path | None:
    """A capa ao lado do vídeo; se ele foi renomeado ou movido, a que ficou no lugar original."""
    for base in (f, Path((j or {}).get("final_original") or f)):
        capa = base.with_name(base.stem + "_capa.jpg")
        if capa.exists():
            return capa
    return None


def _arqs_finais(pasta: Path, montagens: dict[str, tuple[Path, dict]] | None = None) -> dict[str, Path]:
    """Vídeos prontos do voo, por nome: os da pasta de vídeos prontos (achados pelo montagem.json, já que a
    pasta é de todos os voos) e os antigos em <pasta>/_saida/final."""
    out: dict[str, Path] = {}
    antigo = midia.dir_final_antigo(pasta)
    if antigo.is_dir():
        out.update((x.name, x) for x in antigo.glob("*.mp4") if ".tmp" not in x.name)
    for _, j in (montagens if montagens is not None else _montagens_por_final(pasta)).values():
        f = Path(j["final"])
        if f.suffix.lower() == ".mp4" and _dentro(midia.PASTA_FINAIS, f) and f.is_file():
            out[f.name] = f
    return out


def _finais(pasta: Path) -> list[dict]:
    """Vídeos prontos do voo, do mais novo ao mais antigo, com formato, música, versão e se foi postado."""
    from dronetools import artes, montagem

    montagens = _montagens_por_final(pasta)
    out = []
    for f in sorted(_arqs_finais(pasta, montagens).values(), key=lambda f: -f.stat().st_mtime):
        d, j = montagens.get(f.name, (None, None))
        capa = _capa_do_final(f, j)
        item = {"nome": f.name, "rel": _rel(pasta, f), "mb": round(f.stat().st_size / 1e6, 1),
                "capa": _rel(pasta, capa) if capa else None, "mtime": f.stat().st_mtime,
                "capa_mtime": capa.stat().st_mtime if capa else None}
        if j:
            item.update(formato=j.get("formato"), musica=Path(j.get("musica", "")).stem,
                        versao=j.get("versao_montagem"), duracao=j.get("duracao"), planos=len(j.get("planos", [])),
                        bpm=j.get("bpm"), postado=j.get("postado"), renderizado_em=j.get("renderizado_em"),
                        fps=j.get("fps"), trecho=(j.get("trecho") or {}).get("descricao"), cor=j.get("cor"),
                        titulo=j.get("titulo"), recorte=j.get("recorte_nome") or j.get("recorte"),
                        conferencia=j.get("conferencia"), audio=j.get("audio"))
            if capa and montagem.aceita_linha(j.get("formato")):
                info = j.get("capa") or {}
                nome = (info.get("linha") or info.get("linha_guardada") or {}).get("nome")
                item.update(capa_linha=bool(info.get("linha")),
                            capa_nome=artes.nome_do_titulo(j.get("titulo")) if nome is None else nome)
        out.append(item)
    return out


def _miniaturas(pasta: Path, tri: dict | None) -> dict[str, list[int]]:
    """Segundos com miniatura em cache (1 por segundo) de cada arquivo: o scrub da triagem usa isso."""
    out: dict[str, list[int]] = {}
    cache = pasta / midia.PASTA_SAIDA / "triagem" / "cache"
    for a in (tri or {}).get("arquivos", []):
        d = cache / Path(a["arquivo"]).stem
        if d.is_dir():
            out[a["arquivo"]] = sorted(int(f.stem) for f in d.glob("*.jpg") if f.stem.isdigit())
    return out


def _ler_projeto(pasta: Path) -> dict:
    try:
        return _ler_json(projeto.arq_projeto(pasta)) or {}
    except ValueError:
        return {}


@app.post("/api/projeto")
def api_projeto():
    """Guarda ajustes deste voo (título, música, cor…) para não vazarem para outro voo."""
    d = request.get_json()
    pasta = _pasta(d.get("pasta"))
    proj = _ler_projeto(pasta)
    for k, v in (d.get("ajustes") or {}).items():
        if k in CHAVES_PROJETO and isinstance(v, CHAVES_PROJETO[k]):
            if k == "perfil_cor" and v not in PERFIS_COR:
                abort(400, "perfil de cor inválido")
            proj[k] = v
    if proj.get("perfil_cor") == "auto":
        proj.pop("perfil_cor")
    arq = projeto.arq_projeto(pasta)
    _gravar_json(arq, proj)
    return jsonify(proj)


_trava_triagem = threading.Lock()


@app.post("/api/triagem/cena")
def api_triagem_cena():
    """Edição à mão de uma cena: incluir/tirar, ★ obrigatória, ⛔ nunca usar, novo início/fim."""
    d = request.get_json()
    pasta = _pasta(d.get("pasta"))
    if JOB.rodando and JOB.comando == "triagem":
        abort(409, "aguarde a triagem terminar")
    mudancas = {k: d[k] for k in ("selecionada", "estrela", "nunca", "inicio", "fim") if k in d}
    with _trava_triagem:
        doc = projeto.ler_triagem(pasta) or abort(404)
        try:
            cena, eventos = projeto.editar_cena(doc, d.get("id", ""), mudancas)
        except KeyError:
            abort(404, "cena não encontrada")
        except (TypeError, ValueError) as e:
            abort(400, str(e))
        projeto.salvar_triagem(pasta, doc)
    for evento, extra in eventos:
        gabarito.registrar(pasta, evento, cena, **extra)
    # mudar o trecho pode criar a cena "cortado à mão" e aparar vizinhas: a tela recebe a lista toda
    return jsonify({"resumo": doc["resumo"], "cena": cena,
                    "cenas": doc["cenas"] if "inicio" in mudancas or "fim" in mudancas else None})


@app.post("/api/melhores")
def api_melhores():
    """Guarda uma cena na biblioteca dos melhores takes (cópia sem recodificar) ou tira de lá (apaga a cópia)."""
    from dronetools import melhores

    d = request.get_json()
    pasta = _pasta(d.get("pasta"))
    cenas = (projeto.ler_triagem(pasta) or abort(404, "rode a triagem primeiro"))["cenas"]
    cena = next((c for c in cenas if c["id"] == d.get("id")), None) or abort(404, "cena não encontrada")
    try:
        if d.get("guardar"):
            melhores.guardar(pasta, cena)
        else:
            base = pasta if melhores.eh(pasta) else config.pasta_melhores()
            if JOB.rodando and Path(JOB.pasta) == base.resolve():
                abort(409, "aguarde a tarefa da biblioteca terminar")
            nome = cena["arquivo"] if base == pasta else melhores.achar(base, pasta, cena)
            melhores.tirar(base, nome or abort(404, "este take não está na biblioteca"))
            if base == pasta:
                cenas = (projeto.ler_triagem(pasta) or {}).get("cenas", [])
    except midia.ErroMidia as e:
        abort(422, str(e))
    return jsonify(melhores.estado(pasta, cenas))


@app.get("/api/takes")
def api_takes():
    """Quantos takes, quanto tempo e quanto espaço a exportação vai levar, e o nome padrão dos arquivos."""
    from dronetools import takes

    pasta = _pasta(request.args.get("pasta"))
    qualidade, formato = request.args.get("qualidade"), request.args.get("formato")
    if qualidade not in takes.QUALIDADES or formato not in ("original", "vertical", "horizontal"):
        abort(400, "opção inválida")
    rec, destino = _recorte(request.args.get("recorte")), request.args.get("destino")
    try:
        return jsonify({**takes.estimar(pasta, qualidade, formato, rec, Path(destino) if destino else None),
                        "nome": takes.nome_padrao(pasta, rec), "ja_exportou": takes.ultima_pasta(pasta) is not None})
    except midia.ErroMidia as e:
        abort(422, str(e))


@app.post("/api/proxy")
def api_proxy():
    """Versão leve (540p) de um take para o player da triagem; gerada na primeira vez."""
    from dronetools import proxy

    d = request.get_json()
    pasta = _pasta(d.get("pasta"))
    try:
        arq = proxy.gerar(pasta, Path(d.get("arquivo", "")).name)
    except midia.ErroMidia as e:
        abort(422, str(e))
    return jsonify({"rel": _rel(pasta, arq), "mtime": arq.stat().st_mtime})


# --------------------------------------------------------------------------- recortes

def _recorte(valor: str | None) -> str | None:
    """Nome curto de um recorte vindo da tela (None = triagem geral)."""
    if not valor:
        return None
    if not projeto.SLUG_RECORTE.fullmatch(str(valor)):
        abort(400, "recorte inválido")
    return str(valor)


def _recortes(pasta: Path, tri: dict | None) -> list[dict]:
    from dronetools import montagem, recortes

    cenas = [dict(c) for c in (tri or {}).get("cenas", [])]    # cópias: a marca do giro não vai parar na triagem
    if cenas:
        montagem.marcar_giros(pasta, cenas)     # no 16:9 a vertical que gira também conta
    return [recortes.resumo(r, cenas) for r in recortes.listar(pasta)]


@app.get("/api/recortes")
def api_recortes_lista():
    pasta = _pasta(request.args.get("pasta"))
    tri = projeto.ler_triagem(pasta)
    return jsonify({"recortes": _recortes(pasta, tri)})


@app.get("/api/recortes/sugestoes")
def api_recortes_sugestoes():
    """Um recorte por lugar do voo (pelo GPS), para os lugares que ainda não têm um."""
    from dronetools import recortes

    pasta = _pasta(request.args.get("pasta"))
    return jsonify({"sugestoes": recortes.sugestoes(pasta, (projeto.ler_triagem(pasta) or {}).get("cenas", []))})


@app.post("/api/recortes")
def api_recortes():
    """Recortes do voo: criar, apagar, pôr/tirar cenas. Não mexe na triagem (usar/não usar, ★, ⛔) nem no
    gabarito: tirar uma cena boa do recorte não quer dizer que ela é ruim."""
    from dronetools import recortes

    d = request.get_json()
    pasta = _pasta(d.get("pasta"))
    acao = d.get("acao")
    if acao not in ("criar", "apagar", "cenas"):
        abort(400, "ação inválida")
    with _trava_triagem:
        tri = projeto.ler_triagem(pasta) or abort(404, "rode a triagem primeiro")
        criado = None
        try:
            if acao == "criar":
                ids = d.get("ids") or []
                if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
                    abort(400, "ids inválidos")
                criado = recortes.criar(pasta, str(d.get("nome") or ""), tri["cenas"], ids)["recorte"]
            elif acao == "apagar":
                if JOB.rodando:
                    abort(409, "aguarde a tarefa atual terminar")
                recortes.apagar(pasta, _recorte(d.get("recorte")) or abort(400, "recorte não informado"))
            else:
                ids = d.get("ids")
                if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
                    abort(400, "ids inválidos")
                rec = recortes.carregar(pasta, _recorte(d.get("recorte")) or abort(400, "recorte não informado"))
                recortes.salvar(pasta, recortes.alterar(rec, tri["cenas"], ids, bool(d.get("incluir"))))
        except midia.ErroMidia as e:
            abort(422, str(e))
    return jsonify({"recortes": _recortes(pasta, tri), "criado": criado})


# --------------------------------------------------------------------------- storyboard (plano editável)

_trava_plano = threading.Lock()
FORMATOS_UI = ("reels", "feed45", "quadrado", "youtube", "youtube1080")


def _formato(valor: str | None) -> str:
    if valor not in FORMATOS_UI:
        abort(400, "formato inválido")
    return valor


def _plano_para_tela(pasta: Path, doc: dict | None) -> dict:
    """Rascunho + o que a tela precisa para desenhar cada plano (miniatura, recorte 9:16, manobra, até onde a cena
    vai) e o que dá para desfazer."""
    from dronetools import cor_cena, girar, historico, legenda, montagem, vertical, vista

    if not doc:
        return {"plano": None}
    try:
        tri = projeto.carregar_triagem(pasta)
    except midia.ErroMidia:
        tri = {"cenas": []}
    por_id = {c["id"]: c for c in tri["cenas"]}
    cache = pasta / midia.PASTA_SAIDA / "triagem" / "cache"
    vert = montagem.FORMATOS[doc["formato"]].recortado
    onde = girar.destino(montagem.FORMATOS[doc["formato"]])     # para onde o take gira (no 16:9, o vertical deita)
    try:
        enq = vertical.carregar_planos(projeto.arq_enquadramento(pasta)) if onde or vert else {}
    except midia.ErroMidia:
        if vert:
            raise
        enq = {}       # no 16:9 ele só diz se a vertical gira; o render avisa do JSON quebrado
    cores = cor_cena.ler(pasta)
    vista.marcar_lugares(tri["cenas"], vista.Vistas(pasta / midia.PASTA_SAIDA / "triagem"))

    def ver(p: dict, enquadra: bool = True, tela: str | None = onde) -> tuple[dict, dict | None]:
        c = por_id.get(p["cena"])
        if c is None or c["arquivo"] != p["arquivo"]:
            c = montagem.cena_do_plano(tri["cenas"], p)
        meio = p["inicio_fonte"] + p["dur_fonte"] / 2
        pasta_th = cache / Path(p["arquivo"]).stem
        thumbs = [f for f in pasta_th.glob("*.jpg") if f.stem.isdigit()] if pasta_th.is_dir() else []
        img = min(thumbs, key=lambda f: abs(int(f.stem) - meio)) if thumbs else None
        x, g = None, 0
        if c is not None:
            pv = vertical.plano_da_cena(enq, c)
            g = girar.para(c, pv, tela)           # entra girado e inteiro: a miniatura vem girada, sem recorte
            if vert and not g and enquadra and p["orientacao"] == "horizontal":
                x = round(vertical.posicao(pv, meio), 3) if pv and "modo" in pv else None
        return {"img": _rel(pasta, img) if img else None, "x": x, "girar": g,
                "manobra": (c or {}).get("manobra", ""), "cena": c["id"] if c else None, "estrela": bool((c or {}).get("estrela")),
                "cena_ini": c["inicio"] if c else None, "cena_fim": c["fim"] if c else None,
                "nunca": bool((c or {}).get("nunca")), "sumiu": c is None, "curto": midia.nome_curto(p["arquivo"]),
                # no 16:9, uma vertical que você mandou não girar sairia recortada: o card pede para trocar
                "fora": not vert and tela == "horizontal" and p["orientacao"] == "vertical" and not g,
                "cor": cor_cena.da_cena(cores, c) or None}, c
    def tira(q: dict, c: dict | None, h: int) -> float | None:
        """Num take vertical de uma faixa: onde fica a tira que aparece, em % (0 = em cima), para a miniatura."""
        fmt = montagem.FORMATOS[doc["formato"]]
        try:
            info = midia.probe(midia.caminho_take(pasta, q["arquivo"]))
        except midia.ErroMidia:
            return None
        k = faixas.janela(fmt.largura, h, info.largura_exib, info.altura_exib)
        if k >= 1:
            return None
        pv = vertical.plano_da_cena(enq, c) if c is not None else None
        centro = vertical.posicao(pv, q["inicio_fonte"] + q["dur_fonte"] / 2) if pv and pv.get("modo") not in (None, "nativo") else 0.5
        return round(faixas.deslocamento(centro, k) * 100, 1)

    visual, onde_gira, onde = [], onde, None
    girou = enq_arq.stat().st_mtime if (enq_arq := projeto.arq_enquadramento(pasta)).is_file() else 0
    for p in doc["planos"]:
        il = p.get("ilusao")
        inteiro = il and il["tipo"] != "virada"            # o take não é recortado nem girado: a ilusão escolhe o que mostrar
        v, c = ver(p, not p.get("faixas") or il, None if inteiro else onde_gira)
        if il:
            v["ilusao"] = hashlib.md5(json.dumps([p, cores, girou], sort_keys=True).encode()).hexdigest()[:12]
        lugar = (c or {}).get("_lugar")
        mudou, onde = onde is not None and lugar not in (None, onde), onde if lugar is None else lugar
        v |= {"voo": legenda.dados_do_voo(pasta, p), "mudou_lugar": mudou}
        if il and p.get("faixas"):
            v["faixas"] = [ver(q, True, None if inteiro else onde_gira)[0] for q in faixas.partes(p)]
        elif p.get("faixas"):   # 3 takes juntos: o de cada faixa, de cima para baixo
            v["faixas"] = []
            for q, h in zip(faixas.partes(p), faixas.alturas(montagem.FORMATOS[doc["formato"]].altura)):
                vq, cq = ver(q, False, "horizontal")
                if q.get("orientacao") == "vertical" and not vq["girar"]:
                    vq["y"] = tira(q, cq, h)
                v["faixas"].append(vq)
        visual.append(v)
    previa = projeto.arq_previa(pasta, doc["formato"], doc.get("recorte"))
    return {"plano": doc, "visual": visual, "resumo": montagem.resumo_plano(doc).strip(),
            "historico": historico.resumo(pasta, doc["formato"], doc.get("recorte")),
            "previa": {"rel": _rel(pasta, previa), "mtime": previa.stat().st_mtime} if previa.exists() else None}


@app.get("/api/plano")
def api_plano():
    pasta = _pasta(request.args.get("pasta"))
    formato = _formato(request.args.get("formato"))
    recorte = _recorte(request.args.get("recorte"))
    return jsonify(_plano_para_tela(pasta, projeto.carregar_rascunho(pasta, formato, recorte)))


@app.post("/api/plano/montar")
def api_plano_montar():
    """Planeja (sem renderizar) com as opções da tela e guarda como storyboard deste formato."""
    from dronetools import historico, montagem

    d = request.get_json()
    pasta = _pasta(d.get("pasta"))
    formato = _formato(d.get("formato"))
    recorte = _recorte(d.get("recorte"))
    o = d.get("opcoes") or {}
    musica = Path(o.get("musica") or "")
    if musica.suffix.lower() not in EXTENSOES_AUDIO:
        abort(400, "escolha a música (mp3, m4a, wav, flac, aac, ogg)")

    def num(k, padrao=None):
        v = o.get(k)
        return float(v) if v not in (None, "") else padrao
    with _trava_plano:
        atual = projeto.carregar_rascunho(pasta, formato, recorte)
        versao = "nova" if d.get("nova") else int((atual or {}).get("versao_montagem", 1))
        try:
            doc = montagem.montar_plano(
                pasta, formato, musica, num("duracao", 20.0), num("inicio_musica"),
                num("rampa", 2.0) if o.get("speed_ramp") else 1.0, num("lento"), num("plano_min"),
                num("plano_max"), o.get("modo") or "fixo", versao,
                o.get("ordem") if o.get("ordem") in montagem.ORDENS else "musica",
                o.get("normalizar") is not False, atual,
                str(o.get("fps")) if str(o.get("fps")) in montagem.FPS_SAIDA else "30",
                bool(o.get("conform")), o.get("camera_lenta") is not False, recorte,
                bool(o.get("repetir")), o.get("zoom_lento") is not False, int(num("trios", 0)))
        except (TypeError, ValueError):
            abort(400, "opções inválidas")
        except midia.ErroMidia as e:
            abort(422, str(e))
        projeto.salvar_rascunho(pasta, formato, doc)
        if atual:
            historico.guardar(pasta, formato, atual, "montar de novo")
    gabarito.registrar(pasta, "storyboard_montar", None, formato=formato, versao=doc["versao_montagem"],
                       planos=[p["cena"] for p in faixas.todas(doc["planos"])], **({"recorte": recorte} if recorte else {}))
    return jsonify(_plano_para_tela(pasta, doc))


ACOES_PLANO = {  # ação -> o que aparece no desfazer
    "travar": "travar o plano {n}", "mover": "mover o plano {n}", "batidas": "mudar a duração do plano {n}",
    "trecho": "mudar o trecho do plano {n}", "zoom": "mudar o zoom do plano {n}",
    "nivelar": "nivelar o plano {n}", "legenda": "mudar a legenda do plano {n}", "cor": "mudar a cor da cena do plano {n}", "trocar": "trocar a cena do plano {n}", "sugerir": "trocar a cena do plano {n}",
    "nunca": "marcar ⛔ a cena do plano {n}", "tirar": "tirar o plano {n}", "dividir": "dividir o plano {n}",
    "inserir": "inserir depois do plano {n}", "regerar": "outra versão", "juntar": "juntar 3 takes no plano {n}",
    "separar": "separar os 3 takes do plano {n}", "faixas": "mudar a ordem dos takes do plano {n}",
    "ilusao": "pôr uma ilusão no plano {n}", "ilusao_ajuste": "ajustar a ilusão do plano {n}"}
NA_ILUSAO = {"separar": "desfazer a ilusão do plano {n}", "faixas": "trocar de lugar os takes do plano {n}"}
MARCAS_CENA = ("nunca", "selecionada", "estrela")


@app.post("/api/plano/editar")
def api_plano_editar():
    """Edições do storyboard: mover, trocar, sugerir (troca pela cena sugerida), nunca (marca a cena do
    plano ⛔ na triagem e troca os planos que a usavam), batidas, trecho (desliza dentro da cena), tirar, dividir,
    inserir, travar, legenda (texto na tela), cor (a da cena, que vale em todos os vídeos do voo), regerar (só os não travados),
    juntar (3 takes na mesma cena), separar e faixas (a ordem deles). Numa cena com 3 takes, `faixa` (0 a 2,
    de cima para baixo) diz em qual a edição mexe. `ilusao` (com o `tipo`) e `ilusao_ajuste` são do plano com ilusão
    (ilusoes_cenas.py), em que separar a desfaz e faixas troca os dois mundos de lugar. Cada uma vira um passo do desfazer."""
    from dronetools import cor_cena, historico, ilusoes_cenas, montagem

    d = request.get_json()
    pasta = _pasta(d.get("pasta"))
    formato = _formato(d.get("formato"))
    recorte = _recorte(d.get("recorte"))
    acao = d.get("acao")
    if acao not in ACOES_PLANO:
        abort(400, "ação inválida")
    if acao == "nunca" and JOB.rodando and JOB.comando == "triagem":
        abort(409, "aguarde a triagem terminar")
    extra: dict = {}
    eventos_cena: list = []
    marcas = cor_antes = None
    with _trava_plano:
        doc = projeto.carregar_rascunho(pasta, formato, recorte) or abort(404, "monte o storyboard primeiro")
        doc_antes = json.loads(json.dumps(doc))
        antes = doc_antes["planos"]
        feito = ACOES_PLANO[acao]
        if acao in NA_ILUSAO and any(p.get("ilusao") for p in antes if p["n"] == d.get("n")):
            feito, acao = NA_ILUSAO[acao], f"ilusao_{acao}"
        try:
            faixa = _faixa(d.get("faixa"))
            if acao == "nunca":
                id_cena = montagem.parte_n(doc, int(d["n"]), faixa)["cena"]
                with _trava_triagem:
                    tri = projeto.ler_triagem(pasta) or abort(404, "rode a triagem primeiro")
                    era = {c["id"]: {k: bool(c.get(k)) for k in MARCAS_CENA} for c in tri["cenas"]}
                    try:
                        cena, eventos_cena = projeto.editar_cena(tri, id_cena, {"nunca": True})
                    except KeyError:
                        abort(422, f"a cena {id_cena} não está mais na triagem")
                    projeto.salvar_triagem(pasta, tri)
                trocas = montagem.tirar_cena(montagem.contexto(pasta, doc), doc, id_cena)
                doc["editado"] = True
                d["cena"] = id_cena
                marcas = {"id": id_cena, "arquivo": cena["arquivo"], "antes": era[id_cena],
                          "depois": {k: bool(cena.get(k)) for k in MARCAS_CENA}}
                extra = {"triagem": {"cena": cena, "resumo": tri["resumo"]},
                         "trocas": [{"n": n, "cena": c} for n, c in trocas]}
            elif acao == "travar":
                montagem.travar(doc, int(d["n"]), bool(d.get("travado")))
            elif acao == "nivelar":
                montagem.nivelar(doc, int(d["n"]), float(d["graus"]), faixa)
            elif acao == "legenda":
                montagem.legendar(doc, int(d["n"]), d["legenda"])
            elif acao == "faixas":
                montagem.inverter(doc, int(d["n"]), int(d["de"]), int(d["para"]))
            elif acao == "cor":
                cor_antes = cor_cena.guardar(pasta, _cena_do_plano_n(pasta, doc, int(d["n"]), d.get("cena"), faixa), d["cor"])
                if cor_antes is None:   # nada mudou: não vira um passo do desfazer
                    return jsonify(_plano_para_tela(pasta, doc))
            else:
                ctx = montagem.contexto(pasta, doc)
                if acao == "mover":
                    montagem.mover(ctx, doc, int(d["n"]), int(d["para"]))
                elif acao == "batidas":
                    montagem.mudar_batidas(ctx, doc, int(d["n"]), int(d["batidas"]))
                elif acao == "trecho":
                    montagem.deslizar(ctx, doc, int(d["n"]), float(d["inicio"]), faixa)
                elif acao == "zoom":
                    montagem.mudar_zoom(ctx, doc, int(d["n"]), str(d["modo"]))
                elif acao == "tirar":
                    montagem.tirar(ctx, doc, int(d["n"]))
                elif acao == "dividir":
                    montagem.dividir(ctx, doc, int(d["n"]), _segundos(d.get("em")))
                elif acao == "inserir":
                    c, motivo = montagem.inserir(ctx, doc, int(d["n"]), d.get("cena"), _segundos(d.get("em")))
                    d["cena"] = c["id"]
                    extra = {"inserido": {"n": int(d["n"]) + 1, "cena": c["id"], "motivo": motivo}}
                elif acao == "trocar":
                    montagem.trocar(ctx, doc, int(d["n"]), str(d["cena"]), faixa)
                elif acao == "ilusao":
                    ilusoes_cenas.aplicar(ctx, doc, int(d["n"]), str(d["tipo"]), d.get("ajustes"))
                elif acao == "ilusao_ajuste":
                    ilusoes_cenas.ajustar(ctx, doc, int(d["n"]), dict(d["ajustes"]))
                elif acao == "ilusao_faixas":
                    ilusoes_cenas.inverter(ctx, doc, int(d["n"]))
                elif acao == "ilusao_separar":
                    ilusoes_cenas.desfazer(ctx, doc, int(d["n"]), faixa)
                elif acao == "juntar":
                    montagem.juntar_takes(ctx, doc, int(d["n"]))
                elif acao == "separar":
                    montagem.separar_takes(ctx, doc, int(d["n"]), faixa)
                elif acao == "sugerir":
                    saiu, c, motivo = montagem.sugerir_e_trocar(ctx, doc, int(d["n"]), faixa)
                    d["cena"] = c["id"]
                    extra = {"sugerida": {"n": int(d["n"]), "saiu": saiu, "entrou": c["id"], "motivo": motivo}}
                else:
                    doc = montagem.regerar(ctx, doc)
        except (KeyError, TypeError, ValueError):
            abort(400, "pedido incompleto")
        except midia.ErroMidia as e:
            abort(422, str(e))
        projeto.salvar_rascunho(pasta, formato, doc)
        historico.guardar(pasta, formato, doc_antes, feito.format(n=d.get("n")), marcas, cor_antes)
    for evento, ex in eventos_cena:
        gabarito.registrar(pasta, evento, cena, **ex, origem="storyboard")
    trocados = gabarito.trocas(antes, doc["planos"]) if acao in ("trocar", "sugerir", "nunca") else []
    gabarito.registrar(pasta, f"storyboard_{acao}", None, formato=formato, versao=doc["versao_montagem"],
                       **{("id_cena" if k == "cena" else k): d[k] for k in ("n", "faixa", "de", "para", "batidas", "cena", "travado", "inicio", "modo", "graus", "cor", "legenda", "tipo", "ajustes")
                          if k in d},
                       **({"tirada": gabarito.planos([antes[int(d["n"]) - 1]])[0]} if acao == "tirar" else {}),
                       **({"trocas": trocados, "planos_antes": gabarito.planos(antes)} if trocados else {}),
                       **({"recorte": recorte} if recorte else {}))
    return jsonify(_plano_para_tela(pasta, doc) | extra)


def _cena_do_plano_n(pasta: Path, doc: dict, n: int, id_cena: str | None = None, faixa: int | None = None) -> dict:
    """A cena do plano `n` (numa cena com 3 takes, a da `faixa`) ou, com `id_cena`, a que a tela mostrava (o plano pode
    ter mudado de lugar no meio)."""
    from dronetools import montagem

    cenas = projeto.carregar_triagem(pasta)["cenas"]
    if c := next((c for c in cenas if id_cena and c["id"] == id_cena), None):
        return c
    p = montagem.parte_n(doc, n, faixa)
    c = montagem.cena_do_plano(cenas, p)
    if c is None:
        raise midia.ErroMidia(f"a cena {p['cena']} saiu da triagem: troque a cena do plano {n}")
    return c


@app.post("/api/plano/cor")
def api_plano_cor():
    """A tabela de cor de um plano com a cor da cena que está sendo mexida na tela (nada é gravado)."""
    from dronetools import cor_cena, montagem

    d = request.get_json()
    pasta = _pasta(d.get("pasta"))
    doc = projeto.carregar_rascunho(pasta, _formato(d.get("formato")), _recorte(d.get("recorte")))
    c, erros = cor_cena.normalizar(d.get("cor"))
    if erros:
        abort(422, "; ".join(erros))
    try:
        p = montagem.parte_n(doc or abort(404, "monte o storyboard primeiro"), int(d.get("n") or 0), _faixa(d.get("faixa")))
        dados, vinheta = cor_cena.tabela_ao_vivo(_tratamento_da_tela(pasta, d), c, float(p.get("gama", 1.0)), p.get("wb"))
    except (TypeError, ValueError):
        abort(400, "pedido incompleto")
    except midia.ErroMidia as e:
        abort(422, str(e))
    return _tabela_cor(dados, vinheta)


@app.get("/api/plano/ilusao")
def api_plano_ilusao():
    """A imagem da ilusão do plano `n`, para o cartão dele e a linha do tempo. O `v` da página muda com o plano."""
    from dronetools import montagem, soltas

    pasta = _pasta(request.args.get("pasta"))
    doc = projeto.carregar_rascunho(pasta, _formato(request.args.get("formato")), _recorte(request.args.get("recorte")))
    try:
        p = montagem._plano_n(doc or abort(404, "monte o storyboard primeiro"), int(request.args.get("n", 0)))
        if not p.get("ilusao"):
            abort(404, "este plano não é uma ilusão")
        dados, tipo = soltas.imagem(pasta, montagem.FORMATOS[doc["formato"]], montagem.plano_de(p), _tratamento_da_tela(pasta, request.args),
                                    360, True, (doc.get("opcoes") or {}).get("modo", "fixo"))
    except ValueError:
        abort(400, "pedido incompleto")
    except midia.ErroMidia as e:
        abort(422, str(e))
    return Response(dados, mimetype=tipo, headers={"Cache-Control": "private, max-age=3600"})


@app.get("/api/plano/horizonte")
def api_plano_horizonte():
    """Quantos graus o horizonte está torto no trecho que o plano usa (só mede: quem grava é a ação "nivelar")."""
    from dronetools import horizonte, montagem

    pasta = _pasta(request.args.get("pasta"))
    doc = projeto.carregar_rascunho(pasta, _formato(request.args.get("formato")), _recorte(request.args.get("recorte")))
    try:
        p = montagem.parte_n(doc or abort(404, "monte o storyboard primeiro"), int(request.args.get("n", 0)),
                             _faixa(request.args.get("faixa")))
        a = float(p["inicio_fonte"])
        return jsonify({"graus": horizonte.medir(pasta, p["arquivo"], a, a + float(p["dur_fonte"]))})
    except ValueError:
        abort(400, "pedido incompleto")
    except midia.ErroMidia as e:
        abort(422, str(e))


def _faixa(v) -> int | None:
    return None if v in (None, "") else int(v)


def _segundos(v) -> float | None:
    return None if v is None else float(v)


@app.post("/api/plano/desfazer")
def api_plano_desfazer():
    """Ctrl+Z (ou, com `refazer`, Ctrl+Y): o storyboard volta uma edição e, se ela marcou uma cena ⛔ ou mudou a cor de
    uma cena, a triagem ou a cor também."""
    from dronetools import cor_cena, historico

    d = request.get_json()
    pasta = _pasta(d.get("pasta"))
    formato = _formato(d.get("formato"))
    recorte = _recorte(d.get("recorte"))
    refazer = bool(d.get("refazer"))
    if JOB.rodando and JOB.comando == "triagem":
        abort(409, "aguarde a triagem terminar")
    extra: dict = {}
    eventos: list = []
    with _trava_plano:
        doc = projeto.carregar_rascunho(pasta, formato, recorte) or abort(404, "monte o storyboard primeiro")
        try:
            doc, passo = historico.voltar(pasta, formato, doc, refazer)
        except midia.ErroMidia as e:
            abort(422, str(e))
        projeto.salvar_rascunho(pasta, formato, doc)
        if passo.get("cor"):
            cor_cena.restaurar(pasta, passo["cor"], refazer)
        if marcas := passo.get("triagem"):
            with _trava_triagem:
                tri = projeto.ler_triagem(pasta) or {"cenas": []}
                cena = next((c for c in tri["cenas"] if (c["id"], c["arquivo"]) == (marcas["id"], marcas["arquivo"])), None)
                if cena is not None:   # a triagem pode ter sido refeita no meio
                    cena, eventos = projeto.editar_cena(tri, cena["id"], marcas["depois" if refazer else "antes"])
                    projeto.salvar_triagem(pasta, tri)
                    extra = {"triagem": {"cena": cena, "resumo": tri["resumo"]}}
    for evento, ex in eventos:
        gabarito.registrar(pasta, evento, cena, **ex, origem="storyboard")
    gabarito.registrar(pasta, "storyboard_refazer" if refazer else "storyboard_desfazer", None, formato=formato,
                       versao=doc["versao_montagem"], acao=passo.get("texto", ""), **({"recorte": recorte} if recorte else {}))
    return jsonify(_plano_para_tela(pasta, doc) | extra | {"voltou": passo.get("texto", "")})


@app.get("/api/plano/sugestoes")
def api_plano_sugestoes():
    from dronetools import montagem

    pasta = _pasta(request.args.get("pasta"))
    formato = _formato(request.args.get("formato"))
    recorte = _recorte(request.args.get("recorte"))
    doc = projeto.carregar_rascunho(pasta, formato, recorte) or abort(404, "monte o storyboard primeiro")
    from dronetools import proxy

    try:
        ctx = montagem.contexto(pasta, doc)
        lista = montagem.sugestoes(ctx, doc, int(request.args.get("n", 1)), faixa=_faixa(request.args.get("faixa")))
    except ValueError:
        abort(400, "plano inválido")
    except midia.ErroMidia as e:
        abort(422, str(e))
    for c in lista:   # a versão leve, se já existe: a página toca a cena ao passar o mouse
        px = proxy.pronto(pasta, c["arquivo"])
        c["proxy"] = {"rel": _rel(pasta, px), "v": int(px.stat().st_mtime)} if px else None
    return jsonify({"cenas": lista})


# --------------------------------------------------------------------------- cor: galeria e criador de looks

def _tabela_cor(dados: bytes, vinheta: float):
    r = app.response_class(dados, mimetype="application/octet-stream")
    r.headers["X-Vinheta"] = f"{vinheta:.4f}"
    r.headers["Cache-Control"] = "no-store"     # a página guarda as que usa
    return r


@app.get("/api/cor/quadros")
def api_cor_quadros():
    """Quadros variados do voo para a galeria de looks (cor_preview.quadros_variados)."""
    from dronetools import cor_preview

    return jsonify({"quadros": [{**q, "curto": midia.nome_curto(q["arquivo"])}
                                for q in cor_preview.quadros_variados(_pasta(request.args.get("pasta")))]})


@app.get("/api/cor/quadro")
def api_cor_quadro():
    """Um quadro do take original, sem look (JPEG, 960 px no lado maior)."""
    from dronetools import cor_preview

    pasta = _pasta(request.args.get("pasta"))
    nome = Path(request.args.get("arquivo", "")).name
    if not nome or not midia.caminho_take(pasta, nome).is_file():
        abort(404, "take não encontrado")
    try:
        t = float(request.args.get("t", 0))
    except ValueError:
        abort(400, "instante inválido")
    return send_file(cor_preview.quadro_jpg(pasta, nome, t), conditional=True, max_age=0)


@app.get("/api/cor/tabela")
def api_cor_tabela():
    """A tabela de cor (bytes RGB, 25³) de um look, com ou sem LUT, pela mesma conta do render."""
    from dronetools import looks, previa

    a = request.args
    trat = _tratamento_da_tela(None, a)
    item = looks.obter(trat.look) if trat and not trat.lut else None
    if item:    # look por receita sozinho: a conta direta, sem passar pelo ffmpeg
        dados = _bytes_tabela(item["receita"], trat.intensidade)
    else:
        dados = previa.TABELAS.bytes(previa.TABELAS.chave(trat, 1.0, None))
    return _tabela_cor(dados, cor.vinheta_de(trat))


def _bytes_tabela(receita: dict, intensidade: float = 1.0) -> bytes:
    from dronetools import looks, previa

    return (looks.tabela(receita, previa.TAM_TABELA, intensidade) * 255 + 0.5).astype("uint8").tobytes()


@app.post("/api/cor/receita")
def api_cor_receita():
    """A tabela de cor do look que está sendo criado, a cada controle mexido (nada é gravado)."""
    from dronetools import looks

    r, erros = looks.normalizar((request.get_json() or {}).get("receita"))
    if erros:
        abort(422, "; ".join(erros))
    return _tabela_cor(_bytes_tabela(r), looks.angulo_vinheta(r))


@app.post("/api/cor/look")
def api_cor_look():
    """Salva um look criado na tela. `substituir`: o look seu que estava sendo editado."""
    from dronetools import looks

    d = request.get_json() or {}
    nome = looks.salvar(d.get("titulo"), d.get("receita"), str(d.get("descricao") or "")[:120], d.get("substituir") or None)
    return jsonify({"nome": nome, "looks": looks.para_a_tela()})


@app.post("/api/cor/look/apagar")
def api_cor_look_apagar():
    from dronetools import looks

    looks.apagar(str((request.get_json() or {}).get("nome") or ""))
    return jsonify({"looks": looks.para_a_tela(), "estilos": _estilos()["estilos"]})


@app.get("/api/cor/look/cube")
def api_cor_look_cube():
    """O look como arquivo .cube, para baixar e usar em outro programa."""
    from dronetools import looks

    try:
        k = min(2.0, max(0.0, float(request.args.get("intensidade") or 1)))
    except ValueError:
        abort(400, "intensidade inválida")
    titulo, txt = looks.cube_do_look(str(request.args.get("nome") or ""), k)
    arq = re.sub(r'[<>:"/\\|?*]', "", titulo).strip() or "look"
    return send_file(io.BytesIO(txt.encode("ascii")), mimetype="application/octet-stream", as_attachment=True,
                     download_name=f"{arq}.cube")


# --------------------------------------------------------------------------- prévia ao vivo

def _tratamento_da_tela(pasta: Path | None, a) -> "cor.Tratamento | None":
    from dronetools import looks

    try:
        return cor.tratamento(a.get("look") or None, float(a.get("intensidade") or 1.0), a.get("lut") or None,
                              float(a.get("lut_intensidade") or 0.7),
                              pasta / midia.PASTA_SAIDA / "luts" if pasta else looks.PASTA_CACHE / "luts")
    except ValueError as e:
        abort(422, str(e))


@app.get("/api/previa")
def api_previa():
    """O storyboard pronto para tocar na página (dronetools/previa.py), com a cor, o título e a marca da tela,
    e a conferência antes de gerar. Os takes sem versão leve entram na fila (os do storyboard primeiro)."""
    from dronetools import previa

    a = request.args
    pasta = _pasta(a.get("pasta"))
    formato = _formato(a.get("formato"))
    recorte = _recorte(a.get("recorte"))
    doc = projeto.carregar_rascunho(pasta, formato, recorte) or abort(404, "monte o storyboard primeiro")
    trat = _tratamento_da_tela(pasta, a)
    try:
        d = previa.montar(pasta, doc, trat, a.get("titulo") or None, a.get("subtitulo") or None,
                          a.get("modelo_titulo") or "minimo", a.get("marca") != "0", a.get("vinheta") != "0",
                          0.0 if a.get("sem_fade") == "1" else 0.6, bool(a.get("final_tracado")))
    except midia.ErroMidia as e:
        abort(422, str(e))
    if d["faltam"]:
        _fila_proxies().pedir(pasta, d["faltam"], frente=True)
    return jsonify(d)


@app.get("/api/previa/cor")
def api_previa_cor():
    """A tabela de cor de um plano (bytes RGB, 25³), pela chave que veio em /api/previa."""
    from dronetools import previa

    dados = previa.TABELAS.bytes(str(request.args.get("chave", "")))
    if dados is None:
        abort(404, "tabela de cor desconhecida: abra a prévia de novo")
    r = app.response_class(dados, mimetype="application/octet-stream")
    r.headers["Cache-Control"] = "private, max-age=3600"
    return r


@app.get("/api/previa/legenda")
def api_previa_legenda():
    """Os quadros de uma legenda (PNG transparente, lado a lado), pela chave que veio em /api/previa."""
    from dronetools import previa

    dados = previa.FOLHAS.png(str(request.args.get("chave", "")))
    if dados is None:
        abort(404, "legenda desconhecida: abra a prévia de novo")
    r = app.response_class(dados, mimetype="image/png")
    r.headers["Cache-Control"] = "private, max-age=3600"
    return r


@app.get("/api/previa/quadro")
def api_previa_quadro():
    """Um quadro da versão leve de um take, decodificado pelo ffmpeg (bytes RGB): a página compara com o que o
    navegador mostra e calibra a cor da prévia."""
    from dronetools import previa, proxy

    pasta = _pasta(request.args.get("pasta"))
    arq = proxy.pronto(pasta, Path(request.args.get("arquivo", "")).name) or abort(404, "versão leve não encontrada")
    try:
        w, h, dados = previa.quadro_rgb(arq, float(request.args.get("t", 0)))
    except (ValueError, midia.ErroMidia) as e:
        abort(422, str(e))
    r = app.response_class(dados, mimetype="application/octet-stream")
    r.headers["X-Tamanho"] = f"{w}x{h}"
    return r


@app.post("/api/previa/proxies")
def api_previa_proxies():
    """Como vão as versões leves dos takes pedidos; os que faltam vão para a frente da fila."""
    from dronetools import proxy

    d = request.get_json()
    pasta = _pasta(d.get("pasta"))
    arqs = [Path(str(x)).name for x in d.get("arquivos") or []]
    fila = _fila_proxies()
    if d.get("pedir", True):
        fila.pedir(pasta, arqs, frente=True)
    est = fila.estado(pasta, arqs)
    est["prontos"] = {a: {"rel": _rel(pasta, px), "v": int(px.stat().st_mtime)}
                      for a in arqs if (px := proxy.pronto(pasta, a))}
    return jsonify(est)


# --------------------------------------------------------------------------- vídeos prontos

def _final(pasta: Path, nome: str | None) -> Path:
    f = _arqs_finais(pasta).get(Path(nome or "").name)
    if f is None:
        abort(404, "vídeo não encontrado")
    return f


@app.post("/api/final/postado")
def api_final_postado():
    """Marca (ou desmarca) um vídeo pronto como postado: os próximos vídeos do voo evitam de leve as cenas
    dele, e a escolha vai para o gabarito."""
    d = request.get_json()
    pasta = _pasta(d.get("pasta"))
    f = _final(pasta, d.get("nome"))
    dir_v, j = _montagens_por_final(pasta).get(f.name, (None, None))
    if j is None:
        abort(404, "esse vídeo não tem montagem.json (foi gerado por uma versão antiga ou a pasta foi apagada)")
    postar = bool(d.get("postado"))
    j = _ler_json(dir_v / "montagem.json")  # sem os campos que só a listagem usa
    if postar:
        j["postado"] = datetime.now().isoformat(timespec="seconds")
    else:
        j.pop("postado", None)
    _gravar_json(dir_v / "montagem.json", j)
    gabarito.registrar(pasta, "versao_postada" if postar else "versao_despostada", None, nome=f.name,
                       formato=j.get("formato"), versao=j.get("versao_montagem"),
                       planos=[p.get("cena") for p in faixas.todas(j.get("planos", []))])
    return jsonify({"finais": _finais(pasta)})


@app.post("/api/final/capa")
def api_final_capa():
    """Põe ou tira a linha azul da capa de um vídeo pronto, muda o lugar da volta (`x`, `y`: clique na capa, de 0 a 1)
    ou o nome embaixo dela. O vídeo não é gerado de novo."""
    from dronetools import montagem

    d = request.get_json()
    pasta = _pasta(d.get("pasta"))
    if JOB.rodando and JOB.comando in ("reels", "youtube") and Path(JOB.pasta) == pasta:
        abort(409, "aguarde o vídeo que está sendo gerado")
    f = _final(pasta, d.get("nome"))
    dir_v, j = _montagens_por_final(pasta).get(f.name, (None, None))
    if j is None:
        abort(404, "esse vídeo não tem montagem.json (foi gerado por uma versão antiga ou a pasta foi apagada)")
    clique = None
    if d.get("x") is not None:
        try:
            clique = min(1.0, max(0.0, float(d["x"]))), min(1.0, max(0.0, float(d["y"])))
        except (KeyError, TypeError, ValueError):
            abort(400, "pedido incompleto")
    texto = d.get("texto")
    try:
        montagem.trocar_capa(pasta, dir_v, f, _capa_do_final(f, j) or f.with_name(f.stem + "_capa.jpg"),
                             bool(d.get("linha")), clique, str(texto) if texto is not None else None)
    except midia.ErroMidia as e:
        abort(422, str(e))
    return jsonify({"finais": _finais(pasta)})


@app.post("/api/final/apagar")
def api_final_apagar():
    """Apaga uma versão: o vídeo, a capa e a pasta de trabalho (planos limpos, storyboard, montagem.json).
    Vídeo marcado como postado não é apagado (desmarque antes)."""
    from dronetools import finais, montagem

    d = request.get_json()
    pasta = _pasta(d.get("pasta"))
    if JOB.rodando:
        abort(409, "aguarde a tarefa atual terminar")
    f = _final(pasta, d.get("nome"))
    dir_v, j = _montagens_por_final(pasta).get(f.name, (None, None))
    if j and j.get("postado"):
        abort(409, "esse vídeo está marcado como postado: desmarque antes de apagar")
    antes = midia.espaco_livre(pasta)
    capa = _capa_do_final(f, j)
    try:
        finais.insistir(f.unlink)
    except PermissionError:
        abort(409, "o vídeo está aberto em outro programa (ou tocando): feche e tente de novo")
    try:
        if capa:
            capa.unlink(missing_ok=True)
    except PermissionError:
        pass  # a capa aberta no visualizador não impede de apagar a versão
    if dir_v is not None and _dentro(projeto.dir_edicao(pasta), dir_v):
        montagem.apagar_versao(pasta, dir_v)
    gabarito.registrar(pasta, "versao_apagada", None, nome=f.name, formato=(j or {}).get("formato"),
                       versao=(j or {}).get("versao_montagem"))
    return jsonify({"finais": _finais(pasta),
                    "liberado_mb": round(max(0, midia.espaco_livre(pasta) - antes) / 1e6, 1)})


# --------------------------------------------------------------------------- traçado do voo

def _tracados(pasta: Path) -> list[dict]:
    from dronetools import tracado

    nomes = _ler_projeto(pasta).get("tracado") or {}
    out = []
    for v in tracado.voos(pasta):
        prontos = {t: {"rel": _rel(pasta, a), "mtime": a.stat().st_mtime} for t, a in tracado.prontos(pasta, v.id).items()}
        out.append({"id": v.id, "quando": f"{v.inicio:%d/%m às %Hh%M}", "takes": len(v.takes),
                    "metros": round(sum(map(tracado.anda, v.takes))), "nome": nomes.get(v.id), **prontos})
    return out


@app.get("/api/tracado")
def api_tracado():
    """Os voos da pasta que têm GPS para desenhar, com o pôster e o filme já feitos."""
    return jsonify({"voos": _tracados(_pasta(request.args.get("pasta")))})


@app.get("/api/tracado/amostra")
def api_tracado_amostra():
    """O pôster do voo em tamanho pequeno, sem gravar nada."""
    import io

    from dronetools import tracado

    pasta = _pasta(request.args.get("pasta"))
    try:
        im = tracado.poster(tracado.achar(pasta, request.args.get("voo") or ""), (request.args.get("nome") or "")[:60], 432, 540)
    except midia.ErroMidia as e:
        abort(404, str(e))
    b = io.BytesIO()
    im.save(b, "JPEG", quality=90)
    return Response(b.getvalue(), mimetype="image/jpeg", headers={"Cache-Control": "no-store"})


@app.post("/api/tracado/poster")
def api_tracado_poster():
    from dronetools import tracado

    d = request.get_json()
    pasta = _pasta(d.get("pasta"))
    try:
        arq = tracado.salvar_poster(pasta, str(d.get("voo") or ""), str(d.get("nome") or "").strip()[:60])
    except midia.ErroMidia as e:
        abort(422, str(e))
    except PermissionError:
        abort(409, "o pôster está aberto em outro programa: feche e tente de novo")
    return jsonify({"voos": _tracados(pasta), "arquivo": arq.name})


# --------------------------------------------------------------------------- ilusões como posts soltos

@app.get("/api/ilusoes")
def api_ilusoes():
    """As cenas que servem para a ilusão `tipo`, as combinações sugeridas e as que já foram exportadas."""
    from dronetools import soltas

    pasta = _pasta(request.args.get("pasta"))
    try:
        d = soltas.sugerir(pasta, str(request.args.get("tipo")))
    except midia.ErroMidia as e:
        abort(422, str(e))
    prontas = [{"rel": _rel(pasta, Path(f["arquivo"])), "nome": Path(f["arquivo"]).name, "mtime": Path(f["arquivo"]).stat().st_mtime,
                "tipo": f["pedido"]["tipo"], "formato": f["pedido"]["formato"], "cenas": f["pedido"]["cenas"], "dur": f["pedido"]["dur"],
                "quando": f["quando"], "cor": f.get("cor")} for f in soltas.feitas(pasta)]
    pr = soltas.arq_previa(pasta)
    return jsonify({**d, "prontas": prontas, "previa": {"rel": _rel(pasta, pr), "mtime": pr.stat().st_mtime} if pr.is_file() else None,
                    "limites": {"dur": [soltas.DUR_MIN, soltas.DUR_MAX, soltas.DUR], "passagem": soltas.PASSAGEM[1:]}})


def _pedido_de_ilusao(pasta: Path) -> dict:
    from dronetools import soltas

    try:
        d = json.loads(request.args.get("pedido") or "{}")
        if not isinstance(d, dict):
            raise ValueError
    except ValueError:
        abort(400, "pedido inválido")
    try:
        return soltas.normalizar(pasta, d)
    except midia.ErroMidia as e:
        abort(422, str(e))


@app.get("/api/ilusoes/pedido")
def api_ilusoes_pedido():
    """O pedido da tela conferido: a duração que as cenas aguentam e onde cada take começa."""
    from dronetools import soltas

    pasta = _pasta(request.args.get("pasta"))
    r = _pedido_de_ilusao(pasta)
    cenas = {c["id"]: c for c in projeto.carregar_triagem(pasta)["cenas"]}
    aparece = soltas._tempos(r["tipo"], r["dur"], r["passagem"])
    return jsonify({"pedido": r, "maximo": soltas.cabe(r["tipo"], [cenas[i] for i in r["cenas"]], r["passagem"]),
                    "sobra": [round(max(0.0, float(cenas[i]["duracao"]) - t), 2) for i, t in zip(r["cenas"], aparece)]})


@app.get("/api/ilusoes/amostra")
def api_ilusoes_amostra():
    """Como a ilusão fica, com a cor da tela, sem gravar nada: uma imagem, animada na virada e no planetinha."""
    from dronetools import soltas

    pasta = _pasta(request.args.get("pasta"))
    r = _pedido_de_ilusao(pasta)
    try:
        lado = min(720, max(160, int(request.args.get("lado") or soltas.AMOSTRA)))
        dados, tipo = soltas.amostra(pasta, r, _tratamento_da_tela(pasta, request.args), None, lado, request.args.get("parada") == "1")
    except (midia.ErroMidia, ValueError) as e:
        abort(422, str(e))
    return Response(dados, mimetype=tipo, headers={"Cache-Control": "no-store"})


# --------------------------------------------------------------------------- pixel art animada

def _obra(pasta: Path, d: dict) -> dict:
    """O que a tela precisa saber de uma cena em pixel art."""
    from dronetools.pixel import obras

    mini = obras.arq_mini(pasta, d["id"])
    prontas = []
    for f in obras.feitas(d):
        arq = Path(f["arquivo"])
        prontas.append({"nome": arq.name, "rel": _rel(pasta, arq), "mtime": arq.stat().st_mtime,
                        "gif": _rel(pasta, Path(f["gif"])) if f["gif"] else None, "quando": f["quando"]})
    return {**{k: d[k] for k in ("id", "nome", "arquivo", "t", "marcas", "ajustes", "mexido")}, "prontas": prontas,
            "mini": {"rel": _rel(pasta, mini), "mtime": mini.stat().st_mtime} if mini.is_file() else None}


def _pixel(acao):
    """Roda `acao` com os erros do módulo virando mensagem na tela."""
    try:
        return acao()
    except midia.ErroMidia as e:
        abort(422, str(e))
    except (TypeError, ValueError) as e:
        abort(400, f"pedido inválido: {e}")
    except PermissionError:
        abort(409, "o arquivo está aberto em outro programa: feche e tente de novo")


@app.get("/api/pixel")
def api_pixel():
    """As cenas em pixel art do voo, os takes que podem virar uma (os vistos de cima primeiro) e o que dá para marcar."""
    from dronetools import girar
    from dronetools.pixel import base, marcas, obras

    pasta = _pasta(request.args.get("pasta"))
    cenas: dict[str, list[dict]] = {}
    for c in (projeto.ler_triagem(pasta) or {}).get("cenas", []):
        cenas.setdefault(c["arquivo"], []).append(c)
    takes = []
    for v in midia.listar_videos(pasta):
        cs = [c for c in cenas.get(v.name, []) if girar.para_baixo(c)]
        c = max(cs or cenas.get(v.name, []), key=lambda c: float(c.get("nota") or 0), default=None)
        takes.append({"arquivo": v.name, "de_cima": bool(cs) if cenas.get(v.name) else None, "t": round((c["inicio"] + c["fim"]) / 2, 2) if c else None})
    takes.sort(key=lambda k: not k["de_cima"])
    return jsonify({"cenas": [_obra(pasta, d) for d in obras.listar(pasta)], "takes": takes, "tipos": marcas.TIPOS, "ajustes": marcas.AJUSTES,
                    "grade": [base.W, base.H], "quadros": marcas.QUADROS, "fps": base.FPS})


@app.get("/api/pixel/take")
def api_pixel_take():
    """Duração e formato de um take, para escolher o instante."""
    pasta = _pasta(request.args.get("pasta"))
    i = _pixel(lambda: midia.probe(midia.caminho_take(pasta, Path(request.args.get("arquivo", "")).name)))
    return jsonify({"duracao": round(i.duracao, 2), "largura": i.largura_exib, "altura": i.altura_exib})


@app.post("/api/pixel/criar")
def api_pixel_criar():
    from dronetools.pixel import obras

    d = request.get_json() or {}
    pasta = _pasta(d.get("pasta"))
    doc = _pixel(lambda: obras.criar(pasta, Path(str(d.get("arquivo") or "")).name, float(d.get("t") or 0), int(d.get("girar") or 0),
                                     float(0.5 if d.get("x") is None else d["x"]), str(d.get("nome") or "")))
    return jsonify(_obra(pasta, doc))


@app.post("/api/pixel/salvar")
def api_pixel_salvar():
    from dronetools.pixel import obras

    d = request.get_json() or {}
    pasta = _pasta(d.get("pasta"))
    return jsonify(_obra(pasta, _pixel(lambda: obras.salvar(pasta, str(d.get("id")), {k: d[k] for k in ("marcas", "ajustes", "nome") if k in d}))))


@app.post("/api/pixel/apagar")
def api_pixel_apagar():
    from dronetools.pixel import obras

    d = request.get_json() or {}
    pasta = _pasta(d.get("pasta"))
    _pixel(lambda: obras.apagar(pasta, str(d.get("id"))))
    return jsonify({"ok": True})


@app.get("/api/pixel/foto")
def api_pixel_foto():
    from dronetools.pixel import obras

    pasta = _pasta(request.args.get("pasta"))
    return send_file(_pixel(lambda: obras.foto(pasta, obras.ler(pasta, request.args.get("id", "")))), mimetype="image/jpeg", max_age=0)


@app.post("/api/pixel/amostra")
def api_pixel_amostra():
    """Quadros do loop com as marcas da tela (ainda não guardadas), no tamanho da grade: PNG, um embaixo do outro."""
    from dronetools.pixel import obras

    d = request.get_json() or {}
    pasta = _pasta(d.get("pasta"))
    dados = _pixel(lambda: obras.amostra(pasta, str(d.get("id")), d.get("marcas"), d.get("ajustes"), int(d.get("n") or 0), int(d.get("quantos") or 1)))
    return Response(dados, mimetype="image/png", headers={"Cache-Control": "no-store"})


@app.get("/api/espaco")
def api_espaco():
    """O que a _saida do voo ocupa, por tipo, e quanto os itens escolhidos liberam."""
    from dronetools import espaco

    pasta = _pasta(request.args.get("pasta"))
    itens = request.args.get("itens")
    return jsonify({**espaco.medir(pasta, None if itens is None else itens.split(",")),
                    "espaco_livre_gb": round(midia.espaco_livre(pasta) / 1e9, 1)})


@app.post("/api/espaco/liberar")
def api_espaco_liberar():
    """Apaga da _saida os itens escolhidos. Não toca em vídeos prontos nem na _edicao."""
    from dronetools import espaco

    d = request.get_json()
    pasta = _pasta(d.get("pasta"))
    itens = d.get("itens")
    if not isinstance(itens, list) or not itens or not all(i in espaco.ITENS for i in itens):
        abort(400, "escolha o que apagar")
    if JOB.rodando:
        abort(409, "aguarde a tarefa atual terminar")
    antes = midia.espaco_livre(pasta)
    presos = espaco.liberar(pasta, itens)
    return jsonify({"liberado_mb": round(max(0, midia.espaco_livre(pasta) - antes) / 1e6, 1), "presos": presos,
                    "espaco_livre_gb": round(midia.espaco_livre(pasta) / 1e9, 1)})


@app.post("/api/ab")
def api_ab():
    """Resultado de um teste cego entre duas versões (vai para o gabarito)."""
    d = request.get_json()
    pasta = _pasta(d.get("pasta"))
    a, b = _final(pasta, d.get("preferido")).name, _final(pasta, d.get("outro")).name
    gabarito.registrar(pasta, "ab_preferencia", None, preferido=a, outro=b)
    return jsonify({"ok": True})


@app.get("/api/enquadramento")
def api_enquadramento():
    from dronetools import girar, vertical

    pasta = _pasta(request.args.get("pasta"))
    saida = pasta / midia.PASTA_SAIDA
    tri = projeto.ler_triagem(pasta) or abort(404, "rode a triagem antes")
    planos = vertical.carregar_planos(projeto.arq_enquadramento(pasta))
    cache = saida / "triagem" / "cache"
    itens = []
    for c in tri["cenas"]:
        if not c["selecionada"] or c["orientacao"] != "horizontal":
            continue
        p = vertical.plano_da_cena(planos, c)
        meio = (c["inicio"] + c["fim"]) / 2
        thumbs = sorted((cache / Path(c["arquivo"]).stem).glob("*.jpg"))
        img = min(thumbs, key=lambda f: abs(float(f.stem) - meio)) if thumbs else None
        tem = p is not None and "modo" in p      # só a escolha de girar ainda não é um recorte calculado
        itens.append({
            "id": c["id"], "arquivo": c["arquivo"], "inicio": c["inicio"], "fim": c["fim"], "nota": c["nota"],
            "img": _rel(pasta, img) if img else None,
            "modo": p["modo"] if tem else None, "manual": bool(tem and p.get("manual")),
            "x": round(vertical.posicao(p, meio), 3) if tem else None,
            "pontos": p.get("pontos") if tem else None,
            "girar": girar.quanto(c, p),        # entra girada inteira (câmera para baixo ou escolha sua)
        })
    n_vert = sum(1 for c in tri["cenas"] if c["selecionada"] and c["orientacao"] == "vertical")
    # a tira de uma cena vertical numa faixa de 3 takes também fica lá, mas não é o cálculo desta aba
    return jsonify({"cenas": itens, "verticais": n_vert,
                    "tem_plano": any(p.get("orientacao") != "vertical" and "modo" in p for p in planos.values())})


_trava_enq = threading.Lock()


def _cena_de_recorte(pasta: Path, id_: str | None) -> tuple[dict, list[dict]]:
    """A cena cujo recorte se escolhe: horizontal (o 9:16 que anda nela) ou vertical (a tira da altura que aparece numa
    faixa de 3 takes juntos)."""
    tri = projeto.ler_triagem(pasta) or abort(404, "rode a triagem antes")
    cena = next((c for c in tri["cenas"] if c["id"] == id_), None) or abort(404, "cena não encontrada")
    return cena, tri["cenas"]


def _tamanho_do_recorte(info: midia.InfoVideo) -> float:
    """Quanto do quadro o recorte ocupa, no eixo em que anda: a largura do 9:16 num take horizontal; num vertical, a
    altura da tira de uma faixa do 9:16 (no 4:5 ela é mais baixa, e o render segura o centro dentro do quadro)."""
    from dronetools import vertical

    if info.vertical:
        return faixas.janela(1080, faixas.alturas(1920)[faixas.MEIO], info.largura_exib, info.altura_exib)
    return info.altura_exib * vertical.ASPECTO / info.largura_exib


def _gravar_recorte(pasta: Path, cena: dict, cenas: list[dict], plano: dict | None) -> None:
    """Guarda o recorte escolhido à mão de uma cena (None = volta ao automático). A escolha de girar fica."""
    from dronetools import vertical

    if JOB.rodando and JOB.comando == "vertical":
        abort(409, "aguarde o cálculo do enquadramento terminar")
    arq = projeto.arq_enquadramento(pasta)
    arq.parent.mkdir(parents=True, exist_ok=True)
    with _trava_enq:
        planos = vertical.migrar_planos(vertical.carregar_planos(arq), cenas)
        velho = planos.pop(cena["id"], None)
        base = {k: cena[k] for k in ("arquivo", "inicio", "fim", "orientacao")}
        if plano:
            planos[cena["id"]] = vertical.com_escolhas({**base, **plano, "manual": True}, velho)
        elif velho and velho.get("girar") is not None:
            planos[cena["id"]] = vertical.com_escolhas(base, velho)
        vertical.salvar_planos(arq, dict(sorted(planos.items())))


def _gravar_giro(pasta: Path, cena: dict, cenas: list[dict], g: int | None) -> None:
    """Guarda se a cena gira quando vai para a outra orientação: 90, -90, 0 (não gira) ou None (automático)."""
    from dronetools import vertical

    if JOB.rodando and JOB.comando == "vertical":
        abort(409, "aguarde o cálculo do enquadramento terminar")
    arq = projeto.arq_enquadramento(pasta)
    arq.parent.mkdir(parents=True, exist_ok=True)
    with _trava_enq:
        planos = vertical.migrar_planos(vertical.carregar_planos(arq), cenas)
        pv = dict(planos.get(cena["id"]) or {k: cena[k] for k in ("arquivo", "inicio", "fim", "orientacao")})
        pv.pop("girar", None)
        if g is not None:
            pv["girar"] = g
        if "modo" in pv or "girar" in pv:
            planos[cena["id"]] = pv
        else:
            planos.pop(cena["id"], None)
        vertical.salvar_planos(arq, dict(sorted(planos.items())))


def _recorte_da_cena(pasta: Path, cena: dict) -> dict:
    """O recorte que a cena usa hoje (o guardado ou o que o automático daria), para a tela de ajuste, e se ela entra
    girada inteira quando vai para a outra orientação (girar.py)."""
    from dronetools import girar, proxy, vertical

    info = midia.probe(midia.caminho_take(pasta, cena["arquivo"]))
    planos = vertical.carregar_planos(projeto.arq_enquadramento(pasta))
    p = vertical.plano_completo(planos, cena, info, pasta / midia.PASTA_SAIDA / "triagem" / "cache")
    px = proxy.pronto(pasta, cena["arquivo"])
    pts = p.get("pontos") or [[cena["inicio"], round(vertical.posicao(p, cena["inicio"]), 4)]]
    return {"id": cena["id"], "arquivo": cena["arquivo"], "inicio": cena["inicio"], "fim": cena["fim"],
            "eixo": "y" if info.vertical else "x",
            "largura": info.largura_exib, "altura": info.altura_exib, "modo": p["modo"], "manual": bool(p.get("manual")),
            "pontos": pts, "marcas": p.get("marcas"), "assunto": p.get("assunto"),
            "girar": {"agora": girar.quanto(cena, p), "escolha": girar.escolha(cena, p),
                      "auto": girar.sentido(cena) if girar.para_baixo(cena) else 0},
            "proxy": {"rel": _rel(pasta, px), "v": int(px.stat().st_mtime)} if px else None}


@app.get("/api/enquadramento/cena")
def api_enquadramento_ver():
    pasta = _pasta(request.args.get("pasta"))
    try:
        return jsonify(_recorte_da_cena(pasta, _cena_de_recorte(pasta, request.args.get("id"))[0]))
    except midia.ErroMidia as e:
        abort(422, str(e))


@app.post("/api/enquadramento/cena")
def api_enquadramento_cena():
    """O recorte de uma cena: `x` (parado), `marcas` [[s do take, centro 0-1]…] (vai de uma à outra) ou `automatico`.
    Numa cena vertical, o centro é o da tira na altura (3 takes juntos)."""
    from dronetools import assunto

    d = request.get_json()
    pasta = _pasta(d.get("pasta"))
    cena, cenas = _cena_de_recorte(pasta, d.get("id"))
    try:
        if d.get("automatico"):
            _gravar_recorte(pasta, cena, cenas, None)
            gabarito.registrar(pasta, "recorte_automatico", cena)
        elif d.get("marcas"):
            a, b = float(cena["inicio"]), float(cena["fim"])
            marcas = sorted([round(min(b, max(a, float(t))), 3), round(min(1.0, max(0.0, float(x))), 4)]
                            for t, x in d["marcas"])
            info = midia.probe(midia.caminho_take(pasta, cena["arquivo"]))
            pts = assunto.das_marcas(marcas, _tamanho_do_recorte(info))
            _gravar_recorte(pasta, cena, cenas, {"modo": "pontos", "marcas": marcas, **(
                {"pontos": pts} if len(pts) > 1 else {"x": pts[0][1]})})
            gabarito.registrar(pasta, "recorte_manual", cena, marcas=marcas)
        else:
            x = round(min(0.85, max(0.15, float(d["x"]))), 3)
            _gravar_recorte(pasta, cena, cenas, {"modo": "fixo", "x": x})
            gabarito.registrar(pasta, "recorte_manual", cena, x=x)
        return jsonify(_recorte_da_cena(pasta, cena) | {"ok": True})
    except (KeyError, TypeError, ValueError):
        abort(400, "pedido incompleto")
    except midia.ErroMidia as e:
        abort(422, str(e))


@app.post("/api/enquadramento/girar")
def api_enquadramento_girar():
    """Gira a cena 90° quando ela vai para a outra orientação (`girar`: 90 horário, -90 anti-horário, 0 não gira) ou
    volta ao automático (`girar`: null, gira só com a câmera reta para baixo)."""
    d = request.get_json()
    pasta = _pasta(d.get("pasta"))
    cena, cenas = _cena_de_recorte(pasta, d.get("id"))
    v = d.get("girar")
    try:
        g = None if v is None else {90: 90, -90: -90, 0: 0}[int(v)]
    except (KeyError, TypeError, ValueError):
        abort(400, "girar: 90, -90, 0 ou null")
    try:
        _gravar_giro(pasta, cena, cenas, g)
        gabarito.registrar(pasta, "girar" if g is not None else "girar_automatico", cena, **({"girar": g} if g is not None else {}))
        return jsonify(_recorte_da_cena(pasta, cena) | {"ok": True})
    except midia.ErroMidia as e:
        abort(422, str(e))


@app.post("/api/enquadramento/seguir")
def api_enquadramento_seguir():
    """Segue o assunto que está em (x, y) no instante `t` do take pela cena inteira; o recorte passa a andar com
    ele (numa cena vertical, a tira da faixa sobe e desce com ele). Leva alguns segundos."""
    from dronetools import assunto

    d = request.get_json()
    pasta = _pasta(d.get("pasta"))
    cena, cenas = _cena_de_recorte(pasta, d.get("id"))
    try:
        t, x, y = (float(d[k]) for k in "txy")
        if not (0 <= x <= 1 and 0 <= y <= 1):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        abort(400, "pedido incompleto")
    try:
        ts, pos, nota = assunto.medir(pasta, cena["arquivo"], float(cena["inicio"]), float(cena["fim"]), t, x, y)
        info = midia.probe(midia.caminho_take(pasta, cena["arquivo"]))
        pts = assunto.caminho(ts, pos[:, 1 if info.vertical else 0], _tamanho_do_recorte(info))
        trilha = [[round(float(a), 2), round(float(p[0]), 4), round(float(p[1]), 4)] for a, p in zip(ts, pos) if p[0] == p[0]]
        _gravar_recorte(pasta, cena, cenas, {"modo": "assunto", "assunto": {"t": round(t, 3), "x": round(x, 4), "y": round(y, 4)},
                                             "pontos": pts})
        gabarito.registrar(pasta, "recorte_assunto", cena, t=round(t, 3), x=round(x, 4), y=round(y, 4))
        return jsonify(_recorte_da_cena(pasta, cena) | {"ok": True, "trilha": trilha, "perdido": assunto.perdido(ts, pos, nota)})
    except midia.ErroMidia as e:
        abort(422, str(e))


@app.post("/api/job")
def api_job():
    d = request.get_json()
    comando = d.get("comando")
    if comando not in COMANDOS:
        abort(400, "comando inválido")
    pasta = _pasta(d.get("pasta"))
    JOB.iniciar(comando, str(pasta), _montar_args(comando, d.get("opcoes", {})))
    return jsonify(JOB.estado())


@app.get("/api/job")
def api_job_estado():
    return jsonify(JOB.estado())


@app.post("/api/job/cancelar")
def api_job_cancelar():
    JOB.cancelar()
    return jsonify(JOB.estado())


def _dialogo(tipo: str, inicial: Path | None) -> str:
    """Abre o seletor de pasta/arquivo do Windows (o servidor roda no próprio PC)."""
    import tkinter as tk
    from tkinter import filedialog

    raiz = tk.Tk()
    raiz.withdraw()
    raiz.attributes("-topmost", True)
    try:
        musicas = config.pastas_musicas()
        if tipo == "pasta":
            r = filedialog.askdirectory(title="Pasta do voo", initialdir=str(inicial or config.pasta_voos()), parent=raiz)
        elif tipo == "diretorio":
            r = filedialog.askdirectory(title="Escolha a pasta", initialdir=str(inicial or Path.home()), parent=raiz)
        elif tipo == "midia":
            r = filedialog.askopenfilename(title="Imagem ou vídeo", initialdir=str(inicial or config.pasta_voos()),
                                           parent=raiz, filetypes=[("Imagem ou vídeo", "*.png *.jpg *.jpeg *.webp *.mp4 *.mov"),
                                                                   ("Todos", "*.*")])
        elif tipo == "lut":
            r = filedialog.askopenfilename(title="LUT .cube", initialdir=str(inicial or cor.pasta_luts()), parent=raiz,
                                           filetypes=[("LUT", "*.cube")])
        elif tipo == "fonte":
            r = filedialog.askopenfilename(title="Fonte", initialdir=str(inicial or "C:/Windows/Fonts"), parent=raiz,
                                           filetypes=[("Fonte", "*.ttf *.otf")])
        else:
            r = filedialog.askopenfilename(title="Música", initialdir=str(inicial or (musicas[0] if musicas else Path.home())),
                                           parent=raiz,
                                           filetypes=[("Áudio", "*.mp3 *.m4a *.wav *.flac *.aac *.ogg"), ("Todos", "*.*")])
    finally:
        raiz.destroy()
    return str(Path(r)) if r else ""


_trava_dialogo = threading.Lock()


@app.post("/api/escolher")
def api_escolher():
    d = request.get_json() or {}
    with _trava_dialogo:
        inicial = Path(d["inicial"]).parent if d.get("inicial") else None
        return jsonify({"caminho": _dialogo(d.get("tipo", "pasta"), inicial)})


@app.post("/api/abrir")
def api_abrir():
    """Abre no Explorer uma pasta de _saida ou a de vídeos prontos ("finais"), ou seleciona um arquivo."""
    d = request.get_json()
    if d.get("rel") == "config":
        config.arquivo().parent.mkdir(parents=True, exist_ok=True)
        os.startfile(config.arquivo().parent)
        return jsonify({"ok": True})
    pasta = _pasta(d.get("pasta"))
    if d.get("rel") == "finais":
        midia.PASTA_FINAIS.mkdir(parents=True, exist_ok=True)
        os.startfile(midia.PASTA_FINAIS)
        return jsonify({"ok": True})
    if d.get("rel") == "ilusoes":
        from dronetools import soltas

        alvo = midia.PASTA_FINAIS / soltas.PASTA
        alvo.mkdir(parents=True, exist_ok=True)
        os.startfile(alvo)
        return jsonify({"ok": True})
    if d.get("rel") == "pixel":
        from dronetools.pixel import obras

        alvo = midia.PASTA_FINAIS / obras.PASTA
        alvo.mkdir(parents=True, exist_ok=True)
        os.startfile(alvo)
        return jsonify({"ok": True})
    if d.get("rel") == "takes":  # onde ficou a última exportação, que pode ser fora do voo
        from dronetools import takes

        os.startfile(takes.ultima_pasta(pasta) or abort(404, "nenhum take exportado deste voo ainda"))
        return jsonify({"ok": True})
    alvo = (pasta / d.get("rel", midia.PASTA_SAIDA)).resolve()
    if not (_dentro(pasta / midia.PASTA_SAIDA, alvo) or _dentro(midia.PASTA_FINAIS, alvo)) or not alvo.exists():
        abort(404)
    if alvo.is_file():
        subprocess.Popen(["explorer", "/select,", str(alvo)])
    else:
        os.startfile(alvo)
    return jsonify({"ok": True})


def _arq_musica(valor: str | None) -> Path:
    arq = Path(valor or "")
    if arq.suffix.lower() not in EXTENSOES_AUDIO:
        abort(400, "escolha um arquivo de áudio (mp3, m4a, wav, flac, aac, ogg)")
    if not arq.is_file():
        abort(404, "música não encontrada")
    return arq


@app.get("/api/musica")
def api_musica():
    """BPM, estrutura (seções, compassos, acentos), forma de onda e o trecho que a montagem usaria para o
    formato e a duração pedidos (ou a partir do `inicio` escolhido arrastando)."""
    import numpy as np

    from dronetools import montagem, ritmo

    arq = _arq_musica(request.args.get("caminho"))
    try:
        dur = float(request.args.get("duracao", 20))
        ini = request.args.get("inicio")
        inicio = float(ini) if ini not in (None, "") else None
    except ValueError:
        abort(400, "duração ou início inválido")
    fmt = montagem.FORMATOS.get(request.args.get("formato") or "reels", montagem.FORMATOS["reels"])
    try:
        m = ritmo.analisar(arq)
        t = montagem.trecho_para(m, fmt, dur, inicio)
    except midia.ErroMidia as e:
        abort(422, str(e))
    forma = m.forma
    if len(forma) > 1200:  # para a tela basta ~1 ponto por pixel
        k = int(np.ceil(len(forma) / 1200))
        forma = np.pad(forma, (0, (-len(forma)) % k)).reshape(-1, k).max(axis=1)
    return jsonify({
        "bpm": round(m.bpm, 1), "duracao": round(m.duracao, 2), "metro": m.metro,
        "inicio": round(t.inicio, 3), "fim": round(t.fim, 3), "final": t.final, "descricao": t.descrever(),
        "agito": montagem.agito_musica(m, t.inicio, t.fim),
        "secoes": ritmo.secoes_de(m), "compassos": [round(float(x), 3) for x in m.compassos],
        "frases": [round(float(x), 3) for x in ritmo.limites_frase(m)],
        "acentos": [[round(float(x), 3), round(float(f), 2)] for x, f in zip(m.acentos, m.forca_acentos)],
        "drop": ritmo.drop_em(m, t.inicio, t.fim),
        "forma": [round(float(x), 3) for x in forma], "forma_dt": round(m.duracao / max(len(forma), 1), 5),
    })


@app.get("/api/musica/audio")
def api_musica_audio():
    """A música, para ouvir o trecho na interface (só arquivos de áudio)."""
    return send_file(_arq_musica(request.args.get("caminho")), conditional=True, max_age=0)


# --------------------------------------------------------------------------- configurações, perfil de cor, local

def _dir_config_aux() -> Path:
    return config.arquivo().parent / "previa"


@app.get("/api/config")
def api_config():
    from dronetools import marca, melhores, perfil_cor

    cfg = config.carregar()
    lut = perfil_cor.lut_dlogm()
    return jsonify({"config": cfg, "arquivo": str(config.arquivo()), "posicoes": config.POSICOES_MARCA,
                    "lut_dlogm_achada": str(lut) if lut else None, "resumo": _resumo_marca(),
                    "existe": {k: bool(config.arquivo_existente(v)) for k, v in
                               {"marca": cfg["marca"]["arquivo"], "abertura": cfg["vinheta"]["abertura"],
                                "encerramento": cfg["vinheta"]["encerramento"], "lut_dlogm": cfg["lut_dlogm"],
                                "fonte_titulo": cfg["fonte_titulo"], "fonte_texto": cfg["fonte_texto"],
                                "fonte_fina": cfg["fonte_fina"]}.items()},
                    "vinheta_formatos": {k: marca.formatos_proprios(config.arquivo_existente(cfg["vinheta"][k]))
                                         for k in ("abertura", "encerramento")},
                    "pastas": {k: Path(cfg[k]).is_dir() for k in ("pasta_voos", "pasta_luts", "pasta_finais")},
                    "melhores": len(melhores.ler(config.pasta_melhores()))})


@app.post("/api/config")
def api_config_salvar():
    d = request.get_json() or {}
    try:
        config.salvar(d.get("mudancas") or {})
    except (OSError, ValueError) as e:
        abort(400, f"não consegui salvar: {e}")
    midia.PASTA_FINAIS = config.pasta_finais()  # os comandos novos leem o arquivo; o servidor atualiza aqui
    cor.PASTA_LUTS_PADRAO = cor.pasta_luts()
    return api_config()


@app.get("/api/config/marca")
def api_config_marca():
    """A marca d'água como vai para o vídeo (preto/fundo claro já transparentes), para conferir."""
    from dronetools import marca

    arq = config.arquivo_existente(config.carregar()["marca"]["arquivo"])
    if not arq:
        abort(404)
    try:
        png = marca.preparar(arq, _dir_config_aux())
    except midia.ErroMidia as e:
        abort(422, str(e))
    return send_file(png, mimetype="image/png", max_age=0)


@app.get("/api/perfil")
def api_perfil():
    """Perfil de cor dos takes do voo (Normal, D-Log M, HLG), detectado e o escolhido à mão."""
    from dronetools import perfil_cor

    pasta = _pasta(request.args.get("pasta"))
    r = perfil_cor.resumo_voo(pasta)
    lut = perfil_cor.lut_dlogm()
    return jsonify({**r, "nomes": perfil_cor.PERFIS, "lut_dlogm": str(lut) if lut else None})


@app.get("/api/local")
def api_local():
    from dronetools import local

    pasta = _pasta(request.args.get("pasta"))
    r = local.do_voo(pasta)
    if r is None:
        tri = projeto.ler_triagem(pasta) or {}
        sem_gps = not (tri.get("local") or {}).get("lat")
        abort(404, "este voo não tem GPS (material sem a telemetria da DJI)" if sem_gps
              else "a base de municípios não está instalada (dronetools/dados/municipios.csv)")
    return jsonify(r)


@app.errorhandler(midia.ErroMidia)
def erro_midia(e):
    return jsonify({"erro": str(e)}), 422


@app.errorhandler(Exception)
def erro(e):
    """Todo erro responde em JSON, que é o que a página sabe mostrar (também os inesperados)."""
    if isinstance(e, HTTPException):
        return jsonify({"erro": e.description or str(e)}), e.code or 500
    traceback.print_exception(e)  # o detalhe fica na janela do programa
    return jsonify({"erro": f"erro inesperado: {type(e).__name__}: {e}"}), 500


@app.get("/api/ola")
def api_ola():
    """Resposta que identifica o programa: abrir de novo leva a esta janela em vez de abrir outra."""
    return jsonify({"programa": NOME_PROGRAMA})


NOME_PROGRAMA = "Edito Drone"


def _e_o_edito(porta: int) -> bool:
    import urllib.request

    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{porta}/api/ola", timeout=1.5) as r:
            return json.loads(r.read().decode("utf-8")).get("programa") == NOME_PROGRAMA
    except (OSError, ValueError, AttributeError):
        return False


def _porta(inicial: int = 8765) -> tuple[int, bool]:
    """(porta, já aberto): a do Edito Drone que já está rodando, ou a primeira livre."""
    livre = None
    for p in range(inicial, inicial + 20):
        with socket.socket() as s:  # reservar é instantâneo; conectar numa porta fechada leva 2 s no Windows
            try:
                s.bind(("127.0.0.1", p))
                ocupada = False
            except OSError:
                ocupada = True
        if ocupada and _e_o_edito(p):
            return p, True
        if not ocupada and livre is None:
            livre = p
    if livre is None:
        raise RuntimeError("nenhuma porta livre")
    return livre, False


if __name__ == "__main__":
    ja_aberto = False
    if "--porta" in sys.argv:
        porta = int(sys.argv[sys.argv.index("--porta") + 1])
    else:
        porta, ja_aberto = _porta()
    url = f"http://127.0.0.1:{porta}"
    if ja_aberto:
        print(f"O Edito Drone já está aberto em {url}: abrindo a mesma página.")
        if "--sem-navegador" not in sys.argv:
            webbrowser.open(url)
        sys.exit(0)
    print(f"Edito Drone em {url}  (feche esta janela para encerrar)")
    if "--sem-navegador" not in sys.argv:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    app.run(host="127.0.0.1", port=porta, threaded=True)
