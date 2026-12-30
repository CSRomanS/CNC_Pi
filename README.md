# CNC Pi sensors: load cell, 8-channel ADC and USB camera

Sensors on a Raspberry Pi 4:

1. **ADS1256 board** (24-bit, 8-channel ADC; blue board marked QYF-0722V2), wired straight to the Pi's
   SPI pins. Reads voltages from 0 to 5 V.
2. **Load cell** (DYLY-103-200KG: S-type, rated 200 kg), wired straight to the ADS1256 on AIN5, AIN6 and AIN7.
3. **USB camera** on `/dev/video0`.

The load cell used to go through an HX711 and an Arduino Nano. That setup worked and its files are kept
in `nano_hx711/`, but it is **no longer connected**.

```
CNC_Pi/
  README.md                       this guide
  TODO.md                         open items
  ads1256/
    load_cell.py                  reads the load cell: wiring check, tare, calibrate
    load_cell_wiring.svg          load cell to ADS1256 wiring (open in a browser)
    ads1256_test.py               reads all 8 ADC inputs
    pi_wiring.svg                 Pi header pinout for the ADS1256 harness (open in a browser)
  gcode/
    constant_speed_push.tap       standard push program for the Tormach (section 9)
  ui/                             touchscreen force display for the Pi; set up with ui/install.sh
  nano_hx711/                     earlier setup, not connected now
    nano_hx711.ino                Nano firmware (Arduino sketch)
    read_scale.py                 reads the Nano on the Pi; tare and calibrate
    schematic.svg                 load cell -> HX711 -> Nano -> Pi schematic
    nano_backup_original.hex      the Nano's firmware before this project (restorable)
```

---

## 1. Hardware

### Pi power (already in place)

The screen powers the Pi through the GPIO header: **pins 2 and 4 (5 V) and pin 6 (GND)**. Leave those
wires alone. The ADS1256's 5 V shares pin 4 through a Y-splice on the screen's pin 4 wire.

### ADS1256 to Pi

8-wire ribbon harness. At the Pi end, one 1x8 Dupont housing covers pins 11-25 on the inner row, with
**pin 17 left empty**. Red runs on its own to the pin 4 splice.

| ADS1256 pin | Wire color | Pi pin (physical) | Pi function |
|---|---|---|---|
| 5V   | red    | 4 (spliced with screen 5 V) | 5 V |
| GND  | black  | 25 | GND |
| SCLK | brown  | 23 | GPIO11, SPI clock |
| DIN  | violet | 19 | GPIO10, SPI MOSI |
| DOUT | white  | 21 | GPIO9, SPI MISO |
| DRDY | blue   | 11 | GPIO17, data ready (input) |
| CS   | green  | 15 | GPIO22, chip select (driven by the script) |
| PDWN | gray   | 13 | GPIO27, power-down (script holds it high) |

Pin 1 of the Pi header is at the end away from the USB ports. Odd pins are on the inner row, even pins
on the board edge. See `ads1256/pi_wiring.svg`.

Ribbon order (matters for noise): green, blue, violet, gray, white, **black, brown, red**. The clock
(brown) runs between GND and 5 V, which shields it from the data lines.

Notes:
- CS is on a plain GPIO (22), not the Pi's hardware CE0. The chip needs CS held low across a command,
  a short pause and the data, which the hardware CS doesn't do.
- The board's logic runs at 3.3 V from its own regulator, so it is safe on the Pi's pins. This was
  measured: the 3-pin regulator's output reads 3.3 V.
- **Analog inputs:** each channel is a pair of pins, GND and AINx. Keep every input between 0 and 5 V.
  The script measures each AINx against ground (AINCOM).

### Load cell to ADS1256 (current)

| Load cell wire | Goes to |
|---|---|
| Green (A+) | AIN5 |
| White (A-) | AIN6 |
| Black (E-) | GND pin in an AIN row |
| Red (E+)   | Pi pin 1 (3.3 V) **and** AIN7, joined together |

