# Sourdough Gas Analyzer - Arduino version

The same logger and rise detector as the MicroPython version, for the Arduino IDE. It runs on any ESP32 board with a Qwiic connector (tested by compiling for the Thing Plus ESP32-C5, ESP32 WROOM Thing Plus C and ESP32-C6 Thing Plus): it uses whichever board you pick in **Tools > Board** for the Qwiic pins and RGB LED. It writes the same `log.csv` columns, sends the same ntfy notifications and uses the same Google Sheet script (`Code.gs`), so `replay_log.py` works on its logs unchanged.

## Files

| File | What it does |
|---|---|
| `SourdoughGasAnalyzer.ino` | Main sketch: warm-up, clean-air calibration, logging to flash, Google Sheets upload, ntfy notifications, Serial Monitor commands |
| `Ferment.h` / `Ferment.cpp` | The fermentation detector (a port of `ferment.py`, checked against it on all six logged bakes) |
| `Sensors.h` | The two gas sensors, read through SparkFun's GM-X02B library |
| `config_example.h` | All settings. Copy it to `config.h` in the same folder and fill it in |

## Setup

1. Install the **esp32** boards package by Espressif in the Boards Manager.
2. Install **SparkFun Qwiic Gas Sensor GM-X02B** in the Library Manager. Say yes when it offers to install the SparkFun Toolkit too.
3. Select your board in **Tools > Board**, e.g. **SparkFun ESP32-C5 Thing Plus** or **SparkFun ESP32 Thing Plus C** (the ESP32 WROOM USB-C board).
4. Select **Tools > Partition Scheme > No OTA (2MB APP/2MB SPIFFS)** (or **Huge APP**). The sketch is 1.2-1.4 MB depending on the board, more than some default partitions allow. This scheme also gives the log a 2 MB filesystem.
5. Copy `config_example.h` to `config.h` and fill in Wi-Fi, `SHEETS_URL`/`SHEETS_TOKEN` (see `Code.gs`) and `NTFY_TOPIC`. Topics on ntfy.sh are public, so pick a long random name. Don't share or commit `config.h`.
6. Upload, then open the Serial Monitor at 115200 baud.
7. On the first-ever start-up, keep the sensors in **clean room air** until the LED blinks green 3 times. That saves the clean-air baseline (R0).

**Note:** in v1.0.1 of the GM-X02B library, `begin()` can return false on working boards: it expects the ADC's high alert limit to power up as 0x0FFC, but on real boards it's 0x0FFF. The sketch handles this. If the sensor answers on the bus, it prints a note and uses it anyway.

## Each bake

1. Power the board on in open air. Wait for **Ready for the dough**.
2. Put the sensors over the dough straight away.
3. You'll get **Tracking started**, **Bake type** at 2½ hours, then 25%, 50%, **Time to shape** (75%) and **Overproof warning** (100%).

## Serial Monitor commands

| Command | What it does |
|---|---|
| `cal` | Re-measure the clean-air baseline (sensors warm and in clean air) |
| `new` | Forget the current bake and wait for the next dough |
| `dump` | Print `log.csv`. Copy it into a file to run `replay_log.py` on it (or download the Google Sheet as CSV) |

## Boards

The sketch uses the board definition's default I2C pins (`Wire.begin()`), which on SparkFun Thing Plus boards is the Qwiic connector, and its RGB LED (`RGB_BUILTIN`) if it has one. Boards without an RGB LED just run without status colours. It needs an ESP32 (Wi-Fi, HTTPS and the LittleFS filesystem).

On the ESP32 WROOM Thing Plus C, the BOOT button (GPIO 0) also switches the Qwiic power, so pressing it mid-bake turns the sensors off for a moment.

## Differences from the MicroPython version

- The clean-air baseline is saved in `/r0.txt`, and the detector's progress in `/ferment.bin` (MicroPython: `/r0.json`, `/ferment.json`).
- Recalibrating and clearing a bake are Serial Monitor commands instead of REPL calls.
- No crash text is saved. The "Warming up" notification still says why the board restarted (power-on, crash, brownout and so on).
