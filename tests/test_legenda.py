"""Legendas animadas: o avião da abertura e o loop dos planos. O texto e o tempo de cada uma, a área livre em cada
formato, a prévia igual ao render e o que acontece com elas quando o storyboard muda."""
import io
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

import app as interface
from dronetools import cor, legenda, midia, montagem, previa, projeto, revisao, titulo
from tests.test_storyboard import _cenas_voo, _ctx, _doc, _musica

TEM_FFMPEG = shutil.which("ffmpeg") is not None
FORMATOS = {"9:16": (1080, 1920), "4:5": (1080, 1350), "1:1": (1080, 1080), "16:9": (1920, 1080)}
FPS = (30000, 1001)
LUGAR = {"tipo": "lugar", "texto": "São Pedro da Aldeia", "sub": "Rio de Janeiro", "hora": False, "altura": False}


def _trecho(tipo="lugar", texto="São Pedro da Aldeia", dur=3.2, **kw):
    if tipo == "aviao":
        return legenda.abertura(texto, "Rio de Janeiro")
    return legenda.Trecho({"tipo": tipo, "texto": texto, "sub": "Rio de Janeiro" if tipo == "lugar" else ""}, 0.0, dur, 1, **kw)


def _planos(*durs, **legendas):
    """Planos seguidos com essas durações; legendas: p2="texto" põe a legenda no plano 2."""
    out, t = [], 0.0
    for n, d in enumerate(durs, 1):
        p = {"n": n, "cena": f"c{n:03d}", "arquivo": f"DJI_20260829172{n:02d}4_00{n:02d}_D.MP4", "inicio_saida": round(t, 3),
             "dur_saida": d, "inicio_fonte": 10.0, "dur_fonte": d}
        if f"p{n}" in legendas:
            p["legenda"] = {"tipo": "lugar", "texto": legendas[f"p{n}"], "cena": p["cena"]}
        out.append(p)
        t += d
    return out


class Texto(unittest.TestCase):
    def test_normalizar(self):
        self.assertIsNone(legenda.normalizar(None))
        self.assertIsNone(legenda.normalizar({"tipo": "lugar", "texto": "   ", "sub": "algo"}))
        self.assertEqual(legenda.normalizar({"tipo": "x", "texto": "  Praia \n do  Forte ", "hora": 1}),
                         {"tipo": "lugar", "texto": "Praia do Forte", "sub": "", "hora": True, "altura": False})
        self.assertEqual(legenda.normalizar({"tipo": "frase", "texto": "calma", "sub": "x", "hora": True}),
                         {"tipo": "frase", "texto": "calma"})
        self.assertLessEqual(len(legenda.normalizar({"texto": "a" * 500})["texto"]), legenda.MAX_TEXTO)

    def test_hora_pelo_nome_do_arquivo(self):
        ini = legenda._hora_do_arquivo("DJI_20260829172324_0096_D.MP4")
        self.assertEqual((legenda._hora(ini, 0), legenda._hora(ini, 40)), ("17h23", "17h24"))
        self.assertEqual(legenda._hora(legenda._hora_do_arquivo("DJI_20260829235950_0001_D.MP4"), 15), "0h00")
        for nome in ("take1.mp4", "DJI_0096.MP4", "DJI_20260829992324_0096_D.MP4"):
            self.assertIsNone(legenda._hora_do_arquivo(nome))

    def test_altura_acompanha_o_voo_sem_mudar_o_tamanho_da_letra(self):
        tr = _trecho(hora="17h23", altura=[(0, 104.0), (3.2, 88.0)])
        self.assertEqual(tr.em(0)["sub"], "Rio de Janeiro · 17h23 · 104 m")
        self.assertEqual(tr.em(3.2)["sub"], "Rio de Janeiro · 17h23 · 88 m")
        self.assertEqual(tr.em(0)["sub_largo"], tr.em(3.2)["sub_largo"])


