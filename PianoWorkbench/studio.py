"""Native discovery screen with live Zhihu reader, key management, and studio library."""
from pathlib import Path
import json
import math
import os
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import webbrowser

from line_nav import GREEN, INK, PAPER, STAGES, rule
from motion import InteractiveRow, PillButton, lerp_color, tween_color
from paper_style import (
    ACCENT_DARK,
    ACCENT_SOFT,
    BADGE,
    BODY,
    CARD_BORDER,
    HERO,
    MEDIUM,
    MUTED,
    PAPER_ALT,
    SAGE_SOFT,
    SAGE_TINT,
    SECTION,
    SERIF,
    SHEET,
    SUBTLE,
    TITLE,
    skin_controls,
    typography,
)
from scores import ROOT
from zhihu_feed import (
    CURATED_TOPICS,
    KEY_FIELDS,
    apply_keys,
    fetch_async,
    gateway_status,
    load_keys,
    parse_key_file,
    save_keys,
)

DEMO = ROOT / 'library' / 'studio' / '潮汐练习.pdf'
FIELDS = (
    'file', 'mode', 'artist', 'mp3', 'directory', 'bpm', 'meter', 'recording', 'left', 'right',
    'lunit', 'runit', 'split', 'print_bpm', 'keep_holds', 'measures', 'apply',
)

TOPICS = (
    ('钢琴改编如何突出主旋律', '改编突出主旋律'),
    ('怎样区分持键和踏板续响', '持键与踏板续响'),
    ('自学钢琴推荐曲目与难度', '自学曲目与难度'),
    ('钢琴双手节奏不同怎么练', '双手复节奏练习'),
)


def theme(root):
    style = ttk.Style(root)
    style.theme_use('clam')
    typography(root)
    root.configure(bg=PAPER)
    style.configure('.', background=PAPER, foreground=INK, font=BODY)
    style.configure('TButton', padding=(11, 5), borderwidth=0, background='#eae7dc', foreground=INK, relief='flat')
    style.map('TButton',
              background=[('disabled', '#eceae1'), ('active', '#dfe7df')],
              foreground=[('disabled', '#9aa39b'), ('active', GREEN)])
    style.configure('Primary.TButton', background=GREEN, foreground='white', font=MEDIUM, padding=(14, 6))
    style.map('Primary.TButton',
              background=[('disabled', '#879891'), ('active', ACCENT_DARK)],
              foreground=[('disabled', '#f3f4f0')])
    style.configure('Soft.TButton', background=SAGE_SOFT, foreground=GREEN, font=MEDIUM, padding=(11, 5))
    style.map('Soft.TButton',
              background=[('disabled', '#eceae1'), ('active', '#d7e5da')],
              foreground=[('disabled', '#9aa39b'), ('active', ACCENT_DARK)])
    style.configure('Compact.TButton', background='#f0eee4', foreground=INK, font=SUBTLE, padding=(9, 4))
    style.map('Compact.TButton',
              background=[('active', SAGE_SOFT)],
              foreground=[('active', GREEN)])
    style.configure('Stage.Toolbutton', padding=(13, 6), borderwidth=0)
    style.configure('TNotebook', borderwidth=0)
    style.configure('TNotebook.Tab', padding=(9, 4))
    style.map('Stage.Toolbutton', background=[('selected', GREEN)], foreground=[('selected', 'white')])
    style.configure('TEntry', fieldbackground=SHEET)
    style.layout('Paper.TNotebook.Tab', [])
    style.configure('Paper.TNotebook', borderwidth=0, tabmargins=0)
    style.configure('Link.TButton', font=MEDIUM, background=PAPER, foreground=GREEN, padding=(2, 4))
    style.map('Link.TButton', background=[('active', PAPER)], foreground=[('active', ACCENT_DARK), ('disabled', '#9aa39b')])
    style.configure('CardLink.TButton', font=SUBTLE, background=SHEET, foreground=GREEN, padding=(3, 2))
    style.map('CardLink.TButton', background=[('active', SHEET)], foreground=[('active', ACCENT_DARK)])
    style.configure('Songs.Treeview', rowheight=44, fieldbackground=SHEET, background=SHEET, font=BODY, borderwidth=0)
    style.map('Songs.Treeview', background=[('selected', '#e1ece3')], foreground=[('selected', GREEN)])
    style.configure('Songs.Treeview.Heading', font=MEDIUM, background='#f2f0e6', foreground=MUTED, relief='flat', padding=(10, 7))
    style.map('Songs.Treeview.Heading', background=[('active', '#e8e6dc')])
    skin_controls(root, style)


