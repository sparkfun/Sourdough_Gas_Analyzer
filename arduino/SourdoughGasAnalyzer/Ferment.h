// Ferment.h - tracks bulk fermentation from the two gas sensors and says when the dough has
// risen to each alert level. Plain C++ (no Arduino calls), so it also compiles on a PC for testing.
//
// How it works (same as ferment.py in the MicroPython version):
//   1. Wait for the dough. Room-air readings must stop rising first: once there are READY_N
//      readings and the newest is within READY_PCT of the lowest of them, the detector is "ready"
//      (a notification says to put the sensors on). The dough is then the ethanol reading
//      reaching DOUGH_JUMP x the lowest of the last AIR_KEEP room-air readings. Readings that
//      climb past AIR_RISE x their lowest since waiting began aren't room air: no "ready", and
//      after NOT_READY_MIN readings a warning.
//   2. Let the headspace fill for SETTLE_MIN minutes, then take the baseline: the median of the
//      next BASELINE_N readings of VOC, ethanol and VOC/ethanol.
//   3. CLASSIFY_MIN minutes after the dough, decide the bake type from how far VOC/ethanol has
//      moved from its baseline: up COLD_RATIO_PCT or more = bacteria-led (cold), else yeast-led
//      (warm). No rise alerts before this.
//   4. Gas growth, averaged over the last SMOOTH_N readings:
//        warm: 100 x (sqrt((voc/voc_base) x (eth/eth_base)) - 1)
//        cold: 100 x (eth/eth_base - 1)
//   5. Growth -> estimated rise via that type's calibration table (straight lines between
//      (rise %, growth %) points). Each ALERT_RISES level fires once it has held for SUSTAIN_N
//      readings in a row.
// A new bake starts after a power-up in room air (bootCheck), a gap of MAX_GAP_MIN with no
// readings, or AIR_MIN readings back in room air.
#pragma once
#include <stdint.h>
#include <stddef.h>

namespace ferment {

const int MAX_AIR = 16;        // AIR_KEEP must be <= this
const int MAX_BASE = 32;       // BASELINE_N must be <= this
const int MAX_SMOOTH = 64;     // SMOOTH_N must be <= this
const int MAX_ALERTS = 8;
const int MAX_CAL = 8;
const int MAX_EVENTS = 8;

struct CalPoint { double rise, growth; };

struct Settings {
  double doughJump = 1.5;
  int airMin = 5;
  int readyN = 5;
  double readyPct = 3.0;
  int airKeep = 10;
  int notReadyMin = 20;
  double airRise = 1.3;
  int maxGapMin = 120;
  int settleMin = 30;
  int baselineN = 15;
  int smoothN = 30;
  int sustainN = 5;
  int classifyMin = 150;
  double coldRatioPct = 1.0;
  CalPoint riseCal[MAX_CAL] = {{0, 0.0}, {50, 14.0}, {100, 20.4}};
  int nRiseCal = 3;
  CalPoint riseCalCold[MAX_CAL] = {{10, 14.9}, {100, 35.9}};
  int nRiseCalCold = 2;
  int alertRises[MAX_ALERTS] = {25, 50, 75, 100};
  int nAlerts = 4;
  int shapeRise = 75;
};

enum Stage : uint8_t { WAIT_DOUGH = 0, SETTLING, BASELINE, TRACKING };
enum Mode : uint8_t { MODE_NONE = 0, MODE_WARM, MODE_COLD };
enum EventType : uint8_t { EV_READY, EV_NOT_READY, EV_DOUGH, EV_BASELINE, EV_MODE, EV_LEVEL, EV_REARMED };

struct Event {
  EventType type;
  Mode mode;
  int rise;           // EV_LEVEL
  bool shape, over;   // EV_LEVEL
  bool rising;        // EV_NOT_READY: readings climbing (sensors near dough/starter)
  double growth;      // EV_LEVEL
  double ratioPct;    // EV_MODE
  double hours;       // EV_MODE, EV_LEVEL
  double voc, eth;    // EV_BASELINE
};

// Rolling buffer (oldest dropped when full), like a Python list with pop(0)
template <int N>
struct Ring {
  double v[N];
  int16_t n, head;    // count, index of the oldest
  void clear() { n = 0; head = 0; }
  void push(double x, int cap) {
    if (n < cap) { v[(head + n) % N] = x; n++; }
    else { v[(head + n) % N] = x; head = (head + 1) % N; }
  }
  double at(int i) const { return v[(head + i) % N]; }   // 0 = oldest
  double mean() const { double s = 0; for (int i = 0; i < n; i++) s += at(i); return n ? s / n : 0; }
  double minimum() const { double m = at(0); for (int i = 1; i < n; i++) if (at(i) < m) m = at(i); return m; }
};

// Everything that has to survive a reboot. Plain data, so it can be saved as raw bytes.
struct State {
  uint32_t magic;               // STATE_MAGIC: layout/version check
  uint16_t smoothN, baselineN, airKeep, nAlerts;   // settings it was saved with
  Stage stage;
  Mode mode;
  bool ready, warned;
  bool hasLast, hasFloor;
  int32_t nWait, airCount;
  double tDough, tLast, airFloor;
  double baseV, baseE, baseR;
  double growth;
  Ring<MAX_AIR> air;
  double vbase[MAX_BASE], ebase[MAX_BASE];
  int16_t nBase;
  Ring<MAX_SMOOTH> gbuf, ebuf, rbuf;
  int32_t above[MAX_ALERTS];
  bool sent[MAX_ALERTS];
};

const uint32_t STATE_MAGIC = 0x46524D31;   // "FRM1" - change if State's layout changes

class Detector {
 public:
  explicit Detector(const Settings& s = Settings());
  void reset();
  // Load a saved state. Returns false (and starts fresh) if it doesn't match these settings.
  bool restore(const State& saved);
  const State& state() const { return st_; }

  // Call once at power-up with an ethanol reading. Returns true if it reset for a new bake.
  bool bootCheck(double ethResp);

  // t = seconds on any steady clock. Writes up to MAX_EVENTS events, returns how many.
  int update(double t, double vocResp, double ethResp, Event* out);

  double riseFor(double growth) const;
  double growthFor(double rise) const;
  Stage stage() const { return st_.stage; }
  Mode mode() const { return st_.mode; }
  double growth() const { return st_.growth; }
  const Settings& settings() const { return s_; }

 private:
  Settings s_;
  State st_;
  double airLevel() const { return st_.air.n ? st_.air.minimum() : 0; }
};

// Straight lines through the points; beyond the ends, carries on along the nearest line.
// byGrowth=false: rise -> growth.  byGrowth=true: growth -> rise.
double interp(const CalPoint* cal, int n, double x, bool byGrowth);
double median(const double* xs, int n);

}  // namespace ferment
