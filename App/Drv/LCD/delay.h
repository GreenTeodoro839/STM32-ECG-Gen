#ifndef _DELAY_H
#define _DELAY_H
#include <stdint.h>

/* delay.h - blocking delays for the ported LCD / CH455 drivers.
 *
 * Ported from ECG-IoT User/Drv/LCD/delay.h (GCC, FreeRTOS + TIM7, based on
 * the ALIENTEK STM32F429 examples).
 * Changes for ECG-Gen (bare-metal C99, ARMCC 5):
 *   - FreeRTOS / TIM7 dependency removed.  delay.c now uses the Cortex-M4
 *     DWT cycle counter for microseconds and HAL_Delay() (SysTick) for
 *     milliseconds.  Only call these from thread (main loop) context, after
 *     HAL_Init().
 *   - Comments translated to English.
 */
void delay_ms(uint16_t ms);
void delay_us(uint32_t us);
#endif
