#include <Arduino.h>
#include "mqtt_contract.h"
#include "config.h"

#if __has_include("secrets.h")
#include "secrets.h"
#else
#include "secrets.example.h"
#endif

/**
 * ESP32S #2 — Security Hub & Blynk Gateway (Milik Anggota 3)
 *
 * Referensi kontrak & arsitektur di docs/architecture.md:
 * - 4 FreeRTOS Tasks:
 *   1. TaskAlarmManager (prio 4, 3072 B) : AlarmEventQueue -> pola Buzzer 3-pin & LED Darurat/Status
 *   2. TaskMQTT         (prio 3, 8192 B) : WiFi & Mosquitto, reset HeartbeatWatchdogTimer, publish command
 *   3. TaskDisplay      (prio 2, 4096 B) : Render 4 baris OLED SSD1306 dengan DisplayMutex
 *   4. TaskBlynk        (prio 1, 8192 B) : Blynk.config() non-blocking, V0-V4, event security_alert (cooldown 15 s)
 * - Software Timer: HeartbeatWatchdogTimer (7000 ms) -> SABOTAGE! hanya jika mqttClient.connected() == true
 */

void setup() {
    Serial.begin(115200);
    delay(200);
    Serial.println("[ESP32_HUB] Scaffolding ready");
    Serial.print("[ESP32_HUB] Broker target: ");
    Serial.println(MQTT_BROKER_IP);
}

void loop() {
    vTaskDelay(pdMS_TO_TICKS(1000));
}
