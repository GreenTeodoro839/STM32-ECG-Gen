# 在 STM32CubeMX 里正确配置 ECG-Gen

目标：让 CubeMX 自己生成正确的 DAC + DMA + TIM6 + USB CDC + 板载 UI 外设代码，**不手改 `.ioc`、不靠生成后脚本修补**。

> **当前流程（2026-12）：本工程的 CubeMX 改动只用命令行脚本模式应用，不再通过图形界面操作。** 日常只需在仓库根目录依次执行：
>
> 1. `pwsh -NoProfile -File tools\cubemx\apply.ps1` —— 无界面调用 CubeMX（`-q`），应用板载 UI 外设基线并重新生成代码（详见 §12）；
> 2. `python tools\check_cubemx.py` —— 只读一致性检查，应输出 `All checks passed.`；
> 3. 在 Keil 里编译 `MDK-ARM\ECG-Gen.uvprojx`（或按 §12.3 的命令行），应为 `0 Error(s), 0 Warning(s)`。
>
> **下文 §0–§6 的图形界面步骤只是给人工参考用的**：供需要按手册手工复现这些设置、或换了 CubeMX 版本要对照界面时查阅，不是本工程的日常操作流程。板载 UI 外设（SPI5 LCD、CH455 键盘/数码管、KEY1/KEY2）的精确数值见 §11，命令行流程与验收见 §12。

本文的界面描述按 STM32CubeMX 6.18.x（STM32F429IGT6）写，英文界面标签在括号里；本工程实际使用的版本是 CubeMX 6.18.1（FW_F4 V1.28.3）。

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

## 7. 在 Keil 工程里保留 App / Board 源码（自建分组和包含路径会被保留）

**CubeMX 重新生成 `MDK-ARM/ECG-Gen.uvprojx` 时会保留在 Keil 里手工创建的分组和包含路径。** 当前工程里的自建项是：

| 分组 | 源文件 |
|---|---|
| `Application/User/App` | `../App/Src/ecg_engine.c`、`../App/Src/ecg_proto.c`、`../App/Src/ecg_templates.c`、`../App/Src/ui.c` |
| `Application/User/Board` | `../App/Src/board.c`、`../App/Drv/CH455/ch455.c`、`../App/Drv/IIC/myiic.c`、`../App/Drv/LCD/delay.c`、`../App/Drv/LCD/lcd.c`、`../App/Drv/LCD/lcd_init.c`、`../App/Drv/LCD/lcdfont.c` |

C/C++ 的 Include Paths 在 CubeMX 生成项之外还有 `../App/Inc`、`../App/Drv/LCD`、`../App/Drv/CH455`、`../App/Drv/IIC`，供引擎/协议/UI 和移植的板载驱动使用。

实测记录（CubeMX 6.18.1，2026-12-18）：

- 临时副本：连续用 `tools/cubemx/apply.ps1` 生成三次，三次之后 `Application/User/App` 分组（当时包含 `ecg_engine.c`、`ecg_proto.c`、`ecg_templates.c` 三个源文件）和 C/C++ 的 `../App/Inc` 都还在；第三次生成后全部生成文件与第二次逐字节相同。
- 真实工程：第一次重新生成后立即检查，`<GroupName>Application/User/App</GroupName>`、三个源文件和 `<IncludePath>...;../App/Inc</IncludePath>` 都在；第二次重新生成后再次检查，仍然都在。`ui.c`、`Application/User/Board` 分组、`board.c` 与 `../App/Drv/*` 包含路径是之后加入 Keil 工程的自建项，与上面两项属于同一类保留对象。

所以**不需要额外的 Keil 补丁脚本**，正常重新生成不会丢 App / Board 源码。注意 CubeMX 会整体重写 `ECG-Gen.uvprojx` / `ECG-Gen.uvoptx`（例如 `<Tag></Tag>` 变成 `<Tag />`、XML 声明变化），这是 CubeMX 自己的输出，不要手改；生成后运行 `python tools/check_cubemx.py`，它会核对全部自建分组和包含路径并直接报 **ERROR**（不再是警告）：`Application/User/App` 分组的四个源文件（`ecg_engine.c`、`ecg_proto.c`、`ecg_templates.c`、`ui.c`）、`Application/User/Board` 分组的完整且精确的源文件集合（`board.c` 与 `App/Drv/` 下的移植驱动，缺少或多出都报错），以及 `../App/Inc`、`../App/Drv/LCD`、`../App/Drv/CH455`、`../App/Drv/IIC` 包含路径。

