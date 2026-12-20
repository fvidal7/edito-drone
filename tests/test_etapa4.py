"""Etapa 4: ajustar o trecho, tirar, dividir e inserir planos, desfazer e refazer, estilos. Sem ffmpeg e sem vídeo."""
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import app as interface
from dronetools import estilo, gabarito, historico, midia, montagem, projeto
from tests.test_storyboard import _cena, _cenas_voo, _ctx, _doc, _musica


def _cortes(doc):
    return [p["musica_inicio"] for p in doc["planos"]] + [doc["musica_fim"]]


class Trecho(unittest.TestCase):
    def setUp(self):
        self.ctx = _ctx("C:/voo", _cenas_voo())
        self.doc = _doc(self.ctx, ["c001", "c002", "c003"])

    def test_desliza_sem_mexer_na_duracao(self):
        antes = _cortes(self.doc)
        montagem.deslizar(self.ctx, self.doc, 2, 5.5)
        p = self.doc["planos"][1]
        self.assertEqual((p["inicio_fonte"], p["batidas"], _cortes(self.doc)), (5.5, 4, antes))
        self.assertAlmostEqual(p["dur_fonte"], 2.0, 1)
        self.assertTrue(p["trecho_manual"] and self.doc["editado"])

    def test_nao_sai_da_cena(self):
        montagem.deslizar(self.ctx, self.doc, 1, -3)
        self.assertEqual(self.doc["planos"][0]["inicio_fonte"], 1.0)
        montagem.deslizar(self.ctx, self.doc, 1, 99)
        self.assertAlmostEqual(self.doc["planos"][0]["inicio_fonte"], 10.0, 1)

    def test_inicio_escolhido_resiste_as_proximas_edicoes(self):
        """Sem a marca, aumentar o plano com o pedaço perto do fim da cena escolheria outro pedaço do zero."""
        c = self.ctx.por_id["c002"]
        c["curva"] = [1.0] * 8 + [0.0] * 36   # o automático prefere o começo
        montagem.deslizar(self.ctx, self.doc, 2, 10.0)
        montagem.mudar_batidas(self.ctx, self.doc, 2, 6)
        self.assertAlmostEqual(self.doc["planos"][1]["inicio_fonte"], 9.0, 2)  # recua só o que falta
        montagem.mover(self.ctx, self.doc, 2, 1)
        self.assertAlmostEqual(self.doc["planos"][0]["inicio_fonte"], 9.0, 2)

    def test_trocar_a_cena_volta_ao_automatico(self):
        montagem.deslizar(self.ctx, self.doc, 2, 6)
        montagem.trocar(self.ctx, self.doc, 2, "c005")
        self.assertFalse(self.doc["planos"][1].get("trecho_manual"))

    def test_final_fora_da_batida_fica_onde_esta(self):
        """Vídeo que termina com a música: editar puxava o final para a batida e cortava até meia batida."""
        self.doc["musica_fim"] = 14.2   # a última batida do vídeo é a de 14,0 s
        montagem.deslizar(self.ctx, self.doc, 2, 5)
        montagem.mover(self.ctx, self.doc, 1, 2)
        self.assertEqual((self.doc["musica_fim"], self.doc["duracao"]), (14.2, 6.2))
        self.assertAlmostEqual(self.doc["planos"][-1]["dur_saida"], 2.2, 1)
        montagem.mudar_batidas(self.ctx, self.doc, 1, 5)   # mudou o total: o final volta para a batida
        self.assertEqual(self.doc["musica_fim"], 14.5)

    def test_cena_que_saiu_da_triagem(self):
        self.ctx.triagem["cenas"] = [c for c in self.ctx.triagem["cenas"] if c["id"] != "c002"]
        with self.assertRaises(midia.ErroMidia):
            montagem.deslizar(self.ctx, self.doc, 2, 6)

    def test_plano_do_render_ignora_a_marca(self):
        montagem.deslizar(self.ctx, self.doc, 2, 6)
        self.assertEqual(montagem.plano_de(self.doc["planos"][1]).inicio_fonte, 6)


