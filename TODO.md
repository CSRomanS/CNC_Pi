# TODO

State as of 2026-12-28 (Pacific): the load cell reads through the ADS1256 and the USB camera works. The
HX711 and Nano are no longer used. See `README.md`.

## Open

- [ ] **Calibrate the load cell properly** once it is in its final mounting. The one saved now is provisional:
      hanging, 1.880 kg repeats to within about 80 g. Lying flat, the same weight gave about 23% more signal,
      cause unknown. Use a heavier known weight and check it with a second one. Results are in README section 8.
      The cell has moved since it was zeroed, so start with `--tare`.
- [ ] **Decide what the free ADC inputs (AIN0 to AIN4) and the camera are for.** There are only test
      and reader scripts so far, no application code.
- [ ] **Pi storage is tight:** 974 MB free of 6.8 GB. The full system upgrade was skipped for that
      reason. Use a larger card before adding much.

## Done

- [x] Standard push program for the Tormach written, audited and air tested (README section 9)
- [x] Load cell identified: DYLY-103-200KG, S-type, rated 200 kg
- [x] ADS1256 wired to the Pi and tested, including a health check (README section 8)
- [x] Load cell moved from the HX711/Nano to the ADS1256, wiring check passed
- [x] Load cell zeroed on the ADS1256, hanging (0.006079 mV/V, saved on the Pi)
- [x] Load cell responds to load; calibrated hanging with 1.880 kg
- [x] USB camera tested: 30 frames a second at 1280x720
- [x] ADC test jumpers removed
- [x] Nano's original firmware backed up; HX711 setup kept in `nano_hx711/` in case it's needed
