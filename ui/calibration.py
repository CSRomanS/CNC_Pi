"""The calibration tab: a home page that keeps zero and scale apart, and a step-by-step guide for the scale."""
import time
from collections import deque

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QGridLayout, QHBoxLayout, QStackedLayout, QVBoxLayout, QWidget

import theme
from model import BIG_ZERO_SHIFT_G, Session, Steady, TYPICAL_SCALE, capture, error_text, load_text, when_text
from widgets import Button, Card, Keypad, LivePanel, Question, Text, clear_layout

PATIENCE = 12        # seconds of unsteady readings before the user may record one anyway
SETTLE = 30          # seconds for the foam under the tip to relax after the arm stops


def minus(signal):
    return f"{signal:.4f}".replace("-", "\u2212")


def column(spacing=12):
    box = QVBoxLayout()
    box.setContentsMargins(0, 0, 0, 0)
    box.setSpacing(spacing)
    return box


class CalibrationTab(QWidget):
    zero_pressed = pyqtSignal()
    finished = pyqtSignal()               # go to the readings
    said = pyqtSignal(str, bool)

    def __init__(self, store):
        super().__init__()
        self.store = store
        self.session, self.step = None, "home"
        self.steady, self.unsteady_since = Steady(), None
        self.recent = deque(maxlen=1200)      # (time, signal): enough to look back over the typing of a number
        self.typing_since = self.moved_at = None
        self.just_added = False               # a point was added and the arm hasn't moved since
        self.view = self.live = self.keypad = self.record = None
        self.unit = "kg"
        self.page = None
        self.box = QStackedLayout(self)
        self.go("home")

    # ---- pages ----
    def go(self, step):
        self.step = step
        self.live = self.keypad = self.record = None
        self.steady.reset()
        self.unsteady_since = self.typing_since = None
        self.moved_at, self.just_added = time.monotonic(), False
        old, self.page = self.page, QWidget()
        getattr(self, "_" + step)(self.page)
        self.box.addWidget(self.page)
        self.box.setCurrentWidget(self.page)
        if old:
            self.box.removeWidget(old)
            old.deleteLater()
        self.update_live()

    @property
    def measuring(self):
        return self.step in ("empty", "foam", "points", "down", "rezero")

    def _home(self, page):
        cal, store = self.store.cal, self.store
        row = QHBoxLayout(page)
        row.setContentsMargins(theme.GAP, theme.GAP, theme.GAP, theme.GAP)
        row.setSpacing(theme.GAP)

        zero = Card(margins=(24, 18, 24, 20), spacing=8)
        zero.setFixedWidth(330)
        zero.box.addWidget(Text("Zero", 44, True))
        zero.box.addWidget(Text("What the cell reads with nothing touching the tip.", 26))
        zero.box.addWidget(Text("Take a new one whenever the cell is moved or something is added to it.", 24,
                                ink=theme.SOFT))
        zero.box.addStretch(1)
        bad = cal.zero is None or cal.zero_needed
        zero.box.addWidget(Text("Needed now" if bad else "Set " + when_text(store.zero_at()), 26, True,
                                theme.RED if bad else theme.INK))
        self.home_zero = Button("Zero", "primary", 84, 36, self.zero_pressed.emit)
        zero.box.addWidget(self.home_zero)
        row.addWidget(zero)

        scale = Card(margins=(24, 18, 24, 20), spacing=8)
        scale.box.addWidget(Text("Scale", 44, True))
        scale.box.addWidget(Text("How much the signal grows for each gram. Setting it never changes the zero.", 26))
        scale.box.addWidget(Text(self._scale_status(), 26, True,
                                 theme.INK if cal.scale and cal.scale > 0 else theme.RED))
        scale.box.addStretch(1)
        scale.box.addWidget(Text("Press the tip onto a digital scale and type what it shows. The number pad "
                                 "comes up in step 3.", 26))
        scale.box.addWidget(Button("Calibrate on the arm", "primary", 96, 38, lambda: self.start("arm")))
        others = QHBoxLayout()
        others.setSpacing(12)
        others.addWidget(Button("Use weights on a bench", height=66, size=24, on=lambda: self.start("bench")), 1)
        back = Button("Put the old scale back", height=66, size=24, on=self._ask_restore)
        back.setEnabled(store.previous is not None)
        others.addWidget(back, 1)
        scale.box.addLayout(others)
        row.addWidget(scale, 1)

    def _scale_status(self, entry=None):
        cal = self.store.cal
        if entry is None and cal.scale is None:
            return "Not set yet."
        entry = entry or self.store.history()[0]
        if entry["scale"] < 0:
            return "Now: from pulling only. Not good for pushing."
        how = {"arm": "on the arm", "bench": "on the bench"}.get(entry.get("method"), "by load_cell.py")
        top = f", up to {load_text(entry['top'])}" if entry.get("top") else ""
        return f"Now: set {how}{top}, {when_text(entry.get('at'))}."

    def _ask_restore(self):
        old, now = self.store.previous, self.store.cal.scale
        body = self._scale_status(old).replace("Now: ", "The old one: ")
        if old["scale"] < 0:
            body += " Force readings will switch off."
        elif now:
            change = abs(now) / abs(old["scale"]) - 1
            if abs(change) >= 0.002:
                body += f" The same push will read {abs(change) * 100:.1f}% {'higher' if change > 0 else 'lower'}."
        Question(self.window(), "Put the old scale back?", body + " The zero stays as it is.",
                 [("Put it back", "primary", self._restore), ("Keep this one", "plain", None)])

    def _restore(self):
        self.store.restore_previous()
        self.said.emit("Old scale is back. The zero wasn't changed.", True)
        self.go("home")

    def start(self, method):
        self.session = Session(method)
        self.go("empty")

    def _frame(self, page, number, title):
        """The strip every step shares: which calibration, which step, and a way out."""
        box = QVBoxLayout(page)
        box.setContentsMargins(theme.GAP, 6, theme.GAP, 12)
        box.setSpacing(8)
        top = QHBoxLayout()
        where = "On the arm" if self.session.method == "arm" else "On the bench"
        top.setSpacing(theme.GAP)
        top.addWidget(Text(title, 38, True, wrap=False), 1)
        self.place = Text(f"{where}: step {number} of {4 if self.session.method == 'arm' else 5}", 26,
                          ink=theme.SOFT, wrap=False)
        top.addWidget(self.place)
        later = self.step == "rezero"
        top.addWidget(Button("Later" if later else "Cancel", height=62, size=26,
                             on=self._cancel if later else self._ask_cancel))
        box.addLayout(top)
        body = QHBoxLayout()
        body.setSpacing(theme.GAP)
        box.addLayout(body, 1)
        return body

    def _ask_cancel(self):
        if not self.session.points:
            self._cancel()
            return
        Question(self.window(), "Stop this calibration?",
                 "The points you recorded will be lost. The saved scale stays as it was.",
                 [("Stop", "danger", self._cancel), ("Keep going", "primary", None)])

    def _cancel(self):
        self.session = None
        self.go("home")

    @staticmethod
    def _steps(lines, size=28):
        """Numbered instructions, one below the other."""
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(12)
        grid.setColumnStretch(1, 1)
        for i, line in enumerate(lines):
            grid.addWidget(Text(str(i + 1), size, True, theme.ACTION), i, 0, Qt.AlignTop)
            grid.addWidget(Text(line, size), i, 1, Qt.AlignTop)
        return grid

    def _simple(self, body, lines, label, run):
        """A step with instructions on top, then the live check and one button."""
        card = Card(margins=(28, 22, 28, 24), spacing=14)
        card.box.addLayout(self._steps(lines))
        card.box.addStretch(1)
        self.live = LivePanel()
        card.box.addWidget(self.live)
        self.record = Button(label, "primary", 84, 34, run)
        self.record_label = label
        card.box.addWidget(self.record)
        body.addWidget(card)

    def _empty(self, page):
        if self.session.method == "arm":
            body = self._frame(page, 1, "Zero with the cell hanging")
            self._simple(body, ["Hang the cell on the arm with the tip on, just as you will use it.",
                                "Raise the arm so the tip touches nothing, and let the cell stop swinging.",
                                "When it is steady, save this as the zero."], "Save zero", self._take_empty)
        else:
            body = self._frame(page, 1, "Read it empty")
            self._simple(body, ["Turn the cell upside down on the bench, so weights will push it.",
                                "Fit any plate that will hold the weights. Put no weights on yet.",
                                "When it is steady, record the empty reading."], "Record empty", self._take_empty)

    def _take_empty(self):
        signal, cal = self.steady.mean, self.store.cal
        if self.session.method == "arm" and cal.zero is not None and abs(cal.rough_grams(signal)) > BIG_ZERO_SHIFT_G:
            Question(self.window(), "Is the tip touching nothing?",
                     "The cell reads very differently from its last zero, as if the arm is pressing. Raise the arm "
                     "until the tip is clear.",
                     [("It hangs freely: save", "danger", lambda: self._keep_empty(signal)),
                      ("Go back", "primary", None)])
        else:
            self._keep_empty(signal)

    def _keep_empty(self, signal):
        self.session.empties = [signal]
        if self.session.method == "arm":
            self.store.save_zero(signal)
        else:
            # Off the arm and upside down, so the saved zero is wrong from here on, even if this is cancelled.
            self.store.require_zero("The cell has been off the arm.")
        self.go("foam" if self.session.method == "arm" else "points")

    def _foam(self, page):
        body = self._frame(page, 2, "Set up the digital scale")
        self._simple(body, ["Put the digital scale under the tip, with the foam on top of it.",
                            "Zero the digital scale with the foam on. Don't zero it again after this.",
                            "Keep the tip clear of the foam for now."],
                     "Digital scale shows zero", lambda: self.go("points"))

    def _points(self, page):
        s = self.session
        arm = s.method == "arm"
        body = self._frame(page, 3 if arm else 2, "Press and type" if arm else "Add weights")
        left = Card(margins=(24, 12, 24, 16), spacing=8)
        self.guide = Text("", 32, True)
        left.box.addWidget(self.guide)
        self.hint = Text("", 24, ink=theme.SOFT)
        left.box.addWidget(self.hint)
        self.live = LivePanel()
        left.box.addWidget(self.live)
        left.box.addStretch(1)
        self.chips = QGridLayout()
        self.chips.setSpacing(8)
        left.box.addLayout(self.chips)
        self.next = Button("", "plain", 66, 28, lambda: self.go("review") if arm else self._go_down())
        left.box.addWidget(self.next)
        body.addWidget(left, 1)

        right = column(8)
        self.keypad = Keypad(self.unit)
        self.keypad.changed.connect(self._typed)
        right.addWidget(self.keypad)
        self.record_label = "Add point"
        self.record = Button("Add point", "primary", 72, 32, self._add_point)
        right.addWidget(self.record, 1)
        holder = QWidget()
        holder.setLayout(right)
        holder.setFixedWidth(400)
        body.addWidget(holder)
        self._fill_points()

    def _guide_arm(self):
        s, stop = self.session, self.session.next_stop()
        if s.redo:
            return f"Redo {load_text(s.redo.grams)}", "Press to about that force again. Any force will do."
        if s.full:
            return "That's plenty of points", "See the result, or tap a point to redo it."
        if stop is None:
            return "That's enough points", "See the result, or press again to add more."
        way, grams = stop
        title = f"{'Lower' if way == 'lower' else 'Raise'} the arm to about {load_text(grams)}"
        if not s.points:
            return title, "Go down in small steps. Any force will do."
        if way == "lower":
            return title, "Too much for the digital scale? Raise the arm."
        return title, "Stay on the foam. Any force will do."

    def _guide_bench(self):
        s = self.session
        if s.full:
            return "That's plenty of weights", "Go on to taking them off."
        if not s.points:
            return "Put the first weight on", "Type the total on the cell, without the plate."
        return "Add more weight", "Type the total now on the cell, not what you added."

    def _fill_points(self):
        s = self.session
        arm = s.method == "arm"
        title, hint = self._guide_arm() if arm else self._guide_bench()
        self.guide.setText(title)
        self.hint.setText(hint)
        clear_layout(self.chips)
        for i, point in enumerate(s.points):
            name = load_text(point.grams) + (" \u2191" if point.back else "")
            self.chips.addWidget(Button(name, "primary" if point is s.redo else "plain", 62, 23,
                                        lambda p=point: self._ask_change(p)), i // 4, i % 4)
        for c in range(4):
            self.chips.setColumnStretch(c, 1)
        if s.missing:
            self.next.setText(f"{s.missing} more {'force' if arm else 'weight'}{'' if s.missing == 1 else 's'} needed")
        else:
            self.next.setText("See the result" if arm else "Now take weights off")
        self.next.setEnabled(not s.missing)
        self.next.restyle("primary" if arm and not s.missing and (s.full or s.next_stop() is None) else "plain")

    def _ask_change(self, point):
        def remove():
            self.session.remove(point)
            self._fill_points()

        def redo():
            self.session.redo = point
            self.keypad.clear()
            self._fill_points()
        back = ", on the way back up" if point.back else ""
        choices = [("Drop it", "danger", remove), ("Keep it", "primary", None)]
        if self.session.method == "arm":
            choices.insert(0, ("Redo it", "plain", redo))
        Question(self.window(), f"The {load_text(point.grams)} point{back}",
                 "Redo keeps this point until you add the new one." if len(choices) == 3
                 else "You can add it again if you drop it.", choices)

    def _typed(self):
        """The digital scale's number belongs to the moment it was read, so note when typing starts."""
        if not self.keypad.text:
            self.typing_since = None
        elif self.typing_since is None:
            self.typing_since = time.monotonic()
        self.update_live()

    def _captured(self):
        return capture(self.recent, self.typing_since, self.session.empties[0])

    def _add_point(self):
        signal, still = self._captured()
        if not still:
            self.keypad.clear()           # the button says so: "Clear and read again"
            return
        if self.session.problem(self.keypad.grams, signal):
            return                        # the live panel is already saying why
        self.session.add(self.keypad.grams, signal)
        self.unit = self.keypad.units.chosen
        self.keypad.clear()
        self.steady.reset()               # the next point must come from fresh readings
        self.unsteady_since = None
        self.moved_at, self.just_added = time.monotonic(), True
        self._fill_points()
        self.update_live()

    def _go_down(self):
        self.session.start_down()
        self.go("down")

    def _down(self, page):
        s = self.session
        body = self._frame(page, 3, "Take weights off")
        left = s.to_unload
        lines = [f"Take weight off until {load_text(left[0])} is left on the cell." if left
                 else "Take all the weights off. Leave the plate on."]
        lines.append("Let it settle, then record it.")
        self._simple(body, lines, f"Record {load_text(left[0])}" if left else "Record empty", self._take_down)
        side = Card(margins=(24, 18, 24, 20), spacing=10)
        side.setFixedWidth(300)
        side.box.addWidget(Text("Why go back down?", 26, True))
        side.box.addWidget(Text("It shows if the cell reads differently on the way down than on the way up.", 24,
                                ink=theme.SOFT))
        side.box.addStretch(1)
        togo = [load_text(g) for g in left] + ["empty"]
        side.box.addWidget(Text("Still to do", 24, True))
        side.box.addWidget(Text(", ".join(togo), 24))
        side.box.addWidget(Button("Skip this one", height=64, size=26, on=self._skip_down))
        body.addWidget(side)

    def _take_down(self):
        s = self.session
        if s.to_unload:
            problem = s.problem(s.to_unload[0], self.steady.mean)
            if problem:
                self.said.emit(problem, False)
                return
            s.add(s.to_unload[0], self.steady.mean)
            self.go("down")
        else:
            s.empties.append(self.steady.mean)
            self.go("review")

    def _skip_down(self):
        if self.session.to_unload:
            self.session.to_unload.pop(0)
            self.go("down")
        else:
            self.go("review")

    def _review(self, page):
        s = self.session
        body = self._frame(page, 4, "Check the result")
        try:
            fit = s.fit()
        except ValueError:
            self._simple(body, ["The signal didn't rise with the load, so there is no scale to save.",
                                "Check that you were pushing, then start again."], "Start again",
                         lambda: self.start(s.method))
            return
        self.result = fit

        table = Card(margins=(24, 14, 24, 14), spacing=4)
        grid = QGridLayout()
        grid.setHorizontalSpacing(20)
        grid.setVerticalSpacing(4)
        both = s.method == "bench"
        heads = ("Load", "Adding weight", "Taking it off") if both else ("Digital scale", "This will show", "Off by")
        for c, head in enumerate(heads):
            grid.addWidget(Text(head, 24, True, theme.SOFT, wrap=False), 0, c)
            grid.setColumnStretch(c, 1)
        if both:
            down = {p.grams: e for p, e in zip(fit.points, fit.errors) if p.back}
            rows = [(p.grams, "", e, down.get(p.grams)) for p, e in zip(fit.points, fit.errors) if not p.back]
        else:
            rows = [(p.grams, " \u2191" if p.back else "", e, e) for p, e in zip(fit.points, fit.errors)]
        for r, (grams, mark, error, second) in enumerate(rows, 1):
            cells = (load_text(grams) + mark,
                     error_text(error) if both else f"{(grams + error) / 1000:.2f} kg",
                     "top weight" if second is None and grams == fit.top else "skipped" if second is None
                     else error_text(second))
            bad = fit.grade == "poor" and grams == fit.outlier.grams and bool(mark) == fit.outlier.back
            for c, text in enumerate(cells):
                grid.addWidget(Text(text, 28, c == 0, theme.RED if bad else theme.INK, wrap=False),
                               r, c)
            grid.setRowMinimumHeight(r, 38)
        table.box.addLayout(grid)
        table.box.addStretch(1)
        legend = "\u2191 is on the way back up. " if not both and any(p.back for p in fit.points) else ""
        table.box.addWidget(Text(legend + (self._compare(fit.scale) if fit.grade != "poor" else ""), 24, ink=theme.SOFT))
        body.addWidget(table, 1)

        side = column(10)
        title, fill, ink = {"good": ("Good fit", theme.GREEN, "white"),
                            "fair": ("Usable, not great", theme.AMBER, theme.INK),
                            "poor": ("Don't trust this yet", theme.RED, "white")}[fit.grade]
        if fit.grade == "good" and fit.offset:
            title, fill, ink = "Good, but zero is off", theme.AMBER, theme.INK
        verdict = Card(fill, margins=(20, 14, 20, 16), spacing=6)
        verdict.box.addWidget(Text(title, 36, True, ink))
        verdict.box.addWidget(Text(self._verdict(fit, s.method == "arm"), 24, ink=ink))
        verdict.box.addStretch(1)
        side.addWidget(verdict, 1)
        if s.method == "arm" or not s.going_down and not s.full:
            side.addWidget(Button("Add or redo a point", height=66, on=lambda: self.go("points")))
        else:
            side.addWidget(Button("Start again", height=66, on=lambda: self.start(s.method)))
        side.addWidget(Button("Save scale\u2026", "plain" if fit.grade == "poor" else "primary", 84, 34,
                              self._ask_save))
        holder = QWidget()
        holder.setLayout(side)
        holder.setFixedWidth(376)
        body.addWidget(holder)

    @staticmethod
    def _verdict(fit, arm):
        """What the errors say, in a few short sentences. The most useful finding comes first."""
        said = []
        if fit.offset:
            said.append(f"Everything reads about {error_text(fit.offset)}, light or heavy. The scale is still "
                        "right. Zero again afterwards.")
        if fit.pattern == "curve":
            where = "high in the middle, low at the ends" if fit.size < 0 else "low in the middle, high at the ends"
            said.append(f"The errors make a curve: {where}. Is the press straight down?")
        elif fit.pattern == "back":
            said.append(f"Unloading reads about {error_text(fit.size)}"
                        + (", which is small." if fit.grade == "good" else ". Something may be sticking, or the foam "
                           "needs longer." if arm else ". Something may be sticking."))
        if fit.grade == "poor":
            said.append(f"The {load_text(fit.outlier.grams)} point fits worst. " +
                        ("Redo it, or drop it." if arm else "Check it and start again."))
        elif len(said) < 2:
            if not said:
                said.append(f"Off by {load_text(fit.worst)} at most, up to {load_text(fit.top)}.")
                if len(fit.points) >= 5:
                    said.append("No pattern in the errors.")
            said.append(f"The scale is good to about {max(0.1, fit.uncertainty):.1f}%.")
        return " ".join(said)

    def _compare(self, scale):
        old = self.store.cal.scale
        change = abs(old or TYPICAL_SCALE) / scale - 1      # how the same signal will read from now on
        if old and old < 0:
            text = f"The old scale came from pulling. This one is {abs(change) * 100:.0f}% different."
        elif abs(change) < 0.002:
            text = "The same push will read the same as before." if old else ""
        else:
            against = "than before" if old else "than this type of cell normally gives"
            text = f"The same push will read {abs(change) * 100:.1f}% {'higher' if change > 0 else 'lower'} {against}."
        if abs(change) > 0.4:
            text += " That's a big change: check that g and kg weren't mixed up."
        return text

    def _ask_save(self):
        fit = self.result
        body = self._compare(fit.scale)
        if self.session.method == "bench":
            body += " Only the scale is saved. You will take a new zero once the cell is back on the arm."
        else:
            body += " Only the scale is saved. The zero stays as it is."
        if self.store.cal.scale is not None:
            body += " You can put the old scale back later."
        title = "Save it even though the fit is poor?" if fit.grade == "poor" else "Save this scale?"
        Question(self.window(), title, body.strip(),
                 [("Save", "danger" if fit.grade == "poor" else "primary", self._save),
                  ("Not yet", "plain", None)])

    def _save(self):
        fit, method = self.result, self.session.method
        self.store.save_scale(fit.scale, method=method, top=fit.top, worst=round(fit.worst, 1),
                              empties=self.session.empties,
                              points=[[p.grams, p.signal, "unloading" if p.back else "loading"] for p in fit.points])
        self.go("rezero" if method == "bench" else "saved")

    def _saved(self, page):
        text = "The zero wasn't changed. Lift the tip clear of the foam"
        self._end(page, "Scale saved", text + (", let the cell hang still, then press Zero." if self.result.offset
                                               else " and check that the reading goes back to about zero."))

    def _end(self, page, title, text):
        box = QVBoxLayout(page)
        box.setContentsMargins(theme.GAP, theme.GAP, theme.GAP, theme.GAP)
        card = Card(margins=(48, 40, 48, 40), spacing=16)
        card.box.addStretch(1)
        card.box.addWidget(Text(title, 60, True, theme.GREEN))
        card.box.addWidget(Text(text, 32))
        card.box.addStretch(1)
        card.box.addWidget(Button("Go to readings", "primary", 88, 36, self._leave))
        box.addWidget(card)

    def _leave(self):
        self.session = None
        self.go("home")
        self.finished.emit()

    def _rezero(self, page):
        body = self._frame(page, 5, "Scale saved. Now zero it on the arm")
        self._simple(body, ["Put the cell back on the arm, hanging the right way up, with the tip on.",
                            "Raise the arm so the tip touches nothing.",
                            "When it is steady, save the zero. Readings stay off until you do."],
                     "Save zero", self._take_rezero)

    def _take_rezero(self):
        signal = self.steady.mean
        # Turning the cell over moves its reading by hundreds of grams. No change means it probably wasn't.
        if abs(signal - self.session.empties[-1]) < 100 * abs(self.store.cal.scale):
            Question(self.window(), "Is the cell back on the arm?",
                     "It reads the same as it did empty on the bench. Only save the zero once it hangs on the arm "
                     "with the tip on.",
                     [("It's on the arm: save", "danger", lambda: self._finish_rezero(signal)),
                      ("Not yet", "primary", None)])
        else:
            self._finish_rezero(signal)

    def _finish_rezero(self, signal):
        self.store.save_zero(signal)
        self.said.emit("Zero saved. Ready to use.", True)
        self._leave()

    # ---- live updates ----
    def feed(self, readings):
        if self.step != "home":
            for when, signal in readings:
                self.recent.append((when, signal))
                if self.measuring:
                    self.steady.add(when, signal)
        if self.step == "points" and self.recent:
            now, signal = self.recent[-1]
            self.session.watch(signal)
            # Has the arm moved in the last second? Relaxing foam changes the force far more slowly.
            before = next((v for t, v in reversed(self.recent) if now - t >= 1.0), signal)
            if abs(signal - before) > 1e-3 + 0.01 * abs(signal - self.session.empties[0]):
                self.moved_at, self.just_added = time.monotonic(), False

    def refresh(self, view, zeroing):
        self.view = view
        if self.step == "home":
            live = view.level in ("ok", "warn", "setup")
            self.home_zero.setEnabled(live and not zeroing)
            self.home_zero.setText("Hold still\u2026" if zeroing else "Zero")
        else:
            self.update_live()

    def cal_changed(self):
        if self.step == "home":
            self.go("home")

    def update_live(self):
        """Set the live panel and the record button from the latest readings."""
        if self.step == "review" and self.recent and self.view:
            live = self.view.level not in ("fault", "wait", "hold")
            self.place.setText(f"Live signal {minus(self.recent[-1][1])} mV/V" if live else self.view.title)
        if not self.measuring or self.live is None or self.view is None:
            return
        steady, s, view = self.steady, self.session, self.view
        scale = self.store.cal.scale
        empty = s.empties[0] if s.empties and self.step != "rezero" else None
        signal = self.recent[-1][1] if self.recent else None
        ready, label = False, self.record_label
        arm_press = self.step == "points" and s.method == "arm"
        pressing = arm_press and signal is not None and signal - empty > 0.002
        settle = max(0.0, SETTLE - (time.monotonic() - self.moved_at)) if pressing else 0

        if view.level in ("fault", "wait", "hold") or view.code == "suspect":
            steady.reset()
            self.typing_since = time.monotonic() if self.typing_since else None
            state = "fault" if view.level in ("fault", "danger") else "wait"
            self.live.set(state, view.title, "Nothing can be recorded until this clears.", 0, None)
            self.record.setEnabled(False)
            self.record.setText(label)
            return
        if view.code in ("over", "near"):
            self.live.set("fault", view.title, view.advice, 0, None)
        elif self.step == "foam":         # nothing is recorded here, but the tip has to stay clear
            ready = signal is not None and abs(signal - empty) < 0.002
            if ready:
                self.live.set("steady", "Tip is clear", "", 1, signal)
            else:
                self.live.set("doubt", "The cell feels something", "Raise the arm so the tip is clear.", 1, signal)
        elif arm_press and self.just_added and not self.keypad.text:
            self.live.set("steady", "Point added", "Now move the arm." if s.next_stop() and not s.full else
                          "You can lift the arm clear.", 1, signal)
        elif steady.progress < 1:
            self.live.set("wait", "Hold still\u2026", self._rough(steady.mean, empty, scale), steady.progress, signal)
        elif not steady.ok(empty if empty is not None else steady.mean):
            now = time.monotonic()
            self.unsteady_since = self.unsteady_since or now
            moving = f"By about {load_text(steady.wobble() / scale)}." if scale and scale > 0 else "Wait for it to stop."
            self.live.set("wait", "Still moving", moving, 1, signal)
            if now - self.unsteady_since > PATIENCE:
                ready, label = True, self.record_label + " anyway"
        else:
            ready, self.unsteady_since = True, None
            if settle > 0:
                self.live.set("wait", f"Foam settling: {settle:.0f} s", "Steady so far. Read the digital scale after this.",
                              1 - settle / SETTLE, signal)
                label = "Add early"
            elif arm_press and not pressing:
                self.live.set("wait", "Not pressing yet", "Waiting for the arm to come down.", 1, signal)
            elif arm_press:
                self.live.set("steady", "Steady", "Keep pressing. Type the digital scale's number.", 1, signal)
            else:
                self.live.set("steady", "Steady", self._rough(steady.mean, empty, scale), 1, signal)

        if self.keypad:
            grams = self.keypad.grams
            taken, still = self._captured() if self.typing_since else (None, False)
            if grams and taken is not None and not still:
                self.live.set("doubt", "Moved while typing", "The force changed. Read the digital scale again.", 1, signal)
                ready, label = True, "Clear and read again"
            elif grams and ready and taken is not None:
                stop = s.problem(grams, taken)
                note = stop or s.doubt(grams, taken, scale)
                if note:
                    self.live.set("doubt", "Check this first" if stop else "Is that right?", note, 1, signal)
                ready = not stop and not s.full
            else:
                ready = False
        self.record.setEnabled(ready)
        self.record.setText(label)

    @staticmethod
    def _rough(signal, empty, scale):
        """The load in grams, but only from a scale that was measured by pushing."""
        if signal is None or empty is None or not scale or scale < 0:
            return ""
        return f"About {load_text((signal - empty) / scale)} by the saved scale."
