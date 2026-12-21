"""3 takes horizontais juntos na mesma cena de um vídeo vertical: escolher, editar cada faixa, renderizar e conferir."""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from dronetools import cor, estilo, faixas, midia, montagem, previa, projeto, revisao
from tests.test_etapa3 import _montar, _voo
from tests.test_etapa4 import _Voo
from tests.test_storyboard import _cena, _cenas_voo, _ctx, _doc

TEM_FFMPEG = shutil.which("ffmpeg") is not None
ENC = ("libx264", ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "8"], "yuv420p")


def cenas(p):
    return [q["cena"] for q in faixas.partes(p)]


class Contas(unittest.TestCase):
    def test_so_em_video_em_pe(self):
        self.assertEqual({n: faixas.aceita(f) for n, f in montagem.FORMATOS.items()},
                         {n: f.altura > f.largura for n, f in montagem.FORMATOS.items()})
        self.assertFalse(faixas.aceita(montagem.FORMATOS["quadrado"]))

    def test_alturas_pares_que_enchem_a_tela(self):
        for total in (1920, 1350, 960, 640, 676):
            hs = faixas.alturas(total)
            self.assertEqual((len(hs), sum(hs)), (3, total))
            self.assertTrue(all(h % 2 == 0 for h in hs) and max(hs) - min(hs) <= 4, hs)


