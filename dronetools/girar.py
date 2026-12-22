"""Takes com a câmera reta para baixo (top-down): sem horizonte, girados 90° ficam tão certos quanto gravados.

Num vídeo vertical (9:16 e 4:5), o take horizontal assim entra girado e inteiro, em vez do recorte 9:16 que mostra só um
terço da largura. Numa faixa de 3 takes juntos, é o contrário: o vertical entra girado e inteiro, em vez da tira de um
terço da altura. No 16:9, onde nenhum vertical entraria, o vertical assim entra girado e inteiro. No quadrado, girar não
ganha nada.

Quem diz que a câmera estava para baixo é a telemetria: o gimbal mais levantado da cena (`gimbal_max`, das triagens a
partir daqui) ou a média dele (`gimbal_graus`, nas de antes). Nos voos medidos, os top-down ficam em -90° do começo ao
fim, e os oblíquos, entre -54° e -76°: esses têm perspectiva e ficariam deitados. Sem telemetria não gira sozinho.

Na tela de Enquadrar dá para girar qualquer cena, para um lado ou para o outro, ou não girar. A escolha fica em
_edicao/vertical/enquadramento.json, no campo "girar" da cena: 90 (horário), -90 (anti-horário) ou 0 (não girar).

O lado, sem escolha: o que faz a imagem andar da esquerda para a direita (voo para a frente ou para trás) ou subir (voo
de lado). Com o drone quase parado, anti-horário."""
from __future__ import annotations

from dataclasses import replace

from . import midia

MAX_GRAUS = -80.0     # o gimbal mais levantado da cena ainda olha para baixo (triagem com `gimbal_max`)
MEDIA_GRAUS = -87.0   # ...ou a média dele, nas triagens de antes (uma inclinada no meio já tira daqui)
PARADA = 1.0          # %/s: abaixo disso a imagem não anda para lado nenhum
HORARIO, ANTI = 90, -90


def para_baixo(c: dict) -> bool:
    """A câmera olhou reto para baixo a cena inteira?"""
    m = c.get("metricas") or {}
    if m.get("gimbal_max") is not None:
        return float(m["gimbal_max"]) <= MAX_GRAUS
    g = m.get("gimbal_graus")
    return g is not None and float(g) <= MEDIA_GRAUS


def sentido(c: dict) -> int:
    """Para que lado girar: o que leva o movimento da imagem para a direita ou para cima."""
    m = c.get("metricas") or {}
    fx, fy = float(m.get("fluxo_x") or 0.0), float(m.get("fluxo_y") or 0.0)
    if max(abs(fx), abs(fy)) < PARADA:
        return ANTI
    if abs(fy) >= abs(fx):      # anti-horário: o que descia vai para a direita
        return ANTI if fy > 0 else HORARIO
    return ANTI if fx > 0 else HORARIO   # anti-horário: o que ia para a direita sobe


def normalizar(v) -> int:
    v = int(round(float(v)))
    return HORARIO if v > 0 else ANTI if v < 0 else 0


def escolha(c: dict, pv: dict | None = None) -> int | None:
    """O que você escolheu na tela de Enquadrar (90, -90 ou 0), ou None (automático)."""
    v = (pv or {}).get("girar", c.get("_girar"))
    return None if v is None else normalizar(v)


def quanto(c: dict, pv: dict | None = None) -> int:
    """Quanto a cena gira quando vai para a outra orientação: 90, -90 ou 0."""
    e = escolha(c, pv)
    if e is not None:
        return e
    return sentido(c) if para_baixo(c) else 0


def destino(fmt) -> str | None:
    """A orientação da tela do formato (None no quadrado, onde girar não ganha nada)."""
    return "vertical" if fmt.altura > fmt.largura else "horizontal" if fmt.largura > fmt.altura else None


def para(c: dict, pv: dict | None, onde: str | None) -> int:
    """Quanto girar a cena para ela entrar inteira numa tela `onde` ("vertical", "horizontal" ou None)."""
    if onde is None or c.get("orientacao") == onde:
        return 0
    return quanto(c, pv)


def vira(c: dict) -> bool:
    """A cena, de outra orientação, entra girada (escolha sua ou câmera para baixo)."""
    return quanto(c) != 0


def info_girada(info: midia.InfoVideo, g: int | None) -> midia.InfoVideo:
    """O take como se tivesse sido gravado girado: quem lê o vídeo (midia.entrada_*) já aplica o transpose."""
    if not g:
        return info
    return replace(info, rotacao=(info.rotacao + (90 if g < 0 else 270)) % 360)


def marcar(cenas: list[dict], planos: dict) -> None:
    """Põe em cada cena a sua escolha de girar (`_girar`), guardada no enquadramento, para quem escolhe as cenas."""
    from . import vertical

    for c in cenas:
        pv = vertical.plano_da_cena(planos, c) if planos else None
        if pv is not None and pv.get("girar") is not None:
            c["_girar"] = normalizar(pv["girar"])
        else:
            c.pop("_girar", None)
