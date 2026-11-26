#pragma once

#include <Arduino.h>

// ============================================================================
// 1. Pinout Terkunci ESP32S #1 (Door & Perimeter Unit)
// ============================================================================
static constexpr uint8_t PIN_RFID_SS     = 5;
static constexpr uint8_t PIN_RFID_RST    = 4;
static constexpr uint8_t PIN_RFID_SCK    = 18;
static constexpr uint8_t PIN_RFID_MOSI   = 23;
static constexpr uint8_t PIN_RFID_MISO   = 19;

static constexpr uint8_t PIN_SERVO       = 13;
static constexpr uint8_t PIN_REED_SWITCH = 26; // INPUT_PULLUP, interrupt CHANGE
static constexpr uint8_t PIN_SW420       = 34; // Input-only, interrupt RISING

static constexpr uint8_t PIN_LED_GREEN   = 25;
static constexpr uint8_t PIN_LED_YELLOW  = 27;
static constexpr uint8_t PIN_LED_RED     = 32;

// ============================================================================
// 2. Pinout Terkunci ESP32S #2 (Security Hub & Blynk)
// ============================================================================
static constexpr uint8_t PIN_OLED_SDA    = 21;
static constexpr uint8_t PIN_OLED_SCL    = 22;
static constexpr uint8_t OLED_I2C_ADDR   = 0x3C;

static constexpr uint8_t PIN_BUZZER      = 25;
static constexpr uint8_t PIN_HUB_LED_RED = 26;
static constexpr uint8_t PIN_HUB_LED_GREEN = 27;

// ============================================================================
// 3. Konstanta Kalibrasi Hardware (Sesuaikan Saat Kalibrasi Hardware)
// ============================================================================
static constexpr uint8_t REED_OPEN_STATE     = HIGH; // HIGH (NC) atau LOW (NO)
static constexpr uint8_t BUZZER_ACTIVE_LEVEL = LOW;  // LOW atau HIGH tergantung modul 3-pin
static constexpr int     SERVO_LOCK_ANGLE    = 0;    // Sudut posisi terkunci (derajat)
static constexpr int     SERVO_UNLOCK_ANGLE  = 90;   // Sudut posisi terbuka (derajat)

// ============================================================================
// 4. Tabel Pairing Strict 1-to-1 MFA (RFID UID <-> Username)
//    Format UID: uppercase hex 2 digit/byte tanpa spasi (mis. "A1B2C3D4")
//    Format user: lowercase ASCII tanpa spasi sesuai folder dataset
// ============================================================================
struct AuthorizedUser {
    const char* uid;
    const char* user;
};

static constexpr AuthorizedUser AUTHORIZED_USERS[] = {
    {"A1B2C3D4", "andi"}, // Ganti dengan UID fisik kartu/tag RFID user 1
    {"E5F60718", "budi"}  // Ganti dengan UID fisik kartu/tag RFID user 2
};

static constexpr size_t AUTHORIZED_USER_COUNT =
    sizeof(AUTHORIZED_USERS) / sizeof(AUTHORIZED_USERS[0]);
