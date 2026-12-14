"""Fase D: estrutura da música (seções, frases, acentos, fim natural), gancho por impacto, continuidade e
variedade de manobras, melhor pedaço por manobra, velocidade (fps, conform, câmera lenta), vídeos postados
e as rotas de vídeos prontos. Funções puras ou com arquivos temporários — sem ffmpeg e sem vídeo."""
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from dronetools import gabarito, midia, montagem, ritmo


def _musica_estruturada(bpm=120.0, dur=120.0):
    """4/4 a 120 BPM (compasso de 2 s, frase de 8 s): intro calma 0-16 s, verso 16-48 s, refrão forte
    (com salto de +6 dB: o drop) 48-80 s, verso 80-112 s."""
    per = 60 / bpm
    batidas = np.arange(0, dur, per)
    compassos = batidas[::4]
    t_e = np.arange(0, dur, 0.05)
    energia = np.where(t_e < 16, 0.3, np.where((t_e >= 48) & (t_e < 80), 1.0, 0.5))
    secoes = np.array([[0.0, 16.0], [16.0, 48.0], [48.0, 80.0], [80.0, 112.0]])
    frases = np.concatenate([np.arange(a, b, 8.0) for a, b in secoes])
    return ritmo.Musica(Path("x.mp3"), dur, bpm, batidas, compassos, energia, t_e, secoes=secoes,
                        sec_grupo=np.array([0, 1, 2, 1]), sec_energia=np.array([0.3, 0.5, 1.0, 0.5]),
                        sec_salto=np.array([0.0, 4.0, 6.0, -6.0]), frases=frases,
                        acentos=np.array([48.0, 60.0]), forca_acentos=np.array([1.0, 0.8]),
                        ataques=np.arange(0, dur, 0.25), fim_som=116.0)


def _cena(id_, arquivo, inicio=1.0, fim=12.0, nota=7.0, energia=0.5, manobra="avanço", **met):
    return {"id": id_, "arquivo": arquivo, "inicio": inicio, "fim": fim, "duracao": round(fim - inicio, 2),
            "orientacao": "horizontal", "selecionada": True, "nota": nota, "motivo": "", "manobra": manobra,
            "curva_t0": inicio, "curva": [], "miniatura": "", "estrela": False, "nunca": False, "manual": False,
            "metricas": {"brilho": 120.0, "velocidade_pct_s": 2.0, "energia": energia, **met}}


