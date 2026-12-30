"""Reads the load cell on its own thread, so a slow or stuck sensor can't freeze the screen.

Uses the ADS1256 and LoadCell classes from ../ads1256 unchanged. The screen calls drain() on a timer.
"""
import logging
import sys
import threading
import time
from collections import deque
from pathlib import Path

from model import Status

ADS_DIR = Path(__file__).resolve().parent.parent / "ads1256"
if str(ADS_DIR) not in sys.path:
    sys.path.insert(0, str(ADS_DIR))

log = logging.getLogger("sensor")

RETRY = 2.0           # seconds between tries after a fault
PEEK_EVERY = 5        # seconds between looks at one signal wire's voltage; each costs one reading
RECHECK_EVERY = 120   # measure the supply this often while nothing is pressing; readings pause for 1.5 s
RECHECK_LATEST = 600  # and at least this often even under load
IMPOSSIBLE = 3.0      # mV/V. 200 kg gives about 2, so more than this may be a loose wire
STUCK = 10            # this many identical readings in a row: real ones always differ slightly


class Stopped(Exception):
    """The program is closing."""


class Fault(Exception):
    def __init__(self, kind, detail=""):
        super().__init__(detail or kind)
        self.kind, self.detail = kind, detail


def open_board(stopping):
    """The real ADC. Imported here so the simulator runs on a computer without the Pi's libraries."""
    from ads1256_test import ADS1256

    class Board(ADS1256):
        def __init__(self):
            try:
                super().__init__()
            except BaseException:
                self.close()      # let go of whatever was claimed before it failed
                raise

        def close(self):
            for name in ("spi", "cs", "pdwn", "drdy"):
                part = getattr(self, name, None)
                if part is not None:
                    try:
                        part.close()
                    except Exception:
                        log.exception("closing %s", name)

        def wait_drdy(self, timeout=0.5):
            """Same as the original, but it sleeps between looks. The original spins, which would starve the screen."""
            end = time.monotonic() + timeout
            while not self.drdy.is_active:
                if stopping.is_set():
                    raise Stopped
                if time.monotonic() > end:
                    raise TimeoutError("The board never said it had a reading ready.")
                time.sleep(0.0005)

    return Board()


def explain(error):
    """Turn whatever went wrong into one of model.FAULTS."""
    if isinstance(error, Fault):
        return Status(error.kind, error.detail)
    text = str(error)
    if "busy" in text.lower():
        return Status("busy")
    if isinstance(error, FileNotFoundError):
        return Status("spi_off")
    if isinstance(error, TimeoutError) or "Chip ID" in text:
        return Status("no_board")
    if isinstance(error, RuntimeError) and "Supply" in text:
        return Status("wiring", text)
    log.error("unexpected sensor error", exc_info=error)
    return Status("software", f"{type(error).__name__}: {text}"[:160] + ". It will keep trying.")


class Sensor(threading.Thread):
    def __init__(self, open_adc=open_board, retry=RETRY):
        super().__init__(name="sensor", daemon=True)
        self.open_adc, self.retry = open_adc, retry
        self.stopping = threading.Event()
        self.wake = threading.Event()       # cuts the wait between tries short
        self.keep_reading = False           # set by the screen: don't pause for a routine check now
        self._lock = threading.Lock()
        self._status = Status("starting")
        self._new = deque(maxlen=600)
        self.supply = None

    # ---- called by the screen ----
    def drain(self):
        """(status, readings since the last call). Each reading is (time.monotonic(), mV/V)."""
        with self._lock:
            new = list(self._new)
            self._new.clear()
            return self._status, new

    def try_again(self):
        self.wake.set()

    def stop(self, timeout=5):
        self.stopping.set()
        self.wake.set()
        if self.is_alive():
            self.join(timeout)
        return not self.is_alive()

    # ---- the thread ----
    def _set(self, status):
        with self._lock:
            if status != self._status:
                log.info("sensor: %s %s", status.kind, status.detail)
            self._status = status

    def run(self):
        while not self.stopping.is_set():
            self.wake.clear()
            try:
                self._session()
            except Stopped:
                break
            except Exception as error:      # any failure becomes a message on screen, then another try
                self._set(explain(error))
            self.wake.wait(self.retry)

    def _session(self):
        adc = self.open_adc(self.stopping)
        try:
            adc.start()
            from load_cell import RATE_10SPS, SIG_N, SIG_P, GAIN, LoadCell
            from ads1256_test import GAIN_BITS, REG_ADCON, REG_DRATE
            cell = LoadCell(adc)
            if self._status.kind == "starting":
                self._set(Status("checking"))
            self._full_check(cell)
            checked = peeked = time.monotonic()
            count, last, same, trusted_until, wires = 0, None, 0, 0.0, [SIG_P, SIG_N]

            while not self.stopping.is_set():
                # cell.read() would stop to re-measure the supply every 30 s, even in the middle of a push.
                # Read the pair directly and choose the moment for that below.
                signal = adc.read_volts(SIG_P, SIG_N) * 1000 / cell.excitation
                now = time.monotonic()
                count += 1

                same = same + 1 if signal == last else 0
                last = signal
                if same >= STUCK:
                    raise Fault("no_board", "The board keeps sending the same value. Check its ribbon cable.")
                if count % 10 == 0 and (adc.read_reg(REG_ADCON) & 0x3F != GAIN_BITS[GAIN]
                                        or adc.read_reg(REG_DRATE) != RATE_10SPS):
                    raise Fault("no_board", "The board lost its settings, so its power may have dipped. "
                                            "Check its power wire.")
                if abs(signal) > IMPOSSIBLE and now > trusted_until:
                    self._set(Status("suspect"))
                    self._full_check(cell)  # a loose wire is caught here; a real overload passes
                    checked = time.monotonic()
                    trusted_until = checked + 5
                    continue

                self._set(Status("ok"))
                with self._lock:
                    self._new.append((now, signal))

                if now - peeked > PEEK_EVERY:
                    self._peek(cell, wires[0])
                    wires.reverse()
                    peeked = now
                since = now - checked
                if since > RECHECK_LATEST or (since > RECHECK_EVERY and not self.keep_reading):
                    self._set(Status("recheck"))
                    cell.sense()
                    self.supply = cell.excitation
                    checked = time.monotonic()
        finally:
            adc.close()

    def _full_check(self, cell):
        _, bad = cell.check()
        if any("No load cell" in line for line in bad):
            raise Fault("no_cell")          # whatever else is wrong, this explains it
        if bad:
            raise Fault("wiring", bad[0])
        self.supply = cell.excitation

    @staticmethod
    def _peek(cell, wire):
        """Does this signal wire still sit near half the supply? Any of the cell's four wires coming off moves it.

        Only the amplifier setting changes, and it is put back, so the chip's own calibration isn't disturbed.
        """
        from ads1256_test import GAIN_BITS, REG_ADCON
        adc, usual = cell.adc, cell.adc.gain
        adc.write_reg(REG_ADCON, GAIN_BITS[1])
        adc.gain = 1
        volts = adc.read_volts(wire)
        adc.write_reg(REG_ADCON, GAIN_BITS[usual])
        adc.gain = usual
        if abs(volts - cell.excitation / 2) > 0.15 * cell.excitation:
            first = "red" if volts < 0.15 * cell.excitation else "green, white and black"
            raise Fault("wiring", f"A load cell wire has come loose. Check {first} first.")
