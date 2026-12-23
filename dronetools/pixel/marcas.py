"""O que você marca na tela vira a cena do motor.

Uma marca é {"id", "tipo", "pts": [[x, y], ...], campos...}, na grade 216x384 do vídeo em pé. TIPOS diz à tela o que
existe, o gesto de cada um e os campos que dá para mudar; `cena` traduz a lista. Campo de cor vazio = tirada da foto.
O que foi marcado depois fica por cima (uma ilha marcada dentro do mar aparece).
"""
from __future__ import annotations

import math

import numpy as np

from .base import H, W, mascara, tom
from .motor import Caminho

QUADROS = 144                      # 12 s a 12 quadros por segundo
MAX_MARCAS, MAX_PONTOS = 300, 400
ANDA_MAX = 34.0                    # px que uma pessoa anda no loop: mais que isso ela corre
FORA = 40.0                        # até onde uma marca pode sair da tela

COR = {"k": "cor", "nome": "Cor", "tipo": "cor"}


def _faixa(k, nome, a, b, padrao, passo=1.0, dica=""):
    return {"k": k, "nome": nome, "tipo": "faixa", "min": a, "max": b, "padrao": padrao, "passo": passo, "dica": dica}


def _opcoes(k, nome, padrao, *itens):
    return {"k": k, "nome": nome, "tipo": "opcoes", "padrao": padrao, "opcoes": [list(i) for i in itens]}


