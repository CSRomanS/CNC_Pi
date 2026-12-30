"""A pretend load cell for trying the screen without the Pi. The app labels everything it shows SIMULATED DATA.

It stands in for the ADS1256 class, underneath load_cell.py, so the real wiring check and voltage maths still run.
"""
import math
import random
import sys
import threading
import time
import types

for _name in ("spidev", "gpiozero"):      # ads1256_test.py imports these; the simulator never uses them
    try:
        __import__(_name)
    except ImportError:
        sys.modules[_name] = types.SimpleNamespace(SpiDev=None, DigitalOutputDevice=None, InputDevice=None)

import sensor                              # noqa: E402  (puts ../ads1256 on the path)
from ads1256_test import AINCOM, GAIN_BITS, REG_ADCON, REG_DRATE   # noqa: E402

HANGING_ZERO = 0.0053166
UPSIDE_DOWN_ZERO = 0.0084


class Rig:
    """The pretend machine. Set load (grams, push positive) and fault from any thread."""

    def __init__(self, demo=False, speed=1.0, noise=4.0):
        self.load, self.offset = 0.0, HANGING_ZERO
        self.per_gram = 1.012e-5
        self.noise = noise                 # grams
        self.fault = None                  # no_board, absent, open, supply, busy, spi_off, hang, stuck, reset
        self.demo, self.speed = demo, speed
        self.started = time.monotonic()
        self.is_open = False
        self.opened = 0
        self.pressed_at, self.slip = None, 0.0     # set once the arm is moved by touch

    STOPS = (0, 2000, 5000, 10000, 15000, 20000)

    def move_arm(self, lower):
        """Bring the pretend arm to the next stop, onto pretend foam that takes a while to relax."""
        now = self.load if self.pressed_at else 0
        stops = [g for g in self.STOPS if (g > now + 500 if lower else g < now - 500)]
        if stops:
            self.demo, self.pressed_at = False, time.monotonic()
            self.load = stops[0] if lower else stops[-1]
            if self.load:                  # nobody stops an arm at a round number
                self.load += random.randint(-15, 15) * 10
            self.slip = random.gauss(0, 20) if self.load else 0.0

    def on_scale(self):
        """What the pretend digital scale under the foam shows, in grams."""
        relaxing = 0.05 * math.exp(-(time.monotonic() - self.pressed_at) / 6) if self.pressed_at else 0
        return self.load * (1 + relaxing)

    def force(self):
        if self.pressed_at:
            return self.on_scale() + self.slip
        if not self.demo:
            return self.load
        t = (time.monotonic() - self.started) % 24     # a push that builds, holds and lets go
        if t < 6 or t > 20:
            return self.load
        rise = min(1, (t - 6) / 3) * min(1, (20 - t) / 1.5)
        return self.load + 12_600 * rise * rise * (3 - 2 * rise) + 250 * math.sin(t * 2.1) * rise

    def open(self, stopping):
        if self.fault == "busy":
            raise OSError("GPIO busy")
        if self.fault == "spi_off":
            raise FileNotFoundError("/dev/spidev0.0")
        if self.is_open:
            raise OSError("GPIO busy")
        self.is_open = True
        self.opened += 1
        return SimADC(self, stopping)


class SimADC:
    RATES = {0x23: 10, 0x82: 100}

    def __init__(self, rig, stopping=None):
        self.rig, self.stopping = rig, stopping or threading.Event()
        self.regs = {}
        self.current = 0

    def _wait(self, seconds):
        if self.rig.fault == "hang":       # stuck hardware: nothing comes back until the fault is cleared
            while self.rig.fault == "hang" and not self.stopping.is_set():
                time.sleep(0.01)
        if self.rig.fault == "no_board":
            raise TimeoutError("DRDY never went low.")
        if self.stopping.wait(seconds / self.rig.speed):
            raise sensor.Stopped

    def start(self):
        self._wait(0.05)
        self.configure(1, 0x82)

    def close(self):
        self.rig.is_open = False

    def configure(self, gain, drate, buffered=False, test_current=0):
        self.gain, self.rate, self.current = gain, self.RATES[drate], [0, 0.5e-6, 2e-6, 10e-6][test_current]
        self.regs = {REG_ADCON: GAIN_BITS[gain], REG_DRATE: drate}
        self._wait(12.3 / self.rate)       # the chip calibrates itself: 0.12 s, or 1.2 s at the slow rate
        if self.rig.fault == "reset":
            self.rig.fault = None

    def write_reg(self, reg, value):
        self.regs[reg] = value

    def read_reg(self, reg):
        return 0xF0 if self.rig.fault == "reset" else self.regs[reg]

    def read_volts(self, channel, negative=AINCOM):
        self._wait(1 / self.rate)
        rig, supply = self.rig, 0.4 if self.rig.fault == "supply" else 3.263
        if rig.fault == "stuck":
            return 0.0
        if rig.fault == "absent":          # nothing plugged in: inputs drift, and the test current runs them up
            return 2.4 if self.current else random.uniform(0.2, 1.0)
        if channel == 7:
            return supply + random.gauss(0, 1e-4)
        if negative == AINCOM:
            drift = 1.1 if rig.fault == "open" and channel == 5 else 0
            return supply / 2 - 0.013 + drift + random.gauss(0, 1e-4)
        if rig.fault == "open":
            return 0.078 if self.gain == 64 else 0.9
        signal = rig.offset + rig.per_gram * (rig.force() + random.gauss(0, rig.noise))
        return signal * supply / 1000 + self.current * 350