class EstruturaDaMusica(unittest.TestCase):
    def test_trecho_comeca_em_secao_e_termina_em_frase(self):
        m = _musica_estruturada()
        t = ritmo.trecho(m, 20, 15, 60)
        self.assertEqual(t.inicio, 48.0)  # o refrão, que entra no drop
        self.assertTrue(t.drop and t.secao_inicio)
        self.assertIn(t.fim, set(ritmo.limites_frase(m)))
        self.assertIn(t.final, ("frase", "secao"))
        self.assertIn("drop", t.descrever())

    def test_inicio_escolhido_conta_frases_a_partir_dele(self):
        m = _musica_estruturada()
        t = ritmo.trecho(m, 16, 15, 60, inicio=21.9)  # cai no compasso de 22 s
        self.assertEqual(t.inicio, 22.0)
        self.assertEqual((t.fim - t.inicio) % 8.0, 0.0)  # múltiplo de frase (4 compassos)
        self.assertEqual(ritmo.final_de(m, t.inicio, t.fim), "frase")
        self.assertEqual(ritmo.final_de(m, 22.0, 28.0), "compasso")  # 3 compassos: meio da frase
        self.assertEqual(ritmo.final_de(m, 22.0, 32.0), "frase")     # 32 s fecha uma frase da música

    def test_fadeout_so_falta_no_fim_da_musica(self):
        m = _musica_estruturada()
        self.assertAlmostEqual(ritmo.fade_audio("frase", 20), 1.5)
        self.assertAlmostEqual(ritmo.fade_audio("secao", 20), 1.5)
        self.assertLess(ritmo.fade_audio("musica", 20), 0.05)
        self.assertAlmostEqual(ritmo.fade_audio("compasso", 20), 1.5)
        self.assertAlmostEqual(ritmo.fade_audio(None, 5), 1.0)  # vídeo curto: até 1/5 da duração
        self.assertEqual(ritmo.final_de(m, 80.0, 116.0), "musica")

    def test_drop_recebe_corte(self):
        m = _musica_estruturada()
        cortes = ritmo.grade_variavel(m, 40.0, 64.0, 1.5, 3.5)
        self.assertIn(48.0, [round(c, 3) for c in cortes])
        for c in cortes:
            self.assertLess(min(abs(m.batidas - c)), 1e-6)

    def test_corte_prefere_acento(self):
        m = _musica_estruturada()
        m.acentos, m.forca_acentos = np.array([]), np.array([])
        sem = [round(c, 3) for c in ritmo.grade_variavel(m, 48.0, 64.0, 2.0, 3.5)]
        m.acentos, m.forca_acentos = np.array([51.5]), np.array([1.0])  # tempo 4 de um compasso
        com = [round(c, 3) for c in ritmo.grade_variavel(m, 48.0, 64.0, 2.0, 3.5)]
        self.assertNotIn(51.5, sem)
        self.assertIn(51.5, com)

    def test_metro_quatro_e_tres(self):
        n = 64
        forca4 = np.tile([3.0, 1.0, 1.5, 1.0], n // 4)
        self.assertEqual(ritmo._metro(forca4, np.zeros(n)), (4, 0))
        forca3 = np.tile([1.0, 3.0, 1.0], 22)
        self.assertEqual(ritmo._metro(forca3, np.zeros(len(forca3))), (3, 1))

    def test_secoes_alinhadas_a_frase(self):
        tot = np.zeros(40)
        tot[[9, 17]] = [1.0, 0.9]                     # picos um compasso depois da grade
        tot[[8, 16, 24]] = [0.7, 0.7, 0.7]            # grade de frases (múltiplos de 4) quase tão forte
        tot[[28, 32, 36]] = 0.2                       # novidade fraca, mas também na grade
        self.assertEqual(ritmo._limites_secao(tot), [0, 8, 16, 24])

    def test_secoes_rotuladas(self):
        s = ritmo.secoes_de(_musica_estruturada())
        self.assertEqual([x["rotulo"] for x in s], ["intro", "B", "C", "B"])  # o verso volta igual
        self.assertEqual(s[2]["nivel"], "forte")

    def test_agito_pela_densidade(self):
        m = _musica_estruturada()
        calma = montagem.agito_musica(m, 0, 16)
        m.ataques = np.arange(0, m.duracao, 0.15)
        self.assertGreater(montagem.agito_musica(m, 0, 16), calma)

    def test_sem_estrutura_cai_no_padrao(self):
        per = 0.5
        batidas = np.arange(0, 90, per)
        t_e = np.arange(0, 90, 0.05)
        m = ritmo.Musica(Path("x.mp3"), 90.0, 120.0, batidas, batidas[::4], np.full(len(t_e), 0.5), t_e)
        self.assertEqual(len(ritmo.secoes_de(m)), 1)
        t = ritmo.trecho(m, 20, 15, 30)
        self.assertIn(round(t.fim, 3), {round(x, 3) for x in ritmo.limites_frase(m)} | {90.0})


class EscolhaMusical(unittest.TestCase):
    def test_gancho_por_impacto(self):
        parada = _cena("c1", "a.mp4", nota=8.0, energia=0.1, manobra="pairando")
        revela = _cena("c2", "b.mp4", nota=7.6, energia=0.6, manobra="revelação")
        self.assertGreater(montagem.impacto(revela), montagem.impacto(parada))
        self.assertEqual(montagem._ordenar([parada, revela])[0]["id"], "c2")

    def test_inversao_de_movimento_custa(self):
        dir_ = _cena("c1", "a.mp4", fluxo_x=5.0)
        esq = _cena("c2", "b.mp4", fluxo_x=-5.0)
        dir2 = _cena("c3", "c.mp4", fluxo_x=4.0)
        self.assertGreater(montagem.custo_vizinhos(dir_, esq), montagem.custo_vizinhos(dir_, dir2))

    def test_sem_tres_manobras_iguais_seguidas(self):
        m = _musica_estruturada()
        cenas = [_cena(f"c{k}", f"f{k}.mp4", energia=0.5, manobra="órbita") for k in range(3)] \
            + [_cena(f"c{k}", f"f{k}.mp4", energia=0.5, manobra="subida") for k in range(3, 6)]
        slots = [(48.0 + 2 * k, 50.0 + 2 * k) for k in range(6)]
        ordem = montagem._atribuir(cenas, slots, m, gancho=False)
        nomes = [montagem.manobra_base(c) for c in ordem]
        for a, b, c in zip(nomes, nomes[1:], nomes[2:]):
            self.assertFalse(a == b == c, nomes)

    def test_ranking_prefere_variedade(self):
        cenas = [_cena(f"c{k}", f"f{k}.mp4", nota=8.0 - 0.05 * k, manobra="órbita") for k in range(4)] \
            + [_cena("c9", "f9.mp4", nota=7.6, manobra="subida")]
        rank = montagem.ranking(cenas, 1.0, Path("."))
        # a partir da 3ª órbita a repetição pesa: a subida (nota menor) entra antes da 4ª
        self.assertEqual([c["id"] for c in rank], ["c0", "c1", "c2", "c9", "c3"])

    def test_melhor_pedaco_por_manobra(self):
        rev = _cena("c1", "a.mp4", 0.0, 10.0, manobra="revelação")
        rev["curva"] = [0.9] * 40
        self.assertAlmostEqual(montagem._melhor_inicio(rev, 3.0, [], None), 7.0, delta=0.11)  # no fim
        self.assertAlmostEqual(montagem._melhor_inicio(rev, 3.0, [], None, "gancho"), 0.0, delta=0.11)
        orb = dict(rev, manobra="órbita")
        self.assertAlmostEqual(montagem._melhor_inicio(orb, 3.0, [], None), 3.5, delta=0.11)  # no meio

    def test_drop_puxa_cena_de_impacto(self):
        m = _musica_estruturada()
        fraca = [_cena(f"c{k}", f"f{k}.mp4", nota=5.0, energia=0.5) for k in range(4)]
        forte = _cena("c9", "f9.mp4", nota=9.5, energia=0.5, manobra="revelação")
        slots = [(40.0, 44.0), (44.0, 48.0), (48.0, 52.0), (52.0, 56.0), (56.0, 60.0)]
        ordem = montagem._atribuir(fraca + [forte], slots, m, gancho=False, drop=48.0)
        self.assertEqual(ordem[2]["id"], "c9")


class Velocidade(unittest.TestCase):
    def test_fator(self):
        self.assertEqual(montagem.fator_velocidade(29.97, 29.97, False, True), 1.0)
        self.assertAlmostEqual(montagem.fator_velocidade(29.97, 23.976, True, True), 0.8, places=3)
        self.assertEqual(montagem.fator_velocidade(29.97, 23.976, False, True), 1.0)
        self.assertAlmostEqual(montagem.fator_velocidade(59.94, 29.97, False, True), 0.5, places=3)
        self.assertEqual(montagem.fator_velocidade(59.94, 29.97, False, False), 1.0)

    def test_camera_lenta_rende_mais_material(self):
        c = _cena("c1", "a.mp4", 0.0, 4.0)
        c["_fator"] = 0.5
        self.assertAlmostEqual(montagem._tela(c), 8.0)
        self.assertEqual(montagem._pico(c, 2.0, 2.0, 99.0), 1.0)  # câmera lenta não leva rampa

    def test_fps_do_plano(self):
        self.assertEqual(montagem.fps_de({"fps": "24000/1001"}), (24000, 1001))
        self.assertEqual(montagem.fps_de({}), (30000, 1001))
        self.assertEqual(montagem._timescale((25, 1)), 25000)

    def test_recalcular_em_24_fps(self):
        m = _musica_estruturada()
        with tempfile.TemporaryDirectory() as d:
            cenas = [_cena(f"c{k}", f"f{k}.mp4", 0.0, 20.0) for k in range(3)]
            for c in cenas:
                c["_fator"] = 0.8
            tri = {"cenas": cenas, "arquivos": [{"arquivo": c["arquivo"], "duracao": 30.0} for c in cenas]}
            ctx = montagem.Contexto(Path(d), montagem.FORMATOS["reels"], tri, cenas, m)
            planos = [dict(n=k + 1, cena=c["id"], arquivo=c["arquivo"], orientacao="horizontal", nota=7.0,
                           inicio_fonte=0.0, dur_fonte=2.0, dur_saida=2.0, quadros=48, inicio_saida=0.0,
                           musica_inicio=0.0, velocidade="1x", rampa=1.0, gama=1.0, batidas=4, travado=False)
                      for k, c in enumerate(cenas)]
            doc = {"formato": "reels", "musica": "x.mp3", "bpm": 120.0, "musica_inicio": 48.0, "fps": "24000/1001",
                   "plano_min": 1.5, "plano_max": 3.5, "opcoes": {}, "planos": planos, "fade_audio": 0.3}
            montagem.recalcular(ctx, doc)
            self.assertEqual(sum(p["quadros"] for p in doc["planos"]), round(6.0 * 24000 / 1001))
            for p in doc["planos"]:
                self.assertAlmostEqual(p["dur_fonte"], p["dur_saida"] * 0.8, places=2)
                self.assertTrue(p["velocidade"].startswith("câmera lenta"))
            self.assertEqual(doc["planos"][0]["papel"], "gancho")
            self.assertEqual(doc["trecho"]["final"], "compasso")  # 48 → 54 s: 3 compassos, meio da frase
            self.assertAlmostEqual(doc["fade_audio"], 1.2)  # 6 s de vídeo: 1/5
            doc["planos"][2]["batidas"] = 8  # 48 → 56 s: 4 compassos = uma frase
            montagem.recalcular(ctx, doc)
            self.assertEqual(doc["trecho"]["final"], "frase")
            self.assertAlmostEqual(doc["fade_audio"], 1.5)


class VideosPostados(unittest.TestCase):
    def _voo(self, d: Path) -> Path:
        pasta = Path(d) / "voo"
        v = pasta / midia.PASTA_SAIDA / "reels" / "musica"
        v.mkdir(parents=True)
        final = pasta / midia.PASTA_SAIDA / "final"
        final.mkdir()
        (final / "voo_musica_reels.mp4").write_bytes(b"0" * 100)
        doc = {"formato": "reels", "versao_montagem": 1, "musica": "m.mp3", "final": str(final / "voo_musica_reels.mp4"),
               "planos": [{"cena": "c1", "arquivo": "a.mp4", "inicio_fonte": 2.0, "dur_fonte": 2.0}]}
        (v / "montagem.json").write_text(json.dumps(doc), encoding="utf-8")
        return pasta

    def test_penalidade_so_das_postadas(self):
        with tempfile.TemporaryDirectory() as d:
            pasta = self._voo(Path(d))
            cenas = [_cena("c1", "a.mp4", 0.0, 10.0)]
            self.assertEqual(montagem.penalidade_postadas(cenas, pasta), {})
            arq = pasta / midia.PASTA_EDICAO / "reels" / "musica" / "montagem.json"  # veio da _saida
            j = json.loads(arq.read_text(encoding="utf-8"))
            j["postado"] = "2026-11-30T10:00:00"
            arq.write_text(json.dumps(j), encoding="utf-8")
            self.assertEqual(montagem.penalidade_postadas(cenas, pasta), {"c1": montagem.PENALIDADE_POSTADA})

    def test_rotas_postado_e_apagar(self):
        import app

        with tempfile.TemporaryDirectory() as d:
            pasta = self._voo(Path(d))
            cli = app.app.test_client()
            corpo = {"pasta": str(pasta), "nome": "voo_musica_reels.mp4"}
            r = cli.post("/api/final/postado", json={**corpo, "postado": True})
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.get_json()["finais"][0]["postado"])
            self.assertEqual(cli.post("/api/final/apagar", json=corpo).status_code, 409)  # postado: protegido
            cli.post("/api/final/postado", json={**corpo, "postado": False})
            r = cli.post("/api/final/apagar", json=corpo)
            self.assertEqual(r.status_code, 200)
            for p in (midia.PASTA_SAIDA, midia.PASTA_EDICAO):
                self.assertFalse((pasta / p / "reels" / "musica").exists())
            self.assertEqual(r.get_json()["finais"], [])
            eventos = [e["evento"] for e in gabarito.ler(pasta)]
            self.assertEqual(eventos, ["versao_postada", "versao_despostada", "versao_apagada"])

    def test_finais_na_pasta_de_videos_prontos(self):
        """Vídeos prontos novos ficam numa pasta só (fora do voo): o voo lista só os seus, achados pelo montagem.json."""
        import app
        from unittest import mock

        with tempfile.TemporaryDirectory() as d:
            prontos = Path(d) / "videos prontos IA"
            prontos.mkdir()
            pasta = Path(d) / "voo"
            v = pasta / midia.PASTA_SAIDA / "reels" / "musica"
            v.mkdir(parents=True)
            video = prontos / "voo_musica_reels.mp4"
            video.write_bytes(b"0" * 100)
            (prontos / "voo_musica_reels_capa.jpg").write_bytes(b"0")
            (prontos / "outro_voo_musica_reels.mp4").write_bytes(b"0")  # de outro voo: não aparece
            doc = {"formato": "reels", "versao_montagem": 1, "musica": "m.mp3", "final": str(video), "planos": []}
            (v / "montagem.json").write_text(json.dumps(doc), encoding="utf-8")
            with mock.patch.object(midia, "PASTA_FINAIS", prontos):
                cli = app.app.test_client()
                finais = app._finais(pasta.resolve())
                self.assertEqual([f["nome"] for f in finais], ["voo_musica_reels.mp4"])
                r = cli.get("/arquivo", query_string={"pasta": str(pasta), "rel": finais[0]["rel"]})
                self.assertEqual(r.status_code, 200)
                r.close()
                r = cli.get("/arquivo", query_string={"pasta": str(pasta), "rel": finais[0]["capa"]})
                self.assertEqual(r.status_code, 200)
                r.close()
                r = cli.post("/api/final/apagar", json={"pasta": str(pasta), "nome": "voo_musica_reels.mp4"})
                self.assertEqual(r.status_code, 200)
                self.assertFalse(video.exists())
                self.assertTrue((prontos / "outro_voo_musica_reels.mp4").exists())
            # nome fora de _saida/final não passa
            self.assertEqual(cli.post("/api/final/apagar", json={"pasta": str(pasta), "nome": "../x.mp4"}).status_code,
                             404)


if __name__ == "__main__":
    unittest.main()
