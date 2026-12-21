"""Artes da Blue Loop: a capa com a linha azul (ligar, desligar, mudar a volta) e o traçado do voo pelo GPS."""
import io
import json
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image, ImageDraw

import app as interface
from dronetools import artes, marca, midia, montagem, previa, projeto, telemetria, tracado


def _foto(w=1080, h=1920) -> Image.Image:
    """Mar escuro com um barco claro."""
    im = Image.new("RGB", (w, h), (30, 70, 80))
    ImageDraw.Draw(im).ellipse((w * 0.55, h * 0.50, w * 0.65, h * 0.54), fill=(230, 220, 200))
    return im


def _azuis(im: Image.Image, x: int) -> np.ndarray:
    """Linhas da coluna x pintadas com o azul da marca."""
    a = np.asarray(im.convert("RGB"), int)[:, x]
    return np.nonzero(np.abs(a - artes.AZUL).sum(1) < 40)[0]


class Capa(unittest.TestCase):
    def test_nome_do_titulo(self):
        for txt, nome in (("Saquarema · RJ", "Saquarema"), ("São Pedro da Aldeia - RJ", "São Pedro da Aldeia"),
                          ("Paraty/RJ", "Paraty"), ("Pôr do sol", "Pôr do sol"), ("Lagoa, mar", "Lagoa, mar"), (None, "")):
            self.assertEqual(artes.nome_do_titulo(txt), nome)

    def test_a_linha_emenda_de_uma_capa_na_outra(self):
        """Entra e sai na mesma altura do recorte 3:4, onde quer que o assunto esteja, em todos os formatos."""
        for w, h in ((1080, 1920), (1080, 1350), (1080, 1080)):
            x0, y0, u = artes.recorte34(w, h)
            for x, y in ((0.2, 0.3), (0.5, 0.5), (0.9, 0.7), (0.0, 1.0)):
                im, _ = artes.capa(_foto(w, h), "Paraty", x, y)
                self.assertEqual(im.size, (w, h))
                for col in (int(x0) + 1, int(x0 + 1080 * u) - 2):
                    linhas = _azuis(im, col)
                    self.assertGreater(len(linhas), 10)
                    self.assertAlmostEqual((linhas.mean() - y0) / u, artes.LINHA_Y, delta=5, msg=f"{w}x{h} {x},{y} coluna {col}")

    def test_a_volta_fica_dentro_da_grade(self):
        for cx in range(0, 1081, 120):
            for cy in range(0, 1441, 120):
                p = artes.caminho_linha(cx, cy)
                p = p[(p[:, 0] > 0) & (p[:, 0] < artes.LARG)]
                self.assertGreater(p[:, 1].min(), 30)
                self.assertLess(p[:, 1].max(), artes.LINHA_Y + 20)      # não desce no nome
                self.assertGreater(artes._cruza(artes.caminho_linha(cx, cy))[1], 0, (cx, cy))

    def test_sugere_o_sol_e_nao_o_reflexo(self):
        w, h = 540, 960
        Y, X = np.mgrid[0:h, 0:w]
        sol = np.exp(-np.hypot(X - 300, Y - 330) / 260)
        a = np.stack([90 + 165 * sol, 75 + 165 * sol, 60 + 160 * sol], -1)
        a[np.hypot(X - 300, Y - 330) < 34] = 255
        a[520:900, 280:320] = 255                                              # o reflexo na água
        x, y = artes.sugerir(Image.fromarray(a.astype(np.uint8)))
        self.assertAlmostEqual(x, 300 / w, delta=0.02)
        self.assertAlmostEqual(y, 330 / h, delta=0.02)

    def test_sugere_o_que_destoa(self):
        x, y = artes.sugerir(_foto())
        self.assertAlmostEqual(x, 0.60, delta=0.08)
        self.assertAlmostEqual(y, 0.52, delta=0.08)

    def test_clique_volta_ao_ponto_da_foto(self):
        """A foto é aproximada: o clique é na capa pronta, o ponto guardado é o da foto."""
        for x, y in ((0.4, 0.30), (0.5, 0.5), (0.7, 0.80)):
            _, jan = artes.capa(_foto(), "", x, y)
            na_capa = (x * 1080 * jan[2] - jan[0]) / 1080, (y * 1920 * jan[2] - jan[1]) / 1920
            volta = artes.ponto_na_foto(*na_capa, jan, 1080, 1920)
            self.assertAlmostEqual(volta[0], x, places=4)
            self.assertAlmostEqual(volta[1], y, places=4)

    def test_nome_comprido_cabe(self):
        im, _ = artes.capa(_foto(), "Praia do Cachadaço em Trindade", 0.5, 0.5)
        a = np.asarray(im, int)
        self.assertEqual(int((a[1340:1640, 1040:].min(2) > 240).sum()), 0)