# gesto: area (contorno), linha (vários pontos), seta (arrastar de um ponto ao outro), raio (arrastar o tamanho) e ponto
TIPOS: dict[str, dict] = {
    "mar": {"nome": "Água", "grupo": "Áreas", "gesto": "area", "tela": "#2fb8ff", "campos": [],
            "dica": "mar, rio, lagoa ou piscina: as ondas andam e a margem ganha espuma"},
    "areia": {"nome": "Areia", "grupo": "Áreas", "gesto": "area", "tela": "#f2d58a", "campos": [COR],
              "dica": "depois da água, passando um pouco por cima dela: o contorno da areia vira a beira, com a espuma indo e vindo"},
    "mata": {"nome": "Mata", "grupo": "Áreas", "gesto": "area", "tela": "#55c04a",
             "campos": [_opcoes("cores", "Cor", "foto", ("foto", "da foto"), ("verde", "verde vivo"), ("oliva", "seca"),
                                ("musgo", "musgo")),
                        _faixa("raio", "Tamanho das copas", 2, 4, 3.5, 0.5)],
             "dica": "enche a área de copas que balançam com o vento"},
    "grama": {"nome": "Grama", "grupo": "Áreas", "gesto": "area", "tela": "#a5d65a", "campos": [COR]},
    "terra": {"nome": "Terra", "grupo": "Áreas", "gesto": "area", "tela": "#b98a5a", "campos": [COR]},
    "rua": {"nome": "Rua", "grupo": "Áreas", "gesto": "area", "tela": "#8b8f98", "campos": [COR]},
    "piso": {"nome": "Piso", "grupo": "Áreas", "gesto": "area", "tela": "#d8d2c4", "campos": [COR],
             "dica": "calçada, praça, laje"},
    "pedras": {"nome": "Calçamento", "grupo": "Áreas", "gesto": "area", "tela": "#c9b79a", "campos": [COR],
               "dica": "pedras irregulares encaixadas"},
    "telhado": {"nome": "Telhado", "grupo": "Áreas", "gesto": "area", "tela": "#ff7a4d",
                "campos": [COR, _faixa("altura", "Altura", 1, 9, 4, 1, "o tamanho da sombra")],
                "dica": "um contorno por casa: a cumeeira vai no lado mais comprido"},
    "pier": {"nome": "Píer", "grupo": "Linhas", "gesto": "linha", "tela": "#ffffff",
             "campos": [COR, _faixa("larg", "Largura", 2, 24, 6)], "dica": "píer, passarela ou ponte: vários pontos, clique duplo termina"},
    "trilha": {"nome": "Trilha", "grupo": "Linhas", "gesto": "linha", "tela": "#e0a868",
               "campos": [COR, _faixa("larg", "Largura", 1, 14, 4)]},
    "barco": {"nome": "Barco parado", "grupo": "Objetos", "gesto": "seta", "tela": "#ff4fd8", "min": 7, "max": 60,
              "campos": [{"k": "casco", "nome": "Casco", "tipo": "cor", "vazia": "branco"}, {"k": "toldo", "nome": "Toldo", "tipo": "cor"}],
              "dica": "arraste da traseira até a proa"},
    "lancha": {"nome": "Barco passando", "grupo": "Objetos", "gesto": "linha", "tela": "#ff4fd8",
               "campos": [_faixa("comp", "Tamanho", 9, 44, 20),
                          _opcoes("esteira", "Esteira", 1, (0, "calma"), (0.8, "rápida"), (1, "forte"), (1.3, "muito forte")),
                          {"k": "casco", "nome": "Casco", "tipo": "cor", "vazia": "branco"}, {"k": "toldo", "nome": "Toldo", "tipo": "cor", "vazia": "vermelho"}],
               "dica": "o caminho dele: atravessa a tela inteira a cada volta do vídeo"},
    "caiaque": {"nome": "Caiaques", "grupo": "Objetos", "gesto": "linha", "tela": "#ffe14f",
                "campos": [_faixa("n", "Quantos", 1, 5, 2)], "dica": "o caminho deles, em fila"},
    "carro": {"nome": "Carro", "grupo": "Objetos", "gesto": "seta", "tela": "#ff9d3c", "min": 7, "max": 40, "campos": [COR],
              "dica": "arraste da traseira até a frente"},
    "pessoa": {"nome": "Pessoa andando", "grupo": "Objetos", "gesto": "seta", "tela": "#ffd23c", "min": 4, "max": ANDA_MAX,
               "campos": [{"k": "roupa", "nome": "Roupa", "tipo": "cor", "vazia": "sorteada"}], "dica": "vai e volta entre os dois pontos"},
    "parada": {"nome": "Pessoa parada", "grupo": "Objetos", "gesto": "ponto", "tela": "#ffd23c",
               "campos": [{"k": "roupa", "nome": "Roupa", "tipo": "cor", "vazia": "sorteada"}]},
    "arvore": {"nome": "Árvore", "grupo": "Objetos", "gesto": "raio", "tela": "#7dff5a", "raio": 7, "min": 3, "max": 34,
               "campos": [_opcoes("cores", "Cor", "foto", ("foto", "da foto"), ("verde", "verde vivo"), ("oliva", "seca"),
                                  ("musgo", "musgo"))], "dica": "arraste do meio até a borda da copa"},
    "palmeira": {"nome": "Palmeira", "grupo": "Objetos", "gesto": "raio", "tela": "#7dff5a", "raio": 9, "min": 5, "max": 16, "campos": []},
    "pedra": {"nome": "Pedra", "grupo": "Objetos", "gesto": "raio", "tela": "#c4c4c4", "raio": 3, "min": 1.5, "max": 24, "campos": [COR]},
    "guardasol": {"nome": "Guarda-sol", "grupo": "Objetos", "gesto": "ponto", "tela": "#ff6b5a",
                  "campos": [{"k": "cor", "nome": "Cor", "tipo": "cor", "vazia": "sorteada"}]},
    "aves": {"nome": "Garças", "grupo": "Objetos", "gesto": "seta", "tela": "#ffffff", "min": 12, "max": 500, "campos": [],
             "dica": "a direção do voo: elas atravessam a tela"},
    "ignorar": {"nome": "Ignorar na água", "grupo": "Ajuste", "gesto": "area", "tela": "#ff3b3b", "campos": [],
                "dica": "um pedaço da água cuja cor não vale (espuma, reflexo, sombra); a espuma e os barcos já saem sozinhos"},
}
AJUSTES = [
    _faixa("vivo", "Cor da água mais viva", 0, 1.6, 0.7, 0.05),
    _faixa("luz", "Água mais clara", -0.4, 0.4, 0, 0.02),
    _opcoes("ondas", "Ondas", "foto", ("foto", "como na foto"), (0, "deitadas"), (90, "em pé"), (45, "inclinadas \\"), (-45, "inclinadas /")),
    _opcoes("sentido", "A água anda", 1, (1, "para um lado"), (-1, "para o outro")),
]
# material do motor, para que cor a da foto é puxada (e quanto) e o contraste entre os tons
CHAO = {"areia": ("areia", ["ead6ac", 0.35], 0.11), "grama": ("grama", ["7fa04a", 0.55], 0.26), "terra": ("terra", ["a08058", 0.35], 0.2),
        "rua": ("asfalto", None, 0.08), "piso": ("patio", None, 0.09), "pedras": ("pedras", None, 0.12)}