class Editar(unittest.TestCase):
    def setUp(self):
        self.ctx = _ctx("C:/voo", _cenas_voo())
        self.doc = _doc(self.ctx, ["c001", "c002", "c003"])
        montagem.juntar_takes(self.ctx, self.doc, 2)
        self.p = self.doc["planos"][1]

    def conferir(self, doc=None):
        """Cada take dentro da sua cena, com a duração do plano, e a linha do tempo sem buraco."""
        doc = doc or self.doc
        self.assertEqual([p["n"] for p in doc["planos"]], list(range(1, len(doc["planos"]) + 1)))
        for p in doc["planos"]:
            for q in faixas.partes(p):
                c = self.ctx.por_id[q["cena"]]
                self.assertEqual(q["dur_saida"], p["dur_saida"])
                self.assertGreaterEqual(q["inicio_fonte"], c["inicio"] - 0.01)
                self.assertLessEqual(q["inicio_fonte"] + q["dur_fonte"], c["fim"] + 0.05)
        self.assertAlmostEqual(sum(p["dur_saida"] for p in doc["planos"]), doc["duracao"], 1)

    def test_a_cena_fica_no_meio_e_entram_as_melhores_livres(self):
        self.assertEqual(cenas(self.p), ["c008", "c002", "c007"])   # a melhor em cima; c001 e c003 já estão no vídeo
        self.assertTrue(self.doc["editado"])
        self.conferir()

    def test_o_render_recebe_os_tres(self):
        p = montagem.plano_de(self.p)
        self.assertEqual([q.cena for q in montagem.partes(p)], cenas(self.p))
        self.assertTrue(all(q.quadros == p.quadros for q in montagem.partes(p)))
        self.assertEqual(montagem.nome_das_cenas(p), "c008+c002+c007")

    def test_recusas(self):
        with self.assertRaisesRegex(midia.ErroMidia, "já tem 3"):
            montagem.juntar_takes(self.ctx, self.doc, 2)
        with self.assertRaisesRegex(midia.ErroMidia, "não tem 3"):
            montagem.separar_takes(self.ctx, self.doc, 1)
        with self.assertRaises(midia.ErroMidia):
            montagem.mudar_zoom(self.ctx, self.doc, 2, "aproximar")
        self.ctx.fmt = montagem.FORMATOS["quadrado"]
        with self.assertRaisesRegex(midia.ErroMidia, "verticais"):
            montagem.juntar_takes(self.ctx, self.doc, 1)

    def test_faltam_cenas_horizontais_e_nada_muda(self):
        cs = _cenas_voo(3)
        cs[2]["orientacao"] = "vertical"
        ctx = _ctx("C:/voo", cs)
        doc = _doc(ctx, ["c001"])
        antes = json.dumps(doc)
        with self.assertRaisesRegex(midia.ErroMidia, "faltam cenas horizontais"):
            montagem.juntar_takes(ctx, doc, 1)
        self.assertEqual(json.dumps(doc), antes)

    def test_cena_vertical_sai(self):
        self.ctx.por_id["c003"]["orientacao"] = self.doc["planos"][2]["orientacao"] = "vertical"
        montagem.juntar_takes(self.ctx, self.doc, 3)
        self.assertNotIn("c003", cenas(self.doc["planos"][2]))
        self.assertEqual({q["orientacao"] for q in faixas.partes(self.doc["planos"][2])}, {"horizontal"})
        self.assertEqual(len({c for p in self.doc["planos"] for c in cenas(p)}), 7)     # sem repetir nenhuma
        self.conferir()

    def test_mexer_numa_faixa_nao_mexe_nas_outras(self):
        em_cima, embaixo = (dict(q) for q in self.p["faixas"])
        meio = self.p["inicio_fonte"]
        montagem.deslizar(self.ctx, self.doc, 2, 6.5, 0)
        montagem.nivelar(self.doc, 2, 1.5, 2)
        cima, baixo = self.doc["planos"][1]["faixas"]
        self.assertEqual((cima["inicio_fonte"], cima["trecho_manual"], cima.get("giro") or 0), (6.5, True, 0))
        self.assertEqual((baixo["giro"], baixo["inicio_fonte"]), (1.5, embaixo["inicio_fonte"]))
        self.assertEqual((self.p["inicio_fonte"], self.p.get("giro") or 0), (meio, 0))
        montagem.trocar(self.ctx, self.doc, 2, "c005", 0)
        self.assertEqual(cenas(self.p), ["c005", "c002", "c007"])
        self.assertFalse(self.p["faixas"][0].get("trecho_manual"))
        self.assertNotEqual(em_cima["cena"], "c005")
        self.conferir()

    def test_trocar_so_por_horizontal_e_que_nao_esteja_ao_lado(self):
        self.ctx.por_id["c005"]["orientacao"] = "vertical"
        ids = {c["id"] for c in montagem.sugestoes(self.ctx, self.doc, 2, faixa=0)}
        self.assertFalse(ids & {"c005", *cenas(self.p)}, ids)
        with self.assertRaises(midia.ErroMidia):
            montagem.trocar(self.ctx, self.doc, 2, "c005", 0)

    def test_trocar_de_lugar_leva_o_que_e_do_take(self):
        montagem.deslizar(self.ctx, self.doc, 2, 6.5, 0)
        montagem.nivelar(self.doc, 2, 1.5, 0)
        montagem.inverter(self.doc, 2, 0, 1)
        self.assertEqual(cenas(self.p), ["c002", "c008", "c007"])
        self.assertEqual((self.p["inicio_fonte"], self.p["giro"], self.p["trecho_manual"]), (6.5, 1.5, True))
        self.assertFalse(self.p["faixas"][0].get("giro") or self.p["faixas"][0].get("trecho_manual"))
        montagem.recalcular(self.ctx, self.doc)
        self.assertEqual(self.doc["planos"][1]["inicio_fonte"], 6.5)
        self.conferir()

    def test_separar_fica_com_o_escolhido(self):
        for faixa, cena in ((None, "c002"), (0, "c008"), (2, "c007")):
            doc = json.loads(json.dumps(self.doc))
            montagem.separar_takes(self.ctx, doc, 2, faixa)
            self.assertEqual((doc["planos"][1]["cena"], doc["planos"][1]["faixas"]), (cena, None))
            self.assertIsNone(montagem.plano_de(doc["planos"][1]).faixas)
            self.conferir(doc)

    def test_batidas_dividir_inserir_e_tirar(self):
        montagem.mudar_batidas(self.ctx, self.doc, 2, 6)
        self.assertAlmostEqual(self.doc["planos"][1]["dur_saida"], 3.0, 1)
        self.conferir()
        montagem.dividir(self.ctx, self.doc, 2)
        a, b = self.doc["planos"][1:3]
        self.assertEqual(cenas(a), cenas(b))
        for x, y in zip(faixas.partes(a), faixas.partes(b)):       # cada take continua de onde parou
            self.assertAlmostEqual(y["inicio_fonte"], x["inicio_fonte"] + x["dur_fonte"], 1)
        self.conferir()
        montagem.inserir(self.ctx, self.doc, 2, None)
        self.assertEqual((len(self.doc["planos"][1]["faixas"]), self.doc["planos"][2]["faixas"]), (2, None))   # o que entra é comum
        self.conferir()
        montagem.tirar(self.ctx, self.doc, 2)
        self.conferir()

    def test_mover_leva_as_tres(self):
        montagem.mover(self.ctx, self.doc, 2, 1)
        self.assertEqual(cenas(self.doc["planos"][0]), ["c008", "c002", "c007"])
        self.conferir()


