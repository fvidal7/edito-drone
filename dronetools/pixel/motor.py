"""Motor das cenas em pixel art vistas de cima: recebe os dados da cena e a foto e pinta qualquer quadro do loop.

O motor não conhece lugar nenhum: posições, cores e objetos vêm dos dados. O que eles não dizem (tom da água, cor de
barco, carro e mata) é lido da foto. Coordenadas em pixels da grade 216x384. `Cena.frame(n)` é função pura de n, e
frame(quadros) == frame(0): o loop emenda.
"""
import functools

import numpy as np
from PIL import Image
from scipy import ndimage as nd
from scipy.spatial import cKDTree

from .base import (BAYER, COPAS, H, TAU, W, XX, YY, byte, carimba, centro, cola, corre, corre_suave, desenho, girado, hexa, linha, mascara,
                   pinta_copa, rampa, ruido, ruido_dir, tom)
from .objetos import (BAIXO, PALETAS, SOMBRA, barco, caiaque, caminhao, carro, desloca, entre, garca, guardasol, moto,
                      palmeira, pedras, pessoa, telhado, vaivem)

# ---------- texturas de chao, por nome: lista de passos {cor | cores+ruido, mod} ----------
MATERIAIS = {
    'patio': [dict(cores=['85837f', '8f8d88', '99968f', 'a5a199'], ruido=[2.2, 2.2, 3], mult=.13, base=.5)],
    'asfalto': [dict(cores=['74757a', '7c7d82', '85868a'], ruido=[2.2, 2.2, 3], mult=.16, base=.5)],
    'canteiro': [dict(cores=['8e7a60', 'a08a6c', '7e8a4e', '94a058'], ruido=[2.5, 3, 4], mult=.25, base=.4)],
    'grama_estreita': [dict(cores=['5d7a3a', '6e8c42', '87774f'], ruido=[1.5, 3, 12], mult=.3, base=.4)],
    'jardim': [dict(cores=['7a5f43', '8f7252', 'a58763', '7d8f48', '93a653'], ruido=[3.4, 3.4, 15], mult=.27, base=.45)],
    'placas': [dict(cor='b9ad9c'), dict(cor='a99d8c', mod=[0, 1, 0, 6, 1]), dict(cor='a99d8c', mod=[1, -.19, 0, 5, 1])],
    'calcada': [dict(cor='a9a59d'), dict(cor='98948c', mod=[0, 1, 0, 9, 1])],
    'trama': [dict(cor='bdb6a8'), dict(cor='a8a192', mod=[1, 1, 0, 4, 1]), dict(cor='b1aa9b', mod=[1, -1, 0, 4, 1])],
    'ladrilho': [dict(cor='c4bbab'), dict(cor='9f9686', mod=[1, 0, 0, 3, 1]), dict(cor='9f9686', mod=[0, 1, 0, 3, 1])],
    'cais': [dict(cor='857c6d'), dict(cor='6b6457', mod=[2, 1, 0, 5, 2])],
    'areia': [dict(cores=['d3bf98', 'dfcda8', 'ead9b7', 'f2e5c8'], ruido=[4, 3, 9], mult=.17, base=.55)],
    'terra': [dict(cores=['7a5f43', '8f7252', 'a58763', 'b69a74'], ruido=[3.4, 3.4, 15], mult=.25, base=.5)],
    'grama': [dict(cores=['4f7434', '5f863b', '729a45', '88ad52'], ruido=[3, 3, 16], mult=.22, base=.5)],
    'mato': [dict(cores=['24371f', '2f4626', '3d572c', '4c6833'], ruido=[2.5, 2.5, 17], mult=.22, base=.45)],
    'pedras': [dict(voronoi=4, cores=['b8ae9d', 'a89e8e', 'c6bcab', '9d9486', 'b3a48f', 'cdc5b6'], junta='7f776b', seed=21)],
}


def como_lista(x):
    return x if isinstance(x, list) else [x]


def em_linha(pts, eixo_y=True):
    """Polilinha -> x para cada linha da grade (coluna HxW-compativel)."""
    return np.interp(np.arange(H), *zip(*[(y, x) for x, y in pts]))[:, None]


class Caminho:
    """Por onde algo se move. {'onda': [x0, amp, periodo], 'de': y0, 'ate': y1} desce a tela; {'pontos': [...]} e livre."""

    def __init__(self, d):
        self.onda = d.get('onda')
        if self.onda:
            self.s0, self.s1 = d['de'], d['ate']
        else:
            p = np.array(d['pontos'], float)
            if len(p) > 2:                                            # curva suave passando pelos pontos
                q = np.vstack([2 * p[0] - p[1], p, 2 * p[-1] - p[-2]])
                u = np.linspace(0, 1, 24, endpoint=False)[:, None]
                p = np.vstack([.5 * (2 * b + (c - a) * u + (2 * a - 5 * b + 4 * c - e) * u ** 2 + (3 * b - a - 3 * c + e) * u ** 3)
                               for a, b, c, e in zip(q, q[1:], q[2:], q[3:])] + [p[-1:]])
            s = np.r_[0, np.cumsum(np.hypot(*np.diff(p, axis=0).T))]
            self.s = np.arange(0, s[-1], .5)
            self.p = np.c_[np.interp(self.s, s, p[:, 0]), np.interp(self.s, s, p[:, 1])]
            self.s0, self.s1 = 0.0, float(s[-1])

    def pos(self, s):
        if self.onda:
            x0, a, per = self.onda
            return x0 + a * np.sin(s / per), s
        return (np.interp(s, self.s, self.p[:, 0]) + min(s, 0) * np.cos(self.ang(0)) + max(s - self.s1, 0) * np.cos(self.ang(self.s1)),
                np.interp(s, self.s, self.p[:, 1]) + min(s, 0) * np.sin(self.ang(0)) + max(s - self.s1, 0) * np.sin(self.ang(self.s1)))

    def ang(self, s):
        if self.onda:
            return BAIXO
        i = int(np.clip(s * 2, 4, len(self.s) - 5))
        d = self.p[i + 4] - self.p[i - 4]
        return float(np.arctan2(d[1], d[0]))

    def campo(self):
        """(S, LAT): distancia ao longo do caminho e de lado, para cada pixel da tela."""
        if self.onda:
            return YY, np.abs(XX - self.pos(YY)[0])
        d, i = cKDTree(self.p).query(np.c_[XX.ravel(), YY.ravel()])
        return self.s[i].reshape(H, W).astype(np.float32), d.reshape(H, W).astype(np.float32)


