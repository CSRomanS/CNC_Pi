"""Everything the screen decides that isn't drawing: calibration, and when to trust a reading.

Two numbers turn the cell's signal (mV per volt of supply) into force. They are kept apart on purpose:

  zero   the signal with nothing touching the tip. Changes with whatever hangs on the cell and with which
         way up it is, so it only counts when taken in the final mounting.
  scale  how much the signal grows per gram. A slope, so it can be measured in any position.

Both live in ads1256/load_cell_cal.json, the file load_cell.py uses. History and dates live in ui/data/.
"""
import json
import math
import os
import statistics
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

RATED_G = 200_000                 # DYLY-103-200KG
WARN_G = 160_000                  # 80% of the rating
TYPICAL_SCALE = 1.0e-5            # mV/V per gram: about 2 mV/V at 200 kg
STALE_AFTER = 1.0                 # seconds; a new reading is due every 0.1 s
HOLD_LIMIT = 4.0                  # longest the last number may stay up, greyed, during a sensor check
BIG_ZERO_SHIFT_G = 1000           # re-mounting has moved the zero by about 300 g; more than this is odd

UNITS = {                         # name: (grams per unit, decimals, smallest step shown)
    "g": (1.0, 0, 5),
    "kg": (1000.0, 2, 0.01),
    "N": (1000 / 9.80665, 1, 0.1),
}


# ---- words and numbers -------------------------------------------------------------------------------------

def show(grams, unit):
    """'12.47' for the big display. Rounded to a step the cell can really tell apart."""
    per, places, step = UNITS[unit]
    value = round(grams / per / step) * step
    if abs(value) < step / 2:
        value = 0.0
    return f"{value:,.{places}f}".replace("-", "\u2212")


def load_text(grams):
    if abs(grams) < 999.5:
        return f"{round(grams)} g".replace("-", "\u2212")
    return f"{grams / 1000:.2f}".rstrip("0").rstrip(".").replace("-", "\u2212") + " kg"


def error_text(error):
    if abs(error) < 10:
        return "spot on"
    return f"{load_text(abs(error))} {'high' if error > 0 else 'low'}"


def when_text(stamp, now=None):
    if not stamp:
        return "date unknown"
    t, today = time.localtime(stamp), time.localtime(now)
    clock = time.strftime("%I:%M %p", t).lstrip("0")
    if t[:3] == today[:3]:
        return f"today {clock}"
    return time.strftime("%b ", t) + f"{t.tm_mday}, {clock}"


# ---- the saved calibration ---------------------------------------------------------------------------------

@dataclass(frozen=True)
class Cal:
    zero: float | None = None
    scale: float | None = None    # signed, exactly as saved
    unreadable: bool = False
    zero_needed: str = ""         # why the saved zero can't be used, if it can't

    def grams(self, signal):
        """Push is positive. Pushing raises this cell's signal, whichever way the scale was measured."""
        return (signal - self.zero) / abs(self.scale)

    def rough_grams(self, signal):
        """Good enough to warn about overload even before calibration."""
        return (signal - (self.zero or 0.0)) / abs(self.scale or TYPICAL_SCALE)

    @property
    def provisional(self):
        """Measured by pulling. Good for rough limits, but not to be shown as a pushing force."""
        return self.scale is not None and self.scale < 0

    @property
    def usable(self):
        """May this turn a signal into a force on screen?"""
        return self.scale is not None and self.scale > 0 and self.zero is not None and not self.zero_needed


def _number(value):
    ok = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    return float(value) if ok else None


