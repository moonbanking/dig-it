#ifdef SERIAL_CONFIG

// Settings over the USB cable (over the network: /api/settings in
// webConfig.cpp). One command per line at 115200 baud, answered
// by one line that starts with "@CFG " (the log goes on around it):
//
//   CFG INFO                         firmware, build, Wi-Fi state
//   CFG GET                          the saved settings, passwords as "***"
//   CFG SET {"minerName":"Dig It"}   saves settings, by config file key
//   CFG WIFI {"ssid":"","password":""}   saves the Wi-Fi network
//   CFG STATUS                       the miner's state, as /api/status
//   CFG RESTART                      restarts; saved changes apply then
//
//   @CFG {"cmd":"SET","ok":true}
//   @CFG {"cmd":"SET","ok":false,"error":"unknown setting: foo"}
//
// No login: whoever holds the cable can also read or replace the whole flash.
// Even so no password is ever sent back or logged.

#include <Arduino.h>
#include <WiFi.h>
#include <ArduinoJson.h>
#include <SPIFFS.h>
#include <esp_wifi.h>
#include "serialConfig.h"
#include "settingsMerge.h"
#include "webConfig.h"
#include "monitor.h"
#include "mining.h"
#include "version.h"

#ifndef BUILD_ENV
#define BUILD_ENV "unknown"
#endif

extern nvMemory nvMem;

static bool s_inSetup = false;
static volatile bool s_endSetup = false, s_setupTaskGone = true;

static void reply(JsonDocument &doc)
{
  String json;
  serializeJson(doc, json);
  // in one piece, so that other tasks' log lines can't land inside it
  const String line = "\n@CFG " + json + "\n";
  Serial.write((const uint8_t *)line.c_str(), line.length());
}

static bool wifiSaved(wifi_config_t &conf)
{
  memset(&conf, 0, sizeof(conf));
  return esp_wifi_get_config(WIFI_IF_STA, &conf) == ESP_OK && conf.sta.ssid[0];
}

static void fillInfo(JsonDocument &doc)
{
  doc["protocol"] = 1;
  doc["firmware"] = CURRENT_VERSION;
  doc["build"] = BUILD_ENV;
  doc["mode"] = s_inSetup ? "setup" : "running";
  doc["configured"] = SPIFFS.exists(JSON_CONFIG_FILE);
  wifi_config_t conf;
  JsonObject wifi = doc.createNestedObject("wifi");
  wifi["saved"] = wifiSaved(conf);
  char ssid[33] = "";
  memcpy(ssid, conf.sta.ssid, 32); // no terminator when 32 long
  wifi["ssid"] = ssid;
  const bool up = WiFi.status() == WL_CONNECTED;
  wifi["connected"] = up;
  if (up)
  {
    wifi["ip"] = WiFi.localIP().toString();
    wifi["rssi"] = WiFi.RSSI();
  }
}

static String saveSettings(const char *arg)
{
  DynamicJsonDocument in(2048);
  if (deserializeJson(in, arg) || !in.is<JsonObject>())
    return "not a JSON object";
  TSettings next; // from the file, so a change made on the settings page is kept
  nvMem.loadConfig(&next);
  const String error = mergeSettings(in.as<JsonObjectConst>(), &next);
  if (!error.isEmpty())
    return error;
  return nvMem.saveConfig(&next) ? "" : "could not write the settings";
}

static String saveWifi(const char *arg)
{
  DynamicJsonDocument in(512);
  if (deserializeJson(in, arg) || !in["ssid"].is<const char *>() || !in["password"].is<const char *>())
    return "needs {\"ssid\":\"...\",\"password\":\"...\"}";
  const char *ssid = in["ssid"], *pass = in["password"];
  const size_t passLen = strlen(pass);
  if (!*ssid || strlen(ssid) > 32)
    return "the network name must be 1 to 32 characters long";
  if (passLen && (passLen < 8 || passLen > 64))
    return "a Wi-Fi password is 8 to 63 characters long (empty for an open network)";
  // The driver keeps it in flash itself. Refused while it is connecting, so
  // try for a while; used at the next start.
  for (int i = 0; i < 10; i++)
  {
    WiFi.begin(ssid, passLen ? pass : nullptr, 0, nullptr, false);
    wifi_config_t conf;
    if (wifiSaved(conf) && strncmp((const char *)conf.sta.ssid, ssid, 32) == 0 &&
        strncmp((const char *)conf.sta.password, pass, 64) == 0)
      return "";
    vTaskDelay(300 / portTICK_PERIOD_MS);
  }
  return "the Wi-Fi driver did not take the network";
}

