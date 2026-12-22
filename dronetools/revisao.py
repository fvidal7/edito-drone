"""Conferências do vídeo: antes de gerar (no storyboard, sem renderizar) e depois de gerar (no arquivo pronto).

Cada item é {"ok": True | False | None, "texto", "n": número do plano ou None, "tipo"}. False = vale olhar antes
de gerar (a página leva até o plano); None = só para saber. Nada aqui impede de gerar.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from . import faixas, ilusoes, legenda, midia, titulo, vista

MAX_POR_TIPO = 3
PARADO_PCT_S = 1.0       # %/s de velocidade da imagem abaixo do qual a cena está quase parada
FOLGA_FIM = 0.2          # s que o render completa repetindo o último quadro (montagem.FOLGA_FIM)
PICO_MAX = -1.0          # dBTP: acima disso, o som pode estourar no celular
LUFS_ALVO = -14.0
LUFS_TOL = 1.0
DUR_TOL = 0.1            # s de diferença aceitos na duração do vídeo pronto


def _s(v: float) -> str:
    return f"{v:.1f}".replace(".", ",") + " s"


def _n(p: dict) -> str:
    return f"plano {int(p['n']):02d}"


def _onde(p: dict, k: int) -> str:
    """O plano ou, numa cena com 3 takes, qual deles: "plano 04 (em cima)"."""
    return _n(p) + (f" ({faixas.posicoes(p)[k]})" if p.get("faixas") else "")


def _diz(out: list, ok, texto: str, n: int | None = None, tipo: str = "") -> None:
    out.append({"ok": ok, "texto": texto, "n": n, "tipo": tipo})


# --------------------------------------------------------------------------- antes de gerar

def _tem_ceu(pasta: Path, q: dict, c: dict) -> bool:
    ini, graus = float(q["inicio_fonte"]), (c.get("metricas") or {}).get("gimbal_graus")
    try:
        return ilusoes.tem_ceu(ilusoes.medir(pasta, q["arquivo"], ini, ini + float(q["dur_fonte"]), graus))
    except (midia.ErroMidia, OSError):
        return True         # sem as miniaturas não dá para saber


def antes(pasta: Path, doc: dict, titulo_txt: str | None = None, subtitulo: str | None = None,
          modelo_titulo: str = "minimo", vinhetas: dict | None = None) -> list[dict]:
    """O que costuma estragar um vídeo, conferido no storyboard: cena ou vista repetida, cena ⛔ ou que saiu
    da triagem, plano quase parado, material que acaba antes do plano, título fora da área livre, legenda sem tempo ou
    escrita para outra cena, duração além do formato, speed ramp pedido e não aplicado e espaço em disco."""
    from . import montagem, projeto

    out: list[dict] = []
    fmt = montagem.FORMATOS[doc["formato"]]
    planos = doc["planos"]
    try:
        tri = projeto.carregar_triagem(pasta)
    except midia.ErroMidia:
        tri = None
    tem_tri = tri is not None
    tri = tri or {"cenas": []}
    por_id = {c["id"]: c for c in tri["cenas"]}
    # cada take do vídeo: (plano, o take, como chamá-lo); uma cena com 3 takes conta três
    takes = [(p, q, _onde(p, k)) for p in planos for k, q in enumerate(faixas.partes(p))]
    cenas = []
    for _, q, _ in takes:
        c = por_id.get(q["cena"])
        cenas.append(c if c is not None and c["arquivo"] == q["arquivo"] else montagem.cena_do_plano(tri["cenas"], q))

    # cena repetida
    onde: dict[str, int] = {}
    rep = []
    for p, q, nome in takes:
        if q["cena"] in onde and not (p.get("ilusao") and onde[q["cena"]] == p["n"]):    # o mundo dobrado é a mesma cena
            rep.append((p, nome, q["cena"], onde[q["cena"]]))
        onde.setdefault(q["cena"], p["n"])
    for p, nome, cena, primeiro in rep[:MAX_POR_TIPO]:
        _diz(out, False, f"{nome}: a cena {cena} já está no plano {primeiro:02d}", p["n"], "repetida")

    # vista repetida: mesmo critério da escolha automática (vista.py), no pedaço usado de cada cena
    vistas = vista.Vistas(pasta / midia.PASTA_SAIDA / "triagem")
    pedacos = [montagem.Pedaco(c, float(q["inicio_fonte"]), float(q.get("rampa", 1.0)), faixas.na_tela(q))
               if c else None for (p, q, _), c in zip(takes, cenas)]
    pares = [(takes[j], takes[i]) for i, j in montagem.pares_de_vista(pedacos, vistas)
             if takes[i][1]["cena"] != takes[j][1]["cena"] and not (takes[i][0] is takes[j][0] and takes[i][0].get("ilusao"))]
    for (p, _, nome), (outro, _, _) in pares[:MAX_POR_TIPO]:
        _diz(out, False, f"{nome}: vista parecida com a " + ("de outro take do mesmo plano" if outro is p
             else f"do plano {outro['n']:02d}"), p["n"], "vista")

    # ⛔ e cenas que saíram da triagem
    for (p, q, nome), c in zip(takes, cenas):
        if c is None:
            if tem_tri:
                _diz(out, False, f"{nome}: a cena {q['cena']} saiu da triagem", p["n"], "sumiu")
        elif c.get("nunca"):
            _diz(out, False, f"{nome}: a cena {c['id']} está marcada ⛔", p["n"], "nunca")

    # material que acaba antes do fim do plano (o render pararia com erro)
    for p, q, nome in takes:
        try:
            dur_arq = midia.probe(midia.caminho_take(pasta, q["arquivo"])).duracao
        except midia.ErroMidia:
            _diz(out, False, f"{nome}: o arquivo {q['arquivo']} não abre", p["n"], "arquivo")
            continue
        falta = float(q["inicio_fonte"]) + float(q["dur_fonte"]) - dur_arq
        if dur_arq and falta > FOLGA_FIM:
            _diz(out, False, f"{nome}: o take acaba {_s(falta)} antes do fim do plano", p["n"], "curto")

    # quase parado e sem o zoom lento
    parados = [(p, c) for (p, _, _), c in zip(takes, cenas)
               if c and not faixas.em_faixa(p) and float((c.get("metricas") or {}).get("velocidade_pct_s", 99)) < PARADO_PCT_S
               and float(p.get("rampa", 1)) <= 1 and not p.get("zoom")]
    for p, c in parados[:MAX_POR_TIPO]:
        _diz(out, None, f"{_n(p)}: imagem quase parada ({c.get('manobra') or 'pairando'}) e sem zoom lento",
              p["n"], "parado")

    # ilusões: sem céu nos takes, os dois mundos se atropelam
    com_ilusao = [p for p in planos if p.get("ilusao")]
    for (p, q, nome), c in zip(takes, cenas):
        if c and p.get("ilusao") and p["ilusao"]["tipo"] != "espelho" and not _tem_ceu(pasta, q, c):
            _diz(out, False, f"{nome}: a cena {c['id']} quase não tem céu neste trecho, e a ilusão pode ficar estranha", p["n"], "ceu")
    if com_ilusao:
        _diz(out, True, f"ilusão em {len(com_ilusao)} plano{'s' if len(com_ilusao) > 1 else ''}", None, "ilusao")

    # título dentro da área livre
    if titulo_txt:
        W, H = fmt.largura, fmt.altura
        x0, y0, x1, y1 = titulo.zona_segura(W, H)
        fora = []
        for ln in titulo.layout(modelo_titulo if modelo_titulo in titulo.MODELOS else "minimo", W, H,
                                titulo_txt, subtitulo or None):
            larg = titulo._medir(ln.fonte, ln.tam, ln.texto)
            xa = (W - larg) / 2 if ln.x is None else ln.x
            if xa < x0 - 2 or xa + larg > x1 + 2 or ln.y < y0 - 2 or ln.y + ln.tam * 1.2 > y1 + 2:
                fora.append(ln.campo)
        if fora:
            _diz(out, False, f"o {' e o '.join('título' if f == 'titulo' else 'subtítulo' for f in fora)} passa da "
                 "área livre da tela: encurte o texto", None, "titulo")
        elif modelo_titulo == "aviao" and legenda.titulo_pequeno(titulo_txt, W, H):
            _diz(out, None, "o título é comprido e as letras ficaram pequenas: encurte, ou passe uma parte para o "
                 "subtítulo", None, "titulo")
        else:
            _diz(out, True, "título dentro da área livre", None, "titulo")

    # legendas dos planos
    trechos, sem_tempo = legenda.do_video(pasta, planos, float(doc["duracao"]), titulo_txt, subtitulo, modelo_titulo)
    com_titulo = titulo.janela(modelo_titulo).fim if titulo_txt else 0.0
    for p in planos:
        leg = p.get("legenda")
        if p["n"] in sem_tempo:
            _diz(out, False, f"{_n(p)}: a legenda não tem tempo de aparecer ("
                 + ("o título ainda está na tela" if float(p["inicio_saida"]) < com_titulo else "o plano é curto")
                 + "): ponha em outro plano", p["n"], "legenda")
        elif leg and all(leg.get("cena") != q["cena"] for q in faixas.partes(p)):
            _diz(out, False, f"{_n(p)}: a cena mudou depois que você escreveu a legenda \"{leg['texto']}\": confira",
                 p["n"], "legenda")
    if n_leg := sum(1 for tr in trechos if tr.n is not None):
        _diz(out, True, f"legenda em {n_leg} plano{'s' if n_leg > 1 else ''}", None, "legenda")

    # 3 takes juntos: quantos o "Montar storyboard" conseguiu pôr
    pediu, tem = int((doc.get("opcoes") or {}).get("trios") or 0), sum(1 for p in planos if faixas.trio(p))
    if tem:
        _diz(out, True, f"3 takes juntos em {tem} plano{'s' if tem > 1 else ''}", None, "trios")
    if tem < pediu and not doc.get("editado"):
        _diz(out, None, f"cenas com 3 takes juntos: pediu {pediu}, "
             + (f"só deu para {tem}" if tem else "não deu para nenhuma")
             + ". Cada uma pede 3 cenas selecionadas (de preferência horizontais), com a duração do plano e fora do resto "
             "do vídeo; o gancho "
             "e o final ficam como estão", None, "trios")

    # duração
    vinhetas = vinhetas or {}
    total = float(doc["duracao"]) + sum(vinhetas.values())
    if total > fmt.dur_max + 0.01:
        _diz(out, False, f"{_s(total)} com as vinhetas: passa do limite de {fmt.dur_max:.0f} s do formato",
             None, "duracao")
    pedido = (doc.get("pedido") or {}).get("duracao")
    if pedido and float(doc["duracao"]) < float(pedido) - 3:
        _diz(out, None, f"o vídeo ficou com {_s(float(doc['duracao']))} (pedido: {float(pedido):.0f} s), "
             + ("para não repetir cena" if doc.get("encurtado") and not doc.get("editado")
                else "para fechar na frase da música"), None, "duracao")

    # speed ramp
    if float((doc.get("opcoes") or {}).get("rampa", 1)) > 1:
        n = sum(1 for p in planos if float(p.get("rampa", 1)) > 1)
        _diz(out, n > 0 or None, f"speed ramp em {n} plano{'s' if n != 1 else ''}" if n else
             "speed ramp pedido, mas nenhuma cena serviu (só entra nas cenas mais calmas, com material de sobra)",
             None, "rampa")

    # espaço em disco (a mesma conta do render)
    try:
        cfg = midia.ENTREGA[fmt.perfil]
        estimado = total * cfg["maximo"] * 1e6 / 8 * 2.2
        livre = midia.espaco_livre(pasta)
        if estimado > livre - 1.0e9:
            _diz(out, False, f"disco: faltam ~{(estimado + 1e9 - livre) / 1e9:.1f} GB para gerar "
                 f"({livre / 1e9:.1f} GB livres)", None, "disco")
        elif livre < 5e9:
            _diz(out, None, f"disco: {livre / 1e9:.1f} GB livres", None, "disco")
    except (OSError, KeyError):
        pass

    if not any(x["ok"] is False for x in out):
        _diz(out, True, "nada para arrumar no storyboard", None, "geral")
    return out


# --------------------------------------------------------------------------- depois de gerar

def medir_audio(arq: Path) -> dict:
    """Loudness integrado (LUFS) e pico verdadeiro (dBTP) do áudio do arquivo."""
    r = subprocess.run(["ffmpeg", "-v", "info", "-nostdin", "-i", str(arq), "-vn", "-af", "ebur128=peak=true",
                        "-f", "null", "-"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    resumo = r.stderr[r.stderr.rfind("Summary:"):] if "Summary:" in r.stderr else ""
    lufs = re.search(r"I:\s+(-?[\d.]+|-inf) LUFS", resumo)
    pico = re.search(r"True peak:\s+Peak:\s+(-?[\d.]+|-inf) dBFS", resumo)

    def num(m):
        if not m:
            return None
        return None if m.group(1) == "-inf" else float(m.group(1))
    return {"lufs": num(lufs), "pico": num(pico)}


def _intervalos(txt: str, ini: str, fim: str) -> list[tuple[float, float]]:
    """Pares (início, fim) dos eventos do blackdetect/freezedetect no log do ffmpeg."""
    if ini == "black_start":
        return [(float(a), float(b)) for a, b in re.findall(r"black_start:\s*([\d.]+)\s+black_end:\s*([\d.]+)", txt)]
    starts = [float(x) for x in re.findall(r"freeze_start:\s*([\d.]+)", txt)]
    ends = [float(x) for x in re.findall(r"freeze_end:\s*([\d.]+)", txt)]
    return [(a, ends[k] if k < len(ends) else float("inf")) for k, a in enumerate(starts)]


def depois(video: Path, duracao: float, fps: tuple[int, int], antes_s: float = 0.0, depois_s: float = 0.0,
           fade_final: float = 0.6) -> list[dict]:
    """Confere o vídeo pronto: duração, quadros, volume, pico de som e trechos pretos ou congelados (fora das
    vinhetas, que são paradas de propósito, e do escurecimento do fim)."""
    out: list[dict] = []
    total = antes_s + duracao + depois_s
    r = subprocess.run(["ffprobe", "-v", "error", "-count_packets", "-select_streams", "v:0", "-show_entries",
                        "stream=nb_read_packets:format=duration", "-of", "json", str(video)],
                       capture_output=True, text=True)
    try:
        j = json.loads(r.stdout)
        quadros = int(j["streams"][0]["nb_read_packets"])
        dur_arq = float(j["format"]["duration"])
    except (ValueError, KeyError, IndexError):
        _diz(out, False, "não deu para ler o vídeo pronto", None, "arquivo")
        return out
    esperado = int(round(total * fps[0] / fps[1]))
    _diz(out, abs(dur_arq - total) <= DUR_TOL, f"duração {_s(dur_arq)}"
         + ("" if abs(dur_arq - total) <= DUR_TOL else f" (esperado {_s(total)})"), None, "duracao")
    _diz(out, abs(quadros - esperado) <= 2, f"{quadros} quadros"
         + ("" if abs(quadros - esperado) <= 2 else f" (esperado {esperado})"), None, "quadros")

    r = subprocess.run(["ffmpeg", "-v", "info", "-nostdin", "-i", str(video),
                        "-vf", "scale=270:-2,blackdetect=d=0.25:pic_th=0.98:pix_th=0.08,freezedetect=n=-60dB:d=0.6",
                        "-af", "ebur128=peak=true", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    txt = r.stderr
    resumo = txt[txt.rfind("Summary:"):] if "Summary:" in txt else ""
    m_l = re.search(r"I:\s+(-?[\d.]+) LUFS", resumo)
    m_p = re.search(r"True peak:\s+Peak:\s+(-?[\d.]+) dBFS", resumo)
    if m_l:
        lufs = float(m_l.group(1))
        ok = abs(lufs - LUFS_ALVO) <= LUFS_TOL
        _diz(out, ok, f"volume {lufs:.1f} LUFS".replace(".", ",") + ("" if ok else f" (alvo {LUFS_ALVO:.0f})"),
             None, "volume")
    if m_p:
        pico = float(m_p.group(1))
        ok = pico <= PICO_MAX + 0.05
        _diz(out, ok, f"pico de som {pico:+.1f} dB".replace(".", ",") + ("" if ok else ": pode estourar"),
             None, "pico")
    util = (antes_s, antes_s + duracao - max(0.0, fade_final))     # fora das vinhetas e do fade

    def dentro(a, b):
        return min(b, util[1]) - max(a, util[0])
    pretos = [(a, b) for a, b in _intervalos(txt, "black_start", "") if dentro(a, b) > 0.2]
    parados = [(a, min(b, total)) for a, b in _intervalos(txt, "freeze_start", "") if dentro(a, min(b, total)) > 0.5]
    _diz(out, not pretos, "sem trecho preto" if not pretos else
         "trecho preto em " + ", ".join(f"{_s(a)}–{_s(b)}" for a, b in pretos[:3]), None, "preto")
    _diz(out, not parados, "sem imagem congelada" if not parados else
         "imagem congelada em " + ", ".join(f"{_s(a)}–{_s(b)}" for a, b in parados[:3]), None, "congelado")
    return out
