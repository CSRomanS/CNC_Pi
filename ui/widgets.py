"""The drawn parts: the reading window, buttons, keypad, live check panel and pop-up questions."""
import time

from PyQt5.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QFontMetricsF, QPainter, QPen, QPolygonF
from PyQt5.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout,
                             QWidget)

import theme
from model import RATED_G, UNITS, load_text, show
from theme import color, font


class Button(QPushButton):
    def __init__(self, text, kind="plain", height=68, size=28, on=None):
        super().__init__(text)
        self.setFont(font(size, True))
        self.setMinimumHeight(height)
        self.setFocusPolicy(Qt.NoFocus)
        self.restyle(kind)
        if on:
            self.clicked.connect(lambda: on())

    def restyle(self, kind):
        self.kind = kind
        back, text, down, edge = theme.styles()[kind]
        self.setStyleSheet(theme.button_css(back, text, down, edge))


class Text(QLabel):
    def __init__(self, text="", size=24, strong=False, ink=theme.INK, wrap=True):
        super().__init__(text)
        self.setFont(font(size, strong))
        self.ink(ink)
        self.setWordWrap(wrap)
        self.setTextFormat(Qt.PlainText)

    def ink(self, name):
        if name == getattr(self, "_ink", None):
            return
        self._ink = name
        self.setStyleSheet(f"color: {name}; background: transparent;")


class Card(QFrame):
    """A rounded panel. fill can change at any time."""

    def __init__(self, fill=theme.CARD, margins=(20, 16, 20, 16), spacing=8, row=False):
        super().__init__()
        self.fill = fill
        self.box = QHBoxLayout(self) if row else QVBoxLayout(self)
        self.box.setContentsMargins(*margins)
        self.box.setSpacing(spacing)

    def set_fill(self, fill):
        if fill != self.fill:
            self.fill = fill
            self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(color(self.fill))
        p.drawRoundedRect(QRectF(self.rect()), 12, 12)


class Choice(QWidget):
    """A row of joined buttons, one of them chosen."""
    changed = pyqtSignal(str)

    def __init__(self, options, chosen, height=68, size=30):
        super().__init__()
        self.buttons = {}
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        for name in options:
            b = QPushButton(name)
            b.setFont(font(size, True))
            b.setMinimumHeight(height)
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(lambda _, n=name: self.choose(n, tell=True))
            row.addWidget(b, 1)
            self.buttons[name] = b
        self.choose(chosen)

    def choose(self, name, tell=False):
        self.chosen = name
        for n, b in self.buttons.items():
            on = n == name
            b.setStyleSheet(theme.button_css(theme.INK if on else theme.CARD, "white" if on else theme.INK,
                                             theme.INK if on else "#DCE4E7", theme.INK if on else "#8496A1"))
        if tell:
            self.changed.emit(name)


def digit_cell(metrics):
    return 0.95 * max(metrics.horizontalAdvance(c) for c in "0123456789")


def draw_number(p, text, right, baseline, size):
    """Digits in equal cells, so the number doesn't shuffle sideways as it changes. Returns the left edge."""
    f = font(size, True)
    p.setFont(f)
    m = QFontMetricsF(f)
    cell = digit_cell(m)
    x = right
    for c in reversed(text):
        own = m.horizontalAdvance(c)
        width = cell if c.isdigit() else own
        x -= width
        p.drawText(QPointF(x + (width - own) / 2, baseline), c)
    return x


def number_width(text, size):
    m = QFontMetricsF(font(size, True))
    cell = digit_cell(m)
    return sum(cell if c.isdigit() else m.horizontalAdvance(c) for c in text)


