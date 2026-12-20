"""Proxy leve (960 no lado maior, H.264 no modo mais rápido do encoder, sem áudio) de um take: o player da
triagem e a prévia ao vivo tocam ele, porque o navegador não toca HEVC 4K de forma confiável e o proxy deixa o
salto instantâneo (um quadro-chave a cada 0,5 s). D-Log M e HLG já saem convertidos para Rec.709.

Fica em _saida/triagem/proxy/<nome>.mp4 e é refeito se o original mudar. Uma fila em segundo plano (`fila`)
gera os que faltam depois da triagem e quando a prévia abre, começando pelos takes do storyboard; somando os
voos, as versões leves ficam abaixo de LIMITE (as usadas há mais tempo saem primeiro)."""
from __future__ import annotations

import os
import subprocess
import threading
import time
from pathlib import Path

from . import config, cor, midia, perfil_cor, projeto

LADO = 960
LIMITE = 2.0e9        # bytes de versões leves somando todos os voos
_travas: dict[str, threading.Lock] = {}
_trava_geral = threading.Lock()


def caminho(pasta: Path, arquivo: str) -> Path:
    return pasta / midia.PASTA_SAIDA / "triagem" / "proxy" / f"{Path(arquivo).stem}.mp4"


def _mudou_perfil(pasta: Path) -> float:
    """Quando o perfil de cor do voo foi mudado à mão (projeto.json): o proxy é refeito depois disso."""
    arq = projeto.arq_projeto(pasta)
    return arq.stat().st_mtime if arq.exists() and perfil_cor.forcado(pasta) else 0.0


def pronto(pasta: Path, arquivo: str) -> Path | None:
    """O proxy do take, se já existe e está em dia (sem gerar)."""
    original, destino = midia.caminho_take(pasta, arquivo), caminho(pasta, arquivo)
    try:
        if destino.stat().st_size and destino.stat().st_mtime >= max(original.stat().st_mtime, _mudou_perfil(pasta)):
            return destino
    except OSError:
        pass
    return None


def _usado(arq: Path) -> None:
    """Marca o proxy como usado agora (a poda tira primeiro os usados há mais tempo): só o horário de acesso."""
    try:
        st = arq.stat()
        os.utime(arq, (time.time(), st.st_mtime))
    except OSError:
        pass


def gerar(pasta: Path, arquivo: str) -> Path:
    """Devolve o proxy do take, gerando se faltar (alguns segundos por take com aceleração por hardware)."""
    if Path(arquivo).name != arquivo or arquivo.startswith((".", "_")):
        raise midia.ErroMidia(f"vídeo não encontrado: {arquivo}")
    original = midia.caminho_take(pasta, arquivo)
    if not original.is_file():
        dica = " (o hiperlapse ainda não virou vídeo: rode a triagem)" if (pasta / arquivo).is_dir() else ""
        raise midia.ErroMidia(f"vídeo não encontrado: {arquivo}{dica}")
    destino = caminho(pasta, arquivo)
    with _trava_geral:
        trava = _travas.setdefault(str(destino), threading.Lock())
    with trava:
        if pronto(pasta, arquivo):
            _usado(destino)
            return destino
        destino.parent.mkdir(parents=True, exist_ok=True)
        info = midia.probe(original)
        metodo = midia.decodificador_para(info)
        enc = midia.escolher_encoder("h264")
        pix = midia.pix_fmt_encoder(enc)
        tmp = destino.with_name(destino.stem + ".tmp.mp4")
        conv = perfil_cor.filtro_de(info)  # D-Log M/HLG: o player mostra já em Rec.709
        saida = f"{conv},{cor._para_yuv(pix)}" if conv else f"format={pix}"

        def rodar(met: str) -> subprocess.CompletedProcess:
            pre, vf, _ = midia.entrada_reduzida(info, LADO, met)
            return subprocess.run(["ffmpeg", "-v", "error", "-y", "-nostdin", *pre, "-i", str(original),
                                   "-vf", f"{vf},{saida}", "-an", *midia.args_rapido(enc),
                                   "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
                                   "-color_range", "tv", "-movflags", "+faststart", "-f", "mp4", str(tmp)],
                                  capture_output=True)
        r = rodar(metodo)
        if r.returncode != 0 and metodo != "cpu":
            r = rodar("cpu")
        if r.returncode != 0:
            tmp.unlink(missing_ok=True)
            raise midia.ErroMidia(f"falha no proxy de {arquivo}: {r.stderr.decode(errors='replace')[-400:]}")
        os.replace(tmp, destino)
        return destino


# --------------------------------------------------------------------------- limite de espaço

