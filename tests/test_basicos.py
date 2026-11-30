"""Testes rápidos das funções puras (sem ffmpeg, sem vídeo). Rode: .venv\\Scripts\\python -m unittest"""
import json
import math
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from dronetools import cor, cor_preview, gabarito, midia, montagem, ritmo, triagem, vertical


class Midia(unittest.TestCase):
    def test_ordem_natural(self):
        nomes = ["voo-10.mp4", "voo-2.mp4", "voo-1.mp4", "DJI_20260830171001_0120_D.MP4"]
        self.assertEqual(sorted(nomes, key=midia.chave_natural),
                         ["DJI_20260830171001_0120_D.MP4", "voo-1.mp4", "voo-2.mp4", "voo-10.mp4"])

    def test_nome_curto(self):
        self.assertEqual(midia.nome_curto("DJI_20260830171001_0120_D.MP4"), "0120")
        self.assertEqual(midia.nome_curto("trilhao_padroeira-12.mp4"), "#12")
        self.assertEqual(midia.nome_curto("praia.mp4"), "praia")

    def test_intervalos(self):
        self.assertEqual(midia.sobreposicao(0, 10, 5, 20), 5)
        self.assertEqual(midia.sobreposicao(0, 1, 2, 3), 0)
        self.assertAlmostEqual(midia.iou(0, 10, 5, 15), 5 / 15)
        self.assertEqual(midia.iou(0, 10, 0, 10), 1.0)


def _cena(id_, arquivo="a.mp4", inicio=0.0, fim=10.0, selecionada=True, motivo="", **extra):
    return {"id": id_, "arquivo": arquivo, "inicio": inicio, "fim": fim, "duracao": fim - inicio,
            "orientacao": "horizontal", "selecionada": selecionada, "nota": 8.0, "motivo": motivo,
            "curva_t0": inicio, "curva": [], "metricas": {"brilho": 120.0, "velocidade_pct_s": 1.0}, **extra}


def _dados_sinteticos(dur=20.0, fa=15.0, vel_px=0.6):
    """Medições de um take liso: movimento constante, bem exposto, nítido."""
    n = int(dur * fa)
    t = np.arange(n) / fa
    return {"t": t.astype(np.float32), "luma": np.full(n, 120, np.float32),
            "contraste": np.full(n, 50, np.float32), "nitidez": np.full(n, 500, np.float32),
            "dx": np.full(n, vel_px, np.float32), "dy": np.zeros(n, np.float32),
            "resp": np.full(n, 0.5, np.float32), "cor": np.full(n, 30, np.float32),
            "cortes": [], "fps_analise": fa}


def _info(nome="a.mp4", dur=20.0):
    return midia.InfoVideo(Path(nome), 3840, 2160, 30.0, dur, 0, "hevc", "yuv420p", "bt709")


