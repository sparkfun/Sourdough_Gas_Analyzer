# ferment.py - tracks bulk fermentation from the gas sensors and says when the dough has risen
# to each alert level. Plain Python (math only), so the same file runs on the board and on a PC
# for replaying old logs (replay_log.py).
#
# How it works:
#   1. Wait for the dough. First the room-air readings must stop rising: once there are READY_N
#      readings and the newest is within READY_PCT of the lowest of them, the board is "ready"
#      (a notification tells you to put the sensors on). Then the dough is the ethanol reading
#      reaching DOUGH_JUMP x the lowest room-air reading of the last AIR_KEEP. A slow climb still
#      counts, because it's measured from the lowest reading, not an average that climbs along.
#      If the readings climb more than AIR_RISE x their lowest since waiting began, that isn't
#      room air (starter, dough or a drink is near the sensors): no "ready", and after
#      NOT_READY_MIN readings a warning.
#      (Put the sensors on as soon as the dough goes in the container.)
#   2. Let the headspace fill for SETTLE_MIN minutes, then take the baseline: the median of the
#      next BASELINE_N readings of each sensor, and of VOC / ethanol.
#   3. Decide the bake type CLASSIFY_MIN minutes after the sensors went on, from how far
#      VOC / ethanol has moved from its baseline:
#        - up COLD_RATIO_PCT or more: "bacteria-led" (cold) - VOC is outgrowing ethanol, because
#          the bacteria's acids and esters are building faster than the yeast's ethanol
#        - otherwise: "yeast-led" (warm)
#      No rise alerts before this.
#   4. Gas growth, averaged over the last SMOOTH_N readings:
#        yeast-led:    both sensors combined  100 x (sqrt((voc/voc_base) x (eth/eth_base)) - 1)
#        bacteria-led: ethanol only           100 x (eth/eth_base - 1)
#      (ethanol follows the yeast, and the yeast make the dough rise)
#   5. Turn growth into an estimated rise with that type's table (RISE_CAL or RISE_CAL_COLD:
#      straight lines between (rise %, growth %) pairs from past bakes). Each level in
#      ALERT_RISES fires once the estimate has held at or above it for SUSTAIN_N readings.
#
# Calibration so far (sensors on at the start of bulk):
#   yeast-led:    run 2 stopped at 50% -> +14.0%;  run 1 stopped at ~100% -> +20.4%
#                 (VOC/ethanol 2.5 h in: run 1 -1.5%, run 2 -1.0%, run 4 -0.4%)
#   bacteria-led: run 6 (cold room, cold starter) ~10% at 3.7 h -> ethanol +14.9%;
#                 ~100% at 8 h -> +35.9%   (VOC/ethanol 2.5 h in: +2.2%)
# The bacteria-led table is from ONE bake. After each bake, run replay_log.py on its log and add
# (rise you saw, the growth it prints at the end) to the table for the type it reports.
#
# A new bake starts when: the board starts up with the sensors in room air, there have been no
# readings for MAX_GAP_MIN (board switched off), or the sensors are back in room air for AIR_MIN
# readings.

import math

WAIT_DOUGH, SETTLING, BASELINE, TRACKING = "wait_dough", "settling", "baseline", "tracking"

# Saved to /ferment.json so a reboot mid-bake carries on.
STATE_KEYS = ("stage", "air", "t_dough", "vbase", "ebase", "base_v", "base_e", "base_r", "gbuf",
              "ebuf", "rbuf", "mode", "above", "sent", "air_count", "t_last", "growth", "ready",
              "n_wait", "warned", "air_floor")


def interp(cal, x, i_in, i_out):
    """Straight lines through the calibration points; beyond the ends, carry on along the
    nearest line. i_in/i_out pick which column is input/output (0 = rise, 1 = growth)."""
    pts = sorted(cal, key=lambda p: p[i_in])
    for k in range(len(pts) - 1):
        a, b = pts[k], pts[k + 1]
        if x <= b[i_in] or k == len(pts) - 2:
            if b[i_in] == a[i_in]:
                return a[i_out]
            return a[i_out] + (b[i_out] - a[i_out]) * (x - a[i_in]) / (b[i_in] - a[i_in])
    return pts[0][i_out]