只有在将来换了 CubeMX 版本、检查脚本真的报这组 ERROR，或 Keil 报缺 `ui.c` / `board.c` / `App/Drv` 下的源文件时，才需要人工在 Keil 里补回（兜底步骤，当前流程用不到）：

1. 打开 `MDK-ARM/ECG-Gen.uvprojx`。
2. **Project → Manage → Project Items… → Groups**：
   - **New (Insert)** → 组名 `Application/User/App`，选中该组 → **Add Files…** → 加入：
     - `App/Src/ecg_engine.c`
     - `App/Src/ecg_proto.c`
     - `App/Src/ecg_templates.c`
     - `App/Src/ui.c`
   - 再 **New (Insert)** → 组名 `Application/User/Board`，加入：
     - `App/Src/board.c`
     - `App/Drv/CH455/ch455.c`
     - `App/Drv/IIC/myiic.c`
     - `App/Drv/LCD/delay.c`
     - `App/Drv/LCD/lcd.c`
     - `App/Drv/LCD/lcd_init.c`
     - `App/Drv/LCD/lcdfont.c`
3. **Options for Target → C/C++ → Include Paths**，添加：
   ```
   ..\App\Inc
   ..\App\Drv\LCD
   ..\App\Drv\CH455
   ..\App\Drv\IIC
   ```
4. 编译（F7）。

这属于正常的“把应用源码加入工程”，不是修改 CubeMX 生成的文件。

---

## 8. USER CODE 钩子（CubeMX 会保留）

CubeMX 的 “Keep User Code” 会保留这些区域；如果重新建工程，把下面几处补上即可。下面与当前的 `Core/Src/main.c`、`USB_DEVICE/App/usbd_cdc_if.c` 一致。

`Core/Src/main.c`：
```c
/* USER CODE BEGIN Includes */
#include "board.h"
#include "ecg_engine.h"
#include "ecg_proto.h"
#include "ui.h"
/* USER CODE END Includes */

/* USER CODE BEGIN SysInit */
/* USB re-enumeration after reset. ... （详见 main.c 注释） */
__HAL_RCC_GPIOA_CLK_ENABLE();
{
  GPIO_InitTypeDef GPIO_InitStruct = {0};
  GPIO_InitStruct.Pin = GPIO_PIN_12;
  GPIO_InitStruct.Mode = GPIO_MODE_OUTPUT_PP;
  GPIO_InitStruct.Pull = GPIO_NOPULL;
  GPIO_InitStruct.Speed = GPIO_SPEED_FREQ_LOW;
  HAL_GPIO_Init(GPIOA, &GPIO_InitStruct);
  HAL_GPIO_WritePin(GPIOA, GPIO_PIN_12, GPIO_PIN_RESET);
}
HAL_Delay(300);
/* USER CODE END SysInit */

/* USER CODE BEGIN 2 */
EcgEngine_Init();
EcgProto_Init();
Board_Init();               /* CH455 keypad/7-seg + ST7789 (blocks ~1 s) */
EcgUi_Init();
EcgEngine_Start();          /* TIM6 -> DAC1(PA4) DMA, 2 kSa/s */
/* USER CODE END 2 */

/* USER CODE BEGIN 3 */
EcgProto_Task();
EcgUi_Task();
/* USER CODE END 3 */
```

- `USER CODE SysInit` 在 `SystemClock_Config()` 之后、外设初始化之前执行：把 PA12（USB D+）临时当推挽输出拉低 300 ms，强制主机断开旧会话；随后生成的 `MX_USB_DEVICE_Init()` 再把 PA12 配回 OTG_FS_DP，主机就会在每次复位后重新枚举出 COM 口，不需要拔插数据线。这段代码不能丢，也不能挪到 `MX_USB_DEVICE_Init()` 之后。
- `USER CODE 2` 在生成的 `MX_GPIO_Init(); MX_DMA_Init(); MX_DAC_Init(); MX_TIM6_Init(); MX_USB_DEVICE_Init(); MX_SPI5_Init();` 之后执行：`EcgEngine_Init()` 需要 DAC/TIM6/DMA 已初始化，`Board_Init()` 需要 GPIO 已把 PC13/PC14/PC15 等配好（CH455 上电稳定 100 ms、CH455 初始化、ST7789 复位与初始化，合计阻塞约 1 s），`EcgEngine_Start()` 最后启动 TIM6 触发 DAC DMA。
- 主循环里 `EcgProto_Task()` 负责 USB 命令/回复/遥测，`EcgUi_Task()` 负责键盘、LCD、数码管和波形扫描；两者都非阻塞。

