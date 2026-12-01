#include "access_input.h"
#include "door_state.h"
#include "config.h"

#include <SPI.h>
#include <MFRC522.h>
#include <cstring>
#include <cctype>
#include "freertos/task.h"

static MFRC522 rfid(PIN_RFID_SS, PIN_RFID_RST);

static String formatUidHex(const MFRC522::Uid& uid) {
    String out;
    out.reserve(uid.size * 2);
    for (byte i = 0; i < uid.size; i++) {
        if (uid.uidByte[i] < 0x10) {
            out += '0';
        }
        out += String(uid.uidByte[i], HEX);
    }
    out.toUpperCase();
    return out;
}

static const char* findUserByUid(const char* uidHex) {
    if (uidHex == nullptr) {
        return nullptr;
    }
    for (size_t i = 0; i < AUTHORIZED_USER_COUNT; i++) {
        if (strcasecmp(AUTHORIZED_USERS[i].uid, uidHex) == 0) {
            return AUTHORIZED_USERS[i].user;
        }
    }
    return nullptr;
}

static void processUidTap(const char* uidHex) {
    if (uidHex == nullptr || uidHex[0] == '\0') {
        return;
    }

    const char* matchedUser = findUserByUid(uidHex);

    if (xSemaphoreTake(xStateMutex, pdMS_TO_TICKS(100)) != pdTRUE) {
        return;
    }

    if (gCtx.state == DoorState::LOCKOUT || gCtx.state == DoorState::ALARM) {
        xSemaphoreGive(xStateMutex);
        Serial.printf("[MFA] Tap %s diabaikan (state %s)\n",
                      uidHex, doorStateToString(gCtx.state));
        return;
    }

    bool faceOk = gCtx.faceValidActive;
    bool pairMatch = (matchedUser != nullptr) && faceOk &&
                     (strcmp(matchedUser, gCtx.pendingFaceUser) == 0);

    if (pairMatch) {
        gCtx.failCount = 0;
        gCtx.faceValidActive = false;
        gCtx.pendingRelock = false;
        strncpy(gCtx.pendingFaceUser, "none", sizeof(gCtx.pendingFaceUser) - 1);
        gCtx.pendingFaceUser[sizeof(gCtx.pendingFaceUser) - 1] = '\0';

        strncpy(gCtx.activeUser, matchedUser, sizeof(gCtx.activeUser) - 1);
        gCtx.activeUser[sizeof(gCtx.activeUser) - 1] = '\0';
        gCtx.state = DoorState::UNLOCKED;
        xSemaphoreGive(xStateMutex);

        if (xFaceWindowTimer != NULL) {
            xTimerStop(xFaceWindowTimer, pdMS_TO_TICKS(20));
        }
        if (xAutoLockTimer != NULL) {
            xTimerReset(xAutoLockTimer, pdMS_TO_TICKS(20));
        }

        enqueueDoorCommand(DoorCommand::UNLOCK);
        publishDoorStatus();
        Serial.printf("[MFA] ACCESS GRANTED: user=%s uid=%s\n", matchedUser, uidHex);
        return;
    }

    gCtx.failCount++;
    uint8_t fails = gCtx.failCount;

    if (fails >= MAX_AUTH_FAILS) {
        gCtx.failCount = 0;
        gCtx.faceValidActive = false;
        strncpy(gCtx.pendingFaceUser, "none", sizeof(gCtx.pendingFaceUser) - 1);
        gCtx.pendingFaceUser[sizeof(gCtx.pendingFaceUser) - 1] = '\0';
        strncpy(gCtx.activeUser, "none", sizeof(gCtx.activeUser) - 1);
        gCtx.activeUser[sizeof(gCtx.activeUser) - 1] = '\0';
        gCtx.state = DoorState::LOCKOUT;
        xSemaphoreGive(xStateMutex);

        if (xFaceWindowTimer != NULL) {
            xTimerStop(xFaceWindowTimer, pdMS_TO_TICKS(20));
        }
        if (xLockoutTimer != NULL) {
            xTimerReset(xLockoutTimer, pdMS_TO_TICKS(20));
        }

        publishDoorStatus();
        publishDoorAlert(ALERT_BRUTE_FORCE, "invalid_attempts_3x");
        Serial.printf("[MFA] LOCKOUT %lu ms! (uid=%s)\n",
                      (unsigned long)LOCKOUT_MS, uidHex);
        return;
    }

    const char* reason = !faceOk ? "wajah belum valid"
                       : (matchedUser == nullptr) ? "UID tidak terdaftar"
                                                  : "UID bukan milik user wajah";
    xSemaphoreGive(xStateMutex);
    Serial.printf("[MFA] DITOLAK (%s) uid=%s | fail=%u/%u\n",
                  reason, uidHex, fails, MAX_AUTH_FAILS);
}

void faceWindowCallback(TimerHandle_t xTimer) {
    (void)xTimer;

    if (xSemaphoreTake(xStateMutex, pdMS_TO_TICKS(100)) != pdTRUE) {
        return;
    }
    if (gCtx.faceValidActive) {
        gCtx.faceValidActive = false;
        strncpy(gCtx.pendingFaceUser, "none", sizeof(gCtx.pendingFaceUser) - 1);
        gCtx.pendingFaceUser[sizeof(gCtx.pendingFaceUser) - 1] = '\0';
        Serial.println("[MFA] Face window habis, silakan scan wajah ulang");
    }
    xSemaphoreGive(xStateMutex);
}

