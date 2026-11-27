#include "mqtt_node.h"
#include "door_state.h"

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

static WiFiClient wifiClient;
static PubSubClient mqttClient(wifiClient);

static void mqttCallback(char* topic, byte* payload, unsigned int length) {
    char incomingMessage[256];
    if (length >= sizeof(incomingMessage)) {
        length = sizeof(incomingMessage) - 1;
    }
    memcpy(incomingMessage, payload, length);
    incomingMessage[length] = '\0';

    Serial.printf("[MQTT RX] %s -> %s\n", topic, incomingMessage);

    JsonDocument doc;
    DeserializationError err = deserializeJson(doc, incomingMessage);
    if (err) {
        Serial.printf("[MQTT] JSON parse error: %s\n", err.c_str());
        return;
    }

    if (strcmp(topic, TOPIC_VISION_RESULT) == 0) {
        bool faceValid = doc["face_valid"] | false;
        const char* user = doc["user"] | "unknown";
        float score = doc["score"] | 0.0f;
        onVisionResultReceived(faceValid, user, score);
    } else if (strcmp(topic, TOPIC_HUB_COMMAND) == 0) {
        const char* cmd = doc["cmd"] | "";
        onHubCommandReceived(cmd);
    }
}

void vMqttTask(void* pvParameters) {
    (void)pvParameters;

    WiFi.mode(WIFI_STA);
    WiFi.begin(WIFI_SSID, WIFI_PASS);
    Serial.printf("[WIFI] Menghubungkan ke %s...\n", WIFI_SSID);

    mqttClient.setServer(MQTT_BROKER_IP, MQTT_BROKER_PORT);
    mqttClient.setCallback(mqttCallback);
    mqttClient.setBufferSize(512);

    uint32_t lastWifiAttemptMs = millis();
    uint32_t lastMqttAttemptMs = 0;
    bool wifiWasConnected = false;

    for (;;) {
        if (WiFi.status() != WL_CONNECTED) {
            if (wifiWasConnected) {
                Serial.println("[WIFI] Koneksi terputus, mencoba reconnect...");
                wifiWasConnected = false;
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
            if (lastMqttAttemptMs == 0 || (millis() - lastMqttAttemptMs >= 5000)) {
                lastMqttAttemptMs = millis();
                String clientId = "ESP32_Door_" + String(random(0xffff), HEX);
                Serial.printf("[MQTT] Menghubungkan ke broker %s:%d...\n",
                              MQTT_BROKER_IP, MQTT_BROKER_PORT);

                if (mqttClient.connect(clientId.c_str())) {
                    Serial.println("[MQTT] Terhubung ke broker!");
                    mqttClient.subscribe(TOPIC_VISION_RESULT);
                    mqttClient.subscribe(TOPIC_HUB_COMMAND);
                    publishDoorStatus();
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
            if (!ok) {
                Serial.printf("[MQTT TX] Gagal publish ke %s\n", outMsg.topic);
            }
        }

        vTaskDelay(pdMS_TO_TICKS(50));
    }
}

void vHeartbeatTask(void* pvParameters) {
    (void)pvParameters;

    for (;;) {
        DoorState currentState = DoorState::ARMED;
        if (xSemaphoreTake(xStateMutex, pdMS_TO_TICKS(100)) == pdTRUE) {
            currentState = gCtx.state;
            xSemaphoreGive(xStateMutex);
        }

        JsonDocument doc;
        doc["uptime"] = millis() / 1000UL;
        doc["state"] = doorStateToString(currentState);

        char payloadBuf[192];
        serializeJson(doc, payloadBuf, sizeof(payloadBuf));
        enqueueMqttMessage(TOPIC_DOOR_HEARTBEAT, payloadBuf, false);

        vTaskDelay(pdMS_TO_TICKS(HEARTBEAT_INTERVAL_MS));
    }
}
