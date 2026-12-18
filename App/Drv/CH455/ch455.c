#include "ch455.h"
#include "myiic.h"

/*
 * CH455 keypad / 7-segment driver (bit-banged I2C through myiic.c).
 *
 * Ported from ECG-IoT User/Drv/CH455/ch455.c (GCC, STM32F429 example code
 * from WCH / ALIENTEK, "for learning use only").
 * Changes for ECG-Gen (ARMCC 5):
 *   - Comments translated to English and indentation changed to 4 spaces.
 *   - No logic changes.  CH455_Key_Read() returns 1..16 for the pressed key
 *     codes 0x44..0x5F and 0 for release codes (bit 6 clear, e.g. 0x25) and
 *     invalid/absent codes.  CH455_ClearDisplay() was already in ECG-IoT.
 *   - Pin definitions live in myiic.h / myiic.c (PC14 SCL, PC15 SDA, both
 *     CubeMX GPIO outputs).
 */

uint8_t CH450_buf[6];                 /* shadow of the 6 digit registers */
const uint8_t BCD_decode_tab[0x10] = {
    0x3F, 0x06, 0x5B, 0x4F, 0x66, 0x6D, 0x7D, 0x07,
    0x7F, 0x6F, 0x77, 0x7C, 0x39, 0x5E, 0x79, 0x71
};

void CH450_Write(uint16_t cmd)        /* write one command */
{
    IIC_Start();                      /* start bus */
    IIC_Send_Byte(((uint8_t)(cmd >> 7) & CH450_I2C_MASK) | CH450_I2C_ADDR1);
    IIC_Wait_Ack();
    IIC_Send_Byte((uint8_t)cmd);      /* send data */
    IIC_Wait_Ack();
    IIC_Stop();                       /* stop bus */
}

void CH450_buf_write(uint16_t cmd)    /* output data or a command, updating the shadow automatically */
{
    if (cmd & 0x1000)
    {   /* data-load commands are mirrored in the shadow buffer */
        CH450_buf[(uint8_t)((cmd >> 8) - 2) & 0x07] = (uint8_t)(cmd & 0xFF);
    }
    CH450_Write(cmd);                 /* send it */
}

/* Write one digit, maintaining the shadow.  index 0..5 corresponds to
 * DIG2..DIG7. */
void CH450_buf_index(uint8_t index, uint8_t dat)
{
    uint16_t cmd;

    CH450_buf[index] = dat;           /* mirror in the shadow buffer */
    cmd = (uint16_t)((CH450_DIG2 + ((uint16_t)index << 8)) | dat);  /* build the command */
    CH450_Write(cmd);                 /* send it */
}

void CH450_set_bit(uint8_t bit_addr)  /* light one segment */
{
    uint8_t byte_addr;

    byte_addr = (uint8_t)((bit_addr & 0x38) >> 3);
    if (byte_addr < 6) CH450_buf_index(byte_addr, (uint8_t)(CH450_buf[byte_addr] | (1u << (bit_addr & 0x07))));
}

void CH450_clr_bit(uint8_t bit_addr)  /* clear one segment */
{
    uint8_t byte_addr;

    byte_addr = (uint8_t)((bit_addr & 0x38) >> 3);
    if (byte_addr < 6) CH450_buf_index(byte_addr, (uint8_t)(CH450_buf[byte_addr] & ~(1u << (bit_addr & 0x07))));
}

/* CH455 initialisation */
void CH455_init(void)
{
    uint8_t i;

    /* CH450/CH455 does not clear the display on reset: blank all digits
     * explicitly, then enable display and keyboard scanning. */
    for (i = 0; i < 6; i++) CH450_buf_index(i, 0);
    CH450_buf_write(CH450_SYSON2);
    /* Refreshing the display later only needs 7 commands: 6 data loads and
     * the system-on command. */
}

/* 7-segment display: digital = 1..4 (left to right), num = 0..9 */
void CH455_Display(uint8_t digital, uint8_t num)
{
    if (digital == 1) {
        CH450_buf_write(CH450_DIG4 | BCD_decode_tab[num]);  /* digit 1 */
    }
    else if (digital == 2) {
        CH450_buf_write(CH450_DIG5 | BCD_decode_tab[num]);  /* digit 2 */
    }
    else if (digital == 3) {
        CH450_buf_write(CH450_DIG6 | BCD_decode_tab[num]);  /* digit 3 */
    }
    else if (digital == 4) {
        CH450_buf_write(CH450_DIG7 | BCD_decode_tab[num]);  /* digit 4 */
    }
}

/* Read key number 1..16; release codes or bus errors return 0. */
uint8_t CH455_Key_Read(void)
{
    uint8_t keycode;

    IIC_Start();
    IIC_Send_Byte(((uint8_t)(CH450_GET_KEY >> 7) & CH450_I2C_MASK) | 0x01 | CH450_I2C_ADDR1);
    IIC_Wait_Ack();
    keycode = IIC_Read_Byte(0);
    IIC_Stop();

    switch (keycode)
    {
        case 0x44: return 1;
        case 0x45: return 2;
        case 0x46: return 3;
        case 0x47: return 4;
        case 0x4C: return 5;
        case 0x4D: return 6;
        case 0x4E: return 7;
        case 0x4F: return 8;
        case 0x54: return 9;
        case 0x55: return 10;
        case 0x56: return 11;
        case 0x57: return 12;
        case 0x5C: return 13;
        case 0x5D: return 14;
        case 0x5E: return 15;
        case 0x5F: return 16;
        default:   return 0;
    }
}

/* Blank all digits but keep the display scan running (keyboard scan rides on it). */
void CH455_ClearDisplay(void)
{
    uint8_t i;

    for (i = 0; i < 6; i++) CH450_buf_index(i, 0);
}
