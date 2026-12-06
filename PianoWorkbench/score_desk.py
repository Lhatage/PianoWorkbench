"""Score-first canvas, visual arrangement controls, and transport shared across stages."""
from pathlib import Path
import os
import tkinter as tk
from tkinter import ttk
import pymupdf

from line_nav import GREEN, INK, PAPER, SERIF, StageRail, rule
from motion import ease_out_cubic, tween_value
from paper_style import (
    ACCENT_DARK,
    ACCENT_SOFT,
    BADGE,
    BODY,
    CARD_BORDER,
    LATIN,
    MEDIUM,
    MUTED,
    PAPER_ALT,
    SAGE_SOFT,
    SAGE_TINT,
    SECTION,
    SHEET,
    SMALL,
    SUBTLE,
    TRACK,
    paper_image,
)
from player_window import clock

QUESTIONS = {
    '扒谱': '怎样听出合奏中的主旋律？',
    '改编': '怎样让主旋律更清楚？',
    '评估': '怎样判断一首钢琴曲的难度？',
    '练习': '如何练习双手节奏不同的乐句？',
}


def _estimate_white_span(value_str, unit):
    """Estimate natural-key span (in white keys, e.g. 8 = octave) for visual preview."""
    raw = (value_str or '').strip()
    if not raw:
        return 8.0
    try:
        num = float(raw)
    except ValueError:
        return 8.0
    if unit == '度':
        return max(3.0, min(12.0, num))
    if unit == '半音':
        # 12 semitones ~ 8th (octave), 7 semitones ~ 5th
        return max(3.0, min(12.0, 1.0 + num * (7.0 / 12.0)))
    # cm: ~18.5cm is an octave (8th), ~2.35cm per white key
    return max(3.0, min(12.0, 1.0 + num / 2.35))


class SpanVisualizer(tk.Canvas):
    """Miniature animated piano-key reach visualizer for the Arrangement sidebar."""

    BLACK_OFFSETS = {0, 1, 3, 4, 5}  # C#, D#, F#, G#, A# within 7-key octave

    def __init__(self, parent, *, height=54):
        super().__init__(parent, height=height, bg=PAPER_ALT, highlightthickness=0, bd=0)
        self._span = 8.0
        self._target = 8.0
        self.bind('<Configure>', lambda _: self._draw())

    def set_span(self, value_str, unit, animate=True):
        target = _estimate_white_span(value_str, unit)
        if abs(target - self._target) < 0.05:
            self._draw()
            return
        self._target = target
        if not animate or not self.winfo_ismapped():
            self._span = target
            self._draw()
            return
        start = self._span

        def step(val):
            self._span = val
            self._draw()

        tween_value(self, start, target, 180, step, easing=ease_out_cubic, key='span_vis')

    def _draw(self):
        if not self.winfo_exists():
            return
        w, h = self.winfo_width(), self.winfo_height()
        if w < 40 or h < 24:
            return
        self.delete('all')
        self.create_rectangle(0, 0, w, h, fill=PAPER_ALT, outline='')

        num_keys = 12  # C4..G5
        pad_x = 8
        top_y = 17
        bot_y = h - 5
        kw = (w - pad_x * 2) / num_keys
        reach_keys = max(2, min(num_keys, round(self._span)))
        end_idx = reach_keys - 1

        # Draw white keys
        for i in range(num_keys):
            x0 = pad_x + i * kw
            x1 = x0 + kw
            in_span = i <= end_idx
            is_edge = i in (0, end_idx)
            fill = '#cde3d4' if is_edge else ('#e7f2ea' if in_span else SHEET)
            self.create_rectangle(x0, top_y, x1, bot_y, fill=fill, outline='#bcc5b8', width=1)

        # Draw black keys
        bh = (bot_y - top_y) * 0.58
        for i in range(num_keys - 1):
            if (i % 7) in self.BLACK_OFFSETS:
                cx = pad_x + (i + 1) * kw
                bw = kw * 0.58
                in_span = i < end_idx
                fill = '#254a3c' if in_span else '#303b36'
                self.create_rectangle(cx - bw / 2, top_y, cx + bw / 2, top_y + bh, fill=fill, outline='')

        # Smooth animated botanical-green arch showing reach from key 0 to current _span
        x_start = pad_x + kw * 0.5
        x_end = pad_x + max(1.0, min(num_keys - 0.5, self._span - 0.5)) * kw
        mid_x = (x_start + x_end) / 2
        self.create_line(x_start, top_y - 2, mid_x, 4, x_end, top_y - 2,
                         fill=GREEN, width=1.8, smooth=True)
        self.create_oval(x_start - 2.5, top_y - 4.5, x_start + 2.5, top_y + 0.5, fill=GREEN, outline='')
        self.create_oval(x_end - 2.5, top_y - 4.5, x_end + 2.5, top_y + 0.5, fill=GREEN, outline='')
        self.create_text(w - 8, 9, text=f'≈ {self._span:.0f} 度', fill=GREEN, font=BADGE, anchor='e')


