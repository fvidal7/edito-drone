"""Etapa 7: looks por receita (galeria e criador da aba Cor), a LUT deles no render e na prévia, e os arquivos do usuário."""
import concurrent.futures
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

import app as interface
from dronetools import cor, cor_preview, espaco, estilo, looks, midia, montagem, previa, projeto

TEM_FFMPEG = shutil.which("ffmpeg") is not None
FORTE = {"contraste": 30, "temperatura": 40, "cores": {"azul": {"matiz": 20, "saturacao": 40}},
         "tom_sombras": {"matiz": 275, "forca": 40}, "vinheta": 50}


def _cores(n=4000):
    return np.random.default_rng(7).random((n, 3))


def _luma(x):
    return np.asarray(x) @ looks.LUMA


class ComPastas(unittest.TestCase):
    """Config, looks do usuário e cache de LUTs numa pasta temporária."""

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name).resolve()
        for p in (mock.patch.dict(os.environ, {"EDITO_CONFIG": str(self.tmp / "cfg" / "config.json")}),
                  mock.patch.object(looks, "PASTA_CACHE", self.tmp / "cache")):
            p.start()
            self.addCleanup(p.stop)


class Receita(unittest.TestCase):
    def test_vazia_nao_muda_nada(self):
        x = _cores()
        np.testing.assert_allclose(looks.aplicar(x, {}), x, atol=1e-9)
        np.testing.assert_allclose(looks.tabela(FORTE, 9, 0), looks.grade(9), atol=1e-9)

    def test_normalizar_tira_os_zeros(self):
        r, erros = looks.normalizar({"contraste": 0, "saturacao": 10, "_nota": "x", "vinheta": 0,
                                     "cores": {"azul": {"matiz": 0}, "verde": {"luz": -5, "matiz": 0}},
                                     "tom_altas": {"matiz": 40, "forca": 0}, "tom_sombras": {"matiz": 200, "forca": 9}})
        self.assertEqual((r, erros), ({"saturacao": 10, "cores": {"verde": {"luz": -5}},
                                       "tom_sombras": {"matiz": 200, "forca": 9}}, []))

    def test_normalizar_aponta_os_erros(self):
        for ruim in ([1], {"contraste": 101}, {"contraste": True}, {"contraste": "10"}, {"vinheta": -1}, {"brilho": 3},
                     {"cores": {"rosa": {"luz": 1}}}, {"cores": {"azul": {"brilho": 1}}}, {"cores": 3}, {"tom_altas": 5},
                     {"tom_altas": {"matiz": 400, "forca": 1}}, {"tom_altas": {"forca": 1, "x": 2}}, {"exposicao": float("nan")}):
            self.assertTrue(looks.normalizar(ruim)[1], ruim)

    def test_cada_controle_faz_o_que_diz(self):
        x = _cores()
        luz = lambda r: float(_luma(looks.aplicar(x, r)).mean())  # noqa: E731
        base = luz({})
        for k in ("exposicao", "altas", "sombras", "pretos"):
            self.assertGreater(luz({k: 60}), base, k)
            self.assertLess(luz({k: -60}), base, k)
        croma = lambda r: float(np.ptp(looks.aplicar(x, r), axis=-1).mean())  # noqa: E731
        for k in ("saturacao", "vibracao"):
            self.assertGreater(croma({k: 60}), croma({}), k)
            self.assertLess(croma({k: -60}), croma({}), k)
        self.assertLess(croma({"saturacao": -100}), 1e-6)
        cinza = np.full((1, 3), 0.5)
        q, v = looks.aplicar(cinza, {"temperatura": 50})[0], looks.aplicar(cinza, {"matiz": 50})[0]
        self.assertGreater(q[0], q[2])                      # quente: mais vermelho que azul
        self.assertGreater((v[0] + v[2]) / 2, v[1])         # para a direita, magenta
        self.assertAlmostEqual(float(_luma(q)), 0.5, 3)     # cor não mexe na luz

    def test_uma_cor_de_cada_vez(self):
        azul, laranja, cinza = np.array([[0.2, 0.4, 0.8]]), np.array([[0.8, 0.5, 0.2]]), np.array([[0.5, 0.5, 0.5]])
        r = {"cores": {"azul": {"matiz": 60, "saturacao": 50, "luz": 30}}}
        self.assertGreater(np.abs(looks.aplicar(azul, r) - azul).max(), 0.1)
        self.assertLess(np.abs(looks.aplicar(laranja, r) - laranja).max(), 0.01)
        self.assertLess(np.abs(looks.aplicar(cinza, r) - cinza).max(), 0.001)

    def test_exagero_nao_estoura(self):
        """Com tudo no máximo a saída continua em 0-1 e a luminância não volta para trás (sem borda invertida no céu)."""
        r = {**{k: 100 for k in looks.AJUSTES if k != "pretos"}, "cores": {c: {"saturacao": 100} for c in looks.CORES}}
        y = looks.aplicar(_cores(), r)
        self.assertTrue(np.isfinite(y).all() and y.min() >= 0 and y.max() <= 1)
        rampa = np.repeat(np.linspace(0, 1, 256)[:, None], 3, 1)
        self.assertGreaterEqual(np.diff(_luma(looks.aplicar(rampa, r))).min(), -1e-6)


