#include "alarm_manager.h"
#include "hub_state.h"
#include "config.h"

#include "freertos/task.h"

static inline void setBuzzer(bool on) {
    const uint8_t offLevel = (BUZZER_ACTIVE_LEVEL == LOW) ? HIGH : LOW;
    digitalWrite(PIN_BUZZER, on ? BUZZER_ACTIVE_LEVEL : offLevel);
}

static inline void setRedLed(bool on) {
    digitalWrite(PIN_HUB_LED_RED, on ? HIGH : LOW);
}

static inline void setGreenLed(bool on) {
    digitalWrite(PIN_HUB_LED_GREEN, on ? HIGH : LOW);
}

void vAlarmManagerTask(void* pvParameters) {
    (void)pvParameters;

    pinMode(PIN_BUZZER, OUTPUT);
    pinMode(PIN_HUB_LED_RED, OUTPUT);
    pinMode(PIN_HUB_LED_GREEN, OUTPUT);

    setBuzzer(false);
    setRedLed(false);
    setGreenLed(false);

    AlarmPattern currentPattern = AlarmPattern::NET_LOST_SILENT;
    uint32_t     patternStartMs = millis();
    uint32_t     lastRedToggleMs = patternStartMs;
    uint32_t     lastGreenToggleMs = patternStartMs;
    uint32_t     lastBuzzerStepMs = patternStartMs;

    bool    redState       = false;
    bool    greenState     = false;
    bool    buzzerState    = false;
    uint8_t lockoutBeepIdx = 0; // 0..5 (3x ON/OFF = 6 half-cycles), >=6 done

    auto applyNewPattern = [&](AlarmPattern next) {
        currentPattern   = next;
        uint32_t now     = millis();
        patternStartMs   = now;
        lastRedToggleMs  = now;
        lastGreenToggleMs = now;
        lastBuzzerStepMs = now;

        switch (currentPattern) {
            case AlarmPattern::NORMAL_ARMED:
                buzzerState = false;
                redState    = false;
                greenState  = true;
                break;

            case AlarmPattern::NORMAL_DISARMED:
                buzzerState = false;
                redState    = false;
                greenState  = true;
                break;

            case AlarmPattern::LOCKOUT_3X_BEEP:
                lockoutBeepIdx = 0;
                buzzerState    = true; // Start first 150ms beep immediately
                redState       = true; // Solid ON during lockout
                greenState     = true;
                break;

            case AlarmPattern::INTRUSION_FAST:
                buzzerState = true;
                redState    = true;
                greenState  = true;
                break;

            case AlarmPattern::SABOTAGE_LONG:
                buzzerState = true;
                redState    = true;
                greenState  = true;
                break;

            case AlarmPattern::NET_LOST_SILENT:
                buzzerState = false;
                redState    = false;
                greenState  = true;
                break;
        }

        setBuzzer(buzzerState);
        setRedLed(redState);
        setGreenLed(greenState);
    };

    applyNewPattern(AlarmPattern::NET_LOST_SILENT);

    for (;;) {
        AlarmPattern incoming;
        if (xQueueReceive(xAlarmEventQueue, &incoming, pdMS_TO_TICKS(20)) == pdPASS) {
            // Always re-trigger LOCKOUT_3X_BEEP if a new lockout event arrives;
            // otherwise only reset timers if the pattern actually changed.
            if (incoming != currentPattern || incoming == AlarmPattern::LOCKOUT_3X_BEEP) {
                applyNewPattern(incoming);
            }
        }

        uint32_t now = millis();

        switch (currentPattern) {
            case AlarmPattern::NORMAL_ARMED:
                // Static: buzzer OFF, red OFF, green ON
                break;

            case AlarmPattern::NORMAL_DISARMED:
                // Green LED slow blink (1000 ms)
                if (now - lastGreenToggleMs >= 1000) {
                    lastGreenToggleMs = now;
                    greenState = !greenState;
                    setGreenLed(greenState);
                }
                break;

            case AlarmPattern::LOCKOUT_3X_BEEP:
                // 3x short beep (150 ms ON / 150 ms OFF), then silent; Red solid ON
                if (lockoutBeepIdx < 5) {
                    if (now - lastBuzzerStepMs >= 150) {
                        lastBuzzerStepMs = now;
                        lockoutBeepIdx++;
                        buzzerState = (lockoutBeepIdx % 2 == 0);
                        setBuzzer(buzzerState);
                    }
                } else if (buzzerState) {
                    buzzerState = false;
                    setBuzzer(false);
                }
                break;

            case AlarmPattern::INTRUSION_FAST:
                // Fast continuous beep (200 ms ON / 200 ms OFF) + Red fast blink (200 ms)
                if (now - lastBuzzerStepMs >= 200) {
                    lastBuzzerStepMs = now;
                    buzzerState = !buzzerState;
                    setBuzzer(buzzerState);
                }
                if (now - lastRedToggleMs >= 200) {
                    lastRedToggleMs = now;
                    redState = !redState;
                    setRedLed(redState);
                }
                break;

            case AlarmPattern::SABOTAGE_LONG: {
                // Repeating long beep (700 ms ON / 300 ms OFF) + Red slow blink (500 ms)
                const uint32_t buzzerDur = buzzerState ? 700 : 300;
                if (now - lastBuzzerStepMs >= buzzerDur) {
                    lastBuzzerStepMs = now;
                    buzzerState = !buzzerState;
                    setBuzzer(buzzerState);
                }
                if (now - lastRedToggleMs >= 500) {
                    lastRedToggleMs = now;
                    redState = !redState;
                    setRedLed(redState);
                }
                break;
            }

            case AlarmPattern::NET_LOST_SILENT:
                // Silent buzzer, Red OFF, Green fast blink (200 ms)
                if (now - lastGreenToggleMs >= 200) {
                    lastGreenToggleMs = now;
                    greenState = !greenState;
                    setGreenLed(greenState);
                }
                break;
        }
    }
}
