# 在 STM32CubeMX 里正确配置 ECG-Gen

目标：让 CubeMX 自己生成正确的 DAC + DMA + TIM6 + USB CDC 代码，**不手改 `.ioc`、不靠生成后脚本修补**。

本文按 STM32CubeMX 6.18.x（STM32F429IGT6）的界面写。英文界面标签在括号里。

---

## 0. 打开工程

1. 关闭当前 CubeMX 里所有其他工程，重新打开 `ECG-Gen.ioc`，避免旧内存状态覆盖文件。
2. 如果之前手改过 DAC/DMA，请在第 3 步里**把 DAC 的 DMA 请求删掉再加一次**，让 CubeMX 重新生成这一项。

---

## 1. RCC 和 SYS

左侧 **System Core → RCC**：

- **High Speed Clock (HSE)** → `Crystal/Ceramic Resonator`（板子焊的是 25 MHz 晶振）

左侧 **System Core → SYS**：

- **Debug** → `Serial Wire`
- **Timebase Source** → `SysTick`

---

## 2. 时钟树（Clock Configuration）

打开顶部的 **Clock Configuration** 页，按下面设置：

| 项目 | 值 | 说明 |
|---|---:|---|
| Input frequency | 25 MHz | HSE |
| PLL Source Mux | HSE | |
| PLLM | 25 | 25 MHz / 25 = 1 MHz VCO 输入 |
| PLLN | 336 | VCO = 336 MHz |
| PLLP | /2 | SYSCLK = 168 MHz |
| **PLLQ** | **/7** | **USB = 48 MHz** |
| System Clock Mux | PLLCLK | |
| AHB Prescaler | /1 | HCLK = 168 MHz |
| APB1 Prescaler | /4 | 42 MHz；TIM6 时钟 84 MHz |
| APB2 Prescaler | /2 | 84 MHz |

检查时钟树下方 **USB OTG FS** 节点必须显示 **48.000000 MHz**。

> 为什么不是 180 MHz：F429 的 USB 48 MHz 只能来自 PLLQ。25 MHz 晶振下 180 MHz 需要 VCO=360 MHz，360/48 = 7.5，PLLQ 不能是整数，所以 USB 无法得到精确 48 MHz。把主频降到 168 MHz（VCO=336，Q=7）是 ST 官方 F429 Discovery 的标准做法，对本项目没有性能影响。

如果 CubeMX 把 USB 时钟显示成 84 MHz，就是 PLLQ 还在 /4，改成 /7。

---

## 3. DAC + DMA + TIM6（关键）

### 3.1 TIM6

左侧 **Timers → TIM6**：

- 勾选 **Activated**
- **Prescaler** = `41`
- **Counter Mode** = `Up`
- **Counter Period** = `999`
- **Auto-reload preload** = `Disable`（Enable 也可以，不影响）
- **Trigger Event Selection (TRGO)** = `Update Event`

计算：TIM6 时钟 84 MHz，84 MHz / (41+1) / (999+1) = **2000 Hz**。这就是 DAC 的采样率。

### 3.2 DAC OUT1

左侧 **Analog → DAC**：

1. 勾选 **OUT1 Configuration**（对应 PA4）。
2. **Parameter Settings** 页：
   - **Output Buffer** = `Enable`
   - **Trigger** = `Timer 6 Trigger Out event`（即 TIM6 TRGO）
3. **DMA Settings** 页：
   - 如果列表里已有任何 DAC 请求，先选中 → **Remove** 删掉。
   - 点 **Add**，在 **Select** 下拉里选 `DAC1`（有的版本显示 `DAC1_CH1`）。
   - 按下面设置：

| 字段 | 值 |
|---|---|
| DMA Request | DAC1 / DAC1_CH1 |
| Stream | **DMA1 Stream 5** |
| Channel | **Channel 7**（CubeMX 会自动选） |
| Direction | Memory To Peripheral |
| Priority | Low |
| **Mode** | **Circular** ← 必须是 Circular，不是 Normal |
| Increment Address | **Memory**（Peripheral 不递增） |
| Data Width (Peripheral) | **Half Word** |
| Data Width (Memory) | **Half Word** |

4. **NVIC Settings** 页（或 System Core → NVIC）：
   - 勾选 **DMA1 stream5 global interrupt**。
   合成引擎在 DMA 半传输/传输完成中断里生成下一段波形，所以这个中断必须开。

> 常见报错 **“the DAC1 DMA request was not loaded”**：说明 DAC OUT1 没有被真正启用，或者 DMA 请求不是在这个界面里 Add 出来的。回到 3.2 重新勾选 OUT1，重新 Add DMA 请求，Mode 选 Circular。

### 3.3 为什么不直接放一个完整波形表循环播放？

本项目要实时改心率、幅度、节律，所以 DMA 缓冲区由 CPU 在中断里按心拍模板合成；DMA 只负责把双缓冲连续送到 DAC。Circular 模式保证 DMA 永不停止。

---

## 4. USB CDC（虚拟串口）

### 4.1 USB_OTG_FS

左侧 **Connectivity → USB_OTG_FS**：

- **Mode** 勾选 **Device_Only**
- **Speed** = `Full Speed`
- **Activate VBUS sensing** **取消勾选**（板上没有把 VBUS 检测接到 PA9；如果勾选，设备可能不枚举）
- 引脚 PA11 (DM)、PA12 (DP) 由 CubeMX 自动分配成绿色

### 4.2 USB_DEVICE 中间件

左侧 **Middleware → USB_DEVICE**：