class DoPrograma(unittest.TestCase):
    def setUp(self):
        self.lista = [i for i in looks.listar() if i["grupo"] != "meu"]

    def test_todos_validos_e_na_ordem(self):
        self.assertEqual([i["erro"] for i in self.lista], [None] * len(self.lista))
        nomes = [i["nome"] for i in self.lista]
        self.assertEqual(nomes, json.loads((looks.PASTA_LOOKS / "_ordem.json").read_text(encoding="utf-8")))
        self.assertFalse(set(nomes) & set(cor.LOOKS))
        for i in self.lista:
            self.assertTrue(i["titulo"] and i["descricao"] and i["receita"], i["nome"])
            self.assertEqual(cor.slug(i["titulo"]), i["nome"])

    def test_os_dois_grupos_sao_diferentes_mesmo(self):
        """Exagerado mexe na cor bem mais que suave (medido em cores comuns, não nas do canto do cubo)."""
        x = 0.25 + 0.5 * _cores()
        forca = {g: np.median([np.abs(looks.aplicar(x, i["receita"]) - x).mean() for i in self.lista if i["grupo"] == g])
                 for g in ("suave", "exagerado")}
        self.assertGreater(forca["exagerado"], forca["suave"] * 1.25)

    def test_ceu_sem_degraus(self):
        """Num degradê de céu, nenhum look aumenta demais o passo entre dois tons vizinhos (faixas)."""
        a, b = np.array([0.25, 0.45, 0.75]), np.array([0.95, 0.7, 0.45])
        k = np.linspace(0, 1, 180)[:, None]
        ceu = a * (1 - k) + b * k
        antes = np.abs(np.diff(ceu, axis=0)).max()
        for i in self.lista:
            passo = np.abs(np.diff(looks.aplicar(ceu, i["receita"]), axis=0)).max()
            self.assertLess(passo, antes * 5, i["nome"])

    def test_partida_dos_tres_de_antes(self):
        for n in ("natural", "quente", "dramatico"):
            self.assertEqual(looks.normalizar(looks.receita_de_partida(n)), (looks.PARECIDAS[n], []))
        self.assertEqual(looks.receita_de_partida("neutro"), {})
        r = looks.receita_de_partida("neon")
        r["contraste"] = 1
        self.assertNotEqual(looks.receita_de_partida("neon"), r)