def _dirs_proxy(extras: list[Path]) -> list[Path]:
    """As pastas de proxy de todos os voos: os da pasta de voos (até 3 níveis abaixo) e os `extras`."""
    raiz = config.pasta_voos()
    achadas: set[Path] = set()
    for p in extras:
        d = p / midia.PASTA_SAIDA / "triagem" / "proxy"
        if d.is_dir():
            achadas.add(d.resolve())
    if raiz.is_dir():
        for nivel in ("*", "*/*", "*/*/*"):
            for s in raiz.glob(f"{nivel}/{midia.PASTA_SAIDA}/triagem/proxy"):
                if s.is_dir():
                    achadas.add(s.resolve())
    return sorted(achadas)


def podar(limite: float = LIMITE, manter: set[Path] | None = None, extras: list[Path] | None = None) -> int:
    """Apaga as versões leves usadas há mais tempo até a soma ficar abaixo de `limite` (os `manter` ficam).
    Devolve os bytes apagados. Elas se refazem sozinhas quando o take é aberto de novo."""
    manter = {m.resolve() for m in manter or set()}
    arqs = []
    for d in _dirs_proxy(extras or []):
        for f in d.glob("*.mp4"):
            try:
                st = f.stat()
            except OSError:
                continue
            arqs.append((max(st.st_atime, st.st_mtime), st.st_size, f))
    total = sum(t for _, t, _ in arqs)
    apagado = 0
    for _, tam, f in sorted(arqs, key=lambda a: a[0]):
        if total - apagado <= limite:
            break
        if f.resolve() in manter:
            continue
        try:
            f.unlink()
            apagado += tam
        except OSError:
            pass
    return apagado


# --------------------------------------------------------------------------- fila em segundo plano

class Fila:
    """Gera proxies um por vez numa thread. `pedir` põe takes na frente (os do storyboard) ou no fim (o
    resto do voo). `pausar` (uma função) segura a fila enquanto um render roda, para não disputar o disco."""

    def __init__(self, pausar=lambda: False):
        self.pausar = pausar
        self._itens: list[tuple[Path, str]] = []
        self._cond = threading.Condition()
        self._thread: threading.Thread | None = None
        self.atual: tuple[Path, str] | None = None
        self.erros: dict[tuple[str, str], str] = {}
        self.feitos = 0

    def pedir(self, pasta: Path, arquivos: list[str], frente: bool = False) -> None:
        pasta = pasta.resolve()
        novos = [(pasta, a) for a in dict.fromkeys(arquivos) if pronto(pasta, a) is None]
        with self._cond:
            self._itens = [x for x in self._itens if x not in novos]
            self._itens = novos + self._itens if frente else self._itens + novos
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._rodar, daemon=True)
                self._thread.start()
            self._cond.notify_all()

    def faltam(self, pasta: Path, arquivos: list[str]) -> list[str]:
        pasta = pasta.resolve()
        return [a for a in dict.fromkeys(arquivos) if pronto(pasta, a) is None]

    def estado(self, pasta: Path, arquivos: list[str]) -> dict:
        pasta = pasta.resolve()
        falta = self.faltam(pasta, arquivos)
        with self._cond:
            na_fila = sum(1 for p, a in self._itens if p == pasta and a in falta)
        erros = [f"{a}: {e}" for (p, a), e in self.erros.items() if p == str(pasta) and a in falta]
        return {"faltam": len(falta), "total": len(set(arquivos)), "na_fila": na_fila,
                "gerando": self.atual[1] if self.atual and self.atual[0] == pasta else None,
                "pausada": bool(self.pausar()), "erros": erros[:3]}

    def _rodar(self) -> None:
        feitos_rodada: set[Path] = set()
        while True:
            with self._cond:
                while not self._itens or self.pausar():
                    if not self._itens:
                        self.atual = None
                        if feitos_rodada:  # acabou a fila: confere o limite somando os voos
                            try:
                                # <voo>/_saida/triagem/proxy/<take>.mp4: o voo é o 4º acima
                                podar(manter=feitos_rodada, extras=list({f.parents[3] for f in feitos_rodada}))
                            except OSError:
                                pass
                            feitos_rodada = set()
                    self._cond.wait(timeout=2.0)
                pasta, arquivo = self._itens.pop(0)
                self.atual = (pasta, arquivo)
            try:
                feitos_rodada.add(gerar(pasta, arquivo))
                self.feitos += 1
                self.erros.pop((str(pasta), arquivo), None)
            except Exception as e:  # noqa: BLE001 — um take ruim não pode parar a fila
                self.erros[(str(pasta), arquivo)] = str(e)[-200:]
