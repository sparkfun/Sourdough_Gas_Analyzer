// SourdoughGasAnalyzer.ino - sourdough gas logger + rise alerts
// GM-502B (VOC) + GM-302B (ethanol) Qwiic gas sensors on an ESP32 Thing Plus (or any ESP32 + Qwiic).
// Arduino version of the MicroPython code; same log format, same detector, same notifications.
//
// Every INTERVAL_S: average SAMPLES reads per sensor -> append to /log.csv on flash -> batch-POST
// to a Google Sheet (Code.gs). Each reading also goes through the ferment::Detector, which sends
// ntfy notifications as the dough rises (see Ferment.h for the maths).
//
// Runs on any ESP32 board with a Qwiic connector (Thing Plus ESP32-C5, ESP32 WROOM Thing Plus C,
// ESP32-C6/S3 Thing Plus...): pick your board in Tools > Board and it uses that board's Qwiic
// (Wire) pins and RGB LED. Needs the "SparkFun Qwiic Gas Sensor GM-X02B" library.
// Setup: copy config_example.h to config.h and fill it in. Partition Scheme: one with at least
// 1.5 MB of app space and a filesystem, e.g. "No OTA (2MB APP/2MB SPIFFS)" or "Huge APP".
// See README.md.
//
// Files on the board's flash (LittleFS):
//   /r0.txt       clean-air baseline (R0). Measured on the first-ever start-up, in clean air.
//   /ferment.bin  detector progress, so a reboot mid-bulk carries on (needs NTP time)
//   /log.csv      every reading (rotated to /log.old at 512 KB)
//
// Serial Monitor commands (115200 baud), type and press Enter:
//   cal    re-measure the clean-air baseline (sensors warm and in clean air)
//   new    forget the current bake and wait for the next dough
//   dump   print /log.csv (copy it into a file for replay_log.py)
//   help   list commands
//
// Onboard RGB status LED:
//   amber          warming up
//   blue           calibrating (waits for readings to settle, then measures clean air)
//   3 green blinks calibration done and saved
//   short green    a reading was taken
//   cyan           uploading / connecting to Wi-Fi
//   magenta        last upload failed (rows are still on flash); clears on the next good upload
//   off            idle, all good

#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <LittleFS.h>
#include <Wire.h>
#include <time.h>
#include <vector>
#include "esp_system.h"
#include "config.h"     // copy config_example.h to config.h
#include "Ferment.h"
#include "Sensors.h"

using namespace ferment;

static const char* R0_FILE = "/r0.txt";
static const char* LOG_FILE = "/log.csv";
static const char* LOG_OLD = "/log.old";
static const char* FERMENT_FILE = "/ferment.bin";
static const size_t LOG_MAX_BYTES = 512 * 1024;
static const size_t MAX_PENDING = 300;
static const int NOTIFY_MAX_TRIES = 30;   // one try per reading, so ~30 min of retries

static const char* HEADER[] = {"time_utc", "uptime_s",
                               "voc_raw", "voc_v", "voc_rs_ohm", "voc_resp",
                               "eth_raw", "eth_v", "eth_rs_ohm", "eth_resp"};
static const int NCOLS = 10;

Detector* detector = nullptr;
bool timeOk = false;          // NTP worked: detector uses real time and saves its progress
bool uploadFailing = false;
std::vector<String> pending;  // rows (JSON arrays) waiting to upload

// One logged reading (declared up here so the Arduino IDE's auto-prototypes can see it)
struct Row {
  String time;
  uint32_t uptime;
  float raw[2], v[2], rs[2], resp[2];
};

struct Note { String title, message, tags; int priority, tries; };
std::vector<Note> notifyQueue;

// ---------------------------------------------------------------- LED
// Uses the board's RGB LED if its board definition has one (RGB_BUILTIN); otherwise no LED.
void status(uint8_t r, uint8_t g, uint8_t b) {
#ifdef RGB_BUILTIN
  if (!USE_LED) return;
  if (LED_SWAP_RG) { uint8_t t = r; r = g; g = t; }
  rgbLedWrite(RGB_BUILTIN, r, g, b);
#endif
}
#define OFF 0, 0, 0
#define AMBER 40, 15, 0
#define BLUE 0, 0, 40
#define GREEN 0, 40, 0
#define CYAN 0, 30, 30
#define MAGENTA 30, 0, 30

