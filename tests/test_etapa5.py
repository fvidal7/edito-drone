"""Etapa 5: zoom lento nos planos parados, recorte que segue o assunto ou marcado à mão e horizonte nivelado."""
import json
import math
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

import app as interface
from dronetools import assunto, estilo, horizonte, midia, montagem, movimento, previa, projeto, vertical
from tests.test_storyboard import _cenas_voo, _ctx, _doc

TEM_FFMPEG = shutil.which("ffmpeg") is not None
ENC = ("libx264", ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "8"], "yuv420p")


def _c(vel=1.0, zoom=0.0):
    return {"metricas": {"velocidade_pct_s": vel, "zoom": zoom}}


class Zoom(unittest.TestCase):
    def test_so_nas_cenas_quase_paradas(self):
        self.assertEqual(movimento.zoom(_c(1.0), 4), [1.0, 1.06])
        self.assertIsNone(movimento.zoom(_c(6.0), 4))
        self.assertIsNone(movimento.zoom(_c(1.0), 4, rampa=2.0))
        self.assertIsNone(movimento.zoom(_c(1.0), 4, ligado=False))
        self.assertIsNone(movimento.zoom({}, 4))    # sem medida não dá para saber

    def test_mesma_velocidade_e_no_maximo_6_por_cento(self):
        self.assertEqual(movimento.zoom(_c(), 2), [1.0, 1.03])
        self.assertEqual(movimento.zoom(_c(), 8), [1.0, 1.06])

    def test_acompanha_o_recuo_da_cena(self):
        self.assertEqual(movimento.zoom(_c(1.6, -2.8), 4), [1.06, 1.0])

    def test_escolha_sua_vale_mais(self):
        self.assertEqual(movimento.zoom(_c(9, -5), 4, 2.0, "aproximar", False), [1.0, 1.06])
        self.assertIsNone(movimento.zoom(_c(), 4, modo="nao"))


class ZoomNoStoryboard(unittest.TestCase):
    def setUp(self):
        self.ctx = _ctx("C:/voo", _cenas_voo())
        for c in self.ctx.triagem["cenas"]:
            c["metricas"].update(velocidade_pct_s=1.0, zoom=0.0)
        self.doc = _doc(self.ctx, ["c001", "c002", "c003"])
        self.doc.setdefault("opcoes", {})["zoom_lento"] = True
        montagem.recalcular(self.ctx, self.doc)

    def zooms(self):
        return [p.get("zoom") for p in self.doc["planos"]]

    def test_storyboard_antigo_continua_sem(self):
        del self.doc["opcoes"]["zoom_lento"]
        montagem.recalcular(self.ctx, self.doc)
        self.assertEqual(self.zooms(), [None] * 3)
        montagem.mudar_zoom(self.ctx, self.doc, 2, "afastar")    # mas dá para pôr num plano
        self.assertEqual([bool(z) for z in self.zooms()], [False, True, False])

    def test_duracao_muda_o_zoom(self):
        antes = self.zooms()[0][1]
        montagem.mudar_batidas(self.ctx, self.doc, 1, 6)
        self.assertGreater(self.zooms()[0][1], antes)

    def test_escolha_resiste_as_edicoes_e_sai_com_a_cena(self):
        montagem.mudar_zoom(self.ctx, self.doc, 2, "nao")
        montagem.mudar_batidas(self.ctx, self.doc, 2, 5)
        self.assertIsNone(self.zooms()[1])
        montagem.trocar(self.ctx, self.doc, 2, "c005")
        self.assertTrue(self.zooms()[1])
        montagem.mudar_zoom(self.ctx, self.doc, 2, "nao")
        montagem.mudar_zoom(self.ctx, self.doc, 2, "auto")
        self.assertTrue(self.zooms()[1])

    def test_modo_invalido(self):
        with self.assertRaises(midia.ErroMidia):
            montagem.mudar_zoom(self.ctx, self.doc, 2, "girar")

    def test_dividir_continua_o_zoom_sem_salto(self):
        z = self.zooms()[1]
        montagem.dividir(self.ctx, self.doc, 2)
        a, b = self.zooms()[1:3]
        self.assertEqual((a[0], a[1], b[1]), (z[0], b[0], z[1]))
        self.assertAlmostEqual(a[1], (z[0] + z[1]) / 2, 2)
        montagem.deslizar(self.ctx, self.doc, 1, 3)              # outra edição não refaz os dois pedaços
        self.assertEqual(self.zooms()[1:3], [a, b])
        montagem.mudar_zoom(self.ctx, self.doc, 3, "auto")
        self.assertEqual(self.zooms()[2][0], 1.0)

    def test_inserir_devolve_o_zoom_ao_plano_que_ficou(self):
        montagem.mudar_zoom(self.ctx, self.doc, 2, "afastar")
        montagem.inserir(self.ctx, self.doc, 2, "c005")
        a, b = self.doc["planos"][1:3]
        self.assertEqual((a["zoom_modo"], a["zoom"][1]), ("afastar", 1.0))
        self.assertEqual((b["cena"], b.get("zoom_modo"), b["zoom"][0]), ("c005", None, 1.0))

    def test_estilo_liga_e_desliga(self):
        self.assertTrue(estilo.de_dict("x", {})[0]["zoom_lento"])
        self.assertEqual(estilo.de_dict("x", {"zoom_lento": False})[1], [])
        self.assertTrue(estilo.de_dict("x", {"zoom_lento": 1})[1])


    def test_nivelar(self):
        montagem.nivelar(self.doc, 2, 0.8)
        montagem.mudar_batidas(self.ctx, self.doc, 2, 6)
        self.assertEqual(montagem.plano_de(self.doc["planos"][1]).giro, 0.8)
        montagem.dividir(self.ctx, self.doc, 2)
        self.assertEqual([p.get("giro") for p in self.doc["planos"]], [None, 0.8, 0.8, None])
        montagem.trocar(self.ctx, self.doc, 3, "c005")     # outra cena, outro horizonte
        montagem.nivelar(self.doc, 2, 0)
        self.assertEqual([p.get("giro") for p in self.doc["planos"]], [None] * 4)
        for ruim in (9, float("nan")):
            with self.assertRaises(midia.ErroMidia):
                montagem.nivelar(self.doc, 2, ruim)


    def test_janela_girada_cabe_no_quadro(self):
        for w, h in ((1080, 1920), (1080, 1350), (1080, 1080), (1920, 1080)):
            for g in (-5, 0.3, 2, 5):
                z = movimento.com_giro([1.0, 1.06], g, w, h)
                a = math.radians(abs(g))
                lados = ((w * math.cos(a) + h * math.sin(a)) / z[0] / w, (h * math.cos(a) + w * math.sin(a)) / z[0] / h)
                self.assertAlmostEqual(max(lados), 1.0, 6)      # encosta na borda e não passa
                self.assertAlmostEqual(z[1] / z[0], 1.06, 6)


