# replay_log.py - run a saved log through ferment.py on your PC, to see when the board would
# have sent each alert. Use it to tune the settings and to add calibration points.
#
#   python replay_log.py log.csv                  (the board's /log.csv, or the Sheet saved as CSV)
#   python replay_log.py log.csv SHAPE_RISE=70    (try a different setting)
#
# The "end:" line gives the gas growth at the last reading. If you stopped logging when you took
# the dough out, add (the rise you saw, that growth) to RISE_CAL in config.py.
#
# Needs ferment.py and config.py in the same folder. Time comes from time_utc when it has a full
# date and time, otherwise from uptime_s (which restarts at a reboot).

import csv, sys
from datetime import datetime, timezone
import ferment
import config

KEYS = ("DOUGH_JUMP", "AIR_MIN", "MAX_GAP_MIN", "SETTLE_MIN", "BASELINE_N", "SMOOTH_N",
        "SUSTAIN_N", "RISE_CAL", "ALERT_RISES", "SHAPE_RISE", "CLASSIFY_MIN", "COLD_RATIO_PCT",
        "RISE_CAL_COLD", "READY_N", "READY_PCT", "AIR_KEEP", "NOT_READY_MIN", "AIR_RISE")


def parse_time(s):
    for f in ("%Y-%m-%dT%H:%M:%SZ", "%m/%d/%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(s.strip(), f).replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            pass
    return None


def main():
    settings = {k: getattr(config, k) for k in KEYS if hasattr(config, k)}
    for arg in sys.argv[2:]:
        k, v = arg.split("=")
        settings[k] = float(v)
    det = ferment.Detector(settings)
    t_prev = up_prev = None
    with open(sys.argv[1], newline="") as f:
        for row in csv.DictReader(f):
            try:
                v, e = float(row["voc_resp"]), float(row["eth_resp"])
            except (KeyError, ValueError):
                continue
            t = parse_time(row.get("time_utc", "") or "")
            if t is None:                     # no clock: build one from uptime, across reboots
                up = float(row["uptime_s"])
                t = up if t_prev is None else t_prev + (up - up_prev if up > up_prev else up)
                up_prev = up
            t_prev = t
            label = row.get("time_utc") or ""
            label += " (uptime %s s)" % row.get("uptime_s", "?")
            for ev, info in det.update(t, v, e):
                extra = ""
                if ev == "level":
                    extra = "%d%% rise, gas +%.1f%%, %.1f h after the sensors went on%s" % (
                        info["rise"], info["growth"], info["hours"],
                        "  <- time to shape" if info["shape"] else "")
                elif ev == "mode":
                    extra = "%s (VOC/ethanol %+.1f%%)" % (
                        "bacteria-led (cold): ethanol only" if info["mode"] == "cold"
                        else "yeast-led (warm): both sensors", info["ratio_pct"])
                elif ev == "baseline":
                    extra = "voc %.3f, eth %.3f" % (info["voc"], info["eth"])
                print("%-34s %-9s %s" % (label, ev, extra))
    if det.mode is None:
        print("end: bake type not decided yet (the log is shorter than CLASSIFY_MIN after the dough)")
    else:
        print("end: %s, gas growth +%.1f%% (about %d%% rise on the current calibration)" % (
            "bacteria-led (cold), add to RISE_CAL_COLD" if det.mode == "cold"
            else "yeast-led (warm), add to RISE_CAL", det.growth, det.rise_for(det.growth)))


if __name__ == "__main__":
    main()
