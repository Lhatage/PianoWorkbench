"""Synchronized score, photographic RGBA bloom concert piano waterfall, and transport."""
from bisect import bisect_right
import math
import random
import time
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageDraw, ImageFilter, ImageTk
import pymupdf as fitz

from keyboard import BLACK
from motion import lerp_color
from paper_style import BODY, DESK, MEDIUM, SERIF, paper_image
from playback import Playlist, WavePlayer

HAND = {'L': '#f6b863', 'R': '#54ebd3'}
HAND_RGB = {'L': (246, 184, 99), 'R': (84, 235, 211)}
HAND_DEEP = {'L': '#b8681d', 'R': '#0e8577'}
HAND_SPEC = {'L': '#ffe5ba', 'R': '#c2fcf2'}
HAND_CORE = {'L': '#fff7e6', 'R': '#edfffc'}
HAND_SUSTAIN = {'L': '#ad936e', 'R': '#699b91'}
INK = {'L': '#b05c09', 'R': '#087b70'}

BG_MID = '#0b181b'
BG_BOT = '#142c30'
HORIZON = 3.2


def clock(seconds):
    m, s = divmod(max(0, int(seconds)), 60)
    return f'{m}:{s:02d}'


class Roll(tk.Canvas):
    """Concert-grade piano waterfall powered by cached RGBA Gaussian-bloom sprites."""

    def __init__(self, parent):
        super().__init__(parent, bg=BG_MID, highlightthickness=0, width=450, height=320)
        self.size = None
        self.bottom = 260.0
        self.keys = {}
        self.key_items = {}
        self.key_bevels = {}
        self.key_colors = {}
        self._bg_photo = None
        self._sprites = {}
        self.fx_mode = '绚丽'  # '绚丽' or '柔和'

        # Real-time particle & light-FX physics
        self._sparks = []      # [x, y, vx, vy, size_idx, age, max_age, hand, wobble]
        self._rings = []       # [cx, cy, max_r, age, max_age, hand]
        self._flashes = []     # [cx, age, max_age, hand]
        self._prev_active = set()
        self._last_t = None
        self._last_wall = time.monotonic()
        self._pedal_glow = 0.0
        self._rng = random.Random(2026)

    def has_active_fx(self):
        return bool(self._sparks or self._rings or self._flashes or self._pedal_glow > 0.03)

    def _build_sprites(self, w, bottom, white_w):
        """Pre-render true RGBA alpha-feathered concert bloom, spotlight beams, flares, and bokeh sparks (<5ms)."""
        sprites = {}

        # 1. Pedal Sustain Aurora Mist (render small & upscale smoothly in <1ms)
        aurora_h = max(44, min(96, int(bottom * 0.16)))
        aw, ah = 96, 32
        aurora = Image.new('RGBA', (aw, ah), (0, 0, 0, 0))
        apx = aurora.load()
        for y in range(ah):
            u = y / max(1, ah - 1)
            alpha = int(124 * (u ** 2.2))
            r = int(42 + 48 * u)
            g = int(170 + 75 * u)
            b = int(154 + 68 * u)
            for x in range(aw):
                wave = 0.80 + 0.20 * math.sin(x * 0.35)
                apx[x, y] = (r, g, b, min(255, int(alpha * wave)))
        aurora = aurora.resize((w, aurora_h), Image.Resampling.BILINEAR)
        sprites['aurora'] = ImageTk.PhotoImage(aurora, master=self)

        # 2. Per-hand RGBA Concert Bloom Sprites (Spotlight Beam, Lens-Flare Star, Bokeh Sparks)
        beam_w = max(44, min(104, int(white_w * 3.8)))
        beam_h = max(140, min(330, int(bottom * 0.45)))

        flare_w = max(84, min(176, int(white_w * 6.8)))
        flare_h = max(48, min(92, int(white_w * 3.6)))

        for hand, (cr, cg, cb) in HAND_RGB.items():
            # --- Vertical Feathered Spotlight Beam (render at 32x64, smooth bilinear upscale in <1ms!) ---
            bw, bh = 32, 64
            beam_small = Image.new('RGBA', (bw, bh), (0, 0, 0, 0))
            bpx = beam_small.load()
            mid_x = (bw - 1) * 0.5
            for y in range(bh):
                uy = y / max(1, bh - 1)
                vert = uy ** 1.85
                sx = 5.4 * (0.68 + 0.65 * uy)
                for x in range(bw):
                    dx = (x - mid_x) / sx
                    horiz = math.exp(-0.5 * dx * dx)
                    a = int(152 * vert * horiz)
                    if a > 1:
                        hot = (vert ** 2) * (horiz ** 2)
                        rr = min(255, int(cr + (255 - cr) * hot * 0.60))
                        gg = min(255, int(cg + (255 - cg) * hot * 0.60))
                        bb = min(255, int(cb + (255 - cb) * hot * 0.60))
                        bpx[x, y] = (rr, gg, bb, a)
            beam = beam_small.resize((beam_w, beam_h), Image.Resampling.BILINEAR)
            sprites[('beam', hand)] = ImageTk.PhotoImage(beam, master=self)

            # Brighter onset flash beam
            flash_h = int(beam_h * 1.22)
            flash_img = beam_small.resize((beam_w, flash_h), Image.Resampling.BILINEAR)
            r_ch, g_ch, b_ch, a_ch = flash_img.split()
            a_ch = a_ch.point(lambda v: min(255, int(v * 1.48)))
            sprites[('flash', hand)] = ImageTk.PhotoImage(
                Image.merge('RGBA', (r_ch, g_ch, b_ch, a_ch)), master=self
            )

            # --- Anamorphic Concert Strike Lens-Flare + Radial Halo ---
            flare = Image.new('RGBA', (flare_w, flare_h), (0, 0, 0, 0))
            fdraw = ImageDraw.Draw(flare)
            fcx, fcy = flare_w / 2.0, flare_h / 2.0
            fdraw.ellipse((flare_w * 0.12, flare_h * 0.08, flare_w * 0.88, flare_h * 0.92),
                          fill=(cr, cg, cb, 165))
            fdraw.ellipse((4, fcy - 5.0, flare_w - 4, fcy + 5.0),
                          fill=(min(255, cr + 60), min(255, cg + 60), min(255, cb + 60), 225))
            fdraw.ellipse((fcx - 4.0, 4, fcx + 4.0, flare_h - 4),
                          fill=(min(255, cr + 50), min(255, cg + 50), min(255, cb + 50), 160))
            flare = flare.filter(ImageFilter.GaussianBlur(radius=max(3.8, flare_h * 0.11)))
            core_draw = ImageDraw.Draw(flare)
            core_draw.ellipse((fcx - white_w * 0.58, fcy - 4.8, fcx + white_w * 0.58, fcy + 4.8),
                              fill=(255, 253, 246, 242))
            core_draw.line((flare_w * 0.14, fcy, flare_w * 0.86, fcy),
                           fill=(255, 255, 252, 200), width=2)
            sprites[('flare', hand)] = ImageTk.PhotoImage(flare, master=self)

            soft_flare = flare.resize((int(flare_w * 0.65), int(flare_h * 0.65)), Image.Resampling.LANCZOS)
            r_c, g_c, b_c, a_c = soft_flare.split()
            a_c = a_c.point(lambda v: int(v * 0.62))
            sprites[('soft_flare', hand)] = ImageTk.PhotoImage(
                Image.merge('RGBA', (r_c, g_c, b_c, a_c)), master=self
            )

            # --- Glowing Bokeh Firefly & Diamond Star Sparks (5 alpha/size tiers) ---
            spark_tiers = []
            for sz, alpha_scale, star in (
                (24, 1.00, True),
                (19, 0.90, False),
                (15, 0.74, True),
                (11, 0.54, False),
                (8, 0.36, False),
            ):
                sp = Image.new('RGBA', (sz, sz), (0, 0, 0, 0))
                sdraw = ImageDraw.Draw(sp)
                c = sz / 2.0
                sdraw.ellipse((2, 2, sz - 2, sz - 2), fill=(cr, cg, cb, int(210 * alpha_scale)))
                sp = sp.filter(ImageFilter.GaussianBlur(radius=max(1.6, sz * 0.16)))
                cdraw = ImageDraw.Draw(sp)
                if star:
                    cdraw.line((c, 2, c, sz - 2), fill=(255, 255, 250, int(220 * alpha_scale)), width=1)
                    cdraw.line((2, c, sz - 2, c), fill=(255, 255, 250, int(220 * alpha_scale)), width=1)
                core_r = max(1.4, sz * 0.15)
                cdraw.ellipse((c - core_r, c - core_r, c + core_r, c + core_r),
                              fill=(255, 255, 252, int(252 * alpha_scale)))
                spark_tiers.append(ImageTk.PhotoImage(sp, master=self))
            sprites[('sparks', hand)] = spark_tiers

        return sprites

    def _build_backdrop(self, w, h, bottom):
        """Pre-render deep emerald-midnight concert stage gradient in <2ms via bilinear upscale."""
        gw, gh = 96, 72
        bh = max(1, int(gh * (bottom / max(1, h))))
        small = Image.new('RGB', (gw, gh), BG_MID)
        px = small.load()
        mid_x = (gw - 1) * 0.5
        inv_w2 = 1.0 / max(1.0, (gw * 0.62) ** 2)
        for y in range(min(gh, bh + 1)):
            u = y / bh
            r0 = 6.0 + 13.0 * (u ** 1.7)
            g0 = 13.0 + 30.0 * (u ** 1.6)
            b0 = 16.0 + 32.0 * (u ** 1.6)
            mist = max(0.0, (u - 0.72) / 0.28) ** 2.2
            for x in range(gw):
                dx = x - mid_x
                vignette = math.exp(-dx * dx * inv_w2)
                r = min(255, int(r0 + (5.0 + 14.0 * mist) * vignette))
                g = min(255, int(g0 + (12.0 + 34.0 * mist) * vignette))
                b = min(255, int(b0 + (13.0 + 32.0 * mist) * vignette))
                px[x, y] = (r, g, b)
        for y in range(bh + 1, gh):
            for x in range(gw):
                px[x, y] = (12, 22, 24)

        img = small.resize((w, h), Image.Resampling.BILINEAR)
        draw = ImageDraw.Draw(img)
        for frac in (0.20, 0.40, 0.60, 0.80):
            gy = int(bottom * frac)
            draw.line((0, gy, w, gy), fill=(18, 36, 40), width=1)
        return ImageTk.PhotoImage(img, master=self)

    def layout(self, w, h):
        self.delete('all')
        self.key_colors.clear()
        self.key_items.clear()
        self.key_bevels.clear()
        self.bottom = h - min(86, max(48, h * 0.165))
        white = w / 52.0
        self._bg_photo = self._build_backdrop(w, h, self.bottom)
        self._sprites = self._build_sprites(w, self.bottom, white)
        self.create_image(0, 0, anchor='nw', image=self._bg_photo, tags='backdrop')

        index = 0
        self.keys = {}
        for p in range(21, 109):
            if p % 12 in BLACK:
                x = index * white
                left, right = x - 0.31 * white, x + 0.31 * white
            else:
                left, right = index * white, (index + 1) * white
                index += 1
            self.keys[p] = (left, right)
            if p % 12 == 0:
                self.create_line(left, 0, left, self.bottom, fill='#213b40', width=1, tags='grid')
            elif p % 12 == 5:
                self.create_line(left, 0, left, self.bottom, fill='#14272b', width=1, tags='grid')

        # Sculpted 3D Piano Keyboard
        kh = h - self.bottom
        for sharp in (False, True):
            for p, (a, b) in self.keys.items():
                if (p % 12 in BLACK) != sharp:
                    continue
                if not sharp:
                    end = h
                    color = '#f2f3ec'
                    item = self.create_rectangle(
                        a, self.bottom + 2, b, end,
                        fill=color, outline='#172729', width=1, tags='keys',
                    )
                    bevel = self.create_rectangle(
                        a + 1, end - max(5, kh * 0.09), b - 1, end - 1,
                        fill='#d6dad0', outline='', tags='keys',
                    )
                    self.key_items[p] = item
                    self.key_bevels[p] = bevel
                    self.key_colors[p] = color
                    if p % 12 == 0 and white > 7:
                        self.create_text(
                            (a + b) / 2, h - max(9, kh * 0.15),
                            text='C' + str(p // 12 - 1),
                            fill='#4d605a', font=('Segoe UI', 7), tags='keys',
                        )
                else:
                    end = self.bottom + kh * 0.62
                    color = '#1b282b'
                    self.create_rectangle(
                        a + 1.5, self.bottom + 2, b + 1.9, end + 2.5,
                        fill='#c7cdc1', outline='', tags='keys',
                    )
                    item = self.create_rectangle(
                        a, self.bottom + 2, b, end,
                        fill=color, outline='#0c1416', width=1, tags='keys',
                    )
                    bevel = self.create_rectangle(
                        a + 1.4, self.bottom + 4, b - 1.4, end - max(4, (end - self.bottom) * 0.16),
                        fill='#2d4045', outline='', tags='keys',
                    )
                    self.key_items[p] = item
                    self.key_bevels[p] = bevel
                    self.key_colors[p] = color

        # Luminous emerald-mint strike horizon line
        self.create_line(0, self.bottom - 1, w, self.bottom - 1, fill='#27675f', width=3, tags='horizon')
        self.create_line(0, self.bottom, w, self.bottom, fill='#88f0de', width=2, tags='horizon')
        self.create_line(0, self.bottom + 1.8, w, self.bottom + 1.8, fill='#0f1e20', width=2, tags='horizon')

    def _spawn_strike_fx(self, x1, x2, hand):
        cx = (x1 + x2) * 0.5
        kw = max(6.0, x2 - x1)
        self._flashes.append([cx, 0.0, 0.38, hand])
        self._rings.append([cx, self.bottom, max(24.0, kw * 2.6), 0.0, 0.42, hand])
        if self.fx_mode == '绚丽':
            self._rings.append([cx, self.bottom, max(14.0, kw * 1.5), 0.0, 0.24, hand])
            for _ in range(11):
                angle = self._rng.uniform(-math.pi * 0.90, -math.pi * 0.10)
                speed = self._rng.uniform(52.0, 195.0)
                vx = math.cos(angle) * speed * 0.62 + self._rng.uniform(-22, 22)
                vy = math.sin(angle) * speed
                size_idx = self._rng.choice((0, 1, 1, 2, 2, 3))
                max_age = self._rng.uniform(0.42, 0.92)
                wobble = self._rng.uniform(0.0, 6.28)
                self._sparks.append([
                    cx + self._rng.uniform(-kw * 0.45, kw * 0.45),
                    self.bottom - self._rng.uniform(1.0, 6.0),
                    vx, vy, size_idx, 0.0, max_age, hand, wobble,
                ])
        if len(self._sparks) > 220:
            self._sparks = self._sparks[-220:]
        if len(self._rings) > 36:
            self._rings = self._rings[-36:]
        if len(self._flashes) > 32:
            self._flashes = self._flashes[-32:]

    def _step_fx(self, dt, pedal_down):
        target_pedal = 1.0 if pedal_down else 0.0
        self._pedal_glow += (target_pedal - self._pedal_glow) * min(1.0, dt * 8.0)

        alive_sparks = []
        for sp in self._sparks:
            sp[5] += dt
            if sp[5] < sp[6]:
                sp[0] += (sp[2] + math.sin(sp[5] * 8.5 + sp[8]) * 18.0) * dt
                sp[1] += sp[3] * dt
                sp[2] *= (1.0 - min(0.8, dt * 1.7))
                sp[3] = sp[3] * (1.0 - min(0.8, dt * 1.25)) + 34.0 * dt
                alive_sparks.append(sp)
        self._sparks = alive_sparks

        alive_rings = []
        for rg in self._rings:
            rg[3] += dt
            if rg[3] < rg[4]:
                alive_rings.append(rg)
        self._rings = alive_rings

        alive_flashes = []
        for fl in self._flashes:
            fl[1] += dt
            if fl[1] < fl[2]:
                alive_flashes.append(fl)
        self._flashes = alive_flashes

    def draw(self, t, notes, pedal_down=False):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 3 or h < 3:
            return
        if self.size != (w, h):
            self.size = (w, h)
            self.layout(w, h)

        now = time.monotonic()
        dt = min(0.06, max(0.008, now - self._last_wall))
        self._last_wall = now
        if self._last_t is not None and abs(t - self._last_t) > 0.65:
            self._sparks.clear()
            self._rings.clear()
            self._flashes.clear()
            self._prev_active.clear()
        self._last_t = t

        self._step_fx(dt, pedal_down)
        self.delete('moving')

        vivid = self.fx_mode == '绚丽'
        scale = self.bottom / HORIZON
        key_state = {}
        active_now = {}

        # 1. Detect active notes & spawn kinetic strike bursts
        for n in notes:
            if n.pitch not in self.keys:
                continue
            if n.start <= t < n.end:
                key_state[n.pitch] = (2, n.hand)
                active_now[(n.pitch, n.start)] = n
                if (n.pitch, n.start) not in self._prev_active:
                    x1, x2 = self.keys[n.pitch]
                    self._spawn_strike_fx(x1, x2, n.hand)
            elif n.start <= t < n.damp and n.pitch not in key_state:
                key_state[n.pitch] = (1, n.hand)
        self._prev_active = set(active_now.keys())

        # 2. Feathered RGBA Pedal Sustain Aurora Mist
        if self._pedal_glow > 0.08 and 'aurora' in self._sprites:
            self.create_image(0, self.bottom, anchor='sw', image=self._sprites['aurora'], tags='moving')

        # 3. True Alpha-Blended Vertical Spotlight Beams (behind falling notes!)
        if vivid:
            drawn_flash_x = set()
            for fl_cx, age, max_age, hand in self._flashes:
                if age < max_age * 0.55:
                    bucket = round(fl_cx / 6)
                    if bucket not in drawn_flash_x:
                        drawn_flash_x.add(bucket)
                        self.create_image(fl_cx, self.bottom, anchor='s',
                                          image=self._sprites[('flash', hand)], tags='moving')
            for (_, _), n in active_now.items():
                x1, x2 = self.keys[n.pitch]
                cx = (x1 + x2) * 0.5
                self.create_image(cx, self.bottom, anchor='s',
                                  image=self._sprites[('beam', n.hand)], tags='moving')

        # 4. Liquid-Crystal Beveled Falling Note Bars
        for n in notes:
            if n.pitch not in self.keys:
                continue
            if n.end > t and n.start <= t + HORIZON:
                x1, x2 = self.keys[n.pitch]
                y2 = self.bottom - max(n.start - t, 0.0) * scale
                y1 = max(0.0, min(self.bottom - (n.end - t) * scale, y2 - 2.6))
                if n.next_attack is not None:
                    gap = min(3.2, max(0.0, n.next_attack - n.start) * scale * 0.35)
                    y1 = max(y1, self.bottom - (n.next_attack - t) * scale + gap)
                if y2 <= y1:
                    continue

                hand = n.hand
                bx1, bx2 = x1 + 0.7, x2 - 0.7
                bar_w = max(2.0, bx2 - bx1)
                bar_h = y2 - y1
                approaching = max(0.0, 1.0 - max(0.0, n.start - t) / 0.34)

                # Main crystal body + crisp beveled edge
                body_c = lerp_color(HAND[hand], HAND_SPEC[hand], approaching * 0.32)
                self.create_rectangle(bx1, y1, bx2, y2, fill=body_c, outline=HAND_DEEP[hand], width=1, tags='moving')

                # Glossy left specular highlight strip
                if bar_w >= 4.5 and bar_h >= 6.0:
                    spec_w = max(1.4, min(3.4, bar_w * 0.25))
                    self.create_rectangle(
                        bx1 + 1.2, y1 + 1.5, bx1 + 1.2 + spec_w, y2 - 1.5,
                        fill=HAND_SPEC[hand], outline='', tags='moving',
                    )
                # Subtle right edge inner shadow for cylindrical 3D depth
                if bar_w >= 7.0 and bar_h >= 8.0:
                    self.create_rectangle(
                        bx2 - 2.0, y1 + 2.0, bx2 - 0.8, y2 - 2.0,
                        fill=HAND_DEEP[hand], outline='', tags='moving',
                    )
                # Luminous top bevel & incandescent leading impact edge
                if bar_h >= 5.0:
                    self.create_rectangle(bx1 + 1.0, y1 + 1.0, bx2 - 1.0, min(y2, y1 + 2.8),
                                          fill=HAND_SPEC[hand], outline='', tags='moving')
                    cap_h = min(5.0, bar_h * 0.30)
                    cap_c = HAND_CORE[hand] if approaching > 0.28 else HAND_SPEC[hand]
                    self.create_rectangle(bx1 + 0.8, y2 - cap_h, bx2 - 0.8, y2,
                                          fill=cap_c, outline='', tags='moving')

        # 5. Expanding Concert Shockwave Ripples
        for cx, cy, max_r, age, max_age, hand in self._rings:
            u = age / max_age
            ease = 1.0 - (1.0 - u) ** 2.4
            rx = 5.0 + max_r * ease
            ry = 2.6 + max_r * 0.38 * ease
            ring_c = lerp_color(HAND_CORE[hand], BG_BOT, u ** 0.8)
            self.create_oval(cx - rx, cy - ry, cx + rx, cy + ry, outline=ring_c, width=1.6, tags='moving')

        # 6. Photographic Alpha-Blended Lens-Flare Stars + Ambient Floating Firefly Bokeh
        for (_, _), n in active_now.items():
            x1, x2 = self.keys[n.pitch]
            cx = (x1 + x2) * 0.5
            kw = max(6.0, x2 - x1)
            hand = n.hand
            flare_key = ('flare', hand) if vivid else ('soft_flare', hand)
            self.create_image(cx, self.bottom, anchor='center', image=self._sprites[flare_key], tags='moving')
            if vivid:
                tiers = self._sprites[('sparks', hand)]
                # Continuous firefly embers dancing upward above every actively held key
                for k in range(5):
                    phase = (t * 2.2 + n.pitch * 0.41 + k * 0.21) % 1.0
                    ex = cx + math.sin(phase * 6.28 + n.pitch + k * 2.3) * (kw * 0.85)
                    ey = self.bottom - 10.0 - (phase ** 0.85) * 95.0
                    tier_idx = min(len(tiers) - 1, int(phase * len(tiers)))
                    self.create_image(ex, ey, anchor='center', image=tiers[tier_idx], tags='moving')

        # 7. Kinetic Bokeh Spark Fountain (Bursting upward on every note strike!)
        if vivid:
            for sx, sy, _vx, _vy, base_tier, age, max_age, hand, _wob in self._sparks:
                if sy < 4 or sy > self.bottom + 6:
                    continue
                u = age / max_age
                tiers = self._sprites[('sparks', hand)]
                idx = min(len(tiers) - 1, max(base_tier, int(u * len(tiers))))
                self.create_image(sx, sy, anchor='center', image=tiers[idx], tags='moving')

        # 8. Illuminate 3D Sculpted Piano Keys
        for p, item in self.key_items.items():
            sharp = p % 12 in BLACK
            bevel = self.key_bevels[p]
            if p in key_state:
                level, hand = key_state[p]
                if level == 2:
                    color = HAND[hand]
                    bcolor = HAND_SPEC[hand] if sharp else HAND_DEEP[hand]
                else:
                    color = HAND_SUSTAIN[hand]
                    bcolor = HAND_SUSTAIN[hand] if sharp else lerp_color(HAND_SUSTAIN[hand], '#223333', 0.22)
            else:
                color = '#1b282b' if sharp else '#f2f3ec'
                bcolor = '#2d4045' if sharp else '#d6dad0'

            if self.key_colors[p] != color:
                self.itemconfigure(item, fill=color)
                self.itemconfigure(bevel, fill=bcolor)
                self.key_colors[p] = color

        self.tag_raise('keys', 'backdrop')
        self.tag_raise('horizon', 'keys')
        self.tag_raise('moving', 'horizon')


class ScoreView(ttk.Frame):
    def __init__(self, parent, pdf):
        super().__init__(parent)
        self.doc = fitz.open(pdf)
        self.page = 0
        self.factor = 1.
        self.signature = None
        self.canvas = tk.Canvas(self, bg=DESK, highlightthickness=0, width=400)
        scrollbar = ttk.Scrollbar(self, orient='vertical', command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side='right', fill='y')
        self.horizontal = ttk.Scrollbar(self, orient='horizontal', command=self.canvas.xview)
        self.canvas.configure(xscrollcommand=self.horizontal.set)
        self.canvas.pack(fill='both', expand=True)
        self.canvas.bind('<MouseWheel>', lambda e: self.canvas.yview_scroll(-int(e.delta / 120) * 3, 'units'))
        self.canvas.bind('<Shift-MouseWheel>', lambda e: self.canvas.xview_scroll(-int(e.delta / 120) * 3, 'units'))
        self.last_centers = None

    def render(self, page):
        c = self.canvas
        w = c.winfo_width()
        if w <= 3:
            return False
        key = (page, w, self.factor)
        if self.signature == key:
            return False
        pg = self.doc[page]
        self.zoom = max(.05, (w - 16) * self.factor / pg.rect.width)
        pix = pg.get_pixmap(matrix=fitz.Matrix(self.zoom, self.zoom), alpha=False, colorspace=fitz.csRGB)
        self.photo = paper_image(c, pix)
        self.margin = max(8, (w - pix.width) / 2)
        c.delete('all')
        c.create_image(self.margin, 8, image=self.photo, anchor='nw')
        self.content_width = max(w, pix.width + 16)
        c.configure(scrollregion=(0, 0, self.content_width, pix.height + 16))
        if page != self.page:
            c.yview_moveto(0)
            c.xview_moveto(0)
        self.page = page
        self.signature = key
        self.last_centers = None
        return True

    def draw(self, page, centers, follow):
        self.render(page)
        if self.signature is None:
            return
        c = self.canvas
        if centers != self.last_centers:
            c.delete('hit')
            self.last_centers = centers
            for x, y, hand in centers:
                cx = self.margin + x * self.zoom
                cy = 8 + y * self.zoom
                rx = max(3.2, 4.2 * self.zoom)
                ry = max(2.6, 3.4 * self.zoom)
                c.create_oval(cx - rx - 1.5, cy - ry - 1.5, cx + rx + 1.5, cy + ry + 1.5,
                              fill='', outline=HAND_SPEC[hand], width=1.4, tags='hit')
                c.create_oval(cx - rx, cy - ry, cx + rx, cy + ry,
                              fill=HAND[hand], outline=INK[hand], width=1, tags='hit')
        if centers and follow:
            y = 8 + sum(row[1] for row in centers) * self.zoom / len(centers)
            x = self.margin + sum(row[0] for row in centers) * self.zoom / len(centers)
            left = c.canvasx(0)
            w = c.winfo_width()
            top = c.canvasy(0)
            h = c.winfo_height()
            if x < left + 15 or x > left + w - 20:
                c.xview_moveto(max(0, (x - w * .4) / self.content_width))
            if y < top + 16 or y > top + h - 24:
                c.yview_moveto(max(0, (y - h * .4) / (self.photo.height() + 16)))


class PlayerWindow:
    def __init__(self, parent, data, cleanup):
        self.data = data
        self.cleanup = cleanup
        self.time = data.timeline
        self.player = WavePlayer(data.audio)
        self.win = tk.Toplevel(parent)
        self.win.title('同步试听 · ' + data.title)
        sw, sh = self.win.winfo_screenwidth(), self.win.winfo_screenheight()
        self.win.geometry(f'{min(1240, int(sw * .90))}x{min(780, int(sh * .82))}')
        self.win.minsize(min(730, sw - 40), min(420, sh - 90))
        self.running = self.drag = self.resume_drag = False
        self.timer = None
        self.manual_page = None
        self.pos = 0.
        self.section = 0
        self.scope = tk.StringVar(master=self.win, value='所选小节' if data.selected else '全曲')
        self.list = Playlist(self.time, data.selected)

        frame = ttk.Frame(self.win, padding=(12, 9))
        frame.pack(fill='both', expand=True)
        header = ttk.Frame(frame)
        header.pack(fill='x', pady=(0, 7))
        ttk.Label(header, text='同步试听', font=SERIF).pack(side='left', padx=(0, 12))
        self.barlabel = ttk.Label(header, font=MEDIUM)
        self.barlabel.pack(side='left')
        for h, label in [('L', '左手'), ('R', '右手')]:
            ttk.Label(header, text='● ' + label, foreground=INK[h]).pack(side='left', padx=(14, 0))
        self.pedal = ttk.Label(header)
        self.pedal.pack(side='left', padx=14)

        zoom = ttk.Combobox(header, state='readonly', width=6, values=('适宽', '125%', '150%', '200%'))
        zoom.set('适宽')
        zoom.pack(side='right')
        zoom.bind('<<ComboboxSelected>>', lambda e: self.set_zoom(zoom.get()))
        self.zoom_control = zoom

        self.view = tk.StringVar(master=self.win, value='只看乐谱')
        chooser = ttk.Combobox(header, state='readonly', width=13, textvariable=self.view,
                               values=('只看乐谱', '乐谱与瀑布流', '专注瀑布流'))
        chooser.pack(side='right', padx=8)
        chooser.bind('<<ComboboxSelected>>', lambda _: self.set_view(self.view.get()))

        self.fx_var = tk.StringVar(master=self.win, value='特效：绚丽')
        self.fx_button = ttk.Button(header, textvariable=self.fx_var, style='Compact.TButton',
                                    command=self.toggle_fx)
        self.fx_button.pack(side='right', padx=(0, 2))

        areas = ttk.Panedwindow(frame, orient='horizontal')
        areas.pack(fill='both', expand=True)
        self.areas = areas
        self.sheet = ScoreView(areas, data.pdf)
        areas.add(self.sheet, weight=3)
        self.roll = Roll(areas)
        self.show_sheet = True

        controls = ttk.Frame(frame)
        controls.pack(fill='x', pady=(9, 0))
        self.button = ttk.Button(controls, text='播放', width=7, command=self.toggle)
        self.button.pack(side='left')
        self.elapsed = ttk.Label(controls, width=13, anchor='center')
        self.elapsed.pack(side='left')
        self.slider = ttk.Scale(controls, from_=0, to=self.list.duration, command=self.slide)
        self.slider.pack(side='left', fill='x', expand=True, padx=(0, 8))
        self.slider.bind('<ButtonPress-1>', self.start_drag)
        self.slider.bind('<B1-Motion>', self.move_drag)
        self.slider.bind('<ButtonRelease-1>', self.end_drag)
        if data.selected:
            choice = ttk.Combobox(controls, textvariable=self.scope, state='readonly', width=8, values=('所选小节', '全曲'))
            choice.pack(side='left', padx=4)
            choice.bind('<<ComboboxSelected>>', self.switch_scope)
        self.prev = ttk.Button(controls, text='‹', width=3, command=lambda: self.browse(-1))
        self.prev.pack(side='left')
        self.pages = ttk.Label(controls, anchor='center', width=9)
        self.pages.pack(side='left')
        self.next = ttk.Button(controls, text='›', width=3, command=lambda: self.browse(1))
        self.next.pack(side='left')
        ttk.Label(
            frame,
            text='空格 播放 / 暂停　　← → 跳转 2 秒　　淡色琴键表示踏板续响　　' + data.label,
            foreground='#4c6563', wraplength=900,
        ).pack(anchor='w', pady=(3, 0))
        self.message = ttk.Label(frame, foreground='#914b21', wraplength=680)
        if data.fingering_notice:
            ttk.Button(header, text='指法提示', command=self.show_notice).pack(side='right', padx=(0, 6))

        self.space_down = False
        self.win.bind('<KeyPress-space>', self.space)
        self.win.bind('<KeyRelease-space>', self.release_space)
        self.win.bind('<FocusOut>', self.release_space)
        self.win.bind('<Left>', lambda e: self.step(-2))
        self.win.bind('<Right>', lambda e: self.step(2))

        def transport_first(widget):
            tag = str(self.win)
            widget.bindtags((tag, *(t for t in widget.bindtags() if t != tag)))
            for child in widget.winfo_children():
                transport_first(child)

        transport_first(self.win)
        self.win.after_idle(self.button.focus_set)
        self.win.protocol('WM_DELETE_WINDOW', self.close)
        self.syncing = False
        self.last_frame = None
        self.update()

    def toggle_fx(self):
        self.roll.fx_mode = '柔和' if self.roll.fx_mode == '绚丽' else '绚丽'
        self.fx_var.set('特效：' + self.roll.fx_mode)
        self.last_frame = None
        self.draw(True)

    def set_view(self, view):
        if view not in ('只看乐谱', '乐谱与瀑布流', '专注瀑布流'):
            return
        self.view.set(view)
        for pane in self.areas.panes():
            self.areas.forget(pane)
        self.show_sheet = view != '专注瀑布流'
        if self.show_sheet:
            self.areas.add(self.sheet, weight=3)
        if view != '只看乐谱':
            self.areas.add(self.roll, weight=2)
        self.zoom_control.configure(state='readonly' if self.show_sheet else 'disabled')
        self.fx_button.configure(state='normal' if view != '只看乐谱' else 'disabled')
        self.last_frame = None
        self.win.after_idle(lambda: self.draw(True) if self.win.winfo_exists() else None)

    def space(self, event):
        if not self.space_down:
            self.toggle()
        self.space_down = True
        return 'break'

    def release_space(self, event):
        self.space_down = False

    def show_notice(self):
        from tkinter import messagebox
        messagebox.showinfo('练习指法', self.data.fingering_notice, parent=self.win)

    def set_zoom(self, value):
        self.sheet.factor = 1. if value == '适宽' else int(value[:-1]) / 100
        if self.sheet.factor > 1:
            self.sheet.horizontal.pack(side='bottom', fill='x', before=self.sheet.canvas)
        else:
            self.sheet.horizontal.pack_forget()
            self.sheet.canvas.xview_moveto(0)
        self.draw(True)

    def guard(self, action):
        try:
            action()
        except (OSError, RuntimeError, ValueError) as exc:
            self.running = False
            try:
                self.player.stop()
            except OSError:
                pass
            self.button.configure(text='播放')
            self.message.configure(text=str(exc))
            self.message.pack(fill='x')
            return False
        self.message.pack_forget()
        return True

    def pause(self):
        if self.running:
            a, _ = self.list.spans[self.section]
            self.pos = self.list.offsets[self.section] + self.player.position() - a
            self.player.stop()
        self.running = False
        self.button.configure(text='播放')

    def play(self):
        if self.pos >= self.list.duration - .001:
            self.pos = 0.
        self.manual_page = None
        self.section, t = self.list.locate(self.pos)
        self.player.play(t, self.list.spans[self.section][1])
        self.running = True
        self.button.configure(text='暂停')

    def toggle(self):
        self.guard(self.pause if self.running else self.play)

    def slide(self, value):
        if not self.syncing and not self.running:
            self.pos = float(value)
            self.manual_page = None
            self.draw(True)

    def start_drag(self, event):
        self.resume_drag = self.running
        if not self.guard(self.pause):
            return 'break'
        self.drag = True
        return self.move_drag(event)

    def move_drag(self, event):
        fraction = float(self.slider.get(event.x, event.y))
        self.slider.set(min(self.list.duration, max(0, fraction)))
        return 'break'

    def end_drag(self, event):
        if self.drag:
            self.move_drag(event)
            self.drag = False
            if self.resume_drag and self.pos < self.list.duration:
                self.guard(self.play)
        return 'break'

    def step(self, delta):
        resume = self.running

        def seek():
            self.pause()
            self.pos = min(self.list.duration, max(0, self.pos + delta))
            self.manual_page = None
            if resume and self.pos < self.list.duration:
                self.play()
            self.draw(True)

        self.guard(seek)
        return 'break'

    def switch_scope(self, event):
        def change():
            resume = self.running
            self.pause()
            self.list = Playlist(self.time, self.data.selected if self.scope.get() == '所选小节' else None)
            self.slider.configure(to=self.list.duration)
            self.pos = 0.
            self.manual_page = None
            if resume:
                self.play()
            self.draw(True)

        self.guard(change)

    def browse(self, delta):
        if not self.guard(self.pause):
            return
        self.manual_page = max(0, min(len(self.sheet.doc) - 1, self.sheet.page + delta))
        self.draw(False)

    def draw(self, follow):
        _, t = self.list.locate(self.pos)
        page = self.time.page_at(t) if self.manual_page is None else self.manual_page
        show_roll = self.view.get() != '只看乐谱'
        fx_alive = show_roll and self.roll.has_active_fx()
        state = (
            t, page, self.list.duration, self.roll.winfo_width(), self.roll.winfo_height(),
            self.sheet.canvas.winfo_width(), self.sheet.canvas.winfo_height(),
            self.running, self.drag, self.roll.fx_mode,
        )
        if state == self.last_frame and not follow and not fx_alive:
            return
        self.last_frame = state
        notes = self.time.window(t, HORIZON)
        pedal_down = self.time.pedal_down(t)
        centers = []
        for n in notes:
            if n.start <= t < n.end:
                latest = next((group for start, group in reversed(n.heads) if start <= t), [])
                centers.extend((x, y, n.hand) for pg, x, y in latest if pg == page)
        if self.show_sheet:
            self.sheet.draw(page, centers, follow)
        if show_roll:
            self.roll.draw(t, notes, pedal_down=pedal_down)
        bar = min(len(self.time.bars) - 2, bisect_right(self.time.bars, t) - 1) + self.time.first
        self.barlabel.configure(text=f'第 {bar} 小节')
        self.pedal.configure(text='踏板 ●' if pedal_down else '踏板 ○')
        self.pages.configure(text=f'{page + 1} / {len(self.sheet.doc)}')
        self.prev.configure(state='disabled' if not self.show_sheet or page == 0 else 'normal')
        self.next.configure(state='disabled' if not self.show_sheet or page + 1 == len(self.sheet.doc) else 'normal')
        self.elapsed.configure(text=clock(self.pos) + ' / ' + clock(self.list.duration))
        if not self.drag:
            self.syncing = True
            try:
                self.slider.set(self.pos)
            finally:
                self.syncing = False

    def tick(self):
        if self.running:
            a, _ = self.list.spans[self.section]
            if self.player.playing():
                self.pos = self.list.offsets[self.section] + self.player.position() - a
            else:
                self.player.stop()
                self.pos = self.list.offsets[self.section + 1]
                if self.section + 1 < len(self.list.spans):
                    self.play()
                else:
                    self.running = False
                    self.button.configure(text='播放')
        self.draw(self.running)

    def update(self):
        if self.running:
            self.guard(self.tick)
        else:
            self.draw(False)
        delay = 16 if self.running else (24 if (self.view.get() != '只看乐谱' and self.roll.has_active_fx()) else 120)
        self.timer = self.win.after(delay, self.update)

    def close(self):
        if self.timer is not None:
            self.win.after_cancel(self.timer)
        try:
            self.player.close()
        finally:
            self.sheet.doc.close()
            self.sheet.photo = None
            self.roll._bg_photo = None
            self.roll._sprites = {}
            self.win.destroy()
            self.scope = None
            self.cleanup()
