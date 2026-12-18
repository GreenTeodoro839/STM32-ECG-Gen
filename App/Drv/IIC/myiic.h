#ifndef _MYIIC_H
#define _MYIIC_H
#include <stdint.h>
#include "main.h"

/*
 * myiic.h - bit-banged two-wire bus for the CH455 keypad / 7-segment chip.
 *
 * Ported from ECG-IoT User/Drv/IIC/myiic.h (GCC, ALIENTEK STM32F4 example).
 * Changes for ECG-Gen (ARMCC 5):
 *   - Comments translated to English.
 *   - Pin macros use the CubeMX GPIO labels of Core/Inc/main.h
 *     (CH455_SCL / CH455_SDA on PC14 / PC15) instead of bare GPIOC pin
 *     numbers.  The SDA direction switch still writes GPIOC->MODER bit 15
 *     directly (same register field as before).
 */

/* Direction of SDA (PC15): input for reads/ACK, push-pull output otherwise */
#define SDA_IN()  {GPIOC->MODER &= ~(uint32_t)(3u << (15 * 2)); GPIOC->MODER |= (uint32_t)(0u << (15 * 2));}
#define SDA_OUT() {GPIOC->MODER &= ~(uint32_t)(3u << (15 * 2)); GPIOC->MODER |= (uint32_t)(1u << (15 * 2));}

#define IIC_SCL_0  HAL_GPIO_WritePin(CH455_SCL_GPIO_Port, CH455_SCL_Pin, GPIO_PIN_RESET)
#define IIC_SCL_1  HAL_GPIO_WritePin(CH455_SCL_GPIO_Port, CH455_SCL_Pin, GPIO_PIN_SET)

#define IIC_SDA_0  HAL_GPIO_WritePin(CH455_SDA_GPIO_Port, CH455_SDA_Pin, GPIO_PIN_RESET)
#define IIC_SDA_1  HAL_GPIO_WritePin(CH455_SDA_GPIO_Port, CH455_SDA_Pin, GPIO_PIN_SET)

#define READ_SDA   HAL_GPIO_ReadPin(CH455_SDA_GPIO_Port, CH455_SDA_Pin)

/* Two-wire bus operations */
void IIC_Init(void);                /* configure the I/O pins          */
void IIC_Start(void);               /* send START condition            */
void IIC_Stop(void);                /* send STOP condition             */
void IIC_Send_Byte(uint8_t txd);    /* send one byte                   */
uint8_t IIC_Read_Byte(uint8_t ack); /* read one byte                   */
uint8_t IIC_Wait_Ack(void);         /* wait for ACK                    */
void IIC_Ack(void);                 /* send ACK                        */
void IIC_NAck(void);                /* send NACK                       */

/* Declared in the original header; not implemented there or here. */
void IIC_Write_One_Byte(uint8_t daddr, uint8_t addr, uint8_t data);
uint8_t IIC_Read_One_Byte(uint8_t daddr, uint8_t addr);
#endif
