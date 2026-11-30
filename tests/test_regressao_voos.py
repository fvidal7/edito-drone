"""Regressão com voos reais: reavaliar o cache com os parâmetros gravados tem que reproduzir o
triagem.json (mesmas cenas, mesmos limites, mesma escolha). Só lê; nada é gravado nos voos.

Voos usados: os da variável EDITO_VOOS (pastas separadas por ';'); sem ela, os dois voos de referência
em Documents\\Drone, se existirem. Sem nenhum voo disponível, o teste é pulado.
"""
import os
import unittest
from pathlib import Path

from dronetools import laboratorio, midia

PADRAO = [Path.home() / "Documents" / "Drone" / "capturas" / "saopedro-saquarema",
          Path.home() / "Documents" / "Drone" / "trilhao_padroeira"]


def _voos() -> list[Path]:
    env = os.environ.get("EDITO_VOOS")
    voos = [Path(x) for x in env.split(";") if x.strip()] if env else PADRAO
    return [v for v in voos if (v / midia.PASTA_SAIDA / "triagem" / "triagem.json").exists()]


def _assinatura(cenas):
    return sorted((c["arquivo"], c["inicio"], c["fim"], c["selecionada"]) for c in cenas)


class RegressaoVoos(unittest.TestCase):
    def test_cache_reproduz_triagem(self):
        voos = _voos()
        if not voos:
            self.skipTest("nenhum voo triado disponível (defina EDITO_VOOS)")
        for voo in voos:
            with self.subTest(voo=voo.name):
                r = laboratorio.reavaliar(voo)
                if r["sem_cache"]:
                    self.skipTest(f"{voo.name}: {len(r['sem_cache'])} arquivos sem cache")
                self.assertEqual(_assinatura(r["cenas"]), _assinatura(r["doc_atual"]["cenas"]))
                for c in r["cenas"]:
                    self.assertTrue(0 <= c["nota"] <= 10)
                    self.assertLess(c["inicio"], c["fim"])
                ids = [c["id"] for c in r["cenas"]]
                self.assertEqual(len(ids), len(set(ids)), "IDs repetidos")


if __name__ == "__main__":
    unittest.main()
