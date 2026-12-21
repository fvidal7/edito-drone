"""Etapa 9: Takes soltos em qualidade original (cópia sem recodificar) e em 4K, e a biblioteca dos melhores takes."""
import io
import os
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import numpy as np

import app as interface
from dronetools import config, melhores, midia, montagem, projeto, recortes, takes, telemetria, triagem
from tests.test_storyboard import _cena

DJI = "DJI_20260827120139_0042_D.MP4"


def _video(arq: Path, dur: float = 6, tam: str = "180x320", fps: int = 30) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s={tam}:d={dur}:r={fps}", "-g", str(fps),
                    "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast", "-f", "mp4", str(arq)], check=True)


def _quadros(arq: Path, inicio: float = 0, n: int = 1000) -> list[str]:
    """Assinatura de cada quadro mostrado."""
    r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{inicio:.3f}", "-i", str(arq), "-frames:v", str(n), "-f",
                        "framemd5", "-"], capture_output=True, text=True, check=True)
    return [ln.split(",")[-1].strip() for ln in r.stdout.splitlines() if ln and ln[0] != "#"]


def _tel(n: int = 180) -> dict:
    t = np.arange(n) / 30
    zeros = {k: np.zeros(n) for k in telemetria.CAMPOS}
    return {**zeros, "t": t, "altura": t * 10, "vn": np.full(n, 3.0), "lat": np.full(n, -23.2), "lon": np.full(n, -44.7),
            "g_incl": np.full(n, -20.0), "info": {"modelo": "FC8482"}}


class Tamanho4K(unittest.TestCase):
    def medir(self, larg, alt, em_916):
        info = midia.InfoVideo(Path("x.mp4"), larg, alt, 30, 10, 0, "hevc", "yuv420p", "bt709")
        f = takes._tamanho_4k(montagem.FORMATOS["reels" if em_916 else "youtube1080"], info, em_916)
        return f.largura, f.altura

    def test_nunca_maior_que_o_original(self):
        self.assertEqual(self.medir(2160, 3840, True), (2160, 3840))
        self.assertEqual(self.medir(3840, 2160, False), (3840, 2160))
        self.assertEqual(self.medir(4032, 3024, False), (3840, 2160))   # hiperlapse 4:3
        self.assertEqual(self.medir(1440, 2560, True), (1440, 2560))
        self.assertEqual(self.medir(1920, 1080, False), (1920, 1080))
        self.assertEqual(self.medir(3840, 2160, True), (1080, 1920))    # recortado: só há 1215 px de largura

    def test_nome_de_arquivo(self):
        self.assertEqual(midia.nome_de_arquivo('  São Pedro: "praia" / 2? '), "São Pedro praia 2")
        self.assertEqual(midia.nome_de_arquivo("fim. . "), "fim")
        self.assertEqual(midia.nome_curto("2026-08-27 Paraty 047.mp4"), "Paraty 047")
        self.assertEqual(midia.nome_curto(DJI), "0042")


@unittest.skipUnless(shutil.which("ffmpeg"), "sem ffmpeg")
class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.raiz = Path(self.tmp.name).resolve()
        p = mock.patch.dict(os.environ, {"EDITO_CONFIG": str(self.raiz / "config.json")})
        p.start()
        self.addCleanup(p.stop)
        config.salvar({"pasta_voos": str(self.raiz), "pasta_melhores": str(self.raiz / "melhores")})
        self.base = config.pasta_melhores()
        self.voo = self.criar_voo("Paraty é", DJI)
        self.web = interface.app.test_client()

    def criar_voo(self, nome: str, arquivo: str, **video) -> Path:
        voo = self.raiz / nome
        voo.mkdir(parents=True)
        _video(voo / arquivo, **video)
        self.cenas(voo, [_cena("c001", arquivo, 1.5, 3.5, orientacao="vertical"),
                         _cena("c002", arquivo, 4.0, 5.5, orientacao="vertical")])
        return voo

    def cenas(self, voo: Path, cenas: list[dict]) -> None:
        projeto.gravar_json(projeto.arq_triagem(voo), {
            "versao": 2, "parametros": {}, "resumo": {}, "cenas": cenas,
            "arquivos": [{"arquivo": a, "duracao": 6.0} for a in sorted({c["arquivo"] for c in cenas})]})

    def ler_cenas(self, voo: Path) -> list[dict]:
        return projeto.carregar_triagem(voo)["cenas"]

    def exportar(self, qualidade="original", formato="original", **k):
        self.saida, erros = io.StringIO(), io.StringIO()
        with redirect_stdout(self.saida), redirect_stderr(erros):
            d = takes.executar(self.voo, formato, None, None, qualidade, **k)
        self.avisos = erros.getvalue()
        return d