class ReadingWindow(QWidget):
    """The dark window with the force, how close it is to the limit, and the last 30 seconds.

    When the force can't be trusted there is no number at all: the window says what is wrong and what to do.
    """
    action = pyqtSignal(str)
    SPAN = 30
    LOOK = {  # level: (window, text, soft text)
        "ok": (theme.GLASS, "#FFFFFF", theme.GLASS_SOFT),
        "hold": (theme.GLASS, "#5E7481", theme.GLASS_SOFT),
        "wait": (theme.GLASS, "#FFFFFF", theme.GLASS_SOFT),
        "setup": (theme.AMBER, theme.INK, theme.INK),
        "warn": (theme.AMBER, theme.INK, theme.INK),
        "danger": (theme.RED, "#FFFFFF", "#FFFFFF"),
        "fault": (theme.RED, "#FFFFFF", "#FFFFFF"),
    }
    ACTIONS = {"calibrate": "Go to calibration", "recheck": "Try again now"}

    def __init__(self, simulated=False):
        super().__init__()
        self.simulated = simulated
        self.view, self.grams, self.unit, self.trail, self.signal = None, 0.0, "kg", [], None
        self.button = Button("", "glass", 84, 32, self._act)
        self.button.setParent(self)
        self.button.hide()

    def _act(self):
        self.action.emit(self.view.action)

    def show_view(self, view, grams, unit, trail, signal):
        """trail: [(seconds ago, grams)], newest last."""
        self.view, self.grams, self.unit, self.trail, self.signal = view, grams, unit, trail, signal
        label = "" if view.number else self.ACTIONS.get(view.action, "")
        self.button.setVisible(bool(label))
        if label:
            self.button.setText(label)
            self._place()
        self.update()

    def resizeEvent(self, _):
        self._place()

    def _place(self):
        self.button.setGeometry(32, self.height() - 32 - 84, 330, 84)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        back, ink, soft = self.LOOK[self.view.level if self.view else "wait"]
        p.setPen(Qt.NoPen)
        p.setBrush(color(back))
        p.drawRoundedRect(QRectF(self.rect()), 14, 14)
        if self.view is None:
            return
        if self.view.number:
            self._number(p, ink, soft)
        else:
            self._message(p, ink, soft)
        if self.simulated:
            f = font(24, True)
            w = QFontMetricsF(f).horizontalAdvance("SIMULATED") + 28
            box = QRectF(self.width() - w - 20, 18, w, 38)
            p.setPen(Qt.NoPen)
            p.setBrush(color(theme.SIM))
            p.drawRoundedRect(box, 8, 8)
            p.setPen(Qt.white)
            p.setFont(f)
            p.drawText(box, Qt.AlignCenter, "SIMULATED")

    def _message(self, p, ink, soft):
        w = self.width() - 64
        p.setPen(color(ink))
        p.setFont(font(54, True))
        title = p.boundingRect(QRectF(32, 72, w, 200), Qt.TextWordWrap, self.view.title)
        p.drawText(QRectF(32, 72, w, 200), Qt.TextWordWrap, self.view.title)
        p.setPen(color(soft))
        p.setFont(font(30))
        p.drawText(QRectF(32, title.bottom() + 16, w, 220), Qt.TextWordWrap, self.view.advice)
        if self.view.code in ("uncalibrated", "zero_needed", "cal_unreadable") and self.signal is not None:
            p.setFont(font(24))
            p.drawText(QRectF(380, self.height() - 116, self.width() - 412, 84), Qt.AlignRight | Qt.AlignVCenter,
                       f"Raw signal\n{self.signal:.4f} mV/V".replace("-", "\u2212"))

    def _number(self, p, ink, soft):
        w, view = self.width(), self.view
        p.setPen(color(ink if view.level in ("warn", "danger") else soft))
        if view.title:
            p.setFont(font(38 if view.level != "hold" else 30, True))
            text = view.title
        else:
            p.setFont(font(30, True))
            text = "No load" if abs(self.grams) < 30 else "Push" if self.grams > 0 else "Pull"
        p.drawText(QRectF(28, 16, w - 56, 48), Qt.AlignLeft | Qt.AlignVCenter, text)

        digits = show(self.grams, self.unit)
        size, unit_size = 196, 76
        unit_w = QFontMetricsF(font(unit_size, True)).horizontalAdvance("kg")
        while number_width(digits, size) > w - 56 - unit_w - 14:
            size -= 4
        p.setPen(color(ink))
        draw_number(p, digits, w - 28 - unit_w - 14, 232, size)
        p.setFont(font(unit_size, True))
        p.drawText(QPointF(w - 28 - unit_w, 232), self.unit)

        share = abs(self.grams) / RATED_G
        label = f"{share * 100:.0f}% of 200 kg"
        p.setFont(font(24))
        p.setPen(color(soft))
        p.drawText(QRectF(w - 28 - 170, 256, 170, 32), Qt.AlignRight | Qt.AlignVCenter, label)
        bar = QRectF(28, 266, w - 56 - 182, 12)
        p.setPen(Qt.NoPen)
        p.setBrush(color(ink, 60))
        p.drawRoundedRect(bar, 6, 6)
        if share > 0.002:
            p.setBrush(color(theme.TRACE if view.level in ("ok", "hold") else ink))
            p.drawRoundedRect(QRectF(bar.x(), bar.y(), max(12, bar.width() * min(1, share)), 12), 6, 6)
        self._graph(p, QRectF(28, 304, w - 56, self.height() - 304 - 18), ink, soft)

    def _graph(self, p, area, ink, soft):
        per, _, _ = UNITS[self.unit]
        points = [(ago, g / per) for ago, g in self.trail if ago <= self.SPAN]
        values = [v for _, v in points] or [0.0]
        floor = 1000 / per                              # never zoom in closer than 1 kg
        top, bottom = max(max(values), 0.0), min(min(values), 0.0)
        if top - bottom < floor:
            top = bottom + floor
        pad = (top - bottom) * 0.06
        top, bottom = top + pad, bottom - pad
        step = next(s * 10 ** e for e in range(-2, 7) for s in (1, 2, 5) if (top - bottom) / (s * 10 ** e) <= 3.4)

        f = font(22)
        p.setFont(f)
        ticks = [n * step for n in range(int(bottom / step) - 1, int(top / step) + 2)
                 if bottom <= n * step <= top]
        names = [f"{t:,.{max(0, 1 if step < 1 else 0)}f}".replace("-", "\u2212") for t in ticks]
        left = area.x() + max(QFontMetricsF(f).horizontalAdvance(n) for n in names) + 12
        plot = QRectF(left, area.y() + 4, area.right() - left, area.height() - 36)

        def y(v):
            return plot.bottom() - (v - bottom) / (top - bottom) * plot.height()

        for t, name in zip(ticks, names):
            p.setPen(QPen(color(soft, 190 if abs(t) < step / 2 else 70), 1.5))
            p.drawLine(QPointF(plot.left(), y(t)), QPointF(plot.right(), y(t)))
            p.setPen(color(soft))
            p.drawText(QRectF(area.x(), y(t) - 15, left - 12 - area.x(), 30), Qt.AlignRight | Qt.AlignVCenter, name)
        under = QRectF(plot.left(), plot.bottom() + 4, plot.width(), 30)
        p.drawText(under, Qt.AlignLeft | Qt.AlignVCenter, f"{self.SPAN} s ago")
        p.drawText(under, Qt.AlignRight | Qt.AlignVCenter, "now")

        p.setPen(QPen(color(theme.TRACE if self.view.level in ("ok", "hold") else ink), 3, Qt.SolidLine,
                      Qt.RoundCap, Qt.RoundJoin))
        line, last = QPolygonF(), None
        for ago, v in points:
            if last is not None and last - ago > 0.5:   # leave a gap where there were no readings
                p.drawPolyline(line)
                line = QPolygonF()
            line.append(QPointF(plot.right() - ago / self.SPAN * plot.width(), y(v)))
            last = ago
        p.drawPolyline(line)


