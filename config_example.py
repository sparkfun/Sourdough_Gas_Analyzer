# config_example.py - the settings main.py expects. Copy the sections you need into your own
# config.py (the one with your real Wi-Fi and Sheets settings) - do not copy this file over it.
# (no pin settings - I2C comes from qwiic_i2c's default bus = the Qwiic connector)

WIFI_SSID = "your-network"
WIFI_PASS = "your-password"

# Google Apps Script web-app URL (see Code.gs). Leave "" to log to flash only.
SHEETS_URL = ""
SHEETS_TOKEN = "change-me"     # must match TOKEN in Code.gs

INTERVAL_S = 60        # seconds between logged rows (the detector settings below assume 60)
SAMPLES = 16           # ADC reads averaged per row
WARMUP_S = 300         # heater warm-up before calibrating / logging (first-ever power-up: burn in 24-48 h)
BATCH = 5              # rows per upload (fewer HTTPS requests = less power/flash wear)
LED_SWAP_RG = False   # True if main.led_test() shows red as green and green as red (LED is RGB, not GRB)

# ---- ntfy notifications (https://ntfy.sh). Leave NTFY_TOPIC "" to turn them off.
# Topics on ntfy.sh are public: anyone who knows the name can read it, so make it long and random.
NTFY_SERVER = "https://ntfy.sh"
NTFY_TOPIC = ""

# ---- bulk-fermentation tracking (see ferment.py). Put the sensors on as soon as the dough is in.
READY_N = 5            # room-air readings needed before "Ready for the dough" ...
READY_PCT = 3.0        # ... with the newest within this % of the lowest of them (not rising)
AIR_RISE = 1.3         # waiting readings this x their lowest since start-up = not room air
NOT_READY_MIN = 20     # not ready after this many readings: send a warning
AIR_KEEP = 10          # room-air readings remembered for the jump
DOUGH_JUMP = 1.5       # ethanol at this x the lowest room-air reading = sensors are over the dough
AIR_MIN = 5            # readings back near room air = ready for the next bake
MAX_GAP_MIN = 120      # no readings for this many minutes (board was off) = start fresh
SETTLE_MIN = 30        # minutes for the headspace to fill before the baseline
BASELINE_N = 15        # readings in the baseline (median)
SMOOTH_N = 30          # readings in the rolling mean of gas growth
SUSTAIN_N = 5          # readings in a row at a level before it alerts

# Bake type, decided CLASSIFY_MIN minutes after the sensors go on: if VOC/ethanol has risen
# COLD_RATIO_PCT or more from its baseline, VOC is outgrowing ethanol (bacteria-led, like a cold
# bake) and rise is estimated from ethanol alone with RISE_CAL_COLD; otherwise (yeast-led, warm)
# from both sensors with RISE_CAL.
CLASSIFY_MIN = 150
COLD_RATIO_PCT = 1.0

# Dough rise <-> gas growth, from past bakes: (rise % you saw when you took the dough out,
# the growth replay_log.py prints at the end of that bake's log). Add a pair after each bake,
# to the table for the bake type replay_log.py reports.
RISE_CAL = ((0, 0.0),      # yeast-led: baseline
            (50, 14.0),    # run 2, Nov 20: a bit under
            (100, 20.4))   # run 1, Nov 19: a bit over
RISE_CAL_COLD = ((10, 14.9),   # bacteria-led: run 6, Dec 1-2, cold room + cold starter, 3.7 h in
                 (100, 35.9))  # run 6, ~doubled at ~8 h
ALERT_RISES = (25, 50, 75, 100)   # notify at each of these estimated rises
SHAPE_RISE = 75                   # this one is "Time to shape"; anything above is overproof