void blink(uint8_t r, uint8_t g, uint8_t b, int times = 3, int onMs = 250, int offMs = 250) {
  for (int i = 0; i < times; i++) {
    status(r, g, b); delay(onMs);
    status(OFF); delay(offMs);
  }
}

// ---------------------------------------------------------------- Wi-Fi and time
bool wifiUp(uint32_t timeoutMs = 20000) {
  if (!WIFI_SSID[0]) return false;
  if (WiFi.status() == WL_CONNECTED) return true;
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  uint32_t t0 = millis();
  while (WiFi.status() != WL_CONNECTED) {
    if (millis() - t0 > timeoutMs) { Serial.println("Wi-Fi: timeout"); return false; }
    delay(250);
  }
  Serial.print("Wi-Fi: "); Serial.println(WiFi.localIP());
  return true;
}

void syncTime() {
  configTime(0, 0, "pool.ntp.org", "time.nist.gov");   // UTC
  uint32_t t0 = millis();
  while (time(nullptr) < 1700000000 && millis() - t0 < 10000) delay(200);
  timeOk = time(nullptr) >= 1700000000;
  Serial.println(timeOk ? "NTP ok" : "NTP failed");
}

String isoNow() {
  if (!timeOk) return "";
  time_t now = time(nullptr);
  struct tm t;
  gmtime_r(&now, &t);
  char buf[24];
  strftime(buf, sizeof(buf), "%Y-%m-%dT%H:%M:%SZ", &t);
  return buf;
}

double nowS() { return timeOk ? (double)time(nullptr) : millis() / 1000.0; }

// ---------------------------------------------------------------- R0 (clean-air baseline)
bool loadR0() {
  File f = LittleFS.open(R0_FILE, "r");
  if (!f) return false;
  float rv = f.readStringUntil('\n').toFloat();
  float re = f.readStringUntil('\n').toFloat();
  f.close();
  if (rv <= 0 || re <= 0) return false;
  voc.setCleanAirResistance_Ohm(rv);
  eth.setCleanAirResistance_Ohm(re);
  Serial.printf("Loaded R0: voc=%.0f eth=%.0f ohm\n", rv, re);
  return true;
}

// Wait until each sensor's raw reading varies by <= tolerance counts over the last `window`
// readings (interval_s apart). Gives up after timeout_s.
bool waitUntilStable(int window = 4, float tolerance = 3, int intervalS = 15, int timeoutS = 1800) {
  float hv[8], he[8];
  int n = 0;
  uint32_t t0 = millis();
  while (true) {
    for (int i = window - 1; i > 0; i--) { hv[i] = hv[i - 1]; he[i] = he[i - 1]; }
    hv[0] = readCounts(voc, 8);
    he[0] = readCounts(eth, 8);
    if (n < window) n++;
    float sv = -1, se = -1;
    if (n == window) {
      float a = hv[0], b = hv[0], c = he[0], d = he[0];
      for (int i = 1; i < window; i++) { a = min(a, hv[i]); b = max(b, hv[i]); c = min(c, he[i]); d = max(d, he[i]); }
      sv = b - a; se = d - c;
    }
    Serial.printf("  settling: VOC=%.0f (spread %.1f), Ethanol=%.0f (spread %.1f)\n", hv[0], sv, he[0], se);
    if (sv >= 0 && sv <= tolerance && se >= 0 && se <= tolerance) return true;
    if (millis() - t0 > (uint32_t)timeoutS * 1000) {
      Serial.println("  not fully stable - calibrating anyway");
      return false;
    }
    delay(intervalS * 1000);
  }
}

