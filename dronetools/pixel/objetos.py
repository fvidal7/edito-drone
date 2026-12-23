"""Biblioteca de objetos e texturas em pixel art, vistos de cima. Cada um e uma formula: gira em qualquer angulo.

barco, carro, caminhao, moto, caiaque e guardasol devolvem (ou sao) a funcao pinta(u, v, poe) usada por base.girado.
A luz vem de cima a direita: a sombra cai para baixo a esquerda.
"""
import numpy as np
from scipy.spatial import cKDTree

from .base import H, TAU, W, XX, YY, desenho, hexa, tom

SOMBRA = np.array([.60, .66, .74], np.float32)
CIMA, BAIXO = -np.pi / 2, np.pi / 2
PALETAS = {
    'verde': ['1c3a22', '2a5128', '3b6a2c', '528432', '6f9f3a', '92bb48', 'b6d463'],
    'oliva': ['2c2f1c', '434526', '5e5c2e', '7b7237', '988843', 'b59d52', 'cdb567'],
    'musgo': ['22331f', '334a28', '486030', '61783a', '7e9148', '9cab5a', 'b8c274'],
    'pedra': ['35332f', '4b4843', '625e57', '7c776e', '969086', 'b1ab9f', 'cbc5b8'],
}


def pedras(m, t, passo, cores, junta, seed):
    """Calcamento irregular: celulas de Voronoi com junta escura."""
    r = np.random.default_rng(seed)
    gy, gx = np.mgrid[0:H + passo:passo, 0:W + passo:passo].astype(float)
    p = np.c_[(gy + r.uniform(-.42, .42, gy.shape) * passo).ravel(), (gx + r.uniform(-.42, .42, gx.shape) * passo).ravel()]
    d, i = cKDTree(p).query(np.c_[YY.ravel(), XX.ravel()], k=2)
    cor = np.array([hexa(c) for c in cores])[r.integers(len(cores), size=len(p))][i[:, 0]].reshape(H, W, 3)
    cor[(d[:, 1] - d[:, 0]).reshape(H, W) < .8] = hexa(junta)
    t[m] = cor[m]


TELHA = ['8c5848', '9b6552', 'aa7460', 'b98771', '774a3f', '6c4a43', 'c79c86', '92604f']


