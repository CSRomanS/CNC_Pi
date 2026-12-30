"""Calibration maths, what gets saved, and when a reading may be shown."""
import json
import random
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from model import (Cal, CalStore, Point, Session, Status, Steady, assess, capture, error_text, fit_scale,   # noqa: E402
                   load_text, show)

K = 1.0e-5
STOPS = (2000, 5000, 10000, 15000, 10000, 5000)
GOOD = Cal(zero=0.005, scale=K)
OK = Status("ok")


def points(pairs, zero=0.005, k=K):
    return [Point(g, zero + k * (g + off)) for g, off in pairs]


class Fitting(unittest.TestCase):
    def test_perfect_line(self):
        fit = fit_scale([0.005], points([(5000, 0), (10000, 0), (20000, 0)]))
        self.assertAlmostEqual(fit.scale, K, 12)
        self.assertLess(fit.worst, 0.001)
        self.assertEqual(fit.grade, "good")

    def test_scale_ignores_where_zero_is(self):
        for zero in (-0.02, 0.0, 0.0084):
            fit = fit_scale([zero], points([(5000, 20), (10000, -30), (20000, 10)], zero))
            self.assertAlmostEqual(fit.scale / K, 1, 2)

    def test_contact_shift_stays_out_of_the_scale(self):
        fit = fit_scale([0.005], points([(g, 300) for g in STOPS]))
        self.assertAlmostEqual(fit.scale / K, 1, 6)
        self.assertAlmostEqual(fit.offset, 300, 3)
        self.assertEqual((fit.grade, fit.pattern), ("good", ""))

    def test_errors_are_what_the_display_would_show(self):
        fit = fit_scale([0.005], points([(5000, 40), (10000, -60), (20000, 25)]))
        after = Cal(zero=0.005, scale=fit.scale)
        for p, e in zip(fit.points, fit.errors):
            self.assertAlmostEqual(after.grams(p.signal) - p.grams, e, 6)

    def test_mistyped_point_is_caught(self):
        fit = fit_scale([0.005], [Point(5000, 0.055), Point(12000, 0.105), Point(15000, 0.155)])
        self.assertEqual(fit.grade, "poor")
        self.assertEqual(fit.outlier.grams, 12000)

    def test_difference_between_going_down_and_coming_back(self):
        ups = points([(2000, 0), (5000, 0), (10000, 0), (15000, 0)])
        fit = fit_scale([0.005], ups + [Point(g, 0.005 + K * (g + 180), True) for g in (10000, 5000)])
        self.assertEqual(fit.pattern, "back")
        self.assertGreater(fit.size, 100)

    def test_curve(self):
        for bend in (200, -200):
            fit = fit_scale([0.005], points([(g, bend * (1 - ((g - 8500) / 6500) ** 2)) for g in STOPS]))
            self.assertEqual(fit.pattern, "curve")
            self.assertEqual(fit.size < 0, bend > 0)       # negative: high in the middle

    def test_ordinary_noise_is_not_called_a_pattern(self):
        rng, false = random.Random(7), 0
        for _ in range(400):
            fit = fit_scale([0.005], [Point(g, 0.005 + K * (g + rng.gauss(0, 40)), i > 3)
                                      for i, g in enumerate(STOPS)])
            false += bool(fit.pattern or fit.offset)
        self.assertLess(false / 400, 0.12)

    def test_loads_bunched_together_lean_on_the_empty_reading(self):
        fit = fit_scale([0.005], points([(9000, 40), (10000, -40), (11000, 40)]))
        self.assertLess(abs(fit.scale / K - 1), 0.01)

    def test_pull_is_refused(self):
        with self.assertRaises(ValueError):
            fit_scale([0.005], points([(5000, 0), (10000, 0)], k=-K))


class Entering(unittest.TestCase):
    def setUp(self):
        self.s = Session("bench", empties=[0.005])

    def test_problems(self):
        at = lambda g: 0.005 + K * g                                                       # noqa: E731
        self.assertIn("at least", self.s.problem(None, at(5000)))
        self.assertIn("200 kg", self.s.problem(250_000, at(5000)))
        self.assertIn("pulled", self.s.problem(5000, at(-5000)))
        self.assertIn("hardly", self.s.problem(5000, at(10)))
        self.assertEqual(self.s.problem(5000, at(5000)), "")

    def test_bench_wants_the_total_not_the_added_weight(self):
        self.s.add(5000, 0.055)
        self.assertIn("total", self.s.problem(5000, 0.105))
        self.assertEqual(self.s.problem(10000, 0.105), "")

    def test_grams_typed_as_kilograms(self):
        self.assertIn("g or kg", self.s.doubt(1880, 0.005 + K * 18800, None))
        self.assertEqual(self.s.doubt(1880, 0.005 + K * 1900, -9.4e-6), "")

    def test_way_down_skips_the_top_weight(self):
        for g in (5000, 10000, 20000):
            self.s.add(g, 0.005 + K * g)
        self.s.start_down()
        self.assertEqual(self.s.to_unload, [10000, 5000])
        self.s.add(10000, 0.105)
        self.assertEqual(self.s.to_unload, [5000])
        self.assertTrue(self.s.points[-1].back)


