"""Takes com a câmera reta para baixo entram girados 90°, inteiros, em vez de recortados (girar.py): o horizontal no
vídeo em pé e o vertical na faixa de 3 takes e no 16:9. E a cena com 3 takes vai para um dos planos mais longos do vídeo."""
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

from dronetools import faixas, girar, midia, montagem, previa, projeto, takes, vertical
from tests.test_etapa3 import _montar, _voo
from tests.test_etapa4 import _Voo
from tests.test_etapa9 import Base
from tests.test_faixas import ENC, TEM_FFMPEG, cenas, deitar
from tests.test_storyboard import _cena, _cenas_voo, _ctx, _doc, _musica


def para_baixo(c, fx=0.0, fy=0.0, g=-90.0):
    """A cena como a triagem a deixa quando a câmera olhou reto para baixo o tempo todo."""
    c["metricas"] = {**c["metricas"], "gimbal_graus": g, "gimbal_max": g, "fluxo_x": fx, "fluxo_y": fy}
    c["manobra"] = "top-down"
    return c


def trios(doc):
    return [p["n"] for p in doc["planos"] if p.get("faixas")]


class Contas(unittest.TestCase):
    def test_so_a_camera_reta_para_baixo(self):
        c = _cena("c1", "a.mp4", 0, 5)
        self.assertFalse(girar.para_baixo(c))                    # sem telemetria
        for gmax, media, sim in ((-90, -90, True), (-82, -88, True), (-71, -71, False), (-30, -88, False)):
            c["metricas"] = {"gimbal_max": gmax, "gimbal_graus": media}
            self.assertEqual(girar.para_baixo(c), sim, (gmax, media))
        c["metricas"] = {"gimbal_graus": -90.0}                   # triagem de antes, sem o máximo: pela média
        self.assertTrue(girar.para_baixo(c))
        c["metricas"] = {"gimbal_graus": -85.0}                   # uma inclinada no meio puxa a média
        self.assertFalse(girar.para_baixo(c))

    def test_lado(self):
        # para a frente (desce na tela) e de lado para a direita: anti-horário; o contrário, horário; parado, anti-horário
        casos = {(0, 10.8): -90, (0, -6): 90, (17.7, 0.3): -90, (-1.7, -0.2): 90, (0.4, 0.5): -90}
        for (fx, fy), g in casos.items():
            self.assertEqual(girar.sentido(para_baixo(_cena("c1", "a.mp4", 0, 5), fx, fy)), g, (fx, fy))

    def test_a_sua_escolha_vale_antes(self):
        c = para_baixo(_cena("c1", "a.mp4", 0, 5), fy=5)
        self.assertEqual([girar.quanto(c, pv) for pv in (None, {"girar": 90}, {"girar": 0}, {"modo": "fixo"})], [-90, 90, 0, -90])
        outra = _cena("c2", "b.mp4", 0, 5)
        self.assertEqual((girar.quanto(outra), girar.quanto(outra, {"girar": -90})), (0, -90))
        outra["_girar"] = 90          # a montagem marca a escolha guardada no enquadramento
        self.assertTrue(girar.vira(outra))

    def test_so_quando_muda_de_orientacao(self):
        c = para_baixo(_cena("c1", "a.mp4", 0, 5))
        self.assertEqual([girar.para(c, None, o) for o in ("vertical", "horizontal", None)], [-90, 0, 0])
        self.assertEqual([girar.destino(montagem.FORMATOS[f]) for f in ("reels", "feed45", "quadrado", "youtube")],
                         ["vertical", "vertical", None, "horizontal"])

    def test_take_lido_girado(self):
        info = midia.InfoVideo(Path("a.mp4"), 3840, 2160, 30.0, 10.0, 0, "hevc", "yuv420p", "")
        for g, rot in ((90, 270), (-90, 90), (0, 0)):
            i = girar.info_girada(info, g)
            self.assertEqual((i.rotacao, i.vertical, i.largura_exib), (rot, bool(g), 2160 if g else 3840))
        ja = midia.InfoVideo(Path("v.mp4"), 2160, 3840, 30.0, 10.0, 90, "hevc", "yuv420p", "")   # gravado com rotação
        self.assertEqual(girar.info_girada(ja, 90).rotacao, 0)

    def test_vertical_para_baixo_cabe_na_faixa(self):
        c = _cena("c1", "a.mp4", 0, 5, orientacao="vertical")
        c["metricas"]["fluxo_y"] = 10.8                   # voo rápido para a frente: numa tira, passaria voando
        self.assertFalse(faixas.cabe(c))
        self.assertTrue(faixas.cabe(para_baixo(c, fy=10.8)))

    def test_recalcular_o_recorte_nao_perde_a_escolha(self):
        self.assertEqual(vertical.com_escolhas({"modo": "centro", "x": 0.5}, {"modo": "fixo", "girar": 0}),
                         {"modo": "centro", "x": 0.5, "girar": 0})
        self.assertNotIn("girar", vertical.com_escolhas({"modo": "centro"}, {"modo": "fixo"}))


