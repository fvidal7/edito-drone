"""Etapa 2 do plano de ação: prévia ao vivo (a lista de planos e a tabela de cor que a página usa saem das
mesmas contas do render), conferência antes e depois de gerar e o limitador do áudio. Usa vídeos de teste
pequenos, num temporário."""
import io
import shutil
import subprocess
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest import mock

import numpy as np

from dronetools import config, cor, midia, montagem, previa, projeto, proxy, revisao

TEM_FFMPEG = bool(shutil.which("ffmpeg"))
PARA_RGB = "scale=in_color_matrix=bt709:in_range=tv:out_range=pc:flags=accurate_rnd+full_chroma_int,format=rgb24"


def _ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


def _rgb(video: Path, vf: str, t: float = 1.0, w: int = 180, h: int = 320) -> np.ndarray:
    r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t}", "-i", str(video), "-vf", vf, "-frames:v", "1",
                        "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True)
    return np.frombuffer(r.stdout, np.uint8).reshape(h, w, 3)


class Tratamento(unittest.TestCase):
    def test_sem_look_nem_lut_e_nada(self):
        self.assertIsNone(cor.tratamento(None))
        self.assertEqual(cor.tratamento("quente", 0.5).look, "quente")
        with self.assertRaises(ValueError):
            cor.tratamento("nao-existe")

    def test_vinheta_fica_fora_da_tabela(self):
        t = cor.Tratamento("dramatico", 0.5)
        self.assertAlmostEqual(cor.vinheta_de(t), cor.LOOKS["dramatico"].vinheta * 0.5)
        self.assertIn("vignette", cor.cadeia_cor(t, 1.0, "yuv420p"))
        self.assertNotIn("vignette", cor.cadeia_cor(t, 1.0, "yuv420p", vinheta=False))

    def test_chave_da_tabela_e_a_receita(self):
        a = previa.TABELAS.chave(cor.Tratamento("quente"), 1.0, None)
        self.assertEqual(a, previa.TABELAS.chave(cor.Tratamento("quente"), 1.0, None))
        self.assertNotEqual(a, previa.TABELAS.chave(cor.Tratamento("quente"), 0.95, None))
        self.assertIsNone(previa.TABELAS.bytes("desconhecida"))