class LivePanel(QWidget):
    """During calibration: the live signal, and whether it is steady."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(104)
        self.state, self.title, self.detail, self.progress, self.signal = "wait", "Waiting for readings", "", 0.0, None

    def set(self, state, title, detail, progress, signal):
        """signal is the live reading in mV/V, always shown unless it can't be trusted."""
        self.state, self.title, self.detail, self.progress, self.signal = state, title, detail, progress, signal
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        w, h = self.width(), self.height()
        p.setPen(Qt.NoPen)
        p.setBrush(color(theme.RED if self.state == "fault" else theme.GLASS))
        p.drawRoundedRect(QRectF(self.rect()), 12, 12)
        p.setPen(color(theme.GREEN_LIGHT if self.state == "steady" else theme.AMBER if self.state == "doubt" else "#FFFFFF"))
        p.setFont(font(34, True))
        p.drawText(QRectF(22, 10, w - 44, 44), Qt.AlignLeft | Qt.AlignVCenter, self.title)
        if self.signal is not None:
            p.setPen(color("#FFFFFF"))
            p.setFont(font(28, True))
            p.drawText(QRectF(22, 10, w - 44, 44), Qt.AlignRight | Qt.AlignVCenter,
                       f"{self.signal:.4f} mV/V".replace("-", "\u2212"))
        p.setPen(color({"fault": "#FFFFFF", "doubt": theme.AMBER}.get(self.state, theme.GLASS_SOFT)))
        p.setFont(font(24, self.state == "doubt"))
        p.drawText(QRectF(22, 52, w - 44, 32), Qt.AlignLeft | Qt.AlignVCenter, self.detail)
        if self.state != "fault":
            p.setPen(Qt.NoPen)
            p.setBrush(color(theme.GLASS_LINE))
            p.drawRoundedRect(QRectF(22, h - 15, w - 44, 6), 3, 3)
            p.setBrush(color(theme.GREEN_LIGHT if self.state == "steady" else theme.TRACE))
            if self.progress > 0.02:
                p.drawRoundedRect(QRectF(22, h - 15, (w - 44) * self.progress, 6), 3, 3)


