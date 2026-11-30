# Sourdough Gas Analyzer

"Smells" your sourdough during bulk fermentation and sends a notification to your phone when it's time to shape.

A SparkFun Thing Plus ESP32-C5 reads two Qwiic MOS gas sensors held in the headspace above the dough: a GM-502B (VOC) and a GM-302B (ethanol). Readings are logged to the board and a Google Sheet. A fermentation detector watches how the two gases change over time and sends phone notifications through [ntfy](https://ntfy.sh) as the dough moves through bulk.

📝 **Blog post:** _link_  
🎥 **Video:** _link_

## Hardware

- [SparkFun Thing Plus - ESP32-C5](_link_)
- [SparkFun Qwiic GM-502B VOC sensor](_link_)
- [SparkFun Qwiic GM-302B ethanol sensor](_link_)
- Qwiic cables and a container with a lid that leaves room for the sensors above the dough

## How it works

During bulk, yeast make mostly ethanol at first. Later the bacteria's acids and esters catch up. The detector tracks the **ratio of the VOC reading to the ethanol reading**. The ratio falls, reaches a low point (the "turn"), then climbs. How far it has climbed above that low tells you roughly how much the dough has risen. It doesn't depend on time, so a warm kitchen or a lively starter just gets there sooner.

| Notification | Meaning |
|---|---|
| Tracking started | The sensors are over the dough |
| Past the turn | The ratio has bottomed out and is climbing |
| **Time to shape** | Estimated rise reached the target (75% by default) |
| Overproof warning | Estimated rise reached 100% |

The rise estimate comes from calibration points recorded on past bakes. Each bake you log and replay makes it more accurate.

## Files

| File | What it does |
|---|---|
| `main.py` | Main loop: warms up the sensors, calibrates clean-air baselines, averages readings, logs to `/log.csv`, uploads to Google Sheets, and sends notifications |
| `ferment.py` | The fermentation detector. Plain Python, so it also runs on a PC |
| `qwiic_gmx02b.py` | MicroPython driver for the SparkFun Qwiic GM-x02B gas sensor family |
| `config_example.py` | All settings: Wi-Fi, Sheets URL, ntfy topic, detector thresholds and calibration. Copy it to `config.py` |
| `Code.gs` | Google Apps Script that receives readings into a Google Sheet |
| `replay_log.py` | Runs a saved log through the detector on your PC, for tuning settings and adding calibration points |

## Quick start

1. Flash SparkFun's MicroPython build for the Thing Plus ESP32-C5 ([releases](https://github.com/sparkfun/micropython/releases)) and install the I2C package:
   `mpremote mip install github:sparkfun/qwiic_i2c_py`
2. Paste `Code.gs` into a Google Sheet's Apps Script and deploy it as a web app. Subscribe to an ntfy topic on your phone (optional).
3. Copy `config_example.py` to `config.py` and fill in your settings.
4. Copy the files to the board and reset:
   `mpremote cp qwiic_gmx02b.py ferment.py config.py main.py :` then `mpremote reset`
5. On first boot, leave the sensors in **clean room air** until the LED blinks green 3 times (baseline calibration). Then place them over your dough.

See [SETUP.md](SETUP.md) for full setup, calibration and detector details.

## Notes

- These are heated MOS sensors. New sensors need 24–48 hours of powered burn-in, and a few minutes of warm-up at every power-on.
- Readings are relative, not ppm.
- Use the same container every bake. The rise calibration is tied to it.

## License
This project is _**open source**_! 

Various bits of the code have different licenses applied. Anything SparkFun wrote is beerware; if you see me (or any other SparkFun employee) at the local, and you've found our code helpful, please buy us a round!

Please use, reuse, and modify these files as you see fit. Please maintain attribution to SparkFun Electronics and release anything derivative under the same license.

Distributed as-is; no warranty is given.

- Your friends at SparkFun.
