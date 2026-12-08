#include "mqtt_hub.h"
#include "hub_state.h"

#include <WiFi.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <cstring>
#include "freertos/task.h"

#if __has_include("secrets.h")
#include "secrets.h"
#else
#include "secrets.example.h"
#endif

static WiFiClient   wifiClient;
static PubSubClient mqttClient(wifiClient);

static bool parseDoorStateString(const char* str, HubState& outState) {
    if (str == nullptr) return false;
    if (strcmp(str, STATE_ARMED) == 0)    { outState = HubState::ARMED;    return true; }
    if (strcmp(str, STATE_DISARMED) == 0) { outState = HubState::DISARMED; return true; }
    if (strcmp(str, STATE_UNLOCKED) == 0) { outState = HubState::UNLOCKED; return true; }
    if (strcmp(str, STATE_LOCKOUT) == 0)  { outState = HubState::LOCKOUT;  return true; }
    if (strcmp(str, STATE_ALARM) == 0)    { outState = HubState::ALARM;    return true; }
    return false;
}

static void handleDoorStatus(const JsonDocument& doc) {
    const char* stateStr = doc["state"] | "";
    const char* userStr  = doc["user"] | "none";
    bool        doorOpen = doc["door_open"] | false;

    HubState parsedState = HubState::ARMED;
    bool     hasValidState = parseDoorStateString(stateStr, parsedState);

    bool         shouldNotifyAlarm = false;
    AlarmPattern nextPattern       = AlarmPattern::NORMAL_ARMED;

    if (xSemaphoreTake(xHubStateMutex, pdMS_TO_TICKS(100)) == pdTRUE) {
        HubState prevDoorState = gHubCtx.doorState;
        if (hasValidState) {
            gHubCtx.doorState = parsedState;
        }
        gHubCtx.doorOpen = doorOpen;
        strncpy(gHubCtx.lastUser, userStr, sizeof(gHubCtx.lastUser) - 1);
        gHubCtx.lastUser[sizeof(gHubCtx.lastUser) - 1] = '\0';

        // Format concise lastEvent for OLED Line 3 & Blynk V3
        if (gHubCtx.doorState == HubState::UNLOCKED) {
            snprintf(gHubCtx.lastEvent, sizeof(gHubCtx.lastEvent), "UNLOCK %s", gHubCtx.lastUser);
        } else if (gHubCtx.doorState == HubState::ARMED && doorOpen) {
            strncpy(gHubCtx.lastEvent, "CLOSE DOOR", sizeof(gHubCtx.lastEvent) - 1);
            gHubCtx.lastEvent[sizeof(gHubCtx.lastEvent) - 1] = '\0';
        } else if (gHubCtx.doorState == HubState::ARMED) {
            strncpy(gHubCtx.lastEvent, "ARMED", sizeof(gHubCtx.lastEvent) - 1);
            gHubCtx.lastEvent[sizeof(gHubCtx.lastEvent) - 1] = '\0';
        } else if (gHubCtx.doorState == HubState::DISARMED) {
            strncpy(gHubCtx.lastEvent, "DISARMED", sizeof(gHubCtx.lastEvent) - 1);
            gHubCtx.lastEvent[sizeof(gHubCtx.lastEvent) - 1] = '\0';
        } else if (gHubCtx.doorState == HubState::LOCKOUT && prevDoorState != HubState::LOCKOUT) {
            strncpy(gHubCtx.lastEvent, ALERT_BRUTE_FORCE, sizeof(gHubCtx.lastEvent) - 1);
            gHubCtx.lastEvent[sizeof(gHubCtx.lastEvent) - 1] = '\0';
        }

        gHubCtx.displayDirty = true;
        gHubCtx.blynkDirty   = true;

        HubState effective = computeEffectiveHubState(gHubCtx);
        // Avoid re-triggering 3x lockout beep if already in LOCKOUT
        if (!(effective == HubState::LOCKOUT && prevDoorState == HubState::LOCKOUT)) {
            nextPattern       = computeAlarmPatternForState(effective);
            shouldNotifyAlarm = true;
        }

        xSemaphoreGive(xHubStateMutex);
    }

    if (shouldNotifyAlarm) {
        notifyAlarmPattern(nextPattern);
    }
}

