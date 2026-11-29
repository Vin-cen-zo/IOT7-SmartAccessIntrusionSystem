#pragma once

#include "freertos/FreeRTOS.h"
#include "freertos/timers.h"

void faceWindowCallback(TimerHandle_t xTimer);
void autoLockCallback(TimerHandle_t xTimer);
void lockoutCallback(TimerHandle_t xTimer);
void vAccessInputTask(void* pvParameters);
