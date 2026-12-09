# Sourdough Gas Analyzer

"Smells" your sourdough during bulk fermentation and sends a notification to your phone when it's time to shape.

Two Qwiic MOS gas sensors sit in the headspace above the dough: a GM-502B (VOC) and a GM-302B (ethanol). An ESP32 Thing Plus logs their readings to its flash and to a Google Sheet. A fermentation detector estimates how far the dough has risen from how much the gas has grown, and sends phone notifications through [ntfy](https://ntfy.sh) as the dough moves through bulk.

There are two versions with the same features, the same notifications and the same log format. Pick whichever you prefer:

- **MicroPython** (`micropython/`): runs on SparkFun's MicroPython build for the Thing Plus ESP32-C5.
- **Arduino** (`arduino/SourdoughGasAnalyzer/`): runs on any ESP32 board with a Qwiic connector (Thing Plus ESP32-C5, ESP32 WROOM Thing Plus C, ESP32-C6 Thing Plus and so on).

📝 **Blog post:** _link_  
🎥 **Video:** _link_

## Hardware

- [SparkFun Thing Plus - ESP32-C5](_link_), or another ESP32 Thing Plus for the Arduino version
- [SparkFun Qwiic GM-502B VOC sensor](_link_)
- [SparkFun Qwiic GM-302B ethanol sensor](_link_)
- Qwiic cables
- A container for the dough, covered with plastic wrap with holes cut for the sensors

## How it works

During bulk, yeast make carbon dioxide and ethanol, and the bacteria in the starter add acids and other volatile compounds. Both sensors read higher as these build up in the container.

The detector never uses time, only how much the gas has grown, so a warm kitchen or a lively starter just gets there sooner:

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

## Repository layout

| Path | What it is |
|---|---|
| `micropython/main.py` | Main loop: warm-up, clean-air calibration, logging to `/log.csv`, Google Sheets upload, ntfy notifications |
| `micropython/ferment.py` | The fermentation detector. Plain Python, so it also runs on a PC |
| `micropython/qwiic_gmx02b.py` | MicroPython driver for the SparkFun Qwiic GM-x02B gas sensor family |
| `micropython/config_example.py` | All settings. Copy it to `config.py` |
| `micropython/replay_log.py` | PC tool: replays a saved log (from either version) through the detector, for tuning and calibration |
| `arduino/SourdoughGasAnalyzer/` | The Arduino sketch: `SourdoughGasAnalyzer.ino`, the detector (`Ferment.h`/`.cpp`), `Sensors.h` and `config_example.h` |
| `Code.gs` | Google Apps Script that receives readings into a Google Sheet (used by both versions) |

## Quick start: MicroPython

These steps use [Thonny](https://thonny.org); PyCharm with the MicroPython Tools plugin works the same way.

1. Connect, configure the interpreter to your board, and pick its port.
3. Download the `qwiic_i2c` folder from [sparkfun/qwiic_i2c_py](https://github.com/sparkfun/qwiic_i2c_py) and upload the whole folder to the board.
4. Set up the Google Sheet (below) and, optionally, an ntfy topic on your phone.
5. Copy `config_example.py` to `config.py` and fill in your settings.
6. Upload `main.py`, `ferment.py`, `qwiic_gmx02b.py` and `config.py` to the board: in Thonny's **Files** pane, select them, right-click and choose **Upload to /**.
7. Press the board's **RESET** button. `main.py` starts by itself at every power-up, and its messages show in Thonny's Shell.
8. On the first-ever start-up, leave the sensors in **clean room air** until the LED blinks green 3 times. That saves the clean-air baseline.

Full details: [micropython/README.md](micropython/README.md).

## Quick start: Arduino

1. In the Arduino IDE, install the **esp32** boards package by Espressif (Boards Manager) and the **SparkFun Qwiic Gas Sensor GM-X02B** library (Library Manager). Say yes when the library offers to install the SparkFun Toolkit.
2. Select your board in **Tools > Board** (e.g. **SparkFun ESP32-C5 Thing Plus** or **SparkFun ESP32 Thing Plus C**). The sketch uses that board's Qwiic pins and RGB LED.
3. Set **Tools > Partition Scheme** to **No OTA (2MB APP/2MB SPIFFS)** or **Huge APP**. The sketch is too big for some default partitions.
4. Set up the Google Sheet (below) and, optionally, an ntfy topic on your phone.
5. Copy `config_example.h` to `config.h` and fill in your settings, then upload.
6. On the first-ever start-up, leave the sensors in **clean room air** until the LED blinks green 3 times.

In the Serial Monitor (115200 baud), type `cal` to recalibrate, `new` to start a fresh bake, or `dump` to print the log.

Full details: [arduino/SourdoughGasAnalyzer/README.md](arduino/SourdoughGasAnalyzer/README.md).

## Google Sheets logging (optional)

1. Create a Google Sheet, open **Extensions > Apps Script**, and paste in `Code.gs`.
2. Change `TOKEN` to a secret of your own, and put the same value in `SHEETS_TOKEN` in your config.
3. Choose **Deploy > New deployment > Web app**, with **Execute as: Me** and **Who has access: Anyone**.
4. Copy the web-app URL (ends in `/exec`) into `SHEETS_URL` in your config.

Leave `SHEETS_URL` empty to log to the board's flash only.

## Phone notifications (optional)

Install the [ntfy](https://ntfy.sh) app, subscribe to a topic, and put the same name in `NTFY_TOPIC` in your config. Topics on ntfy.sh are public: anyone who knows the name can read them, so use a long random one.

## Each bake

1. Power the board on in open air and wait for **Ready for the dough**.
2. Put the sensors over the dough as soon as it goes in the container. The baseline is taken from the start of bulk.
3. Shape when **Time to shape** comes through.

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