class TirarDividirInserir(unittest.TestCase):
    def setUp(self):
        self.ctx = _ctx("C:/voo", _cenas_voo())
        self.doc = _doc(self.ctx, ["c001", "c002", "c003", "c004"])

    def conferir(self, doc=None):
        """A linha do tempo continua inteira: sem buraco, cada pedaço dentro da sua cena."""
        doc = doc or self.doc
        fim = 0.0
        for i, p in enumerate(doc["planos"], 1):
            self.assertEqual(p["n"], i)
            self.assertAlmostEqual(p["inicio_saida"], fim, 2)
            fim = p["inicio_saida"] + p["dur_saida"]
            c = self.ctx.por_id[p["cena"]]
            self.assertGreaterEqual(p["inicio_fonte"], c["inicio"] - 0.05)
            self.assertLessEqual(p["inicio_fonte"] + p["dur_fonte"], c["fim"] + 0.11)

    def test_tirar_passa_o_tempo_ao_vizinho(self):
        a, b = self.doc["musica_inicio"], self.doc["musica_fim"]
        for n, restam in ((2, ["c001", "c003", "c004"]), (1, ["c003", "c004"]), (2, ["c003"])):
            montagem.tirar(self.ctx, self.doc, n)
            self.assertEqual([p["cena"] for p in self.doc["planos"]], restam)
            self.assertEqual((self.doc["musica_inicio"], self.doc["musica_fim"]), (a, b))
            self.assertEqual(sum(p["batidas"] for p in self.doc["planos"]), 16)
            self.conferir()

    def test_tirar_poupa_o_plano_travado(self):
        montagem.travar(self.doc, 1, True)
        montagem.tirar(self.ctx, self.doc, 2)
        self.assertEqual([p["batidas"] for p in self.doc["planos"]], [4, 8, 4])

    def test_tirar_reparte_quando_um_vizinho_nao_tem_material(self):
        for i in ("c001", "c003"):
            self.ctx.por_id[i]["fim"] = 4.0   # 3 s: cabem 6 batidas, não 8
        montagem.tirar(self.ctx, self.doc, 2)
        self.assertEqual([p["batidas"] for p in self.doc["planos"]], [6, 6, 4])
        self.conferir()

    def test_tirar_sem_material_avisa_e_nao_mexe(self):
        for c in self.ctx.triagem["cenas"]:
            c["fim"] = 3.0
        antes = json.dumps(self.doc)
        with self.assertRaisesRegex(midia.ErroMidia, "material"):
            montagem.tirar(self.ctx, self.doc, 2)
        self.assertEqual(json.dumps(self.doc), antes)

    def test_tirar_o_unico(self):
        doc = _doc(self.ctx, ["c001"])
        with self.assertRaises(midia.ErroMidia):
            montagem.tirar(self.ctx, doc, 1)

    def test_dividir_continua_a_mesma_imagem(self):
        fim = self.doc["musica_fim"]
        montagem.dividir(self.ctx, self.doc, 2)
        a, b = self.doc["planos"][1:3]
        self.assertEqual((a["cena"], b["cena"], a["batidas"], b["batidas"]), ("c002", "c002", 2, 2))
        self.assertAlmostEqual(b["inicio_fonte"], a["inicio_fonte"] + a["dur_fonte"], 2)
        self.assertEqual((len(self.doc["planos"]), self.doc["musica_fim"]), (5, fim))
        self.conferir()

    def test_dividir_onde_a_previa_parou(self):
        p = self.doc["planos"][1]
        montagem.dividir(self.ctx, self.doc, 2, p["inicio_saida"] + 1.45)  # 120 bpm: 3 batidas = 1,5 s
        self.assertEqual([p["batidas"] for p in self.doc["planos"]], [4, 3, 1, 4, 4])

    def test_dividir_no_comeco_do_plano_usa_o_meio(self):
        montagem.dividir(self.ctx, self.doc, 2, self.doc["planos"][1]["inicio_saida"] + 0.01)
        self.assertEqual([p["batidas"] for p in self.doc["planos"]], [4, 2, 2, 4, 4])

    def test_dividir_prefere_o_compasso(self):
        montagem.mudar_batidas(self.ctx, self.doc, 2, 10)   # começa no compasso; o meio seria 5
        montagem.dividir(self.ctx, self.doc, 2)
        self.assertEqual([p["batidas"] for p in self.doc["planos"][1:3]], [4, 6])

    def test_dividir_uma_batida(self):
        montagem.mudar_batidas(self.ctx, self.doc, 2, 1)
        with self.assertRaises(midia.ErroMidia):
            montagem.dividir(self.ctx, self.doc, 2)

    def test_dividir_nao_parte_o_speed_ramp(self):
        self.doc["planos"][1]["rampa"] = 2.0
        montagem.recalcular(self.ctx, self.doc)
        montagem.dividir(self.ctx, self.doc, 2)
        self.assertEqual([p["rampa"] for p in self.doc["planos"][1:3]], [1.0, 1.0])
        self.conferir()

    def test_inserir_poe_outra_cena_no_segundo_pedaco(self):
        c, motivo = montagem.inserir(self.ctx, self.doc, 2)
        a, b = self.doc["planos"][1:3]
        self.assertEqual((a["cena"], b["cena"], a["batidas"] + b["batidas"]), ("c002", c["id"], 4))
        self.assertNotIn(c["id"], ("c001", "c002", "c003", "c004"))
        self.assertTrue(motivo)
        self.conferir()

    def test_inserir_a_cena_escolhida(self):
        montagem.inserir(self.ctx, self.doc, 2, "c008")
        self.assertEqual([p["cena"] for p in self.doc["planos"]], ["c001", "c002", "c008", "c003", "c004"])
        self.assertNotIn("evitar", self.doc["planos"][2])

    def test_inserir_em_plano_travado_deixa_o_novo_livre(self):
        montagem.travar(self.doc, 2, True)
        montagem.inserir(self.ctx, self.doc, 2)
        self.assertEqual([p["travado"] for p in self.doc["planos"]], [False, True, False, False, False])


