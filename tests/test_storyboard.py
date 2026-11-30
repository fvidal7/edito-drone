"""Fase C: plano editável (storyboard), ★/⛔ e edição de cenas, progresso estruturado, cache de planos.
Funções puras ou com arquivos temporários — sem ffmpeg e sem vídeo."""
import io
import json
import os
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import numpy as np

from dronetools import gabarito, laboratorio, midia, montagem, progresso, projeto, ritmo, triagem


def _musica(bpm=120.0, dur=90.0):
    per = 60 / bpm
    batidas = np.arange(0, dur, per)
    t_e = np.arange(0, dur, 0.05)
    energia = 0.3 + 0.4 * (np.sin(t_e / 4) > 0)  # trechos fortes e calmos alternados
    return ritmo.Musica(Path("x.mp3"), dur, bpm, batidas, batidas[::4], energia, t_e)


def _cena(id_, arquivo, inicio, fim, nota=7.0, energia=0.5, **extra):
    return {"id": id_, "arquivo": arquivo, "inicio": inicio, "fim": fim, "duracao": round(fim - inicio, 2),
            "orientacao": "horizontal", "selecionada": True, "nota": nota, "motivo": "", "manobra": "avanço",
            "curva_t0": inicio, "curva": [], "miniatura": "", "estrela": False, "nunca": False, "manual": False,
            "metricas": {"brilho": 120.0, "velocidade_pct_s": 2.0, "energia": energia}, **extra}


def _ctx(pasta, cenas, m=None):
    tri = {"cenas": cenas, "arquivos": [{"arquivo": a, "duracao": 60.0} for a in {c["arquivo"] for c in cenas}]}
    return montagem.Contexto(Path(pasta), montagem.FORMATOS["reels"], tri,
                             [c for c in cenas if c["selecionada"]], m or _musica())


def _doc(ctx, ids, batidas=4, m_ini=8.0):
    por_id = ctx.por_id
    planos = []
    for k, i in enumerate(ids, 1):
        c = por_id[i]
        planos.append(dict(n=k, cena=i, arquivo=c["arquivo"], orientacao="horizontal", nota=c["nota"],
                           inicio_fonte=c["inicio"], dur_fonte=2.0, dur_saida=2.0, quadros=60, inicio_saida=0.0,
                           musica_inicio=0.0, velocidade="1x", rampa=1.0, gama=1.0, batidas=batidas, travado=False))
    doc = {"versao": 2, "formato": "reels", "musica": "x.mp3", "bpm": 120.0, "musica_inicio": m_ini,
           "musica_fim": 0.0, "duracao": 0.0, "plano_min": 1.5, "plano_max": 3.5, "versao_montagem": 1,
           "ordem_takes": "musica", "opcoes": {"rampa": 1.0, "lento": 1.0, "modo": "fixo", "normalizar": True},
           "planos": planos}
    return montagem.recalcular(ctx, doc)


def _cenas_voo(n=8):
    return [_cena(f"c{k:03d}", f"DJI_{k:04d}_D.MP4", 1.0, 12.0, nota=6.0 + k * 0.3, energia=k / n)
            for k in range(1, n + 1)]


def _dados(dur=20.0, fa=15.0):
    n = int(dur * fa)
    t = np.arange(n) / fa
    return {"t": t.astype(np.float32), "luma": np.full(n, 120, np.float32), "contraste": np.full(n, 50, np.float32),
            "nitidez": np.full(n, 500, np.float32), "dx": np.full(n, 0.6, np.float32), "dy": np.zeros(n, np.float32),
            "resp": np.full(n, 0.5, np.float32), "cor": np.full(n, 30, np.float32), "cortes": [], "fps_analise": fa}


