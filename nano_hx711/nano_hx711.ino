// Nano + HX711 load cell, sending readings to the Pi over USB serial.
//
// Wiring:  HX711 VCC -> Nano 5V    (if your HX711 also has VDD, wire it to 5V too)
//          HX711 GND -> Nano GND
//          HX711 DT  -> Nano D2
//          HX711 SCK -> Nano D3
//
// Serial: 38400 baud, one line per reading:
//   W,<grams>,<raw>     weight and the raw 24-bit count
//   I,<text>            info      E,<text>   error
//
// Commands (send a line ending in newline):
//   t            tare: zero the scale with nothing (or the empty fixture) on it
//   c <grams>    calibrate: put a known weight on, then send e.g. "c 500"
//   s            show the stored offset and scale
// Tare and calibration are saved in EEPROM and survive power-off.
// Until calibrated, "grams" is just raw counts minus the tare offset.

#include <EEPROM.h>

const uint8_t PIN_DT = 2;
const uint8_t PIN_SCK = 3;
const uint8_t CAL_SAMPLES = 10;      // readings averaged for tare and calibrate
const unsigned long READ_TIMEOUT_MS = 1000;
const uint32_t CAL_MAGIC = 0x48583731;  // marks EEPROM as holding our settings

struct Cal {
  uint32_t magic;
  long offset;
  float scale;    // raw counts per gram
};
Cal cal;

char line[24];
uint8_t lineLen = 0;

// Returns false if the HX711 never signalled data ready.
bool hxRead(long &out) {
  unsigned long start = millis();
  while (digitalRead(PIN_DT) == HIGH) {
    if (millis() - start > READ_TIMEOUT_MS) return false;
  }
  // SCK must not stay high for more than 60 us or the HX711 powers down,
  // so interrupts are off while clocking the bits out.
  unsigned long v = 0;
  noInterrupts();
  for (uint8_t i = 0; i < 24; i++) {
    digitalWrite(PIN_SCK, HIGH);
    delayMicroseconds(1);
    v = (v << 1) | digitalRead(PIN_DT);
    digitalWrite(PIN_SCK, LOW);
    delayMicroseconds(1);
  }
  // 25th pulse selects channel A, gain 128 for the next reading.
  digitalWrite(PIN_SCK, HIGH);
  delayMicroseconds(1);
  digitalWrite(PIN_SCK, LOW);
  interrupts();

  if (v & 0x800000UL) v |= 0xFF000000UL;  // sign-extend 24 -> 32 bits
  out = (long)v;
  return true;
}

bool hxAverage(uint8_t n, long &out) {
  long sum = 0;   // 24-bit readings: up to ~250 fit in a long
  for (uint8_t i = 0; i < n; i++) {
    long r;
    if (!hxRead(r)) return false;
    sum += r;
  }
  out = (long)(sum / n);
  return true;
}

void showCal() {
  Serial.print(F("I,offset="));
  Serial.print(cal.offset);
  Serial.print(F(",scale="));
  Serial.println(cal.scale, 4);
}

void handleCommand(char *cmd) {
  long avg;
  if (cmd[0] == 't') {
    if (!hxAverage(CAL_SAMPLES, avg)) { Serial.println(F("E,no data from HX711")); return; }
    cal.offset = avg;
    EEPROM.put(0, cal);
    Serial.println(F("I,tared"));
    showCal();
  } else if (cmd[0] == 'c') {
    float grams = atof(cmd + 1);
    if (grams <= 0) { Serial.println(F("E,usage: c <grams>, e.g. c 500")); return; }
    if (!hxAverage(CAL_SAMPLES, avg)) { Serial.println(F("E,no data from HX711")); return; }
    long diff = avg - cal.offset;
    if (diff == 0) { Serial.println(F("E,no change from tare; is the weight on?")); return; }
    cal.scale = diff / grams;
    EEPROM.put(0, cal);
    Serial.println(F("I,calibrated"));
    showCal();
  } else if (cmd[0] == 's') {
    showCal();
  } else if (cmd[0] != '\0') {
    Serial.println(F("E,unknown command; use t, c <grams> or s"));
  }
}

void pollSerial() {
  while (Serial.available()) {
    char ch = Serial.read();
    if (ch == '\n' || ch == '\r') {
      line[lineLen] = '\0';
      handleCommand(line);
      lineLen = 0;
    } else if (lineLen < sizeof(line) - 1) {
      line[lineLen++] = ch;
    }
  }
}

void setup() {
  Serial.begin(38400);   // 115200 is 2% off on a 16 MHz Nano and dropped characters
  pinMode(PIN_DT, INPUT);
  pinMode(PIN_SCK, OUTPUT);
  digitalWrite(PIN_SCK, LOW);

  EEPROM.get(0, cal);
  if (cal.magic != CAL_MAGIC || cal.scale == 0 || isnan(cal.scale)) {
    cal.magic = CAL_MAGIC;
    cal.offset = 0;
    cal.scale = 1.0;
    Serial.println(F("I,no saved calibration; send t then c <grams>"));
  }
  Serial.println(F("I,ready"));
  showCal();
}

void loop() {
  pollSerial();
  long raw;
  if (!hxRead(raw)) {
    Serial.println(F("E,no data from HX711; check DT/SCK/VCC wiring"));
    return;
  }
  Serial.print(F("W,"));
  Serial.print((raw - cal.offset) / cal.scale, 2);
  Serial.print(',');
  Serial.println(raw);
}
