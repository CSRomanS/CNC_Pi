#!/usr/bin/env python3
"""Force display for the CNC arm. Runs full screen on the Pi.

  python3 app.py --sim        try it on any computer with a pretend load cell (needs PyQt5)
  python3 app.py              real sensor, in a window
  python3 app.py --kiosk      real sensor, full screen: this is what starts at boot (see install.sh)

With --sim: Lower and Raise at the top move a pretend arm onto a pretend digital scale. On a keyboard, Up and
Down change the load by 1 kg, 0 lets go, D runs a repeating push,
F1 to F6 cause a fault, and F12 clears it. Simulated data never touches the real calibration file.
"""
import argparse
import logging
import os
import signal
import socket
import subprocess
import sys
import time
from collections import deque
from pathlib import Path

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import QApplication, QHBoxLayout, QStackedWidget, QVBoxLayout, QWidget

import theme
from calibration import CalibrationTab
from model import BIG_ZERO_SHIFT_G, FAULTS, CalStore, Steady, UNITS, assess, load_text
from readings import ReadingsTab
from runs import Recorder
from sensor import ADS_DIR, Sensor
from widgets import Button, Card, Question, Text, Toast

HERE = Path(__file__).resolve().parent
RUNS = Path.home() / "Desktop" / "Force runs"
SCREEN = (1024, 600)
STUCK_AFTER = 30                  # seconds without a sign of life from the sensor thread before starting over
log = logging.getLogger("app")


def tell_systemd(message):
    """Say 'ready' or 'still alive' to systemd, which restarts the app if it goes quiet."""
    address = os.environ.get("NOTIFY_SOCKET")
    if address:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            try:
                s.sendto(message.encode(), "\0" + address[1:] if address[0] == "@" else address)
            except OSError:
                pass


class Peak:
    def __init__(self):
        self.clear()

    def clear(self, note=""):
        self.signal, self.note = None, note

    def add(self, value):
        if self.signal is None or value > self.signal:
            self.signal = value


