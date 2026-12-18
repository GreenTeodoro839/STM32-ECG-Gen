#!/usr/bin/env python3
"""Read-only consistency check between ECG-Gen.ioc, generated code and MDK project.

Run after every STM32CubeMX "Generate Code" to catch settings that would
silently break the DAC/DMA/USB build:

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

    # HAL modules
    hal_conf = read(os.path.join(CORE, "Inc", "stm32f4xx_hal_conf.h"))
    for mod in ("HAL_DAC_MODULE_ENABLED", "HAL_PCD_MODULE_ENABLED",
                "HAL_TIM_MODULE_ENABLED", "HAL_DMA_MODULE_ENABLED"):
        must(hal_conf, f"#define {mod}", f"stm32f4xx_hal_conf.h: {mod} missing")

    # MDK project references
    uv = read(os.path.join(ROOT, "MDK-ARM", "ECG-Gen.uvprojx"))
    for f in ("usbd_core.c", "usbd_ctlreq.c", "usbd_ioreq.c", "usbd_cdc.c"):
        must(uv, f, f"MDK project does not reference {f}")
    if "../App/Inc" not in uv:
        warn("MDK project: ../App/Inc is not in IncludePath "
             "(run tools/keil_add_app.py after CubeMX generation)")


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
