"""Top navigation with fluid tab indicator and animated score-stage rail."""
import tkinter as tk

from motion import TransitionRibbon, ease_out_cubic, lerp_color, tween_color, tween_value
from paper_style import (
    ACCENT as GREEN,
    ACCENT_SOFT,
    BODY,
    DESK as PAPER,
    INK,
    MEDIUM,
    MUTED,
    SERIF,
    SUBTLE,
)

LINE = '#c4c9ba'
STAGES = ('扒谱', '改编', '评估', '练习')


def rule(parent, vertical=False):
    return tk.Frame(parent, bg=LINE, width=1, height=1)


class Navigation:
    def __init__(self, root, discover, library):
        self.frame = tk.Frame(root, bg=PAPER)
        self.frame.pack(fill='x', padx=20)
        bar = tk.Frame(self.frame, bg=PAPER)
        bar.pack(fill='x', pady=(10, 4))
        self._bar = bar

        self._mark = tk.Canvas(bar, width=36, height=28, highlightthickness=0, bg=PAPER, cursor='hand2')
        self._mark.pack(side='left', padx=(4, 7))
        self._mark_keys = []
        for x in (5, 15, 25):
            stem = self._mark.create_line(x + 2, 4, x + 2, 25, fill=INK)
            head = self._mark.create_rectangle(x, 3, x + 5, 17, fill=INK, outline=INK)
            self._mark_keys.append((stem, head))
        self._mark.bind('<Enter>', self._wave_logo)
        self._mark.bind('<Button-1>', lambda _: discover())

        brand = tk.Label(bar, text='琴谱工房', font=SERIF, fg=INK, bg=PAPER, cursor='hand2')
        brand.pack(side='left')
        brand.bind('<Button-1>', lambda _: discover())

        rule(bar).pack(side='left', fill='y', padx=18, pady=5)

        self.buttons = {}
        self._selected = None
        for name, fn in [('发现', discover), ('我的曲目', library)]:
            button = tk.Button(
                bar, text=name, command=fn, font=BODY, fg=INK, bg=PAPER,
                activebackground=PAPER, activeforeground=GREEN, relief='flat',
                borderwidth=0, highlightthickness=0, cursor='hand2', padx=10, pady=3
            )
            button.pack(side='left', padx=(0, 10))
            button.bind('<Enter>', lambda _e, k=name: self._hover(k, True))
            button.bind('<Leave>', lambda _e, k=name: self._hover(k, False))
            self.buttons[name] = button

        tk.Label(bar, text='知乎 · 了解与创造音乐', font=SUBTLE, fg=MUTED, bg=PAPER).pack(side='right', padx=(8, 4))

        # Smoothly gliding active-tab indicator strip above the hairline rule
        self._indicator = tk.Canvas(self.frame, height=3, bg=PAPER, highlightthickness=0, bd=0)
        self._indicator.pack(fill='x')
        self._ind_span = None
        self._indicator.bind('<Configure>', lambda _: self._sync_indicator(animate=False))

        self.ribbon = TransitionRibbon(self.frame, bg=PAPER, track=LINE, accent=GREEN, glow=ACCENT_SOFT)
        self.ribbon.pack(fill='x')

    def _wave_logo(self, _event=None):
        # Play a gentle staggered green ripple across the three piano keys.
        for idx, (stem, head) in enumerate(self._mark_keys):
            def highlight(s=stem, h=head):
                if not self._mark.winfo_exists():
                    return
                self._mark.itemconfigure(s, fill=GREEN)
                self._mark.itemconfigure(h, fill=GREEN, outline=GREEN)
                self._mark.after(180, lambda: self._restore_key(s, h))

            self._mark.after(idx * 65, highlight)

    def _restore_key(self, stem, head):
        if not self._mark.winfo_exists():
            return
        self._mark.itemconfigure(stem, fill=INK)
        self._mark.itemconfigure(head, fill=INK, outline=INK)

    def _hover(self, name, entering):
        if name == self._selected:
            return
        btn = self.buttons[name]
        tween_color(btn, 'fg', GREEN if entering else INK, 120, key=f'nav_hover_{name}')

    def _target_span(self):
        if self._selected not in self.buttons:
            return None
        btn = self.buttons[self._selected]
        w = btn.winfo_width()
        if w <= 1:
            return None
        x0 = btn.winfo_x() + 6
        x1 = btn.winfo_x() + w - 6
        return (float(x0), float(x1))

    def _draw_indicator(self, x0, x1):
        self._indicator.delete('all')
        if x1 > x0:
            self._indicator.create_rectangle(x0, 0, x1, 3, fill=GREEN, outline='')

    def _sync_indicator(self, animate=True):
        target = self._target_span()
        if target is None:
            self._indicator.after(20, lambda: self._sync_indicator(animate=False) if self._indicator.winfo_exists() else None)
            return
        if not animate or self._ind_span is None:
            self._ind_span = target
            self._draw_indicator(*target)
            return
        start = self._ind_span

        def step(t):
            x0 = start[0] + (target[0] - start[0]) * t
            x1 = start[1] + (target[1] - start[1]) * t
            self._ind_span = (x0, x1)
            self._draw_indicator(x0, x1)

        tween_value(self._indicator, 0.0, 1.0, 200, step, easing=ease_out_cubic, key='nav_slide')

    def pulse(self):
        self.ribbon.pulse(260)

    def select(self, name):
        changed = name != self._selected
        self._selected = name
        for key, button in self.buttons.items():
            active = name == key
            button.configure(font=MEDIUM if active else BODY)
            tween_color(button, 'fg', GREEN if active else INK, 140, key=f'nav_sel_{key}')
        self._sync_indicator(animate=changed)


