"""Etapa 6: a pasta de fotos de um hiperlapse da DJI vira um take do voo (estável, sem cintilação, nítido)."""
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
from dronetools import espaco, hiperlapse, midia, montagem, perfil_cor, projeto, proxy, telemetria, triagem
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
        self.assertEqual(hiperlapse.quadros_auto(125), 1)   # uma foto por quadro, como o vídeo do drone
        self.assertEqual(hiperlapse.quadros_auto(400), 1)
        self.assertEqual(hiperlapse.quadros_auto(38), 2)    # 1,3 s: a triagem descartaria (mínimo de 2 s)
        self.assertGreaterEqual(hiperlapse.duracao(38, 2), triagem.Parametros().dur_min)
        self.assertEqual(hiperlapse.quadros_auto(12), 4)    # poucas fotos: o mais lento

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


def _detalhe(img: np.ndarray) -> float:
    return float(cv2.Laplacian(img.astype(np.float32), cv2.CV_32F).std())


class Cintilacao(unittest.TestCase):
    def _tons(self, fatores, a_partir: int = 0):
        """Tons (n, 50, 3) de uma cena que não muda, com os quantis de `a_partir` em diante vezes o fator da foto."""
        t = np.repeat(np.linspace(20, 200, 50)[None, :, None], len(fatores), 0).repeat(3, 2)
        t[:, a_partir:] *= np.asarray(fatores, np.float64)[:, None, None]
        return t

    def _depois(self, tons, tabelas):
        return np.array([np.interp(tons[i, :, 1], np.arange(256), tabelas[i, :, 1]) for i in range(len(tons))])

    def test_degrau_vira_curva_no_ceu_e_no_chao(self):
        for a_partir in (0, 30):  # a foto toda, ou só as luzes (o céu muda e o chão não)
            t = self._tons([1.0] * 15 + [1.08] * 15, a_partir)
            tab, r = hiperlapse.curvas_camera(t)
            d = self._depois(t, tab)
            self.assertLess(np.abs(np.diff(d, axis=0)).max(), 0.5 * np.abs(np.diff(t, axis=0)).max())
            self.assertLess(r["cintilacao_depois_pct"], r["cintilacao_antes_pct"])
            self.assertEqual(r["claroes"], [])
            self.assertLess(np.abs(d[:, :20] - t[:, :20, 1]).max(), 0.5 if a_partir else 99)  # as sombras não pagam

    def test_raio_continua_la(self):
        for a_partir in (0, 35):  # clareou tudo, ou só as nuvens
            f = [1.0] * 30
            f[12] = 1.25
            t = self._tons(f, a_partir)
            tab, r = hiperlapse.curvas_camera(t)
            self.assertEqual(r["claroes"], [13])
            self.assertTrue(np.array_equal(tab[12], tab[11]))        # a mesma correção da vizinha
            d = self._depois(t, tab)
            self.assertGreater(d[12, -1], 1.2 * d[11, -1])            # o clarão continua no vídeo
            self.assertLess(np.abs(np.delete(d - t[:, :, 1], 12, 0)).max(), 0.5)  # e não arrasta as outras

    def test_raio_de_duas_fotos(self):
        f = [1.0] * 30
        f[8] = f[9] = 1.2
        self.assertEqual(hiperlapse.curvas_camera(self._tons(f))[1]["claroes"], [9, 10])

    def test_tabela_nunca_inverte_os_tons(self):
        rng = np.random.default_rng(0)
        tab, _ = hiperlapse.curvas_camera(np.sort(rng.uniform(0, 255, (20, 50, 3)), axis=1))
        self.assertGreaterEqual(np.diff(tab, axis=1).min(), 0)

    def test_tons_com_fracao(self):
        img = np.full((40, 40, 3), 100, np.uint8)
        img[:20] = 101
        self.assertAlmostEqual(float(hiperlapse.tons_de(img).mean()), 100.5, delta=0.05)


