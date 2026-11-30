"""Interface local do Edito Drone: http://127.0.0.1:8765 (só acessível neste PC).

Roda os comandos do drone.py como processos em segundo plano (um por vez), mostra o progresso,
serve miniaturas/vídeos de <pasta>/_saida e edita triagem.json / enquadramento.json.
Os vídeos originais nunca são escritos.
"""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from collections import deque
from pathlib import Path

from datetime import datetime

from flask import Flask, abort, jsonify, request, send_file, send_from_directory

from dronetools import cor, gabarito, midia

RAIZ = Path(__file__).resolve().parent
WEB = RAIZ / "web"
PYTHON = sys.executable
PASTA_DRONE = Path.home() / "Documents" / "Drone"
PASTA_MUSICAS = [Path.home() / "Documents" / "baixarmp3", Path.home() / "Music"]
EXTENSOES_AUDIO = {".mp3", ".m4a", ".wav", ".flac", ".aac", ".ogg"}
# ajustes que a interface guarda por voo em <pasta>/_saida/projeto.json
CHAVES_PROJETO = {"titulo": str, "subtitulo": str, "musica": str, "inicio_musica": str, "cor": dict}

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


def _ler_json(arq: Path) -> dict | None:
    if not arq.exists():
        return None
    return json.loads(arq.read_text(encoding="utf-8"))


def _gravar_json(arq: Path, dados: dict) -> None:
    tmp = arq.with_suffix(".tmp")
    tmp.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, arq)


def _rel(pasta: Path, arq: Path) -> str:
    return arq.resolve().relative_to(pasta).as_posix()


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
            self._anotar(linha.decode("utf-8", errors="replace").rstrip())
        proc.wait()
        self.codigo, self.fim = proc.returncode, time.time()
        self._anotar(f"[fim: código {self.codigo}, {self.fim - self.inicio:.0f}s]", so_arquivo=True)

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
        return {"rodando": self.rodando, "comando": self.comando, "pasta": self.pasta, "codigo": self.codigo,
                "inicio": self.inicio, "fim": self.fim, "cancelado": self.cancelado, "log": linhas[-200:], "progresso": _progresso(linhas)}


def _progresso(linhas: list[str]) -> float | None:
    """Fração concluída a partir das linhas '[ 3/34]' ou 'renderizando N planos' + '  NN cXXX'."""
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
        if re.match(r"(FINAL:|takes em|contact sheet:|comparação:|folha:|clipe antes)", ln.strip()):
            frac = 1.0
    return frac


JOB = Job()

COMANDOS = {"triagem", "cor", "vertical", "reels", "youtube", "takes"}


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
    if comando in ("cor", "vertical", "reels", "youtube", "takes"):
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
    if comando in ("reels", "youtube", "takes") and o.get("normalizar") is False:
        a.append("--sem-normalizar")
    if comando == "reels":
        txt("modo", "--modo")
    if comando == "youtube":
        txt("resolucao", "--resolucao")
    if comando == "takes":
        txt("formato", "--formato")
        flag("uhd", "--uhd")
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
    """Serve só arquivos dentro de <pasta>/_saida (miniaturas, folhas, vídeos gerados)."""
    pasta = _pasta(request.args.get("pasta"))
    alvo = (pasta / request.args.get("rel", "")).resolve()
    if not _dentro(pasta / midia.PASTA_SAIDA, alvo) or not alvo.is_file():
        abort(404)
    return send_file(alvo, conditional=True, max_age=0)


# --------------------------------------------------------------------------- rotas: API

@app.get("/api/inicio")
def api_inicio():
    luts = [p.stem for p in sorted(cor.PASTA_LUTS_PADRAO.glob("*.cube"))] if cor.PASTA_LUTS_PADRAO.is_dir() else []
    voos = []
    if PASTA_DRONE.is_dir():
        for d in sorted(PASTA_DRONE.rglob("*")):
            if d.is_dir() and midia.PASTA_SAIDA not in d.parts:
                n = sum(1 for f in d.iterdir() if f.is_file() and f.suffix.lower() in midia.EXTENSOES_VIDEO)
                if n >= 2:
                    voos.append({"pasta": str(d), "nome": d.relative_to(PASTA_DRONE).as_posix(), "videos": n,
                                 "triado": (d / midia.PASTA_SAIDA / "triagem" / "triagem.json").exists()})
    return jsonify({
        "looks": {k: v.descricao for k, v in cor.LOOKS.items()},
        "luts": [{"nome": n, "log": cor.lut_parece_log(Path(n))} for n in luts],
        "voos": voos,
        "encoder_h264": midia.escolher_encoder("h264"),
        "encoder_hevc": midia.escolher_encoder("hevc"),
    })


