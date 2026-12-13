"""
COSMIC BLOOM  -  A Particle Universe Experience
===============================================
A procedural generative-art piece: ~14,000 luminous particles condense out of
the dark into a cosmic flower, bloom, shift through five colour palettes,
detonate into a wave of dust, and reassemble - forever.

Requirements : Python 3.8+, pygame 2.x, numpy
Run          : python cosmic_bloom.py          (add --lite on slower machines)
               python cosmic_bloom.py --speed 3   (even faster; default is DEFAULT_SPEED)

Controls     : SPACE pause/resume | R restart | C next palette
               F / F11 fullscreen | ESC quit

Architecture
------------
* Palette      - colour engine (delayed, outward-sweeping blends)
* Backdrop     - procedural nebula + vignette (no image assets)
* StarField    - twinkling parallax stars;  DustField - soft bokeh motes
* Blueprint    - static particle layout + parametric flower mathematics
* Swarm        - struct-of-arrays particle physics (springs, drag, flow noise)
* ShockWave    - expanding energy rings
* Director     - timeline state machine (intro/bloom/explode/dissolve/reform)
* PostFX       - half-res trail buffer, bloom pyramid, glow sprites
* Scene / App  - orchestration, input, fullscreen, adaptive quality

Particles are stored as NumPy arrays (struct-of-arrays) rather than Python
objects, so thousands of independently animated particles cost a handful of
vectorised operations per frame.
"""

import math
import sys

import numpy as np
import pygame

# ----------------------------------------------------------------------------
# Configuration
# ----------------------------------------------------------------------------
W, H = 1000, 750
LW, LH = W // 2, H // 2            # half-resolution particle/trail layer
FPS = 60
TAU = math.tau
PI = math.pi
CX, CY = 500.0, 285.0              # flower head anchor

T_FORM = 2.5                       # formation clock origin (intro)
T_BLOOM = 8.0                      # bloom clock origin (intro)
HOLD = 8.0                         # seconds of bloom before the explosion
DISSOLVE_T = 1.4                   # burst + dissipate time before reassembling
REFORM_BLOOM_DELAY = 2.6           # reassemble -> bloom delay (new colour)
OPEN_DUR = 3.0                     # seconds the petals take to open
SWEEP_DELAY = 0.7                  # palette change: outward sweep delay
SWEEP_DUR = 0.8                    # palette change: blend length per particle

LO_GAIN = 0.55                     # brightness of the soft layer
CR_GAIN = 0.6                      # brightness of the crisp layer
DRAG = 1.1
CG, SG = math.cos(-0.28), math.sin(-0.28)   # tilt of the gathering disc

N_FULL, N_LITE = 14000, 6000

DEFAULT_SPEED = 1.5               # animation speed (1.0 = original, 3.0 = reel time-lapse)


def ss(x):
    """Smoothstep (scalars or arrays)."""
    x = np.clip(x, 0.0, 1.0)
    return x * x * (3.0 - 2.0 * x)


def sss(x):
    """Smootherstep (scalars or arrays)."""
    x = np.clip(x, 0.0, 1.0)
    return x * x * x * (x * (x * 6.0 - 15.0) + 10.0)


# ----------------------------------------------------------------------------
# Palette - cinematic colour engine
# ----------------------------------------------------------------------------
PALETTE_DEFS = [
    ("AURORA TEAL",  ((0.88, 1.00, 0.97), (0.12, 0.92, 0.78), (0.04, 0.50, 0.62))),
    ("AMETHYST",     ((1.00, 0.92, 1.00), (0.70, 0.42, 1.00), (0.34, 0.20, 0.86))),
    ("ROSE QUARTZ",  ((1.00, 0.96, 0.96), (1.00, 0.56, 0.72), (0.82, 0.34, 0.58))),
    ("ICE BLUE",     ((0.95, 1.00, 1.00), (0.45, 0.80, 1.00), (0.20, 0.44, 0.95))),
    ("GOLDEN AMBER", ((1.00, 0.97, 0.85), (1.00, 0.78, 0.30), (0.95, 0.44, 0.10))),
]


def build_lut(stops):
    inner, mid, outer = (np.array(s, np.float32) for s in stops)
    s = np.linspace(0.0, 1.0, 256, dtype=np.float32)[:, None]
    lo = inner + (mid - inner) * np.clip(s * 2.0, 0, 1)
    hi = mid + (outer - mid) * np.clip(s * 2.0 - 1.0, 0, 1)
    return np.where(s < 0.5, lo, hi).astype(np.float32)


class Palette:
    def __init__(self):
        self.luts = [build_lut(p[1]) for p in PALETTE_DEFS]
        self.names = [p[0] for p in PALETTE_DEFS]
        self.idx = 0
        self.prev = None
        self.t0 = 0.0

    def change(self, t):
        self.prev = self.idx
        self.idx = (self.idx + 1) % len(self.luts)
        self.t0 = t

    @property
    def name(self):
        return self.names[self.idx]

    def colors(self, cr, t):
        """RGB (0..1) per particle; new palette sweeps outward from the core."""
        ci = (np.clip(cr, 0.0, 1.0) * 255).astype(np.int32)
        cur = self.luts[self.idx][ci]
        if self.prev is None:
            return cur
        bl = ss((t - self.t0 - cr * SWEEP_DELAY) / SWEEP_DUR)
        if bl.min() >= 1.0:
            self.prev = None
            return cur
        prv = self.luts[self.prev][ci]
        return prv + (cur - prv) * bl[:, None]

    def tint(self, pos, t):
        """Single colour at a radial position (for glows / rings)."""
        return self.colors(np.array([pos], np.float32), t)[0]