class Montar(unittest.TestCase):
    def test_quantas_pedidas_sem_repetir_e_fora_das_pontas(self):
        with tempfile.TemporaryDirectory() as d:
            for versao in (1, 2, 3):
                doc = _montar(d, _voo(d, 20), 15, versao=versao, trios=2)
                com = [p for p in doc["planos"] if p.get("faixas")]
                todas = [q["cena"] for q in faixas.todas(doc["planos"])]
                self.assertEqual((len(com), len(set(todas))), (2, len(todas)), todas)
                self.assertFalse({p.get("papel") for p in com} & {"gancho", "final"})
                self.assertFalse(doc.get("editado"))
                self.assertEqual(doc["opcoes"]["trios"], 2)

    def test_sem_pedir_nada_muda(self):
        with tempfile.TemporaryDirectory() as d:
            doc = _montar(d, _voo(d, 12), 15)
            self.assertFalse(any(p.get("faixas") for p in doc["planos"]) or "trios" in doc["opcoes"])

    def test_faltam_cenas_faz_o_que_da_e_avisa(self):
        with tempfile.TemporaryDirectory() as d:
            doc = _montar(d, _voo(d, 9), 15, trios=4)
            com = sum(1 for p in doc["planos"] if p.get("faixas"))
            self.assertLess(com, 4)
            avisos = [c for c in revisao.antes(Path(d), doc) if c["tipo"] == "trios" and c["ok"] is None]
            self.assertIn("pediu 4", avisos[0]["texto"])

    def test_outra_versao_mantem_quantas(self):
        with tempfile.TemporaryDirectory() as d:
            doc = _montar(d, _voo(d, 24), 15, trios=2)
            with mock.patch.object(montagem.ritmo, "analisar", return_value=_ctx(d, _cenas_voo()).m):
                ctx = montagem.contexto(Path(d), doc)
                novo = montagem.regerar(ctx, doc)
                self.assertEqual(sum(1 for p in novo["planos"] if p.get("faixas")), 2)
                travado = next(p for p in doc["planos"] if p.get("faixas"))
                travado["travado"] = True
                novo = montagem.regerar(ctx, doc)
            self.assertEqual(cenas(novo["planos"][travado["n"] - 1]), cenas(travado))
            self.assertEqual(sum(1 for p in novo["planos"] if p.get("faixas")), 2)
            todas = [q["cena"] for q in faixas.todas(novo["planos"])]
            self.assertEqual(len(set(todas)), len(todas))

    def test_outra_versao_respeita_o_zoom_desligado(self):
        with tempfile.TemporaryDirectory() as d:
            doc = _montar(d, _voo(d, 20), 15, zoom_lento=False)
            with mock.patch.object(montagem.ritmo, "analisar", return_value=_ctx(d, _cenas_voo()).m):
                novo = montagem.regerar(montagem.contexto(Path(d), doc), doc)
            self.assertFalse(novo["opcoes"]["zoom_lento"] or any(p.get("zoom") for p in novo["planos"]))

    def test_estilo(self):
        self.assertEqual(estilo.PADROES["trios"], 0)