class Main(QWidget):
    def __init__(self, sensor, store, simulated=False, kiosk=False, rig=None, runs=RUNS):
        super().__init__()
        self.recorder = Recorder(runs, simulated)
        self.sensor, self.store, self.simulated, self.kiosk, self.rig = sensor, store, simulated, kiosk, rig
        self.trail = deque()              # (time, mV/V) for the graph
        self.last_status, self.alive = None, time.monotonic()
        self.last = None                  # time of the newest reading
        self.peak = Peak()
        self.view = None
        self.zeroing = None               # a Steady while the Zero button is working
        self.setWindowTitle("Force display")
        self.setObjectName("main")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet(f"#main {{ background: {theme.CHROME}; }}")

        unit = store.settings.get("unit")
        self.readings = ReadingsTab(unit if unit in UNITS else "kg", simulated)
        self.calibration = CalibrationTab(store)
        self.pages = QStackedWidget()
        self.pages.addWidget(self.readings)
        self.pages.addWidget(self.calibration)

        self.tabs = [Button("Readings", height=68, size=30, on=lambda: self.open_tab(0)),
                     Button("Calibration", height=68, size=30, on=lambda: self.open_tab(1))]
        bar = QHBoxLayout()
        bar.setContentsMargins(theme.GAP, 12, theme.GAP, 0)
        bar.setSpacing(8)
        for b in self.tabs:
            b.setFixedWidth(190)
            bar.addWidget(b)
        self.chip = Card(margins=(18, 0, 18, 0), row=True)
        self.chip.setFixedHeight(68)
        self.chip_text = Text("", 24 if simulated else 26, True, wrap=False)
        self.chip_text.setAlignment(Qt.AlignCenter)
        if simulated and rig:             # a pretend arm to move by touch, and the pretend digital scale's number
            self.chip.box.setContentsMargins(3, 0, 3, 0)
            words = QVBoxLayout()
            words.setSpacing(0)
            self.scale_text = Text("", 22, ink="white", wrap=False)
            self.scale_text.setAlignment(Qt.AlignCenter)
            for part in (self.chip_text, self.scale_text):
                words.addWidget(part)
            for name, lower in (("Raise", False), ("Lower", True)):
                b = Button(name, height=62, size=24, on=lambda low=lower: rig.move_arm(low))
                b.setFixedWidth(96)
                self.chip.box.addWidget(b)
                if not lower:
                    self.chip.box.addLayout(words, 1)
        else:
            self.chip.box.addWidget(self.chip_text)
        bar.addSpacing(8)
        bar.addWidget(self.chip, 1)
        bar.addSpacing(8)
        more = Button("Menu", height=68, size=26, on=self.menu)
        more.setFixedWidth(108)
        bar.addWidget(more)

        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        box.addLayout(bar)
        box.addWidget(self.pages, 1)
        self.toast = Toast(self)

        self.readings.zero_pressed.connect(self.start_zero)
        self.readings.record_pressed.connect(self.record)
        self.calibration.zero_pressed.connect(self.start_zero)
        self.readings.peak_reset.connect(lambda: self.peak.clear())
        self.readings.unit_changed.connect(lambda u: store.set_setting("unit", u))
        self.readings.action.connect(self.act)
        self.calibration.finished.connect(lambda: self.open_tab(0))
        self.calibration.said.connect(self.toast.say)
        self.open_tab(0)

        self.zero_value = store.cal.zero
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(50)
        self.beats = 0
        self.tick()

    # ---- twenty times a second ----
    def tick(self):
        now = time.monotonic()
        status, new = self.sensor.drain()
        if new:
            self.last = new[-1][0]
            self.trail.extend(new)
            for _, value in new:
                self.peak.add(value)
            self.calibration.feed(new)
        while self.trail and now - self.trail[0][0] > 31:
            self.trail.popleft()
        if status.kind in ("wiring", "no_cell", "no_board") and self.trail:
            # A loose wire can invent readings just before it is noticed, so don't keep any of them.
            self.trail.clear()
            self.peak.clear("Cleared by the sensor fault")
        if new or status != self.last_status:
            self.last_status, self.alive = status, now
        elif self.kiosk and status.kind not in FAULTS and now - self.alive > STUCK_AFTER:
            raise RuntimeError(f"the sensor thread has been stuck for {STUCK_AFTER} s")
        self.beats += 1
        if self.beats % 20 == 0:
            tell_systemd("WATCHDOG=1")
            if self.store.reload_if_changed():
                self.calibration.cal_changed()
        if self.store.cal.zero != self.zero_value:   # a peak measured from the old zero means nothing now
            self.zero_value = self.store.cal.zero
            self.peak.clear("Cleared by the new zero")

        cal = self.store.cal
        if self.recorder.active:
            try:
                self.recorder.add(new, cal, FAULTS[status.kind][0] if status.kind in FAULTS else "")
            except OSError as error:
                self.recording_failed(error)
        age = None if self.last is None else now - self.last
        # The big number averages 0.3 s, which steadies the last digit without a noticeable lag.
        recent = [v for _, v in list(self.trail)[-3:]]
        value = sum(recent) / len(recent) if recent else None
        view = assess(status, age, cal, value)
        changed = new or view != self.view or self.beats % 5 == 0
        self.view = view
        self.value = value

        grams, trail = 0.0, []
        if view.number:
            grams = cal.grams(value)
            trail = [(now - t, cal.grams(v)) for t, v in self.trail]
        pressing = value is not None and abs(cal.rough_grams(value)) > 300 and not cal.zero_needed
        self.sensor.keep_reading = pressing or self.calibration.measuring or self.zeroing is not None \
            or self.recorder.active
        if self.zeroing:
            self.work_on_zero(new)
        self.chip_state(status, view)
        busy = self.zeroing is not None
        if self.pages.currentIndex() == 0 and changed:
            self.readings.refresh(view, cal, self.store, grams, trail, value, self.peak, busy,
                                  self.recorder.seconds if self.recorder.active else None)
        self.calibration.refresh(view, busy)

    def chip_state(self, status, view):
        if self.simulated:
            if self.rig:
                self.scale_text.setText(f"Digital scale {self.rig.on_scale() / 1000:.2f} kg")
            text, fill, ink = "SIMULATED DATA", theme.SIM, "white"
        elif view.level == "fault":
            text, fill, ink = "Sensor fault", theme.RED, "white"
        elif view.level == "danger":
            text, fill, ink = view.title, theme.RED, "white"
        elif view.level == "warn":
            text, fill, ink = view.title, theme.AMBER, theme.INK
        elif status.kind == "ok":
            text, fill, ink = "Sensor OK", theme.CARD, theme.GREEN
        else:
            text, fill, ink = "Checking the sensor", theme.CARD, theme.SOFT
        if text != self.chip_text.text() or fill != self.chip.fill:
            self.chip_text.setText(text)
            self.chip_text.ink(ink)
            self.chip.set_fill(fill)

    # ---- recording ----
    def record(self):
        run = self.recorder
        try:
            if not run.active:
                run.start(self.store.cal)
                return
            run.stop()
        except OSError as error:
            self.recording_failed(error)
            return
        peak = f", peak {max(0.0, run.peak) / 1000:.2f} kg" if run.peak is not None else ""
        where = "Practice run saved" if self.simulated else f"Saved in {run.folder.name} on the desktop"
        self.toast.say(f"{where}: {run.seconds:.0f} s{peak}", seconds=6)

    def recording_failed(self, error):
        log.error("recording: %s", error)
        try:
            self.recorder.stop()
        except OSError:
            pass
        self.toast.say(f"Recording stopped: {error.strerror or 'the file could not be saved'}.", False, 8)

    # ---- zero ----
    def start_zero(self):
        self.zeroing, self.zero_from = Steady(), time.monotonic()

    def work_on_zero(self, new):
        for when, value in new:
            self.zeroing.add(when, value)
        steady, cal = self.zeroing, self.store.cal
        if self.view.level in ("fault", "wait", "danger"):
            self.zeroing = None
            self.toast.say("Couldn't zero: the sensor isn't reading.", False)
        elif steady.ok(steady.mean or 0):
            self.zeroing = None
            signal = steady.mean
            # Measured from the last zero that was saved, even one that no longer counts.
            shift = cal.rough_grams(signal) if cal.zero is not None else 0.0
            if abs(shift) > BIG_ZERO_SHIFT_G:
                Question(self, "Is the tip touching nothing?",
                         ("The cell feels a load now. " if cal.provisional else
                          f"This would hide {load_text(abs(shift))} that the cell feels now. ") +
                         "Only zero when the cell hangs freely, with the tip on.",
                         [("It hangs freely: zero", "danger", lambda: self.finish_zero(signal)),
                          ("Don't zero", "primary", None)])
            else:
                self.finish_zero(signal)
        elif time.monotonic() - self.zero_from > 10:
            self.zeroing = None
            self.toast.say("Couldn't zero: the reading keeps moving. Let the cell hang still.", False, 6)

    def finish_zero(self, signal):
        self.store.save_zero(signal)
        self.calibration.cal_changed()
        self.toast.say("Zero saved")

    # ---- moving around ----
    def open_tab(self, index):
        self.pages.setCurrentIndex(index)
        for i, b in enumerate(self.tabs):
            on = i == index
            b.setStyleSheet(theme.button_css(theme.INK if on else theme.CHROME, "white" if on else theme.INK,
                                             theme.INK if on else "#C3CDD2", theme.INK if on else "#8496A1"))
        self.calibration.cal_changed()

    def act(self, action):
        if action == "calibrate":
            self.open_tab(1)
        elif action == "recheck":
            self.sensor.try_again()
            self.toast.say("Checking again\u2026", seconds=2)

    def menu(self):
        Question(self, "Menu",
                 "Closing frees the sensor for other programs. This screen starts again the next time the Pi "
                 "starts, or from its desktop icon.",
                 [("Close to desktop", "plain", QApplication.quit),
                  ("Shut down the Pi", "danger", self.ask_shutdown),
                  ("Back", "primary", None)])

    def ask_shutdown(self):
        Question(self, "Shut down the Pi?", "Wait until its green light stops blinking before you cut the power.",
                 [("Shut down", "danger", self.shut_down), ("Back", "primary", None)])

    def shut_down(self):
        if not self.kiosk:
            self.toast.say("Only the full-screen version on the Pi can shut it down.", False)
            return
        done = subprocess.run(["systemctl", "poweroff"], capture_output=True, text=True, timeout=10)
        if done.returncode:
            log.error("poweroff: %s", done.stderr.strip())
            self.toast.say("The Pi refused to shut down.", False)

    def closeEvent(self, event):
        QApplication.quit()
        event.accept()

    def keyPressEvent(self, event):
        if not self.rig:
            return
        key = event.key()
        faults = {Qt.Key_F1: "no_board", Qt.Key_F2: "open", Qt.Key_F3: "supply", Qt.Key_F4: "stuck",
                  Qt.Key_F5: "hang", Qt.Key_F6: "reset", Qt.Key_F12: None}
        if key == Qt.Key_Up:
            self.rig.load += 1000
        elif key == Qt.Key_Down:
            self.rig.load -= 1000
        elif key == Qt.Key_0:
            self.rig.load, self.rig.demo = 0.0, False
        elif key == Qt.Key_D:
            self.rig.demo, self.rig.started, self.rig.pressed_at = not self.rig.demo, time.monotonic(), None
        elif key in faults:
            self.rig.fault = faults[key]


