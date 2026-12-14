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
    # só voos já divididos em _edicao e _saida, e com a análise: o teste não mexe em voo antigo
    return [v for v in voos if (v / midia.PASTA_EDICAO / "triagem" / "triagem.json").exists()
            and (v / midia.PASTA_SAIDA / "triagem" / "cache").is_dir()]


def _assinatura(cenas):
    return sorted((c["arquivo"], c["inicio"], c["fim"], c["selecionada"]) for c in cenas)


def _mesmas(a, b, tol=0.1):
    """Mesmas cenas, com tolerância de um quadro de análise nos limites (um corte à mão no meio de um
    quadro pode cair no quadro vizinho ao reavaliar)."""
    return len(a) == len(b) and all(x[0] == y[0] and x[3] == y[3] and abs(x[1] - y[1]) <= tol
                                    and abs(x[2] - y[2]) <= tol for x, y in zip(a, b))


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
                novo, atual = _assinatura(r["cenas"]), _assinatura(r["doc_atual"]["cenas"])
                self.assertTrue(_mesmas(novo, atual), f"reavaliação {novo} != triagem.json {atual}")
                for c in r["cenas"]:
                    self.assertTrue(0 <= c["nota"] <= 10)
                    self.assertLess(c["inicio"], c["fim"])
                ids = [c["id"] for c in r["cenas"]]
                self.assertEqual(len(ids), len(set(ids)), "IDs repetidos")


if __name__ == "__main__":
    unittest.main()
