"""Pixel art: as marcas da tela viram cena, o loop emenda, e os arquivos (quadro, exportação, versões) se comportam."""
import contextlib
import io
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

import app as interface
from dronetools import midia, projeto
from dronetools.pixel import marcas, obras
from dronetools.pixel.base import H, W, byte
from dronetools.pixel.motor import Cena

TEM_FFMPEG = shutil.which("ffmpeg") is not None
MAR = {"tipo": "mar", "pts": [[-1, 150], [217, 140], [217, 385], [-1, 385]]}
AREIA = {"tipo": "areia", "pts": [[-1, 110], [217, 100], [217, 146], [-1, 156]]}
EXEMPLO = {"area": [[150, 20], [200, 20], [200, 60], [150, 60]], "linha": [[40, 200], [90, 240], [150, 300]],
           "seta": [[60, 200], [80, 210]], "raio": [[100, 60], [109, 60]], "ponto": [[100, 125]]}


def foto():
    """Mata em cima, areia no meio e mar embaixo, com um pouco de ruído."""
    g = np.random.default_rng(3)
    im = np.empty((H * 5, W * 5, 3), np.float32)
    im[:], im[110 * 5:], im[150 * 5:] = (60, 90, 50), (225, 210, 180), (40, 120, 130)
    im += g.normal(0, 6, im.shape)
    return Image.fromarray(np.clip(im, 0, 255).astype(np.uint8))


class Marcas(unittest.TestCase):
    def test_so_entra_o_que_o_motor_entende(self):
        ms = marcas.normalizar([
            MAR, {"tipo": "disco voador", "pts": [[1, 1]]}, {"tipo": "mar", "pts": [[0, 0], [5, 5]]}, "nada", {"tipo": "parada"},
            {"tipo": "pier", "pts": [[0, 0], [9e9, "x"]], "larg": 999, "cor": "#ZZZZZZ"},
            {"tipo": "mata", "pts": EXEMPLO["area"], "cores": "rosa", "id": 1}])
        self.assertEqual([m["tipo"] for m in ms], ["mar", "pier", "mata"])
        self.assertEqual(ms[1]["pts"][1], [W + marcas.FORA, 0])
        self.assertEqual((ms[1]["larg"], ms[1]["cor"], ms[2]["cores"]), (24, None, "foto"))
        self.assertEqual(len({m["id"] for m in ms}), 3)
        self.assertEqual(marcas.normalizar(None), [])
        self.assertEqual(marcas.normalizar(ms), ms)

    def test_tamanho_dos_objetos_nos_limites(self):
        p = marcas.normalizar([{"tipo": "pessoa", "pts": [[10, 10], [200, 10]]}, {"tipo": "barco", "pts": [[50, 50], [50, 50]]}])
        self.assertAlmostEqual(np.hypot(*np.subtract(*p[0]["pts"])), marcas.ANDA_MAX, places=1)
        self.assertAlmostEqual(np.hypot(*np.subtract(*p[1]["pts"])), marcas.TIPOS["barco"]["min"], places=1)

    def test_ajustes(self):
        self.assertEqual(marcas.ajustes_validos({"vivo": 99, "ondas": "90", "sentido": "x"}), {"vivo": 1.6, "luz": 0, "ondas": 90, "sentido": 1})

    def test_barco_passando_entra_e_sai_por_fora_da_tela(self):
        for pts in ([[100, 200], [120, 210]], [[100, 200], [100, 190], [60, 100]]):
            cam = marcas.cena([MAR, {"tipo": "lancha", "pts": pts}])["lanchas"][0]["caminho"]["pontos"]
            for x, y in (cam[0], cam[-1]):
                self.assertTrue(x < -9 or x > W + 9 or y < -9 or y > H + 9, (x, y))

    def test_o_marcado_depois_cobre_a_agua(self):
        self.assertEqual(len(marcas.cena([MAR, AREIA])["formas"]["mar"][0]["fora"]), 1)
        self.assertNotIn("fora", marcas.cena([AREIA, MAR])["formas"]["mar"][0])

    def test_cumeeira_no_lado_comprido(self):
        a, b = marcas.cumeeira([[20, 20], [80, 20], [80, 40], [20, 40]])
        self.assertGreater(abs(b[0] - a[0]), 50)
        self.assertAlmostEqual(a[1], b[1], delta=1)


