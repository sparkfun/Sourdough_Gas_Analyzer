// Ferment.cpp - see Ferment.h
#include "Ferment.h"
#include <math.h>
#include <string.h>

namespace ferment {

double interp(const CalPoint* cal, int n, double x, bool byGrowth) {
  if (n <= 0) return 0;
  CalPoint p[MAX_CAL];
  if (n > MAX_CAL) n = MAX_CAL;
  memcpy(p, cal, n * sizeof(CalPoint));
  auto in = [&](const CalPoint& c) { return byGrowth ? c.growth : c.rise; };
  auto outv = [&](const CalPoint& c) { return byGrowth ? c.rise : c.growth; };
  for (int i = 1; i < n; i++)            // sort by the input column (tables are tiny)
    for (int j = i; j > 0 && in(p[j]) < in(p[j - 1]); j--) { CalPoint t = p[j]; p[j] = p[j - 1]; p[j - 1] = t; }
  if (n == 1) return outv(p[0]);
  for (int k = 0; k < n - 1; k++) {
    const CalPoint& a = p[k];
    const CalPoint& b = p[k + 1];
    if (x <= in(b) || k == n - 2) {
      if (in(b) == in(a)) return outv(a);
      return outv(a) + (outv(b) - outv(a)) * (x - in(a)) / (in(b) - in(a));
    }
  }
  return outv(p[0]);
}

double median(const double* xs, int n) {
  double s[MAX_BASE];
  if (n > MAX_BASE) n = MAX_BASE;
  memcpy(s, xs, n * sizeof(double));
  for (int i = 1; i < n; i++)
    for (int j = i; j > 0 && s[j] < s[j - 1]; j--) { double t = s[j]; s[j] = s[j - 1]; s[j - 1] = t; }
  return (n % 2) ? s[n / 2] : (s[n / 2 - 1] + s[n / 2]) / 2.0;
}

Detector::Detector(const Settings& s) : s_(s) {
  // keep settings inside the fixed buffer sizes
  if (s_.airKeep > MAX_AIR) s_.airKeep = MAX_AIR;
  if (s_.readyN > s_.airKeep) s_.readyN = s_.airKeep;
  if (s_.baselineN > MAX_BASE) s_.baselineN = MAX_BASE;
  if (s_.smoothN > MAX_SMOOTH) s_.smoothN = MAX_SMOOTH;
  if (s_.nAlerts > MAX_ALERTS) s_.nAlerts = MAX_ALERTS;
  for (int i = 1; i < s_.nAlerts; i++)   // alert levels in order
    for (int j = i; j > 0 && s_.alertRises[j] < s_.alertRises[j - 1]; j--) {
      int t = s_.alertRises[j]; s_.alertRises[j] = s_.alertRises[j - 1]; s_.alertRises[j - 1] = t;
    }
  reset();
}

void Detector::reset() {
  memset(&st_, 0, sizeof(st_));
  st_.magic = STATE_MAGIC;
  st_.smoothN = s_.smoothN;
  st_.baselineN = s_.baselineN;
  st_.airKeep = s_.airKeep;
  st_.nAlerts = s_.nAlerts;
  st_.stage = WAIT_DOUGH;
  st_.mode = MODE_NONE;
  st_.air.clear();
  st_.gbuf.clear(); st_.ebuf.clear(); st_.rbuf.clear();
}

bool Detector::restore(const State& saved) {
  bool ok = saved.magic == STATE_MAGIC && saved.smoothN == s_.smoothN &&
            saved.baselineN == s_.baselineN && saved.airKeep == s_.airKeep &&
            saved.nAlerts == s_.nAlerts && saved.stage <= TRACKING &&
            !(saved.stage == TRACKING && !(saved.baseV > 0 && saved.baseR > 0));
  if (!ok) { reset(); return false; }
  st_ = saved;
  return true;
}

double Detector::riseFor(double g) const {
  return st_.mode == MODE_COLD ? interp(s_.riseCalCold, s_.nRiseCalCold, g, true)
                               : interp(s_.riseCal, s_.nRiseCal, g, true);
}

double Detector::growthFor(double r) const {
  return st_.mode == MODE_COLD ? interp(s_.riseCalCold, s_.nRiseCalCold, r, false)
                               : interp(s_.riseCal, s_.nRiseCal, r, false);
}

bool Detector::bootCheck(double eth) {
  if (st_.stage == WAIT_DOUGH) { reset(); return false; }   // measure room air afresh
  double a = airLevel();
  if (a > 0 && eth > 0 && eth < a * s_.doughJump) { reset(); return true; }
  return false;
}

int Detector::update(double t, double voc, double eth, Event* out) {
  int ne = 0;
  auto add = [&](EventType type) -> Event& {
    Event& e = out[ne < MAX_EVENTS ? ne : MAX_EVENTS - 1];
    memset(&e, 0, sizeof(e));
    e.type = type;
    if (ne < MAX_EVENTS) ne++;
    return e;
  };
  if (!(voc > 0) || !(eth > 0)) return 0;

  // board was off a long time: saved progress belongs to an old bake
  if (st_.hasLast && t - st_.tLast > s_.maxGapMin * 60.0) {
    bool wasWaiting = st_.stage == WAIT_DOUGH;
    reset();
    if (!wasWaiting) add(EV_REARMED);
  }
  st_.tLast = t;
  st_.hasLast = true;

  // 1. waiting for the dough
  if (st_.stage == WAIT_DOUGH) {
    double a = airLevel();
    if (st_.ready && a > 0 && eth >= a * s_.doughJump) {
      st_.stage = SETTLING;
      st_.tDough = t;
      add(EV_DOUGH);
      return ne;
    }
    st_.air.push(eth, s_.airKeep);
    st_.nWait++;
    st_.airFloor = st_.hasFloor ? (eth < st_.airFloor ? eth : st_.airFloor) : eth;
    st_.hasFloor = true;
    if (!st_.ready) {
      int k = st_.air.n < s_.readyN ? st_.air.n : s_.readyN;
      double recentMin = st_.air.at(st_.air.n - k);
      for (int i = st_.air.n - k + 1; i < st_.air.n; i++) if (st_.air.at(i) < recentMin) recentMin = st_.air.at(i);
      bool steady = st_.air.n >= s_.readyN && eth <= recentMin * (1 + s_.readyPct / 100.0);
      bool low = eth <= st_.airFloor * s_.airRise;
      if (steady && low) {
        st_.ready = true;
        Ring<MAX_AIR> recent; recent.clear();          // judge the jump against settled readings
        for (int i = st_.air.n - k; i < st_.air.n; i++) recent.push(st_.air.at(i), s_.airKeep);
        st_.air = recent;
        add(EV_READY);
      } else if (st_.nWait >= s_.notReadyMin && !st_.warned) {
        st_.warned = true;
        add(EV_NOT_READY).rising = !low;
      }
    }
    return ne;
  }

  // back in room air for a while: ready for the next bake
  double a = airLevel();
  st_.airCount = (a > 0 && eth < a * s_.doughJump) ? st_.airCount + 1 : 0;
  if (st_.airCount >= s_.airMin) {
    reset();
    add(EV_REARMED);
    return ne;
  }

  // 2. let the headspace fill, then take the baseline
  if (st_.stage == SETTLING) {
    if (t - st_.tDough >= s_.settleMin * 60.0) st_.stage = BASELINE;
    else return ne;
  }
  if (st_.stage == BASELINE) {
    st_.vbase[st_.nBase] = voc;
    st_.ebase[st_.nBase] = eth;
    st_.nBase++;
    if (st_.nBase >= s_.baselineN) {
      double r[MAX_BASE];
      for (int i = 0; i < st_.nBase; i++) r[i] = st_.vbase[i] / st_.ebase[i];
      st_.baseV = median(st_.vbase, st_.nBase);
      st_.baseE = median(st_.ebase, st_.nBase);
      st_.baseR = median(r, st_.nBase);
      st_.stage = TRACKING;
      Event& e = add(EV_BASELINE);
      e.voc = st_.baseV;
      e.eth = st_.baseE;
    }
    return ne;
  }

  // 3-4. growth (both sensors / ethanol alone) and VOC/ethanol, rolling means
  st_.gbuf.push(100.0 * (sqrt((voc / st_.baseV) * (eth / st_.baseE)) - 1.0), s_.smoothN);
  st_.ebuf.push(100.0 * (eth / st_.baseE - 1.0), s_.smoothN);
  st_.rbuf.push(voc / eth, s_.smoothN);

  double hours = (t - st_.tDough) / 3600.0;
  if (st_.mode == MODE_NONE) {
    if (t - st_.tDough < s_.classifyMin * 60.0) return ne;
    double ratioPct = 100.0 * (st_.rbuf.mean() / st_.baseR - 1.0);
    st_.mode = ratioPct >= s_.coldRatioPct ? MODE_COLD : MODE_WARM;
    Event& e = add(EV_MODE);
    e.mode = st_.mode;
    e.ratioPct = ratioPct;
    e.hours = hours;
  }

  st_.growth = st_.mode == MODE_COLD ? st_.ebuf.mean() : st_.gbuf.mean();
  double rise = riseFor(st_.growth);

  // 5. alert levels, each once, in order
  bool allBefore = true;
  for (int i = 0; i < s_.nAlerts; i++) {
    int level = s_.alertRises[i];
    st_.above[i] = rise >= level ? st_.above[i] + 1 : 0;
    if (!st_.sent[i] && st_.above[i] >= s_.sustainN && allBefore) {
      st_.sent[i] = true;
      Event& e = add(EV_LEVEL);
      e.rise = level;
      e.growth = st_.growth;
      e.mode = st_.mode;
      e.shape = level == s_.shapeRise;
      e.over = level > s_.shapeRise;
      e.hours = hours;
    }
    allBefore = allBefore && st_.sent[i];
  }
  return ne;
}

}  // namespace ferment
