#ifndef _CH455_H
#define _CH455_H
#include <stdint.h>

/* CH455 4x4 keypad controller + 4-digit 7-segment driver (WCH CH455/CH455H).
 *
 * Ported from ECG-IoT User/Drv/CH455/ch455.h (GCC, example code from WCH /
 * ALIENTEK, "for learning use only").
 * Changes for ECG-Gen (ARMCC 5): comments translated to English;
 * "stdint.h" included as a system header; no code changes.
 */

/* ---------------- Constants ---------------- */

/* Common CH450/CH455 command codes (for I2C compatibility the high 8 bits
 * are shifted right by one when put on the bus). */
#define CH450_SYSOFF    0x0400                  /* display off                         */
#define CH450_SYSON1    0x0401                  /* display on                          */
#define CH450_SYSON2    0x0403                  /* display on + keyboard scan on       */
#define CH450_GET_KEY   0x0700                  /* read key code                       */
#define CH450_DIG2      0x1200                  /* digit 2 (needs 8 data bits added)   */
#define CH450_DIG3      0x1300                  /* digit 3                             */
#define CH450_DIG4      0x1400                  /* digit 4                             */
#define CH450_DIG5      0x1500                  /* digit 5                             */
#define CH450_DIG6      0x1600                  /* digit 6                             */
#define CH450_DIG7      0x1700                  /* digit 7                             */

/* CH455 interface */
#define CH450_I2C_ADDR1 0x40                    /* CH450/CH455 I2C slave address       */
#define CH450_I2C_MASK  0x3E                    /* high-byte command mask              */

/* Valid key codes */
#define CH450_KEY_MIN   0x42
#define CH450_KEY_MAX   0x7F

void CH450_Write(uint16_t cmd);                     /* send an operation command to the CH455 */
void CH450_buf_write(uint16_t cmd);
void CH450_buf_index(uint8_t index, uint8_t dat);
void CH450_set_bit(uint8_t bit_addr);
void CH450_clr_bit(uint8_t bit_addr);
/* Public interface */
extern void CH455_init(void);
extern uint8_t CH455_Key_Read(void);                /* 1..16 on a press, 0 for release/invalid codes */
extern void CH455_Display(uint8_t digital, uint8_t num);
extern void CH455_ClearDisplay(void);
#endif