void autoLockCallback(TimerHandle_t xTimer) {
    (void)xTimer;

    if (xSemaphoreTake(xStateMutex, pdMS_TO_TICKS(100)) != pdTRUE) {
        return;
    }

    if (gCtx.state != DoorState::UNLOCKED) {
        xSemaphoreGive(xStateMutex);
        return;
    }

    if (gCtx.doorOpen) {
        gCtx.pendingRelock = true;
        xSemaphoreGive(xStateMutex);
        Serial.println("[DOOR] CLOSE_DOOR (menunggu pintu ditutup sebelum kunci)");
        publishDoorStatus();
        return;
    }

    gCtx.pendingRelock = false;
    gCtx.state = DoorState::ARMED;
    strncpy(gCtx.activeUser, "none", sizeof(gCtx.activeUser) - 1);
    gCtx.activeUser[sizeof(gCtx.activeUser) - 1] = '\0';
    xSemaphoreGive(xStateMutex);

    enqueueDoorCommand(DoorCommand::LOCK);
    publishDoorStatus();
    Serial.println("[DOOR] Auto-lock aktif -> ARMED");
}

void lockoutCallback(TimerHandle_t xTimer) {
    (void)xTimer;

    if (xSemaphoreTake(xStateMutex, pdMS_TO_TICKS(100)) != pdTRUE) {
        return;
    }

    if (gCtx.state != DoorState::LOCKOUT) {
        xSemaphoreGive(xStateMutex);
        return;
    }

    gCtx.failCount = 0;
    gCtx.faceValidActive = false;
    strncpy(gCtx.pendingFaceUser, "none", sizeof(gCtx.pendingFaceUser) - 1);
    gCtx.pendingFaceUser[sizeof(gCtx.pendingFaceUser) - 1] = '\0';
    strncpy(gCtx.activeUser, "none", sizeof(gCtx.activeUser) - 1);
    gCtx.activeUser[sizeof(gCtx.activeUser) - 1] = '\0';

    if (gCtx.doorOpen) {
        gCtx.pendingRelock = true;
        gCtx.state = DoorState::ARMED;
        xSemaphoreGive(xStateMutex);
        publishDoorStatus();
        Serial.println("[MFA] Lockout selesai, CLOSE_DOOR sebelum kunci");
        return;
    }

    gCtx.pendingRelock = false;
    gCtx.state = DoorState::ARMED;
    xSemaphoreGive(xStateMutex);

    enqueueDoorCommand(DoorCommand::LOCK);
    publishDoorStatus();
    Serial.println("[MFA] Lockout selesai -> ARMED");
}

void vAccessInputTask(void* pvParameters) {
    (void)pvParameters;

    SPI.begin(PIN_RFID_SCK, PIN_RFID_MISO, PIN_RFID_MOSI, PIN_RFID_SS);
    rfid.PCD_Init();
    Serial.println("[RFID] RC522 siap (ketik MOCK_UID:<HEX> di Serial untuk simulasi)");

    String lastPhysicalUid = "";
    uint32_t lastPhysicalMs = 0;
    Serial.setTimeout(20);

    for (;;) {
        if (Serial.available() > 0) {
            String line = Serial.readStringUntil('\n');
            line.trim();
            if (line.startsWith("MOCK_UID:")) {
                String uid = line.substring(9);
                uid.trim();
                uid.toUpperCase();
                if (uid.length() > 0) {
                    Serial.printf("[SERIAL] Simulasi tap UID=%s\n", uid.c_str());
                    processUidTap(uid.c_str());
                }
            } else if (line.equalsIgnoreCase("STATUS")) {
                if (xSemaphoreTake(xStateMutex, pdMS_TO_TICKS(100)) == pdTRUE) {
                    Serial.printf(
                        "[STATUS] state=%s user=%s door_open=%d relock=%d face=%d(%s) fail=%u grace=%d reed_raw=%d\n",
                        doorStateToString(gCtx.state),
                        gCtx.activeUser,
                        gCtx.doorOpen ? 1 : 0,
                        gCtx.pendingRelock ? 1 : 0,
                        gCtx.faceValidActive ? 1 : 0,
                        gCtx.pendingFaceUser,
                        gCtx.failCount,
                        gCtx.inGracePeriod ? 1 : 0,
                        digitalRead(PIN_REED_SWITCH)
                    );
                    xSemaphoreGive(xStateMutex);
                }
            }
        }

        if (rfid.PICC_IsNewCardPresent() && rfid.PICC_ReadCardSerial()) {
            String uid = formatUidHex(rfid.uid);
            rfid.PICC_HaltA();
            rfid.PCD_StopCrypto1();

            // tahan tap ganda kalau kartu nempel agak lama
            uint32_t now = millis();
            if (uid != lastPhysicalUid || (now - lastPhysicalMs) >= 1500) {
                lastPhysicalUid = uid;
                lastPhysicalMs = now;
                Serial.printf("[RFID] Kartu terbaca: %s\n", uid.c_str());
                processUidTap(uid.c_str());
            }
        }

        vTaskDelay(pdMS_TO_TICKS(50));
    }
}
