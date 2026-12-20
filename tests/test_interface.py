"""Rotas da interface (Flask test client) e coerência entre index.html e app.js, sem ffmpeg."""
import json
import re
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

import app as interface
from dronetools import gabarito, montagem, projeto
from tests.test_storyboard import _cenas_voo, _ctx, _doc, _musica

WEB = Path(interface.__file__).parent / "web"
# criados pelo próprio app.js (ou previa.js) dentro do elemento da comparação
CRIADOS_NO_JS = {"comp-fechar", "comp-play", "comp-som"}


class Pagina(unittest.TestCase):
    def setUp(self):
        self.html = (WEB / "index.html").read_text(encoding="utf-8")
        self.js = "\n".join((WEB / f).read_text(encoding="utf-8") for f in re.findall(r'src="/web/([\w.-]+)"', self.html))
        self.ids = Counter(re.findall(r'\bid="([^"]+)"', self.html))

    def test_ids_sem_repeticao(self):
        self.assertEqual([i for i, n in self.ids.items() if n > 1], [])

    def test_nomes_globais_sem_repeticao(self):
        """Os arquivos dividem o mesmo escopo: um const/let repetido impede o segundo arquivo inteiro de rodar."""
        nomes = Counter(re.findall(r"^(?:const|let|class|(?:async )?function) (\w+)", self.js, re.M))
        self.assertGreater(len(nomes), 100)
        self.assertEqual([n for n, k in nomes.items() if k > 1], [])

    def test_ids_usados_no_js_existem(self):
        usados = set(re.findall(r'\$\("#([\w-]+)"\)', self.js))
        self.assertGreater(len(usados), 50)
        self.assertEqual(sorted(usados - set(self.ids) - CRIADOS_NO_JS), [])


