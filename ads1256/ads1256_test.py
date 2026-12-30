#!/usr/bin/env python3
"""ADS1256 bench test for a Raspberry Pi.

Wiring (Pi physical pin numbers; the screen powers the Pi on pins 2, 4 and 6):
  5V   -> pin 4, shared with the screen's wire (Y-splice or piggyback jumper)
  GND  -> pin 25   (pins 11-25 then fit one 1x8 Dupont housing, pin 17 left empty)
  SCLK -> pin 23 (GPIO11)    DIN  -> pin 19 (GPIO10, MOSI)
  DOUT -> pin 21 (GPIO9, MISO)
  CS   -> pin 15 (GPIO22)    DRDY -> pin 11 (GPIO17)
  PDWN -> pin 13 (GPIO27)
Diagram: pi_wiring.svg

Unconnected inputs drift and can show any voltage from 0 to about 4 V.
The load cell uses AIN5, AIN6 and AIN7: see load_cell.py.

Run:
  python3 ads1256_test.py          read all 8 inputs twice a second (Ctrl+C stops)
  python3 ads1256_test.py --once   one pass, then exit
"""
import argparse
import sys
import time

import spidev
from gpiozero import DigitalOutputDevice, InputDevice

PIN_CS = 22
PIN_DRDY = 17
PIN_PDWN = 27

VREF = 2.5            # volts, the reference chip on the blue board
GAIN = 1              # amplifier gain; 1 gives a 0-5 V range on each input
SPI_HZ = 1_000_000    # chip limit is about 1.9 MHz with its 7.68 MHz crystal

CMD_WAKEUP = 0x00
CMD_RDATA = 0x01
CMD_SDATAC = 0x0F
CMD_RREG = 0x10
CMD_WREG = 0x50
CMD_SELFCAL = 0xF0
CMD_SYNC = 0xFC
CMD_RESET = 0xFE

REG_STATUS = 0x00
REG_MUX = 0x01
REG_ADCON = 0x02
REG_DRATE = 0x03

DRATE_100SPS = 0x82
AINCOM = 0x08
GAIN_BITS = {1: 0, 2: 1, 4: 2, 8: 3, 16: 4, 32: 5, 64: 6}

T6 = 10e-6  # pause after a read command before data comes out (datasheet: 6.5 us)


class ADS1256:
    def __init__(self):
        # CS is driven from a plain GPIO: the chip needs CS held low across the
        # command, a pause, then the data, which the Pi's hardware CS won't do.
        self.cs = DigitalOutputDevice(PIN_CS, initial_value=True)
        self.pdwn = DigitalOutputDevice(PIN_PDWN, initial_value=True)
        self.drdy = InputDevice(PIN_DRDY, pull_up=None, active_state=False)  # active = low = data ready
        self.spi = spidev.SpiDev()
        self.spi.open(0, 0)
        self.spi.max_speed_hz = SPI_HZ
        self.spi.mode = 0b01

    def close(self):
        self.spi.close()
        for dev in (self.cs, self.pdwn, self.drdy):
            dev.close()

    def wait_drdy(self, timeout=0.5):
        end = time.monotonic() + timeout
        while not self.drdy.is_active:
            if time.monotonic() > end:
                raise TimeoutError(
                    "DRDY never went low. Check the DRDY wire (pin 11), "
                    "PDWN (pin 13) and the board's 5V/GND.")

    def _cmd(self, *data):
        self.cs.off()
        self.spi.xfer2(list(data))
        self.cs.on()

    def read_reg(self, reg):
        self.cs.off()
        self.spi.xfer2([CMD_RREG | reg, 0x00])
        time.sleep(T6)
        value = self.spi.readbytes(1)[0]
        self.cs.on()
        return value

    def write_reg(self, reg, value):
        self._cmd(CMD_WREG | reg, 0x00, value)

    def start(self, gain=GAIN, drate=DRATE_100SPS):
        self._cmd(CMD_RESET)
        time.sleep(0.01)
        self.wait_drdy(timeout=1)
        self._cmd(CMD_SDATAC)

        chip_id = self.read_reg(REG_STATUS) >> 4
        if chip_id != 3:
            raise RuntimeError(
                f"Chip ID read as {chip_id}, expected 3 (ADS1256). Check the "
                "SCLK/DIN/DOUT/CS wires and that SPI is turned on.")

        self.configure(gain, drate)
        return chip_id

    def configure(self, gain, drate, buffered=False, test_current=0):
        """Set gain, speed and input buffer, then self-calibrate.

        buffered: needed for sources with real resistance, such as a load cell.
                  Limits inputs to about 0-3 V.
        test_current: 0 = off, 1 = 0.5 uA, 2 = 2 uA, 3 = 10 uA pushed through the
                  selected input pair, to check that a sensor is connected.
        """
        self.write_reg(REG_STATUS, 0x02 if buffered else 0x00)
        self.write_reg(REG_ADCON, GAIN_BITS[gain])
        self.write_reg(REG_DRATE, drate)
        self._cmd(CMD_SELFCAL)
        self._wait_new(timeout=2)
        if test_current:
            self.write_reg(REG_ADCON, (test_current << 3) | GAIN_BITS[gain])
        self.gain = gain

    def _wait_new(self, timeout=0.5):
        # DRDY goes high when new work starts; wait for that, then for low.
        end = time.monotonic() + 0.002
        while self.drdy.is_active and time.monotonic() < end:
            pass
        self.wait_drdy(timeout)

    def read_raw(self, channel, negative=AINCOM):
        """One conversion of AIN<channel> against AINCOM (ground) or another AIN."""
        self.write_reg(REG_MUX, (channel << 4) | negative)
        self._cmd(CMD_SYNC)
        time.sleep(5e-6)
        self._cmd(CMD_WAKEUP)
        self._wait_new()

        self.cs.off()
        self.spi.xfer2([CMD_RDATA])
        time.sleep(T6)
        b = self.spi.readbytes(3)
        self.cs.on()

        raw = (b[0] << 16) | (b[1] << 8) | b[2]
        if raw & 0x800000:
            raw -= 1 << 24
        return raw

    def read_volts(self, channel, negative=AINCOM):
        return self.read_raw(channel, negative) * (2 * VREF / self.gain) / 0x7FFFFF


def main():
    parser = argparse.ArgumentParser(description="ADS1256 bench test")
    parser.add_argument("--once", action="store_true", help="one pass, then exit")
    args = parser.parse_args()

    adc = ADS1256()
    try:
        chip_id = adc.start()
        print(f"ADS1256 found (chip ID {chip_id}). Self-calibration done.")
        print("   " + "  ".join(f"  AIN{c}  " for c in range(8)))
        while True:
            volts = [adc.read_volts(c) for c in range(8)]
            print("   " + "  ".join(f"{v:7.4f}V" for v in volts), flush=True)
            if args.once:
                break
            time.sleep(0.5)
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