void calibrate() {
  status(BLUE);
  Serial.println("Calibrating - keep the sensors in clean air until the LED blinks green...");
  waitUntilStable();
  float rv = calibrateSensor(voc);
  float re = calibrateSensor(eth);
  File f = LittleFS.open(R0_FILE, "w");
  if (f) { f.printf("%.1f\n%.1f\n", rv, re); f.close(); }
  Serial.printf("CALIBRATION DONE - saved R0: voc=%.0f eth=%.0f ohm\n", rv, re);
  blink(GREEN);
}

// ---------------------------------------------------------------- readings and the log
Row takeRow() {
  Row r;
  r.time = isoNow();
  r.uptime = millis() / 1000;
  SfeGMX02BArd* s[2] = {&voc, &eth};
  for (int i = 0; i < 2; i++) {
    float c = readCounts(*s[i], SAMPLES);
    r.raw[i] = c;
    r.v[i] = countsToVolts(c);
    r.rs[i] = countsToOhms(*s[i], c);
    r.resp[i] = countsToResponse(*s[i], c);
  }
  return r;
}

// Empty for "no value", like the MicroPython log
String num(float x, int nd) { return x > 0 ? String(x, nd) : String(""); }

String rowCsv(const Row& r) {
  String s = r.time + "," + String(r.uptime);
  for (int i = 0; i < 2; i++)
    s += "," + num(r.raw[i], 1) + "," + num(r.v[i], 4) + "," + num(r.rs[i], 0) + "," + num(r.resp[i], 3);
  return s;
}

String jnum(float x, int nd) { return x > 0 ? String(x, nd) : String("\"\""); }

String rowJson(const Row& r) {
  String s = "[\"" + r.time + "\"," + String(r.uptime);
  for (int i = 0; i < 2; i++)
    s += "," + jnum(r.raw[i], 1) + "," + jnum(r.v[i], 4) + "," + jnum(r.rs[i], 0) + "," + jnum(r.resp[i], 3);
  return s + "]";
}

void appendCsv(const Row& r) {
  File f = LittleFS.open(LOG_FILE, "r");
  bool isNew = !f;
  size_t size = f ? f.size() : 0;
  if (f) f.close();
  if (size > LOG_MAX_BYTES) {
    LittleFS.remove(LOG_OLD);
    LittleFS.rename(LOG_FILE, LOG_OLD);
    isNew = true;
  }
  f = LittleFS.open(LOG_FILE, "a");
  if (!f) { Serial.println("Couldn't open the log"); return; }
  if (isNew) {
    for (int i = 0; i < NCOLS; i++) { f.print(HEADER[i]); f.print(i < NCOLS - 1 ? "," : "\n"); }
  }
  f.println(rowCsv(r));
  f.close();
}

// ---------------------------------------------------------------- Google Sheets upload
String jsonEscape(const char* s) {
  String o;
  for (; *s; s++) {
    if (*s == '"' || *s == '\\') o += '\\';
    o += *s;
  }
  return o;
}

bool upload() {
  if (!SHEETS_URL[0] || pending.empty()) return false;
  if (!wifiUp()) return false;

  String body = "{\"token\":\"" + jsonEscape(SHEETS_TOKEN) + "\",\"header\":[";
  for (int i = 0; i < NCOLS; i++) body += String(i ? "," : "") + "\"" + HEADER[i] + "\"";
  body += "],\"rows\":[";
  for (size_t i = 0; i < pending.size(); i++) body += (i ? "," : "") + pending[i];
  body += "]}";

  WiFiClientSecure client;
  client.setInsecure();      // no certificate check (same as the MicroPython version)
  HTTPClient http;
  // Apps Script answers the POST with a 302 to script.googleusercontent.com, where the reply
  // lives. Follow it ourselves with a plain GET (re-sending the POST there fails).
  http.setFollowRedirects(HTTPC_DISABLE_FOLLOW_REDIRECTS);
  http.setTimeout(20000);
  const char* keys[] = {"Location"};
  if (!http.begin(client, SHEETS_URL)) return false;
  http.collectHeaders(keys, 1);
  http.addHeader("Content-Type", "application/json");
  int code = http.POST(body);
  String text, location = http.header("Location");
  if (code == 200) text = http.getString();
  http.end();

  if ((code == 301 || code == 302 || code == 303) && location.length()) {
    HTTPClient get;
    if (!get.begin(client, location)) return false;
    get.setTimeout(20000);
    code = get.GET();
    text = code > 0 ? get.getString() : "";
    get.end();
  }
  bool ok = code == 200 && text.startsWith("ok");
  if (!ok) Serial.printf("Upload rejected: %d %s\n", code, text.substring(0, 160).c_str());
  return ok;
}