- **Never connect red to 5 V.** This Pi's 5 V supply measured 5.3 V, which is over the AIN7 limit.
- AIN7 measures the voltage feeding the cell. The script divides by it, so wander in the Pi's 3.3 V
  cancels out.
- AIN0 to AIN4 are free.
- See `ads1256/load_cell_wiring.svg`.

### Earlier setup: load cell -> HX711 -> Nano (not connected now)

| From | To |
|---|---|
| Load cell red   | HX711 E+ |
| Load cell black | HX711 E- |
| Load cell green | HX711 A+ |
| Load cell white | HX711 A- |
| HX711 VCC | Nano 5V |
| HX711 GND | Nano GND |
| HX711 DT  | Nano **D2** |
| HX711 SCK | Nano **D3** |
| Nano USB  | Pi USB port (shows up as `/dev/ttyUSB0`) |

- HX711 B+/B- are unused.
- If the weight reads backwards (goes down under load), swap green and white at A+/A-.
- Measured: 5.3 V between HX711 VCC and GND (fine; the HX711 allows up to 5.5 V).
- The Nano is a clone with a CH340 USB chip and the **old bootloader** (uploads at 57600 baud).

---

## 2. Pi software setup

The Pi runs Raspberry Pi OS based on Debian 13 (trixie). All of this is already done. To rebuild on a
fresh SD card:

```bash
sudo raspi-config nonint do_spi 0            # turn on SPI (adds dtparam=spi=on to /boot/firmware/config.txt)
sudo apt install -y python3-spidev python3-gpiozero python3-lgpio python3-serial
sudo usermod -aG gpio,spi,dialout $USER      # GPIO, SPI and serial access (default user already has these)
sudo reboot
ls /dev/spidev*                              # should list /dev/spidev0.0 and /dev/spidev0.1
```

To compile and upload the Nano firmware from the Pi, use **arduino-cli** (already installed in
`~/.local/bin`):

```bash
curl -fsSL https://raw.githubusercontent.com/arduino/arduino-cli/master/install.sh | BINDIR=$HOME/.local/bin sh
~/.local/bin/arduino-cli core update-index
~/.local/bin/arduino-cli core install arduino:avr
```

---

## 3. ADS1256: reading the 8 inputs

```bash
cd ~/Desktop/CNC_Pi/ads1256
python3 ads1256_test.py --once     # one line of 8 voltages
python3 ads1256_test.py            # two lines a second until Ctrl+C
```

Expected start-up line: `ADS1256 found (chip ID 3). Self-calibration done.`

Settings at the top of `ads1256_test.py`:
- `VREF = 2.5`: the board's reference voltage. If readings are off by a constant ratio compared with a
  meter, adjust this.
- `GAIN = 1`: amplifier gain; 1 gives a 0-5 V range. Higher gains (2-64) give finer resolution on small
  signals.
- `DRATE_100SPS`: conversion rate per reading. Each channel takes one conversion, so 8 channels take
  about 0.1 s.

Unconnected inputs float and show random voltages. That's normal.

The `ADS1256` class in the script can be imported and reused: `start()`, then `read_volts(channel)`.

---

## 4. Load cell on the ADS1256

```bash
cd ~/Desktop/CNC_Pi/ads1256
python3 load_cell.py --check       # test the wiring, then exit
python3 load_cell.py               # print readings until Ctrl+C
python3 load_cell.py --tare        # zero with nothing on the cell, then print
python3 load_cell.py --cal 500     # calibrate with a 500 g weight on, then print
```

About 10 readings a second. The wiring check runs every time, and the script refuses to read if the
cell isn't connected properly, because empty ADC inputs drift and can look like a real signal.

Readings show **mV/V** (signal per volt of supply) until the cell is calibrated, then grams as well.
To calibrate: `--tare` with the cell empty, then `--cal <grams>` with a known weight on. Both are saved
in `load_cell_cal.json` beside the script. That file belongs to one physical cell, so git ignores it.

**The calibration saved now is for pushing, up to 4 kg.** It was done on the arm with the touchscreen app (`ui/`),
pressing onto a digital scale. Results are in section 8. To calibrate again, use the app's Calibration tab: it keeps
the zero and the scale (signal per gram) separate and shows how far off each point is.