def simulated_store():
    """A calibration of its own, starting with the same kind of numbers as the real one."""
    folder = HERE / "data" / "sim"
    store = CalStore(folder / "load_cell_cal.json", folder)
    if store.cal.zero is None:
        import sim
        store.save_zero(sim.HANGING_ZERO)
        store.save_scale(-9.43e-6, method="load_cell.py")
    return store


def main():
    parser = argparse.ArgumentParser(description="Force display for the CNC arm")
    parser.add_argument("--sim", action="store_true", help="use a pretend load cell")
    parser.add_argument("--kiosk", action="store_true", help="full screen, with no mouse pointer")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(name)s: %(message)s")

    QApplication.setAttribute(Qt.AA_DisableHighDpiScaling)
    app = QApplication(sys.argv[:1])
    theme.load_fonts()
    rig = None
    if args.sim:
        import sim
        rig = sim.Rig()
        sensor, store = Sensor(rig.open), simulated_store()
        runs = store.dir / "runs"
    else:
        sensor, store = Sensor(), CalStore(ADS_DIR / "load_cell_cal.json", HERE / "data")
        runs = RUNS

    failed = []

    def crashed(kind, error, trace):
        """Any bug: record it, let go of the sensor, and exit so systemd starts a fresh copy."""
        log.critical("crashed", exc_info=(kind, error, trace))
        if not failed:
            failed.append(True)
            app.exit(1)

    sys.excepthook = crashed
    for name in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(name, lambda *_: app.quit())      # the 50 ms timer gives Python a chance to run this

    window = Main(sensor, store, args.sim, args.kiosk, rig, runs)
    window.setFixedSize(*SCREEN) if not args.kiosk else window.resize(*SCREEN)
    if args.kiosk:
        app.setOverrideCursor(Qt.BlankCursor)
        window.showFullScreen()
    else:
        window.show()
    sensor.start()
    tell_systemd("READY=1")
    code = 1
    try:
        code = app.exec_()
    finally:
        window.timer.stop()
        try:
            window.recorder.stop()
        except OSError as error:
            log.error("recording: %s", error)
        if not sensor.stop():
            log.error("the sensor didn't stop in time")
    return 1 if failed else code


if __name__ == "__main__":
    sys.exit(main())