`App/Src/board.c` 重写了 HAL 的弱回调 `HAL_GPIO_EXTI_Callback(uint16_t gpio_pin)`（`CH455_INT_Pin` 触发时只置标志），`Core/Src/stm32f4xx_it.c` 里生成的 `EXTI15_10_IRQHandler` 负责调用 `HAL_GPIO_EXTI_IRQHandler(CH455_INT_Pin)`；它们位于用户代码/生成代码的对应位置，不需要额外的 USER CODE 钩子。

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
- 板载 UI 外设基线（§11）：SPI5 只发主机 / PF9+PH6 / 21 Mbit/s / 无 DMA，PH7、PH13、PC13、PC14、PC15、PG6、PG7 的引脚模式与标签，EXTI15_10 的 1/0 优先级与使能，NVIC 中断集合
- USB 中间件文件存在，HAL 模块宏（含 `HAL_SPI_MODULE_ENABLED`）已打开
- MDK 工程引用完整（含 `spi.c`、`stm32f4xx_hal_spi.c`），自建的 `Application/User/App` 分组（`ecg_engine.c`、`ecg_proto.c`、`ecg_templates.c`、`ui.c`）、`Application/User/Board` 分组的完整源文件集合（`board.c` 与 `App/Drv/` 下的移植驱动，缺少或多余均为 ERROR，见 §7）以及 `../App/Inc`、`../App/Drv/LCD`、`../App/Drv/CH455`、`../App/Drv/IIC` 包含路径在重新生成后仍在
- 生成的 `main.c/dac.c/tim.c/spi.c/gpio.c/main.h/stm32f4xx_it.c` 与 `.ioc` 一致

全绿后再按 §12.3 编译、烧录并确认 CDC 口应答 `PING`。

---

## 10. 早期临时手段已清理

早期 MVP 阶段的两处兜底已经删除，固件现在完全依赖 CubeMX 生成的配置：

1. 生成后修补 `.ioc` / 生成代码的临时脚本：已删除，不再使用；
2. `App/Src/ecg_engine.c` 的 `EcgEngine_Start()` 里运行时强制 `DMA_CIRCULAR` 的代码：已删除。

当前 `dac.c` 的 `DMA_CIRCULAR` 由 CubeMX 正常生成；以后重新生成只按 §12 的命令行流程执行。

---

## 11. 板载 UI 外设基线（SPI5 LCD、CH455、KEY1/KEY2）

这是 2026-12 新增的板载 UI 外设基线，与 §1–§6 的原有配置**并存**：HSE 25 MHz、PLL M=25/N=336/P=/2/Q=/7、SYSCLK 168 MHz、AHB/1、APB1/4、APB2/2、USB 48 MHz、DAC OUT1 + TIM6 TRGO + DMA1 Stream5 Ch7 Circular、TIM6 PSC=41/ARR=999、USB_OTG_FS Device_Only（VBUS sensing 关）+ CDC、SWD PA13/PA14、MDK-ARM V5.32、Firmware Package V1.28.3、Keep User Code、库拷贝方式、peripheral `.c/.h` 分文件全部不变。

下表是 CubeMX 6.18.1 实际写入 `.ioc` 并生成到 `Core/` 的精确值。这一节只描述目标状态；正常应用请用 §12 的 CLI 脚本，不要手改 `.ioc`。

### 11.1 引脚、标签与 GPIO 参数

