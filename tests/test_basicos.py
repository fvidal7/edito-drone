"""Testes rápidos das funções puras (sem ffmpeg, sem vídeo). Rode: .venv\\Scripts\\python -m unittest"""
import json
import math
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from dronetools import cor, cor_preview, gabarito, midia, montagem, ritmo, telemetria, triagem, vertical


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


def _dados_v2(dur=20.0, fa=15.0, escala=0.0, dx=0.6):
    """Medições da análise v2 (fluxo óptico): deslocamento, giro e escala por frame."""
    d = _dados_sinteticos(dur, fa, dx)
    n = len(d["t"])
    d.update({"mx": np.full(n, dx, np.float32), "my": np.zeros(n, np.float32), "giro": np.zeros(n, np.float32),
              "escala": np.full(n, escala, np.float32), "pontos": np.full(n, 200, np.float32),
              "estouro": np.zeros(n, np.float32), "empastado": np.zeros(n, np.float32),
              "interesse": np.full(n, 0.2, np.float32)})
    return d


def _telemetria(dur=20.0, frente=10.0, fps=30.0):
    """Telemetria bruta (como telemetria.ler) de um voo reto para o norte a `frente` m/s."""
    t = np.arange(int(dur * fps)) / fps
    z = np.zeros(len(t))
    return {"t": t, "vn": z + frente, "ve": z.copy(), "vd": z.copy(), "a_incl": z.copy(), "a_rol": z.copy(),
            "a_rumo": z.copy(), "g_incl": z - 10, "g_rol": z.copy(), "g_rumo": z.copy(), "altura": z + 60,
            "lat": z - 22.9, "lon": z - 42.5, "iso": z + 100, "kelvin": z + 5600, "info": {"modelo": "teste"}}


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
        auto, _ = triagem.avaliar(_info(), dados, p)
        self.assertEqual([c.selecionada for c in auto], [True])  # take liso = uma cena aprovada
        tirada = _cena("c042", inicio=6.0, fim=9.0, selecionada=False, manual=True)
        cenas, _ = triagem.avaliar(_info(), dados, p, manuais=[tirada])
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

    def test_avanco_pela_escala_da_imagem(self):
        """Análise v2: voo para frente olhando longe quase não desliza o quadro, mas a imagem cresce."""
        dados = _dados_v2(escala=0.0035, dx=0.05)  # +5 %/s de escala a 15 fps
        cenas, _ = triagem.avaliar(_info(), dados, triagem.Parametros(corte_auto=False))
        aprovadas = [c for c in cenas if c.selecionada]
        self.assertEqual([c.manobra for c in aprovadas], ["avanço"])
        self.assertGreater(aprovadas[0].metricas["velocidade_pct_s"], 2.0)  # antes: ~0,2 %/s ("parado")

    def test_telemetria_define_manobra_e_nao_corta_voo_rapido(self):
        dados = _dados_v2()  # a imagem quase não anda...
        dados["dx"][:] = dados["mx"][:] = 0.0
        tel = _telemetria(frente=15.0)  # ...mas o drone voa a 15 m/s para frente
        p = triagem.Parametros()
        s = triagem.series(dados, p, tel=tel)
        _, _, motivo, _ = triagem.cortes_pontas(s, 20.0, p)
        self.assertEqual(motivo, "")  # não é "parado antes de mover"
        cenas, resumo = triagem.avaliar(_info(), dados, p, tel=tel)
        aprovadas = [c for c in cenas if c.selecionada]
        self.assertEqual(aprovadas[0].manobra, "avanço rápido")
        self.assertEqual(aprovadas[0].metricas["velocidade_m_s"], 15.0)
        self.assertGreater(aprovadas[0].metricas["energia"], 0.9)
        self.assertEqual(resumo["telemetria"]["velocidade_max_m_s"], 15.0)

    def test_tomada_longa_dividida_por_manobra(self):
        dados = _dados_v2(dur=24.0)
        tel = _telemetria(dur=24.0, frente=5.0)
        tel["a_rumo"] = np.where(tel["t"] < 12, 0.0, 20.0 * (tel["t"] - 12))  # 2ª metade: gira 20°/s
        tel["vn"] = np.where(tel["t"] < 12, 5.0, 0.0)  # e para de avançar
        p = triagem.Parametros(corte_auto=False)
        cenas, resumo = triagem.avaliar(_info(dur=24.0), dados, p, tel=tel)
        aprovadas = [c for c in cenas if c.selecionada]
        self.assertEqual([c.manobra for c in aprovadas], ["avanço", "giro"])
        self.assertAlmostEqual(resumo["trocas_de_manobra"][0], 12.0, delta=1.0)
        sem_divisao, _ = triagem.avaliar(_info(dur=24.0), dados, triagem.Parametros(corte_auto=False, manobra_min=0),
                                         tel=tel)
        self.assertEqual(sum(c.selecionada for c in sem_divisao), 1)

    def test_segmentos_absorvem_trechos_curtos(self):
        cod = np.array([1] * 60 + [6] * 10 + [1] * 60 + [7] * 60)  # 4 s avanço, 0,7 s giro, 4 s avanço, 4 s órbita
        self.assertEqual(triagem.segmentos_manobra(cod, 15.0, 3.0), [130])

    def test_limites_adaptativos(self):
        p = triagem.Parametros()
        gimbal = [{"tremor": np.full(100, 0.01), "aceleracao": np.full(100, 2.0)}]  # tremor desprezível
        lim = triagem.limites_voo(gimbal, p)
        self.assertEqual((lim["tremor"], lim["acel"]), (triagem.PISO_TREMOR, triagem.PISO_ACEL))  # piso
        ruim = [{"tremor": np.linspace(0.1, 0.6, 100), "aceleracao": np.linspace(10, 90, 100)}]
        lim = triagem.limites_voo(ruim, p)
        self.assertEqual((lim["tremor"], lim["acel"]), (p.tremor_max, p.acel_max))  # nunca passa do teto
        self.assertFalse(triagem.limites_voo(ruim, triagem.Parametros(limites_adaptativos=False))["adaptativo"])

    def test_nota_relativa_espalha_as_boas(self):
        pesos = triagem.carregar_pesos()
        cenas = []
        for k, cor_ in enumerate((20.0, 25.0, 30.0, 35.0, 40.0)):
            comp = {"estabilidade": 0.95, "suavidade": 0.9, "foco": 1.0, "exposicao": 1.0, "contraste": 0.8,
                    "cor": cor_ / 50, "interesse": 0.5, "manobra": 0.85}
            bruto = {**comp, "estabilidade": -0.01, "suavidade": -1.0, "contraste": 44.0, "cor": cor_}
            c = triagem.Cena(f"c{k}", "a.mp4", 0, 8, 8, "horizontal", True, 0, "",
                             metricas={"componentes": comp, "bruto": bruto})
            c.nota = triagem.nota_de(comp, 8, pesos)
            cenas.append(c)
        antes = cenas[-1].nota - cenas[0].nota
        triagem.relativizar(cenas, pesos)
        self.assertGreater(cenas[-1].nota - cenas[0].nota, antes)
        self.assertEqual(sorted(cenas, key=lambda c: c.nota), cenas)