class TrocarCapa(unittest.TestCase):
    """Um vídeo pronto de verdade, com o montagem.json dele."""

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        base = Path(t.name).resolve()
        self.pasta, prontos = base / "voo", base / "prontos"
        self.dir_v = self.pasta / midia.PASTA_EDICAO / "reels" / "musica"
        self.obra = self.pasta / midia.PASTA_SAIDA / "reels" / "musica"
        self.dir_v.mkdir(parents=True)
        prontos.mkdir()
        p = mock.patch.object(midia, "PASTA_FINAIS", prontos)
        p.start()
        self.addCleanup(p.stop)
        self.video, self.capa = prontos / "voo_musica_reels.mp4", prontos / "voo_musica_reels_capa.jpg"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=270x480:d=6:r=30", "-pix_fmt", "yuv420p",
                        str(self.video)], check=True)
        planos = [montagem.Plano(k, f"c{k}", "a.mp4", "vertical", 8.0, 0, 2, 2, 120, 2 * (k - 1), 0, "1x") for k in (1, 2, 3)]
        self.doc = {"formato": "reels", "versao_montagem": 1, "musica": "m.mp3", "final": str(self.video), "duracao": 6.0,
                    "titulo": "Saquarema · RJ", "subtitulo": None, "modelo_titulo": "minimo",
                    "planos": [montagem.asdict(p) for p in planos], "capa": {"plano": 2, "cena": "c2", "limpo": True}}
        self.gravar()
        _foto().save(self.capa, quality=92)
        self.cli = interface.app.test_client()

    def gravar(self):
        projeto.gravar_json(self.dir_v / "montagem.json", self.doc)

    def pedir(self, status=200, **corpo):
        r = self.cli.post("/api/final/capa", json={"pasta": str(self.pasta), "nome": self.video.name, **corpo})
        self.assertEqual(r.status_code, status, r.get_json())
        return r.get_json()["finais"][0] if status == 200 else r.get_json()["erro"]

    def salva(self) -> dict:
        return projeto.ler_json(self.dir_v / "montagem.json")["capa"]

    def com_base(self):
        self.obra.mkdir(parents=True)
        _foto().save(self.obra / montagem.CAPA_BASE, quality=95)

    def test_liga_e_desliga(self):
        self.com_base()
        normal = self.capa.read_bytes()
        f = self.pedir(linha=True)
        self.assertEqual((f["capa_linha"], f["capa_nome"]), (True, "Saquarema"))
        self.assertGreater(len(_azuis(Image.open(self.capa), 2)), 10)
        f = self.pedir(linha=False)
        self.assertFalse(f["capa_linha"])
        self.assertEqual(self.capa.read_bytes(), normal)                       # a de antes, idêntica
        self.assertEqual(list(self.capa.parent.glob("*.tmp*")), [])

    def test_clique_e_nome_ficam_guardados(self):
        self.com_base()
        self.pedir(linha=True)
        self.pedir(linha=True, x=0.25, y=0.5)
        antes = self.salva()["linha"]
        self.assertAlmostEqual(antes["x"], 0.25, delta=0.12)
        f = self.pedir(linha=True, texto="Lagoa")
        self.assertEqual(f["capa_nome"], "Lagoa")
        self.assertEqual((self.salva()["linha"]["x"], self.salva()["linha"]["y"]), (antes["x"], antes["y"]))
        pronta = self.capa.read_bytes()
        self.pedir(linha=False)
        self.pedir(linha=True)                                                 # religar devolve tudo ao lugar
        self.assertEqual(self.capa.read_bytes(), pronta)
        self.assertEqual(self.pedir(linha=True, texto="")["capa_nome"], "")    # sem nome nenhum

    def test_video_de_antes_da_opcao(self):
        """Sem o quadro guardado: ele sai do próprio vídeo, e a capa que existia volta ao desligar."""
        normal = self.capa.read_bytes()
        self.pedir(linha=True)
        with Image.open(self.capa) as im:
            self.assertEqual(im.size, (1080, 1920))
        self.pedir(linha=False)
        self.assertEqual(self.capa.read_bytes(), normal)

    def test_marca_que_ja_esta_no_quadro_nao_sai_cortada(self):
        """Só resta o quadro do vídeo, com a marca d'água: a foto não é aproximada."""
        for marca, zoom in ((["m.png", "sup-dir", 0.12, 1.0], 1.0), (None, artes.APROXIMA)):
            shutil.rmtree(self.obra, ignore_errors=True)
            self.doc.update(marca=marca)
            self.gravar()
            self.pedir(linha=True)
            self.pedir(linha=True, x=0.5, y=0.02)
            self.assertEqual((self.salva()["linha"]["janela"][2], self.salva()["limpo"]), (zoom, False))

    def test_saida_apagada_com_a_linha_ligada(self):
        self.com_base()
        self.pedir(linha=True)
        for a in self.obra.iterdir():
            a.unlink()
        self.pedir(linha=False)
        self.assertEqual(len(_azuis(Image.open(self.capa), 2)), 0)

    def test_so_nos_formatos_de_feed(self):
        self.doc["formato"] = "youtube1080"
        self.gravar()
        self.assertIn("Reels", self.pedir(422, linha=True))
        self.assertNotIn("capa_linha", interface._finais(self.pasta)[0])

    def test_pedidos_ruins(self):
        self.pedir(400, linha=True, x="a", y=1)
        r = self.cli.post("/api/final/capa", json={"pasta": str(self.pasta), "nome": "outro.mp4", "linha": True})
        self.assertEqual(r.status_code, 404)

    def test_opcao_da_tela(self):
        self.assertIn("--sem-capa-linha", interface._montar_args("reels", {"capa_linha": False, "do_storyboard": True}))
        self.assertNotIn("--sem-capa-linha", interface._montar_args("reels", {"capa_linha": True, "do_storyboard": True}))


