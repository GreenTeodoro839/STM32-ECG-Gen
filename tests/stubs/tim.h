/* Host-test stub of Core/Inc/tim.h. */
#ifndef __TIM_H__
#define __TIM_H__

#include "main.h"

extern TIM_HandleTypeDef htim6;

static inline HAL_StatusTypeDef HAL_TIM_Base_Start(TIM_HandleTypeDef *h)
{
    (void)h;
    return HAL_OK;
}

#endif /* __TIM_H__ */