class Escolher(unittest.TestCase):
    def setUp(self):
        self.ctx = _ctx("C:/voo", _cenas_voo(12))
        self.doc = _doc(self.ctx, ["c001", "c002", "c003"])

    def test_vertical_para_baixo_entra_na_faixa_como_horizontal(self):
        deitar(self.ctx, self.doc, "c010", "c011", "c012")
        sem = json.loads(json.dumps(self.doc))
        montagem.juntar_takes(self.ctx, sem, 2)
        self.assertFalse({"c010", "c011", "c012"} & set(cenas(sem["planos"][1])))   # vertical comum: só se faltar
        para_baixo(self.ctx.por_id["c010"])
        montagem.juntar_takes(self.ctx, self.doc, 2)
        self.assertEqual(cenas(self.doc["planos"][1])[0], "c010")                    # a melhor das que entram, em cima

    def test_vertical_para_baixo_rapido_fica_no_meio(self):
        deitar(self.ctx, self.doc, "c002", fluxo_y=10.8)
        para_baixo(self.ctx.por_id["c002"], fy=10.8)
        montagem.juntar_takes(self.ctx, self.doc, 2)
        self.assertEqual(cenas(self.doc["planos"][1])[1], "c002")

    def test_sugestoes_dizem_quem_entra_girada(self):
        para_baixo(self.ctx.por_id["c004"])                              # horizontal: girada no vídeo em pé
        r = {c["id"]: c["girar"] for c in montagem.sugestoes(self.ctx, self.doc, 1, limite=50)}
        self.assertEqual((r["c004"], r["c005"]), (-90, 0))
        montagem.juntar_takes(self.ctx, self.doc, 2)
        deitar(self.ctx, None, "c005")
        para_baixo(self.ctx.por_id["c005"])                              # vertical: girada na faixa
        r = {c["id"]: c["girar"] for c in montagem.sugestoes(self.ctx, self.doc, 2, limite=50, faixa=0)}
        self.assertEqual((r["c005"], r["c004"]), (-90, 0))                # o horizontal entra deitado na faixa


