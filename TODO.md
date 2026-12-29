# TODO

State as of 2026-12-15 (Pacific): the ADS1256 and the HX711/Nano both read correctly. See `README.md`.

## Open

- [ ] **Calibrate the load cell to grams.** Only the zero is stored on the Nano (offset 24844). The
      scale is still 1.0, so `read_scale.py` prints counts even though it labels them "g". Needs a
      known weight; steps are in README section 4.
- [ ] **Check the load cell's direction.** No load has been applied yet. If the reading goes down under
      load, swap green and white at A+/A-.
- [ ] **Remove the ADS1256 test jumpers** (AIN0 to GND, AIN1 to Pi pin 1) before using those inputs.
      They were still on at the last reading.
- [ ] **Decide what the 8 ADC inputs and the load cell will measure.** Not settled yet. There are only
      test and reader scripts so far, no application code.
- [ ] **PCB for the Nano + HX711.** `nano_hx711/schematic.svg` is a module-level wiring schematic.
      There are no KiCad files or board layout.
- [ ] **Pi storage is tight:** 764 MB free of 6.8 GB after installing the Arduino tools. The full system
      upgrade was skipped for that reason. Use a larger card before adding much.

## Done

- [x] ADS1256 wired to the Pi and tested (chip ID 3, 0 V and 3.3 V inputs read correctly)
- [x] Nano's original firmware backed up, new firmware uploaded
- [x] HX711 pins corrected to DT=D2, SCK=D3
- [x] Serial speed lowered to 38400 to stop damaged lines
- [x] Scale zeroed; zero confirmed to survive a Nano reset
