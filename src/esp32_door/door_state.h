#pragma once

#include <Arduino.h>
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/queue.h"
#include "freertos/timers.h"
#include "mqtt_contract.h"

enum class DoorState : uint8_t {
    ARMED,
    DISARMED,
    UNLOCKED,
    LOCKOUT,
    ALARM
};

enum class DoorCommand : uint8_t {
    LOCK,
    UNLOCK
};

struct MqttOutMessage {
    char topic[48];
    char payload[192];
    bool retain;
};

struct SystemContext {
    DoorState state = DoorState::ARMED;
    char activeUser[32] = "none";
    bool doorOpen = false;
    bool pendingRelock = false;
    bool inGracePeriod = true;
    uint32_t graceUntilMs = 0;
    bool faceValidActive = false;
    char pendingFaceUser[32] = "none";
    uint8_t failCount = 0;
};

extern SemaphoreHandle_t xStateMutex;
extern QueueHandle_t xMqttOutQueue;
extern QueueHandle_t xDoorCmdQueue;
extern SemaphoreHandle_t xIntrusionSem;
extern TimerHandle_t xFaceWindowTimer;
extern TimerHandle_t xAutoLockTimer;
extern TimerHandle_t xLockoutTimer;
extern SystemContext gCtx;

const char* doorStateToString(DoorState state);
bool enqueueMqttMessage(const char* topic, const char* payload, bool retain);
bool enqueueDoorCommand(DoorCommand cmd);
bool isPerimeterGraceActive();
bool publishDoorStatus();
bool publishDoorAlert(const char* type, const char* detail);
void onVisionResultReceived(bool faceValid, const char* user, float score);
void onHubCommandReceived(const char* cmd);