MINIMO = {"area": 3, "linha": 2, "seta": 2, "raio": 2, "ponto": 1}
ROUPAS = ("d8392f", "2f62c4", "f0b429", "30343c", "f4f4f0", "2f9e5b", "e2709b")
PELES = ("8a5a3c", "b87a52", "d9a27a", "6b432c")
SOIS = ("f08a2c", "e2483c", "2f7fd0", "f4f2ea", "f2c53c", "3aa66a")


# --------------------------------------------------------------------------- conferir o que veio da tela

def _numero(v, padrao: float, a: float, b: float) -> float:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return padrao
    return min(b, max(a, v)) if math.isfinite(v) else padrao


def _cor(v) -> str | None:
    v = str(v or "").lstrip("#").lower()
    return v if len(v) == 6 and all(c in "0123456789abcdef" for c in v) else None


def _campo(c: dict, v):
    if c["tipo"] == "cor":
        return _cor(v)
    if c["tipo"] == "faixa":
        return _numero(v, c["padrao"], c["min"], c["max"])
    return next((o[0] for o in c["opcoes"] if str(o[0]) == str(v)), c["padrao"])


def normalizar(marcas) -> list[dict]:
    """Só o que o motor entende: tipos conhecidos, pontos suficientes e campos nos limites."""
    out, usados = [], set()
    for m in (marcas if isinstance(marcas, list) else [])[:MAX_MARCAS]:
        t = TIPOS.get(m.get("tipo")) if isinstance(m, dict) else None
        if not t:
            continue
        pts = [[round(_numero(p[0], 0, -FORA, W + FORA), 2), round(_numero(p[1], 0, -FORA, H + FORA), 2)]
               for p in (m.get("pts") or [])[:MAX_PONTOS] if isinstance(p, (list, tuple)) and len(p) == 2]
        if len(pts) < MINIMO[t["gesto"]]:
            continue
        if t["gesto"] in ("seta", "raio"):
            pts = [pts[0], _na_medida(pts[0], pts[1], t["min"], t["max"])]
        i = int(_numero(m.get("id"), 0, 0, 1e9))
        while i in usados or i == 0:
            i = max(usados, default=0) + 1
        usados.add(i)
        out.append({"id": i, "tipo": m["tipo"], "pts": pts, **{c["k"]: _campo(c, m.get(c["k"])) for c in t["campos"]}})
    return out


def ajustes_validos(a) -> dict:
    a = a if isinstance(a, dict) else {}
    return {c["k"]: _campo(c, a.get(c["k"])) for c in AJUSTES}


def _na_medida(a, b, menor: float, maior: float) -> list[float]:
    dx, dy = b[0] - a[0], b[1] - a[1]
    d = math.hypot(dx, dy)
    if d < 1e-6:
        dx, dy, d = 1.0, 0.0, 1.0
    k = min(maior, max(menor, d)) / d
    return [round(a[0] + dx * k, 2), round(a[1] + dy * k, 2)]


# --------------------------------------------------------------------------- traduzir

def _chao(tipo: str, cor: str | None) -> dict:
    mat, puxa, abre = CHAO[tipo]
    if cor:
        return {"material": mat, "cores": [tom(cor, 1 + v) for v in np.linspace(-abre, abre, 4)]}
    return {"material": mat, "cores": "foto", "abre": abre, **({"puxa": puxa} if puxa else {})}


def _ate_sair(p, d, margem: float) -> list[float]:
    """De `p` na direção `d` até ficar `margem` px fora da tela."""
    n = math.hypot(*d) or 1.0
    x, y = p
    for _ in range(2000):
        if x < -margem or x > W + margem or y < -margem or y > H + margem:
            break
        x, y = x + d[0] / n, y + d[1] / n
    return [round(x, 2), round(y, 2)]


