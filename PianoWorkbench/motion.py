"""Lightweight easing, color tweening, and fluid transition helpers for Tk."""
import math
import tkinter as tk


def clamp(value, low=0.0, high=1.0):
    return max(low, min(high, value))


def ease_out_cubic(t):
    t = clamp(t)
    return 1.0 - (1.0 - t) ** 3


def ease_in_out_cubic(t):
    t = clamp(t)
    return 4 * t * t * t if t < 0.5 else 1.0 - ((-2 * t + 2) ** 3) / 2


def hex_to_rgb(color):
    value = color.lstrip('#')
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def rgb_to_hex(rgb):
    r, g, b = (max(0, min(255, round(c))) for c in rgb)
    return f'#{r:02x}{g:02x}{b:02x}'


def lerp_color(start, end, t):
    t = clamp(t)
    a, b = hex_to_rgb(start), hex_to_rgb(end)
    return rgb_to_hex((a[0] + (b[0] - a[0]) * t,
                       a[1] + (b[1] - a[1]) * t,
                       a[2] + (b[2] - a[2]) * t))


def tween_value(widget, start, end, duration_ms, apply_fn, *,
                easing=ease_out_cubic, on_done=None, key='_tween'):
    """Smoothly interpolate a float value on a Tk widget using after()."""
    if not widget.winfo_exists():
        return
    timers = getattr(widget, '_motion_timers', None)
    if timers is None:
        timers = {}
        widget._motion_timers = timers
    prev = timers.pop(key, None)
    if prev is not None:
        try:
            widget.after_cancel(prev)
        except tk.TclError:
            pass
    steps = max(1, round(duration_ms / 16))
    step_ms = max(12, round(duration_ms / steps))

    def tick(step=1):
        if not widget.winfo_exists():
            timers.pop(key, None)
            return
        progress = step / steps
        val = start + (end - start) * easing(progress)
        try:
            apply_fn(val)
        except tk.TclError:
            timers.pop(key, None)
            return
        if step < steps:
            timers[key] = widget.after(step_ms, tick, step + 1)
        else:
            timers.pop(key, None)
            if on_done:
                on_done()

    timers[key] = widget.after(1, tick, 1)


def tween_color(widget, option, target, duration_ms=150, *,
                key=None, start=None, extra_widgets=()):
    """Smoothly interpolate a color option (e.g. 'bg' or 'fg') on one or more widgets."""
    if not widget.winfo_exists():
        return
    if start is None:
        try:
            current = widget.cget(option)
            if isinstance(current, str) and current.startswith('#') and len(current) == 7:
                start = current
            else:
                r, g, b = widget.winfo_rgb(current)
                start = rgb_to_hex((r / 257.0, g / 257.0, b / 257.0))
        except tk.TclError:
            start = target
    if start.lower() == target.lower():
        return
    targets = (widget, *extra_widgets)

    def apply(val):
        color = lerp_color(start, target, val)
        for item in targets:
            if item.winfo_exists():
                item.configure(**{option: color})

    tween_value(widget, 0.0, 1.0, duration_ms, apply, key=key or f'color:{option}')


class InteractiveRow(tk.Frame):
    """A refined paper list-row with smooth hover tint, accent bar, and sliding arrow."""

    def __init__(self, parent, title, subtitle, *, command,
                 bg='#fbf9f0', hover_bg='#f1f5ee', accent='#245b46',
                 ink='#252b27', muted='#5a6b63', border='#dde1d5',
                 hover_border='#a7bea9', tag_text='', badge_bg='#e7efe9',
                 arrow='→', font_title='PaperMedium', font_sub='PaperSubtle'):
        super().__init__(parent, bg=border, padx=1, pady=1, cursor='hand2')
        self._bg = bg
        self._hover_bg = hover_bg
        self._border = border
        self._hover_border = hover_border
        self._accent = accent
        self._ink = ink
        self._muted = muted
        self._command = command
        self._hovered = False

        self.inner = tk.Frame(self, bg=bg, padx=11, pady=6, cursor='hand2')
        self.inner.pack(fill='both', expand=True)

        self.bar = tk.Frame(self.inner, bg=bg, width=3, cursor='hand2')
        self.bar.pack(side='left', fill='y', padx=(0, 10))

        text_box = tk.Frame(self.inner, bg=bg, cursor='hand2')
        text_box.pack(side='left', fill='both', expand=True)

        top_row = tk.Frame(text_box, bg=bg, cursor='hand2')
        top_row.pack(fill='x')
        self.title_lbl = tk.Label(top_row, text=title, font=font_title, fg=ink, bg=bg, anchor='w', cursor='hand2')
        self.title_lbl.pack(side='left')
        self._surfaces = [self.inner, text_box, top_row, self.title_lbl]

        if tag_text:
            self.tag_lbl = tk.Label(top_row, text=tag_text, font='PaperBadge',
                                    fg=accent, bg=badge_bg, padx=6, pady=1, cursor='hand2')
            self.tag_lbl.pack(side='left', padx=(8, 0))
        else:
            self.tag_lbl = None

        self.sub_lbl = tk.Label(text_box, text=subtitle, font=font_sub, fg=muted, bg=bg, anchor='w', cursor='hand2')
        self.sub_lbl.pack(fill='x', pady=(1, 0))
        self._surfaces.append(self.sub_lbl)

        self.arrow_canvas = tk.Canvas(self.inner, width=22, height=22, bg=bg, highlightthickness=0, cursor='hand2')
        self.arrow_canvas.pack(side='right', padx=(6, 0))
        self._arrow_id = self.arrow_canvas.create_text(9, 11, text=arrow, fill=muted, font=font_title)
        self._arrow_x = 9.0
        self._surfaces.append(self.arrow_canvas)

        all_bind = [self, *self._surfaces, self.bar]
        if self.tag_lbl is not None:
            all_bind.append(self.tag_lbl)
        for w in all_bind:
            w.bind('<Enter>', self._on_enter)
            w.bind('<Leave>', self._on_leave)
            w.bind('<Button-1>', self._on_click)

    def _pointer_inside(self):
        try:
            px, py = self.winfo_pointerxy()
            rx, ry = self.winfo_rootx(), self.winfo_rooty()
            return rx <= px <= rx + self.winfo_width() and ry <= py <= ry + self.winfo_height()
        except tk.TclError:
            return False

    def _on_enter(self, _event=None):
        if self._hovered:
            return
        self._hovered = True
        self._animate(True)

    def _on_leave(self, _event=None):
        if not self._hovered or self._pointer_inside():
            return
        self._hovered = False
        self._animate(False)

    def _animate(self, active):
        bg_end = self._hover_bg if active else self._bg
        border_end = self._hover_border if active else self._border
        bar_end = self._accent if active else self._bg
        title_end = self._accent if active else self._ink
        arrow_end = 14.0 if active else 9.0
        arrow_color = self._accent if active else self._muted

        tween_color(self, 'bg', border_end, 140, key='row_border')
        tween_color(self.inner, 'bg', bg_end, 140, key='row_bg', extra_widgets=self._surfaces[1:])
        tween_color(self.bar, 'bg', bar_end, 150, key='row_bar')
        tween_color(self.title_lbl, 'fg', title_end, 140, key='row_title')
        start_x = self._arrow_x

        def move_arrow(val):
            self._arrow_x = val
            self.arrow_canvas.coords(self._arrow_id, val, 11)
            self.arrow_canvas.itemconfigure(self._arrow_id, fill=arrow_color)

        tween_value(self.arrow_canvas, start_x, arrow_end, 150, move_arrow, key='row_arrow')

    def _on_click(self, _event=None):
        # Quick tactile flash
        self.configure(bg=self._accent)
        self.after(95, lambda: self.configure(bg=self._hover_border if self._hovered else self._border) if self.winfo_exists() else None)
        if self._command:
            self._command()