static void runCommand(char *line)
{
  if (strncmp(line, "CFG ", 4) != 0)
    return; // not for us
  char *cmd = line + 4;
  char *arg = strchr(cmd, ' ');
  if (arg)
    *arg++ = 0;
  else
    arg = cmd + strlen(cmd);

  DynamicJsonDocument doc(3072);
  doc["cmd"] = cmd;
  doc["ok"] = true;
  String error;
  bool restart = false;

  if (!strcmp(cmd, "INFO"))
    fillInfo(doc);
  else if (!strcmp(cmd, "GET"))
  {
    TSettings saved;
    nvMem.loadConfig(&saved);
    DynamicJsonDocument json(3072);
    doc["defaultWebPassword"] = saved.WebPassword == DEFAULT_WEBPASSWORD;
    settingsToJson(&saved, json);
    maskPasswords(json);
    doc["settings"] = json;
  }
  else if (!strcmp(cmd, "SET"))
    error = saveSettings(arg);
  else if (!strcmp(cmd, "WIFI"))
    error = saveWifi(arg);
  else if (!strcmp(cmd, "STATUS"))
  {
    if (s_inSetup)
      error = "not mining yet: still in setup";
    else
    {
      DynamicJsonDocument status(2048);
      fillMinerStatusJson(status);
      doc["status"] = status;
    }
  }
  else if (!strcmp(cmd, "RESTART"))
    restart = true;
  else
    error = "unknown command";

  if (!error.isEmpty())
  {
    doc["ok"] = false;
    doc["error"] = error;
  }
  reply(doc);

  if (restart)
  {
    if (!s_inSetup)
      saveStat(); // stats mined since the last periodic save
    Serial.flush();
    delay(300);
    ESP.restart();
  }
}

static void readCommands()
{
  static char line[SERIAL_CONFIG_RXBUF];
  static size_t len = 0;
  static bool tooLong = false;
  while (Serial.available())
  {
    const int c = Serial.read();
    if (c == '\n' || c == '\r')
    {
      line[len] = 0;
      if (tooLong)
      {
        StaticJsonDocument<128> doc;
        doc["cmd"] = "";
        doc["ok"] = false;
        doc["error"] = "line too long";
        reply(doc);
      }
      else if (len)
        runCommand(line);
      memset(line, 0, sizeof(line)); // it may have held a password
      len = 0;
      tooLong = false;
    }
    else if (len < sizeof(line) - 1)
      line[len++] = (char)c;
    else
      tooLong = true;
  }
}

static void setupTask(void *)
{
  while (!s_endSetup)
  {
    readCommands();
    vTaskDelay(50 / portTICK_PERIOD_MS);
  }
  s_setupTaskGone = true;
  vTaskDelete(NULL); // gives its stack back before the miner needs the memory
}

void serialConfigSetupStart()
{
  s_inSetup = true;
  s_setupTaskGone = false;
  if (xTaskCreatePinnedToCore(setupTask, "SerialCfg", 8192, NULL, 2, NULL, 0) != pdPASS)
    s_setupTaskGone = true;
}

void serialConfigSetupEnd()
{
  s_endSetup = true;
  while (!s_setupTaskGone) // a command may be running
    vTaskDelay(10 / portTICK_PERIOD_MS);
  s_inSetup = false;
}

void serialConfigProcess()
{
  readCommands();
}

#endif // SERIAL_CONFIG