class Triagem(unittest.TestCase):
    def test_foi_manual_deduz_de_triagens_antigas(self):
        self.assertFalse(triagem.foi_manual(_cena("c1")))                                   # aprovada pelo automático
        self.assertFalse(triagem.foi_manual(_cena("c2", selecionada=False, motivo="tremido")))
        self.assertTrue(triagem.foi_manual(_cena("c3", motivo="início: arranque brusco")))  # reativada
        self.assertTrue(triagem.foi_manual(_cena("c4", selecionada=False)))                 # tirada
        self.assertTrue(triagem.foi_manual(_cena("c5", manual=True)))
        editada = _cena("c6", inicio=3.0)
        editada["curva_t0"] = 1.0                                                           # início editado no JSON
        self.assertTrue(triagem.foi_manual(editada))

    def test_ids_estaveis(self):
        anterior = {"proximo_id": 8, "cenas": [_cena("c003", inicio=0.5, fim=10.0), _cena("c007", inicio=12, fim=19)]}
        novas = [triagem.Cena("", "a.mp4", 0.7, 10.0, 9.3, "horizontal", True, 8, ""),   # quase igual à c003
                 triagem.Cena("", "a.mp4", 10.5, 11.5, 1, "horizontal", False, 5, "x"),  # nova
                 triagem.Cena("", "b.mp4", 0.5, 9.0, 8.5, "horizontal", True, 8, "")]    # outro arquivo
        proximo, mantidos = triagem.atribuir_ids(novas, anterior)
        self.assertEqual(novas[0].id, "c003")
        self.assertEqual({novas[1].id, novas[2].id}, {"c008", "c009"})  # nunca reaproveita número antigo
        self.assertEqual((proximo, mantidos), (10, 1))

    def test_primeira_triagem_numera_em_sequencia(self):
        novas = [triagem.Cena("", "a.mp4", k, k + 1, 1, "horizontal", True, 8, "") for k in range(3)]
        triagem.atribuir_ids(novas, None)
        self.assertEqual([c.id for c in novas], ["c001", "c002", "c003"])

    def test_escolha_manual_sobrevive_a_reavaliar(self):
        p = triagem.Parametros(corte_auto=False)
        dados = _dados_sinteticos()
        auto, _ = triagem.avaliar(_info(), dados, p, 500.0)
        self.assertEqual([c.selecionada for c in auto], [True])  # take liso = uma cena aprovada
        tirada = _cena("c042", inicio=6.0, fim=9.0, selecionada=False, manual=True)
        cenas, _ = triagem.avaliar(_info(), dados, p, 500.0, [tirada])
        manual = [c for c in cenas if c.manual]
        self.assertEqual(len(manual), 1)
        self.assertEqual((manual[0].id, manual[0].inicio, manual[0].fim, manual[0].selecionada),
                         ("c042", 6.0, 9.0, False))
        for c in cenas:  # o automático foi recortado em volta do trecho manual
            if not c.manual:
                self.assertEqual(midia.sobreposicao(c.inicio, c.fim, 6.05, 8.95), 0)
        self.assertTrue(any(c.selecionada and c.fim <= 6.0 for c in cenas))
        self.assertTrue(any(c.selecionada and c.inicio >= 9.0 for c in cenas))

    def test_corta_drone_parado_no_comeco(self):
        dados = _dados_sinteticos(dur=20.0, vel_px=3.0)
        dados["dx"][:45] = 0.0  # 3 s parado antes de começar a mover
        s = triagem.series(dados, triagem.Parametros())
        ci, _, motivo, _ = triagem.cortes_pontas(s, 20.0, triagem.Parametros())
        self.assertGreater(ci, 2.5)
        self.assertEqual(motivo, "parado antes de mover")


def _musica(bpm=120.0, dur=90.0):
    per = 60 / bpm
    batidas = np.arange(0, dur, per)
    t_e = np.arange(0, dur, 0.05)
    return ritmo.Musica(Path("x.mp3"), dur, bpm, batidas, batidas[::4], np.full(len(t_e), 0.5), t_e)


class Ritmo(unittest.TestCase):
    def test_grade_corta_na_batida_e_respeita_o_range(self):
        m = _musica()
        cortes = ritmo.grade_variavel(m, 8.0, 38.0, 1.5, 3.5)
        self.assertEqual((cortes[0], cortes[-1]), (8.0, 38.0))
        for c in cortes:
            self.assertLess(min(abs(m.batidas - c)), 1e-6)
        duracoes = np.diff(cortes)
        self.assertTrue(np.all(duracoes >= 1.5 - 1e-6) and np.all(duracoes <= 3.5 + 1e-6), duracoes)

    def test_trecho_alinhado_a_compasso(self):
        m = _musica()
        a, b = ritmo.escolher_trecho(m, 20, 15, 30)
        self.assertLess(min(abs(m.compassos - a)), 1e-6)
        self.assertAlmostEqual(b - a, 20, delta=m.periodo * 4)

    def test_cache_da_analise(self):
        with tempfile.TemporaryDirectory() as d:
            musica = Path(d) / "m.mp3"
            musica.write_bytes(b"x")
            chamadas = []

            def falsa(c):
                chamadas.append(c)
                return _musica()
            with mock.patch.object(ritmo, "PASTA_CACHE", Path(d) / "cache"), \
                    mock.patch.object(ritmo, "_analisar", side_effect=falsa):
                m1 = ritmo.analisar(musica)
                m2 = ritmo.analisar(musica)
            self.assertEqual(len(chamadas), 1)
            self.assertEqual(m1.bpm, m2.bpm)
            np.testing.assert_allclose(m1.batidas, m2.batidas)