class HeroBanner(tk.Canvas):
    """Editorial hero canvas with flowing harmonic soundwaves, drifting notes, and cursor ripples."""

    def __init__(self, parent, *, height=118):
        super().__init__(parent, height=height, bg=SHEET, highlightthickness=0, bd=0)
        self._phase = 0.0
        self._running = False
        self._timer = None
        self._mouse = None
        self._ripples = []
        self._last_ripple_t = 0.0
        self.bind('<Configure>', lambda _: self._draw())
        self.bind('<Motion>', self._on_motion)
        self.bind('<Leave>', self._on_leave)
        self.bind('<Button-1>', self._on_click)
        self.bind('<Destroy>', lambda _: self.stop())

    def start(self):
        if self._running:
            return
        self._running = True
        self._tick()

    def stop(self):
        self._running = False
        if self._timer is not None:
            try:
                self.after_cancel(self._timer)
            except tk.TclError:
                pass
            self._timer = None

    def _on_motion(self, event):
        self._mouse = (event.x, event.y)
        if self._phase - self._last_ripple_t > 0.55:
            self._ripples.append([event.x, event.y, 0.0])
            self._ripples = self._ripples[-4:]
            self._last_ripple_t = self._phase

    def _on_leave(self, _event):
        self._mouse = None

    def _on_click(self, event):
        self._ripples.append([event.x, event.y, 0.0])
        self._ripples = self._ripples[-5:]

    def _tick(self):
        if not self._running or not self.winfo_exists():
            self._timer = None
            return
        self._phase += 0.055
        alive = []
        for x, y, life in self._ripples:
            life += 0.045
            if life < 1.0:
                alive.append([x, y, life])
        self._ripples = alive
        self._draw()
        self._timer = self.after(34, self._tick)

    def _draw(self):
        if not self.winfo_exists():
            return
        w, h = self.winfo_width(), self.winfo_height()
        if w < 40 or h < 40:
            return
        self.delete('all')

        self.create_rectangle(0, 0, w, h, fill=SHEET, outline='')
        self.create_oval(w * 0.64, -h * 0.35, w * 1.08, h * 1.25, fill='#f2f6f0', outline='')
        self.create_oval(w * 0.78, h * 0.12, w * 1.12, h * 1.35, fill='#eaf1ea', outline='')
        self.create_rectangle(0, 0, 4, h, fill=GREEN, outline='')

        pad_x = 22
        compact = h < 116 or w < 820
        text_width = max(280, min(470 if compact else 540, int(w * 0.56)))

        pill_y = 12 if compact else 14
        pill_text = '知乎 × 琴谱工房 · 了解与创造音乐'
        pill_tid = self.create_text(pad_x + 9, pill_y + 10, text=pill_text, fill=GREEN, font=BADGE, anchor='w')
        bx0, by0, bx1, by1 = self.bbox(pill_tid)
        pill_bg = self.create_rectangle(
            bx0 - 9, by0 - 3, bx1 + 9, by1 + 3,
            fill=SAGE_SOFT, outline='#d1dfd4', width=1,
        )
        self.tag_lower(pill_bg, pill_tid)

        head_y = by1 + (6 if compact else 8)
        headline = '通过知乎，了解与创造音乐'
        head_tid = self.create_text(pad_x, head_y, text=headline, fill=INK, font=HERO, anchor='nw', width=text_width)
        hx0, hy0, hx1, hy1 = self.bbox(head_tid)

        sub_y = hy1 + (4 if compact else 6)
        subtitle = (
            '在知乎读乐评、看热议、问直答，再回工房完成扒谱、改编与练习。'
            if compact else
            '在知乎读真实乐评、看音乐热议、向直答问乐理；再把灵感带回工房，完成扒谱、改编与练习。'
        )
        self.create_text(pad_x, sub_y, text=subtitle, fill=MUTED, font=SUBTLE, anchor='nw', width=w - 44)

        art_x0 = max(hx1 + 26, w * 0.50)
        art_x1 = w - 18
        if art_x1 > art_x0 + 50:
            staff_mid = h * 0.50
            gap = min(10, max(7, h * 0.075))
            for i in range(-2, 3):
                y = staff_mid + i * gap
                ln = self.create_line(art_x0, y, art_x1, y, fill='#dfe5da', width=1)
                self.tag_lower(ln, pill_bg)

            samples = 28
            waves = (
                (0.56, 7.0, 2.2, 1.0, '#cfe0d4', 1.5),
                (0.50, 9.5, 1.7, -0.82, '#9ec0ac', 1.8),
                (0.45, 5.2, 3.0, 1.35, '#598870', 1.4),
            )
            for y_ratio, amp, freq, speed, color, width in waves:
                pts = []
                base_y = h * y_ratio
                for i in range(samples + 1):
                    u = i / samples
                    x = art_x0 + (art_x1 - art_x0) * u
                    envelope = math.sin(math.pi * u) ** 1.15
                    boost = 1.0
                    if self._mouse is not None:
                        dx = abs(x - self._mouse[0])
                        if dx < 120:
                            boost += 0.65 * (1.0 - dx / 120.0)
                    y = base_y + math.sin(u * math.pi * 2 * freq + self._phase * speed) * amp * envelope * boost
                    pts.extend((x, y))
                wv = self.create_line(*pts, fill=color, width=width, smooth=True)
                self.tag_lower(wv, pill_bg)

            span = art_x1 - art_x0
            notes = (
                (0.22, 0.40, '♪', 24 if compact else 27, 0.0, 4.2, '#537e68'),
                (0.54, 0.54, '♫', 28 if compact else 32, 1.8, 5.2, GREEN),
                (0.84, 0.36, '♩', 21 if compact else 24, 3.4, 3.8, '#729984'),
            )
            for rx, ry, glyph, size, phase_off, amp, color in notes:
                nx = art_x0 + span * rx
                ny = h * ry + math.sin(self._phase * 1.1 + phase_off) * amp
                self.create_text(nx, ny, text=glyph, fill=color, font=('Georgia', size))

        for rx, ry, life in self._ripples:
            radius = 8 + 42 * (1.0 - (1.0 - life) ** 2)
            color = lerp_color(ACCENT_SOFT, '#f2f6f0', life)
            self.create_oval(rx - radius, ry - radius, rx + radius, ry + radius, outline=color, width=1.4)


class WorkflowPulse(tk.Canvas):
    """Animated 4-stage miniature pipeline (扒谱 → 改编 → 评估 → 练习) for the Creation card."""

    META = (
        ('扒谱', 'MP3 识音'),
        ('改编', '双手织体'),
        ('评估', '难度诊断'),
        ('练习', '指法瀑布流'),
    )

    def __init__(self, parent, *, height=62):
        super().__init__(parent, height=height, bg=PAPER_ALT, highlightthickness=0, bd=0)
        self._t = 0.0
        self._running = False
        self._timer = None
        self.bind('<Configure>', lambda _: self._draw())
        self.bind('<Destroy>', lambda _: self.stop())

    def start(self):
        if self._running:
            return
        self._running = True
        self._tick()

    def stop(self):
        self._running = False
        if self._timer is not None:
            try:
                self.after_cancel(self._timer)
            except tk.TclError:
                pass
            self._timer = None

    def _tick(self):
        if not self._running or not self.winfo_exists():
            self._timer = None
            return
        self._t = (self._t + 0.011) % 1.0
        self._draw()
        self._timer = self.after(36, self._tick)

    def _draw(self):
        if not self.winfo_exists():
            return
        w, h = self.winfo_width(), self.winfo_height()
        if w < 40 or h < 30:
            return
        self.delete('all')
        self.create_rectangle(0, 0, w, h, fill=PAPER_ALT, outline='')

        left = max(34, w * 0.11)
        right = w - max(34, w * 0.11)
        track_y = round(h * 0.45)
        xs = [left + (right - left) * i / 3 for i in range(4)]

        self.create_line(xs[0], track_y, xs[-1], track_y, fill='#cfd5c7', width=1.5)

        pulse_x = xs[0] + (xs[-1] - xs[0]) * self._t
        trail_x = max(xs[0], pulse_x - (xs[-1] - xs[0]) * 0.24)
        self.create_line(trail_x, track_y, pulse_x, track_y, fill=ACCENT_SOFT, width=2.5, capstyle='round')

        for (name, desc), x in zip(self.META, xs):
            dist = abs(pulse_x - x) / max(1.0, (xs[-1] - xs[0]) * 0.28)
            glow = max(0.0, 1.0 - dist)
            dot_color = lerp_color(PAPER_ALT, GREEN, glow)
            outline = lerp_color('#8f9b8c', GREEN, min(1.0, glow * 1.4))
            label_color = lerp_color(INK, GREEN, glow)

            if glow > 0.2:
                rr = 5.5 + (1.0 - glow) * 6.0
                ring = lerp_color(ACCENT_SOFT, PAPER_ALT, 1.0 - glow)
                self.create_oval(x - rr, track_y - rr, x + rr, track_y + rr, outline=ring, width=1.2)

            self.create_oval(x - 5.5, track_y - 5.5, x + 5.5, track_y + 5.5,
                             fill=dot_color, outline=outline, width=1.5)
            self.create_text(x, track_y - 15, text=name, fill=label_color, font=MEDIUM)
            if w >= 260:
                self.create_text(x, track_y + 17, text=desc, fill=MUTED, font=BADGE)

        self.create_oval(pulse_x - 3.5, track_y - 3.5, pulse_x + 3.5, track_y + 3.5,
                         fill=GREEN, outline=SHEET, width=1)


