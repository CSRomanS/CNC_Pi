"""The real sensor thread and the real load_cell.py wiring check, on simulated voltages."""
import contextlib
import io
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import sim                                                                   # noqa: E402
import ads1256_test                                                          # noqa: E402
import load_cell                                                             # noqa: E402
import sensor                                                                # noqa: E402
from model import CalStore                                                   # noqa: E402


class Thread(unittest.TestCase):
    def setUp(self):
        self.rig = sim.Rig(speed=20)
        self.s = sensor.Sensor(self.rig.open, retry=0.05)
        self.s.start()
        self.addCleanup(self.s.stop)
        self.got = []
        self.seen = []

    def wait(self, kind, seconds=5):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            status, new = self.s.drain()
            self.got += new
            if not self.seen or self.seen[-1] != status.kind:
                self.seen.append(status.kind)
            if status.kind == kind:
                return status
            time.sleep(0.002)
        self.fail(f"never became {kind}; saw {self.seen}")

    def test_reads_the_right_force(self):
        self.rig.load = 5000
        self.wait("ok")
        time.sleep(0.2)
        self.wait("ok")
        self.assertGreater(len(self.got), 10)
        for _, signal in self.got:
            self.assertAlmostEqual((signal - sim.HANGING_ZERO) / self.rig.per_gram, 5000, delta=40)

    def test_every_fault_shows_and_clears(self):
        for fault, kind in (("no_board", "no_board"), ("stuck", "no_board"), ("reset", "no_board"),
                            ("open", "wiring")):
            with self.subTest(fault):
                self.wait("ok")
                self.rig.fault = fault
                self.wait(kind)
                self.rig.fault = None
                self.wait("ok")

    def test_faults_found_when_opening(self):
        self.wait("ok")
        for fault, kind in (("busy", "busy"), ("spi_off", "spi_off"), ("supply", "wiring"),
                            ("absent", "no_cell")):
            with self.subTest(fault):
                self.rig.fault = "no_board"
                self.wait("no_board")
                self.rig.fault = fault
                self.wait(kind)
                self.rig.fault = None
                self.wait("ok")

    def test_loose_supply_wire_is_noticed_between_checks(self):
        with mock.patch.object(sensor, "PEEK_EVERY", 0.1):
            self.wait("ok")
            self.rig.fault = "supply"
            self.assertIn("red", self.wait("wiring", 2).detail)

    def test_unplugging_the_cell_shows_no_load_cell(self):
        self.wait("ok")
        self.rig.fault = "absent"
        self.wait("no_cell")
        self.got.clear()
        for _ in range(50):                       # and drifting inputs never turn into readings
            time.sleep(0.01)
            self.assertEqual(self.s.drain(), (self.s._status, []))

    def test_peek_leaves_the_readings_alone(self):
        with mock.patch.object(sensor, "PEEK_EVERY", 0.02):
            self.rig.load = 5000
            self.wait("ok")
            time.sleep(0.4)
            self.wait("ok")
        for _, signal in self.got:
            self.assertAlmostEqual((signal - sim.HANGING_ZERO) / self.rig.per_gram, 5000, delta=40)

    def test_real_overload_is_not_called_a_wiring_fault(self):
        self.wait("ok")
        self.rig.load = 330_000
        self.wait("suspect")
        self.got.clear()
        self.wait("ok")
        self.assertNotIn("wiring", self.seen)
        self.assertGreater(self.got[-1][1], sensor.IMPOSSIBLE)

    def test_routine_check_waits_while_something_is_pressing(self):
        with mock.patch.object(sensor, "RECHECK_EVERY", 0.1):
            self.s.keep_reading = True
            self.wait("ok")
            time.sleep(0.4)
            self.assertNotIn("recheck", self.seen)
            self.s.keep_reading = False
            self.wait("recheck")
            self.wait("ok")

    def test_stops_quickly_and_lets_go(self):
        for fault in (None, "hang"):
            rig = sim.Rig(speed=1)
            s = sensor.Sensor(rig.open)
            s.start()
            time.sleep(0.3)
            self.assertTrue(rig.is_open)
            rig.fault = fault
            start = time.monotonic()
            self.assertTrue(s.stop())
            self.assertLess(time.monotonic() - start, 0.5)
            self.assertFalse(rig.is_open)


class Pin:
    def __init__(self, pin, **_):
        if pin == ads1256_test.PIN_DRDY and Pin.fail:
            raise OSError("GPIO busy")
        self.is_active = False
        Pin.held.add(pin)
        self.pin = pin

    def close(self):
        Pin.held.discard(self.pin)


class RealBoardClass(unittest.TestCase):
    """The wrapper around the real ADS1256 class, with stand-ins for the Pi's pin and SPI libraries."""

    def setUp(self):
        Pin.held, Pin.fail = set(), False
        for name, fake in (("DigitalOutputDevice", Pin), ("InputDevice", Pin), ("spidev", mock.MagicMock())):
            p = mock.patch.object(ads1256_test, name, fake)
            p.start()
            self.addCleanup(p.stop)

    def test_lets_go_of_pins_when_opening_fails_halfway(self):
        Pin.fail = True
        with self.assertRaises(OSError) as caught:
            sensor.open_board(threading.Event())
        self.assertEqual(sensor.explain(caught.exception).kind, "busy")
        self.assertEqual(Pin.held, set())

    def test_waiting_times_out_or_stops(self):
        stopping = threading.Event()
        board = sensor.open_board(stopping)
        with self.assertRaises(TimeoutError):
            board.wait_drdy(0.02)
        stopping.set()
        with self.assertRaises(sensor.Stopped):
            board.wait_drdy(5)
        board.close()
        self.assertEqual(Pin.held, set())


class WorksWithLoadCellPy(unittest.TestCase):
    """load_cell.py must read, and keep working with, a file this app has saved."""

    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "load_cell_cal.json"
            store = CalStore(file, Path(folder) / "data")
            rig = sim.Rig(speed=50)
            store.save_zero(sim.HANGING_ZERO)
            store.save_scale(rig.per_gram, method="arm")
            rig.load = 5000
            args = ["load_cell.py", "--seconds", "0.2"]
            out = io.StringIO()
            with mock.patch.object(load_cell, "CAL_FILE", file), mock.patch.object(sys, "argv", args), \
                    mock.patch.object(load_cell, "ADS1256", lambda: sim.SimADC(rig)), contextlib.redirect_stdout(out):
                self.assertEqual(load_cell.main(), 0)
                shown = float(out.getvalue().splitlines()[-1].split()[0])
                self.assertAlmostEqual(shown, 5000, delta=40)       # push reads positive there as well
                rig.load = 0
                sys.argv.append("--tare")
                self.assertEqual(load_cell.main(), 0)
            self.assertTrue(store.reload_if_changed())
            self.assertEqual(json.loads(file.read_text())["mv_per_v_per_gram"], rig.per_gram)
            self.assertEqual(store.cal.scale, rig.per_gram)


if __name__ == "__main__":
    unittest.main()
