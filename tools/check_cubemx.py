#!/usr/bin/env python3
"""Read-only consistency check between ECG-Gen.ioc, generated code and MDK project.

Run after every STM32CubeMX "Generate Code" (normally tools/cubemx/apply.ps1,
which drives CubeMX in script mode) to catch settings that would silently
break the DAC/DMA/USB build or the board UI baseline (SPI5 LCD, CH455 keypad
and 7-segment display, KEY1/KEY2):

    python tools/check_cubemx.py

Exit code 0 = all checks passed, 1 = at least one problem.
This script never modifies project files or starts CubeMX.
"""

from __future__ import annotations

import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IOC = os.path.join(ROOT, "ECG-Gen.ioc")
CORE = os.path.join(ROOT, "Core")

errors = []
warnings = []


def fail(msg):
    errors.append(msg)


def warn(msg):
    warnings.append(msg)


def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError as exc:
        fail(f"cannot read {os.path.relpath(path, ROOT)}: {exc}")
        return ""


def parse_ioc():
    cfg = {}
    for line in read(IOC).splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            cfg[k] = v
    return cfg


def check_ioc(cfg):
    def eq(key, expected):
        got = cfg.get(key)
        if got != expected:
            fail(f".ioc {key} = {got!r}, expected {expected!r}")

    # ---- DAC / DMA / TIM6 ----
    eq("DAC.DAC_Trigger", "DAC_TRIGGER_T6_TRGO")
    eq("SH.COMP_DAC1_group.0", "DAC_OUT1,DAC_OUT1")
    eq("SH.COMP_DAC1_group.ConfNb", "1")
    eq("Dma.Request0", "DAC1")
    eq("Dma.RequestsNb", "1")
    eq("Dma.DAC1.0.Instance", "DMA1_Stream5")
    eq("Dma.DAC1.0.Mode", "DMA_CIRCULAR")          # NOT DMA_NORMAL
    eq("Dma.DAC1.0.MemInc", "DMA_MINC_ENABLE")
    eq("Dma.DAC1.0.PeriphDataAlignment", "DMA_PDATAALIGN_HALFWORD")
    eq("Dma.DAC1.0.MemDataAlignment", "DMA_MDATAALIGN_HALFWORD")
    eq("TIM6.Prescaler", "41")                    # 84 MHz / 42 = 2 MHz
    eq("TIM6.Period", "999")                      # 2 MHz / 1000 = 2 kHz
    eq("TIM6.TIM_MasterOutputTrigger", "TIM_TRGO_UPDATE")
    if "NVIC.DMA1_Stream5_IRQn" not in cfg:
        fail(".ioc: DMA1_Stream5 IRQ is not enabled")

    # ---- clock: 25 MHz HSE -> 168 MHz SYSCLK, 48 MHz USB ----
    eq("RCC.HSE_VALUE", "25000000")
    eq("RCC.PLLM", "25")
    eq("RCC.PLLN", "336")
    eq("RCC.PLLQ", "7")
    eq("RCC.SYSCLKFreq_VALUE", "168000000")
    eq("RCC.APB1TimFreq_Value", "84000000")
    eq("RCC.48MHZClocksFreq_Value", "48000000")
    eq("RCC.PLLQCLKFreq_Value", "48000000")
    eq("RCC.SYSCLKSource", "RCC_SYSCLKSOURCE_PLLCLK")

    # ---- USB OTG FS device + CDC ----
    eq("PA11.Signal", "USB_OTG_FS_DM")
    eq("PA12.Signal", "USB_OTG_FS_DP")
    eq("USB_OTG_FS.VirtualMode", "Device_Only")
    eq("USB_DEVICE.VirtualMode", "Cdc")
    eq("USB_DEVICE.CLASS_NAME_FS", "CDC")
    if "NVIC.OTG_FS_IRQn" not in cfg:
        fail(".ioc: OTG_FS IRQ is not enabled")

    # ---- board UI: SPI5 LCD, CH455 keypad/7-segment, keys ----
    # "Transmit Only Master" is stored as the pin Mode below; CubeMX emits
    # SPI_DIRECTION_2LINES for the peripheral and must assign only MOSI/SCK.
    eq("SPI5.VirtualType", "VM_MASTER")
    eq("SPI5.Mode", "SPI_MODE_MASTER")
    eq("SPI5.Direction", "SPI_DIRECTION_2LINES")
    eq("SPI5.BaudRatePrescaler", "SPI_BAUDRATEPRESCALER_4")
    eq("SPI5.CalculateBaudRate", "21.0 MBits/s")   # APB2 84 MHz / 4
    eq("SPI5.IPParameters",
       "VirtualType,Mode,Direction,CalculateBaudRate,BaudRatePrescaler")
    if cfg.get("SPI5.NSSPMode", "SPI_NSS_PULSE_DISABLE") != "SPI_NSS_PULSE_DISABLE":
        fail(".ioc: SPI5 NSS pulse management must be disabled")
    eq("PF9.Signal", "SPI5_MOSI")
    eq("PF9.Mode", "TX_Only_Simplex_Unidirect_Master")
    eq("PF9.GPIO_PuPd", "GPIO_PULLUP")
    eq("PH6.Signal", "SPI5_SCK")
    eq("PH6.Mode", "TX_Only_Simplex_Unidirect_Master")
    eq("PH6.GPIO_PuPd", "GPIO_PULLUP")
    if cfg.get("PF9.GPIO_Label") or cfg.get("PH6.GPIO_Label"):
        fail(".ioc: PF9/PH6 must not have a user label")
    # SCK must be PH6, never the auto-assigned PF7.
    for key in ("PF7.Signal", "PF7.Mode", "PF7.GPIO_PuPd", "PF7.Locked"):
        if key in cfg:
            fail(f".ioc: PF7 is assigned ({key}={cfg[key]!r}); SPI5_SCK must stay on PH6")
    if any(k.startswith("Dma.") and "SPI" in v.upper() for k, v in cfg.items()):
        fail(".ioc: SPI5 must not have a DMA request")

    # LCD control lines: push-pull output, pull-up, very high speed.
    # PH7 (LCD_DC) starts high; PH13 (LCD_RST) starts low.
    eq("PH7.Signal", "GPIO_Output")
    eq("PH7.GPIO_Label", "LCD_DC")
    eq("PH7.GPIO_PuPd", "GPIO_PULLUP")
    eq("PH7.GPIO_Speed", "GPIO_SPEED_FREQ_VERY_HIGH")
    eq("PH7.PinState", "GPIO_PIN_SET")
    eq("PH13.Signal", "GPIO_Output")
    eq("PH13.GPIO_Label", "LCD_RST")
    eq("PH13.GPIO_PuPd", "GPIO_PULLUP")
    eq("PH13.GPIO_Speed", "GPIO_SPEED_FREQ_VERY_HIGH")
    eq("PH13.PinState", "GPIO_PIN_RESET")

    # CH455 interrupt: EXTI13 falling edge, pull-up. PC14/PC15 are the
    # OSC32_IN/OSC32_OUT pads (LSE is off); CubeMX names them with the suffix.
    eq("PC13.Signal", "GPXTI13")
    eq("SH.GPXTI13.0", "GPIO_EXTI13")
    eq("SH.GPXTI13.ConfNb", "1")
    eq("PC13.GPIO_Label", "CH455_INT")
    eq("PC13.GPIO_ModeDefaultEXTI", "GPIO_MODE_IT_FALLING")
    eq("PC13.GPIO_PuPd", "GPIO_PULLUP")

    # CH455 bit-banged I2C: push-pull output, pull-up, low speed, start low.
    eq("PC14/OSC32_IN.Signal", "GPIO_Output")
    eq("PC14/OSC32_IN.GPIO_Label", "CH455_SCL")
    eq("PC14/OSC32_IN.GPIO_PuPd", "GPIO_PULLUP")
    eq("PC14/OSC32_IN.GPIO_Speed", "GPIO_SPEED_FREQ_LOW")
    eq("PC14/OSC32_IN.PinState", "GPIO_PIN_RESET")
    eq("PC15/OSC32_OUT.Signal", "GPIO_Output")
    eq("PC15/OSC32_OUT.GPIO_Label", "CH455_SDA")
    eq("PC15/OSC32_OUT.GPIO_PuPd", "GPIO_PULLUP")
    eq("PC15/OSC32_OUT.GPIO_Speed", "GPIO_SPEED_FREQ_LOW")
    eq("PC15/OSC32_OUT.PinState", "GPIO_PIN_RESET")

    # Independent keys: input with pull-up.
    eq("PG6.Signal", "GPIO_Input")
    eq("PG6.GPIO_Label", "KEY1")
    eq("PG6.GPIO_PuPd", "GPIO_PULLUP")
    eq("PG7.Signal", "GPIO_Input")
    eq("PG7.GPIO_Label", "KEY2")
    eq("PG7.GPIO_PuPd", "GPIO_PULLUP")

    # NVIC: add EXTI15_10 (pre-emption 1, sub-priority 0) and touch nothing else.
    eq("NVIC.EXTI15_10_IRQn", r"true\:1\:0\:true\:false\:true\:true\:true\:true")
    eq("NVIC.PriorityGroup", "NVIC_PRIORITYGROUP_4")
    eq("NVIC.ForceEnableDMAVector", "true")
    eq("NVIC.DMA1_Stream5_IRQn", r"true\:0\:0\:false\:false\:true\:false\:true\:true")
    eq("NVIC.OTG_FS_IRQn", r"true\:0\:0\:false\:false\:true\:false\:true\:true")
    eq("NVIC.SysTick_IRQn", r"true\:15\:0\:false\:false\:true\:false\:true\:false")
    expected_irqs = {
        "BusFault_IRQn", "DMA1_Stream5_IRQn", "DebugMonitor_IRQn",
        "EXTI15_10_IRQn", "HardFault_IRQn", "MemoryManagement_IRQn",
        "NonMaskableInt_IRQn", "OTG_FS_IRQn", "PendSV_IRQn", "SVCall_IRQn",
        "SysTick_IRQn", "UsageFault_IRQn",
    }
    got_irqs = {k.split(".", 1)[1] for k in cfg
                if k.startswith("NVIC.") and k.endswith("_IRQn")}
    if got_irqs != expected_irqs:
        extra = sorted(got_irqs - expected_irqs)
        missing = sorted(expected_irqs - got_irqs)
        fail(f".ioc: NVIC IRQ set changed (extra={extra}, missing={missing})")

    # ---- project ----
    eq("ProjectManager.TargetToolchain", "MDK-ARM V5.32")
    eq("ProjectManager.KeepUserCode", "true")
    eq("ProjectManager.CoupleFile", "true")

    # IP list / pin count sanity
    ips = {k: v for k, v in cfg.items() if re.fullmatch(r"Mcu\.IP\d+", k)}
    if str(len(ips)) != cfg.get("Mcu.IPNb"):
        fail(f".ioc: Mcu.IPNb={cfg.get('Mcu.IPNb')} but {len(ips)} Mcu.IPx entries")
    pins = {k: v for k, v in cfg.items() if re.fullmatch(r"Mcu\.Pin\d+", k)}
    if str(len(pins)) != cfg.get("Mcu.PinsNb"):
        fail(f".ioc: Mcu.PinsNb={cfg.get('Mcu.PinsNb')} but {len(pins)} Mcu.Pinx entries")
    for needed in ("DAC", "DMA", "TIM6", "USB_DEVICE", "USB_OTG_FS"):
        if needed not in ips.values():
            fail(f".ioc: IP {needed} missing from Mcu.IPx list")


