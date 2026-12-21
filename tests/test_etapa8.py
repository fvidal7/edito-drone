"""Etapa 8: a cor de uma cena só (cor_cena.py): de que cena é cada ajuste, a cor que chega ao render, à prévia e aos
takes soltos, e o desfazer."""
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest import mock

import numpy as np

import app as interface
from dronetools import cor, cor_cena, historico, looks, midia, montagem, previa, projeto, takes

TEM_FFMPEG = shutil.which("ffmpeg") is not None
CLARA = {"ajuste": {"exposicao": 60}}
FORTE = {"exposicao": 45, "contraste": 20, "altas": -40, "sombras": 30, "temperatura": 35, "matiz": -10, "saturacao": 20}


def _cena(i="c001", a=0.0, b=10.0, arq="a.mp4"):
    return {"id": i, "arquivo": arq, "inicio": a, "fim": b}


class ComPastas(unittest.TestCase):
    """Voo, config, looks do usuário e cache de LUTs numa pasta temporária."""

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name).resolve()
        self.voo = self.tmp / "voo"
        self.voo.mkdir()
        for p in (mock.patch.dict(os.environ, {"EDITO_CONFIG": str(self.tmp / "cfg" / "config.json")}),
                  mock.patch.object(looks, "PASTA_CACHE", self.tmp / "cache")):
            p.start()
            self.addCleanup(p.stop)

    def cor(self, cena):
        return cor_cena.da_cena(cor_cena.ler(self.voo), cena)


class Dados(unittest.TestCase):
    def test_so_o_que_muda_alguma_coisa(self):
        self.assertEqual(cor_cena.normalizar({"ajuste": {"exposicao": 0, "temperatura": 5}, "look": "", "forca": 1.0}),
                         ({"ajuste": {"temperatura": 5}}, []))
        self.assertEqual(cor_cena.normalizar({"look": "caribe", "forca": 0.504}), ({"look": "caribe", "forca": 0.5}, []))
        for nada in (None, {}, {"ajuste": {}, "look": None, "forca": 1}):
            self.assertEqual(cor_cena.normalizar(nada), ({}, []))

    def test_erros(self):
        for ruim in ([], "x", {"ajuste": {"exposicao": 101}}, {"ajuste": {"vinheta": 20}}, {"ajuste": {"cores": {"azul": {"luz": 5}}}},
                     {"ajuste": 3}, {"look": 3}, {"forca": -0.1}, {"forca": 1.6}, {"forca": True}, {"forca": "1"}, {"forca": float("nan")}):
            self.assertTrue(cor_cena.normalizar(ruim)[1], ruim)