class Longa(unittest.TestCase):
    """O "Montar storyboard" põe os 3 takes num dos planos mais longos."""

    def doc(self, batidas, drop=None):
        ctx = _ctx("C:/voo", _cenas_voo(14))
        doc = _doc(ctx, [f"c{k:03d}" for k in range(1, len(batidas) + 1)])
        for p, b in zip(doc["planos"], batidas):
            p["batidas"] = b
        doc = montagem.recalcular(ctx, doc)
        doc["planos"][0]["papel"], doc["planos"][-1]["papel"] = "gancho", "final"
        if drop:
            doc["planos"][drop - 1]["papel"] = "drop"
        return ctx, doc

    def test_o_mais_longo_e_nao_o_drop(self):
        ctx, doc = self.doc([8, 4, 4, 6, 4, 2, 8], drop=2)
        self.assertEqual(montagem.por_trios(ctx, doc, 1), 1)
        self.assertEqual(trios(doc), [4])                   # antes ia para o drop, 1 s mais curto
        for semente in range(12):                           # nas outras versões, o sorteio fica entre os mais longos
            ctx, doc = self.doc([8, 4, 6, 4, 6, 2, 8], drop=2)
            montagem.por_trios(ctx, doc, 1, np.random.default_rng(semente))
            self.assertIn(trios(doc), ([3], [5]))

    def test_dois_longe_um_do_outro(self):
        ctx, doc = self.doc([8, 6, 6, 4, 6, 4, 8])
        self.assertEqual(montagem.por_trios(ctx, doc, 2), 2)
        self.assertEqual(trios(doc), [2, 5])

    def test_no_montar_storyboard(self):
        with tempfile.TemporaryDirectory() as d:
            for versao in (1, 2, 3):
                doc = _montar(d, _voo(d, 20), 30, versao=versao, trios=1)
                meio = [p["dur_saida"] for p in doc["planos"] if p.get("papel") not in ("gancho", "final")]
                p = next(p for p in doc["planos"] if p.get("faixas"))
                self.assertGreaterEqual(p["dur_saida"], montagem.LONGA_JUNTOS * max(meio) - 1e-6, (versao, meio))


