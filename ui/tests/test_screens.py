"""Uses the app the way a finger would, and checks every screen's layout. Needs PyQt5; no display needed."""
import csv
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import screens                                                               # noqa: E402
import sim                                                                   # noqa: E402


class Layout(unittest.TestCase):
    """Nothing cut off, overlapping or too small, on any screen."""


for _name, _group in screens.GROUPS.items():
    setattr(Layout, f"test_{_name}", lambda self, g=_group: self.assertEqual(g(None), []))


class Using(unittest.TestCase):
    def setUp(self):
        self.b = screens.Bench(speed=16)
        self.addCleanup(self.b.close)
        self.b.view("ok")

    def file(self):
        return json.loads(self.b.store.file.read_text())

    def test_opens_on_readings(self):
        self.assertEqual(self.b.main.pages.currentIndex(), 0)

    def test_arm_calibration_saves_the_scale_and_keeps_the_zero(self):
        b, old = self.b, -9.43e-6
        b.store.save_scale(old, method="load_cell.py")
        b.view("provisional")
        self.assertFalse(b.main.view.number, "a scale from pulling must not be shown as a push")
        b.tap("Calibration")
        b.tap("Calibrate on the arm")
        b.tap("Save zero")
        b.tap("Digital scale shows zero")
        zero = self.file()["zero"]
        for kg in (2, 5, 10):
            screens.press(b, kg)
            b.type(str(kg))
            b.tap("Add point")
        b.tap("See the result")
        self.assertEqual(self.file()["mv_per_v_per_gram"], old, "nothing saved before the user says so")
        b.tap("Save scale\u2026")
        b.tap("Save")
        self.assertEqual(self.file()["zero"], zero)
        self.assertAlmostEqual(self.file()["mv_per_v_per_gram"] / b.rig.per_gram, 1, 2)
        b.tap("Go to readings")
        b.view("ok")
        b.tap("Calibration")
        b.tap("Put the old scale back")
        b.tap("Put it back")
        self.assertEqual(self.file(), {"zero": zero, "mv_per_v_per_gram": old})

    def test_arm_calibration_asks_before_zeroing_while_pressing(self):
        b, before = self.b, self.file()
        b.rig.load = 20000
        b.tap("Calibration")
        b.tap("Calibrate on the arm")
        b.run(0.3)
        b.tap("Save zero")
        b.tap("Go back")
        self.assertEqual((self.file(), b.main.calibration.step), (before, "empty"))

    def test_a_point_is_not_used_if_the_force_moved_while_typing(self):
        b = self.b
        b.main.calibration.start("arm")
        b.tap("Calibration")
        b.tap("Save zero")
        b.tap("Digital scale shows zero")
        screens.press(b, 5)
        b.type("5")
        b.rig.load = 5400
        b.tap("Clear and read again")
        self.assertEqual(b.main.calibration.session.points, [])
        self.assertEqual(b.main.calibration.keypad.text, "")

    def test_leaving_the_bench_method_early_still_asks_for_a_zero(self):
        b, before = self.b, self.file()
        b.tap("Calibration")
        b.main.calibration.start("bench")
        b.tap("Record empty")
        b.tap("Cancel")
        self.assertEqual(self.file(), before)
        b.view("zero_needed")

    def test_zero_button_asks_before_hiding_a_load(self):
        b, before = self.b, self.file()
        b.rig.load = 12000
        b.run(0.3)
        b.tap("Zero")
        b.tap("Don't zero")
        self.assertEqual(self.file(), before)
        b.rig.load = 200
        b.run(0.3)
        b.tap("Zero")
        b.until(lambda: self.file()["zero"] != before["zero"])
        self.assertEqual(self.file()["mv_per_v_per_gram"], before["mv_per_v_per_gram"])

    def test_zero_gives_up_if_the_load_keeps_moving(self):
        b, before = self.b, self.file()
        b.rig.noise = 80
        b.run(0.2)
        b.tap("Zero")
        b.until(lambda: b.main.zeroing is None, 12)
        self.assertEqual(self.file(), before)

    def test_a_loose_wire_wipes_the_peak(self):
        b = self.b
        b.rig.load = 5000
        b.run(0.3)
        self.assertIsNotNone(b.main.peak.signal)
        b.rig.fault = "open"
        b.view("wiring")
        self.assertIsNone(b.main.peak.signal)
        self.assertEqual(len(b.main.trail), 0)

    def runs(self):
        return sorted((self.b.dir / "Force runs").glob("*"))

    def test_record_saves_a_run(self):
        b = self.b
        b.tap("Record")
        b.run(0.4)
        b.rig.load = 5000
        b.run(0.6)
        b.tap("Stop")
        path, = self.runs()
        self.assertTrue(path.name.startswith("SIMULATED_run_"))
        rows = list(csv.DictReader(path.open()))
        force = [float(r["force_kg"]) for r in rows]
        seconds = [float(r["seconds"]) for r in rows]
        self.assertGreater(len(rows), 20)
        self.assertEqual(seconds, sorted(seconds))
        self.assertLess(abs(force[0]), 0.1)
        self.assertAlmostEqual(force[-1], 5000 * b.rig.per_gram / 9.43e-6 / 1000, 1)
        self.assertIn("peak", b.main.toast.text())
        b.tap("Record")
        b.tap("Stop")
        self.assertEqual(len(self.runs()), 2, "a second run must not replace the first")

    def test_a_fault_and_a_new_zero_are_noted_in_the_run(self):
        b = self.b
        b.tap("Record")
        b.run(0.3)
        b.store.save_zero(0.0054)
        b.run(0.2)
        b.rig.fault = "open"
        b.view("wiring")
        b.rig.fault = None
        b.view("ok")
        b.run(0.3)
        b.tap("Stop")
        rows = list(csv.DictReader(self.runs()[0].open()))
        notes = [r["note"] for r in rows if r["note"]]
        self.assertEqual(len(notes), 2)
        self.assertIn("zero or scale", notes[0])
        self.assertIn("wiring", notes[1])
        self.assertFalse(rows[-1]["note"], "it carries on once the fault clears")

    def test_recording_stops_if_it_cannot_be_saved(self):
        b = self.b
        b.main.recorder.folder = Path("/proc/nowhere")
        b.tap("Record")
        self.assertFalse(b.main.recorder.active)
        b.main.recorder.folder = b.dir / "Force runs"
        b.tap("Record")
        b.main.recorder.file.close()
        b.main.recorder.file = open("/dev/full", "w")
        b.main.recorder.out = csv.writer(b.main.recorder.file)
        b.until(lambda: not b.main.recorder.active)
        b.until(lambda: b.button("Record"))

    def test_nothing_to_record_without_a_calibration(self):
        b = self.b
        b.store.save_scale(-9.43e-6, method="load_cell.py")
        b.view("provisional")
        self.assertFalse(b.button("Record").isEnabled())

    def test_simulated_is_always_labelled(self):
        self.assertEqual(self.b.main.chip_text.text(), "SIMULATED DATA")
        self.assertTrue(self.b.main.readings.window_.simulated)
        self.assertEqual(sim.HANGING_ZERO, 0.0053166)


if __name__ == "__main__":
    unittest.main()
