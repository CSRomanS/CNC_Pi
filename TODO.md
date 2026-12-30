# TODO

State as of 2026-12-30 (Pacific): the load cell is on the arm, calibrated for pushing up to 4 kg, and shown on the
touchscreen app. The USB camera works. The HX711 and Nano are no longer used. See `README.md`.

## Open

- [ ] **Check the calibration above 4 kg** if the arm will push harder than that. The digital scale used goes to 10 lb.
      A bathroom scale at 10 to 20 kg would do.
- [ ] **Decide what the free ADC inputs (AIN0 to AIN4) and the camera are for.** Nothing uses them yet.
- [ ] **Pi storage is tight:** 974 MB free of 6.8 GB. The full system upgrade was skipped for that
      reason. Use a larger card before adding much.

## Done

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
