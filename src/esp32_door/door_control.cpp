#include "door_control.h"
#include "door_state.h"
#include "config.h"

#include <ESP32Servo.h>
#include "freertos/task.h"

static Servo doorServo;

void initDoorIndicators() {
    pinMode(PIN_LED_GREEN, OUTPUT);
    pinMode(PIN_LED_YELLOW, OUTPUT);
    pinMode(PIN_LED_RED, OUTPUT);

    digitalWrite(PIN_LED_GREEN, LOW);
    digitalWrite(PIN_LED_YELLOW, LOW);
    digitalWrite(PIN_LED_RED, LOW);
}

void updateDoorIndicators() {
    static DoorState lastState = DoorState::ARMED;
    static uint32_t lastBlinkMs = 0;
    static bool blinkLevel = false;

    DoorState st = DoorState::ARMED;
    bool faceValid = false;

    if (xSemaphoreTake(xStateMutex, pdMS_TO_TICKS(20)) == pdTRUE) {
        st = gCtx.state;
        faceValid = gCtx.faceValidActive;
        xSemaphoreGive(xStateMutex);
    } else {
        return;
    }

    uint32_t now = millis();
    if (st != lastState) {
        lastState = st;
        lastBlinkMs = now;
        blinkLevel = true;
    }

    bool greenOn = false;
    bool yellowOn = false;
    bool redOn = false;

    switch (st) {
        case DoorState::ARMED:
            yellowOn = faceValid;
            break;

        case DoorState::UNLOCKED:
            greenOn = true;
            break;

        case DoorState::DISARMED:
            if (now - lastBlinkMs >= 1000) {
                lastBlinkMs = now;
                blinkLevel = !blinkLevel;
            }
            greenOn = blinkLevel;
            break;

        case DoorState::LOCKOUT:
            redOn = true;
            break;

        case DoorState::ALARM:
            if (now - lastBlinkMs >= 200) {
                lastBlinkMs = now;
                blinkLevel = !blinkLevel;
            }
            redOn = blinkLevel;
            break;
    }

    digitalWrite(PIN_LED_GREEN, greenOn ? HIGH : LOW);
    digitalWrite(PIN_LED_YELLOW, yellowOn ? HIGH : LOW);
    digitalWrite(PIN_LED_RED, redOn ? HIGH : LOW);
}

void vDoorControlTask(void* pvParameters) {
    (void)pvParameters;

    ESP32PWM::allocateTimer(0);
    doorServo.setPeriodHertz(50);
    doorServo.attach(PIN_SERVO, 500, 2400);
    doorServo.write(SERVO_LOCK_ANGLE);
    int lastAngle = SERVO_LOCK_ANGLE;

    if (xSemaphoreTake(xStateMutex, pdMS_TO_TICKS(100)) == pdTRUE) {
        gCtx.inGracePeriod = true;
        gCtx.graceUntilMs = millis() + STARTUP_GRACE_MS;
        xSemaphoreGive(xStateMutex);
    }

    Serial.printf("[DOOR] Servo siap di posisi LOCK (%d deg), startup grace %lu ms\n",
                  SERVO_LOCK_ANGLE, (unsigned long)STARTUP_GRACE_MS);

    for (;;) {
        DoorCommand cmd;
        if (xQueueReceive(xDoorCmdQueue, &cmd, pdMS_TO_TICKS(50)) == pdPASS) {
            if (cmd == DoorCommand::UNLOCK) {
                if (lastAngle != SERVO_UNLOCK_ANGLE) {
                    doorServo.write(SERVO_UNLOCK_ANGLE);
                    lastAngle = SERVO_UNLOCK_ANGLE;
                }
                if (xSemaphoreTake(xStateMutex, pdMS_TO_TICKS(100)) == pdTRUE) {
                    gCtx.inGracePeriod = false;
                    xSemaphoreGive(xStateMutex);
                }
                Serial.printf("[DOOR] Servo UNLOCK (%d deg)\n", SERVO_UNLOCK_ANGLE);
            } else if (cmd == DoorCommand::LOCK) {
                if (xSemaphoreTake(xStateMutex, pdMS_TO_TICKS(100)) == pdTRUE) {
                    gCtx.inGracePeriod = true;
                    gCtx.graceUntilMs = millis() + SERVO_GRACE_MS + 350;
                    xSemaphoreGive(xStateMutex);
                }

                if (lastAngle != SERVO_LOCK_ANGLE) {
                    doorServo.write(SERVO_LOCK_ANGLE);
                    lastAngle = SERVO_LOCK_ANGLE;
                }

                // jeda biar getaran servo ga picu sw420
                vTaskDelay(pdMS_TO_TICKS(350));

                if (xSemaphoreTake(xStateMutex, pdMS_TO_TICKS(100)) == pdTRUE) {
                    gCtx.inGracePeriod = true;
                    gCtx.graceUntilMs = millis() + SERVO_GRACE_MS;
                    xSemaphoreGive(xStateMutex);
                }
                Serial.printf("[DOOR] Servo LOCK (%d deg), grace %lu ms\n",
                              SERVO_LOCK_ANGLE, (unsigned long)SERVO_GRACE_MS);
            }
        }

        isPerimeterGraceActive();
        updateDoorIndicators();
    }
}