class Detector:
    def __init__(self, cfg=None, state=None):
        c = cfg or {}
        self.dough_jump = c.get("DOUGH_JUMP", 1.5)     # ethanol this x its room-air level = dough
        self.air_min = c.get("AIR_MIN", 5)             # readings back near room air = re-arm
        self.ready_n = c.get("READY_N", 5)             # room-air readings needed before "ready"
        self.ready_pct = c.get("READY_PCT", 3.0)       # ... with the newest this close to the lowest
        self.air_keep = c.get("AIR_KEEP", 10)          # room-air readings remembered
        self.not_ready_min = c.get("NOT_READY_MIN", 20)  # still not ready after this: warn once
        self.air_rise = c.get("AIR_RISE", 1.3)         # waiting readings this x their lowest = not room air
        self.max_gap_min = c.get("MAX_GAP_MIN", 120)   # no readings this long = new session
        self.settle_min = c.get("SETTLE_MIN", 30)      # let the headspace fill
        self.baseline_n = c.get("BASELINE_N", 15)      # readings in the baseline
        self.smooth_n = c.get("SMOOTH_N", 30)          # readings in the rolling mean
        self.sustain_n = c.get("SUSTAIN_N", 5)         # readings in a row at a level
        self.classify_min = c.get("CLASSIFY_MIN", 150)  # decide the bake type this long in
        self.cold_ratio_pct = c.get("COLD_RATIO_PCT", 1.0)  # VOC/ethanol up this much = bacteria-led
        self.rise_cal = [tuple(p) for p in c.get("RISE_CAL", ((0, 0.0), (50, 14.0), (100, 20.4)))]
        self.rise_cal_cold = [tuple(p) for p in c.get("RISE_CAL_COLD", ((10, 14.9), (100, 35.9)))]
        self.alert_rises = sorted(c.get("ALERT_RISES", (25, 50, 75, 100)))
        self.shape_rise = c.get("SHAPE_RISE", 75)
        self.reset()
        if state:
            for k in STATE_KEYS:      # setattr, not __dict__.update(): MicroPython's is read-only
                if k in state:
                    setattr(self, k, state[k])
            # saved by an older version, or ALERT_RISES changed since: start fresh
            if (self.stage not in (WAIT_DOUGH, SETTLING, BASELINE, TRACKING)
                    or (self.stage == TRACKING and not (self.base_v and self.base_r))
                    or len(self.above) != len(self.alert_rises)
                    or len(self.sent) != len(self.alert_rises)):
                self.reset()

    def reset(self):
        self.stage = WAIT_DOUGH
        self.air = []                 # recent room-air ethanol readings (never kept from a past bake)
        self.air_floor = None         # lowest ethanol reading since waiting began
        self.ready = False            # room air steady, watching for the dough
        self.n_wait = 0               # readings spent waiting
        self.warned = False
        self.t_dough = None
        self.vbase, self.ebase = [], []
        self.base_v = self.base_e = self.base_r = None
        self.gbuf, self.ebuf, self.rbuf = [], [], []
        self.mode = None              # "warm" (yeast-led) or "cold" (bacteria-led), once decided
        self.above = [0] * len(self.alert_rises)
        self.sent = [False] * len(self.alert_rises)
        self.air_count = 0
        self.t_last = None
        self.growth = 0.0

    def state(self):
        return {k: getattr(self, k) for k in STATE_KEYS}

    def cal(self):
        return self.rise_cal_cold if self.mode == "cold" else self.rise_cal

    def growth_for(self, rise):
        return interp(self.cal(), rise, 0, 1)

    def rise_for(self, growth):
        return interp(self.cal(), growth, 1, 0)

    def air_level(self):
        return min(self.air) if self.air else None

    def boot_check(self, eth_resp):
        """Call with a reading at power-up. Room air (well below the dough threshold) means a new
        bake, whatever progress was saved from the last one."""
        if self.stage == WAIT_DOUGH:
            self.reset()              # still waiting: measure room air afresh after every power-up
            return False
        a = self.air_level()
        if a and eth_resp and eth_resp < a * self.dough_jump:
            self.reset()
            return True
        return False

    def update(self, t, voc_resp, eth_resp):
        """t = seconds (any steady clock). Returns a list of (event, info) tuples, usually empty."""
        ev = []
        if not voc_resp or not eth_resp or voc_resp <= 0 or eth_resp <= 0:
            return ev

        # board was off for a long time: saved progress belongs to an old bake
        if self.t_last is not None and t - self.t_last > self.max_gap_min * 60:
            was_waiting = self.stage == WAIT_DOUGH
            self.reset()              # also forgets old room-air readings while waiting
            if not was_waiting:
                ev.append(("rearmed", {}))
        self.t_last = t

        # 1. waiting for the dough: room air must settle first, then watch for the jump
        if self.stage == WAIT_DOUGH:
            a = self.air_level()
            if self.ready and a and eth_resp >= a * self.dough_jump:
                self.stage, self.t_dough = SETTLING, t
                ev.append(("dough", {}))
                return ev
            self.air.append(eth_resp)
            if len(self.air) > self.air_keep:
                self.air.pop(0)
            self.n_wait += 1
            self.air_floor = eth_resp if self.air_floor is None else min(self.air_floor, eth_resp)
            if not self.ready:
                recent = self.air[-self.ready_n:]
                steady = len(recent) >= self.ready_n and eth_resp <= min(recent) * (1 + self.ready_pct / 100.0)
                low = eth_resp <= self.air_floor * self.air_rise   # not climbing away from room air
                if steady and low:
                    self.ready = True
                    self.air = recent       # judge the jump against settled readings only
                    ev.append(("ready", {}))
                elif self.n_wait >= self.not_ready_min and not self.warned:
                    self.warned = True
                    ev.append(("not_ready", {"rising": not low}))
            return ev

        # back in room air for a while: ready for the next bake
        a = self.air_level()
        self.air_count = self.air_count + 1 if (a and eth_resp < a * self.dough_jump) else 0
        if self.air_count >= self.air_min:
            self.reset()
            ev.append(("rearmed", {}))
            return ev

        # 2. let the headspace fill, then take the baseline
        if self.stage == SETTLING:
            if t - self.t_dough >= self.settle_min * 60:
                self.stage = BASELINE
            else:
                return ev
        if self.stage == BASELINE:
            self.vbase.append(voc_resp)
            self.ebase.append(eth_resp)
            if len(self.vbase) >= self.baseline_n:
                self.base_v, self.base_e = median(self.vbase), median(self.ebase)
                self.base_r = median([v / e for v, e in zip(self.vbase, self.ebase)])
                self.stage = TRACKING
                ev.append(("baseline", {"voc": self.base_v, "eth": self.base_e}))
            return ev

        # 3-4. growth (both sensors, and ethanol alone) and VOC/ethanol, rolling means
        for buf, x in ((self.gbuf, 100.0 * (math.sqrt((voc_resp / self.base_v) * (eth_resp / self.base_e)) - 1.0)),
                       (self.ebuf, 100.0 * (eth_resp / self.base_e - 1.0)),
                       (self.rbuf, voc_resp / eth_resp)):
            buf.append(x)
            if len(buf) > self.smooth_n:
                buf.pop(0)

        # decide the bake type once, CLASSIFY_MIN in; no alerts before that
        if self.mode is None:
            if t - self.t_dough < self.classify_min * 60:
                return ev
            ratio_pct = 100.0 * (sum(self.rbuf) / len(self.rbuf) / self.base_r - 1.0)
            self.mode = "cold" if ratio_pct >= self.cold_ratio_pct else "warm"
            ev.append(("mode", {"mode": self.mode, "ratio_pct": ratio_pct,
                                "hours": (t - self.t_dough) / 3600.0}))

        buf = self.ebuf if self.mode == "cold" else self.gbuf
        self.growth = sum(buf) / len(buf)
        rise = self.rise_for(self.growth)

        # 4. alert levels, each once, in order
        for i, level in enumerate(self.alert_rises):
            self.above[i] = self.above[i] + 1 if rise >= level else 0
            if not self.sent[i] and self.above[i] >= self.sustain_n and all(self.sent[:i]):
                self.sent[i] = True
                ev.append(("level", {"rise": level, "growth": self.growth, "mode": self.mode,
                                     "shape": level == self.shape_rise,
                                     "over": level > self.shape_rise,
                                     "hours": (t - self.t_dough) / 3600.0}))
        return ev


def median(xs):
    s = sorted(xs)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2.0
