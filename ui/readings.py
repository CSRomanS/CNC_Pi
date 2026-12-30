"""The main tab: live force, peak, units, zero and recording."""
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

import theme
from model import UNITS, show, when_text
from widgets import Button, Card, Choice, ReadingWindow, Text


class ReadingsTab(QWidget):
    zero_pressed = pyqtSignal()
    record_pressed = pyqtSignal()
    peak_reset = pyqtSignal()
    unit_changed = pyqtSignal(str)
    action = pyqtSignal(str)

    def __init__(self, unit, simulated):
        super().__init__()
        self.window_ = ReadingWindow(simulated)
        self.window_.action.connect(self.action)

        peak = Card(margins=(20, 12, 20, 16), spacing=0)
        peak.box.addWidget(Text("Peak push", 26, True, theme.SOFT))
        self.peak = Text("", 54, True, wrap=False)
        peak.box.addWidget(self.peak)
        self.peak.setFixedHeight(62)
        self.peak.setAlignment(Qt.AlignVCenter)
        peak.box.addSpacing(6)
        self.reset = Button("Reset peak", height=64, on=self.peak_reset.emit)
        peak.box.addWidget(self.reset)

        self.units = Choice(tuple(UNITS), unit)
        self.units.changed.connect(self.unit_changed)

        self.state = Card(margins=(20, 8, 12, 8), spacing=0)
        self.scale_text = Text("", 23, True)
        self.zero_text = Text("", 22, ink=theme.SOFT)
        self.state.box.addStretch(1)
        self.state.box.addWidget(self.scale_text)
        self.state.box.addWidget(self.zero_text)
        self.state.box.addStretch(1)

        self.zero = Button("Zero", "primary", 96, 36, self.zero_pressed.emit)
        self.record = Button("Record", "plain", 96, 32, self.record_pressed.emit)
        bottom = QHBoxLayout()
        bottom.setSpacing(12)
        for b in (self.zero, self.record):
            b.setFixedWidth(137)
            bottom.addWidget(b)

        side = QVBoxLayout()
        side.setSpacing(12)
        side.addWidget(peak)
        side.addWidget(self.units)
        side.addWidget(self.state, 1)
        side.addLayout(bottom)
        row = QHBoxLayout(self)
        row.setContentsMargins(theme.GAP, theme.GAP, theme.GAP, theme.GAP)
        row.setSpacing(theme.GAP)
        row.addWidget(self.window_, 1)
        holder = QWidget()
        holder.setFixedWidth(286)
        side.setContentsMargins(0, 0, 0, 0)
        holder.setLayout(side)
        row.addWidget(holder)

    def _peak(self, text, size):
        self.peak.setText(text)
        self.peak.setFont(theme.font(size, True))
        self.peak.setWordWrap(size < 30)

    def refresh(self, view, cal, store, grams, trail, signal, peak, zeroing, recording=None):
        """recording: seconds since Record was pressed, or None."""
        unit = self.units.chosen
        self.window_.show_view(view, grams, unit, trail, signal)

        usable = cal.usable
        if peak.signal is not None and usable:
            self._peak(f"{show(max(0.0, cal.grams(peak.signal)), unit)} {unit}", 50)
        else:
            self._peak(peak.note or "None yet", 24)
        self.reset.setEnabled(peak.signal is not None and usable)

        fill, ink = theme.CARD, theme.INK
        if cal.scale is None:
            self.scale_text.setText("Not calibrated")
            fill = theme.AMBER
        elif cal.provisional:
            self.scale_text.setText("Scale is from pulling only")
            fill = theme.AMBER
        else:
            entry = store.history()[0]
            top = entry.get("top")
            self.scale_text.setText(f"Calibrated up to {top / 1000:g} kg" if top else "Calibrated")
        if cal.zero is None or cal.zero_needed:
            self.zero_text.setText("Needs a new zero")
            fill = theme.AMBER
        else:
            self.zero_text.setText("Zeroed " + when_text(store.zero_at()))
        self.zero_text.ink(ink if fill == theme.AMBER else theme.SOFT)
        if recording is not None:
            self.zero_text.setText(f"Recording {int(recording) // 60}:{int(recording) % 60:02d}")
            self.zero_text.ink(theme.RED if fill == theme.CARD else ink)
        self.state.set_fill(fill)

        live = view.level in ("ok", "warn", "setup")
        self.zero.setEnabled(live and not zeroing)
        self.zero.setText("Hold still\u2026" if zeroing else "Zero")
        self.zero.setFont(theme.font(26 if zeroing else 36, True))
        kind = "plain" if recording is None else "danger"
        if kind != self.record.kind:
            self.record.restyle(kind)
            self.record.setText("Record" if recording is None else "Stop")
        self.record.setEnabled(recording is not None or view.number)
