#include "perimeter.h"
#include "door_state.h"
#include "config.h"

#include <cstring>
#include "freertos/task.h"

static volatile bool isrReedTriggered = false;
static volatile bool isrVibTriggered  = false;

static void IRAM_ATTR reedSwitchISR() {
    isrReedTriggered = true;
    BaseType_t xHigherPriorityTaskWoken = pdFALSE;
    if (xIntrusionSem != NULL) {
        xSemaphoreGiveFromISR(xIntrusionSem, &xHigherPriorityTaskWoken);
    }
    portYIELD_FROM_ISR(xHigherPriorityTaskWoken);
}

static void IRAM_ATTR sw420ISR() {
    isrVibTriggered = true;
    BaseType_t xHigherPriorityTaskWoken = pdFALSE;
    if (xIntrusionSem != NULL) {
        xSemaphoreGiveFromISR(xIntrusionSem, &xHigherPriorityTaskWoken);
    }
    portYIELD_FROM_ISR(xHigherPriorityTaskWoken);
}

void initPerimeterSensors() {
    pinMode(PIN_REED_SWITCH, INPUT_PULLUP);
    pinMode(PIN_SW420, INPUT);

    bool initialOpen = (digitalRead(PIN_REED_SWITCH) == REED_OPEN_STATE);
    if (xSemaphoreTake(xStateMutex, pdMS_TO_TICKS(100)) == pdTRUE) {
        gCtx.doorOpen = initialOpen;
        xSemaphoreGive(xStateMutex);
    }

    attachInterrupt(digitalPinToInterrupt(PIN_REED_SWITCH), reedSwitchISR, CHANGE);
    attachInterrupt(digitalPinToInterrupt(PIN_SW420), sw420ISR, RISING);
}

static void handlePendingRelockIfClosed() {
    bool shouldSettle = false;
    if (xSemaphoreTake(xStateMutex, pdMS_TO_TICKS(100)) == pdTRUE) {
        if (gCtx.pendingRelock && !gCtx.doorOpen &&
            gCtx.state != DoorState::DISARMED &&
            gCtx.state != DoorState::LOCKOUT &&
            gCtx.state != DoorState::ALARM) {
            shouldSettle = true;
        }
        xSemaphoreGive(xStateMutex);
    }

    if (!shouldSettle) {
        return;
    }

    Serial.printf("[DOOR] Pintu ditutup, settle %lu ms sebelum kunci...\n",
                  (unsigned long)DOOR_CLOSE_SETTLE_MS);
    vTaskDelay(pdMS_TO_TICKS(DOOR_CLOSE_SETTLE_MS));

    bool executeLock = false;
    if (xSemaphoreTake(xStateMutex, pdMS_TO_TICKS(100)) == pdTRUE) {
        bool stillClosed = (digitalRead(PIN_REED_SWITCH) != REED_OPEN_STATE);
        gCtx.doorOpen = !stillClosed;

        if (stillClosed && gCtx.pendingRelock &&
            gCtx.state != DoorState::DISARMED &&
            gCtx.state != DoorState::LOCKOUT &&
            gCtx.state != DoorState::ALARM) {
            gCtx.pendingRelock = false;
            gCtx.state = DoorState::ARMED;
            strncpy(gCtx.activeUser, "none", sizeof(gCtx.activeUser) - 1);
            gCtx.activeUser[sizeof(gCtx.activeUser) - 1] = '\0';
            gCtx.inGracePeriod = true;
            gCtx.graceUntilMs = millis() + SERVO_GRACE_MS + 350;
            executeLock = true;
        }
        xSemaphoreGive(xStateMutex);
    }

    if (executeLock) {
        enqueueDoorCommand(DoorCommand::LOCK);
        publishDoorStatus();
        Serial.println("[DOOR] Pintu terkunci -> ARMED");
    }
}