class DeQueCena(ComPastas):
    def test_guardar_e_voltar_ao_normal(self):
        self.assertEqual(self.cor(_cena()), {})
        passo = cor_cena.guardar(self.voo, _cena(), CLARA)
        self.assertEqual((passo["antes"], passo["depois"]["cor"]), (None, CLARA))
        self.assertEqual(self.cor(_cena()), CLARA)
        self.assertEqual(self.cor(_cena(arq="b.mp4")), {})
        self.assertIsNone(cor_cena.guardar(self.voo, _cena(), {**CLARA, "forca": 1}))   # nada mudou
        cor_cena.guardar(self.voo, _cena(), None)
        self.assertEqual((self.cor(_cena()), cor_cena.ler(self.voo)), ({}, []))

    def test_resiste_a_mudar_o_trecho_e_a_triagem_de_novo(self):
        cor_cena.guardar(self.voo, _cena(), CLARA)
        self.assertEqual(self.cor(_cena("c044", 0.4, 9.7)), CLARA)     # outro ID, quase o mesmo trecho
        self.assertEqual(self.cor(_cena(a=0, b=3)), CLARA)             # encurtada
        self.assertEqual(self.cor(_cena("c002", 3, 10)), CLARA)        # o outro pedaço
        self.assertEqual(self.cor(_cena("c003", 9, 25)), {})           # a cena seguinte do take
        self.assertEqual(self.cor(_cena(a=0, b=16)), CLARA)            # esticada

    def test_cada_metade_segue_a_sua(self):
        cor_cena.guardar(self.voo, _cena(), CLARA)
        cor_cena.guardar(self.voo, _cena(a=0, b=5), {"look": "caribe"})
        self.assertEqual(self.cor(_cena(a=0, b=5)), {"look": "caribe"})
        self.assertEqual(self.cor(_cena("c002", 5, 10)), CLARA)
        cor_cena.guardar(self.voo, _cena("c002", 5, 10), None)         # tirar só dela, mesmo herdando a cor
        self.assertEqual((self.cor(_cena("c002", 5, 10)), self.cor(_cena(a=0, b=5))), ({}, {"look": "caribe"}))

    def test_restaurar(self):
        a = cor_cena.guardar(self.voo, _cena(), CLARA)
        b = cor_cena.guardar(self.voo, _cena(), {"look": "caribe"})
        cor_cena.restaurar(self.voo, b)
        self.assertEqual(self.cor(_cena()), CLARA)
        cor_cena.restaurar(self.voo, a)
        self.assertEqual(self.cor(_cena()), {})
        cor_cena.restaurar(self.voo, a, refazer=True)
        cor_cena.restaurar(self.voo, b, refazer=True)
        self.assertEqual(self.cor(_cena()), {"look": "caribe"})

    def test_recusas_nao_gravam(self):
        for ruim in ({"look": "nao-existe"}, {"ajuste": {"exposicao": 500}}):
            with self.assertRaises(midia.ErroMidia):
                cor_cena.guardar(self.voo, _cena(), ruim)
        self.assertFalse(cor_cena.arquivo(self.voo).exists())

    def test_arquivo_mexido_a_mao(self):
        arq = cor_cena.arquivo(self.voo)
        projeto.gravar_json(arq, {"cenas": [{"arquivo": "a.mp4", "inicio": 0, "fim": 10, "cor": CLARA}, {"arquivo": "a.mp4"}, 3,
                                            {"arquivo": "b.mp4", "inicio": 0, "fim": 9, "cor": {"forca": 99}}]})
        self.assertEqual((self.cor(_cena()), self.cor(_cena(arq="b.mp4"))), (CLARA, {}))
        arq.write_text("{", encoding="utf-8")
        with self.assertRaises(midia.ErroMidia):       # não finge que não havia ajuste nem grava por cima
            cor_cena.guardar(self.voo, _cena(), CLARA)