class Keypad(QWidget):
    """Number entry made for a finger. The Pi has no keyboard."""
    changed = pyqtSignal()

    def __init__(self, unit="kg"):
        super().__init__()
        self.text = ""
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(8)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.entry = Text("", 38, True, wrap=False)
        self.entry.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.entry.setFixedHeight(62)
        top.addWidget(self.entry, 1)
        self.units = Choice(("g", "kg"), unit, 62, 26)
        self.units.setFixedWidth(160)
        self.units.changed.connect(lambda _: self.changed.emit())
        top.addWidget(self.units)
        box.addLayout(top)
        grid = QGridLayout()
        grid.setSpacing(8)
        for i, key in enumerate("789456123.0\u232b"):
            grid.addWidget(Button("Delete" if key == "\u232b" else key, "key", 62, 24 if key == "\u232b" else 32,
                                  lambda k=key: self.press(k)), i // 3, i % 3)
        box.addLayout(grid)
        self._paint()

    def press(self, key):
        if key == "\u232b":
            self.text = self.text[:-1]
        elif key == "." and "." in self.text:
            return
        elif len(self.text) < 7:
            self.text += key
        self._paint()
        self.changed.emit()

    def clear(self):
        self.text = ""
        self._paint()
        self.changed.emit()

    def _paint(self):
        self.entry.setText(self.text or "0")
        ink = theme.INK if self.text else "#8496A1"
        self.entry.setStyleSheet(f"color: {ink}; background: white; border: 2px solid #8496A1; "
                                 "border-radius: 10px; padding: 0 14px;")

    @property
    def grams(self):
        try:
            return float(self.text) * (1000 if self.units.chosen == "kg" else 1)
        except ValueError:
            return None


class Question(QWidget):
    """A question laid over the whole screen. Blocks everything behind it until answered."""

    def __init__(self, window, title, body, buttons):
        """buttons: [(label, kind, function or None)], the safest last."""
        super().__init__(window)
        self.setGeometry(window.rect())
        card = Card(margins=(32, 28, 32, 28), spacing=14)
        card.setFixedWidth(720)
        card.box.addWidget(Text(title, 40, True))
        card.box.addWidget(Text(body, 27, ink=theme.SOFT))
        card.box.addSpacing(12)
        stacked = len(buttons) > 2
        row = QVBoxLayout() if stacked else QHBoxLayout()
        row.setSpacing(12)
        for label, kind, run in buttons:
            row.addWidget(Button(label, kind, 76, 28, lambda r=run: self._answer(r)))
        card.box.addLayout(row)
        box = QVBoxLayout(self)
        box.addWidget(card, 0, Qt.AlignCenter)
        self.show()
        self.raise_()

    def _answer(self, run):
        self.hide()
        self.setParent(None)
        self.deleteLater()
        if run:
            run()

    def paintEvent(self, _):
        QPainter(self).fillRect(self.rect(), color(theme.GLASS, 190))

    def mousePressEvent(self, event):
        event.accept()


class Toast(QLabel):
    """A short message near the bottom of the screen that goes away by itself."""

    def __init__(self, window):
        super().__init__(window)
        self.setFont(font(28, True))
        self.setAlignment(Qt.AlignCenter)
        self.setWordWrap(True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)      # a tap goes to the button underneath
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self.hide)
        self.hide()

    def say(self, text, good=True, seconds=4):
        self.setText(text)
        self.setStyleSheet(f"background: {theme.GREEN if good else theme.RED}; color: white; "
                           "border-radius: 12px; padding: 14px 26px;")
        width = min(self.parent().width() - 80, QFontMetricsF(self.font()).horizontalAdvance(text) + 80)
        self.setFixedWidth(int(width))
        self.adjustSize()
        self.move((self.parent().width() - self.width()) // 2, self.parent().height() - self.height() - 28)
        self.show()
        self.raise_()
        self.timer.start(int(seconds * 1000))


def clear_layout(layout):
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().hide()
            item.widget().deleteLater()
        elif item.layout():
            clear_layout(item.layout())


def grow(widget, across=True, down=True):
    fill, keep = QSizePolicy.Expanding, QSizePolicy.Preferred
    widget.setSizePolicy(fill if across else keep, fill if down else keep)
    return widget