class Motor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.foto = foto()

    def test_cada_tipo_desenha_e_o_loop_emenda(self):
        """Todos juntos (um motor só) e a comparação sem cada um: nenhum tipo pode ser aceito na tela e não aparecer."""
        todos = [MAR, AREIA] + [{"tipo": k, "pts": EXEMPLO[t["gesto"]]} for k, t in marcas.TIPOS.items() if k not in ("mar", "areia")]
        c = Cena(marcas.cena(todos), self.foto)
        self.assertEqual(c.frame(0).shape, (H, W, 3))
        self.assertTrue((c.frame(marcas.QUADROS) == c.frame(0)).all())
        a = c.frame(37)
        c.frame(90)
        self.assertTrue((c.frame(37) == a).all(), "o quadro não pode depender do que foi pintado antes")
        self.assertFalse((c.frame(60) == a).all())

    def test_cada_objeto_aparece(self):
        base = Cena(marcas.cena([MAR, AREIA]), self.foto)
        limpos = [byte(base.frame(n)) for n in (30, 100)]
        for k, t in marcas.TIPOS.items():
            if k in ("mar", "areia", "ignorar"):
                continue
            with self.subTest(k):
                c = Cena(marcas.cena([MAR, AREIA, {"tipo": k, "pts": EXEMPLO[t["gesto"]]}]), self.foto)
                self.assertTrue(any((byte(c.frame(n)) != q).any() for n, q in zip((30, 100), limpos)))

    def test_agua_anda_no_mesmo_passo(self):
        """De 1 em 1 pixel ela parava num quadro e pulava no outro."""
        c = Cena(marcas.cena([MAR]), self.foto)
        q = [c.frame(n)[170:].mean(2) for n in range(0, 26, 2)]
        d = [float(np.abs(b - a).mean()) for a, b in zip(q, q[1:])]
        self.assertGreater(min(d), 0)
        self.assertLess(max(d), 1.6 * min(d))

    def test_sem_marcas_ou_sem_agua(self):
        for ms in ([], [{"tipo": "mata", "pts": EXEMPLO["area"]}], [AREIA]):
            self.assertEqual(Cena(marcas.cena(ms), self.foto).frame(5).shape, (H, W, 3))

    def test_cor_escolhida_vale(self):
        q = Cena(marcas.cena([{"tipo": "piso", "pts": EXEMPLO["area"], "cor": "cc2222"}]), self.foto).frame(0)[30:50, 160:190]
        self.assertGreater(q[..., 0].mean(), 2 * q[..., 1].mean())


