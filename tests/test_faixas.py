"""3 takes juntos na mesma cena de um vídeo vertical: escolher, editar cada faixa, renderizar e conferir. De um take
vertical aparece uma tira da altura, que o Enquadrar… da faixa escolhe."""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from types import SimpleNamespace

from dronetools import cor, estilo, faixas, midia, montagem, previa, projeto, revisao, vertical
from tests.test_etapa3 import _montar, _voo
from tests.test_etapa4 import _Voo
from tests.test_storyboard import _cena, _cenas_voo, _ctx, _doc

TEM_FFMPEG = shutil.which("ffmpeg") is not None
ENC = ("libx264", ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "8"], "yuv420p")


def cenas(p):
    return [q["cena"] for q in faixas.partes(p)]


def deitar(ctx, doc, *ids, fluxo_y=0.2):
    """Torna as cenas verticais (e os planos que as usam), com a imagem correndo `fluxo_y` %/s na altura."""
    for i in ids:
        c = ctx.por_id[i]
        c["orientacao"] = "vertical"
        c["metricas"] = {**c["metricas"], "fluxo_y": fluxo_y}
        for q in faixas.todas(doc["planos"]) if doc else []:
            if q["cena"] == i:
                q["orientacao"] = "vertical"


class Contas(unittest.TestCase):
    def test_so_em_video_em_pe(self):
        self.assertEqual({n: faixas.aceita(f) for n, f in montagem.FORMATOS.items()},
                         {n: f.altura > f.largura for n, f in montagem.FORMATOS.items()})
        self.assertFalse(faixas.aceita(montagem.FORMATOS["quadrado"]))

    def test_vertical_que_corre_na_altura(self):
        c = {"orientacao": "vertical", "manobra": "avanço rápido", "metricas": {"fluxo_y": -0.7}}
        self.assertEqual((faixas.corre_na_altura(c), faixas.cabe(c)), (False, True))
        c["metricas"]["fluxo_y"] = -4.0          # a câmera inclinando: atravessa a faixa num instante
        self.assertEqual((faixas.corre_na_altura(c), faixas.cabe(c)), (True, False))
        self.assertTrue(faixas.cabe({**c, "orientacao": "horizontal"}))     # o horizontal entra inteiro
        # triagem antiga, sem a medida: pelo tipo de plano
        self.assertTrue(faixas.corre_na_altura({"manobra": "revelação"}))
        self.assertFalse(faixas.corre_na_altura({"manobra": "órbita rápido"}))

    def test_tira_de_um_vertical(self):
        self.assertAlmostEqual(faixas.janela(1080, 640, 2160, 3840), 1 / 3, 3)     # 9:16: um terço da altura
        self.assertAlmostEqual(faixas.janela(1080, 450, 2160, 3840), 0.234, 3)     # 4:5: menos de um quarto
        self.assertEqual(faixas.janela(1080, 640, 3840, 2160), 1.0)                # o horizontal: a altura toda
        k = 1 / 3
        self.assertEqual([faixas.deslocamento(c, k) for c in (0.5, k / 2, 0.0, 1 - k / 2, 1.0)], [0.5, 0.0, 0.0, 1.0, 1.0])
        self.assertEqual(faixas.deslocamento(0.1, 1.0), 0.5)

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

    def test_faltam_cenas_e_nada_muda(self):
        ctx = _ctx("C:/voo", _cenas_voo(2))
        doc = _doc(ctx, ["c001"])
        antes = json.dumps(doc)
        with self.assertRaisesRegex(midia.ErroMidia, "faltam cenas com 2.0 s"):
            montagem.juntar_takes(ctx, doc, 1)
        self.assertEqual(json.dumps(doc), antes)

    def test_cena_vertical_calma_fica_no_meio(self):
        deitar(self.ctx, self.doc, "c003")
        montagem.juntar_takes(self.ctx, self.doc, 3)
        p = self.doc["planos"][2]
        self.assertEqual((p["cena"], p["orientacao"]), ("c003", "vertical"))
        self.assertEqual({q["orientacao"] for q in p["faixas"]}, {"horizontal"})   # as outras duas: horizontais
        self.conferir()

    def test_cena_vertical_que_corre_sai(self):
        deitar(self.ctx, self.doc, "c003", fluxo_y=6.0)
        montagem.juntar_takes(self.ctx, self.doc, 3)
        self.assertNotIn("c003", cenas(self.doc["planos"][2]))
        self.assertEqual({q["orientacao"] for q in faixas.partes(self.doc["planos"][2])}, {"horizontal"})
        self.assertEqual(len({c for p in self.doc["planos"] for c in cenas(p)}), 7)     # sem repetir nenhuma
        self.conferir()

    def test_horizontais_antes_e_verticais_quando_faltam(self):
        ctx = _ctx("C:/voo", _cenas_voo())
        deitar(ctx, None, "c007", "c008")              # as de nota mais alta, verticais
        doc = _doc(ctx, ["c001", "c002", "c003"])
        montagem.juntar_takes(ctx, doc, 2)
        self.assertEqual(cenas(doc["planos"][1]), ["c006", "c002", "c005"])
        ctx = _ctx("C:/voo", _cenas_voo())
        deitar(ctx, None, "c004", "c005", "c006", "c007")
        deitar(ctx, None, "c008", fluxo_y=5.0)         # a melhor, mas a imagem corre na altura
        doc = _doc(ctx, ["c001", "c002", "c003"])
        montagem.juntar_takes(ctx, doc, 2)
        self.assertEqual(cenas(doc["planos"][1]), ["c007", "c002", "c006"])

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

    def test_trocar_por_vertical_mas_nao_pelo_que_esta_ao_lado(self):
        deitar(self.ctx, None, "c005")
        deitar(self.ctx, None, "c006", fluxo_y=5.0)
        sug = montagem.sugestoes(self.ctx, self.doc, 2, faixa=0)
        ids = [c["id"] for c in sug]
        self.assertFalse(set(ids) & set(cenas(self.p)), ids)
        self.assertEqual({c["id"]: c["corre"] for c in sug if c["id"] in ("c005", "c006")}, {"c005": False, "c006": True})
        self.assertLess(ids.index("c004"), ids.index("c006"))          # a que corre vai para o fim do seu grupo
        with self.assertRaisesRegex(midia.ErroMidia, "outra faixa"):
            montagem.trocar(self.ctx, self.doc, 2, "c007", 0)
        montagem.trocar(self.ctx, self.doc, 2, "c005", 0)
        self.assertEqual((self.p["faixas"][0]["cena"], self.p["faixas"][0]["orientacao"]), ("c005", "vertical"))
        self.conferir()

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

    def test_enquadrar_a_tira_de_um_vertical(self):
        tri = projeto.ler_triagem(self.pasta)
        c3 = next(c for c in tri["cenas"] if c["id"] == "c003")
        c3["orientacao"] = "vertical"
        projeto.gravar_json(projeto.arq_triagem(self.pasta), tri)
        info = SimpleNamespace(largura_exib=2160, altura_exib=3840, vertical=True)
        with mock.patch.object(midia, "probe", return_value=info):
            r = self.c.get("/api/enquadramento/cena", query_string={"pasta": str(self.pasta), "id": "c003"}).get_json()
            self.assertEqual((r["eixo"], r["manual"], r["pontos"]), ("y", False, [[c3["inicio"], 0.5]]))
            r = self.post("/api/enquadramento/cena", id="c003", marcas=[[c3["inicio"], 0.0], [c3["fim"], 0.7]])
            self.assertEqual((r["eixo"], r["manual"]), ("y", True))
            self.assertAlmostEqual(r["pontos"][0][1], 1 / 6, 3)     # a tira não sai do quadro
            self.assertAlmostEqual(r["pontos"][-1][1], 0.7, 3)
            # seguir: a tira anda com a altura do assunto, não com a largura
            ts, pos = np.arange(0, 3, 0.1) + c3["inicio"], np.column_stack([np.full(30, 0.9), np.linspace(0.3, 0.6, 30)])
            with mock.patch("dronetools.assunto.medir", return_value=(ts, pos, np.ones(30))):
                r = self.post("/api/enquadramento/seguir", id="c003", t=c3["inicio"] + 1, x=0.9, y=0.4)
            self.assertTrue(all(0.25 < y < 0.7 for _, y in r["pontos"]), r["pontos"])
            # a miniatura da faixa mostra a tira escolhida; a tela do 9:16 continua sem as cenas verticais
            doc = self.doc()
            doc["planos"][2]["orientacao"] = "vertical"
            projeto.salvar_rascunho(self.pasta, "reels", doc)
            r = self.editar("juntar", n=3)
            v = r["visual"][2]["faixas"]
            self.assertEqual([x.get("y") is not None for x in v], [False, True, False])
            lista = self.c.get("/api/enquadramento", query_string={"pasta": str(self.pasta)}).get_json()
        self.assertNotIn("c003", [c["id"] for c in lista["cenas"]])
        self.assertEqual(vertical.carregar_planos(projeto.arq_enquadramento(self.pasta))["c003"]["modo"], "assunto")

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
        # um take em pé com um terço de cada cor: vermelho em cima, verde no meio, azul embaixo
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=red:s=360x640:r=30:d=4",
                        "-vf", "drawbox=y=213:h=214:color=lime:t=fill,drawbox=y=427:h=213:color=blue:t=fill",
                        "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast", str(cls.pasta / "v.mp4")], check=True)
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

    def render(self, p, trat=None, extras=(), pv=None):
        out = self.pasta / "o.mp4"
        with mock.patch.object(midia, "decodificador_para", return_value="cpu"):
            montagem.renderizar_plano(self.pasta, p, self.fmt, pv, trat, out, list(extras), ENC, None, (24, 1))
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

    def test_a_tira_do_vertical_e_a_escolhida(self):
        p = self.plano(arquivo="v.mp4", orientacao="vertical")
        h = faixas.alturas(640)[1]

        def meio(qs, k):     # a cor no miolo da faixa do meio, no quadro k
            return qs[k][h + 25:2 * h - 25, 40:-40].mean((0, 1))
        cores = {"vermelho": 0, "verde": 1, "azul": 2}

        def cor_de(v):
            return next(n for n, c in cores.items() if v[c] - np.delete(v, c).max() > 100)
        self.assertEqual(cor_de(meio(self.render(p), 0)), "verde")              # sem escolha: a do meio
        qs = self.render(p, pv={"faixas": [None, {"modo": "fixo", "x": 0.0}, None]})
        self.assertEqual(cor_de(meio(qs, 0)), "vermelho")                       # encostada em cima
        anda = {"modo": "pontos", "pontos": [[0.5, 0.0], [2.5, 1.0]]}           # desce do alto até embaixo
        qs = self.render(p, pv={"faixas": [None, anda, None]})
        self.assertEqual((cor_de(meio(qs, 0)), cor_de(meio(qs, len(qs) - 1))), ("vermelho", "azul"))
        self.assertGreater(qs[0][:h - 20].mean((0, 1))[0], 200)                 # a de cima não muda: a.mp4 em vermelho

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
        todas = [sig(base), sig(outro), sig(trocado), sig(so_um), sig(base, [None, None, cor.tratamento("quente")]),
                 montagem.assinatura(self.pasta, base, self.fmt, {"faixas": [None, {"modo": "fixo", "x": 0.2}, None]}, None,
                                     ENC, None, None, (24, 1))]
        self.assertEqual(len(set(todas)), 6)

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
        self.assertEqual({f["recorte"]["tipo"] for f in p["faixas"]}, {"cobrir"})
        self.assertFalse(any("pontos" in f["recorte"] for f in p["faixas"]))

    def test_tira_escolhida_vai_para_a_previa_e_o_render(self):
        cs = [_cena(a[0], a, 0.0, 4.0) for a in self.CORES] + [_cena("v", "v.mp4", 0.0, 4.0, orientacao="vertical")]
        projeto.salvar_triagem(self.pasta, {"versao": 1, "cenas": cs, "arquivos": []})
        arq = projeto.arq_enquadramento(self.pasta)
        self.addCleanup(lambda: arq.unlink(missing_ok=True))
        ctx = _ctx(self.pasta, cs)
        doc = _doc(ctx, ["v"])
        doc["planos"][0]["orientacao"] = "vertical"
        montagem.juntar_takes(ctx, doc, 1)
        self.assertEqual(cenas(doc["planos"][0])[1], "v")          # a cena dele fica no meio
        planos = [montagem.plano_de(p) for p in doc["planos"]]
        self.assertIsNone(montagem._enquadramentos(self.pasta, montagem.FORMATOS["reels"], planos, "fixo")[0])
        arq.parent.mkdir(parents=True, exist_ok=True)
        vertical.salvar_planos(arq, {"v": {"arquivo": "v.mp4", "inicio": 0.0, "fim": 4.0, "orientacao": "vertical",
                                           "modo": "fixo", "x": 0.2, "manual": True}})
        pv = montagem._enquadramentos(self.pasta, montagem.FORMATOS["reels"], planos, "fixo")[0]
        self.assertEqual([x and x["x"] for x in pv["faixas"]], [None, 0.2, None])
        with mock.patch.object(previa.proxy, "pronto", return_value=None):
            d = previa.montar(self.pasta, doc, None)
        f = d["pecas"][0]["faixas"]
        self.assertEqual([x["recorte"] for x in f], [{"tipo": "cobrir"}, {"tipo": "cobrir", "pontos": [[doc["planos"][0]["inicio_fonte"], 0.2]]},
                                                     {"tipo": "cobrir"}])


if __name__ == "__main__":
    unittest.main()
