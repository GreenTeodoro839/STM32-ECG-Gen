/* Host-test stub of Core/Inc/main.h.  Only what the engine and protocol
 * sources need; shadows the real header through include-path order. */
#ifndef MAIN_H
#define MAIN_H

#include <stddef.h>
#include <stdint.h>

typedef enum {
    HAL_OK = 0,
    HAL_ERROR = 1,
    HAL_BUSY = 2,
    HAL_TIMEOUT = 3
} HAL_StatusTypeDef;

typedef struct { int unused; } DAC_HandleTypeDef;
typedef struct { int unused; } TIM_HandleTypeDef;

#define __DMB() ((void)0)

void Error_Handler(void);

#endif /* MAIN_H */