class LinhaDoTempo(unittest.TestCase):
    def linha(self, planos, ate=0.0):
        dur = planos[-1]["inicio_saida"] + planos[-1]["dur_saida"]
        return legenda.linha_do_tempo(Path("C:/voo"), planos, dur, ate)

    def test_entra_depois_do_corte_e_sai_antes_do_proximo(self):
        (tr,), sem = self.linha(_planos(3, 3.5, 3, p2="Lagoa"))
        self.assertEqual((sem, tr.n), ([], 2))
        self.assertGreater(tr.inicio, 3.0)
        self.assertLessEqual(tr.fim, 6.5)

    def test_plano_longo_nao_segura_a_legenda(self):
        (tr,), _ = self.linha(_planos(3, 9, 3, p2="Lagoa"))
        self.assertEqual(tr.dur, legenda.DUR_MAX)

    def test_plano_curto_passa_para_o_seguinte_ate_a_proxima_legenda(self):
        (tr,), _ = self.linha(_planos(3, 1.5, 3, p2="Lagoa"))
        self.assertEqual(tr.dur, legenda.DUR_BOA)
        (a, b), sem = self.linha(_planos(3, 2, 3, p2="Lagoa", p3="Praia"))
        self.assertLessEqual(a.fim, 5.0)
        self.assertEqual((b.n, sem), (3, []))

    def test_espera_o_titulo_ou_avisa(self):
        (tr,), sem = self.linha(_planos(3, 4, 3, p2="Lagoa"), 3.8)
        self.assertGreater(tr.inicio, 3.8)
        trechos, sem = self.linha(_planos(3.5, 4, 3, p1="Lagoa"), 3.8)   # o plano acaba antes do título
        self.assertEqual((trechos, sem), ([], [1]))

    def test_nao_passa_do_fim_do_video(self):
        (tr,), _ = self.linha(_planos(3, 2.4, p2="Lagoa"))
        self.assertLess(tr.fim, 5.4)
        self.assertEqual(self.linha(_planos(3, 1.5, p2="Lagoa")), ([], [2]))

    def test_aviao_e_o_titulo(self):
        trechos, _ = legenda.do_video(Path("C:/voo"), _planos(3, 4), 7.0, "Saquarema", None, "aviao")
        self.assertEqual([t.conteudo["tipo"] for t in trechos], ["aviao"])
        self.assertEqual(legenda.do_video(Path("C:/voo"), _planos(3, 4), 7.0, "Saquarema", None, "minimo")[0], [])
        jn = titulo.janela("aviao")
        self.assertAlmostEqual(trechos[0].inicio, jn.inicio)
        self.assertAlmostEqual(trechos[0].fim, jn.fim)
        self.assertEqual(titulo.layout("aviao", 1080, 1920, "Saquarema"), [])   # nada de drawtext

    def test_hora_e_altura_so_quando_marcadas(self):
        planos = _planos(3, 4, p2="Lagoa")
        planos[1]["legenda"] = {**legenda.normalizar({"tipo": "lugar", "texto": "Lagoa"}), "cena": "c002"}
        self.assertEqual((planos[1]["legenda"]["hora"], planos[1]["legenda"]["altura"]), (False, False))
        with mock.patch.object(legenda, "_alturas", return_value=(np.array([0.0, 100.0]), np.array([0.0, 100.0]))):
            (tr,), _ = self.linha(planos)
        self.assertFalse(tr.hora or tr.altura or tr.em(1)["sub"])
        html = (Path(interface.__file__).parent / "web" / "index.html").read_text(encoding="utf-8")
        for caixa in ("lg-hora", "lg-altura"):
            self.assertRegex(html, f'<input type="checkbox" id="{caixa}">')   # nasce desmarcada

    def test_hora_e_altura_do_instante_do_take(self):
        planos = _planos(3, 4, p2="Lagoa")
        planos[1]["legenda"].update(hora=True, altura=True)
        with mock.patch.object(legenda, "_alturas", return_value=(np.array([0.0, 100.0]), np.array([0.0, 100.0]))):
            (tr,), _ = self.linha(planos)
        self.assertEqual(tr.hora, "17h20")
        self.assertAlmostEqual(tr.altura[0][1], 10 + legenda.ATRASO, places=1)
        self.assertGreater(tr.altura[-1][1], tr.altura[0][1] + 3)
        with mock.patch.object(legenda, "_alturas", return_value=None):      # sem telemetria: só a hora
            (tr,), _ = self.linha(planos)
        self.assertEqual(tr.em(1)["sub"], "17h20")