@app.get("/api/voo")
def api_voo():
    pasta = _pasta(request.args.get("pasta"))
    saida = pasta / midia.PASTA_SAIDA
    tri = _ler_json(saida / "triagem" / "triagem.json")
    finais = []
    if (saida / "final").is_dir():
        for f in sorted((saida / "final").glob("*.mp4"), key=lambda f: -f.stat().st_mtime):
            capa = f.with_name(f.stem + "_capa.jpg")
            finais.append({"nome": f.name, "rel": _rel(pasta, f), "mb": round(f.stat().st_size / 1e6, 1),
                           "capa": _rel(pasta, capa) if capa.exists() else None, "mtime": f.stat().st_mtime})
    comparacoes = []
    if (saida / "cor").is_dir():
        for f in sorted((saida / "cor").glob("*"), key=lambda f: -f.stat().st_mtime):
            comparacoes.append({"nome": f.name, "rel": _rel(pasta, f), "mtime": f.stat().st_mtime})
    return jsonify({
        "pasta": str(pasta), "nome": pasta.name,
        "videos": len(midia.listar_videos(pasta)),
        "triagem": tri, "finais": finais, "cor": comparacoes, "projeto": _ler_projeto(pasta),
        "espaco_livre_gb": round(midia.espaco_livre(pasta) / 1e9, 1),
    })


def _ler_projeto(pasta: Path) -> dict:
    try:
        return _ler_json(pasta / midia.PASTA_SAIDA / "projeto.json") or {}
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
            proj[k] = v
    arq = pasta / midia.PASTA_SAIDA / "projeto.json"
    arq.parent.mkdir(parents=True, exist_ok=True)
    _gravar_json(arq, proj)
    return jsonify(proj)


@app.post("/api/triagem/cena")
def api_triagem_cena():
    d = request.get_json()
    pasta = _pasta(d.get("pasta"))
    if JOB.rodando and JOB.comando == "triagem":
        abort(409, "aguarde a triagem terminar")
    arq = pasta / midia.PASTA_SAIDA / "triagem" / "triagem.json"
    doc = _ler_json(arq) or abort(404)
    cena = next((c for c in doc["cenas"] if c["id"] == d["id"]), None) or abort(404, "cena não encontrada")
    cena["selecionada"] = bool(d["selecionada"])
    cena["manual"] = True  # mantida como está se a triagem rodar de novo
    sel = [c for c in doc["cenas"] if c["selecionada"]]
    doc["resumo"]["cenas_selecionadas"] = len(sel)
    doc["resumo"]["duracao_selecionada_s"] = round(sum(c["duracao"] for c in sel), 1)
    doc["resumo"]["cenas_descartadas"] = len(doc["cenas"]) - len(sel)
    doc["resumo"]["cenas_manuais"] = sum(1 for c in doc["cenas"] if c.get("manual"))
    _gravar_json(arq, doc)
    gabarito.registrar(pasta, "incluir" if cena["selecionada"] else "tirar", cena)
    return jsonify(doc["resumo"])


@app.get("/api/enquadramento")
def api_enquadramento():
    from dronetools import vertical

    pasta = _pasta(request.args.get("pasta"))
    saida = pasta / midia.PASTA_SAIDA
    tri = _ler_json(saida / "triagem" / "triagem.json") or abort(404, "rode a triagem antes")
    planos = vertical.carregar_planos(saida / "vertical" / "enquadramento.json")
    cache = saida / "triagem" / "cache"
    itens = []
    for c in tri["cenas"]:
        if not c["selecionada"] or c["orientacao"] != "horizontal":
            continue
        p = vertical.plano_da_cena(planos, c)
        meio = (c["inicio"] + c["fim"]) / 2
        thumbs = sorted((cache / Path(c["arquivo"]).stem).glob("*.jpg"))
        img = min(thumbs, key=lambda f: abs(float(f.stem) - meio)) if thumbs else None
        itens.append({
            "id": c["id"], "arquivo": c["arquivo"], "inicio": c["inicio"], "fim": c["fim"], "nota": c["nota"],
            "img": _rel(pasta, img) if img else None,
            "modo": p["modo"] if p else None, "manual": bool(p and p.get("manual")),
            "x": round(vertical.posicao(p, meio), 3) if p else None,
            "pontos": p.get("pontos") if p else None,
        })
    n_vert = sum(1 for c in tri["cenas"] if c["selecionada"] and c["orientacao"] == "vertical")
    return jsonify({"cenas": itens, "verticais": n_vert, "tem_plano": bool(planos)})


