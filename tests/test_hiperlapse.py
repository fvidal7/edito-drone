"""Etapa 6: a pasta de fotos de um hiperlapse da DJI vira um take do voo (estável, sem cintilação, fluido)."""
import io
import math
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np
from PIL import Image

import app as interface
from dronetools import espaco, hiperlapse, midia, montagem, projeto, proxy, telemetria, triagem
from tests.test_basicos import _dados_v2, _info, _telemetria

TEM_FFMPEG = shutil.which("ffmpeg") is not None
W, H = 640, 480


def _xmp(**campos) -> bytes:
    attrs = " ".join(f'drone-dji:{k}="{v}"' for k, v in campos.items())
    return (b"http://ns.adobe.com/xap/1.0/\x00" + f'<x:xmpmeta><rdf:RDF><rdf:Description {attrs}/>'
            f'</rdf:RDF></x:xmpmeta>'.encode())


def _jpg(arq: Path, img: np.ndarray, t_exp: float = 1 / 100, iso: int = 100, hora: str = "2026:12:20 17:40:16",
         **xmp) -> None:
    """JPG com o EXIF de exposição e o XMP da DJI, como os do Mini 4 Pro."""
    pil = Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
    ex = Image.Exif()
    ex[0x0110] = "FC8482"
    sub = ex.get_ifd(0x8769)
    sub[0x829A] = t_exp
    sub[0x8827] = iso
    sub[0x829D] = 1.7
    sub[0x9003] = hora
    sub[0xA405] = 24
    buf = io.BytesIO()
    pil.save(buf, "JPEG", quality=92, exif=ex)
    b = buf.getvalue()
    seg = _xmp(ProductName="DJI Mini 4 Pro", **xmp)
    arq.write_bytes(b[:2] + b"\xff\xe1" + (len(seg) + 2).to_bytes(2, "big") + seg + b[2:])


