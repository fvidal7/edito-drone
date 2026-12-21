"""As duas pastas do voo: _edicao (não se refaz) e _saida (pode apagar inteira). Sem ffmpeg."""
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import app as interface
from dronetools import config, espaco, gabarito, midia, projeto

ANTIGOS = ("projeto.json", "triagem/triagem.json", "triagem/triagem.anterior.json", "triagem/escolhas.jsonl",
           "vertical/enquadramento.json", "planos/reels.json", "reels/musica/montagem.json",
           "youtube/musica_v2/montagem.json", "recortes/moto/recorte.json", "recortes/moto/planos/reels.json",
           "recortes/moto/reels/musica/montagem.json")
REFAZ = ("triagem/cache/DJI_0001_D.json", "triagem/cache/DJI_0001_D.npz", "triagem/miniaturas/c001.jpg",
         "planos/reels_previa.mp4", "reels/musica/storyboard.jpg", "reels/musica/clipes/01_c001.mp4",
         "recortes/moto/reels/musica/clipes/01_c002.mp4", "recortes/moto/planos/reels_previa.mp4",
         "cache_planos/abc.mp4", "perfil_cor.json", "reels/musica_v3.tmp/montagem.json")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pasta = Path(self.tmp.name).resolve() / "Voo é"
        self.saida, self.edicao = self.pasta / "_saida", self.pasta / "_edicao"
        for rel in ANTIGOS + REFAZ:
            f = self.saida / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps({"de": rel, "cenas": [], "recorte": "moto"}), encoding="utf-8")

    def arquivos(self, base):
        return {f.relative_to(base).as_posix() for f in base.rglob("*") if f.is_file()}


class Divisao(Base):
    def test_voo_antigo_vai_para_a_edicao(self):
        data = (self.saida / "reels/musica/montagem.json").stat().st_mtime
        self.assertEqual(projeto.preparar(self.pasta), len(ANTIGOS))
        self.assertEqual(self.arquivos(self.edicao), {*ANTIGOS, "LEIA-ME.txt"})
        self.assertEqual(self.arquivos(self.saida), {*REFAZ, "LEIA-ME.txt"})
        self.assertEqual((self.edicao / "reels/musica/montagem.json").stat().st_mtime, data)  # acha vídeos antigos
        self.assertIn("NÃO APAGUE", (self.edicao / "LEIA-ME.txt").read_text(encoding="utf-8-sig"))
        self.assertIn("PODE APAGAR", (self.saida / "LEIA-ME.txt").read_text(encoding="utf-8-sig"))
        self.assertEqual(projeto.preparar(self.pasta), 0)

    def test_nunca_grava_por_cima_da_edicao(self):
        projeto.preparar(self.pasta)
        self.saida.joinpath("projeto.json").write_text('{"de": "copia velha"}', encoding="utf-8")
        self.assertEqual(projeto.preparar(self.pasta), 0)
        self.assertEqual(projeto.ler_json(projeto.arq_projeto(self.pasta))["de"], "projeto.json")

    def test_arquivo_aberto_em_outro_programa_e_copiado(self):
        with mock.patch.object(projeto.os, "replace", side_effect=PermissionError):
            projeto.preparar(self.pasta)
        self.assertEqual(projeto.ler_json(projeto.arq_projeto(self.pasta))["de"], "projeto.json")

    def test_qualquer_leitura_ja_acha_no_lugar_novo(self):
        self.assertEqual(projeto.carregar_triagem(self.pasta)["de"], "triagem/triagem.json")
        self.assertEqual(len(gabarito.ler(self.pasta)), 1)

    def test_apagar_a_saida_nao_perde_nada(self):
        projeto.preparar(self.pasta)
        antes = self.arquivos(self.edicao)
        shutil.rmtree(self.saida)
        self.assertEqual(self.arquivos(self.edicao), antes)
        self.assertTrue(projeto.falta_analise(self.pasta))
        with mock.patch.object(interface, "_finais", return_value=[]):
            r = interface.app.test_client().get("/api/voo", query_string={"pasta": str(self.pasta)}).get_json()
        self.assertIsNotNone(r["triagem"])
        self.assertIn("rode a triagem", r["avisos"][0])

    def test_listar_os_voos_nao_mexe_neles(self):
        for n in (1, 2):
            (self.pasta / f"{n}.mp4").write_bytes(b"0")
        with mock.patch.object(config, "pasta_voos", return_value=self.pasta.parent), \
                mock.patch.object(config, "pasta_melhores", return_value=self.pasta.parent / "sem biblioteca"):
            voos = interface.app.test_client().get("/api/inicio").get_json()["voos"]
        self.assertEqual([(v["nome"], v["triado"]) for v in voos], [("Voo é", True)])
        self.assertFalse(self.edicao.exists())


class Espaco(Base):
    def setUp(self):
        super().setUp()
        projeto.preparar(self.pasta)
        (self.saida / "cache_planos/abc.mp4").write_bytes(b"0" * 2_000_000)
        clipe = self.saida / "reels/musica/clipes/01_c001.mp4"
        clipe.unlink()
        os.link(self.saida / "cache_planos/abc.mp4", clipe)  # o mesmo plano nos dois lugares
        os.link(clipe, clipe.with_name("02_c001.mp4"))  # e em duas versões
        (self.saida / "takes").mkdir()
        (self.saida / "takes/a.mp4").write_bytes(b"0" * 1_000_000)
        self.c = interface.app.test_client()

    def medir(self, *itens):
        q = {"pasta": str(self.pasta), **({"itens": ",".join(itens)} if itens else {})}
        return self.c.get("/api/espaco", query_string=q).get_json()

    def test_arquivo_em_dois_itens_so_conta_quando_sai_dos_dois(self):
        self.assertEqual(self.medir("clipes")["liberavel_mb"], 0)
        self.assertEqual(self.medir("cache_planos")["liberavel_mb"], 0)
        self.assertEqual(self.medir("clipes", "cache_planos")["liberavel_mb"], 2.0)
        r = self.medir()
        self.assertEqual({i["item"]: i["mb"] for i in r["itens"]}["takes"], 1.0)
        self.assertEqual({i["item"]: i["mb"] for i in r["itens"]}["clipes"], 2.0)
        self.assertEqual(r["liberavel_mb"], 2.0)  # takes exportados não vêm marcados

    def test_apaga_so_o_marcado(self):
        edicao = self.arquivos(self.edicao)
        corpo = {"pasta": str(self.pasta), "itens": ["clipes", "cache_planos", "previas"]}
        self.assertEqual(self.c.post("/api/espaco/liberar", json=corpo).status_code, 200)
        sobrou = self.arquivos(self.saida)
        self.assertFalse([x for x in sobrou if "clipes" in x or "cache_planos" in x or x.endswith("_previa.mp4")])
        self.assertLessEqual({"takes/a.mp4", "triagem/miniaturas/c001.jpg", "reels/musica/storyboard.jpg"}, sobrou)
        self.assertEqual(self.arquivos(self.edicao), edicao)

    def test_pede_itens_validos(self):
        for itens in (None, [], ["../_edicao"], "clipes"):
            r = self.c.post("/api/espaco/liberar", json={"pasta": str(self.pasta), "itens": itens})
            self.assertEqual(r.status_code, 400)

    def test_tudo_o_que_se_apaga_fica_na_saida(self):
        for k in espaco.ITENS:
            for alvo in espaco._alvos(self.pasta, k):
                self.assertEqual(alvo.relative_to(self.pasta).parts[0], midia.PASTA_SAIDA)


if __name__ == "__main__":
    unittest.main()