class TratamentoDaCena(ComPastas):
    def test_sem_ajuste_e_o_do_video(self):
        t = cor.tratamento("caribe")
        self.assertIs(cor_cena.tratamento(t, {}), t)
        self.assertIsNone(cor_cena.tratamento(None, {}))
        self.assertIsNone(cor_cena.tratamento(None, {"forca": 0.5}))
        p = [montagem.Plano(1, "c001", "a.mp4", "vertical", 7, 0, 1, 1, 30, 0, 0, "1x")]
        self.assertEqual(cor_cena.dos_planos(self.voo, p, t, []), [t])

    def test_forca_enfraquece_o_look_e_a_lut(self):
        lut = self.tmp / "x.cube"
        t = cor.Tratamento("dramatico", 0.8, lut, 0.7)
        s = cor_cena.tratamento(t, {"forca": 0.5})
        self.assertEqual((s.look, s.intensidade, s.lut, s.lut_intensidade), ("dramatico", 0.4, lut, 0.35))
        self.assertEqual((t.intensidade, t.lut_intensidade), (0.8, 0.7))           # o do vídeo não muda
        r = cor_cena.tratamento(cor.tratamento("caribe", 1.0), {"forca": 0.5})
        self.assertEqual(r.cubo, cor.tratamento("caribe", 0.5).cubo)
        self.assertEqual(cor_cena.tratamento(replace(t, intensidade=1.5), {"forca": 1.5}).intensidade, 2.0)

    def test_look_proprio_entra_sem_a_lut_do_video(self):
        t = cor.Tratamento("dramatico", 0.8, self.tmp / "x.cube", 0.7)
        s = cor_cena.tratamento(t, {"look": "caribe", "forca": 0.9})
        self.assertEqual((s.look, s.intensidade, s.lut), ("caribe", 0.9, None))
        self.assertEqual(cor_cena.tratamento(t, {"look": "neutro"}).rotulo(), "neutro")
        self.assertEqual(cor_cena.tratamento(None, {"look": "quente"}).look, "quente")

    def test_look_apagado_usa_o_do_video(self):
        nome = looks.salvar("Meu", {"contraste": 20})
        cor_cena.guardar(self.voo, _cena(), {"look": nome, **CLARA})
        looks.apagar(nome)
        s = cor_cena.tratamento(cor.Tratamento("quente"), self.cor(_cena()))
        self.assertEqual((s.look, s.ajuste is None), ("quente", False))

    def test_correcao_entra_antes_da_lut_e_do_look(self):
        lut = self.tmp / "lut.cube"
        s = cor_cena.tratamento(cor.Tratamento("dramatico", 1.0, lut, 1.0), CLARA)
        cadeia = cor.cadeia_cor(s, 1.05, "yuv420p", None, [1.02, 1, 0.98])
        ordem = [cadeia.index(x) for x in ("eq=gamma=1.05", "colorchannelmixer", s.ajuste.name, "lut.cube", "curves=")]
        self.assertEqual(ordem, sorted(ordem))
        self.assertIn(s.ajuste.name, cor.cadeia_cor(cor_cena.tratamento(None, CLARA), 1.0, "yuv420p"))

    def test_quem_nao_tem_ajuste_continua_com_a_mesma_cadeia(self):
        """Os planos prontos no cache valem enquanto a cadeia de filtros não mudar."""
        self.assertEqual(cor.cadeia_cor(cor.Tratamento("natural"), 1.0, "yuv420p"),
                         "eq=contrast=1.03:saturation=1.1:gamma=1,scale=in_color_matrix=bt709:in_range=tv:out_range=pc:"
                         "flags=accurate_rnd+full_chroma_int,format=gbrp16le,curves=master='0/0 0.25/0.235 0.5/0.5 0.75/0.765 1/1',"
                         "scale=in_range=pc:out_color_matrix=bt709:out_range=tv:flags=accurate_rnd,format=yuv420p")
        self.assertEqual(cor.cadeia_cor(None, 1.0, "yuv420p"), "format=yuv420p")


@unittest.skipUnless(TEM_FFMPEG, "precisa do ffmpeg")
class MesmaCor(ComPastas):
    def test_ao_vivo_igual_ao_render(self):
        """Arrastando, a conta é feita entre as duas metades da cadeia; gravado, tudo passa pelo ffmpeg."""
        lut = self.tmp / "l.cube"
        lut.write_text(looks.texto_cube({"temperatura": -30, "contraste": 20}, "l", n=17), encoding="ascii")
        casos = [(None, {}), (cor.tratamento("dramatico"), {"forca": 0.6}), (cor.tratamento("caribe"), {}),
                 (replace(cor.tratamento("natural"), lut=lut, lut_intensidade=0.7), {}), (cor.tratamento("quente"), {"look": "neon"})]
        for trat, mais in casos:
            for wb, gama in ((None, 1.0), ([1.03, 1, 0.96], 1.06)):
                c = {"ajuste": FORTE, **mais}
                viva, vinheta = cor_cena.tabela_ao_vivo(trat, c, gama, wb)
                certo = cor_cena.tratamento(trat, c)
                d = np.abs(np.frombuffer(viva, np.uint8).astype(int) - np.frombuffer(previa.tabela(certo, gama, wb), np.uint8))
                with self.subTest(look=trat and trat.look, wb=wb):
                    self.assertLess(d.mean(), 1.5)
                    self.assertLessEqual(np.percentile(d, 99), 5)
                    self.assertAlmostEqual(vinheta, cor.vinheta_de(certo))

    def test_correcao_no_render_e_a_conta_dos_looks(self):
        # blocos de 8x8: a cadeia passa por yuv420, que mistura a cor de pixels vizinhos
        x = (np.random.default_rng(3).random((20, 20, 3)) * 255).astype(np.uint8).repeat(8, 0).repeat(8, 1)
        r = subprocess.run(["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "160x160", "-i", "-", "-vf",
                            cor.cadeia_cor(cor_cena.tratamento(None, {"ajuste": FORTE})) + ",format=rgb24", "-f", "rawvideo",
                            "-pix_fmt", "rgb24", "-"], input=x.tobytes(), capture_output=True, check=True)
        saiu = np.frombuffer(r.stdout, np.uint8).reshape(160, 160, 3)[4::8, 4::8].astype(float)
        self.assertLess(np.abs(saiu - looks.aplicar(x[4::8, 4::8] / 255, FORTE) * 255).mean(), 3.0)