class ArmSession(unittest.TestCase):
    def setUp(self):
        self.s = Session("arm", empties=[0.005])

    def press(self, grams):
        self.s.watch(0.005 + K * grams)
        self.s.add(grams, 0.005 + K * grams)

    def test_suggests_the_agreed_stops(self):
        suggested = []
        while self.s.next_stop():
            suggested.append(self.s.next_stop())
            self.press(suggested[-1][1])
        self.assertEqual(suggested, [("lower", 2000), ("lower", 5000), ("lower", 10000), ("lower", 15000),
                                     ("raise", 10000), ("raise", 5000)])
        self.assertEqual([p.back for p in self.s.points], [False] * 4 + [True] * 2)

    def test_a_digital_scale_with_a_low_limit(self):
        for grams in (1000, 2000, 3000):
            self.press(grams)
        self.press(2000)
        self.assertTrue(self.s.points[-1].back)
        self.assertEqual(self.s.missing, 0)
        self.assertIsNone(self.s.next_stop())

    def test_lifting_clear_starts_a_new_way_down(self):
        self.press(10000)
        self.s.watch(0.005)
        self.press(5000)
        self.assertFalse(self.s.points[-1].back)

    def test_redo_keeps_its_place_and_drop_removes(self):
        for grams in (2000, 5000, 10000):
            self.press(grams)
        self.s.redo = self.s.points[1]
        self.press(5200)
        self.assertEqual([p.grams for p in self.s.points], [2000, 5200, 10000])
        self.s.remove(self.s.points[0])
        self.assertEqual(self.s.missing, 1)

    def test_three_readings_of_one_force_are_not_three_forces(self):
        for grams in (5000, 5050, 5100):
            self.press(grams)
        self.assertEqual(self.s.missing, 2)


class Capturing(unittest.TestCase):
    @staticmethod
    def samples(values):
        return [(i * 0.1, v) for i, v in enumerate(values)]

    def test_steady_press(self):
        mean, still = capture(self.samples([0.1, 0.10004] * 30), 3.0, 0.005)
        self.assertTrue(still)
        self.assertAlmostEqual(mean, 0.10002, 6)

    def test_uses_only_the_second_before_typing_and_after(self):
        mean, still = capture(self.samples([0.05] * 20 + [0.1] * 40), 3.0, 0.005)
        self.assertEqual((mean, still), (0.1, True))

    def test_force_that_moved_is_refused(self):
        self.assertFalse(capture(self.samples([0.1] * 30 + [0.102] * 20), 3.0, 0.005)[1])
        self.assertFalse(capture(self.samples([0.1 + i * 5e-5 for i in range(60)]), 3.0, 0.005)[1], "creeping")

    def test_missing_readings_are_refused(self):
        s = self.samples([0.1] * 50)
        self.assertEqual(capture(s[:25] + s[35:], 2.5, 0.005), (None, False))
        self.assertEqual(capture(s[:3], 0.2, 0.005), (None, False))