class Tratamentos(ComPastas):
    def test_looks_de_antes_iguais(self):
        """Os vídeos e os planos prontos dos looks antigos continuam valendo: a assinatura não muda."""
        t = cor.tratamento("dramatico", 0.8)
        self.assertEqual((t.cubo, t.vinheta), (None, 0.0))
        self.assertNotIn("lut3d", cor.cadeia_cor(t))
        self.assertAlmostEqual(cor.vinheta_de(t), cor.LOOKS["dramatico"].vinheta * 0.8)

    def test_look_por_receita(self):
        t = cor.tratamento("neon", 1.2)
        cadeia = cor.cadeia_cor(t)
        self.assertTrue(t.cubo.is_file())
        self.assertEqual(cadeia.count("lut3d"), 1)
        self.assertIn("vignette", cadeia)
        self.assertNotIn("vignette", cor.cadeia_cor(t, vinheta=False))
        r = looks.obter("neon")["receita"]
        self.assertAlmostEqual(cor.vinheta_de(t), looks.angulo_vinheta(r, 1.2))
        sem = cor.tratamento("neon", 0)
        self.assertIsNone(sem.cubo)
        self.assertNotIn("lut3d", cor.cadeia_cor(sem) or "")
        with self.assertRaises(ValueError):
            cor.tratamento("nao-existe")
        with self.assertRaises(ValueError):
            cor.cadeia_cor(cor.Tratamento("neon"))      # sem a LUT que `tratamento` prepara

    def test_cube_igual_a_conta(self):
        r = looks.obter("fogo-no-ceu")["receita"]
        lin = [ln.split() for ln in looks.texto_cube(r, "x").splitlines() if ln[:1].isdigit()]
        self.assertEqual(len(lin), looks.TAM_CUBO ** 3)
        np.testing.assert_allclose(np.array(lin, float), looks.tabela(r), atol=1e-6)

    def test_cubo_muda_com_a_receita_e_nao_disputa(self):
        with concurrent.futures.ThreadPoolExecutor(6) as ex:
            feitos = list(ex.map(lambda _: looks.cubo("x", FORTE), range(12)))
        self.assertEqual(len(set(feitos)), 1)
        self.assertEqual([a.suffix for a in looks.PASTA_CACHE.iterdir()], [".cube"])
        self.assertNotEqual(looks.cubo("x", {**FORTE, "contraste": 31}), feitos[0])
        self.assertNotEqual(looks.cubo("x", FORTE, 0.5), feitos[0])

    @unittest.skipUnless(TEM_FFMPEG, "precisa do ffmpeg")
    def test_editar_o_look_refaz_os_planos(self):
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=64x64:r=10:d=1", "-c:v", "libx264", str(self.tmp / "a.mp4")],
                       check=True)
        p = montagem.Plano(1, "c001", "a.mp4", "vertical", 5, 0.0, 1.0, 1.0, 10, 0, 0, "1x")
        sig = lambda t: montagem.assinatura(self.tmp, p, montagem.FORMATOS["reels"], None, t,  # noqa: E731
                                            ("libx264", [], "yuv420p"), None, None)
        nome = looks.salvar("Meu look", FORTE)
        a = sig(cor.tratamento(nome))
        self.assertEqual(sig(cor.tratamento(nome)), a)
        looks.salvar("Meu look", {**FORTE, "contraste": 5}, substituir=nome)
        self.assertNotEqual(sig(cor.tratamento(nome)), a)


