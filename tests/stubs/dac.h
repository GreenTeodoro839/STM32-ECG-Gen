/* Host-test stub of Core/Inc/dac.h. */
#ifndef __DAC_H__
#define __DAC_H__

#include "main.h"

#define DAC_CHANNEL_1    0u
#define DAC_ALIGN_12B_R  0u

extern DAC_HandleTypeDef hdac;

static inline HAL_StatusTypeDef HAL_DAC_Start_DMA(DAC_HandleTypeDef *h,
                                                  uint32_t ch, uint32_t *buf,
                                                  uint32_t len, uint32_t align)
{
    (void)h; (void)ch; (void)buf; (void)len; (void)align;
    return HAL_OK;
}

#endif /* __DAC_H__ */