class QualidadeOriginal(Base):
    def test_os_mesmos_quadros_do_original(self):
        d = self.exportar(destino=self.raiz / "cliente")
        self.assertEqual(d, self.raiz / "cliente" / "Paraty é - qualidade original")
        self.assertEqual(sorted(f.name for f in d.iterdir()), ["Paraty é 001.mp4", "Paraty é 002.mp4"])
        copia = _quadros(d / "Paraty é 001.mp4")
        self.assertAlmostEqual(len(copia), 60, delta=1)
        self.assertEqual(copia, _quadros(self.voo / DJI, 1.5, len(copia)))
        self.assertEqual(takes.ultima_pasta(self.voo), d)

    def test_exportar_de_novo(self):
        d = self.exportar(nome="Cliente X")
        self.assertEqual(d, self.voo / "_saida" / "takes" / "qualidade-original")
        antes = {f.name: f.stat().st_mtime_ns for f in d.iterdir()}
        self.assertEqual(set(antes), {"Cliente X 001.mp4", "Cliente X 002.mp4"})
        self.exportar(nome="Cliente X")
        self.assertEqual({f.name: f.stat().st_mtime_ns for f in d.iterdir()}, antes)
        self.cenas(self.voo, [{**self.ler_cenas(self.voo)[0], "inicio": 2.0, "duracao": 1.5}])
        self.exportar(nome="Cliente X")
        self.assertNotEqual((d / "Cliente X 001.mp4").stat().st_mtime_ns, antes["Cliente X 001.mp4"])
        self.assertIn("Cliente X 002.mp4", self.avisos)   # saiu da seleção, mas continua na pasta: avisa

    def test_nao_troca_arquivo_de_outra_pessoa(self):
        d = self.raiz / "cliente" / "Paraty é - qualidade original"
        d.mkdir(parents=True)
        (d / "Paraty é 001.mp4").write_bytes(b"de outro")
        for _ in range(2):
            self.exportar(destino=self.raiz / "cliente")
            self.assertEqual((d / "Paraty é 001.mp4").read_bytes(), b"de outro")
            self.assertEqual(sorted(f.name for f in d.iterdir()),
                             ["Paraty é 001 (2).mp4", "Paraty é 001.mp4", "Paraty é 002.mp4"])

    def test_recusas(self):
        with self.assertRaisesRegex(midia.ErroMidia, "não recorta"):
            self.exportar(formato="vertical")
        with self.assertRaisesRegex(midia.ErroMidia, "destino"):
            self.exportar(destino=Path("relativa"))
        with mock.patch.object(midia, "espaco_livre", return_value=1.0e9), \
                self.assertRaisesRegex(midia.ErroMidia, "espaço insuficiente"):
            self.exportar()

    def test_original_que_sumiu(self):
        self.cenas(self.voo, self.ler_cenas(self.voo) + [_cena("c003", "DJI_20260827120215_0043_D.MP4", 0, 3)])
        d = self.exportar()
        self.assertEqual(len(list(d.glob("*.mp4"))), 2)
        self.assertIn("0043", self.avisos)
        r = self.web.get("/api/takes", query_string={"pasta": str(self.voo), "qualidade": "original", "formato": "original"})
        self.assertEqual({k: r.get_json()[k] for k in ("takes", "sem_video", "nome", "ja_exportou")},
                         {"takes": 2, "sem_video": 1, "nome": "Paraty é", "ja_exportou": True})
        (self.voo / DJI).unlink()
        with self.assertRaisesRegex(midia.ErroMidia, "não estão mais"):
            self.exportar()

    def test_falta_de_memoria(self):
        real, falhas = subprocess.run, [1]

        def roda(cmd, **k):
            if "-video_track_timescale" in cmd and falhas:
                falhas.pop()
                return mock.Mock(returncode=1, stderr=b"[vf#0:0] Error while filtering: Cannot allocate memory")
            return real(cmd, **k)

        with mock.patch.object(montagem, "ESPERA_MEMORIA", 0), mock.patch.object(montagem.subprocess, "run", roda):
            self.assertEqual(len(list(self.exportar("1080").glob("*.mp4"))), 2)    # tentou de novo e deu certo
            shutil.rmtree(self.voo / "_saida")
            falhas.extend([1, 1])
            with self.assertRaisesRegex(midia.ErroMidia, "faltou memória.*c001"):
                self.exportar("1080")
        self.assertEqual(list((self.voo / "_saida").rglob("*.mp4")), [])

    def test_video_que_sumiu_tem_mensagem_clara(self):
        with self.assertRaisesRegex(midia.ErroMidia, "x.mp4 não está mais na pasta Paraty é"):
            midia.probe(self.voo / "x.mp4")

    def test_com_cor_fica_no_fps_do_original(self):
        self.voo = self.criar_voo("lento", DJI, fps=25)
        d = self.exportar("1080")
        info = midia.probe(d / "lento 001.mp4")
        self.assertEqual((round(info.fps, 2), montagem.contar_quadros(info.caminho)), (25.0, 50))
        self.assertEqual(d.name, "original_sem-cor")


