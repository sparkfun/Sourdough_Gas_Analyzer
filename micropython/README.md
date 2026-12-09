# Sourdough gas logger (Thing Plus ESP32-C5 + GM-502B + GM-302B, MicroPython)

Files:

- `qwiic_gmx02b.py`: Python driver for the whole SparkFun Qwiic GM-x02B family (port of the Arduino lib, built on `qwiic_i2c`)
- `main.py`: logger that averages readings, writes `/log.csv` on flash, batch-uploads to Google Sheets, and sends ntfy notifications
- `ferment.py`: tracks bulk fermentation and decides when to send each rise alert. Plain Python, so it also runs on a PC
- `config.py`: Wi-Fi, Sheets URL/token, ntfy topic, interval and detector settings (`config_example.py` shows every setting)
- `Code.gs`: Google Apps Script that receives the rows into a Sheet
- `replay_log.py`: runs a saved log through `ferment.py` on your PC, for tuning the detector settings

## Setup

1. Use SparkFun's MicroPython build for this board (`SPARKFUN_THINGPLUS_ESP32C5`, from [sparkfun/micropython releases](https://github.com/sparkfun/micropython/releases)). That build makes the Qwiic connector the default I2C bus, so this code doesn't set any pins. The board comes with MicroPython preinstalled. To check which build it has, run `import os; os.uname()`: it should mention "SparkFun Thing Plus ESP32-C5". The generic C5 build may use different default I2C pins.
   Install the Qwiic I2C package: `mpremote mip install github:sparkfun/qwiic_i2c_py`
2. Set up the Sheet: create a Google Sheet, open Extensions > Apps Script, paste in `Code.gs`, and change `TOKEN`. Then go to Deploy > New deployment > Web app (Execute as: Me, Access: Anyone) and copy the `/exec` URL.
3. Set up notifications (optional): install the ntfy app on your phone, subscribe to a topic with a long random name, and put the same name in `NTFY_TOPIC`.
4. Fill in `config.py`. If you are starting fresh, copy `config_example.py` to `config.py`; if you already have one, copy across the new ntfy and detector sections so your Wi-Fi and Sheets settings stay.
5. Copy the files: `mpremote cp qwiic_gmx02b.py ferment.py config.py main.py :` and then `mpremote reset`.
6. Leave it running in **clean room air** for the first boot. The board warms up for `WARMUP_S` and then saves the clean-air baseline (R0) to `/r0.json`. After that you can put the sensors over the dough.

To recalibrate later, put the warm sensors in clean air, press Ctrl-C at the REPL and run `import main; main.calibrate()`. Or delete `/r0.json` from the board and reset: it recalibrates automatically after warm-up.

Calibration first waits for the readings to settle. It needs four readings in a row, 15 s apart, within 3 counts of each other, and gives up waiting after 30 min. It then measures clean air and saves R0. While it's working the LED is **blue** and the REPL prints `settling:` lines. When it's finished the LED **blinks green 3 times** and the REPL prints `CALIBRATION DONE`. Keep the sensors in clean air until then.

## Columns

`voc_resp` / `eth_resp` = R0/Rs. They read about 1.0 in clean air and go up as more gas is present. Graph these columns. The `*_raw`, `*_v` and `*_rs_ohm` columns are kept so you can redo the math later.

## Rise alerts

`ferment.py` estimates how far the dough has risen from how much the gas readings have grown since the start of bulk, and sends an ntfy message at each level in `ALERT_RISES`:

| Message | When | Priority |
|---|---|---|
| Ready for the dough | room-air readings have steadied (`READY_N` readings, not rising): put the sensor wrap on now | default |
| Not ready yet | after `NOT_READY_MIN` (20) readings without settling, e.g. readings climbing because the sensors are near dough or starter | default |
| Tracking started | ethanol jumps to `DOUGH_JUMP` (1.5) x the lowest room-air reading: the sensors are over the dough | low |
| Bake type | `CLASSIFY_MIN` (2.5 h) after the sensors went on: yeast-led (warm) or bacteria-led (cold) | low |
| 25% rise, 50% rise | estimated rise reaches that level | default |
| **Time to shape** | estimated rise reaches `SHAPE_RISE` (75%) | max |
| Overproof warning | estimated rise reaches 100% | high |