def check_generated(cfg):
    dac_c = read(os.path.join(CORE, "Src", "dac.c"))
    tim_c = read(os.path.join(CORE, "Src", "tim.c"))
    main_c = read(os.path.join(CORE, "Src", "main.c"))
    it_c = read(os.path.join(CORE, "Src", "stm32f4xx_it.c"))
    usbd_conf_c = read(os.path.join(ROOT, "USB_DEVICE", "Target", "usbd_conf.c"))
    cdc_c = read(os.path.join(ROOT, "USB_DEVICE", "App", "usbd_cdc_if.c"))
    spi_c = read(os.path.join(CORE, "Src", "spi.c"))
    gpio_c = read(os.path.join(CORE, "Src", "gpio.c"))
    main_h = read(os.path.join(CORE, "Inc", "main.h"))
    it_h = read(os.path.join(CORE, "Inc", "stm32f4xx_it.h"))
    # Normalised copies for multi-line generated blocks.
    spi_n = spi_c.replace("\r\n", "\n")
    gpio_n = gpio_c.replace("\r\n", "\n")

    def must(haystack, needle, label):
        if needle not in haystack:
            fail(label)

    must(dac_c, "DAC_TRIGGER_T6_TRGO", "dac.c: DAC is not triggered by TIM6 TRGO")
    must(dac_c, "hdma_dac1.Init.Mode = DMA_CIRCULAR;",
         "dac.c: DAC DMA is not circular (DMA_NORMAL would stop after one buffer)")
    must(dac_c, "DMA_CHANNEL_7", "dac.c: DAC1 has wrong DMA channel")
    must(dac_c, "DMA1_Stream5", "dac.c: DAC1 has wrong DMA stream")
    must(tim_c, "htim6.Init.Prescaler = 41;", "tim.c: TIM6 prescaler is not 41")
    must(tim_c, "htim6.Init.Period = 999;", "tim.c: TIM6 period is not 999")
    must(tim_c, "TIM_TRGO_UPDATE", "tim.c: TIM6 TRGO is not update event")
    must(main_c, "RCC_OscInitStruct.PLL.PLLQ = 7;", "main.c: PLLQ is not 7 (USB 48 MHz)")
    must(main_c, "RCC_OscInitStruct.PLL.PLLSource = RCC_PLLSOURCE_HSE;",
         "main.c: PLL source is not HSE")
    must(main_c, "FLASH_LATENCY_5", "main.c: flash latency for 168 MHz should be 5")
    must(main_c, "MX_DMA_Init();", "main.c: MX_DMA_Init missing")
    must(main_c, "MX_DAC_Init();", "main.c: MX_DAC_Init missing")
    must(main_c, "MX_USB_DEVICE_Init();", "main.c: MX_USB_DEVICE_Init missing")
    if main_c.find("MX_DMA_Init();") > main_c.find("MX_DAC_Init();"):
        fail("main.c: MX_DMA_Init must run before MX_DAC_Init")
    must(it_c, "DMA1_Stream5_IRQHandler", "stm32f4xx_it.c: DMA1_Stream5 IRQ handler missing")
    must(it_c, "OTG_FS_IRQHandler", "stm32f4xx_it.c: OTG_FS IRQ handler missing")
    must(usbd_conf_c, "hpcd_USB_OTG_FS.Init.vbus_sensing_enable = DISABLE;",
         "usbd_conf.c: VBUS sensing must be disabled (board does not wire PA9 VBUS)")
    must(usbd_conf_c, "PCD_SPEED_FULL", "usbd_conf.c: USB FS speed missing")
    must(usbd_conf_c, "__HAL_RCC_USB_OTG_FS_CLK_ENABLE();",
         "usbd_conf.c: USB OTG FS clock not enabled")
    must(cdc_c, "CDC_Receive_FS", "usbd_cdc_if.c: CDC receive callback missing")
    must(cdc_c, "CDC_Transmit_FS", "usbd_cdc_if.c: CDC transmit function missing")

    # ---- board UI: SPI5 Transmit Only Master, 84 MHz APB2 / 4 = 21 Mbit/s ----
    must(spi_c, "void MX_SPI5_Init(void)", "spi.c: MX_SPI5_Init missing")
    for needle, label in (
        ("hspi5.Instance = SPI5;", "spi.c: SPI5 instance missing"),
        ("hspi5.Init.Mode = SPI_MODE_MASTER;", "spi.c: SPI5 is not master"),
        ("hspi5.Init.Direction = SPI_DIRECTION_2LINES;",
         "spi.c: SPI5 direction is not the Transmit Only Master output (SPI_DIRECTION_2LINES)"),
        ("hspi5.Init.DataSize = SPI_DATASIZE_8BIT;", "spi.c: SPI5 is not 8-bit"),
        ("hspi5.Init.CLKPolarity = SPI_POLARITY_LOW;", "spi.c: SPI5 CPOL is not Low"),
        ("hspi5.Init.CLKPhase = SPI_PHASE_1EDGE;", "spi.c: SPI5 CPHA is not 1 Edge"),
        ("hspi5.Init.NSS = SPI_NSS_SOFT;", "spi.c: SPI5 NSS is not software"),
        ("hspi5.Init.BaudRatePrescaler = SPI_BAUDRATEPRESCALER_4;",
         "spi.c: SPI5 prescaler is not 4"),
        ("hspi5.Init.FirstBit = SPI_FIRSTBIT_MSB;", "spi.c: SPI5 is not MSB first"),
        ("hspi5.Init.TIMode = SPI_TIMODE_DISABLE;", "spi.c: SPI5 TI mode is enabled"),
        ("hspi5.Init.CRCCalculation = SPI_CRCCALCULATION_DISABLE;",
         "spi.c: SPI5 CRC is enabled"),
    ):
        must(spi_c, needle, label)
    must(main_c, '#include "spi.h"', "main.c: spi.h include missing")
    must(main_c, "MX_SPI5_Init();", "main.c: MX_SPI5_Init missing")

    # SPI5 must drive only PF9 (MOSI) and PH6 (SCK), with pull-up, and never
    # touch PF7 or use DMA.
    must(spi_n,
         "    /* SPI5 clock enable */\n    __HAL_RCC_SPI5_CLK_ENABLE();",
         "spi.c: SPI5 clock enable missing")
    for block, label in (
        ("    GPIO_InitStruct.Pin = GPIO_PIN_9;\n"
         "    GPIO_InitStruct.Mode = GPIO_MODE_AF_PP;\n"
         "    GPIO_InitStruct.Pull = GPIO_PULLUP;\n"
         "    GPIO_InitStruct.Speed = GPIO_SPEED_FREQ_VERY_HIGH;\n"
         "    GPIO_InitStruct.Alternate = GPIO_AF5_SPI5;\n"
         "    HAL_GPIO_Init(GPIOF, &GPIO_InitStruct);",
         "spi.c: PF9 is not SPI5_MOSI AF push-pull with pull-up"),
        ("    GPIO_InitStruct.Pin = GPIO_PIN_6;\n"
         "    GPIO_InitStruct.Mode = GPIO_MODE_AF_PP;\n"
         "    GPIO_InitStruct.Pull = GPIO_PULLUP;\n"
         "    GPIO_InitStruct.Speed = GPIO_SPEED_FREQ_VERY_HIGH;\n"
         "    GPIO_InitStruct.Alternate = GPIO_AF5_SPI5;\n"
         "    HAL_GPIO_Init(GPIOH, &GPIO_InitStruct);",
         "spi.c: PH6 is not SPI5_SCK AF push-pull with pull-up"),
    ):
        must(spi_n, block, label)
    must(spi_n, "    PF9     ------> SPI5_MOSI\n    PH6     ------> SPI5_SCK\n",
         "spi.c: SPI5 pin comments do not show only PF9=MOSI and PH6=SCK")
    for forbidden in ("SPI5_MISO", "PF7", "GPIO_PIN_7", "GPIOC", "hdma_spi5", "__HAL_LINKDMA"):
        if forbidden in spi_c:
            fail(f"spi.c: unexpected {forbidden!r} (SPI5 is transmit-only on PF9/PH6 without DMA)")

    # ---- board UI: generated gpio.c must match the .ioc pin settings ----
    for mod in ("GPIOC", "GPIOF", "GPIOG", "GPIOH"):
        must(gpio_c, f"__HAL_RCC_{mod}_CLK_ENABLE();",
             f"gpio.c: {mod} port clock not enabled")
    # Initial output levels: DC high, RST/SCL/SDA low.
    for block, label in (
        ("  /*Configure GPIO pin Output Level */\n"
         "  HAL_GPIO_WritePin(LCD_DC_GPIO_Port, LCD_DC_Pin, GPIO_PIN_SET);",
         "gpio.c: LCD_DC (PH7) initial level is not High"),
        ("  /*Configure GPIO pin Output Level */\n"
         "  HAL_GPIO_WritePin(LCD_RST_GPIO_Port, LCD_RST_Pin, GPIO_PIN_RESET);",
         "gpio.c: LCD_RST (PH13) initial level is not Low"),
        ("  /*Configure GPIO pin Output Level */\n"
         "  HAL_GPIO_WritePin(GPIOC, CH455_SCL_Pin|CH455_SDA_Pin, GPIO_PIN_RESET);",
         "gpio.c: CH455_SCL/SDA (PC14/PC15) initial level is not Low"),
        ("  GPIO_InitStruct.Pin = CH455_INT_Pin;\n"
         "  GPIO_InitStruct.Mode = GPIO_MODE_IT_FALLING;\n"
         "  GPIO_InitStruct.Pull = GPIO_PULLUP;\n"
         "  HAL_GPIO_Init(CH455_INT_GPIO_Port, &GPIO_InitStruct);",
         "gpio.c: CH455_INT (PC13) is not falling-edge EXTI with pull-up"),
        ("  GPIO_InitStruct.Pin = CH455_SCL_Pin|CH455_SDA_Pin;\n"
         "  GPIO_InitStruct.Mode = GPIO_MODE_OUTPUT_PP;\n"
         "  GPIO_InitStruct.Pull = GPIO_PULLUP;\n"
         "  GPIO_InitStruct.Speed = GPIO_SPEED_FREQ_LOW;\n"
         "  HAL_GPIO_Init(GPIOC, &GPIO_InitStruct);",
         "gpio.c: CH455_SCL/SDA (PC14/PC15) are not push-pull/pull-up/Low speed"),
        ("  GPIO_InitStruct.Pin = LCD_DC_Pin|LCD_RST_Pin;\n"
         "  GPIO_InitStruct.Mode = GPIO_MODE_OUTPUT_PP;\n"
         "  GPIO_InitStruct.Pull = GPIO_PULLUP;\n"
         "  GPIO_InitStruct.Speed = GPIO_SPEED_FREQ_VERY_HIGH;\n"
         "  HAL_GPIO_Init(GPIOH, &GPIO_InitStruct);",
         "gpio.c: LCD_DC/LCD_RST (PH7/PH13) are not push-pull/pull-up/Very High speed"),
        ("  GPIO_InitStruct.Pin = KEY1_Pin|KEY2_Pin;\n"
         "  GPIO_InitStruct.Mode = GPIO_MODE_INPUT;\n"
         "  GPIO_InitStruct.Pull = GPIO_PULLUP;\n"
         "  HAL_GPIO_Init(GPIOG, &GPIO_InitStruct);",
         "gpio.c: KEY1/KEY2 (PG6/PG7) are not input with pull-up"),
        ("  /* EXTI interrupt init*/\n"
         "  HAL_NVIC_SetPriority(EXTI15_10_IRQn, 1, 0);\n"
         "  HAL_NVIC_EnableIRQ(EXTI15_10_IRQn);",
         "gpio.c: EXTI15_10 must be enabled at pre-emption priority 1, sub-priority 0"),
    ):
        must(gpio_n, block, label)

    # User labels exported in main.h (pin + port, EXTI IRQ alias).
    for macro in (
        "#define CH455_INT_Pin GPIO_PIN_13",
        "#define CH455_INT_GPIO_Port GPIOC",
        "#define CH455_INT_EXTI_IRQn EXTI15_10_IRQn",
        "#define CH455_SCL_Pin GPIO_PIN_14",
        "#define CH455_SCL_GPIO_Port GPIOC",
        "#define CH455_SDA_Pin GPIO_PIN_15",
        "#define CH455_SDA_GPIO_Port GPIOC",
        "#define LCD_DC_Pin GPIO_PIN_7",
        "#define LCD_DC_GPIO_Port GPIOH",
        "#define LCD_RST_Pin GPIO_PIN_13",
        "#define LCD_RST_GPIO_Port GPIOH",
        "#define KEY1_Pin GPIO_PIN_6",
        "#define KEY1_GPIO_Port GPIOG",
        "#define KEY2_Pin GPIO_PIN_7",
        "#define KEY2_GPIO_Port GPIOG",
    ):
        must(main_h, macro, f"main.h: missing {macro!r}")

    # EXTI13 line vector and dispatch to the CH455_INT pin.
    must(it_c, "void EXTI15_10_IRQHandler(void)",
         "stm32f4xx_it.c: EXTI15_10 IRQ handler missing")
    must(it_c, "HAL_GPIO_EXTI_IRQHandler(CH455_INT_Pin);",
         "stm32f4xx_it.c: EXTI15_10 handler does not dispatch CH455_INT_Pin")
    must(it_h, "void EXTI15_10_IRQHandler(void);",
         "stm32f4xx_it.h: EXTI15_10_IRQHandler prototype missing")

    # CubeMX sometimes fails to copy the middleware sources, leaving only
    # LICENSE.txt behind; the MDK project then references missing files.
    mw = os.path.join(ROOT, "Middlewares", "ST", "STM32_USB_Device_Library")
    required = [
        "Core/Src/usbd_core.c",
        "Core/Src/usbd_ctlreq.c",
        "Core/Src/usbd_ioreq.c",
        "Core/Inc/usbd_core.h",
        "Class/CDC/Src/usbd_cdc.c",
        "Class/CDC/Inc/usbd_cdc.h",
    ]
    for rel in required:
        if not os.path.exists(os.path.join(mw, rel)):
            fail(f"USB middleware missing: Middlewares/ST/STM32_USB_Device_Library/{rel}\n"
                 f"       (copy it from the STM32Cube FW_F4 package; see README)")

    # HAL modules (active #define only; SPI5 selects HAL_SPI_MODULE_ENABLED)
    hal_conf = read(os.path.join(CORE, "Inc", "stm32f4xx_hal_conf.h"))
    hal_defines = {line.strip() for line in hal_conf.splitlines()}
    for mod in ("HAL_DAC_MODULE_ENABLED", "HAL_PCD_MODULE_ENABLED",
                "HAL_TIM_MODULE_ENABLED", "HAL_DMA_MODULE_ENABLED",
                "HAL_SPI_MODULE_ENABLED"):
        if f"#define {mod}" not in hal_defines:
            fail(f"stm32f4xx_hal_conf.h: {mod} missing")

    # MDK project references
    uv = read(os.path.join(ROOT, "MDK-ARM", "ECG-Gen.uvprojx"))
    for f in ("usbd_core.c", "usbd_ctlreq.c", "usbd_ioreq.c", "usbd_cdc.c"):
        must(uv, f, f"MDK project does not reference {f}")
    for path in ("../Core/Src/spi.c", "../Drivers/STM32F4xx_HAL_Driver/Src/stm32f4xx_hal_spi.c"):
        must(uv, f"<FilePath>{path}</FilePath>", f"MDK project does not reference {path}")

    # Self-created Keil groups + include paths must survive CubeMX regeneration.
    # All are errors: firmware cannot build without App/Board sources, the
    # ported drivers or their include directories.
    app_group = re.search(r"<GroupName>Application/User/App</GroupName>(.*?)</Group>", uv, re.S)
    if not app_group:
        fail("MDK project: group 'Application/User/App' is missing after regeneration")
    else:
        for src in ("../App/Src/ecg_engine.c", "../App/Src/ecg_proto.c",
                    "../App/Src/ecg_templates.c", "../App/Src/ui.c",
                    "../App/Src/ui_zh_font.c"):
            if f"<FilePath>{src}</FilePath>" not in app_group.group(1):
                fail(f"MDK project: group 'Application/User/App' does not contain {src}")

    # Board group: board.c plus the ported drivers under App/Drv/**, exactly
    # the files the current project lists (no missing and no extra source).
    expected_board_src = {
        "../App/Src/board.c",
        "../App/Drv/CH455/ch455.c",
        "../App/Drv/IIC/myiic.c",
        "../App/Drv/LCD/delay.c",
        "../App/Drv/LCD/lcd.c",
        "../App/Drv/LCD/lcd_init.c",
        "../App/Drv/LCD/lcdfont.c",
    }
    board_group = re.search(r"<GroupName>Application/User/Board</GroupName>(.*?)</Group>", uv, re.S)
    if not board_group:
        fail("MDK project: group 'Application/User/Board' is missing after regeneration")
    else:
        board_src = set(re.findall(r"<FilePath>([^<]+)</FilePath>", board_group.group(1)))
        for src in sorted(expected_board_src - board_src):
            fail(f"MDK project: group 'Application/User/Board' does not contain {src}")
        for src in sorted(board_src - expected_board_src):
            fail(f"MDK project: group 'Application/User/Board' has unexpected source {src}")

    include_paths = {p for value in re.findall(r"<IncludePath>([^<]*)</IncludePath>", uv)
                     for p in value.split(";")}
    for path in ("../App/Inc", "../App/Drv/LCD", "../App/Drv/CH455", "../App/Drv/IIC"):
        if path not in include_paths:
            fail(f"MDK project: {path} is missing from IncludePath after regeneration")


def main() -> int:
    if not os.path.exists(IOC):
        print(f"missing {IOC}")
        return 1
    cfg = parse_ioc()
    check_ioc(cfg)
    check_generated(cfg)
    print("ECG-Gen CubeMX consistency check")
    print("=" * 60)
    if warnings:
        print("WARNINGS:")
        for w in warnings:
            print("  !", w)
    if errors:
        print("ERRORS:")
        for e in errors:
            print("  x", e)
        print(f"\n{len(errors)} problem(s) found.")
        return 1
    print("All checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
