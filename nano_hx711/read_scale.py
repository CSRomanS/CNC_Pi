#!/usr/bin/env python3
"""Read weights from the Nano + HX711 over USB serial.

  python3 read_scale.py                 print readings (Ctrl+C stops)
  python3 read_scale.py --tare          tare first, then print
  python3 read_scale.py --cal 500       calibrate with a 500 g weight on, then print
  python3 read_scale.py --port /dev/ttyUSB0

Needs: sudo apt install -y python3-serial
"""
import argparse
import glob
import sys
import time

import serial


def find_port():
    ports = sorted(glob.glob("/dev/ttyUSB*") + glob.glob("/dev/ttyACM*"))
    if not ports:
        sys.exit("No Nano found (/dev/ttyUSB* or /dev/ttyACM*). Is the USB cable in?")
    return ports[0]


def main():
    p = argparse.ArgumentParser(description="Nano + HX711 reader")
    p.add_argument("--port", help="serial port (default: first ttyUSB/ttyACM)")
    p.add_argument("--tare", action="store_true", help="zero the scale first")
    p.add_argument("--cal", type=float, metavar="GRAMS", help="calibrate with this known weight on")
    args = p.parse_args()

    port = args.port or find_port()
    with serial.Serial(port, 38400, timeout=2) as ser:
        time.sleep(2)  # opening the port resets the Nano; let it boot
        ser.reset_input_buffer()
        if args.tare:
            ser.write(b"t\n")
        if args.cal:
            ser.write(f"c {args.cal}\n".encode())

        print(f"Reading from {port}")
        try:
            while True:
                text = ser.readline().decode(errors="replace").strip()
                if not text:
                    continue
                kind, _, rest = text.partition(",")
                if kind == "W":
                    try:
                        grams, raw = rest.split(",")
                        print(f"{float(grams):10.2f} g   (raw {raw})", flush=True)
                    except ValueError:
                        pass  # a cut-off line, e.g. right after connecting
                else:
                    print(text, flush=True)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