class Montagem(unittest.TestCase):
    def test_usos_por_sobreposicao_e_nao_por_id(self):
        cenas = [_cena("c010", inicio=0.5, fim=12.0), _cena("c011", "b.mp4", 1.0, 9.0)]
        antiga = {"planos": [{"cena": "c001", "arquivo": "a.mp4", "inicio_fonte": 3.0, "dur_fonte": 2.0},
                             {"cena": "c002", "arquivo": "z.mp4", "inicio_fonte": 0.0, "dur_fonte": 2.0}]}
        self.assertEqual(montagem.usos_anteriores(cenas, [antiga]), {"c010": 1})

    def test_melhor_pedaco_pela_curva(self):
        c = _cena("c1", inicio=0.0, fim=10.0)
        c["curva"] = [0.2] * 20 + [0.9] * 12 + [0.2] * 8  # trecho bom entre 5 s e 8 s
        ini = montagem._melhor_inicio(c, 3.0, [], None)
        self.assertAlmostEqual(ini, 5.0, delta=0.11)

    def test_fator_rampa(self):
        self.assertEqual(montagem._fator_rampa(1.0), 1.0)
        self.assertAlmostEqual(montagem._fator_rampa(2.0), 1 / math.log(2))

    def test_limpa_sobras_de_render_interrompido(self):
        with tempfile.TemporaryDirectory() as d:
            fmt, final = Path(d) / "reels", Path(d) / "final"
            (fmt / "musica.tmp" / "clipes").mkdir(parents=True)
            (fmt / "musica").mkdir()
            final.mkdir()
            (final / "voo_musica_reels.mp4.tmp").write_bytes(b"x")
            (final / "voo_musica_reels.mp4").write_bytes(b"x")
            montagem.limpar_temporarios(fmt, final)
            self.assertEqual(sorted(p.name for p in fmt.iterdir()), ["musica"])
            self.assertEqual(sorted(p.name for p in final.iterdir()), ["voo_musica_reels.mp4"])


class Vertical(unittest.TestCase):
    def test_recorte_manual_sobrevive_a_re_triar(self):
        planos = {"c005": {"arquivo": "a.mp4", "inicio": 0.5, "fim": 12.0, "orientacao": "horizontal",
                           "modo": "fixo", "x": 0.3, "manual": True}}
        cena_nova = _cena("c044", inicio=1.2, fim=11.8)  # mesma cena, cortes um pouco diferentes
        self.assertEqual(vertical.plano_da_cena(planos, cena_nova)["x"], 0.3)
        migrados = vertical.migrar_planos(planos, [cena_nova, _cena("c045", "b.mp4")])
        self.assertEqual(list(migrados), ["c044"])
        self.assertEqual((migrados["c044"]["inicio"], migrados["c044"]["manual"]), (1.2, True))
        self.assertIsNone(vertical.plano_da_cena(planos, _cena("c046", inicio=11.0, fim=30.0)))

    def test_expr_x_fixo(self):
        self.assertEqual(vertical._expr_x({"x": 0.5}, 0.0, 3840, 1216), str(round(0.5 * 3840 - 608)))


class Cor(unittest.TestCase):
    def test_ajuste_exposicao_e_suave(self):
        self.assertEqual(cor.ajuste_exposicao(120, 120), 1.0)
        self.assertLessEqual(cor.ajuste_exposicao(40, 200), 1.12)
        self.assertGreaterEqual(cor.ajuste_exposicao(240, 30), 0.9)

    def test_gamas_puxam_para_a_mediana(self):
        cenas = [_cena("escura"), _cena("media"), _cena("clara")]
        for c, b in zip(cenas, (90.0, 120.0, 150.0)):
            c["metricas"]["brilho"] = b
        g = cor_preview.gamas_normalizacao(cenas)
        self.assertEqual(g["media"], 1.0)
        self.assertGreater(g["escura"], 1.0)  # eq: gama > 1 clareia
        self.assertLess(g["clara"], 1.0)

    def test_cadeia_cor(self):
        cadeia = cor.cadeia_cor(cor.Tratamento("natural"), 1.05, "yuv420p")
        self.assertIn("eq=gamma=1.05", cadeia)
        self.assertIn("curves=master=", cadeia)
        self.assertTrue(cadeia.endswith("format=yuv420p"))


class Gabarito(unittest.TestCase):
    def test_registra_e_le(self):
        with tempfile.TemporaryDirectory() as d:
            pasta = Path(d)
            gabarito.registrar(pasta, "tirar", _cena("c001"))
            gabarito.registrar(pasta, "recorte_manual", _cena("c002"), x=0.4)
            with gabarito.arquivo(pasta).open("a", encoding="utf-8") as f:
                f.write('{"linha cortada')  # queda no meio da escrita não quebra a leitura
            eventos = gabarito.ler(pasta)
            self.assertEqual([e["evento"] for e in eventos], ["tirar", "recorte_manual"])
            self.assertEqual(eventos[1]["x"], 0.4)
            json.dumps(eventos)


if __name__ == "__main__":
    unittest.main()