class Paper(tk.Frame):
    def __init__(self, parent):
        super().__init__(parent, bg=SHEET)
        self.path = None
        self.page = 0
        self.count = 0
        self.key = None
        self.timer = None
        self.message = '导入琴谱后在这里读谱'
        self.canvas = tk.Canvas(self, bg=SHEET, highlightthickness=0, width=320, height=150)
        self.scroll = ttk.Scrollbar(self, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scroll.set)
        self.scroll.pack(side='right', fill='y')
        self.canvas.pack(fill='both', expand=True)
        self.canvas.bind('<Configure>', self.schedule)
        self.canvas.bind('<MouseWheel>', lambda e: self.canvas.yview_scroll(-int(e.delta / 120) * 3, 'units'))

    def schedule(self, event=None):
        if self.timer:
            self.after_cancel(self.timer)
        self.timer = self.after(60, self.render)

    def load(self, path, mode):
        self.path = Path(path) if path and Path(path).suffix.lower() == '.pdf' else None
        self.message = '完成扒谱后在这里核对谱面' if mode == '扒谱' else '生成双手版后在这里读谱'
        self.page = self.count = 0
        self.key = None
        self.canvas.yview_moveto(0)
        self.render()

    def turn(self, delta):
        if 0 <= self.page + delta < self.count:
            self.page += delta
            self.canvas.yview_moveto(0)
            self.render()

    def render(self):
        self.timer = None
        c = self.canvas
        w = c.winfo_width()
        if w < 5:
            return
        signature = (self.path, self.page, w, c.winfo_height())
        if signature == self.key:
            return
        self.key = signature
        c.delete('all')
        if self.path:
            try:
                with pymupdf.open(self.path) as doc:
                    self.count = len(doc)
                    pg = doc[self.page]
                    zoom = max(.1, (w - 12) / pg.rect.width)
                    pix = pg.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csRGB, alpha=False)
                    self.photo = paper_image(c, pix)
                    c.create_image(w / 2, 0, anchor='n', image=self.photo)
                    c.configure(scrollregion=(0, 0, w, pix.height))
                    self.label.set(f'{self.page + 1} / {self.count}')
                    return
            except (OSError, ValueError, RuntimeError, IndexError):
                message = '谱页无法打开，请检查文件'
        else:
            message = self.message
        self.label.set('—')
        c.configure(scrollregion=(0, 0, w, c.winfo_height()))
        c.create_text(w / 2, c.winfo_height() / 2, text=message, fill='#607369', font=BODY)


