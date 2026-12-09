// config_example.h - copy this file to config.h (same folder) and fill in your settings.
// config.h holds your Wi-Fi password and tokens: don't share it or commit it to git.
#pragma once
#include "Ferment.h"

// ---- Wi-Fi
static const char* WIFI_SSID = "your-network";
static const char* WIFI_PASS = "your-password";

// ---- Google Sheets logging (see Code.gs). Leave SHEETS_URL "" to log to flash only.
static const char* SHEETS_URL = "";            // web-app URL, ends in /exec
static const char* SHEETS_TOKEN = "change-me"; // same as TOKEN in Code.gs

// ---- ntfy notifications (https://ntfy.sh). Leave NTFY_TOPIC "" to turn them off.
// Topics on ntfy.sh are public: anyone who knows the name can read it, so make it long and random.
static const char* NTFY_SERVER = "https://ntfy.sh";
static const char* NTFY_TOPIC = "";

// ---- status LED (uses the board's built-in RGB LED, if it has one)
static const bool USE_LED = true;
static const bool LED_SWAP_RG = false;         // true if red and green come out swapped

// ---- logging
static const int INTERVAL_S = 60;     // seconds between logged rows (the detector settings assume 60)
static const int SAMPLES = 16;        // ADC reads averaged per row
static const int WARMUP_S = 300;      // heater warm-up at every power-on (brand-new sensors: burn in 24-48 h first)
static const int BATCH = 5;           // rows per upload to the Sheet

// ---- bulk-fermentation tracking (see Ferment.h). Put the sensors on as soon as the dough is in.
static const int READY_N = 5;              // room-air readings needed before "Ready for the dough" ...
static const double READY_PCT = 3.0;       // ... with the newest within this % of the lowest of them
static const double AIR_RISE = 1.3;        // waiting readings this x their lowest since start-up = not room air
static const int NOT_READY_MIN = 20;       // not ready after this many readings: send a warning
static const int AIR_KEEP = 10;            // room-air readings remembered for the jump (max 16)
static const double DOUGH_JUMP = 1.5;      // ethanol at this x the lowest room-air reading = over the dough
static const int AIR_MIN = 5;              // readings back near room air = ready for the next bake
static const int MAX_GAP_MIN = 120;        // no readings for this many minutes (board was off) = start fresh
static const int SETTLE_MIN = 30;          // minutes for the headspace to fill before the baseline
static const int BASELINE_N = 15;          // readings in the baseline (median, max 32)
static const int SMOOTH_N = 30;            // readings in the rolling mean of gas growth (max 64)
static const int SUSTAIN_N = 5;            // readings in a row at a level before it alerts

// Bake type, decided CLASSIFY_MIN minutes after the dough: if VOC/ethanol has risen COLD_RATIO_PCT
// or more from its baseline, VOC is outgrowing ethanol (bacteria-led, like a cold bake) and rise
// is estimated from ethanol alone with RISE_CAL_COLD; otherwise (yeast-led, warm) from both
// sensors with RISE_CAL.
static const int CLASSIFY_MIN = 150;
static const double COLD_RATIO_PCT = 1.0;

// Dough rise <-> gas growth, from past bakes: {rise % you saw, growth % at that point}.
// After each bake, run replay_log.py on its log and add a pair to the table it names (max 8 each).
static const ferment::CalPoint RISE_CAL[] = {
  {0, 0.0},      // yeast-led: baseline
  {50, 14.0},    // run 2: a bit under
  {100, 20.4},   // run 1: a bit over
};
static const ferment::CalPoint RISE_CAL_COLD[] = {
  {10, 14.9},    // bacteria-led: run 6, cold room + cold starter, 3.7 h in
  {100, 35.9},   // run 6, ~doubled at ~8 h
};
static const int ALERT_RISES[] = {25, 50, 75, 100};   // notify at each estimated rise (max 8)
static const int SHAPE_RISE = 75;                      // this one is "Time to shape"; above it = overproof