class Voo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pasta = Path(self.tmp.name).resolve()
        self.cenas = _cenas_voo()
        self.arq = projeto.arq_triagem(self.pasta)
        self.tri = {"cenas": self.cenas, "resumo": {}, "arquivos": [{"arquivo": c["arquivo"], "duracao": 60.0}
                                                                  for c in self.cenas]}
        projeto.gravar_json(self.arq, self.tri)
        cache = projeto.dir_saida(self.pasta) / "triagem" / "cache"
        cache.mkdir(parents=True)
        (cache / "DJI_0001_D.npz").write_bytes(b"0")
        self.c = interface.app.test_client()

    def voo(self):
        return self.c.get("/api/voo", query_string={"pasta": str(self.pasta)})

    def storyboard(self):
        musica = self.pasta / "x.mp3"
        musica.write_bytes(b"0")
        doc = _doc(_ctx(self.pasta, self.cenas), ["c001", "c002", "c003"])
        doc["musica"] = str(musica)
        doc["planos"][1]["papel"] = "drop"
        projeto.salvar_rascunho(self.pasta, "reels", doc)
        p = mock.patch.object(montagem.ritmo, "analisar", return_value=_musica())
        p.start()
        self.addCleanup(p.stop)

    def editar(self, **corpo):
        r = self.c.post("/api/plano/editar", json={"pasta": str(self.pasta), "formato": "reels", **corpo})
        self.assertEqual(r.status_code, 200, r.get_json())
        return gabarito.ler(self.pasta)[-1]

    def test_triagem_ilegivel_abre_com_a_copia_e_aviso(self):
        self.assertEqual(self.voo().get_json()["avisos"], [])
        self.arq.rename(self.arq.with_name("triagem.anterior.json"))
        self.arq.write_text("{quebrado", encoding="utf-8")
        r = self.voo()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.get_json()["triagem"]["cenas"]), 8)
        self.assertEqual(len(r.get_json()["avisos"]), 1)

    def test_triagem_ilegivel_sem_copia_abre_o_resto_do_voo(self):
        self.arq.write_text("{quebrado", encoding="utf-8")
        r = self.voo()
        self.assertEqual((r.status_code, r.get_json()["triagem"], len(r.get_json()["avisos"])), (200, None, 1))
        r = self.c.get("/api/enquadramento", query_string={"pasta": str(self.pasta)})
        self.assertEqual(r.status_code, 422)
        self.assertIn("ilegível", r.get_json()["erro"])

    def test_erro_inesperado_responde_em_json(self):
        with mock.patch.object(interface, "_finais", side_effect=RuntimeError("bum")), mock.patch("traceback.print_exception"):
            r = self.voo()
        self.assertEqual(r.status_code, 500)
        self.assertIn("bum", r.get_json()["erro"])
        r = self.c.post("/api/projeto", data="x", content_type="text/plain")
        self.assertEqual(r.status_code, 415)
        self.assertIn("erro", r.get_json())

    def test_troca_registra_a_cena_que_saiu(self):
        self.storyboard()
        e = self.editar(acao="trocar", n=2, cena="c007")
        self.assertEqual((e["evento"], e["id_cena"], len(e["trocas"])), ("storyboard_trocar", "c007", 1))
        t = e["trocas"][0]
        self.assertEqual((t["n"], t["de"], t["papel"]), (2, 3, "drop"))
        self.assertEqual((t["saiu"]["id"], t["entrou"]["id"]), ("c002", "c007"))
        self.assertEqual((t["saiu"]["nota"], t["entrou"]["nota"]), (self.cenas[1]["nota"], self.cenas[6]["nota"]))
        self.assertEqual(t["saiu"]["arquivo"], self.cenas[1]["arquivo"])

    def test_sugerir_e_nunca_tambem_registram(self):
        self.storyboard()
        for acao in ("sugerir", "nunca"):
            e = self.editar(acao=acao, n=1)
            self.assertEqual(e["evento"], f"storyboard_{acao}")
            self.assertEqual(e["trocas"][0]["n"], 1)
            self.assertNotEqual(e["trocas"][0]["saiu"]["id"], e["trocas"][0]["entrou"]["id"])
        self.assertNotIn("trocas", self.editar(acao="travar", n=1, travado=True))

    def test_zoom_e_nivel_do_plano(self):
        def planos():
            return projeto.carregar_rascunho(self.pasta, "reels")["planos"]
        self.storyboard()
        self.assertEqual(self.editar(acao="zoom", n=2, modo="afastar")["modo"], "afastar")
        self.assertEqual(self.editar(acao="nivelar", n=2, graus=0.8)["graus"], 0.8)
        self.assertEqual((planos()[1]["zoom"][1], planos()[1]["giro"]), (1.0, 0.8))
        self.c.post("/api/plano/desfazer", json={"pasta": str(self.pasta), "formato": "reels"})
        self.assertEqual((planos()[1]["zoom"][1], planos()[1].get("giro")), (1.0, None))
        for corpo, codigo in (({"acao": "nivelar", "n": 2, "graus": 40}, 422), ({"acao": "nivelar", "n": 2}, 400),
                              ({"acao": "zoom", "n": 2, "modo": "girar"}, 422)):
            r = self.c.post("/api/plano/editar", json={"pasta": str(self.pasta), "formato": "reels", **corpo})
            self.assertEqual(r.status_code, codigo)

    def test_medir_o_horizonte_nao_grava(self):
        def medir(**q):
            return self.c.get("/api/plano/horizonte", query_string={"pasta": str(self.pasta), "formato": "reels", **q})
        self.assertEqual(medir(n=1).status_code, 404)
        self.storyboard()
        with mock.patch("dronetools.horizonte.medir", return_value=0.6) as m:
            self.assertEqual(medir(n=2).get_json(), {"graus": 0.6})
        p = projeto.carregar_rascunho(self.pasta, "reels")["planos"][1]
        self.assertEqual(m.call_args.args[1:], (p["arquivo"], p["inicio_fonte"], p["inicio_fonte"] + p["dur_fonte"]))
        self.assertNotIn("giro", p)


if __name__ == "__main__":
    unittest.main()
