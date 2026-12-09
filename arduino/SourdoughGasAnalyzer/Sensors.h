// Sensors.h - the two gas sensors, read through SparkFun's GM-X02B Arduino library
// (Library Manager: "SparkFun Qwiic Gas Sensor GM-X02B"; it installs the SparkFun Toolkit too).
//
// The logger averages SAMPLES conversions per reading, so Rs and the response are worked out
// here from the averaged counts, with the library's load resistance and clean-air R0:
//   Rs       = RL * (1024 - counts) / counts
//   response = R0 / Rs      ~1.0 in clean air, goes up with gas
#pragma once
#include <Arduino.h>
#include <Wire.h>
#include <SparkFun_GMX02B.h>

SfeGM502BArd voc;   // VOC, factory address 0x55
SfeGM302BArd eth;   // ethanol, factory address 0x52

// Start a sensor. Returns false only if nothing answers at its address.
// Note: library v1.0.1's begin() also checks that the ADC's alert-limit registers read 0x0FFC,
// but on real boards the high limit powers up as 0x0FFF, so begin() can return false on a sensor
// that works. If the board answers on the bus, carry on: begin() has already set up the bus by
// the time that check runs, so readings work.
bool startSensor(SfeGMX02BArd& s) {
  if (s.begin(Wire)) return true;
  Wire.beginTransmission(s.getDefaultAddress());
  if (Wire.endTransmission() != 0) return false;
  Serial.printf("%s: library probe check failed (known alert-limit register issue) - using it anyway\n",
                s.getSensorName());
  return true;
}

// Average several conversions - MOS output is noisy. Returns 0 if every read failed.
float readCounts(SfeGMX02BArd& s, int samples, int delayMs = 10) {
  long total = 0;
  int good = 0;
  for (int i = 0; i < samples; i++) {
    if (s.readMeasurement() == ksfTkErrOk) { total += s.getRaw(); good++; }
    if (delayMs && i < samples - 1) delay(delayMs);
  }
  return good ? (float)total / good : 0;
}

float countsToVolts(float counts) { return counts / 1024.0f * 3.3f; }

float countsToOhms(SfeGMX02BArd& s, float counts) {     // 0 = off scale
  return counts > 0 ? s.getLoadResistance_Ohm() * (1024.0f - counts) / counts : 0;
}

float countsToResponse(SfeGMX02BArd& s, float counts) { // 0 = not available
  float rs = countsToOhms(s, counts);
  float r0 = s.getCleanAirResistance_Ohm();
  return (rs > 0 && r0 > 0) ? r0 / rs : 0;
}

// Measure R0 in clean air with warm sensors (the library averages 32 conversions)
float calibrateSensor(SfeGMX02BArd& s) {
  float r0 = 0;
  s.measureCleanAirResistance(r0, 32, 50);
  return r0;
}
