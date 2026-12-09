# main.py - sourdough gas logger: GM-502B (VOC) + GM-302B (ethanol) on a Thing Plus ESP32-C5
#
# Every INTERVAL_S: average SAMPLES reads per sensor -> append to /log.csv on flash -> batch-POST
# to a Google Sheet. Rows that fail to upload are kept (up to MAX_PENDING) and retried.
# Each reading also goes through ferment.Detector, which sends ntfy notifications when the
# fermentation turns and when it's time to shape (see ferment.py for the maths).
#
# I2C comes from SparkFun's qwiic_i2c package (default bus = Qwiic connector on SparkFun's
# MicroPython build), so no pins are hard-coded here.
#
# Clean-air baseline (R0) is stored in /r0.json so a reboot doesn't need a recal.
# To recalibrate: with the sensors warm and in clean room air, Ctrl-C at the REPL and run:
#     import main; main.calibrate()
# or delete /r0.json and reset - it recalibrates automatically after warm-up.
#
# The detector's progress is stored in /ferment.json, so a reboot mid-bulk carries on where it
# left off (needs NTP time). To start over by hand: delete /ferment.json and reset. Moving the
# sensors back into room air for ~10 min also re-arms it for the next bake.
#
# Onboard RGB status LED (NeoPixel) - the separate red LED that's always on is the board's power LED:
#   amber            warming up
#   blue             calibrating (waits for readings to settle, then measures clean air)
#   3 green blinks   calibration done and saved
#   short green      a reading was taken (once a minute)
#   cyan             uploading to the Sheet / connecting to Wi-Fi
#   magenta          last upload failed (rows are still logged to flash); clears on the next good upload
#   off              idle, all good
# Colors look wrong? Run  import main; main.led_test()  and set LED_SWAP_RG = True in config.py.

import time, json, os, gc
import socket
import network
import neopixel
from machine import Pin
import qwiic_i2c
import config
import ferment
from qwiic_gmx02b import QwiicGMX02B

try:
    import requests
except ImportError:
    import urequests as requests

R0_FILE = "/r0.json"
LOG_FILE = "/log.csv"
FERMENT_FILE = "/ferment.json"
LOG_MAX_BYTES = 512 * 1024
MAX_PENDING = 300

HEADER = ["time_utc", "uptime_s",
          "voc_raw", "voc_v", "voc_rs_ohm", "voc_resp",
          "eth_raw", "eth_v", "eth_rs_ohm", "eth_resp"]

# ---------------------------------------------------------------- hardware
i2c = qwiic_i2c.get_i2c_driver()
print("I2C devices:", [hex(a) for a in i2c.scan()])

voc = QwiicGMX02B("GM-502B", i2c_driver=i2c)   # 0x55
eth = QwiicGMX02B("GM-302B", i2c_driver=i2c)   # 0x52
SENSORS = (voc, eth)
for s in SENSORS:
    if not s.begin():
        raise OSError("%s (%s) not found at 0x%02X" % (s.part, s.target_gas, s.address))
    if not s.probe_adc():
        print("WARNING: %s at 0x%02X answered, but its registers don't match an ADC101C021:"
              % (s.part, s.address))
        s.probe_adc(verbose=True)


# Onboard WS2812, by the pin name SparkFun's firmware defines for this board
try:
    led = neopixel.NeoPixel(Pin("NEOPIXEL"), 1)
    # neopixel assumes WS2812 byte order G,R,B (ORDER = (1, 0, 2, 3)). If this board's LED takes
    # R,G,B instead, red and green come out swapped - use neopixel's own ORDER setting to fix it.
    if getattr(config, "LED_SWAP_RG", False):
        led.ORDER = (0, 1, 2, 3)
except (ValueError, TypeError):
    led = None
    print("No NEOPIXEL pin on this board - LED status disabled")


def status(r, g, b):
    if led:
        led[0] = (r, g, b)
        led.write()


AMBER, BLUE, GREEN, CYAN, MAGENTA, OFF = (40, 20, 0), (0, 0, 40), (0, 30, 0), (0, 25, 25), (35, 0, 35), (0, 0, 0)
RED = (40, 0, 0)


def led_test():
    """Shows each color for 2 s and prints its name, so you can check the LED's color order."""
    for name, c in (("RED", RED), ("GREEN", GREEN), ("BLUE", BLUE), ("AMBER", AMBER),
                    ("CYAN", CYAN), ("MAGENTA", MAGENTA)):
        print(name)
        status(*c)
        time.sleep(2)
    status(*OFF)