class Conferir(unittest.TestCase):
    def test_aponta_a_faixa(self):
        with tempfile.TemporaryDirectory() as d:
            doc = _montar(d, _voo(d, 20), 15, trios=1)
            p = next(p for p in doc["planos"] if p.get("faixas"))
            p["faixas"][0] |= {k: doc["planos"][0][k] for k in ("cena", "arquivo", "inicio_fonte")}
            conf = [c for c in revisao.antes(Path(d), doc) if c["ok"] is False and c["tipo"] == "repetida"]
            self.assertTrue(any(f"plano {p['n']:02d} (em cima)" in c["texto"] and c["n"] == p["n"] for c in conf), conf)


class Rotas(_Voo):
    def trio(self):
        return cenas(self.doc()["planos"][1])

    def test_editar_pela_tela_e_desfazer(self):
        r = self.editar("juntar", n=2)
        a = self.trio()
        self.assertEqual(len(set(a)), 3)
        self.assertEqual([v["cena"] for v in r["visual"][1]["faixas"]], a)
        self.assertNotIn("faixas", r["visual"][0])
        self.editar("faixas", n=2, de=0, para=2)
        self.assertEqual(self.trio(), a[::-1])
        self.editar("trecho", n=2, faixa=0, inicio=5.5)
        self.assertEqual(self.doc()["planos"][1]["faixas"][0]["inicio_fonte"], 5.5)
        r = self.editar("sugerir", n=2, faixa=2)
        self.assertEqual((r["sugerida"]["saiu"], r["sugerida"]["entrou"]), (a[0], self.trio()[2]))
        self.editar("separar", n=2, faixa=0)
        self.assertEqual(self.trio(), [a[2]])
        for _ in range(5):
            self.post("/api/plano/desfazer")
        self.assertIsNone(self.doc()["planos"][1].get("faixas"))
        self.post("/api/plano/editar", 422, acao="separar", n=2)

    def test_nunca_usar_marca_a_da_faixa(self):
        self.editar("juntar", n=2)
        a = self.trio()
        self.editar("nunca", n=2, faixa=2)
        b = self.trio()
        self.assertEqual((a[:2], a[2] in b), (b[:2], False))
        self.assertTrue(next(c for c in projeto.ler_triagem(self.pasta)["cenas"] if c["id"] == a[2])["nunca"])

    def test_sugestoes_da_faixa(self):
        self.editar("juntar", n=2)
        r = self.c.get("/api/plano/sugestoes", query_string={"pasta": str(self.pasta), "formato": "reels", "n": 2, "faixa": 0})
        ids = {c["id"] for c in r.get_json()["cenas"]}
        self.assertTrue(ids)
        self.assertFalse(ids & set(self.trio()))


