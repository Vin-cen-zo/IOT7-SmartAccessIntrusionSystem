#pragma once

#include <Arduino.h>
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/queue.h"
#include "freertos/timers.h"
#include "mqtt_contract.h"

enum class HubState : uint8_t {
    ARMED,
    DISARMED,
    UNLOCKED,
    LOCKOUT,
    ALARM,
    SABOTAGE,
    NET_LOST
};

enum class AlarmPattern : uint8_t {
    NORMAL_ARMED,
    NORMAL_DISARMED,
    LOCKOUT_3X_BEEP,
    INTRUSION_FAST,
    SABOTAGE_LONG,
    NET_LOST_SILENT
};

enum class BlynkAlertKind : uint8_t {
    FORCED_ENTRY = 0,
    VIBRATION    = 1,
    BRUTE_FORCE  = 2,
    SABOTAGE     = 3,
    COUNT        = 4
};

struct MqttOutMessage {
    char topic[48];
    char payload[192];
    bool retain;
};

struct BlynkAlertMessage {
    BlynkAlertKind kind;
    char message[128];
};

struct HubContext {
    HubState doorState          = HubState::ARMED;
    bool     mqttConnected      = false;
    bool     blynkConnected     = false;
    bool     doorOnline         = false;
    bool     doorOpen           = false;
    bool     sabotageActive     = false;
    char     lastUser[32]       = "none";
    char     lastEvent[48]      = "BOOT";
    uint32_t lastHeartbeatUptime = 0;
    uint32_t lastHeartbeatRxMs  = 0;
    bool     displayDirty       = true;
    bool     blynkDirty         = true;
};

extern SemaphoreHandle_t xHubStateMutex;
extern SemaphoreHandle_t xDisplayMutex;
extern QueueHandle_t     xMqttOutQueue;
extern QueueHandle_t     xAlarmEventQueue;
extern QueueHandle_t     xBlynkAlertQueue;
extern TimerHandle_t     xHeartbeatWatchdogTimer;
extern HubContext        gHubCtx;

HubState     computeEffectiveHubState(const HubContext& ctx);
AlarmPattern computeAlarmPatternForState(HubState state);
const char*  hubStateToDisplayString(HubState state);
const char*  hubStateToBlynkString(HubState state);

bool enqueueMqttMessage(const char* topic, const char* payload, bool retain);
bool enqueueBlynkAlert(BlynkAlertKind kind, const char* message);
void notifyAlarmPattern(AlarmPattern pattern);
void requestRemoteCommand(const char* cmd);
void printHubStatus();