# ---------------------------------------------------------------- network / time
wlan = network.WLAN(network.STA_IF)


def wifi_up(timeout_s=20):
    if not config.WIFI_SSID:
        return False
    wlan.active(True)
    if wlan.isconnected():
        return True
    wlan.connect(config.WIFI_SSID, config.WIFI_PASS)
    t0 = time.ticks_ms()
    while not wlan.isconnected():
        if time.ticks_diff(time.ticks_ms(), t0) > timeout_s * 1000:
            print("Wi-Fi: timeout")
            return False
        time.sleep_ms(250)
    print("Wi-Fi:", wlan.ifconfig()[0])
    return True


_time_ok = False


def sync_time():
    global _time_ok
    try:
        import ntptime
        ntptime.settime()   # sets RTC to UTC
        _time_ok = True
        print("NTP ok:", iso_now())
    except Exception as e:
        print("NTP failed:", e)


def iso_now():
    if not _time_ok:
        return ""
    t = time.gmtime()
    return "%04d-%02d-%02dT%02d:%02d:%02dZ" % t[:6]


# ---------------------------------------------------------------- R0 persistence
def load_r0():
    try:
        with open(R0_FILE) as f:
            d = json.load(f)
        voc.r0 = d["voc"]
        eth.r0 = d["eth"]
        print("Loaded R0: voc=%.0f eth=%.0f ohm" % (voc.r0, eth.r0))
        return True
    except (OSError, ValueError, KeyError):
        return False


def blink(color, times=3, on_ms=250, off_ms=250):
    for _ in range(times):
        status(*color)
        time.sleep_ms(on_ms)
        status(*OFF)
        time.sleep_ms(off_ms)


def wait_until_stable(window=4, tolerance=3, interval_s=15, timeout_s=1800):
    """Wait until each sensor's raw reading varies by <= tolerance counts over the last
    `window` readings (taken interval_s apart). Gives up after timeout_s. Returns True if stable."""
    hist = {s: [] for s in SENSORS}
    t0 = time.ticks_ms()
    while True:
        spans = []
        for s in SENSORS:
            h = hist[s]
            h.append(s.read_avg(8, 10))
            if len(h) > window:
                h.pop(0)
            spans.append(max(h) - min(h) if len(h) == window else None)
        print("  settling: " + ", ".join(
            "%s=%.0f (spread %s)" % (s.target_gas, hist[s][-1], "-" if sp is None else "%.1f" % sp)
            for s, sp in zip(SENSORS, spans)))
        if all(sp is not None and sp <= tolerance for sp in spans):
            return True
        if time.ticks_diff(time.ticks_ms(), t0) > timeout_s * 1000:
            print("  not fully stable after %d s - calibrating anyway" % timeout_s)
            return False
        time.sleep(interval_s)


def calibrate(samples=32, wait=True):
    """Run in CLEAN air with warm sensors. Waits for readings to settle, then saves R0.
    LED: blue while working, 3 green blinks when done."""
    status(*BLUE)
    print("Calibrating - keep the sensors in clean air until the LED blinks green...")
    if wait:
        wait_until_stable()
    for s in SENSORS:
        s.calibrate_clean_air(samples, 50)
    with open(R0_FILE, "w") as f:
        json.dump({"voc": voc.r0, "eth": eth.r0}, f)
    print("CALIBRATION DONE - saved R0: voc=%.0f eth=%.0f ohm" % (voc.r0, eth.r0))
    blink(GREEN)


# ---------------------------------------------------------------- logging
def fmt(x, nd=3):
    return "" if x is None else round(x, nd)


