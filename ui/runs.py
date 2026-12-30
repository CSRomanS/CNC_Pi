"""Saves a run as a CSV file, which any spreadsheet opens. One row per sensor reading, about 10 a second."""
import csv
import os
import time
from pathlib import Path

SAFE_EVERY = 5                    # seconds between forcing rows onto the card, in case the power goes


class Recorder:
    HEAD = ("time", "seconds", "force_kg", "signal_mv_per_v", "note")

    def __init__(self, folder, simulated=False):
        self.folder, self.prefix = Path(folder), "SIMULATED_run_" if simulated else "run_"
        self.file = None

    @property
    def active(self):
        return self.file is not None

    def start(self, cal):
        self.folder.mkdir(parents=True, exist_ok=True)
        # The clock is read once, so the time column can't jump if the Pi corrects its clock during a run.
        self.began, self.clock = time.monotonic(), time.time()
        name = self.prefix + time.strftime("%Y-%m-%d_%H-%M-%S", time.localtime(self.clock))
        path, extra = self.folder / f"{name}.csv", 2
        while path.exists():
            path, extra = self.folder / f"{name}_{extra}.csv", extra + 1
        self.path, self.cal, self.peak, self.rows, self.fault = path, cal, None, 0, ""
        self.saved_at = self.began
        self.file = open(path, "x", newline="")
        self.out = csv.writer(self.file)
        self.out.writerow(self.HEAD)
        self.file.flush()

    def _row(self, when, force="", signal="", note=""):
        seconds = max(0.0, when - self.began)
        clock = self.clock + seconds
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(clock)) + f".{int(clock * 1000) % 1000:03d}"
        self.out.writerow((stamp, f"{seconds:.3f}", force, signal, note))

    def add(self, readings, cal, fault=""):
        """readings: [(time.monotonic(), mV/V)]. fault: what is wrong with the sensor now, or ''."""
        if cal != self.cal:
            self.cal = cal
            self._row(time.monotonic(), note="The zero or scale was changed here")
        for when, signal in readings:
            if when < self.began:
                continue
            force = ""
            if cal.usable:            # each reading as it came, not the smoothed number on the screen
                grams = cal.grams(signal)
                self.peak = grams if self.peak is None else max(self.peak, grams)
                force = f"{grams / 1000:.4f}"
            self._row(when, force, f"{signal:.7f}")
            self.rows += 1
        if fault and fault != self.fault:
            self._row(time.monotonic(), note=f"{fault}. The readings just before this may be wrong")
        self.fault = fault
        self.file.flush()
        if time.monotonic() - self.saved_at > SAFE_EVERY:
            self.saved_at = time.monotonic()
            os.fsync(self.file.fileno())

    @property
    def seconds(self):
        return time.monotonic() - self.began

    def stop(self):
        """Finish the file. Safe to call when nothing is being recorded."""
        file, self.file = self.file, None
        if file:
            try:
                file.flush()
                os.fsync(file.fileno())
            finally:
                file.close()