def telhado(t, m, seed, claro=1.0, desl=0, cores=None, ang=0.0):
    """Telha colonial: fiadas de 3 px (luz, meio, sombra), cada telha com sua cor. ang = direcao da cumeeira
    (0 = fiadas na horizontal)."""
    r = np.random.default_rng(seed)
    pal = np.array([hexa(c) for c in cores or TELHA])
    X, Y = XX, YY
    if ang:
        X = np.floor(XX * np.cos(ang) + YY * np.sin(ang)) + 400
        Y = np.floor(-XX * np.sin(ang) + YY * np.cos(ang)) + 402
    fi = ((Y + desl) // 3).astype(int)
    ti = ((X + (fi % 2) * 2) // 4).astype(int)
    p = np.array([.18, .2, .18, .12, .12, .1, .04, .06])[:len(pal)]
    tab = r.choice(len(pal), size=(H // 3 + 4, W // 4 + 4), p=p / p.sum() if len(pal) != 8 else p)
    cor = pal[tab[fi % tab.shape[0], ti % tab.shape[1]]]
    lin = ((Y + desl) % 3).astype(int)
    f = np.array([1.12, 1.0, .66])[lin][..., None] * claro
    cor = cor * f
    cor[(lin < 2) & (((X + (fi % 2) * 2) % 4) == 0)] *= .84
    t[m] = np.clip(cor, 0, 1)[m]


def barco(comp, larg, casco, toldo=None, t0=-.42, t1=.1, deck='d8b98c', motor='2b2f36', faixa=None, teto=None, gurupes=0):
    def p(u, v, poe):
        L, B = comp / 2, larg / 2
        k = np.clip((u + L * .08) / (L * 1.08), 0, 1)
        w = B * np.sqrt(np.clip(1 - k ** 2.3, 0, 1)) * np.where(u < -L * .75, .9, 1)
        dentro = (np.abs(v) <= w) & (np.abs(u) <= L)
        if gurupes:
            poe((np.abs(v) < .6) & (u > L - 3) & (u < L + gurupes), 'efe9dc')
        if motor:
            poe((np.abs(v) < 1.1) & (u < -L + .6) & (u > -L - 2.2), motor)
        poe(dentro, casco)
        poe(dentro & (v > w - 1.1), tom(casco, .8))
        fundo = (np.abs(v) <= w - 1.3) & (u > -L + 1.3) & (u < L - 2.6)
        poe(fundo, deck)
        poe(fundo & (np.abs(u - L * .42) < .6), tom(deck, .72))
        poe(fundo & (np.abs(v) < .55) & (u > L * .42), tom(deck, .85))
        if faixa:
            poe(dentro & (np.abs(v) > w - 1.1) & (u < L * .55), faixa)
        if teto:                                                      # cabine branca com vidro
            c = (np.abs(v) <= np.minimum(w - 1.0, B)) & (u > L * teto[0]) & (u < L * teto[1])
            poe(c, 'f3f1ea')
            poe(c & (v > w - 2.2), 'cfd3d2')
            poe(c & (u > L * teto[1] - 1.8), '4c6678')
        if toldo:
            c = (np.abs(v) <= np.minimum(w - .6, B - .6)) & (u > comp * t0) & (u < comp * t1)
            poe(c, toldo)
            poe(c & (v < -B * .35), tom(toldo, 1.28))
            poe(c & (v > B * .42), tom(toldo, .72))
            poe(c & (np.abs((u - comp * t0) % 5 - 4.5) < .5), tom(toldo, .82))
    return p


def carro(comp, larg, cor, teto=None):
    def p(u, v, poe):
        L, B = comp / 2, larg / 2
        q = (np.abs(v) <= B) & (np.abs(u) <= L) & (np.abs(u) + np.abs(v) <= L + B - 1.3)
        poe(q, cor)
        poe(q & (v > B - 1.1), tom(cor, .74))
        poe(q & (v < -B + 1.1), tom(cor, 1.12))
        vid = (np.abs(v) <= B - .9)
        poe(vid & (u > L * .16) & (u < L * .46), '2c3a4a')
        poe(vid & (u > L * .30) & (u < L * .46) & (v < 0), '5d7890')
        poe(vid & (u > -L * .78) & (u < -L * .56), '2c3a4a')
        poe(vid & (u > -L * .56) & (u < L * .16), teto or tom(cor, 1.06))
        poe(q & (u > L - 1.2) & (np.abs(v) > B - 2), 'fff3c4')
        poe(q & (u < -L + 1.1) & (np.abs(v) > B - 2), 'c23b32')
    return p


def caminhao(u, v, poe):
    b = np.abs(v) <= 4.4
    poe(b & (u > -17) & (u < 7), '9c8a72')
    poe(b & (u > -17) & (u < 7) & (np.abs(v) > 3.3), '6d6052')
    poe((np.abs(v) < 3.3) & (u > -16) & (u < 6) & (((u + 40) % 4) < 1), '8a7862')
    poe((np.abs(u + 9) < 2.2) & (np.abs(v - .5) < 1.8), 'c9b48a')
    poe((np.hypot(u + 3, v + 1) < 1.8), '4f8fc0')
    poe(b & (u >= 7.6) & (u < 17), 'f0efea')
    poe(b & (u >= 7.6) & (u < 17) & (v > 3.2), 'c5c6c4')
    poe((np.abs(v) < 3.6) & (u > 13) & (u < 15.4), '2c3a4a')
    poe((np.abs(v) < 1.6) & (u > 9.4) & (u < 11.6), '3a4450')


def moto(u, v, poe):
    poe((np.abs(v) < .7) & (np.abs(u) < 4), '23252b')
    poe((np.abs(v) < 1.6) & (np.abs(u - 1.6) < .6), '23252b')
    poe((np.abs(v) < 1.6) & (u > -2) & (u < .6), 'c8452f')
    poe(np.hypot(u + .2, v) < 1.1, '2f4f9a')


def caiaque(rema):
    def p(u, v, poe):
        w = 1.9 * np.sqrt(np.clip(1 - (np.abs(u) / 6.2) ** 2.2, 0, 1))
        poe(np.abs(v) <= w, 'f6c92c')
        poe((np.abs(v) <= w) & (v > .7), 'd49c1c')
        s = .5 if rema else -.5
        poe((np.abs(u - .5 - s * v) < .62) & (np.abs(v) < 5.2), '5b4a3a')
        poe((np.abs(u - .5 - s * v) < .9) & (np.abs(v) > 4) & (np.abs(v) < 5.8), 'f2f2ee')
        poe(np.hypot(u + .6, v) < 1.7, 'e2572b')
        poe(np.hypot(u + .6, v) < .8, '3a261c')
    return p


def guardasol(cor):
    def p(u, v, poe):
        r, a = np.hypot(u, v), np.arctan2(v, u)
        oct_ = r * np.cos((a % (TAU / 8)) - TAU / 16) <= 4.3
        luz = np.cos(np.floor(a / (TAU / 8)) * TAU / 8 + TAU / 16 + TAU / 8)      # mais claro em cima a direita
        poe(oct_, cor)
        poe(oct_ & (luz > .5), tom(cor, 1.16))
        poe(oct_ & (luz < -.5), tom(cor, .78))
        poe(r < .8, 'f6f3ea')
    return p


def palmeira(r, giro, seed):
    q = np.random.default_rng(seed)
    n = int(q.integers(8, 11))
    base = np.sort(np.arange(n) * TAU / n + q.normal(0, .13, n))
    comp = r * q.uniform(.82, 1.05, n)
    d = int(np.ceil(r)) + 2
    y, x = np.mgrid[-d:d + 1, -d:d + 1].astype(np.float32)
    rr, th = np.hypot(x, y), np.arctan2(y, x)
    s = np.zeros(x.shape + (4,), np.float32)
    cores = [hexa(c) for c in ('274d24', '3b6d2c', '559036', '7cb245', 'a5cf5c')]
    for i in np.argsort(q.random(n)):
        a = base[i] + giro + .035 * rr * (1 if i % 2 else -1) * .6
        dv = (th - a + np.pi) % TAU - np.pi
        lat = rr * np.sin(dv)
        k = rr / comp[i]
        larg = 2.5 * np.sin(np.clip(k, 0, 1) * np.pi * .86 + .25)
        m = (np.abs(dv) < 1.2) & (k <= 1) & (np.abs(lat) < larg)
        m &= ~((np.abs(lat) > 1.1) & ((np.round(rr + np.abs(lat)) % 3) == 0))     # franja das folhas
        luz = float(np.cos(base[i]) * .6 - np.sin(base[i]) * .8)
        nivel = np.clip(np.round(1.7 + luz * 1.1 - np.sign(lat) * .5), 0, 3).astype(int)
        s[m, :3] = np.array(cores)[nivel[m]]
        s[m & (np.abs(lat) < .55), :3] = cores[min(4, int(2.6 + luz * 1.2))]
        s[m, 3] = 1
    m = rr < 1.3
    s[m, :3], s[m, 3] = hexa('8a6a3c'), 1
    return s


def entre(a, b):
    """Centro, angulo e comprimento de um objeto que vai da popa a ate a proa b."""
    return (a[0] + b[0]) / 2, (a[1] + b[1]) / 2, np.arctan2(b[1] - a[1], b[0] - a[0]), np.hypot(b[0] - a[0], b[1] - a[1])


def pessoa(horiz, passo, pele, roupa):
    c = {'h': '2a1d18', 'r': roupa, 'e': tom(roupa, .72), 'l': pele}
    if horiz:                                                         # anda para a direita
        return desenho([['.l..', 'rr..', 'ehh.', 'ehhl', 'rr..'], ['..l.', 'rr..', 'ehh.', 'ehh.', 'rr..', '.l..']][passo][:5], c)
    return desenho([['l....', 'rrhhr', '.ehh.', '.e...'], ['....l', 'rhhrr', '.hhe.', '...e.']][passo], c)   # anda para cima


def vaivem(f):
    """0 -> 1 -> 0 com paradas curtas nas pontas."""
    k = 1 - abs((f % 1) * 2 - 1)
    return np.clip((k - .06) / .88, 0, 1)


def garca(bate):
    a = {'b': 'fbfaf4', 's': 'd3d6d2', 'o': 'e8a23a'}
    return [desenho(['....o....', '....b....', 'bbb.b.bbb', '.sbbbbbs.', '....b....', '....s....'], a),
            desenho(['....o....', '....b....', '..bbbbb..', '.bsbbbsb.', 'b...b...b', '....s....'], a),
            desenho(['....o....', '....b....', '...bbb...', '..bbbbb..', '..s.b.s..', '....s....'], a)][bate]


def desloca(m, dx, dy):
    r = np.zeros_like(m)
    r[max(dy, 0):H + min(dy, 0), max(dx, 0):W + min(dx, 0)] = m[max(-dy, 0):H - max(dy, 0), max(-dx, 0):W - max(dx, 0)]
    return r