class ZhihuConfigDialog(tk.Toplevel):
    """Modal dialog for importing/editing Zhihu CLI & API credentials cleanly."""

    def __init__(self, parent, folder, on_saved):
        super().__init__(parent)
        self.folder = folder
        self.on_saved = on_saved
        self.title('知乎密钥与 CLI 配置')
        self.configure(bg=PAPER)
        self.transient(parent)
        self.resizable(False, False)
        self.vars = {}

        saved = load_keys(folder)
        body = tk.Frame(self, bg=PAPER, padx=20, pady=16)
        body.pack(fill='both', expand=True)

        tk.Label(body, text='导入知乎密钥', font=SERIF, fg=INK, bg=PAPER).pack(anchor='w')
        tk.Label(
            body,
            text='导入完整 Access Secret 或本地 CLI 路径后，发现页可直接实时拉取知乎热榜、问答与直答内容。',
            font=SUBTLE, fg=MUTED, bg=PAPER, wraplength=480, justify='left',
        ).pack(anchor='w', pady=(2, 12))

        form = tk.Frame(body, bg=CARD_BORDER, padx=1, pady=1)
        form.pack(fill='x', pady=(0, 12))
        inner = tk.Frame(form, bg=SHEET, padx=14, pady=12)
        inner.pack(fill='x')
        inner.columnconfigure(1, weight=1)

        for r, (key, label, hint) in enumerate(KEY_FIELDS):
            var = tk.StringVar(master=self, value=saved.get(key) or os.getenv(key, ''))
            self.vars[key] = var
            tk.Label(inner, text=label, font=MEDIUM, fg=INK, bg=SHEET, anchor='w').grid(
                row=r * 2, column=0, sticky='w', padx=(0, 10), pady=(4 if r else 0, 1)
            )
            show_char = '•' if ('SECRET' in key or 'KEY' in key) else ''
            ent = ttk.Entry(inner, textvariable=var, width=42, show=show_char)
            ent.grid(row=r * 2, column=1, sticky='ew', pady=(4 if r else 0, 1))
            if key == 'ZHIHU_CLI_BIN':
                ttk.Button(inner, text='浏览…', style='Compact.TButton',
                           command=lambda v=var: self._pick_cli(v)).grid(row=r * 2, column=2, padx=(6, 0))
            tk.Label(inner, text=hint, font=BADGE, fg=MUTED, bg=SHEET, anchor='w').grid(
                row=r * 2 + 1, column=1, columnspan=2, sticky='w', pady=(0, 4)
            )

        actions = tk.Frame(body, bg=PAPER)
        actions.pack(fill='x')
        ttk.Button(actions, text='从 .env / JSON 导入…', style='Soft.TButton',
                   command=self._import_file).pack(side='left')
        ttk.Button(actions, text='保存并读取知乎', style='Primary.TButton',
                   command=self._save).pack(side='right')
        ttk.Button(actions, text='取消', command=self.destroy).pack(side='right', padx=(0, 8))

        self.grab_set()
        self.focus_set()

    def _pick_cli(self, var):
        path = filedialog.askopenfilename(
            parent=self, title='选择 zhihu-cli 可执行文件',
            filetypes=[('可执行文件', '*.exe;*')],
        )
        if path:
            var.set(path)

    def _import_file(self):
        path = filedialog.askopenfilename(
            parent=self, title='导入知乎密钥文件',
            filetypes=[('密钥配置', '*.json *.env *.txt'), ('所有文件', '*.*')],
        )
        if not path:
            return
        try:
            parsed = parse_key_file(path)
        except OSError as exc:
            messagebox.showerror('导入失败', f'无法读取文件：{exc}', parent=self)
            return
        if not parsed:
            messagebox.showinfo('未识别到字段', '文件中未找到 ZHIHU_ACCESS_SECRET / ZHIHU_CLI_BIN 等有效字段。', parent=self)
            return
        for k, v in parsed.items():
            if k in self.vars:
                self.vars[k].set(v)
        messagebox.showinfo('已导入字段', f'已读取 {len(parsed)} 项配置，点击「保存并读取知乎」生效。', parent=self)

    def _save(self):
        values = {k: v.get().strip() for k, v in self.vars.items()}
        try:
            save_keys(self.folder, values)
        except OSError as exc:
            messagebox.showerror('保存失败', f'无法写入本地配置：{exc}', parent=self)
            return
        self.destroy()
        if self.on_saved:
            self.on_saved()


