"""Ilusões: o mesmo céu, a virada de mundo, o espelho e o planetinha, no storyboard e como posts soltos."""
import io
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

from dronetools import faixas, ilusoes, ilusoes_cenas, midia, montagem, previa, projeto, revisao, soltas, vertical
from tests.test_etapa4 import _Voo
from tests.test_storyboard import _cena, _ctx, _doc

TEM_FFMPEG = shutil.which("ffmpeg") is not None
ENC = ("libx264", ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "8"], "yuv420p")
AZUL, CINZA, VERDE, AREIA = (230, 170, 90), (190, 190, 190), (40, 110, 40), (120, 180, 210)     # BGR


def quadro(ceu=AZUL, chao=VERDE, w=160, h=90, hz=0.5):
    im = np.empty((h, w, 3), np.uint8)
    im[:round(h * hz)], im[round(h * hz):] = ceu, chao
    return im


def cenas_voo(pasta, n=6, baixo=(), dur=11.0, ceus=None):
    """Um voo com a câmera reta (horizonte no meio), com as miniaturas da triagem; as `baixo` olham para o chão."""
    out = []
    for k in range(1, n + 1):
        i = f"c{k:03d}"
        c = _cena(i, f"DJI_{k:04d}_D.MP4", 1.0, 1.0 + dur, nota=6.0 + k * 0.3, energia=k / n)
        c["metricas"]["gimbal_graus"] = -80.0 if i in baixo else 0.0
        d = Path(pasta) / midia.PASTA_SAIDA / "triagem" / "cache" / Path(c["arquivo"]).stem
        d.mkdir(parents=True)
        for t in range(0, int(dur) + 3, 2):
            cv2.imwrite(str(d / f"{t}.jpg"), quadro((ceus or {}).get(i, AZUL), hz=0.0 if i in baixo else 0.5))
        out.append(c)
    return out


def cenas(p):
    return [q["cena"] for q in faixas.partes(p)]


def perto(a, b, folga=14):
    return np.abs(np.float32(a) - np.float32(b)).max() <= folga


