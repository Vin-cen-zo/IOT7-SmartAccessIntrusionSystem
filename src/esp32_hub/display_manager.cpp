#include "display_manager.h"
#include "hub_state.h"
#include "config.h"

#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <cstring>
#include "freertos/task.h"

static constexpr int SCREEN_WIDTH  = 128;
static constexpr int SCREEN_HEIGHT = 64;

static Adafruit_SSD1306 oledDisplay(SCREEN_WIDTH, SCREEN_HEIGHT, &Wire, -1);

void vDisplayTask(void* pvParameters) {
    (void)pvParameters;

    bool oledReady = false;

    if (xSemaphoreTake(xDisplayMutex, pdMS_TO_TICKS(500)) == pdTRUE) {
        Wire.begin(PIN_OLED_SDA, PIN_OLED_SCL);
        if (oledDisplay.begin(SSD1306_SWITCHCAPVCC, OLED_I2C_ADDR)) {
            oledReady = true;
            oledDisplay.clearDisplay();
            oledDisplay.setTextColor(SSD1306_WHITE);
            oledDisplay.setTextWrap(false);
            oledDisplay.display();
            Serial.println("[OLED] SSD1306 128x64 siap pada 0x3C");
        } else {
            Serial.println("[OLED] Peringatan: SSD1306 tidak terdeteksi, berjalan tanpa layar");
        }
        xSemaphoreGive(xDisplayMutex);
    }

    uint32_t lastRefreshMs = 0;

    for (;;) {
        if (!oledReady) {
            vTaskDelay(pdMS_TO_TICKS(1000));
            continue;
        }

        HubContext snapshot;
        bool       shouldRender = false;
        uint32_t   now          = millis();

        if (xSemaphoreTake(xHubStateMutex, pdMS_TO_TICKS(50)) == pdTRUE) {
            if (gHubCtx.displayDirty || (now - lastRefreshMs >= 500)) {
                snapshot             = gHubCtx;
                gHubCtx.displayDirty = false;
                shouldRender         = true;
            }
            xSemaphoreGive(xHubStateMutex);
        }

        if (shouldRender) {
            lastRefreshMs = now;
            HubState    effectiveState = computeEffectiveHubState(snapshot);
            const char* stateText      = hubStateToDisplayString(effectiveState);

            char evtLine[22];
            snprintf(evtLine, sizeof(evtLine), "EVT: %.16s", snapshot.lastEvent);

            char doorLine[22];
            snprintf(doorLine, sizeof(doorLine), "DOOR:%s | %s",
                     snapshot.doorOnline ? "ON" : "OFF",
                     snapshot.doorOpen ? "OPEN" : "CLOSED");

            if (xSemaphoreTake(xDisplayMutex, pdMS_TO_TICKS(100)) == pdTRUE) {
                oledDisplay.clearDisplay();
                oledDisplay.setTextColor(SSD1306_WHITE);

                // Baris 1 (y=0, kecil): Status konektivitas Hub
                oledDisplay.setTextSize(1);
                oledDisplay.setCursor(0, 0);
                oledDisplay.print(snapshot.mqttConnected ? "HUB [MQTT OK]" : "HUB [NET_LOST]");

                // Baris 2 (y=16, besar): State aktif
                oledDisplay.setTextSize(2);
                oledDisplay.setCursor(0, 16);
                oledDisplay.print(stateText);

                // Baris 3 (y=40, kecil): Event terakhir
                oledDisplay.setTextSize(1);
                oledDisplay.setCursor(0, 40);
                oledDisplay.print(evtLine);

                // Baris 4 (y=54, kecil): Status node pintu
                oledDisplay.setCursor(0, 54);
                oledDisplay.print(doorLine);

                oledDisplay.display();
                xSemaphoreGive(xDisplayMutex);
            }
        }

        vTaskDelay(pdMS_TO_TICKS(100));
    }
}