class Cena:
    def __init__(self, cena, foto):
        """cena: os dados (ver marcas.cena); foto: imagem 9:16 ou o caminho dela."""
        c = self.c = cena
        self.nome, self.N = c['nome'], c.get('quadros', 144)
        im = (foto if isinstance(foto, Image.Image) else Image.open(foto)).convert('RGB')
        if 'recorte' in c:
            im = im.crop(c['recorte'])
        self.img = im
        self.foto = np.asarray(im.resize((W, H), Image.BOX), np.float32) / 255
        self._ruidos = {}
        self.lum = self.foto.mean(2)
        self.agua = self.forma(c['agua']['forma']) if 'agua' in c else np.zeros((H, W), bool)
        self.prepara_agua()
        self.prepara_chao()
        self.prepara_objetos()
        self.prepara_sombras()

    # ---------- formas ----------
    def ru(self, sx, sy, seed):
        k = (sx, sy, seed)
        if k not in self._ruidos:
            self._ruidos[k] = ruido(sx, sy, seed)
        return self._ruidos[k]

    def forma(self, f):
        """Marcacao -> mascara. As chaves combinam entre si (interseccao); 'fora' tira."""
        if isinstance(f, str):
            return self.forma(self.c['formas'][f])
        if isinstance(f, list):                                       # uniao
            return np.logical_or.reduce([self.forma(x) for x in f])
        if 'repete' in f:
            n, dx, dy = f['repete']
            r = np.zeros((H, W), bool)
            for i in range(n):
                g_ = {k: v for k, v in f.items() if k not in ('repete', 'dentro')}
                for k in ('linha', 'poli'):
                    if k in g_:
                        g_[k] = [(x + dx * i, y + dy * i) for x, y in g_[k]]
                if 'ret' in g_:
                    a, b, c, d = g_['ret']
                    g_['ret'] = [a + dx * i, b + dy * i, c + dx * i, d + dy * i]
                r |= self.forma(g_)
            return r & self.forma(f['dentro']) if 'dentro' in f else r
        m = np.ones((H, W), bool)
        if 'tudo' in f:
            pass
        if 'poli' in f:
            m &= mascara(f['poli'])
        if 'linha' in f:
            m &= linha(f['linha'], f.get('larg', 1))
        if 'ret' in f:
            a, b, c, d = f['ret']
            m &= (XX >= a) & (XX < c) & (YY >= b) & (YY < d)
        if 'elipse' in f:
            x, y, rx, ry = f['elipse']
            m &= ((XX - x) / rx) ** 2 + ((YY - y) / ry) ** 2 < 1
        if 'disco' in f:
            x, y, r = f['disco']
            m &= np.hypot(XX - x, YY - y) < r
        if 'entre' in f:
            m &= (XX >= em_linha(f['entre'][0])) & (XX < em_linha(f['entre'][1]))
        if 'antes' in f:
            m &= XX < em_linha(f['antes'])
        if 'depois' in f:
            m &= XX >= em_linha(f['depois'])
        if 'faixa' in f:
            p, a, b = f['faixa']
            m &= (XX >= em_linha(p) + a) & (XX < em_linha(p) + b)
        if 'mancha' in f:
            sx, sy, seed, lim = f['mancha']
            m &= self.ru(sx, sy, seed) > lim
        if 'perto_da_agua' in f:
            m &= nd.distance_transform_edt(~self.agua) <= f['perto_da_agua']
        if 'beiral' in f:
            b = self.forma(f['beiral'])
            m &= b & ~np.roll(b, 1, 1)
        if 'dentro' in f:
            m &= self.forma(f['dentro'])
        if 'cresce' in f and m.any():
            m = nd.distance_transform_edt(~m) <= f['cresce']
        if 'fora' in f:
            m &= ~self.forma(f['fora'])
        return m

    # ---------- pintura ----------
    @staticmethod
    def hexas(c):
        return ''.join(f'{int(v * 255):02x}' for v in c)

    def cor_foto(self, m, padrao='808080'):
        return ''.join(f'{int(v * 255):02x}' for v in np.median(self.foto[m], 0)) if m.any() else padrao

    def sem_sobra(self, m):
        """A area sem os pixels de brilho muito diferente: contorno feito com folga pega um pedaco do vizinho."""
        v = self.lum[m]
        d = np.abs(self.lum - np.median(v))
        dentro = m & (d < max(.07, 1.8 * float(np.median(d[m]))))
        return dentro if dentro.sum() > .2 * m.sum() else m

    def cores_da_foto(self, m, niveis, vivo=.5, luz=None):
        """Rampa do escuro ao claro com as cores que a area tem na foto: cada degrau pega a cor dos pixels daquela
        faixa de brilho (o tom muda sozinho da sombra para a luz). niveis: brilho de cada degrau, em relacao ao do meio."""
        px = self.foto[m]
        px = px[np.argsort(px.mean(1))]
        n, meio = len(px), float(np.median(px.mean(1))) if luz is None else luz
        out = []
        for i, d in enumerate(niveis):
            q = .02 + .96 * i / (len(niveis) - 1)
            c = px[int(max(0, (q - .08) * n)):max(int((q + .08) * n), 1)].mean(0)
            c = c / max(c.mean(), 1e-3)
            faixa = float(c.max() - c.min())                          # agua com nevoa fica cinza: puxa mais a cor
            c = 1 + (c - 1) * (1 + 1.5 * vivo * np.exp(-faixa / .45))
            out.append(np.clip(c * np.clip(meio * (1 + d), .04, .95), 0, 1))
        return np.array(out)

    def pinta(self, t, m, e, feito=None):
        """Um item de pintura: material (por nome), cor lisa ou objeto fixo. feito acumula o que foi pintado."""
        def poe(mm, cor):
            t[mm] = cor
            if feito is not None:
                feito[mm] = True
        if 'telha' in e:
            k = dict(e['telha'])
            if k.get('cores') == 'foto':
                b = self.cor_foto(m)
                k['cores'] = [tom(b, v) for v in (.92, 1.02, 1.12, 1.24, .8, .7, 1.36, .97)]
            telhado(t, m, **k)
            if feito is not None:
                feito[m] = True
            return
        if 'foto' in e:                                               # a propria foto, em poucas cores
            if m.any():
                t[m] = self.poucas_cores(e['foto'])[m]
                if feito is not None:
                    feito[m] = True
            return
        passos = MATERIAIS[e['material']] if 'material' in e else [e]
        for p in passos:
            mm = m
            if 'mod' in p:
                a, b, c, passo, ate = p['mod']
                mm = m & ((a * XX + b * YY + c) % passo < ate)
            if 'voronoi' in p:
                cores, junta = p['cores'], p['junta']
                if e.get('cores') == 'foto' and m.any():
                    cores = [self.hexas(c) for c in self.cores_da_foto(m, np.linspace(-.14, .14, 6), .3)]
                elif isinstance(e.get('cores'), list):
                    cores = e['cores']
                pedras(mm, t, p['voronoi'], cores, tom(cores[0], .78) if 'cores' in e else junta, p['seed'])
                if feito is not None:
                    feito[mm] = True
            elif 'cores' in p:
                cores = e['cores'] if isinstance(e.get('cores'), list) else p['cores']
                if e.get('cores') == 'foto' and m.any():
                    abre = e.get('abre', .12)
                    niveis, cores = np.linspace(-abre, abre * .85, len(cores)), []
                    for c in self.cores_da_foto(self.sem_sobra(m), niveis, e.get('vivo', .35)):
                        if 'puxa' in e:                               # grama pende para o verde, areia para o quente
                            alvo, peso = hexa(e['puxa'][0]), e['puxa'][1]
                            c = c * (1 - peso) + alvo * (c.mean() / alvo.mean()) * peso
                        cores.append(self.hexas(np.clip(c, 0, 1)))
                sx, sy, seed = p['ruido']
                poe(mm, rampa(cores, np.clip(self.ru(sx, sy, seed) * p['mult'] + p['base'], 0, 1), p.get('ret', .95))[mm])
            else:
                poe(mm, hexa(self.cor_foto(m) if p['cor'] == 'foto' else p['cor']))

    def poucas_cores(self, n):
        """A foto na grade, com n cores e reticula: o fundo do que ninguem marcou."""
        im = self.foto + .9 * (self.foto - nd.gaussian_filter(self.foto, (1.3, 1.3, 0)))    # contorno firme
        im = np.clip(im.mean(2, keepdims=True) + (im - im.mean(2, keepdims=True)) * 1.35, 0, 1).astype(np.float32)
        q = Image.fromarray(byte(im[::2, ::2])).quantize(n, Image.MEDIANCUT, kmeans=2)
        pal = np.array(q.getpalette()[:n * 3], np.float32).reshape(-1, 3) / 255
        _, i = cKDTree(pal).query((im + BAYER[..., None] * .04).reshape(-1, 3))
        return pal[i].reshape(H, W, 3)

    def item(self, t, e, feito=None):
        """Item de chao, deck ou parte alta: forma pintada ou objeto fixo."""
        ret = lambda a, b, c, d, cor: self.pinta(t, self.forma({'ret': [a, b, c, d]}), {'cor': cor}, feito)
        if 'deck' in e:
            a, b, c, d = e['deck']
            cor = e['cor']
            ret(a, b, c, d, cor)
            self.pinta(t, self.forma({'ret': [a, b, c, d]}), {'cor': tom(cor, .86), 'mod': [0, 1, -b, 2, 1]}, feito)
            ret(a, b, a + 1, d, tom(cor, 1.3))
            ret(a, b, c, b + 1, tom(cor, 1.3))
            ret(a, d - 1, c, d, tom(cor, .6))
        elif 'pier' in e:                                             # passarela em qualquer direcao: tabuas atravessadas
            (x0, y0), (x1, y1) = e['pier']
            lg, cor = e.get('larg', 5) / 2, e.get('cor', 'cfc8ba')
            a = np.arctan2(y1 - y0, x1 - x0)
            u = (XX - x0) * np.cos(a) + (YY - y0) * np.sin(a)
            v = -(XX - x0) * np.sin(a) + (YY - y0) * np.cos(a)
            m = (np.abs(v) <= lg) & (u >= 0) & (u <= np.hypot(x1 - x0, y1 - y0))
            self.pinta(t, m, {'cor': cor}, feito)
            self.pinta(t, m & (np.floor(u) % 3 == 0), {'cor': tom(cor, .84)}, feito)
            claro = v * np.cos(a + np.pi / 2) * .6 - v * np.sin(a + np.pi / 2) * .8
            self.pinta(t, m & (np.abs(v) > lg - 1) & (claro > 0), {'cor': tom(cor, 1.14)}, feito)
            self.pinta(t, m & (np.abs(v) > lg - 1) & (claro <= 0), {'cor': tom(cor, .68)}, feito)
        elif 'estacas' in e:
            for y in range(e['de'], e['ate'], e['passo']):
                x = int(np.interp(y, *zip(*[(q, p) for p, q in e['estacas']])))
                ret(x - 1, y, x + 2, y + 2, '8a6b45')
                ret(x - 1, y, x + 2, y + 1, 'b08d5e')
        elif 'pedra' in e:                                            # x, y, raio: pedra solta, com luz de cima a direita
            x, y, raio = e['pedra']
            g = np.random.default_rng(int(x * 7 + y * 13))
            a = np.arctan2(YY - y, XX - x)
            borda = raio * (1 + .14 * np.sin(a * 2 + g.uniform(0, 6)) + .1 * np.sin(a * 3 + g.uniform(0, 6)))
            d = np.hypot(XX - x, (YY - y) * 1.15) / np.maximum(borda, .5)
            cor = e.get('cor') or self.cor_foto(d < .8, '7c7a74')
            luz = ((XX - x) * .6 - (YY - y) * .8) / raio + self.ru(1, 1, 61) * .16
            self.pinta(t, d < 1, {'cor': tom(cor, .58)}, feito)
            for lim, f in ((-.35, .82), (.12, 1.06), (.5, 1.3)):
                self.pinta(t, (d < .96) & (luz > lim), {'cor': tom(cor, f)}, feito)
        elif 'antena' in e:
            x, y, r = e['antena']
            for f, cor in (([x - 1, y - 1, r], '55302a'), ([x, y, r], e['cor']), ([x, y, .7], '6f7479')):
                self.pinta(t, self.forma({'disco': f}), {'cor': cor}, feito)
        elif 'casa' in e:                                             # telhado de duas aguas: contorno + cumeeira
            m = mascara(e['casa'])
            (x0, y0), (x1, y1) = e['cumeeira']
            a = np.arctan2(y1 - y0, x1 - x0)
            lado = -(XX - x0) * np.sin(a) + (YY - y0) * np.cos(a)
            nx, ny = -np.sin(a), np.cos(a)
            luz = nx * .6 - ny * .8
            k = {'cores': e.get('cores'), 'ang': 0.0 if abs(a) < .02 else a, 'seed': e.get('seed', 1)}
            self.pinta(t, m & (lado >= 0), {'telha': dict(k, claro=1 + .16 * luz)}, feito)
            self.pinta(t, m & (lado < 0), {'telha': dict(k, claro=1 - .16 * luz)}, feito)
            topo = tom(self.cor_foto(m) if e.get('cores') == 'foto' else (e.get('cores') or ['', 'b98771'])[1], 1.3)
            self.pinta(t, m & linha(e['cumeeira'], 1), {'cor': topo}, feito)
            self.pinta(t, m & ~desloca(m, 1, 0), {'cor': tom(topo, 1.05)}, feito)
        elif 'ponte' in e:
            self.ponte(t, e['ponte'], feito)
        else:
            self.pinta(t, self.forma(e['forma']), e, feito)

    def ponte(self, t, p, feito):
        b = self.forma(p['forma'])
        col = np.arange(W)
        pc = np.interp(col, *zip(*p['cima'])).round()
        pb = np.interp(col, *zip(*p['baixo'])).round()
        self.pinta(t, b, {'cores': ['c6beaf', 'd2cabb', 'dcd5c7'], 'ruido': [4, 1.5, 51], 'mult': .2, 'base': .5, 'ret': .7}, feito)
        v0, v1 = p['vao']
        for x in range(*p['colunas']):
            c, d = int(pc[x]), int(pb[x])
            t[c + 5, x] = hexa('d9b65c')
            t[c:c + 2, x] = hexa('f6f4ee')
            t[c + 2, x] = hexa('aaa294')
            t[d - 1:d + 1, x] = hexa('f6f4ee')
            t[d - 2, x] = hexa('bdb5a6')
            feito[c:d + 1, x] = True
            if v0 <= x < v1:
                t[d + 1, x] = hexa('2f7a5c')
                feito[d + 1, x] = True
            if x % 7 == 0:
                t[c:c + 2, x] = hexa('b9b2a4')
                t[d - 1:d + 1, x] = hexa('b9b2a4')
        self.m_ponte |= b

    # ---------- preparo (uma vez por cena) ----------
    def prepara_agua(self):
        a = self.c.get('agua', {})
        m, F, lum = self.agua, self.foto, self.lum
        self.fluxo = a.get('fluxo', 1)
        self.tom, self.zona = np.zeros((H, W)), None
        self.ang = self.angulo_das_ondas() if a.get('ondas') == 'foto' else np.radians(a['ondas']) if 'ondas' in a else None
        if self.ang is None:
            self.o1, self.o2 = ruido(3.6, .75, 31, .5), ruido(2.4, .6, 32, -.35)
        else:
            self.o1, self.o2 = ruido_dir(3.8, .75, 31, self.ang + .1), ruido_dir(2.6, .6, 32, self.ang - .13)
        self.o3, self.esp = ruido(6, 2.4, 33), ruido(1.6, 1.4, 34)
        # suave: as ondas andam em fração de pixel (as cenas do app); sem ela, de 1 em 1, como nas primeiras cenas
        self.c1, self.c2, self.c3 = [corre_suave(o) if a.get('suave') else functools.partial(corre, o) for o in (self.o1, self.o2, self.o3)]
        self.dist_terra = nd.distance_transform_edt(m)
        if not m.any():
            self.beira = m
            return
        self.beira = self.forma(a['beira']) if 'beira' in a else m & (self.dist_terra < 2)
        if a.get('cores', 'foto') == 'foto':
            self.agua_da_foto(a)
            return
        so = nd.binary_erosion(m, iterations=3) & (lum < .64) & (F.max(2) - F.min(2) < a.get('sat_max', .16))
        if 'ignora' in a:
            so &= ~self.forma(a['ignora'])
            t = self.espalha(lum, so)
        else:
            t = nd.gaussian_filter(lum * so, 9) / np.maximum(nd.gaussian_filter(so.astype(np.float32), 9), 1e-3)
        lo, hi = np.percentile(t[m], [3, 97])
        self.tom = np.clip((t - lo) / (hi - lo), 0, 1) * .5 + .2
        self.mares = np.array([[hexa(x) for x in a['cores']]])

    @staticmethod
    def espalha(c, so):
        """Media suave de c so nos pixels validos; os buracos recebem o valor da vizinhanca, cada vez mais longe."""
        z = 3                                                         # em 1/3 do tamanho: e tudo borrado mesmo
        um = c.ndim == 2
        c3 = c[..., None] if um else c
        junta = lambda a: a.reshape(H // z, z, W // z, z, -1).mean((1, 3))
        p0, v0 = junta(so.astype(np.float32)), junta(c3 * so[..., None])
        out, falta = np.zeros_like(v0), np.ones(v0.shape[:2], bool)
        for s in (3, 7.5, 18, 46):
            p, v = nd.gaussian_filter(p0[..., 0], s, truncate=3), nd.gaussian_filter(v0, (s, s, 0), truncate=3)
            ok = falta & (p > .06)
            out[ok] = v[ok] / p[ok][:, None]
            falta &= ~ok
            if not falta.any():
                break
        if falta.any():
            out[falta] = np.median(c3[so] if so.any() else c3.reshape(-1, c3.shape[-1]), 0)
        out = np.repeat(np.repeat(nd.gaussian_filter(out, (1.2, 1.2, 0)), z, 0), z, 1)
        out = nd.uniform_filter(out, (z, z, 1))
        return out[..., 0] if um else out

    def agua_limpa(self):
        """Onde a foto mostra mesmo a agua: longe da margem, sem espuma, barco, reflexo e o que voce mandou ignorar."""
        a, m, lum = self.c.get('agua', {}), self.agua, self.lum
        so = nd.binary_erosion(m, iterations=3) if m.sum() > 3000 else m.copy()
        if 'ignora' in a:
            so &= ~self.forma(a['ignora'])
        if so.sum() < 50:
            return m
        viz = self.espalha(lum, so)
        d = lum - viz
        mad = float(np.median(np.abs(d[so]))) * 1.48 + .004
        fora = so & (np.abs(d) > max(.05, 4 * mad))                   # espuma e objetos destoam da vizinhanca
        med = float(np.median(lum[so]))
        fora |= so & (lum > med + .2) & (np.ptp(self.foto, axis=2) < .1)   # espuma larga: clara e sem cor
        limpa = so & ~nd.binary_dilation(fora & (nd.uniform_filter(fora.astype(np.float32), 3) > .3), iterations=4)
        return limpa if limpa.sum() > .15 * so.sum() else so

    def agua_da_foto(self, a):
        """Tom e cores lidos da foto. Duas aguas de cor bem diferente (raso e fundo) ganham cada uma a sua paleta."""
        m, so = self.agua, self.agua_limpa()
        t = self.espalha(self.lum, so)
        lo, hi = np.percentile(t[m], [3, 97])
        forca = float(np.clip((hi - lo) / .11, .3, 1))                # agua lisa na foto continua lisa
        self.tom = .45 + (np.clip((t - lo) / max(hi - lo, 1e-3), 0, 1) - .5) * .5 * forca
        niveis = (-.5, -.38, -.24, -.09, .06, .23, .44, .7, 1.0)
        vivo, luz = a.get('vivo', .7), 1 + a.get('luz', 0)
        croma = self.foto / np.maximum(self.lum[..., None], 1e-3)
        suave = self.espalha(croma, so)
        am = suave[so]
        eixo = am @ np.linalg.svd(am - am.mean(0), full_matrices=False)[2][0] if len(am) < 90000 else am[:, 0]
        k = np.array([am[eixo <= np.quantile(eixo, .2)].mean(0), am[eixo >= np.quantile(eixo, .8)].mean(0)])
        for _ in range(10):
            q = ((am[:, None] - k[None]) ** 2).sum(2).argmin(1)
            k = np.array([am[q == i].mean(0) if (q == i).any() else k[i] for i in (0, 1)])
        parte = min((q == 0).mean(), (q == 1).mean())
        if parte < .1 or np.linalg.norm(k[0] - k[1]) < a.get('separa', .3):
            self.mares = self.cores_da_foto(so, niveis, vivo, float(np.median(self.lum[so])) * luz)[None]
            return
        d = np.sqrt(((suave[:, :, None] - k[None, None]) ** 2).sum(3))
        self.zona = ((d[..., 0] - d[..., 1]) / np.linalg.norm(k[0] - k[1]) + BAYER * .5 > 0).astype(int)
        self.mares = np.stack([self.cores_da_foto(z, niveis, vivo, float(np.median(self.lum[z])) * luz)
                               for z in (so & (d.argmin(2) == i) for i in (0, 1))])
        # o tom de cada agua e medido dentro dela: a diferenca entre as duas ja esta nas paletas
        for i in (0, 1):
            z = m & (self.zona == i)
            if z.any():
                lo, hi = np.percentile(t[z], [3, 97])
                forca = float(np.clip((hi - lo) / .11, .3, 1))
                self.tom[z] = .45 + (np.clip((t[z] - lo) / max(hi - lo, 1e-3), 0, 1) - .5) * .5 * forca

    def angulo_das_ondas(self):
        """Para que lado as cristas estao deitadas na foto (0 = horizontal), ou 0 quando nao ha direcao clara."""
        z = 3
        g = np.asarray(self.img.convert('L').resize((W * z, H * z), Image.BOX), np.float32) / 255
        g = nd.gaussian_filter(g, 1)
        gx, gy = nd.sobel(g, 1), nd.sobel(g, 0)
        so = np.repeat(np.repeat(self.agua_limpa(), z, 0), z, 1)
        if not so.any():
            return 0.0
        gx, gy = gx[so], gy[so]
        forte = np.hypot(gx, gy)
        ok = forte < np.quantile(forte, .97)                          # sem deixar uma borda dura mandar sozinha
        xx, yy, xy = (gx[ok] ** 2).mean(), (gy[ok] ** 2).mean(), (gx[ok] * gy[ok]).mean()
        if np.hypot(xx - yy, 2 * xy) < .08 * (xx + yy):
            return 0.0
        ang = .5 * np.arctan2(2 * xy, xx - yy) + np.pi / 2            # a crista e perpendicular a subida
        return float((ang + np.pi / 2) % np.pi - np.pi / 2)

    def cor_espuma(self, nome, nivel, ganho=1.0):
        e = self.c['agua'].get('espuma', {})
        return hexa(e[nome]) if nome in e else np.clip((self.mares[0][nivel] * ganho) * .6 + .4 * np.array([.93, .97, .95]), 0, 1)

    def esteira(self, mar, e, ly, lat, k, fl):
        """Rastro largo de quem passa depressa (lancha, jet ski): o meio branco que se abre e as duas abas de espuma."""
        comp = 150 * min(e, 1.4)
        some = np.clip(1 - ly / comp, 0, 1)
        gr = corre(self.esp, 0, 0, 0) * .5 + self.ru(2.6, 2.2, 35) * .5
        meio = (1.5 * k + ly * .055) * e
        aba, larg = (2.4 * k + ly * .19) * e, (1.0 + ly * .045) * e
        atras = (ly > 0) & (some > 0)
        d = np.minimum(np.abs(lat) / np.maximum(meio, .5), np.abs(np.abs(lat) - aba) / np.maximum(larg, .5) + .12)
        f = some ** .7 * 1.5 - d * (1.0 + .3 * (1 - some)) + gr * .34 + BAYER * .5
        for lim, cor in ((-.05, self.cor_espuma('halo', 6, 1.08)), (.3, self.cor_espuma('anel', 8)), (.62, hexa('f3f7f2'))):
            mar[atras & (f > lim) & (d < 1.7)] = cor

    def cor_agua(self, tm):
        n = self.mares.shape[1]
        i = np.clip(np.round(np.clip(tm, 0, 1) * (n - 1) + BAYER * .62), 0, n - 1).astype(int)
        return self.mares[0][i] if self.zona is None else self.mares[self.zona, i]

    def prepara_chao(self):
        c = self.c
        self.m_ponte = np.zeros((H, W), bool)
        self.chao = np.zeros((H, W, 3), np.float32)
        self.chao[:] = hexa('8f8d88')
        for e in c.get('chao', []):
            self.item(self.chao, e)
        self.dk, self.m_dk = self.chao.copy(), np.zeros((H, W), bool)
        for e in c.get('decks', []):
            self.item(self.dk, e, self.m_dk)
        self.alto, self.m_alto = self.chao.copy(), np.zeros((H, W), bool)
        for e in c.get('altos', []):
            self.item(self.alto, e, self.m_alto)
        self.s_dk = desloca(self.m_dk, -2, 2) & self.agua
        self.areia = self.forma(c['praia']) if 'praia' in c else None
        if self.areia is not None:                                    # so a borda de agua que encosta na areia
            _, (iy, ix) = nd.distance_transform_edt(self.agua, return_indices=True)
            self.na_areia = self.agua & nd.binary_dilation(self.areia, iterations=2)[iy, ix]
            self.d_areia = nd.distance_transform_edt(~self.agua)

    def auto_barco(self, b):
        """Completa um barco marcado so com popa e proa: largura, cor do casco e do toldo vem da foto."""
        x, y, a, L = entre(b['popa'], b['proa'])
        b.setdefault('larg', round(max(5, L * .36), 1))
        u = (XX - x) * np.cos(a) + (YY - y) * np.sin(a)
        v = -(XX - x) * np.sin(a) + (YY - y) * np.cos(a)
        meio = (np.abs(v) < b['larg'] * .3)
        if 'casco' not in b:
            b['casco'] = 'f2f0ea'
        if 'toldo' not in b:
            tras = self.foto[meio & (u > -L * .38) & (u < 0)]
            cor = np.median(tras, 0) if len(tras) else np.ones(3)
            if cor.max() - cor.min() > .12 or cor.mean() < .35:
                viva = np.clip(cor.mean() + (cor - cor.mean()) * 1.4, 0, 1)
                b['toldo'] = ''.join(f'{int(q * 255):02x}' for q in viva)
        return b

    def veiculo(self, v, ang):
        t = v.get('tipo', 'carro')
        if t == 'caminhao':
            return girado(ang, 34, 9, caminhao)
        if t == 'moto':
            return girado(ang, 9, 4, moto)
        comp, larg = v.get('comp', 16), v.get('larg', 7)
        return girado(ang, comp, larg, carro(comp, larg, v.get('cor', 'eceded'), v.get('teto')))

    def prepara_objetos(self):
        c, rg = self.c, np.random.default_rng(self.c.get('semente', 5))
        self.barcos = []
        for b in c.get('barcos', []):
            b = self.auto_barco(dict(b))
            x, y, a, comp = entre(b.pop('popa'), b.pop('proa'))
            fase, larg = b.pop('fase', None), b.pop('larg')
            fase = rg.random() if fase is None else fase
            self.barcos.append((girado(a, comp, larg, barco(comp, larg, **b), folga=12 if b.get('gurupes') else 3), x, y, fase))
        self.parados = []
        for v in c.get('carros', []):
            v = dict(v)
            if v.get('cor', 'foto') == 'foto':
                v['cor'] = self.cor_foto((np.hypot(XX - v['x'], YY - v['y']) < 2.5))
            self.parados.append((self.veiculo(v, v['ang']), v['x'], v['y']))
        self.vias = []
        for r in c.get('vias', []):
            (x0, y0), (x1, y1) = r['pista']
            for v in r['veiculos']:
                self.vias.append((self.veiculo(v, np.arctan2(y1 - y0, x1 - x0)), x0, y0, x1, y1, v['fase']))
        self.movidos = []
        for l in c.get('lanchas', []):
            l = dict(l)
            cam = Caminho(l.pop('caminho'))
            comp, larg, fase, gente = l.pop('comp', 25), l.pop('larg', 10), l.pop('fase', 0), l.pop('gente', [])
            esteira = l.pop('esteira', 0)
            self.movidos.append(dict(esteira=esteira, cam=cam, campo=cam.campo(), L=comp, B=larg, fase=fase, gente=gente, fn=barco(comp, larg, **l), cache={}))
        self.filas = []
        for q in c.get('filas', []):
            self.filas.append(dict(q, cam=Caminho(q['caminho'])))
        peles, roupas = ['8a5a3c', 'b87a52', 'd9a27a', '6b432c'], ['d8392f', '2f62c4', 'f0b429', '30343c', 'f4f4f0', '2f9e5b', 'e2709b']
        self.gente = []
        for p in c.get('pessoas', []):
            (x0, y0), (x1, y1) = p['de'], p['para']
            h = int(abs(x1 - x0) > abs(y1 - y0))
            pele, roupa = p.get('pele') or rg.choice(peles), p.get('roupa') or rg.choice(roupas)
            self.gente.append((x0, y0, x1, y1, p['fase'] if 'fase' in p else rg.random(), h, pele, roupa))
        self.parada = [(p['x'], p['y'], desenho(['rhhr', 'rhhr'], {'h': '2a1d18', 'r': p.get('roupa') or rg.choice(roupas)}), p.get('alto', False))
                       for p in c.get('gente_parada', [])]
        self.gsois = [(girado(0, 9, 9, guardasol(s['cor'])), s['x'], s['y']) for s in c.get('guardasois', [])]
        self.palmas = [(p[0], p[1], p[2], [palmeira(p[2], a, 60 + i) for a in (-.07, 0, .07)]) for i, p in enumerate(c.get('palmeiras', []))]
        self.copas = []
        for a in c.get('arvores', []):
            self.arvore(**a)
        for i, a in enumerate(c.get('matas', [])):
            self.mata(a, i)
        self.copas.sort(key=lambda q: q[0])

    def cores_copa(self, nome, m):
        if nome != 'foto':
            return np.array([hexa(q) for q in PALETAS[nome]])
        if not m.any():
            return self.cores_copa('verde', m)
        px = self.foto[m]
        px = px[px.mean(1) >= np.quantile(px.mean(1), .4)]            # a cor da folha esta na luz, nao na sombra
        b = np.median(px, 0)
        lum = float(b.mean())
        b = b / max(lum, 1e-3)
        faixa = float(b.max() - b.min())
        b = 1 + (b - 1) * np.clip(.52 / max(faixa, .05), 1.12, 2.2)    # com nevoa puxa a cor; viva, quase nao mexe
        lum = float(np.clip(lum * 1.08, .3, .42))
        frio, quente = np.array([-.03, 0, .05]), np.array([.07, .05, -.09])
        return np.array([np.clip((b + (frio if k < 1 else quente) * abs(k - 1)) * lum * k, 0, 1)
                         for k in (.38, .55, .76, 1.0, 1.26, 1.52, 1.8)])

    def familias(self, m, n=3):
        """Separa a mata em ate n cores (mata fria, clara, seca): [(cores, mascara)] para cada copa pegar a do lugar dela."""
        px = nd.gaussian_filter(self.foto, (2, 2, 0)) / np.maximum(nd.gaussian_filter(self.lum, 2)[..., None], 1e-3)
        am = px[m]
        k = am[np.argsort(am[:, 0] - am[:, 2])[(np.linspace(.08, .92, n) * (len(am) - 1)).astype(int)]]
        for _ in range(10):
            q = ((am[:, None] - k[None]) ** 2).sum(2).argmin(1)
            k = np.array([am[q == i].mean(0) if (q == i).any() else k[i] for i in range(n)])
        d = ((px[:, :, None] - k[None, None]) ** 2).sum(3).argmin(2)
        return [(self.cores_copa('foto', m & (d == i) if (m & (d == i)).sum() > 40 else m), d == i) for i in range(n)]

    def arvore(self, x, y, rx, ry, cores='verde', seed=1):
        q = np.random.default_rng(seed)
        cr = self.cores_copa(cores, ((XX - x) / rx) ** 2 + ((YY - y) / ry) ** 2 < .8)
        for _ in range(int(rx * ry * .62)):
            a, d = q.uniform(0, TAU), np.sqrt(q.random())
            px, py = np.cos(a) * d, np.sin(a) * d
            q.random()
            alt, luz = 1 - d * d, px * .6 - py * .8
            self.copas.append((alt + q.normal(0, .12), x + px * rx * (1 + .1 * np.sin(a * 5 + seed)), y + py * ry * (1 + .1 * np.sin(a * 4)),
                               float(q.choice([2, 2.5, 3, 3.5])), int(q.integers(10)),
                               int(np.clip(round(2.2 + luz * 1.9 + alt * .5 + q.normal(0, .5)), 0, 5)), cr, q.random()))

    def mata(self, a, i):
        """Mata fechada: enche a forma de copas; claro, escuro e cor de cada copa vem da foto."""
        m = self.forma(a['forma'])
        r0, seed = a.get('raio', 3), a.get('seed', 100 + i)
        q = np.random.default_rng(seed)
        lum = nd.gaussian_filter(self.foto.mean(2), 1.2)
        fundo = nd.gaussian_filter(self.foto.mean(2), 14)
        cores = a.get('cores', 'foto')
        fam = [self.cores_copa(n, m) for n in como_lista(cores)] if cores != 'foto' else None
        lugar = self.familias(m) if fam is None and m.any() else []
        livre = np.ones((H, W), bool)
        cand = np.argwhere(m)
        q.shuffle(cand)
        for y, x in cand:
            if not livre[y, x]:
                continue
            p = int(np.ceil(r0 * .8))
            livre[max(0, y - p):y + p + 1, max(0, x - p):x + p + 1] = False
            r = min(COPAS, key=lambda k: abs(k - (r0 + q.choice([-.5, 0, .5, 1]))))
            base = 2.4 + (lum[y, x] - fundo[y, x]) * a.get('contraste', 14) + q.normal(0, .45)
            self.copas.append((-10 + q.normal(0, 1), float(x), float(y), r, int(q.integers(10)), int(np.clip(round(base), 0, 5)),
                               fam[int(q.integers(len(fam)))] if fam else next(c for c, onde in lugar if onde[y, x]), q.random()))

    def prepara_sombras(self):
        s = np.zeros((H, W), bool)
        for e in self.c.get('sombras', []):
            m = self.forma(e['forma'])
            for k in range(1, e['altura'] + 1) if e.get('altura') else [0]:
                s |= desloca(m, -k, k) if k else m
        for e in self.c.get('altos', []):
            if 'casa' in e:
                m = mascara(e['casa'])
                for k in range(1, e.get('altura', 4) + 1):
                    s |= desloca(m, -k, k)
        for _, x, y, r, v, *_r in self.copas:
            f = COPAS[r][v]
            carimba(s, np.dstack([np.zeros(f.shape + (3,)), f >= 0]), x - f.shape[1] / 2 - 4, y - f.shape[0] / 2 + 5)
        for x, y, r, fo in self.palmas:
            carimba(s, fo[1], round(x) - fo[1].shape[1] // 2 - 4, round(y) - fo[1].shape[0] // 2 + 5)
        self.s_alta = s & ~self.m_alto
        self.z_ponte = nd.binary_dilation(self.m_ponte, iterations=1) if self.m_ponte.any() else self.m_ponte

    # ---------- quadro ----------
    def frame(self, n):
        N = self.N
        n %= N
        f, fl = n / N, (n - n % 2) / N                                 # a agua anda a 6 q/s
        t = self.chao.copy()
        AG, esp, q = self.agua, self.esp, self.fluxo
        if AG.any():
            if self.ang is None:
                onda = .62 * self.c1(-9, 26 * q, fl) + .62 * self.c2(11, 17 * q, fl)
            else:                                                     # as cristas andam de lado, na direcao delas
                ca, sa = np.cos(self.ang), np.sin(self.ang)
                anda = lambda c, u, v: c(u * ca - v * sa, u * sa + v * ca, fl)
                onda = .62 * anda(self.c1, -9, 26 * q) + .62 * anda(self.c2, 11, 17 * q)
            tm = (self.tom + self.c3(4, 30 * q, fl) * .035 + np.where(onda > .95, .12, 0) - np.where(onda < -1.0, .10, 0)
                  + np.where(onda > 1.75, .14, 0))
            mar = self.cor_agua(tm)
            for l in self.movidos:
                cam, (S, LAT), L, B = l['cam'], l['campo'], l['L'], l['B']
                l['s'] = s = cam.s0 + ((f + l['fase']) % 1) * (cam.s1 - cam.s0)
                k = B / 10
                ly = (s - L * .44) - S
                if l['esteira']:
                    self.esteira(mar, l['esteira'], ly, LAT, k, fl)
                    pr = S - s - L * .32
                    mar[(np.abs(pr) < 4) & (np.abs(LAT - 5.6 * k + pr * .5) < .8)] = hexa('eef4ee')
                    continue
                vive = (corre(esp, 0, -14, fl) + 1.7 - ly / 36) > 0
                est = (ly > 0) & (ly < 92) & vive & ((np.abs(LAT - 3.4 * k - ly * .17) < .9) | ((LAT < 2.6 * k - ly * .03) & (ly < 60)))
                mar[(ly > 0) & (ly < 70) & (LAT < 2.5 * k + ly * .15) & (onda > .55)] = self.cor_espuma('halo', 6, 1.03)
                mar[est] = hexa('e6f0e6')
                pr = S - s - L * .32
                mar[(np.abs(pr) < 5) & (np.abs(LAT - 5.6 * k + pr * .5) < .8)] = hexa('e6f0e6')
            t[AG] = mar[AG]
            claro = self.cor_espuma('beira', 7)
            if self.areia is None:
                t[self.beira & (corre(esp, 0, 24, fl) > .9)] = claro
            else:                                                     # praia: a espuma vai e vem, a areia fica molhada
                seca = self.beira & ~self.na_areia
                t[seca & (corre(esp, 0, 24, fl) > .9)] = claro
                vai = (np.sin(TAU * (2 * f + (XX + YY) / 170)) + 1) * 1.3 + self.o3 * .5
                t[self.areia & (self.d_areia < 4.2 + self.o3 * .5)] *= np.array([.84, .80, .76], np.float32)
                t[self.areia & (self.d_areia < vai)] = self.cor_espuma('anel', 8, 1.1)
                fr = np.where(AG, -self.dist_terra + 1, self.d_areia)
                t[(self.areia | self.na_areia) & (np.abs(fr - vai) < .8)] = hexa('f6f8f2')
                fr2 = self.dist_terra - 6 - 2 * np.sin(TAU * (2 * f + .3 + (XX + YY) / 170)) - self.o3
                t[self.na_areia & (np.abs(fr2) < .6) & (esp > -.4)] = self.cor_espuma('anel', 8)

        # ---- sombras baixas ----
        baixa = np.zeros((H, W), bool)

        def balanco(x, y, fase):
            passa = 0
            for l in self.movidos:
                sb = y if l['cam'].onda else l['campo'][0][int(np.clip(y, 0, H - 1)), int(np.clip(x, 0, W - 1))]
                passa += np.exp(-(((l['s'] - 45 - sb) / 45) ** 2))
            return int(round(np.sin(TAU * (3 * f + fase)) * (.62 + 1.1 * passa)))

        pos = [(s, x + balanco(x, y, fa), y + int(round(.6 * np.sin(TAU * (2 * f + fa * 3)))), fa) for s, x, y, fa in self.barcos]
        fixo = lambda s, x, y, dx, dy: carimba(baixa, s, round(x) - s.shape[1] // 2 + dx, round(y) - s.shape[0] // 2 + dy)
        for s, x, y, fa in pos:
            fixo(s, x, y, -2, 2)
        vias = [(s, x0 + (x1 - x0) * ((fa + f) % 1), y0 + (y1 - y0) * ((fa + f) % 1)) for s, x0, y0, x1, y1, fa in self.vias]
        for s, x, y in self.parados + vias:
            fixo(s, x, y, -1, 1)
        for l in self.movidos:
            a = round(l['cam'].ang(l['s']) * 40) / 40 if not l['cam'].onda else BAIXO
            if a not in l['cache']:
                l['cache'][a] = girado(a, l['L'], l['B'], l['fn'])
            l['spr'], l['a'], l['xy'] = l['cache'][a], a, l['cam'].pos(l['s'])
            fixo(l['spr'], *l['xy'], -2, 2)
        baixa |= self.s_dk
        t[baixa] *= SOMBRA

        # ---- o que esta no nivel do chao e da agua ----
        claro = self.cor_espuma('anel', 8) if AG.any() else None
        for s, x, y, fa in pos:
            m = np.zeros((H, W), bool)
            carimba(m, s, round(x) - s.shape[1] // 2, round(y) - s.shape[0] // 2)
            t[nd.binary_dilation(m) & ~m & AG & (corre(esp, 6, 9, fl) > .55 + .3 * np.sin(TAU * (3 * f + fa)))] = claro
        for s, x, y, fa in pos:
            centro(t, s, x, y)
        for fi in self.filas:                                         # fila: cada um termina no lugar do proximo
            for k in range(fi['n']):
                s = fi['inicio'] + (k + f) * fi['passo']
                x, y = fi['cam'].pos(s)
                a = fi['cam'].ang(s)
                ca, sa = round(np.cos(a), 12), round(np.sin(a), 12)
                dx, dy = XX - round(x), YY - round(y)
                u, v = dx * ca + dy * sa, -dx * sa + dy * ca
                t[(np.abs(v) < 1.6) & (u < -6) & (u > -22) & (corre(esp, 0, -9, fl) > .1 + (-6 - u) / 16) & AG] = claro
                centro(t, girado(round(a * 24) / 24 if not fi['cam'].onda else a, 12, 12, caiaque((n // 6) % 2)), x, y)
        for l in self.movidos:
            x, y = l['xy']
            centro(t, l['spr'], x, y)
            for u, v, roupa in l['gente']:
                for k, cor in ((-1, roupa), (0, '2a1d18'), (1, roupa)):
                    px = round(x) + round(u * np.cos(l['a']) - (v + k) * np.sin(l['a']))
                    py = round(y) + round(u * np.sin(l['a']) + (v + k) * np.cos(l['a']))
                    if 0 <= px < W and 0 <= py < H:
                        t[py, px] = hexa(cor)
        for s, x, y in self.parados + vias:
            centro(t, s, x, y)
        andando = []
        for x0, y0, x1, y1, fa, h, pele, roupa in self.gente:
            k = vaivem(f + fa)
            x, y = x0 + (x1 - x0) * k, y0 + (y1 - y0) * k
            s = pessoa(h, 0 if k in (0, 1) else (n // 3) % 2, pele, roupa)
            if ((f + fa) % 1 > .5) != ((y1 < y0) if not h else (x1 < x0)):
                s = s[::-1] if not h else s[:, ::-1]
            andando.append((s, x, y, bool(self.z_ponte[int(np.clip(round(y), 0, H - 1)), int(np.clip(round(x), 0, W - 1))])))

        def anda(s, x, y):
            m = np.zeros((H, W), bool)
            carimba(m, s, x - 3, y - 1)
            t[m] *= SOMBRA
            cola(t, s, x - 2, y - 2)

        no_deck = [a for a in andando if self.m_dk[int(np.clip(round(a[2]), 0, H - 1)), int(np.clip(round(a[1]), 0, W - 1))]]
        for a in andando:
            if not a[3] and not any(a is b for b in no_deck):
                anda(*a[:3])
        t[self.m_dk] = self.dk[self.m_dk]
        for a in no_deck:
            if not a[3]:
                anda(*a[:3])
        for x, y, s, alto in self.parada:
            cola(t, s, x, y)
        # ---- sombra do que e alto, depois as partes altas ----
        t[self.s_alta] *= SOMBRA
        t[self.m_alto] = self.alto[self.m_alto]
        for s, x, y, alto in andando:
            if alto:
                anda(s, x, y)
        for x, y, s, alto in self.parada:
            if alto:
                cola(t, s, x, y)
        for s, x, y in self.gsois:
            m = np.zeros((H, W), bool)
            carimba(m, s, x - s.shape[1] // 2 - 2, y - s.shape[0] // 2 + 2)
            t[m & ~self.m_alto] *= SOMBRA
        for s, x, y in self.gsois:
            centro(t, s, x, y)
        for _, x, y, r, v, base, cores, fase in self.copas:
            forma = COPAS[r][v]
            ve = np.sin(TAU * (3 * f - x / 120 - y / 160 + fase * .12))
            cola(t, pinta_copa(forma, base, cores), x - forma.shape[1] / 2 + (1 if ve > .74 else 0), y - forma.shape[0] / 2)
        for i, (x, y, r, fo) in enumerate(self.palmas):
            ve = np.sin(TAU * (3 * f - y / 160 + i * .07)) + .4 * np.sin(TAU * (5 * f + i * .3))
            centro(t, fo[0 if ve < -.5 else 2 if ve > .5 else 1], x, y)
        for b in self.c.get('aves', []):
            (x0, y0), (px, py) = b['origem'], b['passo']
            giro = 0 if abs(py) >= abs(px) and py < 0 else 2 if abs(py) >= abs(px) else 3 if px > 0 else 1
            for i, (dx, dy) in enumerate(b['formacao']):
                k = ((f + b['fase']) % 1) * 1.5 - .25
                x, y = x0 + k * px + dx, y0 + k * py + dy
                s = garca((0, 1, 2, 1)[(n // 2 + i * 2) % 4] if (n + i * 11) % 36 < 22 else 0)
                s = np.rot90(s, giro) if giro else s
                m = np.zeros((H, W), bool)
                carimba(m, s, x - 4 - 9, y - 3 + 12)
                t[m] *= SOMBRA
                cola(t, s, x - 4, y - 3)
        return t