def compose(w, root):
    outer = ttk.Frame(root, padding=(20, 8))
    head = tk.Frame(outer, bg=PAPER)
    head.pack(fill='x', padx=8, pady=(2, 0))
    w.title = ttk.Label(head, font=LATIN)
    w.title.pack(side='left', anchor='w')
    w.byline = ttk.Label(head, font='PaperCaption', foreground='#536255')
    w.byline.pack(side='left', anchor='s', padx=(12, 0), pady=(0, 4))

    main = ttk.Frame(outer)
    main.pack(fill='both', expand=True, pady=(4, 0))
    main.columnconfigure(0, weight=71, uniform='desk')
    main.columnconfigure(2, weight=29, uniform='desk')
    main.rowconfigure(1, weight=1)

    w.rail = StageRail(main, w.mode, w.refresh)
    w.rail.grid(row=0, column=0, sticky='ew', pady=(0, 6))

    left = ttk.Frame(main)
    left.grid(row=1, column=0, sticky='nsew')
    book_frame = tk.Frame(left, bg=CARD_BORDER, padx=1, pady=1)
    book_frame.pack(fill='both', expand=True)
    w.book = ttk.Notebook(book_frame, style='Paper.TNotebook')
    w.book.pack(fill='both', expand=True)
    w.paper = Paper(w.book)
    w.paper.label = tk.StringVar(master=root)
    report = ttk.Frame(w.book)
    w.book.add(w.paper, text='  乐谱  ')
    w.book.add(report, text='  处理结果  ')
    w.text = tk.Text(report, wrap='word', width=15, height=4, relief='flat', padx=14, pady=12, font=BODY, bg=SHEET, state='disabled')
    sb = ttk.Scrollbar(report, command=w.text.yview)
    sb.pack(side='right', fill='y')
    w.text.configure(yscrollcommand=sb.set)
    w.text.pack(fill='both', expand=True)

    rule(left).pack(fill='x', pady=(6, 0))
    transport = ttk.Frame(left)
    transport.pack(fill='x', pady=(6, 0))

    def preview(view):
        w.preview_view = view
        w.play_on_open = view == '只看乐谱'
        w.start('预览')

    from PIL import Image, ImageDraw, ImageTk

    def make_play_icon(fill):
        image = Image.new('RGBA', (88, 88))
        pen = ImageDraw.Draw(image)
        pen.ellipse((3, 3, 85, 85), fill=fill)
        pen.polygon(((35, 24), (35, 64), (65, 44)), fill='white')
        return ImageTk.PhotoImage(image.resize((38, 38), Image.Resampling.LANCZOS))

    w.play_icon = make_play_icon(GREEN)
    w.play_icon_hover = make_play_icon(ACCENT_DARK)
    w.listen = tk.Button(
        transport, image=w.play_icon, text='同步试听',
        command=lambda: preview('只看乐谱'),
        bg=PAPER, activebackground=PAPER, relief='flat', borderwidth=0, cursor='hand2',
    )
    w.listen.bind('<Enter>', lambda _: w.listen.configure(image=w.play_icon_hover) if str(w.listen.cget('state')) != 'disabled' else None)
    w.listen.bind('<Leave>', lambda _: w.listen.configure(image=w.play_icon))
    w.listen.pack(side='left')

    w.waterfall = ttk.Button(
        transport, text='✦ 钢琴瀑布流', style='Soft.TButton',
        command=lambda: preview('乐谱与瀑布流'),
    )
    for text, offset in [('›', 1), ('页码', 0), ('‹', -1)]:
        if offset:
            ttk.Button(transport, text=text, width=3, style='Link.TButton',
                       command=lambda d=offset: w.paper.turn(d)).pack(side='right')
        else:
            ttk.Label(transport, textvariable=w.paper.label).pack(side='right', padx=8)

    divider = rule(main)
    divider.grid(row=1, column=1, sticky='ns', padx=(12, 0))
    side = ttk.Frame(main, padding=(14, 0, 0, 0))
    side.grid(row=1, column=2, sticky='nsew')

    # --- Action Dock packed first at bottom so primary CTA is ALWAYS reachable ---
    w.actions = ttk.Frame(side)
    w.actions.pack(side='bottom', fill='x', pady=(4, 0))
    w.run = ttk.Button(w.actions, command=lambda: w.start(w.mode.get()), style='Primary.TButton')
    w.run.pack(fill='x')
    w.compare = ttk.Button(w.actions, text='只检查 MIDI 速度', command=lambda: w.start('速度检查'))
    w.peaks = ttk.Button(w.actions, text='负荷峰值', command=lambda: w.start('负荷峰值'))
    w.advance = ttk.Button(side, command=w.next_stage, style='Primary.TButton')
    w.report_switch = ttk.Button(
        side, text='查看处理结果', style='Link.TButton',
        command=lambda: w.book.select(0 if w.book.index('current') == 1 else 1),
    )
    w.book.bind('<<NotebookTabChanged>>', lambda _: w.report_switch.configure(text='返回乐谱' if w.book.index('current') == 1 else '查看处理结果'))
    w.openbtn = ttk.Button(side, text='打开结果 ↗', style='Link.TButton', command=lambda: os.startfile(w.output))
    w.openbtn.pack(side='bottom', anchor='w')
    w.openbtn.state(['disabled'])

    # --- Card 1: Arrangement / Stage Settings Studio Card ---
    cfg_shell = tk.Frame(side, bg=CARD_BORDER, padx=1, pady=1)
    cfg_shell.pack(fill='x', pady=(0, 8))
    tk.Frame(cfg_shell, bg=GREEN, height=2).pack(fill='x')
    cfg_card = tk.Frame(cfg_shell, bg=SHEET, padx=12, pady=10)
    cfg_card.pack(fill='x')

    cfg_head = tk.Frame(cfg_card, bg=SHEET)
    cfg_head.pack(fill='x', pady=(0, 8))
    w.settings_title = tk.Label(cfg_head, font=SECTION, fg=INK, bg=SHEET)
    w.settings_title.pack(side='left')
    ttk.Button(cfg_head, text='详细设置…', style='CardLink.TButton',
               command=lambda: (w.options.deiconify(), w.options.lift())).pack(side='right')

    w.quick = tk.Frame(cfg_card, bg=SHEET)
    w.quick.pack(fill='x')

    # Hand-Span Controls + Live Mini Keyboard Visualizer + One-Click Presets
    w.quick_hand = tk.Frame(w.quick, bg=SHEET)
    hand_grid = tk.Frame(w.quick_hand, bg=SHEET)
    hand_grid.pack(fill='x')
    for i, (name, var, unit) in enumerate([('左手', w.left, w.lunit), ('右手', w.right, w.runit)]):
        hand_label = tk.Label(hand_grid, text=name + '跨度', font=SUBTLE, fg=INK, bg=SHEET)
        hand_label.grid(row=i, column=0, pady=3, sticky='w')
        if not i:
            w.quick_hand_label = hand_label
        ttk.Entry(hand_grid, textvariable=var, width=5).grid(row=i, column=1, padx=4)
        cb = ttk.Combobox(hand_grid, textvariable=unit, values=('度', '半音', 'cm'), width=4, state='readonly')
        cb.grid(row=i, column=2)
        if i:
            w.quick_right = hand_grid.grid_slaves(row=i, column=1)[0]
            w.quick_unit = cb
            w.right_span_widgets = (hand_label, w.quick_right, cb)

    # Preset chips for quick piano reach selection
    preset_row = tk.Frame(w.quick_hand, bg=SHEET)
    preset_row.pack(fill='x', pady=(6, 4))
    tk.Label(preset_row, text='快捷手型', font=BADGE, fg=MUTED, bg=SHEET).pack(side='left', padx=(0, 5))

    def apply_preset(deg):
        w.left.set(str(deg))
        w.lunit.set('度')
        if w.split.get():
            w.right.set(str(deg))
            w.runit.set('度')

    preset_btns = {}
    for deg, label in ((7, '七度'), (8, '八度'), (9, '九度'), (10, '十度')):
        pbtn = tk.Label(
            preset_row, text=label, font=BADGE, fg=GREEN, bg=SAGE_TINT,
            padx=6, pady=2, cursor='hand2',
            highlightbackground='#cfe0d3', highlightthickness=1,
        )
        pbtn.pack(side='left', padx=(0, 4))
        pbtn.bind('<Button-1>', lambda _e, d=deg: apply_preset(d))
        preset_btns[deg] = pbtn

    # Mini animated piano span keyboard preview
    vis_shell = tk.Frame(w.quick_hand, bg='#dfe4d8', padx=1, pady=1)
    vis_shell.pack(fill='x', pady=(2, 5))
    w.span_vis = SpanVisualizer(vis_shell, height=52)
    w.span_vis.pack(fill='x')

    def sync_span_preview(*_):
        val = w.left.get()
        unit = w.lunit.get()
        w.span_vis.set_span(val, unit, animate=True)
        for deg, pbtn in preset_btns.items():
            active = unit == '度' and (val.strip() == str(deg) or (deg == 8 and not val.strip()))
            pbtn.configure(
                bg=GREEN if active else SAGE_TINT,
                fg='white' if active else GREEN,
                highlightbackground=GREEN if active else '#cfe0d3',
            )

    w.left.trace_add('write', sync_span_preview)
    w.lunit.trace_add('write', sync_span_preview)
    sync_span_preview()

    # Inline split-hand toggle + quick BPM field
    split_row = tk.Frame(w.quick_hand, bg=SHEET)
    split_row.pack(fill='x', pady=(2, 0))
    ttk.Checkbutton(split_row, text='左右手分别设置', variable=w.split, command=w.refresh).pack(side='left')

    bpm_row = tk.Frame(w.quick_hand, bg=SHEET)
    bpm_row.pack(fill='x', pady=(6, 0))
    tk.Label(bpm_row, text='参考 BPM', font=SUBTLE, fg=MUTED, bg=SHEET).pack(side='left', padx=(0, 6))
    ttk.Entry(bpm_row, textvariable=w.bpm, width=7).pack(side='left')
    tk.Label(bpm_row, text='留空沿用原速', font=BADGE, fg=MUTED, bg=SHEET).pack(side='left', padx=(6, 0))

    # Transcription & Practice stage quick frames
    w.quick_input = tk.Frame(w.quick, bg=SHEET)
    tk.Label(w.quick_input, text='录音类型', font=SUBTLE, fg=INK, bg=SHEET).pack(anchor='w')
    ttk.Combobox(w.quick_input, textvariable=w.recording,
                 values=('纯钢琴（推荐）', '器乐合奏／弦乐／电吉他'),
                 width=20, state='readonly').pack(fill='x', pady=4)

    w.quick_bars = tk.Frame(w.quick, bg=SHEET)
    tk.Label(w.quick_bars, text='练习小节', font=SUBTLE, fg=INK, bg=SHEET).pack(anchor='w')
    ttk.Entry(w.quick_bars, textvariable=w.measures, width=18).pack(fill='x', pady=4)
    tk.Label(w.quick_bars, text='例：2、5–8、12', font=BADGE, fg=MUTED, bg=SHEET).pack(anchor='w')

    # --- Card 2: Zhihu Contextual Insight Card ---
    zhihu_shell = tk.Frame(side, bg=CARD_BORDER, padx=1, pady=1)
    zhihu_shell.pack(fill='x', pady=(0, 6))
    tk.Frame(zhihu_shell, bg=ACCENT_SOFT, height=2).pack(fill='x')
    zhihu_box = tk.Frame(zhihu_shell, bg=SHEET, padx=12, pady=9)
    zhihu_box.pack(fill='x')
    tk.Label(zhihu_box, text='知乎编配经验', font=SECTION, fg=INK, bg=SHEET).pack(anchor='w', pady=(0, 3))
    w.question = tk.Label(zhihu_box, wraplength=192, justify='left', font=SUBTLE, fg=MUTED, bg=SHEET)
    w.question.pack(anchor='w', pady=(0, 6))
    zhihu_links = tk.Frame(zhihu_box, bg=SHEET)
    zhihu_links.pack(fill='x')
    ttk.Button(zhihu_links, text='相关回答 ↗', style='CardLink.TButton',
               command=lambda: w.studio.search(QUESTIONS[w.mode.get()])).pack(side='left')
    ttk.Button(zhihu_links, text='直答拆解 ↗', style='CardLink.TButton',
               command=lambda: w.studio.search(QUESTIONS[w.mode.get()], section='answer')).pack(side='left', padx=(8, 0))

    def fit_sidebar(event):
        compact = event.height < 520
        if compact != (int(side.grid_info()['row']) == 0):
            for widget in (side, divider):
                widget.grid_configure(row=0 if compact else 1, rowspan=2 if compact else 1)
        if compact and vis_shell.winfo_manager():
            vis_shell.pack_forget()
        elif not compact and not vis_shell.winfo_manager():
            vis_shell.pack(fill='x', pady=(2, 5), before=split_row)

    main.bind('<Configure>', fit_sidebar)

    w.timer_label = ttk.Label(transport, text='同步试听', font=SMALL)
    w.timer_label.pack(side='left', padx=(8, 8))
    w.seek = tk.Canvas(transport, height=20, width=40, highlightthickness=0, bg=PAPER)
    w.seek.pack(side='left', fill='x', expand=True, padx=(0, 8))

    drag_player = None
    resume = False

    def move_seek(event):
        if drag_player is None or w.player is not drag_player:
            return
        fraction = (event.x - 8) / max(1, w.seek.winfo_width() - 16)
        drag_player.pos = drag_player.list.duration * min(1, max(0, fraction))
        drag_player.manual_page = None
        drag_player.draw(True)
        sync_transport(w)

    def start_seek(event):
        nonlocal drag_player, resume
        p = w.player
        if p is None or w.busy:
            return
        resume = p.running
        if p.guard(p.pause):
            drag_player = p
            move_seek(event)

    def finish_seek(event):
        nonlocal drag_player
        p = drag_player
        if p is not None and w.player is p:
            move_seek(event)
            if resume and p.pos < p.list.duration:
                p.guard(p.play)
        drag_player = None

    w.seek.bind('<ButtonPress-1>', start_seek)
    w.seek.bind('<B1-Motion>', move_seek)
    w.seek.bind('<ButtonRelease-1>', finish_seek)
    w.seek.bind('<Configure>', lambda _: sync_transport(w))
    ttk.Label(outer, textvariable=w.status, foreground='#456056', wraplength=750).pack(anchor='w', pady=(4, 0))
    return outer


def sync_transport(w):
    p = w.player
    seek = w.seek
    width = seek.winfo_width()
    pos, total = (p.pos, p.list.duration) if p else (0, 0)
    key = (width, round(pos, 1), total)
    if key == getattr(w, 'transport_key', None):
        return
    w.transport_key = key
    seek.delete('all')
    seek.create_line(8, 10, max(8, width - 8), 10, fill=TRACK, width=3, capstyle='round')
    seek.configure(cursor='hand2' if p else '')
    w.timer_label.configure(text=f'{clock(pos)} / {clock(total)}' if p else '同步试听')
    if p:
        x = 8 + max(0, width - 16) * min(1, pos / max(.001, total))
        seek.create_line(8, 10, x, 10, fill=GREEN, width=3, capstyle='round')
        seek.create_oval(x - 5, 5, x + 5, 15, fill=SHEET, outline=GREEN, width=2)