- **Zero again** whenever the cell is remounted, or the tip, bolts or cable change. The tip must touch nothing.
- **Close the app before running `load_cell.py`** (Menu, then Close to desktop). Only one program can use the ADC.
- Pushes read as positive and pulls as negative, because the scale was measured by pushing.

**Saving a run:** tap **Record** on the app's Readings tab, run the push, then tap **Stop**. Each run is saved as its own
file, named by date and time, in the `Force runs` folder on the Pi's desktop. Any spreadsheet opens it. It has one row
per reading, about 10 a second: clock time, seconds since Record, force in kg, and the raw signal. A note is added if
the sensor faults or the zero changes partway. With 10 readings a second, a fast break can peak slightly higher than the
file shows: up to about 0.5 kg on the first run.

---

## 5. USB camera

Shows up as "USB Live camera" on `/dev/video0`. To save one picture:

```bash
ffmpeg -f v4l2 -input_format mjpeg -video_size 1280x720 -i /dev/video0 -vf "select=gte(n\,40)" -frames:v 1 -y picture.jpg
```

It skips the first 40 frames so the brightness can settle. `v4l2-ctl -d /dev/video0 --list-formats-ext`
lists the other sizes.

---

## 6. Earlier setup: Nano + HX711 (not connected now)

### Serial protocol (38400 baud, one line each)

| Line | Meaning |
|---|---|
| `W,<grams>,<raw>` | a reading: weight, and the raw 24-bit count |
| `I,<text>` | info, e.g. `I,offset=24844,scale=1.0000` |
| `E,<text>` | error, e.g. `E,no data from HX711; check DT/SCK/VCC wiring` |

Commands (send a line ending in newline):

| Command | Does |
|---|---|
| `t` | tare: zero the scale with nothing (or only the empty fixture) on it |
| `c <grams>` | calibrate: put a known weight on, then send e.g. `c 500` |
| `s` | show the stored offset and scale |