def take_row():
    row = [iso_now(), time.ticks_ms() // 1000]
    for s in SENSORS:
        c = s.read_avg(config.SAMPLES, 10)
        rs = s.resistance(c)
        row += [fmt(c, 1), fmt(s.voltage(c), 4), fmt(rs, 0), fmt(s.response(c), 3)]
    return row


def append_csv(row):
    try:
        if os.stat(LOG_FILE)[6] > LOG_MAX_BYTES:
            try:
                os.remove(LOG_FILE + ".old")
            except OSError:
                pass
            os.rename(LOG_FILE, LOG_FILE + ".old")
    except OSError:
        pass
    new = LOG_FILE not in ["/" + n for n in os.listdir("/")]
    with open(LOG_FILE, "a") as f:
        if new:
            f.write(",".join(HEADER) + "\n")
        f.write(",".join(str(v) for v in row) + "\n")


def _write_all(s, data):
    """TLS socket writes can be partial on MicroPython - keep going until it's all sent."""
    mv = memoryview(data)
    while mv:
        n = s.write(mv)
        if n is None:          # would block; try again
            time.sleep_ms(10)
            continue
        mv = mv[n:]


def _post_no_redirect(url, body, timeout_s=20):
    """HTTPS POST that returns (status, location, text) WITHOUT following redirects.

    Apps Script answers a POST with a 302 to script.googleusercontent.com, where the reply lives.
    MicroPython's requests follows that 302 as a GET but re-sends the POST's Content-Length/Type
    headers with no body, and Google rejects it with 400. So we follow the redirect ourselves.
    """
    import tls
    _, _, host, path = url.split("/", 3)
    port = 443
    if ":" in host:
        host, port = host.split(":", 1)
        port = int(port)
    ai = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)[0]
    s = socket.socket(ai[0], socket.SOCK_STREAM, ai[2])
    s.settimeout(timeout_s)
    try:
        s.connect(ai[-1])
        ctx = tls.SSLContext(tls.PROTOCOL_TLS_CLIENT)
        ctx.verify_mode = tls.CERT_NONE        # same as micropython-lib requests
        s = ctx.wrap_socket(s, server_hostname=host)
        data = body.encode() if isinstance(body, str) else body
        _write_all(s, ("POST /%s HTTP/1.1\r\nHost: %s\r\nContent-Type: application/json\r\n"
                       "Content-Length: %d\r\nConnection: close\r\n\r\n" % (path, host, len(data))).encode())
        _write_all(s, data)
        status = int(s.readline().split(None, 2)[1])
        location = None
        while True:
            line = s.readline()
            if not line or line == b"\r\n":
                break
            if line.lower().startswith(b"location:"):
                location = line[9:].strip().decode()
        text = "" if location else s.read(512).decode()
        return status, location, text
    finally:
        s.close()


def upload(rows):
    if not config.SHEETS_URL or not rows:
        return False
    if not wifi_up():
        return False
    try:
        body = json.dumps({"token": config.SHEETS_TOKEN, "header": HEADER, "rows": rows})
        status, location, text = _post_no_redirect(config.SHEETS_URL, body)
        if status in (301, 302, 303) and location:
            r = requests.get(location)        # clean GET: no stale body headers
            try:
                status, text = r.status_code, r.text
            finally:
                r.close()
        ok = status == 200 and text.startswith("ok")
        if not ok:
            print("Upload rejected:", status, text[:160])
            print("  sent %d bytes, %d rows, token is %d chars" % (len(body), len(rows), len(config.SHEETS_TOKEN)))
        return ok
    except Exception as e:
        print("Upload error:", e)
        return False
    finally:
        gc.collect()


# ---------------------------------------------------------------- ntfy notifications
_notify_queue = []          # (title, message, priority, tags) waiting to be sent
NOTIFY_MAX_TRIES = 30       # one try per reading, so ~30 min of retries


def notify(title, message, priority=3, tags=""):
    """Queue an ntfy notification. It's sent from the main loop, and retried if Wi-Fi is down."""
    print("NOTIFY:", title, "-", message)
    if getattr(config, "NTFY_TOPIC", ""):
        _notify_queue.append([title, message, priority, tags, 0])


def _send_ntfy(title, message, priority, tags):
    url = getattr(config, "NTFY_SERVER", "https://ntfy.sh").rstrip("/") + "/" + config.NTFY_TOPIC
    headers = {"Title": title, "Priority": str(priority)}   # header values must be plain ASCII
    if tags:
        headers["Tags"] = tags                                # ntfy turns tag names into emoji
    r = requests.post(url, data=message.encode(), headers=headers)
    try:
        return r.status_code == 200
    finally:
        r.close()