- **Class for FS IP** → `Communication Device Class (Virtual Port Com)`（或 `CDC (Virtual Port Com)`）

保持其他默认。NVIC 里 **OTG_FS global interrupt** 应该是打开的（CubeMX 默认会开）。

---

## 5. Project Manager（避免生成后缺库）

顶部 **Project Manager** 页：

### Project 标签

- **Project Name**：`ECG-Gen`
- **Project Location**：当前工程所在目录
- **Toolchain / IDE**：`MDK-ARM`，Min Version 选你安装的 `V5.32`
- **Application Structure**：`Advanced`（保持原来的结构）

### Code Generator 标签

- 勾选 **Generate peripheral initialization as a pair of '.c/.h' files per peripheral**
- 勾选 **Keep User Code when re-generating**
- **Library Copy** 选择：**Copy all used libraries into the project folder**
  - 这一项很关键：之前只生成 LICENSE、没有 `usbd_core.c` 等文件，就是因为库拷贝方式不对。
- 勾选 **Delete previously generated files when not re-generated**（可选）

### Advanced Settings

保持默认（HAL 驱动）。

---

## 6. Generate Code

点右上角 **GENERATE CODE**。

生成完成后先做 4 个抽查：

1. `Core/Src/dac.c` 里：
   ```c
   hdma_dac1.Init.Mode = DMA_CIRCULAR;
   ```
   不是 `DMA_NORMAL`。
2. `Core/Src/tim.c` 里：
   ```c
   htim6.Init.Prescaler = 41;
   htim6.Init.Period = 999;
   ```
3. `Core/Src/main.c` 里：
   ```c
   RCC_OscInitStruct.PLL.PLLQ = 7;
   ```
4. `Middlewares/ST/STM32_USB_Device_Library/Core/Src/usbd_core.c`、`Class/CDC/Src/usbd_cdc.c` 存在（不是只有 LICENSE.txt）。

如果第 1 项是 `DMA_NORMAL`，说明 3.2 的 DMA Mode 没选 Circular，回去改；如果第 4 项缺文件，说明 Project Manager 的 Library Copy 没选 “Copy all used libraries”。

---

## 7. 在 Keil 里加入 App 源码（正常工程操作）

CubeMX 重新生成 `MDK-ARM/ECG-Gen.uvprojx` 后，App 分组可能不在工程里。用 Keil 图形界面加：

1. 打开 `MDK-ARM/ECG-Gen.uvprojx`。
2. **Project → Manage → Project Items… → Groups**：
   - **New (Insert)** → 组名 `Application/User/App`
   - 选中该组 → **Add Files…** → 加入：
     - `App/Src/ecg_engine.c`
     - `App/Src/ecg_proto.c`
     - `App/Src/ecg_templates.c`
3. **Options for Target → C/C++ → Include Paths**，添加：
   ```
   ..\App\Inc
   ```
4. 编译（F7）。

这属于正常的“把应用源码加入工程”，不是修改 CubeMX 生成的文件。

---

## 8. USER CODE 钩子（CubeMX 会保留）

CubeMX 的 “Keep User Code” 会保留这些区域；如果重新建工程，把下面几处补上即可：

`Core/Src/main.c`：
```c
/* USER CODE BEGIN Includes */
#include "ecg_engine.h"
#include "ecg_proto.h"
/* USER CODE END Includes */

/* USER CODE BEGIN 2 */
EcgEngine_Init();
EcgProto_Init();
EcgEngine_Start();      /* TIM6 -> DAC1(PA4) DMA, 2 kSa/s */
/* USER CODE END 2 */

/* USER CODE BEGIN 3 */
EcgProto_Task();
/* USER CODE END 3 */
```

`USB_DEVICE/App/usbd_cdc_if.c`：
```c
/* USER CODE BEGIN INCLUDE */
#include "ecg_proto.h"
/* USER CODE END INCLUDE */

/* USER CODE BEGIN 6 */
EcgProto_Rx(Buf, *Len);
USBD_CDC_SetRxBuffer(&hUsbDeviceFS, &Buf[0]);
USBD_CDC_ReceivePacket(&hUsbDeviceFS);
return (USBD_OK);
/* USER CODE END 6 */

/* USER CODE BEGIN 13 */
EcgProto_TxCplt();
/* USER CODE END 13 */
```

---

## 9. 生成后的验收

在工程根目录运行只读检查脚本：

```sh
python tools/check_cubemx.py
```

它会逐项核对：

- 25 MHz HSE / PLLQ=7 / 168 MHz / USB 48 MHz
- DAC1 OUT1 + TIM6 TRGO
- DMA1 Stream5 Channel7 + Circular
- TIM6 41/999
- USB CDC、PA11/PA12、VBUS sensing OFF
- NVIC DMA/OTG
- USB 中间件文件存在
- MDK 工程引用完整
- 生成的 `main.c/dac.c/tim.c` 与 `.ioc` 一致

全绿后再编译、烧录。

---

## 10. 临时手段已清理

你按本文重新生成并确认后，已经删除了下面两处兜底，固件现在完全依赖 CubeMX 生成的配置：

1. ~~`tools/post_generate.py`~~：已删除，不再使用；
2. ~~`App/Src/ecg_engine.c` 的 `EcgEngine_Start()` 里运行时强制 `DMA_CIRCULAR` 的代码~~：已删除。

当前 `dac.c` 的 `DMA_CIRCULAR` 由 CubeMX 正常生成，`docs/cubemx-setup.md` 就是以后重新生成时的操作依据。
