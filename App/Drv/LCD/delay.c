#include "delay.h"
#include "stm32f4xx_hal.h"

/* delay.c - blocking delays for the ported LCD / CH455 drivers.
 *
 * Ported from ECG-IoT User/Drv/LCD/delay.c (GCC, FreeRTOS + TIM7).
 * Changes for ECG-Gen (bare-metal C99, ARMCC 5):
 *   - delay_us() replaced: the TIM7 1 MHz time base of ECG-IoT does not
 *     exist here (SysTick is the only HAL time base).  The Cortex-M4 DWT
 *     cycle counter (168 MHz core clock) is used instead.
 *   - delay_ms() replaced: no RTOS kernel; plain HAL_Delay() (SysTick, 1 ms).
 *     HAL_Delay() needs the SysTick interrupt, so do not call it from an ISR.
 *   - Comments translated to English.
 */

static void delay_dwt_init(void)
{
    if ((DWT->CTRL & DWT_CTRL_CYCCNTENA_Msk) == 0u)
    {
        CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;
        DWT->CYCCNT = 0u;
        DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;
    }
}

void delay_us(uint32_t us)
{
    if (us == 0u)
        return;

    delay_dwt_init();
    /* Cycles per microsecond (168 at 168 MHz).  The subtraction below is
     * unsigned and wraps correctly when CYCCNT rolls over. */
    uint32_t wait = us * (SystemCoreClock / 1000000u);
    uint32_t start = DWT->CYCCNT;

    while ((DWT->CYCCNT - start) < wait)
    {
        /* busy wait */
    }
}

void delay_ms(uint16_t ms)
{
    if (ms == 0u)
        return;

    HAL_Delay(ms);
}