void vPerimeterReadTask(void* pvParameters) {
    (void)pvParameters;

    uint32_t lastVibAcceptedMs = 0;

    for (;;) {
        xSemaphoreTake(xIntrusionSem, pdMS_TO_TICKS(100));

        if (isrReedTriggered) {
            vTaskDelay(pdMS_TO_TICKS(DEBOUNCE_REED_MS));
            isrReedTriggered = false;

            bool isOpen = (digitalRead(PIN_REED_SWITCH) == REED_OPEN_STATE);
            bool graceActive = isPerimeterGraceActive();
            bool changed = false;
            bool triggerForcedEntry = false;

            if (xSemaphoreTake(xStateMutex, pdMS_TO_TICKS(100)) == pdTRUE) {
                if (gCtx.doorOpen != isOpen) {
                    gCtx.doorOpen = isOpen;
                    changed = true;
                }

                if (isOpen && gCtx.state == DoorState::ARMED && !graceActive && !gCtx.pendingRelock) {
                    gCtx.state = DoorState::ALARM;
                    gCtx.faceValidActive = false;
                    gCtx.pendingRelock = false;
                    strncpy(gCtx.pendingFaceUser, "none", sizeof(gCtx.pendingFaceUser) - 1);
                    gCtx.pendingFaceUser[sizeof(gCtx.pendingFaceUser) - 1] = '\0';
                    strncpy(gCtx.activeUser, "none", sizeof(gCtx.activeUser) - 1);
                    gCtx.activeUser[sizeof(gCtx.activeUser) - 1] = '\0';
                    triggerForcedEntry = true;
                }
                xSemaphoreGive(xStateMutex);
            }

            if (triggerForcedEntry) {
                if (xFaceWindowTimer != NULL) {
                    xTimerStop(xFaceWindowTimer, pdMS_TO_TICKS(20));
                }
                publishDoorStatus();
                publishDoorAlert(ALERT_FORCED_ENTRY, "reed_opened");
                Serial.println("[ALERT] FORCED_ENTRY terdeteksi (Reed Switch terbuka)!");
            } else if (changed) {
                Serial.printf("[PERIMETER] Status pintu: %s\n", isOpen ? "OPEN" : "CLOSED");
                publishDoorStatus();
                if (!isOpen) {
                    handlePendingRelockIfClosed();
                }
            }
        }

        if (isrVibTriggered) {
            isrVibTriggered = false;
            uint32_t now = millis();

            if (now - lastVibAcceptedMs >= DEBOUNCE_SW420_MS) {
                bool graceActive = isPerimeterGraceActive();
                bool triggerVib = false;

                if (xSemaphoreTake(xStateMutex, pdMS_TO_TICKS(100)) == pdTRUE) {
                    if (gCtx.state == DoorState::ARMED && !graceActive && !gCtx.pendingRelock) {
                        gCtx.state = DoorState::ALARM;
                        gCtx.faceValidActive = false;
                        strncpy(gCtx.pendingFaceUser, "none", sizeof(gCtx.pendingFaceUser) - 1);
                        gCtx.pendingFaceUser[sizeof(gCtx.pendingFaceUser) - 1] = '\0';
                        strncpy(gCtx.activeUser, "none", sizeof(gCtx.activeUser) - 1);
                        gCtx.activeUser[sizeof(gCtx.activeUser) - 1] = '\0';
                        triggerVib = true;
                    }
                    xSemaphoreGive(xStateMutex);
                }

                if (triggerVib) {
                    lastVibAcceptedMs = now;
                    if (xFaceWindowTimer != NULL) {
                        xTimerStop(xFaceWindowTimer, pdMS_TO_TICKS(20));
                    }
                    publishDoorStatus();
                    publishDoorAlert(ALERT_VIBRATION, "vibration_detected");
                    Serial.println("[ALERT] VIBRATION terdeteksi (SW-420)!");
                }
            }
        }

        handlePendingRelockIfClosed();
    }
}
