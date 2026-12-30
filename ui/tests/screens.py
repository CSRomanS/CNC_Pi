#!/usr/bin/env python3
"""Taps through every tab and state on the simulator and saves a picture of each.

  python3 screens.py <folder> [group ...]      groups: see GROUPS

Every picture is also checked for clipped text and for buttons too small for a finger.
"""
import os
import random
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PyQt5.QtCore import QPoint, QRect, Qt                                        # noqa: E402
from PyQt5.QtGui import QFontMetrics                                        # noqa: E402
from PyQt5.QtTest import QTest                                              # noqa: E402
from PyQt5.QtWidgets import QApplication, QLabel, QPushButton               # noqa: E402

import app as app_module                                                    # noqa: E402
import calibration                                                          # noqa: E402
import sim                                                                  # noqa: E402
import theme                                                                # noqa: E402
from model import CalStore                                                  # noqa: E402
from sensor import Sensor                                                   # noqa: E402
from widgets import LivePanel, Question, ReadingWindow, Toast                # noqa: E402

FINGER = 62


def label(w):
    return f"'{w.text()[:30]}'" if hasattr(w, "text") else type(w).__name__


class Bench:
    """The whole app on a pretend load cell, with a finger."""

    def __init__(self, out=None, speed=16, scale=9.43e-6, zero=sim.HANGING_ZERO, simulated=True, settle=0.1):
        self.qt = QApplication.instance() or QApplication([])
        calibration.SETTLE = settle
        theme.load_fonts()
        self.out, self.problems = out, []
        self.dir = Path(tempfile.mkdtemp(prefix="force-ui-"))
        self.store = CalStore(self.dir / "load_cell_cal.json", self.dir / "data")
        if zero is not None:
            self.store.save_zero(zero)
        if scale is not None:
            self.store.save_scale(scale, method="load_cell.py", **({"top": 15000} if scale > 0 else {}))
        self.rig = sim.Rig(speed=speed)
        self.sensor = Sensor(self.rig.open, retry=0.1)
        self.main = app_module.Main(self.sensor, self.store, simulated, False, self.rig,
                                    self.dir / "Force runs")
        self.main.setFixedSize(*app_module.SCREEN)
        self.main.show()
        self.sensor.start()

    def run(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.qt.processEvents()
            time.sleep(0.005)

    def until(self, test, seconds=12):
        end = time.monotonic() + seconds
        while not test():
            if time.monotonic() > end:
                raise AssertionError(f"timed out; screen shows {self.main.view}")
            self.run(0.02)

    def view(self, code):
        self.until(lambda: self.main.view.code == code)
        self.run(0.1)

    def button(self, text):
        found = [b for b in self.main.findChildren(QPushButton) if b.isVisible() and b.text() == text]
        # With a question open, only its buttons can be reached.
        found = [b for b in found if self.main.childAt(b.mapTo(self.main, b.rect().center())) is b]
        return found[0] if found else None

    def tap(self, text):
        self.until(lambda: self.button(text) is not None and self.button(text).isEnabled())
        b = self.button(text)
        QTest.mouseClick(b, Qt.LeftButton, Qt.NoModifier, QPoint(b.width() // 2, b.height() // 2))
        self.run(0.05)

    def type(self, text):
        for key in text:
            self.tap(key)

    def shot(self, name):
        self.run(0.06)
        front = [q for q in self.main.findChildren(Question) if q.isVisible()]
        within = front[-1] if front else self.main
        parts = [w for kind in (QLabel, QPushButton, LivePanel, ReadingWindow) for w in within.findChildren(kind)
                 if w.isVisible() and not isinstance(w, Toast)]
        places = [QRect(w.mapTo(self.main, QPoint(0, 0)), w.size()) for w in parts]
        for i, (w, r) in enumerate(zip(parts, places)):
            box = w.parentWidget()
            if not box.rect().contains(QRect(w.pos(), w.size())):
                self.problems.append(f"{name}: {label(w)} is cut off by what holds it")
            for other, r2 in zip(parts[:i], places[:i]):
                over = r.intersected(r2)
                if over.width() > 1 and over.height() > 1 and not (w.isAncestorOf(other) or other.isAncestorOf(w)):
                    self.problems.append(f"{name}: {label(w)} overlaps {label(other)}")
        for w in parts:
            if isinstance(w, LivePanel):
                side = 180 if w.signal is not None else 0
                if QFontMetrics(theme.font(24, True)).horizontalAdvance(w.detail) > w.width() - 44 \
                        or QFontMetrics(theme.font(34, True)).horizontalAdvance(w.title) > w.width() - 44 - side:
                    self.problems.append(f"{name}: live panel text too long: {w.title} / {w.detail}")
                continue
            if isinstance(w, ReadingWindow) or not w.text():
                continue
            m, where = QFontMetrics(w.font()), f"{name}: '{w.text()[:40]}'"
            corner = w.mapTo(self.main, QPoint(0, 0))
            if not self.main.rect().contains(w.rect().translated(corner)):
                self.problems.append(f"{where} runs off the screen")
            if isinstance(w, QPushButton):
                if m.horizontalAdvance(w.text()) > w.width() - 16:
                    self.problems.append(f"{where} is too wide for its button")
                if w.height() < FINGER or w.width() < FINGER:
                    self.problems.append(f"{where} button is {w.width()}x{w.height()}")
            else:
                room = w.contentsRect()
                need = m.boundingRect(0, 0, room.width(), 5000, int(Qt.TextWordWrap) if w.wordWrap() else 0, w.text())
                if need.height() > room.height() + 2 or need.width() > room.width() + 2:
                    self.problems.append(f"{where} needs {need.width()}x{need.height()}, "
                                         f"has {room.width()}x{room.height()}")
        if self.out:
            self.main.grab().save(str(self.out / f"{name}.png"))

    def close(self):
        self.main.timer.stop()
        assert self.sensor.stop(), "sensor thread didn't stop"
        assert not self.rig.is_open, "sensor wasn't released"
        self.main.hide()
        return self.problems


def readings(out):
    b = Bench(out, speed=1)
    b.view("starting")
    b.shot("readings-starting")
    b.view("ok")
    b.run(2.5)
    b.shot("readings-no-load")
    b.rig.demo, b.rig.started = True, time.monotonic() - 5
    b.run(7)
    b.shot("readings-push")
    b.tap("N")
    b.shot("readings-newtons")
    b.tap("g")
    b.shot("readings-grams")
    b.tap("kg")
    b.tap("Record")
    b.run(2.2)
    b.shot("readings-recording")
    b.tap("Stop")
    b.shot("readings-saved")
    b.rig.demo = False
    b.rig.load = -1880
    b.run(1)
    b.shot("readings-pull")
    return b.close()


def popups(out):
    b = Bench(out)
    b.view("ok")
    b.tap("Menu")
    b.shot("menu")
    b.tap("Shut down the Pi")
    b.shot("menu-shutdown")
    b.tap("Back")
    b.rig.load = 12000
    b.run(0.5)
    b.rig.speed = 2
    b.tap("Zero")
    b.shot("zero-working")
    b.until(lambda: b.button("Don't zero"))
    b.shot("zero-question")
    b.tap("Don't zero")
    return b.close()


def faults(out):
    b = Bench(out)
    b.view("ok")
    for fault, code in (("no_board", "no_board"), ("absent", "no_cell"), ("open", "wiring"), ("supply", "wiring"), ("stuck", "no_board"),
                        ("reset", "no_board"), ("busy", "busy"), ("spi_off", "spi_off"), ("hang", "stale")):
        if fault in ("busy", "spi_off"):            # these only show when the board is opened
            b.rig.fault = "no_board"
            b.view("no_board")
        b.rig.fault = fault
        b.view(code)
        b.shot(f"fault-{fault}")
        b.rig.fault = None
        b.view("ok")
    b.store.file.write_text("{ broken")
    b.view("cal_unreadable")
    b.shot("setup-unreadable")
    problems = b.close()

    b = Bench(out, scale=None, zero=None)
    b.view("uncalibrated")
    b.shot("setup-uncalibrated")
    b.tap("Calibration")
    b.shot("calibration-nothing-set")
    problems += b.close()

    b = Bench(out)
    b.store.require_zero("The cell has been off the arm.")
    b.view("zero_needed")
    b.shot("setup-zero-needed")
    return problems + b.close()


def limits(out):
    b = Bench(out)
    b.view("ok")
    b.run(1)
    b.rig.load = 158_000 * 9.43 / 10.12
    b.run(1)
    b.rig.load = 168_400 * 9.43 / 10.12
    b.view("near")
    b.run(0.3)
    b.shot("limit-near")
    b.tap("g")
    b.shot("limit-near-grams")
    b.tap("kg")
    b.rig.load = 207_000 * 9.43 / 10.12
    b.view("over")
    b.run(0.4)
    b.shot("limit-over")
    b.rig.speed = 1
    b.rig.load = 330_000
    b.view("suspect")
    b.shot("limit-suspect")
    return b.close()


def press(b, kg, off=0.0, wait=1.2):
    """Bring the arm to a force and let the reading settle."""
    b.rig.load = (kg + off) * 1000
    b.run(wait)


def arm(out):
    """The whole arm calibration, starting from the pull-only scale the cell really has."""
    b = Bench(out, scale=-9.43e-6)
    b.view("provisional")
    b.shot("setup-provisional")
    b.tap("Go to calibration")
    b.shot("calibration-home")
    b.tap("Calibrate on the arm")
    b.until(lambda: b.button("Save zero").isEnabled())
    b.shot("arm-1-zero")
    b.rig.load = 20000
    b.run(0.3)
    b.tap("Save zero")
    b.shot("arm-1-pressing")
    b.tap("Go back")
    b.rig.load = 0
    b.run(0.3)
    b.tap("Save zero")
    b.until(lambda: b.button("Digital scale shows zero").isEnabled())
    b.shot("arm-2-scale")
    b.rig.load = 900
    b.until(lambda: "feels" in b.main.calibration.live.title)
    b.shot("arm-2-touching")
    b.rig.load = 0
    b.tap("Digital scale shows zero")
    b.run(0.4)
    b.shot("arm-3-first")
    press(b, 2, 0.03)
    b.type("2")
    b.tap("Add point")
    b.shot("arm-3-second")
    calibration.SETTLE = 30                         # the real wait, for its picture
    press(b, 5, -0.03, 2.2)
    b.shot("arm-3-settling")
    b.type("5")
    b.shot("arm-3-early")
    calibration.SETTLE = 0.1
    b.run(0.2)
    b.shot("arm-3-typed")
    b.rig.load = 5300                               # the arm creeps while the number is being typed
    b.until(lambda: b.button("Clear and read again"))
    b.shot("arm-3-moved")
    b.tap("Clear and read again")
    press(b, 5, -0.03)
    b.type("5")
    b.tap("Add point")
    press(b, 10, 0.04)
    b.type("1")
    b.until(lambda: "fit the signal" in b.main.calibration.live.detail)
    b.shot("arm-3-doubt")
    b.tap("0")
    b.tap("Add point")
    b.shot("arm-3-three-points")
    b.tap("5 kg")
    b.shot("arm-3-change")
    b.tap("Redo it")
    b.shot("arm-3-redo")
    b.tap("5 kg")
    b.tap("Keep it")
    b.main.calibration.session.redo = None
    b.rig.fault = "open"
    b.view("wiring")
    b.shot("arm-3-fault")
    b.rig.fault = None
    b.view("ok" if b.store.cal.usable else "provisional")
    return b.close()


def finish(b, readings_):
    """Go through step 3 with these (force, error in kg) stops and open the result."""
    b.tap("Calibration")
    b.tap("Calibrate on the arm")
    b.tap("Save zero")
    b.tap("Digital scale shows zero")
    for kg, off in readings_:
        press(b, kg, off)
        b.type(f"{kg:g}")
        b.tap("Add point")


STOPS = (2, 5, 10, 15, 10, 5)


def by_touch(out):
    """The practice run: pretend arm, pretend digital scale, real 30-second foam timer left out."""
    b = Bench(out, scale=-9.43e-6)
    b.view("provisional")
    b.tap("Calibration")
    b.tap("Calibrate on the arm")
    b.tap("Save zero")
    b.tap("Digital scale shows zero")
    for way in ("Lower", "Lower", "Lower", "Raise"):
        b.tap(way)
        b.rig.pressed_at -= 60                      # as if the foam had already relaxed
        b.run(1.2)
        b.type(b.main.scale_text.text().split()[2])
        b.shot("practice-typed")
        b.tap("Add point")
    b.tap("See the result")
    b.shot("practice-result")
    assert b.main.calibration.result.grade == "good"
    return b.close()


def result(out):
    b = Bench(out, scale=-9.43e-6)
    b.view("provisional")
    finish(b, zip(STOPS, (0.03, -0.03, 0.04, -0.02, -0.03, 0.02)))
    b.shot("arm-3-enough")
    b.tap("See the result")
    b.run(0.1)
    b.shot("arm-4-review")
    b.tap("Save scale\u2026")
    b.shot("arm-4-save-question")
    b.tap("Save")
    b.shot("arm-4-saved")
    b.tap("Go to readings")
    b.run(0.5)
    b.shot("readings-calibrated")
    b.tap("Calibration")
    b.shot("calibration-home-after")
    b.tap("Put the old scale back")
    b.shot("calibration-restore")
    b.tap("Put it back")
    b.shot("calibration-restored")
    return b.close()


def offset(out):
    """The zero has moved by 300 g."""
    b = Bench(out, scale=-9.43e-6)
    b.view("provisional")
    finish(b, zip(STOPS, (0.32, 0.29, 0.31, 0.3, 0.28, 0.3)))
    b.tap("See the result")
    b.shot("arm-4-offset")
    b.tap("Save scale\u2026")
    b.tap("Save")
    b.shot("arm-4-saved-offset")
    return b.close()


def curve(out):
    b = Bench(out)
    b.view("ok")
    finish(b, zip(STOPS, (0, 0.17, 0.26, 0.01, 0.25, 0.18)))
    b.tap("See the result")
    b.shot("arm-4-curve")
    return b.close()


def sticking(out):
    b = Bench(out)
    b.view("ok")
    finish(b, zip(STOPS, (0, 0.01, -0.01, 0, 0.19, 0.2)))
    b.tap("See the result")
    b.shot("arm-4-sticking")
    b.tap("Cancel")
    b.shot("arm-cancel")
    b.tap("Stop")
    return b.close()


def poor(out):
    """One mistyped point, with the most points it can hold."""
    b = Bench(out)
    b.view("ok")
    finish(b, zip((1.5, 3.25, 5, 7.5, 10.25, 15, 10, 5), (0, 0, 0, 0, -1.4, 0, 0, 0)))
    b.shot("arm-3-full")
    b.tap("See the result")
    b.shot("arm-4-poor")
    b.tap("Save scale\u2026")
    b.shot("arm-4-save-poor")
    b.tap("Not yet")
    return b.close()


def bench(out):
    b = Bench(out)
    b.view("ok")
    b.tap("Calibration")
    b.rig.offset = sim.UPSIDE_DOWN_ZERO
    b.main.calibration.start("bench")
    b.until(lambda: b.button("Record empty").isEnabled())
    b.shot("bench-1-empty")
    b.tap("Record empty")
    b.shot("bench-2-first")
    steps = ("1.88", "5", "10", "15", "20", "25.5")
    for kg in steps:
        press(b, float(kg))
        b.type(kg)
        b.tap("Add point")
    b.shot("bench-2-full")
    b.tap("Now take weights off")
    for i, kg in enumerate(reversed(steps[:-1])):
        b.rig.load = float(kg) * 1000 + 70
        b.run(0.3)
        if i == 0:
            b.until(lambda: b.button("Record 20 kg").isEnabled())
            b.shot("bench-3-down")
        b.tap(f"Record {b.main.calibration.record_label.split(' ', 1)[1]}")
    b.rig.load = 20
    b.run(0.3)
    b.shot("bench-3-empty")
    b.tap("Record empty")
    b.shot("bench-4-review")
    b.tap("Save scale\u2026")
    b.shot("bench-4-save-question")
    b.tap("Save")
    b.run(0.4)
    b.shot("bench-5-zero")
    b.tap("Save zero")
    b.shot("bench-5-still-on-bench")
    b.tap("Not yet")
    b.tap("Readings")
    b.shot("bench-readings-blocked")
    b.tap("Calibration")
    b.rig.offset, b.rig.load = sim.HANGING_ZERO, 0
    b.run(0.3)
    b.tap("Save zero")
    b.shot("bench-done")
    return b.close()


GROUPS = {f.__name__: f for f in (readings, popups, faults, limits, arm, by_touch, result, offset, curve, sticking, poor, bench)}

if __name__ == "__main__":
    folder = Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    found = [p for name in (sys.argv[2:] or GROUPS) for p in GROUPS[name](folder)]
    print("\n".join(dict.fromkeys(found)) or "layout checks passed")