def flush_notifications():
    while _notify_queue:
        n = _notify_queue[0]
        ok = False
        if wifi_up():
            try:
                ok = _send_ntfy(n[0], n[1], n[2], n[3])
            except Exception as e:
                print("ntfy error:", e)
            finally:
                gc.collect()
        if ok:
            _notify_queue.pop(0)
            continue
        n[4] += 1
        if n[4] >= NOTIFY_MAX_TRIES:
            print("ntfy: giving up on", n[0])
            _notify_queue.pop(0)
            continue
        return                       # try again after the next reading


# ---------------------------------------------------------------- fermentation detector
_use_rtc = False     # True: detector clock = NTP time (survives reboots). False: uptime.
detector = None


def detector_settings():
    keys = ("DOUGH_JUMP", "AIR_MIN", "MAX_GAP_MIN", "SETTLE_MIN", "BASELINE_N", "SMOOTH_N",
            "SUSTAIN_N", "RISE_CAL", "ALERT_RISES", "SHAPE_RISE", "CLASSIFY_MIN", "COLD_RATIO_PCT",
            "RISE_CAL_COLD", "READY_N", "READY_PCT", "AIR_KEEP", "NOT_READY_MIN", "AIR_RISE")
    return {k: getattr(config, k) for k in keys if hasattr(config, k)}


def now_s():
    return time.time() if _use_rtc else time.ticks_ms() // 1000


def load_detector():
    global detector
    state = None
    if _use_rtc:                      # saved times only mean something with a real clock
        try:
            with open(FERMENT_FILE) as f:
                state = json.load(f)
            print("Detector resumed: stage", state.get("stage"))
        except (OSError, ValueError):
            pass
    detector = ferment.Detector(detector_settings(), state)


def save_detector():
    if not _use_rtc:
        return
    try:
        with open(FERMENT_FILE, "w") as f:
            json.dump(detector.state(), f)
    except OSError as e:
        print("Couldn't save detector state:", e)


BAKE_TYPE = {"warm": "yeast-led (warm)", "cold": "bacteria-led (cold)"}