class ZhihuFeedPanel(tk.Frame):
    """Scrollable native Zhihu content reader (hot list, live search, Zhida, curated fallback)."""

    def __init__(self, parent, studio):
        super().__init__(parent, bg=SHEET)
        self.studio = studio
        self._mode = 'hot'
        self._live_items = {}
        self._status_msg = ''
        self._loading = False
        self._revision = 0
        self._wrap_labels = []
        self._last_width = 360

        # Mode switcher + refresh bar
        bar = tk.Frame(self, bg=PAPER_ALT, padx=8, pady=5)
        bar.pack(fill='x', pady=(0, 6))
        self._tab_btns = {}
        for key, label in (('hot', '实时热榜'), ('zhihu', '问答检索'), ('answer', '直答速览')):
            btn = tk.Label(
                bar, text=label, font=SUBTLE, fg=MUTED, bg=PAPER_ALT,
                padx=9, pady=2, cursor='hand2',
            )
            btn.pack(side='left', padx=(0, 4))
            btn.bind('<Button-1>', lambda _e, k=key: self.switch_tab(k))
            self._tab_btns[key] = btn

        self._refresh_btn = tk.Label(
            bar, text='刷新 ↻', font=BADGE, fg=GREEN, bg=PAPER_ALT, padx=6, pady=2, cursor='hand2'
        )
        self._refresh_btn.pack(side='right')
        self._refresh_btn.bind('<Button-1>', lambda _: self.refresh_current())

        self._status_lbl = tk.Label(bar, text='', font=BADGE, fg=MUTED, bg=PAPER_ALT)
        self._status_lbl.pack(side='right', padx=(0, 8))

        # Scrollable cards canvas
        wrap = tk.Frame(self, bg='#e3e7dc', padx=1, pady=1)
        wrap.pack(fill='both', expand=True)
        inner_wrap = tk.Frame(wrap, bg=PAPER_ALT)
        inner_wrap.pack(fill='both', expand=True)

        self.canvas = tk.Canvas(inner_wrap, bg=PAPER_ALT, highlightthickness=0, bd=0, height=120)
        self.scroll = ttk.Scrollbar(inner_wrap, orient='vertical', command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scroll.set)
        self.scroll.pack(side='right', fill='y')
        self.canvas.pack(side='left', fill='both', expand=True)

        self.cards_frame = tk.Frame(self.canvas, bg=PAPER_ALT, padx=7, pady=6)
        self._win_id = self.canvas.create_window((0, 0), window=self.cards_frame, anchor='nw')

        self.cards_frame.bind('<Configure>', self._sync_scrollregion)
        self.canvas.bind('<Configure>', self._on_canvas_resize)
        self.canvas.bind('<Enter>', self._bind_wheel)
        self.canvas.bind('<Leave>', self._unbind_wheel)

        self._update_tab_styles()
        self.render_items(CURATED_TOPICS, notice=None)

    def _bind_wheel(self, _=None):
        self.canvas.bind_all('<MouseWheel>', self._on_wheel)

    def _unbind_wheel(self, _=None):
        self.canvas.unbind_all('<MouseWheel>')

    def _on_wheel(self, event):
        if self.canvas.winfo_exists():
            self.canvas.yview_scroll(-int(event.delta / 120) * 2, 'units')

    def _sync_scrollregion(self, _=None):
        if self.canvas.winfo_exists():
            self.canvas.configure(scrollregion=self.canvas.bbox('all'))

    def _on_canvas_resize(self, event):
        w = max(200, event.width)
        self.canvas.itemconfigure(self._win_id, width=w)
        if abs(w - self._last_width) >= 12:
            self._last_width = w
            wrap_w = max(160, w - 42)
            for lbl in list(self._wrap_labels):
                if lbl.winfo_exists():
                    lbl.configure(wraplength=wrap_w)

    def _update_tab_styles(self):
        for key, btn in self._tab_btns.items():
            active = key == self._mode
            btn.configure(
                bg=SHEET if active else PAPER_ALT,
                fg=GREEN if active else MUTED,
                font=MEDIUM if active else SUBTLE,
            )

    def switch_tab(self, key):
        self._mode = key
        self._update_tab_styles()
        cached = self._live_items.get(key)
        if cached:
            self.render_items(cached)
            return
        if key == 'hot':
            self.load_hot()
        else:
            q = self.studio.query.get().strip() or '钢琴改编如何突出主旋律'
            self.load_query(q, kind=key)

    def refresh_current(self):
        if self._mode == 'hot':
            self.load_hot(force=True)
        else:
            q = self.studio.query.get().strip() or '钢琴改编如何突出主旋律'
            self.load_query(q, kind=self._mode)

    def load_hot(self, force=False):
        self._mode = 'hot'
        self._update_tab_styles()
        ready, msg = gateway_status()
        if not ready:
            self._status_lbl.configure(text='离线导读')
            self.render_items(CURATED_TOPICS, notice='导入完整知乎密钥与 CLI 后，可在此实时直读知乎热榜与音乐问答。')
            return
        if not force and self._live_items.get('hot'):
            self.render_items(self._live_items['hot'])
            return
        self._start_fetch('hot', '')

    def load_query(self, term, kind='zhihu'):
        term = term.strip()
        if not term:
            return
        self._mode = kind
        self._update_tab_styles()
        ready, _ = gateway_status()
        if not ready:
            self._status_lbl.configure(text='待配置密钥')
            self.render_items(CURATED_TOPICS, notice=f'导入知乎密钥后，即可在客户端直接读取「{term[:18]}」的知乎回答。')
            return
        self._start_fetch(kind, term)

    def _start_fetch(self, kind, term):
        self._revision += 1
        rev = self._revision
        self._loading = True
        self._status_lbl.configure(text='正在读取知乎…')

        def on_done(ok, payload):
            if not self.winfo_exists():
                return
            self.after(0, lambda: self._finish_fetch(rev, kind, ok, payload))

        fetch_async(kind, term, on_done)

    def _finish_fetch(self, rev, kind, ok, payload):
        if rev != self._revision or not self.winfo_exists():
            return
        self._loading = False
        if ok and payload:
            self._live_items[kind] = payload
            self._status_lbl.configure(text=f'已同步 {len(payload)} 条')
            if self._mode == kind:
                self.render_items(payload)
        else:
            err = payload if isinstance(payload, str) else '暂未拉取到知乎内容。'
            self._status_lbl.configure(text='使用精选导读')
            if self._mode == kind:
                self.render_items(CURATED_TOPICS, notice=f'{err}（当前展示本地精选音乐议题）')

    def render_items(self, items, notice=None):
        for child in self.cards_frame.winfo_children():
            child.destroy()
        self._wrap_labels.clear()
        wrap_w = max(180, self._last_width - 44)

        if notice:
            banner = tk.Frame(self.cards_frame, bg=SAGE_TINT, padx=10, pady=6,
                              highlightbackground='#cfe0d3', highlightthickness=1)
            banner.pack(fill='x', pady=(0, 6))
            msg = tk.Label(banner, text=notice, font=BADGE, fg=GREEN, bg=SAGE_TINT,
                           justify='left', anchor='w', wraplength=max(140, wrap_w - 76))
            msg.pack(side='left', fill='x', expand=True)
            self._wrap_labels.append(msg)
            cfg_btn = tk.Label(banner, text='导入密钥', font=BADGE, fg='white', bg=GREEN,
                               padx=8, pady=2, cursor='hand2')
            cfg_btn.pack(side='right', padx=(6, 0))
            cfg_btn.bind('<Button-1>', lambda _: self.studio.open_key_dialog())

        for item in items[:8]:
            self._build_card(item, wrap_w)
        self.canvas.yview_moveto(0)
        self.after_idle(self._sync_scrollregion)

    def _build_card(self, item, wrap_w):
        shell = tk.Frame(self.cards_frame, bg='#dde2d6', padx=1, pady=1)
        shell.pack(fill='x', pady=(0, 6))
        card = tk.Frame(shell, bg=SHEET, padx=11, pady=8)
        card.pack(fill='x')

        top = tk.Frame(card, bg=SHEET)
        top.pack(fill='x')
        tag = tk.Label(top, text=item.get('tag', '知乎'), font=BADGE, fg=GREEN, bg=SAGE_SOFT, padx=6, pady=1)
        tag.pack(side='left')
        meta = tk.Label(top, text=item.get('meta', ''), font=BADGE, fg=MUTED, bg=SHEET)
        meta.pack(side='left', padx=(8, 0))

        title_lbl = tk.Label(
            card, text=item['title'], font=MEDIUM, fg=INK, bg=SHEET,
            anchor='w', justify='left', wraplength=wrap_w, cursor='hand2',
        )
        title_lbl.pack(fill='x', pady=(4, 2))
        self._wrap_labels.append(title_lbl)

        summary_text = item.get('summary', '')
        sum_lbl = None
        if summary_text:
            sum_lbl = tk.Label(
                card, text=summary_text, font=SUBTLE, fg=MUTED, bg=SHEET,
                anchor='w', justify='left', wraplength=wrap_w,
            )
            sum_lbl.pack(fill='x', pady=(0, 5))
            self._wrap_labels.append(sum_lbl)

        foot = tk.Frame(card, bg=SHEET)
        foot.pack(fill='x')
        query = item.get('query') or item['title']
        url = item.get('url', '')

        def open_primary(_=None):
            if url:
                webbrowser.open(url)
            else:
                self.studio.search(query)

        title_lbl.bind('<Button-1>', open_primary)

        link1 = tk.Label(
            foot, text='打开原文 ↗' if url else '知乎对照 ↗',
            font=BADGE, fg=GREEN, bg=SHEET, cursor='hand2',
        )
        link1.pack(side='left')
        link1.bind('<Button-1>', open_primary)

        link2 = tk.Label(foot, text='问知乎直答 ↗', font=BADGE, fg=MUTED, bg=SHEET, cursor='hand2')
        link2.pack(side='left', padx=(12, 0))
        link2.bind('<Button-1>', lambda _: self.studio.search(query, section='answer'))

        surfaces = [card, top, meta, title_lbl, foot, link1, link2]
        if sum_lbl is not None:
            surfaces.append(sum_lbl)

        def on_enter(_=None):
            tween_color(shell, 'bg', ACCENT_SOFT, 120, key='feed_b')
            tween_color(card, 'bg', '#f7faf6', 120, key='feed_bg', extra_widgets=surfaces[1:])

        def on_leave(_=None):
            try:
                px, py = shell.winfo_pointerxy()
                rx, ry = shell.winfo_rootx(), shell.winfo_rooty()
                if rx <= px <= rx + shell.winfo_width() and ry <= py <= ry + shell.winfo_height():
                    return
            except tk.TclError:
                return
            tween_color(shell, 'bg', '#dde2d6', 140, key='feed_b')
            tween_color(card, 'bg', SHEET, 140, key='feed_bg', extra_widgets=surfaces[1:])

        for w in (shell, *surfaces, tag):
            w.bind('<Enter>', on_enter)
            w.bind('<Leave>', on_leave)