@unittest.skipUnless(TEM_FFMPEG, "sem ffmpeg")
class Etapa2(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls.tmp.name).resolve()
        cls.fontes = cls.base / "fontes"
        cls.fontes.mkdir()
        for n in (1, 2):
            _ffmpeg("-f", "lavfi", "-i", f"testsrc2=s=180x320:d=5:r=30,hue=h={n * 90}", "-pix_fmt", "yuv420p",
                    cls.fontes / f"take{n}.mp4")
        _ffmpeg("-f", "lavfi", "-i", "sine=f=440:d=10", cls.fontes / "musica.mp3")
        # imagem sem bordas duras (como as de drone): no padrão de teste, o croma pela metade domina o erro
        cls.suave = cls.base / "suave.mp4"
        _ffmpeg("-f", "lavfi", "-i", "testsrc2=s=360x640:d=2:r=30,gblur=sigma=10,scale=180:320", "-pix_fmt", "yuv420p",
                cls.suave)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(dir=self.base))
        self.voo = self.dir / "Voo é"
        self.voo.mkdir()
        for f in self.fontes.glob("*.mp4"):
            shutil.copy(f, self.voo)
        self.prontos = self.dir / "prontos"
        pequeno = replace(montagem.FORMATOS["reels"], largura=180, altura=320)
        for p in (mock.patch.object(midia, "PASTA_FINAIS", self.prontos),
                  mock.patch.dict(montagem.FORMATOS, {"reels": pequeno})):
            p.start()
            self.addCleanup(p.stop)

    def doc(self, cenas=("c001", "c002"), inicio=1.0):
        planos = [dict(n=n, cena=c, arquivo=f"take{c[-1]}.mp4", orientacao="vertical", nota=7.0,
                       inicio_fonte=inicio, dur_fonte=1.001, dur_saida=1.001, quadros=30,
                       inicio_saida=(n - 1) * 1.001, musica_inicio=float(n), velocidade="1x", batidas=2)
                  for n, c in enumerate(cenas, 1)]
        return {"versao": 2, "formato": "reels", "musica": str(self.fontes / "musica.mp3"), "bpm": 120.0,
                "musica_inicio": 1.0, "musica_fim": 3.0, "duracao": round(1.001 * len(cenas), 3), "plano_min": 1.0,
                "plano_max": 2.0, "versao_montagem": 1, "opcoes": {}, "planos": planos}

    def triagem(self, nunca=()):
        cenas = [{"id": f"c00{n}", "arquivo": f"take{n}.mp4", "inicio": 0.0, "fim": 5.0, "duracao": 5.0,
                  "nota": 7.0, "selecionada": True, "orientacao": "vertical", "nunca": f"c00{n}" in nunca} for n in (1, 2)]
        projeto.gravar_json(projeto.arq_triagem(self.voo), {"cenas": cenas, "resumo": {}})

    # ------------------------------------------------------------------ a cor da prévia é a do render
    def test_tabela_reproduz_a_cadeia_de_cor(self):
        take = self.suave
        base = _rgb(take, PARA_RGB)
        lut = cor.tratamento("dramatico", 1.0, "CityScape", 0.7, self.dir / "luts")
        casos = [(cor.Tratamento("natural"), 1.0, None), (lut, 0.92, [1.03, 1.0, 0.95]),
                 (cor.Tratamento("quente", 1.2), 1.05, None), (None, 1.0, None)]
        for trat, gama, wb in casos:
            with self.subTest(look=trat and trat.look):
                ref = _rgb(take, cor.cadeia_cor(trat, gama, "yuv420p", None, wb, vinheta=False) + "," + PARA_RGB)
                pv = previa.aplicar_tabela(base, previa.tabela(trat, gama, wb))
                erro = np.abs(pv.astype(int) - ref.astype(int))
                self.assertLess(erro.mean(), 2.0)

    def test_quadro_do_proxy_e_o_que_o_ffmpeg_decodifica(self):
        px = proxy.gerar(self.voo, "take1.mp4")
        self.assertEqual(proxy.pronto(self.voo, "take1.mp4"), px)
        w, h, dados = previa.quadro_rgb(px, 2.0)
        self.assertEqual(len(dados), w * h * 3)
        ref = _rgb(px, PARA_RGB, 2.0 - 0.002, w, h)
        self.assertEqual(np.frombuffer(dados, np.uint8).reshape(h, w, 3).tolist(), ref.tolist())

    # ------------------------------------------------------------------ a lista que a página toca
    def test_pecas_sao_os_planos_do_storyboard(self):
        self.triagem()
        doc = self.doc()
        d = previa.montar(self.voo, doc, cor.Tratamento("dramatico"), com_marca=False, com_vinheta=False)
        self.assertEqual(len(d["pecas"]), 2)
        for pc, pl in zip(d["pecas"], doc["planos"]):
            self.assertEqual((pc["n"], pc["cena"], pc["arquivo"]), (pl["n"], pl["cena"], pl["arquivo"]))
            self.assertAlmostEqual(pc["inicio"], pl["inicio_fonte"])
            self.assertAlmostEqual(pc["no_video"], pl["inicio_saida"])
            self.assertAlmostEqual(pc["duracao"], pl["dur_saida"])
            self.assertEqual(pc["recorte"]["tipo"], "cobrir")
            self.assertIsNone(pc["proxy"])
            self.assertIsNotNone(previa.TABELAS.bytes(pc["cor"]))
        self.assertEqual(d["faltam"], ["take1.mp4", "take2.mp4"])
        self.assertEqual({pc["vinheta"] for pc in d["pecas"]}, {round(cor.LOOKS["dramatico"].vinheta, 4)})
        self.assertEqual(d["saida"], [180, 320])
        proxy.gerar(self.voo, "take2.mp4")
        d = previa.montar(self.voo, doc, None, com_marca=False, com_vinheta=False)
        self.assertEqual(d["faltam"], ["take1.mp4"])
        self.assertTrue(d["pecas"][1]["proxy"]["rel"].endswith("take2.mp4"))
        self.assertEqual(len(previa.TABELAS.bytes(d["pecas"][0]["cor"])), previa.TAM_TABELA ** 3 * 3)

    def test_rota_da_previa(self):
        import app

        self.triagem()
        projeto.salvar_rascunho(self.voo, "reels", self.doc())
        cli = app.app.test_client()
        fila = mock.Mock()
        with mock.patch.object(app, "_fila_proxies", return_value=fila):
            r = cli.get("/api/previa", query_string={"pasta": str(self.voo), "formato": "reels", "look": "quente",
                                                     "titulo": "Voo", "marca": "0", "vinheta": "0"})
        self.assertEqual(r.status_code, 200, r.get_json())
        d = r.get_json()
        fila.pedir.assert_called_once()
        self.assertEqual(fila.pedir.call_args.args[1], ["take1.mp4", "take2.mp4"])
        self.assertTrue(d["titulo"]["rel"].endswith(".png"))
        cor_ = cli.get("/api/previa/cor", query_string={"chave": d["pecas"][0]["cor"]})
        self.assertEqual(len(cor_.data), previa.TAM_TABELA ** 3 * 3)
        self.assertEqual(cli.get("/api/previa/cor", query_string={"chave": "x"}).status_code, 404)
        self.assertEqual(cli.get("/api/previa", query_string={"pasta": str(self.voo), "formato": "reels",
                                                              "look": "nao-existe"}).status_code, 422)

    # ------------------------------------------------------------------ conferência antes de gerar
    def test_conferencia_antes_aponta_os_planos(self):
        self.triagem(nunca=("c002",))
        doc = self.doc(cenas=("c001", "c001", "c002"))
        doc["planos"][2]["inicio_fonte"] = 4.5   # o take tem 5 s: falta meio segundo
        doc["duracao"] = montagem.FORMATOS["reels"].dur_max + 5   # passa do limite do formato
        conf = revisao.antes(self.voo, doc)
        ruins = {(c["tipo"], c["n"]) for c in conf if c["ok"] is False}
        self.assertEqual(ruins, {("repetida", 2), ("nunca", 3), ("curto", 3), ("duracao", None)})
        self.assertFalse(any(c["tipo"] == "geral" for c in conf))
        self.triagem()
        conf = revisao.antes(self.voo, self.doc(), titulo_txt="Um título de teste")
        self.assertEqual([c for c in conf if c["ok"] is False], [])
        self.assertIn(("titulo", True), {(c["tipo"], c["ok"]) for c in conf})
        self.assertIn(("geral", True), {(c["tipo"], c["ok"]) for c in conf})

    def test_titulo_grande_demais_e_avisado(self):
        self.triagem()
        conf = revisao.antes(self.voo, self.doc(), titulo_txt="Um título longo demais para caber " * 3)
        self.assertIn(("titulo", False), {(c["tipo"], c["ok"]) for c in conf})

    # ------------------------------------------------------------------ conferência depois de gerar
    def test_conferencia_depois_acha_preto_congelado_e_pico(self):
        ruim = self.dir / "ruim.mp4"
        _ffmpeg("-f", "lavfi", "-i", "testsrc2=s=180x320:r=30:d=1", "-f", "lavfi", "-i", "color=black:s=180x320:r=30:d=1",
                "-f", "lavfi", "-i", "testsrc2=s=180x320:r=30:d=0.04,tpad=stop_mode=clone:stop_duration=1.5",
                "-f", "lavfi", "-i", "testsrc2=s=180x320:r=30:d=1.5", "-f", "lavfi", "-i", "sine=f=440:d=5,volume=8",
                "-filter_complex", "[0:v][1:v][2:v][3:v]concat=n=4:v=1:a=0,format=yuv420p[v]", "-map", "[v]",
                "-map", "4:a", "-c:a", "aac", "-t", "5", ruim)
        conf = {c["tipo"]: c for c in revisao.depois(ruim, 5.0, (30, 1))}
        self.assertFalse(conf["preto"]["ok"], conf["preto"])
        self.assertFalse(conf["congelado"]["ok"], conf["congelado"])
        self.assertFalse(conf["pico"]["ok"], conf["pico"])
        self.assertTrue(conf["duracao"]["ok"])
        self.assertFalse(revisao.depois(ruim, 8.0, (30, 1))[0]["ok"])   # duração errada

    def test_video_gerado_traz_a_conferencia(self):
        self.triagem()
        doc = self.doc()
        with redirect_stdout(io.StringIO()):
            final = montagem.renderizar_montagem(self.voo, doc, None, com_marca=False, com_vinheta=False)
        j = projeto.ler_json(next(iter(montagem.montagens_do_voo(self.voo))) / "montagem.json")
        conf = {c["tipo"]: c["ok"] for c in j["conferencia"]}
        for tipo in ("duracao", "quadros", "volume", "pico", "preto", "congelado"):
            self.assertTrue(conf[tipo], (tipo, j["conferencia"]))
        self.assertLessEqual(revisao.medir_audio(final)["pico"], revisao.PICO_MAX + 0.05)

    def test_limitador_entra_quando_o_aac_estoura(self):
        medidas = iter([{"lufs": -14.0, "pico": -0.2}, {"lufs": -14.1, "pico": -1.3}])
        cmds = []
        real = subprocess.run

        def run(cmd, *a, **k):
            cmds.append(cmd)
            return real(cmd, *a, **k)
        with mock.patch.object(revisao, "medir_audio", side_effect=lambda arq: next(medidas)), \
                mock.patch.object(montagem.subprocess, "run", side_effect=run):
            r = montagem.audio_final(self.fontes / "musica.mp3", 1.0, 2.0, self.dir / "audio.m4a")
        filtros = [c[c.index("-af") + 1] for c in cmds if "-c:a" in c]
        self.assertEqual(len(filtros), 2)
        self.assertNotIn("alimiter", filtros[0])
        self.assertIn("alimiter", filtros[1])
        self.assertEqual(r["pico"], -1.3)
        self.assertLess(r["limitador_db"], revisao.PICO_MAX)


