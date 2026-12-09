# qwiic_gmx02b.py - Python driver for the SparkFun Qwiic MEMS gas sensors (Winsen GM-x02B family)
#
# Port of the register-level behavior of sparkfun/SparkFun_GM-X02B_Arduino_Library (MIT).
# Each board is a GM-x02B heated metal-oxide element in series with a load resistor (RL), read by a
# TI ADC101C021 10-bit I2C ADC. No microcontroller on the board, so this is all simple register I/O.
#
#   Rs  = RL * (1024 - counts) / counts          (supply voltage cancels out)
#   response = R0 / Rs  (R0 = clean-air Rs)       ~1.0 in clean air, rises with target gas
#                                                (GM-102B is inverted: Rs / R0)
#
# Usage:
#   from qwiic_gmx02b import QwiicGMX02B
#   voc = QwiicGMX02B("GM-502B")       # default address 0x55
#   eth = QwiicGMX02B("GM-302B")       # default address 0x52
#   if not voc.begin(): print("VOC sensor not found")
#   print(voc.read_raw(), voc.resistance(), voc.voltage())

import time
import qwiic_i2c

try:
    from micropython import const
except ImportError:          # CPython (Linux / Raspberry Pi)
    def const(x):
        return x

try:
    _sleep_ms = time.sleep_ms
except AttributeError:
    def _sleep_ms(ms):
        time.sleep(ms / 1000)

_DEFAULT_NAME = "Qwiic GM-x02B Gas Sensor"
# ADC101C021 address options (set by the ADR jumpers); each part ships on its own default
_AVAILABLE_I2C_ADDRESS = [0x50, 0x51, 0x52, 0x54, 0x55, 0x56, 0x58, 0x59, 0x5A]

# ADC101C021 registers
_REG_CONV = const(0x00)       # conversion result (16-bit, RO)
_REG_ALERT_STATUS = const(0x01)
_REG_CONFIG = const(0x02)
_REG_LOW_LIMIT = const(0x03)
_REG_HIGH_LIMIT = const(0x04)
_REG_HYST = const(0x05)
_REG_LOWEST = const(0x06)
_REG_HIGHEST = const(0x07)

_VALUE_SHIFT = const(2)       # 10-bit value lives in bits 11:2
_VALUE_MASK = const(0x03FF)
_ALERT_FLAG = const(0x8000)
_RESERVED_MASK = const(0xF003)    # conversion-type registers: D15:D12 and D1:D0 read 0
_LIMIT_RESERVED_MASK = const(0xF000)  # alert limits/hysteresis: D1:D0 can read 1 (high limit powers up 0x0FFF)
_FULL_SCALE = const(1024)
_MAX_COUNTS = const(1023)

_STATUS_UNDER = const(0x01)
_STATUS_OVER = const(0x02)

_CFG_CYCLE_MASK = const(0xE0)
_CFG_CYCLE_SHIFT = const(5)
_CFG_ALERT_HOLD = const(0x10)
_CFG_ALERT_FLAG_EN = const(0x08)
_CFG_ALERT_PIN_EN = const(0x04)
_CFG_RESERVED = const(0x02)
_CFG_POLARITY = const(0x01)

# Automatic conversion cycle times (config D7:5). 0 = normal mode (convert on each read).
CYCLE_DISABLED = const(0)
CYCLE_32 = const(1)     # ~27 ksps
CYCLE_64 = const(2)
CYCLE_128 = const(3)
CYCLE_256 = const(4)
CYCLE_512 = const(5)
CYCLE_1024 = const(6)
CYCLE_2048 = const(7)   # ~0.4 ksps

