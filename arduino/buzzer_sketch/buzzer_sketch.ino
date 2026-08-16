// Brain Ring buzzer - lockout logic
// Team 1 -> D2, Team 2 -> D3, both INPUT_PULLUP, no external resistor

const uint8_t PIN_TEAM1 = 2;
const uint8_t PIN_TEAM2 = 3;

// Set true if button's contact block is NO (Normally Open) -> pressed = LOW
// Set false if contact block is NC (Normally Closed) -> pressed = HIGH
// CHANGE THESE if your buttons behave opposite of what you expect during test
const bool TEAM1_ACTIVE_LOW = true;
const bool TEAM2_ACTIVE_LOW = false;  // button 2 uses an NC block

const unsigned long DEBOUNCE_MS = 30;

bool roundActive = false;
bool winnerDeclared = false;

// A team that buzzed before START loses its answer right for this question.
// Cleared only by RESET (i.e. by moving on to the next question).
bool locked1 = false, locked2 = false;

// Set when START arrives, so WIN reports reaction time rather than board uptime.
// Measured here, not on the PC: USB adds milliseconds of jitter either way.
unsigned long roundStartMicros = 0;

bool lastRaw1 = false, lastRaw2 = false;
bool stable1 = false, stable2 = false;
unsigned long lastChange1 = 0, lastChange2 = 0;

bool isPressed(uint8_t pin, bool activeLow) {
  int v = digitalRead(pin);
  return activeLow ? (v == LOW) : (v == HIGH);
}

void setup() {
  Serial.begin(9600);
  pinMode(PIN_TEAM1, INPUT_PULLUP);
  pinMode(PIN_TEAM2, INPUT_PULLUP);
  Serial.println("READY");
}

void updateDebounced(uint8_t pin, bool activeLow, bool &lastRaw, bool &stable, unsigned long &lastChange) {
  bool raw = isPressed(pin, activeLow);
  if (raw != lastRaw) {
    lastChange = millis();
    lastRaw = raw;
  }
  if (millis() - lastChange > DEBOUNCE_MS) {
    stable = raw;
  }
}

void loop() {
  // handle incoming commands
  if (Serial.available()) {
    String cmd = Serial.readStringUntil('\n');
    cmd.trim();
    if (cmd == "START") {
      // keep locked1/locked2: a false start still counts once the round opens
      roundActive = true;
      winnerDeclared = false;
      roundStartMicros = micros();
    } else if (cmd == "RESET") {
      roundActive = false;
      winnerDeclared = false;
      locked1 = false;
      locked2 = false;
    } else if (cmd == "LOCK1") {
      locked1 = true;   // answered and got it wrong: out for this question
    } else if (cmd == "LOCK2") {
      locked2 = true;
    }
  }

  updateDebounced(PIN_TEAM1, TEAM1_ACTIVE_LOW, lastRaw1, stable1, lastChange1);
  updateDebounced(PIN_TEAM2, TEAM2_ACTIVE_LOW, lastRaw2, stable2, lastChange2);

  if (!roundActive) {
    // before START: any press is a false start, reported once per team
    if (stable1 && !locked1) {
      locked1 = true;
      Serial.print("FALSE,1,");
      Serial.println(micros());
    }
    if (stable2 && !locked2) {
      locked2 = true;
      Serial.print("FALSE,2,");
      Serial.println(micros());
    }
  } else if (!winnerDeclared) {
    if (stable1 && !locked1) {
      winnerDeclared = true;
      Serial.print("WIN,1,");
      Serial.println(micros() - roundStartMicros);
    } else if (stable2 && !locked2) {
      winnerDeclared = true;
      Serial.print("WIN,2,");
      Serial.println(micros() - roundStartMicros);
    }
  }
}