def _atravessa(pts, antes: float, depois: float) -> list[list[float]]:
    """O caminho esticado nas duas pontas até sair da tela: quem passa nunca aparece nem some no meio dela."""
    pts = [p for i, p in enumerate(pts) if i == 0 or math.dist(p, pts[i - 1]) > 0.5]
    if len(pts) < 2:
        pts = [pts[0], [pts[0][0] + 1, pts[0][1]]]
    a, b = pts[0], pts[-1]
    ini = _ate_sair(a, (a[0] - pts[1][0], a[1] - pts[1][1]), antes)
    fim = _ate_sair(b, (b[0] - pts[-2][0], b[1] - pts[-2][1]), depois)
    return [*([ini] if math.dist(ini, a) > 1 else []), *pts, *([fim] if math.dist(fim, b) > 1 else [])]


def cumeeira(pts) -> list[list[float]]:
    """A linha do alto do telhado: passa pelo meio da casa, no sentido mais comprido."""
    ys, xs = np.nonzero(mascara(pts))
    if len(xs) < 4:
        return [list(pts[0]), list(pts[1])]
    p = np.c_[xs, ys].astype(float)
    c = p.mean(0)
    _, _, v = np.linalg.svd(p - c, full_matrices=False)
    e = v[0]
    a = math.atan2(e[1], e[0])
    for reto in (0.0, math.pi / 2, -math.pi / 2, math.pi, -math.pi):    # quase reto fica reto: a telha sai limpa
        if abs(a - reto) < 0.09:
            e = np.array([math.cos(reto), math.sin(reto)])
    k = (p - c) @ e
    return [[round(float(v), 1) for v in c + e * k.min()], [round(float(v), 1) for v in c + e * k.max()]]


