"""Etapa 1, item 1.14: enquadramento gravado com segurança, uma janela só do programa e Takes soltos que não
refaz o que já exportou. "Salvar trecho" durante o render e a cor por voo são da página (conferidos no navegador)."""
import http.server
import io
import json
import shutil
import socket
import subprocess
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from werkzeug.serving import make_server

import app as interface
from dronetools import midia, montagem, projeto, takes, vertical
from tests.test_storyboard import _cena


class Enquadramento(unittest.TestCase):
    def test_queda_no_meio_nao_estraga_o_que_estava_gravado(self):
        with tempfile.TemporaryDirectory() as d:
            arq = Path(d) / "enquadramento.json"
            vertical.salvar_planos(arq, {"c001": {"x": 0.3, "manual": True}})
            original = Path.write_text

            def pela_metade(self, texto, *a, **k):
                original(self, texto[:len(texto) // 2], *a, **k)
                raise OSError("disco cheio")

            with mock.patch.object(Path, "write_text", pela_metade), self.assertRaises(OSError):
                vertical.salvar_planos(arq, {"c001": {"x": 0.9, "manual": True}, "c002": {"x": 0.5}})
            self.assertEqual(vertical.carregar_planos(arq), {"c001": {"x": 0.3, "manual": True}})


def _porta_livre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class UmaJanelaSo(unittest.TestCase):
    def servir(self, servidor):
        threading.Thread(target=servidor.serve_forever, daemon=True).start()
        self.addCleanup(servidor.server_close)
        self.addCleanup(servidor.shutdown)
        return servidor.server_port

    def test_acha_o_que_ja_esta_aberto(self):
        p = self.servir(make_server("127.0.0.1", _porta_livre(), interface.app, threaded=True))
        self.assertEqual(interface._porta(p), (p, True))

    def test_outro_programa_na_porta_nao_conta(self):
        p = self.servir(http.server.HTTPServer(("127.0.0.1", _porta_livre()), http.server.SimpleHTTPRequestHandler))
        porta, aberto = interface._porta(p)
        self.assertFalse(aberto)
        self.assertNotEqual(porta, p)

    def test_porta_livre_abre_normalmente(self):
        p = _porta_livre()
        self.assertEqual(interface._porta(p), (p, False))


@unittest.skipUnless(shutil.which("ffmpeg"), "sem ffmpeg")
class TakesSoltos(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.voo = Path(self.tmp.name).resolve() / "voo"
        self.voo.mkdir()
        for n in (1, 2):
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=180x320:d=4:r=30",
                            "-pix_fmt", "yuv420p", str(self.voo / f"take{n}.mp4")], check=True)
        self.tri = {"versao": 1, "parametros": {}, "resumo": {},
                    "arquivos": [{"arquivo": f"take{n}.mp4", "duracao": 4.0} for n in (1, 2)],
                    "cenas": [_cena(f"c00{n}", f"take{n}.mp4", 0.5, 2.5, orientacao="vertical") for n in (1, 2)]}
        projeto.gravar_json(projeto.arq_triagem(self.voo), self.tri)
        self.feitos = []

    def exportar(self):
        def renderizar(pasta, p, fmt, pv, trat, destino, extras, enc):
            self.feitos.append(p.cena)
            destino.write_bytes(b"video")

        self.feitos.clear()
        with mock.patch.object(montagem, "renderizar_plano", renderizar), redirect_stdout(io.StringIO()):
            return takes.executar(self.voo, "original", None, None, False)

    def test_exportar_de_novo_so_refaz_o_que_mudou(self):
        d = self.exportar()
        self.assertEqual(sorted(self.feitos), ["c001", "c002"])
        self.assertEqual(sorted(f.name for f in d.glob("*.mp4")), ["c001_take1_9x16.mp4", "c002_take2_9x16.mp4"])
        self.exportar()
        self.assertEqual(self.feitos, [])
        self.tri["cenas"][1]["inicio"] = 1.0  # trecho mudou
        projeto.gravar_json(projeto.arq_triagem(self.voo), self.tri)
        (d / "c001_take1_9x16.mp4").unlink()  # e um foi apagado
        self.exportar()
        self.assertEqual(sorted(self.feitos), ["c001", "c002"])

    def test_queda_no_meio_nao_deixa_take_pela_metade(self):
        def falha(pasta, p, fmt, pv, trat, destino, extras, enc):
            destino.write_bytes(b"meio")
            raise midia.ErroMidia("ffmpeg caiu")

        with mock.patch.object(montagem, "renderizar_plano", falha), redirect_stdout(io.StringIO()), \
                self.assertRaises(midia.ErroMidia):
            takes.executar(self.voo, "original", None, None, False)
        d = next((self.voo / midia.PASTA_SAIDA / "takes").iterdir())
        self.assertEqual(list(d.glob("*.mp4")), [])
        self.exportar()
        self.assertEqual(sorted(self.feitos), ["c001", "c002"])
        self.assertEqual(json.loads((d / takes.FEITOS).read_text(encoding="utf-8")).keys(),
                         {"c001_take1_9x16.mp4", "c002_take2_9x16.mp4"})


if __name__ == "__main__":
    unittest.main()