class Desenho(unittest.TestCase):
    def test_dentro_da_area_livre_em_todos_os_formatos(self):
        textos = {"lugar": ("Lagoa", "São Pedro da Aldeia", "Arraial do Cabo e Armação dos Búzios"),
                  "frase": ("calma", "o céu pegou fogo", "um fim de tarde que ninguém queria que acabasse"),
                  "aviao": ("Paraty", "São Pedro da Aldeia", "Arraial do Cabo e Armação dos Búzios")}
        for fmt, (w, h) in FORMATOS.items():
            x0, y0, x1, y1, u = legenda.area(w, h)
            for tipo, lista in textos.items():
                for txt in lista:
                    with self.subTest(formato=fmt, tipo=tipo, texto=txt):
                        tr = _trecho(tipo, txt, hora="17h23", altura=[(0, 120), (4, 90)])
                        y, c, a = legenda.camada(tr.em(2.0), legenda._entrou(tr.conteudo), tr.dur, w, h)
                        claro = (a > 0.98) & (c.min(-1) > 200)            # as letras, sem a sombra e o traço
                        ys, xs = np.nonzero(claro)
                        self.assertGreater(len(xs), 200)
                        self.assertGreaterEqual(y + ys.min(), y0 - 1)
                        self.assertLessEqual(y + ys.max(), y1 + 1)
                        esq, dir_ = (w * 0.05, w * 0.95) if tipo == "aviao" else (x0, x1)
                        self.assertGreaterEqual(xs.min(), esq - 2)
                        self.assertLessEqual(xs.max(), dir_ + 2)

    def test_parada_entre_a_entrada_e_a_saida(self):
        for tipo in ("lugar", "frase", "aviao"):
            for txt in ("Lagoa", "um fim de tarde que ninguém queria que acabasse"):
                with self.subTest(tipo=tipo, texto=txt):
                    tr = _trecho(tipo, txt)
                    a, b = legenda._entrou(tr.conteudo), tr.dur - legenda.SAIDA
                    self.assertLess(a, b)
                    q = [legenda.camada(tr.em(0), t, tr.dur, 540, 960)[1:] for t in (a, (a + b) / 2, b)]
                    for c, alfa in q[1:]:
                        self.assertLess(np.abs(alfa - q[0][1]).max(), 0.02)
                        self.assertLess(np.abs(c - q[0][0]).max(), 4)

    def test_comeca_e_termina_sem_nada_na_tela(self):
        for tipo in ("lugar", "frase", "aviao"):
            tr = _trecho(tipo)
            for t in (0.0, tr.dur):
                self.assertLess(legenda.camada(tr.em(0), t, tr.dur, 540, 960)[2].max(), 0.35, (tipo, t))

    def test_folha_da_previa_tem_os_quadros_do_render(self):
        tr = _trecho(altura=[(0, 93.0), (3.2, 90.0)])
        f = legenda.Folha(tr, FPS[0] / FPS[1], 270, 480)
        self.assertEqual(len(f.indices), int(np.ceil(3.2 * FPS[0] / FPS[1])))
        self.assertLess(len(f.pedidos), len(f.indices) * 0.75)        # a parte parada não se repete
        im = np.asarray(Image.open(io.BytesIO(f.png())))
        for k in (12, 45, len(f.indices) - 3):
            i, t = f.indices[k], k * FPS[1] / FPS[0]
            y, x = i // f.COLUNAS * f.altura, i % f.COLUNAS * f.w
            _, c, a = legenda.camada(tr.em(t), t, tr.dur, 270, 480)
            self.assertLess(np.abs(im[y:y + f.altura, x:x + f.w, 3] / 255 - a).max(), 0.03)

    def test_capa_com_o_aviao(self):
        img = Image.new("RGB", (540, 960), (30, 60, 90))
        out = np.asarray(titulo.desenhar(img, "aviao", "Saquarema", "RJ"))
        self.assertGreater((out.min(-1) > 240).sum(), 500)

    def test_titulo_comprido_e_avisado(self):
        self.assertFalse(legenda.titulo_pequeno("São Pedro da Aldeia", 1080, 1920))
        self.assertTrue(legenda.titulo_pequeno("Arraial do Cabo, Cabo Frio e Armação dos Búzios num dia só", 1080, 1920))


