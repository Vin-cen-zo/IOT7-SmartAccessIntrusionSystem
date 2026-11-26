#pragma once

// Topik MQTT Resmi
static constexpr const char* TOPIC_VISION_RESULT  = "security/vision/result";
static constexpr const char* TOPIC_DOOR_STATUS    = "security/door/status";
static constexpr const char* TOPIC_DOOR_ALERT     = "security/door/alert";
static constexpr const char* TOPIC_DOOR_HEARTBEAT = "security/door/heartbeat";
static constexpr const char* TOPIC_HUB_COMMAND    = "security/hub/command";

// Enum State (ESP32 #1 & Hub)
static constexpr const char* STATE_ARMED    = "ARMED";
static constexpr const char* STATE_DISARMED = "DISARMED";
static constexpr const char* STATE_UNLOCKED = "UNLOCKED";
static constexpr const char* STATE_LOCKOUT  = "LOCKOUT";
static constexpr const char* STATE_ALARM    = "ALARM";
static constexpr const char* HUB_STATE_SABOTAGE = "SABOTAGE!";
static constexpr const char* HUB_STATE_NET_LOST = "NET_LOST";

// Enum Alert
static constexpr const char* ALERT_FORCED_ENTRY = "FORCED_ENTRY";
static constexpr const char* ALERT_VIBRATION    = "VIBRATION";
static constexpr const char* ALERT_BRUTE_FORCE  = "BRUTE_FORCE";

// Enum Command
static constexpr const char* CMD_ARM         = "ARM";
static constexpr const char* CMD_DISARM      = "DISARM";
static constexpr const char* CMD_RESET_ALARM = "RESET_ALARM";

// Parameter Waktu & Ambang Terkunci (ms)
static constexpr uint32_t FACE_WINDOW_MS          = 15000;
static constexpr uint32_t AUTO_LOCK_MS            = 10000;
static constexpr uint32_t SERVO_GRACE_MS          = 2000;
static constexpr uint32_t STARTUP_GRACE_MS        = 2000;
static constexpr uint32_t DOOR_CLOSE_SETTLE_MS    = 1000;
static constexpr uint32_t LOCKOUT_MS              = 30000;
static constexpr uint32_t HEARTBEAT_INTERVAL_MS   = 2000;
static constexpr uint32_t HEARTBEAT_WATCHDOG_MS   = 7000;
static constexpr uint32_t DEBOUNCE_SW420_MS       = 500;
static constexpr uint32_t DEBOUNCE_REED_MS        = 200;
static constexpr uint32_t BLYNK_ALERT_COOLDOWN_MS = 15000;
static constexpr uint8_t  MAX_AUTH_FAILS          = 3;
