/* Host-test stub of the USB device core definitions used by ecg_proto.c. */
#ifndef __USBD_DEF_H
#define __USBD_DEF_H

#include <stddef.h>
#include <stdint.h>

#define USBD_STATE_DEFAULT    0x01U
#define USBD_STATE_CONFIGURED 0x03U

typedef enum {
    USBD_OK = 0,
    USBD_BUSY = 1,
    USBD_FAIL = 2
} USBD_StatusTypeDef;

typedef struct {
    volatile uint8_t dev_state;
    void            *pClassData;
} USBD_HandleTypeDef;

#endif /* __USBD_DEF_H */