| 引脚（CubeMX 引脚名） | 功能 / `.ioc` Signal | User Label | 模式与精确参数 |
|---|---|---|---|
| `PF9` | `SPI5_MOSI` | 无 | SPI5 复用推挽 `GPIO_MODE_AF_PP` / `GPIO_AF5_SPI5`，上拉 `GPIO_PULLUP`，Very High speed；引脚 `Mode=TX_Only_Simplex_Unidirect_Master` |
| `PH6` | `SPI5_SCK` | 无 | 同上：SPI5 复用推挽 `GPIO_AF5_SPI5`，上拉 `GPIO_PULLUP`，Very High speed；`Mode=TX_Only_Simplex_Unidirect_Master` |
| `PH7` | `GPIO_Output` | `LCD_DC` | 推挽 `GPIO_MODE_OUTPUT_PP`，上拉 `GPIO_PULLUP`，Very High speed `GPIO_SPEED_FREQ_VERY_HIGH`，初始电平 **High** `GPIO_PIN_SET` |
| `PH13` | `GPIO_Output` | `LCD_RST` | 推挽 `GPIO_MODE_OUTPUT_PP`，上拉 `GPIO_PULLUP`，Very High speed `GPIO_SPEED_FREQ_VERY_HIGH`，初始电平 **Low** `GPIO_PIN_RESET` |
| `PC13` | `GPIO_EXTI13`（`.ioc` 存为 `GPXTI13`） | `CH455_INT` | 外部中断 `GPIO_MODE_IT_FALLING`（下降沿），上拉 `GPIO_PULLUP`；`SH.GPXTI13.0=GPIO_EXTI13` |
| `PC14/OSC32_IN` | `GPIO_Output` | `CH455_SCL` | 推挽 `GPIO_MODE_OUTPUT_PP`，上拉 `GPIO_PULLUP`，Low speed `GPIO_SPEED_FREQ_LOW`，初始电平 **Low** `GPIO_PIN_RESET` |
| `PC15/OSC32_OUT` | `GPIO_Output` | `CH455_SDA` | 推挽 `GPIO_MODE_OUTPUT_PP`，上拉 `GPIO_PULLUP`，Low speed `GPIO_SPEED_FREQ_LOW`，初始电平 **Low** `GPIO_PIN_RESET` |
| `PG6` | `GPIO_Input` | `KEY1` | 输入 `GPIO_MODE_INPUT`，上拉 `GPIO_PULLUP` |
| `PG7` | `GPIO_Input` | `KEY2` | 输入 `GPIO_MODE_INPUT`，上拉 `GPIO_PULLUP` |

说明：

- `PC14`、`PC15` 在 CubeMX 里的完整引脚名带 OSC32 后缀（`PC14/OSC32_IN`、`PC15/OSC32_OUT`，即使 LSE 没开）。CLI 里 `set pin "PC14"` 能落到该引脚，但 `set gpio parameters` 必须写完整引脚名，所以脚本统一用完整名。
- 四个普通输出（`PH7`/`PH13`/`PC14`/`PC15`）用 CubeMX 默认的推挽输出；生成的 `gpio.c` 里都有 `GPIO_InitStruct.Mode = GPIO_MODE_OUTPUT_PP;`。`PH7` 先 `HAL_GPIO_WritePin(..., GPIO_PIN_SET)` 再初始化成输出，`PH13`/`PC14`/`PC15` 先写 `GPIO_PIN_RESET`。
- 生成到 `Core/Src/gpio.c` 的分组：`CH455_INT_Pin` 单独 `IT_FALLING + PULLUP`；`CH455_SCL_Pin|CH455_SDA_Pin` 为 `OUTPUT_PP + PULLUP + FREQ_LOW`；`LCD_DC_Pin|LCD_RST_Pin` 为 `OUTPUT_PP + PULLUP + FREQ_VERY_HIGH`；`KEY1_Pin|KEY2_Pin` 为 `INPUT + PULLUP`。
- 用户标签在 `Core/Inc/main.h` 生成：`LCD_DC_Pin GPIO_PIN_7` / `LCD_DC_GPIO_Port GPIOH`，`LCD_RST_Pin GPIO_PIN_13` / `LCD_RST_GPIO_Port GPIOH`，`CH455_INT_Pin GPIO_PIN_13` / `CH455_INT_GPIO_Port GPIOC` / `CH455_INT_EXTI_IRQn EXTI15_10_IRQn`，`CH455_SCL_Pin GPIO_PIN_14` / `GPIOC`，`CH455_SDA_Pin GPIO_PIN_15` / `GPIOC`，`KEY1_Pin GPIO_PIN_6` / `GPIOG`，`KEY2_Pin GPIO_PIN_7` / `GPIOG`。

### 11.2 SPI5（只发主机，驱动 ST7789 LCD）