static void handleDoorAlert(const JsonDocument& doc) {
    const char* typeStr   = doc["type"] | "";
    const char* detailStr = doc["detail"] | "";

    bool           shouldNotifyAlarm = false;
    AlarmPattern   nextPattern       = AlarmPattern::INTRUSION_FAST;
    bool           shouldSendBlynk   = false;
    BlynkAlertKind alertKind         = BlynkAlertKind::FORCED_ENTRY;
    char           alertMsg[128]     = {0};

    if (xSemaphoreTake(xHubStateMutex, pdMS_TO_TICKS(100)) == pdTRUE) {
        HubState prevDoorState = gHubCtx.doorState;

        if (strcmp(typeStr, ALERT_FORCED_ENTRY) == 0) {
            gHubCtx.doorState = HubState::ALARM;
            strncpy(gHubCtx.lastEvent, ALERT_FORCED_ENTRY, sizeof(gHubCtx.lastEvent) - 1);
            gHubCtx.lastEvent[sizeof(gHubCtx.lastEvent) - 1] = '\0';
            nextPattern       = AlarmPattern::INTRUSION_FAST;
            shouldNotifyAlarm = !gHubCtx.sabotageActive;
            alertKind         = BlynkAlertKind::FORCED_ENTRY;
            snprintf(alertMsg, sizeof(alertMsg), "FORCED_ENTRY: %s", detailStr);
            shouldSendBlynk   = true;
        } else if (strcmp(typeStr, ALERT_VIBRATION) == 0) {
            gHubCtx.doorState = HubState::ALARM;
            strncpy(gHubCtx.lastEvent, ALERT_VIBRATION, sizeof(gHubCtx.lastEvent) - 1);
            gHubCtx.lastEvent[sizeof(gHubCtx.lastEvent) - 1] = '\0';
            nextPattern       = AlarmPattern::INTRUSION_FAST;
            shouldNotifyAlarm = !gHubCtx.sabotageActive;
            alertKind         = BlynkAlertKind::VIBRATION;
            snprintf(alertMsg, sizeof(alertMsg), "VIBRATION: %s", detailStr);
            shouldSendBlynk   = true;
        } else if (strcmp(typeStr, ALERT_BRUTE_FORCE) == 0) {
            gHubCtx.doorState = HubState::LOCKOUT;
            strncpy(gHubCtx.lastEvent, ALERT_BRUTE_FORCE, sizeof(gHubCtx.lastEvent) - 1);
            gHubCtx.lastEvent[sizeof(gHubCtx.lastEvent) - 1] = '\0';
            nextPattern       = AlarmPattern::LOCKOUT_3X_BEEP;
            shouldNotifyAlarm = (!gHubCtx.sabotageActive && prevDoorState != HubState::LOCKOUT);
            alertKind         = BlynkAlertKind::BRUTE_FORCE;
            snprintf(alertMsg, sizeof(alertMsg), "BRUTE_FORCE: %s", detailStr);
            shouldSendBlynk   = true;
        }

        gHubCtx.displayDirty = true;
        gHubCtx.blynkDirty   = true;
        xSemaphoreGive(xHubStateMutex);
    }

    if (shouldNotifyAlarm) {
        notifyAlarmPattern(nextPattern);
    }
    if (shouldSendBlynk) {
        enqueueBlynkAlert(alertKind, alertMsg);
    }
}

static void handleDoorHeartbeat(const JsonDocument& doc) {
    uint32_t    uptime   = doc["uptime"] | 0UL;
    const char* stateStr = doc["state"] | "";

    if (xHeartbeatWatchdogTimer != NULL) {
        xTimerReset(xHeartbeatWatchdogTimer, 0);
    }

    bool         recoveredFromSabotage = false;
    AlarmPattern recoveredPattern      = AlarmPattern::NORMAL_ARMED;

    if (xSemaphoreTake(xHubStateMutex, pdMS_TO_TICKS(100)) == pdTRUE) {
        bool wasOnline   = gHubCtx.doorOnline;
        bool wasSabotage = gHubCtx.sabotageActive;

        gHubCtx.doorOnline          = true;
        gHubCtx.lastHeartbeatUptime = uptime;
        gHubCtx.lastHeartbeatRxMs   = millis();

        if (wasSabotage) {
            gHubCtx.sabotageActive = false;
            HubState parsedState = gHubCtx.doorState;
            if (parseDoorStateString(stateStr, parsedState)) {
                gHubCtx.doorState = parsedState;
            }
            strncpy(gHubCtx.lastEvent, "DOOR ONLINE", sizeof(gHubCtx.lastEvent) - 1);
            gHubCtx.lastEvent[sizeof(gHubCtx.lastEvent) - 1] = '\0';
            recoveredFromSabotage = true;
            recoveredPattern      = computeAlarmPatternForState(computeEffectiveHubState(gHubCtx));
            gHubCtx.displayDirty  = true;
            gHubCtx.blynkDirty    = true;
        } else if (!wasOnline) {
            gHubCtx.displayDirty = true;
            gHubCtx.blynkDirty   = true;
        }

        xSemaphoreGive(xHubStateMutex);
    }

    if (recoveredFromSabotage) {
        Serial.println("[WATCHDOG] Heartbeat diterima kembali — keluar dari SABOTAGE!");
        notifyAlarmPattern(recoveredPattern);
    }
}