class Horizonte(unittest.TestCase):
    def quadro(self, graus, margem=0.0):
        """Céu claro e água escura com ondas; `margem`: a metade direita desce como uma praia em perspectiva."""
        x, y = np.meshgrid(np.arange(640), np.arange(360))
        linha = 170 + (x - 320) * math.tan(math.radians(graus)) + np.maximum(0, x - 320) * margem
        agua = 1 / (1 + np.exp(-(y - linha) / 0.8))
        ondas = np.random.default_rng(5).normal(0, 4, (360, 640))
        return np.clip(190 - 100 * agua + ondas, 0, 255).astype(np.uint8)

    def test_mede_a_linha(self):
        for g in (-0.8, 0.0, 0.5, 1.1):
            self.assertAlmostEqual(horizonte.reta(self.quadro(g))[0], g, delta=0.06)

    def test_linha_que_nao_atravessa_o_quadro_nao_vale(self):
        self.assertIsNone(horizonte.reta(self.quadro(0.5, margem=0.4)))

    def test_so_responde_com_os_quadros_de_acordo(self):
        def medir(graus):
            qs = np.array([self.quadro(g) for g in graus])
            with mock.patch.object(assunto, "quadros", return_value=(np.arange(5), qs)):
                return horizonte.medir(Path("."), "a.mp4", 0, 1)
        self.assertAlmostEqual(medir([0.7, 0.8, 0.8, 0.9, 3.0]), 0.8, delta=0.11)
        for torto in ([0.2, 0.6, 1.0, 1.4, 0.0], [2.5] * 5):
            with self.assertRaises(midia.ErroMidia):
                medir(torto)