def handle_events(events, t):
    for ev, info in events:
        if ev == "ready":
            notify("Ready for the dough", "Room-air readings are steady. Put the sensor wrap on the "
                   "dough now.", 3, "white_check_mark")
        elif ev == "not_ready":
            if info.get("rising"):
                msg = ("The 'room air' readings have climbed since start-up, so the sensors seem to be "
                       "near dough or starter. Move them into open air until 'Ready' comes through.")
            else:
                msg = "Room-air readings still haven't settled. Waiting before watching for the dough."
            notify("Not ready yet", msg, 3, "warning")
        elif ev == "dough":
            notify("Tracking started", "Sensors are over the dough. Baseline in %d min." % (
                detector.settle_min + detector.baseline_n * config.INTERVAL_S // 60), 2, "bread")
        elif ev == "baseline":
            print("Baseline set: voc %.3f eth %.3f" % (info["voc"], info["eth"]))
        elif ev == "mode":
            if info["mode"] == "cold":
                msg = ("VOC is outgrowing ethanol (VOC/ethanol %+.1f%%): bacteria-led, like a cold bake. "
                       "Estimating rise from ethanol alone." % info["ratio_pct"])
            else:
                msg = ("VOC and ethanol are rising together (VOC/ethanol %+.1f%%): yeast-led, like a "
                       "warm bake. Estimating rise from both sensors." % info["ratio_pct"])
            notify("Bake type: " + BAKE_TYPE[info["mode"]], msg, 2, "mag")
        elif ev == "level":
            msg = "Dough at about %d%% rise (%s, gas +%.1f%%, %.1f h in)." % (
                info["rise"], BAKE_TYPE[info["mode"]], info["growth"], info["hours"])
            if info["shape"]:
                notify("Time to shape", msg + " Take it out and shape.", 5, "bread,alarm_clock")
            elif info["over"]:
                notify("Overproof warning", msg + " Shape now if you haven't.", 4, "warning")
            else:
                notify("%d%% rise" % info["rise"], msg, 3, "chart_with_upwards_trend")
        elif ev == "rearmed":
            print("Detector re-armed: ready for the next bake")


# ---------------------------------------------------------------- main
def reset_reason():
    """Why the board last started, e.g. 'power-on', 'brownout', 'crash/watchdog'."""
    try:
        import machine
        cause = machine.reset_cause()
        names = {}
        for attr, label in (("PWRON_RESET", "power-on"), ("HARD_RESET", "reset button or crash"),
                            ("WDT_RESET", "crash/watchdog"), ("DEEPSLEEP_RESET", "wake from sleep"),
                            ("SOFT_RESET", "soft reset (from a computer)"), ("BROWNOUT_RESET", "brownout (power dipped)")):
            if hasattr(machine, attr):
                names[getattr(machine, attr)] = label
        return names.get(cause, "code %s" % cause)
    except Exception:
        return "unknown"


CRASH_FILE = "/crash.txt"


def last_crash():
    """Text saved by the previous run if it stopped on an error (then cleared)."""
    try:
        with open(CRASH_FILE) as f:
            txt = f.read()
        os.remove(CRASH_FILE)
        return txt.strip()
    except OSError:
        return ""


def run():
    global _use_rtc
    status(*AMBER)
    if wifi_up():
        sync_time()
    _use_rtc = _time_ok
    load_detector()

    why = reset_reason()
    crash = last_crash()
    print("Started after:", why, ("| last run stopped on: " + crash) if crash else "")
    notify("Warming up", "Sensor heaters warming for %d min. Recording starts after that. (Started after: %s%s)" % (
        (config.WARMUP_S + 59) // 60, why, "; last run stopped on: " + crash[-200:] if crash else ""), 2, "hourglass")
    flush_notifications()
    print("Warming heaters for %d s..." % config.WARMUP_S)
    t0 = time.ticks_ms()
    while time.ticks_diff(time.ticks_ms(), t0) < config.WARMUP_S * 1000:
        print("  warmup raw: voc=%d eth=%d" % (voc.read_raw(), eth.read_raw()))
        time.sleep(15)

    calibrated_now = False
    if not load_r0():
        print("Calibrating now (make sure sensors are in clean air!)")
        calibrate()
        calibrated_now = True

    # Starting up in room air means a new bake, whatever progress was saved from the last one.
    try:
        if detector.boot_check(eth.response(eth.read_avg(config.SAMPLES, 10))):
            print("Started up in room air: detector reset for a new bake")
            save_detector()
    except Exception as e:
        print("Boot check error:", e)

    msg = "Logging every %d s." % config.INTERVAL_S
    if calibrated_now:
        msg = "Clean-air baseline saved. " + msg
    if detector.stage != ferment.WAIT_DOUGH:
        msg += " Picking up the bake in progress (%s)." % detector.stage.replace("_", " ")
    notify("Recording started", msg, 2, "white_check_mark")
    flush_notifications()

    pending = []
    failing = False
    next_t = time.ticks_ms()
    while True:
        row = take_row()
        print(row)
        append_csv(row)
        blink(GREEN, times=1, on_ms=300, off_ms=0)   # short green = reading taken

        # fermentation detector (row[5] = voc_resp, row[9] = eth_resp)
        try:
            t = now_s()
            handle_events(detector.update(t, row[5] or None, row[9] or None), t)
            save_detector()
        except Exception as e:
            print("Detector error:", e)
        flush_notifications()

        pending.append(row)
        if len(pending) > MAX_PENDING:
            pending = pending[-MAX_PENDING:]

        if not config.SHEETS_URL:
            pending = []                     # flash-only logging
        elif len(pending) >= config.BATCH:
            status(*CYAN)                    # uploading (includes Wi-Fi connect)
            if not _time_ok and wlan.isconnected():
                sync_time()
            failing = not upload(pending)
            if failing:
                print("Upload failed - %d rows queued (still logged to flash)" % len(pending))
            else:
                pending = []
        status(*(MAGENTA if failing else OFF))   # magenta stays on until an upload succeeds
        next_t = time.ticks_add(next_t, config.INTERVAL_S * 1000)
        wait = time.ticks_diff(next_t, time.ticks_ms())
        if wait > 0:
            time.sleep_ms(wait)
        else:
            next_t = time.ticks_ms()


if __name__ == "__main__":
    try:
        run()
    except KeyboardInterrupt:
        raise                          # Ctrl-C at the REPL: stop quietly
    except Exception as e:
        # save the error so the next start-up can report it, then show it here too
        import sys, io
        buf = io.StringIO()
        sys.print_exception(e, buf)
        try:
            with open(CRASH_FILE, "w") as f:
                f.write(buf.getvalue())
        except OSError:
            pass
        try:
            notify("Logger stopped", "Error: %r" % (e,), 4, "warning")
            flush_notifications()
        except Exception:
            pass
        raise
