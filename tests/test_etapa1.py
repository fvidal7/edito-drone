"""Etapa 1 do plano de ação: vídeo postado protegido, vídeos prontos achados depois de renomear ou mover, troca
com o arquivo aberto, plano curto, acentos, triagem ilegível e speed ramp. Os renders usam vídeos de teste
pequenos, num temporário."""
import io
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

from dronetools import midia, montagem, projeto, triagem, vertical, vista
from tests.test_storyboard import _cena, _ctx, _musica

TEM_FFMPEG = bool(shutil.which("ffmpeg"))


def _ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


@unittest.skipUnless(TEM_FFMPEG, "sem ffmpeg")
class Render(unittest.TestCase):
    """Gera vídeos de verdade (pequenos) num voo com acento no nome."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls.tmp.name).resolve()
        cls.fontes = cls.base / "fontes"
        cls.fontes.mkdir()
        for n in (1, 2):
            _ffmpeg("-f", "lavfi", "-i", f"testsrc2=s=180x320:d=5:r=30:alpha=255,hue=h={n * 90}", "-pix_fmt", "yuv420p",
                    cls.fontes / f"take{n}.mp4")
        _ffmpeg("-f", "lavfi", "-i", "sine=f=440:d=10", cls.fontes / "musica.mp3")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(dir=self.base))
        self.voo = self.dir / "Ilha Anchieta é"
        self.voo.mkdir()
        for f in self.fontes.glob("*.mp4"):
            shutil.copy(f, self.voo)
        self.prontos = self.dir / "prontos"
        pequeno = replace(montagem.FORMATOS["reels"], largura=180, altura=320)
        for p in (mock.patch.object(midia, "PASTA_FINAIS", self.prontos),
                  mock.patch.dict(montagem.FORMATOS, {"reels": pequeno})):
            p.start()
            self.addCleanup(p.stop)

    def doc(self, inicio=1.0):
        planos = [dict(n=n, cena=f"c00{n}", arquivo=f"take{n}.mp4", orientacao="vertical", nota=7.0,
                       inicio_fonte=inicio, dur_fonte=1.001, dur_saida=1.001, quadros=30,
                       inicio_saida=(n - 1) * 1.001, musica_inicio=float(n), velocidade="1x", batidas=2)
                  for n in (1, 2)]
        return {"versao": 2, "formato": "reels", "musica": str(self.fontes / "musica.mp3"), "bpm": 120.0,
                "musica_inicio": 1.0, "musica_fim": 3.0, "duracao": 2.002, "plano_min": 1.0, "plano_max": 2.0,
                "versao_montagem": 1, "opcoes": {}, "planos": planos}

    def gerar(self, doc):
        with redirect_stdout(io.StringIO()):
            return montagem.renderizar_montagem(self.voo, doc, None, com_marca=False, com_vinheta=False)

    def montagens(self):
        return {d.name: j for d, j in montagem.montagens_do_voo(self.voo).items()}

    def test_refazer_continua_por_cima(self):
        v1 = self.gerar(self.doc())
        self.assertEqual(self.gerar(self.doc()), v1)
        self.assertEqual(list(self.montagens()), ["musica"])

    def test_planos_do_capcut_so_se_pedir(self):
        self.gerar(self.doc())
        obra = self.voo / "_saida" / "reels" / "musica"
        self.assertEqual(sorted(f.name for f in obra.iterdir()),
                         [montagem.CAPA_BASE, montagem.CAPA_NORMAL, "storyboard.jpg"])
        with mock.patch.object(montagem.config, "carregar", return_value={**montagem.config.carregar(),
                                                                          "clipes_limpos": True}):
            self.gerar(self.doc())
        self.assertEqual(sorted(f.name for f in (obra / "clipes").iterdir()), ["01_c001.mp4", "02_c002.mp4"])
        self.gerar(self.doc())
        self.assertFalse((obra / "clipes").exists())

    def test_capa_sai_do_take_sem_titulo_nem_marca(self):
        """O quadro guardado para a capa vem limpo, com o recorte e a cor do vídeo, mesmo com título e marca nos planos."""
        Image.new("RGBA", (60, 60), (255, 0, 0, 255)).save(self.dir / "logo.png")
        puro = self.gerar(self.doc())                                             # o mesmo vídeo, sem nada por cima
        def do_video(p, d):
            return np.asarray(montagem._quadro_png(puro, p["inicio_saida"] + p["dur_saida"] / 2 + d / 30, 180), int)
        meios = {p["n"]: [do_video(p, d) for d in (0, -2, 2)] for p in self.doc()["planos"]}
        for com_linha in (True, False):
            with redirect_stdout(io.StringIO()), mock.patch.object(
                    montagem.marca, "configurada", return_value=montagem.marca.Marca(self.dir / "logo.png", "sup-dir", 0.3, 1.0)):
                video = montagem.renderizar_montagem(self.voo, self.doc(), None, "Paraty", com_vinheta=False, capa_linha=com_linha)
            obra = self.voo / "_saida" / "reels" / "musica"
            capa = projeto.ler_json(self.voo / "_edicao" / "reels" / "musica" / "montagem.json")["capa"]
            self.assertEqual((capa["limpo"], bool(capa.get("linha"))), (True, com_linha))
            with Image.open(obra / montagem.CAPA_BASE) as im:
                base = np.asarray(im.convert("RGB"), int)
            certo, antes, depois = (np.abs(base - q).mean() for q in meios[capa["plano"]])
            self.assertLess(certo, 4.5)
            self.assertLess(certo, 0.7 * min(antes, depois))                      # é o quadro do meio, não um vizinho
            with Image.open(obra / montagem.CAPA_NORMAL) as im:
                normal = np.asarray(im.convert("RGB"), int)
            vermelho = lambda a: int(((a[..., 0] > 200) & (a[..., 1:].max(-1) < 60)).sum())
            self.assertGreater(vermelho(normal), vermelho(base) + 1000)           # a marca só na capa com o título
            self.assertEqual([f.name for f in obra.glob("*.tmp*")], [])
            self.assertEqual((video.parent / f"{video.stem}_capa.jpg").read_bytes() == (obra / montagem.CAPA_NORMAL).read_bytes(),
                             not com_linha)

    def test_postado_nao_e_refeito(self):
        v1 = self.gerar(self.doc())
        original = v1.read_bytes()
        arq = next(montagem.montagens_do_voo(self.voo).__iter__()) / "montagem.json"
        j = projeto.ler_json(arq)
        j["postado"] = "2026-12-01T10:00:00"
        projeto.gravar_json(arq, j)
        doc = self.doc(inicio=2.0)
        v2 = self.gerar(doc)
        self.assertNotEqual(v2, v1)
        self.assertEqual(v1.read_bytes(), original)
        self.assertEqual(doc["versao_montagem"], 2)
        ms = self.montagens()
        self.assertEqual(ms["musica"]["postado"], "2026-12-01T10:00:00")
        self.assertEqual((ms["musica_v2"]["versao_montagem"], ms["musica_v2"]["final"]), (2, str(v2)))

    def test_acha_renomeado_em_subpasta_e_nao_refaz_por_cima(self):
        import app

        v1 = self.gerar(self.doc())
        novo = self.prontos / "Instagram" / "ilha ao pôr do sol.mp4"
        novo.parent.mkdir()
        shutil.copyfile(v1, novo)  # até a data mudou: só o identificador continua igual
        os.remove(v1)
        finais = app._finais(self.voo)
        self.assertEqual([(f["nome"], f["versao"]) for f in finais], [(novo.name, 1)])
        self.assertTrue(finais[0]["capa"])  # a capa ficou no lugar antigo
        shutil.rmtree(self.voo / "_saida")  # e apagar a _saida não muda nada disso
        self.assertEqual([(f["nome"], f["versao"]) for f in app._finais(self.voo)], [(novo.name, 1)])
        original = novo.read_bytes()
        doc = self.doc(inicio=2.0)
        self.gerar(doc)
        self.assertEqual(doc["versao_montagem"], 2)
        self.assertEqual(novo.read_bytes(), original)
        self.assertEqual({f["versao"] for f in app._finais(self.voo)}, {1, 2})

    def test_video_aberto_sai_como_outra_versao(self):
        v1 = self.gerar(self.doc())
        original = v1.read_bytes()
        id1 = self.montagens()["musica"]["id"]
        doc = self.doc(inicio=2.0)
        with v1.open("rb"), mock.patch("time.sleep"):  # o Windows não deixa trocar um arquivo aberto
            v2 = self.gerar(doc)
        if os.name != "nt":
            return
        self.assertNotEqual(v2, v1)
        self.assertEqual(v1.read_bytes(), original)
        ms = self.montagens()
        self.assertEqual(ms["musica"]["id"], id1)  # a pasta da versão antiga continua sendo a dela
        self.assertEqual((ms["musica_v2"]["final"], doc["versao_montagem"]), (str(v2), 2))
        self.assertEqual([d.name for d in (self.voo / "_saida" / "reels").iterdir() if ".tmp" in d.name], [])

    def test_apagar_video_aberto_avisa(self):
        import app

        v1 = self.gerar(self.doc())
        cli = app.app.test_client()
        corpo = {"pasta": str(self.voo), "nome": v1.name}
        if os.name == "nt":
            with v1.open("rb"), mock.patch("time.sleep"):
                r = cli.post("/api/final/apagar", json=corpo)
            self.assertEqual(r.status_code, 409)
            self.assertIn("aberto", r.get_json()["erro"])
            self.assertEqual(list(self.montagens()), ["musica"])  # nada foi apagado pela metade
        self.assertEqual(cli.post("/api/final/apagar", json=corpo).status_code, 200)

    def test_plano_que_passa_do_fim_do_arquivo_e_erro(self):
        doc = self.doc()
        doc["planos"][1]["inicio_fonte"] = 4.5  # o take tem 5 s: falta meio segundo
        with self.assertRaises(midia.ErroMidia) as e:
            self.gerar(doc)
        self.assertIn("plano 2 (c002)", str(e.exception))
        self.assertFalse(any(self.prontos.glob("*.mp4")))

    def test_plano_que_encosta_no_fim_completa(self):
        doc = self.doc()
        doc["planos"][1]["inicio_fonte"] = 4.05
        self.assertTrue(self.gerar(doc).exists())

    def test_miniaturas_com_acento(self):
        info = midia.probe(self.voo / "take1.mp4")
        cache = self.voo / "_saida" / "triagem" / "cache"
        triagem.analisar(info, cache, "cpu", 27.0, False)
        nomes = sorted(f.name for f in (cache / "take1").glob("*.jpg"))
        self.assertGreaterEqual(len(nomes), 5)
        self.assertIsNotNone(vista.histograma(cache / "take1" / nomes[0]))
        with mock.patch.object(midia, "ler_frames", side_effect=AssertionError("decodificou de novo")):
            self.assertGreaterEqual(len(vertical._quadros_da_cena(cache, info, 1.0, 4.0)), 3)
        shutil.rmtree(cache / "take1")  # voo triado antes da correção: medições em cache, sem miniaturas
        self.assertTrue(triagem.analisar(info, cache, "cpu", 27.0, False)["do_cache"])
        self.assertEqual(sorted(f.name for f in (cache / "take1").glob("*.jpg")), nomes)


@unittest.skipUnless(TEM_FFMPEG, "sem ffmpeg")
class VideosAntigos(unittest.TestCase):
    """Sem identificador, vale a data do render e a duração."""

    def test_acha_pela_data_e_pela_duracao(self):
        from dronetools import finais

        with tempfile.TemporaryDirectory() as d:
            base = Path(d).resolve()
            prontos = base / "prontos" / "paraty"
            prontos.mkdir(parents=True)
            agora = time.time() - 5000
            for nome, dur, dt in (("certo.mp4", 3, 6), ("outra duração.mp4", 4, 1), ("outro dia.mp4", 3, 900)):
                _ffmpeg("-f", "lavfi", "-i", f"color=s=64x64:d={dur}:r=30", "-pix_fmt", "yuv420p", prontos / nome)
                os.utime(prontos / nome, (agora + dt, agora + dt))
            v = base / "v1"
            v.mkdir()
            j = {"final": str(base / "prontos" / "voo_x.mp4"), "duracao": 3.0,
                 "renderizado_em": datetime.fromtimestamp(agora).isoformat(timespec="seconds")}
            with mock.patch.object(midia, "PASTA_FINAIS", base / "prontos"):
                self.assertEqual(finais.localizar({v: j}), {v: prontos / "certo.mp4"})
                # com identificador, só ele serve
                self.assertEqual(finais.localizar({v: {**j, "id": "abc"}}), {})


class TriagemIlegivel(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pasta = Path(self.tmp.name).resolve()
        self.arq = projeto.arq_triagem(self.pasta)
        self.arq.parent.mkdir(parents=True)
        self.arq.write_text('{"cenas": [{"id": "c0', encoding="utf-8")

    def copia(self):
        doc = {"cenas": [_cena("c001", "a.mp4", 0.0, 5.0)], "resumo": {}}
        self.arq.with_name("triagem.anterior.json").write_text(json.dumps(doc), encoding="utf-8")

    def test_usa_a_copia_e_avisa(self):
        self.copia()
        avisos = []
        self.assertEqual(projeto.ler_triagem(self.pasta, avisos)["cenas"][0]["id"], "c001")
        self.assertEqual(len(avisos), 1)
        self.assertEqual(len(projeto.carregar_triagem(self.pasta)["cenas"]), 1)

    def test_sem_copia_explica(self):
        with self.assertRaises(midia.ErroMidia):
            projeto.carregar_triagem(self.pasta)

    def test_gravar_por_cima_guarda_a_ilegivel(self):
        self.copia()
        projeto.salvar_triagem(self.pasta, projeto.ler_triagem(self.pasta))
        self.assertTrue(projeto.triagem_valida(projeto.ler_json(self.arq)))
        self.assertTrue(self.arq.with_name("triagem.ilegivel.json").exists())


class SpeedRamp(unittest.TestCase):
    """Num voo em que nada fica abaixo de 1%/s, as cenas mais calmas ainda ganham a rampa."""

    def _montar(self, velocidades, **op):
        cenas = [_cena(f"c{k:03d}", f"DJI_{k:04d}_D.MP4", 1.0, 14.0, nota=8.0, energia=0.2 if v < 4 else 0.7)
                 for k, v in enumerate(velocidades, 1)]
        for c, v in zip(cenas, velocidades):
            c["metricas"]["velocidade_pct_s"] = v
        with tempfile.TemporaryDirectory() as d:
            pasta = Path(d).resolve()
            arq = projeto.arq_triagem(pasta)
            arq.parent.mkdir(parents=True)
            tri = {"cenas": cenas, "arquivos": [{"arquivo": c["arquivo"], "duracao": 60.0} for c in cenas]}
            arq.write_text(json.dumps(tri), encoding="utf-8")
            musica = pasta / "x.mp3"
            musica.write_bytes(b"0")
            with mock.patch.object(montagem.ritmo, "analisar", return_value=_musica()):
                return montagem.montar_plano(pasta, "reels", musica, 20.0, 8.0, **op)

    def test_aplica_nas_mais_calmas_e_diz_quantos(self):
        doc = self._montar([2.3, 2.5, 2.8, 5, 6, 7, 8, 9], rampa=2.0)
        com = [p for p in doc["planos"] if p["rampa"] > 1]
        self.assertTrue(com)
        self.assertLessEqual({p["cena"] for p in com}, {"c001", "c002", "c003"})
        self.assertIn(f"speed ramp em {len(com)} plano", montagem.resumo_plano(doc))

    def test_diz_quando_nenhuma_serve(self):
        doc = self._montar([20, 25, 30, 35, 40, 45], rampa=2.0)
        self.assertFalse([p for p in doc["planos"] if p["rampa"] > 1])
        self.assertIn("nenhuma cena lenta", montagem.resumo_plano(doc))

    def test_sem_rampa_nao_fala_dela(self):
        self.assertNotIn("speed ramp", montagem.resumo_plano(self._montar([2, 3, 20, 25, 30])))

    def test_storyboard_antigo_mantem_o_limite_dele(self):
        ctx = _ctx(tempfile.gettempdir(), [_cena("c001", "a.mp4", 0.0, 12.0, energia=0.2)])
        p = {"cena": "c001", "arquivo": "a.mp4", "dur_saida": 2.0, "inicio_fonte": 1.0}
        montagem._encaixar(ctx, {"opcoes": {"rampa": 2.0, "lento": 1.0}, "planos": [p]}, p, ctx.cenas[0], True)
        self.assertEqual(p["rampa"], 1.0)

    def test_limite_fica_numa_faixa_razoavel(self):
        def lim(*vs):
            return montagem.limite_lento([{"metricas": {"velocidade_pct_s": v}} for v in vs])
        self.assertEqual((lim(), lim(0.1, 0.2), lim(30, 40)), (1.0, 1.0, 5.0))
        self.assertAlmostEqual(lim(*np.linspace(2, 5, 11)), 2.9, places=2)


if __name__ == "__main__":
    unittest.main()
