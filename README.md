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

During bulk, yeast make carbon dioxide and ethanol, and the bacteria in the starter add acids and other volatile compounds. Both sensors read higher as these build up in the container.

The detector never uses time, only how much the gas has grown:

1. **Baseline.** When the sensors go over the dough, it waits 30 minutes for the container to fill, then records the dough's starting level. Everything after that is a percentage of this baseline, so the room, the day and the sensor calibration cancel out.
2. **Bake type.** 2½ hours in, it compares how fast VOC is growing against ethanol. If VOC is pulling ahead (bacteria-led, typical of a cold bake), it estimates rise from ethanol alone. Otherwise (yeast-led, warm) it uses both sensors.
3. **Rise estimate.** A small calibration table from past bakes converts gas growth into estimated rise %. Each level has to hold for 5 minutes before it alerts.

| Notification | Meaning |
|---|---|
| Warming up / Recording started | The board is on and the heaters are ready |
| Ready for the dough | Room-air readings are steady: put the sensors on now |
| Tracking started | The sensors are over the dough |
| Bake type: warm / cold | Which estimate it's using (2½ hours in) |
| 25% rise, 50% rise | Progress |
| **Time to shape** | Estimated rise reached 75% |
| Overproof warning | Estimated rise reached 100% |

The calibration is tied to your container and recipe. Log a bake, run `replay_log.py` on the log, and add a point to the table. Each bake makes it more accurate.
## Files

| File | What it does |
|---|---|
| `main.py` | Main loop: warms up the sensors, calibrates on first boot, averages readings, logs to `/log.csv`, uploads to Google Sheets, and sends notifications |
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
5. On first boot, leave the sensors in **clean room air** until the LED blinks green 3 times (baseline calibration). After that, power on in open air at every bake, wait for the **Ready for the dough** notification, then place the sensors over the dough right away.

See [SETUP.md](SETUP.md) for full setup, calibration and detector details.

## Notes

- These are heated MOS sensors. New sensors need 24–48 hours of powered burn-in, and a few minutes of warm-up at every power-on.
- Readings are relative, not ppm.
- Use the same container every bake. The rise calibration is tied to it.
- Put the sensors on as soon as the dough goes in the container. The baseline is taken from the start of bulk.
- ntfy.sh topics are public. Anyone who knows the name can read them, so use a long random topic.

## License
This project is _**open source**_! 

Various bits of the code have different licenses applied. Anything SparkFun wrote is beerware; if you see me (or any other SparkFun employee) at the local, and you've found our code helpful, please buy us a round!

Please use, reuse, and modify these files as you see fit. Please maintain attribution to SparkFun Electronics and release anything derivative under the same license.

Distributed as-is; no warranty is given.

- Your friends at SparkFun.