def _write(path, data):
    """Write to a new file and swap it in, so losing power can't leave half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".new")
    with open(temp, "w") as f:
        f.write(json.dumps(data, indent=2) + "\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp, path)


class CalStore:
    def __init__(self, cal_file, data_dir):
        self.file, self.dir = Path(cal_file), Path(data_dir)
        self.log_file = self.dir / "calibration_log.json"
        self.settings_file = self.dir / "settings.json"
        self.log = self._read(self.log_file) or {}
        self.settings = self._read(self.settings_file) or {}
        self._seen = None
        self.cal = Cal()
        self.reload()

    @staticmethod
    def _read(path):
        """The file's contents, None if there is no file, or False if it can't be understood."""
        try:
            data = json.loads(path.read_text())
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            return False
        return data if isinstance(data, dict) else False

    def _stamp(self):
        try:
            s = self.file.stat()
            return s.st_mtime_ns, s.st_size
        except OSError:
            return None

    def reload_if_changed(self):
        """Pick up a change made by load_cell.py. True if there was one."""
        if self._stamp() == self._seen:
            return False
        self.reload()
        return True

    def reload(self):
        self._seen = self._stamp()
        data = self._read(self.file)
        if data is False:
            self.cal = Cal(unreadable=True)
            return
        data = data or {}
        zero, scale = _number(data.get("zero")), _number(data.get("mv_per_v_per_gram"))
        needed = "No zero has been saved yet." if zero is None else ""
        flag = self.log.get("zero_needed")
        if zero is not None and flag and flag.get("while_zero_is") == zero:
            needed = flag["why"]
        self.cal = Cal(zero, scale or None, zero_needed=needed)

    def _change(self, **changes):
        """Change only the named keys. Reads the file again first, so nothing else in it is lost."""
        data = self._read(self.file)
        if data is False:         # keep a copy of what couldn't be read
            self.dir.mkdir(parents=True, exist_ok=True)
            os.replace(self.file, self.dir / f"unreadable-{int(time.time())}.json")
        data = data or {}
        data.update(changes)
        _write(self.file, data)

    def _save_log(self):
        _write(self.log_file, self.log)

    def save_zero(self, signal):
        self._change(zero=signal)
        self.log["zero"] = {"value": signal, "at": time.time()}
        self.log.pop("zero_needed", None)
        self._save_log()
        self.reload()

    def require_zero(self, why):
        """The cell has been moved: don't trust the saved zero until a new one is taken."""
        self.log["zero_needed"] = {"while_zero_is": self.cal.zero, "why": why}
        self._save_log()
        self.reload()

    # Scales are kept newest first. history[0] is the one in use.
    def history(self):
        entries = self.log.setdefault("scales", [])
        current = self.cal.scale
        if current is not None and (not entries or entries[0]["scale"] != current):
            at = self._seen[0] / 1e9 if self._seen else None
            entries.insert(0, {"scale": current, "at": at, "method": "load_cell.py"})
        return entries

    def save_scale(self, scale, **details):
        entries = self.history()
        self._change(mv_per_v_per_gram=scale)
        entries.insert(0, {"scale": scale, "at": time.time(), **details})
        del entries[10:]
        self._save_log()
        self.reload()

    @property
    def previous(self):
        entries = self.history()
        start = 1 if self.cal.scale is not None else 0
        return entries[start] if len(entries) > start else None

    def restore_previous(self):
        """Put the previous scale back. The zero stays: it belongs to the mounting, not to the scale."""
        old = self.previous
        if not old:
            return
        entries = self.history()
        entries.remove(old)
        self._change(mv_per_v_per_gram=old["scale"])
        entries.insert(0, old)
        self._save_log()
        self.reload()

    def zero_at(self):
        known = self.log.get("zero") or {}
        if known.get("value") == self.cal.zero:
            return known.get("at")
        return self._seen[0] / 1e9 if self._seen else None

    def set_setting(self, name, value):
        self.settings[name] = value
        _write(self.settings_file, self.settings)


# ---- waiting for a steady reading ----------------------------------------------------------------------------

class Steady:
    """Averages the last two seconds, and says whether they hold still."""
    WINDOW = 20

    def __init__(self):
        self.samples = deque(maxlen=self.WINDOW)

    def reset(self):
        self.samples.clear()

    def add(self, when, signal):
        if self.samples and when - self.samples[-1][0] > 0.5:
            self.samples.clear()
        self.samples.append((when, signal))

    @property
    def progress(self):
        return len(self.samples) / self.WINDOW

    @property
    def mean(self):
        return statistics.fmean(s for _, s in self.samples) if self.samples else None

    def wobble(self):
        """How much the reading is still moving, in mV/V."""
        values = [s for _, s in self.samples]
        half = len(values) // 2
        drift = abs(statistics.fmean(values[half:]) - statistics.fmean(values[:half]))
        return max(statistics.pstdev(values), drift)

    def ok(self, empty=0.0):
        if len(self.samples) < self.WINDOW:
            return False
        # Noise is about 4 g. Allow 12 g, plus 0.05% of the load for a press that creeps a little.
        return self.wobble() <= 1.2e-4 + 0.0005 * abs(self.mean - empty)


