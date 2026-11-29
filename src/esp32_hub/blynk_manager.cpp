#if __has_include("secrets.h")
#include "secrets.h"
#else
#include "secrets.example.h"
#endif

#include <WiFi.h>
#include <BlynkSimpleEsp32.h>
#include <cstring>
#include "freertos/task.h"

#include "blynk_manager.h"
#include "hub_state.h"

static constexpr size_t ALERT_KIND_COUNT = static_cast<size_t>(BlynkAlertKind::COUNT);

// V0: Switch Arm (1) / Disarm (0)
BLYNK_WRITE(V0) {
    const int value = param.asInt();
    Serial.printf("[BLYNK] V0 diterima: %d\n", value);
    requestRemoteCommand(value == 1 ? CMD_ARM : CMD_DISARM);
}

// V1: Push Button Reset Alarm (hanya eksekusi saat ditekan / == 1)
BLYNK_WRITE(V1) {
    if (param.asInt() == 1) {
        Serial.println("[BLYNK] V1 ditekan -> RESET_ALARM");
        requestRemoteCommand(CMD_RESET_ALARM);
    }
}

// DILARANG memanggil Blynk.syncVirtual(V0) / V1 di sini agar nilai tombol lama
// di cloud tidak menimpa kondisi fisik pintu. Dorong state aktual ke cloud.
BLYNK_CONNECTED() {
    Serial.println("[BLYNK] Terhubung ke Blynk Cloud! Sinkronisasi state aktual...");
    if (xSemaphoreTake(xHubStateMutex, pdMS_TO_TICKS(100)) == pdTRUE) {
        gHubCtx.blynkConnected = true;
        gHubCtx.blynkDirty     = true;
        xSemaphoreGive(xHubStateMutex);
    }
}

BLYNK_DISCONNECTED() {
    Serial.println("[BLYNK] Koneksi ke Blynk Cloud terputus.");
    if (xSemaphoreTake(xHubStateMutex, pdMS_TO_TICKS(100)) == pdTRUE) {
        gHubCtx.blynkConnected = false;
        xSemaphoreGive(xHubStateMutex);
    }
}

void vBlynkTask(void* pvParameters) {
    (void)pvParameters;

    bool     blynkConfigured           = false;
    uint32_t lastConnectAttemptMs      = 0;
    uint32_t lastStateSyncMs           = 0;
    uint32_t lastAlertMs[ALERT_KIND_COUNT] = {0};
    bool     hasSentAlert[ALERT_KIND_COUNT] = {false};

    for (;;) {
        if (WiFi.status() != WL_CONNECTED) {
            vTaskDelay(pdMS_TO_TICKS(500));
            continue;
        }

        if (!blynkConfigured) {
            Blynk.config(BLYNK_AUTH_TOKEN);
            blynkConfigured = true;
            Serial.println("[BLYNK] Blynk.config() siap (non-blocking).");
        }

        if (!Blynk.connected()) {
            uint32_t now = millis();
            if (lastConnectAttemptMs == 0 || (now - lastConnectAttemptMs >= 5000)) {
                lastConnectAttemptMs = now;
                Blynk.connect(1000);
            }
            vTaskDelay(pdMS_TO_TICKS(100));
            continue;
        }

        Blynk.run();

        // 1. Proses antrean notifikasi event security_alert dengan cooldown 15s per tipe
        BlynkAlertMessage alertMsg;
        while (xQueueReceive(xBlynkAlertQueue, &alertMsg, 0) == pdPASS) {
            size_t idx = static_cast<size_t>(alertMsg.kind);
            if (idx >= ALERT_KIND_COUNT) {
                continue;
            }
            uint32_t now = millis();
            if (!hasSentAlert[idx] || (now - lastAlertMs[idx] >= BLYNK_ALERT_COOLDOWN_MS)) {
                hasSentAlert[idx] = true;
                lastAlertMs[idx]  = now;
                Blynk.logEvent("security_alert", alertMsg.message);
                Serial.printf("[BLYNK] Event security_alert terkirim: %s\n", alertMsg.message);
            } else {
                Serial.printf("[BLYNK] Event ditahan cooldown (%s)\n", alertMsg.message);
            }
        }

        // 2. Sinkronisasi V0, V2, V3, V4 saat state berubah (throttle min. 500 ms)
        uint32_t   now       = millis();
        bool       shouldSync = false;
        HubContext snapshot;

        if (now - lastStateSyncMs >= 500) {
            if (xSemaphoreTake(xHubStateMutex, pdMS_TO_TICKS(50)) == pdTRUE) {
                if (gHubCtx.blynkDirty) {
                    snapshot           = gHubCtx;
                    gHubCtx.blynkDirty = false;
                    shouldSync         = true;
                }
                xSemaphoreGive(xHubStateMutex);
            }
        }

        if (shouldSync) {
            lastStateSyncMs = now;
            HubState effective = computeEffectiveHubState(snapshot);

            int v0Val = (snapshot.doorState == HubState::DISARMED) ? 0 : 1;
            int v4Val = (snapshot.doorOnline && !snapshot.sabotageActive) ? 1 : 0;

            Blynk.virtualWrite(V0, v0Val);
            Blynk.virtualWrite(V2, hubStateToBlynkString(effective));
            Blynk.virtualWrite(V3, snapshot.lastEvent);
            Blynk.virtualWrite(V4, v4Val);
        }

        vTaskDelay(pdMS_TO_TICKS(50));
    }
}