@unittest.skipUnless(TEM_FFMPEG, "sem ffmpeg")
class Obras(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        raiz = Path(self.tmp.name).resolve()
        self.pasta, self.finais = raiz / "Praia", raiz / "finais"
        self.pasta.mkdir()
        foto().resize((540, 960)).save(raiz / "f.png")
        subprocess.run(["ffmpeg", "-v", "error", "-loop", "1", "-i", str(raiz / "f.png"), "-t", "1", "-r", "10", "-vf",
                        "scale=270:480,pad=854:480:(ow-iw)/2:0,format=yuv420p", str(self.pasta / "DJI_0007_D.MP4")], check=True)
        mudo = contextlib.redirect_stdout(io.StringIO())
        mudo.__enter__()
        self.addCleanup(mudo.__exit__, None, None, None)
        for p in (mock.patch.object(midia, "PASTA_FINAIS", self.finais), mock.patch.object(marcas, "QUADROS", 12)):
            p.start()
            self.addCleanup(p.stop)

    def test_quadro_recortado_ou_girado_e_refeito_do_take(self):
        d = obras.criar(self.pasta, "DJI_0007_D.MP4", 99, 0, 0.5)
        self.assertLess(d["t"], 1)
        f = obras.foto(self.pasta, d)
        im = np.asarray(Image.open(f)).astype(int)
        self.assertEqual(im.shape, (1920, 1080, 3))
        self.assertGreater(im[1500, 540, 2], im[1500, 540, 0] + 40)            # mar embaixo
        f.unlink()
        self.assertTrue(obras.foto(self.pasta, d).is_file())
        g = np.asarray(Image.open(obras.foto(self.pasta, obras.criar(self.pasta, "DJI_0007_D.MP4", 0, 90))))
        self.assertLess(int(g[100].max()), 40)                                 # girado inteiro: a barra preta do lado vem para cima

    def test_exportar_reaproveitar_versionar_e_apagar(self):
        i = obras.criar(self.pasta, "DJI_0007_D.MP4", 0, nome="Praia do Sol")["id"]
        with self.assertRaises(midia.ErroMidia):
            obras.exportar(self.pasta, i)
        obras.salvar(self.pasta, i, {"marcas": [MAR, AREIA]})
        resto = self.finais / obras.PASTA / "praia_pixel_x.tmp.mp4"
        resto.parent.mkdir(parents=True)
        resto.write_bytes(b"cancelada")
        a = obras.exportar(self.pasta, i, com_marca=False)
        self.assertFalse(resto.exists())
        self.assertEqual(a.name, "praia_pixel_praia-do-sol.mp4")
        v = midia.probe(a)
        self.assertEqual((v.largura_exib, v.altura_exib, round(v.duracao, 1)), (1080, 1920, 1.0))
        with Image.open(a.with_suffix(".gif")) as g:
            self.assertEqual((g.size, g.n_frames, g.info["loop"]), ((648, 1152), 12, 0))
        antes = a.stat().st_mtime_ns
        self.assertEqual(obras.exportar(self.pasta, i, com_marca=False), a)
        self.assertEqual(a.stat().st_mtime_ns, antes)
        obras.salvar(self.pasta, i, {"ajustes": {"vivo": 0.2}})
        b = obras.exportar(self.pasta, i, com_marca=False, com_gif=False)
        self.assertEqual(b.name, "praia_pixel_praia-do-sol_v2.mp4")
        self.assertFalse(b.with_suffix(".gif").exists())
        a.rename(a.with_name("renomeado.mp4"))
        self.assertEqual([Path(f["arquivo"]).name for f in obras.feitas(obras.ler(self.pasta, i))], [b.name, "renomeado.mp4"])
        self.assertEqual([p for p in a.parent.iterdir() if ".tmp" in p.name], [])
        obras.apagar(self.pasta, i)
        self.assertEqual(obras.listar(self.pasta), [])
        self.assertTrue(b.is_file())

    def test_rotas(self):
        c, p = interface.app.test_client(), str(self.pasta)
        projeto.gravar_json(projeto.arq_triagem(self.pasta), {"cenas": [], "resumo": {}, "arquivos": []})
        r = c.get("/api/pixel", query_string={"pasta": p}).get_json()
        self.assertEqual([(t["arquivo"], t["de_cima"]) for t in r["takes"]], [("DJI_0007_D.MP4", None)])
        d = c.post("/api/pixel/criar", json={"pasta": p, "arquivo": "DJI_0007_D.MP4", "t": 0.1}).get_json()
        r = c.post("/api/pixel/amostra", json={"pasta": p, "id": d["id"], "marcas": [MAR], "quantos": 3})
        self.assertEqual(Image.open(io.BytesIO(r.data)).size, (W, H * 3))
        self.assertEqual(obras.ler(self.pasta, d["id"])["marcas"], [], "a amostra não guarda nada")
        self.assertEqual(len(c.post("/api/pixel/salvar", json={"pasta": p, "id": d["id"], "marcas": [MAR]}).get_json()["marcas"]), 1)
        for ruim in ("../../projeto", "zzz", None):
            self.assertEqual(c.post("/api/pixel/salvar", json={"pasta": p, "id": ruim, "marcas": []}).status_code, 422)
        self.assertEqual(c.post("/api/pixel/criar", json={"pasta": p, "arquivo": "..\\..\\x.mp4"}).status_code, 422)
        self.assertEqual(c.post("/api/pixel/apagar", json={"pasta": p, "id": d["id"]}).status_code, 200)
        self.assertEqual(c.get("/api/pixel/foto", query_string={"pasta": p, "id": d["id"]}).status_code, 422)


if __name__ == "__main__":
    unittest.main()
