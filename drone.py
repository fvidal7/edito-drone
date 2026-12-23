"""CLI de edição de vídeos de drone.

    python drone.py checar                 # ffmpeg, aceleração por hardware, dependências
    python drone.py triagem <pasta>        # etapa 1: seleciona cenas, gera contact sheet + JSON
    python drone.py laboratorio <pasta> [--pesos x.json] [--tremor-max 0.2]   # reavalia pelo cache
    python drone.py looks                  # lista looks e LUTs
    python drone.py cor <pasta> [--look quente] [--lut "Colorfull Scape"] [--antes-depois]
    python drone.py vertical <pasta> [--modo fixo|seguir|centro] [--render --look natural]
    python drone.py reels <pasta> --musica x.mp3 --look natural [--titulo "Saquarema"] [--speed-ramp]
                          [--plano-min 1.5 --plano-max 3.5] [--versao nova] [--destino feed45|quadrado]
                          [--modelo-titulo aviao|minimo|cinema|legenda] [--sem-marca] [--sem-vinheta]
                          [--final-tracado [VOO]]
    python drone.py youtube <pasta> --musica x.mp3 --look natural [--resolucao 4k|1080] [--duracao 60]
    python drone.py plano <pasta> --formato reels --musica x.mp3 [--versao nova | --regerar]   # só planeja
    python drone.py reels <pasta> --do-storyboard [--previa] --look natural   # renderiza o storyboard
    python drone.py takes <pasta> --look natural [--formato original|vertical|horizontal] [--qualidade original|4k|1080]
    python drone.py takes <pasta> --qualidade original --destino "E:\\Clientes\\Joao"   # copia sem recodificar
    python drone.py melhores [<pasta> --cenas c001,c002]   # guarda na biblioteca dos melhores takes (ou a lista)
    python drone.py recortes <pasta>       # lista os recortes do voo (criados na aba Triagem)
    python drone.py config [chave valor]   # mostra/muda as Configurações (pastas, marca d'água, vinheta...)
    python drone.py local <pasta>          # cidade do voo pelo GPS (para o título)
    ... reels/youtube/plano/takes aceitam --recorte <nome>: só as cenas daquele recorte (ex.: um motoqueiro)

Saídas em <pasta>/_saida/ (pode apagar) e <pasta>/_edicao/ (suas escolhas); os vídeos prontos vão para Documents/Drone/videos prontos IA
(DRONE_PASTA_FINAIS troca). Os vídeos originais nunca são alterados.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from dronetools import midia


def cmd_checar(_args) -> int:
    midia.exigir_ffmpeg()
    print(midia.versao_ffmpeg())
    for codec in ("h264", "hevc"):
        print(f"encoder {codec}: {midia.escolher_encoder(codec)}")
    nv = midia.encoder_disponivel("h264_nvenc")
    print(f"NVENC: {'disponível' if nv else 'indisponível (sem GPU NVIDIA) — usando alternativa acima'}")
    from importlib.metadata import PackageNotFoundError, version

    faltando = False
    for mod, pacote in (("scenedetect", "scenedetect"), ("cv2", "opencv-python"), ("numpy", "numpy"),
                        ("PIL", "pillow"), ("librosa", "librosa"), ("scipy", "scipy"), ("flask", "flask")):
        try:
            __import__(mod)
            print(f"{mod}: {version(pacote)}")
        except Exception:  # noqa: BLE001 — import quebrado também conta como faltando
            faltando = True
            print(f"{mod}: FALTANDO")
    opencvs = []
    for pacote in ("opencv-python", "opencv-python-headless"):
        try:
            opencvs.append(f"{pacote} {version(pacote)}")
        except PackageNotFoundError:
            pass
    if len(opencvs) > 1:
        print(f"AVISO: dois pacotes do OpenCV instalados ({', '.join(opencvs)}); deixe só o opencv-python:\n"
              "  .venv\\Scripts\\pip uninstall -y opencv-python-headless\n"
              "  .venv\\Scripts\\pip install --force-reinstall --no-deps opencv-python")
    if faltando:
        print("rode: .venv\\Scripts\\pip install -r requirements.lock")
    return 1 if faltando else 0


def cmd_triagem(args) -> int:
    from dronetools import triagem

    p = triagem.Parametros(
        corte_inicio=args.corte_inicio, corte_fim=args.corte_fim, corte_auto=not args.sem_corte_auto,
        acel_max=args.acel_max, dur_min=args.dur_min,
        limiar_cena=args.limiar_cena, brilho_min=args.brilho_min,
        tremor_max=args.tremor_max, velocidade_max=args.velocidade_max,
        limites_adaptativos=not args.sem_limites_adaptativos, manobra_min=args.manobra_min,
    )
    triagem.executar(Path(args.pasta), p, jobs=args.jobs, decodificador=args.decodificador,
                     manter_manuais=not args.ignorar_manuais)
    return 0


def cmd_laboratorio(args) -> int:
    from dronetools import laboratorio

    mudancas = {k: getattr(args, k) for k in ("corte_inicio", "corte_fim", "acel_max", "dur_min", "brilho_min",
                                              "tremor_max", "velocidade_max", "manobra_min")
                if getattr(args, k) is not None}
    if args.sem_corte_auto:
        mudancas["corte_auto"] = False
    if args.sem_limites_adaptativos:
        mudancas["limites_adaptativos"] = False
    pesos = Path(args.pesos) if args.pesos else None
    return laboratorio.executar(Path(args.pasta), mudancas, not args.ignorar_manuais, pesos)


def cmd_cor(args) -> int:
    from dronetools import cor_preview

    looks = [x.strip() for x in args.look.split(",")] if args.look else None
    cor_preview.executar(Path(args.pasta), looks, args.lut, args.lut_intensidade, args.intensidade,
                         args.normalizar, args.cenas, args.antes_depois)
    return 0


def _args_cor(p: argparse.ArgumentParser) -> None:
    p.add_argument("--look", help="look de cor (veja `drone.py looks`); sem isso, sem tratamento")
    p.add_argument("--intensidade", type=float, default=1.0, help="força do look (0-1.5)")
    p.add_argument("--lut", help="arquivo .cube ou nome de uma LUT da pasta de LUTs")
    p.add_argument("--lut-intensidade", type=float, default=0.7, help="mistura da LUT com o original (0-1)")


def _arg_normalizar(p: argparse.ArgumentParser) -> None:
    p.add_argument("--sem-normalizar", action="store_true",
                   help="não igualar o brilho entre as cenas (por padrão aproxima de leve da mediana do voo)")


def _tratamento(args, pasta: Path):
    """Tratamento de cor a partir de --look/--lut (None = sem cor)."""
    from dronetools import cor

    try:
        return cor.tratamento(args.look, args.intensidade, args.lut, args.lut_intensidade,
                              pasta.resolve() / midia.PASTA_SAIDA / "luts")
    except ValueError as e:
        raise midia.ErroMidia(str(e))


def cmd_vertical(args) -> int:
    from dronetools import vertical

    pasta = Path(args.pasta)
    ids = [x.strip() for x in args.cenas.split(",")] if args.cenas else None
    vertical.executar(pasta, args.modo, ids, args.render, _tratamento(args, pasta))
    return 0


def _versao(txt: str):
    versao = txt.strip().lower()
    if versao != "nova" and not (versao.isdigit() and int(versao) >= 1):
        raise midia.ErroMidia("--versao aceita um número (1, 2, 3…) ou 'nova'")
    return versao if versao == "nova" else int(versao)


def _montar(args, formato: str) -> int:
    from dronetools import montagem

    pasta = Path(args.pasta)
    fade = 0.0 if args.sem_fade else 0.6
    extras = dict(modelo_titulo=args.modelo_titulo, com_marca=not args.sem_marca, com_vinheta=not args.sem_vinheta,
                  capa_linha=not args.sem_capa_linha, final_tracado=args.final_tracado)
    if args.do_storyboard or args.previa:
        montagem.executar_rascunho(pasta, formato, _tratamento(args, pasta), args.titulo, args.subtitulo, fade,
                                   previa=args.previa, recorte=args.recorte, **extras)
        return 0
    if not args.musica:
        raise midia.ErroMidia("escolha a música (--musica) ou use --do-storyboard")
    p_min, p_max = (args.plano, args.plano) if args.plano else (args.plano_min, args.plano_max)
    montagem.executar(pasta, formato, Path(args.musica), args.duracao, args.inicio_musica, _tratamento(args, pasta),
                      args.rampa if args.speed_ramp else 1.0, args.lento, p_min, p_max, getattr(args, "modo", "fixo"),
                      args.titulo, args.subtitulo, fade, _versao(args.versao), args.ordem, not args.sem_normalizar,
                      args.fps, args.conform, not args.sem_camera_lenta, args.recorte, repetir=args.repetir,
                      zoom_lento=not args.sem_zoom_lento, trios=args.trios, **extras)
    return 0


def cmd_plano(args) -> int:
    """Só planeja (rascunho do storyboard); nada é renderizado."""
    from dronetools import faixas, montagem, projeto

    pasta = Path(args.pasta).resolve()
    formato = {"youtube4k": "youtube"}.get(args.formato, args.formato)
    atual = projeto.carregar_rascunho(pasta, formato, args.recorte)
    if args.regerar:
        if not atual:
            raise midia.ErroMidia("não há storyboard para regerar: monte um antes")
        doc = montagem.regerar(montagem.contexto(pasta, atual), atual)
    else:
        if not args.musica:
            raise midia.ErroMidia("escolha a música (--musica)")
        fmt = montagem.FORMATOS[formato]
        p_min, p_max = (args.plano, args.plano) if args.plano else (args.plano_min or fmt.plano_min,
                                                                   args.plano_max or fmt.plano_max)
        duracao = args.duracao or (20.0 if fmt.recortado else 60.0)
        doc = montagem.montar_plano(pasta, formato, Path(args.musica), duracao, args.inicio_musica,
                                    args.rampa if args.speed_ramp else 1.0, args.lento, p_min, p_max, args.modo,
                                    _versao(args.versao), args.ordem, not args.sem_normalizar, atual, args.fps,
                                    args.conform, not args.sem_camera_lenta, args.recorte, args.repetir,
                                    not args.sem_zoom_lento, trios=args.trios)
    projeto.salvar_rascunho(pasta, formato, doc)
    print(montagem.resumo_plano(doc))
    for p in doc["planos"]:
        print(f"  {p['n']:02d} {faixas.nomes(p)} {midia.nome_curto(p['arquivo']):>6} @{p['inicio_fonte']:6.2f}s  "
              f"{p['batidas']:>2} batidas ({p['dur_saida']:.2f}s)  {p['velocidade']}"
              + ("  [travado]" if p.get("travado") else ""))
    print(f"storyboard: {projeto.arq_rascunho(pasta, formato, args.recorte)}")
    return 0


def cmd_reels(args) -> int:
    return _montar(args, args.destino)


def cmd_youtube(args) -> int:
    return _montar(args, "youtube" if args.resolucao == "4k" else "youtube1080")


def cmd_takes(args) -> int:
    from dronetools import takes

    pasta = Path(args.pasta)
    ids = [x.strip() for x in args.cenas.split(",")] if args.cenas else None
    takes.executar(pasta, args.formato, ids, _tratamento(args, pasta), "4k" if args.uhd else args.qualidade,
                   not args.sem_normalizar, args.recorte, Path(args.destino) if args.destino else None, args.nome)
    return 0


def cmd_tracado(args) -> int:
    from dronetools import tracado

    pasta = Path(args.pasta).resolve()
    if not args.voo:
        for v in tracado.voos(pasta):
            print(f"  {v.id}  {v.inicio:%d/%m às %Hh%M}  {len(v.takes)} takes")
        return 0
    arq = (tracado.salvar_filme if args.filme else tracado.salvar_poster)(pasta, args.voo, args.nome or "")
    print(f"FINAL: {arq}")
    return 0


def cmd_ilusao(args) -> int:
    from dronetools import ilusoes, soltas

    pasta = Path(args.pasta).resolve()
    if not args.cenas:
        for t in [args.tipo] if args.tipo else ilusoes.TIPOS:
            pares = soltas.sugerir(pasta, t)["combinacoes"]
            print(f"  {t:8s} {ilusoes.TIPOS[t].nome}: " + (", ".join("+".join(p) for p in pares) or "nenhuma cena serve"))
        return 0
    try:
        ajustes = json.loads(args.ajustes) if args.ajustes else {}
        inicios = [float(x) if x.strip() else None for x in args.inicios.split(",")] if args.inicios else []
    except ValueError as e:
        raise midia.ErroMidia(f"--ajustes é um JSON e --inicios, segundos separados por vírgula: {e}") from None
    pedido = {"tipo": args.tipo or "ceu", "cenas": [x.strip() for x in args.cenas.split(",") if x.strip()], "inicios": inicios,
              "dur": args.duracao, "formato": args.destino, "passagem": args.passagem, "ajustes": ajustes}
    soltas.exportar(pasta, pedido, _tratamento(args, pasta), args.previa, not args.sem_marca, not args.sem_normalizar)
    return 0


def cmd_pixel(args) -> int:
    from dronetools.pixel import obras

    pasta = Path(args.pasta).resolve()
    if not args.cena:
        for d in obras.listar(pasta):
            print(f"  {d['id']}  {d['nome']}  ({d['arquivo']} aos {d['t']} s, {len(d['marcas'])} marcas)")
        return 0
    obras.exportar(pasta, args.cena, not args.sem_marca, not args.sem_gif)
    return 0


def cmd_melhores(args) -> int:
    from dronetools import config, melhores, projeto

    if args.pasta and args.cenas:
        pasta = Path(args.pasta).resolve()
        cenas = {c["id"]: c for c in projeto.carregar_triagem(pasta)["cenas"]}
        for i in [x.strip() for x in args.cenas.split(",") if x.strip()]:
            if i not in cenas:
                raise midia.ErroMidia(f"cena {i} não existe na triagem")
            print(f"{i}: {melhores.guardar(pasta, cenas[i])}")
    base = config.pasta_melhores()
    lista = melhores.ler(base)
    print(f"{len(lista)} takes em {base}")
    for nome, t in sorted(lista.items()):
        print(f"  {nome}  {t.get('duracao', 0):5.1f}s  de {t.get('voo')} ({t.get('cena')})")
    return 0


def cmd_recortes(args) -> int:
    from dronetools import projeto, recortes

    pasta = Path(args.pasta).resolve()
    lista = recortes.listar(pasta)
    if not lista:
        print("nenhum recorte neste voo (crie na aba Triagem da interface)")
        return 0
    cenas = projeto.carregar_triagem(pasta)["cenas"]
    for r in lista:
        x = recortes.resumo(r, cenas)
        print(f"  {x['recorte']:<24} {x['nome']}: {x['cenas']} cenas, {x['duracao_s']:.0f} s de material"
              + (f" ({x['nunca']} ⛔ ficam de fora)" if x["nunca"] else "") + f"  [{', '.join(x['ids'])}]")
    return 0


def _arg_recorte(p: argparse.ArgumentParser) -> None:
    p.add_argument("--recorte", type=_nome_recorte,
                   help="só as cenas deste recorte (veja: drone.py recortes <pasta>), selecionadas ou não; ⛔ fica fora")


def _nome_recorte(txt: str) -> str:
    from dronetools import projeto

    if not projeto.SLUG_RECORTE.fullmatch(txt):
        raise argparse.ArgumentTypeError("use o nome curto do recorte (a-z, 0-9 e hífen; veja drone.py recortes)")
    return txt


def _args_montagem(p: argparse.ArgumentParser, duracao: float, plano_min: float, plano_max: float) -> None:
    p.add_argument("pasta", help="pasta do voo (já triada)")
    p.add_argument("--musica", help="mp3/m4a/wav (obrigatória, exceto com --do-storyboard)")
    p.add_argument("--do-storyboard", action="store_true",
                   help="renderiza o storyboard salvo deste formato (o plano editado na interface)")
    p.add_argument("--previa", action="store_true",
                   help="prévia rápida em 540p do storyboard salvo (em _saida/planos/<formato>_previa.mp4)")
    p.add_argument("--duracao", type=float, default=duracao, help=f"duração alvo em s (padrão {duracao:g})")
    p.add_argument("--inicio-musica", type=float, help="força o início do trecho da música (s); padrão: o trecho mais forte")
    p.add_argument("--plano-min", type=float, default=plano_min, help=f"plano mais curto (s, padrão {plano_min:g})")
    p.add_argument("--plano-max", type=float, default=plano_max,
                   help=f"plano mais longo (s, padrão {plano_max:g}); música forte = planos curtos, calma = longos")
    p.add_argument("--plano", type=float, help="duração fixa de todos os planos (s); ignora --plano-min/--plano-max")
    p.add_argument("--ordem", choices=("musica", "lugar", "voo"), default="musica",
                   help="musica = cenas casadas com a energia da música (padrão); lugar = igual, com os planos de "
                        "cada lugar juntos; voo = ordem cronológica")
    p.add_argument("--repetir", action="store_true",
                   help="faltando cenas, repete para chegar à duração pedida (padrão: o vídeo sai mais curto)")
    p.add_argument("--trios", type=int, default=0, metavar="N",
                   help="em quantas cenas de um vídeo vertical entram 3 takes juntos, um em cada terço da tela "
                        "(os horizontais antes; de um vertical aparece a tira do meio)")
    p.add_argument("--versao", default="1",
                   help="1 = montagem padrão; 2, 3… = alternativas com outras cenas; 'nova' = próxima livre")
    p.add_argument("--titulo", help="texto na tela no começo (ex.: \"Saquarema · RJ\")")
    p.add_argument("--subtitulo", help="linha menor abaixo do título")
    p.add_argument("--speed-ramp", action="store_true", help="rampa de velocidade 1x→pico→1x nos takes lentos")
    p.add_argument("--rampa", type=float, default=2.0, help="velocidade de pico da rampa")
    p.add_argument("--lento", type=float, default=None,
                   help="take é 'lento' abaixo desse movimento (%% do quadro/s; padrão: os mais calmos do voo)")
    p.add_argument("--sem-fade", action="store_true", help="sem escurecer no final")
    p.add_argument("--modelo-titulo", choices=("aviao", "minimo", "cinema", "legenda"), default="minimo",
                   help="minimo = negrito com sombra; cinema = maiúsculas espaçadas no meio; legenda = faixa embaixo")
    p.add_argument("--sem-marca", action="store_true", help="sem a marca d'água das Configurações")
    p.add_argument("--sem-vinheta", action="store_true", help="sem a vinheta de abertura/encerramento das Configurações")
    p.add_argument("--sem-capa-linha", action="store_true",
                   help="a capa sai só com o título, sem a linha azul da marca (Reels e feed)")
    p.add_argument("--final-tracado", nargs="?", const="auto", metavar="VOO",
                   help="termina com o traçado do voo pelo GPS no lugar da vinheta de encerramento; sem dizer qual, o voo "
                        "de onde veio a maior parte do vídeo (os voos: drone.py tracado <pasta>)")
    _args_velocidade(p)
    _args_cor(p)
    _arg_normalizar(p)
    _arg_recorte(p)


def _args_velocidade(p: argparse.ArgumentParser) -> None:
    p.add_argument("--fps", choices=("30", "25", "24"), default="30",
                   help="quadros por segundo da saída (30 = 29,97; 24 = 23,976)")
    p.add_argument("--conform", action="store_true",
                   help="cada quadro gravado vira um quadro na tela: 30 → 24 fps = câmera lenta de 0,8x")
    p.add_argument("--sem-camera-lenta", action="store_true",
                   help="takes de 50 fps ou mais em velocidade normal (por padrão entram em câmera lenta)")
    p.add_argument("--sem-zoom-lento", action="store_true",
                   help="sem a aproximação leve nos planos quase parados")


def cmd_config(args) -> int:
    import json

    from dronetools import config
    if args.chave:
        if args.valor is None:
            raise midia.ErroMidia("use: drone.py config <chave> <valor> (ex.: marca.arquivo \"C:\\...\\logo.png\")")
        partes = args.chave.split(".")
        mud: dict = {}
        alvo = mud
        for k in partes[:-1]:
            alvo = alvo.setdefault(k, {})
        try:
            alvo[partes[-1]] = json.loads(args.valor)
        except ValueError:
            alvo[partes[-1]] = args.valor
        config.salvar(mud)
    print(f"# {config.arquivo()}")
    print(json.dumps(config.carregar(), ensure_ascii=False, indent=2))
    return 0


def cmd_local(args) -> int:
    from dronetools import local
    r = local.do_voo(Path(args.pasta).resolve())
    if not r:
        print("sem GPS neste voo (material sem telemetria da DJI) ou base de municípios ausente")
        return 1
    print(f"{r['titulo']}  ({r['lat']:.5f}, {r['lon']:.5f}; {r['distancia_km']:.1f} km de {r['cidade']})")
    return 0


def cmd_looks(_args) -> int:
    from dronetools import cor, looks

    print("looks:")
    for nome, lk in cor.LOOKS.items():
        print(f"  {nome:<16} {lk.descricao}")
    for i in looks.listar():
        print(f"  {i['nome']:<16} {i['erro'] or i['descricao']}{'' if i['grupo'] == 'suave' else ' [' + i['grupo'] + ']'}")
    print(f"\nLUTs em {cor.pasta_luts()} (use --lut \"nome\"; a pasta muda nas Configurações):")
    for p in sorted(cor.pasta_luts().glob("*.cube")):
        aviso = "  <- conversão D-Log, não use em perfil Normal" if cor.lut_parece_log(p) else ""
        print(f"  {p.stem}{aviso}")
    return 0


def main(argv: list[str] | None = None) -> int:
    # saída redirecionada no Windows usa cp1252 e quebraria com acentos/setas
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="drone.py", description="Edição automática de vídeos de drone.")
    sub = ap.add_subparsers(dest="comando", required=True)

    sub.add_parser("checar", help="verifica ffmpeg, NVENC/QuickSync e dependências").set_defaults(func=cmd_checar)

    pd = triagem_defaults()
    t = sub.add_parser("triagem", help="etapa 1: divide em cenas, descarta trechos ruins, gera contact sheet + JSON")
    t.add_argument("pasta", help="pasta de um voo com os .MP4 originais")
    t.add_argument("--corte-inicio", type=float, default=pd.corte_inicio,
                   help="s sempre descartados no início de cada arquivo (o corte automático pode tirar mais)")
    t.add_argument("--corte-fim", type=float, default=pd.corte_fim, help="s sempre descartados no fim de cada arquivo")
    t.add_argument("--sem-corte-auto", action="store_true",
                   help="não detectar arranque/parada; corta só --corte-inicio/--corte-fim")
    t.add_argument("--acel-max", type=float, default=pd.acel_max, help="solavanco: aceleração máx. (%% do quadro/s²)")
    t.add_argument("--dur-min", type=float, default=pd.dur_min, help="duração mínima de uma cena (s)")
    t.add_argument("--limiar-cena", type=float, default=pd.limiar_cena, help="sensibilidade do PySceneDetect")
    t.add_argument("--brilho-min", type=float, default=pd.brilho_min, help="luma média mínima (0-255)")
    t.add_argument("--tremor-max", type=float, default=pd.tremor_max, help="tremor máx. (%% do quadro, RMS)")
    t.add_argument("--velocidade-max", type=float, default=pd.velocidade_max, help="movimento máx. (%% do quadro/s)")
    t.add_argument("--sem-limites-adaptativos", action="store_true",
                   help="tremor/solavanco só pelos limites fixos (por padrão, contra o normal do próprio voo)")
    t.add_argument("--manobra-min", type=float, default=pd.manobra_min,
                   help="s: manobra que dura ao menos isso vira cena própria (0 = não dividir as tomadas)")
    t.add_argument("--ignorar-manuais", action="store_true",
                   help="refaz tudo do zero, sem manter as cenas escolhidas/ajustadas à mão")
    t.add_argument("--jobs", type=int, default=0, help="arquivos analisados em paralelo (0 = automático, 2 a 4)")
    t.add_argument("--decodificador", choices=("auto", *midia.DECODIFICADORES), default="auto")
    t.set_defaults(func=cmd_triagem)

    c = sub.add_parser("cor", help="etapa 2: compara looks/LUT em quadros reais do voo (usa o triagem.json)")
    c.add_argument("pasta", help="pasta do voo (já triada)")
    c.add_argument("--look", help="look(s) separados por vírgula; padrão: natural, quente e dramatico")
    c.add_argument("--intensidade", type=float, default=1.0, help="força do look (0-1.5)")
    c.add_argument("--lut", help="arquivo .cube ou nome de uma LUT da pasta de LUTs")
    c.add_argument("--lut-intensidade", type=float, default=0.7, help="mistura da LUT com o original (0-1)")
    c.add_argument("--normalizar", action="store_true", help="aproxima levemente o brilho das cenas entre si")
    c.add_argument("--cenas", type=int, default=6, help="quantas cenas na comparação")
    c.add_argument("--antes-depois", action="store_true", help="gera clipe 1080p metade original / metade tratada")
    c.set_defaults(func=cmd_cor)

    lab = sub.add_parser("laboratorio", help="reavalia um voo já triado pelo cache (segundos, nada é gravado): "
                                             "testa limites novos e confronta com as suas escolhas")
    lab.add_argument("pasta", help="pasta do voo (já triada)")
    for nome in ("corte-inicio", "corte-fim", "acel-max", "dur-min", "brilho-min", "tremor-max", "velocidade-max",
                 "manobra-min"):
        lab.add_argument(f"--{nome}", type=float, help="mesmo significado da triagem; padrão: o do triagem.json")
    lab.add_argument("--sem-corte-auto", action="store_true")
    lab.add_argument("--sem-limites-adaptativos", action="store_true")
    lab.add_argument("--pesos", help="JSON com pesos da nota a testar (sobrepõe dronetools/pesos_nota.json)")
    lab.add_argument("--ignorar-manuais", action="store_true", help="reavalia sem reaplicar as escolhas manuais")
    lab.set_defaults(func=cmd_laboratorio)

    sub.add_parser("looks", help="lista looks e LUTs disponíveis").set_defaults(func=cmd_looks)
    cf = sub.add_parser("config", help="mostra ou muda as Configurações (pastas, LUT D-Log M, marca d'água, vinheta)")
    cf.add_argument("chave", nargs="?", help="ex.: marca.arquivo, marca.posicao, vinheta.encerramento, pasta_luts")
    cf.add_argument("valor", nargs="?", help="novo valor (texto ou JSON)")
    cf.set_defaults(func=cmd_config)
    lc = sub.add_parser("local", help="cidade · UF do voo pelo GPS da telemetria (sem internet)")
    lc.add_argument("pasta", help="pasta do voo (já triada)")
    lc.set_defaults(func=cmd_local)

    v = sub.add_parser("vertical", help="etapa 3: recorte 9:16 1080x1920 (saliência), verticais passam direto")
    v.add_argument("pasta", help="pasta do voo (já triada)")
    v.add_argument("--modo", choices=("fixo", "seguir", "centro"), default="fixo",
                   help="fixo = posição única por saliência; seguir = acompanha o ponto de interesse; centro")
    v.add_argument("--cenas", help="ids separados por vírgula (padrão: todas as selecionadas)")
    v.add_argument("--render", action="store_true", help="gera os takes 1080x1920 em _saida/vertical/takes")
    _args_cor(v)
    v.set_defaults(func=cmd_vertical)

    r = sub.add_parser("reels", help="vídeo final 9:16 1080x1920 H.264 com cortes na batida (até 3 min); "
                                     "--destino feed45/quadrado = feed do Instagram 4:5 ou 1:1")
    _args_montagem(r, 20.0, 1.5, 3.5)
    r.add_argument("--destino", choices=("reels", "feed45", "quadrado"), default="reels",
                   help="reels = 9:16 (Reels/Shorts/TikTok); feed45 = 1080x1350; quadrado = 1080x1080")
    r.add_argument("--modo", choices=("fixo", "seguir", "centro"), default="fixo",
                   help="enquadramento 9:16 das cenas sem plano na etapa 3")
    r.set_defaults(func=cmd_reels)

    y = sub.add_parser("youtube", help="vídeo final 16:9 H.265 10 bits (4K ou 1080p) com cortes na batida")
    _args_montagem(y, 60.0, 3.0, 6.0)
    y.add_argument("--resolucao", choices=("4k", "1080"), default="4k")
    y.set_defaults(func=cmd_youtube)

    pl = sub.add_parser("plano", help="só planeja a montagem (storyboard em _edicao/planos/<formato>.json)")
    pl.add_argument("pasta", help="pasta do voo (já triada)")
    pl.add_argument("--formato", choices=("reels", "feed45", "quadrado", "youtube", "youtube1080"), default="reels")
    pl.add_argument("--musica", help="mp3/m4a/wav")
    pl.add_argument("--duracao", type=float, help="duração alvo em s (padrão 20 no reels, 60 no youtube)")
    pl.add_argument("--inicio-musica", type=float)
    pl.add_argument("--plano-min", type=float)
    pl.add_argument("--plano-max", type=float)
    pl.add_argument("--plano", type=float)
    pl.add_argument("--ordem", choices=("musica", "lugar", "voo"), default="musica")
    pl.add_argument("--repetir", action="store_true")
    pl.add_argument("--trios", type=int, default=0, metavar="N", help="cenas com 3 takes juntos (9:16 e 4:5)")
    pl.add_argument("--versao", default="1")
    pl.add_argument("--speed-ramp", action="store_true")
    pl.add_argument("--rampa", type=float, default=2.0)
    pl.add_argument("--lento", type=float, default=None)
    pl.add_argument("--modo", choices=("fixo", "seguir", "centro"), default="fixo")
    _args_velocidade(pl)
    pl.add_argument("--regerar", action="store_true",
                    help="outra versão do storyboard salvo: mantém os planos travados, sorteia o resto")
    _arg_normalizar(pl)
    _arg_recorte(pl)
    pl.set_defaults(func=cmd_plano)

    k = sub.add_parser("takes", help="takes soltos tratados (cor + enquadramento), um arquivo por cena")
    k.add_argument("pasta", help="pasta do voo (já triada)")
    k.add_argument("--formato", choices=("original", "vertical", "horizontal"), default="original",
                   help="original: cada take na sua orientação; vertical: tudo 9:16; horizontal: tudo 16:9 (os verticais "
                        "com a câmera reta para baixo entram girados, exceto na qualidade original)")
    k.add_argument("--cenas", help="ids separados por vírgula (padrão: todas as selecionadas)")
    k.add_argument("--qualidade", choices=("original", "4k", "1080"), default="1080",
                   help="original: copia o trecho do arquivo do drone, sem recodificar e sem look; 4k: com cor, em H.265 "
                        "10 bits; 1080: com cor, em H.264 (padrão)")
    k.add_argument("--uhd", action="store_true", help="o mesmo que --qualidade 4k")
    k.add_argument("--destino", help="pasta onde criar a dos takes (padrão: _saida\\takes do voo)")
    k.add_argument("--nome", help="nome dos arquivos (padrão: o do voo)")
    _args_cor(k)
    _arg_normalizar(k)
    _arg_recorte(k)
    k.set_defaults(func=cmd_takes)

    tr = sub.add_parser("tracado", help="desenho do voo pelo GPS dos takes: pôster 4:5 ou filme 9:16 de 7 s")
    tr.add_argument("pasta", help="pasta do voo (já triada)")
    tr.add_argument("--voo", help="AAAAMMDD_HHMM do voo (sem ele, lista os voos da pasta)")
    tr.add_argument("--nome", help="nome do lugar que aparece no desenho")
    tr.add_argument("--filme", action="store_true", help="o filme em vez do pôster")
    tr.set_defaults(func=cmd_tracado)

    il = sub.add_parser("ilusao", help="post solto com uma ilusão: mesmo céu, virada de mundo, espelho ou planetinha")
    il.add_argument("pasta", help="pasta do voo (já triada)")
    il.add_argument("--tipo", choices=("ceu", "virada", "espelho", "planeta"))
    il.add_argument("--cenas", help="as cenas, separadas por vírgula (sem isso, lista as combinações sugeridas)")
    il.add_argument("--inicios", help="onde cada take começa, em segundos dentro da cena, separados por vírgula")
    il.add_argument("--duracao", type=float, default=6.0, metavar="S", help="duração do vídeo (padrão: 6)")
    il.add_argument("--passagem", type=float, default=0.5, help="virada: em que parte do vídeo ela acontece (0,25 a 0,75)")
    il.add_argument("--destino", choices=("reels", "feed45", "quadrado", "youtube1080"), default="reels", help="formato do vídeo")
    il.add_argument("--ajustes", help='os da ilusão, em JSON (ex.: {"ceu": 0.4, "deitado": true}); ver ilusoes.py')
    il.add_argument("--previa", action="store_true", help="só a versão rápida, em 540p")
    il.add_argument("--sem-marca", action="store_true", help="sem a marca d'água das Configurações")
    _args_cor(il)
    _arg_normalizar(il)
    il.set_defaults(func=cmd_ilusao)

    px = sub.add_parser("pixel", help="pixel art animada: exporta uma cena marcada na aba Pixel art (MP4 e GIF em loop)")
    px.add_argument("pasta", help="pasta do voo")
    px.add_argument("--cena", help="id da cena (sem ele, lista as do voo)")
    px.add_argument("--sem-marca", action="store_true", help="sem a marca d'água das Configurações")
    px.add_argument("--sem-gif", action="store_true", help="só o MP4")
    px.set_defaults(func=cmd_pixel)

    mt = sub.add_parser("melhores", help="biblioteca dos melhores takes de todos os voos (guardar e listar)")
    mt.add_argument("pasta", nargs="?", help="pasta do voo (já triada)")
    mt.add_argument("--cenas", help="ids das cenas a guardar, separados por vírgula")
    mt.set_defaults(func=cmd_melhores)

    rc = sub.add_parser("recortes", help="lista os recortes do voo (cenas escolhidas para um vídeo específico)")
    rc.add_argument("pasta", help="pasta do voo (já triada)")
    rc.set_defaults(func=cmd_recortes)

    args = ap.parse_args(argv)
    try:
        return args.func(args)
    except midia.ErroMidia as e:
        print(f"erro: {e}", file=sys.stderr)
        return 1


def triagem_defaults():
    from dronetools.triagem import Parametros
    return Parametros()


if __name__ == "__main__":
    sys.exit(main())