class Tempo(unittest.TestCase):
    def test_instante_e_o_inverso_do_speed_ramp(self):
        pico, L = 2.0, 6.0
        H, a = L / 2, pico - 1
        u = np.linspace(0, L, 50)     # montagem._expr_rampa: quando cada instante do take aparece
        tela = np.where(u < H, H / a * np.log(1 + a * u / H),
                        H / a * math.log(pico) + H / a * np.log(pico / (pico - a * (u - H) / H)))
        np.testing.assert_allclose(movimento.instante(5.0, L, pico, 1.0, tela), 5.0 + u, atol=1e-6)

    def test_camera_lenta(self):
        np.testing.assert_allclose(movimento.instante(1.0, 2.0, 1.0, 0.5, np.array([0, 1, 4])), [1, 1.5, 3])


class Caminho(unittest.TestCase):
    def setUp(self):
        self.ts = np.arange(0, 12, 1 / assunto.FPS)
        self.largura = 0.316

    def solto(self, xs, pts):
        c = np.interp(self.ts, *zip(*pts))
        borda = (c <= self.largura / 2 + 1e-4) | (c >= 1 - self.largura / 2 - 1e-4)
        return np.abs(xs - c)[~borda & ~np.isnan(xs)].max() / (self.largura / 2)

    def test_assunto_nunca_sai_do_recorte(self):
        casos = {"parado": 0.5 + 0 * self.ts, "atravessa": 0.2 + 0.05 * self.ts,
                 "arranca": np.where(self.ts < 5, 0.3, np.minimum(0.3 + 0.25 * (self.ts - 5), 0.8)),
                 "vai e volta": 0.5 + 0.25 * np.sin(self.ts)}
        for nome, xs in casos.items():
            with self.subTest(nome):
                self.assertLess(self.solto(xs, assunto.caminho(self.ts, xs, self.largura)), 0.85)

    def test_espaco_para_o_lado_em_que_ele_anda(self):
        xs = 0.3 + 0.04 * self.ts
        c = np.interp(6.0, *zip(*assunto.caminho(self.ts, xs, self.largura)))
        self.assertGreater(c, 0.54 + 0.01)

    def test_sumiu_segura_o_ultimo_lugar(self):
        xs = np.where(self.ts < 6, 0.6, np.nan)
        pts = assunto.caminho(self.ts, xs, self.largura)
        self.assertAlmostEqual(np.interp(11, *zip(*pts)), 0.6, 2)

    def test_assunto_fora_da_cena_inteira(self):
        with self.assertRaises(midia.ErroMidia):
            assunto.caminho(self.ts, self.ts * np.nan, self.largura)

    def test_marcas_a_mao(self):
        pts = assunto.das_marcas([[8, 0.7], [2, 0.3], [5, 0.3]], self.largura)
        for t, x in ((2, 0.3), (5, 0.3), (8, 0.7)):
            self.assertAlmostEqual(np.interp(t, *zip(*pts)), x, 2)
        xs = [x for _, x in pts]
        self.assertTrue(0.299 <= min(xs) and max(xs) <= 0.701)     # não passa do ponto
        self.assertEqual(assunto.das_marcas([[3, 0.01]], self.largura), [[3.0, 0.158]])

    def test_perdido(self):
        pos = np.full((60, 2), 0.5)
        nota = np.ones(60)
        self.assertIsNone(assunto.perdido(self.ts[:60], pos, nota))
        nota[20:24] = 0      # uma onda passou na frente
        self.assertIsNone(assunto.perdido(self.ts[:60], pos, nota))
        nota[40:] = 0
        self.assertEqual(assunto.perdido(self.ts[:60], pos, nota), 4.0)


class EspacoNoAutomatico(unittest.TestCase):
    def test_recorte_fixo_abre_para_onde_a_camera_vai(self):
        info = midia.InfoVideo(Path("a.mp4"), 3840, 2160, 30.0, 10.0, 0, "h264", "yuv420p", "bt709")
        img = np.full((270, 480, 3), 90, np.uint8)
        cv2.circle(img, (240, 150), 22, (0, 80, 255), -1)
        cena = {"id": "c", "arquivo": "a.mp4", "inicio": 0, "fim": 4, "orientacao": "horizontal"}
        with mock.patch.object(vertical, "_quadros_da_cena", return_value=[(0.0, img)]):
            x = {f: vertical.planejar({**cena, "metricas": {"fluxo_x": f}}, info, Path("."), "fixo")["x"] for f in (0, 5, -5)}
        self.assertLess(x[5], x[0] - 0.02)       # a imagem corre para a direita: a câmera vai para a esquerda
        self.assertGreater(x[-5], x[0] + 0.02)
        self.assertLess(abs(x[5] - x[0]), 0.16 * 0.316)