def _cena(seed: int = 0) -> np.ndarray:
    """Céu liso em cima, chão com textura embaixo (onde a estabilização mede), maior que o quadro para deslocar."""
    rng = np.random.default_rng(seed)
    chao = cv2.GaussianBlur(rng.integers(0, 255, (H + 40, W + 40, 3), dtype=np.uint8), (0, 0), 2.0)
    chao = cv2.normalize(chao, None, 30, 220, cv2.NORM_MINMAX)
    img = chao.copy()
    img[: (H + 40) // 3] = (200, 170, 140)
    return img


def _hiperlapse(pasta: Path, nome: str = "001_0001", n: int = 12, tremor: float = 3.0, degrau_em: int | None = None,
                raio_em: int | None = None, seed: int = 1) -> Path:
    """Pasta de fotos com tremor de alguns px, um degrau de exposição (a câmera muda o obturador) e um raio."""
    d = pasta / nome
    d.mkdir(parents=True)
    base = _cena(seed)
    rng = np.random.default_rng(seed)
    for i in range(n):
        dx, dy = rng.normal(0, tremor, 2)
        M = np.float32([[1, 0, -20 + dx], [0, 1, -20 + dy]])
        img = cv2.warpAffine(base, M, (W, H), borderMode=cv2.BORDER_REFLECT)
        t_exp = 1 / 100
        if degrau_em is not None and i >= degrau_em:  # a câmera expôs 0,3 EV a mais e a foto ficou mais clara
            t_exp = 1 / 80
            img = np.clip(img.astype(np.float32) * 1.15, 0, 255).astype(np.uint8)
        if raio_em is not None and i == raio_em:
            img = np.clip(img.astype(np.float32) * 1.6 + 30, 0, 255).astype(np.uint8)
        seg = 16 + 2 * i
        _jpg(d / f"HYPERLAPSE_{i + 1:04d}.JPG", img, t_exp=t_exp, hora=f"2026:12:20 17:{40 + seg // 60}:{seg % 60:02d}",
             GpsLatitude="-22.50265", GpsLongitude="-41.91127", RelativeAltitude="+25.10", GimbalPitchDegree="+5.20",
             GimbalYawDegree="-120.0", FlightYawDegree="-120.0", FlightXSpeed="+0.00", FlightYSpeed="+0.00",
             FlightZSpeed="+0.00", WhiteBalanceCCT="7120")
    return d


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pasta = Path(self.tmp.name).resolve() / "voo"
        self.pasta.mkdir()


class Achar(Base):
    def test_so_pastas_com_fotos_do_hiperlapse(self):
        _hiperlapse(self.pasta, "001_0002")
        _hiperlapse(self.pasta, "001_0010", seed=3)
        (self.pasta / "poucas").mkdir()
        for i in range(3):
            (self.pasta / "poucas" / f"HYPERLAPSE_{i:04d}.JPG").write_bytes(b"x")
        (self.pasta / "_saida" / "x").mkdir(parents=True)
        self.assertEqual(hiperlapse.listar(self.pasta), ["001_0002", "001_0010"])
        self.assertTrue(hiperlapse.eh_take(self.pasta, "001_0002"))

    def test_caminho_do_take(self):
        _hiperlapse(self.pasta)
        (self.pasta / "DJI_0001.MP4").write_bytes(b"")
        self.assertEqual(midia.caminho_take(self.pasta, "DJI_0001.MP4"), self.pasta / "DJI_0001.MP4")
        self.assertEqual(midia.caminho_take(self.pasta, "001_0001"),
                         self.pasta / "_saida" / "hiperlapse" / "001_0001.mp4")

    def test_le_exposicao_e_xmp_da_foto(self):
        d = _hiperlapse(self.pasta, n=10)
        f = hiperlapse.ler_foto(d / "HYPERLAPSE_0001.JPG")
        self.assertEqual((f["largura_px"], f["altura_px"]), (W, H))
        self.assertAlmostEqual(f["ev"], math.log2(0.01 * 100 / 1.7 ** 2), places=3)
        self.assertEqual((f["kelvin"], f["g_incl"], f["lat"], f["altura"]), (7120.0, 5.2, -22.50265, 25.1))
        self.assertEqual(f["modelo"], "DJI Mini 4 Pro")
        meta = hiperlapse.metadados(self.pasta, "001_0001")
        self.assertEqual(hiperlapse.intervalo(meta), 2.0)
        self.assertTrue((self.pasta / "_saida" / "hiperlapse" / "001_0001.fotos.json").is_file())

    def test_telemetria_no_tempo_do_video(self):
        _hiperlapse(self.pasta, n=10)
        tel = hiperlapse.telemetria(self.pasta, "001_0001")
        k = hiperlapse.opcoes(self.pasta, "001_0001", 10)["quadros_por_foto"]
        self.assertEqual(len(tel["t"]), 10)
        self.assertAlmostEqual(tel["t"][1], k / hiperlapse.FPS)
        self.assertTrue(np.allclose(tel["lat"], -22.50265))
        der = telemetria.derivar(tel)  # o resto do programa lê como a de um vídeo da DJI
        self.assertTrue(np.allclose(der["vel"], 0))


class Escolhas(Base):
    def test_duracao_e_automatico(self):
        self.assertEqual(hiperlapse.duracao(125, 2), 8.3)
        self.assertEqual(hiperlapse.quadros_auto(125), 2)   # sempre com intermediários
        self.assertEqual(hiperlapse.quadros_auto(38), 4)    # poucas fotos: o mais lento
        self.assertEqual(hiperlapse.quadros_auto(400), 2)

    def test_salvar_valida_e_none_volta_ao_automatico(self):
        _hiperlapse(self.pasta)
        o = hiperlapse.salvar_opcoes(self.pasta, "001_0001", {"quadros_por_foto": 3, "estabilizar": False})
        self.assertEqual((o["quadros_por_foto"], o["estabilizar"]), (3, False))
        self.assertTrue((self.pasta / "_edicao" / "hiperlapse.json").is_file())  # escolha não se refaz: _edicao
        with self.assertRaises(ValueError):
            hiperlapse.salvar_opcoes(self.pasta, "001_0001", {"quadros_por_foto": 7})
        with self.assertRaises(ValueError):
            hiperlapse.salvar_opcoes(self.pasta, "001_0001", {"estabilizar": "sim"})
        with self.assertRaises(midia.ErroMidia):
            hiperlapse.salvar_opcoes(self.pasta, "nao_existe", {})
        o = hiperlapse.salvar_opcoes(self.pasta, "001_0001", {"quadros_por_foto": None})
        self.assertIsNone(o["quadros_por_foto"])
        self.assertTrue(hiperlapse.opcoes(self.pasta, "001_0001", 12)["automatico"])


class Cintilacao(unittest.TestCase):
    def _medias(self, lum):
        return np.repeat(np.asarray(lum, np.float64)[:, None], 3, 1)

    def test_degrau_vira_curva(self):
        lum = [0.10] * 15 + [0.115] * 15
        g, r = hiperlapse.ganhos_camera(self._medias(lum))
        corrigido = np.log(np.asarray(lum) * g[:, 1])
        self.assertLess(np.abs(np.diff(corrigido)).max(), 0.5 * math.log(1.15))
        self.assertLess(r["cintilacao_depois_pct"], r["cintilacao_antes_pct"])
        self.assertEqual(r["claroes"], [])

    def test_raio_continua_la(self):
        lum = [0.10] * 30
        lum[12] = 0.16  # uma foto bem mais clara que as vizinhas: um raio
        g, r = hiperlapse.ganhos_camera(self._medias(lum))
        self.assertEqual(r["claroes"], [13])
        self.assertAlmostEqual(g[12, 1], g[11, 1], places=3)      # o mesmo ganho das vizinhas
        self.assertGreater(lum[12] * g[12, 1], 1.5 * lum[11] * g[11, 1])  # o clarão continua no vídeo
        self.assertTrue(np.allclose(g, 1, atol=0.01))              # e não arrasta o brilho das outras

    def test_raio_de_duas_fotos(self):
        lum = [0.10] * 30
        lum[8] = lum[9] = 0.15
        _, r = hiperlapse.ganhos_camera(self._medias(lum))
        self.assertEqual(r["claroes"], [9, 10])

    def test_tabela_neutra_e_ganho(self):
        self.assertIsNone(hiperlapse.tabela_cor(np.ones(3)))
        t = hiperlapse.tabela_cor(np.array([1.0, 1.0, 2.0]))  # ganho no azul (RGB); a tabela é BGR
        self.assertEqual(t.shape, (1, 256, 3))
        self.assertGreater(int(t[0, 100, 0]), 100)
        self.assertEqual(int(t[0, 100, 2]), 100)


class Estabilizacao(unittest.TestCase):
    def test_travar_tira_o_tremor_com_corte_pequeno(self):
        rng = np.random.default_rng(0)
        caminho = []
        for _ in range(40):
            dx, dy = rng.normal(0, 4, 2)
            caminho.append(np.array([[1, 0, dx], [0, 1, dy], [0, 0, 1.0]]))
        corr, zoom, modo = hiperlapse.correcoes(np.array(caminho), True, 1000, 750)
        self.assertEqual(modo, "travado")
        self.assertLess(zoom, 1.05)
        finais = [corr[i] @ caminho[i] for i in range(40)]
        self.assertLess(max(abs(f[0, 2] - finais[0][0, 2]) for f in finais), 1e-6)

    def test_sem_correcao_sem_corte(self):
        self.assertEqual(hiperlapse.corte_necessario(np.array([np.eye(3)] * 5), 100, 80), 1.0)

    def test_horizonte_pelo_gimbal(self):
        self.assertAlmostEqual(hiperlapse.linha_horizonte(0.0, 3000, 5000, 24), 1500)
        self.assertGreater(hiperlapse.linha_horizonte(10.0, 3000, 5000, 24), 1500)  # olhando para cima: desce
        self.assertIsNone(hiperlapse.linha_horizonte(None, 3000, 5000, 24))


@unittest.skipUnless(TEM_FFMPEG, "ffmpeg ausente")
class Video(Base):
    def test_monta_estavel_e_refaz_quando_muda(self):
        _hiperlapse(self.pasta, n=12, tremor=3.0, degrau_em=6)
        hiperlapse.salvar_opcoes(self.pasta, "001_0001", {"quadros_por_foto": 2})
        self.assertEqual(hiperlapse.garantir(self.pasta, log=lambda *_: None), ["001_0001"])
        v = midia.caminho_take(self.pasta, "001_0001")
        info = midia.probe(v)
        self.assertEqual((info.largura, info.altura, round(info.fps)), (W, H, 30))
        self.assertAlmostEqual(info.duracao, hiperlapse.duracao(12, 2), delta=0.05)
        feito = hiperlapse.render_feito(self.pasta, "001_0001")
        self.assertEqual(feito["estabilizacao"]["modo"], "travado")
        self.assertLess(feito["zoom"], hiperlapse.ZOOM_MAX + 1e-6)
        self.assertTrue(hiperlapse.atualizado(self.pasta, "001_0001"))
        self.assertEqual(hiperlapse.garantir(self.pasta, log=lambda *_: None), [])  # em dia: não refaz
        hiperlapse.salvar_opcoes(self.pasta, "001_0001", {"corrigir_camera": False})
        self.assertFalse(hiperlapse.atualizado(self.pasta, "001_0001"))

        # a _saida foi apagada: render da montagem e takes refazem com o número de quadros da última triagem
        projeto.gravar_json(projeto.arq_triagem(self.pasta), {"cenas": [], "arquivos": [
            {"arquivo": "001_0001", "duracao": 0.77, "hiperlapse": {"quadros_por_foto": 2}}]})
        hiperlapse.salvar_opcoes(self.pasta, "001_0001", {"quadros_por_foto": 4})
        shutil.rmtree(self.pasta / "_saida")
        with self.assertRaises(midia.ErroMidia):
            hiperlapse.exigir_videos(self.pasta, ["001_0001"])
        self.assertEqual(hiperlapse.refazer_faltando(self.pasta, ["001_0001", "DJI_0001.MP4"], log=lambda *_: None),
                         ["001_0001"])
        self.assertAlmostEqual(midia.probe(v).duracao, hiperlapse.duracao(12, 2), delta=0.05)

    def test_triagem_trata_como_take(self):
        _hiperlapse(self.pasta, n=40, tremor=2.0)
        triagem.executar(self.pasta, triagem.Parametros())
        doc = projeto.ler_triagem(self.pasta)
        a = doc["arquivos"][0]
        self.assertEqual(a["arquivo"], "001_0001")
        self.assertEqual((a["descartado_inicio"], a["descartado_fim"]), (0.0, 0.0))  # sem decolagem a cortar
        self.assertEqual(a["hiperlapse"]["fotos"], 40)
        self.assertEqual({c["manobra"] for c in doc["cenas"]}, {"hiperlapse"})
        c = doc["cenas"][0]
        self.assertEqual((c["inicio"], c["fim"]), (0.0, a["duracao"]))
        self.assertTrue(c["selecionada"])
        self.assertEqual(doc["local"], {"lat": -22.50265, "lon": -41.91127})  # o GPS das fotos
        self.assertTrue((self.pasta / "_saida" / "triagem" / "cache" / "001_0001.tel.npz").is_file())

    def test_proxy_toca_o_video_do_hiperlapse(self):
        _hiperlapse(self.pasta, n=10)
        with self.assertRaisesRegex(midia.ErroMidia, "rode a triagem"):
            proxy.gerar(self.pasta, "001_0001")
        with self.assertRaises(midia.ErroMidia):
            proxy.gerar(self.pasta, "../voo")
        hiperlapse.garantir(self.pasta, log=lambda *_: None)
        self.assertTrue(proxy.gerar(self.pasta, "001_0001").is_file())
        self.assertIsNotNone(proxy.pronto(self.pasta, "001_0001"))


class DuracaoMudou(Base):
    def test_cenas_e_planos_vao_para_as_mesmas_fotos(self):
        _hiperlapse(self.pasta)
        projeto.gravar_json(projeto.arq_triagem(self.pasta), {
            "cenas": [{"id": "c001", "arquivo": "001_0001", "inicio": 1.0, "fim": 4.0, "duracao": 3.0,
                       "curva_t0": 1.0, "manual": True},
                      {"id": "c002", "arquivo": "DJI_0002.MP4", "inicio": 1.0, "fim": 4.0, "duracao": 3.0}],
            "arquivos": [{"arquivo": "001_0001", "duracao": 5.0}, {"arquivo": "DJI_0002.MP4", "duracao": 9.0}]})
        sb = projeto.arq_rascunho(self.pasta, "reels")
        projeto.gravar_json(sb, {"planos": [{"cena": "c001", "arquivo": "001_0001", "inicio_fonte": 2.0},
                                            {"cena": "c002", "arquivo": "DJI_0002.MP4", "inicio_fonte": 2.0}]})
        v = hiperlapse.video(self.pasta, "001_0001")
        v.parent.mkdir(parents=True)
        v.write_bytes(b"")
        projeto.gravar_json(v.with_suffix(".json"), {"duracao": 2.5})
        self.assertEqual(hiperlapse.reescalar(self.pasta, ["001_0001"]), {"001_0001": (5.0, 2.5)})
        doc = projeto.ler_triagem(self.pasta)
        c1, c2 = doc["cenas"]
        self.assertEqual((c1["inicio"], c1["fim"], c1["duracao"], c1["curva_t0"]), (0.5, 2.0, 1.5, 0.5))
        self.assertEqual((c2["inicio"], c2["fim"]), (1.0, 4.0))  # vídeo comum: não muda
        self.assertEqual(doc["arquivos"][0]["duracao"], 2.5)
        planos = projeto.ler_json(sb)["planos"]
        self.assertEqual([p["inicio_fonte"] for p in planos], [1.0, 2.0])
        self.assertEqual(hiperlapse.reescalar(self.pasta, ["001_0001"]), {})  # já ajustado


class NoResto(Base):
    def test_avaliar_sem_corte_nem_divisao_por_manobra(self):
        """O mesmo material que num vídeo comum seria cortado nas pontas e dividido em avanço + giro."""
        dados = _dados_v2(dur=24.0)
        tel = _telemetria(dur=24.0, frente=5.0)
        tel["a_rumo"] = np.where(tel["t"] < 12, 0.0, 20.0 * (tel["t"] - 12))
        tel["vn"] = np.where(tel["t"] < 12, 5.0, 0.0)
        p = triagem.Parametros()
        comum, r_comum = triagem.avaliar(_info(dur=24.0), dados, p, tel=tel)
        self.assertGreater(len([c for c in comum if c.selecionada]), 1)
        self.assertGreater(r_comum["descartado_inicio"], 0)
        cs, resumo = triagem.avaliar(_info(dur=24.0), dados, p, tel=tel, nome="001_0001", hiperlapse_={"fotos": 90})
        self.assertEqual(resumo["arquivo"], "001_0001")
        self.assertEqual((resumo["descartado_inicio"], resumo["descartado_fim"], resumo["trocas_de_manobra"]),
                         (0.0, 0.0, []))
        self.assertEqual([(c.arquivo, c.manobra, c.inicio, c.selecionada) for c in cs],
                         [("001_0001", "hiperlapse", 0.0, True)])
        self.assertEqual(resumo["hiperlapse"], {"fotos": 90})
        self.assertFalse(any("giro" in a or "curto" in a for a in resumo["alertas"]))

    def test_montagem_nao_acelera_hiperlapse(self):
        c = {"manobra": "hiperlapse", "duracao": 20.0, "inicio": 0, "fim": 20,
             "metricas": {"velocidade_pct_s": 0.1, "energia": 0.0}}
        self.assertEqual(montagem._pico(c, 3.0, 2.0, 5.0), 1.0)
        self.assertEqual(montagem._pico({**c, "manobra": "pairando"}, 3.0, 2.0, 5.0), 2.0)
        self.assertGreater(montagem.fechamento(c), montagem.fechamento({**c, "manobra": "pairando"}))

    def test_liberar_espaco_e_peso(self):
        self.assertIn("hiperlapse", espaco.ITENS)
        self.assertFalse(espaco.ITENS["hiperlapse"].marcado)  # refazer demora: não vem marcado
        self.assertIn("hiperlapse", triagem.carregar_pesos()["manobras"])
        self.assertIn("hiperlapse", triagem.MANOBRAS)


class Interface(Base):
    def setUp(self):
        super().setUp()
        self.cli = interface.app.test_client()

    def test_voo_lista_e_guarda_escolhas(self):
        _hiperlapse(self.pasta)
        r = self.cli.get(f"/api/voo?pasta={self.pasta}").get_json()
        self.assertEqual([h["nome"] for h in r["hiperlapses"]], ["001_0001"])
        h = r["hiperlapses"][0]
        self.assertEqual((h["fotos"], h["intervalo_s"], h["pronto"]), (12, 2.0, False))
        self.assertEqual(set(h["duracoes"]), {"1", "2", "3", "4"})
        self.assertEqual(h["quadros_auto"], 4)
        r = self.cli.post("/api/hiperlapse", json={"pasta": str(self.pasta), "nome": "001_0001", "quadros_por_foto": 2})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["opcoes"]["quadros_por_foto"], 2)
        self.assertFalse(r.get_json()["opcoes"]["automatico"])
        r = self.cli.post("/api/hiperlapse", json={"pasta": str(self.pasta), "nome": "001_0001", "quadros_por_foto": 9})
        self.assertEqual(r.status_code, 400)
        for nome in ("../voo", "_saida", "nada"):
            r = self.cli.post("/api/hiperlapse", json={"pasta": str(self.pasta), "nome": nome, "estabilizar": False})
            self.assertEqual(r.status_code, 404, nome)

    def test_pasta_do_hiperlapse_aberta_sozinha(self):
        d = _hiperlapse(self.pasta)
        r = self.cli.get(f"/api/voo?pasta={d}").get_json()
        self.assertTrue(any("Abra a pasta de cima" in a for a in r["avisos"]))

    def test_voo_so_de_hiperlapse_aparece_na_lista(self):
        _hiperlapse(self.pasta)
        from dronetools import config
        with mock.patch.object(config, "pasta_voos", return_value=self.pasta.parent):
            voos = self.cli.get("/api/inicio").get_json()["voos"]
        self.assertEqual([(v["nome"], v["videos"], v["hiperlapses"]) for v in voos], [("voo", 0, 1)])


if __name__ == "__main__":
    unittest.main()