@unittest.skipUnless(TEM_FFMPEG, "precisa do ffmpeg")
class Render(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.pasta = Path(cls.tmp.name)
        # deitado: metade esquerda vermelha, direita azul, e uma risca verde na beirada esquerda (para ver se entra inteiro)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=red:s=640x360:r=30:d=4",
                        "-vf", "drawbox=x=320:w=320:color=blue:t=fill,drawbox=x=0:w=24:color=lime:t=fill",
                        "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast", str(cls.pasta / "h.mp4")], check=True)
        # em pé: um terço de cada cor, vermelho em cima, verde no meio, azul embaixo
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=red:s=360x640:r=30:d=4",
                        "-vf", "drawbox=y=213:h=214:color=lime:t=fill,drawbox=y=427:h=213:color=blue:t=fill",
                        "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast", str(cls.pasta / "v.mp4")], check=True)
        cls.fmt = montagem.Formato("t", 360, 640, "reels", 1, 60, 1, 3, False)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        arq = projeto.arq_enquadramento(self.pasta)
        self.addCleanup(lambda: arq.unlink(missing_ok=True))

    def take(self, arq, **e):
        return dict(cena=arq[0], arquivo=arq, orientacao="vertical" if arq == "v.mp4" else "horizontal", nota=7,
                    inicio_fonte=0.5, dur_fonte=2.0, dur_saida=2.0, velocidade="1x", rampa=1.0, gama=1.0, **e)

    def plano(self, arq="h.mp4", **k):
        return montagem.plano_de({**self.take(arq), "n": 1, "quadros": 48, "inicio_saida": 0, "musica_inicio": 0,
                                  "batidas": 4, **k})

    def render(self, p, pv):
        out = self.pasta / "o.mp4"
        with mock.patch.object(midia, "decodificador_para", return_value="cpu"):
            montagem.renderizar_plano(self.pasta, p, self.fmt, pv, None, out, [], ENC, None, (24, 1))
        r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(out), "-pix_fmt", "rgb24", "-f", "rawvideo", "-"], capture_output=True).stdout
        return np.frombuffer(r, np.uint8).reshape(-1, 640, 360, 3).astype(int)[5]

    @staticmethod
    def cor(v):
        return next((n for n, c in (("vermelho", 0), ("verde", 1), ("azul", 2)) if v[c] - np.delete(v, c).max() > 100), None)

    def test_horizontal_girado_inteiro_no_video_em_pe(self):
        q = self.render(self.plano(), {"modo": "girado", "girado": 90})          # horário: a esquerda vai para cima
        self.assertEqual([self.cor(q[a:b, 40:-40].mean((0, 1))) for a, b in ((3, 18), (60, 280), (380, 600))],
                         ["verde", "vermelho", "azul"])
        q = self.render(self.plano(), {"modo": "girado", "girado": -90})         # anti-horário: a esquerda vai para baixo
        self.assertEqual([self.cor(q[a:b, 40:-40].mean((0, 1))) for a, b in ((60, 280), (380, 600), (622, 637))],
                         ["azul", "vermelho", "verde"])
        q = self.render(self.plano(), {"modo": "fixo", "x": 0.5})                # sem girar: o recorte do meio
        self.assertEqual([self.cor(q[100:540, a:b].mean((0, 1))) for a, b in ((10, 150), (210, 350))], ["vermelho", "azul"])

    def test_vertical_girado_inteiro_na_faixa(self):
        p = self.plano("h.mp4", faixas=[self.take("h.mp4"), self.take("h.mp4")], **{k: v for k, v in self.take("v.mp4").items()})
        ys = faixas.alturas(640)
        q = self.render(p, {"faixas": [None, {"modo": "girado", "girado": 90}, None]})
        faixa = q[ys[0] + 20:ys[0] + ys[1] - 20]
        # horário: o alto (vermelho) vai para a direita e o fundo (azul) para a esquerda, os três inteiros
        self.assertEqual([self.cor(faixa[:, a:b].mean((0, 1))) for a, b in ((8, 100), (140, 220), (260, 352))],
                         ["azul", "verde", "vermelho"])

    def test_vertical_girado_inteiro_no_16x9(self):
        fmt = montagem.Formato("t16", 640, 360, "youtube", 1, 60, 1, 3, True)
        out = self.pasta / "o16.mp4"
        with mock.patch.object(midia, "decodificador_para", return_value="cpu"):
            montagem.renderizar_plano(self.pasta, self.plano("v.mp4"), fmt, {"modo": "girado", "girado": 90}, None, out, [],
                                      ENC, None, (24, 1))
        r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(out), "-pix_fmt", "rgb24", "-f", "rawvideo", "-"], capture_output=True).stdout
        q = np.frombuffer(r, np.uint8).reshape(-1, 360, 640, 3).astype(int)[5]
        # horário: o alto (vermelho) vai para a direita e o fundo (azul) para a esquerda, os três terços inteiros
        self.assertEqual([self.cor(q[20:-20, a:b].mean((0, 1))) for a, b in ((8, 200), (230, 410), (440, 632))],
                         ["azul", "verde", "vermelho"])

    def test_assinatura(self):
        def sig(pv):
            return montagem.assinatura(self.pasta, self.plano(), self.fmt, pv, None, ENC, None, None, (24, 1))
        self.assertEqual(len({sig(None), sig({"modo": "girado", "girado": 90}), sig({"modo": "girado", "girado": -90})}), 3)

    def cenas_do_voo(self, **h):
        cs = [_cena("h", "h.mp4", 0.0, 4.0, **h), _cena("v", "v.mp4", 0.0, 4.0, orientacao="vertical")]
        projeto.salvar_triagem(self.pasta, {"versao": 1, "cenas": cs, "arquivos": []})
        return cs

    def enquadramentos(self, formato="reels", ids=("h",)):
        ctx = _ctx(self.pasta, projeto.ler_triagem(self.pasta)["cenas"])
        planos = [montagem.plano_de(p) for p in _doc(ctx, list(ids))["planos"]]
        return montagem._enquadramentos(self.pasta, montagem.FORMATOS[formato], planos, "fixo")

    def test_quem_gira_no_render_e_na_previa(self):
        cs = self.cenas_do_voo()
        para_baixo(cs[0], fy=3)
        projeto.salvar_triagem(self.pasta, {"versao": 1, "cenas": cs, "arquivos": []})
        self.assertEqual(self.enquadramentos()[0], {"modo": "girado", "girado": -90})
        self.assertNotIn("girado", self.enquadramentos("quadrado")[0])              # no quadrado girar não ganha nada
        ctx = _ctx(self.pasta, cs)
        doc = _doc(ctx, ["h"])
        with mock.patch.object(previa.proxy, "pronto", return_value=None):
            p = previa.montar(self.pasta, doc, None)["pecas"][0]
        self.assertEqual((p["recorte"], p["largura"] < p["altura"]), ({"tipo": "cobrir", "girar": -90}, True))
        # a sua escolha no enquadramento: não girar este, girar o outro lado
        arq = projeto.arq_enquadramento(self.pasta)
        arq.parent.mkdir(parents=True, exist_ok=True)
        vertical.salvar_planos(arq, {"h": {"arquivo": "h.mp4", "inicio": 0.0, "fim": 4.0, "orientacao": "horizontal", "girar": 0}})
        pv = self.enquadramentos()[0]
        self.assertEqual((pv["modo"], "girado" in pv), ("fixo", False))             # o recorte automático
        vertical.salvar_planos(arq, {"h": {"arquivo": "h.mp4", "inicio": 0.0, "fim": 4.0, "orientacao": "horizontal", "girar": 90}})
        self.assertEqual(self.enquadramentos()[0]["girado"], 90)

    def test_no_16x9_so_o_vertical_para_baixo_gira(self):
        cs = self.cenas_do_voo()
        projeto.salvar_triagem(self.pasta, {"versao": 1, "cenas": cs, "arquivos": []})
        ctx = _ctx(self.pasta, cs)
        doc = _doc(ctx, ["h", "v"])
        doc["formato"], doc["planos"][1]["orientacao"] = "youtube", "vertical"
        planos = [montagem.plano_de(p) for p in doc["planos"]]
        youtube = montagem.FORMATOS["youtube"]
        self.assertEqual(montagem._enquadramentos(self.pasta, youtube, planos, "fixo"), [None, None])   # vertical comum
        para_baixo(cs[0])
        para_baixo(cs[1], fy=3)
        projeto.salvar_triagem(self.pasta, {"versao": 1, "cenas": cs, "arquivos": []})
        self.assertEqual(montagem._enquadramentos(self.pasta, youtube, planos, "fixo"),
                         [None, {"modo": "girado", "girado": -90}])     # o horizontal já está deitado
        with mock.patch.object(previa.proxy, "pronto", return_value=None):
            p = previa.montar(self.pasta, doc, None)["pecas"][1]
        self.assertEqual((p["recorte"], p["largura"] > p["altura"]), ({"tipo": "cobrir", "girar": -90}, True))

    def test_vertical_na_faixa_gira_e_o_horizontal_nao(self):
        cs = self.cenas_do_voo()
        para_baixo(cs[0])
        para_baixo(cs[1])
        cs.append(_cena("a", "h.mp4", 0.0, 4.0))
        projeto.salvar_triagem(self.pasta, {"versao": 1, "cenas": cs, "arquivos": []})
        ctx = _ctx(self.pasta, cs)
        doc = _doc(ctx, ["h"])
        doc["planos"][0]["faixas"] = [faixas.nova(doc["planos"][0]["dur_saida"]) for _ in range(2)]
        for q, c in zip(doc["planos"][0]["faixas"], ("v", "a")):
            montagem._por_cena(ctx, doc, q, ctx.por_id[c])
        p = montagem.plano_de(doc["planos"][0])
        self.assertEqual(montagem._enquadramentos(self.pasta, montagem.FORMATOS["reels"], [p], "fixo")[0],
                         {"faixas": [{"modo": "girado", "girado": -90}, None, None]})