class Studio:
    def __init__(self, window, body):
        self.w, self.body = window, body
        self.home = tk.Frame(window.root, bg=PAPER, padx=24, pady=12)
        self.library = tk.Frame(window.root, bg=PAPER, padx=24, pady=14)
        self.folder = Path(os.getenv('LOCALAPPDATA', str(Path.home()))) / 'PianoWorkbench' / 'Studio'
        self.history_file = self.folder / 'projects.json'
        apply_keys(load_keys(self.folder))
        try:
            rows = json.loads(self.history_file.read_text(encoding='utf8'))
            self.history = [r for r in rows if isinstance(r, dict) and isinstance(r.get('file'), str)]
        except (OSError, ValueError, TypeError):
            self.history = []
        self.origin = ''
        self._lib_filter = '全部'
        self._visible_history = []
        self.recent = tk.StringVar(master=self.home)
        self.query = tk.StringVar(master=self.home)
        self.build_home()
        self.build_library()
        self.show_home(pulse=False)

    def build_home(self):
        home = self.home

        # Pack bottom strip first so it is always visible even at 800x600
        bottom_wrap = tk.Frame(home, bg=PAPER)
        bottom_wrap.pack(side='bottom', fill='x', pady=(6, 0))
        rule(bottom_wrap).pack(fill='x', pady=(0, 7))
        recent = tk.Frame(bottom_wrap, bg=PAPER)
        recent.pack(fill='x')
        tk.Label(recent, text='继续最近曲目', font=MEDIUM, fg=MUTED, bg=PAPER).pack(side='left', padx=(0, 10))
        self.recent_box = ttk.Combobox(recent, textvariable=self.recent, state='readonly')
        self.recent_box.pack(side='left', fill='x', expand=True)
        self.resume = ttk.Button(recent, text='继续制作 →', command=self.restore)
        self.resume.pack(side='left', padx=(8, 0))

        # 1. Atmospheric Hero Banner (focuses on Zhihu music insight + creation; no score preview)
        hero_shell = tk.Frame(home, bg=CARD_BORDER, padx=1, pady=1)
        hero_shell.pack(fill='x', pady=(0, 8))
        self.hero = HeroBanner(hero_shell, height=116)
        self.hero.pack(fill='x')

        # 2. Unified Zhihu Search Bar with smooth focus glow & placeholder
        search_shell = tk.Frame(home, bg=CARD_BORDER, padx=1, pady=1)
        search_shell.pack(fill='x', pady=(0, 6))
        self._search_shell = search_shell
        search_bar = tk.Frame(search_shell, bg=SHEET, padx=12, pady=6)
        search_bar.pack(fill='x')

        tk.Label(search_bar, text='知乎探索', font=MEDIUM, fg=GREEN, bg=SHEET).pack(side='left', padx=(0, 10))

        entry_wrap = tk.Frame(search_bar, bg=SHEET)
        entry_wrap.pack(side='left', fill='x', expand=True)
        entry = ttk.Entry(entry_wrap, textvariable=self.query)
        entry.pack(fill='x', expand=True)
        entry.bind('<Return>', lambda _: self.search())

        placeholder = tk.Label(
            entry_wrap,
            text='输入曲名、作曲家，或一个音乐问题（如：肖邦夜曲踏板怎么踩）',
            font=SUBTLE, fg='#8a968d', bg=SHEET, cursor='xterm',
        )
        placeholder.bind('<Button-1>', lambda _: entry.focus_set())

        def sync_placeholder(*_):
            if self.query.get() or entry.focus_get() == entry:
                placeholder.place_forget()
            else:
                placeholder.place(x=8, rely=0.5, anchor='w')

        self.query.trace_add('write', sync_placeholder)
        entry.bind('<FocusIn>', lambda _: (
            tween_color(search_shell, 'bg', GREEN, 150, key='search_focus'),
            sync_placeholder(),
        ))
        entry.bind('<FocusOut>', lambda _: (
            tween_color(search_shell, 'bg', CARD_BORDER, 160, key='search_focus'),
            sync_placeholder(),
        ))
        sync_placeholder()

        ttk.Button(search_bar, text='知乎直答 ↗', style='Soft.TButton',
                   command=lambda: self.search(section='answer')).pack(side='right', padx=(6, 0))
        ttk.Button(search_bar, text='对照检索 ↗', style='Primary.TButton',
                   command=self.search).pack(side='right', padx=(10, 0))

        # 3. Interactive Topic Chips
        topics_row = tk.Frame(home, bg=PAPER)
        topics_row.pack(fill='x', pady=(0, 8))
        tk.Label(topics_row, text='热门问题', font=SUBTLE, fg=MUTED, bg=PAPER).pack(side='left', padx=(2, 8))
        for question, short_label in TOPICS:
            PillButton(
                topics_row, short_label,
                command=lambda q=question: self.search(q),
                padx=10, pady=3,
            ).pack(side='left', padx=(0, 6))

        # 4. Two-Pillar Thematic Hub: Left (56% Zhihu Live Reader) × Right (44% Creative Workbench)
        pillars = tk.Frame(home, bg=PAPER)
        pillars.pack(fill='both', expand=True, pady=(0, 2))
        pillars.columnconfigure(0, weight=56, uniform='pillar')
        pillars.columnconfigure(1, weight=44, uniform='pillar')
        pillars.rowconfigure(0, weight=1)

        # --- Left Pillar: 知乎 · 了解音乐 (Quick Strip + Live Scrollable Content Reader) ---
        left_shell = tk.Frame(pillars, bg=CARD_BORDER, padx=1, pady=1)
        left_shell.grid(row=0, column=0, sticky='nsew', padx=(0, 7))
        tk.Frame(left_shell, bg=GREEN, height=2).pack(fill='x')
        left_card = tk.Frame(left_shell, bg=SHEET, padx=14, pady=10)
        left_card.pack(fill='both', expand=True)

        lh = tk.Frame(left_card, bg=SHEET)
        lh.pack(fill='x', pady=(0, 7))
        tk.Label(lh, text='知乎 · 了解音乐', font=SECTION, fg=INK, bg=SHEET).pack(side='left')
        self._key_badge = tk.Label(lh, text='', font=BADGE, fg=GREEN, bg=SAGE_SOFT, padx=7, pady=2)
        self._key_badge.pack(side='left', padx=(8, 0))
        ttk.Button(lh, text='知乎工作台 ↗', style='CardLink.TButton',
                   command=self.open_zhihu).pack(side='right')
        ttk.Button(lh, text='导入密钥', style='Compact.TButton',
                   command=self.open_key_dialog).pack(side='right', padx=(0, 6))

        # Compact horizontal 3-entry strip (never wastes vertical space!)
        quick_strip = tk.Frame(left_card, bg=SHEET)
        quick_strip.pack(fill='x', pady=(0, 7))
        for idx, (label, sec) in enumerate((
            ('双源对照检索 ↗', 'discover'),
            ('知乎音乐热榜 ↗', 'hot'),
            ('知乎直答问乐理 ↗', 'answer'),
        )):
            quick_strip.columnconfigure(idx, weight=1, uniform='zstrip')
            PillButton(
                quick_strip, label,
                command=lambda s=sec: self.open_zhihu(section=s),
                bg=PAPER_ALT, hover_bg=SAGE_SOFT, border='#dadfd2', hover_border=ACCENT_SOFT,
                fg=INK, hover_fg=GREEN, font=SUBTLE, padx=8, pady=4,
            ).grid(row=0, column=idx, sticky='ew', padx=(0 if idx == 0 else 5, 0))

        # Expandable Live Zhihu Feed (fills remaining space cleanly from 800x600 to 4K!)
        self.feed = ZhihuFeedPanel(left_card, self)
        self.feed.pack(fill='both', expand=True)
        self._sync_key_badge()

        # --- Right Pillar: 工房 · 创造音乐 ---
        right_shell = tk.Frame(pillars, bg=CARD_BORDER, padx=1, pady=1)
        right_shell.grid(row=0, column=1, sticky='nsew', padx=(7, 0))
        tk.Frame(right_shell, bg=ACCENT_SOFT, height=2).pack(fill='x')
        right_card = tk.Frame(right_shell, bg=SHEET, padx=14, pady=10)
        right_card.pack(fill='both', expand=True)

        rh = tk.Frame(right_card, bg=SHEET)
        rh.pack(fill='x', pady=(0, 7))
        tk.Label(rh, text='工房 · 创造音乐', font=SECTION, fg=INK, bg=SHEET).pack(side='left')
        self._flow_badge = tk.Label(rh, text='四步钢琴工作流', font=BADGE, fg=GREEN, bg=SAGE_SOFT, padx=7, pady=2)
        self._flow_badge.pack(side='left', padx=(8, 0))

        pipe_shell = tk.Frame(right_card, bg='#e3e6da', padx=1, pady=1)
        pipe_shell.pack(fill='x', pady=(0, 8))
        self.pipeline = WorkflowPulse(pipe_shell, height=60)
        self.pipeline.pack(fill='x')

        cta_row = tk.Frame(right_card, bg=SHEET)
        cta_row.pack(fill='x', pady=(0, 6))
        ttk.Button(
            cta_row, text='导入我的曲子（MP3 / MIDI / PDF）',
            style='Primary.TButton', command=self.pick,
        ).pack(fill='x')

        InteractiveRow(
            right_card,
            '打开内置示例 · 潮汐练习',
            '双手分解和弦 · 体验改编、评估与瀑布流',
            tag_text='示例',
            bg=SAGE_TINT, hover_bg='#e4efe7',
            border='#d3dfd6', hover_border=ACCENT_SOFT,
            command=self.demo,
        ).pack(fill='x', pady=(0, 8))

        # Scenario Quick-Launch Cards (adapts cleanly to 800x600, 1020x740, and maximized heights)
        self._scenarios_box = tk.Frame(right_card, bg=SHEET)
        self._scenarios_box.pack(fill='both', expand=True)
        tk.Label(self._scenarios_box, text='按创作场景直接进入', font=BADGE, fg=MUTED, bg=SHEET).pack(anchor='w', pady=(0, 5))

        scenarios = (
            ('MP3 录音智能扒谱', '分离钢琴声部，自动识拍并生成五线谱', '扒谱', [('录音 MP3', '*.mp3')]),
            ('MIDI / 原谱双手改编', '适配左右手跨度，突出主旋律声部织体', '改编', [('MIDI 与琴谱', '*.mid *.midi *.pdf')]),
            ('PDF 难度评估与瀑布流', '定位高负荷小节，开启流光瀑布流跟练', '评估', [('钢琴谱 PDF', '*.pdf')]),
        )
        self._scenario_rows = []
        for idx, (title, sub, badge, filetypes) in enumerate(scenarios):
            row = InteractiveRow(
                self._scenarios_box, title, sub,
                tag_text=badge, arrow='→',
                command=lambda ft=filetypes: self.pick(ft),
            )
            row.pack(fill='x', pady=(0 if idx == 0 else 5, 0))
            self._scenario_rows.append(row)

        def fit_home(event):
            compact = event.height < 590
            target_h = 102 if compact else 118
            if int(self.hero.cget('height')) != target_h:
                self.hero.configure(height=target_h)
            # Determine how many scenario rows fit cleanly without ever clipping halfway
            if event.height < 610:
                visible_count = 0
            elif event.height < 720:
                visible_count = 1
            elif event.height < 800:
                visible_count = 2
            else:
                visible_count = 3
            if visible_count == 0:
                if self._scenarios_box.winfo_manager():
                    self._scenarios_box.pack_forget()
            else:
                if not self._scenarios_box.winfo_manager():
                    self._scenarios_box.pack(fill='both', expand=True)
                for i, row in enumerate(self._scenario_rows):
                    want = i < visible_count
                    if want and not row.winfo_manager():
                        row.pack(fill='x', pady=(0 if i == 0 else 5, 0))
                    elif not want and row.winfo_manager():
                        row.pack_forget()

        home.bind('<Configure>', fit_home)

    def _sync_key_badge(self):
        ready, msg = gateway_status()
        self._key_badge.configure(
            text=msg,
            fg=GREEN if ready else '#7a5c2e',
            bg=SAGE_SOFT if ready else '#f3ebd8',
        )

    def open_key_dialog(self):
        def after_save():
            self._sync_key_badge()
            self.feed.load_hot(force=True)

        ZhihuConfigDialog(self.w.root, self.folder, after_save)

    def search(self, question=None, section='discover'):
        term = (question if question is not None else self.query.get()).strip()
        if term:
            self.query.set(term)
            if gateway_status()[0]:
                self.feed.load_query(term, kind='answer' if section == 'answer' else 'zhihu')
        self.open_zhihu(term, section=section)

    def open_zhihu(self, term='', section='discover'):
        from zhihu_web import open_workspace

        try:
            opened = open_workspace(term, section=section)
        except (OSError, ValueError):
            opened = False
        if not opened:
            messagebox.showerror('无法打开知乎工作台', '请检查 Windows 的默认浏览器设置。', parent=self.w.root)

    def build_library(self):
        top = tk.Frame(self.library, bg=PAPER)
        top.pack(fill='x', pady=(0, 10))
        title_box = tk.Frame(top, bg=PAPER)
        title_box.pack(side='left')
        tk.Label(title_box, text='我的曲目', font=TITLE, fg=INK, bg=PAPER).pack(anchor='w')
        tk.Label(
            title_box,
            text='管理本地扒谱、双手改编、难度评估与练习工程，双击即可进入谱面工作台。',
            font=SUBTLE, fg=MUTED, bg=PAPER,
        ).pack(anchor='w', pady=(2, 0))

        top_actions = tk.Frame(top, bg=PAPER)
        top_actions.pack(side='right', anchor='s')
        ttk.Button(top_actions, text='体验示例 · 潮汐练习', style='Soft.TButton',
                   command=self.demo).pack(side='left', padx=(0, 8))
        ttk.Button(top_actions, text='导入曲目', style='Primary.TButton',
                   command=self.pick).pack(side='left')

        # Stage filter pills strip
        filter_bar = tk.Frame(self.library, bg=PAPER)
        filter_bar.pack(fill='x', pady=(0, 8))
        tk.Label(filter_bar, text='按阶段筛选', font=SUBTLE, fg=MUTED, bg=PAPER).pack(side='left', padx=(0, 8))
        self._lib_filter_btns = {}
        for stage in ('全部', *STAGES):
            lbl = tk.Label(
                filter_bar, text=stage, font=SUBTLE, fg=MUTED, bg=SHEET,
                padx=11, pady=3, cursor='hand2',
                highlightbackground=CARD_BORDER, highlightthickness=1,
            )
            lbl.pack(side='left', padx=(0, 6))
            lbl.bind('<Button-1>', lambda _e, s=stage: self._set_library_filter(s))
            self._lib_filter_btns[stage] = lbl

        table_shell = tk.Frame(self.library, bg=CARD_BORDER, padx=1, pady=1)
        table_shell.pack(fill='both', expand=True, pady=(0, 10))
        table = tk.Frame(table_shell, bg=SHEET)
        table.pack(fill='both', expand=True)
        self.songs = ttk.Treeview(
            table, columns=('name', 'stage', 'file'),
            show='headings', selectmode='browse', style='Songs.Treeview',
        )
        for key, title, width in [('name', '曲名', 260), ('stage', '上次步骤', 110), ('file', '当前素材', 320)]:
            self.songs.heading(key, text=title, anchor='w')
            self.songs.column(key, width=width, minwidth=60)
        self.songs.tag_configure('odd', background='#f8f6ec')
        self.songs.tag_configure('even', background=SHEET)
        scroll = ttk.Scrollbar(table, command=self.songs.yview)
        self.songs.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.songs.pack(fill='both', expand=True)
        self.songs.bind('<Double-1>', lambda _: self.open_song())
        self.songs.bind('<Return>', lambda _: self.open_song())

        footer = tk.Frame(self.library, bg=PAPER)
        footer.pack(fill='x')
        self.library_status = ttk.Label(footer, foreground=MUTED)
        self.library_status.pack(side='left')
        self.open_button = ttk.Button(footer, text='打开曲目 →', style='Primary.TButton', command=self.open_song)
        self.open_button.pack(side='right')
        self.arrange_button = ttk.Button(footer, text='直接进入改编', style='Soft.TButton',
                                         command=lambda: self.open_song(force_mode='改编'))
        self.arrange_button.pack(side='right', padx=(0, 8))

    def _set_library_filter(self, stage):
        self._lib_filter = stage
        self._populate_library()

    def _populate_library(self):
        for stage, lbl in self._lib_filter_btns.items():
            active = stage == self._lib_filter
            lbl.configure(
                bg=GREEN if active else SHEET,
                fg='white' if active else MUTED,
                font=MEDIUM if active else SUBTLE,
                highlightbackground=GREEN if active else CARD_BORDER,
            )
        self.songs.delete(*self.songs.get_children())
        self._visible_history = [
            row for row in self.history
            if self._lib_filter == '全部' or row.get('mode') == self._lib_filter
        ]
        for i, row in enumerate(self._visible_history):
            self.songs.insert(
                '', 'end', iid=str(i),
                values=(Path(row.get('origin') or row['file']).stem, row['mode'], Path(row['file']).name),
                tags=('odd' if i % 2 else 'even',),
            )
        if self._visible_history:
            self.songs.selection_set('0')
        if not self.history:
            self.library_status.configure(text='导入录音或琴谱，开始第一首曲目。')
        elif self._lib_filter == '全部':
            self.library_status.configure(text=f'最近制作的 {len(self.history)} 首曲目')
        else:
            self.library_status.configure(
                text=f'「{self._lib_filter}」阶段共 {len(self._visible_history)} 首（全部 {len(self.history)} 首）'
            )
        state = 'normal' if self._visible_history else 'disabled'
        self.open_button.configure(state=state)
        self.arrange_button.configure(state=state)

    def _stop_home_motion(self):
        self.hero.stop()
        self.pipeline.stop()

    def _start_home_motion(self):
        self.hero.start()
        self.pipeline.start()

    def open_song(self, force_mode=None):
        selection = self.songs.selection()
        if selection:
            row = self._visible_history[int(selection[0])]
            target_row = dict(row)
            if force_mode and Path(target_row['file']).suffix.lower() in ('.mid', '.midi', '.pdf'):
                target_row['mode'] = force_mode
            self.enter(target_row.get('origin') or target_row['file'], target_row)

    def show_library(self):
        if self.w.busy:
            return
        self.save()
        self._stop_home_motion()
        self.home.pack_forget()
        self.body.pack_forget()
        self.library.pack(fill='both', expand=True)
        self.w.nav.select('我的曲目')
        self.w.nav.pulse()
        self._populate_library()

    def save(self):
        if not self.origin or not self.w.file.get():
            return
        row = {k: getattr(self.w, k).get() for k in FIELDS}
        row['origin'] = self.origin
        if self.w.next_action:
            row['next_action'] = [str(v) for v in self.w.next_action]
        self.history = [row] + [r for r in self.history if r.get('origin') != self.origin]
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            tmp = self.history_file.with_suffix('.tmp')
            tmp.write_text(json.dumps(self.history, ensure_ascii=False), encoding='utf8')
            tmp.replace(self.history_file)
        except OSError:
            self.w.status.set('无法保存最近曲目')

    def show_home(self, pulse=True):
        if self.w.busy:
            return
        self.save()
        self.body.pack_forget()
        self.library.pack_forget()
        self.w.nav.select('发现')
        if pulse:
            self.w.nav.pulse()
        self.home.pack(fill='both', expand=True)
        self._start_home_motion()
        self._sync_key_badge()
        self.recent_box['values'] = [
            f"{Path(r.get('origin') or r['file']).stem}   ·   {r['mode']}" for r in self.history[:12]
        ]
        if self.history:
            self.recent_box.current(0)
        else:
            self.recent.set('尚未导入曲目')
        self.resume.configure(state='normal' if self.history else 'disabled')
        # Non-blocking live hot feed fetch when keys/CLI are ready
        if gateway_status()[0] and not self.feed._live_items.get('hot') and not self.feed._loading:
            self.feed.load_hot()

    def workspace(self):
        self._stop_home_motion()
        self.home.pack_forget()
        self.library.pack_forget()
        self.w.nav.select('我的曲目')
        self.w.nav.pulse()
        self.body.pack(fill='both', expand=True)
        self.w.refresh()

    def restore(self):
        i = self.recent_box.current()
        if i < 0:
            return
        row = self.history[i]
        self.enter(row.get('origin') or row['file'], row)

    def enter(self, path, row=None):
        if self.w.busy:
            return
        self.w.clear_result()
        self.origin = str(path)
        for k, value in self.defaults.items():
            getattr(self.w, k).set(value)
        self.w.mode.set({'.mp3': '扒谱', '.pdf': '评估'}.get(Path(path).suffix.lower(), '改编'))
        self.w.file.set(str(path))
        if row:
            for k in FIELDS:
                if k in row:
                    getattr(self.w, k).set(row[k])
            action = row.get('next_action')
            if isinstance(action, list) and len(action) == 3 and Path(action[2]).is_file():
                self.w.next_action = tuple(action)
                self.w.advance.configure(text='继续' + action[1] + ' →')
        self.workspace()
        self.w.status.set('就绪' if Path(self.w.file.get()).is_file() else '文件已移动，请重新选择')

    def pick(self, filetypes=None):
        if self.w.busy:
            return
        types = filetypes or [('录音与琴谱', '*.mp3 *.pdf *.mid *.midi')]
        path = filedialog.askopenfilename(parent=self.w.root, title='导入曲目', filetypes=types)
        if path:
            self.enter(path)

    def demo(self):
        import shutil
        folder = self.folder / '示例'
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / DEMO.name
        if not path.exists():
            shutil.copyfile(DEMO, path)
        self.enter(path)
