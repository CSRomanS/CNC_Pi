#!/usr/bin/env python3
"""Read a load cell wired straight to the ADS1256 board (no HX711, no Nano).

Wiring (load cell -> where):
  Red   (E+) -> Pi pin 1 (3.3V), and also to AIN7
  Black (E-) -> any GND pin in the board's AIN rows
  Green (A+) -> AIN5
  White (A-) -> AIN6
Do not use 5V for red: AIN7 would go over its 5V limit.

AIN7 measures the voltage feeding the cell. Dividing by it cancels out any
wander in the Pi's 3.3V supply.

Run:
  python3 load_cell.py --check      test the wiring, then exit
  python3 load_cell.py              print readings (Ctrl+C stops)
  python3 load_cell.py --tare       zero with nothing on the cell, then print
  python3 load_cell.py --cal 500    calibrate with a 500 g weight on, then print
  add --seconds 10 to stop after 10 seconds

Zero and calibration are saved in load_cell_cal.json beside this script.
"""
import argparse
import json
import statistics
import sys
import time
from pathlib import Path

from ads1256_test import ADS1256

SIG_P, SIG_N, SENSE = 5, 6, 7     # AIN numbers for green, white, red
GAIN = 64                         # +/-78 mV range; a cell gives a few mV
RATE_10SPS = 0x23                 # slow and quiet; also rejects 50/60 Hz hum
RATE_100SPS = 0x82
SENSE_EVERY = 30                  # seconds between checks of the supply voltage
AVERAGE = 20                      # readings averaged for tare and calibration
CAL_FILE = Path(__file__).with_name("load_cell_cal.json")


class LoadCell:
    def __init__(self, adc):
        self.adc = adc
        self.excitation = None
        self.sensed_at = 0

    def check(self):
        """Return (list of result lines, list of problems)."""
        adc, info, bad = self.adc, [], []

        adc.configure(1, RATE_100SPS)
        exc = statistics.mean(adc.read_volts(SENSE) for _ in range(5))
        info.append(f"Supply to the cell (AIN{SENSE}): {exc:.3f} V")
        if not 3.0 < exc < 3.6:
            bad.append(f"Supply should be about 3.3 V. Check red to Pi pin 1 and AIN{SENSE}.")

        # 2 uA through the signal pair: volts / 2 uA = resistance between them. The
        # chip's current is only rough, so this just tells connected from open.
        # Compared with the current off, so the cell's own signal cancels out.
        adc.configure(1, RATE_100SPS, buffered=True)
        idle = statistics.mean(adc.read_volts(SIG_P, SIG_N) for _ in range(10))
        mids = [adc.read_volts(c) for c in (SIG_P, SIG_N)]
        adc.configure(1, RATE_100SPS, buffered=True, test_current=2)
        for _ in range(60):       # an open input needs about half a second to show
            driven = adc.read_volts(SIG_P, SIG_N)
        ohms = (driven - idle) / 2e-6
        if ohms > 20000:
            info.append(f"Green to white (AIN{SIG_P}-AIN{SIG_N}): open, nothing connected between them")
            bad.append(f"No load cell across AIN{SIG_P} and AIN{SIG_N}. Check green and white.")
        else:
            info.append(f"Green to white (AIN{SIG_P}-AIN{SIG_N}): connected")
            info.append(f"Green {mids[0]:.3f} V, white {mids[1]:.3f} V to ground")
            if any(abs(v - exc / 2) > 0.15 * exc for v in mids):
                bad.append("Green and white should both sit near half the supply. "
                           "Check black to GND, and that the wire pairs aren't mixed up.")
            elif abs(idle) > 0.010 * exc:
                bad.append("Signal is too large for a load cell. The wire pairs may be mixed up.")
        if not bad:
            self.sense()
        return info, bad

    def sense(self):
        self.adc.configure(1, RATE_100SPS)
        self.excitation = statistics.mean(self.adc.read_volts(SENSE) for _ in range(5))
        if not 3.0 < self.excitation < 3.6:
            raise RuntimeError(f"Supply to the cell reads {self.excitation:.3f} V, expected about 3.3 V.")
        self.adc.configure(GAIN, RATE_10SPS, buffered=True)
        self.sensed_at = time.monotonic()

    def read(self):
        """Signal in mV per volt of supply, the unit load cells are rated in."""
        if time.monotonic() - self.sensed_at > SENSE_EVERY:
            self.sense()
        return self.adc.read_volts(SIG_P, SIG_N) * 1000 / self.excitation

    def average(self, n=AVERAGE):
        return statistics.mean(self.read() for _ in range(n))


def load_cal():
    if CAL_FILE.exists():
        return json.loads(CAL_FILE.read_text())
    return {"zero": 0.0, "mv_per_v_per_gram": None}


def positive(text):
    value = float(text)
    if not value > 0:
        raise argparse.ArgumentTypeError("must be more than 0")
    return value


def main():
    p = argparse.ArgumentParser(description="Load cell on the ADS1256")
    p.add_argument("--check", action="store_true", help="test the wiring, then exit")
    p.add_argument("--tare", action="store_true", help="zero with nothing on the cell")
    p.add_argument("--cal", type=positive, metavar="GRAMS", help="calibrate with this known weight on")
    p.add_argument("--seconds", type=positive, help="stop after this long")
    args = p.parse_args()
    if args.tare and args.cal:
        p.error("run --tare first with the cell empty, then --cal with the weight on")

    adc = ADS1256()
    try:
        adc.start()
        cell = LoadCell(adc)
        info, bad = cell.check()
        if args.check or bad:
            print("\n".join(info))
        if bad:
            raise RuntimeError(" ".join(bad))
        if args.check:
            print("Wiring looks right.")
            return 0

        cal = load_cal()
        if args.tare:
            cal["zero"] = cell.average()
            CAL_FILE.write_text(json.dumps(cal, indent=2) + "\n")
            print(f"Zero saved: {cal['zero']:.6f} mV/V")
        if args.cal:
            if not CAL_FILE.exists():
                raise RuntimeError("Run --tare with the cell empty first.")
            change = cell.average() - cal["zero"]
            if abs(change) < 0.001:
                raise RuntimeError("Reading barely changed from zero. Is the weight on?")
            cal["mv_per_v_per_gram"] = change / args.cal
            CAL_FILE.write_text(json.dumps(cal, indent=2) + "\n")
            print(f"Calibration saved: {cal['mv_per_v_per_gram']:.9f} mV/V per gram")

        scale = cal["mv_per_v_per_gram"]
        if not scale:
            print("Not calibrated yet: showing mV/V, not grams.")
        end = time.monotonic() + args.seconds if args.seconds else None
        while end is None or time.monotonic() < end:
            net = cell.read() - cal["zero"]
            grams = f"{net / scale:10.2f} g   " if scale else ""
            print(f"{grams}{net:+.6f} mV/V", flush=True)
    except KeyboardInterrupt:
        pass
    except (TimeoutError, RuntimeError) as e:
        print(f"FAILED: {e}", file=sys.stderr)
        return 1
    finally:
        adc.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