@unittest.skipUnless(TEM_FFMPEG, "precisa do ffmpeg")
class TakesSoltos(Base):
    def test_em_9x16_o_take_para_baixo_sai_girado_inteiro(self):
        voo = self.raiz / "Saquarema"
        voo.mkdir()
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=red:s=640x360:r=30:d=4",
                        "-vf", "drawbox=x=320:w=320:color=blue:t=fill", "-pix_fmt", "yuv420p", "-c:v", "libx264",
                        "-preset", "ultrafast", str(voo / "h.mp4")], check=True)
        self.cenas(voo, [para_baixo(_cena("c001", "h.mp4", 0.5, 2.5))])
        self.voo = voo
        d = self.exportar("1080", "vertical")
        saida = next(Path(d).glob("*.mp4"))
        r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(saida), "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo",
                            "-"], capture_output=True).stdout
        q = np.frombuffer(r, np.uint8).reshape(1920, 1080, 3).astype(int)
        # parado: anti-horário, a metade esquerda (vermelha) embaixo; inteira, sem recorte (a azul também aparece)
        self.assertGreater(q[200:800].mean((0, 1))[2], 200)
        self.assertGreater(q[1100:1700].mean((0, 1))[0], 200)


    def test_em_16x9_o_vertical_para_baixo_sai_deitado_inteiro(self):
        voo = self.raiz / "Paraty"
        voo.mkdir()
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=red:s=360x640:r=30:d=4",
                        "-vf", "drawbox=y=320:h=320:color=blue:t=fill", "-pix_fmt", "yuv420p", "-c:v", "libx264",
                        "-preset", "ultrafast", str(voo / "v.mp4")], check=True)
        self.cenas(voo, [para_baixo(_cena("c001", "v.mp4", 0.5, 2.5, orientacao="vertical")),
                         _cena("c002", "v.mp4", 2.5, 3.5, orientacao="vertical")])
        self.voo = voo
        d = self.exportar("1080", "horizontal")
        saidas = list(Path(d).glob("*.mp4"))
        self.assertEqual([s.stem[-3:] for s in saidas], ["001"])                # a vertical comum não entra no 16:9
        r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(saidas[0]), "-frames:v", "1", "-pix_fmt", "rgb24", "-f",
                            "rawvideo", "-"], capture_output=True).stdout
        q = np.frombuffer(r, np.uint8).reshape(1080, 1920, 3).astype(int)
        # parado: anti-horário, o alto (vermelho) à esquerda e o fundo (azul) à direita, inteiros
        self.assertGreater(q[:, 200:800].mean((0, 1))[0], 200)
        self.assertGreater(q[:, 1100:1700].mean((0, 1))[2], 200)
        # na qualidade original, que só copia, ela não entra: girar pede recodificar
        with self.assertRaises(midia.ErroMidia):
            takes.escolher_cenas(voo, projeto.carregar_triagem(voo), "horizontal", gira=False)