def cena(marcas, ajustes=None, nome: str = "cena") -> dict:
    """Os dados que o motor lê, a partir das marcas."""
    ms, aj = normalizar(marcas), ajustes_validos(ajustes)
    c: dict = {"nome": nome, "quadros": QUADROS, "formas": {}, "chao": [{"forma": {"tudo": 1}, "foto": 28}], "decks": [], "altos": [],
               "barcos": [], "carros": [], "lanchas": [], "filas": [], "pessoas": [], "gente_parada": [], "guardasois": [],
               "palmeiras": [], "arvores": [], "matas": [], "aves": []}

    def tira(i: int, de) -> dict:                                     # o que foi marcado depois, por cima
        fora = [{"linha": m["pts"], "larg": round(m["larg"])} if m["tipo"] == "trilha" else {"poli": m["pts"]}
                for m in ms[i + 1:] if m["tipo"] in de]
        return {"fora": fora} if fora else {}

    mares = [{"poli": m["pts"], **tira(i, {*CHAO, "mata", "trilha"})} for i, m in enumerate(ms) if m["tipo"] == "mar"]
    if mares:
        c["formas"]["mar"] = mares
        c["agua"] = {"forma": "mar", "suave": True, "cores": "foto", "ondas": aj["ondas"], "fluxo": aj["sentido"], "vivo": aj["vivo"], "luz": aj["luz"]}
        if ign := [{"poli": m["pts"]} for m in ms if m["tipo"] == "ignorar"]:
            c["agua"]["ignora"] = ign
        praias = [{"poli": m["pts"], "cresce": 4, "fora": ["mar", *tira(i, set(CHAO) - {"areia"}).get("fora", [])]}
                  for i, m in enumerate(ms) if m["tipo"] == "areia"]
        if praias:                                                    # a fresta entre os dois contornos também vira areia
            c["praia"] = praias
            cores = next(m["cor"] for m in ms if m["tipo"] == "areia")
            c["chao"].append({"forma": {"tudo": 1, "dentro": praias, "perto_da_agua": 5}, **_chao("areia", cores)})
    for m in ms:
        t, pts = m["tipo"], m["pts"]
        g = np.random.default_rng(m["id"])                            # cada marca tem o seu sorteio: mexer numa não muda as outras
        fase = round(float(g.random()), 3)
        sorteia = lambda lista: str(lista[int(g.integers(len(lista)))])   # noqa: B023, E731
        cor = m.get("cor")
        if t in CHAO:
            c["chao"].append({"forma": {"poli": pts}, **_chao(t, cor)})
        elif t == "trilha":
            c["chao"].append({"forma": {"linha": pts, "larg": round(m["larg"])}, **_chao("terra", cor)})
        elif t == "mata":
            c["chao"].append({"forma": {"poli": pts}, "material": "mato"})
            c["matas"].append({"forma": {"poli": pts}, "raio": m["raio"], "cores": m["cores"], "seed": 100 + m["id"]})
        elif t == "telhado":
            c["altos"].append({"casa": pts, "cumeeira": cumeeira(pts), "altura": round(m["altura"]), "seed": m["id"],
                               "cores": [tom(cor, v) for v in (.92, 1.02, 1.12, 1.24, .8, .7, 1.36, .97)] if cor else "foto"})
        elif t == "pier":
            c["decks"] += [{"pier": [a, b], "larg": m["larg"], **({"cor": cor} if cor else {})} for a, b in zip(pts, pts[1:])]
        elif t == "pedra":
            c["decks"].append({"pedra": [*pts[0], round(math.dist(*pts), 2)], **({"cor": cor} if cor else {})})
        elif t == "barco":
            c["barcos"].append({"popa": pts[0], "proa": pts[1], "fase": fase, **{k: m[k] for k in ("casco", "toldo") if m[k]}})
        elif t == "lancha":
            comp = m["comp"]
            rastro = 150 * min(m["esteira"], 1.4) if m["esteira"] else 95
            c["lanchas"].append({"caminho": {"pontos": _atravessa(pts, comp, comp + rastro)}, "comp": comp, "larg": round(comp * .42, 1),
                                 "fase": fase, "casco": m["casco"] or "f2f0ea", "toldo": m["toldo"] or "c8372f", "t0": -.34, "t1": .06,
                                 "motor": None, "esteira": m["esteira"],
                                 "gente": [[round(comp * .24, 1), 0, sorteia(ROUPAS)]] if comp >= 16 else []})
        elif t == "caiaque":
            cam, n = {"pontos": _atravessa(pts, 10, 30)}, round(m["n"])
            c["filas"].append({"tipo": "caiaque", "caminho": cam, "inicio": 0, "n": n, "passo": Caminho(cam).s1 / n})
        elif t == "carro":
            comp = math.dist(*pts)
            c["carros"].append({"x": (pts[0][0] + pts[1][0]) / 2, "y": (pts[0][1] + pts[1][1]) / 2, "comp": round(comp, 1),
                                "ang": math.atan2(pts[1][1] - pts[0][1], pts[1][0] - pts[0][0]), "larg": round(max(4, comp * .44), 1),
                                "cor": cor or "foto"})
        elif t == "pessoa":
            c["pessoas"].append({"de": pts[0], "para": pts[1], "fase": fase, "pele": sorteia(PELES), "roupa": m["roupa"] or sorteia(ROUPAS)})
        elif t == "parada":
            c["gente_parada"].append({"x": pts[0][0] - 2, "y": pts[0][1] - 1, "roupa": m["roupa"] or sorteia(ROUPAS)})
        elif t == "arvore":
            r = round(math.dist(*pts), 1)
            c["arvores"].append({"x": pts[0][0], "y": pts[0][1], "rx": r, "ry": r, "cores": m["cores"], "seed": m["id"]})
        elif t == "palmeira":
            c["palmeiras"].append([*pts[0], round(math.dist(*pts), 1)])
        elif t == "guardasol":
            c["guardasois"].append({"x": pts[0][0], "y": pts[0][1], "cor": cor or sorteia(SOIS)})
        elif t == "aves":
            d = (pts[1][0] - pts[0][0], pts[1][1] - pts[0][1])
            a, b = _ate_sair(pts[0], (-d[0], -d[1]), 28), _ate_sair(pts[1], d, 28)
            passo = [(b[0] - a[0]) / 1.5, (b[1] - a[1]) / 1.5]        # o motor vai de -0,25 a 1,25 passo
            c["aves"].append({"origem": [a[0] + passo[0] / 4, a[1] + passo[1] / 4], "passo": passo, "fase": fase,
                              "formacao": [[0, 0], [-13, 12], [12, 15]]})
    return c
