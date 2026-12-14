"""Recortes: cenas escolhidas para um vídeo à parte (ex.: um motoqueiro), sem mexer no usar/não usar.
Funções puras ou com arquivos temporários — sem ffmpeg e sem vídeo."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path

from dronetools import gabarito, midia, montagem, projeto, recortes
from tests.test_storyboard import _cena, _ctx, _doc


def _triagem(pasta: Path, cenas: list[dict]) -> dict:
    doc = {"cenas": cenas, "arquivos": [{"arquivo": a, "duracao": 60.0} for a in sorted({c["arquivo"] for c in cenas})],
           "resumo": {}}
    projeto.gravar_json(projeto.arq_triagem(pasta), doc)
    return doc


def _cenas():
    # moto azul nos arquivos 1 e 2; o resto é paisagem. c002 foi descartada pela triagem ("rápido")
    return [_cena("c001", "DJI_0001_D.MP4", 1.0, 9.0, nota=6.0),
            _cena("c002", "DJI_0001_D.MP4", 9.0, 15.0, nota=5.0, selecionada=False, motivo="movimento rápido"),
            _cena("c003", "DJI_0002_D.MP4", 1.0, 12.0, nota=7.0),
            _cena("c004", "DJI_0003_D.MP4", 1.0, 12.0, nota=9.0),
            _cena("c005", "DJI_0004_D.MP4", 1.0, 12.0, nota=8.5, nunca=True, selecionada=False)]


class Arquivos(unittest.TestCase):
    def test_criar_alterar_listar_apagar(self):
        with tempfile.TemporaryDirectory() as d:
            pasta = Path(d)
            cenas = _cenas()
            r = recortes.criar(pasta, "  Motoqueiro   Azul ")
            self.assertEqual((r["nome"], r["recorte"]), ("Motoqueiro Azul", "motoqueiro-azul"))
            with self.assertRaises(midia.ErroMidia):
                recortes.criar(pasta, "motoqueiro azul")  # mesmo nome
            with self.assertRaises(midia.ErroMidia):
                recortes.criar(pasta, "★ ⛔")  # nada sobra para o nome da pasta
            recortes.salvar(pasta, recortes.alterar(r, cenas, ["c003", "c001", "c002"], True))
            r = recortes.carregar(pasta, "motoqueiro-azul")
            self.assertEqual([e["id"] for e in r["cenas"]], ["c001", "c002", "c003"])  # na ordem da triagem
            recortes.salvar(pasta, recortes.alterar(r, cenas, ["c002"], False))
            x = recortes.resumo(recortes.carregar(pasta, "motoqueiro-azul"), cenas)
            self.assertEqual((x["ids"], x["cenas"], x["duracao_s"]), (["c001", "c003"], 2, 19.0))
            with self.assertRaises(midia.ErroMidia):
                recortes.alterar(r, cenas, ["c999"], True)
            self.assertEqual([y["recorte"] for y in recortes.listar(pasta)], ["motoqueiro-azul"])
            recortes.apagar(pasta, "motoqueiro-azul")
            self.assertEqual(recortes.listar(pasta), [])
            self.assertFalse(projeto.dir_edicao(pasta, "motoqueiro-azul").exists())

    def test_apagar_mantem_versoes_geradas(self):
        with tempfile.TemporaryDirectory() as d:
            pasta = Path(d)
            recortes.criar(pasta, "moto")
            v = projeto.dir_edicao(pasta, "moto") / "reels" / "musica"
            v.mkdir(parents=True)
            (v / "montagem.json").write_text("{}", encoding="utf-8")
            recortes.apagar(pasta, "moto")
            self.assertTrue((v / "montagem.json").exists())
            self.assertEqual(recortes.listar(pasta), [])

    def test_nome_de_pasta_seguro(self):
        with tempfile.TemporaryDirectory() as d:
            for ruim in ("../x", "a/b", "", "Maiuscula", "-x"):
                with self.assertRaises(midia.ErroMidia):
                    projeto.dir_edicao(Path(d), ruim)
                with self.assertRaises(midia.ErroMidia):
                    recortes.apagar(Path(d), ruim)
            self.assertEqual(projeto.arq_rascunho(Path(d), "reels", "moto"),
                             Path(d) / "_edicao" / "recortes" / "moto" / "planos" / "reels.json")
            self.assertEqual(projeto.arq_rascunho(Path(d), "reels"), Path(d) / "_edicao" / "planos" / "reels.json")

    def test_storyboard_do_recorte_nao_sobrescreve_o_geral(self):
        with tempfile.TemporaryDirectory() as d:
            pasta = Path(d)
            projeto.salvar_rascunho(pasta, "reels", {"formato": "reels", "versao": 2, "planos": [], "x": "geral"})
            projeto.salvar_rascunho(pasta, "reels", {"formato": "reels", "versao": 2, "planos": [], "x": "moto",
                                                     "recorte": "moto"})
            self.assertEqual(projeto.carregar_rascunho(pasta, "reels")["x"], "geral")
            self.assertEqual(projeto.carregar_rascunho(pasta, "reels", "moto")["x"], "moto")


class Resolucao(unittest.TestCase):
    def test_reencontra_cenas_depois_de_re_triar(self):
        rec = {"recorte": "moto", "cenas": [{"id": "c001", "arquivo": "a.mp4", "inicio": 1.0, "fim": 9.0}]}
        # triagem refeita: IDs novos e a tomada dividida em duas manobras; vizinha só encosta
        novas = [_cena("c010", "a.mp4", 1.0, 5.0), _cena("c011", "a.mp4", 5.0, 9.2),
                 _cena("c012", "a.mp4", 9.2, 14.0), _cena("c013", "b.mp4", 1.0, 9.0)]
        self.assertEqual([c["id"] for c in recortes.cenas_do_recorte(rec, novas)], ["c010", "c011"])

    def test_pedaco_cortado_a_mao_nao_volta(self):
        tri = projeto.migrar_triagem({"cenas": [_cena("c001", "a.mp4", 1.0, 9.0)],
                                      "arquivos": [{"arquivo": "a.mp4", "duracao": 20.0}], "resumo": {}})
        rec = recortes.alterar({"recorte": "moto", "cenas": []}, tri["cenas"], ["c001"], True)
        projeto.editar_cena(tri, "c001", {"inicio": 4.0})  # 1–4 vira "cortado à mão"
        self.assertEqual([c["id"] for c in recortes.cenas_do_recorte(rec, tri["cenas"])], ["c001"])
        # regravar o recorte acompanha o trecho novo
        rec = recortes.alterar(rec, tri["cenas"], [], True)
        self.assertEqual((rec["cenas"][0]["inicio"], rec["cenas"][0]["fim"]), (4.0, 9.0))


class Montagem(unittest.TestCase):
    def test_cenas_do_recorte_ignoram_usar_mas_respeitam_nunca(self):
        tri = {"cenas": _cenas()}
        fmt = montagem.FORMATOS["reels"]
        self.assertEqual([c["id"] for c in montagem._cenas_formato(tri, fmt)], ["c001", "c003", "c004"])
        ids = {"c001", "c002", "c005"}
        self.assertEqual([c["id"] for c in montagem._cenas_formato(tri, fmt, ids)], ["c001", "c002"])

    def test_storyboard_do_recorte_so_troca_por_cenas_dele(self):
        with tempfile.TemporaryDirectory() as d:
            cenas = _cenas()
            ctx = _ctx(d, cenas)
            ids = {"c001", "c002", "c003"}
            ctx = montagem.Contexto(ctx.pasta, ctx.fmt, ctx.triagem, montagem._cenas_formato(ctx.triagem, ctx.fmt, ids),
                                    ctx.m, ids)
            doc = _doc(ctx, ["c001", "c003"])
            self.assertTrue(all(c["id"] in ids for c in montagem._candidatas(ctx, doc["planos"][0])))
            c, motivo = montagem.sugerida(ctx, doc, 1)
            self.assertEqual(c["id"], "c002")  # fora da triagem, mas no recorte; c004 (nota 9) não é da moto
            self.assertNotIn("fora da seleção", motivo)
            lista = montagem.sugestoes(ctx, doc, 1)
            self.assertTrue(all(x["selecionada"] for x in lista))  # no recorte, todas "da casa"
            with self.assertRaises(midia.ErroMidia):
                montagem.trocar(ctx, doc, 1, "c004")
            montagem.trocar(ctx, doc, 1, "c002")
            self.assertEqual(doc["planos"][0]["cena"], "c002")

    def test_versoes_e_postados_separados_por_recorte(self):
        with tempfile.TemporaryDirectory() as d:
            pasta = Path(d)
            fmt = montagem.FORMATOS["reels"]
            slug, dir_trab, base = montagem._nomes(pasta, fmt, Path("Minha Música.mp3"), 2, "moto")
            self.assertEqual(dir_trab, pasta / "_edicao" / "recortes" / "moto" / "reels" / "minha-musica_v2")
            self.assertTrue(base.endswith("_moto_minha-musica_reels_v2"))
            cenas = _cenas()
            for rec, d_v in ((None, pasta / "_edicao" / "reels" / "m"), ("moto", dir_trab)):
                d_v.mkdir(parents=True)
                j = {"formato": "reels", "versao_montagem": 1 if rec is None else 2, "postado": "x", "recorte": rec,
                     "planos": [{"cena": "c001" if rec else "c004", "arquivo": "DJI_0001_D.MP4" if rec else "DJI_0003_D.MP4",
                                 "inicio_fonte": 2.0, "dur_fonte": 2.0}]}
                (d_v / "montagem.json").write_text(json.dumps(j), encoding="utf-8")
            self.assertEqual(len(montagem.montagens_do_voo(pasta)), 2)
            # vídeo geral evita de leve as cenas de todos os postados; o do recorte, só as dos vídeos dele
            self.assertEqual(set(montagem.penalidade_postadas(cenas, pasta)), {"c001", "c004"})
            self.assertEqual(set(montagem.penalidade_postadas(cenas, pasta, recorte="moto")), {"c001"})
            # numeração de versões própria do recorte
            self.assertEqual(montagem.proxima_versao(pasta, fmt, Path("x.mp3"), recorte="moto"), 3)
            self.assertEqual(montagem.proxima_versao(pasta, fmt, Path("x.mp3")), 2)


class Interface(unittest.TestCase):
    def test_api_recortes_nao_mexe_na_triagem_nem_no_gabarito(self):
        import app

        with tempfile.TemporaryDirectory() as d:
            pasta = Path(d)
            _triagem(pasta, _cenas())
            antes = projeto.arq_triagem(pasta).read_text(encoding="utf-8")
            cli = app.app.test_client()
            r = cli.post("/api/recortes", json={"pasta": d, "acao": "criar", "nome": "Moto azul"})
            self.assertEqual(r.status_code, 200, r.get_json())
            nome = r.get_json()["criado"]
            r = cli.post("/api/recortes", json={"pasta": d, "acao": "cenas", "recorte": nome,
                                                "ids": ["c001", "c002"], "incluir": True})
            self.assertEqual(r.get_json()["recortes"][0]["ids"], ["c001", "c002"])
            r = cli.get(f"/api/recortes?pasta={d}")
            self.assertEqual(r.get_json()["recortes"][0]["cenas"], 2)
            self.assertEqual(cli.post("/api/recortes", json={"pasta": d, "acao": "cenas", "recorte": "../x",
                                                             "ids": [], "incluir": True}).status_code, 400)
            self.assertEqual(projeto.arq_triagem(pasta).read_text(encoding="utf-8"), antes)
            self.assertFalse(gabarito.arquivo(pasta).exists())
            self.assertEqual(cli.get(f"/api/plano?pasta={d}&formato=reels&recorte={nome}").get_json(), {"plano": None})
            r = cli.post("/api/recortes", json={"pasta": d, "acao": "apagar", "recorte": nome})
            self.assertEqual(r.get_json()["recortes"], [])

    def test_argumentos_do_cli(self):
        import app
        import drone

        self.assertIn("--recorte", app._montar_args("reels", {"do_storyboard": True, "recorte": "moto"}))
        self.assertIn("--recorte", app._montar_args("takes", {"recorte": "moto"}))
        self.assertNotIn("--recorte", app._montar_args("reels", {"recorte": ""}))
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            drone.main(["takes", ".", "--recorte", "../x"])


if __name__ == "__main__":
    unittest.main()