class Dezesseis(unittest.TestCase):
    """No 16:9, onde nenhum vertical entrava, o vertical com a câmera para baixo entra girado."""

    def test_quem_entra(self):
        h, v = _cena("c1", "a.mp4", 0, 5), _cena("c2", "b.mp4", 0, 5, orientacao="vertical")
        youtube, reels = montagem.FORMATOS["youtube"], montagem.FORMATOS["reels"]
        self.assertEqual([montagem.serve(youtube, c) for c in (h, v)], [True, False])
        para_baixo(v)
        self.assertTrue(montagem.serve(youtube, v))
        v["_girar"] = 0                                     # você disse para não girar: fica de fora
        self.assertFalse(montagem.serve(youtube, v))
        self.assertTrue(montagem.serve(reels, v))
        outra = _cena("c3", "b.mp4", 0, 5, orientacao="vertical", _girar=90)    # girar à mão uma comum
        self.assertTrue(montagem.serve(youtube, outra))

    def test_trocar_e_sugestoes(self):
        cs = _cenas_voo(8)
        for i in ("c004", "c005"):
            cs[int(i[1:]) - 1]["orientacao"] = "vertical"
        para_baixo(cs[3])
        tri = {"cenas": cs, "arquivos": [{"arquivo": c["arquivo"], "duracao": 60.0} for c in cs]}
        ctx = montagem.Contexto(Path("C:/voo"), montagem.FORMATOS["youtube"], tri, [c for c in cs if montagem.serve(
            montagem.FORMATOS["youtube"], c)], _musica())
        doc = _doc(ctx, ["c001", "c002"])
        r = {c["id"]: c["girar"] for c in montagem.sugestoes(ctx, doc, 1, limite=50)}
        self.assertEqual((r.get("c004"), "c005" in r, r.get("c003")), (-90, False, 0))
        with self.assertRaises(midia.ErroMidia):
            montagem.trocar(ctx, doc, 1, "c005")
        montagem.trocar(ctx, doc, 1, "c004")
        self.assertEqual((doc["planos"][0]["cena"], doc["planos"][0]["orientacao"]), ("c004", "vertical"))

    def test_montar_storyboard(self):
        with tempfile.TemporaryDirectory() as d:
            pasta = Path(d)
            cs = _voo(d, 6)
            for c in cs[3:]:
                c["orientacao"] = "vertical"
            para_baixo(cs[3])
            para_baixo(cs[4], fy=-4)

            def montar():
                projeto.gravar_json(projeto.arq_triagem(pasta), {"cenas": cs, "arquivos": [
                    {"arquivo": a, "duracao": 60.0} for a in sorted({c["arquivo"] for c in cs})]})
                (pasta / "x.mp3").touch()
                with mock.patch.object(montagem.ritmo, "analisar", return_value=_musica()):
                    return montagem.montar_plano(pasta, "youtube", pasta / "x.mp3", 24, 8.0, normalizar=False)
            usadas = {p["cena"] for p in montar()["planos"]}
            self.assertNotIn("c006", usadas)                                   # vertical comum
            self.assertTrue({"c004", "c005"} <= usadas, usadas)                # as que giram completam o vídeo
            planos = [montagem.plano_de(p) for p in montar()["planos"]]
            giros = {p.cena: (pv or {}).get("girado") for p, pv in
                     zip(planos, montagem._enquadramentos(pasta, montagem.FORMATOS["youtube"], planos, "fixo"))}
            self.assertEqual((giros["c004"], giros["c005"], giros["c001"]), (-90, 90, None))
            # "não girar" no Enquadrar: a c004 sai dos vídeos 16:9
            arq = projeto.arq_enquadramento(pasta)
            arq.parent.mkdir(parents=True, exist_ok=True)
            vertical.salvar_planos(arq, {"c004": {k: cs[3][k] for k in ("arquivo", "inicio", "fim", "orientacao")} | {"girar": 0}})
            self.assertNotIn("c004", {p["cena"] for p in montar()["planos"]})


