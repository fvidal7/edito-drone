"""Três takes horizontais na mesma cena de um vídeo vertical: tocam juntos, cada um num terço da tela.

O plano continua sendo um só na linha do tempo: uma duração, uma legenda, uma trava. A cena dele é a do meio (a parte
da tela que os botões e o texto do Instagram não cobrem) e `faixas` guarda as outras duas, [a de cima, a de baixo], cada
uma com a sua cena, trecho, nível e cor. Aqui ficam as contas simples; escolher, trocar e renderizar é em montagem.py.

Um take 16:9 entra quase inteiro num terço de 9:16 (1080x640): perde só uns 5% da largura.
"""
from __future__ import annotations

from collections.abc import Iterable, Iterator

QUANTAS = 3
MEIO = 1                                   # a posição da cena do próprio plano
POSICOES = ("em cima", "no meio", "embaixo")
VERSAO = 1                                 # mude quando a montagem das faixas mudar: invalida as guardadas no cache
MAX_POR_VIDEO = 4                          # quantas o "Montar storyboard" põe, no máximo
# o que é de cada take, e não do plano: trocar duas faixas de lugar troca só isto
CAMPOS = ("cena", "arquivo", "orientacao", "nota", "inicio_fonte", "dur_fonte", "velocidade", "rampa", "gama", "fator",
          "wb", "giro", "trecho_manual", "evitar")


def aceita(fmt) -> bool:
    """Só em vídeo vertical (9:16 e 4:5): num quadrado, cada terço seria uma tira fina demais."""
    return fmt.altura > fmt.largura


def partes(p: dict) -> list[dict]:
    """Os takes do plano, de cima para baixo; num plano comum, só ele."""
    f = p.get("faixas")
    return [f[0], p, f[1]] if f else [p]


def todas(planos: Iterable[dict]) -> Iterator[dict]:
    """Os takes de todos os planos, um a um."""
    for p in planos:
        yield from partes(p)


def em_faixa(p: dict) -> bool:
    """`p` divide a tela com outros takes? (só o plano tem batidas: as faixas de cima e de baixo seguem as dele)"""
    return bool(p.get("faixas")) or "batidas" not in p


def nova(dur: float) -> dict:
    """Uma faixa ainda sem cena, com a duração do plano."""
    return {"cena": "", "arquivo": "", "inicio_fonte": 0.0, "dur_saida": dur}


def conteudo(q: dict) -> dict:
    return {k: q[k] for k in CAMPOS if k in q}


def por_conteudo(q: dict, c: dict) -> None:
    """Põe em `q` o take `c` (de `conteudo`), no lugar do que estava lá."""
    for k in CAMPOS:
        q.pop(k, None)
    q.update(c)


def nomes(p: dict) -> str:
    """As cenas do plano, para listas e avisos: "c012" ou "c012+c020+c031"."""
    return "+".join(q["cena"] for q in partes(p))


def alturas(total: int) -> list[int]:
    """A altura de cada faixa (número par, que o vídeo exige); a sobra vai para a de baixo."""
    h = int(round(total / QUANTAS / 2)) * 2
    return [h, h, total - 2 * h]