class Contas(unittest.TestCase):
    M = {"hz": 0.5, "topo": 0.5, "cor": [150.0, 120.0, 100.0]}

    def arranjo(self, tipo, W=360, H=640, dur=4.0, asps=(16 / 9, 16 / 9), ms=None, **a):
        return ilusoes.arranjo({"tipo": tipo, **a}, ms or [self.M] * 2, list(asps), W, H, dur)

    def test_horizonte_pela_inclinacao(self):
        self.assertAlmostEqual(ilusoes.horizonte_da_camera(0, 16 / 9), 0.5)
        self.assertLess(ilusoes.horizonte_da_camera(-15, 16 / 9), 0.25)      # olhando para baixo, a linha sobe no quadro
        self.assertGreater(ilusoes.horizonte_da_camera(-15, 9 / 16), 0.25)   # no take em pé, sobe menos

    def test_ajustes_fora_da_faixa(self):
        self.assertEqual(ilusoes.normalizar({"tipo": "ceu", "ceu": 9})["ceu"], ilusoes.FAIXAS_DOS_AJUSTES["ceu"]["ceu"][2])
        self.assertIsNone(ilusoes.normalizar({"tipo": "ceu", "deitado": "talvez"})["deitado"])
        self.assertEqual(ilusoes.normalizar({"tipo": "virada", "ritmo": "x"})["ritmo"], "suave")
        with self.assertRaises(midia.ErroMidia):
            ilusoes.normalizar({"tipo": "outra"})

    def test_mesmo_ceu_tem_chao_nas_duas_pontas(self):
        a = self.arranjo("ceu", deitado=False, ceu=0.4)
        im = ilusoes.amostra(a, [quadro(), quadro(chao=AREIA)], 360, 640)
        self.assertEqual(im.shape, (640, 360, 3))
        self.assertTrue(perto(im[-20, 180], VERDE) and perto(im[20, 180], AREIA) and perto(im[320, 180], AZUL), im[::80, 180])
        hz = np.nonzero(np.abs(np.int32(im[:, 180, 0]) - AZUL[0]) < 40)[0]
        self.assertAlmostEqual((hz[-1] - hz[0]) / 640, 0.4, 1)               # quanto de céu você pediu

    def test_deitado_quando_o_take_e_da_outra_orientacao(self):
        self.assertTrue(self.arranjo("ceu")["deitado"])                      # horizontal num 9:16: entra inteiro
        self.assertFalse(self.arranjo("ceu", asps=(9 / 16, 9 / 16))["deitado"])
        self.assertFalse(self.arranjo("ceu", deitado=False)["deitado"])
        im = ilusoes.amostra(self.arranjo("ceu"), [quadro(), quadro(chao=AREIA)], 360, 640)
        self.assertTrue(perto(im[320, -10], VERDE) and perto(im[320, 10], AREIA) and perto(im[320, 180], AZUL), im[320, ::45])

    def test_a_emenda_iguala_os_dois_ceus(self):
        a = self.arranjo("ceu", deitado=False)
        im = np.float32(ilusoes.amostra(a, [quadro(), quadro(ceu=tuple(int(v * 0.75) for v in AZUL))], 360, 640))
        ceu = im[230:410, 180].mean(1)
        self.assertLess(np.abs(np.diff(ceu)).max(), 3.0)                     # nenhum degrau no meio do céu

    def test_virada_embala_e_pousa_sem_tranco(self):
        a = self.arranjo("virada", dur=5.0, em=2.4)
        ps = np.array([ilusoes.passo(a, t) for t in np.arange(0, 5, 1 / 30)])
        v = np.diff(ps)
        self.assertEqual((ps[0], round(float(ilusoes.passo(a, 5.0)), 6)), (0.0, 1.0))
        self.assertGreaterEqual(v.min(), 0)
        pico = int(v.argmax())
        self.assertTrue((np.diff(v[:pico + 1]) >= -1e-9).all() and (np.diff(v[pico:]) <= 1e-9).all())   # um sino só
        self.assertAlmostEqual(pico / 30, 2.4, 1)
        self.assertLess(np.abs(np.diff(v)).max(), 0.12 * v.max())            # nunca muda de velocidade de repente
        self.assertLess(max(v[0], v[-1]), 0.02 * v.max())

    def test_virada_comeca_e_termina_no_take_limpo(self):
        a = self.arranjo("virada", dur=4.0, em=2.0)
        ims = [quadro(w=90, h=160), quadro(ceu=CINZA, chao=AREIA, w=90, h=160)]
        ini, meio, fim = (ilusoes.amostra(a, ims, 360, 640, t) for t in (0.0, 2.0, 4.0))
        self.assertTrue(perto(ini[-30, 180], VERDE) and perto(ini[30, 180], AZUL))
        self.assertTrue(perto(fim[-30, 180], AREIA) and perto(fim[30, 180], CINZA))
        self.assertTrue(perto(meio[320, 180], np.mean([AZUL, CINZA], 0), 40), meio[320, 180])     # no meio, o céu dos dois

    def test_quanto_cada_take_da_virada_aparece(self):
        sai, chega = ilusoes.na_tela(3.0, 6.0)
        self.assertEqual((sai, chega), (3.0 + ilusoes.DEPOIS, 3.0 - ilusoes.ANTES))
        self.assertEqual(ilusoes.na_tela(0.5, 1.0), (1.0, 0.0))
        a = self.arranjo("virada", dur=6.0, em=3.0)                          # quem está parado não aparece
        self.assertLess(ilusoes.passo(a, chega), 0.02)
        self.assertGreater(ilusoes.passo(a, sai), 0.95)

    def test_espelho_e_planetinha(self):
        im0 = quadro(w=320, h=180)
        im0[:, 160:240] = (0, 0, 255)
        for lado in ("dir", "esq"):
            im = ilusoes.amostra(self.arranjo("espelho", lado=lado), [im0], 360, 640)
            self.assertTrue(np.array_equal(im, im[:, ::-1]))
            self.assertEqual(perto(im[320, 180], (0, 0, 255), 40), lado == "dir")
        p = ilusoes.amostra(self.arranjo("planeta", tamanho=0.3), [quadro()], 360, 640)
        self.assertTrue(perto(p[320, 180], VERDE) and perto(p[5, 5], AZUL))
        raio = np.abs(np.int32(p[320, :, 0]) - AZUL[0]) > 60
        self.assertAlmostEqual(raio.sum() / 2 / 360, 0.3, 1)

    def test_sem_ceu_a_conta_nao_quebra(self):
        for hz in (0.0, 1.0):
            m = {"hz": hz, "topo": hz, "cor": [1.0, 2.0, 3.0]}
            for tipo in ilusoes.TIPOS:
                for W, H in ((360, 640), (640, 360), (400, 400), (400, 500)):
                    im = ilusoes.amostra(self.arranjo(tipo, W, H, ms=[m, m]), [quadro(), quadro()], W, H, 2.0)
                    self.assertEqual(im.shape, (H, W, 3), (tipo, hz))