Tare and calibration are stored in the Nano's EEPROM and survive power-off and reset. About 10
readings a second come out (the HX711's own rate).

38400 baud is deliberate: at 115200 the Nano's clock is about 2% off and the CH340 dropped characters
(1-5% of lines damaged). At 38400: 0 damaged lines in 335.

### Reading on the Pi

```bash
cd ~/Desktop/CNC_Pi/nano_hx711
python3 read_scale.py              # print readings until Ctrl+C
python3 read_scale.py --tare       # zero first, then print
python3 read_scale.py --cal 500    # calibrate with a 500 g weight on, then print
```

Opening the serial port resets the Nano. The script waits 2 s for it to boot.

### Calibration status

- **Tared:** offset `24844` is stored on the Nano (cell unloaded), so readings sit near 0.
- **Not yet calibrated to grams:** the scale is still `1.0`, so the "grams" value is counts above zero.
  To finish:
  1. Empty the cell: `python3 read_scale.py --tare`, then Ctrl+C.
  2. Put a known weight on, for example 500 g: `python3 read_scale.py --cal 500`.
  3. Check with a second known weight that the reading matches.
- To report force in newtons instead: newtons = grams x 0.00981.

### Compiling and uploading the firmware

Close anything that has `/dev/ttyUSB0` open (such as `read_scale.py`) first.

```bash
cd ~/Desktop/CNC_Pi
FQBN=arduino:avr:nano:cpu=atmega328old       # old bootloader: required for this Nano
~/.local/bin/arduino-cli compile --fqbn $FQBN nano_hx711
~/.local/bin/arduino-cli upload  --fqbn $FQBN -p /dev/ttyUSB0 --verify nano_hx711
```

The USB link to this Nano occasionally misses the first sync (`not in sync: resp=0x00`). Just run the
upload again. Uploading new firmware does **not** erase the stored tare/calibration (EEPROM is kept).

### Restoring the original firmware

`nano_backup_original.hex` is the Nano's full flash memory as it was before this project, read twice
and checked identical. It is a compiled program, not source code. It printed `Reading: <x> N` at
9600 baud. To put it back:

```bash
AD=$(ls -d ~/.arduino15/packages/arduino/tools/avrdude/*/ | head -1)
"$AD/bin/avrdude" -C "$AD/etc/avrdude.conf" -p atmega328p -c arduino -P /dev/ttyUSB0 -b 57600 \
  -U flash:w:$HOME/Desktop/CNC_Pi/nano_hx711/nano_backup_original.hex:i
```

---

## 7. Troubleshooting

| Symptom | Likely cause |
|---|---|
| `Chip ID read as 0` or `15` | ADS1256 SPI wire loose: SCLK, DIN, DOUT or CS. Or SPI is off (`ls /dev/spidev*`). |
| `DRDY never went low` | DRDY wire (pin 11), PDWN wire (pin 13), or no 5 V/GND to the board. |
| ADS1256 values off by a fixed ratio | Adjust `VREF` in `ads1256_test.py`. |
| `load_cell.py` says no load cell | Green or white loose at AIN5 / AIN6. |
| `load_cell.py` says supply should be 3.3 V | Red not reaching AIN7 or Pi pin 1. |
| `E,no data from HX711` | HX711 DT stuck high: check DT on D2, SCK on D3 and HX711 power. |
| Readings come about 1000/s, mostly `0` | DT is on the wrong Nano pin. The sketch expects DT=D2, SCK=D3 (`PIN_DT`, `PIN_SCK` in the sketch). |
| Garbled lines like `,25046.00,25046` | Serial speed. The sketch and `read_scale.py` must both use 38400. |
| Weight goes negative under load | Swap the load cell's green and white wires at A+/A-. |
| Weight drifts slowly after power-up | Normal warm-up for a few minutes. Re-tare after warm-up. |
| `No Nano found` | USB cable unplugged, or the port is `/dev/ttyACM0`: pass `--port`. |
| Upload fails, `not in sync` | Retry. Make sure the FQBN has `cpu=atmega328old`. |

---

## 8. Measured results (December 2026)

**Load cell on the ADS1256:**
- Supply 3.263 V. Green and white both 1.618 V to ground, and connected to each other.
- 150 readings in 15 s: average 0.009744 mV/V, no drift.
- Zero with the cell lying flat: 0.009548 mV/V. Hanging: 0.006079 mV/V. Moving
  the cell shifted the reading by about 308 g, so zero it again whenever its position changes.
- Noise when empty: 0.000022 mV/V, about 2 g.
- Calibrated with 1.880 kg **hanging** (a pull): -0.000009430 mV/V per gram. A separate 10 s run read
  1884.1 g, varying by 8.6 g (standard deviation).
- The same weight with the cell lying flat gave -0.000011575 mV/V per gram, about 23% more signal. The
  cause isn't known, so calibrate in the position the cell will be used in.
- The minus sign means this load drives the signal down. The calibration accounts for it, so grams are
  positive.
- Repeat test, hanging, same calibration and zero: weight off read 34.6 g, weight back on read 1964.7 g.
  Counting on minus off, 1.880 kg has read between about 1850 and 1930 g, so repeatability is about 80 g.
- These were pulls. The push calibration below replaced them.

**Push calibration on the arm, 2026-12-30:** cell hanging on the Tormach with its tip on, pressed onto a digital scale
through foam.
- Scale: 0.0000098826 mV/V per gram, about 5% different from the pull result and 1% below the 2.0 mV/V at 200 kg that
  a seller lists for this cell.

| Digital scale | Cell reads | Off by |
|---|---|---|
| 2.15 kg | 2.137 kg | -13 g |
| 3.10 kg | 3.106 kg | +6 g |
| 3.96 kg | 3.956 kg | -4 g |

- Good to about 0.7% over this range, if the digital scale is right. Above 4 kg it is an estimate, because the digital
  scale only goes to 10 lb (4.5 kg).
- Zero after calibrating: 0.007706 mV/V, 16 g from the zero taken 8 minutes earlier.
- Checked again afterwards against the digital scale and close; those figures weren't recorded.
- Not tested: readings on the way back up, and any effect of the arm moving.

**USB camera:** 90 frames at 1280x720, 30 a second.

**ADS1256**, with test jumpers AIN0 to GND and AIN1 to Pi 3.3 V:
- Chip ID 3, self-calibration OK.
- AIN0: 0.0009 V on every reading.
- AIN1: 3.2764 to 3.2781 V over 8 readings (under 2 mV spread).

**ADS1256 health check**, load cell connected:
- 2000 register writes read back over SPI, 0 wrong.
- Zero error at gain 64: about 0.2 microvolts. Over 8 self-calibrations it moved 0.29 microvolts, about 9 g on
  this load cell, so the ADC does not explain the 80 g repeatability.
- Gains 2 to 64 agree with gain 1 to within about 1.5%, which is the limit of that test.
- Voltages add up across inputs to 0.13 mV in 3.2 V.
- Not checked: absolute voltage against a meter. The load cell doesn't depend on it.

**Earlier HX711 + Nano setup**, unloaded:
- 10.4 readings a second.
- Raw zero around 24,800-25,000 counts (now tared out).
- Noise: about 30 counts standard deviation over 10 s, and 64 over 30 s including warm-up drift of
  about 80 counts.
- 0 damaged serial lines in 335 at 38400 baud.

---

## 9. Standard push program on the Tormach

`gcode/constant_speed_push.tap` is the standard way to push with the arm. It runs on a Tormach PCNC 1100 with
PathPilot. From wherever Z is, it moves straight down a set distance at a constant speed, holds, then moves back
up the same distance. It needs no work zero, never starts the spindle, and doesn't move X or Y.

| Setting | Standard value | Where |
|---|---|---|
| Push distance | 6 mm | `G1 Z-6.000` and `G1 Z6.000`: always change both to the same number |
| Speed | 1 mm per second | `F60.0` on both moves (mm per minute) |
| Hold | 2 seconds | `G4 P2.0` |

**Press depth = push distance minus the gap under the tip.** Change only these settings. After any change, run it
once in open air before pushing on something.

### Each run

1. After power-on, reference the axes. Lock out the spindle.
2. Set feed to 100%. The feed override changes the push speed.
3. Jog Z to the start height and note the reading.
4. On the app, with the tip touching nothing, tap **Zero**, then **Record**. The empty reading can drift by about
   0.06 kg in 15 minutes.
5. Press Cycle Start **once**. Nothing moves; it waits. Don't double-press, or it can skip the pause.
6. Press Cycle Start again. It pushes, holds and comes back up.
7. Tap **Stop** on the app once the tip is clear.
8. Check that Z is back at the reading you noted.

### Stopping partway

1. Press Feed Hold, then Stop. Cycle Start after Feed Hold carries on **down**. Feed Hold may not work during the
   2-second hold, so use Stop or the emergency stop there.
2. Press Reset.
3. Check that the status line shows **G90 and G21**. If it shows G91, other programs would treat positions as steps.
4. Jog up slowly with Page Up to the start height. Running again from lower down pushes deeper.

### Force

The program goes to a distance, not a force, so **nothing stops it if the force gets too high**. The load cell is
rated 200 kg. Start on foam that is clearly thicker than the push. On anything firm, start with 0.1 to 0.2 mm of
contact and increase it in small steps while watching the force.

### First runs, 2026-12-30

Air test at 4 mm, on the Tormach with nothing under the spindle: one full run, and one stopped partway. Both behaved as expected,
and the status line showed G90 and G21 without pressing Reset. Tormach's manual says Stop doesn't change these
settings, so keep Reset as a step.

First push with the load cell, at 6 mm, through something meant to give way: force climbed to 22.4 kg, then dropped to
3.3 kg within 0.2 s. The cell went back to zero afterwards. The peak is an estimate, because the cell is only calibrated
up to 4 kg. Going by the force, the arm moved down for about 7.8 s while touching, longer than the 6 s that 6 mm takes
at 1 mm per second. Feed was at 100% and F60, so the reason isn't known. The file has no arm position to check it with.
