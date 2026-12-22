"""Três takes na mesma cena de um vídeo vertical: tocam juntos, cada um num terço da tela.

O plano continua sendo um só na linha do tempo: uma duração, uma legenda, uma trava. A cena dele é a do meio (a parte
da tela que os botões e o texto do Instagram não cobrem) e `faixas` guarda as outras duas, [a de cima, a de baixo], cada
uma com a sua cena, trecho, nível e cor. Aqui ficam as contas simples; escolher, trocar e renderizar é em montagem.py.

Um take 16:9 entra quase inteiro num terço de 9:16 (1080x640): perde só uns 5% da largura. De um take vertical aparece
uma tira da altura, na largura toda: um terço do quadro, sem perder nitidez no 4K. A tira é a do meio, até alguém escolher
outra no "Enquadrar…" da faixa; isso vale para a cena, em todos os vídeos, e fica em _edicao/vertical/enquadramento.json,
com o mesmo formato do recorte das cenas horizontais ("x" ou "pontos" ali é o centro da tira na altura). Um vertical
com a câmera reta para baixo não perde nada: entra girado 90°, inteiro, como um horizontal (girar.py). Os horizontais
entram antes, e um vertical em que a imagem sobe ou desce depressa só se não houver outro jeito: ela atravessaria a
faixa num instante.

Uma ilusão com dois takes (ilusoes.py) usa o mesmo desenho: o plano é um só, a cena dele é o primeiro take e `faixas`
guarda o outro.
"""
from __future__ import annotations

from collections.abc import Iterable, Iterator

from . import girar, ilusoes

QUANTAS = 3
MEIO = 1                                   # a posição da cena do próprio plano
POSICOES = ("em cima", "no meio", "embaixo")
VERSAO = 1                                 # mude quando a montagem das faixas mudar: invalida as guardadas no cache
MAX_POR_VIDEO = 4                          # quantas o "Montar storyboard" põe, no máximo
LIMITE_FLUXO_Y = 3.0                       # %/s: a imagem de um take vertical que sobe ou desce mais que isso corre na faixa
SOBEM = ("subida", "descida", "revelação", "inclina", "vertical")   # sem a medida da imagem: as que costumam correr
# o que é de cada take, e não do plano: trocar duas faixas de lugar troca só isto
CAMPOS = ("cena", "arquivo", "orientacao", "nota", "inicio_fonte", "dur_fonte", "velocidade", "rampa", "gama", "fator",
          "wb", "giro", "trecho_manual", "evitar")


def aceita(fmt) -> bool:
    """Só em vídeo vertical (9:16 e 4:5): num quadrado, cada terço seria uma tira fina demais."""
    return fmt.altura > fmt.largura


def corre_na_altura(c: dict) -> bool:
    """A imagem da cena sobe ou desce depressa (câmera inclinando, voo perto de algo)? Pela medida da triagem
    (`fluxo_y`, %/s do quadro); nas triagens antigas, pelo tipo de plano."""
    fy = (c.get("metricas") or {}).get("fluxo_y")
    if fy is None:
        return (c.get("manobra") or "").replace(" rápido", "").strip() in SOBEM
    return abs(float(fy)) >= LIMITE_FLUXO_Y


def cabe(c: dict) -> bool:
    """A cena fica bem numa faixa: a horizontal entra quase inteira, e a vertical com a câmera para baixo também, girada
    (girar.py); da outra vertical, que aparece só numa tira da altura, a imagem não pode correr para cima ou para baixo."""
    return c.get("orientacao") != "vertical" or girar.vira(c) or not corre_na_altura(c)


def janela(w: int, h: int, W: int, H: int) -> float:
    """Que fração da altura de um take W x H aparece numa faixa w x h (1 = inteira, como num horizontal no 9:16)."""
    return min(1.0, h * W / (w * H))


def deslocamento(centro: float, k: float) -> float:
    """Onde fica a tira de altura `k` (fração do take) com o centro em `centro`: 0 = encostada em cima, 1 = embaixo."""
    return 0.5 if k >= 1 else min(1.0, max(0.0, (centro - k / 2) / (1 - k)))


def partes(p: dict) -> list[dict]:
    """Os takes do plano: com 3 juntos, de cima para baixo; numa ilusão, o do plano e o outro; num plano comum, só ele."""
    f = p.get("faixas")
    return [p] if not f else [p, f[0]] if len(f) == 1 else [f[0], p, f[1]]


def trio(p: dict) -> bool:
    """É uma cena com 3 takes juntos?"""
    return len(p.get("faixas") or []) == QUANTAS - 1


def posicoes(p: dict) -> tuple[str, ...]:
    """Como chamar cada um dos takes do plano, na ordem de `partes` (vazio num plano comum)."""
    if il := p.get("ilusao"):
        return ilusoes.TIPOS[il["tipo"]].posicoes
    return POSICOES if p.get("faixas") else ()


def na_tela(q: dict) -> float:
    """Por quantos segundos o take aparece: o plano inteiro, menos numa virada de mundo, em que um sai e o outro chega."""
    return float(q.get("tela") or q["dur_saida"])


def todas(planos: Iterable[dict]) -> Iterator[dict]:
    """Os takes de todos os planos, um a um."""
    for p in planos:
        yield from partes(p)


def em_faixa(p: dict) -> bool:
    """`p` divide a tela com outros takes ou está numa ilusão? Aí não entram speed ramp nem zoom lento. (Só o plano tem
    batidas: os outros takes dele seguem as dele.)"""
    return bool(p.get("faixas") or p.get("ilusao")) or "batidas" not in p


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
