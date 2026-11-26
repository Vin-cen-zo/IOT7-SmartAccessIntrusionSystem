#include <Arduino.h>
#include "mqtt_contract.h"
#include "config.h"

#if __has_include("secrets.h")
#include "secrets.h"
#else
#include "secrets.example.h"
#endif

/**
 * ESP32S #1 — Door & Perimeter Unit (Milik Anggota 2)
 *
 * Referensi kontrak & arsitektur di docs/architecture.md:
 * - 5 FreeRTOS Tasks:
 *   1. TaskPerimeterRead (prio 4, 4096 B) : IntrusionSem dari ISR Reed (GPIO 26) & SW-420 (GPIO 34)
 *   2. TaskDoorControl   (prio 3, 3072 B) : DoorCmdQueue -> kontrol Servo SG90
 *   3. TaskAccessInput   (prio 3, 4096 B) : Polling RFID RC522, Strict 1-to-1 MFA, fail_count, 3 LED
 *   4. TaskMQTT          (prio 2, 8192 B) : WiFi & Mosquitto, MqttOutQueue, vision/result & hub/command
 *   5. TaskHeartbeat     (prio 1, 3072 B) : Publish heartbeat tiap 2000 ms
 * - 3 Software Timers: FaceWindowTimer (15 s), AutoLockTimer (10 s), LockoutTimer (30 s)
 */

void setup() {
    Serial.begin(115200);
    delay(200);
    Serial.println("[ESP32_DOOR] Scaffolding ready");
    Serial.print("[ESP32_DOOR] Broker target: ");
    Serial.println(MQTT_BROKER_IP);
}

void loop() {
    vTaskDelay(pdMS_TO_TICKS(1000));
}
