"""Fase E: configurações, perfil de cor (D-Log M/HLG), balanço de branco, marca d'água, vinheta, presets,
zonas seguras, modelos de título, capa e local pelo GPS."""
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

from dronetools import config, cor, cor_preview, local, marca, midia, montagem, perfil_cor, titulo

TEM_FFMPEG = bool(shutil.which("ffmpeg"))


class ComConfigTemporaria(unittest.TestCase):
    """Cada teste com um config.json próprio (nunca o de verdade, em %APPDATA%)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self._env = mock.patch.dict(os.environ, {"EDITO_CONFIG": str(self.tmp / "config.json")})
        self._env.start()
        config._cache = None

    def tearDown(self):
        self._env.stop()
        config._cache = None
        shutil.rmtree(self.tmp, ignore_errors=True)


class Config(ComConfigTemporaria):
    def test_padroes_sem_arquivo(self):
        c = config.carregar()
        self.assertEqual(c["marca"]["posicao"], "sup-dir")
        self.assertFalse(c["clipes_limpos"])  # planos soltos para o CapCut: só se você ligar
        self.assertFalse((self.tmp / "config.json").exists())

    def test_salvar_mescla_valida_e_ignora_desconhecidas(self):
        config.salvar({"marca": {"arquivo": "C:/x/logo.png", "tamanho": 5, "posicao": "meio-do-nada", "lixo": 1},
                       "clipes_limpos": True, "chave_nova": "x", "vinheta": {"max_s": 0.1}})
        c = config.carregar()
        self.assertEqual(c["marca"]["arquivo"], "C:/x/logo.png")
        self.assertEqual(c["marca"]["tamanho"], 0.6)        # teto
        self.assertEqual(c["marca"]["posicao"], "sup-dir")  # posição inválida volta ao padrão
        self.assertEqual(c["marca"]["opacidade"], config.PADRAO["marca"]["opacidade"])  # não mexeu: mantém
        self.assertNotIn("lixo", c["marca"])
        self.assertNotIn("chave_nova", c)
        self.assertTrue(c["clipes_limpos"])
        self.assertEqual(c["vinheta"]["max_s"], 1.0)
        self.assertEqual(json.loads((self.tmp / "config.json").read_text(encoding="utf-8"))["marca"]["tamanho"], 0.6)

    def test_variaveis_antigas_tem_prioridade(self):
        config.salvar({"pasta_luts": str(self.tmp / "luts_cfg")})
        self.assertEqual(config.pasta_luts(), self.tmp / "luts_cfg")
        with mock.patch.dict(os.environ, {"DRONE_LUTS": str(self.tmp / "env")}):
            self.assertEqual(config.pasta_luts(), self.tmp / "env")
            self.assertEqual(cor.pasta_luts(), self.tmp / "env")


class BalancoBranco(unittest.TestCase):
    def test_6500k_e_branco_neutro(self):
        r, g, b = cor.branco_kelvin(6504)
        self.assertAlmostEqual(r, 1.0, delta=0.01)
        self.assertAlmostEqual(b, 1.0, delta=0.01)
        self.assertGreater(cor.branco_kelvin(3200)[0], cor.branco_kelvin(5600)[0])  # luz quente: mais vermelho

    def test_sentido_da_correcao(self):
        # balanço da câmera acima do voo = imagem esquentada demais -> esfria (azul sobe, vermelho desce)
        r, g, b = cor.ganhos_kelvin(9000, 5600)
        self.assertGreater(b, 1.0)
        self.assertLess(r, 1.0)
        r, g, b = cor.ganhos_kelvin(4500, 5600)
        self.assertGreater(r, 1.0)
        self.assertLess(b, 1.0)
        self.assertTrue(cor.neutro(cor.ganhos_kelvin(5600, 5600)))
        for k in (2000, 15000):  # extremos ficam no limite
            self.assertTrue(all(cor.LIMITE_GANHO[0] <= v <= cor.LIMITE_GANHO[1] for v in cor.ganhos_kelvin(k, 5600)))

    def test_por_cena_pela_telemetria(self):
        def cena(i, k, sel=True):
            return {"id": i, "arquivo": "a.mp4", "inicio": 0, "fim": 5, "selecionada": sel,
                    "metricas": {"kelvin": k, "brilho": 120}}
        cenas = [cena("c1", 5500), cena("c2", 5600), cena("c3", 5650), cena("c4", 8500), cena("c5", 4800, False)]
        wb = cor_preview.balanco_branco(cenas)
        self.assertNotIn("c2", wb)  # está na mediana
        self.assertNotIn("c3", wb)  # a menos de 150 K: não mexe
        self.assertGreater(wb["c4"][2], 1.0)  # quente demais -> mais azul
        self.assertGreater(wb["c5"][0], 1.0)  # descartada também recebe (pode entrar num recorte)

    def test_sem_telemetria_nem_miniaturas_nao_mexe(self):
        cenas = [{"id": "c1", "arquivo": "a.mp4", "inicio": 0, "fim": 5, "selecionada": True, "metricas": {}}]
        self.assertEqual(cor_preview.balanco_branco(cenas), {})

    def test_pelo_cinza_das_miniaturas(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            for nome, tom in (("a", (128, 128, 128)), ("b", (130, 128, 126)), ("c", (127, 128, 129)), ("d", (140, 128, 112))):
                d = tmp / nome
                d.mkdir()
                for s in range(3):
                    Image.new("RGB", (64, 36), tom).save(d / f"{s:04d}.jpg")
            cenas = [{"id": n, "arquivo": f"{n}.mp4", "inicio": 0, "fim": 2, "selecionada": True, "metricas": {}}
                     for n in "abcd"]
            wb = cor_preview.balanco_branco(cenas, tmp)
            self.assertIn("d", wb)  # a cena alaranjada é puxada para o cinza do voo
            self.assertLess(wb["d"][0], 1.0)
            self.assertGreater(wb["d"][2], 1.0)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class CadeiaCor(unittest.TestCase):
    def test_atalho_sem_nada_em_rgb(self):
        self.assertEqual(cor.cadeia_cor(None, 1.0, "yuv420p"), "format=yuv420p")
        self.assertEqual(cor.cadeia_cor(None, 1.1, "yuv420p"), "eq=gamma=1.1,format=yuv420p")

    def test_conversao_vem_antes_do_look_e_wb_em_rgb(self):
        s = cor.cadeia_cor(cor.Tratamento("natural"), 1.05, "yuv420p10le", "CONVERSAO", (1.02, 1.0, 0.97))
        self.assertTrue(s.startswith("CONVERSAO,"))
        self.assertLess(s.index("CONVERSAO"), s.index("eq="))
        self.assertIn("colorchannelmixer=rr=1.02:gg=1:bb=0.97", s)
        self.assertTrue(s.endswith("format=yuv420p10le"))

    def test_assinatura_muda_com_wb(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            (tmp / "a.mp4").write_bytes(b"x")
            p = montagem.Plano(1, "c1", "a.mp4", "horizontal", 8, 0, 2, 2, 60, 0, 0, "1x")
            fmt = montagem.FORMATOS["reels"]
            enc = ("libx264", [], "yuv420p")
            a = montagem.assinatura(tmp, p, fmt, None, None, enc, None, None)
            p.wb = [1.0, 1.0, 1.0]
            self.assertEqual(a, montagem.assinatura(tmp, p, fmt, None, None, enc, None, None))  # neutro: mesma
            p.wb = [1.03, 1.0, 0.95]
            self.assertNotEqual(a, montagem.assinatura(tmp, p, fmt, None, None, enc, None, None))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def _info(pix="yuv420p", transfer="bt709", caminho=Path("x.mp4")):
    return midia.InfoVideo(caminho, 3840, 2160, 29.97, 10, 0, "hevc", pix, transfer)


class PerfilCor(unittest.TestCase):
    def test_deteccao_sem_decodificar(self):
        with mock.patch.object(perfil_cor, "medir", side_effect=AssertionError("não devia medir")):
            self.assertEqual(perfil_cor.detectar(_info())[0], "normal")
            self.assertEqual(perfil_cor.detectar(_info("yuv420p10le", "arib-std-b67"))[0], "hlg")

    def test_dez_bits(self):
        with mock.patch.object(perfil_cor, "medir", return_value={"p1": 0.12, "p99": 0.62, "sat": 0.05}):
            self.assertEqual(perfil_cor.detectar(_info("yuv420p10le"))[0], "dlogm")
        with mock.patch.object(perfil_cor, "medir", return_value={"p1": 0.01, "p99": 0.97, "sat": 0.2}):
            self.assertEqual(perfil_cor.detectar(_info("yuv420p10le"))[0], "normal")

    def test_forcado_no_voo_e_filtros(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            (tmp / midia.PASTA_SAIDA).mkdir()
            (tmp / midia.PASTA_SAIDA / "projeto.json").write_text('{"perfil_cor": "hlg"}', encoding="utf-8")
            self.assertEqual(perfil_cor.de(_info(caminho=tmp / "a.mp4")), "hlg")
            self.assertIsNone(perfil_cor.filtro_709("normal"))
            self.assertIn("tonemap=tonemap=mobius", perfil_cor.filtro_709("hlg"))
            lut = tmp / "DJI Mini 4 Pro D-Log M to Rec.709 V1._.cube"
            lut.write_text("LUT_3D_SIZE 2\n" + "0 0 0\n" * 8)
            with mock.patch.object(config, "pasta_luts", return_value=tmp), \
                    mock.patch.object(config, "carregar", return_value={**config.PADRAO}):
                self.assertEqual(perfil_cor.lut_dlogm(), lut)
                f = perfil_cor.filtro_709("dlogm", tmp / "luts")
            self.assertIn("lut3d=file=", f)
            self.assertIn("dji-mini-4-pro-d-log-m-to-rec-709-v1.cube", f)  # copiada com nome simples
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_sem_lut_dlogm_explica(self):
        with mock.patch.object(perfil_cor, "lut_dlogm", return_value=None):
            with self.assertRaises(midia.ErroMidia) as e:
                perfil_cor.filtro_709("dlogm")
        self.assertIn("LUT oficial", str(e.exception))


class Titulo(unittest.TestCase):
    def test_modelos_dentro_da_zona_segura(self):
        for w, h in ((1080, 1920), (1080, 1350), (1080, 1080), (1920, 1080), (3840, 2160)):
            x0, y0, x1, y1 = titulo.zona_segura(w, h)
            for modelo in [m for m in titulo.MODELOS if m != "aviao"]:   # o avião é desenhado: tests/test_legenda.py
                linhas = titulo.layout(modelo, w, h, "Saquarema · Região dos Lagos do Rio", "pôr do sol na lagoa")
                self.assertEqual([ln.campo for ln in linhas], ["titulo", "subtitulo"])
                for ln in linhas:
                    larg = titulo._medir(ln.fonte, ln.tam, ln.texto)
                    self.assertLessEqual(larg, x1 - x0 + 2, (modelo, w, h))  # cabe na largura útil
                    self.assertGreaterEqual(ln.y, y0, (modelo, w, h, ln))
                    self.assertLessEqual(ln.y + ln.tam, y1 + 2, (modelo, w, h, ln))

    def test_cinema_maiusculas_espacadas(self):
        ln = titulo.layout("cinema", 1080, 1920, "Saquarema")[0]
        self.assertEqual(ln.texto, titulo.ESPACO_FINO.join("SAQUAREMA"))
        self.assertIsNone(ln.x)

    def test_drawtext_so_na_janela(self):
        linhas = titulo.layout("legenda", 1080, 1920, "A", "b")
        arqs = {"titulo": Path("t.txt"), "subtitulo": Path("s.txt")}
        esc = lambda p: f"'{p}'"
        self.assertEqual(titulo.drawtext("legenda", linhas, arqs, 10.0, 2.0, esc), [])
        f = titulo.drawtext("legenda", linhas, arqs, 0.0, 2.0, esc)
        self.assertEqual(len(f), 2)
        self.assertIn("box=1", f[0])

    def test_capa_desenha(self):
        img = Image.new("RGB", (540, 960), (40, 80, 120))
        out = titulo.desenhar(img, "minimo", "Saquarema", "RJ")
        self.assertEqual(out.size, img.size)
        self.assertGreater(np.asarray(out).max(), 200)  # texto branco apareceu


class Marca(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_preto_vira_transparente(self):
        a = np.zeros((100, 400, 3), np.uint8)
        a[40:60, 50:350] = 128  # texto cinza sobre preto (como o WATERMARK INSTA)
        Image.fromarray(a).save(self.tmp / "wm.png")
        png = marca.preparar(self.tmp / "wm.png", self.tmp / "out")
        im = np.asarray(Image.open(png))
        self.assertEqual(im.shape[2], 4)
        self.assertLess(im.shape[0], 40)  # recortado no conteúdo
        miolo = im[im.shape[0] // 2, im.shape[1] // 2]
        self.assertGreater(miolo[0], 240)  # cinza vira branco translúcido
        self.assertTrue(80 < miolo[3] < 160)
        self.assertEqual(marca.preparar(self.tmp / "wm.png", self.tmp / "out"), png)  # em cache

    def test_fundo_claro_do_logo_some(self):
        a = np.zeros((200, 200, 4), np.uint8)
        a[30:170, 30:170] = (250, 250, 250, 255)   # quadrado claro opaco em volta do logo
        a[80:120, 80:120] = (20, 90, 200, 255)     # o desenho
        Image.fromarray(a, "RGBA").save(self.tmp / "logo.png")
        im = np.asarray(Image.open(marca.preparar(self.tmp / "logo.png", self.tmp / "out")))
        self.assertLess(im.shape[0], 60)  # sobrou só o desenho
        self.assertEqual(im[im.shape[0] // 2, im.shape[1] // 2][3], 255)

    def test_geometria_na_zona_segura(self):
        Image.new("RGBA", (100, 100), (255, 0, 0, 255)).save(self.tmp / "q.png")
        m = marca.Marca(self.tmp / "q.png", "inf-dir", 0.16, 0.7)
        x, y, w, h = marca.geometria(m, 1080, 1920)
        self.assertEqual(w, 172)
        self.assertLessEqual(x + w, 1080 * (1 - titulo.ZONA_916["botoes"]) + 1)  # fora da coluna de botões
        self.assertLessEqual(y + h, 1920 * (1 - titulo.ZONA_916["base"]) + 1)
        m.posicao = "sup-esq"
        x, y, w, h = marca.geometria(m, 3840, 2160)
        self.assertEqual((x, y), (round(0.035 * 2160), round(0.035 * 2160)))
        f = marca.filtro(m, 1080, 1920, cor.escapar_caminho)
        self.assertTrue(f.startswith("[mb"))
        self.assertIn("overlay=", f)

    @unittest.skipUnless(TEM_FFMPEG, "sem ffmpeg")
    def test_overlay_no_ffmpeg(self):
        Image.new("RGBA", (64, 64), (255, 255, 255, 255)).save(self.tmp / "q.png")
        m = marca.Marca(self.tmp / "q.png", "sup-esq", 0.2, 1.0)
        vf = "format=yuv420p" + marca.filtro(m, 320, 180, cor.escapar_caminho) + ",format=yuv420p"
        r = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=320x180:d=0.1", "-vf", vf,
                            "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr[-300:])
        img = np.frombuffer(r.stdout, np.uint8).reshape(180, 320)
        x, y, w, h = marca.geometria(m, 320, 180)
        self.assertGreater(img[y + h // 2, x + w // 2], 200)  # o logo branco está lá
        self.assertLess(img[170, 300], 30)


@unittest.skipUnless(TEM_FFMPEG, "sem ffmpeg")
class AudioComVinheta(unittest.TestCase):
    def test_duracao_e_inicio_antes_da_musica(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            mus = tmp / "m.wav"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=440:d=12", str(mus)], check=True)
            dst = tmp / "a.m4a"
            # abertura de 2 s com o trecho começando em 1 s: 1 s de silêncio antes da música
            montagem.audio_final(mus, 1.0, 6.0, dst, antes=2.0, depois=3.0)
            dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                                        "csv=p=0", str(dst)], capture_output=True, text=True).stdout)
            self.assertAlmostEqual(dur, 11.0, delta=0.1)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


    def test_mp3_com_capa_embutida(self):
        """A capa do MP3 é uma faixa de vídeo: sem -vn o ffmpeg tentava gravá-la no áudio e falhava."""
        with tempfile.TemporaryDirectory() as d:
            mus, dst = Path(d) / "com_capa.mp3", Path(d) / "a.m4a"
            som, capa = Path(d) / "som.mp3", Path(d) / "capa.jpg"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=440:d=12", str(som)], check=True)
            Image.new("RGB", (360, 360), "red").save(capa)
            subprocess.run(["ffmpeg", "-v", "error", "-i", str(som), "-i", str(capa), "-map", "0:a", "-map", "1:v",
                            "-c", "copy", "-disposition:v", "attached_pic", str(mus)], check=True)
            for depois in (0.0, 2.0):
                montagem.audio_final(mus, 1.0, 4.0, dst, depois=depois)
                r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type:format=duration", "-of",
                                    "json", str(dst)], capture_output=True, text=True, check=True)
                r = json.loads(r.stdout)
                self.assertEqual([s["codec_type"] for s in r["streams"]], ["audio"])
                self.assertAlmostEqual(float(r["format"]["duration"]), 4.0 + depois, delta=0.1)


class VinhetaPorFormato(ComConfigTemporaria):
    """Um arquivo só nas Configurações; ao lado dele, versões com o final do formato (_9x16, _4x5, _1x1, _16x9)."""

    def _arquivo(self, nome):
        Image.new("RGB", (16, 16), "navy").save(self.tmp / nome)
        return self.tmp / nome

    def _usada(self, formato):
        f = montagem.FORMATOS[formato]
        return marca.configuradas((30000, 1001), f.largura, f.altura)["encerramento"].arquivo.name

    def test_cada_formato_usa_a_sua(self):
        arq = self._arquivo("fim_9x16.png")
        for n in ("fim_4x5.png", "fim_1x1.png", "fim_16x9.png"):
            self._arquivo(n)
        config.salvar({"vinheta": {"encerramento": str(arq)}})
        self.assertEqual({k: self._usada(k) for k in montagem.FORMATOS},
                         {"reels": "fim_9x16.png", "feed45": "fim_4x5.png", "quadrado": "fim_1x1.png",
                          "youtube": "fim_16x9.png", "youtube1080": "fim_16x9.png"})
        self.assertEqual(marca.formatos_proprios(arq), ["9:16", "4:5", "1:1", "16:9"])

    def test_sem_versao_do_formato_fica_a_configurada(self):
        arq = self._arquivo("fim_9x16.png")
        config.salvar({"vinheta": {"encerramento": str(arq)}})
        self.assertEqual({self._usada(k) for k in montagem.FORMATOS}, {"fim_9x16.png"})
        self.assertEqual(marca.formatos_proprios(arq), ["9:16"])

    def test_nome_sem_final(self):
        arq = self._arquivo("logo.png")
        self._arquivo("logo_1x1.png")
        self._arquivo("outro_4x5.png")          # de outra vinheta: não conta
        config.salvar({"vinheta": {"encerramento": str(arq)}})
        self.assertEqual(self._usada("quadrado"), "logo_1x1.png")
        self.assertEqual(self._usada("feed45"), "logo.png")
        self.assertEqual(marca.formatos_proprios(arq), ["1:1"])
        self.assertEqual(marca.formatos_proprios(None), [])


class Presets(unittest.TestCase):
    def test_formatos(self):
        F = montagem.FORMATOS
        self.assertEqual((F["feed45"].largura, F["feed45"].altura), (1080, 1350))
        self.assertTrue(F["feed45"].recortado and F["quadrado"].recortado and F["reels"].recortado)
        self.assertFalse(F["youtube"].recortado)
        self.assertEqual(F["reels"].dur_max, 180)  # Reels/Shorts/TikTok: até 3 min
        self.assertEqual(set(montagem.ROTULOS), set(F))

    def test_recorte_na_proporcao_do_formato(self):
        from dronetools import vertical
        info = midia.InfoVideo(Path("x.mp4"), 3840, 2160, 30, 10, 0, "hevc", "yuv420p", "bt709")
        _, vf = vertical.filtro_vertical(info, {"x": 0.5}, 0, "cpu", None, "yuv420p", (1080, 1350))
        self.assertIn("crop=w=1728:h=2160", vf)  # 4:5 da altura do 4K
        _, vf = vertical.filtro_vertical(info, {"x": 0.5}, 0, "cpu", None, "yuv420p", (1080, 1920))
        self.assertIn("crop=w=1216:h=2160", vf)

    def test_capa_nao_e_o_ultimo_plano(self):
        planos = [montagem.Plano(k, f"c{k}", "a.mp4", "horizontal", nota, 0, 2, 2, 60, 2 * k, 0, "1x")
                  for k, nota in enumerate((9.0, 7.5, 9.9), 1)]
        self.assertEqual(montagem.plano_da_capa(planos, []), 0)  # o último (escurece) fica de fora
        # com título, evita o plano que está debaixo dele
        self.assertEqual(montagem.plano_da_capa(planos, [], evitar_ate=3.0), 1)


@unittest.skipUnless(TEM_FFMPEG, "sem ffmpeg")
class CapaSemPlanosLimpos(unittest.TestCase):
    def test_capa_do_video_final_depois_do_titulo(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            video = tmp / "v.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=540x676:d=8:r=30",
                            "-pix_fmt", "yuv420p", str(video)], check=True)
            planos = [montagem.Plano(k, f"c{k}", "a.mp4", "horizontal", 8.0, 0, 4, 4, 120, 4 * (k - 1), 0, "1x")
                      for k in (1, 2)]
            fmt = montagem.FORMATOS["feed45"]
            tit = montagem.Titulo("Saquarema", None, "cinema")
            info = montagem.capa_inteligente(planos, [], fmt, video, {}, tit, None, 0.0, tmp / "capa.jpg")
            self.assertEqual(info["limpo"], False)
            w, h = Image.open(tmp / "capa.jpg").size
            self.assertEqual(w, 1080)
            self.assertAlmostEqual(h, 1350, delta=2)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class Local(unittest.TestCase):
    def test_mais_proximo_e_formato_ibge(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            arq = tmp / "m.csv"
            arq.write_text("codigo_ibge,nome,latitude,longitude,capital,codigo_uf\n"
                           "3305505,Saquarema,-22.9292,-42.5099,0,33\n3300209,Araruama,-22.8697,-42.3431,0,33\n"
                           "3304557,Rio de Janeiro,-22.9129,-43.2003,1,33\n", encoding="utf-8")
            lista = local.base(arq)
            self.assertEqual(len(lista), 3)
            r = local.mais_proximo(-22.93, -42.49, lista)
            self.assertEqual(r["titulo"], "Saquarema · RJ")
            self.assertLess(r["distancia_km"], 3)
            self.assertIsNone(local.mais_proximo(0, 0, []))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class Interface(unittest.TestCase):
    def test_argumentos_novos(self):
        import app
        a = app._montar_args("reels", {"do_storyboard": True, "modelo_titulo": "cinema", "marca": False,
                                       "vinheta": True, "destino": "feed45", "titulo": "X"})
        self.assertIn("--destino", a)
        self.assertEqual(a[a.index("--destino") + 1], "feed45")
        self.assertEqual(a[a.index("--modelo-titulo") + 1], "cinema")
        self.assertIn("--sem-marca", a)
        self.assertNotIn("--sem-vinheta", a)
        a = app._montar_args("reels", {"destino": "../x", "modelo_titulo": "rm -rf"})
        self.assertNotIn("--destino", a)
        self.assertNotIn("--modelo-titulo", a)


if __name__ == "__main__":
    unittest.main()