class PlanoEditavel(unittest.TestCase):
    def test_recalcular_corta_na_batida_sem_deriva(self):
        with tempfile.TemporaryDirectory() as d:
            ctx = _ctx(d, _cenas_voo())
            doc = _doc(ctx, ["c001", "c002", "c003"], batidas=4)
            self.assertEqual([p["n"] for p in doc["planos"]], [1, 2, 3])
            self.assertEqual(sum(p["quadros"] for p in doc["planos"]), round(6.0 * montagem.FPS))
            self.assertAlmostEqual(doc["duracao"], 6.0, places=3)
            for p in doc["planos"]:
                self.assertLess(min(abs(ctx.m.batidas - p["musica_inicio"])), 1e-3)
                self.assertGreaterEqual(p["inicio_fonte"], 1.0 - 1e-6)  # dentro da cena
                self.assertLessEqual(p["inicio_fonte"] + p["dur_fonte"], 12.0 + 1e-6)

    def test_mover_mantem_duracao_dos_planos(self):
        with tempfile.TemporaryDirectory() as d:
            ctx = _ctx(d, _cenas_voo())
            doc = _doc(ctx, ["c001", "c002", "c003"])
            montagem.mudar_batidas(ctx, doc, 3, 6)
            montagem.mover(ctx, doc, 3, 1)
            self.assertEqual([p["cena"] for p in doc["planos"]], ["c003", "c001", "c002"])
            self.assertEqual([p["batidas"] for p in doc["planos"]], [6, 4, 4])
            self.assertEqual(doc["planos"][1]["inicio_saida"], round(round(3.0 * montagem.FPS) / montagem.FPS, 3))
            self.assertTrue(doc["editado"])

    def test_batidas_respeitam_o_material_da_cena(self):
        with tempfile.TemporaryDirectory() as d:
            cenas = _cenas_voo()
            cenas[0]["fim"], cenas[0]["duracao"] = 4.0, 3.0  # só 3 s de material
            ctx = _ctx(d, cenas)
            doc = _doc(ctx, ["c001", "c002"], batidas=4)
            with self.assertRaises(midia.ErroMidia):
                montagem.mudar_batidas(ctx, doc, 1, 8)  # 4 s > 3 s
            self.assertEqual(doc["planos"][0]["batidas"], 4)
            montagem.mudar_batidas(ctx, doc, 1, 2)
            self.assertAlmostEqual(doc["duracao"], 3.0, places=2)

    def test_trocar_cena_e_recusar_nunca(self):
        with tempfile.TemporaryDirectory() as d:
            cenas = _cenas_voo()
            cenas[7]["nunca"], cenas[7]["selecionada"] = True, False
            ctx = _ctx(d, cenas)
            doc = _doc(ctx, ["c001", "c002"])
            montagem.trocar(ctx, doc, 2, "c005")
            self.assertEqual((doc["planos"][1]["cena"], doc["planos"][1]["arquivo"]), ("c005", "DJI_0005_D.MP4"))
            with self.assertRaises(midia.ErroMidia):
                montagem.trocar(ctx, doc, 2, "c008")
            sug = [c["id"] for c in montagem.sugestoes(ctx, doc, 1)]
            self.assertNotIn("c008", sug)          # ⛔ nunca aparece
            self.assertNotIn("c001", sug)          # nem a própria cena
            self.assertEqual(sug[-1], "c005")      # já usada no vídeo vai para o fim

    def test_sugerida_prefere_selecionada_fora_do_video_e_nao_repete(self):
        with tempfile.TemporaryDirectory() as d:
            cenas = _cenas_voo(8)
            cenas[6]["selecionada"] = False  # c007 fora da seleção
            cenas[7]["nunca"], cenas[7]["selecionada"] = True, False  # c008 ⛔
            ctx = _ctx(d, cenas)
            doc = _doc(ctx, ["c001", "c002", "c003"])
            c, motivo = montagem.sugerida(ctx, doc, 2)
            self.assertIn(c["id"], {"c004", "c005", "c006"})  # selecionada e ainda fora do vídeo
            self.assertIn("nota", motivo)
            lista = montagem.sugestoes(ctx, doc, 2)
            self.assertTrue(lista[0]["sugerida"])
            self.assertEqual(lista[0]["id"], c["id"])
            # cliques seguidos passam pelas outras cenas sem voltar à que saiu
            vistas = ["c002"]
            for _ in range(3):
                saiu, entrou, _m = montagem.sugerir_e_trocar(ctx, doc, 2)
                self.assertEqual(saiu, vistas[-1])
                self.assertNotIn(entrou["id"], vistas)
                vistas.append(entrou["id"])
            self.assertEqual(set(vistas[1:]), {"c004", "c005", "c006"})
            # esgotadas as selecionadas fora do vídeo, entra a fora da seleção (nunca a ⛔)
            _, entrou, motivo = montagem.sugerir_e_trocar(ctx, doc, 2)
            self.assertEqual(entrou["id"], "c007")
            self.assertIn("fora da seleção", motivo)

    def test_tirar_cena_troca_e_destrava_os_planos(self):
        with tempfile.TemporaryDirectory() as d:
            cenas = _cenas_voo(6)
            ctx = _ctx(d, cenas)
            doc = _doc(ctx, ["c001", "c002", "c003"])
            montagem.travar(doc, 2, True)
            ctx.por_id["c002"]["nunca"] = True
            ctx.cenas = [c for c in ctx.cenas if not c["nunca"]]
            trocas = montagem.tirar_cena(ctx, doc, "c002")
            self.assertEqual(len(trocas), 1)
            n, nova = trocas[0]
            self.assertEqual(n, 2)
            self.assertNotIn(nova, (None, "c001", "c002", "c003"))
            self.assertEqual(doc["planos"][1]["cena"], nova)
            self.assertFalse(doc["planos"][1]["travado"])

    def test_regerar_mantem_travados(self):
        with tempfile.TemporaryDirectory() as d:
            ctx = _ctx(d, _cenas_voo(10))
            doc = _doc(ctx, ["c001", "c002", "c003", "c004", "c005"])
            montagem.travar(doc, 1, True)
            montagem.travar(doc, 4, True)
            antes = json.loads(json.dumps(doc["planos"]))
            novo = montagem.regerar(ctx, doc)
            self.assertEqual(novo["planos"][0], antes[0])
            self.assertEqual(novo["planos"][3], antes[3])
            livres = [p["cena"] for k, p in enumerate(novo["planos"]) if k not in (0, 3)]
            self.assertTrue(set(livres).isdisjoint({"c001", "c004"}))  # travadas não se repetem
            self.assertEqual([p["batidas"] for p in novo["planos"]], [4] * 5)
            self.assertEqual(novo["versao_montagem"], 2)
            self.assertEqual(doc["versao_montagem"], 1)  # o original não foi alterado

    def test_estrela_entra_primeiro_no_ranking(self):
        cenas = _cenas_voo()
        cenas[0]["estrela"] = True  # a de menor nota
        rank = montagem.ranking(cenas, 1.5, Path("."))
        self.assertEqual(rank[0]["id"], "c001")
        cenas[1]["nunca"] = True
        self.assertNotIn("c002", [c["id"] for c in montagem.ranking(cenas, 1.5, Path("."))])

    def test_migrar_montagem_v1(self):
        doc = projeto.migrar_montagem({"versao": 1, "bpm": 120.0, "planos": [{"dur_saida": 2.002}, {"dur_saida": 1.0}]})
        self.assertEqual(doc["versao"], projeto.SCHEMA_MONTAGEM)
        self.assertEqual([p["batidas"] for p in doc["planos"]], [4, 2])
        self.assertFalse(doc["planos"][0]["travado"])

    def test_rascunho_salva_e_le(self):
        with tempfile.TemporaryDirectory() as d:
            projeto.salvar_rascunho(Path(d), "reels", {"versao": 2, "formato": "reels", "planos": []})
            self.assertEqual(projeto.carregar_rascunho(Path(d), "reels")["formato"], "reels")
            self.assertIsNone(projeto.carregar_rascunho(Path(d), "youtube"))