| 项目 | 精确值 | `.ioc` / 生成代码 |
|---|---|---|
| Mode | **Transmit Only Master**（只有 MOSI + SCK） | 引脚 `PF9.Mode=PH6.Mode=TX_Only_Simplex_Unidirect_Master`；外设 `SPI5.VirtualType=VM_MASTER`、`SPI5.Mode=SPI_MODE_MASTER`、`SPI5.Direction=SPI_DIRECTION_2LINES` |
| 引脚 | MOSI = **PF9**，SCK = **PH6**，无 MISO/NSS 引脚 | 生成 `spi.c` 的 `HAL_SPI_MspInit` 只初始化 `GPIOF PIN_9` 和 `GPIOH PIN_6`，均为 `GPIO_MODE_AF_PP` / `GPIO_AF5_SPI5` / `GPIO_PULLUP` / `GPIO_SPEED_FREQ_VERY_HIGH` |
| Data Size | 8 Bits | `hspi5.Init.DataSize = SPI_DATASIZE_8BIT;` |
| First Bit | MSB first | `hspi5.Init.FirstBit = SPI_FIRSTBIT_MSB;` |
| Clock Polarity | Low | `hspi5.Init.CLKPolarity = SPI_POLARITY_LOW;` |
| Clock Phase | 1 Edge | `hspi5.Init.CLKPhase = SPI_PHASE_1EDGE;` |
| NSS | Software | `hspi5.Init.NSS = SPI_NSS_SOFT;` |
| Baud Rate Prescaler | **4** | `SPI5.BaudRatePrescaler=SPI_BAUDRATEPRESCALER_4`；`hspi5.Init.BaudRatePrescaler = SPI_BAUDRATEPRESCALER_4;` |
| 波特率 | **21.0 MBits/s**（APB2 84 MHz / 4） | `SPI5.CalculateBaudRate=21.0 MBits/s`（参考工程 ECG-IoT 是 180 MHz，APB2=90 MHz，同样 /4 得 22.5 MBits/s；本工程是 168 MHz） |
| CRC | Disabled | `hspi5.Init.CRCCalculation = SPI_CRCCALCULATION_DISABLE;`（`CRCPolynomial` 保持默认 10，不启用） |
| TI mode | Disabled | `hspi5.Init.TIMode = SPI_TIMODE_DISABLE;` |
| NSS pulse management | Disabled（默认，不写入 `.ioc`） | 生成代码不启用 NSS pulse |
| DMA | **无** | 全工程仍只有 `Dma.RequestsNb=1` / `Dma.Request0=DAC1`；`spi.c` 没有 `hdma_spi5_*` / `__HAL_LINKDMA`；NVIC 不增加 SPI5 中断 |

- CubeMX 对 “Transmit Only Master” 生成的外设方向就是 `hspi5.Init.Direction = SPI_DIRECTION_2LINES;`，而“只发”由两个引脚的 `TX_Only_Simplex_Unidirect_Master` 和只分配 MOSI/SCK 来表达；不要手工把它改成别的 Direction。
- **SCK 必须显式放在 PH6。** 如果只开 SPI5 模式不先指定引脚，CubeMX 会把 SCK 自动放到 PF7。正确结果的 `.ioc` 里没有 `PF7.Signal`/`PF7.Mode` 等任何 `PF7.*` 项，`PF7` 保持 `Reset_State`，`PH6.Signal=SPI5_SCK`、`PF9.Signal=SPI5_MOSI`。
- 启用 SPI5 后 CubeMX 自动在 `Core/Inc/stm32f4xx_hal_conf.h` 打开 `#define HAL_SPI_MODULE_ENABLED`，新增 `Core/Src/spi.c`、`Core/Inc/spi.h`（`hspi5`、`MX_SPI5_Init()`），并在 `Core/Src/main.c` 的外设初始化区加入 `#include "spi.h"` 和 `MX_SPI5_Init();`；`MDK-ARM/ECG-Gen.uvprojx` 自动加入 `../Core/Src/spi.c` 与 `../Drivers/STM32F4xx_HAL_Driver/Src/stm32f4xx_hal_spi.c`，`.mxproject` 同步更新。`spi.c` 里的 `hspi5.Init` 精确值即上表。

### 11.3 NVIC / EXTI13

