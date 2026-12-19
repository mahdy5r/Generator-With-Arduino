// Arduino Uno function generator (sine / square / triangle / sawtooth)
// Output: pin 9 (8-bit PWM at 62.5 kHz, DDS with a 256-point table).
// Control: from the web page over USB serial (250000 baud). No wiring needed to use the page.
//
// Host -> Arduino : "S<wave> <freq x10 Hz> <amp mV Vpp> <offset mV> <duty %> <enable>\n"
//                   wave: 0 sine, 1 square, 2 triangle, 3 sawtooth
// Arduino -> Host : "READY" at boot, "H" heartbeat every 500 ms,
//                   "D,<actual Hz>,<128 table values 0..255>" after every setting change

#include <Arduino.h>

const float FS = 62500.0f;                 // PWM carrier = sample rate (16 MHz / 256)
uint8_t tabA[256], tabB[256];
uint8_t * volatile tbl = tabA;
volatile uint32_t phase = 0, step = 0;

ISR(TIMER1_OVF_vect) {
  phase += step;
  OCR1A = tbl[phase >> 24];
}

void build(uint8_t w, float amp, float off, uint8_t duty, bool en) {
  uint8_t *t = (tbl == tabA) ? tabB : tabA;
  for (int i = 0; i < 256; i++) {
    float s;
    switch (w) {
      case 0:  s = sin(TWO_PI * i / 256.0f); break;
      case 1:  s = (i * 100 < duty * 256) ? 1.0f : -1.0f; break;
      case 2:  s = (i < 128) ? (i / 64.0f - 1.0f) : (3.0f - i / 64.0f); break;
      default: s = -1.0f + 2.0f * i / 255.0f; break;
    }
    float v = en ? off + 0.5f * amp * s : 0.0f;
    if (v < 0) v = 0;
    if (v > 5) v = 5;
    t[i] = (uint8_t)(v * 51.0f + 0.5f);    // 255 / 5 V
  }
  noInterrupts();
  tbl = t;
  interrupts();
}

void report(uint32_t st) {
  Serial.print(F("D,"));
  Serial.print(st * FS / 4294967296.0f, 2);
  for (int i = 0; i < 256; i += 2) {
    Serial.print(',');
    Serial.print(tbl[i]);
  }
  Serial.println();
}

void apply(long w, long f10, long amp, long off, long duty, long en) {
  w = constrain(w, 0, 3);
  f10 = constrain(f10, 10, 50000);         // 1 Hz .. 5 kHz
  amp = constrain(amp, 0, 5000);
  off = constrain(off, 0, 5000);
  duty = constrain(duty, 1, 99);
  build(w, amp / 1000.0f, off / 1000.0f, duty, en != 0);
  uint32_t st = (uint32_t)(f10 * 6871.9477f + 0.5f);   // f * 2^32 / FS, f = f10/10
  noInterrupts();
  step = st;
  interrupts();
  report(st);
}

char line[48];
uint8_t n = 0;

void handleLine() {
  if (line[0] != 'S') return;
  long v[6];
  int k = 0;
  char *p = line + 1;
  while (k < 6) {
    char *end;
    v[k] = strtol(p, &end, 10);
    if (end == p) break;
    p = end;
    k++;
  }
  if (k == 6) apply(v[0], v[1], v[2], v[3], v[4], v[5]);
}

void setup() {
  Serial.begin(250000);
  pinMode(9, OUTPUT);
  apply(0, 1000, 2000, 2500, 50, 1);       // defaults: sine, 100 Hz, 2 Vpp, 2.5 V offset

  // Timer1: fast PWM 8-bit on OC1A (pin 9), no prescaler, overflow interrupt
  TCCR1A = _BV(COM1A1) | _BV(WGM10);
  TCCR1B = _BV(WGM12) | _BV(CS10);
  TIMSK1 = _BV(TOIE1);

  Serial.println(F("READY"));
}

void loop() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n') {
      line[n] = 0;
      handleLine();
      n = 0;
    } else if (c != '\r' && n < sizeof(line) - 1) {
      line[n++] = c;
    }
  }
  static uint32_t lastH = 0;
  if (millis() - lastH >= 500) {
    lastH = millis();
    Serial.println('H');
  }
}