class EdicaoCena(unittest.TestCase):
    def _doc(self):
        return projeto.migrar_triagem({"cenas": [_cena("c001", "a.mp4", 1.0, 9.0), _cena("c002", "a.mp4", 9.0, 15.0)],
                                       "arquivos": [{"arquivo": "a.mp4", "duracao": 20.0}], "resumo": {}})

    def test_estrela_inclui_e_nunca_tira(self):
        doc = self._doc()
        doc["cenas"][1]["selecionada"] = False
        c, ev = projeto.editar_cena(doc, "c002", {"estrela": True})
        self.assertTrue(c["selecionada"] and c["estrela"] and c["manual"])
        self.assertEqual([e for e, _ in ev], ["estrela", "incluir"])
        c, ev = projeto.editar_cena(doc, "c002", {"nunca": True})
        self.assertEqual((c["selecionada"], c["estrela"], c["nunca"]), (False, False, True))
        self.assertEqual(doc["resumo"]["cenas_selecionadas"], 1)

    def test_ajuste_de_trecho(self):
        doc = self._doc()
        c, ev = projeto.editar_cena(doc, "c001", {"inicio": 2.5, "fim": 30.0})
        self.assertEqual((c["inicio"], c["fim"], c["duracao"]), (2.5, 20.0, 17.5))  # fim limitado ao arquivo
        self.assertEqual(ev[0][0], "ajuste")
        # o pedaço cortado (1,0–2,5) fica registrado como "fora" à mão; a c002, coberta, sai
        self.assertEqual([(x["inicio"], x["fim"], x["selecionada"], x["motivo"]) for x in doc["cenas"]],
                         [(1.0, 2.5, False, projeto.MOTIVO_CORTE), (2.5, 20.0, True, "")])
        self.assertTrue(doc["cenas"][0]["manual"])
        self.assertNotEqual(doc["cenas"][0]["id"], "c002")  # ID novo, nunca reaproveitado
        with self.assertRaises(ValueError):
            projeto.editar_cena(doc, "c001", {"inicio": 5.0, "fim": 5.2})

    def test_estender_trecho_apara_a_vizinha(self):
        doc = self._doc()
        projeto.editar_cena(doc, "c001", {"fim": 11.0})  # invade 2 s da c002 (9–15)
        c2 = next(c for c in doc["cenas"] if c["id"] == "c002")
        self.assertEqual((c2["inicio"], c2["fim"], c2["manual"]), (11.0, 15.0, True))
        self.assertEqual(len(doc["cenas"]), 2)

    def test_estrela_e_ajuste_sobrevivem_a_re_triar(self):
        p = triagem.Parametros(corte_auto=False)
        marcada = _cena("c042", "a.mp4", 6.0, 9.0, estrela=True, manual=True)
        info = midia.InfoVideo(Path("a.mp4"), 3840, 2160, 30.0, 20.0, 0, "hevc", "yuv420p", "bt709")
        cenas, _ = triagem.avaliar(info, _dados(), p, manuais=[marcada])
        m = [c for c in cenas if c.manual]
        self.assertEqual((m[0].id, m[0].inicio, m[0].fim, m[0].estrela), ("c042", 6.0, 9.0, True))
        self.assertTrue(triagem.foi_manual({"estrela": True, "selecionada": True, "motivo": ""}))

    def test_laboratorio_conta_estrelas_no_topo(self):
        with tempfile.TemporaryDirectory() as d:
            pasta = Path(d)
            gabarito.registrar(pasta, "estrela", _cena("c001", "a.mp4", 1.0, 9.0))
            gabarito.registrar(pasta, "estrela", _cena("c009", "b.mp4", 1.0, 9.0))
            gabarito.registrar(pasta, "sem_estrela", _cena("c009", "b.mp4", 1.0, 9.0))
            cenas = [_cena("c001", "a.mp4", 1.0, 9.0, nota=9.0), _cena("c002", "b.mp4", 1.0, 9.0, nota=8.0)]
            g = laboratorio.confronto_gabarito(pasta, cenas)
            self.assertEqual((g["estrelas"], g["estrelas_no_top10"]), (1, 1))