@unittest.skipUnless(TEM_FFMPEG, "precisa do ffmpeg")
class RenderIgualATela(ComPastas):
    def _ffmpeg(self, rgb, cadeia):
        h, w = rgb.shape[:2]
        r = subprocess.run(["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-i", "-", "-vf",
                            f"{cadeia},format=rgb24", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], input=rgb.tobytes(),
                           capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr.decode(errors="replace"))
        return np.frombuffer(r.stdout, np.uint8).reshape(h, w, 3).astype(float)

    def test_lut_do_render_contra_a_receita(self):
        # blocos de 8x8: a cadeia passa por yuv420, que mistura a cor de pixels vizinhos
        x = (_cores(24 * 24).reshape(24, 24, 3) * 255).astype(np.uint8).repeat(8, 0).repeat(8, 1)
        for nome in ("neon", "outono", "tropical"):
            t = cor.tratamento(nome)
            saiu = self._ffmpeg(x, cor.cadeia_cor(t, vinheta=False))[4::8, 4::8]
            certo = looks.aplicar(x[4::8, 4::8] / 255, looks.obter(nome)["receita"]) * 255
            self.assertLess(np.abs(saiu - certo).mean(), 3.0, nome)

    def test_tabela_da_previa_igual_a_da_galeria(self):
        """A prévia ao vivo passa a tabela pelo ffmpeg; a galeria faz a conta direta: têm de dar a mesma cor."""
        for nome in ("caribe", "noite-dourada"):
            t = cor.tratamento(nome)
            a = np.frombuffer(previa.TABELAS.bytes(previa.TABELAS.chave(t, 1.0, None)), np.uint8).astype(float)
            b = np.frombuffer(interface._bytes_tabela(looks.obter(nome)["receita"]), np.uint8).astype(float)
            self.assertLess(np.abs(a - b).mean(), 1.5, nome)

    def test_exportado_dos_looks_de_antes(self):
        titulo, txt = looks.cube_do_look("quente")
        self.assertEqual((titulo, txt.count("\n")), ("Quente", looks.TAM_CUBO ** 3 + 4))
        with self.assertRaises(midia.ErroMidia):
            looks.cube_do_look("neutro")


class MeusLooks(ComPastas):
    def nomes(self):
        return [i["nome"] for i in looks.listar() if i["grupo"] == "meu"]

    def test_salvar_editar_renomear_apagar(self):
        n = looks.salvar("  Pôr do   sol ", FORTE)
        self.assertEqual((n, self.nomes(), looks.obter(n)["titulo"]), ("por-do-sol", ["por-do-sol"], "Pôr do sol"))
        self.assertTrue(cor.look_existe(n))
        self.assertEqual(looks.obter(n)["receita"], FORTE)
        self.assertEqual(looks.salvar("Pôr do sol", {"contraste": 5}, substituir=n), n)
        self.assertEqual(looks.obter(n)["receita"], {"contraste": 5})
        self.assertEqual(looks.salvar("Tarde", FORTE, substituir=n), n)       # renomear não muda o nome do arquivo...
        self.assertEqual(looks.obter(n)["titulo"], "Tarde")
        self.assertEqual(looks.salvar("Pôr do sol", FORTE), "por-do-sol-2")   # ...e o título antigo fica livre
        self.assertEqual(self.nomes(), ["por-do-sol-2", "por-do-sol"])
        looks.apagar(n)
        self.assertEqual((self.nomes(), cor.look_existe(n)), (["por-do-sol-2"], False))

    def test_recusas(self):
        looks.salvar("Um", FORTE)
        looks.salvar("Dois", FORTE)
        for titulo, receita, sub in (("", FORTE, None), ("!!!", FORTE, None), ("Neon", FORTE, None), ("Dramático", FORTE, None),
                                     ("um", FORTE, None), ("Um", FORTE, "dois"), ("Novo", {}, None), ("Novo", {"contraste": 0}, None),
                                     ("Novo", {"contraste": 900}, None), ("Novo", None, None)):
            with self.assertRaises(midia.ErroMidia, msg=(titulo, receita, sub)):
                looks.salvar(titulo, receita, substituir=sub)
        self.assertEqual(sorted(self.nomes()), ["dois", "um"])
        for ruim in ("neon", "natural", "../config", "", "sumiu"):
            with self.assertRaises(midia.ErroMidia):
                looks.apagar(ruim)
        self.assertTrue((looks.PASTA_LOOKS / "neon.json").is_file())

    def test_arquivo_ruim_nao_derruba_os_outros(self):
        looks.salvar("Bom", FORTE)
        (looks.pasta_do_usuario() / "ruim.json").write_text("{", encoding="utf-8")
        (looks.pasta_do_usuario() / "fora.json").write_text('{"receita": {"contraste": 500}}', encoding="utf-8")
        erros = {i["nome"]: bool(i["erro"]) for i in looks.listar() if i["grupo"] == "meu"}
        self.assertEqual(erros, {"bom": False, "ruim": True, "fora": True})
        self.assertFalse(cor.look_existe("ruim"))
        self.assertNotIn("ruim", cor.nomes_looks())

    def test_estilo_com_look_seu(self):
        n = looks.salvar("Praia minha", FORTE)
        estilo.salvar_meu_padrao({"cor": {"look": n, "intensidade": 0.8}, "duracao": {"vertical": 33}})
        meu = lambda: next(e for e in estilo.listar() if e["nome"] == estilo.MEU)  # noqa: E731
        self.assertEqual((meu()["erro"], meu()["cor"]["look"]), (None, n))
        looks.salvar("Outro título", FORTE, substituir=n)
        self.assertEqual((meu()["erro"], meu()["cor"]["look"]), (None, n))
        looks.apagar(n)
        self.assertEqual((meu()["erro"], meu()["cor"]["look"], meu()["duracao"]["vertical"]), (None, "natural", 33))
        self.assertTrue(estilo.de_dict("x", {"cor": {"look": n}})[1])


