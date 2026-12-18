/* Host-test stub of USB_DEVICE/App/usbd_cdc_if.h. */
#ifndef __USBD_CDC_IF_H__
#define __USBD_CDC_IF_H__

#include <stdint.h>

/* Implemented by tests/shim.c: copies Len bytes to the capture buffer. */
uint8_t CDC_Transmit_FS(uint8_t *Buf, uint16_t Len);

#endif /* __USBD_CDC_IF_H__ */