# ----------------------------------------------------------------------------
# Backdrop - procedural nebula + vignette
# ----------------------------------------------------------------------------
class Backdrop:
    def __init__(self):
        rng = np.random.default_rng(7)
        acc = np.zeros((W, H, 3), np.float32)
        acc += np.array((3, 4, 10), np.float32)
        for gw, gh, amp, tint in (
            (4, 3, 1.00, (0.10, 0.07, 0.24)),
            (9, 7, 0.60, (0.04, 0.10, 0.22)),
            (20, 15, 0.30, (0.09, 0.05, 0.15)),
        ):
            n = self._smooth_noise(rng, gw, gh) ** 1.6
            acc += n[:, :, None] * np.array(tint, np.float32) * 255 * amp * 0.55
        xx, yy = np.meshgrid(np.arange(W, dtype=np.float32),
                             np.arange(H, dtype=np.float32), indexing="ij")
        d = np.sqrt(((xx - W / 2) / (W / 2)) ** 2 + ((yy - H * 0.42) / (H / 2)) ** 2)
        vig = np.clip(1.12 - 0.50 * d ** 2, 0.22, 1.0)
        self.surf = pygame.surfarray.make_surface(np.clip(acc * vig[:, :, None], 0, 255).astype(np.uint8))
        g = (vig * 255).astype(np.uint8)
        self.vignette = pygame.surfarray.make_surface(np.dstack([g, g, g]))

    @staticmethod
    def _smooth_noise(rng, gw, gh):
        """Value noise with smoothstep interpolation (no visible banding)."""
        g = rng.random((gw + 3, gh + 3)).astype(np.float32)
        xs = np.linspace(1, gw + 1, W, dtype=np.float32)
        ys = np.linspace(1, gh + 1, H, dtype=np.float32)
        ix, iy = np.floor(xs).astype(int), np.floor(ys).astype(int)
        fx = ss(xs - ix)[:, None]
        fy = ss(ys - iy)[None, :]
        v00, v10 = g[ix][:, iy], g[ix + 1][:, iy]
        v01, v11 = g[ix][:, iy + 1], g[ix + 1][:, iy + 1]
        return (v00 * (1 - fx) + v10 * fx) * (1 - fy) + (v01 * (1 - fx) + v11 * fx) * fy

    def draw(self, screen):
        screen.blit(self.surf, (0, 0))

    def finish(self, screen):
        screen.blit(self.vignette, (0, 0), special_flags=pygame.BLEND_RGB_MULT)


# ----------------------------------------------------------------------------
# StarField (parallax twinkle) and DustField (bokeh motes)
# ----------------------------------------------------------------------------
class StarField:
    def __init__(self, n=260, seed=3):
        r = np.random.default_rng(seed)
        self.x = r.uniform(0, W, n)
        self.y = r.uniform(0, H, n)
        self.z = r.uniform(0.15, 1.0, n)
        self.ph = r.uniform(0, TAU, n)
        self.tw = r.uniform(0.6, 2.4, n)

    def update(self, dt):
        self.x = (self.x + self.z * 5.0 * dt) % W

    def points(self, t, gain=1.0):
        b = (0.20 + 0.80 * self.z ** 1.5) * (0.55 + 0.45 * np.sin(t * self.tw + self.ph))
        col = (np.array((190, 208, 255), np.float32)[None, :] * b[:, None] * 0.75 * gain).astype(np.int16)
        return self.x.astype(np.int32) % W, self.y.astype(np.int32) % H, col


