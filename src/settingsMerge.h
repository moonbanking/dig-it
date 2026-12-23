#ifndef SETTINGSMERGE_H
#define SETTINGSMERGE_H

// Changes to the settings given as JSON with the config file's own keys, for
// the configuration over USB (serialConfig.cpp). All or nothing: an unknown
// key, a wrong type or a value out of range refuses the whole change.
// No hardware in here: tested on a PC (pio test -e native).

#include <Arduino.h>
#include <ArduinoJson.h>
#include "drivers/storage/nvMemory.h"

// Plain ASCII only (the screen's font has little else), single spaces.
static inline String cleanMinerName(const String &in)
{
  String out;
  for (unsigned i = 0; i < in.length() && out.length() < MINERNAME_MAX; i++)
  {
    const char ch = in[i];
    if (ch < ' ' || ch > '~' || (ch == ' ' && (out.isEmpty() || out.endsWith(" "))))
      continue;
    out += ch;
  }
  out.trim();
  return out.isEmpty() ? String(DEFAULT_MINERNAME) : out;
}

// The same limits as the settings page's (webConfig.cpp).
struct SettingLimit
{
  const char *key;
  long lo, hi; // numbers: value; texts: length
};
static const SettingLimit kSettingLimits[] = {
    {JSON_SPIFFS_KEY_POOLURL, 1, 127},
    {JSON_SPIFFS_KEY_POOLPORT, 1, 65535},
    {JSON_SPIFFS_KEY_POOLPASS, 0, 79},
    {JSON_SPIFFS_KEY_WALLETID, 1, 79},
    {JSON_SPIFFS_KEY_BACKUPPOOLURL, 0, 127},
    {JSON_SPIFFS_KEY_BACKUPPOOLPORT, 1, 65535},
    {JSON_SPIFFS_KEY_BACKUPPOOLPASS, 0, 79},
    {JSON_SPIFFS_KEY_WEBPASSWORD, 1, 63},
    {JSON_SPIFFS_KEY_MQTTHOST, 0, 64},
    {JSON_SPIFFS_KEY_MQTTPORT, 1, 65535},
    {JSON_SPIFFS_KEY_MQTTUSER, 0, 64},
    {JSON_SPIFFS_KEY_MQTTPASS, 0, 64},
    {JSON_SPIFFS_KEY_MQTTTOPIC, 0, 64},
    {JSON_SPIFFS_KEY_TIMEZONE, -12, 14},
    {JSON_SPIFFS_KEY_MINERNAME, 1, MINERNAME_MAX},
    {JSON_SPIFFS_KEY_BRIGHTNESS, 0, 255},
    {JSON_SPIFFS_KEY_CURRENCY, 3, 3},
    {JSON_SPIFFS_KEY_SCREENTIMEOUT, 0, 1440},
    {JSON_SPIFFS_KEY_NIGHTBRIGHTNESS, 1, 255},
    {JSON_SPIFFS_KEY_NIGHTFADE, 1, 240},
    {JSON_SPIFFS_KEY_LATITUDE, -90, 90},
    {JSON_SPIFFS_KEY_LONGITUDE, -180, 180},
    {JSON_SPIFFS_KEY_LEDMODE, LED_MODE_OFF, LED_MODE_STEADY},
    {JSON_SPIFFS_KEY_LEDCOLOR, 0, 0xFFFFFF},
    {JSON_SPIFFS_KEY_LEDBRIGHTNESS, 1, 255},
};

// Returns "" and updates *settings, or says what is wrong and leaves it alone.
static inline String mergeSettings(JsonObjectConst changes, TSettings *settings)
{
  DynamicJsonDocument json(3072); // as the config file
  settingsToJson(settings, json); // every known key, with its type

  for (JsonPairConst change : changes)
  {
    const char *key = change.key().c_str();
    const JsonVariantConst now = json[key], value = change.value();
    if (now.isNull())
      return String("unknown setting: ") + key;

    long lo = 0, hi = 0;
    for (const SettingLimit &l : kSettingLimits)
      if (strcmp(l.key, key) == 0)
        lo = l.lo, hi = l.hi;
    const String range = String(lo) + " to " + String(hi);

    if (now.is<bool>())
    {
      if (!value.is<bool>())
        return String(key) + " must be true or false";
      json[key] = value.as<bool>();
    }
    else if (now.is<const char *>())
    {
      if (!value.is<const char *>())
        return String(key) + " must be a text";
      const String text = value.as<const char *>();
      if (text == SETTING_MASKED) // as read back: keep the saved one
        continue;
      if ((long)text.length() < lo || (long)text.length() > hi)
        return String(key) + " must be " + range + " characters long";
      json[key] = strcmp(key, JSON_SPIFFS_KEY_MINERNAME) == 0 ? cleanMinerName(text) : text;
    }
    else if (now.is<long>())
    {
      if (!value.is<long>() || value.as<long>() < lo || value.as<long>() > hi)
        return String(key) + " must be a whole number from " + range;
      json[key] = value.as<long>();
    }
    else // latitude, longitude
    {
      if (!value.is<float>() || value.as<float>() < lo || value.as<float>() > hi)
        return String(key) + " must be a number from " + range;
      json[key] = value.as<float>();
    }
  }
  if (json.overflowed())
    return "too much text in the settings";
  jsonToSettings(json, settings);
  return "";
}

#endif // SETTINGSMERGE_H