# part: (default_addr, rs_rises_with_gas, RL_ohm, target_gas, rated_sensitivity, rated_ppm, range_min, range_max)
PARTS = {
    "GM-102B": (0x50, True, 68100.0, "NO2", 2.0, 2.0, 0.1, 10.0),
    "GM-202B": (0x51, False, 4700.0, "Alcohol/smoke", 3.0, 200.0, 10.0, 1000.0),
    "GM-302B": (0x52, False, 4700.0, "Ethanol", 3.0, 50.0, 1.0, 500.0),
    "GM-402B": (0x54, False, 4700.0, "CH4/propane", 2.0, 5000.0, 1.0, 10000.0),
    "GM-502B": (0x55, False, 4700.0, "VOC", 3.0, 50.0, 1.0, 500.0),
    "GM-512B": (0x56, False, 4700.0, "Breath odor", 2.0, 5.0, 0.5, 50.0),
    "GM-602B": (0x58, False, 4700.0, "H2S", 3.0, 50.0, 0.5, 50.0),
    "GM-702B": (0x59, False, 4700.0, "CO/H2", 3.0, 150.0, 5.0, 5000.0),
    "GM-802B": (0x5A, False, 4700.0, "NH3", 3.0, 50.0, 1.0, 300.0),
}


class QwiicGMX02B(object):
    device_name = _DEFAULT_NAME
    available_addresses = _AVAILABLE_I2C_ADDRESS

    def __init__(self, part, address=None, i2c_driver=None, supply_v=3.3):
        part = part.upper()
        if part not in PARTS:
            raise ValueError("unknown part %s (expected one of %s)" % (part, ", ".join(PARTS)))
        info = PARTS[part]
        if i2c_driver is None:
            i2c_driver = qwiic_i2c.getI2CDriver()   # shared default bus (Qwiic connector)
            if i2c_driver is None:
                raise OSError("Unable to load I2C driver for this platform")
        self._i2c = i2c_driver
        self.part = part
        self.address = info[0] if address is None else address
        self.rs_rises = info[1]
        self.load_ohm = info[2]
        self.target_gas = info[3]
        self.rated_sensitivity = info[4]
        self.rated_ppm = info[5]
        self.range_ppm = (info[6], info[7])
        self.supply_v = supply_v
        self.r0 = 0.0            # clean-air resistance, set by calibrate_clean_air() or directly
        self._curve = None       # (a, b) for ppm = a * response**b, user-fitted
        self.last_counts = 0
        self.last_alert_flag = False

    # ------------------------------------------------------------------ low-level I/O
    def _read8(self, reg):
        return self._i2c.readByte(self.address, reg)

    def _write8(self, reg, val):
        self._i2c.writeByte(self.address, reg, val & 0xFF)

    # 16-bit registers are MSB first; qwiic_i2c's read/writeWord are little-endian, so use blocks
    def _read16(self, reg):
        b = self._i2c.readBlock(self.address, reg, 2)
        return (b[0] << 8) | b[1]

    def _write16(self, reg, val):
        self._i2c.writeBlock(self.address, reg, [(val >> 8) & 0xFF, val & 0xFF])

    def _read_value(self, reg):
        return (self._read16(reg) >> _VALUE_SHIFT) & _VALUE_MASK

    def _write_value(self, reg, counts):
        counts = max(0, min(_MAX_COUNTS, int(counts)))
        self._write16(reg, counts << _VALUE_SHIFT)

    def _update_config(self, mask, value):
        cfg = self._read8(_REG_CONFIG)
        self._write8(_REG_CONFIG, (cfg & ~mask) | (value & mask))

    # ------------------------------------------------------------------ presence
    def is_connected(self):
        """True if a device ACKs at our address (same check as the other SparkFun Qwiic drivers)."""
        return self._i2c.isDeviceConnected(self.address)

    def probe_adc(self, verbose=False):
        """Read-only check that the device's registers look like an ADC101C021.

        Checks bits that always read zero, without writing anything (0x50-0x57 is also the Qwiic
        EEPROM range): D15:D12 of every value register, D1:D0 of the lowest/highest conversion
        registers, and D1 of the config register. D1:D0 of the alert limit registers are NOT
        checked - on real boards the high limit powers up as 0x0FFF, not 0x0FFC (the Arduino
        library's probeADC() assumes 0x0FFC and so rejects these boards).
        Returns True if the signature matches. With verbose=True, prints every register it checks.
        """
        ok = True
        try:
            for reg, mask in ((_REG_LOW_LIMIT, _LIMIT_RESERVED_MASK),
                              (_REG_HIGH_LIMIT, _LIMIT_RESERVED_MASK),
                              (_REG_HYST, _LIMIT_RESERVED_MASK),
                              (_REG_LOWEST, _RESERVED_MASK),
                              (_REG_HIGHEST, _RESERVED_MASK)):
                raw = self._read16(reg)
                bad = raw & mask
                if verbose:
                    print("  reg 0x%02X = 0x%04X%s" % (reg, raw, "  <- reserved bits set" if bad else ""))
                if bad:
                    ok = False
            cfg = self._read8(_REG_CONFIG)
            bad = cfg & _CFG_RESERVED
            if verbose:
                print("  reg 0x02 = 0x%02X%s" % (cfg, "  <- reserved bit set" if bad else ""))
            if bad:
                ok = False
        except OSError as e:
            if verbose:
                print("  read failed:", e)
            return False
        return ok

    connected = property(is_connected)

    def begin(self):
        """Initialize the sensor. Returns True if the board answers at its address."""
        return self.is_connected()

    # ------------------------------------------------------------------ measurement
    def read_raw(self):
        """One conversion, 0..1023. Counts rise with gas (fall on GM-102B)."""
        v = self._read16(_REG_CONV)
        self.last_counts = (v >> _VALUE_SHIFT) & _VALUE_MASK
        self.last_alert_flag = bool(v & _ALERT_FLAG)
        return self.last_counts

    def read_avg(self, samples=8, delay_ms=5):
        """Average several conversions - MOS output is noisy, this is what you want for logging."""
        samples = max(1, samples)
        total = 0
        for i in range(samples):
            total += self.read_raw()
            if delay_ms and i < samples - 1:
                _sleep_ms(delay_ms)
        self.last_counts = total / samples
        return self.last_counts

    def _counts(self, counts):
        return self.last_counts if counts is None else counts

    def voltage(self, counts=None):
        """Voltage across the load resistor."""
        return self._counts(counts) / _FULL_SCALE * self.supply_v

    def resistance(self, counts=None):
        """Sensor resistance Rs in ohms, or None if off scale (0 counts)."""
        c = self._counts(counts)
        if c <= 0:
            return None
        return self.load_ohm * (_FULL_SCALE - c) / c

    def ratio(self, counts=None):
        """Raw Rs/R0 as plotted on the datasheet curves (needs r0)."""
        rs = self.resistance(counts)
        if rs is None or self.r0 <= 0:
            return None
        return rs / self.r0

    def response(self, counts=None):
        """Direction-normalised gas response: ~1.0 in clean air, bigger = more target gas (needs r0)."""
        rs = self.resistance(counts)
        if rs is None or rs <= 0 or self.r0 <= 0:
            return None
        return rs / self.r0 if self.rs_rises else self.r0 / rs

    # ------------------------------------------------------------------ clean-air calibration
    def calibrate_clean_air(self, samples=16, delay_ms=50):
        """Measure R0. Do this in clean (outside-the-jar) air after the heater has warmed up."""
        c = self.read_avg(samples, delay_ms)
        rs = self.resistance(c)
        if rs is None:
            raise ValueError("reading is 0 counts - resistance off scale")
        self.r0 = rs
        return rs

    # ------------------------------------------------------------------ optional ppm curve
    def set_response_curve(self, a, b):
        """ppm = a * response**b. No coefficients ship with the sensor - fit your own."""
        self._curve = (a, b)

    def concentration_ppm(self, counts=None):
        r = self.response(counts)
        if r is None or self._curve is None:
            return None
        return self._curve[0] * (r ** self._curve[1])

    # ------------------------------------------------------------------ conversions
    def voltage_to_counts(self, volts):
        if volts <= 0 or self.supply_v <= 0:
            return 0
        return min(_MAX_COUNTS, int(volts / self.supply_v * _FULL_SCALE + 0.5))

    def resistance_to_counts(self, ohms):
        if ohms <= 0:
            return _MAX_COUNTS
        return min(_MAX_COUNTS, int(_FULL_SCALE * self.load_ohm / (ohms + self.load_ohm) + 0.5))

    def response_to_counts(self, response):
        if self.r0 <= 0 or response <= 0:
            raise ValueError("need r0 and a positive response")
        rs = self.r0 * response if self.rs_rises else self.r0 / response
        return self.resistance_to_counts(rs)

    # ------------------------------------------------------------------ hardware alert / auto-convert
    def set_cycle_time(self, cycle):
        """Enable automatic conversion (needed for hardware alerts and min/max tracking)."""
        self._update_config(_CFG_CYCLE_MASK, (cycle & 0x07) << _CFG_CYCLE_SHIFT)

    def get_cycle_time(self):
        return (self._read8(_REG_CONFIG) & _CFG_CYCLE_MASK) >> _CFG_CYCLE_SHIFT

    def set_alert_low_limit(self, counts):
        self._write_value(_REG_LOW_LIMIT, counts)

    def get_alert_low_limit(self):
        return self._read_value(_REG_LOW_LIMIT)

    def set_alert_high_limit(self, counts):
        self._write_value(_REG_HIGH_LIMIT, counts)

    def get_alert_high_limit(self):
        return self._read_value(_REG_HIGH_LIMIT)

    def set_alert_hysteresis(self, counts):
        self._write_value(_REG_HYST, counts)

    def get_alert_hysteresis(self):
        return self._read_value(_REG_HYST)

    def enable_alert_flag(self, enable=True):
        self._update_config(_CFG_ALERT_FLAG_EN, _CFG_ALERT_FLAG_EN if enable else 0)

    def enable_alert_pin(self, enable=True, active_high=False):
        self._update_config(_CFG_ALERT_PIN_EN | _CFG_POLARITY,
                            (_CFG_ALERT_PIN_EN if enable else 0) | (_CFG_POLARITY if active_high else 0))

    def enable_alert_hold(self, enable=True):
        self._update_config(_CFG_ALERT_HOLD, _CFG_ALERT_HOLD if enable else 0)

    def alert_status(self):
        """Returns (under_range, over_range)."""
        s = self._read8(_REG_ALERT_STATUS)
        return bool(s & _STATUS_UNDER), bool(s & _STATUS_OVER)

    def clear_alert_status(self):
        self._write8(_REG_ALERT_STATUS, _STATUS_UNDER | _STATUS_OVER)  # write-1-to-clear

    def set_gas_alert_response(self, response):
        """Hardware threshold in response units (e.g. 2.0 = twice clean air). Needs r0."""
        c = self.response_to_counts(response)
        if self.rs_rises:
            self.set_alert_low_limit(c)
        else:
            self.set_alert_high_limit(c)

    def gas_alert(self):
        under, over = self.alert_status()
        return under if self.rs_rises else over

    def lowest_conversion(self):
        return self._read_value(_REG_LOWEST)

    def highest_conversion(self):
        return self._read_value(_REG_HIGHEST)

    def clear_lowest_conversion(self):
        self._write_value(_REG_LOWEST, _MAX_COUNTS)

    def clear_highest_conversion(self):
        self._write_value(_REG_HIGHEST, 0)

    def peak_gas_counts(self):
        """Highest-gas reading since power-up / last clear (updated on every conversion)."""
        return self.lowest_conversion() if self.rs_rises else self.highest_conversion()

    def clear_peak_gas(self):
        if self.rs_rises:
            self.clear_lowest_conversion()
        else:
            self.clear_highest_conversion()

    def __repr__(self):
        return "<QwiicGMX02B %s %s @0x%02X>" % (self.part, self.target_gas, self.address)
