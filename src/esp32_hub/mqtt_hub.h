#pragma once

#include "freertos/FreeRTOS.h"
#include "freertos/timers.h"

void vMqttHubTask(void* pvParameters);
void vHeartbeatWatchdogCallback(TimerHandle_t xTimer);