def capture(samples, start, empty):
    """The signal while a number was being typed: (average, did it hold still?), or (None, False) if too short.

    samples: [(time, signal)]. start: when typing began; the second before it counts too, since that is when
    the user was looking at the scale.
    """
    window = [(t, v) for t, v in samples if t >= start - 1.0]
    if len(window) < 5 or any(b[0] - a[0] > 0.5 for a, b in zip(window, window[1:])):
        return None, False
    values = [v for _, v in window]
    size = max(1, len(values) // 8)
    blocks = [statistics.fmean(values[i:i + size]) for i in range(0, len(values) - size + 1, size)]
    mean = statistics.fmean(values)
    # About 30 g, plus 0.3% of the load for foam that is still relaxing a little.
    return mean, max(blocks) - min(blocks) <= 3e-4 + 0.003 * abs(mean - empty)


# ---- fitting the scale -----------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Point:
    grams: float
    signal: float
    back: bool = False            # read while the load was coming off again


@dataclass(frozen=True)
class Fit:
    scale: float
    empty: float
    points: tuple
    errors: tuple                 # grams the display would be off at each point
    scatter: float                # grams the worst point sits off the line itself
    lift: float                   # grams the line sits away from the empty reading at zero load
    offset: float                 # the same, but 0 if it could be chance
    pattern: str                  # "", "curve" or "back"
    size: float                   # grams: how strong the pattern is
    uncertainty: float            # percent, about 95% sure

    @property
    def worst(self):
        return max(abs(e) for e in self.errors)

    @property
    def top(self):
        return max(p.grams for p in self.points)

    @property
    def outlier(self):
        """The point furthest from the line."""
        return max(self.points, key=lambda p: abs((p.signal - self.empty) / self.scale - p.grams - self.lift))

    @property
    def grade(self):
        """How well the points agree on one scale. An offset doesn't count: it is the zero's fault."""
        if self.scatter > max(250, 0.03 * self.top):
            return "poor"
        if max(self.scatter, abs(self.size)) > max(100, 0.01 * self.top):
            return "fair"
        return "good"


def _line(x, y):
    slope, start = statistics.linear_regression(x, y)
    return slope, start, [b - start - slope * a for a, b in zip(x, y)]


def _explains(x, left, shape):
    """How much of the leftover errors one extra shape explains: (amount of the shape, share still unexplained)."""
    _, _, shape = _line(x, shape)                  # only the part a straight line can't already do
    power = sum(v * v for v in shape)
    total = sum(v * v for v in left)
    if power < 1e-9 or total == 0:
        return 0.0, 1.0
    amount = sum(a * b for a, b in zip(left, shape)) / power
    return amount, sum((a - amount * b) ** 2 for a, b in zip(left, shape)) / total


def fit_scale(empties, points):
    """Best straight line through the loaded points. Its slope is the scale.

    The empty reading is left out when the loads are spread well enough to do without it. So if the zero has moved,
    the slope is still right, and the shift shows up as a constant offset.
    """
    if not empties or not points:
        raise ValueError("needs an empty reading and at least one load")
    empty = statistics.fmean(empties)
    x, y = [p.grams for p in points], [p.signal for p in points]
    alone = len(points) >= 3 and max(x) - min(x) >= 0.5 * max(x)
    if not alone:
        x, y = [0.0] * len(empties) + x, list(empties) + y
    slope, start, left = _line(x, y)
    if not slope > 0:
        raise ValueError("the signal went down under load")
    left = [v / slope for v in left]               # from here on, everything is in grams
    noise = math.sqrt(sum(v * v for v in left) / max(1, len(x) - 2))
    middle = statistics.fmean(x)
    spread = sum((a - middle) ** 2 for a in x)

    lift = offset = (start - empty) / slope
    chance = (2.5 if len(x) >= 5 else 4) * noise * math.sqrt(1 / len(x) + middle ** 2 / spread)
    if not alone or abs(offset) <= max(60, chance):
        offset = 0.0

    pattern, size, best = "", 0.0, 0.2             # a shape must explain at least 80% to be worth mentioning
    if alone and len(points) >= 5:
        shapes = {"curve": [((a - middle) / max(x)) ** 2 for a in x]}
        if 0 < sum(p.back for p in points) < len(points):
            shapes["back"] = [float(p.back) for p in points]
        for name, shape in shapes.items():
            amount, rest = _explains(x, left, shape)
            _, _, bend = _line(x, shape)
            grams = amount if name == "back" else amount * (max(bend) - min(bend))
            if rest < best and abs(grams) > 60:
                pattern, size, best = name, grams, rest

    errors = tuple((p.signal - empty) / slope - p.grams for p in points)
    return Fit(slope, empty, tuple(points), errors, max(abs(v) for v in left), lift, offset, pattern, size,
               200 * noise / math.sqrt(spread))


ARM_STOPS = (2000, 5000, 10000, 15000)             # suggested forces in grams; any others work too


@dataclass
class Session:
    """One calibration in progress. Holds readings only; nothing here writes a file."""
    method: str                   # "arm" or "bench"
    empties: list = field(default_factory=list)
    points: list = field(default_factory=list)
    to_unload: list = field(default_factory=list)   # bench: totals still to visit on the way down
    going_down: bool = False
    highest: float | None = None  # arm: strongest signal recorded since the tip last left the scale
    redo: Point | None = None     # arm: the next point takes this one's place

    MIN_POINTS = 3

    @property
    def most(self):
        return 8 if self.method == "arm" else 6

    @property
    def ups(self):
        return [p for p in self.points if not p.back]

    @property
    def full(self):
        return len(self.points if self.method == "arm" else self.ups) >= self.most and self.redo is None

    @property
    def missing(self):
        """How many more different forces are needed before a result means anything."""
        different = []
        for grams in sorted(p.grams for p in self.points):
            if not different or grams > different[-1] * 1.1:
                different.append(grams)
        return max(0, self.MIN_POINTS - len(different))

    def watch(self, signal):
        """Follow the live signal, to know when the tip has left the scale."""
        if self.empties and signal - self.empties[0] < 0.002:       # under about 200 g
            self.highest = None

    def next_stop(self):
        """Arm: ("lower" or "raise", grams) to suggest next, or None when there is enough."""
        points = self.points
        if points and points[-1].back:
            below = [p.grams for p in self.ups if p.grams < 0.9 * points[-1].grams]
            return ("raise", max(below)) if len(below) > 1 else None
        top = max((p.grams for p in points), default=0)
        higher = [g for g in ARM_STOPS if g > 1.15 * top]
        if higher:
            return "lower", higher[0]
        below = [p.grams for p in points if p.grams < 0.9 * top]
        return ("raise", max(below)) if below else None

    def problem(self, grams, signal):
        """Why this point can't be added, or ''."""
        if not grams or grams < 100:
            return "Enter at least 100 g."
        if grams > RATED_G:
            return "That is over the cell's 200 kg limit."
        change = signal - self.empties[0]
        if change < -0.0005:
            return "The signal fell. The cell is being pulled."
        if change < 0.0005:
            return "The cell hardly feels a load. Is it pressing?"
        ups = self.ups
        if self.method == "bench" and not self.going_down and ups and grams <= ups[-1].grams:
            return f"Type the total: it must be over {load_text(ups[-1].grams)}."
        return ""

    def doubt(self, grams, signal, saved_scale):
        """A warning that doesn't stop the user: the number typed looks unlikely."""
        others = [p for p in self.points if p is not self.redo]
        if not grams:
            return ""
        change = signal - self.empties[0]
        if others:                                 # judge by this session's own points when there are any
            usual = statistics.median((p.signal - self.empties[0]) / p.grams for p in others)
            close = 1.25
        else:
            usual, close = abs(saved_scale or TYPICAL_SCALE), 1.67
        if abs(change / usual - grams) > 150 and not 1 / close < grams * usual / change < close:
            return "It doesn't fit the signal. Check g or kg."
        return ""

    def add(self, grams, signal):
        if self.method == "bench":
            back = self.going_down
        else:
            back = self.highest is not None and signal < self.highest - 0.02 * (self.highest - self.empties[0])
            self.highest = max(signal, self.highest or signal)
        point = Point(grams, signal, back)
        if self.redo in self.points:
            self.points[self.points.index(self.redo)] = point
        else:
            self.points.append(point)
        self.redo = None
        if self.going_down and self.to_unload:
            self.to_unload.pop(0)

    def remove(self, point):
        self.points.remove(point)
        if self.redo is point:
            self.redo = None

    def start_down(self):
        """The top weight has just been read, so the way down starts with the one below it."""
        self.going_down = True
        self.to_unload = [p.grams for p in reversed(self.ups[:-1])]

    def fit(self):
        return fit_scale(self.empties, self.points)


# ---- can this reading be trusted? ------------------------------------------------------------------------------

@dataclass(frozen=True)
class Status:
    """What the sensor thread is doing."""
    kind: str                     # starting, checking, ok, recheck, suspect, or a key of FAULTS
    detail: str = ""


FAULTS = {
    "no_board": ("No answer from the sensor board",
                 "Check that the ADS1256 board has power and its ribbon cable is pushed in at both ends."),
    "spi_off": ("The Pi's sensor port is off",
                "SPI, the port the board uses, is turned off. Turn it on in the Pi's settings, then restart."),
    "busy": ("Another program has the sensor",
             "Only one program can read it at a time. Close the other one, such as load_cell.py. "
             "This screen will carry on by itself."),
    "no_cell": ("No load cell connected",
                "The board works, but there is no load cell on it. Plug in its wires: green to AIN5, white to AIN6, "
                "black to GND, red to AIN7 and the Pi's 3.3 V."),
    "wiring": ("Load cell wiring problem", "Check the wires between the load cell and the board."),
    "software": ("The sensor program failed", "It will keep trying. If this stays, restart the Pi."),
}


@dataclass(frozen=True)
class View:
    """What the readings tab should show right now."""
    code: str
    level: str                    # ok, hold, wait, setup, warn, danger, fault
    title: str = ""
    advice: str = ""
    number: bool = False          # may the force be shown?
    action: str = ""              # calibrate or recheck


def assess(status, age, cal, signal):
    """Pick the one thing the user most needs to know. age is seconds since the last reading, or None."""
    if status.kind in FAULTS:
        title, advice = FAULTS[status.kind]
        return View(status.kind, "fault", title, status.detail or advice, action="recheck")
    if status.kind == "suspect":
        return View("suspect", "danger", "Signal is off the scale",
                    "If the arm is pressing, back off now. Checking the wires.")
    if status.kind == "recheck" and age is not None and age < HOLD_LIMIT:
        if cal.usable:
            return View("hold", "hold", "On hold: checking the sensor", number=True)
    if status.kind in ("starting", "checking") or (status.kind == "ok" and age is None):
        return View("starting", "wait", "Checking the sensor", "This takes a few seconds.")
    if age is None or age > STALE_AFTER:
        if status.kind == "recheck":
            return View("starting", "wait", "Checking the sensor", "This takes a few seconds.")
        return View("stale", "fault", "Readings have stopped",
                    "The last number is too old to show. Trying to reach the sensor again.", action="recheck")

    calibrated = cal.usable
    load = abs(cal.rough_grams(signal))
    if load >= RATED_G:
        return View("over", "danger", "Over 200 kg: back off now", "The cell can be damaged.", number=calibrated)
    if load >= WARN_G:
        return View("near", "warn", "Close to the 200 kg limit", "Don't push harder.", number=calibrated)
    if cal.unreadable:
        return View("cal_unreadable", "setup", "The saved calibration can't be read",
                    "The file is damaged. Calibrate again before using the readings.", action="calibrate")
    if cal.scale is None:
        return View("uncalibrated", "setup", "Not calibrated yet",
                    "The sensor works, but its signal can't be turned into a force until you calibrate.",
                    action="calibrate")
    if cal.provisional:
        return View("provisional", "setup", "Not calibrated for pushing",
                    "The saved scale came from pulling on the cell, so it can't be shown as a pushing force. "
                    "Calibrate on the arm first.", action="calibrate")
    if cal.zero_needed:
        return View("zero_needed", "setup", "Zero needed",
                    cal.zero_needed + " Let the cell hang on the arm, tip on, touching nothing. Then press Zero.")
    return View("ok", "ok", number=True)