class StageRail(tk.Canvas):
    def __init__(self, parent, mode, change):
        super().__init__(parent, bg=PAPER, height=62, width=160, highlightthickness=0, takefocus=True)
        self.mode = mode
        self.change = change
        self.allowed = ()
        self._hovered = None
        self._dot_x = None
        self._ripple = 0.0
        self._last_stage = None
        self.bind('<Configure>', lambda _: self.paint(animate=False))
        self.bind('<FocusIn>', lambda _: self.paint(animate=False))
        self.bind('<FocusOut>', lambda _: self.paint(animate=False))
        self.bind('<Left>', lambda _: self.travel(-1))
        self.bind('<Right>', lambda _: self.travel(1))

    def travel(self, delta):
        if self.mode.get() in self.allowed:
            idx = self.allowed.index(self.mode.get()) + delta
            if 0 <= idx < len(self.allowed):
                self.activate(self.allowed[idx])
        return 'break'

    def activate(self, name):
        if name in self.allowed:
            self.mode.set(name)
            self.change()

    def _xs(self, width):
        left = max(29, width * 0.085)
        right = width - max(32, width * 0.075)
        return [left + (right - left) * i / 3 for i in range(4)]

    def _on_stage_hover(self, name, entering):
        new_hover = name if entering else (None if self._hovered == name else self._hovered)
        if new_hover != self._hovered:
            self._hovered = new_hover
            self.configure(cursor='hand2' if self._hovered else '')
            self._render()

    def paint(self, animate=True):
        width = self.winfo_width()
        if width < 5:
            return
        xs = self._xs(width)
        current = self.mode.get()
        idx = STAGES.index(current) if current in STAGES else 0
        target_x = xs[idx]

        if not animate or self._dot_x is None or self._last_stage is None:
            self._dot_x = target_x
            self._ripple = 0.0
            self._last_stage = current
            self._render()
            return

        if current != self._last_stage:
            start_x = self._dot_x
            self._last_stage = current

            def slide(val):
                self._dot_x = val
                self._render()

            def trigger_ripple():
                def expand(r):
                    self._ripple = r
                    self._render()
                tween_value(self, 0.01, 1.0, 260, expand,
                            easing=ease_out_cubic,
                            on_done=lambda: (setattr(self, '_ripple', 0.0), self._render()),
                            key='rail_ripple')

            tween_value(self, start_x, target_x, 210, slide,
                        easing=ease_out_cubic, on_done=trigger_ripple, key='rail_slide')
        else:
            self._dot_x = target_x
            self._render()

    def _render(self):
        self.delete('all')
        width = self.winfo_width()
        if width < 5:
            return
        xs = self._xs(width)
        current = self.mode.get()
        active_x = self._dot_x if self._dot_x is not None else xs[0]

        # Base hairline track + active progress segment
        self.create_line(xs[0], 44, xs[-1], 44, fill=LINE, width=1.5)
        if active_x > xs[0] + 1:
            self.create_line(xs[0], 44, active_x, 44, fill=ACCENT_SOFT, width=2)

        # Keep item order per stage tag strictly: [0]=hit rect, [1]=label text, [2]=oval dot
        for name, x in zip(STAGES, xs):
            chosen = name == current
            allowed = name in self.allowed
            hovered = name == self._hovered and allowed
            color = GREEN if (chosen or hovered) else INK if allowed else '#7d8378'

            self.create_rectangle(x - 28, 0, x + 28, 58, outline='', fill='', tags=(name,))
            self.create_text(
                x, 17, text=name, fill=color,
                font='PaperCurrentStage' if chosen else 'PaperStage', tags=(name,)
            )
            dot_fill = GREEN if chosen else ('#e3ede6' if hovered else PAPER)
            dot_outline = GREEN if (chosen or hovered) else ('#838a79' if allowed else '#b2b6ab')
            r = 6.5 if chosen else (6.5 if hovered else 5.5)
            self.create_oval(
                x - r, 44 - r, x + r, 44 + r,
                fill=dot_fill, outline=dot_outline,
                width=1.5 if (chosen or hovered) else 1, tags=(name,)
            )

            if self.focus_get() == self and chosen:
                self.create_line(x - 13, 29, x + 13, 29, fill=GREEN, width=1.5)

            if allowed:
                self.tag_bind(name, '<Button-1>', lambda _, stage=name: self.activate(stage))
                self.tag_bind(name, '<Enter>', lambda _, stage=name: self._on_stage_hover(stage, True))
                self.tag_bind(name, '<Leave>', lambda _, stage=name: self._on_stage_hover(stage, False))

        # Smoothly gliding solid bead during transition
        if current in STAGES:
            target_x = xs[STAGES.index(current)]
            if abs(active_x - target_x) > 1.2:
                self.create_oval(active_x - 6.5, 37.5, active_x + 6.5, 50.5, fill=GREEN, outline=GREEN)
            if self._ripple > 0.0:
                rr = 6.5 + 11.0 * self._ripple
                ring_color = lerp_color(GREEN, PAPER, self._ripple)
                self.create_oval(target_x - rr, 44 - rr, target_x + rr, 44 + rr,
                                 outline=ring_color, width=1.5)