class NoStoryboard(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ctx = _ctx(tmp.name, _cenas_voo())
        self.doc = _doc(self.ctx, ["c001", "c002", "c003"])

    def textos(self, doc=None):
        return [(p.get("legenda") or {}).get("texto") for p in (doc or self.doc)["planos"]]

    def test_escrever_e_tirar(self):
        montagem.legendar(self.doc, 2, LUGAR)
        self.assertEqual(self.doc["planos"][1]["legenda"], {**LUGAR, "cena": "c002"})
        montagem.legendar(self.doc, 2, {"texto": ""})
        self.assertNotIn("legenda", self.doc["planos"][1])

    def test_anda_com_o_plano_e_nao_se_repete_ao_dividir(self):
        montagem.legendar(self.doc, 2, LUGAR)
        montagem.mover(self.ctx, self.doc, 2, 1)
        self.assertEqual(self.textos(), ["São Pedro da Aldeia", None, None])
        montagem.dividir(self.ctx, self.doc, 1)
        self.assertEqual(self.textos(), ["São Pedro da Aldeia", None, None, None])

    def test_montar_de_novo_leva_a_legenda_com_a_cena(self):
        montagem.legendar(self.doc, 2, LUGAR)
        novos = [montagem.plano_de({**p, "legenda": None}) for p in reversed(self.doc["planos"] + self.doc["planos"][1:2])]
        montagem._herdar_legendas(self.doc, novos)
        self.assertEqual([p.cena for p in novos if p.legenda], ["c002"])
        self.assertIsNotNone(novos[0].legenda)                       # só o primeiro plano da cena
        montagem._herdar_legendas(None, novos)
        self.assertFalse(any(p.legenda for p in novos))

    def test_outra_versao_nao_deixa_legenda_em_cena_errada(self):
        for n in (1, 2, 3):
            montagem.legendar(self.doc, n, {**LUGAR, "texto": f"lugar da c00{n}"})
        self.doc["planos"][0]["travado"] = True
        novo = montagem.regerar(self.ctx, self.doc)
        self.assertEqual(novo["planos"][0]["legenda"]["texto"], "lugar da c001")
        for p in novo["planos"]:
            if p.get("legenda"):
                self.assertEqual(p["legenda"]["texto"], f"lugar da {p['cena']}")

    def test_conferencia(self):
        def itens():
            with mock.patch.object(projeto, "carregar_triagem", return_value=self.ctx.triagem):
                return [c for c in revisao.antes(Path(self.ctx.pasta), self.doc, "Saquarema", None, "aviao") if c["tipo"] == "legenda"]
        for p, b in zip(self.doc["planos"], (4, 8, 8)):
            p["batidas"] = b
        montagem.recalcular(self.ctx, self.doc)
        self.assertEqual(itens(), [])
        montagem.legendar(self.doc, 2, LUGAR)
        self.assertEqual([c["ok"] for c in itens()], [True])
        montagem.legendar(self.doc, 1, LUGAR)                         # o avião ainda está na tela
        self.assertEqual([(c["n"], c["ok"]) for c in itens()], [(1, False), (None, True)])
        montagem.legendar(self.doc, 1, None)
        montagem.trocar(self.ctx, self.doc, 2, "c005")
        ruim = next(c for c in itens() if c["ok"] is False)
        self.assertEqual(ruim["n"], 2)
        self.assertIn("São Pedro da Aldeia", ruim["texto"])

    def test_capa_foge_da_legenda(self):
        planos = [montagem.plano_de(p) for p in self.doc["planos"]]
        a, b = planos[1].inicio_saida, planos[1].inicio_saida + planos[1].dur_saida
        cobre = [legenda.Trecho(LUGAR, a, b - a, 2)]
        self.assertIsNone(montagem._livre_de_legenda(planos[1], cobre))
        meio = [legenda.Trecho(LUGAR, a + 0.1, 1.2, 2)]
        self.assertAlmostEqual(montagem._livre_de_legenda(planos[1], meio), a + 1.35)
        planos[1].nota = 9.0
        self.assertEqual(montagem.plano_da_capa(planos, None), 1)
        self.assertEqual(montagem.plano_da_capa(planos, None, 0.0, cobre), 0)


class Rotas(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pasta = Path(tmp.name).resolve()
        cenas = _cenas_voo()
        projeto.gravar_json(projeto.arq_triagem(self.pasta), {"cenas": cenas, "resumo": {}, "arquivos": []})
        doc = _doc(_ctx(self.pasta, cenas), ["c001", "c002", "c003"])
        projeto.salvar_rascunho(self.pasta, "reels", doc)
        self.c = interface.app.test_client()

    def post(self, url="/api/plano/editar", **corpo):
        return self.c.post(url, json={"pasta": str(self.pasta), "formato": "reels", **corpo})

    def test_escrever_desfazer_e_pedido_incompleto(self):
        r = self.post(acao="legenda", n=2, legenda=LUGAR)
        self.assertEqual(r.status_code, 200, r.get_json())
        d = r.get_json()
        self.assertEqual(d["plano"]["planos"][1]["legenda"]["texto"], "São Pedro da Aldeia")
        self.assertEqual(d["historico"]["ultima"], "mudar a legenda do plano 2")
        self.assertEqual(d["visual"][1]["voo"], {"hora": None, "altura": None})
        self.assertFalse(any(v["mudou_lugar"] for v in d["visual"]))   # sem GPS
        d = self.post("/api/plano/desfazer").get_json()
        self.assertNotIn("legenda", d["plano"]["planos"][1])
        self.assertEqual(self.post(acao="legenda", n=2).status_code, 400)
        self.assertEqual(self.post(acao="legenda", n=9, legenda=LUGAR).status_code, 422)

    def test_mostra_onde_o_video_muda_de_lugar(self):
        def marcar(cenas, _):
            for c in cenas:
                c["_lugar"] = 0 if c["id"] == "c001" else 1
        with mock.patch("dronetools.vista.marcar_lugares", marcar):
            d = self.c.get("/api/plano", query_string={"pasta": str(self.pasta), "formato": "reels"}).get_json()
        self.assertEqual([v["mudou_lugar"] for v in d["visual"]], [False, True, False])

    def test_folha_pela_chave(self):
        k, f = previa.FOLHAS.folha(_trecho(dur=2.0), 29.97, 135, 240)
        r = self.c.get("/api/previa/legenda", query_string={"chave": k})
        self.assertEqual((r.status_code, r.mimetype), (200, "image/png"))
        self.assertEqual(Image.open(io.BytesIO(r.data)).width, 135 * f.COLUNAS)
        self.assertEqual(self.c.get("/api/previa/legenda", query_string={"chave": "nao"}).status_code, 404)
        tarde = replace(_trecho(dur=2.0), inicio=9.0)
        self.assertEqual(previa.FOLHAS.folha(tarde, 29.97, 135, 240)[0], k)   # mudar de lugar no vídeo não refaz

    def test_argumento_do_modelo(self):
        a = interface._montar_args("reels", {"do_storyboard": True, "modelo_titulo": "aviao"})
        self.assertEqual(a[a.index("--modelo-titulo") + 1], "aviao")


@unittest.skipUnless(TEM_FFMPEG, "sem ffmpeg")
class NoVideo(unittest.TestCase):
    W, H = 180, 320

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.voo = Path(tmp.name).resolve() / "Voo é"
        self.voo.mkdir()
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0x404040:s=180x320:d=6:r=30,format=yuv420p,"
                        "setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709", "-crf", "8", str(self.voo / "take1.mp4")], check=True)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=f=440:d=12", str(self.voo / "m.mp3")], check=True)
        pequeno = replace(montagem.FORMATOS["reels"], largura=self.W, altura=self.H)
        for p in (mock.patch.object(midia, "PASTA_FINAIS", self.voo.parent / "prontos"),
                  mock.patch.dict(montagem.FORMATOS, {"reels": pequeno})):
            p.start()
            self.addCleanup(p.stop)
        planos, q = [], 0
        for n, nq in enumerate((60, 45, 75), 1):
            planos.append(dict(n=n, cena="c001", arquivo="take1.mp4", orientacao="vertical", nota=7.0, inicio_fonte=0.5,
                               dur_fonte=round(nq * 1.001 / 30, 3), dur_saida=round(nq * 1.001 / 30, 3), quadros=nq,
                               inicio_saida=round(q * 1.001 / 30, 3), musica_inicio=1.0, velocidade="1x", batidas=2))
            q += nq
        planos[1]["legenda"] = {"tipo": "lugar", "texto": "Lagoa", "sub": "", "cena": "c001"}
        self.doc = {"versao": 2, "formato": "reels", "musica": str(self.voo / "m.mp3"), "bpm": 120.0, "musica_inicio": 1.0,
                    "musica_fim": 7.0, "duracao": round(q * 1.001 / 30, 3), "plano_min": 1.0, "plano_max": 2.0,
                    "versao_montagem": 1, "opcoes": {}, "planos": planos}

    def quadros(self, video):
        b = subprocess.run(["ffmpeg", "-v", "error", "-i", str(video), "-vf", "scale=in_color_matrix=bt709:in_range=tv,format=rgb24",
                            "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
        return np.frombuffer(b, np.uint8).reshape(-1, self.H, self.W, 3).astype(np.float32)

    def test_cada_quadro_no_lugar_e_o_corte_nao_interrompe(self):
        """A legenda do plano 2 (1,5 s) continua no plano 3; todos os quadros saem iguais ao desenho."""
        with redirect_stdout(io.StringIO()) as log:
            video = montagem.renderizar_montagem(self.voo, self.doc, None, None, None, 0.0, com_marca=False, com_vinheta=False)
        self.assertIn("legenda em 1", log.getvalue())
        self.assertFalse(list(self.voo.rglob("*.mov")))              # os transparentes não ficam para trás
        v = self.quadros(video)
        self.assertEqual(len(v), 180)
        fps = FPS[0] / FPS[1]
        (tr,), _ = legenda.do_video(self.voo, self.doc["planos"], self.doc["duracao"])
        q0 = round(tr.inicio * fps)
        self.assertTrue(60 < q0 < 105 < q0 + tr.dur * fps)

        def erro(j, k):
            """Diferença entre o quadro j do vídeo e o quadro k da legenda sobre o fundo dele."""
            ref = np.broadcast_to(v[j][:60].mean((0, 1)), (self.H, self.W, 3)).copy()
            if 0 <= k < tr.dur * fps:
                y, c, a = legenda.camada(tr.em(0), k / fps, tr.dur, self.W, self.H)
                ref[y:y + a.shape[0]] = ref[y:y + a.shape[0]] * (1 - a[..., None]) + c
            return np.abs(v[j].mean(-1) - ref.mean(-1)).mean()
        erros = [erro(j, j - q0) for j in range(50, 175)]
        # até 0,8 é a compressão do 1º quadro de cada plano; sem a legenda a diferença passa de 2
        self.assertLess(max(erros), 1.0, int(np.argmax(erros)) + 50)
        for k in (17, 20, round(tr.dur * fps) - 9):                  # em movimento, o vizinho não serve
            self.assertGreater(min(erro(q0 + k, k - 1), erro(q0 + k, k + 1)), erros[q0 + k - 50] + 0.1)

    def test_cache_so_refaz_os_planos_com_legenda(self):
        def gerar():
            with redirect_stdout(io.StringIO()) as log:
                montagem.renderizar_montagem(self.voo, self.doc, None, None, None, 0.0, True, com_marca=False, com_vinheta=False)
            return log.getvalue().count("do cache)")
        gerar()
        self.assertEqual(gerar(), 3)
        self.doc["planos"][1]["legenda"]["texto"] = "Praia"
        self.assertEqual(gerar(), 1)

    def test_azul_da_marca_em_8_e_10_bits(self):
        tr = _trecho(texto="Lagoa", dur=2.0)
        dir_ = self.voo
        f = legenda.filtros([tr], 0, 40, FPS, 540, 960, dir_, "x", cor.escapar_caminho)
        for pix, enc in (("yuv420p", "libx264"), ("yuv420p10le", "libx265")):
            with self.subTest(pix=pix):
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=540x960:r=30000/1001,setparams="
                                "colorspace=bt709:range=tv", "-vf", f"format={pix}{''.join(f)},format={pix}", "-frames:v", "40", "-c:v", enc,
                                "-preset", "ultrafast", "-crf", "8", str(dir_ / "c.mp4")], check=True, capture_output=True)
                b = subprocess.run(["ffmpeg", "-v", "error", "-ss", "1.1", "-i", str(dir_ / "c.mp4"), "-frames:v", "1", "-vf",
                                    "scale=in_color_matrix=bt709:in_range=tv,format=rgb24", "-f", "rawvideo", "-"], capture_output=True).stdout
                q = np.frombuffer(b, np.uint8).reshape(960, 540, 3)
                y, c, a = legenda.camada(tr.em(0), 1.1, tr.dur, 540, 960)
                azul = (np.abs(c - np.array(legenda.AZUL)).max(-1) < 1) & (a > 0.999)
                np.testing.assert_allclose(q[y:y + a.shape[0]][azul].mean(0), legenda.AZUL, atol=16)


if __name__ == "__main__":
    unittest.main()