// ---------------------------------------------------------------- ntfy notifications
// Queued and sent from the main loop, retried if Wi-Fi is down.
void notify(const String& title, const String& message, int priority = 3, const String& tags = "") {
  Serial.println("NOTIFY: " + title + " - " + message);
  if (NTFY_TOPIC[0]) notifyQueue.push_back({title, message, tags, priority, 0});
}

bool sendNtfy(const Note& n) {
  String url = String(NTFY_SERVER);
  while (url.endsWith("/")) url.remove(url.length() - 1);
  url += "/" + String(NTFY_TOPIC);
  WiFiClientSecure client;
  client.setInsecure();
  HTTPClient http;
  if (!http.begin(client, url)) return false;
  http.addHeader("Title", n.title);              // header values must be plain ASCII
  http.addHeader("Priority", String(n.priority));
  if (n.tags.length()) http.addHeader("Tags", n.tags);   // ntfy turns tag names into emoji
  int code = http.POST(n.message);
  http.end();
  return code == 200;
}

void flushNotifications() {
  while (!notifyQueue.empty()) {
    Note& n = notifyQueue.front();
    if (wifiUp() && sendNtfy(n)) { notifyQueue.erase(notifyQueue.begin()); continue; }
    if (++n.tries >= NOTIFY_MAX_TRIES) {
      Serial.println("ntfy: giving up on " + n.title);
      notifyQueue.erase(notifyQueue.begin());
      continue;
    }
    return;     // try again after the next reading
  }
}

// ---------------------------------------------------------------- fermentation detector
Settings detectorSettings() {
  Settings s;
  s.doughJump = DOUGH_JUMP; s.airMin = AIR_MIN; s.readyN = READY_N; s.readyPct = READY_PCT;
  s.airKeep = AIR_KEEP; s.notReadyMin = NOT_READY_MIN; s.airRise = AIR_RISE;
  s.maxGapMin = MAX_GAP_MIN; s.settleMin = SETTLE_MIN; s.baselineN = BASELINE_N;
  s.smoothN = SMOOTH_N; s.sustainN = SUSTAIN_N; s.classifyMin = CLASSIFY_MIN;
  s.coldRatioPct = COLD_RATIO_PCT; s.shapeRise = SHAPE_RISE;
  s.nRiseCal = min((int)(sizeof(RISE_CAL) / sizeof(RISE_CAL[0])), MAX_CAL);
  for (int i = 0; i < s.nRiseCal; i++) s.riseCal[i] = RISE_CAL[i];
  s.nRiseCalCold = min((int)(sizeof(RISE_CAL_COLD) / sizeof(RISE_CAL_COLD[0])), MAX_CAL);
  for (int i = 0; i < s.nRiseCalCold; i++) s.riseCalCold[i] = RISE_CAL_COLD[i];
  s.nAlerts = min((int)(sizeof(ALERT_RISES) / sizeof(ALERT_RISES[0])), MAX_ALERTS);
  for (int i = 0; i < s.nAlerts; i++) s.alertRises[i] = ALERT_RISES[i];
  return s;
}

void loadDetector() {
  detector = new Detector(detectorSettings());
  if (!timeOk) return;               // saved times only mean something with a real clock
  File f = LittleFS.open(FERMENT_FILE, "r");
  if (!f) return;
  State* saved = new State;
  bool full = f.read((uint8_t*)saved, sizeof(State)) == sizeof(State);
  f.close();
  if (full && detector->restore(*saved))
    Serial.printf("Detector resumed: stage %d\n", (int)detector->stage());
  delete saved;
}

void saveDetector() {
  if (!timeOk) return;
  File f = LittleFS.open(FERMENT_FILE, "w");
  if (!f) { Serial.println("Couldn't save detector state"); return; }
  f.write((const uint8_t*)&detector->state(), sizeof(State));
  f.close();
}

