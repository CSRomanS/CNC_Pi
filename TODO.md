# TODO

State as of 2026-12-30 (Pacific): the load cell is on the arm, calibrated for pushing up to 4 kg, and shown on the
touchscreen app, which can save runs. The first real push broke through at about 22 kg. The USB camera works. The
HX711 and Nano are no longer used. See `README.md`.

## Open

- [ ] **Calibrate up to about 25 kg.** Real pushes reach about 22 kg, but the calibration stops at 4 kg, because the
      digital scale used goes to 10 lb. Use a bathroom scale and the app's "Calibrate on the arm". Saved runs hold the
      raw signal, so their forces can be worked out again afterwards. Fine as it is for comparing one run with another.
- [ ] **First run lasted longer than 6 mm should** (README section 9). Check that both moves in the copy on the
      Tormach say 6.000, or time a run: about 14 s from the second Cycle Start is right.
- [ ] **Copy the latest guide, to-do list and `gcode/` to the Pi.** Its app is up to date, but its guide is from before
      the load cell was calibrated and it has no `gcode/` folder.
- [ ] **The Pi has no battery clock.** After a boot its time is wrong until it reaches the network (52 minutes slow on
      2026-12-30), so a run saved offline can get the wrong date and time in its name.
- [ ] **Decide what the free ADC inputs (AIN0 to AIN4) and the camera are for.** Nothing uses them yet.
- [ ] **Pi storage is tight:** 974 MB free of 6.8 GB. The full system upgrade was skipped for that
      reason. Use a larger card before adding much.

## Done

- [x] Runs saved to files from the app, and the first real one checked (README section 4)
- [x] Load cell calibrated for pushing, on the arm, up to 4 kg (README section 8)
- [x] Touchscreen app installed; starts by itself at boot
- [x] Standard push program for the Tormach written, audited and air tested (README section 9)
- [x] Load cell identified: DYLY-103-200KG, S-type, rated 200 kg
- [x] ADS1256 wired to the Pi and tested, including a health check (README section 8)
- [x] Load cell moved from the HX711/Nano to the ADS1256, wiring check passed
- [x] Load cell responds to load; first calibrated by pulling with 1.880 kg, since replaced
- [x] USB camera tested: 30 frames a second at 1280x720
- [x] ADC test jumpers removed
- [x] Nano's original firmware backed up; HX711 setup kept in `nano_hx711/` in case it's needed
