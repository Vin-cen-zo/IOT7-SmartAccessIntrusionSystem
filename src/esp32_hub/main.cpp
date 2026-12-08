#include <Arduino.h>
#include <ArduinoJson.h>
#include <cstring>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "freertos/timers.h"

#include "mqtt_contract.h"
#include "config.h"
#include "hub_state.h"
#include "alarm_manager.h"
#include "mqtt_hub.h"
#include "display_manager.h"
#include "blynk_manager.h"

#if __has_include("secrets.h")
#include "secrets.h"
#else
#include "secrets.example.h"
#endif

SemaphoreHandle_t xHubStateMutex          = NULL;
SemaphoreHandle_t xDisplayMutex           = NULL;
QueueHandle_t     xMqttOutQueue           = NULL;
QueueHandle_t     xAlarmEventQueue        = NULL;
QueueHandle_t     xBlynkAlertQueue        = NULL;
TimerHandle_t     xHeartbeatWatchdogTimer = NULL;
HubContext        gHubCtx;

HubState computeEffectiveHubState(const HubContext& ctx) {
    if (!ctx.mqttConnected) {
        return HubState::NET_LOST;
    }
    if (ctx.sabotageActive) {
        return HubState::SABOTAGE;
    }
    return ctx.doorState;
}

AlarmPattern computeAlarmPatternForState(HubState state) {
    switch (state) {
        case HubState::ARMED:
        case HubState::UNLOCKED:
            return AlarmPattern::NORMAL_ARMED;
        case HubState::DISARMED:
            return AlarmPattern::NORMAL_DISARMED;
        case HubState::LOCKOUT:
            return AlarmPattern::LOCKOUT_3X_BEEP;
        case HubState::ALARM:
            return AlarmPattern::INTRUSION_FAST;
        case HubState::SABOTAGE:
            return AlarmPattern::SABOTAGE_LONG;
        case HubState::NET_LOST:
        default:
            return AlarmPattern::NET_LOST_SILENT;
    }
}

const char* hubStateToDisplayString(HubState state) {
    switch (state) {
        case HubState::ARMED:    return STATE_ARMED;
        case HubState::DISARMED: return STATE_DISARMED;
        case HubState::UNLOCKED: return STATE_UNLOCKED;
        case HubState::LOCKOUT:  return STATE_LOCKOUT;
        case HubState::ALARM:    return "ALARM!";
        case HubState::SABOTAGE: return HUB_STATE_SABOTAGE;
        case HubState::NET_LOST: return HUB_STATE_NET_LOST;
        default:                 return STATE_ARMED;
    }
}

const char* hubStateToBlynkString(HubState state) {
    switch (state) {
        case HubState::ARMED:    return STATE_ARMED;
        case HubState::DISARMED: return STATE_DISARMED;
        case HubState::UNLOCKED: return STATE_UNLOCKED;
        case HubState::LOCKOUT:  return STATE_LOCKOUT;
        case HubState::ALARM:    return STATE_ALARM;
        case HubState::SABOTAGE: return HUB_STATE_SABOTAGE;
        case HubState::NET_LOST: return HUB_STATE_NET_LOST;
        default:                 return STATE_ARMED;
    }
}

bool enqueueMqttMessage(const char* topic, const char* payload, bool retain) {
    if (xMqttOutQueue == NULL || topic == nullptr || payload == nullptr) {
        return false;
    }
    MqttOutMessage msg;
    strncpy(msg.topic, topic, sizeof(msg.topic) - 1);
    msg.topic[sizeof(msg.topic) - 1] = '\0';
    strncpy(msg.payload, payload, sizeof(msg.payload) - 1);
    msg.payload[sizeof(msg.payload) - 1] = '\0';
    msg.retain = retain;

    return xQueueSend(xMqttOutQueue, &msg, pdMS_TO_TICKS(50)) == pdPASS;
}

bool enqueueBlynkAlert(BlynkAlertKind kind, const char* message) {
    if (xBlynkAlertQueue == NULL || message == nullptr) {
        return false;
    }
    BlynkAlertMessage msg;
    msg.kind = kind;
    strncpy(msg.message, message, sizeof(msg.message) - 1);
    msg.message[sizeof(msg.message) - 1] = '\0';

    return xQueueSend(xBlynkAlertQueue, &msg, 0) == pdPASS;
}

void notifyAlarmPattern(AlarmPattern pattern) {
    if (xAlarmEventQueue == NULL) {
        return;
    }
    if (xQueueSend(xAlarmEventQueue, &pattern, 0) != pdPASS) {
        AlarmPattern dropped;
        xQueueReceive(xAlarmEventQueue, &dropped, 0);
        xQueueSend(xAlarmEventQueue, &pattern, 0);
    }
}