@unittest.skipUnless(TEM_FFMPEG, "precisa do ffmpeg")
class NoVoo(ComPastas):
    """Dois takes de cor lisa, um storyboard de três planos (c001, c002, c001) e tudo o que sai dele."""

    def setUp(self):
        super().setUp()
        for n, c in ((1, "0x4a6a8a"), (2, "0x4a6a8a")):
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color={c}:s=180x320:d=4:r=30", "-vf",
                            "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", "-c:v", "libx264", "-preset", "ultrafast",
                            str(self.voo / f"take{n}.mp4")], check=True)
        self.musica = self.tmp / "musica.mp3"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=f=440:d=10", str(self.musica)], check=True)
        cenas = [{"id": f"c00{n}", "arquivo": f"take{n}.mp4", "inicio": 0.0, "fim": 4.0, "duracao": 4.0, "nota": 7.0, "motivo": "",
                  "selecionada": True, "orientacao": "vertical", "metricas": {}} for n in (1, 2)]
        projeto.salvar_triagem(self.voo, {"versao": 1, "cenas": cenas, "arquivos": []})
        planos = [dict(n=n, cena=c, arquivo=f"take{c[-1]}.mp4", orientacao="vertical", nota=7.0, inicio_fonte=1.0, dur_fonte=1.001,
                       dur_saida=1.001, quadros=30, inicio_saida=round((n - 1) * 1.001, 3), musica_inicio=float(n), velocidade="1x",
                       batidas=2) for n, c in enumerate(("c001", "c002", "c001"), 1)]
        self.doc = {"versao": 2, "formato": "reels", "musica": str(self.musica), "bpm": 120.0, "musica_inicio": 1.0,
                    "musica_fim": 4.0, "duracao": 3.003, "plano_min": 1.0, "plano_max": 2.0, "versao_montagem": 1,
                    "opcoes": {"normalizar": False}, "planos": planos}
        pequeno = replace(montagem.FORMATOS["reels"], largura=180, altura=320)
        for p in (mock.patch.object(midia, "PASTA_FINAIS", self.tmp / "prontos"),
                  mock.patch.dict(montagem.FORMATOS, {"reels": pequeno}),
                  mock.patch.object(interface, "_fila_proxies", return_value=mock.Mock())):
            p.start()
            self.addCleanup(p.stop)
        projeto.salvar_rascunho(self.voo, "reels", self.doc)
        self.web = interface.app.test_client()

    def media(self, video, t):
        r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t}", "-i", str(video), "-vf",
                            "scale=in_color_matrix=bt709:in_range=tv:out_range=pc:flags=accurate_rnd,format=rgb24,crop=90:160",
                            "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True)
        return np.frombuffer(r.stdout, np.uint8).reshape(-1, 3).mean(0)

    def pede(self, rota, metodo="post", **corpo):
        corpo = {"pasta": str(self.voo), "formato": "reels", **corpo}
        r = self.web.post(rota, json=corpo) if metodo == "post" else self.web.get(rota, query_string=corpo)
        return r.status_code, r

    def editar(self, **corpo):
        st, r = self.pede("/api/plano/editar", acao="cor", **corpo)
        return st, r.get_json()

    def test_so_os_planos_da_cena_mudam_no_video(self):
        def gerar():
            with redirect_stdout(io.StringIO()) as txt:
                v = montagem.renderizar_montagem(self.voo, json.loads(json.dumps(self.doc)), cor.tratamento("quente"),
                                                 fade_final=0, com_marca=False, com_vinheta=False)
            return [self.media(v, t) for t in (0.5, 1.5, 2.5)], txt.getvalue()
        antes, _ = gerar()
        cor_cena.guardar(self.voo, _cena("c001", 0, 4, "take1.mp4"), CLARA)
        depois, txt = gerar()
        self.assertIn("cor própria em 2", txt)
        self.assertEqual(txt.count("(do cache)"), 1)         # o plano da outra cena não é refeito
        np.testing.assert_allclose(depois[1], antes[1], atol=0.5)
        for i in (0, 2):
            self.assertGreater(depois[i].mean() - antes[i].mean(), 20)
        # e é a cor que a prévia mostra
        pecas = previa.montar(self.voo, self.doc, cor.tratamento("quente"), com_marca=False, com_vinheta=False)["pecas"]
        self.assertEqual((pecas[0]["cor"] == pecas[2]["cor"], pecas[0]["cor"] == pecas[1]["cor"]), (True, False))
        base = np.round(self.media(self.voo / "take1.mp4", 1)).astype(np.uint8)
        mostra = previa.aplicar_tabela(base[None], previa.TABELAS.bytes(pecas[0]["cor"]))[0]
        self.assertLess(np.abs(mostra - depois[0]).max(), 4)

    def test_look_proprio_leva_a_vinheta_dele(self):
        cor_cena.guardar(self.voo, _cena("c002", 0, 4, "take2.mp4"), {"look": "dramatico"})
        pecas = previa.montar(self.voo, self.doc, cor.tratamento("quente"), com_marca=False, com_vinheta=False)["pecas"]
        self.assertEqual([p["vinheta"] for p in pecas], [0, cor.LOOKS["dramatico"].vinheta, 0])

    def test_assinatura(self):
        p = montagem.plano_de(self.doc["planos"][0])
        sig = lambda t: montagem.assinatura(self.voo, p, montagem.FORMATOS["reels"], None, t, ("x", [], "y"), None, None)  # noqa: E731
        t = cor.tratamento("quente")
        a = sig(cor_cena.tratamento(t, CLARA))
        self.assertNotEqual(sig(t), a)
        self.assertNotEqual(a, sig(cor_cena.tratamento(t, {"ajuste": {"exposicao": 61}})))
        self.assertEqual(a, sig(cor_cena.tratamento(t, CLARA)))

    def test_takes_soltos(self):
        def exportar():
            with redirect_stdout(io.StringIO()):
                d = takes.executar(self.voo, "original", None, None, False, normalizar=False)
            return [self.media(f, 1) for f in sorted(d.glob("*.mp4"))]
        antes = exportar()
        cor_cena.guardar(self.voo, _cena("c001", 0, 4, "take1.mp4"), CLARA)
        depois = exportar()
        self.assertGreater(depois[0].mean() - antes[0].mean(), 20)
        np.testing.assert_array_equal(depois[1], antes[1])

    # ------------------------------------------------------------------ a tela
    def test_editar_desfazer_e_refazer(self):
        st, d = self.editar(n=1, cena="c001", cor=CLARA)
        self.assertEqual((st, [v["cor"] for v in d["visual"]]), (200, [CLARA, None, CLARA]))
        self.assertEqual((d["historico"]["desfazer"], d["historico"]["ultima"]), (1, "mudar a cor da cena do plano 1"))
        self.assertFalse(d["plano"].get("editado"))          # a cor é da cena: o storyboard continua como o programa montou
        st, d = self.editar(n=1, cor=CLARA)
        self.assertEqual(d["historico"]["desfazer"], 1)      # igual ao que já estava: não vira um passo
        self.editar(n=1, cor={"look": "caribe"})
        for refazer, certo in ((False, CLARA), (False, None), (True, CLARA), (True, {"look": "caribe"})):
            st, r = self.pede("/api/plano/desfazer", refazer=refazer)
            self.assertEqual((st, r.get_json()["visual"][0]["cor"]), (200, certo))
        st, d = self.editar(n=1, cor=None)
        self.assertEqual([v["cor"] for v in d["visual"]], [None] * 3)
        eventos = [e["evento"] for e in interface.gabarito.ler(self.voo)]
        self.assertEqual(eventos.count("storyboard_cor"), 3)

    def test_vale_a_cena_da_tela_e_nao_o_numero_do_plano(self):
        """O plano pode ter mudado de lugar enquanto o ajuste esperava para ser gravado."""
        _, d = self.editar(n=1, cena="c002", cor=CLARA)
        self.assertEqual([v["cor"] for v in d["visual"]], [None, CLARA, None])

    def test_vale_nos_outros_formatos(self):
        self.editar(n=2, cor=CLARA)
        projeto.salvar_rascunho(self.voo, "feed45", {**self.doc, "formato": "feed45"})
        r = self.pede("/api/plano", "get", formato="feed45")[1].get_json()
        self.assertEqual([v["cor"] for v in r["visual"]], [None, CLARA, None])

    def test_tabela_ao_vivo_e_a_gravada(self):
        st, r = self.pede("/api/plano/cor", n=1, look="quente", intensidade=1, cor=CLARA)
        self.assertEqual((st, len(r.data), r.headers["X-Vinheta"]), (200, previa.TAM_TABELA ** 3 * 3, "0.0000"))
        self.assertFalse(cor_cena.arquivo(self.voo).exists())        # nada foi gravado
        self.editar(n=1, cor=CLARA)
        d = self.pede("/api/previa", "get", look="quente", marca="0", vinheta="0")[1].get_json()
        g = self.pede("/api/previa/cor", "get", chave=d["pecas"][0]["cor"])[1]
        dif = np.abs(np.frombuffer(r.data, np.uint8).astype(int) - np.frombuffer(g.data, np.uint8))
        self.assertLess(dif.mean(), 1.5)
        sem = self.pede("/api/plano/cor", n=1, look="quente", intensidade=1, cor=None)[1]
        self.assertGreater(np.abs(np.frombuffer(r.data, np.uint8).astype(int) - np.frombuffer(sem.data, np.uint8)).mean(), 10)

    def test_pedidos_ruins(self):
        self.assertEqual(self.editar(n=1)[0], 400)
        self.assertEqual(self.editar(n=9, cor=CLARA)[0], 422)
        self.assertEqual(self.editar(n=1, cor={"look": "nao-existe"})[0], 422)
        self.assertEqual(self.editar(n=1, cor={"ajuste": {"exposicao": 300}})[0], 422)
        self.assertEqual(self.pede("/api/plano/cor", n="x", cor=CLARA)[0], 400)
        self.assertEqual(self.pede("/api/plano/cor", n=9, cor=CLARA)[0], 422)
        self.assertEqual(self.pede("/api/plano/cor", n=1, cor={"forca": 9})[0], 422)
        self.assertEqual(historico.resumo(self.voo, "reels")["desfazer"], 0)
        tri = projeto.ler_triagem(self.voo)
        tri["cenas"] = tri["cenas"][1:]
        projeto.salvar_triagem(self.voo, tri)
        self.assertIn("saiu da triagem", self.editar(n=1, cor=CLARA)[1]["erro"])


if __name__ == "__main__":
    unittest.main()