- 使能 **Extended interrupts and events for Line[15:10] interrupt**，即 `EXTI15_10_IRQn`：抢占优先级（preemption priority）= **1**，子优先级（sub-priority）= **0**。`.ioc`：`NVIC.EXTI15_10_IRQn=true\:1\:0\:true\:false\:true\:true\:true\:true`；中断分组保持 `NVIC.PriorityGroup=NVIC_PRIORITYGROUP_4`。
- 生成的 `Core/Src/gpio.c` 末尾：
  ```c
  HAL_NVIC_SetPriority(EXTI15_10_IRQn, 1, 0);
  HAL_NVIC_EnableIRQ(EXTI15_10_IRQn);
  ```
- 生成的 `Core/Src/stm32f4xx_it.c` 有 `void EXTI15_10_IRQHandler(void)`，内容 `HAL_GPIO_EXTI_IRQHandler(CH455_INT_Pin);`；`Core/Inc/stm32f4xx_it.h` 有对应原型。
- **其余 NVIC 不变**：`DMA1_Stream5_IRQn` 仍为 0/0，`OTG_FS_IRQn` 仍为 0/0，`SysTick_IRQn` 仍为 15/0，没有新增 `SPI5_IRQn` 或其他中断。`tools/check_cubemx.py` 会核对完整的中断集合。

---

## 12. 用命令行脚本应用基线（不再使用 CubeMX GUI）

**本工程不再用 CubeMX 图形界面生成或修改工程。** 所有 CubeMX 操作只走官方脚本模式（UM1718 §3.3.2，`-q <script>`，无界面）；§1–§6 和 §11 里的界面名称/数值只作为人工复现时的对照参考。`.ioc`、`.mxproject` 和生成文件都不手改。

### 12.1 一条命令应用/重新生成

在工程根目录（任意当前目录都可以，脚本按自身位置找工程）：

```powershell
pwsh -NoProfile -File tools\cubemx\apply.ps1
```