def _fundo(w, h, semente=3):
    rng = np.random.default_rng(semente)
    g = cv2.resize(rng.integers(40, 200, (h // 8, w // 8), np.uint8), (w, h), interpolation=cv2.INTER_CUBIC)
    return cv2.GaussianBlur(g, (0, 0), 1.2)


class Seguir(unittest.TestCase):
    def quadros(self, n=50, some=()):
        """Uma lancha que anda sobre um fundo que corre para o outro lado."""
        W, H = 640, 360
        grande, barco = _fundo(1000, H), _fundo(44, 36, 9)
        barco = cv2.normalize(barco, None, 0, 255, cv2.NORM_MINMAX)
        qs, xs = [], []
        for k in range(n):
            q = grande[:, 2 * k:2 * k + W].copy()
            x = 150 + 5 * k
            if k not in some:
                q[180:216, x - 22:x + 22] = barco
            qs.append(q)
            xs.append(x / W)
        return np.array(qs), np.array(xs)

    def test_segue_para_a_frente_e_para_tras(self):
        qs, xs = self.quadros()
        pos, nota = assunto.seguir(qs, 25, xs[25], 198 / 360)
        self.assertLess(np.abs(pos[:, 0] - xs).max() * 640, 3)
        self.assertLess(np.abs(pos[:, 1] * 360 - 198).max(), 3)
        self.assertGreater(nota.min(), 0.6)

    def test_para_quando_sai_do_quadro(self):
        qs, _ = self.quadros()
        fundo = np.array([_fundo(1400, 360)[:, 14 * k:14 * k + 640] for k in range(50)])
        pos, _ = assunto.seguir(fundo, 10, 0.5, 0.5)     # some pela esquerda perto do quadro 33
        self.assertTrue(np.isnan(pos[40:]).all())
        self.assertFalse(np.isnan(pos[:28]).any())


@unittest.skipUnless(TEM_FFMPEG, "precisa do ffmpeg")
class Render(unittest.TestCase):
    """Um take parado (uma foto): o que se mexe na saída é só o movimento daqui."""
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.pasta = Path(cls.tmp.name)
        for nome, w, h in (("h.mp4", 1920, 1080), ("v.mp4", 1080, 1920)):
            cv2.imwrite(str(cls.pasta / "f.png"), _fundo(w, h))
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-loop", "1", "-framerate", "30", "-i", str(cls.pasta / "f.png"),
                            "-t", "4", "-vf", "format=yuv420p", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "8",
                            str(cls.pasta / nome)], check=True)
        cls.fmt = montagem.Formato("t", 360, 640, "reels", 1, 60, 1, 3, False)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def plano(self, arq, ori, **k):
        return montagem.Plano(1, "c", arq, ori, 5, 0.5, k.pop("dur_fonte", 2.0), 2.0, 48, 0, 0, "1x", **k)

    def render(self, p, pv=None, fmt=None):
        fmt = fmt or self.fmt
        out = self.pasta / "o.mp4"
        with mock.patch.object(midia, "decodificador_para", return_value="cpu"):
            montagem.renderizar_plano(self.pasta, p, fmt, pv, None, out, [], ENC, None, (24000, 1001))
        r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(out), "-vf", "format=gray", "-f", "rawvideo", "-"],
                           capture_output=True).stdout
        return np.frombuffer(r, np.uint8).reshape(-1, fmt.altura, fmt.largura)

    @staticmethod
    def como(a, b):
        """(escala, deslocamento do centro em px) que leva o quadro a no b."""
        h, w = a.shape
        pts = cv2.goodFeaturesToTrack(a, 300, 0.01, 8)
        q, st, _ = cv2.calcOpticalFlowPyrLK(a, b, pts, None, winSize=(31, 31), maxLevel=4)
        M, _ = cv2.estimateAffinePartial2D(pts[st.ravel() == 1], q[st.ravel() == 1])
        c = np.array([w / 2, h / 2])
        return float(np.hypot(M[0, 0], M[1, 0])), M[:, :2] @ c + M[:, 2] - c

    def test_zoom_no_centro_com_os_quadros_certos(self):
        for arq, ori, pv in (("v.mp4", "vertical", {"modo": "nativo"}), ("h.mp4", "horizontal", {"x": 0.4})):
            with self.subTest(arq):
                qs = self.render(self.plano(arq, ori, zoom=[1.0, 1.06]), pv)
                self.assertEqual(len(qs), 48)
                e, d = self.como(qs[0], qs[-1])
                self.assertAlmostEqual(e, 1.06, 2)
                self.assertLess(np.abs(d).max(), 0.7)
                self.assertAlmostEqual(self.como(qs[0], qs[24])[0], 1.0306, 2)    # no meio do caminho

    def test_primeiro_quadro_igual_ao_sem_zoom(self):
        a = self.render(self.plano("v.mp4", "vertical", zoom=[1.0, 1.06]), {"modo": "nativo"})[0]
        b = self.render(self.plano("v.mp4", "vertical"), {"modo": "nativo"})[0]
        self.assertLess(np.abs(a.astype(int) - b).mean(), 2.0)

    def test_nivelar_gira(self):
        """O take torto 2° sai reto, parado ou com o recorte andando, e só amplia o necessário."""
        casos = {"vertical": ("v.mp4", {"modo": "nativo"}, None), "com zoom": ("v.mp4", {"modo": "nativo"}, [1.0, 1.04]),
                 "recorte parado": ("h.mp4", {"x": 0.4}, None), "recorte na borda": ("h.mp4", {"pontos": [[0.5, 0.1], [2.5, 0.2]]}, None)}
        for nome, (arq, pv, z) in casos.items():
            with self.subTest(nome):
                ori = "vertical" if arq == "v.mp4" else "horizontal"
                a = self.render(self.plano(arq, ori, zoom=z), pv)[0]
                q = self.render(self.plano(arq, ori, zoom=z, giro=2.0), pv)
                self.assertEqual(len(q), 48)
                pts = cv2.goodFeaturesToTrack(a, 300, 0.01, 8)
                r, st, _ = cv2.calcOpticalFlowPyrLK(a, q[0], pts, None, winSize=(41, 41), maxLevel=4)
                M, _ = cv2.estimateAffinePartial2D(pts[st.ravel() == 1], r[st.ravel() == 1])
                self.assertAlmostEqual(math.degrees(math.atan2(M[1, 0], M[0, 0])), -2.0, delta=0.1)
                k = math.cos(math.radians(2)) + 640 / 360 * math.sin(math.radians(2))
                self.assertAlmostEqual(math.hypot(M[0, 0], M[1, 0]), k, delta=0.006)

    def test_youtube_afasta(self):
        fmt = montagem.Formato("y", 640, 360, "youtube1080", 1, 60, 1, 3, True)
        qs = self.render(self.plano("h.mp4", "horizontal", zoom=[1.06, 1.0]), None, fmt)
        self.assertAlmostEqual(self.como(qs[-1], qs[0])[0], 1.06, 2)

    def test_recorte_anda_o_que_os_pontos_mandam(self):
        pv = {"pontos": [[0.5, 0.4], [2.5, 0.6]]}
        qs = self.render(self.plano("h.mp4", "horizontal"), pv)
        self.assertEqual(len(qs), 48)
        px = 1920 * 360 / vertical.largura_recorte(1920, 1080, 360, 640)     # px da saída por largura do take
        s = movimento.instante(0.5, 2.0, 1.0, 1.0, np.array([0, 6 / 23.976]))
        x = np.interp(s, [0.5, 2.5], [0.4, 0.6])
        e, d = self.como(qs[0], qs[6])
        self.assertAlmostEqual(d[0], -(x[1] - x[0]) * px, delta=1.0)
        self.assertLess(abs(d[1]), 0.7)
        passos = [self.como(qs[k], qs[k + 1])[1][0] for k in range(4, 24)]
        self.assertLess(np.std(passos), 0.25)       # o crop do ffmpeg andava aos trancos de 2 px

    def test_previa_mostra_o_mesmo_recorte(self):
        """O x do recorte da prévia, no mesmo instante, é o do render (o do speed ramp também)."""
        p = self.plano("h.mp4", "horizontal", rampa=2.0, dur_fonte=2.885)
        pts = [[0.5, 0.4], [1.2, 0.45], [3.4, 0.6]]
        ns, x = movimento.caminho(pts, p, 24000 / 1001, 1920)
        r = previa._recorte(self.fmt, midia.probe(self.pasta / "h.mp4"), {"pontos": pts}, p)
        self.assertEqual(r["pontos"], pts)
        for n in (0, 10, 30, 47):
            s = movimento.instante(0.5, 2.885, 2.0, 1.0, np.array([n / 23.976]))[0]
            self.assertAlmostEqual(np.interp(n, ns, x), np.interp(s, *zip(*pts)) * 1920, delta=0.1)

    def test_assinatura_so_muda_com_movimento(self):
        def sig(p, pv=None):
            return montagem.assinatura(self.pasta, p, montagem.FORMATOS["reels"], pv, None, ENC, None, None)
        p = self.plano("h.mp4", "horizontal")
        self.assertEqual(sig(p, {"x": 0.4}), sig(self.plano("h.mp4", "horizontal", zoom=None), {"x": 0.4}))
        self.assertNotEqual(sig(p, {"x": 0.4}), sig(self.plano("h.mp4", "horizontal", zoom=[1.0, 1.06]), {"x": 0.4}))
        self.assertNotEqual(sig(p, {"x": 0.4}), sig(self.plano("h.mp4", "horizontal", giro=0.8), {"x": 0.4}))


