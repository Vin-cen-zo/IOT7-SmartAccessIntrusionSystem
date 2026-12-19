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
#include "door_state.h"
#include "mqtt_node.h"
#include "door_control.h"
#include "access_input.h"
#include "perimeter.h"

#if __has_include("secrets.h")
#include "secrets.h"
#else
#include "secrets.example.h"
#endif

SemaphoreHandle_t xStateMutex      = NULL;
QueueHandle_t     xMqttOutQueue    = NULL;
QueueHandle_t     xDoorCmdQueue    = NULL;
SemaphoreHandle_t xIntrusionSem    = NULL;
TimerHandle_t     xFaceWindowTimer = NULL;
TimerHandle_t     xAutoLockTimer   = NULL;
TimerHandle_t     xLockoutTimer    = NULL;
SystemContext     gCtx;

const char* doorStateToString(DoorState state) {
    switch (state) {
        case DoorState::ARMED:    return STATE_ARMED;
        case DoorState::DISARMED: return STATE_DISARMED;
        case DoorState::UNLOCKED: return STATE_UNLOCKED;
        case DoorState::LOCKOUT:  return STATE_LOCKOUT;
        case DoorState::ALARM:    return STATE_ALARM;
        default:                  return STATE_ARMED;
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
    return (xQueueSend(xMqttOutQueue, &msg, pdMS_TO_TICKS(20)) == pdPASS);
}

bool enqueueDoorCommand(DoorCommand cmd) {
    if (xDoorCmdQueue == NULL) {
        return false;
    }
    return (xQueueSend(xDoorCmdQueue, &cmd, pdMS_TO_TICKS(20)) == pdPASS);
}

bool isPerimeterGraceActive() {
    bool active = false;
    if (xSemaphoreTake(xStateMutex, pdMS_TO_TICKS(20)) == pdTRUE) {
        if (gCtx.inGracePeriod && (int32_t)(millis() - gCtx.graceUntilMs) >= 0) {
            gCtx.inGracePeriod = false;
        }
        active = gCtx.inGracePeriod;
        xSemaphoreGive(xStateMutex);
    }
    return active;
}

bool publishDoorStatus() {
    DoorState st = DoorState::ARMED;
    char userBuf[32] = "none";
    bool doorOpen = false;

    if (xSemaphoreTake(xStateMutex, pdMS_TO_TICKS(100)) == pdTRUE) {
        st = gCtx.state;
        strncpy(userBuf, gCtx.activeUser, sizeof(userBuf) - 1);
        userBuf[sizeof(userBuf) - 1] = '\0';
        doorOpen = gCtx.doorOpen;
        xSemaphoreGive(xStateMutex);
    } else {
        return false;
    }

    JsonDocument doc;
    doc["state"] = doorStateToString(st);
    doc["user"] = userBuf;
    doc["door_open"] = doorOpen;

    char payloadBuf[192];
    serializeJson(doc, payloadBuf, sizeof(payloadBuf));
    return enqueueMqttMessage(TOPIC_DOOR_STATUS, payloadBuf, true);
}

bool publishDoorAlert(const char* type, const char* detail) {
    if (type == nullptr || detail == nullptr) {
        return false;
    }

    JsonDocument doc;
    doc["type"] = type;
    doc["detail"] = detail;

    char payloadBuf[192];
    serializeJson(doc, payloadBuf, sizeof(payloadBuf));
    return enqueueMqttMessage(TOPIC_DOOR_ALERT, payloadBuf, false);
}

void onVisionResultReceived(bool faceValid, const char* user, float score) {
    if (xSemaphoreTake(xStateMutex, pdMS_TO_TICKS(100)) != pdTRUE) {
        return;
    }

    if (gCtx.state == DoorState::LOCKOUT || gCtx.state == DoorState::ALARM) {
        xSemaphoreGive(xStateMutex);
        Serial.println("[MFA] Vision diabaikan karena state LOCKOUT/ALARM");
        return;
    }

    if (faceValid) {
        gCtx.faceValidActive = true;
        strncpy(gCtx.pendingFaceUser, user ? user : "unknown", sizeof(gCtx.pendingFaceUser) - 1);
        gCtx.pendingFaceUser[sizeof(gCtx.pendingFaceUser) - 1] = '\0';
        xSemaphoreGive(xStateMutex);

        if (xFaceWindowTimer != NULL) {
            xTimerReset(xFaceWindowTimer, pdMS_TO_TICKS(20));
        }
        Serial.printf("[MFA] Face valid: user=%s (score=%.2f), window %lu ms aktif...\n",
                      user ? user : "unknown", score, (unsigned long)FACE_WINDOW_MS);
    } else {
        gCtx.faceValidActive = false;
        strncpy(gCtx.pendingFaceUser, "none", sizeof(gCtx.pendingFaceUser) - 1);
        gCtx.pendingFaceUser[sizeof(gCtx.pendingFaceUser) - 1] = '\0';
        xSemaphoreGive(xStateMutex);

        if (xFaceWindowTimer != NULL) {
            xTimerStop(xFaceWindowTimer, pdMS_TO_TICKS(20));
        }
        Serial.printf("[MFA] UNKNOWN face (score=%.2f)\n", score);
    }
}

void onHubCommandReceived(const char* cmd) {
    if (cmd == nullptr || cmd[0] == '\0') {
        return;
    }

    if (strcmp(cmd, CMD_DISARM) == 0) {
        if (xSemaphoreTake(xStateMutex, pdMS_TO_TICKS(100)) != pdTRUE) {
            return;
        }
        gCtx.state = DoorState::DISARMED;
        gCtx.failCount = 0;
        gCtx.faceValidActive = false;
        gCtx.pendingRelock = false;
        gCtx.inGracePeriod = false;
        strncpy(gCtx.pendingFaceUser, "none", sizeof(gCtx.pendingFaceUser) - 1);
        gCtx.pendingFaceUser[sizeof(gCtx.pendingFaceUser) - 1] = '\0';
        strncpy(gCtx.activeUser, "none", sizeof(gCtx.activeUser) - 1);
        gCtx.activeUser[sizeof(gCtx.activeUser) - 1] = '\0';
        xSemaphoreGive(xStateMutex);

        if (xFaceWindowTimer != NULL) xTimerStop(xFaceWindowTimer, pdMS_TO_TICKS(20));
        if (xAutoLockTimer != NULL)   xTimerStop(xAutoLockTimer, pdMS_TO_TICKS(20));
        if (xLockoutTimer != NULL)    xTimerStop(xLockoutTimer, pdMS_TO_TICKS(20));

        publishDoorStatus();
        Serial.println("[CMD] DISARM -> DISARMED");
        return;
    }

    if (strcmp(cmd, CMD_RESET_ALARM) == 0 || strcmp(cmd, CMD_ARM) == 0) {
        if (xSemaphoreTake(xStateMutex, pdMS_TO_TICKS(100)) != pdTRUE) {
            return;
        }

        if (gCtx.state == DoorState::LOCKOUT) {
            xSemaphoreGive(xStateMutex);
            Serial.printf("[CMD] %s diabaikan karena sedang LOCKOUT\n", cmd);
            publishDoorStatus();
            return;
        }

        gCtx.faceValidActive = false;
        strncpy(gCtx.pendingFaceUser, "none", sizeof(gCtx.pendingFaceUser) - 1);
        gCtx.pendingFaceUser[sizeof(gCtx.pendingFaceUser) - 1] = '\0';
        strncpy(gCtx.activeUser, "none", sizeof(gCtx.activeUser) - 1);
        gCtx.activeUser[sizeof(gCtx.activeUser) - 1] = '\0';

        gCtx.doorOpen = (digitalRead(PIN_REED_SWITCH) == REED_OPEN_STATE);
        gCtx.state = DoorState::ARMED;

        if (gCtx.doorOpen) {
            // Tetap enforce pintu harus tertutup saat ARM/RESET_ALARM setelah grace singkat.
            gCtx.pendingRelock = false;
            gCtx.inGracePeriod = true;
            gCtx.graceUntilMs = millis() + SERVO_GRACE_MS;
            xSemaphoreGive(xStateMutex);

            if (xFaceWindowTimer != NULL) xTimerStop(xFaceWindowTimer, pdMS_TO_TICKS(20));
            if (xAutoLockTimer != NULL)   xTimerStop(xAutoLockTimer, pdMS_TO_TICKS(20));

            publishDoorStatus();
            Serial.printf("[CMD] %s -> ARMED (pintu masih terbuka, wajib ditutup!)\n", cmd);
            return;
        }

        gCtx.pendingRelock = false;
        gCtx.inGracePeriod = true;
        gCtx.graceUntilMs = millis() + SERVO_GRACE_MS + 350;
        xSemaphoreGive(xStateMutex);

        if (xFaceWindowTimer != NULL) xTimerStop(xFaceWindowTimer, pdMS_TO_TICKS(20));
        if (xAutoLockTimer != NULL)   xTimerStop(xAutoLockTimer, pdMS_TO_TICKS(20));

        enqueueDoorCommand(DoorCommand::LOCK);
        publishDoorStatus();
        Serial.printf("[CMD] %s -> ARMED\n", cmd);
        return;
    }

    Serial.printf("[CMD] Perintah tidak dikenal: %s\n", cmd);
}

void setup() {
    Serial.begin(115200);
    delay(200);

    Serial.println("==========================================");
    Serial.println("  ESP32S #1 - Door & Perimeter Unit       ");
    Serial.println("==========================================");

    xStateMutex   = xSemaphoreCreateMutex();
    xMqttOutQueue = xQueueCreate(16, sizeof(MqttOutMessage));
    xDoorCmdQueue = xQueueCreate(8, sizeof(DoorCommand));
    xIntrusionSem = xSemaphoreCreateBinary();

    if (xStateMutex == NULL || xMqttOutQueue == NULL ||
        xDoorCmdQueue == NULL || xIntrusionSem == NULL) {
        Serial.println("[ERROR] Gagal membuat objek IPC FreeRTOS!");
        return;
    }

    xFaceWindowTimer = xTimerCreate("FaceWindowTimer", pdMS_TO_TICKS(FACE_WINDOW_MS),
                                    pdFALSE, NULL, faceWindowCallback);
    xAutoLockTimer   = xTimerCreate("AutoLockTimer", pdMS_TO_TICKS(AUTO_LOCK_MS),
                                    pdFALSE, NULL, autoLockCallback);
    xLockoutTimer    = xTimerCreate("LockoutTimer", pdMS_TO_TICKS(LOCKOUT_MS),
                                    pdFALSE, NULL, lockoutCallback);

    if (xFaceWindowTimer == NULL || xAutoLockTimer == NULL || xLockoutTimer == NULL) {
        Serial.println("[ERROR] Gagal membuat Software Timer FreeRTOS!");
        return;
    }

    initDoorIndicators();

    gCtx.inGracePeriod = true;
    gCtx.graceUntilMs = millis() + STARTUP_GRACE_MS;

    initPerimeterSensors();

    xTaskCreatePinnedToCore(vPerimeterReadTask, "TaskPerimeterRead", 4096, NULL, 4, NULL, 1);
    xTaskCreatePinnedToCore(vAccessInputTask,   "TaskAccessInput",   4096, NULL, 3, NULL, 1);
    xTaskCreatePinnedToCore(vDoorControlTask,   "TaskDoorControl",   3072, NULL, 3, NULL, 1);
    xTaskCreatePinnedToCore(vMqttTask,          "TaskMQTT",          8192, NULL, 2, NULL, 0);
    xTaskCreatePinnedToCore(vHeartbeatTask,     "TaskHeartbeat",     3072, NULL, 1, NULL, 1);

    Serial.printf("[ESP32_DOOR] Broker target: %s:%d\n", MQTT_BROKER_IP, MQTT_BROKER_PORT);
}

void loop() {
    vTaskDelay(portMAX_DELAY);
}
