"""Ferramentas comuns da pixel art: grade, cores, ruído que emenda nas bordas e colagem de sprites. Nada aqui guarda
estado entre quadros."""
import functools

import numpy as np
from PIL import Image, ImageDraw
from scipy import fft
from scipy import ndimage as nd

W, H, Z = 216, 384, 5            # grade de pixels e ampliacao (1080x1920)
FPS = 12
TAU = 2 * np.pi
YY, XX = np.mgrid[0:H, 0:W].astype(np.float32)
BAYER = np.tile(np.array([[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]]) / 16 - 0.47, (H // 4, W // 4))


def hexa(h):
    return np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)], np.float32) / 255


def tom(h, f):
    return ''.join(f'{int(np.clip(v * 255 * f, 0, 255)):02x}' for v in hexa(h))


def mascara(pts):
    m = Image.new('L', (W, H), 0)
    ImageDraw.Draw(m).polygon([tuple(p) for p in pts], fill=1)
    return np.array(m, bool)


def linha(pts, larg=1):
    m = Image.new('L', (W, H), 0)
    ImageDraw.Draw(m).line([tuple(p) for p in pts], fill=1, width=larg, joint='curve')
    return np.array(m, bool)


def rampa(cores, t, ret=.95):
    """t em [0,1] -> cor da rampa, com reticula de Bayer entre os degraus."""
    c = np.array([hexa(x) for x in cores])
    return c[np.clip(np.round(t * (len(c) - 1) + BAYER * ret), 0, len(c) - 1).astype(int)]


@functools.lru_cache(maxsize=64)
def ruido(sx, sy, seed, torce=0.0):
    """Ruido periodico (emenda nas bordas); torce inclina as manchas sem quebrar o periodo horizontal."""
    r = np.random.default_rng(seed).standard_normal((H, W))
    r = nd.gaussian_filter(r, (sy, sx), mode='wrap')
    if torce:
        r = np.stack([np.roll(r[:, i], int(round(torce * W / TAU * np.sin(TAU * i / W)))) for i in range(W)], 1)
    return (r / r.std()).astype(np.float32)


@functools.lru_cache(maxsize=64)
def ruido_dir(comp, larg, seed, ang):
    """Como ruido, com as manchas compridas (comp x larg) deitadas no angulo ang. Periodico nas duas bordas."""
    r = np.random.default_rng(seed).standard_normal((H, W))
    fy, fx = np.fft.fftfreq(H)[:, None], np.fft.fftfreq(W)[None]
    u, v = fx * np.cos(ang) + fy * np.sin(ang), -fx * np.sin(ang) + fy * np.cos(ang)
    r = np.fft.ifft2(np.fft.fft2(r) * np.exp(-2 * np.pi ** 2 * ((comp * u) ** 2 + (larg * v) ** 2))).real
    return ((r - r.mean()) / r.std()).astype(np.float32)


def corre(campo, vx, vy, f):
    """Campo que escorre sem emenda: duas copias defasadas de um ciclo, com pesos cruzados. f em [0,1)."""
    a = np.roll(campo, (round(vy * f), round(vx * f)), (0, 1))
    b = np.roll(campo, (round(vy * (f - 1)), round(vx * (f - 1))), (0, 1))
    return ((1 - f) * a + f * b) / np.hypot(f, 1 - f)


def corre_suave(campo):
    """Como `corre`, mas anda em fração de pixel (fase no espectro; o campo é periódico): o passo é igual em todo quadro, sem
    a água parar e pular de 1 em 1 pixel. Devolve a função de (vx, vy, f)."""
    F = fft.rfft2(np.asarray(campo, np.float32))
    fy, fx = np.fft.fftfreq(H)[:, None] * TAU, np.fft.rfftfreq(W)[None] * TAU

    def em(vx, vy, f):
        gira = fy * vy + fx * vx
        return fft.irfft2(F * ((1 - f) * np.exp(-1j * gira * f) + f * np.exp(-1j * gira * (f - 1))).astype(np.complex64),
                          s=(H, W)) / np.hypot(f, 1 - f)
    return em


def cola(tela, spr, x, y):
    """spr: (h,w,4) com alfa 0/1; (x,y) = canto de cima a esquerda."""
    h, w = spr.shape[:2]
    x, y = int(round(x)), int(round(y))
    x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + w, W), min(y + h, H)
    if x0 < x1 and y0 < y1:
        s = spr[y0 - y:y1 - y, x0 - x:x1 - x]
        m = s[..., 3] > 0
        tela[y0:y1, x0:x1][m] = s[..., :3][m]


def carimba(masc, spr, x, y):
    """Marca em masc (bool HxW) a silhueta do sprite: serve para sombras."""
    h, w = spr.shape[:2]
    x, y = int(round(x)), int(round(y))
    x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + w, W), min(y + h, H)
    if x0 < x1 and y0 < y1:
        masc[y0:y1, x0:x1] |= spr[y0 - y:y1 - y, x0 - x:x1 - x, 3] > 0


def desenho(linhas, cores):
    h, w = len(linhas), max(map(len, linhas))
    s = np.zeros((h, w, 4), np.float32)
    for j, l in enumerate(linhas):
        for i, c in enumerate(l):
            if c in cores:
                s[j, i, :3] = hexa(cores[c])
                s[j, i, 3] = 1
    return s


def girado(ang, comp, larg, pinta, folga=3):
    """Sprite visto de cima: pinta(u, v, poe) recebe as coordenadas locais (u para a frente, v de lado) e chama
    poe(mascara, cor). O sprite tem lado impar e o centro no meio."""
    r = int(np.ceil(np.hypot(comp, larg) / 2)) + folga
    y, x = np.mgrid[-r:r + 1, -r:r + 1].astype(np.float32)
    c, s = np.cos(ang), np.sin(ang)
    u, v = x * c + y * s, -x * s + y * c
    spr = np.zeros(x.shape + (4,), np.float32)

    def poe(m, cor):
        spr[m, :3] = hexa(cor)
        spr[m, 3] = 1

    pinta(u, v, poe)
    return spr


def centro(tela, spr, x, y):
    cola(tela, spr, round(x) - spr.shape[1] // 2, round(y) - spr.shape[0] // 2)


def copa(r, seed):
    g = np.random.default_rng(seed)
    d = int(r * 2 + 3)
    y, x = np.mgrid[0:d, 0:d] - (d - 1) / 2
    borda = r * (1 + 0.16 * np.sin(np.arctan2(y, x) * g.integers(3, 6) + g.uniform(0, 6)))
    luz = (x * 0.6 - y * 0.8) / r + g.normal(0, 0.33, (d, d))
    return np.where(np.hypot(x, y) <= borda, np.digitize(luz, [-0.55, 0.05, 0.62]), -1)


COPAS = {r: [copa(r, 100 * int(r * 2) + i) for i in range(10)] for r in (1.5, 2, 2.5, 3, 3.5, 4)}


def pinta_copa(forma, base, cores):
    s = np.zeros(forma.shape + (4,), np.float32)
    m = forma >= 0
    s[..., 3] = m
    s[..., :3][m] = cores[np.clip(base + forma[m] - 1, 0, len(cores) - 1)]
    return s


def byte(t):
    return (np.clip(t, 0, 1) * 255 + .5).astype(np.uint8)


def amplia(t, z=Z):
    return np.repeat(np.repeat(byte(t), z, 0), z, 1)