class PillButton(tk.Frame):
    """Tactile pill chip button with smooth hover tint and border highlight."""

    def __init__(self, parent, text, command, *,
                 bg='#fbf9f0', hover_bg='#e7efe9', border='#d3d8cb',
                 hover_border='#6b8f7a', fg='#3c4d44', hover_fg='#1d4d3b',
                 font='PaperSubtle', padx=11, pady=4):
        super().__init__(parent, bg=border, padx=1, pady=1, cursor='hand2')
        self._bg = bg
        self._hover_bg = hover_bg
        self._border = border
        self._hover_border = hover_border
        self._fg = fg
        self._hover_fg = hover_fg
        self._command = command
        self._hovered = False

        self.label = tk.Label(self, text=text, font=font, fg=fg, bg=bg,
                              padx=padx, pady=pady, cursor='hand2')
        self.label.pack(fill='both', expand=True)

        for w in (self, self.label):
            w.bind('<Enter>', self._enter)
            w.bind('<Leave>', self._leave)
            w.bind('<Button-1>', self._click)

    def _enter(self, _=None):
        if self._hovered:
            return
        self._hovered = True
        tween_color(self, 'bg', self._hover_border, 130, key='pill_b')
        tween_color(self.label, 'bg', self._hover_bg, 130, key='pill_bg')
        tween_color(self.label, 'fg', self._hover_fg, 130, key='pill_fg')

    def _leave(self, _=None):
        try:
            px, py = self.winfo_pointerxy()
            rx, ry = self.winfo_rootx(), self.winfo_rooty()
            if rx <= px <= rx + self.winfo_width() and ry <= py <= ry + self.winfo_height():
                return
        except tk.TclError:
            return
        self._hovered = False
        tween_color(self, 'bg', self._border, 140, key='pill_b')
        tween_color(self.label, 'bg', self._bg, 140, key='pill_bg')
        tween_color(self.label, 'fg', self._fg, 140, key='pill_fg')

    def _click(self, _=None):
        if self._command:
            self._command()


class TransitionRibbon(tk.Canvas):
    """A hairline 2px botanical-green shimmer sweep shown during view switches."""

    def __init__(self, parent, *, bg='#f2f1e9', track='#c4c9ba', accent='#245b46', glow='#79b49a'):
        super().__init__(parent, height=2, bg=bg, highlightthickness=0, bd=0)
        self._track = track
        self._accent = accent
        self._glow = glow
        self._progress = None
        self.bind('<Configure>', lambda _: self._paint())
        self._paint()

    def pulse(self, duration_ms=280):
        def step(val):
            self._progress = val
            self._paint()

        def finish():
            self._progress = None
            self._paint()

        tween_value(self, 0.0, 1.0, duration_ms, step, easing=ease_in_out_cubic, on_done=finish, key='ribbon')

    def _paint(self):
        self.delete('all')
        w = max(2, self.winfo_width())
        self.create_line(0, 1, w, 1, fill=self._track, width=1)
        if self._progress is None:
            return
        t = self._progress
        head = w * min(1.0, t * 1.25)
        tail = w * max(0.0, (t - 0.22) * 1.28)
        if head > tail + 1:
            self.create_line(tail, 1, head, 1, fill=self._glow, width=2)
            mid = tail + (head - tail) * 0.28
            self.create_line(mid, 1, head, 1, fill=self._accent, width=2)