@app.post("/api/enquadramento/cena")
def api_enquadramento_cena():
    from dronetools import vertical

    d = request.get_json()
    pasta = _pasta(d.get("pasta"))
    if JOB.rodando and JOB.comando == "vertical":
        abort(409, "aguarde o cálculo do enquadramento terminar")
    saida = pasta / midia.PASTA_SAIDA
    tri = _ler_json(saida / "triagem" / "triagem.json") or abort(404)
    cena = next((c for c in tri["cenas"] if c["id"] == d["id"]), None) or abort(404)
    arq = saida / "vertical" / "enquadramento.json"
    arq.parent.mkdir(parents=True, exist_ok=True)
    planos = vertical.migrar_planos(vertical.carregar_planos(arq), tri["cenas"])
    base = {k: cena[k] for k in ("arquivo", "inicio", "fim", "orientacao")}
    if d.get("automatico"):
        planos.pop(d["id"], None)  # volta a ser calculado na próxima vez
        gabarito.registrar(pasta, "recorte_automatico", cena)
    else:
        x = min(0.85, max(0.15, float(d["x"])))
        planos[d["id"]] = {**base, "modo": "fixo", "x": round(x, 3), "manual": True}
        gabarito.registrar(pasta, "recorte_manual", cena, x=round(x, 3))
    vertical.salvar_planos(arq, dict(sorted(planos.items())))
    return jsonify({"ok": True})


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
        if tipo == "pasta":
            r = filedialog.askdirectory(title="Pasta do voo", initialdir=str(inicial or PASTA_DRONE), parent=raiz)
        else:
            r = filedialog.askopenfilename(title="Música", initialdir=str(inicial or PASTA_MUSICAS[0]), parent=raiz,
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
    """Abre no Explorer uma pasta de _saida (ou seleciona um arquivo)."""
    d = request.get_json()
    pasta = _pasta(d.get("pasta"))
    alvo = (pasta / d.get("rel", midia.PASTA_SAIDA)).resolve()
    if not _dentro(pasta / midia.PASTA_SAIDA, alvo) or not alvo.exists():
        abort(404)
    if alvo.is_file():
        subprocess.Popen(["explorer", "/select,", str(alvo)])
    else:
        os.startfile(alvo)
    return jsonify({"ok": True})


@app.get("/api/musica")
def api_musica():
    """BPM e trecho sugerido (para mostrar antes de gerar)."""
    from dronetools import ritmo

    arq = Path(request.args.get("caminho", ""))
    if arq.suffix.lower() not in EXTENSOES_AUDIO:
        abort(400, "escolha um arquivo de áudio (mp3, m4a, wav, flac, aac, ogg)")
    if not arq.is_file():
        abort(404, "música não encontrada")
    dur = float(request.args.get("duracao", 20))
    try:
        m = ritmo.analisar(arq)
        a, b = ritmo.escolher_trecho(m, dur, min(15, dur), min(600, m.duracao))
    except midia.ErroMidia as e:
        abort(422, str(e))
    return jsonify({"bpm": round(m.bpm, 1), "duracao": round(m.duracao, 1), "inicio": round(a, 2), "fim": round(b, 2)})


@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(409)
@app.errorhandler(422)
def erro(e):
    return jsonify({"erro": getattr(e, "description", str(e))}), e.code


def _porta_livre(inicial: int = 8765) -> int:
    for p in range(inicial, inicial + 20):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", p)) != 0:
                return p
    raise RuntimeError("nenhuma porta livre")


if __name__ == "__main__":
    porta = _porta_livre()
    url = f"http://127.0.0.1:{porta}"
    print(f"Edito Drone em {url}  (feche esta janela para encerrar)")
    if "--sem-navegador" not in sys.argv:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    app.run(host="127.0.0.1", port=porta, threaded=True)