class Editar(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ceus = {"c002": CINZA, "c004": CINZA}
        self.ctx = _ctx(Path(tmp.name).resolve(), cenas_voo(tmp.name, 7, baixo=("c005",), ceus=ceus))
        self.doc = _doc(self.ctx, ["c001", "c002", "c003"])
        self.antes = json.loads(json.dumps(self.doc))

    def conferir(self, doc=None):
        doc = doc or self.doc
        self.assertEqual([p["n"] for p in doc["planos"]], list(range(1, len(doc["planos"]) + 1)))
        self.assertAlmostEqual(sum(p["dur_saida"] for p in doc["planos"]), doc["duracao"], 1)
        for p in doc["planos"]:
            for q in faixas.partes(p):
                c = self.ctx.por_id[q["cena"]]
                self.assertGreaterEqual(q["inicio_fonte"], c["inicio"] - 0.01)
                self.assertLessEqual(q["inicio_fonte"] + q["dur_fonte"], c["fim"] + 0.05)
                self.assertAlmostEqual(q["dur_fonte"], faixas.na_tela(q), 1)
        json.dumps(doc)

    def test_mesmo_ceu_escolhe_o_ceu_da_mesma_cor(self):
        ilusoes_cenas.aplicar(self.ctx, self.doc, 2, "ceu")
        p = self.doc["planos"][1]
        self.assertEqual(cenas(p), ["c002", "c004"])      # o outro cinza, e não o de nota maior
        self.assertEqual((p["ilusao"]["tipo"], p["dur_saida"], self.doc["duracao"]),
                         ("ceu", self.antes["planos"][1]["dur_saida"], self.antes["duracao"]))
        self.assertFalse(faixas.trio(p))
        self.conferir()
        ilusoes_cenas.inverter(self.ctx, self.doc, 2)
        self.assertEqual(cenas(p), ["c004", "c002"])
        self.conferir()

    def test_mundo_dobrado_quando_nao_ha_outra_com_ceu(self):
        for i in ("c001", "c003", "c004", "c006", "c007"):
            self.ctx.por_id[i]["metricas"]["gimbal_graus"] = -80.0
        ilusoes_cenas.aplicar(self.ctx, self.doc, 2, "ceu")
        self.assertEqual(cenas(self.doc["planos"][1]), ["c002", "c002"])
        self.conferir()

    def test_recusa_cena_sem_ceu(self):
        montagem.trocar(self.ctx, self.doc, 2, "c005")
        for tipo in ("ceu", "planeta", "virada"):
            with self.assertRaisesRegex(midia.ErroMidia, "c005.*céu"):
                ilusoes_cenas.aplicar(self.ctx, self.doc, 2, tipo)
        ilusoes_cenas.aplicar(self.ctx, self.doc, 2, "espelho")               # o espelho não precisa de céu
        self.conferir()
        ilusoes_cenas.aplicar(self.ctx, self.doc, 1, "ceu")
        with self.assertRaisesRegex(midia.ErroMidia, "céu"):
            montagem.trocar(self.ctx, self.doc, 1, "c005", 1)

    def test_desfazer_com_o_take_escolhido(self):
        ilusoes_cenas.aplicar(self.ctx, self.doc, 2, "ceu")
        ilusoes_cenas.desfazer(self.ctx, self.doc, 2, 1)
        self.assertEqual(cenas(self.doc["planos"][1]), ["c004"])
        self.assertFalse(self.doc["planos"][1].get("ilusao"))
        self.conferir()
        for tipo in ("espelho", "planeta"):
            ilusoes_cenas.aplicar(self.ctx, self.doc, 1, tipo)
            self.conferir()
            ilusoes_cenas.desfazer(self.ctx, self.doc, 1)
            self.assertEqual(cenas(self.doc["planos"][0]), ["c001"])

    def test_virada_junta_dois_planos_e_volta(self):
        ilusoes_cenas.aplicar(self.ctx, self.doc, 1, "virada")
        p = self.doc["planos"][0]
        self.assertEqual((len(self.doc["planos"]), cenas(p), p["batidas"], p["ilusao"]["corte"]), (2, ["c001", "c002"], 8, 4))
        self.assertEqual(self.doc["duracao"], self.antes["duracao"])
        self.assertAlmostEqual(p["ilusao"]["em"], 2.0, 2)                     # onde estava o corte: na batida
        self.assertAlmostEqual(p["tela"], 2.0 + ilusoes.DEPOIS, 2)
        self.assertAlmostEqual(p["faixas"][0]["atraso"], 2.0 - ilusoes.ANTES, 2)
        self.conferir()
        ilusoes_cenas.desfazer(self.ctx, self.doc, 1)
        self.conferir()
        self.assertEqual([(q["cena"], q["batidas"], q["dur_saida"]) for q in self.doc["planos"]],
                         [(q["cena"], q["batidas"], q["dur_saida"]) for q in self.antes["planos"]])
        self.assertTrue(all(not q.get("faixas") and not q.get("tela") for q in self.doc["planos"]))

    def test_trocar_de_ilusao(self):
        ilusoes_cenas.aplicar(self.ctx, self.doc, 1, "virada")
        ilusoes_cenas.aplicar(self.ctx, self.doc, 1, "ceu")                    # a virada volta a ser dois planos
        self.assertEqual([p["cena"] for p in self.doc["planos"]], ["c001", "c002", "c003"])
        ilusoes_cenas.aplicar(self.ctx, self.doc, 1, "planeta")
        self.assertEqual((cenas(self.doc["planos"][0]), self.doc["planos"][0]["ilusao"]["tipo"]), (["c001"], "planeta"))
        self.conferir()

    def test_a_passagem_anda_de_batida_em_batida(self):
        ilusoes_cenas.aplicar(self.ctx, self.doc, 1, "virada")
        ilusoes_cenas.ajustar(self.ctx, self.doc, 1, {"corte": 5, "ritmo": "rapido"})
        il = self.doc["planos"][0]["ilusao"]
        self.assertEqual((il["corte"], round(il["em"], 2), il["ritmo"]), (5, 2.5, "rapido"))
        ilusoes_cenas.ajustar(self.ctx, self.doc, 1, {"corte": 99})
        self.assertEqual(self.doc["planos"][0]["ilusao"]["corte"], 7)
        montagem.mudar_batidas(self.ctx, self.doc, 1, 6)
        self.assertLessEqual(self.doc["planos"][0]["ilusao"]["corte"], 5)
        self.conferir()

    def test_virada_recusada(self):
        with self.assertRaisesRegex(midia.ErroMidia, "último"):
            ilusoes_cenas.aplicar(self.ctx, self.doc, 3, "virada")
        ilusoes_cenas.aplicar(self.ctx, self.doc, 2, "espelho")
        with self.assertRaisesRegex(midia.ErroMidia, "plano 2 já é uma ilusão"):
            ilusoes_cenas.aplicar(self.ctx, self.doc, 1, "virada")
        with self.assertRaisesRegex(midia.ErroMidia, "desse tipo"):
            ilusoes_cenas.aplicar(self.ctx, self.doc, 2, "espelho")
        self.ctx.por_id["c003"].update(fim=3.2, duracao=2.2)                   # só cabe no plano dela
        ilusoes_cenas.desfazer(self.ctx, self.doc, 2)
        with self.assertRaisesRegex(midia.ErroMidia, "c003 tem 2.2 s"):
            ilusoes_cenas.aplicar(self.ctx, self.doc, 2, "virada")

    def test_as_edicoes_de_sempre(self):
        ilusoes_cenas.aplicar(self.ctx, self.doc, 2, "ceu")
        montagem.mover(self.ctx, self.doc, 2, 1)
        montagem.deslizar(self.ctx, self.doc, 1, 6.0, 1)
        montagem.mudar_batidas(self.ctx, self.doc, 1, 6)
        self.conferir()
        self.assertEqual([p["batidas"] for p in self.doc["planos"]], [6, 4, 4])
        lista = montagem.sugestoes(self.ctx, self.doc, 1, faixa=1)
        self.assertNotIn("c005", [c["id"] for c in lista])
        montagem.trocar(self.ctx, self.doc, 1, "c006", 1)
        self.assertEqual(cenas(self.doc["planos"][0]), ["c002", "c006"])
        novo = montagem.regerar(self.ctx, json.loads(json.dumps(self.doc)))
        self.conferir(novo)
        self.assertEqual([cenas(p) for p in novo["planos"] if p.get("ilusao")], [["c002", "c006"]])     # fica como você deixou
        montagem.tirar(self.ctx, self.doc, 1)
        self.conferir()

    def test_conferencia(self):
        ilusoes_cenas.aplicar(self.ctx, self.doc, 2, "ceu")
        montagem.trocar(self.ctx, self.doc, 2, "c002", 1)
        projeto.gravar_json(projeto.arq_triagem(self.ctx.pasta), {**self.ctx.triagem, "resumo": {}})
        with mock.patch.object(midia, "probe", side_effect=midia.ErroMidia("x")):
            tipos = {c["tipo"]: c["texto"] for c in revisao.antes(self.ctx.pasta, self.doc) if c["ok"] is False}
            self.assertFalse({"repetida", "vista", "ceu", "parado"} & set(tipos), tipos)     # dobrar o mundo é de propósito
            d = Path(self.ctx.pasta) / midia.PASTA_SAIDA / "triagem" / "cache" / "DJI_0002_D"
            self.ctx.por_id["c002"]["metricas"]["gimbal_graus"] = -60.0
            projeto.gravar_json(projeto.arq_triagem(self.ctx.pasta), {**self.ctx.triagem, "resumo": {}})
            self.assertTrue(d.is_dir())
            self.assertIn("ceu", {c["tipo"] for c in revisao.antes(self.ctx.pasta, self.doc) if c["ok"] is False})


def _info(arq):
    return midia.InfoVideo(Path(arq), 3840, 2160, 30.0, 60.0, 0, "h264", "yuv420p", "bt709")


class NaTela(_Voo):
    def setUp(self):
        super().setUp()
        cs = cenas_voo(self.pasta, 8, baixo=("c008",))
        projeto.gravar_json(projeto.arq_triagem(self.pasta), {"cenas": cs, "resumo": {}, "arquivos": [
            {"arquivo": c["arquivo"], "duracao": 60.0} for c in cs]})
        for p in (mock.patch.object(midia, "probe", side_effect=_info),
                  mock.patch.object(vertical, "planejar", return_value={"modo": "fixo", "x": 0.4})):
            p.start()
            self.addCleanup(p.stop)

    def test_por_ajustar_inverter_e_desfazer(self):
        r = self.editar("ilusao", n=2, tipo="ceu")
        p, v = r["plano"]["planos"][1], r["visual"][1]
        self.assertEqual((p["ilusao"]["tipo"], len(v["faixas"]), r["historico"]["ultima"]), ("ceu", 2, "pôr uma ilusão no plano 2"))
        chave = v["ilusao"]
        r = self.editar("ilusao_ajuste", n=2, ajustes={"ceu": 0.5})
        self.assertEqual(r["plano"]["planos"][1]["ilusao"]["ceu"], 0.5)
        self.assertNotEqual(r["visual"][1]["ilusao"], chave)                  # a imagem do cartão é outra
        antes = cenas(r["plano"]["planos"][1])
        r = self.editar("faixas", n=2, de=0, para=1)
        self.assertEqual((cenas(r["plano"]["planos"][1]), r["historico"]["ultima"]), (antes[::-1], "trocar de lugar os takes do plano 2"))
        r = self.editar("separar", n=2, faixa=1)
        self.assertEqual((self.cenas()[1], r["historico"]["ultima"]), (antes[0], "desfazer a ilusão do plano 2"))
        r = self.post("/api/plano/desfazer")
        self.assertEqual(r["plano"]["planos"][1]["ilusao"]["tipo"], "ceu")

    def test_virada_e_erros(self):
        n = len(self.cenas())
        self.assertEqual(len(self.editar("ilusao", n=1, tipo="virada")["plano"]["planos"]), n - 1)
        self.assertEqual(len(self.editar("separar", n=1)["plano"]["planos"]), n)
        self.assertIn("último", self.post("/api/plano/editar", 422, acao="ilusao", n=n, tipo="virada")["erro"])
        self.post("/api/plano/editar", 422, acao="ilusao", n=1, tipo="outra")
        self.post("/api/plano/editar", 400, acao="ilusao", n=1)

    def test_imagem_do_cartao(self):
        self.editar("ilusao", n=1, tipo="virada")
        self.editar("ilusao", n=2, tipo="planeta")
        for n in (1, 2):
            r = self.c.get("/api/plano/ilusao", query_string={"pasta": self.pasta, "formato": "reels", "n": n})
            self.assertEqual((r.status_code, r.mimetype), (200, "image/jpeg"), r.data[:200])
            im = cv2.imdecode(np.frombuffer(r.data, np.uint8), cv2.IMREAD_COLOR)
            self.assertEqual(im.shape[:2], (360, 202))
        self.assertEqual(self.c.get("/api/plano/ilusao", query_string={"pasta": self.pasta, "formato": "reels", "n": 3}).status_code, 404)

    def test_previa_ao_vivo(self):
        self.editar("ilusao", n=1, tipo="virada")
        self.editar("ilusao", n=2, tipo="ceu")
        self.editar("ilusao", n=3, tipo="espelho")
        d = previa.montar(self.pasta, self.doc(), None, com_marca=False)
        virada, ceu, espelho = d["pecas"]
        self.assertEqual([p["ilusao"]["tipo"] for p in d["pecas"]], ["virada", "ceu", "espelho"])
        self.assertEqual([p["duracao"] for p in d["pecas"]], [p["dur_saida"] for p in self.doc()["planos"]])
        a, b = virada["faixas"]
        self.assertEqual((a["recorte"]["tipo"], a["atraso"]), ("faixa", 0.0))
        self.assertAlmostEqual(b["atraso"] + b["duracao"], virada["duracao"], 1)
        self.assertEqual([q["recorte"] for q in ceu["faixas"]], [{"tipo": "inteiro"}] * 2)
        self.assertNotIn("faixas", espelho)
        self.assertEqual(espelho["recorte"], {"tipo": "inteiro"})
        json.dumps(d)

    def test_posts_soltos(self):
        def pega(rota, status=200, **q):
            r = self.c.get(rota, query_string={"pasta": self.pasta, **q})
            self.assertEqual(r.status_code, status, r.data[:300])
            return r
        d = pega("/api/ilusoes", tipo="ceu").get_json()
        self.assertNotIn("c008", d["cenas"])
        self.assertTrue(d["combinacoes"] and all(len(c) == 2 for c in d["combinacoes"]))
        self.assertIn("c008", pega("/api/ilusoes", tipo="espelho").get_json()["cenas"])
        pega("/api/ilusoes", 422, tipo="outra")
        ped = {"tipo": "virada", "cenas": ["c001", "c002"], "dur": 60, "passagem": 0.5}
        r = pega("/api/ilusoes/pedido", pedido=json.dumps(ped)).get_json()
        self.assertEqual(r["pedido"]["dur"], r["maximo"])
        self.assertLess(r["maximo"], 21)                                      # 11 s de cada, com um pedaço em comum
        self.assertIn("as duas cenas", pega("/api/ilusoes/pedido", 422, pedido=json.dumps({"tipo": "ceu", "cenas": ["c001"]})).get_json()["erro"])
        a = pega("/api/ilusoes/amostra", pedido=json.dumps({**ped, "dur": 4}), lado=160)
        self.assertEqual(a.mimetype, "image/webp")
        a = pega("/api/ilusoes/amostra", pedido=json.dumps({**ped, "tipo": "ceu"}), lado=160)
        self.assertEqual(a.mimetype, "image/jpeg")


class Soltas(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pasta = Path(tmp.name).resolve()
        self.cs = {c["id"]: c for c in cenas_voo(self.pasta, 5, baixo=("c005",), ceus={"c002": CINZA, "c004": CINZA})}
        projeto.gravar_json(projeto.arq_triagem(self.pasta), {"cenas": list(self.cs.values()), "arquivos": []})

    def test_pares_de_ceus_parecidos(self):
        d = soltas.sugerir(self.pasta, "ceu")
        self.assertEqual({frozenset(d["combinacoes"][0]), frozenset(d["combinacoes"][1])}, {frozenset(("c002", "c004")), frozenset(("c001", "c003"))})
        self.assertIn(True, [a == b for a, b in d["combinacoes"]])             # e um mundo dobrado sobre ele mesmo
        self.assertNotIn(True, [a == b for a, b in soltas.sugerir(self.pasta, "virada")["combinacoes"]])
        self.assertEqual(soltas.sugerir(self.pasta, "planeta")["combinacoes"][0], [d["cenas"][0]])

    def test_pedido(self):
        n = lambda **k: soltas.normalizar(self.pasta, {"tipo": "ceu", "cenas": ["c001", "c002"], **k})
        self.assertEqual(n()["inicios"], [2.5, 2.5])                           # sem dizer, o meio da cena
        self.assertEqual(n(inicios=[0, 99], dur=8)["inicios"], [0.0, 3.0])
        self.assertEqual(n(dur=60)["dur"], 11.0)
        self.assertEqual(n(formato="x")["formato"], "reels")
        self.cs["c002"].update(fim=2.0, duracao=1.0)
        projeto.gravar_json(projeto.arq_triagem(self.pasta), {"cenas": list(self.cs.values())})
        with self.assertRaisesRegex(midia.ErroMidia, "curta demais"):
            n()

    def test_plano_da_virada(self):
        r = soltas.normalizar(self.pasta, {"tipo": "virada", "cenas": ["c001", "c003"], "dur": 6, "passagem": 0.5})
        p = soltas.plano(self.pasta, r)
        self.assertAlmostEqual(p.ilusao["em"], 3.0, 1)
        self.assertAlmostEqual(p.dur_fonte, 3.0 + ilusoes.DEPOIS, 1)
        self.assertAlmostEqual(p.faixas[0]["atraso"] + p.faixas[0]["tela"], p.dur_saida, 2)


@unittest.skipUnless(TEM_FFMPEG, "sem ffmpeg")
class Render(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.pasta = Path(cls.tmp.name).resolve()
        cs = []
        for k, (ceu, chao) in enumerate((("0x5AAAE6", "0x286E28"), ("0x5AAAE6", "0xD2B478")), 1):
            nome = f"DJI_{k:04d}_D.MP4"
            # um quadradinho branco que anda no chão, para ver o tempo passar
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color={ceu}:s=640x360:r=30:d=6",
                            "-vf", f"drawbox=y=180:h=180:color={chao}:t=fill", "-pix_fmt", "yuv420p", "-c:v", "libx264",
                            "-preset", "ultrafast", str(cls.pasta / nome)], check=True)
            c = _cena(f"c{k:03d}", nome, 0.0, 6.0)
            c["metricas"]["gimbal_graus"] = 0.0
            cs.append(c)
            d = cls.pasta / midia.PASTA_SAIDA / "triagem" / "cache" / Path(nome).stem
            d.mkdir(parents=True)
            for t in range(6):
                cv2.imwrite(str(d / f"{t}.jpg"), quadro((230, 170, 90), ((40, 110, 40), (120, 180, 210))[k - 1]))
        projeto.gravar_json(projeto.arq_triagem(cls.pasta), {"cenas": cs, "arquivos": []})
        cls.fmt = montagem.Formato("reels", 180, 320, "reels", 1, 60, 1, 3, True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def render(self, tipo, dur=2.0, **a):
        r = soltas.normalizar(self.pasta, {"tipo": tipo, "cenas": ["c001", "c002"], "dur": dur, "ajustes": a})
        p = soltas.plano(self.pasta, r, igualar=False)
        out, visto = self.pasta / "o.mp4", []
        with mock.patch.object(midia, "decodificador_para", return_value="cpu"):
            pv = montagem._enquadramentos(self.pasta, self.fmt, [p], "fixo")[0]
            montagem.renderizar_plano(self.pasta, p, self.fmt, pv, montagem.cores_dos_planos(self.pasta, [p], None)[0], out, [], ENC, None,
                                      avisa=visto.append)
        self.assertEqual(visto, sorted(visto))
        self.assertGreater(visto[-1], 0.7)
        b = subprocess.run(["ffmpeg", "-v", "error", "-i", str(out), "-pix_fmt", "bgr24", "-f", "rawvideo", "-"], capture_output=True).stdout
        qs = np.frombuffer(b, np.uint8).reshape(-1, 320, 180, 3)
        self.assertEqual(len(qs), p.quadros)
        return qs

    def test_falta_de_memoria_insiste(self):
        real, falhas = ilusoes._Ceu.__call__, [cv2.error("x"), MemoryError()]
        falhas[0].code = cv2.Error.StsNoMem

        def chama(eu, *a):
            if falhas:
                raise falhas.pop()
            return real(eu, *a)
        with mock.patch.object(montagem, "ESPERA_MEMORIA", 0), mock.patch.object(ilusoes._Ceu, "__call__", chama):
            self.render("ceu")
        self.assertEqual(falhas, [])

    def test_mesmo_ceu(self):
        q = self.render("ceu", deitado=False)[-1]
        self.assertTrue(perto(q[-10, 90], VERDE, 20) and perto(q[10, 90], AREIA, 20) and perto(q[160, 90], AZUL, 20), q[::32, 90])

    def test_virada_inteira(self):
        qs = self.render("virada", 4.0)
        self.assertTrue(perto(qs[0][-10, 90], VERDE, 20) and perto(qs[-1][-10, 90], AREIA, 20))
        self.assertTrue(perto(qs[-1][10, 90], AZUL, 20))

    def test_um_take_so(self):
        q = self.render("espelho")[0]
        self.assertTrue(perto(q, q[:, ::-1], 12))
        q = self.render("planeta")[0]
        self.assertTrue(perto(q[160, 90], VERDE, 24) and perto(q[6, 6], AZUL, 24))

    def test_exportar_previa_e_reaproveitar(self):
        finais_ = self.pasta / "finais"
        ped = {"tipo": "ceu", "cenas": ["c001", "c002"], "dur": 2, "formato": "reels"}
        with mock.patch.object(midia, "PASTA_FINAIS", finais_), mock.patch.dict(montagem.FORMATOS, {"reels": self.fmt}), \
                mock.patch.object(midia, "args_entrega", return_value=ENC), mock.patch.object(midia, "decodificador_para", return_value="cpu"), \
                mock.patch("sys.stdout", io.StringIO()) as dito:
            a = soltas.exportar(self.pasta, ped, None, com_marca=False)
            self.assertEqual((a.parent, a.exists()), (finais_ / "ilusoes", True))
            self.assertIn("mesmo-ceu_c001-c002", a.name)
            self.assertIn("@@progresso", dito.getvalue())
            quando = a.stat().st_mtime_ns
            self.assertEqual(soltas.exportar(self.pasta, ped, None, com_marca=False), a)      # igual: não refaz
            self.assertEqual(a.stat().st_mtime_ns, quando)
            b = soltas.exportar(self.pasta, {**ped, "ajustes": {"ceu": 0.5}}, None, com_marca=False)
            self.assertEqual(b.name, a.stem + "_v2.mp4")
            b = b.rename(b.with_name("gostei.mp4"))                                           # mudou o nome: ele acha
            self.assertEqual([Path(f["arquivo"]) for f in soltas.feitas(self.pasta)], [b, a])
            a.unlink()
            self.assertEqual([Path(f["arquivo"]) for f in soltas.feitas(self.pasta)], [b])


if __name__ == "__main__":
    unittest.main()