@unittest.skipUnless(TEM_FFMPEG, "sem ffmpeg")
class FilaDeProxies(unittest.TestCase):
    def test_gera_na_ordem_e_poda_os_mais_antigos(self):
        # `podar` olha todos os voos da pasta configurada: sem isolar, o teste apagava as versões leves de verdade
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(config, "pasta_voos", return_value=Path(tmp).resolve()):
            voo = Path(tmp).resolve() / "voo"
            voo.mkdir()
            for n in (1, 2):
                _ffmpeg("-f", "lavfi", "-i", f"testsrc2=s=180x320:d=2:r=30", "-pix_fmt", "yuv420p", voo / f"t{n}.mp4")
            fila = proxy.Fila(pausar=lambda: False)
            fila.pedir(voo, ["t1.mp4", "t2.mp4"])
            for _ in range(200):
                if fila.estado(voo, ["t1.mp4", "t2.mp4"])["faltam"] == 0:
                    break
                time.sleep(0.1)
            self.assertEqual(fila.estado(voo, ["t1.mp4", "t2.mp4"])["faltam"], 0)
            antigo = proxy.caminho(voo, "t1.mp4")
            import os
            os.utime(antigo, (time.time() - 3600, time.time() - 3600))
            tam = proxy.caminho(voo, "t2.mp4").stat().st_size
            proxy.podar(limite=tam + 1, extras=[voo])
            self.assertFalse(antigo.exists())
            self.assertTrue(proxy.caminho(voo, "t2.mp4").exists())


if __name__ == "__main__":
    unittest.main()