class Rotas(_Voo):
    def setUp(self):
        super().setUp()
        info = mock.Mock(largura_exib=3840, altura_exib=2160, vertical=False)
        plano = lambda c, *a: {k: c[k] for k in ("arquivo", "inicio", "fim", "orientacao")} | {"modo": "centro", "x": 0.5, "manual": False}  # noqa: E731
        for p in (mock.patch.object(midia, "probe", return_value=info), mock.patch.object(vertical, "planejar", side_effect=plano)):
            p.start()
            self.addCleanup(p.stop)

    def guardado(self):
        return vertical.carregar_planos(projeto.arq_enquadramento(self.pasta)).get("c003")

    def test_escolher_girar_pela_tela(self):
        r = self.post("/api/enquadramento/girar", id="c003", girar=90)
        self.assertEqual(r["girar"], {"agora": 90, "escolha": 90, "auto": 0})
        self.assertEqual((self.guardado()["girar"], "modo" in self.guardado()), (90, False))
        lista = self.c.get("/api/enquadramento", query_string={"pasta": str(self.pasta)}).get_json()
        self.assertEqual(({c["id"]: c["girar"] for c in lista["cenas"]}["c003"], lista["tem_plano"]), (90, False))
        v = self.c.get("/api/plano", query_string={"pasta": str(self.pasta), "formato": "reels"}).get_json()["visual"]
        self.assertEqual([(x["girar"], x["x"]) for x in v][2], (90, None))     # a miniatura do storyboard vem girada
        # marcar o recorte e voltar ao automático não esquecem que ela gira
        self.post("/api/enquadramento/cena", id="c003", x=0.3)
        self.assertEqual((self.guardado()["girar"], self.guardado()["x"], self.guardado()["manual"]), (90, 0.3, True))
        self.post("/api/enquadramento/cena", id="c003", automatico=True)
        self.assertEqual(self.guardado()["girar"], 90)
        r = self.post("/api/enquadramento/girar", id="c003", girar=None)
        self.assertEqual((r["girar"]["escolha"], self.guardado()), (None, None))
        self.post("/api/enquadramento/girar", 400, id="c003", girar=45)

    def test_a_camera_para_baixo_ja_vem_girada(self):
        tri = projeto.ler_triagem(self.pasta)
        para_baixo(next(c for c in tri["cenas"] if c["id"] == "c002"), fy=6)
        projeto.gravar_json(projeto.arq_triagem(self.pasta), tri)
        r = self.c.get("/api/enquadramento/cena", query_string={"pasta": str(self.pasta), "id": "c002"}).get_json()
        self.assertEqual(r["girar"], {"agora": -90, "escolha": None, "auto": -90})
        r = self.post("/api/enquadramento/girar", id="c002", girar=0)           # não girar: volta a ser recortada
        self.assertEqual(r["girar"]["agora"], 0)
        v = self.c.get("/api/plano", query_string={"pasta": str(self.pasta), "formato": "reels"}).get_json()["visual"]
        self.assertEqual(v[1]["girar"], 0)

    def test_no_16x9_o_vertical_para_baixo_vem_girado(self):
        tri = projeto.ler_triagem(self.pasta)
        c = next(c for c in tri["cenas"] if c["id"] == "c002")
        c["orientacao"] = "vertical"
        para_baixo(c, fy=6)
        projeto.gravar_json(projeto.arq_triagem(self.pasta), tri)
        doc = self.doc()
        doc["formato"], doc["planos"][1]["orientacao"] = "youtube", "vertical"
        projeto.salvar_rascunho(self.pasta, "youtube", doc)
        v = self.c.get("/api/plano", query_string={"pasta": str(self.pasta), "formato": "youtube"}).get_json()["visual"]
        self.assertEqual([(x["girar"], x["fora"]) for x in v], [(0, False), (-90, False), (0, False), (0, False)])
        self.post("/api/enquadramento/girar", id="c002", girar=0)       # não girar: no 16:9 o card pede para trocar
        v = self.c.get("/api/plano", query_string={"pasta": str(self.pasta), "formato": "youtube"}).get_json()["visual"]
        self.assertEqual([(x["girar"], x["fora"]) for x in v][1], (0, True))

    def test_miniatura_girada(self):
        arq = self.pasta / midia.PASTA_SAIDA / "m.jpg"
        arq.parent.mkdir(parents=True, exist_ok=True)
        im = Image.new("RGB", (64, 36), "red")
        im.paste((0, 0, 255), (0, 0, 8, 36))                                    # risca azul à esquerda
        im.save(arq)
        def pedir(**g):
            r = self.c.get("/arquivo", query_string={"pasta": str(self.pasta), "rel": f"{midia.PASTA_SAIDA}/m.jpg", **g})
            dados = r.data
            r.close()
            return Image.open(io.BytesIO(dados)).convert("RGB")
        for g, onde in (("90", (18, 3)), ("-90", (18, 60))):     # horário: a esquerda vai para cima
            img = pedir(girar=g)
            self.assertEqual(img.size, (36, 64))
            self.assertGreater(img.getpixel(onde)[2], 180, g)
        self.assertEqual(pedir().size, (64, 36))


if __name__ == "__main__":
    unittest.main()
