"""Etapa 3 — vertical 9:16 (1080x1920).

Takes horizontais: recorte 9:16 da altura total do 4K (1216x2160 -> 1080x1920), posicionado por
  - centro:   meio do quadro
  - fixo:     posição constante escolhida por saliência (padrão)
  - seguir:   acompanha a região de interesse com movimento suave e velocidade limitada
Takes já verticais passam direto (só redimensionados). Um horizontal com a câmera reta para baixo entra girado 90°,
inteiro, em vez de recortado (girar.py; o campo "girar" da cena guarda a sua escolha: 90, -90 ou 0).

O plano de cada cena fica em _edicao/vertical/enquadramento.json, editável: 'x' (0 = esquerda,
1 = direita) ou 'pontos' [[t, x], ...] com 'manual': true para não ser recalculado. Na tela, você também escolhe
um assunto para seguir ou marca o recorte à mão em vários momentos (assunto.py): os dois viram 'pontos'.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import cv2
import numpy as np

from . import cor, girar, midia, perfil_cor, progresso, projeto

SAIDA_W, SAIDA_H = 1080, 1920
ASPECTO = 9 / 16
VEL_MAX = 0.04          # 'seguir': deslocamento máximo do recorte, fração da largura por segundo
SUAVIZACAO_S = 1.5      # 'seguir': sigma (s) da suavização gaussiana do caminho
ESPACO = 0.15           # 'fixo': espaço para o lado em que a câmera vai, em fração da largura do recorte
ESPACO_FLUXO = 4.0      # ...quase todo quando a imagem corre a essa velocidade (%/s)


# --------------------------------------------------------------------------- saliência

def _norm(x: np.ndarray) -> np.ndarray:
    x = x - x.min()
    return x / (x.max() + 1e-9)


def saliencia(bgr: np.ndarray) -> np.ndarray:
    """Mapa de saliência 72x128: resíduo espectral (estrutura) + contraste de cor em Lab."""
    pequeno = cv2.resize(bgr, (128, 72), interpolation=cv2.INTER_AREA)
    cinza = cv2.cvtColor(pequeno, cv2.COLOR_BGR2GRAY).astype(np.float32)
    F = np.fft.fft2(cinza)
    amp = np.log(np.abs(F) + 1e-6)
    residuo = amp - cv2.blur(amp, (3, 3))
    s1 = np.abs(np.fft.ifft2(np.exp(residuo + 1j * np.angle(F)))) ** 2
    s1 = cv2.GaussianBlur(s1.astype(np.float32), (0, 0), 2.5)
    # contraste de cor centro-entorno: destaca objetos (sol, barco, ilha) e ignora gradientes amplos do céu
    lab = cv2.cvtColor(pequeno, cv2.COLOR_BGR2LAB).astype(np.float32)
    s2 = np.linalg.norm(cv2.GaussianBlur(lab, (0, 0), 1.5) - cv2.GaussianBlur(lab, (0, 0), 10), axis=2)
    # a FFT trata a imagem como periódica e cria saliência falsa nas bordas: atenua uma faixa de 8 px
    return (_norm(s1) + _norm(s2)) * _BORDA


def _taper(n: int, m: int = 8) -> np.ndarray:
    r = np.ones(n, np.float32)
    rampa = 0.5 - 0.5 * np.cos(np.linspace(0, np.pi, m))
    r[:m], r[-m:] = rampa, rampa[::-1]
    return r


_BORDA = np.outer(_taper(72), _taper(128))


def _perfil(bgr: np.ndarray) -> np.ndarray:
    """Saliência por coluna, com preferência pelo centro (evita grudar na borda)."""
    p = saliencia(bgr).sum(axis=0)
    x = np.linspace(-1, 1, len(p))
    p = (p - np.percentile(p, 20)).clip(0) * (0.55 + 0.45 * np.exp(-(x / 0.7) ** 2))
    return p / (p.sum() + 1e-9)


def _melhor_centro(perfil: np.ndarray, frac_recorte: float) -> tuple[float, float]:
    """(centro 0-1 da janela de maior saliência, 'contraste' da escolha: max/média das janelas)."""
    n = len(perfil)
    w = max(3, int(round(frac_recorte * n)))
    # janela de Hann: um objeto no meio do recorte vale mais que na beirada (não corta o sol ao meio)
    soma = np.convolve(perfil, np.hanning(w), mode="valid")
    k = int(np.argmax(soma))
    return (k + w / 2) / n, float(soma.max() / (soma.mean() + 1e-9))


# --------------------------------------------------------------------------- plano de enquadramento

def _quadros_da_cena(dir_cache: Path, info: midia.InfoVideo, inicio: float, fim: float) -> list[tuple[float, np.ndarray]]:
    """Miniaturas de 1 em 1 s guardadas pela triagem; se o cache sumiu, decodifica de novo."""
    pasta = dir_cache / info.caminho.stem
    quadros = []
    for f in sorted(pasta.glob("*.jpg")) if pasta.is_dir() else []:
        t = float(f.stem)
        if inicio - 0.5 <= t <= fim + 0.5:
            img = midia.ler_imagem(f)
            if img is not None:
                quadros.append((t, img))
    if len(quadros) >= max(1, int(fim - inicio) - 1):
        return quadros
    metodo = midia.escolher_decodificador(info.caminho)
    quadros, prox = [], inicio
    for i, bgr in midia.ler_frames(info, 480, metodo):
        t = i / info.fps
        if t > fim:
            break
        if t >= prox:
            quadros.append((t, bgr.copy()))
            prox += 1.0
    return quadros


def _limitar_velocidade(xs: np.ndarray, ts: np.ndarray, vmax: float) -> np.ndarray:
    xs = xs.copy()
    for _ in range(2):  # ida e volta
        for i in range(1, len(xs)):
            d = vmax * (ts[i] - ts[i - 1])
            xs[i] = np.clip(xs[i], xs[i - 1] - d, xs[i - 1] + d)
        for i in range(len(xs) - 2, -1, -1):
            d = vmax * (ts[i + 1] - ts[i])
            xs[i] = np.clip(xs[i], xs[i + 1] - d, xs[i + 1] + d)
    return xs


def _simplificar(pontos: list[list[float]], tol: float = 0.004) -> list[list[float]]:
    """Remove pontos intermediários quase colineares (mantém a expressão do ffmpeg curta)."""
    if len(pontos) <= 2:
        return pontos
    out = [pontos[0]]
    for i in range(1, len(pontos) - 1):
        (t0, x0), (t1, x1), (t2, x2) = out[-1], pontos[i], pontos[i + 1]
        interp = x0 + (x2 - x0) * (t1 - t0) / max(t2 - t0, 1e-6)
        if abs(interp - x1) > tol:
            out.append(pontos[i])
    out.append(pontos[-1])
    return out


def planejar(cena: dict, info: midia.InfoVideo, dir_cache: Path, modo: str) -> dict:
    base = {k: cena[k] for k in ("arquivo", "inicio", "fim", "orientacao")}
    if info.vertical:
        return {**base, "modo": "nativo", "manual": False}
    frac = (info.altura_exib * ASPECTO) / info.largura_exib  # largura do recorte / largura total
    meia = frac / 2
    if modo == "centro":
        return {**base, "modo": "centro", "x": 0.5, "manual": False}

    quadros = _quadros_da_cena(dir_cache, info, cena["inicio"], cena["fim"])
    if not quadros:
        return {**base, "modo": "centro", "x": 0.5, "manual": False, "obs": "sem quadros p/ saliência"}
    perfis = [_perfil(img) for _, img in quadros]

    if modo == "fixo":
        x, forca = _melhor_centro(np.mean(perfis, axis=0), frac)
        if forca < 1.15:  # nada se destaca: centro é a escolha mais segura
            x = 0.5
        # imagem correndo para a direita = câmera indo para a esquerda: é de lá que vem o que falta ver
        fluxo = float((cena.get("metricas") or {}).get("fluxo_x") or 0.0)
        x = float(np.clip(x - ESPACO * frac * np.tanh(fluxo / ESPACO_FLUXO), meia, 1 - meia))
        return {**base, "modo": "fixo", "x": round(x, 3), "destaque": round(forca, 2), "manual": False}

    # seguir
    ts = np.array([t for t, _ in quadros], float)
    xs = np.array([_melhor_centro(p, frac)[0] for p in perfis])
    if len(xs) >= 3:
        xs = np.array([np.median(xs[max(0, i - 1):i + 2]) for i in range(len(xs))])
        r = int(np.ceil(3 * SUAVIZACAO_S))  # amostras de 1 em 1 s
        k = np.arange(-r, r + 1)
        g = np.exp(-0.5 * (k / SUAVIZACAO_S) ** 2)
        xp = np.pad(xs, r, mode="edge")
        xs = np.convolve(xp, g / g.sum(), mode="valid")
    xs = np.clip(_limitar_velocidade(xs, ts, VEL_MAX), meia, 1 - meia)
    ts[0], ts[-1] = min(ts[0], cena["inicio"]), max(ts[-1], cena["fim"])
    pontos = _simplificar([[round(float(t), 2), round(float(x), 4)] for t, x in zip(ts, xs)])
    return {**base, "modo": "seguir", "pontos": pontos, "manual": False}


def carregar_planos(arq: Path) -> dict:
    if arq.exists():
        try:
            return json.loads(arq.read_text(encoding="utf-8")).get("cenas", {})
        except json.JSONDecodeError as e:
            raise midia.ErroMidia(f"{arq.name} com erro de JSON (linha {e.lineno}): corrija ou apague o arquivo")
    return {}


def salvar_planos(arq: Path, planos: dict) -> None:
    doc = {
        "versao": 1,
        "instrucoes": ("x = centro do recorte 9:16 (0 = borda esquerda, 1 = direita). Para mudar à mão: "
                       "edite 'x' (ou 'pontos': [[t, x], ...] com t em segundos do arquivo original) e "
                       "ponha 'manual': true para não ser recalculado. Numa cena vertical (só recortada numa "
                       "faixa de 3 takes juntos), x é o centro da tira na altura: 0 = em cima, 1 = embaixo. "
                       "girar = 90 (horário), -90 (anti-horário) ou 0: a cena entra girada inteira quando vai para a "
                       "outra orientação (sem o campo: só as com a câmera reta para baixo)."),
        "cenas": planos,
    }
    projeto.gravar_json(arq, doc)  # num temporário e troca: uma queda no meio não estraga os planos manuais


def posicao(plano: dict, t: float) -> float:
    """Centro x (0-1) do recorte no instante t (segundos do arquivo)."""
    if "pontos" in plano and plano["pontos"]:
        ts, xs = zip(*plano["pontos"])
        return float(np.interp(t, ts, xs))
    return float(plano.get("x", 0.5))


# --------------------------------------------------------------------------- render

def expr_recorte(plano: dict, t0: float, largura: int, w_rec: int) -> str:
    """Expressão do ffmpeg (variável t = tempo desde o início do trecho) para o x do crop (numa faixa de 3 takes
    juntos, o y da tira de um take vertical: aí `largura` e `w_rec` são alturas)."""
    lim = f"{largura - w_rec}"
    pts = plano.get("pontos") or []
    if len(pts) < 2:
        x = posicao(plano, t0) * largura - w_rec / 2
        return f"{min(max(round(x), 0), largura - w_rec)}"
    # interpolação linear por partes: x0 + soma(inclinação_i * clip(T - t_i, 0, dur_i)), T = t + t0
    (ta, xa) = pts[0]
    termos = [f"{xa * largura:.2f}"]
    for (t1, x1), (t2, x2) in zip(pts[:-1], pts[1:]):
        d = t2 - t1
        if d <= 0:
            continue
        inc = (x2 - x1) * largura / d
        if abs(inc) > 1e-3:
            termos.append(f"{inc:+.3f}*clip(t{t0 - t1:+.3f},0,{d:.3f})")
    return f"clip({''.join(termos)}-{w_rec / 2:.1f},0,{lim})"


def largura_recorte(W: int, H: int, w: int, h: int) -> int:
    """Largura da faixa do take W x H que vira a saída w x h (9:16, 4:5 ou 1:1)."""
    return min(W, int(round(H * w / h / 2)) * 2)


def filtro_vertical(info: midia.InfoVideo, plano: dict, t0: float, metodo: str,
                    cadeia_cor: str | None, pix_fmt: str, saida: tuple[int, int] = (SAIDA_W, SAIDA_H),
                    lado_maior: int | None = None) -> tuple[list[str], str]:
    """(args antes do -i, filtergraph -vf) para gerar `saida` (1080x1920) a partir de t0 (s do arquivo).
    `lado_maior` decodifica o horizontal já reduzido (prévia: bem mais rápido que ler o 4K inteiro)."""
    sw, sh = saida
    if info.vertical:
        pre, vf, _ = midia.entrada_reduzida(info, sh, metodo)
        vf += (f",scale={sw}:{sh}:force_original_aspect_ratio=increase:flags=lanczos,"
               f"crop={sw}:{sh},setsar=1")
    else:
        if lado_maior:
            pre, vf, (W, H) = midia.entrada_reduzida(info, lado_maior, metodo)
        else:
            pre, vf = midia.entrada_completa(info, metodo)
            W, H = info.largura_exib, info.altura_exib
        w_rec = largura_recorte(W, H, sw, sh)
        vf += (f",crop=w={w_rec}:h={H}:x='{expr_recorte(plano, t0, W, w_rec)}':y=0,"
               f"scale={sw}:{sh}:flags=lanczos,setsar=1")
    vf += f",{cadeia_cor}" if cadeia_cor else f",format={pix_fmt}"
    return pre, vf


def renderizar(pasta: Path, plano: dict, destino: Path, trat: cor.Tratamento | None = None,
               inicio: float | None = None, fim: float | None = None, qualidade: int = 18, girado: int = 0) -> None:
    """Um take em 9:16. `girado`: 90 ou -90 para entrar girado inteiro, em vez do recorte (girar.py)."""
    info = girar.info_girada(midia.probe(midia.caminho_take(pasta, plano["arquivo"])), girado)
    metodo = midia.escolher_decodificador(info.caminho)
    enc = midia.escolher_encoder("h264")
    pix = midia.pix_fmt_encoder(enc)
    t0 = plano["inicio"] if inicio is None else inicio
    t1 = plano["fim"] if fim is None else fim
    conv = perfil_cor.filtro_de(info)  # D-Log M/HLG -> Rec.709 (também sem look)
    cadeia = cor.cadeia_cor(trat, 1.0, pix, conv) if trat or conv else None
    pre, vf = filtro_vertical(info, plano, t0, metodo, cadeia, pix)
    cmd = ["ffmpeg", "-v", "error", "-y", "-nostdin", *pre, "-ss", f"{t0:.3f}", "-t", f"{t1 - t0:.3f}",
           "-i", str(info.caminho), "-vf", vf, "-an",
           *midia.args_encoder(enc, qualidade), "-movflags", "+faststart", str(destino)]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0:
        raise midia.ErroMidia(f"falha ao renderizar {destino.name} ({enc}): "
                              f"{r.stderr.decode(errors='replace')[-800:]}")


# --------------------------------------------------------------------------- comando

def _chave(c: dict) -> tuple:
    return (c["arquivo"], round(c["inicio"], 2), round(c["fim"], 2))


def plano_da_cena(planos: dict, cena: dict) -> dict | None:
    """Plano de enquadramento de uma cena: o guardado com o ID dela, senão o do mesmo arquivo que mais
    se sobrepõe ao trecho (≥ 50 %). Assim um ajuste manual sobrevive a rodar a triagem de novo."""
    def casa(p: dict) -> float:
        if p.get("arquivo") != cena["arquivo"]:
            return 0.0
        return 1.0 if _chave(p) == _chave(cena) else midia.iou(p["inicio"], p["fim"], cena["inicio"], cena["fim"])

    proprio = planos.get(cena.get("id", ""))
    if proprio and casa(proprio) >= 0.5:
        return proprio
    melhor = max(planos.values(), key=casa, default=None)
    return melhor if melhor is not None and casa(melhor) >= 0.5 else None


def com_escolhas(novo: dict, velho: dict | None) -> dict:
    """O plano `novo` de uma cena com o que você escolheu no `velho` e não é o recorte (girar ou não)."""
    return {**novo, "girar": velho["girar"]} if velho and velho.get("girar") is not None else novo


def plano_completo(planos: dict, cena: dict, info: midia.InfoVideo, dir_cache: Path, modo: str = "fixo") -> dict:
    """O plano guardado da cena ou, se ela não tem um com recorte (só a escolha de girar, ou nada), o automático."""
    pv = plano_da_cena(planos, cena)
    if pv is not None and "modo" in pv:
        return pv
    return com_escolhas(planejar(cena, info, dir_cache, modo), pv)


def migrar_planos(planos: dict, cenas: list[dict]) -> dict:
    """Planos re-chaveados pelos IDs atuais da triagem (trecho atualizado; x/pontos/manual mantidos)."""
    novos = {}
    for c in cenas:
        p = plano_da_cena(planos, c)
        if p:
            novos[c["id"]] = {**p, **{k: c[k] for k in ("arquivo", "inicio", "fim", "orientacao")}}
    return dict(sorted(novos.items()))


def folha_enquadramento(planos: dict, cenas: list[dict], dir_cache: Path, destino: Path, titulo: str,
                        girados: set[str] | frozenset = frozenset()) -> None:
    from PIL import Image, ImageDraw

    from .contato import BRANCO, CINZA, FUNDO, _fonte, _nome_curto

    # a cena vertical com a tira da faixa escolhida (3 takes juntos) também tem plano, mas não é recortada aqui
    # e a horizontal com a câmera para baixo entra girada, inteira: não tem recorte para mostrar
    horiz = [c for c in cenas if planos[c["id"]].get("modo") != "nativo" and c["orientacao"] != "vertical"
             and c["id"] not in girados]
    n_vert = len(cenas) - len(horiz) - len(girados)
    FW, FH, RW = 240, 135, 76            # quadro 16:9, resultado 9:16
    TW = 3 * FW + RW + 4 * 6             # largura de um bloco
    COLS, M, TXT = 2, 16, 24
    linhas = max(1, (len(horiz) + COLS - 1) // COLS)
    W = M + COLS * (TW + M)
    H = 96 + linhas * (FH + TXT + M) + M
    folha = Image.new("RGB", (W, H), FUNDO)
    d = ImageDraw.Draw(folha)
    f_tit, f_txt, f_id = _fonte(26, True), _fonte(14), _fonte(15, True)
    d.text((M, 12), titulo, font=f_tit, fill=BRANCO)
    d.text((M, 50), f"{len(horiz)} cenas horizontais recortadas em 9:16 (início · meio · fim → resultado)   |   "
                    f"{n_vert} cenas já verticais passam direto"
                    + (f"   |   {len(girados)} com a câmera para baixo entram giradas" if girados else ""), font=f_txt, fill=CINZA)
    d.text((M, 70), "área clara = recorte 9:16; edite _edicao/vertical/enquadramento.json para ajustar",
           font=f_txt, fill=CINZA)

    for k, c in enumerate(horiz):
        p = planos[c["id"]]
        lin, col = divmod(k, COLS)
        x0 = M + col * (TW + M)
        y0 = 96 + lin * (FH + TXT + M)
        dur = c["fim"] - c["inicio"]
        tempos = [c["inicio"] + 0.1 * dur, c["inicio"] + 0.5 * dur, c["fim"] - 0.1 * dur]
        pasta_thumbs = dir_cache / Path(c["arquivo"]).stem
        thumbs = sorted(pasta_thumbs.glob("*.jpg")) if pasta_thumbs.is_dir() else []
        for j, t in enumerate(tempos):
            x = x0 + j * (FW + 6)
            if not thumbs:
                continue
            f = min(thumbs, key=lambda q: abs(float(q.stem) - t))
            im = Image.open(f).convert("RGB").resize((FW, FH), Image.LANCZOS)
            cx = posicao(p, float(f.stem)) * FW
            wr = FH * ASPECTO
            a, b = int(round(cx - wr / 2)), int(round(cx + wr / 2))
            escuro = im.point(lambda v: int(v * 0.35))
            escuro.paste(im.crop((a, 0, b, FH)), (a, 0))
            folha.paste(escuro, (x, y0))
            d.rectangle([x + a, y0, x + b - 1, y0 + FH - 1], outline=BRANCO, width=2)
            if j == 1:
                res = im.crop((a, 0, b, FH)).resize((RW, FH), Image.LANCZOS)
                folha.paste(res, (x0 + 3 * (FW + 6), y0))
        modo = p["modo"] + (" (manual)" if p.get("manual") else "")
        extra = f"x={p['x']:.2f}" if "x" in p else f"{len(p.get('pontos', []))} pontos"
        d.text((x0, y0 + FH + 4), c["id"], font=f_id, fill=BRANCO)
        d.text((x0 + 50, y0 + FH + 5), f"{_nome_curto(c['arquivo'])}  {c['inicio']:.1f}–{c['fim']:.1f}s  ·  "
                                       f"{modo}  ·  {extra}", font=f_txt, fill=CINZA)
    folha.save(destino, quality=88, optimize=True)


def executar(pasta: Path, modo: str, ids: list[str] | None, render: bool, trat: cor.Tratamento | None) -> None:
    import time

    from . import cor_cena
    from .cor_preview import carregar_triagem

    pasta = pasta.resolve()
    midia.exigir_ffmpeg()
    doc = carregar_triagem(pasta)
    dir_cache = pasta / midia.PASTA_SAIDA / "triagem" / "cache"
    saida = pasta / midia.PASTA_SAIDA / "vertical"
    saida.mkdir(parents=True, exist_ok=True)

    cenas = [c for c in doc["cenas"] if c["selecionada"]]
    if ids:
        faltando = set(ids) - {c["id"] for c in doc["cenas"]}
        if faltando:
            raise midia.ErroMidia(f"cenas não encontradas no triagem.json: {', '.join(sorted(faltando))}")
        cenas = [c for c in doc["cenas"] if c["id"] in ids]
    if not cenas:
        raise midia.ErroMidia("nenhuma cena selecionada no triagem.json")

    arq_planos = projeto.arq_enquadramento(pasta)
    arq_planos.parent.mkdir(parents=True, exist_ok=True)
    # mantém planos de cenas fora desta rodada, reassociados aos IDs atuais por arquivo/sobreposição
    planos = migrar_planos(carregar_planos(arq_planos), doc["cenas"])
    infos = {a: midia.probe(midia.caminho_take(pasta, a)) for a in {c["arquivo"] for c in cenas}}
    manuais = 0
    for c in cenas:
        velho = planos.get(c["id"])
        if velho and velho.get("manual"):
            manuais += 1
        else:
            planos[c["id"]] = com_escolhas(planejar(c, infos[c["arquivo"]], dir_cache, modo), velho)
    salvar_planos(arq_planos, dict(sorted(planos.items())))
    girados = {c["id"]: g for c in cenas if (g := girar.para(c, planos[c["id"]], "vertical"))}

    destino = saida / "enquadramento.jpg"
    folha_enquadramento(planos, cenas, dir_cache, destino, f"Vertical 9:16 — {pasta.name} (modo {modo})", set(girados))
    print(f"{len(cenas)} cenas planejadas (modo {modo}; {manuais} manuais mantidas"
          + (f"; {len(girados)} com a câmera para baixo entram giradas" if girados else "") + ")")
    print(f"plano:  {arq_planos}")
    print(f"folha:  {destino}")

    if not render:
        return
    dir_takes = saida / "takes"
    dir_takes.mkdir(exist_ok=True)
    total = sum(c["fim"] - c["inicio"] for c in cenas)
    estimado = total * 30e6 / 8  # ~30 Mbit/s em 1080x1920 alta qualidade
    livre = midia.espaco_livre(saida)
    if estimado > livre - 1.5e9:
        raise midia.ErroMidia(f"espaço insuficiente: ~{estimado / 1e9:.1f} GB estimados, {livre / 1e9:.1f} GB livres. "
                              f"Use --cenas para renderizar menos.")
    enc = midia.escolher_encoder("h264")
    print(f"renderizando {len(cenas)} takes ({total:.0f}s, ~{estimado / 1e9:.1f} GB) com {enc}"
          + (f", cor: {trat.rotulo()}" if trat else ""))
    t0 = time.time()
    cores = cor_cena.ler(pasta)
    for k, c in enumerate(cenas, 1):
        nome = f"{c['id']}_{Path(c['arquivo']).stem}.mp4"
        t = time.time()
        renderizar(pasta, planos[c["id"]], dir_takes / nome, cor_cena.tratamento(trat, cor_cena.da_cena(cores, c)),
                   girado=girados.get(c["id"], 0))
        print(f"  [{k:>2}/{len(cenas)}] {nome}  {c['fim'] - c['inicio']:5.1f}s  ({time.time() - t:.0f}s)", flush=True)
        progresso.evento(k / len(cenas), "takes", feitos=k, total=len(cenas))
    print(f"takes em {dir_takes}  ({time.time() - t0:.0f}s)")
