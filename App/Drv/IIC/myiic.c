#include "myiic.h"
#include "delay.h"

/*
 * myiic.c - software I2C on CH455_SCL (PC14) / CH455_SDA (PC15).
 *
 * Ported from ECG-IoT User/Drv/IIC/myiic.c (GCC, ALIENTEK STM32F4 example).
 * Changes for ECG-Gen (ARMCC 5):
 *   - Comments translated to English and indentation changed to 4 spaces.
 *   - Pin macros come from the CubeMX labels via myiic.h.
 *   - delay_us() is the DWT-cycle delay of App/Drv/LCD/delay.c (the original
 *     used the TIM7 / FreeRTOS delay; same 1 us timing).
 *   - No logic changes; half-period is 1 us (~250 kbit/s).
 */

/* Bus initialisation: PC14 / PC15 push-pull outputs, pulled up, both high. */
void IIC_Init(void)
{
    GPIO_InitTypeDef GPIO_Initure;

    __HAL_RCC_GPIOC_CLK_ENABLE();

    GPIO_Initure.Pin = GPIO_PIN_14 | GPIO_PIN_15;
    GPIO_Initure.Mode = GPIO_MODE_OUTPUT_PP;
    GPIO_Initure.Pull = GPIO_PULLUP;
    GPIO_Initure.Speed = GPIO_SPEED_FAST;
    HAL_GPIO_Init(GPIOC, &GPIO_Initure);

    IIC_SDA_1;
    IIC_SCL_1;
}

/* START condition */
void IIC_Start(void)
{
    SDA_OUT();       /* SDA as output */
    IIC_SDA_1;
    IIC_SCL_1;
    delay_us(1);
    IIC_SDA_0;       /* START: while SCL is high, SDA falls high to low */
    delay_us(1);
    IIC_SCL_0;       /* hold the bus, ready to send or receive data */
}

/* STOP condition */
void IIC_Stop(void)
{
    SDA_OUT();       /* SDA as output */
    IIC_SCL_0;
    IIC_SDA_0;       /* STOP: while SCL is high, SDA rises low to high */
    delay_us(1);
    IIC_SCL_1;
    delay_us(1);
    IIC_SDA_1;       /* release the bus */
}

/* Wait for ACK.  Returns 1 on timeout (no ACK), 0 when the slave ACKed. */
uint8_t IIC_Wait_Ack(void)
{
    uint8_t ucErrTime = 0;

    SDA_IN();        /* SDA as input */
    IIC_SDA_1;
    delay_us(1);
    IIC_SCL_1;
    delay_us(1);
    while (READ_SDA)
    {
        ucErrTime++;
        if (ucErrTime > 250)
        {
            IIC_Stop();
            return 1;
        }
    }
    IIC_SCL_0;       /* clock low */
    return 0;
}

/* Send ACK */
void IIC_Ack(void)
{
    IIC_SCL_0;
    SDA_OUT();
    IIC_SDA_0;
    delay_us(1);
    IIC_SCL_1;
    delay_us(1);
    IIC_SCL_0;
}

/* Send NACK */
void IIC_NAck(void)
{
    IIC_SCL_0;
    SDA_OUT();
    IIC_SDA_1;
    delay_us(1);
    IIC_SCL_1;
    delay_us(1);
    IIC_SCL_0;
}

/* Send one byte, MSB first. */
void IIC_Send_Byte(uint8_t txd)
{
    uint8_t t;

    SDA_OUT();
    IIC_SCL_0;                        /* hold SCL low to start data transfer */
    for (t = 0; t < 8; t++)
    {
        if (((txd & 0x80) >> 7) == 1)
        {
            IIC_SDA_1;
        }
        else
        {
            IIC_SDA_0;
        }
        txd <<= 1;
        IIC_SCL_1;
        delay_us(1);
        IIC_SCL_0;
        delay_us(1);
    }
}

/* Read one byte; ack=1 sends ACK after it, ack=0 sends NACK. */
uint8_t IIC_Read_Byte(uint8_t ack)
{
    uint8_t i, receive = 0;

    SDA_IN();                         /* SDA as input */
    for (i = 0; i < 8; i++)
    {
        IIC_SCL_0;
        delay_us(1);
        IIC_SCL_1;
        receive <<= 1;
        if (READ_SDA) receive++;
        delay_us(1);
    }
    if (!ack)
        IIC_NAck();                   /* send NACK */
    else
        IIC_Ack();                    /* send ACK */
    return receive;
}