void requestRemoteCommand(const char* cmd) {
    if (cmd == nullptr || cmd[0] == '\0') {
        return;
    }

    JsonDocument doc;
    doc["cmd"] = cmd;

    char payloadBuf[64];
    serializeJson(doc, payloadBuf, sizeof(payloadBuf));

    // security/hub/command WAJIB retain = false
    bool queued = enqueueMqttMessage(TOPIC_HUB_COMMAND, payloadBuf, false);
    if (!queued) {
        Serial.printf("[HUB] Gagal enqueue command: %s\n", cmd);
    }

    // RESET_ALARM dan DISARM juga meredam state SABOTAGE! lokal di Hub
    if (strcmp(cmd, CMD_RESET_ALARM) == 0 || strcmp(cmd, CMD_DISARM) == 0) {
        bool         clearedSabotage = false;
        AlarmPattern nextPattern     = AlarmPattern::NORMAL_ARMED;

        if (xSemaphoreTake(xHubStateMutex, pdMS_TO_TICKS(100)) == pdTRUE) {
            if (gHubCtx.sabotageActive) {
                gHubCtx.sabotageActive = false;
                if (strcmp(cmd, CMD_DISARM) == 0) {
                    gHubCtx.doorState = HubState::DISARMED;
                } else {
                    gHubCtx.doorState = HubState::ARMED;
                }
                strncpy(gHubCtx.lastEvent, cmd, sizeof(gHubCtx.lastEvent) - 1);
                gHubCtx.lastEvent[sizeof(gHubCtx.lastEvent) - 1] = '\0';
                gHubCtx.displayDirty = true;
                gHubCtx.blynkDirty   = true;
                nextPattern          = computeAlarmPatternForState(computeEffectiveHubState(gHubCtx));
                clearedSabotage      = true;
            }
            xSemaphoreGive(xHubStateMutex);
        }

        if (clearedSabotage) {
            Serial.printf("[HUB] SABOTAGE! diredam lewat command %s\n", cmd);
            notifyAlarmPattern(nextPattern);
        }
    }
}

void printHubStatus() {
    HubContext snap;
    if (xSemaphoreTake(xHubStateMutex, pdMS_TO_TICKS(100)) == pdTRUE) {
        snap = gHubCtx;
        xSemaphoreGive(xHubStateMutex);
    }

    HubState eff = computeEffectiveHubState(snap);
    Serial.println("========== ESP32_HUB STATUS ==========");
    Serial.printf("Effective State : %s\n", hubStateToDisplayString(eff));
    Serial.printf("Door State      : %s\n", hubStateToBlynkString(snap.doorState));
    Serial.printf("MQTT Connected  : %s\n", snap.mqttConnected ? "YES" : "NO");
    Serial.printf("Blynk Connected : %s\n", snap.blynkConnected ? "YES" : "NO");
    Serial.printf("Door Online     : %s (uptime=%lu s)\n",
                  snap.doorOnline ? "YES" : "NO",
                  static_cast<unsigned long>(snap.lastHeartbeatUptime));
    Serial.printf("Door Open       : %s\n", snap.doorOpen ? "OPEN" : "CLOSED");
    Serial.printf("Sabotage Active : %s\n", snap.sabotageActive ? "YES" : "NO");
    Serial.printf("Last Event      : %s\n", snap.lastEvent);
    Serial.printf("Free Heap       : %u bytes\n", ESP.getFreeHeap());
    Serial.println("======================================");
}

void setup() {
    Serial.begin(115200);
    delay(200);

    Serial.println();
    Serial.println("[ESP32_HUB] Booting Security Hub & Blynk Gateway...");
    Serial.printf("[ESP32_HUB] Broker target: %s:%d\n", MQTT_BROKER_IP, MQTT_BROKER_PORT);

    xHubStateMutex   = xSemaphoreCreateMutex();
    xDisplayMutex    = xSemaphoreCreateMutex();
    xMqttOutQueue    = xQueueCreate(12, sizeof(MqttOutMessage));
    xAlarmEventQueue = xQueueCreate(8, sizeof(AlarmPattern));
    xBlynkAlertQueue = xQueueCreate(8, sizeof(BlynkAlertMessage));

    xHeartbeatWatchdogTimer = xTimerCreate(
        "HeartbeatWDT",
        pdMS_TO_TICKS(HEARTBEAT_WATCHDOG_MS),
        pdFALSE,
        NULL,
        vHeartbeatWatchdogCallback
    );

    if (xHubStateMutex == NULL || xDisplayMutex == NULL ||
        xMqttOutQueue == NULL || xAlarmEventQueue == NULL ||
        xBlynkAlertQueue == NULL || xHeartbeatWatchdogTimer == NULL) {
        Serial.println("[ESP32_HUB] FATAL: Gagal alokasi objek FreeRTOS!");
        return;
    }

    // Prioritas & stack size terkunci sesuai docs/architecture.md
    xTaskCreate(vAlarmManagerTask, "TaskAlarmManager", 3072, NULL, 4, NULL);
    xTaskCreate(vMqttHubTask,      "TaskMQTT",         8192, NULL, 3, NULL);
    xTaskCreate(vDisplayTask,      "TaskDisplay",      4096, NULL, 2, NULL);
    xTaskCreate(vBlynkTask,        "TaskBlynk",        8192, NULL, 1, NULL);

    Serial.println("[ESP32_HUB] 4 FreeRTOS Tasks & HeartbeatWatchdogTimer (7000 ms) aktif.");
    Serial.println("[ESP32_HUB] Ketik 'STATUS' di Serial Monitor untuk cek kondisi Hub.");
}

void loop() {
    if (Serial.available()) {
        String cmd = Serial.readStringUntil('\n');
        cmd.trim();
        if (cmd.equalsIgnoreCase("STATUS")) {
            printHubStatus();
        }
    }
    vTaskDelay(pdMS_TO_TICKS(200));
}