@unittest.skipUnless(TEM_FFMPEG, "precisa do ffmpeg")
class Render(unittest.TestCase):
    CORES = {"a.mp4": "red", "b.mp4": "lime", "c.mp4": "blue"}

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.pasta = Path(cls.tmp.name)
        for nome, c in cls.CORES.items():
            # metade de cima da cor, metade de baixo branca, para ver o recorte; 60 fps num deles
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color={c}:s=640x360:r={60 if nome == 'b.mp4' else 30}:d=4",
                            "-vf", "drawbox=y=180:h=180:color=white:t=fill", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast",
                            str(cls.pasta / nome)], check=True)
        cls.fmt = montagem.Formato("t", 360, 640, "reels", 1, 60, 1, 3, False)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def plano(self, dur=2.0, inicio=0.5, **k):
        def take(arq, **e):
            return dict(cena=arq[0], arquivo=arq, orientacao="horizontal", nota=7, inicio_fonte=inicio, dur_fonte=dur, dur_saida=dur,
                        velocidade="1x", rampa=1.0, gama=1.0, **e)
        return montagem.plano_de({**take("b.mp4"), "n": 1, "quadros": round(dur * 24), "inicio_saida": 0, "musica_inicio": 0,
                                  "batidas": 4, "faixas": [take("a.mp4"), take("c.mp4")], **k})

    def render(self, p, trat=None, extras=()):
        out = self.pasta / "o.mp4"
        with mock.patch.object(midia, "decodificador_para", return_value="cpu"):
            montagem.renderizar_plano(self.pasta, p, self.fmt, None, trat, out, list(extras), ENC, None, (24, 1))
        r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(out), "-pix_fmt", "rgb24", "-f", "rawvideo", "-"], capture_output=True).stdout
        return np.frombuffer(r, np.uint8).reshape(-1, 640, 360, 3).astype(int)

    def test_um_embaixo_do_outro_com_os_quadros_certos(self):
        qs = self.render(self.plano())
        self.assertEqual(len(qs), 48)
        y = 0
        for h, canal in zip(faixas.alturas(640), (0, 1, 2)):
            for q in (qs[0], qs[-1]):
                cima, baixo = q[y + 20:y + h // 2 - 12].mean((0, 1)), q[y + h // 2 + 12:y + h - 20].mean((0, 1))
                self.assertGreater(cima[canal] - np.delete(cima, canal).max(), 100, (y, cima))
                self.assertGreater(baixo.min(), 220, (y, baixo))
            y += h

    def test_cor_de_cada_faixa_e_filtros_por_cima(self):
        t = cor.tratamento("dramatico", 1.0)
        liso, com = self.render(self.plano()), self.render(self.plano(), [None, None, t], ["drawbox=y=300:h=40:color=black:t=fill"])
        self.assertLess(np.abs(liso[5][:200] - com[5][:200]).mean(), 3)
        self.assertGreater(np.abs(liso[5][440:] - com[5][440:]).mean(), 8)
        self.assertLess(com[5][305:335].mean(), 5)

    def test_take_que_acaba_antes_e_recusado(self):
        p = self.plano(inicio=2.8)
        with self.assertRaisesRegex(midia.ErroMidia, "um dos takes acaba antes"):
            self.render(p)

    def test_assinatura_muda_com_qualquer_faixa(self):
        def sig(p, trat=None):
            return montagem.assinatura(self.pasta, p, self.fmt, None, trat, ENC, None, None, (24, 1))
        base = self.plano()
        self.assertEqual(sig(base), sig(self.plano()))
        outro = self.plano()
        outro.faixas[0]["inicio_fonte"] = 0.7
        trocado = self.plano()
        trocado.faixas.reverse()
        so_um = self.plano(faixas=None)
        todas = [sig(base), sig(outro), sig(trocado), sig(so_um), sig(base, [None, None, cor.tratamento("quente")])]
        self.assertEqual(len(set(todas)), 5)

    def test_previa_diz_onde_fica_cada_um(self):
        cs = [_cena(a[0], a, 0.0, 4.0) for a in self.CORES]
        projeto.salvar_triagem(self.pasta, {"versao": 1, "cenas": cs, "arquivos": []})
        ctx = _ctx(self.pasta, cs)
        doc = _doc(ctx, ["b"])
        montagem.juntar_takes(ctx, doc, 1)
        with mock.patch.object(previa.proxy, "pronto", return_value=None):
            d = previa.montar(self.pasta, doc, None)
        p = d["pecas"][0]
        self.assertEqual([(f["faixa"], f["y"], f["h"]) for f in p["faixas"]], [(0, 0, 640), (1, 640, 640), (2, 1280, 640)])
        self.assertEqual((p["cena"], [f["cena"] for f in p["faixas"]]), ("b", cenas(doc["planos"][0])))
        self.assertEqual(set(d["faltam"]), set(self.CORES))


if __name__ == "__main__":
    unittest.main()
