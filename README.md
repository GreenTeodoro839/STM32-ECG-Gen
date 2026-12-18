# STM32F429 心电波形发生器（ECG-Gen）

基于 **STM32F429IGT6** 的脱机 + 联机双模心电（ECG）信号发生器，面向高校电子学实验教学与单片机心电软件调试：一块 STM32F429 开发板运行 ECG-Gen，经 DAC 引脚 **PA4** 与 **GND** 直接接到待测开发板的 ADC 输入（如 **PC2**），即可在无需模拟前端和真人电极的情况下，稳定复现多种真实心律失常波形、宽范围心率、幅度/偏置变化、50 Hz 工频干扰以及任意自定义波形。

> 固件版本：**ECG-Gen 1.1**（串口 `INFO` 返回 `ECG-Gen 1.1 ... proto=2`）。  
> **面向学生的 3 页简明上手手册**：可直接分发打印版 PDF [**`docs/ECG-Gen-使用手册.pdf`**](docs/ECG-Gen-使用手册.pdf)（源文件见 [`docs/user-guide.md`](docs/user-guide.md)）。

---

## 目录

1. [核心特性一览](#核心特性一览)
2. [硬件与接线说明](#硬件与接线说明)
3. [快速开始与上电默认值](#快速开始与上电默认值)
4. [板上操作详解](#板上操作详解)
5. [WebUI 使用说明](#webui-使用说明)
6. [自定义任意波形（JSON → 纯 RAM 循环回放 / ARB）](#自定义任意波形json--纯-ram-循环回放--arb)
7. [输出电平、8 种节律与联律间期（CI）数学说明](#输出电平8-种节律与联律间期ci数学说明)
8. [完整 USB CDC 串口协议参考](#完整-usb-cdc-串口协议参考)
9. [工作原理、内存占用与目录结构](#工作原理内存占用与目录结构)
10. [中文文案与自动字库生成流程](#中文文案与自动字库生成流程)
11. [构建、烧录、CubeMX 与测试验证](#构建烧录cubemx-与测试验证)
12. [数据来源与许可](#数据来源与许可)
13. [已知限制与常见问题排查](#已知限制与常见问题排查)

---

## 核心特性一览

- **真实 MIT-BIH 临床心拍数据**：正常窦性（N）、室性早搏（V）、左束支阻滞（L）、右束支阻滞（R）模板均提取自 PhysioNet MIT-BIH Arrhythmia Database（记录 100 / 119 / 109 / 118），房颤 R-R 间期取自记录 202 真实 `(AFIB` 片段，非手工拼凑波形。
- **8 种内置节律 + 宽心率范围**：支持 `正常窦性`、`室早二联律`、`室早三联律`、`成对室早`、`室性心动过速 (VT)`、`心房颤动 (AFib)`、`左束支阻滞 (LBBB)`、`右束支阻滞 (RBBB)`；心率范围 **15–300 bpm**（只改变 R-R 间期，不拉伸 QRS 宽度）。
- **全中文深色仪器界面 + 1 周期静态示意图**：240×240 ST7789 LCD 全中文显示（内置 16×16 宋体点阵字库，无外部字库芯片依赖）；波形区按示波器/信号源风格展示单周期示意图，纵轴严格反映 0–3.3 V 实时幅度、直流偏置、电轨削顶与 50 Hz 纹波，绘制完成后零空闲 SPI 开销。
- **信号源式 4×4 数字直输键盘 + 独立微调键**：支持直接在 4×4 矩阵键盘上输入数字（如心率 `120`、幅度 `1.50`）按确认生效，也可直接按 `1`–`8` 一键切换 8 种节律，配合数码管下方独立按键 `KEY18 (-)` / `KEY17 (+)` 步进与长按连发微调。
- **单文件零依赖 WebUI**：桌面版 Chrome / Edge 直接双击 `web/index.html` 通过 Web Serial 连接 USB 虚拟串口，实时绘制 400 Sa/s 走纸心电图，支持全部参数调节（含板上不显示的联律间期 `CI`）、7 个不改幅度的教学预设、削顶告警和手动命令调试。连接时**只读同步**，绝不覆盖板上已调好的参数。
- **纯 RAM 任意波形回放（ARB 模式）**：WebUI 支持导入/粘贴/导出 JSON 波形或用内置 AI 提示词生成任意波形（ST 段抬高、房扑锯齿波、室颤、标准正弦等），分块推送至单片机 **64 KB 纯 SRAM 缓冲（最多 32,000 点，50–2000 Hz）** 直通循环输出，不擦写 Flash，播放时屏幕切至极简纯黑提示页，按板上任意键或网页一键即可退出。
- **高精度低抖动硬件输出**：TIM6 以精确 **2 kSa/s** 触发 `DAC1_OUT1 (PA4)`，由 `DMA1_Stream5` 循环双缓冲搬运，CPU 仅在半/全传输中断内合成波形；同时按 5:1 抽样提供 **400 Sa/s** USB 实时遥测。

---

## 硬件与接线说明

### 板载资源与丝印核对

> **注意丝印编号**：开发板上有两个 micro-USB 接口，且数码管下方独立按键与矩阵键盘各自独立编号，请严格按实板丝印区分，勿插错接口。

| 模块 | 实板丝印 / 位置 | MCU 引脚与外设配置 | 说明 |
|---|---|---|---|
| MCU | STM32F429IGT6（LQFP176） | 25 MHz HSE → 168 MHz SYSCLK / 48 MHz USB | 1 MiB Flash，192 KiB IRAM1 |
| **USB 虚拟串口（通信口）** | **顶部 `USB2`（`STM-USB`）** | `PA11` = `OTG_FS_DM`，`PA12` = `OTG_FS_DP`（Device Only，无 VBUS 检测） | 连接电脑使用 WebUI / 串口助手；上电时自动拉低 PA12 300 ms 强制主机重新枚举 |
| **调试烧录口** | **底部 `USB1`（`DAP-LINK`）** | 板载 CMSIS-DAP（SWD，USB HID `0xC251:0xF001`）+ USART3 | 用于 Keil 烧录、复位与供电 |
| **模拟心电输出** | **`JD2` 黄色排母：`14` 脚 = `PA4`，`23/24` 脚（最左两孔）与 `3` 脚（上排右数第 2 孔）= `GND`** | `DAC1_OUT1`（12-bit，单端 0–3.3 V，Output Buffer 开） | TIM6 2 kHz 触发 + DMA1 Stream5 Circular |
| 1.3" 彩色 LCD | ST7789 240×240 | SPI5 只发主机（21 Mbit/s，无 DMA）：`PF9` = MOSI，`PH6` = SCK，`PH7` = `LCD_DC`，`PH13` = `LCD_RST` | **背光由硬件直连常亮**（无 MCU 控制引脚） |
| 4×4 矩阵键盘 & 数码管 | LCD 下方 `KEY1`–`KEY16` + 4 位七段数码管 | CH455 芯片，软件 I2C（`PC14` = SCL，`PC15` = SDA），`PC13` = `CH455_INT`（EXTI13 下降沿，上拉） | 行优先编号 `KEY1`–`KEY16` |
| 独立微调按键 | 数码管下方（从左至右：`RESET1`、`KEY18`、`KEY17`） | **`KEY18`（左）= `PG7`**（CubeMX 标签 `KEY2`）→ **`-`（减）**；**`KEY17`（右）= `PG6`**（CubeMX 标签 `KEY1`）→ **`+`（加）** | 低有效，内部上拉，20 ms 消抖，支持长按连发 |

外设与引脚的完整 CubeMX 参数表见 [`docs/cubemx-setup.md`](docs/cubemx-setup.md)。

### 两块板对接方法（给待测板供心电信号）

1. **断电接线**：用一根杜邦线把 ECG-Gen 开发板的 **`PA4`** 接到待测开发板的 ADC 输入引脚（实验课模板通常为 **`PC2`**）。
2. **共地连接**：再用一根杜邦线把两块板的 **`GND`** 连在一起（信号回路，**不可省略**）。
3. **示波器观察**（可选）：探头正极接 **`PA4`**，地夹接 **`GND`**。
4. **供电**：可接任意 USB 口供电（仅脱机使用时插 `USB1` 或 `USB2` 均可；需要连接 WebUI/串口时请将电脑数据线接入**顶部 `USB2 (STM-USB)`**）。

> `PA4` 输出的是 **0–3.3 V 单端整幅模拟信号**，直接替代模拟前端供待测单片机 ADC 采集，并非人体电极上的 µV–mV 级微弱差分信号；若确实需要测试 mV 级前端电路，请外加电阻分压衰减网络与隔直电容。

---

## 快速开始与上电默认值

1. **上电即用**：开发板已烧录好固件时，通电约 1 秒（LCD 与 CH455 初始化完成）后即自动进入主界面并开始输出默认正常窦性心电，无需连接电脑。
2. **首次连接电脑（可选）**：
   - 将带数据传输能力的 micro-USB 线接到顶部 **`USB2 (STM-USB)`**。
   - Windows 设备管理器「端口 (COM 和 LPT)」中会出现 **“USB 串行设备”**（硬件 ID `VID_0483&PID_5740`）。若未识别，请安装 ST 官方 **STM32 Virtual COM Port (VCP)** 驱动。
   - 用桌面版 Chrome 或 Edge 直接双击 [`web/index.html`](web/index.html)（或双击 [`web/open-webui.cmd`](web/open-webui.cmd)），点右上角「连接设备」即可。

### 上电默认值（也是长按 `KEY16` 复位后的值）

| 参数 | 默认值 | 有效范围 | 说明 |
|---|---|---|---|
| 输出状态（RUN） | **开**（`输出:开`） | 开 / 关 | 关输出时波形平滑淡出到 `BIAS` 电平 |
| 心电节律（RHYTHM） | **`1 正常窦性`**（`normal`） | 8 种内置节律 | 正常窦性心律（MIT-BIH 100） |
| 心率（HR） | **75 次/分**（`75.0 bpm`） | 15–300 bpm | 仅改变 R-R 间期，不改变 QRS 宽度 |
| 波形幅度（AMP） | **3.00 Vpp** | 0.10–3.30 Vpp | 当前节律所用模板的峰峰值电压 |
| 直流偏置（BIAS） | **1.65 V** | 0.00–3.30 V | 峰峰值摆幅的中心电平 |
| 工频干扰（HUM） | **0.00 Vpp**（关） | 0.00–3.30 Vpp | 精确 50.00 Hz 正弦叠加干扰 |
| 联律间期（CI） | **400 ms** | 150–1500 ms | 仅二联律/三联律/成对室早生效（通过 WebUI/串口调节） |
| 波形回传（STREAM） | **开**（`1`） | 开 / 关 | 400 Sa/s USB 遥测流 |
| 自定义波形（ARB） | **关**（`0`） | 纯 RAM 临时模式 | 掉电/复位自动清除 |

默认参数下，`PA4` 输出 75 bpm 正常窦性心电：峰峰值 3.00 Vpp，**波谷约 0.15 V、波峰约 3.15 V、等电位基线约 0.59 V**；七段数码管显示 **`75`**。

---

## 板上操作详解

> 下方 7 张 LCD 画面为**原生 UI 测试引擎在 PC 端按固件完全相同的 `ui.c` 绘制逻辑渲染的像素级快照**（[`docs/ui/`](docs/ui/)，同步自 `tests/ui/snapshots/`），非相机实拍照片。

### 屏幕界面预览

| 主界面（默认正常窦性） | 主界面（数字直输心率 `120_`） | 主界面（室早二联律） | 主界面（50 Hz 工频 + 削顶告警） |
|---|---|---|---|
| ![主界面默认正常窦性](docs/ui/main_normal.png) | ![主界面输入心率120](docs/ui/main_input_hr.png) | ![主界面室早二联律](docs/ui/main_bigeminy.png) | ![主界面工频与削顶告警](docs/ui/main_clip_hum.png) |

| 主界面（输出关闭） | 按键说明页（空闲按 `KEY12`） | 自定义波形播放页（ARB 模式） |
|---|---|---|
| ![主界面输出关闭](docs/ui/main_off.png) | ![按键说明页](docs/ui/help_keypad.png) | ![自定义波形播放中黑屏页](docs/ui/arb_playing.png) |

### 主界面分区说明（240×240，30 半角列 × 15 行）

1. **顶栏（第 0 行，深海蓝底）**：
   - 左侧：`心电发生器`。
   - 中间心跳指示点（6×6 像素）：输出开启时按当前心率以绿色脉冲闪烁；输出关闭时呈暗红色常亮。
   - 中右：`输出:开`（绿字）或 `输出:关`（红字）。
   - 最右：**`削顶`**（琥珀底黑字）：当满足 `|BIAS − 1.65| + AMP/2 + HUM/2 > 1.65`（严格大于）时亮起，提示波形将触及 0 V 或 3.3 V 电轨。
2. **静态 1 周期波形示意区（第 1–7 行，112 像素高）**：
   - 左侧 26 像素固定电压标尺：`3.3`、`1.6`、`0.0` V。
   - 右侧 214 像素按信号源风格绘制**1 个典型周期的静态示意图**，**与心率解耦**，便于直接看清形态和电平变化：
     - 单拍型节律（`normal`、`vt`、`lbbb`、`rbbb`）：将 1 个完整 MIT-BIH 心拍水平拉伸占满约 90% 宽度。
     - 多拍型节律（`bigeminy`、`trigeminy`、`couplet`、`afib`）：绘制 1 组固定比例的典型节律周期（可见早搏提前、代偿间歇或不规则间隔）。
     - **纵轴严格按真实电压映射**：`AMP` 变大/变小、`BIAS` 上下平移、超限平顶削波、叠加 `HUM` 时的固定 18 周期工频纹波、`输出:关` 时的水平 `BIAS` 直线，全部如实呈现。
     - 只在参数变化时局部重绘一次，静态显示期间零周期性 SPI 刷新开销。
3. **5 行脱机参数区（第 8–12 行）**：
   - 当前选中行整行白底黑字反白；处于数字输入态时，数值区以琥珀底黑字高亮并带下划线光标（如 `120_`）。
   - 5 个脱机可调项依次为：**`心电节律`**、**`心率`**、**`波形幅度`**、**`直流偏置`**、**`工频干扰`**。
   - 联律间期（`CI`）使用频率较低，未占用脱机菜单行，可通过 WebUI 或串口 `SET CI` 精细调节。
4. **上下文操作提示行（第 13 行，居中）**：
   - 选中节律行：`按1-8直选  18减/17加切换`
   - 选中数值行（空闲）：`数字输入+15确认  18-/17+`
   - 选中数值行（输入中）：`15确认 12退格 15-300`（随当前行显示合法范围）
   - 长按 `KEY16` 时：实时显示进度条 `按住16恢复默认 [====    ]`
5. **固定底栏（第 14 行）**：`4上 8下 12帮助 16启停/长按复位`。

### 4×4 信号源键盘与独立按键分布

4×4 矩阵键盘采用与实验台信号源一致的「左侧数字区 + 右侧功能列」布局（键号即板面丝印 `KEY1`–`KEY16`）：

```text
+-------------+-------------+-------------+-------------+
| KEY1        | KEY2        | KEY3        | KEY4        |
|   数字 1    |   数字 2    |   数字 3    |  ▲ 上一项   |
+-------------+-------------+-------------+-------------+
| KEY5        | KEY6        | KEY7        | KEY8        |
|   数字 4    |   数字 5    |   数字 6    |  ▼ 下一项   |
+-------------+-------------+-------------+-------------+
| KEY9        | KEY10       | KEY11       | KEY12       |
|   数字 7    |   数字 8    |   数字 9    | 退格 / 帮助 |
+-------------+-------------+-------------+-------------+
| KEY13       | KEY14       | KEY15       | KEY16       |
| 小数点  .   |   数字 0    |   确认 OK   | 启停/长按复位|
+-------------+-------------+-------------+-------------+

独立按键（数码管下方，RESET1 右侧）：
  [ KEY18 (左, PG7) =  -  减 / 上一节律 ]    [ KEY17 (右, PG6) =  +  加 / 下一节律 ]
```

### 完整按键操作规则

| 按键 | 在主界面（空闲态） | 在主界面（数字输入态） | 连发支持 |
|---|---|---|---|
| `KEY1`–`KEY3`、`KEY5`–`KEY7`、`KEY9`–`KEY11`、`KEY14` | **节律行**：按 `1`–`8` **立即直选**对应节律（`9`/`0` 忽略）<br>**数值行**：开始输入数字草稿 | 追加数字（心率最多 3 位整数；电压项最多 5 字符、小数点后最多 2 位） | 否 |
| `KEY13`（`.`） | **节律行 / 心率行**：忽略<br>**幅度 / 偏置 / 工频行**：空草稿直接开始 `"0."` | 追加小数点（仅允许 1 个小数点） | 否 |
| `KEY4`（▲） / `KEY8`（▼） | 光标上移 / 下移一行（5 行循环） | **取消未确认草稿**，并切换至上/下一行 | **是**（按住 400 ms 后每 100 ms 连发） |
| `KEY12`（退格/帮助） | 打开**按键说明页**（全屏 4×4 键位图，按任意键返回） | 删去末尾 1 个字符；删空后自动退出输入态，保持原值不变 | 否 |
| `KEY15`（确认） | 无动作 | 解析草稿、自动钳位到合法范围并立即生效，退出输入态 | 否 |
| `KEY16`（启停/复位） | **短按松手**：切换输出开/关（`RUN`）<br>**按住 ≥ 2 秒**：恢复全部上电默认值（松手时不翻转输出） | 同左侧（长按 2 秒恢复默认并取消草稿） | 否 |
| `KEY18`（左独立键 `-`） | 节律前切 / 心率 −1 bpm / 幅度·偏置·工频 −0.05 V | 先取消草稿，再执行一次减步进 | **是**（400 ms / 100 ms） |
| `KEY17`（右独立键 `+`） | 节律后切 / 心率 +1 bpm / 幅度·偏置·工频 +0.05 V | 先取消草稿，再执行一次加步进 | **是**（400 ms / 100 ms） |

**8 种节律的数字直选编号**：

| 键号 | 屏幕显示 | 串口 `key` |
|---|---|---|
| `1` | `1 正常窦性` | `normal` |
| `2` | `2 室早二联律` | `bigeminy` |
| `3` | `3 室早三联律` | `trigeminy` |
| `4` | `4 成对室早` | `couplet` |
| `5` | `5 室性心动过速` | `vt` |
| `6` | `6 心房颤动` | `afib` |
| `7` | `7 左束支阻滞` | `lbbb` |
| `8` | `8 右束支阻滞` | `rbbb` |

### 四位七段数码管

- 仅使用右侧 3 位显示当前心率（最左一位常灭，不显示前导零，无小数点）。
- 内置心电且输出开启（`RUN=1`）时，显示心率四舍五入后的整数（`15`–`300`）。
- 输出关闭（`RUN=0`）或处于**自定义波形（ARB）模式**时，数码管自动熄灭。
- 与 LCD 一样无本地缓存，通过 USB 串口或 WebUI 修改心率后实时同步。

### 自定义波形播放页（ARB 黑屏模式）

当电脑通过 WebUI 或串口推送自定义波形并执行 `ARB END` 后：
- LCD 自动切换为**纯黑底极简画面**，仅在屏幕正中用暗灰色显示两行文字：`自定义波形播放中` / `按任意键返回`（因硬件背光常亮，纯黑界面可避免展示无关的内置节律/心率参数，且绘完后零 SPI 通信）。
- 数码管自动熄灭。
- **按板上任意按键（`KEY1`–`KEY16`、`KEY17`、`KEY18`）** 均会立即停止自定义波形并返回主界面（不触发该按键原本的功能），恢复内置心电输出。

---

## WebUI 使用说明

[`web/index.html`](web/index.html) 是**单文件、零外部依赖**的网页控制台，无需安装 Python 或任何后端服务。

### 打开与连接

1. 将顶部 **`USB2 (STM-USB)`** 连接到电脑。
2. 直接双击 [`web/index.html`](web/index.html)（或双击 [`web/open-webui.cmd`](web/open-webui.cmd)，自动优先用 Chrome / Edge 打开）。
   - 需要桌面版 **Chrome** 或 **Edge**（支持 Web Serial API；Firefox / Safari 不支持）。
   - 极少数系统若因安全策略禁止 `file://` 使用串口，可运行 `python tools/serve_webui.py` 并访问 `http://127.0.0.1:8000`。
3. 点击右上角「**连接设备**」，在弹窗中选择 STM32 虚拟串口（`USB 串行设备`，USB `0x0483:0x5740`）。
4. **只读连接原则**：连接成功后网页只发送 `INFO`、`GET`、`ARB` 读取板卡当前状态并刷新界面控件，**绝不主动发送 `SET`**，不会覆盖你在板上已经调好的参数。

### 主要功能区

- **左侧控制面板**：
  - 全部内置参数均提供「**滑块 + 精确数字输入框**」双控件（滑块 90 ms 节流防抖，数字框按 Enter 或失焦立即发送）：
    - 心电节律（8 种）、心率 HR（15–300 bpm，步进 1）、幅度 AMP（0.10–3.30 Vpp，步进 0.05）、直流偏置 BIAS（0.00–3.30 V，步进 0.05）、50 Hz 工频干扰 HUM（0.00–3.30 Vpp，步进 0.05）。
    - **联律间期 CI**（150–1500 ms，步进 10）：仅在选中二联律 / 三联律 / 成对室早时启用，下方实时换算并显示「**有效值**」与「**0.8×R-R 上限**」截断提示。
  - **实时削顶告警（CLIP）**：当 `|BIAS − 1.65| + AMP/2 + HUM/2 > 1.65` 时，左侧与波形顶栏同时显示预计摆幅区间（如 `-0.15 ~ 3.45 V`）。
  - **快捷按钮**：「输出：开/关」、「回传：开/关」、「清空波形」、「读取设备状态」（重发 `INFO`/`GET`/`ARB`）、「下发全部参数」（显式将页面全部 8 项内置参数写入设备）。
  - **设备与命令日志**：显示固件信息与收发记录，底部输入框支持按 Enter 发送任意原始串口命令（如 `SET BIAS 1.2`、`UI`、`PING`）。
- **右侧实时示波区**：
  - 6 秒走纸心电纸网格（400 Sa/s，小格 0.04 s / 0.1 V，大格 0.2 s / 0.5 V），纵轴直接对应 `PA4` 实际电压 0–3.3 V。
  - 绘制蓝色虚线实时标示当前 `BIAS` 基准电平。
- **7 个教学快捷预设（不改动当前幅度 `AMP`）**：
  点击快捷预设只切换节律、心率、偏置、工频（及二联律的 CI），**刻意保留你当前设置的幅度 `AMP`**，避免在不同心律间切换时反复重调示波器/ADC 量程：

| 预设按钮 | 节律 | 心率 | 偏置 | 50 Hz 工频 | 联律间期 | 幅度 AMP |
|---|---|---|---|---|---|---|
| `正常 75` | `normal` | 75 bpm | 1.65 V | 0.00 Vpp | 不改 | **保持当前值** |
| `过速 130` | `normal` | 130 bpm | 1.65 V | 0.00 Vpp | 不改 | **保持当前值** |
| `过缓 45` | `normal` | 45 bpm | 1.65 V | 0.00 Vpp | 不改 | **保持当前值** |
| `室早二联律` | `bigeminy` | 75 bpm | 1.65 V | 0.00 Vpp | 400 ms | **保持当前值** |
| `室速 VT` | `vt` | 150 bpm | 1.65 V | 0.00 Vpp | 不改 | **保持当前值** |
| `房颤 AFib` | `afib` | 90 bpm | 1.65 V | 0.00 Vpp | 不改 | **保持当前值** |
| `50Hz 滤波测试` | `normal` | 75 bpm | 1.65 V | 0.60 Vpp | 不改 | **保持当前值** |

> 提示：使用「`50Hz 滤波测试`」时若当前幅度为默认 3.00 Vpp，叠加 0.60 Vpp 工频后会触发削顶（`CLIP` 亮起）；做滤波器测试建议将幅度调至 `1.50`–`2.00 Vpp` 留出余量。

---

## 自定义任意波形（JSON → 纯 RAM 循环回放 / ARB）

除了 8 种内置 MIT-BIH 节律外，如果你需要测试特殊病理波形（如心肌梗死 ST 段抬高、房扑锯齿波、室颤、起搏脉冲）或标准信号（正弦、方波、三角波），可以通过 WebUI 底部的「**自定义波形（纯 RAM 直通循环）**」面板或串口脚本将任意 JSON 波形推送到单片机循环播放。

### 运行机制

- **纯 SRAM 缓冲，不写 Flash**：固件在 SRAM 中分配 64 KB 缓冲区（`uint16_t s_arb_buf[32000]`），最多容纳 **32,000 个 12-bit 采样点**，掉电或复位后自动清空，不产生任何 Flash 擦写损耗。
- **采样率与时长**：支持 **50–2000 Hz**（2 kSa/s DAC 输出端自动进行线性插值并无缝首尾循环）：
  - `fs = 2000 Hz`：最长 **16 秒**
  - `fs = 500 Hz`（默认）：最长 **64 秒**
  - `fs = 50 Hz`：最长 **640 秒**
- **纯直通输出**：ARB 播放期间，内置的 `AMP`、`BIAS`、`HUM`、`HR`、`CI` 和节律均**不叠加、不缩放**，DAC 直接输出 JSON 指定的精确电压；仅响应 `RUN`（`RUN=0` 时平滑淡出到 1.65 V 中点即 DAC 码 `2048`，`RUN=1` 恢复原波形）。WebUI 会自动置灰锁定内置控制区，同时保持 400 Sa/s 波形遥测实时显示。
- **退出方式**（三选一）：按开发板上**任意按键**、在 WebUI 点「**退出自定义波形**」/「**退出自定义**」，或串口发送 `ARB STOP`。退出后立即恢复之前的内置心电配置与 LCD 主界面。

### JSON 格式规范

支持**标准对象格式**或**纯数字数组**（纯数组时自动按 `fs = 500`、`unit = "V"`、`name = "未命名波形"` 解析）：

```json
{
  "name": "ST段抬高示例",
  "fs": 500,
  "unit": "V",
  "samples": [1.0000, 1.0021, 1.0156, "..."]
}
```

| 字段 | 必填 | 类型 | 默认值 | 规则说明 |
|---|---|---|---|---|
| `name` | 否 | string | `"未命名波形"` | 仅用于网页预览标题与导出文件名，不上传至单片机 |
| `fs` | 否 | number | `500` | 采样率（Hz）。`< 50` 报错拒绝；`> 2000` 时网页自动**线性重采样**至 `2000 Hz` 并给出提示 |
| `unit` | 否 | string | `"V"` | 不区分大小写，支持三种单位：<br>• `"V"`：实际电压 `0.0–3.3 V` → `round(v / 3.3 × 4095)`<br>• `"norm"`：归一化 `-1.0–1.0` → 映射为 `1.65 + v × 1.5 V`（即 `0.15–3.15 V`）<br>• `"dac"`：原始 12-bit DAC 码 `0–4095` |
| `samples` | **是** | number[] | — | 非空有限数值数组；重采样后总点数须 `≤ 32,000`。超量程样本会自动钳位到边界并统计提示 |

> 建议：为了让循环播放的衔接处无跳变，生成波形时尽量取整数个完整周期，使首尾样本电压接近。

### WebUI 内置 4 个示教示例与 AI 生成工作流

- **一键载入 4 个内置示教示例**：
  1. **ST 段抬高（心梗）**（800 点 @ 500 Hz，1.6 s，2 拍典型弓背型 ST 段抬高）
  2. **房扑锯齿波**（1000 点 @ 500 Hz，2.0 s，300 bpm 锯齿 F 波 + 4:1 下传窄 QRS）
  3. **室颤（VF）**（1500 点 @ 500 Hz，3.0 s，多频不规则颤动波，整数周期无缝循环）
  4. **1 Hz 标准正弦**（400 点 @ 200 Hz，2.0 s，0.15–3.15 V 校准正弦，适合核对 ADC 幅度/频率精度）
- **配合大模型一键生成任意波形**：
  1. 点击「**复制 AI 生成提示词**」（已内含完整 JSON Schema 与采样率/电压约束）。
  2. 粘贴到任意 AI 对话框，在末尾补上你的需求（例如：“生成 3 秒长、500 Hz 采样、包含 2 次三度房室传导阻滞心拍的 ECG”）。
  3. 将返回的 JSON 粘贴到文本框或通过「**导入 JSON 文件**」载入，先在黑色预览画布确认波形与电压范围，再点「**推送并循环播放**」。
- 网页端采用停等协议（每块 **48 点 = 144 个十六进制字符**，等待 `OK arb rx=...` 后再发下一块），实测 200 点上传约 **15 ms**，支持进度条显示与随时取消。

### Python 脚本直接推送示例

```python
import math, serial

fs, n = 500, 500  # 1 秒 1 Hz 正弦（0.15–3.15 V）
codes = [round((1.65 + 1.5 * math.sin(2 * math.pi * i / fs)) / 3.3 * 4095) for i in range(n)]

def cmd(ser, line):
    ser.write((line + "\r\n").encode())
    while True:
        resp = ser.readline().decode(errors="replace").strip()
        if resp.startswith(("OK", "ERR")):
            assert resp.startswith("OK"), resp
            return resp

with serial.Serial("COM13", 115200, timeout=2) as ser:
    cmd(ser, f"ARB BEGIN {n} {fs}")
    for i in range(0, n, 48):
        hx = "".join(f"{c:03X}" for c in codes[i:i+48])
        cmd(ser, f"ARB DATA {hx}")
    print(cmd(ser, "ARB END"))   # 输出: OK arb active=1 len=500 fs=500.0
```

---

## 输出电平、8 种节律与联律间期（CI）数学说明

### 输出电平与直流偏置公式

DAC 为 12 位单端 0–3.3 V。设当前节律所用模板集合的原始值范围为 $[\min_q, \max_q]$，则跨度 $\text{span}_q = \max_q - \min_q$，中点 $\text{mid}_q = (\max_q + \min_q) / 2$。稳态输出电压为：

$$
V_{\text{PA4}}(t) = \operatorname{clamp}\!\left(\text{BIAS} + (\text{ECG}_q(t) - \text{mid}_q) \cdot \frac{\text{AMP}_{\text{Vpp}}}{\text{span}_q} + \frac{\text{HUM}_{\text{Vpp}}}{2} \sin(2\pi \cdot 50 \cdot t),\; 0,\; 3.3\right)\ \text{V}
$$

- **峰峰值中心 = `BIAS`**：单心拍稳态波谷在 `BIAS − AMP/2`、波峰在 `BIAS + AMP/2`。默认 `BIAS = 1.65 V`、`AMP = 3.00 Vpp` 时，波形覆盖 `0.15–3.15 V`；因 R 波向上幅度大于 S 波向下幅度，等电位基线位于约 **0.59 V**。
- **平滑过渡**：`AMP`、`BIAS`、`HUM` 的调节均通过一阶低通平滑（2 kSa/s 下系数 `0.002`，时间常数约 **0.25 s**），无阶跃跳变或爆音。
- **暂停行为（`RUN = 0`）**：内置模式下 ECG 与工频幅度一起淡出到 0，输出平滑停在 **`BIAS` 电平**（并非总是 0 V 或 1.65 V）；恢复 `RUN = 1` 时清除旧尾音，延迟 50 ms 后从干净首拍重新淡入。

### 8 种内置节律规则

记标称 R-R 间期 $\text{RR} = 60000 / \text{HR}\ (\text{ms})$，支持心率 **15–300 bpm**（基础 R-R 下限钳位 150 ms；引擎配备 `12` 个并发 voice 槽，满足 300 bpm 高心率与切换尾音叠加需求）：

| 编号 | 串口 `key` | 中文名称 | 模板序列（循环） | 拍间间隔规则 |
|---|---|---|---|---|
| 1 | `normal` | 正常窦性 | `N` | $\text{RR} \times (1 \pm 1.5\%)$ 随机窦性变异 |
| 2 | `bigeminy` | 室早二联律 | `N, V` | N→V = $\text{CI}_{\text{eff}}$；V→N = $2\,\text{RR} - \text{CI}_{\text{eff}}$（代偿间歇） |
| 3 | `trigeminy` | 室早三联律 | `N, N, V` | N→N = $\text{RR}$；N→V = $\text{CI}_{\text{eff}}$；V→N = $2\,\text{RR} - \text{CI}_{\text{eff}}$ |
| 4 | `couplet` | 成对室早 | `N, N, V, V` | N→N = $\text{RR}$；N→V = $\text{CI}_{\text{eff}}$；V→V = $\text{CI}_{\text{eff}}$；V→N = $3\,\text{RR} - 2\,\text{CI}_{\text{eff}}$ |
| 5 | `vt` | 室性心动过速 | `V` | 严格等距 $\text{RR}$（无抖动） |
| 6 | `afib` | 心房颤动 | `N` | 32 个真实记录不规则 R-R 间期（记录 202，原始均值 616 ms）循环并整体缩放到均值 = $\text{RR}$ |
| 7 | `lbbb` | 左束支阻滞 | `L` | $\text{RR} \times (1 \pm 1.5\%)$ |
| 8 | `rbbb` | 右束支阻滞 | `R` | $\text{RR} \times (1 \pm 1.5\%)$ |

- 模板说明：`N` = 正常窦性（MIT-BIH 100）、`V` = 室性早搏 PVC（119）、`L` = 左束支阻滞（109）、`R` = 右束支阻滞（118）。所有模板固定按原始 360 Hz 时长（288 点 ≈ **0.80 s**）播放，不随心率缩放 QRS 宽度。
- 节律切换时的无缝缩放：每个发声 voice 在启动时捕获所属节律的模板范围；切换至相同缩放范围的节律（如 `normal` ↔ `afib`，或 `vt` ↔ `bigeminy`/`trigeminy`/`couplet`）立即交叠切换；缩放范围不同时，先等旧 voice 自然播完（< 0.8 s）再起新节律，避免直流台阶。

### 联律间期（CI）与 50 Hz 工频干扰

- **联律间期 `CI`**（仅对 `bigeminy`、`trigeminy`、`couplet` 生效）：
  - 设定范围 **150–1500 ms**（默认 400 ms），实际生效值：
    $$\text{CI}_{\text{eff}} = \max\!\big(150,\; \min(\text{CI},\; 0.8 \times \text{RR})\big)\ \text{ms}$$
  - 每组模式的各项间隔之和恒等于 `模式拍数 × RR`，因此改变 `CI` 只改变早搏提前量和代偿间歇形状，**不改变平均心率**。
  - `GET` 回复中的 `ci=` 始终返回设定值（整数 ms），WebUI 会同步显示被 80% R-R 截断后的有效值。
- **50 Hz 工频干扰 `HUM`**：
  - 精确 **50.00 Hz** 正弦查表（2 kSa/s 下每周期恰好 40 点，Q15 表），自由运行并与心拍无关，幅度独立可调 `0.00–3.30 Vpp`。

---

## 完整 USB CDC 串口协议参考

- **连接参数**：顶部 `USB2 (STM-USB)`，USB CDC 虚拟串口（`VID 0x0483 / PID 0x5740`），波特率由 USB 全速忽略（串口助手填 `115200 8N1` 即可）。
- **行格式**：ASCII 文本，`\r` 或 `\n` 结尾（空行忽略），命令名、参数名、节律 `key`、`ON`/`OFF` 均**不区分大小写**。单行最长 **191 字符**（RX 环形缓冲 **2048 B**），超长整行丢弃并回复 `ERR line too long`。
- **应答机制**：每条命令必有且仅有一条以 `OK` 或 `ERR` 开头、`\r\n` 结尾的回复，且回复优先级高于 `W,...` 遥测帧。

### 命令总表

| 命令 | 参数与行为 | 成功回复 |
|---|---|---|
| `PING` | 连通性检测 | `OK PONG` |
| `INFO` | 查询版本、数据源、采样率、节律列表与协议版本 | `OK ECG-Gen 1.1 data=MIT-BIH fs=2000 telemetry=400 amp_unit=Vpp hum=50Hz rhythms=normal,bigeminy,trigeminy,couplet,vt,afib,lbbb,rbbb proto=2` |
| `LIST` | 查询全部可用节律 key | `OK normal,bigeminy,trigeminy,couplet,vt,afib,lbbb,rbbb` |
| `GET` | 查询全部运行状态 | `OK run=1 amp=3.00 hum=0.00 hr=75.0 rhythm=normal stream=1 amp_unit=Vpp bias=1.65 ci=400 arb=0` |
| `HELP` | 查询命令列表（不含测试钩子） | `OK commands: PING INFO GET LIST HELP \| SET AMP <0.1..3.3 Vpp> \| SET BIAS <0..3.3 V> \| SET HUM <0..3.3 Vpp> \| SET HR <bpm> \| SET CI <150..1500 ms> \| SET RHYTHM <key> \| SET RUN <0\|1> \| SET STREAM <0\|1> \| ARB [BEGIN <n> <fs>\|DATA <hex>\|END\|STOP]` |
| `SET AMP <v>` | ECG 幅度（Vpp），越界钳位到 `0.10..3.30` | `GET` 风格状态行 |
| `SET BIAS <v>` | 直流偏置（V），越界钳位到 `0.00..3.30` | `GET` 风格状态行 |
| `SET HUM <v>` | 50 Hz 工频幅度（Vpp），越界钳位到 `0.00..3.30` | `GET` 风格状态行 |
| `SET HR <bpm>` | 心率（bpm），越界钳位到 `15.0..300.0` | `GET` 风格状态行 |
| `SET CI <ms>` | PVC 联律间期设定值（ms），越界钳位到 `150..1500` | `GET` 风格状态行 |
| `SET RHYTHM <key>` | 节律 key（见上表 8 种） | `GET` 风格状态行（未知 key 回 `ERR unknown rhythm`） |
| `SET RUN <0\|1\|ON\|OFF>` | 输出开关 | `GET` 风格状态行 |
| `SET STREAM <0\|1\|ON\|OFF>` | USB 400 Sa/s 遥测开关（不影响 LCD） | `GET` 风格状态行 |
| `ARB` | 查询当前 ARB 状态 | `OK arb active=<0\|1> len=<n> fs=<x.x>` |
| `ARB BEGIN <n> [fs]` | 开启新波形上传：`n` 为 `1..32000` 整数，`fs` 为 `50..2000`（省略默认 `2000`）；会先停止已有 ARB 播放 | `OK arb begin len=<n> fs=<x.x>` |
| `ARB DATA <hex>` | 追加样本：每样本 **3 位十六进制**（12-bit DAC 码 `000`–`FFF`，不区分大小写），单行最多 **64 点**（WebUI 使用 48 点 = 144 字符） | `OK arb rx=<written>/<total>` |
| `ARB END` | 提交并启动纯 RAM 循环播放（已写入点数须严格等于 `BEGIN` 声明总数） | `OK arb active=1 len=<n> fs=<x.x>` |
| `ARB STOP` | 退出 ARB 模式（或中止上传），恢复内置心电与 LCD 主界面（幂等） | `OK arb active=0` |

### 自动化测试钩子（不在 `HELP` 中列出）

| 命令 | 作用 | 回复示例 |
|---|---|---|
| `KEY <1..16>` | 向板载 UI 事件队列注入一次矩阵键的完整轻点（按下+松开），不触发连发或 `KEY16` 长按复位 | `OK key=5`（非法参数回 `ERR bad key`） |
| `UI` | 查询板载 UI 状态（页面、选中行、输入态、运行态、削顶态） | `OK ui page=main sel=0 editing=0 run=1 clip=0`（`page` 为 `main` / `help` / `arb`，`sel` 为 `0..4`） |

### 常见错误码

| 错误回复 | 触发原因 |
|---|---|
| `ERR line too long` | 单行超过 191 字符 |
| `ERR unknown command` | 未识别命令 |
| `ERR usage: SET <key> <value>` | `SET` 缺少参数 |
| `ERR unknown setting` | `SET` 的配置项名称未知 |
| `ERR bad number` | 数值字段非合法有限浮点数（含 NaN/Inf） |
| `ERR expected 0/1` | `SET RUN` / `SET STREAM` 参数不是 `0`/`1`/`ON`/`OFF` |
| `ERR unknown rhythm` | 未知节律 key |
| `ERR bad arb params` | `ARB BEGIN` 长度不在 `1..32000` 或 `fs` 不在 `50..2000` |
| `ERR arb not started` | 未先执行 `ARB BEGIN` 就调用 `ARB DATA` 或 `ARB END` |
| `ERR bad arb data` | `ARB DATA` 十六进制长度不是 3 的倍数、含非法字符、为空、超单行 64 点或总点数溢出 |
| `ERR arb incomplete` | `ARB END` 时已接收点数少于 `ARB BEGIN` 声明点数 |
| `ERR bad key` | `KEY` 参数不是 `1..16` 纯十进制整数 |

### 400 Sa/s 遥测帧格式

当 `STREAM = 1` 且 USB 已枚举时，固件每 5 个 DAC 样本（2000 ÷ 5 = **400 Sa/s**）抽样一次，以最多 24 点为一批发送：

```text
W,2048,2051,2067,...,2310\r\n
```

每个值为 `0–4095` 的 12-bit DAC 码，对应真实输出电压 $V = \text{code} / 4095 \times 3.3\ \text{V}$。在 ARB 模式下遥测帧照常输出当前直通波形的真实 DAC 码。

---

## 工作原理、内存占用与目录结构

### 系统数据流

```text
MIT-BIH 模板 (360 Hz, 288 点, N/V/L/R) ──┐
                                         ▼
                              ┌─────────────────────────┐
                              │  ECG 合成引擎 (2 kSa/s)  │  12 个并发 voice，逐拍捕获缩放范围
                              │  8 种节律 + CI + 50 Hz   │  AMP/BIAS/HUM 一阶低通平滑 (τ≈0.25 s)
                              └────────────┬────────────┘
                                           │  (内置模式 / ARB 模式二选一)
USB CDC "ARB DATA" ──► 64 KB SRAM 缓冲 ────┤  ARB 模式：纯直通 + 线性插值 + RUN 淡出
                       (最多 32,000 点)    ▼
                       TIM6 2 kHz ──► DAC1_OUT1 (PA4), DMA1_Stream5 循环双缓冲 2×128
                                           │
                                           └──► 5:1 抽样 (400 Sa/s) ──► USB CDC "W,..." 遥测帧

CH455 矩阵键盘 / 独立键 ──► EcgUi_Task (非阻塞, 7200 B/次 SPI 预算) ──► ST7789 LCD & 七段数码管
                                  ▲
                                  └── 共享引擎 Getter/Setter ◄── EcgProto_Task ◄── USB CDC 命令
```

- **非阻塞协作式 UI**：`ui.c` 不含任何 HAL 调用，仅通过 `board.h` 抽象层绘图，因此同一份界面逻辑既运行于 STM32，又能在 PC 上直接编译执行自动化视觉回归测试。`EcgUi_Task()` 每次调用的 SPI 绘制预算上限为 **7200 字节**（约 3 ms @ 21 Mbit/s），单次绘制调用不超过 **2400 字节**，确保绘制重屏时不阻塞 USB 命令响应与遥测。
- **键盘扫描与防冲突**：CH455 按键按下触发 `PC13 (EXTI13)` 下降沿标志，主循环在安全上下文通过软件 I2C 读键码并每 5 ms 轮询松手；独立按键 `KEY18 (PG7)` / `KEY17 (PG6)` 经 20 ms 消抖后与矩阵键汇入同一事件队列，不在中断里操作 I2C。

### 实测资源占用（Keil ARMCC 5.06）

当前 `main` 编译输出（`MDK-ARM\ECG-Gen\ECG-Gen.build_log.htm`）：

```text
Program Size: Code=43470 RO-data=15870 RW-data=516 ZI-data=91540
"ECG-Gen\ECG-Gen.axf" - 0 Error(s), 0 Warning(s).
```

- **Flash 占用**：`Code + RO-data + RW-data` = **59,856 B（≈ 58.5 KiB）** / 1024 KiB（约 **5.7%**），含全部 MIT-BIH 模板与 101 个中文 16×16 字模。
- **SRAM 占用**：`RW-data + ZI-data` = **92,056 B（≈ 89.9 KiB）** / 192 KiB（约 **46.8%**），其中 64,000 B（62.5 KiB）为 ARB 纯 RAM 波形缓冲。

### 仓库目录结构

```text
ECG-Gen/
├─ Core/                       CubeMX 生成的时钟、DAC/DMA/TIM6、SPI5、GPIO、EXTI 与 main.c 钩子
├─ USB_DEVICE/                 CubeMX 生成的 USB CDC 框架与收发回调钩子
├─ Middlewares/ST/             STM32 USB Device Library
├─ Drivers/                    CMSIS 与 STM32F4xx HAL 驱动
├─ App/
│  ├─ Inc/ecg_engine.h         引擎 API、参数范围、默认值与 ARB 接口
│  ├─ Inc/ecg_proto.h          USB CDC 协议接口
│  ├─ Inc/ecg_templates.h      MIT-BIH 心拍模板声明（脚本生成）
│  ├─ Inc/ui.h                 板载 UI 页面与状态查询接口
│  ├─ Inc/ui_zh_font.h         中文文案 UTF-8 转义宏与字库声明（脚本生成，纯 ASCII）
│  ├─ Inc/board.h              UI 与硬件之间的抽象层
│  ├─ Src/ecg_engine.c         2 kSa/s DAC/DMA 合成、8 节律、50 Hz 工频与 ARB 线性插值回放
│  ├─ Src/ecg_proto.c          ASCII 命令解析、回复队列、ARB 分块接收、KEY/UI 测试钩子与遥测
│  ├─ Src/ecg_templates.c      MIT-BIH 模板数据（脚本生成）
│  ├─ Src/ui.c                 硬件无关的中文 UI 逻辑（主页面、1 周期示意图、数字输入、帮助页、ARB 黑屏页）
│  ├─ Src/ui_zh_font.c         101 个中文 16×16 1-bit 字模表（脚本生成，纯 ASCII）
│  ├─ Src/board.c              实板适配：CH455 键盘/数码管、ST7789 LCD、KEY17/KEY18 消抖
│  └─ Drv/                     移植底层驱动：LCD（ST7789/SPI5）、CH455、软件 I2C
├─ web/
│  ├─ index.html               单文件零依赖 WebUI（参数控制、6 s 走纸图、7 预设、JSON ARB 推送）
│  └─ open-webui.cmd           Windows 一键用 Chrome/Edge 打开 index.html
├─ tools/
│  ├─ ui_strings.json          板载 LCD 全部中文文案单一数据源
│  ├─ gen_zh_font.py           自动字库生成器（生成 ui_zh_font.h/c，支持 --check / --preview）
│  ├─ fetch_mitdb.py           从 PhysioNet 下载 MIT-BIH 原始记录到 data/mitdb/
│  ├─ build_templates.py       提取心拍模板并生成 ecg_templates.c/h 与 docs/templates.png
│  ├─ check_cubemx.py          只读检查 .ioc / Core / MDK 工程一致性
│  ├─ serve_webui.py           可选的本地 HTTP 静态托管（仅当浏览器限制 file:// 时使用）
│  ├─ cubemx/apply.ps1         CubeMX 命令行无界面应用外设基线并生成代码
│  ├─ cubemx/add-ui-peripherals.txt  CubeMX 脚本模板
│  └─ board/flash_reset.py     Keil 烧录 + CMSIS-DAP 硬件复位 + 等待 CDC 回答 PING
├─ tests/
│  ├─ engine/                  PC 原生引擎与协议单测（12 项检查）
│  ├─ ui/                      PC 原生 UI 逻辑与像素渲染单测（14 项检查 + snapshots/）
│  └─ shim.c, stubs/           宿主 DLL 测试桩
├─ docs/
│  ├─ cubemx-setup.md          CubeMX 完整外设基线与手工复现参考手册
│  ├─ templates.png            4 种 MIT-BIH 心拍模板对比图
│  └─ ui/                      7 张中文 LCD 渲染快照（同步自 tests/ui/snapshots/）
├─ firmware/                   重构前旧版 MVP 备份镜像（见 firmware/README.md）
├─ MDK-ARM/                    Keil MDK 工程（ARMCC 5.06）
└─ ECG-Gen.ioc                 CubeMX 工程文件
```

---

## 中文文案与自动字库生成流程

板载 LCD 上显示的所有中文字符均由脚本自动从 Windows 系统字体的嵌入式 16×16 宋体位图提取，**修改界面中文文案时不需要手工取模**：

1. 编辑 [`tools/ui_strings.json`](tools/ui_strings.json)，修改或新增文案条目。
2. 运行生成脚本（需要 Python 包 `Pillow` 与 Windows `simsun.ttc`，缺字时自动回退至 `simhei.ttf` / `msyh.ttc`）：

   ```powershell
   python tools/gen_zh_font.py                 # 重新生成 App/Inc/ui_zh_font.h 和 App/Src/ui_zh_font.c
   python tools/gen_zh_font.py --check         # 校验生成产物与 ui_strings.json 一致（已兼容 CRLF/LF）
   python tools/gen_zh_font.py --preview out.png  # 可选：导出全部字模总览图供目视检查
   ```

3. **编码安全设计**：生成的 `ui_zh_font.h` 和 `ui_zh_font.c` 严格为 **纯 7-bit ASCII**（所有中文字符串转为 `\xNN` UTF-8 字节转义，字模按 Unicode 码点升序排列供运行时二分查找），避免 Keil ARMCC 5.06 和 Windows MSVC 在中文 GBK/CP936 环境下出现编码警告或乱码。当前包含 **101 个中文/全角字模**（约 3.2 KB RO-data）。

---

## 构建、烧录、CubeMX 与测试验证

### 编译（Keil MDK / ARMCC 5.06）

使用 Keil μVision（工具链 `ARMCC V5.06 update 7 build 960`）打开 `MDK-ARM/ECG-Gen.uvprojx` 按 `F7`，或在仓库根目录用 PowerShell 编译：

```powershell
$p = Start-Process -FilePath 'C:\Keil_v5\UV4\UV4.exe' `
  -ArgumentList '-b','MDK-ARM\ECG-Gen.uvprojx','-j0' -Wait -PassThru
$p.ExitCode    # 0 = 0 Error 0 Warning，1 = 有 Warning，2 = 有 Error
```

查看结果：`MDK-ARM\ECG-Gen\ECG-Gen.build_log.htm`。当前 `main` 为 **`0 Error(s), 0 Warning(s)`**。

### 一键烧录、复位与 USB 自动重枚举

插好底部 `USB1 (DAP-LINK)`（烧录）和顶部 `USB2 (STM-USB)`（验证 CDC），在仓库根目录运行（需安装 `pyserial` 和 `hidapi`）：

```powershell
python tools/board/flash_reset.py
```

脚本依次完成：
1. 调用 `UV4.exe -f MDK-ARM\ECG-Gen.uvprojx -j0` 下载固件。
2. 通过板载 CMSIS-DAP（`0xC251:0xF001`）经 SWD 向 `SCB->AIRCR` 写入 `SYSRESETREQ` 复位芯片（解决 `UV4 -f` 烧完后芯片停留在 Flash 下载算法里未启动的问题）。
3. 固件启动后在 `USER CODE SysInit` 中自动将 `PA12 (USB D+)` 拉低 **300 ms** 强制电脑重新枚举 COM 口（无需拔插数据线），脚本随后轮询并发送 `PING`，收到 `OK PONG` 后返回退出码 `0`。
- 常用参数：`--reset-only`（仅复位并等 `PING`）、`--timeout 20`、`-v`。

### CubeMX 命令行配置流程

**切勿手工修改 `ECG-Gen.ioc` 或 CubeMX 生成代码区**。外设配置通过 CubeMX 6.18.1 无界面脚本模式维护：

```powershell
pwsh -NoProfile -File tools\cubemx\apply.ps1    # 幂等应用外设基线并重新生成代码（约 25–30 s）
python tools\check_cubemx.py                    # 只读一致性核对（含 App 5 文件与 Board 7 文件）
```

`check_cubemx.py` 核对时钟（PLLQ=7 → USB 48 MHz）、DAC/DMA/TIM6、USB CDC、SPI5/GPIO/EXTI、NVIC 以及 Keil 中自建分组 `Application/User/App`（`ecg_engine.c`、`ecg_proto.c`、`ecg_templates.c`、`ui.c`、`ui_zh_font.c`）和 `Application/User/Board`（`board.c` 及 `App/Drv/` 全部 6 个驱动源文件）。详细配置参考 [`docs/cubemx-setup.md`](docs/cubemx-setup.md)。

### 宿主自动化测试（无需硬件）

在 PC 上用 MSVC 将固件 C 源码直接编为宿主 DLL 运行（需安装 MSVC 与 `numpy`）：

```powershell
python tools/gen_zh_font.py --check             # 字库与文案一致性检查 → OK (101 glyphs)
python tools/check_cubemx.py                    # CubeMX 与 Keil 工程一致性 → All checks passed.
python tests/engine/run_tests.py --rebuild      # 引擎 + 协议单测 → 12 passed, 0 failed
python tests/ui/run_tests.py --rebuild          # 板载 UI 逻辑与渲染单测 → 14 passed, 0 failed
```

- **引擎与协议测试（12 项）**：8 节律 × 宽心率（15–300 bpm）精度、PVC 联律间期与平均心率、削顶统计、随机时刻节律切换连续性、参数平滑斜坡与 RUN 暂停/恢复、50 Hz 工频精度、完整串口协议断言、暂停电平随 BIAS、摆幅中心随 BIAS、BIAS 斜坡、显示抽头、以及 **ARB 纯 RAM 波形上传/线性插值/边界错误/RUN 淡出/退出恢复**。
- **板载 UI 测试（14 项）**：主界面中文布局、5 行选择与循环、节律直选与步进、信号源数字直输（含小数点/退格/确认/取消/钳位）、独立按键 `KEY18(-)`/`KEY17(+)` 步进与连发、`KEY16` 短按启停与 2 秒长按复位、按键说明页、削顶标记/心跳点/数码管/USB 同步、`KEY`/`UI` 协议钩子、SPI 绘制预算纪律、1 周期静态波形预览（含幅度/偏置/工频/关输出）、ARB 黑屏页面与任意键退出、7 张 PNG 快照渲染，以及字库纯 ASCII 卫生检查。

### 真机验证记录与交付目视核对清单

**已通过真实 STM32F429 开发板验证（2026-12-18，烧录最新 `main` 固件，经 `COM13` 实测）**：
- `UV4 -b` 编译 `0 Error(s), 0 Warning(s)`，CMSIS-DAP 烧录复位后 USB CDC 自动重枚举并响应 `PING`。
- `INFO`、`GET`、`LIST`、`HELP`、`UI`、`KEY` 全部命令与预期完全一致；默认参数与 15–300 bpm 心率设置正常。
- **ARB 全链路真机实测**：200 点 1 Hz 正弦波分块上传耗时 **15 ms**；进入 ARB 后 `UI` 返回 `page=arb`；实时 400 Sa/s 遥测峰值范围 `186..3909`（与理论值 **0 码误差**）；`SET RUN 0` 平滑收敛至中点 `2048..2049`；注入 `KEY 5` 或发送 `ARB STOP` 均自动退出 ARB 并恢复 `arb=0, page=main`。

**面向整板实物交付的人工核对清单**：
- [ ] 上电目视 LCD 主界面：顶部 `心电发生器`、绿色心跳点按 75 bpm 闪烁、`输出:开`；波形区显示 1 周期清晰正常心电示意图；下方 5 行中文清晰无乱码，第 13 行提示居中。
- [ ] 四位七段数码管右侧显示 `75`（最左位灭）。
- [ ] 实按矩阵键 `KEY1`–`KEY8` 直接切换 8 种节律；按 `KEY8` 移到心率行，依次按 `1` `2` `0` `KEY15` 确认，数码管变为 `120`。
- [ ] 实按数码管下方 `KEY18 (左)` / `KEY17 (右)` 观察步进与按住连发；按 `KEY12` 查看全中文 4×4 按键说明页并按任意键返回。
- [ ] 短按 `KEY16` 切换输出关/开（数码管随开关灭/亮）；按住 `KEY16` 2 秒看进度条走满并恢复默认。
- [ ] 用 Chrome/Edge 打开 `web/index.html` 连接 `USB2`，推送一个内置 ARB 示例（如 ST 段抬高），确认板载 LCD 进入纯黑两行暗灰提示页、数码管熄灭，实按板上任意键退出并恢复主界面。
- [ ] 示波器探头接 `PA4` / `GND`，核对默认正常窦性波形（75 bpm、峰谷约 0.15–3.15 V、基线约 0.59 V）及接后级待测板 `PC2` 的采集效果。

---

## 数据来源与许可

- **心拍模板数据源**：**MIT-BIH Arrhythmia Database v1.0.0**（PhysioNet：<https://physionet.org/content/mitdb/1.0.0/>）
- **论文引用**：Moody GB, Mark RG. *The impact of the MIT-BIH Arrhythmia Database.* IEEE Engineering in Medicine and Biology Magazine, 20(3):45–50, May–June 2001. DOI: `10.1109/51.932724`
- **数据许可**：**ODC Attribution License v1.0 (ODC-BY 1.0)**（再分发时请保留上述出处与引用）

| 模板 | MIT-BIH 记录 | 标注 | 提取方式 |
|---|---|---|---|
| `N` 正常窦性 | 100 | `N` | 58 个心拍逐点中位数 |
| `V` 室性早搏（PVC） | 119 | `V` | 60 个心拍逐点中位数 |
| `L` 左束支阻滞（LBBB） | 109 | `L` | 58 个心拍逐点中位数 |
| `R` 右束支阻滞（RBBB） | 118 | `R` | 59 个心拍逐点中位数 |
| AFib R-R 序列 | 202 | `(AFIB` 片段 | 32 个真实 N-N 间期（均值 616 ms） |

原始模板形态预览见 [`docs/templates.png`](docs/templates.png)。如需重新从 PhysioNet 提取：

```powershell
pip install wfdb scipy numpy matplotlib
python tools/fetch_mitdb.py               # 下载至 data/mitdb/（不入库）
python tools/build_templates.py --plot    # 重建 ecg_templates.c/h 与 docs/templates.png
```

固件、工具链脚本与 WebUI 代码为本项目实现；`App/Drv/` 下的 CH455 / ST7789 / 软件 I2C 底层驱动移植自实验课程基础工程（保留原文件头声明）。`firmware/baseline-mvp-2026-12-06/` 为重构前的旧版 MVP 备份镜像，详见 [`firmware/README.md`](firmware/README.md)。

---

## 已知限制与常见问题排查

### 已知限制

- **高心率（> 100 bpm）模板重叠削顶**：模板固定按原始 0.80 s 播放，高心率下相邻心拍叠加可能导致实际峰值略高于单拍设定幅值（尤其在 3.00 Vpp 附近）。`削顶 / CLIP` 判定公式仅依据 `|BIAS − 1.65| + AMP/2 + HUM/2 > 1.65`，不含模板叠加峰值；高心率测试遇到轻微削顶时适当调低 `AMP` 即可。
- **房颤（AFib）简化模型**：使用正常心拍形态叠加记录 202 的 32 个真实不规则 R-R 循环缩放，未模拟基线 f 波；受限于 32 拍循环窗口，极短时间窗口统计的实测心率可能与设定值存在 ±5% 以内偏差（其余节律误差 < 0.2%）。
- **DAC 无硬件抗镜像滤波器**：2 kSa/s 零阶保持输出含高频台阶；接入高带宽模拟前端时建议外加 RC 低通滤波（如 150 Hz）。
- **ST7789 背光硬件常亮**：开发板未将 LCD 背光引脚连至 MCU，因此 ARB 播放模式采用「纯黑底 + 两行暗灰居中文字」实现视觉静默，无法软件关闭背光 LED。
- **无掉电参数保存**：所有脱机参数、WebUI 设置及 ARB 波形均保存在 SRAM 中，复位或断电后恢复默认出厂状态。

### 常见问题排查

1. **插上 USB 后电脑找不到 COM 口**
   - 首先确认数据线插在**顶部 `USB2 (STM-USB)`**（而非底部 `USB1 DAP-LINK`），且线材支持数据传输（非纯充电线）。
   - 检查是否已安装 ST 官方 **STM32 Virtual COM Port** 驱动；设备管理器应显示 `USB 串行设备`（`VID_0483&PID_5740`）。
   - 刚用 Keil 下载完若未复位，MCU 仍停在下载算法中不会枚举 USB——请按板载 `RESET1` 或运行 `python tools/board/flash_reset.py`。

2. **串口打开报错「拒绝访问 / PermissionError(13)」或烧录验证脚本连不上串口**
   - 同一时刻只能有一个程序占用该 COM 口。请检查是否还有已连接设备的 Chrome/Edge **WebUI 标签页** 或串口助手尚未断开/关闭。

3. **连接 WebUI 后波形区没有曲线，或一直是一条水平直线**
   - 若完全没有波形：查看左侧「回传」按钮是否为「`回传：关`」（此前发过 `SET STREAM 0`），点击打开即可。
   - 若是一条水平直线：查看「输出」状态是否为 `输出:关`（暂停时输出会停在当前 `BIAS` 电压，ARB 暂停时停在 `1.65 V`）；短按 `KEY16` 或点网页「输出：开」恢复。

4. **为什么 WebUI 左侧滑块变暗无法拖动？**
   - 设备当前正处于**自定义波形（ARB）直通播放模式**。点击页面上的「**退出自定义波形**」按钮，或按开发板上**任意按键**即可退出并恢复内置心电控制。

5. **为什么 `AMP = 3.00 Vpp` 时波形底部不是 0 V、基线也不是 0 V？**
   - 正常现象。DAC 为单端 0–3.3 V 输出，波形以 `BIAS`（默认 1.65 V）为峰峰中心，上下覆盖 0.15–3.15 V；且 ECG 波形本身上下不对称（R 波高度远大于 S 波深度），因此等电位基线位于约 0.59 V。

6. **修改 `tools/ui_strings.json` 后编译报错或屏幕上字变成方框/缺失**
   - 修改 JSON 后必须运行 `python tools/gen_zh_font.py` 重新生成 `App/Inc/ui_zh_font.h` 和 `App/Src/ui_zh_font.c`，并用 `python tools/gen_zh_font.py --check` 校验通过后再编译 Keil 工程。