- 默认作用于本仓库根目录的 `ECG-Gen.ioc` 和 `C:\Program Files\STMicroelectronics\STM32Cube\STM32CubeMX`；可用 `-ProjectDir <目录>` 指向演练副本、`-CubeMxHome <目录>` 指定别的安装路径。
- `tools/cubemx/add-ui-peripherals.txt` 是路径无关的 CubeMX 脚本模板，唯一令牌 `@PROJECT_DIR@` 由 runner 替换成工程绝对路径（已实测含中文的路径可用）。模板内容就是 §11 的全部设置：`config load` → `set pin` / `set gpio parameters` / `set mode SPI5 "Transmit Only Master"` / `set ip parameters` → `NVIC enable/set_priority/set_subpriority` → `project generate` → `exit`。
- runner 把解析后的脚本和日志写到 `%TEMP%\ecg-gen-cubemx\`（不放进仓库），调用 CubeMX 自带的 JRE，等价于：

  ```powershell
  & "<CubeMX>\jre\bin\java.exe" --add-opens java.desktop/java.awt=ALL-UNNAMED --add-exports java.desktop/sun.awt=ALL-UNNAMED -Djavax.net.ssl.trustStoreType=WINDOWS-ROOT -Dfile.encoding=UTF8 -jar "<CubeMX>\STM32CubeMX.exe" -q "<解析后的脚本>"
  ```

  runner 用 `Start-Process -Wait -PassThru` 等它结束并捕获退出码；一次生成约 25–30 秒。
- **失败会大声报错**：CubeMX 退出码非 0、stderr 非空、输出里出现任何 `KO`、`OK` 数量不等于脚本命令数、没走到 `Bye bye`，runner 都会打印原因并以非 0 退出。注意 CubeMX 的 `-q` 即使某条命令返回 `KO` 进程退出码仍是 0，所以不能只看退出码。

### 12.2 可重复性（实测）

- 脚本是一组固定的赋值命令加 `project generate`，在已经配置好的工程上重复运行没有副作用。
- 临时副本上连续运行三次：三次均退出 0、42/42 条命令 `OK`、0 条 `KO`；第三次运行后工程目录全部文件与第二次逐字节相同（固定点）。
- 从旧基线第一次应用时，CubeMX 在首次运行中不会把 SPI5 写进 `ProjectManager.functionlistsort`；第二次运行加载工程后才补上 `7-MX_SPI5_Init-SPI5-false-HAL-true`，生成的全部文件与第一次相同，只有 `.ioc` 这一项变化。之后重复运行不再有变化。因此从更旧的基线迁移时建议连跑两次；对已提交的本基线，跑一次就是固定点。
- CubeMX 的 `set ip parameters SPI5 "BaudRatePrescaler" ...` 不会在同一会话内重算派生项 `CalculateBaudRate`，所以模板在设置分频后又显式写入 `SPI5 "CalculateBaudRate" "21.0 MBits/s"`；CubeMX 加载工程时也会按 84 MHz / 4 算出同样值。`set pin "PC14"` 能匹配到引脚，但 `set gpio parameters` 要写 CubeMX 完整名 `"PC14/OSC32_IN"` / `"PC15/OSC32_OUT"`。

### 12.3 应用后的验收

```powershell
python tools\check_cubemx.py
```

检查脚本会核对 §1–§6 的基线项（时钟、DAC/DMA/TIM6、USB CDC、工程设置）和 §11 的全部外设项，包括 SPI5 引脚/设置/21 MBits/s/无 DMA、各 GPIO 的 `.ioc` 与生成 `gpio.c`/`spi.c`/`main.h` 一致性、EXTI13 下降沿+上拉、EXTI15_10 的 1/0 优先级与使能、`HAL_SPI_MODULE_ENABLED`、`MX_SPI5_Init();`、MDK 工程包含 `spi.c`/`stm32f4xx_hal_spi.c`，以及 §7 的全部自建分组与包含路径：`Application/User/App`（`ecg_engine.c`、`ecg_proto.c`、`ecg_templates.c`、`ui.c`）、`Application/User/Board` 的精确源文件集合（`board.c` 与 `App/Drv/` 下的移植驱动，缺一个或多一个都报 ERROR）、`../App/Inc`、`../App/Drv/LCD`、`../App/Drv/CH455`、`../App/Drv/IIC`（缺失都报 ERROR）。最后应输出 `All checks passed.`。在 `main`（`74917db`）上当前输出即为 `All checks passed.`。

然后编译（PowerShell；直接 `& UV4.exe ...` 不会等待结束）：

```powershell
$p = Start-Process -FilePath 'C:\Keil_v5\UV4\UV4.exe' -ArgumentList '-b','MDK-ARM\ECG-Gen.uvprojx','-j0' -Wait -PassThru
$p.ExitCode
```

构建结果看 `MDK-ARM\ECG-Gen\ECG-Gen.build_log.htm`（`-o` 指定的日志文件在本机不一定可靠写出）；`main` 上为 `0 Error(s), 0 Warning(s)`（ARMCC 5.06）。退出码 0 = 无错误无警告，1 = 有警告，2 = 有错误。

烧录、复位与 `PING` 验收（在仓库根目录）：

```powershell
python tools\board\flash_reset.py
```

它先用 Keil 下载（`UV4 -f MDK-ARM\ECG-Gen.uvprojx -j0`），然后通过 CMSIS-DAP 适配器向目标写 `SYSRESETREQ` 复位，最后最多等 15 s（`--timeout`）让固件的 USB CDC 端口（VID 0483 / PID 5740）出现并以 115200 8N1 发 `PING`、收到 `OK PONG` 才算成功（退出码 0）。注意：本机上 `UV4 -f ...` 返回 0 且日志 `Programming Done.Verify OK.`，但目标会停在 Flash 算法里、外设仍未初始化（COM 口不应答），所以必须复位让新固件从 `main()` 运行；`--reset-only` 只做复位和 `PING` 等待，不烧录，`-v` 打印细节。脚本需要 `pyserial` 与 `hidapi`（python-hid）。

复位后固件启动时会在 `USER CODE SysInit` 里把 USB D+（PA12）拉低 300 ms 强制主机重新枚举，所以 Windows 上 COM 口自动回来，不需要拔插数据线；PC 端需要装 ST 的 STM32 Virtual COM Port 驱动，设备显示为“USB 串行设备”。2026-12-18 在真实板卡上用自动化测试确认的是：烧录后启动、USB 重新枚举、`PING`/`GET`/`SEQ`/`UI`/`KEY`、400 样本/秒遥测、暂停衰减到偏置电平、自定义序列编辑往返以及 2 分钟稳定运行；LCD 实拍、物理按键、数码管和 PA4 示波器波形尚未经人工确认，核对清单见仓库根目录 `README.md` 的「真机验证状态」。