const char* bakeType(Mode m) { return m == MODE_COLD ? "bacteria-led (cold)" : "yeast-led (warm)"; }

void handleEvents(const Event* ev, int n) {
  char msg[220];
  for (int i = 0; i < n; i++) {
    const Event& e = ev[i];
    switch (e.type) {
      case EV_READY:
        notify("Ready for the dough", "Room-air readings are steady. Put the sensor wrap on the dough now.",
               3, "white_check_mark");
        break;
      case EV_NOT_READY:
        notify("Not ready yet", e.rising
               ? "The 'room air' readings have climbed since start-up, so the sensors seem to be near dough "
                 "or starter. Move them into open air until 'Ready' comes through."
               : "Room-air readings still haven't settled. Waiting before watching for the dough.",
               3, "warning");
        break;
      case EV_DOUGH:
        snprintf(msg, sizeof(msg), "Sensors are over the dough. Baseline in %d min.",
                 SETTLE_MIN + BASELINE_N * INTERVAL_S / 60);
        notify("Tracking started", msg, 2, "bread");
        break;
      case EV_BASELINE:
        Serial.printf("Baseline set: voc %.3f eth %.3f\n", e.voc, e.eth);
        break;
      case EV_MODE:
        if (e.mode == MODE_COLD)
          snprintf(msg, sizeof(msg), "VOC is outgrowing ethanol (VOC/ethanol %+.1f%%): bacteria-led, like a "
                   "cold bake. Estimating rise from ethanol alone.", e.ratioPct);
        else
          snprintf(msg, sizeof(msg), "VOC and ethanol are rising together (VOC/ethanol %+.1f%%): yeast-led, "
                   "like a warm bake. Estimating rise from both sensors.", e.ratioPct);
        notify(String("Bake type: ") + bakeType(e.mode), msg, 2, "mag");
        break;
      case EV_LEVEL:
        snprintf(msg, sizeof(msg), "Dough at about %d%% rise (%s, gas %+.1f%%, %.1f h in).",
                 e.rise, bakeType(e.mode), e.growth, e.hours);
        if (e.shape) notify("Time to shape", String(msg) + " Take it out and shape.", 5, "bread,alarm_clock");
        else if (e.over) notify("Overproof warning", String(msg) + " Shape now if you haven't.", 4, "warning");
        else notify(String(e.rise) + "% rise", msg, 3, "chart_with_upwards_trend");
        break;
      case EV_REARMED:
        Serial.println("Detector re-armed: ready for the next bake");
        break;
    }
  }
}

// ---------------------------------------------------------------- start-up
const char* resetReason() {
  switch (esp_reset_reason()) {
    case ESP_RST_POWERON: return "power-on";
    case ESP_RST_SW: return "software reset";
    case ESP_RST_PANIC: return "crash";
    case ESP_RST_INT_WDT:
    case ESP_RST_TASK_WDT:
    case ESP_RST_WDT: return "watchdog";
    case ESP_RST_BROWNOUT: return "brownout (power dipped)";
    case ESP_RST_DEEPSLEEP: return "wake from sleep";
    case ESP_RST_EXT: return "reset button";
    default: return "other";
  }
}

void serialCommands();