class Biblioteca(Base):
    def guardar(self, voo=None, k=0):
        voo = voo or self.voo
        return melhores.guardar(voo, self.ler_cenas(voo)[k])

    def triar(self):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            triagem.executar(self.base, triagem.Parametros(), 1, "cpu")
        return projeto.carregar_triagem(self.base)

    def test_guardar_achar_e_tirar(self):
        nome = self.guardar()
        self.assertEqual(nome, "2026-08-27 Paraty é 001.mp4")
        self.assertEqual(self.guardar(), nome)                      # já estava: não duplica
        copia = _quadros(self.base / nome)
        self.assertEqual(copia, _quadros(self.voo / DJI, 1.5, len(copia)))
        self.assertEqual([f.name for f in self.base.iterdir() if f.is_file()], [nome])
        cenas = self.ler_cenas(self.voo)
        aparada = [{**cenas[0], "id": "c009", "fim": 3.0, "duracao": 1.5}, cenas[1]]
        self.assertEqual(melhores.estado(self.voo, aparada)["ids"], ["c009"])
        novo = self.voo.rename(self.raiz / "mudou de pasta")
        self.assertEqual(melhores.estado(novo, cenas)["ids"], ["c001"])
        with self.assertRaisesRegex(midia.ErroMidia, "já está na biblioteca"):
            melhores.guardar(self.base, cenas[0])
        melhores.tirar(self.base, nome)
        self.assertEqual((melhores.ler(self.base), melhores.estado(novo, cenas)["ids"]), ({}, []))
        self.assertTrue((novo / DJI).is_file())

    def test_dois_voos_com_o_mesmo_nome(self):
        outro = self.criar_voo("outra/Paraty é", DJI, dur=7)
        self.assertEqual({self.guardar(), self.guardar(outro)}, {"2026-08-27 Paraty é 001.mp4", "2026-08-27 Paraty é 001 (2).mp4"})
        sub = self.criar_voo("Paraty é/sol", DJI, dur=8)
        self.assertEqual(self.guardar(sub), "2026-08-27 Paraty é sol 001.mp4")   # voo dentro de outro

    def test_sem_espaco_ou_sem_disco(self):
        with mock.patch.object(midia, "espaco_livre", return_value=1.0e9), \
                self.assertRaisesRegex(midia.ErroMidia, "espaço insuficiente"):
            self.guardar()
        with mock.patch.object(config, "pasta_melhores", return_value=Path("Q:/nao existe")), \
                self.assertRaisesRegex(midia.ErroMidia, "HD está ligado"):
            self.guardar()
        self.assertFalse(self.base.exists())

    def test_data(self):
        self.assertEqual(melhores.data_do_take(self.voo / DJI), "2026-08-27")
        solto = self.voo / "trilhao-12.mp4"
        shutil.copy(self.voo / DJI, solto)
        os.utime(solto, (1.79e9, 1.79e9))
        self.assertRegex(melhores.data_do_take(solto), r"^2026-09-2\d$")

    def test_triagem_nao_corta_os_takes_e_leva_a_telemetria(self):
        cache = self.voo / "_saida" / "triagem" / "cache"
        telemetria.gravar_cache(self.voo / DJI, cache, _tel())
        self.guardar(), self.guardar(k=1)
        doc = self.triar()
        self.assertEqual([(c["arquivo"], c["inicio"], c["selecionada"], c["manual"]) for c in doc["cenas"]],
                         [("2026-08-27 Paraty é 001.mp4", 0.0, True, True), ("2026-08-27 Paraty é 002.mp4", 0.0, True, True)])
        self.assertEqual([round(c["duracao"], 1) for c in doc["cenas"]], [2.0, 1.5])
        self.assertAlmostEqual(doc["cenas"][0]["metricas"]["altura_m"], 25, delta=1)   # 1,5 a 3,5 s: 15 a 35 m
        self.assertEqual(doc["arquivos"][0]["telemetria"]["modelo"], "FC8482")
        self.assertIsNone(doc["local"])
        ids = [c["id"] for c in doc["cenas"]]
        doc["cenas"][1]["selecionada"] = False                                         # escolha feita na biblioteca
        projeto.salvar_triagem(self.base, doc)
        doc = self.triar()
        self.assertEqual([(c["id"], c["selecionada"]) for c in doc["cenas"]], [(ids[0], True), (ids[1], False)])
        self.assertEqual(melhores.sem_triagem(self.base, doc), 0)
        melhores.tirar(self.base, "2026-08-27 Paraty é 001.mp4")
        doc = projeto.carregar_triagem(self.base)
        self.assertEqual(([c["id"] for c in doc["cenas"]], doc["resumo"]["arquivos"]), ([ids[1]], 1))

    def test_periodos(self):
        meses = ["2025-12-30", "2025-12-31", "2026-08-27", "2026-08-28", "2026-08-29"]
        cenas = [_cena(f"c{k:03d}", f"{d} voo {k:03d}.mp4", 0, 4) for k, d in enumerate(meses, 1)]
        self.base.mkdir()
        for c in cenas:
            (self.base / c["arquivo"]).write_bytes(b"x")
        origem = {c["arquivo"]: {"data": c["arquivo"][:10], "guardado_em": "2026-09-01T10:00:00"} for c in cenas}
        melhores._gravar(self.base, origem)
        ver = lambda: [(s["nome"], s["ids"], s["recorte"]) for s in recortes.sugestoes(self.base, cenas)]  # noqa: E731
        self.assertEqual(ver(), [("agosto de 2026", ["c003", "c004", "c005"], None), ("dezembro de 2025", ["c001", "c002"], None),
                                 ("2026", ["c003", "c004", "c005"], None), ("2025", ["c001", "c002"], None)])
        with mock.patch.object(recortes, "datetime") as dt:
            dt.now.return_value.isoformat.return_value = "2026-09-02T10:00:00"
            recortes.criar(self.base, "agosto de 2026", cenas, ["c003", "c004"])
        self.assertNotIn("agosto de 2026", [s[0] for s in ver()])   # o c005 ficou de fora por escolha sua
        origem[cenas[4]["arquivo"]]["guardado_em"] = "2026-09-03T10:00:00"
        melhores._gravar(self.base, origem)
        self.assertEqual(ver()[0], ("agosto de 2026", ["c005"], "agosto-de-2026"))   # guardado depois: oferece

    def test_pela_tela(self):
        pede = lambda **k: self.web.post("/api/melhores", json={"pasta": str(self.voo), **k})  # noqa: E731
        r = pede(id="c001", guardar=True)
        self.assertEqual((r.status_code, r.get_json()["ids"], r.get_json()["total"]), (200, ["c001"], 1))
        self.assertEqual(pede(id="c099", guardar=True).status_code, 404)
        inicio = self.web.get("/api/inicio").get_json()["voos"]
        self.assertEqual([(v["nome"], v["videos"]) for v in inicio if v.get("melhores")], [("Melhores takes", 1)])
        self.triar()
        voo = self.web.get("/api/voo", query_string={"pasta": str(self.base)}).get_json()
        self.assertEqual((voo["melhores"]["biblioteca"], voo["melhores"]["ids"]), (True, ["c001"]))
        self.assertEqual(voo["melhores"]["takes"]["2026-08-27 Paraty é 001.mp4"],
                         {"voo": "Paraty é", "cena": "c001", "data": "2026-08-27", "original": True})
        pede(id="c002", guardar=True)
        avisos = self.web.get("/api/voo", query_string={"pasta": str(self.base)}).get_json()["avisos"]
        self.assertIn("1 take novo na biblioteca", avisos[0])
        r = self.web.post("/api/melhores", json={"pasta": str(self.base), "id": "c001", "guardar": False}).get_json()
        self.assertEqual((r["total"], r["ids"]), (1, []))
        self.assertEqual(pede(id="c001", guardar=False).status_code, 404)


if __name__ == "__main__":
    unittest.main()