class Quadros(ComPastas):
    def _voo(self, cenas):
        pasta = self.tmp / "voo"
        (pasta / midia.PASTA_SAIDA / "triagem").mkdir(parents=True, exist_ok=True)
        for c in cenas:
            (pasta / c["arquivo"]).write_bytes(b"x")
        projeto.salvar_triagem(pasta, {"versao": 1, "cenas": cenas, "arquivos": []})
        return pasta

    def _cena(self, i, brilho, sel=True, arq=None, **k):
        return {"id": f"c{i:03d}", "arquivo": arq or f"t{i}.MP4", "inicio": 2.0, "fim": 6.0, "duracao": 4.0, "orientacao": "vertical",
                "nota": 5 + i / 100, "motivo": "", "selecionada": sel,
                "metricas": {"brilho": brilho, "contraste": 40, "cor": 30, "kelvin": 5500}, **k}

    def test_escolhe_cenas_diferentes(self):
        cenas = [self._cena(i, 100 + i % 3) for i in range(20)] + [self._cena(20, 30), self._cena(21, 210)]
        q = cor_preview.quadros_variados(self._voo(cenas), 4)
        self.assertEqual(len(q), 4)
        self.assertLessEqual({"c020", "c021"}, {x["cena"] for x in q})
        self.assertEqual(q[0]["t"], 4.0)
        self.assertEqual(len({x["arquivo"] for x in q}), 4)

    def test_so_as_escolhidas_e_nunca_as_proibidas(self):
        cenas = [self._cena(1, 50), self._cena(2, 90, sel=False), self._cena(3, 120, nunca=True)]
        self.assertEqual([x["cena"] for x in cor_preview.quadros_variados(self._voo(cenas))], ["c001"])

    def test_sem_nenhuma_escolhida_usa_as_outras(self):
        cenas = [self._cena(1, 50, sel=False), self._cena(2, 90, sel=False)]
        self.assertEqual(len(cor_preview.quadros_variados(self._voo(cenas))), 2)

    def test_limpar_espaco_leva_os_quadros(self):
        pasta = self._voo([self._cena(1, 50)])
        q = pasta / midia.PASTA_SAIDA / "cor" / "quadros"
        q.mkdir(parents=True)
        (q / "a.jpg").write_bytes(b"x" * 10)
        self.assertEqual(espaco.liberar(pasta, ["cor"]), [])
        self.assertFalse(q.exists())