class Nitidez(unittest.TestCase):
    def test_realca_o_detalhe_e_poupa_o_ruido(self):
        rng = np.random.default_rng(0)
        ceu = np.clip(150 + rng.normal(0, 1.2, (200, 200, 1)), 0, 255).astype(np.uint8).repeat(3, 2)
        poupando = _detalhe(hiperlapse.acabamento(ceu, None)) / _detalhe(ceu) - 1
        with mock.patch.object(hiperlapse, "NITIDEZ_LIMIAR", 1e-3):
            sem_poupar = _detalhe(hiperlapse.acabamento(ceu, None)) / _detalhe(ceu) - 1
        self.assertLess(poupando, 0.4 * sem_poupar)
        chao = _cena(2)[200:400, 100:400]
        self.assertGreater(_detalhe(hiperlapse.acabamento(chao, None)), 1.1 * _detalhe(chao))

    def test_intermediario_tao_nitido_quanto_as_fotos(self):
        grande = cv2.GaussianBlur(np.random.default_rng(3).integers(0, 255, (520, 700, 3), np.uint8), (0, 0), 1.0)
        a, b = grande[20:500, 20:660], grande[23:503, 25:665]
        for k in (2, 3, 4):
            qs = list(hiperlapse.Intermediarios(640, 480).entre(a, b, k))
            self.assertEqual(len(qs), k - 1)
            for q in qs:  # misturar as duas fotos deixava ~11% menos nítido, e a imagem pulsava
                self.assertAlmostEqual(_detalhe(q[40:-40, 40:-40]) / _detalhe(a[40:-40, 40:-40]), 1.0, delta=0.06)

    def test_intermediario_passa_a_luz_aos_poucos(self):
        a = _cena(4)[:H, :W]
        b = np.clip(a.astype(np.float32) + 20, 0, 255).astype(np.uint8)
        m = [q.mean() - a.mean() for q in hiperlapse.Intermediarios(W, H).entre(a, b, 4)]
        self.assertTrue(np.allclose(np.array(m) / (b.mean() - a.mean()), [0.25, 0.5, 0.75], atol=0.05), m)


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

    def test_camera_acha_o_giro_e_o_balanco(self):
        """Pontos do chão vistos com a câmera girada e deslocada, com 1 em 10 se mexendo sozinho (carros)."""
        cam = hiperlapse.Camera(2016, 1512, 24, 5.2)
        rng = np.random.default_rng(1)
        p = np.c_[rng.uniform(0, 2016, 600), rng.uniform(cam.horizonte + 40, 1512, 600)]
        v = np.array([0.001, -0.002, 0.0005, 0.003, -0.002, 0.001])
        q = hiperlapse._leva(cam.matrizes(v)[1], p) + rng.normal(0, 0.05, p.shape)
        q[::10] += rng.uniform(-20, 20, (60, 2))
        achado, erro = cam.ajustar(p, q, np.zeros(6), 6)
        self.assertLess(erro, 0.2)
        ideal = hiperlapse._leva(cam.matrizes(v)[1], p)
        self.assertLess(np.abs(hiperlapse._leva(cam.matrizes(achado)[1], p) - ideal).max(), 0.1)
        ceu, chao = cam.matrizes(v)  # no horizonte, céu e chão se movem igual: a emenda não aparece
        borda = np.array([[0, cam.horizonte], [1000, cam.horizonte], [2016, cam.horizonte]])
        self.assertLess(np.abs(hiperlapse._leva(ceu, borda) - hiperlapse._leva(chao, borda)).max(), 1e-6)

    def test_alinha_o_longe_e_o_perto(self):
        """Fotos de uma câmera que gira e balança: depois de estabilizar, o chão fica parado perto e longe."""
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "001_0001"
            d.mkdir()
            cena = cv2.normalize(cv2.GaussianBlur(np.random.default_rng(5).integers(0, 255, (H, W, 3), np.uint8),
                                                  (0, 0), 1.5), None, 30, 220, cv2.NORM_MINMAX)
            cam = hiperlapse.Camera(W, H, 24, 5.2)
            y = int(cam.horizonte)
            rng = np.random.default_rng(6)
            for i in range(12):
                v = np.r_[rng.normal(0, 0.004, 3), rng.normal(0, 0.012, 3)] * (i != 6)
                ceu, chao = cam.matrizes(v)
                img = cv2.warpPerspective(cena, chao, (W, H), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT)
                img[:y] = (200, 170, 140)
                _jpg(d / f"HYPERLAPSE_{i + 1:04d}.JPG", img, GimbalPitchDegree="+5.20", FlightXSpeed="+0.00")
            arqs, meta = hiperlapse.fotos(d), hiperlapse.metadados(Path(tmp), "001_0001")
            ceu, chao, linha, falhas = hiperlapse.alinhar(arqs, meta, W, H)
            self.assertEqual(falhas, 0)
            z = hiperlapse.corte_necessario(ceu, W, H, chao, linha)
            c = hiperlapse.Correcao("travado", 0, z, ceu, chao, linha)
            qs = [cv2.cvtColor(c.aplicar(cv2.imread(str(a)), i), cv2.COLOR_BGR2GRAY).astype(np.float32)
                  for i, a in enumerate(arqs)]
            for faixa in (np.s_[y + 40:y + 100, 60:-60], np.s_[-90:-30, 60:-60]):  # longe e perto
                for q in qs:
                    dx, dy = cv2.phaseCorrelate(qs[6][faixa], q[faixa])[0]
                    self.assertLess(math.hypot(dx, dy), 0.25)

    def test_sem_textura_nao_alinha(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "001_0001"
            d.mkdir()
            for i in range(10):
                _jpg(d / f"HYPERLAPSE_{i + 1:04d}.JPG", np.full((H, W, 3), 120, np.uint8), GimbalPitchDegree="+5.20")
            self.assertIsNone(hiperlapse.alinhar(hiperlapse.fotos(d), hiperlapse.metadados(Path(tmp), "001_0001"), W, H))

    def test_corte_com_ceu_e_chao_separados(self):
        cima = np.array([[[1, 0, 0], [0, 1, 6.0], [0, 0, 1]]])   # o céu desce 6 px: falta imagem no topo
        parado = np.eye(3)[None]
        z = hiperlapse.corte_necessario(cima, 1000, 750, parado, 400.0)
        self.assertAlmostEqual(z, 375 / (375 - 5.5), delta=0.002)
        self.assertEqual(hiperlapse.corte_necessario(parado, 1000, 750, parado, 400.0), 1.0)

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
        self.assertTrue(perfil_cor.dez_bits(info))       # 10 bits: o céu não vira faixas…
        self.assertEqual(perfil_cor.de(info), "normal")  # …e não é tomado por D-Log M (as fotos são Rec.709)
        self.assertFalse((v.parent / "_saida").exists())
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
        with mock.patch.object(config, "pasta_voos", return_value=self.pasta.parent), \
                mock.patch.object(config, "pasta_melhores", return_value=self.pasta.parent / "sem biblioteca"):
            voos = self.cli.get("/api/inicio").get_json()["voos"]
        self.assertEqual([(v["nome"], v["videos"], v["hiperlapses"]) for v in voos], [("voo", 0, 1)])


if __name__ == "__main__":
    unittest.main()