static void mqttCallback(char* topic, byte* payload, unsigned int length) {
    char incomingMessage[256];
    if (length >= sizeof(incomingMessage)) {
        length = sizeof(incomingMessage) - 1;
    }
    memcpy(incomingMessage, payload, length);
    incomingMessage[length] = '\0';

    if (strcmp(topic, TOPIC_DOOR_HEARTBEAT) != 0) {
        Serial.printf("[MQTT RX] %s -> %s\n", topic, incomingMessage);
    }

    JsonDocument doc;
    DeserializationError err = deserializeJson(doc, incomingMessage);
    if (err) {
        Serial.printf("[MQTT] JSON parse error (%s): %s\n", topic, err.c_str());
        return;
    }

    if (strcmp(topic, TOPIC_DOOR_STATUS) == 0) {
        handleDoorStatus(doc);
    } else if (strcmp(topic, TOPIC_DOOR_ALERT) == 0) {
        handleDoorAlert(doc);
    } else if (strcmp(topic, TOPIC_DOOR_HEARTBEAT) == 0) {
        handleDoorHeartbeat(doc);
    }
}

void vHeartbeatWatchdogCallback(TimerHandle_t xTimer) {
    (void)xTimer;

    bool triggerSabotage = false;

    if (xSemaphoreTake(xHubStateMutex, pdMS_TO_TICKS(50)) == pdTRUE) {
        // Anti-False-Sabotage rule: ONLY trigger SABOTAGE! if Hub itself is connected to MQTT broker.
        if (gHubCtx.mqttConnected) {
            gHubCtx.doorOnline     = false;
            gHubCtx.sabotageActive = true;
            strncpy(gHubCtx.lastEvent, HUB_STATE_SABOTAGE, sizeof(gHubCtx.lastEvent) - 1);
            gHubCtx.lastEvent[sizeof(gHubCtx.lastEvent) - 1] = '\0';
            gHubCtx.displayDirty = true;
            gHubCtx.blynkDirty   = true;
            triggerSabotage      = true;
        }
        xSemaphoreGive(xHubStateMutex);
    }

    if (triggerSabotage) {
        Serial.println("[WATCHDOG] Heartbeat ESP32 Door timeout (7s) -> SABOTAGE!");
        notifyAlarmPattern(AlarmPattern::SABOTAGE_LONG);
        enqueueBlynkAlert(BlynkAlertKind::SABOTAGE, "SABOTAGE! ESP32 Door offline >7s");
    }
}

static void markMqttDisconnected() {
    if (xHeartbeatWatchdogTimer != NULL) {
        xTimerStop(xHeartbeatWatchdogTimer, 0);
    }

    if (xSemaphoreTake(xHubStateMutex, pdMS_TO_TICKS(100)) == pdTRUE) {
        gHubCtx.mqttConnected  = false;
        gHubCtx.sabotageActive = false; // Prevent false sabotage when Hub loses broker
        strncpy(gHubCtx.lastEvent, HUB_STATE_NET_LOST, sizeof(gHubCtx.lastEvent) - 1);
        gHubCtx.lastEvent[sizeof(gHubCtx.lastEvent) - 1] = '\0';
        gHubCtx.displayDirty = true;
        gHubCtx.blynkDirty   = true;
        xSemaphoreGive(xHubStateMutex);
    }

    notifyAlarmPattern(AlarmPattern::NET_LOST_SILENT);
}