class Telemetria(unittest.TestCase):
    @staticmethod
    def _varint(v):
        v &= (1 << 64) - 1
        out = bytearray()
        while True:
            b = v & 0x7F
            v >>= 7
            out.append(b | (0x80 if v else 0))
            if not v:
                return bytes(out)

    def _msg(self, campos):
        import struct
        out = b""
        for num, v in campos:
            if isinstance(v, bytes):
                out += self._varint(num << 3 | 2) + self._varint(len(v)) + v
            elif isinstance(v, float):
                out += self._varint(num << 3 | 5) + struct.pack("<f", v)
            else:
                out += self._varint(num << 3) + self._varint(v)
        return out

    def test_decodifica_pacote(self):
        m = self._msg
        pacote = m([(3, m([(2, m([(7, m([(1, 100.0)])), (24, m([(1, 5735)]))])),
                           (3, m([(2, m([(1, 6.9), (2, 12.6)])), (3, m([(1, -263), (3, 620)])),
                                  (5, m([(1, 62100.0)]))])),
                           (4, m([(3, m([(1, -63)]))]))]))])
        d = telemetria._decodificar(pacote)
        self.assertEqual(d["kelvin"], 5735)
        self.assertEqual(d["a_incl"], -263)  # varint negativo (int32 em 64 bits)
        self.assertEqual(d["a_rumo"], 620)
        self.assertAlmostEqual(d["ve"], 12.6, places=5)
        self.assertIsNone(d["vd"])  # campo zero é omitido pelo protobuf
        self.assertEqual(d["g_incl"], -63)
        self.assertEqual(telemetria.pegar(pacote, (3, 3, 5, 1)), 62100.0)

    def test_referencial_da_camera(self):
        tel = _telemetria(frente=0.0)
        tel["vn"][:], tel["ve"][:] = 6.9, 12.6
        tel["a_rumo"][:] = 62.0  # aponta para onde voa
        d = telemetria.derivar(tel)
        self.assertAlmostEqual(float(np.median(d["frente"])), 14.36, delta=0.05)
        self.assertLess(abs(float(np.median(d["lado"]))), 0.2)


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

    def test_expr_recorte_fixo(self):
        self.assertEqual(vertical.expr_recorte({"x": 0.5}, 0.0, 3840, 1216), str(round(0.5 * 3840 - 608)))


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