# --------------------------------------------------------------------------- traçado

def _tel(leste, norte, altura=None, lat0=-23.2, lon0=-44.7) -> dict:
    leste, norte = np.asarray(leste, float), np.asarray(norte, float)
    n = len(leste)
    d = {k: np.zeros(n) for k in telemetria.CAMPOS}
    return {**d, "t": np.arange(n) / 10, "altura": np.full(n, 30.0) if altura is None else np.asarray(altura, float),
            "lat": lat0 + norte / 111320, "lon": lon0 + leste / (111320 * np.cos(np.radians(lat0))), "info": {}}


def _volta(raio=40, n=200):
    a = np.linspace(0, 2 * np.pi, n)
    return raio * np.cos(a), raio * np.sin(a)


class Tracado(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.pasta = Path(t.name).resolve() / "Praia do Sono"
        self.cache = self.pasta / midia.PASTA_SAIDA / "triagem" / "cache"
        self.cache.mkdir(parents=True)
        self.prontos = Path(t.name).resolve() / "prontos"
        p = mock.patch.object(midia, "PASTA_FINAIS", self.prontos)
        p.start()
        self.addCleanup(p.stop)
        self.nomes = []

    def take(self, quando: str, dados: dict | None) -> str:
        nome = f"DJI_{quando}_{len(self.nomes) + 1:04d}_D.MP4"
        (self.pasta / nome).write_bytes(b"0")
        telemetria.gravar_cache(self.pasta / nome, self.cache, dados)
        self.nomes.append(nome)
        projeto.gravar_json(projeto.arq_triagem(self.pasta), {"cenas": [], "resumo": {}, "arquivos": [{"arquivo": n} for n in self.nomes]})
        return nome

    def test_separa_os_voos(self):
        self.take("20260827120000", _tel(*_volta()))
        self.take("20260827121000", _tel(np.linspace(0, 90, 100), np.zeros(100)))     # 10 min depois: o mesmo voo
        self.take("20260827130000", _tel(*_volta()))                                  # 50 min depois
        self.take("20260827130500", _tel(*_volta(), lat0=-23.3))                      # 11 km dali
        self.take("20260827131000", _tel(np.zeros(100), np.zeros(100), lat0=-23.3))   # parado
        self.take("20260827131200", None)                                             # sem telemetria
        sem = _tel(*_volta())
        sem["lat"][:] = sem["lon"][:] = np.nan
        self.take("20260827140000", sem)                                              # sem GPS
        self.assertEqual([(v.id, len(v.takes)) for v in tracado.voos(self.pasta)],
                         [("20260827_1200", 2), ("20260827_1300", 1), ("20260827_1305", 1)])
        self.assertEqual(tracado.voos(self.pasta)[0].inicio, datetime(2026, 8, 27, 12, 0))
        with self.assertRaises(midia.ErroMidia):
            tracado.achar(self.pasta, "20260101_0000")

    def test_liga_um_take_no_outro(self):
        self.take("20260827120000", _tel(np.linspace(0, 100, 100), np.zeros(100), np.full(100, 20)))
        self.take("20260827120300", _tel(np.linspace(150, 150, 100), np.linspace(0, 100, 100), np.full(100, 60)))
        a, liga, b = tracado.partes(tracado.voos(self.pasta)[0])
        self.assertEqual((a[2], liga[2], b[2]), (True, False, True))
        np.testing.assert_allclose(a[0][-1], [100, 0], atol=0.5)
        np.testing.assert_allclose(liga[0][[0, -1]], [a[0][-1], b[0][0]], atol=1e-6)
        np.testing.assert_allclose(b[0][-1], [150, -100], atol=0.5)            # norte = para cima na tela
        self.assertAlmostEqual(float(liga[1][0]), 20, delta=0.1)
        self.assertAlmostEqual(float(liga[1][-1]), 60, delta=0.1)

    def test_poster(self):
        self.take("20260827120000", _tel(*_volta()))
        v = tracado.voos(self.pasta)[0]
        im = tracado.poster(v, "Praia do Sono", 432, 540)
        self.assertEqual(im.size, (432, 540))
        a = np.asarray(im, int)
        self.assertGreater(int((np.abs(a - artes.AZUL).sum(2) < 90).sum()), 300)       # a parede azul
        borda = np.concatenate([a[:3].reshape(-1, 3), a[-3:].reshape(-1, 3), a[:, :3].reshape(-1, 3), a[:, -3:].reshape(-1, 3)])
        self.assertLess(int(np.abs(borda - artes.NOITE).max()), 6)                     # nada encosta na borda
        self.assertEqual(tracado.poster(v, "", 432, 540).size, (432, 540))

    def test_filme_e_funcao_do_tempo(self):
        self.take("20260827120000", _tel(*_volta()))
        f = tracado.Filme(tracado.voos(self.pasta)[0], "Praia do Sono", 270, 480)
        um = f.quadro(5.0)
        for t in (0.0, 2.0, 4.2, 5.6, 7.0):
            q = f.quadro(t)
            self.assertEqual((q.shape, q.dtype), ((480, 270, 3), np.uint8))
            # só o azul, o fundo e o branco: nenhuma outra cor
            self.assertLess(int((q[..., 0].astype(int) - q[..., 2]).max()), 12, t)
        np.testing.assert_array_equal(um, f.quadro(5.0))

    def test_grava_o_filme(self):
        self.take("20260827120000", _tel(*_volta()))
        arq = tracado.salvar_filme(self.pasta, "20260827_1200", "Sono", 270, 480, 1.0)
        self.assertEqual(arq, self.prontos / "praia-do-sono_voo_20260827_1200_filme.mp4")
        info = midia.probe(arq)
        self.assertEqual((info.largura, info.altura), (270, 480))
        self.assertAlmostEqual(info.duracao, 1.0, delta=0.05)
        self.assertEqual([a.name for a in self.prontos.iterdir()], [arq.name])         # nada temporário para trás

    def test_rotas(self):
        self.take("20260827120000", _tel(*_volta()))
        cli, q = interface.app.test_client(), {"pasta": str(self.pasta)}
        v = cli.get("/api/tracado", query_string=q).get_json()["voos"]
        self.assertEqual([(x["id"], x["quando"], x["takes"]) for x in v], [("20260827_1200", "27/08 às 12h00", 1)])
        self.assertAlmostEqual(v[0]["metros"], 251, delta=3)
        self.assertNotIn("poster", v[0])
        r = cli.get("/api/tracado/amostra", query_string={**q, "voo": "20260827_1200", "nome": "Sono"})
        self.assertEqual(Image.open(io.BytesIO(r.data)).size, (432, 540))
        self.assertEqual(cli.get("/api/tracado/amostra", query_string={**q, "voo": "x"}).status_code, 404)
        v = cli.post("/api/tracado/poster", json={**q, "voo": "20260827_1200", "nome": "Sono"}).get_json()["voos"]
        r = cli.get("/arquivo", query_string={**q, "rel": v[0]["poster"]["rel"]})
        self.assertEqual(Image.open(io.BytesIO(r.data)).size, (1080, 1350))
        r.close()
        cli.post("/api/projeto", json={**q, "ajustes": {"tracado": {"20260827_1200": "Praia do Sono"}}})
        self.assertEqual(cli.get("/api/tracado", query_string=q).get_json()["voos"][0]["nome"], "Praia do Sono")
        self.assertEqual(interface._montar_args("tracado", {"voo": "20260827_1200", "nome": "Sono"}),
                         ["--filme", "--voo", "20260827_1200", "--nome", "Sono"])

    # ---- no final de um vídeo

    def test_final_em_todos_os_formatos(self):
        self.take("20260827120000", _tel(*_volta()))
        v = tracado.voos(self.pasta)[0]
        for w, h in ((270, 480), (270, 338), (270, 270), (480, 270)):
            f, u = tracado.Filme(v, "São Pedro da Aldeia", w, h, final=True), min(w, h) / 1080
            for t in (1.0, 3.6, 7.0):
                q = f.quadro(t).astype(int)
                self.assertEqual(q.shape, (h, w, 3))
                usado = np.nonzero((np.abs(q - artes.NOITE).max(2) > 12).any(1))[0]
                if t > 3:                                                   # o voo inteiro, o nome e o símbolo cabem
                    self.assertGreater(usado[0], 20 * u, f"{w}x{h} {t}")
                self.assertLess(usado[-1], h * 0.65 if h > w * 1.5 else h - 20 * u, f"{w}x{h} {t}")   # o Reels cobre 35% embaixo
            # o nome do lugar é uma linha pequena em cima; sem nome, o resto fica igual
            mudou = np.nonzero((f.quadro(7.0) != tracado.Filme(v, "", w, h, final=True).quadro(7.0)).any((1, 2)))[0]
            self.assertGreater(len(mudou), 5)
            self.assertGreater(mudou[0], (f.arranjo.lugar - 60) * u)
            self.assertLess(mudou[-1], (f.arranjo.lugar + 20) * u)
            # o letreiro da marca, "blue" azul e "loop" branco, embaixo do símbolo; e o @ embaixo dele, só no fim
            r, base = f.arranjo.raio * u, f.arranjo.nome * u
            faixa = f.quadro(4.0)[int(base - 2 * r):int(base)].astype(int)
            azul, branco = ((np.abs(faixa - c).sum(2) < 60).any(0).nonzero()[0] for c in (artes.AZUL, artes.BRANCO))
            self.assertLess(azul[-1], branco[0])
            self.assertAlmostEqual(branco[-1] - azul[0], artes.letreiro()[1] * r, delta=2 * r)
            arroba = slice(int(base + 2.2 * r), None)
            self.assertLess(np.abs(f.quadro(5.0)[arroba].astype(int) - artes.NOITE).max(), 6)
            self.assertGreater(np.abs(f.quadro(7.0)[arroba].astype(int) - artes.NOITE).max(), 100)

    def test_nome_do_lugar_comprido_cabe_no_final(self):
        self.take("20260827120000", _tel(*_volta()))
        f = tracado.Filme(tracado.voos(self.pasta)[0], "Conservatória de Nossa Senhora do Rosário do Alto da Serra", 270, 270, final=True)
        q = np.abs(f.quadro(1.0)[int((f.arranjo.lugar - 40) * f.u):int((f.arranjo.lugar + 10) * f.u)].astype(int) - artes.NOITE).max(2)
        cols = np.nonzero((q > 40).any(0))[0]
        self.assertGreater(cols[0], 12)
        self.assertLess(cols[-1], 270 - 12)

    def test_4k_nao_reduz_o_desenho(self):
        self.take("20260827120000", _tel(*_volta()))
        v = tracado.voos(self.pasta)[0]
        g, p = tracado.Filme(v, "Sono", 3840, 2160, final=True).quadro(7.0), tracado.Filme(v, "Sono", 1920, 1080, final=True).quadro(7.0)
        self.assertEqual(g.shape, (2160, 3840, 3))
        self.assertLess(np.abs(np.asarray(Image.fromarray(g).resize((1920, 1080), Image.BOX), int) - p).mean(), 0.5)

    def _planos(self, *nomes_e_duracoes):
        return [montagem.Plano(k, f"c{k}", n, "vertical", 7.0, 0, d, d, 30, 0, 0, "1x") for k, (n, d) in enumerate(nomes_e_duracoes, 1)]

    def test_escolhe_o_voo_do_video(self):
        a = self.take("20260827120000", _tel(*_volta()))
        b = self.take("20260827130000", _tel(*_volta()))
        parado = self.take("20260827130500", _tel(np.zeros(50), np.zeros(50)))      # não entra no desenho, mas é do voo das 13h
        def final(planos, escolha=tracado.AUTO, titulo="Paraty · RJ"):
            return tracado.para_o_final(self.pasta, planos, escolha, titulo, (24000, 1001))
        f = final(self._planos((a, 3), (b, 2), (parado, 2)))
        self.assertEqual((f.voo.id, f.nome, f.quadros), ("20260827_1300", "Paraty", 168))
        self.assertAlmostEqual(f.duracao, 7.007, places=3)
        self.assertEqual(final(self._planos((a, 3), (b, 2))).voo.id, "20260827_1200")
        self.assertEqual(final(self._planos((a, 3)), "20260827_1300").voo.id, "20260827_1300")
        with self.assertRaises(midia.ErroMidia):
            final(self._planos((a, 3)), "20200101_0000")
        projeto.gravar_json(projeto.arq_projeto(self.pasta), {"tracado": {"20260827_1200": "Trindade", "20260827_1300": ""}})
        self.assertEqual([final([], e).nome for e in ("20260827_1200", "20260827_1300")], ["Trindade", ""])
        um, dois = final([], "20260827_1200"), final([], "20260827_1200")
        self.assertEqual(um.assinatura(), dois.assinatura())
        dois.voo.takes[0].altura = dois.voo.takes[0].altura + 1
        self.assertNotEqual(um.assinatura(), dois.assinatura())

    def test_sem_gps_avisa_antes_de_gerar(self):
        self.take("20260827120000", None)
        with self.assertRaisesRegex(midia.ErroMidia, "GPS"):
            tracado.para_o_final(self.pasta, [], tracado.AUTO, None, (30, 1))

    def test_opcao_da_tela_no_final(self):
        for valor, args in (("auto", ["--final-tracado", "auto"]), ("20260827_1200", ["--final-tracado", "20260827_1200"]),
                            ("", []), (None, []), ("--sem-marca", [])):
            for c in ("reels", "youtube"):
                a = interface._montar_args(c, {"do_storyboard": True, "final_tracado": valor})
                self.assertEqual([x for x in a if x in args or "tracado" in x], args)

    def test_video_termina_com_o_tracado(self):
        """Um vídeo de verdade: o traçado entra no lugar da assinatura, com a música, e a abertura continua."""
        nome = "DJI_20260827120000_0001_D.MP4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=0x408040:s=180x320:d=4:r=30", "-pix_fmt", "yuv420p",
                        "-f", "mp4", str(self.pasta / nome)], check=True)
        telemetria.gravar_cache(self.pasta / nome, self.cache, _tel(*_volta()))
        musica, vin = self.pasta / "m.mp3", self.pasta.parent / "assinatura.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=440:d=20", str(musica)], check=True)
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=180x320:d=1:r=30", "-pix_fmt", "yuv420p", str(vin)], check=True)
        planos = [dict(n=n, cena="c001", arquivo=nome, orientacao="vertical", nota=7.0, inicio_fonte=1.0, dur_fonte=1.0, dur_saida=1.0,
                       quadros=30, inicio_saida=n - 1.0, musica_inicio=n * 1.0, velocidade="1x", batidas=2) for n in (1, 2)]
        doc = {"versao": 2, "formato": "reels", "musica": str(musica), "bpm": 120.0, "musica_inicio": 2.0, "musica_fim": 4.0,
               "duracao": 2.0, "fps": "30/1", "plano_min": 1.0, "plano_max": 2.0, "versao_montagem": 1, "opcoes": {}, "planos": planos}
        assina = {k: marca.Vinheta(vin, 1.0, 30) for k in ("abertura", "encerramento")}
        pequeno = replace(montagem.FORMATOS["reels"], largura=180, altura=320)

        def gerar(**k):
            with redirect_stdout(io.StringIO()), mock.patch.object(marca, "configuradas", return_value=dict(assina)), \
                    mock.patch.dict(montagem.FORMATOS, {"reels": pequeno}):
                v = montagem.renderizar_montagem(self.pasta, json.loads(json.dumps(doc)), None, "Paraty · RJ", com_marca=False, capa_linha=False, **k)
            return v, projeto.ler_json(next((self.pasta / midia.PASTA_EDICAO / "reels").glob("*/montagem.json")))

        def quadro(v, t):
            return np.asarray(montagem._quadro_png(v, t, 180), int)
        v, j = gerar()
        self.assertEqual((j["vinheta"]["encerramento"]["arquivo"], midia.probe(v).duracao), (str(vin), 4.0))    # sem marcar nada: a assinatura
        for com_vinheta, antes in ((True, 1.0), (False, 0.0)):
            v, j = gerar(final_tracado="auto", com_vinheta=com_vinheta)
            info = midia.probe(v)
            self.assertAlmostEqual(info.duracao, antes + 2 + 7, delta=0.06)
            self.assertEqual(j["vinheta"]["encerramento"], {"tracado": "20260827_1200", "nome": "Paraty", "duracao": 7.0})
            self.assertEqual("abertura" in j["vinheta"], com_vinheta)
            f = tracado.Filme(tracado.voos(self.pasta)[0], "Paraty", 180, 320, final=True)
            for t in (0.5, 3.6, 6.9):
                self.assertLess(np.abs(quadro(v, antes + 2 + t + 0.01) - f.quadro(int(t * 30 + 0.4) / 30)).mean(), 3.0, t)
            def volume(t):
                r = subprocess.run(["ffmpeg", "-v", "info", "-ss", str(t), "-t", "0.4", "-i", str(v), "-vn", "-af", "volumedetect",
                                    "-f", "null", "-"], capture_output=True, text=True).stderr
                return float(r.split("mean_volume:")[1].split()[0])
            meio, depois, fim = (volume(antes + t) for t in (1, 4, 8.5))
            self.assertAlmostEqual(depois, meio, delta=1)                   # a música segue por baixo do desenho...
            self.assertLess(fim, meio - 12)                                 # ...e só baixa no fim
        with mock.patch.object(marca, "configuradas", return_value=dict(assina)):
            for final, chaves in ((False, {"abertura", "encerramento"}), (True, {"abertura", "tracado"})):
                self.assertEqual(set(previa.montar(self.pasta, doc, None, com_marca=False, final_tracado=final)["vinhetas"]), chaves)


if __name__ == "__main__":
    unittest.main()