**Put the sensor wrap on as soon as the dough goes in the container.** The growth is measured from the start of bulk, so a late start makes every alert early.

How it works:

1. **Wait for the dough.** Start the board with the sensors in open room air. It waits until the readings stop rising (and haven't climbed more than `AIR_RISE` x their lowest since start-up), sends "Ready for the dough", and only then watches for the ethanol jump, measured from the lowest room-air reading so a slow climb still counts. Room-air readings from a previous bake are never reused.
2. **Baseline:** after `SETTLE_MIN` (30 min) for the headspace to fill, the median of the next `BASELINE_N` (15) readings of each sensor, and of VOC ÷ ethanol.
3. **Bake type,** decided once, 2.5 h in, from how far VOC ÷ ethanol has moved from its baseline:
   - **up `COLD_RATIO_PCT` (1%) or more: bacteria-led.** VOC is outgrowing ethanol: the bacteria's acids and esters are building faster than the yeast's ethanol, as in a cold bake with cold starter. Rise is estimated from **ethanol alone**, since ethanol follows the yeast and the yeast make the dough rise.
   - **otherwise: yeast-led.** VOC and ethanol rise together, as in the warm bakes. Rise is estimated from **both sensors combined**: `100 x (sqrt((voc / voc_base) x (eth / eth_base)) - 1)`.

   No rise alerts before this. So far: warm bakes −1.5% to −0.4% at 2.5 h, the cold bake +2.2%.
4. **Estimated rise:** that type's table (`RISE_CAL` or `RISE_CAL_COLD`) turns growth, averaged over `SMOOTH_N` (30) readings, into dough rise with straight lines between (rise %, growth %) pairs from past bakes. Each alert needs the estimate to hold for `SUSTAIN_N` (5) readings in a row.

**Calibrating:** yeast-led so far: 50% rise = +14.0%, 100% = +20.4% (one bake each). Bacteria-led: ~10% = +14.9%, ~100% = +35.9% (both from one cold bake). Replayed: run 1 "Time to shape" 8.6 h in, run 4 4.8 h in, the cold run 7.0 h in (it had about doubled by ~8 h). After each bake, stop logging when you take the dough out, note the rise, run `python replay_log.py log.csv`, and add (rise, the growth on the `end:` line) to the table it names. Try other settings with e.g. `python replay_log.py log.csv SHAPE_RISE=70`. Use the same container every time; the calibration is tied to it.

The board saves its progress to `/ferment.json` every reading, so a reboot mid-bake carries on (needs NTP time). It starts fresh for a new bake when the board starts up with the sensors in room air, when there have been no readings for `MAX_GAP_MIN` (2 h), or when the sensors are back in room air for `AIR_MIN` (5) readings. To reset by hand, delete `/ferment.json` and reset. Notifications that can't be sent (Wi-Fi down) are retried once a minute for 30 minutes.

An earlier version timed shaping from the VOC ÷ ethanol ratio's low point alone. Its ~2% climb was easily hidden by sensor drift or a late start, so the ratio is now only used to tell yeast-led from bacteria-led bakes.

## Notes

- These are heated MOS sensors. New parts need roughly 24–48 h of powered burn-in before readings stabilise, and they need several minutes of warm-up at every power-on.
- Readings shift with temperature and humidity, and a starter jar is warm and very humid. Keep the sensors above the jar in the headspace rather than in contact with condensation. A temp/RH sensor on the same Qwiic bus would make the data much easier to read.
- Both sensors respond to ethanol, so expect the two curves to track each other. The differences between them are the interesting part.
- Readings are relative. Absolute ppm needs calibration gas (`set_response_curve()`).
