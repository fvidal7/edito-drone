"""Etapa 3: vista repetida pela telemetria, vídeo mais curto quando faltam cenas, plano de fechamento, planos por
lugar, recortes sugeridos e o confronto das trocas. Telemetria e cenas inventadas, sem ffmpeg e sem vídeo."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from dronetools import gabarito, laboratorio, midia, montagem, projeto, recortes, revisao, vista
from tests.test_storyboard import _cena, _ctx, _doc, _musica

TRI = Path(midia.PASTA_SAIDA) / "triagem"


def _tel(pasta, arquivo, norte=0.0, leste=0.0, rumo=0.0, altura=40.0, incl=-45.0, dur=20.0, lat=-23.2, lon=-44.7):
    """Telemetria de um take parado (ou girando, com `rumo` = (início, fim)). Posição em metros."""
    t = np.arange(0, dur, 0.2)
    r = np.linspace(*rumo, len(t)) if isinstance(rumo, tuple) else np.full(len(t), float(rumo))
    d = Path(pasta) / TRI / "cache"
    d.mkdir(parents=True, exist_ok=True)
    np.savez(d / f"{Path(arquivo).stem}.tel.npz", t=t, lat=np.full(len(t), lat + norte / vista.GRAU_M),
             lon=np.full(len(t), lon + leste / (vista.GRAU_M * np.cos(np.radians(lat)))),
             altura=np.full(len(t), altura), a_rumo=r, g_incl=np.full(len(t), incl))


def _voo(pasta, n, dur=12.0, passo=200.0, **extra):
    """n cenas, cada uma num arquivo e olhando outra coisa (200 m uma da outra)."""
    cenas = [_cena(f"c{k:03d}", f"DJI_{k:04d}_D.MP4", 0.0, dur, nota=6.0 + k * 0.1, energia=k / n, **extra)
             for k in range(1, n + 1)]
    for k, c in enumerate(cenas):
        _tel(pasta, c["arquivo"], norte=k * passo)
    return cenas


def _montar(pasta, cenas, duracao, p_max=3.0, **kw):
    arq = projeto.dir_edicao(Path(pasta)) / "triagem" / "triagem.json"
    arq.parent.mkdir(parents=True, exist_ok=True)
    arq.write_text(json.dumps({"cenas": cenas, "arquivos": [{"arquivo": a, "duracao": 60.0}
                                                            for a in sorted({c["arquivo"] for c in cenas})]}),
                   encoding="utf-8")
    musica = Path(pasta) / "x.mp3"
    musica.touch()
    with mock.patch.object(montagem.ritmo, "analisar", return_value=_musica()):
        return montagem.montar_plano(Path(pasta), "reels", musica, duracao, 8.0, plano_min=2.0, plano_max=p_max,
                                     normalizar=False, **kw)


class Vista(unittest.TestCase):
    def _par(self, a, b):
        with tempfile.TemporaryDirectory() as d:
            _tel(d, "a.MP4", **a)
            _tel(d, "b.MP4", **b)
            return vista.Vistas(Path(d) / TRI).iguais(_cena("c001", "a.MP4", 0, 10), _cena("c002", "b.MP4", 0, 10))

    def test_mesmo_lugar_mesma_direcao(self):
        self.assertTrue(self._par({}, dict(norte=5, rumo=10)))

    def test_outra_direcao_outra_altura_ou_longe(self):
        self.assertFalse(self._par({}, dict(rumo=90)))
        self.assertFalse(self._par({}, dict(altura=120)))
        self.assertFalse(self._par({}, dict(norte=150)))
        self.assertFalse(self._par({}, dict(incl=-89)))

    def test_rumo_na_volta_do_norte(self):
        self.assertTrue(self._par(dict(rumo=179), dict(rumo=-179)))

    def test_pedaco_pode_ser_diferente_da_cena(self):
        """A cena gira e passa pela vista da outra só no começo: o pedaço do fim não repete."""
        with tempfile.TemporaryDirectory() as d:
            _tel(d, "a.MP4", rumo=0)
            _tel(d, "b.MP4", rumo=(0, 180))
            v = vista.Vistas(Path(d) / TRI)
            a, b = _cena("c001", "a.MP4", 0, 20), _cena("c002", "b.MP4", 0, 20)
            self.assertTrue(v.pedacos_iguais(a, 0, 3, b, 0, 3))
            self.assertFalse(v.pedacos_iguais(a, 0, 3, b, 15, 3))

    def test_do_alto_olhando_o_horizonte_a_cor_confirma(self):
        with tempfile.TemporaryDirectory() as d:
            _tel(d, "a.MP4", incl=0)
            _tel(d, "b.MP4", incl=0, leste=120)
            v = vista.Vistas(Path(d) / TRI)
            a, b = _cena("c001", "a.MP4", 0, 10), _cena("c002", "b.MP4", 0, 10)
            igual, outra = np.array([1.0, 0, 0, 2], np.float32), np.array([0, 3.0, 0, 0], np.float32)
            with mock.patch.object(v, "_quadro", side_effect=[igual, igual]):
                self.assertTrue(v.iguais(a, b))
            v._pares.clear()
            with mock.patch.object(v, "_quadro", side_effect=[igual, outra]):
                self.assertFalse(v.iguais(a, b))

    def test_sem_telemetria_vale_a_cor(self):
        with tempfile.TemporaryDirectory() as d:
            v = vista.Vistas(Path(d))
            h = np.array([1.0, 0, 0, 2], np.float32)
            with mock.patch.object(v, "_miniatura", return_value=h):
                self.assertTrue(v.iguais(_cena("c001", "a.MP4", 0, 9), _cena("c002", "b.MP4", 0, 9)))

    def test_lugares(self):
        with tempfile.TemporaryDirectory() as d:
            cenas = _voo(d, 4)                                   # 0, 200, 400, 600 m: um lugar só
            cenas += [_cena("c005", "DJI_0005_D.MP4", 0, 9), _cena("c006", "DJI_0006_D.MP4", 0, 9)]
            _tel(d, "DJI_0005_D.MP4", norte=5000)                # o c006 não tem GPS
            g = vista.Vistas(Path(d) / TRI).lugares(cenas)
            self.assertEqual([[c["id"] for c in x] for x in g], [["c001", "c002", "c003", "c004"], ["c005"]])


class Escolha(unittest.TestCase):
    def test_nao_repete_vista_havendo_outra(self):
        with tempfile.TemporaryDirectory() as d:
            cenas = _voo(d, 12)
            for k in (9, 10, 11):   # as quatro de maior nota mostram a mesma coisa
                _tel(d, cenas[k]["arquivo"], norte=8 * 200 + k)
            doc = _montar(d, cenas, 15)
            repetidas = {"c009", "c010", "c011", "c012"} & {p["cena"] for p in doc["planos"]}
            self.assertEqual(len(repetidas), 1)
            self.assertFalse([x for x in revisao.antes(Path(d), doc) if x["tipo"] in ("vista", "repetida")])

    def test_conferencia_avisa_a_vista_posta_a_mao(self):
        with tempfile.TemporaryDirectory() as d:
            cenas = _voo(d, 8)
            _tel(d, cenas[1]["arquivo"], norte=0)
            _montar(d, cenas, 15)
            doc = _doc(_ctx(d, cenas), ["c001", "c002", "c003"])
            av = [x for x in revisao.antes(Path(d), doc) if x["tipo"] == "vista"]
            self.assertEqual([x["n"] for x in av], [2])

    def test_faltando_cenas_sai_mais_curto(self):
        with tempfile.TemporaryDirectory() as d:
            doc = _montar(d, _voo(d, 9), 40)
            ids = [p["cena"] for p in doc["planos"]]
            self.assertEqual(len(ids), len(set(ids)))
            self.assertTrue(doc["encurtado"])
            self.assertLess(doc["duracao"], 30)
            self.assertEqual(doc["pedido"]["duracao"], 40)
            self.assertIn("para não repetir cena", " ".join(x["texto"] for x in revisao.antes(Path(d), doc)))

    def test_repete_so_se_pedir(self):
        with tempfile.TemporaryDirectory() as d:
            doc = _montar(d, _voo(d, 9), 40, repetir=True)
            ids = [p["cena"] for p in doc["planos"]]
            self.assertGreater(len(ids), len(set(ids)))
            self.assertFalse(doc["encurtado"])
            self.assertGreater(doc["duracao"], 36)
            self.assertLess(doc["sem_repetir_s"], 30)
            self.assertTrue(doc["opcoes"]["repetir"])

    def test_nem_no_minimo_do_formato_cabe_sem_repetir(self):
        with tempfile.TemporaryDirectory() as d:
            doc = _montar(d, _voo(d, 4), 20)
            self.assertFalse(doc["encurtado"])
            self.assertIsNone(doc["sem_repetir_s"])
            self.assertTrue([x for x in revisao.antes(Path(d), doc) if x["tipo"] == "repetida"])

    def test_com_cenas_bastantes_a_duracao_e_a_pedida(self):
        with tempfile.TemporaryDirectory() as d:
            doc = _montar(d, _voo(d, 20), 30)
            self.assertFalse(doc["encurtado"])
            self.assertIsNone(doc["sem_repetir_s"])
            self.assertAlmostEqual(doc["duracao"], 30, delta=2.5)


class LinhaDeComando(unittest.TestCase):
    def test_ordem_e_repetir_chegam_ao_planejamento(self):
        import drone
        with tempfile.TemporaryDirectory() as d:
            for cmd in (["plano", d, "--formato", "reels"], ["reels", d]):
                with self.subTest(cmd[0]), mock.patch.object(montagem, "montar_plano", side_effect=midia.ErroMidia("parou")) as mp, \
                        mock.patch.object(midia, "exigir_ffmpeg"):
                    drone.main([*cmd, "--musica", "x.mp3", "--ordem", "lugar", "--repetir"])
                    args, kw = mp.call_args
                    self.assertIn("lugar", args)
                    self.assertIs(kw.get("repetir", args[-1]), True)


class Fechamento(unittest.TestCase):
    def test_ultimo_plano_e_a_cena_que_fecha(self):
        with tempfile.TemporaryDirectory() as d:
            cenas = _voo(d, 12)
            cenas[2].update(manobra="recuo", nota=6.4)      # nota baixa: sem papel próprio nem entraria
            cenas[2]["metricas"]["energia"] = 0.05
            doc = _montar(d, cenas, 15)
            self.assertEqual((doc["planos"][-1]["cena"], doc["planos"][-1]["papel"]), ("c003", "final"))
            self.assertEqual(doc["planos"][0]["papel"], "gancho")

    def test_nenhum_plano_passa_do_material_da_cena(self):
        """Cenas curtas misturadas com longas, e a que fecha é curta: escolha e cortes demoram a se acertar."""
        with tempfile.TemporaryDirectory() as d:
            cenas = _voo(d, 14)
            for k, c in enumerate(cenas):
                c["fim"] = c["duracao"] = [3.2, 9.0, 4.1, 12.0, 3.5, 7.0, 5.2][k % 7]
            cenas[0].update(manobra="recuo", nota=7.5)
            por_id = {c["id"]: c for c in cenas}
            for dur in (18, 25, 35, 45):
                for versao in range(1, 9):
                    doc = _montar(d, cenas, dur, versao=versao, p_max=8.0)
                    passa = [(p["n"], p["cena"]) for p in doc["planos"]
                             if p["inicio_fonte"] + p["dur_fonte"] > por_id[p["cena"]]["fim"] + 0.06]
                    with self.subTest(dur=dur, versao=versao):
                        self.assertEqual(passa, [])

    def test_na_ordem_do_voo_ninguem_fecha(self):
        with tempfile.TemporaryDirectory() as d:
            doc = _montar(d, _voo(d, 12), 15, ordem_takes="voo")
            self.assertNotIn("final", [p["papel"] for p in doc["planos"]])
            self.assertEqual([p["cena"] for p in doc["planos"]][1:], sorted(p["cena"] for p in doc["planos"][1:]))

    def test_regerar_respeita_o_final_travado(self):
        with tempfile.TemporaryDirectory() as d:
            cenas = _voo(d, 12)
            doc = _montar(d, cenas, 15)
            n, ultima = len(doc["planos"]), doc["planos"][-1]["cena"]
            ctx = _ctx(d, cenas)
            ctx.vistas = vista.Vistas(Path(d) / TRI)
            montagem.travar(doc, n, True)
            novo = montagem.regerar(ctx, doc)
            self.assertEqual(novo["planos"][-1]["cena"], ultima)
            self.assertEqual(len({p["cena"] for p in novo["planos"]}), n)


class Lugares(unittest.TestCase):
    def _dois_lugares(self, d, n=14):
        cenas = _voo(d, n)
        for k, c in enumerate(cenas):   # alternados no voo: um lugar a 10 km do outro
            _tel(d, c["arquivo"], norte=k * 200 + (10000 if k % 2 else 0))
        return cenas

    def _pulos(self, doc):
        ids = [int(p["cena"][1:]) % 2 for p in doc["planos"]]
        return sum(a != b for a, b in zip(ids, ids[1:]))

    def test_ordem_por_lugar_junta_os_planos(self):
        with tempfile.TemporaryDirectory() as d:
            cenas = self._dois_lugares(d)
            doc = _montar(d, cenas, 25, ordem_takes="lugar")
            self.assertEqual(doc["lugares"], 2)
            self.assertLessEqual(self._pulos(doc), 2)   # abertura e fechamento podem ser do mesmo lugar
            self.assertLessEqual(self._pulos(doc), self._pulos(_montar(d, cenas, 25)))

    def test_ordem_desconhecida(self):
        with tempfile.TemporaryDirectory() as d, self.assertRaises(midia.ErroMidia):
            _montar(d, _voo(d, 6), 15, ordem_takes="cor")

    def test_recorte_sugerido_some_depois_de_criado(self):
        with tempfile.TemporaryDirectory() as d:
            cenas, p = self._dois_lugares(d, 8), Path(d)
            s = recortes.sugestoes(p, cenas)
            self.assertEqual([x["ids"] for x in s], [["c001", "c003", "c005", "c007"], ["c002", "c004", "c006", "c008"]])
            doc = recortes.criar(p, "praia", cenas, s[0]["ids"])
            self.assertEqual(len(recortes.cenas_do_recorte(doc, cenas)), 4)
            self.assertEqual([x["nome"] for x in recortes.sugestoes(p, cenas)], ["lugar 2"])

    def test_um_lugar_so_nao_sugere(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(recortes.sugestoes(Path(d), _voo(d, 5)), [])


class Trocas(unittest.TestCase):
    def test_laboratorio_confronta_as_trocas(self):
        with tempfile.TemporaryDirectory() as d:
            cenas, p = _voo(d, 6), Path(d)
            _tel(d, cenas[1]["arquivo"], norte=0)     # c002 repete a vista do c001
            ctx = _ctx(d, cenas)
            doc = _doc(ctx, ["c001", "c002", "c003"])
            antes = [dict(x) for x in doc["planos"]]
            montagem.trocar(ctx, doc, 2, "c005")
            gabarito.registrar(p, "storyboard_trocar", None, trocas=gabarito.trocas(antes, doc["planos"]),
                               planos_antes=gabarito.planos(antes))
            gabarito.registrar(p, "cena_nunca", cenas[0], trocas=[{"n": 1, "cena": "c004"}])  # outro formato: ignora
            r = laboratorio.confronto_trocas(p, cenas)
            self.assertEqual((r["trocas"], r["com_vizinhos"], r["vista"], r["alguma"], r["para_tras"]), (1, 1, 1, 1, 0))

    def test_sem_trocas(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(laboratorio.confronto_trocas(Path(d), _voo(d, 2)))


if __name__ == "__main__":
    unittest.main()