class Infra(unittest.TestCase):
    def test_progresso_estruturado(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            progresso.evento(0.5, "planos", feitos=3, total=6)
        ev = progresso.ler(buf.getvalue().strip())
        self.assertEqual((ev["frac"], ev["etapa"], ev["feitos"]), (0.5, "planos", 3))
        self.assertIsNone(progresso.ler("  01 c001 qualquer linha"))

    def test_assinatura_muda_com_titulo_e_recorte(self):
        with tempfile.TemporaryDirectory() as d:
            pasta = Path(d)
            (pasta / "a.mp4").write_bytes(b"x" * 10)
            p = montagem.Plano(1, "c001", "a.mp4", "horizontal", 8.0, 1.0, 2.0, 2.0, 60, 0.0, 8.0, "1x")
            fmt = montagem.FORMATOS["reels"]
            enc = ("libx264", ["-crf", "18"], "yuv420p")
            base = montagem.assinatura(pasta, p, fmt, {"modo": "fixo", "x": 0.5}, None, enc, None, None)
            self.assertEqual(base, montagem.assinatura(pasta, p, fmt, {"modo": "fixo", "x": 0.5, "manual": True},
                                                       None, enc, None, None))
            outras = {montagem.assinatura(pasta, p, fmt, {"modo": "fixo", "x": 0.4}, None, enc, None, None),
                      montagem.assinatura(pasta, p, fmt, {"modo": "fixo", "x": 0.5}, None, enc, {"titulo": "A"}, None),
                      montagem.assinatura(pasta, p, fmt, {"modo": "fixo", "x": 0.5}, None, enc, None, 1920)}
            self.assertNotIn(base, outras)
            self.assertEqual(len(outras), 3)

    def test_poda_do_cache_apaga_os_mais_antigos(self):
        with tempfile.TemporaryDirectory() as d:
            pasta = Path(d)
            dc = pasta / midia.PASTA_SAIDA / montagem.PASTA_CACHE
            dc.mkdir(parents=True)
            for k in range(4):
                f = dc / f"{k}.mp4"
                f.write_bytes(b"x" * 100)
                os.utime(f, (time.time() - 100 + k, time.time() - 100 + k))
            apagados = montagem.podar_cache(pasta, limite=250, manter={dc / "0.mp4"}, folga_disco=0)
            self.assertEqual(apagados, 2)
            self.assertEqual(sorted(f.name for f in dc.iterdir()), ["0.mp4", "3.mp4"])


if __name__ == "__main__":
    unittest.main()