class _Voo(unittest.TestCase):
    """Um voo de mentira e o servidor, com o storyboard c001–c004."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pasta = Path(self.tmp.name).resolve() / "voo"
        self.pasta.mkdir()
        cenas = _cenas_voo()
        projeto.gravar_json(projeto.arq_triagem(self.pasta), {"cenas": cenas, "resumo": {}, "arquivos": [
            {"arquivo": c["arquivo"], "duracao": 60.0} for c in cenas]})
        musica = self.pasta / "x.mp3"
        musica.write_bytes(b"0")
        doc = _doc(_ctx(self.pasta, cenas), ["c001", "c002", "c003", "c004"])
        doc["musica"] = str(musica)
        projeto.salvar_rascunho(self.pasta, "reels", doc)
        for p in (mock.patch.object(montagem.ritmo, "analisar", return_value=_musica()),
                  mock.patch.dict(os.environ, {"EDITO_CONFIG": str(Path(self.tmp.name) / "cfg" / "config.json")})):
            p.start()
            self.addCleanup(p.stop)
        self.c = interface.app.test_client()

    def post(self, rota, status=200, **corpo):
        r = self.c.post(rota, json={"pasta": str(self.pasta), "formato": "reels", **corpo})
        self.assertEqual(r.status_code, status, r.get_json())
        return r.get_json()

    def editar(self, acao, **corpo):
        return self.post("/api/plano/editar", acao=acao, **corpo)

    def doc(self):
        return projeto.carregar_rascunho(self.pasta, "reels")

    def cenas(self):
        return [p["cena"] for p in self.doc()["planos"]]


class AcoesNaTela(_Voo):
    def test_trecho_tirar_dividir_inserir(self):
        r = self.editar("trecho", n=1, inicio=4.5)
        self.assertEqual(r["plano"]["planos"][0]["inicio_fonte"], 4.5)
        self.assertEqual((r["visual"][0]["cena_ini"], r["visual"][0]["cena_fim"]), (1.0, 12.0))
        self.assertEqual(len(self.editar("dividir", n=2)["plano"]["planos"]), 5)
        r = self.editar("inserir", n=1)
        self.assertEqual(r["inserido"]["n"], 2)
        self.assertEqual(r["plano"]["planos"][1]["cena"], r["inserido"]["cena"])
        self.editar("tirar", n=1)
        e = gabarito.ler(self.pasta)[-1]
        self.assertEqual((e["evento"], e["n"], e["tirada"]["id"]), ("storyboard_tirar", 1, "c001"))

    def test_pedido_incompleto(self):
        self.post("/api/plano/editar", 400, acao="trecho", n=1)
        self.post("/api/plano/editar", 422, acao="tirar", n=99)


class Desfazer(_Voo):
    def desfazer(self, **k):
        return self.post("/api/plano/desfazer", **k)

    def test_qualquer_acao_volta(self):
        acoes = [("trecho", dict(n=1, inicio=5)), ("batidas", dict(n=2, batidas=6)), ("mover", dict(n=1, para=3)),
                 ("trocar", dict(n=2, cena="c007")), ("sugerir", dict(n=1)), ("travar", dict(n=1, travado=True)),
                 ("dividir", dict(n=1)), ("inserir", dict(n=1)), ("tirar", dict(n=2)), ("nunca", dict(n=1)),
                 ("regerar", {})]
        estados = [self.doc()]
        with mock.patch.object(montagem, "regerar", side_effect=lambda ctx, doc, *a: {**doc, "versao_montagem": 9}):
            for acao, corpo in acoes:
                self.editar(acao, **corpo)
                estados.append(self.doc())
        for k in range(len(acoes), 0, -1):
            r = self.desfazer()
            self.assertEqual(self.doc(), estados[k - 1], acoes[k - 1])
            self.assertEqual((r["historico"]["desfazer"], r["historico"]["refazer"]), (k - 1, len(acoes) - k + 1))
        self.post("/api/plano/desfazer", 422)
        for k in range(1, len(estados)):
            self.desfazer(refazer=True)
            self.assertEqual(self.doc(), estados[k], acoes[k - 1])
        self.post("/api/plano/desfazer", 422, refazer=True)

    def test_vale_depois_de_fechar_e_diz_o_que_volta(self):
        self.editar("tirar", n=3)
        r = self.c.get("/api/plano", query_string={"pasta": str(self.pasta), "formato": "reels"}).get_json()
        self.assertEqual(r["historico"], {"desfazer": 1, "refazer": 0, "ultima": "tirar o plano 3", "proxima": ""})
        self.assertTrue(historico.arquivo(self.pasta, "reels").is_file())
        self.assertEqual(list((self.pasta / "_edicao").rglob("planos/*.json")), [projeto.arq_rascunho(self.pasta, "reels")])

    def test_editar_depois_de_desfazer_apaga_o_refazer(self):
        self.editar("tirar", n=3)
        self.desfazer()
        self.editar("travar", n=1, travado=True)
        self.post("/api/plano/desfazer", 422, refazer=True)

    def test_guarda_as_ultimas_50(self):
        for k in range(55):
            self.editar("travar", n=1, travado=k % 2 == 0)
        self.assertEqual(self.desfazer()["historico"]["desfazer"], 49)

    def test_edicao_recusada_nao_entra(self):
        self.post("/api/plano/editar", 422, acao="trocar", n=1, cena="c999")
        self.post("/api/plano/desfazer", 422)

    def test_nunca_volta_tambem_na_triagem(self):
        self.editar("nunca", n=2)
        cena = lambda: next(c for c in projeto.ler_triagem(self.pasta)["cenas"] if c["id"] == "c002")
        self.assertTrue(cena()["nunca"])
        r = self.desfazer()
        self.assertFalse(cena()["nunca"])
        self.assertTrue(cena()["selecionada"])
        self.assertEqual(r["triagem"]["cena"]["id"], "c002")
        self.desfazer(refazer=True)
        self.assertTrue(cena()["nunca"])

    def test_o_video_gerado_continua_ligado(self):
        """Gerar o vídeo entre a edição e o Ctrl+Z não some com o registro do vídeo."""
        self.editar("tirar", n=3)
        doc = self.doc()
        doc.update(final="C:/v.mp4", renderizado_em="agora")
        projeto.salvar_rascunho(self.pasta, "reels", doc)
        self.desfazer()
        self.assertEqual(self.doc()["final"], "C:/v.mp4")

    def test_montar_de_novo_tambem_volta(self):
        antes = self.doc()
        novo = {**antes, "planos": antes["planos"][:2], "versao_montagem": 1}
        with mock.patch.object(montagem, "montar_plano", return_value=novo):
            self.post("/api/plano/montar", opcoes={"musica": antes["musica"]})
        self.assertEqual(len(self.cenas()), 2)
        self.assertEqual(self.desfazer()["plano"]["planos"], antes["planos"])

    def test_historico_ilegivel_nao_impede_a_edicao(self):
        arq = historico.arquivo(self.pasta, "reels")
        arq.parent.mkdir(parents=True)
        arq.write_text("{quebrado", encoding="utf-8")
        self.assertEqual(self.editar("tirar", n=1)["historico"]["desfazer"], 1)


    def test_troca_desfeita_nao_conta_como_preferencia(self):
        self.editar("trocar", n=1, cena="c006")
        self.editar("trocar", n=2, cena="c007")
        self.desfazer()
        trocas = lambda: [t["entrou"]["id"] for e in gabarito.validas(gabarito.ler(self.pasta)) for t in e.get("trocas") or []]
        self.assertEqual(trocas(), ["c006"])
        self.desfazer(refazer=True)
        self.assertEqual(trocas(), ["c006", "c007"])
        self.desfazer()
        self.editar("trocar", n=3, cena="c008")
        self.assertEqual(trocas(), ["c006", "c008"])


@unittest.skipUnless(os.name == "nt", "a trava é do Windows")
class ArquivoEmUso(unittest.TestCase):
    def test_gravar_espera_quem_esta_lendo(self):
        """A prévia lê a triagem enquanto você edita: a gravação esperava zero e dava "acesso negado"."""
        with tempfile.TemporaryDirectory() as tmp:
            arq = Path(tmp) / "x.json"
            projeto.gravar_json(arq, {"a": 1})
            f = arq.open("rb")
            t = threading.Timer(0.3, f.close)
            t.start()
            projeto.gravar_json(arq, {"a": 2})
            t.join()
            self.assertEqual(projeto.ler_json(arq), {"a": 2})


class Estilos(_Voo):
    def test_os_tres_que_saem_estao_certos(self):
        e = {x["nome"]: x for x in estilo.listar()}
        self.assertLessEqual({"cinematografico", "batida", "viagem"}, set(e))
        self.assertEqual([x["erro"] for x in e.values()], [None] * len(e))
        c = e["cinematografico"]
        self.assertEqual((c["duracao"]["vertical"], c["planos"]["vertical"], c["fps"], c["cor"]),
                         (35, [3, 8], "24", {"look": "dramatico", "intensidade": 1, "lut": "CityScape", "lut_intensidade": 0.7}))
        self.assertEqual((e["batida"]["duracao"]["vertical"], e["batida"]["planos"]["vertical"], e["batida"]["fps"]),
                         (20, [1.5, 3.5], "30"))
        self.assertEqual(e["viagem"]["ordem"], "lugar")

    def test_erros_com_nome(self):
        for dados, trecho in (({"fpz": "24"}, "fpz"), ({"fps": "60"}, "fps"), ({"planos": {"vertical": [5, 3]}}, "planos"),
                              ({"duracao": {"vertical": 900}}, "duracao"), ({"ordem": "x"}, "ordem"),
                              ({"cor": {"look": "azulado"}}, "look"), ({"rampa": "sim"}, "rampa"),
                              ({"modelo_titulo": "x"}, "modelo_titulo"), ({"duracao": 30}, "duracao"), ([], "objeto")):
            _, erros = estilo.de_dict("x", dados)
            self.assertTrue(any(trecho in e for e in erros), (dados, erros))
        self.assertEqual(estilo.de_dict("x", {"_nota": "comentário"})[1], [])

    def test_arquivo_quebrado_aparece_com_o_erro_e_nao_derruba(self):
        d = Path(self.tmp.name) / "estilos"
        d.mkdir()
        (d / "ruim.json").write_text("{", encoding="utf-8")
        with mock.patch.object(estilo, "PASTA_ESTILOS", d):
            self.assertIn("JSON", estilo.listar()[0]["erro"])

    def test_voo_novo_abre_no_cinematografico_ate_salvar_outro(self):
        self.assertEqual(self.c.get("/api/inicio").get_json()["estilo_padrao"], "cinematografico")
        r = self.post("/api/estilo/padrao", estilo={"duracao": {"vertical": 42}, "planos": {"vertical": [2, 6]}, "fps": "25",
                                                   "cor": {"look": "quente"}, "ordem": "lugar"})
        self.assertEqual(r["estilo_padrao"], "meu-padrao")
        meu = next(e for e in self.c.get("/api/inicio").get_json()["estilos"] if e["nome"] == "meu-padrao")
        self.assertEqual((meu["duracao"]["vertical"], meu["fps"], meu["cor"]["look"]), (42, "25", "quente"))
        self.assertFalse((estilo.PASTA_ESTILOS / "meu-padrao.json").exists())   # fica nas configurações do usuário

    def test_salvar_o_vertical_nao_muda_o_horizontal(self):
        self.post("/api/estilo/padrao", estilo={"duracao": {"vertical": 42}})
        self.post("/api/estilo/padrao", estilo={"duracao": {"horizontal": 90}})
        meu = next(e for e in estilo.listar() if e["nome"] == "meu-padrao")
        self.assertEqual(meu["duracao"], {"vertical": 42, "horizontal": 90})

    def test_estilo_invalido_nao_e_salvo(self):
        self.post("/api/estilo/padrao", 422, estilo={"fps": "60"})
        self.assertEqual(self.c.get("/api/inicio").get_json()["estilo_padrao"], "cinematografico")


if __name__ == "__main__":
    unittest.main()