class DustField:
    def __init__(self, n=34, seed=5):
        r = np.random.default_rng(seed)
        self.n = n
        self.x = r.uniform(0, W, n)
        self.y = r.uniform(0, H, n)
        self.vy = -r.uniform(4, 14, n)
        self.sx = r.uniform(0.2, 0.7, n)
        self.ph = r.uniform(0, TAU, n)
        self.k = r.integers(0, 5, n)
        self.sprites = []
        for rad in (7, 11, 16, 22, 30):
            ax = np.linspace(-1, 1, rad * 2, dtype=np.float32)
            xx, yy = np.meshgrid(ax, ax, indexing="ij")
            d = np.sqrt(xx * xx + yy * yy)
            disc = np.clip(1 - d, 0, 1) ** 0.6
            rim = np.exp(-((d - 0.82) / 0.14) ** 2) * (d < 1.0)
            a = (0.60 * disc + 0.30 * rim) * 0.055
            rgb = np.stack([a * 150, a * 185, a * 255], -1)
            self.sprites.append(pygame.surfarray.make_surface(np.clip(rgb, 0, 255).astype(np.uint8)))

    def update(self, dt, t):
        self.y += self.vy * dt
        self.x += np.sin(t * self.sx + self.ph) * 6.0 * dt
        low = self.y < -40
        self.y[low] = H + 40

    def draw(self, screen):
        for i in range(self.n):
            s = self.sprites[self.k[i]]
            screen.blit(s, (int(self.x[i]) - s.get_width() // 2, int(self.y[i]) - s.get_height() // 2),
                        special_flags=pygame.BLEND_RGB_ADD)


# ----------------------------------------------------------------------------
# ShockWave - expanding energy rings
# ----------------------------------------------------------------------------
class ShockWave:
    def __init__(self, t0, speed, rmax, color, squash=1.0, width=3, strength=1.0,
                 cx=CX, cy=CY, r0=8.0):
        self.t0, self.speed, self.rmax = t0, speed, rmax
        self.color, self.squash, self.width = color, squash, width
        self.strength, self.cx, self.cy, self.r0 = strength, cx, cy, r0

    def radius(self, t):
        return self.r0 + (t - self.t0) * self.speed

    def alive(self, t):
        return self.radius(t) < self.rmax

    def draw(self, fx, t):
        r = self.radius(t)
        if r < 4:
            return
        k = max(0.0, 1.0 - (r - self.r0) / (self.rmax - self.r0))
        a = (k ** 1.4) * self.strength
        rect = pygame.Rect(int(self.cx - r), int(self.cy - r * self.squash),
                           int(2 * r), max(4, int(2 * r * self.squash)))
        for wd, mul in ((self.width * 6, 0.10), (self.width * 3, 0.28), (self.width, 1.0)):
            col = tuple(int(min(255, c * 255 * a * mul)) for c in self.color)
            pygame.draw.ellipse(fx, col, rect, max(1, int(wd)))


# ----------------------------------------------------------------------------
# Blueprint - static particle layout + parametric flower mathematics
# ----------------------------------------------------------------------------
def shape_uv(rng, m, vein_u0, p_out=0.50, p_mid=0.20):
    """Sample (u, v, kind) on an outline / midrib / vein pattern."""
    kind = rng.random(m)
    u = rng.random(m)
    v = np.zeros(m)
    sign = rng.choice([-1.0, 1.0], m)
    out = kind < p_out
    mid = (kind >= p_out) & (kind < p_out + p_mid)
    vein = ~(out | mid)
    v[out] = sign[out] * (1.0 + rng.normal(0, 0.035, out.sum()))
    v[mid] = rng.normal(0, 0.03, mid.sum())
    u0 = rng.choice(vein_u0, vein.sum())
    t = rng.random(vein.sum())
    u[vein] = u0 + 0.22 * t
    v[vein] = sign[vein] * t * 0.92
    k = np.where(out, 0, np.where(mid, 1, 2))
    return u, v, k


def width_fn(u):
    return np.sin(PI * np.clip(u, 0, 1) ** 0.8) ** 0.9


class Blueprint:
    # (petals, length, width, angle offset, share of particles, brightness)
    LAYERS = [
        (9, 205.0, 104.0, 0.00, 0.34, 1.00),
        (9, 165.0, 88.0, 0.349, 0.30, 0.95),
        (8, 120.0, 66.0, 0.20, 0.22, 0.95),
        (6, 72.0, 46.0, 0.50, 0.14, 1.00),
    ]

    def __init__(self, n, rng):
        self.n = n
        ns, nl, nc = int(n * 0.11), int(n * 0.13), int(n * 0.07)
        npet = n - ns - nl - nc
        self.i_stem = slice(0, ns)
        self.i_leaf = slice(ns, ns + nl)
        self.i_core = slice(ns + nl, ns + nl + nc)
        self.i_pet = slice(ns + nl + nc, n)
        self.order = np.zeros(n, np.float32)
        self.cr = np.zeros(n, np.float32)
        self.bri = np.zeros(n, np.float32)
        self.ph = rng.random(n).astype(np.float32) * TAU
        self._stem(rng, ns)
        self._leaves(rng, nl)
        self._core(rng, nc)
        self._petals(rng, npet)

    # -- stem --------------------------------------------------------------
    P = np.array([(CX, CY + 24.0), (CX - 60.0, CY + 150.0), (CX + 70.0, CY + 300.0), (CX + 6.0, 705.0)])

    @classmethod
    def bez(cls, s):
        u = 1 - s
        p0, p1, p2, p3 = cls.P
        return ((u ** 3)[:, None] * p0 + (3 * u * u * s)[:, None] * p1
                + (3 * u * s * s)[:, None] * p2 + (s ** 3)[:, None] * p3)

    @classmethod
    def dbez(cls, s):
        u = 1 - s
        p0, p1, p2, p3 = cls.P
        return (3 * (u * u)[:, None] * (p1 - p0) + 6 * (u * s)[:, None] * (p2 - p1)
                + 3 * (s * s)[:, None] * (p3 - p2))

    def _stem(self, rng, ns):
        s = rng.random(ns)
        pos = self.bez(s)
        d = self.dbez(s)
        d /= np.linalg.norm(d, axis=1)[:, None]
        nrm = np.stack([-d[:, 1], d[:, 0]], 1)
        off = rng.normal(0, 1.7, ns) * np.where(rng.random(ns) < 0.12, 4.0, 1.0)
        pos = pos + nrm * off[:, None]
        sl = self.i_stem
        self.stem_s = s.astype(np.float32)
        self.stem_x0 = pos[:, 0].astype(np.float32)
        self.stem_y0 = pos[:, 1].astype(np.float32)
        self.order[sl] = 0.02 + 0.38 * s
        self.cr[sl] = 0.72 + 0.28 * s
        self.bri[sl] = 0.55 * (0.6 + 0.4 * rng.random(ns))

    # -- leaves ------------------------------------------------------------
    def _leaves(self, rng, nl):
        specs = [(0.50, PI + 0.55, 118.0, 44.0, -0.30), (0.66, -0.55, 104.0, 40.0, 0.30)]
        counts = [nl // 2, nl - nl // 2]
        xs, ys, ss_, us = [], [], [], []
        for (sa, th, L, Wd, bend), m in zip(specs, counts):
            u, v, kind = shape_uv(rng, m, [0.18, 0.34, 0.50, 0.66])
            att = self.bez(np.array([sa]))[0]
            dx, dy = math.cos(th), math.sin(th)
            px, py = -dy, dx
            wu = width_fn(u)
            x = att[0] + dx * L * u + px * (v * Wd * 0.5 * wu) + px * bend * L * u * u
            y = att[1] + dy * L * u + py * (v * Wd * 0.5 * wu) + py * bend * L * u * u
            xs.append(x), ys.append(y), ss_.append(np.full(m, sa)), us.append(u)
        x = np.concatenate(xs)
        y = np.concatenate(ys)
        sl = self.i_leaf
        self.leaf_x0 = x.astype(np.float32)
        self.leaf_y0 = y.astype(np.float32)
        self.leaf_s = np.concatenate(ss_).astype(np.float32)
        self.leaf_u = np.concatenate(us).astype(np.float32)
        self.order[sl] = 0.38 + 0.18 * self.leaf_u
        self.cr[sl] = 0.62 + 0.36 * self.leaf_u
        self.bri[sl] = 0.7 * (0.65 + 0.35 * rng.random(nl))

    # -- core --------------------------------------------------------------
    def _core(self, rng, nc):
        a = rng.random(nc) * TAU
        ray = rng.random(nc) < 0.30
        r = np.where(ray, 14 + 62 * rng.random(nc), 46 * rng.random(nc) ** 1.7)
        sl = self.i_core
        self.core_dx = (np.cos(a) * r).astype(np.float32)
        self.core_dy = (np.sin(a) * r * 0.86).astype(np.float32)
        self.order[sl] = 0.30 + 0.2 * rng.random(nc)
        self.cr[sl] = np.clip(r / 130.0, 0, 1)
        self.bri[sl] = np.where(ray, 0.70, 0.85) * (0.75 + 0.25 * rng.random(nc))

    # -- petals ------------------------------------------------------------
    def _petals(self, rng, npet):
        shares = np.array([l[4] for l in self.LAYERS])
        counts = (shares / shares.sum() * npet).astype(int)
        counts[-1] += npet - counts.sum()
        lay, wr, Lk, Wk, curl, u, v, kind = [], [], [], [], [], [], [], []
        for li, ((np_, L, Wd, off, _, _), m) in enumerate(zip(self.LAYERS, counts)):
            k = rng.integers(0, np_, m)
            a_open = off + TAU * k / np_ + rng.normal(0, 0.012, m)
            w = (a_open + PI / 2 + PI) % TAU - PI                 # wrapped angle from "up"
            uu, vv, kk = shape_uv(rng, m, [0.12, 0.30, 0.48], p_out=0.62, p_mid=0.14)
            lay.append(np.full(m, li)), wr.append(w)
            Lk.append(np.full(m, L) * (1 + rng.normal(0, 0.03, m)))
            Wk.append(np.full(m, Wd))
            curl.append(np.where(k % 2 == 0, 1.0, -1.0) * 0.85)
            u.append(uu), v.append(vv), kind.append(kk)
        cat = np.concatenate
        self.p_lay = cat(lay).astype(np.int32)
        self.p_wr = cat(wr).astype(np.float32)
        self.p_L = cat(Lk).astype(np.float32)
        self.p_W = cat(Wk).astype(np.float32)
        self.p_curl = cat(curl).astype(np.float32)
        self.p_u = cat(u).astype(np.float32)
        self.p_v = cat(v).astype(np.float32)
        self.p_wu = width_fn(self.p_u).astype(np.float32)
        kind = cat(kind)
        sl = self.i_pet
        self.order[sl] = 0.50 + 0.07 * self.p_lay + 0.12 * rng.random(npet)
        self.cr[sl] = np.clip((30 + self.p_L * self.p_u) / 235.0, 0, 1) * 1.02
        self.bri[sl] = np.where(kind == 0, 1.0, np.where(kind == 1, 0.72, 0.55)) * (0.72 + 0.28 * rng.random(npet))

    # -- per-frame targets -------------------------------------------------
    @staticmethod
    def sway(s, t):
        return 8.0 * (1.0 - s) ** 1.5 * np.sin(0.7 * t - 0.8 * s)

    def targets(self, t, open_p):
        tx = np.empty(self.n, np.float32)
        ty = np.empty(self.n, np.float32)
        hx = CX + self.sway(0.0, t)
        hy = CY + 3.0 * math.sin(1.1 * t)

        sl = self.i_stem
        tx[sl] = self.stem_x0 + self.sway(self.stem_s, t) - 0.0
        ty[sl] = self.stem_y0 + 3.0 * np.sin(1.1 * t) * (1 - self.stem_s)

        sl = self.i_leaf
        flutter = 3.0 * np.sin(1.3 * t + self.ph[sl]) * self.leaf_u
        tx[sl] = self.leaf_x0 + self.sway(self.leaf_s, t) + flutter
        ty[sl] = self.leaf_y0 + 3.0 * math.sin(1.1 * t) * (1 - self.leaf_s) + 0.5 * flutter

        sl = self.i_core
        pulse = 1.0 + 0.06 * math.sin(2.4 * t) + 0.12 * float(ss(open_p))
        tx[sl] = hx + self.core_dx * pulse
        ty[sl] = hy + self.core_dy * pulse

        sl = self.i_pet
        lay = self.p_lay
        e_layer = ss((open_p - 0.10 * np.arange(len(self.LAYERS))) / 0.70)
        e = e_layer[lay].astype(np.float32)
        wob = 0.035 * np.sin(t * 0.9 + self.p_wr * 2.0 + lay) * e
        theta = -PI / 2 + self.p_wr * (0.09 + 0.91 * e) + wob
        lf = (0.55 + 0.45 * e) * (1.0 + 0.03 * np.sin(t * 1.3 + self.ph[sl]))
        wf = 0.42 + 0.58 * e
        r = (30.0 + 8.0 * e) + self.p_L * lf * self.p_u
        dx, dy = np.cos(theta), np.sin(theta)
        side = self.p_v * self.p_W * 0.5 * wf * self.p_wu
        side += self.p_curl * (self.p_u ** 2) * self.p_L * lf * 0.14 * e
        x = hx + dx * r - dy * side
        y = hy + dy * r + dx * side
        sq = 1.0 - 0.20 * float(ss(open_p))
        tx[sl] = x
        ty[sl] = hy + (y - hy) * sq
        return tx, ty


# ----------------------------------------------------------------------------
# Swarm - struct-of-arrays particle physics
# ----------------------------------------------------------------------------
K_FORM = 22.0


class Swarm:
    def __init__(self, n, seed=11):
        self.n = n
        self.rng = np.random.default_rng(seed)
        r = self.rng
        self.bp = Blueprint(n, r)
        u = r.random(n)
        self.gr = (235.0 * u ** 1.55 + 2.0).astype(np.float32)
        arm = r.integers(0, 2, n)
        self.ga0 = (arm * PI + self.gr * 0.021 + r.normal(0, 1, n) * (0.30 + self.gr / 420.0)).astype(np.float32)
        self.gz = r.normal(0, 3.0, n).astype(np.float32)
        self.cr_gal = (np.clip(self.gr / 235.0, 0, 1) ** 0.85).astype(np.float32)
        self.b_gal = ((0.30 + 0.70 * np.exp(-self.gr / 70.0)) * (0.6 + 0.4 * r.random(n))).astype(np.float32)
        self.ph = (r.random(n) * TAU).astype(np.float32)
        self.tw = (0.8 + 2.2 * r.random(n)).astype(np.float32)
        self.heat = np.zeros(n, np.float32)
        self.reset()

    def reset(self):
        r = self.rng
        ang = r.random(self.n) * TAU
        rad = 330.0 + 420.0 * r.random(self.n)
        self.x = (CX + np.cos(ang) * rad).astype(np.float32)
        self.y = (CY + np.sin(ang) * rad * 0.8).astype(np.float32)
        self.vx = np.zeros(self.n, np.float32)
        self.vy = np.zeros(self.n, np.float32)
        self.heat[:] = 0

    def galaxy_targets(self, t, scale=1.0):
        a = self.ga0 + t * (0.95 / (1.0 + self.gr / 55.0))
        gx = self.gr * np.cos(a) * scale
        gy = (self.gr * np.sin(a) * 0.50 + self.gz) * scale
        return CX + gx * CG - gy * SG, CY + 30.0 + gx * SG + gy * CG

    def explode(self):
        r = self.rng
        dx, dy = self.x - CX, self.y - CY
        d = np.hypot(dx, dy) + 1e-3
        ang = r.normal(0, 0.28, self.n)
        ca, sa = np.cos(ang), np.sin(ang)
        ux, uy = dx / d, dy / d
        ex, ey = ux * ca - uy * sa, ux * sa + uy * ca
        sp = 170.0 + 430.0 * r.random(self.n) ** 0.8 * (0.55 + 0.45 * np.exp(-d / 220.0))
        self.vx += (ex * sp).astype(np.float32)
        self.vy += (ey * sp * 0.92).astype(np.float32)
        self.heat[:] = 1.0

    def step(self, dt, t, form_p, open_p, exploded, t_explode):
        bp = self.bp
        w = ss((form_p - 0.75 * bp.order) / 0.25).astype(np.float32)
        gx, gy = self.galaxy_targets(t)
        fx, fy = bp.targets(t, open_p)
        tx = gx + (fx - gx) * w
        ty = gy + (fy - gy) * w
        if exploded:
            kg = 0.12 + 2.4 * float(ss((t - t_explode) / DISSOLVE_T))
        else:
            kg = 2.6
        k = kg + (K_FORM - kg) * w
        c = 2.0 * np.sqrt(k) * 0.5
        amp = 22.0 * (1.0 - w) + 1.4
        px, py = self.x, self.y
        nx = amp * (np.sin(py * 0.011 + t * 0.9 + self.ph) + 0.6 * np.sin(px * 0.017 - t * 0.6 + self.ph * 1.7))
        ny = amp * (np.sin(px * 0.010 - t * 0.8 + self.ph * 1.3) + 0.6 * np.sin(py * 0.015 + t * 0.7 - self.ph))
        shim = 0.7 * w
        tx = tx + shim * np.sin(t * 3.1 + self.ph)
        ty = ty + shim * np.cos(t * 2.7 + self.ph)
        self.vx += (k * (tx - px) - c * self.vx + nx) * dt
        self.vy += (k * (ty - py) - c * self.vy + ny) * dt
        damp = math.exp(-DRAG * dt)
        self.vx *= damp
        self.vy *= damp
        self.x += self.vx * dt
        self.y += self.vy * dt
        self.heat *= math.exp(-1.6 * dt)
        return w


# ----------------------------------------------------------------------------
# Director - timeline state machine
# ----------------------------------------------------------------------------
class Director:
    def __init__(self):
        self.reset()

    def reset(self):
        self.t = 0.0
        self.cycle = 0
        self.form_start = T_FORM
        self.bloom_start = T_BLOOM
        self.explode_t = T_BLOOM + HOLD
        self.reform_start = None
        self.last_explode = -99.0
        self.exploded = False
        self._form_done = False
        self._bloom_done = False

    @property
    def form_dur(self):
        return max(2.0, (self.bloom_start - self.form_start) * 0.85)

    def form_p(self):
        if self.exploded:
            return 0.0
        return float(ss((self.t - self.form_start) / self.form_dur))

    def open_p(self):
        if self.exploded:
            return 0.0
        return float(ss((self.t - self.bloom_start) / OPEN_DUR))

    def update(self, dt):
        self.t += dt
        t = self.t
        ev = []
        if not self.exploded:
            if not self._form_done and t >= self.form_start + self.form_dur:
                self._form_done = True
                ev.append("form_done")
            if not self._bloom_done and t >= self.bloom_start:
                self._bloom_done = True
                ev.append("bloom")
            if t >= self.explode_t:
                self.exploded = True
                self.last_explode = t
                self.reform_start = t + DISSOLVE_T
                ev.append("explode")
        elif t >= self.reform_start:
            self.cycle += 1
            self.exploded = False
            self.form_start = t
            self.bloom_start = t + REFORM_BLOOM_DELAY
            self.explode_t = self.bloom_start + HOLD
            self._form_done = self._bloom_done = False
            ev.append("reform")
        return ev


# ----------------------------------------------------------------------------
# PostFX - half-res trail buffer, bloom pyramid, glow sprites
# ----------------------------------------------------------------------------
def make_glow(size=256):
    ax = np.linspace(-1, 1, size, dtype=np.float32)
    xx, yy = np.meshgrid(ax, ax, indexing="ij")
    d = np.sqrt(xx * xx + yy * yy)
    a = np.exp(-(d * 2.4) ** 2) * 0.85 + np.exp(-(d * 4.5) ** 2) * 0.6
    a = np.clip(a * np.clip(1.0 - d, 0, 1) ** 0.5, 0, 1)
    g = (a * 255).astype(np.uint8)
    return pygame.surfarray.make_surface(np.dstack([g, g, g]))


class PostFX:
    def __init__(self):
        self.trail = np.zeros((3, LW * LH), np.float32)
        self.low = pygame.Surface((LW, LH)).convert()
        self.fx = pygame.Surface((W, H)).convert()
        self.glow = make_glow()

    def fade(self, decay):
        self.trail *= decay

    def splat(self, xs, ys, cols, wts):
        fx = xs * 0.5 - 0.5
        fy = ys * 0.5 - 0.5
        ix = np.floor(fx).astype(np.int32)
        iy = np.floor(fy).astype(np.int32)
        ok = (ix >= 0) & (ix < LW - 1) & (iy >= 0) & (iy < LH - 1)
        ix, iy = ix[ok], iy[ok]
        ax, ay = fx[ok] - ix, fy[ok] - iy
        ww = wts[ok]
        cols = cols[ok]
        base = ix * LH + iy
        idx = np.concatenate((base, base + LH, base + 1, base + LH + 1))
        w4 = np.concatenate(((1 - ax) * (1 - ay) * ww, ax * (1 - ay) * ww,
                             (1 - ax) * ay * ww, ax * ay * ww))
        for c in range(3):
            vals = w4 * np.tile(cols[:, c], 4)
            self.trail[c] += np.bincount(idx, weights=vals, minlength=LW * LH)

    def compose(self, screen, quality):
        arr = np.minimum(self.trail * 255.0, 255.0).astype(np.uint8)
        arr = arr.reshape(3, LW, LH).transpose(1, 2, 0)
        pygame.surfarray.blit_array(self.low, arr)
        big = pygame.transform.smoothscale(self.low, (W, H))
        screen.blit(big, (0, 0), special_flags=pygame.BLEND_RGB_ADD)
        if quality <= 0:
            return
        levels = ((2, 0.36), (4, 0.36), (8, 0.42))[: 3 if quality >= 2 else 2]
        prev = self.low
        for div, gain in levels:
            small = pygame.transform.smoothscale(prev, (max(2, LW // div), max(2, LH // div)))
            prev = small
            tint = small.copy()
            g = int(255 * gain)
            tint.fill((g, g, g), special_flags=pygame.BLEND_RGB_MULT)
            up = pygame.transform.smoothscale(tint, (W, H))
            screen.blit(up, (0, 0), special_flags=pygame.BLEND_RGB_ADD)

    def draw_glow(self, screen, cx, cy, diameter, color, intensity):
        d = int(diameter)
        if d < 4 or intensity <= 0.01:
            return
        spr = pygame.transform.smoothscale(self.glow, (d, d))
        m = tuple(int(255 * min(1.0, c * intensity)) for c in color)
        spr.fill(m, special_flags=pygame.BLEND_RGB_MULT)
        screen.blit(spr, (int(cx - d / 2), int(cy - d / 2)), special_flags=pygame.BLEND_RGB_ADD)

    def draw_rings(self, screen, waves, t):
        if not waves:
            return
        self.fx.fill((0, 0, 0))
        for wv in waves:
            wv.draw(self.fx, t)
        screen.blit(self.fx, (0, 0), special_flags=pygame.BLEND_RGB_ADD)


def draw_points(screen, xs, ys, cols):
    ok = (xs >= 0) & (xs < W) & (ys >= 0) & (ys < H)
    xs, ys, cols = xs[ok], ys[ok], cols[ok]
    arr = pygame.surfarray.pixels3d(screen)
    cur = arr[xs, ys].astype(np.int16) + cols
    np.minimum(cur, 255, out=cur)
    arr[xs, ys] = cur.astype(np.uint8)
    del arr


# ----------------------------------------------------------------------------
# Scene
# ----------------------------------------------------------------------------
def spaced_text(font, text, spacing, color):
    glyphs = [font.render(ch, True, color) for ch in text]
    width = sum(g.get_width() for g in glyphs) + spacing * (len(text) - 1)
    surf = pygame.Surface((width, font.get_height()), pygame.SRCALPHA)
    x = 0
    for g in glyphs:
        surf.blit(g, (x, 0))
        x += g.get_width() + spacing
    return surf


def get_font(size, bold=False):
    try:
        return pygame.font.SysFont("segoeui,calibri,helveticaneue,helvetica,arial,dejavusans", size, bold=bold)
    except Exception:
        return pygame.font.Font(None, size)


class Scene:
    def __init__(self, lite=False):
        self.lite = lite
        self.n = N_LITE if lite else N_FULL
        self.max_quality = 1 if lite else 2
        self.quality = self.max_quality
        self.backdrop = Backdrop()
        self.stars = StarField(150 if lite else 260)
        self.dust = DustField(18 if lite else 34)
        self.swarm = Swarm(self.n)
        self.palette = Palette()
        self.director = Director()
        self.post = PostFX()
        self.waves = []
        self.flash = 0.0
        self.toast = ("", -9.0)
        self.w = np.zeros(self.n, np.float32)
        self._slow = 0.0
        self._fast = 0.0
        self._ema = 1.0 / FPS
        self._lock_up = 0.0
        self.title = spaced_text(get_font(58), "COSMIC BLOOM", 16, (235, 240, 255))
        self.subtitle = spaced_text(get_font(15), "WHERE PARTICLES BECOME MAGIC", 6, (150, 165, 200))

    # -- control ----------------------------------------------------------
    def restart(self):
        self.director.reset()
        self.swarm.reset()
        self.palette = Palette()
        self.waves.clear()
        self.post.trail[:] = 0
        self.flash = 0.0

    def next_palette(self):
        self.palette.change(self.director.t)
        self.toast = (self.palette.name, self.director.t)

    # -- simulation -------------------------------------------------------
    def update(self, dt):
        d = self.director
        t0 = d.t
        for ev in d.update(dt):
            t = d.t
            if ev == "palette":
                self.palette.change(t)
            elif ev == "form_done":
                self.waves.append(ShockWave(t, 110.0, 150.0, self.palette.tint(0.5, t),
                                            squash=0.7, width=2, strength=0.8, cy=CY - 30, r0=10))
            elif ev == "bloom":
                self.waves.append(ShockWave(t, 230.0, 470.0, self.palette.tint(0.55, t),
                                            squash=0.78, width=3, strength=0.9))
                self.flash = max(self.flash, 0.18)
            elif ev == "explode":
                self.palette.change(t)
                self.swarm.explode()
                self.waves.append(ShockWave(t, 720.0, 560.0, (1.0, 1.0, 1.0), width=4, strength=1.0))
                self.waves.append(ShockWave(t, 380.0, 520.0, self.palette.tint(0.6, t),
                                            width=3, strength=0.8))
                self.flash = 1.0
        t = d.t
        self.w = self.swarm.step(dt, t, d.form_p(), d.open_p(), d.exploded, d.explode_t)
        self.stars.update(dt)
        self.dust.update(dt, t)
        self.waves = [wv for wv in self.waves if wv.alive(t)]
        self.flash *= math.exp(-4.5 * dt)

    # -- adaptive quality ---------------------------------------------------
    def adapt(self, frame_dt):
        self._ema = 0.93 * self._ema + 0.07 * frame_dt
        budget = 1.0 / FPS
        if self._ema > budget * 1.25:
            self._slow += frame_dt
            self._fast = 0.0
        elif self._ema < budget * 1.06:
            self._fast += frame_dt
            self._slow = 0.0
        else:
            self._slow = self._fast = 0.0
        self._lock_up = max(0.0, self._lock_up - frame_dt)
        if self._slow > 1.5 and self.quality > 0:
            self.quality -= 1
            self._slow = 0.0
            self._lock_up = 20.0
        elif self._fast > 6.0 and self._lock_up <= 0 and self.quality < self.max_quality:
            self.quality += 1
            self._fast = 0.0

    # -- rendering ----------------------------------------------------------
    def draw(self, screen, dt):
        d, sw, bp, post = self.director, self.swarm, self.swarm.bp, self.post
        t = d.t
        q = self.quality
        dtc = max(1e-4, min(dt, 1 / 30))
        appear = float(ss(t / 2.5)) if d.cycle == 0 else 1.0

        self.backdrop.draw(screen)
        if q >= 1:
            self.dust.draw(screen)

        # per-particle colour & brightness
        w = self.w
        cr = sw.cr_gal + (bp.cr - sw.cr_gal) * w
        b = sw.b_gal + (bp.bri - sw.b_gal) * w
        b = b * (0.78 + 0.22 * np.sin(t * sw.tw + sw.ph)) * appear
        col = self.palette.colors(cr, t)
        speed = np.hypot(sw.vx, sw.vy)
        heat = np.maximum(sw.heat, np.clip(speed / 650.0, 0, 1)) * 0.85
        col = col + (1.0 - col) * heat[:, None]

        # soft layer (half-res trail buffer, streak sub-samples)
        blast = math.exp(-(t - d.last_explode) / 1.0)
        decay = (0.80 + 0.12 * blast) ** (dtc * 60.0)
        post.fade(decay)
        S = 3 if q >= 2 else (2 if q == 1 else 1)
        xs, ys, cs, ws = [], [], [], []
        for j in range(S):
            f = j / S
            xs.append(sw.x - sw.vx * dtc * f)
            ys.append(sw.y - sw.vy * dtc * f)
            ws.append(b * (LO_GAIN * 0.19 / S ** 0.6))
            cs.append(col)
        post.splat(np.concatenate(xs), np.concatenate(ys), np.concatenate(cs), np.concatenate(ws))
        post.compose(screen, q)

        # core glow
        fp = d.form_p()
        op = d.open_p()
        core_i = 0.20 + 0.55 * float(ss(fp)) + 0.25 * float(ss(op))
        core_i *= appear
        hx = CX + Blueprint.sway(0.0, t)
        hy = CY + 3.0 * math.sin(1.1 * t) + (30.0 * (1.0 - float(ss(fp))))
        c_in = self.palette.tint(0.05, t)
        c_mid = self.palette.tint(0.35, t)
        post.draw_glow(screen, hx, hy, 500, c_mid, 0.16 * core_i)
        post.draw_glow(screen, hx, hy, 170, c_in, 0.42 * core_i + 0.20 * self.flash)
        post.draw_glow(screen, hx, hy, 54, (1, 1, 1), 0.42 * core_i + 0.25 * self.flash)

        # shockwave rings
        post.draw_rings(screen, self.waves, t)

        # crisp layer + stars
        sx = sw.x.astype(np.int32)
        sy = sw.y.astype(np.int32)
        crisp = (col * (b * CR_GAIN * 255.0)[:, None]).astype(np.int16)
        draw_points(screen, sx, sy, crisp)
        stx, sty, stc = self.stars.points(t, 1.0 if not d.exploded else 1.0 + 0.5 * blast)
        draw_points(screen, stx, sty, stc)

        # flash
        if self.flash > 0.02:
            v = int(255 * min(1.0, self.flash) * 0.14)
            screen.fill((v, v, v), special_flags=pygame.BLEND_RGB_ADD)

        # title card
        if d.cycle == 0:
            ta = float(ss((t - 0.3) / 1.2)) * (1.0 - float(ss((t - 3.6) / 1.4)))
            if ta > 0.01:
                self.title.set_alpha(int(255 * ta))
                self.subtitle.set_alpha(int(255 * float(ss((t - 0.7) / 1.2)) * (1.0 - float(ss((t - 3.6) / 1.4)))))
                screen.blit(self.title, ((W - self.title.get_width()) // 2, int(H * 0.60)))
                screen.blit(self.subtitle, ((W - self.subtitle.get_width()) // 2, int(H * 0.60) + 78))

        self.backdrop.finish(screen)

        # palette toast
        name, t_on = self.toast
        if name and t - t_on < 2.4:
            a = 1.0 - float(ss((t - t_on - 1.6) / 0.8))
            s = spaced_text(get_font(16), name, 4, (210, 220, 245))
            s.set_alpha(int(200 * a))
            screen.blit(s, ((W - s.get_width()) // 2, H - 44))


# ----------------------------------------------------------------------------
# App
# ----------------------------------------------------------------------------
def main():
    args = sys.argv[1:]
    lite = "--lite" in args
    speed = DEFAULT_SPEED
    if "--speed" in args:
        try:
            speed = float(args[args.index("--speed") + 1])
        except (IndexError, ValueError):
            pass

    pygame.init()
    screen = pygame.display.set_mode((W, H), pygame.SCALED | pygame.RESIZABLE)
    pygame.display.set_caption("COSMIC BLOOM - A Particle Universe Experience")
    clock = pygame.time.Clock()
    scene = Scene(lite=lite)
    paused = False

    while True:
        frame_dt = min(clock.tick(FPS) / 1000.0, 0.1)
        for e in pygame.event.get():
            if e.type == pygame.QUIT:
                pygame.quit()
                return
            if e.type == pygame.KEYDOWN:
                if e.key == pygame.K_ESCAPE:
                    pygame.quit()
                    return
                elif e.key == pygame.K_SPACE:
                    paused = not paused
                elif e.key == pygame.K_r:
                    scene.restart()
                elif e.key == pygame.K_c:
                    scene.next_palette()
                elif e.key in (pygame.K_f, pygame.K_F11):
                    pygame.display.toggle_fullscreen()
        dt = min(frame_dt, 1 / 20) * speed
        if not paused:
            scene.update(dt)
        scene.adapt(frame_dt)
        scene.draw(screen, 0.0 if paused else dt)
        pygame.display.flip()


if __name__ == "__main__":
    main()