class Saving(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.file = self.dir / "load_cell_cal.json"
        self.file.write_text('{\n  "zero": 0.0053165702063886575,\n  "mv_per_v_per_gram": -9.430171089864186e-06\n}\n')
        self.store = self.open()

    def open(self):
        return CalStore(self.file, self.dir / "data")

    def saved(self):
        return json.loads(self.file.read_text())

    def test_saving_a_scale_never_changes_the_zero(self):
        self.store.save_scale(K, method="arm", top=20000)
        self.assertEqual(self.saved(), {"zero": 0.0053165702063886575, "mv_per_v_per_gram": K})

    def test_zero_changed_by_another_program_survives_a_scale_save(self):
        self.file.write_text('{"zero": 0.0061, "mv_per_v_per_gram": -9e-06}')
        self.store.save_scale(K, method="arm")
        self.assertEqual(self.saved()["zero"], 0.0061)

    def test_saving_a_zero_never_changes_the_scale(self):
        self.store.save_zero(0.0071)
        self.assertEqual(self.saved(), {"zero": 0.0071, "mv_per_v_per_gram": -9.430171089864186e-06})

    def test_previous_scale_comes_back_without_touching_the_zero(self):
        self.store.save_scale(K, method="arm")
        self.store.save_zero(0.0099)
        store = self.open()                                      # as after a restart
        self.assertEqual(store.previous["scale"], -9.430171089864186e-06)
        store.restore_previous()
        self.assertEqual(self.saved(), {"zero": 0.0099, "mv_per_v_per_gram": -9.430171089864186e-06})
        store.restore_previous()                                 # and the newer one can come back too
        self.assertEqual(self.saved()["mv_per_v_per_gram"], K)

    def test_bench_blocks_readings_until_a_new_zero_even_after_restart(self):
        self.store.require_zero("The cell has been off the arm.")
        self.store.save_scale(K, method="bench")
        store = self.open()
        self.assertEqual(assess(OK, 0.1, store.cal, 0.02).code, "zero_needed")
        self.assertFalse(assess(OK, 0.1, store.cal, 0.02).number)
        store.save_zero(0.0055)
        self.assertEqual(assess(OK, 0.1, self.open().cal, 0.02).code, "ok")

    def test_zero_taken_with_load_cell_py_also_counts(self):
        self.store.require_zero("moved")
        self.file.write_text('{"zero": 0.00777, "mv_per_v_per_gram": 1e-05}')
        self.assertTrue(self.store.reload_if_changed())
        self.assertEqual(self.store.cal.zero_needed, "")

    def test_damaged_file(self):
        self.file.write_text('{"zero": 0.00')
        self.store.reload_if_changed()
        self.assertTrue(self.store.cal.unreadable)
        self.store.save_zero(0.006)
        self.assertEqual(self.saved(), {"zero": 0.006})
        self.assertEqual(len(list((self.dir / "data").glob("unreadable-*"))), 1)

    def test_nonsense_values(self):
        self.file.write_text('{"zero": NaN, "mv_per_v_per_gram": 0}')
        self.assertIsNone(self.open().cal.zero)
        self.assertIsNone(self.open().cal.scale)


class Trust(unittest.TestCase):
    def test_push_is_positive_with_either_sign_of_scale(self):
        for scale in (K, -K):
            cal = Cal(zero=0.005, scale=scale)
            self.assertAlmostEqual(cal.grams(0.055), 5000, 6)
            self.assertAlmostEqual(cal.grams(-0.045), -5000, 6)

    def test_no_number_unless_it_can_be_trusted(self):
        for status, age, cal, code in (
                (Status("wiring"), 0.1, GOOD, "wiring"), (Status("no_cell"), 0.1, GOOD, "no_cell"), (Status("no_board"), 0.1, GOOD, "no_board"),
                (Status("busy"), None, GOOD, "busy"), (Status("spi_off"), None, GOOD, "spi_off"),
                (Status("software", "x"), 0.1, GOOD, "software"), (Status("starting"), None, GOOD, "starting"),
                (Status("checking"), 0.1, GOOD, "starting"), (Status("suspect"), 0.1, GOOD, "suspect"),
                (OK, 1.1, GOOD, "stale"), (OK, None, GOOD, "starting"), (Status("recheck"), 4.1, GOOD, "starting"),
                (OK, 0.1, Cal(), "uncalibrated"), (OK, 0.1, Cal(zero=0.005), "uncalibrated"),
                (OK, 0.1, Cal(scale=K, zero_needed="x"), "zero_needed"),
                (OK, 0.1, Cal(zero=0.005, scale=-9.43e-6), "provisional"),
                (Status("recheck"), 0.9, Cal(zero=0.005, scale=-9.43e-6), "provisional"),
                (OK, 0.1, Cal(unreadable=True), "cal_unreadable")):
            view = assess(status, age, cal, 0.01)
            self.assertEqual((view.code, view.number), (code, False), status)

    def test_number_on_hold_is_marked(self):
        view = assess(Status("recheck"), 1.5, GOOD, 0.01)
        self.assertEqual((view.level, view.number), ("hold", True))

    def test_overload_both_ways_and_before_calibration(self):
        for g, code in ((159_000, "ok"), (161_000, "near"), (200_500, "over"), (-201_000, "over")):
            self.assertEqual(assess(OK, 0.1, GOOD, 0.005 + K * g).code, code)
        self.assertEqual(assess(OK, 0.1, Cal(), 2.1).code, "over")
        self.assertFalse(assess(OK, 0.1, Cal(), 2.1).number)


class SteadyReading(unittest.TestCase):
    @staticmethod
    def fill(values, step=0.1):
        s = Steady()
        for i, v in enumerate(values):
            s.add(i * step, v)
        return s

    def test_steady(self):
        self.assertTrue(self.fill([0.1, 0.10004] * 10).ok())
        self.assertFalse(self.fill([0.1] * 19).ok(), "not enough readings yet")
        self.assertFalse(self.fill([0.1 + i * 5e-5 for i in range(20)]).ok(), "still creeping")
        self.assertFalse(self.fill([0.1, 0.1005] * 10).ok(), "shaking")

    def test_a_gap_starts_over(self):
        s = self.fill([0.1] * 20)
        s.add(5.0, 0.1)
        self.assertEqual(len(s.samples), 1)


class Words(unittest.TestCase):
    def test_words(self):
        self.assertEqual(show(12473, "kg"), "12.47")
        self.assertEqual(show(-3, "kg"), "0.00")
        self.assertEqual(show(1882, "g"), "1,880")
        self.assertEqual(show(1000, "N"), "9.8")
        self.assertEqual(show(-1880, "kg"), "\u22121.88")
        self.assertEqual(load_text(-0.4), "0 g")
        self.assertEqual(load_text(999.7), "1 kg")
        self.assertEqual(error_text(-35), "35 g low")
        self.assertEqual(error_text(4), "spot on")


if __name__ == "__main__":
    unittest.main()