void vMqttHubTask(void* pvParameters) {
    (void)pvParameters;

    WiFi.mode(WIFI_STA);
    WiFi.begin(WIFI_SSID, WIFI_PASS);
    Serial.printf("[WIFI] Menghubungkan ke %s...\n", WIFI_SSID);

    mqttClient.setServer(MQTT_BROKER_IP, MQTT_BROKER_PORT);
    mqttClient.setCallback(mqttCallback);
    mqttClient.setBufferSize(512);

    uint32_t lastWifiAttemptMs = millis();
    uint32_t lastMqttAttemptMs = 0;
    bool     wifiWasConnected  = false;
    bool     mqttWasConnected  = false;

    for (;;) {
        if (WiFi.status() != WL_CONNECTED) {
            if (wifiWasConnected) {
                Serial.println("[WIFI] Koneksi terputus, mencoba reconnect...");
                wifiWasConnected = false;
            }
            if (mqttWasConnected) {
                mqttWasConnected = false;
                markMqttDisconnected();
            }
            if (millis() - lastWifiAttemptMs >= 5000) {
                lastWifiAttemptMs = millis();
                WiFi.begin(WIFI_SSID, WIFI_PASS);
            }
            vTaskDelay(pdMS_TO_TICKS(100));
            continue;
        }

        if (!wifiWasConnected) {
            wifiWasConnected = true;
            Serial.printf("[WIFI] Terhubung! IP: %s\n", WiFi.localIP().toString().c_str());
        }

        if (!mqttClient.connected()) {
            if (mqttWasConnected) {
                Serial.println("[MQTT] Koneksi broker terputus -> NET_LOST");
                mqttWasConnected = false;
                markMqttDisconnected();
            }

            if (lastMqttAttemptMs == 0 || (millis() - lastMqttAttemptMs >= 5000)) {
                lastMqttAttemptMs = millis();
                String clientId = "ESP32_Hub_" + String(random(0xffff), HEX);
                Serial.printf("[MQTT] Menghubungkan ke broker %s:%d...\n",
                              MQTT_BROKER_IP, MQTT_BROKER_PORT);

                if (mqttClient.connect(clientId.c_str())) {
                    mqttWasConnected = true;
                    Serial.println("[MQTT] Terhubung ke broker!");
                    mqttClient.subscribe(TOPIC_DOOR_STATUS);
                    mqttClient.subscribe(TOPIC_DOOR_ALERT);
                    mqttClient.subscribe(TOPIC_DOOR_HEARTBEAT);

                    AlarmPattern nextPattern = AlarmPattern::NORMAL_ARMED;
                    if (xSemaphoreTake(xHubStateMutex, pdMS_TO_TICKS(100)) == pdTRUE) {
                        gHubCtx.mqttConnected = true;
                        gHubCtx.displayDirty  = true;
                        gHubCtx.blynkDirty    = true;
                        if (strcmp(gHubCtx.lastEvent, HUB_STATE_NET_LOST) == 0 ||
                            strcmp(gHubCtx.lastEvent, "BOOT") == 0) {
                            strncpy(gHubCtx.lastEvent, "MQTT OK", sizeof(gHubCtx.lastEvent) - 1);
                            gHubCtx.lastEvent[sizeof(gHubCtx.lastEvent) - 1] = '\0';
                        }
                        nextPattern = computeAlarmPatternForState(computeEffectiveHubState(gHubCtx));
                        xSemaphoreGive(xHubStateMutex);
                    }

                    notifyAlarmPattern(nextPattern);

                    // Start 7s heartbeat watchdog once broker connection is up
                    if (xHeartbeatWatchdogTimer != NULL) {
                        xTimerReset(xHeartbeatWatchdogTimer, 0);
                    }
                } else {
                    Serial.printf("[MQTT] Gagal terhubung, rc=%d. Retry dalam 5 detik...\n",
                                  mqttClient.state());
                }
            }

            vTaskDelay(pdMS_TO_TICKS(100));
            continue;
        }

        mqttClient.loop();

        MqttOutMessage outMsg;
        while (xQueueReceive(xMqttOutQueue, &outMsg, 0) == pdPASS) {
            bool ok = mqttClient.publish(outMsg.topic, outMsg.payload, outMsg.retain);
            if (ok) {
                Serial.printf("[MQTT TX] %s -> %s\n", outMsg.topic, outMsg.payload);
            } else {
                Serial.printf("[MQTT TX] Gagal publish ke %s\n", outMsg.topic);
            }
        }

        vTaskDelay(pdMS_TO_TICKS(50));
    }
}