@unittest.skipUnless(TEM_FFMPEG, "precisa do ffmpeg")
class Rotas(ComPastas):
    def setUp(self):
        super().setUp()
        self.pasta = self.tmp / "voo"
        self.pasta.mkdir()
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=720x1280:r=10:d=2", "-pix_fmt", "yuv420p",
                        "-c:v", "libx264", "-preset", "ultrafast", str(self.pasta / "DJI_0001_D.MP4")], check=True)
        self.web = interface.app.test_client()

    def test_quadros_e_quadro(self):
        q = self.web.get("/api/cor/quadros", query_string={"pasta": str(self.pasta)}).get_json()["quadros"]
        self.assertEqual([(x["arquivo"], x["cena"]) for x in q], [("DJI_0001_D.MP4", None)])
        pede = lambda **k: self.web.get("/api/cor/quadro", query_string={"pasta": str(self.pasta), **k})  # noqa: E731
        r = pede(arquivo=q[0]["arquivo"], t=q[0]["t"])
        self.assertEqual((r.status_code, r.mimetype, r.data[:2]), (200, "image/jpeg", b"\xff\xd8"))
        r.close()
        for k in ({"arquivo": "../x.mp4", "t": 0}, {"arquivo": "", "t": 0}, {"t": 1}):
            self.assertEqual(pede(**k).status_code, 404, k)
        self.assertEqual(pede(arquivo=q[0]["arquivo"], t="x").status_code, 400)
        r = pede(arquivo=q[0]["arquivo"], t=999)      # passa do fim: o último quadro
        self.assertEqual(r.status_code, 200)
        r.close()

    def test_quadro_acompanha_o_video_refeito(self):
        """Um hiperlapse remontado troca o vídeo de mesmo nome: a galeria não pode mostrar o quadro antigo."""
        arq = self.pasta / "DJI_0001_D.MP4"
        antes = cor_preview.quadro_jpg(self.pasta, arq.name, 1.0).read_bytes()
        self.assertEqual(cor_preview.quadro_jpg(self.pasta, arq.name, 1.0).read_bytes(), antes)
        data = arq.stat().st_mtime
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=red:s=720x1280:r=10:d=2", "-pix_fmt", "yuv420p",
                        "-c:v", "libx264", "-preset", "ultrafast", str(arq)], check=True)
        os.utime(arq, (data + 60, data + 60))
        with Image.open(cor_preview.quadro_jpg(self.pasta, arq.name, 1.0)) as im:
            r, g, b = im.convert("RGB").resize((1, 1)).getpixel((0, 0))
        self.assertGreater(r, 200)
        self.assertLess(max(g, b), 60)

    def test_tabelas(self):
        pede = lambda **k: self.web.get("/api/cor/tabela", query_string=k)  # noqa: E731
        for nome in ("natural", "caribe"):
            r = pede(look=nome, intensidade=1)
            self.assertEqual((r.status_code, len(r.data)), (200, previa.TAM_TABELA ** 3 * 3))
        self.assertAlmostEqual(float(r.headers["X-Vinheta"]), looks.angulo_vinheta(looks.obter("caribe")["receita"]), 3)
        self.assertEqual(pede(look="nao-tem").status_code, 422)
        rasc = self.web.post("/api/cor/receita", json={"receita": looks.obter("caribe")["receita"]})
        self.assertEqual(rasc.data, r.data)           # o criador mostra a mesma cor da galeria
        self.assertEqual(self.web.post("/api/cor/receita", json={"receita": {"contraste": 999}}).status_code, 422)

    def test_ciclo_do_criador(self):
        r = self.web.post("/api/cor/look", json={"titulo": "Mar aceso", "receita": FORTE}).get_json()
        self.assertEqual(r["nome"], "mar-aceso")
        meu = next(x for x in r["looks"] if x["nome"] == "mar-aceso")
        self.assertEqual((meu["grupo"], meu["receita"]), ("meu", FORTE))
        self.assertIn("mar-aceso", [x["nome"] for x in self.web.get("/api/inicio").get_json()["looks"]])
        d = self.web.get("/api/cor/look/cube", query_string={"nome": "mar-aceso", "intensidade": 0.5})
        self.assertIn("Mar aceso.cube", d.headers["Content-Disposition"])
        self.assertIn(b"LUT_3D_SIZE 33", d.data)
        self.assertEqual(self.web.post("/api/cor/look", json={"titulo": "Neon", "receita": FORTE}).status_code, 422)
        r = self.web.post("/api/cor/look/apagar", json={"nome": "mar-aceso"}).get_json()
        self.assertNotIn("mar-aceso", [x["nome"] for x in r["looks"]])
        self.assertEqual(self.web.post("/api/cor/look/apagar", json={"nome": "neon"}).status_code, 422)


if __name__ == "__main__":
    unittest.main()