void setup() {
  Serial.begin(115200);
  delay(1500);                       // time to open the Serial Monitor
  status(AMBER);
  if (!LittleFS.begin(true)) Serial.println("LittleFS mount failed - logging to flash is off");

  Wire.begin();                      // the board's default I2C pins = its Qwiic connector
  SfeGMX02BArd* s[2] = {&voc, &eth};
  for (int i = 0; i < 2; i++) {
    if (!startSensor(*s[i])) {
      Serial.printf("%s (%s) not found at 0x%02X - check the Qwiic cable\n",
                    s[i]->getSensorName(), s[i]->getTargetGas(), s[i]->getDefaultAddress());
      while (true) blink(MAGENTA, 1, 500, 500);
    }
  }

  if (wifiUp()) syncTime();
  loadDetector();

  const char* why = resetReason();
  Serial.printf("Started after: %s\n", why);
  char msg[160];
  snprintf(msg, sizeof(msg), "Sensor heaters warming for %d min. Recording starts after that. (Started after: %s)",
           (WARMUP_S + 59) / 60, why);
  notify("Warming up", msg, 2, "hourglass");
  flushNotifications();

  Serial.printf("Warming heaters for %d s...\n", WARMUP_S);
  uint32_t t0 = millis();
  while (millis() - t0 < (uint32_t)WARMUP_S * 1000) {
    Serial.printf("  warmup raw: voc=%.0f eth=%.0f\n", readCounts(voc, 1, 0), readCounts(eth, 1, 0));
    delay(15000);
  }

  bool calibratedNow = false;
  if (!loadR0()) {
    Serial.println("Calibrating now (make sure the sensors are in clean air!)");
    calibrate();
    calibratedNow = true;
  }

  // Starting up in room air means a new bake, whatever progress was saved from the last one.
  if (detector->bootCheck(countsToResponse(eth, readCounts(eth, SAMPLES)))) {
    Serial.println("Started up in room air: detector reset for a new bake");
    saveDetector();
  }

  String m = "Logging every " + String(INTERVAL_S) + " s.";
  if (calibratedNow) m = "Clean-air baseline saved. " + m;
  static const char* STAGES[] = {"waiting for dough", "settling", "baseline", "tracking"};
  if (detector->stage() != WAIT_DOUGH) m += " Picking up the bake in progress (" + String(STAGES[detector->stage()]) + ").";
  notify("Recording started", m, 2, "white_check_mark");
  flushNotifications();
}

// ---------------------------------------------------------------- main loop
uint32_t nextReading = 0;

void loop() {
  serialCommands();
  if ((int32_t)(millis() - nextReading) < 0) { delay(50); return; }
  nextReading = (nextReading ? nextReading : millis()) + INTERVAL_S * 1000UL;
  if ((int32_t)(millis() - nextReading) > 0) nextReading = millis() + INTERVAL_S * 1000UL;  // fell behind

  Row r = takeRow();
  String csv = rowCsv(r);
  Serial.println(csv);
  appendCsv(r);
  blink(GREEN, 1, 300, 0);          // short green = reading taken

  Event ev[MAX_EVENTS];
  int n = detector->update(nowS(), r.resp[0], r.resp[1], ev);
  handleEvents(ev, n);
  saveDetector();
  flushNotifications();

  if (!SHEETS_URL[0]) {
    pending.clear();                 // flash-only logging
  } else {
    pending.push_back(rowJson(r));
    if (pending.size() > MAX_PENDING) pending.erase(pending.begin(), pending.end() - MAX_PENDING);
    if ((int)pending.size() >= BATCH) {
      status(CYAN);                  // uploading (includes Wi-Fi connect)
      if (!timeOk && WiFi.status() == WL_CONNECTED) syncTime();
      uploadFailing = !upload();
      if (uploadFailing) Serial.printf("Upload failed - %u rows queued (still logged to flash)\n", (unsigned)pending.size());
      else pending.clear();
    }
  }
  if (uploadFailing) status(MAGENTA); else status(OFF);   // magenta stays on until an upload succeeds
}

// ---------------------------------------------------------------- Serial Monitor commands
void serialCommands() {
  if (!Serial.available()) return;
  String cmd = Serial.readStringUntil('\n');
  cmd.trim();
  cmd.toLowerCase();
  if (cmd == "cal") {
    calibrate();
  } else if (cmd == "new") {
    detector->reset();
    saveDetector();
    Serial.println("Detector reset: waiting for room air, then the dough");
  } else if (cmd == "dump") {
    File f = LittleFS.open(LOG_FILE, "r");
    if (!f) { Serial.println("No log yet"); return; }
    while (f.available()) Serial.write(f.read());
    f.close();
    Serial.println("--- end of log ---");
  } else if (cmd.length()) {
    Serial.println("Commands: cal (recalibrate in clean air), new (start a new bake), dump (print the log)");
  }
}