@unittest.skipUnless(TEM_FFMPEG, "precisa do ffmpeg")
class Rotas(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pasta = Path(self.tmp.name).resolve() / "voo"
        (self.pasta / midia.PASTA_SAIDA / "triagem").mkdir(parents=True)
        qs, self.xs = Seguir().quadros(40)
        proc = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "640x360", "-r", "10",
                                 "-i", "-", "-vf", "format=yuv420p", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "8",
                                 str(self.pasta / "a.mp4")], stdin=subprocess.PIPE)
        proc.communicate(qs.tobytes())
        cenas = [{"id": i, "arquivo": a, "inicio": 0.0, "fim": 3.9, "duracao": 3.9, "orientacao": o, "nota": 5, "motivo": "",
                  "selecionada": True, "metricas": {}} for i, a, o in (("c001", "a.mp4", "horizontal"), ("c002", "b.mp4", "vertical"))]
        projeto.salvar_triagem(self.pasta, {"versao": 1, "cenas": cenas, "arquivos": []})
        p = mock.patch.dict(os.environ, {"EDITO_CONFIG": str(Path(self.tmp.name) / "config.json")})
        p.start()
        self.addCleanup(p.stop)
        self.web = interface.app.test_client()

    def pede(self, rota, **corpo):
        r = self.web.post(f"/api/enquadramento/{rota}", json={"pasta": str(self.pasta), "id": "c001", **corpo})
        return r.status_code, r.get_json()

    def guardado(self):
        return vertical.carregar_planos(projeto.arq_enquadramento(self.pasta)).get("c001")

    def test_seguir_guarda_o_caminho(self):
        st, d = self.pede("seguir", t=2.0, x=self.xs[20], y=0.55)
        self.assertEqual((st, d["modo"], d["manual"], d["perdido"]), (200, "assunto", True, None))
        g = self.guardado()
        self.assertEqual((g["pontos"], g["assunto"]["t"], g["manual"]), (d["pontos"], 2.0, True))
        for t, x, _ in d["trilha"]:
            self.assertLess(abs(x - self.xs[round(t * 10)]) * 640, 6)
            self.assertLess(abs(x - vertical.posicao(g, t)), 0.158)

    def test_marcas_parado_e_automatico(self):
        _, d = self.pede("cena", marcas=[[3, 0.7], [1, 0.3]])
        self.assertEqual((d["modo"], d["marcas"]), ("pontos", [[1.0, 0.3], [3.0, 0.7]]))
        self.assertAlmostEqual(vertical.posicao(self.guardado(), 3), 0.7, 3)
        _, d = self.pede("cena", marcas=[[1, 0.3]])
        self.assertEqual((self.guardado()["x"], "pontos" in self.guardado()), (0.3, False))
        _, d = self.pede("cena", x=0.4)
        self.assertEqual((self.guardado()["modo"], d["marcas"]), ("fixo", None))
        st, d = self.pede("cena", automatico=True)
        self.assertEqual((st, d["manual"], self.guardado()), (200, False, None))

    def test_pedidos_ruins(self):
        self.assertEqual(self.pede("seguir", t=1)[0], 400)
        self.assertEqual(self.pede("seguir", t=1, x=2, y=0)[0], 400)
        self.assertEqual(self.pede("cena", marcas=[[1]])[0], 400)
        self.assertEqual(self.pede("cena", id="c002", x=0.4)[0], 422)
        self.assertEqual(self.pede("cena", id="c099", x=0.4)[0], 404)
        self.assertIsNone(self.guardado())

    def test_tela_de_ajuste_sem_nada_calculado(self):
        r = self.web.get("/api/enquadramento/cena", query_string={"pasta": str(self.pasta), "id": "c001"}).get_json()
        self.assertEqual((r["manual"], len(r["pontos"]), r["proxy"], r["largura"]), (False, 1, None, 640))


if __name__ == "__main__":
    unittest.main()
