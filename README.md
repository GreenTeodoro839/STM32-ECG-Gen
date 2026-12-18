# STM32F429 ECG 波形发生器（ECG-Gen）

基于 STM32F429IGT6 的心电波形发生器，在高校电子学实验室里当作一个“已知良好”的心电信号源使用：一块 STM32F429 板运行 ECG-Gen，它的 DAC 输出 **PA4** 经一根跳线接到另一块板的 ADC 输入 **PC2**（两块板 GND 共地）。后级板子不用接模拟前端、也不用等真人电极信号，就能调试自己的心电采集与显示程序。实验室给每个人配的信号源只输出正常心电；ECG-Gen 额外提供多种节律、可调心率、幅度、直流偏置和 50 Hz 工频干扰，以及可调的拍间间隔。

改造后它直接在板上操作：**4×4 矩阵键盘**（键标 1..16）、**ST7789 240×240 LCD**、**4 位七段数码管**，外加一个独立按键 **KEY1**。USB CDC 命令和浏览器 WebUI 保留为备用入口。波形仍由 DAC + DMA 从 PA4 输出，心拍形态来自真实的 **MIT-BIH Arrhythmia Database**（PhysioNet）。

固件版本 1.1（`INFO` 报 `ECG-Gen 1.1 ... proto=2`，LCD 顶栏显示 `ECG-Gen 1.1`）。

## 功能

- **真实数据**：正常窦性、PVC、LBBB、RBBB 心拍模板由 MIT-BIH 数据库的记录 100 / 119 / 109 / 118 提取；房颤的 R-R 间期来自记录 202 的真实 AFIB 片段。固件里没有拍脑袋编的波形。
- **板上直接操作**：主页面显示实时波形和六个参数行，自定义序列有独立的 16 槽位编辑页；改完立即生效，不需要电脑。
- **可控制**：
  - 幅度 AMP 0.10–3.30 Vpp（默认 3.00 Vpp）
  - 直流偏置 BIAS 0.00–3.30 V（默认 1.65 V），是峰峰值摆幅的中心，可调，不再固定在 1.65 V
  - 50 Hz 工频干扰 HUM 0–3.3 Vpp（默认 0），与 ECG 幅度独立叠加，用于陷波/滤波测试
  - 心率 HR 30–200 bpm（默认 75 bpm；只改变 R-R 间期，不拉伸 QRS 形态）
  - 9 种节律：`normal`、`bigeminy`、`trigeminy`、`couplet`、`vt`、`afib`、`lbbb`、`rbbb`、`custom`
  - PVC 联律间期 CI 150–1500 ms（默认 400 ms；只用于二联律、三联律、成对 PVC）
  - 自定义序列 `custom`：1–16 个槽位，每个槽位选心拍模板（N/V/L/R）和到下一拍的间隔 200–3000 ms
  - 输出开/关 RUN（关闭时 ECG 和工频一起淡出到偏置电平）、波形回传开/关 STREAM
- **4 位七段数码管**：输出开着时显示当前心率（自定义序列显示平均心率），输出关闭时熄灭。
- **USB CDC 虚拟串口（备用）**：插电脑即可识别为 `USB 串行设备`（VID 0483 / PID 5740），不需要 USB-TTL；任意串口助手可发命令。
- **WebUI（备用）**：Chrome/Edge 的 Web Serial 直接连 CDC，实时画 ECG 纸网格波形（400 Sa/s 抽样），6 s 窗口。连接时只读取设备状态，不会覆盖板上参数。
- **DAC + DMA 连续输出**：TIM6 以 2 kSa/s 触发 DAC1_OUT1(PA4)，DMA1_Stream5 循环搬运，CPU 只在半缓冲中断里合成下一段。
- **波形回传**：400 Sa/s 的 ASCII 批量帧，网页端绘图（50 Hz 干扰有 8 点/周期，便于观察）。

## 硬件

| 项目 | 连接 |
|---|---|
| MCU | STM32F429IGT6，LQFP176，25 MHz HSE，SYSCLK 168 MHz |
| USB | USB1 micro-USB，PA11 = OTG_FS_DM，PA12 = OTG_FS_DP；板上的 D+ 上拉是外部固定的，固件每次启动把 PA12 拉低 300 ms 让主机重新枚举 |
| 模拟输出 | PA4 = DAC1_OUT1，0–3.3 V 单端，GND 共地 |
| LCD | ST7789 240×240，SPI5：PF9 = MOSI，PH6 = SCK，PH7 = LCD_DC，PH13 = LCD_RST，21 Mbit/s，无 DMA |
| 键盘与数码管 | CH455：4×4 矩阵键盘 + 4 位七段数码管，软件 I2C（PC14 = SCL，PC15 = SDA）；CH455_INT 接 PC13（EXTI13 下降沿，上拉） |
| 独立按键 | KEY1 = PG6（低有效，内部上拉，20 ms 消抖）；KEY2 = PG7（上拉输入，未使用） |
| 调试/烧录 | CMSIS-DAP 适配器（SWD，Keil 工程选 CMSIS-DAP Debugger），流程见「构建与烧录」 |
| 晶振 | 25 MHz（HSE） |

引脚和外设的精确 CubeMX 参数见 [`docs/cubemx-setup.md`](docs/cubemx-setup.md) §11。

## 板上操作

下面的 LCD 图片是**原生 UI 测试的 PC 端渲染**（`tests/ui/snapshots/` 的副本，用与固件相同的 `ui.c` 逻辑画到 240×240 画布），不是实机照片；实机屏幕的显示还在等待人工目视确认（见「已知限制与常见问题」里的核对清单）。界面里只有英文/ASCII 文字（8×16 点阵，可打印 ASCII 0x20–0x7E），整个屏幕是 30 列 × 15 行字符。

| 主页面：正常窦性，默认参数 | 主页面：自定义序列 + 50 Hz 工频，CLIP 亮起 | 主页面：输出关闭（OUT OFF） |
|---|---|---|
| ![主页面，NORMAL，75 bpm，3.00 Vpp](docs/ui/main_normal.png) | ![主页面，CUSTOM，HUM 0.50 Vpp，右上角 CLIP](docs/ui/main_custom_clip.png) | ![主页面，OUT OFF，波形是一条偏置电平直线](docs/ui/main_off.png) |

### 主页面

- **顶栏**：左边是 `ECG-Gen 1.1`；右边显示输出状态 `OUT ON`（绿）或 `OUT OFF`（红）；参数会把波形推进 DAC 电轨时，右上角出现琥珀底黑字的 `CLIP` 标记。
- **波形区**：占屏幕上部（240 × 112 像素），把 DAC 实际输出的码值画成绿色扫描线，从左向右刷新。纵轴 0–3.3 V，横线刻度是 3.3 / 2.475 / 1.65 / 0.825 / 0 V，竖线每 24 列一条（240 ms）。每个 10 ms 列取 4 个 400 Sa/s 采样点的最小/最大值画成竖线段，走满 240 列约 2.4 s 后回到最左侧重画。它用的是引擎的显示抽头，与 `STREAM` 开关无关。
- **六个参数行**（第 8–13 个字符行，位于波形区下方）：

| 行 | 标签 | 显示内容 | 说明 |
|---|---|---|---|
| 1 | `RHYTHM` | `NORMAL`、`BIGEMINY`、`TRIGEMINY`、`COUPLET`、`VT`、`AFIB`、`LBBB`、`RBBB`、`CUSTOM` | 节律 key 的大写形式 |
| 2 | `HR` | 如 `75 bpm` | 心率设定值（四舍五入到整数） |
| 3 | `AMP` | 如 `3.00 Vpp` | ECG 峰峰值幅度 |
| 4 | `BIAS` | 如 `1.65 V` | 直流偏置（峰峰值中心） |
| 5 | `HUM` | 如 `0.00 Vpp` | 50 Hz 工频干扰幅度 |
| 6 | `CI` / `SEQ` / `---` | `CI` 行如 `400 ms`；`SEQ` 行固定为 `EDIT >`；其余为 `---` | `CI` 只在 `BIGEMINY`、`TRIGEMINY`、`COUPLET` 出现；`SEQ` 只在 `CUSTOM` 出现 |

  当前选中的行整行反白（白底黑字），其余行是浅蓝标签、白色数值。底部提示行每 3 s 在 `2/8 SEL 4/6 ADJ 5 RUN 10 SEQ` 和 `HOLD 16: RESET DEFAULTS` 之间轮换。
- 界面不缓存任何设置：每次重画都重新读引擎的当前值，所以通过 USB 改的参数也会立即反映到 LCD 和数码管上。
- `CLIP` 的判定条件是 `|BIAS − 1.65| + AMP/2 + HUM/2 > 1.65`（严格大于；`AMP 3.30 Vpp`、`BIAS 1.65 V`、`HUM 0` 正好占满 0–3.3 V，不算 CLIP）。它只看 AMP / BIAS / HUM 三个设定值，不包含高心率下模板叠加造成的额外峰值，也与 RUN 是否开启无关。

### 主页面按键

键号就是矩阵键盘上印的 1..16。`KEY1` 是独立的轻触按键，不属于矩阵。

| 键 | 作用 |
|---|---|
| `2` | 选中行下移一行：RHYTHM → HR → AMP → BIAS → HUM → 第 6 行 → 回到 RHYTHM |
| `8` | 选中行上移一行，反向回绕 |
| `4` | 减小选中行的值（各行的步进见下表） |
| `6` | 增大选中行的值 |
| `5` | 输出开/关（RUN）翻转一次 |
| `10` | 打开自定义序列编辑页；如果当前节律不是 `CUSTOM`，会先切到 `CUSTOM` 并立即按当前序列播放 |
| `16` 按住 ≥ 2 s | 恢复全部默认设置（只在主页面有效，见下文「恢复默认」） |
| `KEY1` | 在任意页面（包括编辑页）翻转输出开/关；按下沿生效一次 |

其余键（`1`、`3`、`7`、`9`、`11`–`15`）在主页面无作用；`16` 短按无作用；`KEY2` 未使用。

选中行的 `4` / `6` 步进和限幅：

| 选中行 | `4` / `6` 的作用 | 范围与步进 |
|---|---|---|
| RHYTHM | 前一个 / 后一个节律 | 9 种循环，顺序 `normal → bigeminy → trigeminy → couplet → vt → afib → lbbb → rbbb → custom → normal`；`4` 反向，`normal` 往前是 `custom` |
| HR | 心率减 / 加 | 30–200 bpm，每步 1 bpm |
| AMP | 幅度减 / 加 | 0.10–3.30 Vpp，每步 0.05 Vpp |
| BIAS | 偏置减 / 加 | 0.00–3.30 V，每步 0.05 V |
| HUM | 工频干扰减 / 加 | 0.00–3.30 Vpp，每步 0.05 Vpp |
| 第 6 行（仅二联律 / 三联律 / 成对 PVC） | 联律间期减 / 加 | 150–1500 ms，每步 10 ms；其它节律下按 `4` / `6` 无效 |

- LCD 和 `GET` 显示的是 CI 的**设定值**（如 `ci=600`）；播放时实际生效的联律间期还会被限制在 80% 的正常 R-R 以内，见「节律与间隔」。
- **连发**：`2`、`4`、`6`、`8` 按住不放时生效——按下立即动作一次，按住 400 ms 后第一次重复，之后每 100 ms 重复一次，直到松键。其它键按住不连发。USB 的 `KEY n` 测试钩子注入的是完整的“按下 + 松开”，不会连发，也不会触发 `16` 的长按复位。
- 所有设置只保存在 RAM 中，没有掉电保存；复位或重新上电后回到「快速开始」里的上电默认值。

### 自定义序列编辑页

在主页面按 `10` 进入（同时把节律切到 `CUSTOM`）。编辑页不显示波形，13 行区域全部用来列出槽位；返回主页面后才重新从左侧扫描波形。编辑没有“保存”步骤：每次改动直接写进引擎，正在播放的序列会从第 1 槽重新开始。

| 编辑页：选中槽位 1，高亮模板字段 | 编辑页：高亮间隔字段（毫秒） | 编辑页：16 槽位，窗口滚到槽位 4–16 |
|---|---|---|
| ![CUSTOM SEQUENCE 4/16，槽位1的模板N黄色高亮](docs/ui/editor_tpl.png) | ![CUSTOM SEQUENCE 4/16，槽位1的间隔字段“ 800”黄色高亮](docs/ui/editor_ms.png) | ![CUSTOM SEQUENCE 16/16，显示槽位4到16，槽位16被选中](docs/ui/editor_slot16.png) |

- 顶栏是 `CUSTOM SEQUENCE  n/16`（`n` 是当前槽位数，1–16）。
- 每行一个槽位，格式如 `  1  N   800ms`、`  4  N  1250ms`：槽位号、模板字母、到下一拍的间隔（毫秒）。当前槽位整行蓝底白字；当前高亮的字段是黄底黑字——模板字段只有那一个字母，间隔字段是 `%4d` 的 4 个字符（如 ` 800` 连同它前面的空格一起高亮）。底部提示行每 3 s 在 `2/8 SEL 4/6 EDIT 5 FLD 10 BACK` 和 `3 INS 9 DEL 4/6 EDIT 5 FLD` 之间轮换。
- 一次最多显示 13 个槽位；光标移出窗口时列表跟随滚动（例如光标在 16 号槽时显示 4–16）。
- 模板字母：`N` = 正常窦性心拍，`V` = 室性早搏 PVC，`L` = 左束支阻滞，`R` = 右束支阻滞。

编辑页按键：

| 键 | 作用 |
|---|---|
| `2` | 光标下移一个槽位；已在最后一个槽位时不动 |
| `8` | 光标上移一个槽位；已在槽位 1 时不动 |
| `4` | 高亮字段减一：模板字段按 `N → R → L → V → N` 反向循环；间隔字段 −10 ms |
| `6` | 高亮字段加一：模板字段按 `N → V → L → R → N` 循环；间隔字段 +10 ms（200–3000 ms 钳位，保持原模板） |
| `5` | 在模板字段和间隔字段之间切换高亮 |
| `3` | 在当前槽位后面插入一个它的副本，光标移到副本上；已经是 16 个槽位时无效 |
| `9` | 删除当前槽位；只剩 1 个槽位时无效。删除后光标留在原位置（显示的是原来的下一槽）；删的是最后一槽时光标回到新的最后一槽 |
| `10` | 回到主页面，节律保持 `CUSTOM` |
| `16` | 无效；长按复位只在主页面生效 |
| `KEY1` | 翻转输出开/关（任意页面都有效） |

`2`、`4`、`6`、`8` 在编辑页同样连发（400 ms 后首次重复，之后每 100 ms）。`3`、`5`、`9`、`10` 不连发。

### 七段数码管

- CH455 驱动的 4 位七段数码管只使用右侧 3 位：最左一位始终熄灭，前导零不显示（位权不够的更高位熄灭），不使用小数点。
- 输出开着（RUN=1）且节律不是 `CUSTOM` 时，显示心率设定值四舍五入后的整数（30–200），例如默认显示 `75`。
- 节律是 `CUSTOM` 时，显示该序列的**平均心率**：`60000 × 槽位数 ÷ 各槽间隔之和`，四舍五入，上限 999。默认序列 800 + 800 + 400 + 1250 = 3250 ms，4 个槽位，240000 / 3250 = 73.85 → 显示 `74`；单槽 200 ms 显示 `300`，三槽各 3000 ms 显示 `20`。
- 输出关着（`OUT OFF`，无论是键 `5`、`KEY1` 还是 USB `SET RUN 0`）时整个数码管熄灭；重新打开后恢复显示当前值。
- 与 LCD 一样跟随 USB 改动，例如 `SET HR 120` 后显示 `120`。

### 恢复默认

在**主页面**按住键 `16` 至少 2 s（2000 ms）即恢复引擎的全部默认设置：`AMP 3.00 Vpp`、`BIAS 1.65 V`、`HUM 0.00 Vpp`、`HR 75 bpm`、`CI 400 ms`、`RHYTHM normal`、输出开、回传开，自定义序列恢复为 4 槽 `N 800 / N 800 / V 400 / N 1250`。一次按住只触发一次。以下情况不触发：按住不到 2 s 就松开、按住期间又按了别的键、在编辑页按住 `16`。恢复后 LCD 和数码管显示对应默认值（数码管 `75`）。

## 快速开始

### 两块板的接法

1. 断电接线：用一根跳线把运行 ECG-Gen 的这块板的 **PA4**（DAC1_OUT1）接到另一块板的 **PC2**（ADC 输入）。
2. 再用一根线把两块板的 **GND** 连在一起（共地）；这是信号回流路径，不能省。
3. 只观察波形时，也可以把示波器探头接 PA4、地夹接 GND。

PA4 输出的是 0–3.3 V 单端模拟电压，不是电极上的 µV–mV 微弱信号；后级板按自己的 ADC 量程和偏置要求设置采样（需要更小信号时在 PA4 后外加衰减网络）。

### 烧录

按「构建与烧录」编译并用 `python tools/board/flash_reset.py` 烧录复位（Keil 下载后走 CMSIS-DAP 复位并等 CDC 口 `PING` 应答）。没有电脑也可以直接用已烧好的板子上电运行；默认参数立刻开始输出。

烧录或复位后固件会在启动时把 USB D+ 拉低 300 ms 强制主机重新枚举，所以 Windows 上 COM 口会自动重新出现，不需要重插数据线。PC 端需要安装 ST 的 **STM32 Virtual COM Port 驱动**，设备在设备管理器里显示为 **“USB 串行设备”**（VID 0483 / PID 5740）；安装驱动前可能看不到 COM 口（见「已知限制与常见问题」）。

### 上电默认值

| 项目 | 默认值 |
|---|---|
| 输出 RUN | 开（`OUT ON`） |
| 节律 RHYTHM | `normal`（正常窦性） |
| 心率 HR | 75 bpm |
| 幅度 AMP | 3.00 Vpp |
| 直流偏置 BIAS | 1.65 V |
| 50 Hz 工频干扰 HUM | 0.00 Vpp（关） |
| 联律间期 CI | 400 ms |
| 波形回传 STREAM | 开 |
| 自定义序列 | 4 槽：`N 800`、`N 800`、`V 400`、`N 1250`（ms） |

默认参数下 PA4 输出正常窦性心电：75 bpm、3.00 Vpp，摆幅 0.15–3.15 V，峰峰中心（偏置）1.65 V，等电位基线约 0.59 V，一个心拍约 0.8 s，QRS 宽约 80–100 ms。LCD 主页面应显示 `NORMAL`、`75 bpm`、`3.00 Vpp`、`1.65 V`、`0.00 Vpp`、`---`，数码管显示 `75`。

## 输出电平与偏置

DAC 为 12 位、单端 0–3.3 V。幅度控件单位是 **Vpp（峰峰值）**，范围 0.1–3.3 Vpp；**BIAS 是峰峰值摆幅的中心电平**，范围 0–3.3 V，默认 1.65 V，可通过 LCD 的 `BIAS` 行或 `SET BIAS` 调节。稳态输出为：

```
span_q = max_q − min_q
mid_q  = (max_q + min_q) / 2
PA4    = clamp( BIAS + (ECG_q − mid_q) × (AMP_Vpp / span_q)
                    + sin(2π·50·t) × (HUM_Vpp / 2), 0, 3.3 )  V
```

- `ECG_q` 是当前所有发声心拍模板叠加后的波形；`min_q` / `max_q` 是当前节律所用模板的峰谷范围：内置节律取该节律节拍序列用到的模板的并集（`normal`/`afib` 只有正常模板；`lbbb`、`rbbb` 各自模板；`vt` 是 PVC 模板；`bigeminy`/`trigeminy`/`couplet` 是正常 + PVC，而 PVC 模板的峰谷范围本身覆盖正常模板），`custom` 取序列里实际出现的模板的并集（例如只用 `L`、`R` 时按这两个模板的并集缩放）。
- 映射后每个心拍 voice 的峰谷正好是 `BIAS − AMP/2` 到 `BIAS + AMP/2`，峰峰值 AMP，中心是 BIAS（多个 voice 在快速心律下重叠时相加，会超出这个范围，见文末限制）。**峰峰中心不再固定为 1.65 V**：默认偏置 1.65 V 时，1.0 Vpp 覆盖 1.15–2.15 V，0.1 Vpp 覆盖 1.60–1.70 V，3.3 Vpp 覆盖 0–3.3 V；把 BIAS 设为 1.00 V、AMP 设为 1.0 Vpp 则覆盖 0.50–1.50 V。
- 默认参数（BIAS 1.65 V、AMP 3.00 Vpp、HUM 0）下，正常心电覆盖 **0.15–3.15 V**。ECG 波形本身上下不对称（R 波向上的量大于 S 波向下的量），等电位基线因此低于峰峰中点，约 0.59 V。
- 幅度/偏置/工频的改动逐样本平滑过渡（2 kSa/s 下一阶平滑，时间常数约 0.25 s），不会出现电压台阶或爆音。
- **暂停（RUN=0）时输出停在 BIAS 电平**：ECG 幅度和工频干扰一起淡出到零，只剩直流偏置。默认偏置下是 1.65 V；如果 BIAS 调到了 0.84 V，暂停后就是 0.84 V。恢复输出时丢掉暂停前的尾音，从干净的第一拍重新开始。暂停期间若 `STREAM` 仍为 1，回传的是偏置电平的码值（一条直线）。
- 输出只做 0–3.3 V 硬限幅（DAC 码 0–4095）。ECG 与工频相加可能超过 3.3 V 或低于 0 V；BIAS 靠近电轨或 AMP、HUM 开得很大时也会削顶。做滤波测试时建议总摆幅留 20% 以上余量，并留意 LCD 的 `CLIP` 标记。
- 这个输出用于替代模拟前端、给后级/整机测试提供整幅心电信号，不模拟电极上的微弱 µV–mV 电平；若确实需要 mV 级，外加衰减网络即可。

## 节律与间隔

9 种节律的 `key`（用于 `GET` / LCD 的 `RHYTHM` 行 / `SET RHYTHM` / `LIST`）与行为如下。记 `RR = 60000 / HR`（ms，标称 R-R 间期）：

| key | 名称 | 心拍序列（循环） | 间隔规则 |
|---|---|---|---|
| `normal` | 正常窦性 | `N` | 每个 R-R = `RR × (1 ± 1.5%)`（随机窦性变异） |
| `bigeminy` | PVC 二联律 | `N, V` | N→V = 有效联律间期 `CI_eff`；V→N = `2×RR − CI_eff`（代偿间歇） |
| `trigeminy` | PVC 三联律 | `N, N, V` | N→N = RR；N→V = `CI_eff`；V→N = `2×RR − CI_eff` |
| `couplet` | PVC 成对出现 | `N, N, V, V` | N→N = RR；N→V = `CI_eff`；V→V = `CI_eff`；V→N = `3×RR − 2×CI_eff` |
| `vt` | 室性心动过速 | `V` | 每个 R-R = `RR`，无抖动 |
| `afib` | 心房颤动 | `N`（形态用正常模板） | 32 个真实记录 R-R 间期循环，按均值缩放到 `RR`（记录 202 的 `(AFIB` 片段，均值 616 ms） |
| `lbbb` | 左束支阻滞 | `L` | 每个 R-R = `RR × (1 ± 1.5%)` |
| `rbbb` | 右束支阻滞 | `R` | 每个 R-R = `RR × (1 ± 1.5%)` |
| `custom` | 自定义序列 | 1–16 个任意槽位 | 每个槽位用自己存储的间隔到下一拍；无抖动；不使用 HR 和 CI |

模板字母对应的形态：`N` = 正常窦性心拍（MIT-BIH 100），`V` = 室性早搏 PVC（119），`L` = 左束支阻滞（109），`R` = 右束支阻滞（118）。

- 所有心拍模板按原始 360 Hz 时长（288 点 ≈ 0.80 s）播放，和心率无关；心率只改变相邻心拍起始的间隔。快速心律下相邻模板会重叠并相加，类似真实快速心律中 P/T 波融合的观感（限制见文末）。
- 有随机窦性变异的节律（`normal`、`bigeminy`、`trigeminy`、`couplet`、`lbbb`、`rbbb`）每个基础 `RR` 独立乘 `1 ± 1.5%` 的均匀随机数；`vt` 不加抖动；`afib` 的不规则来自真实记录序列本身，再整体缩放使均值等于 `RR`。任何基础 R-R 小于 250 ms 时按 250 ms 处理。

### 联律间期（CI）

- 只对 `bigeminy`、`trigeminy`、`couplet` 有意义：早搏（PVC）在正常心拍之后提前出现，间隔由联律间期控制；PVC 后面的长间期是代偿间歇，把提前借走的时间还回去。
- CI 设定范围 150–1500 ms，默认 400 ms；LCD 第 6 行的 `CI` 行每次 ±10 ms，或用 `SET CI <150..1500>`（越界钳位，非数字报错）。其它内置节律不使用 CI（LCD 第 6 行显示 `---`）；`custom` 也不用 CI（第 6 行显示 `SEQ EDIT >`）。
- **实际生效的联律间期** `CI_eff = min(CI 设定值, 0.8 × 60000 / HR)`，且不会低于 150 ms。也就是说心率较高时上限变紧：HR 90 bpm 时 `0.8 × 666.7 = 533.3 ms`，即使设定 `CI 600` 实际也只按约 533 ms 播放；HR 75 bpm 时上限 640 ms，默认 400 ms 原样生效。没有随机抖动叠加在联律间期上。
- 联律间期只改变模式的形状，不改变平均心率：每种模式各项间隔里的 CI 项相互抵消，一个完整模式的间隔之和始终等于 `模式心拍数 × RR`，所以平均心率仍等于 HR 设定值（例如二联律 HR 60、CI 400 ms：RR = 1000 ms，N→V 为 400 ms，V→N 为 `2 × 1000 − 400 = 1600 ms`，两拍共 2000 ms = 2 × RR，平均仍是 60 bpm）。
- LCD 的 `CI` 行和 `GET`/`SET` 回复里的 `ci=` 是**设定值**（整数 ms），不是被 80% 限制后的有效值。

### 自定义序列（custom）

- 第 9 种节律，用一串自己编排的槽位循环播放。每个槽位 = 一个心拍模板（`N` / `V` / `L` / `R`）+ **到下一拍的间隔**（毫秒）。算法上按槽位 1、2、…、最后一个、再回到槽位 1 循环。
- 槽位数 1–16；每个槽位的间隔钳位在 200–3000 ms。没有窦性变异抖动，也不受 HR、CI 影响；HR 行仍显示 HR 设定值，但 `custom` 播放不用它。自定义序列的实际平均心率看七段数码管。
- 上电/恢复默认时的默认序列：4 槽 `N 800`、`N 800`、`V 400`、`N 1250`。
- 幅度按序列中实际出现的模板范围的**并集**取 `min_q`/`max_q` 映射到 AMP 的峰峰值并以 BIAS 为中心。比如默认序列同时有 `N` 和 `V`，并集就是较宽的 PVC 模板范围；只用 `N` 时是正常模板范围；只改其中一个槽位就可能改变整个序列的缩放范围。
- 在板上按 `10` 打开编辑页即进入 `CUSTOM`（从编辑页按 `10` 返回后节律仍是 `CUSTOM`；想回正常节律在主页面把 RHYTHM 调回 `NORMAL` 即可）。
- **实时生效**：插入、删除、改模板、改间隔都直接写入引擎；下一次缓冲区填充时引擎取一份一致的快照，正在播放的序列从槽位 1 重新开始。如果这次编辑改变了模板并集范围（`mid_q`/`span_q`），已经在响的旧心拍先按原来的缩放自然放完（不到一个 0.8 s 模板的长度），期间不启动新心拍；范围没变则立即从槽位 1 重新开始。效果类似切换节律，不会有幅度台阶。
- 自定义序列也可以完全用 USB 定义和读取：`SET SEQ N,800,V,400,N,1200` 定义序列且**不切换**当前节律，`SEQ` 查询当前内容；要播放还要 `SET RHYTHM custom` 或按键盘 `10`。两种入口改的是同一个序列，LCD 编辑页、`SEQ` 和 `GET` 的 `seqlen=` 始终一致。

## 50 Hz 工频干扰

- 叠加一个 **精确 50.00 Hz** 的正弦（2 kSa/s 每周期 40 个点，Q15 查表）：与心拍无关、自由运行，模拟市电串扰。
- 幅度独立控制：`SET HUM <0..3.3>`（Vpp，默认 0），或 LCD 的 `HUM` 行每次 ±0.05 Vpp，网页对应“50 Hz 工频干扰”滑条。正弦幅度为 `HUM_Vpp / 2`，叠加在已加偏置的 ECG 上。
- 输出被暂停（RUN=0）时工频和 ECG 一起淡出到零，只剩偏置电平；重新开始输出后按当前 HUM 设定恢复。
- ECG 与工频相加后统一硬限幅到 DAC 的 0–3.3 V；两者都开大或偏置偏离中点时都会削顶，做滤波测试时建议留 20% 以上余量。
- 典型测试：默认偏置 1.65 V 下设 ECG 1.0 Vpp + 工频 0.5 Vpp（如 `SET AMP 1.00`、`SET HUM 0.50`），ECG 摆幅 1.15–2.15 V、工频 ±0.25 V，合成约 0.9–2.4 V 不触轨，观察后级 50 Hz 陷波器对波形的改善；LCD 波形区可以直接看到细密的 50 Hz 纹波叠加在心电上（见上面的 `main_custom_clip.png`，HUM 0.50 Vpp 且 AMP 3.00 Vpp 时已超出电轨，所以出现 `CLIP`）。

## 串口协议

USB CDC 是备用控制入口。ASCII 行协议：命令以 `\r\n` 结尾（固件把 `\r` 或 `\n` 都当作行结束；空行忽略），命令名、设置名、节律 key、`SET SEQ` 的模板字母、`ON`/`OFF` 均不区分大小写；每行最多 191 个字符，超长行回 `ERR line too long` 并整行丢弃（状态不变）。CDC 波特率参数被忽略（USB 全速固定速率）；用串口助手时选 115200 8N1 即可。回复以 `\r\n` 结尾，以 `OK` 或 `ERR` 开头。回复优先于遥测发送。

### 命令表

| 命令 | 说明 |
|---|---|
| `PING` | 连通性测试，回复 `OK PONG` |
| `INFO` | 固件/数据源/节律列表（回复见下） |
| `GET` | 查询当前状态，回复一条状态行 |
| `LIST` | 可用节律 key 列表（回复见下） |
| `HELP` | 命令帮助（回复见下；不列出 `KEY`/`UI` 测试钩子） |
| `SEQ` | 查询自定义序列，回复 `OK seq=<T>,<ms>[,<T>,<ms>...]` |
| `SET AMP <0.1..3.3>` | ECG 幅度，单位 Vpp（峰峰值），越界钳位到 0.1–3.3，回复状态行 |
| `SET BIAS <0..3.3>` | 直流偏置，单位 V，是峰峰值中心；越界钳位到 0–3.3，回复状态行 |
| `SET HUM <0..3.3>` | 叠加的 50 Hz 工频干扰幅度，单位 Vpp，0 = 关闭；越界钳位，回复状态行 |
| `SET HR <30..200>` | 心率 bpm，越界钳位到 30–200，回复状态行 |
| `SET CI <150..1500>` | PVC 联律间期设定值，单位 ms；按浮点解析并钳位到 150–1500（实际生效值另受 80% RR 限制，见「节律与间隔」），回复状态行 |
| `SET RHYTHM <key>` | 设置节律：`normal`、`bigeminy`、`trigeminy`、`couplet`、`vt`、`afib`、`lbbb`、`rbbb`、`custom`；回复状态行，未知 key 回 `ERR unknown rhythm` |
| `SET SEQ <T>,<ms>[,<T>,<ms>...]` | 定义自定义序列但**不切换**节律，回复 `OK seq=...`（见下） |
| `SET RUN <0\|1>` | 输出开/关；`0`（或 `OFF`）让 ECG 与工频淡出到 BIAS 电平，`1`（或 `ON`）恢复；回复状态行 |
| `SET STREAM <0\|1>` | 波形遥测开/关（`0`/`1`/`ON`/`OFF`）；回复状态行，不影响 LCD 波形 |

数值设置（AMP / BIAS / HUM / HR / CI）：数值按浮点数解析，非数字、NaN/Inf 回 `ERR bad number` 且状态不变；合法数字越界时钳位到上表范围而不是报错。`SET RUN` / `SET STREAM` 只接受 `0`、`1`、`ON`、`OFF`（不区分大小写），否则回 `ERR expected 0/1`。`SET` 缺参数回 `ERR usage: SET <key> <value>`；未知设置名回 `ERR unknown setting`；未知命令回 `ERR unknown command`。

### GET 风格的状态行

`GET` 以及所有 `SET AMP/BIAS/HUM/HR/CI/RHYTHM/RUN/STREAM` 成功后的回复都是同一格式：

```
OK run=<0|1> amp=<x.xx> hum=<x.xx> hr=<x.x> rhythm=<key> stream=<0|1> amp_unit=Vpp bias=<x.xx> ci=<integer ms> seqlen=<n>
```

默认参数下的实际回复：

```
OK run=1 amp=3.00 hum=0.00 hr=75.0 rhythm=normal stream=1 amp_unit=Vpp bias=1.65 ci=400 seqlen=4
```

- `amp`、`hum`、`bias` 两位小数；`hr` 一位小数；`ci` 是联律间期的**设定值**四舍五入成整数 ms；`seqlen` 是自定义序列当前的槽位数（1–16）。
- 例如 `SET AMP 1.5` 回 `OK run=1 amp=1.50 hum=0.00 hr=75.0 rhythm=normal stream=1 amp_unit=Vpp bias=1.65 ci=400 seqlen=4`；`SET BIAS 2.5` 后对应字段为 `bias=2.50`；`SET CI 600` 后为 `ci=600`（哪怕有效联律间期因 80% 限制更短）；`SET RHYTHM bigeminy` 后为 `rhythm=bigeminy`。

### LIST / INFO / HELP 的完整回复

```
LIST
OK normal,bigeminy,trigeminy,couplet,vt,afib,lbbb,rbbb,custom

INFO
OK ECG-Gen 1.1 data=MIT-BIH fs=2000 telemetry=400 amp_unit=Vpp hum=50Hz rhythms=normal,bigeminy,trigeminy,couplet,vt,afib,lbbb,rbbb,custom proto=2

HELP
OK commands: PING INFO GET LIST HELP SEQ | SET AMP <0.1..3.3 Vpp> | SET BIAS <0..3.3 V> | SET HUM <0..3.3 Vpp> | SET HR <bpm> | SET CI <150..1500 ms> | SET RHYTHM <key> | SET SEQ <T>,<ms>[,...] | SET RUN <0|1> | SET STREAM <0|1>
```

### 自定义序列：SEQ 与 SET SEQ

- `SEQ` 查询当前序列，回复 `OK seq=<T>,<ms>[,<T>,<ms>...]`，模板字母为大写规范形式，间隔是实际存储的整数毫秒。默认回复：

  ```
  OK seq=N,800,N,800,V,400,N,1250
  ```

- `SET SEQ <T>,<ms>[,<T>,<ms>...]` 定义序列并把它设为当前长度，**不切换节律**（当前节律是 `normal` 时要再发 `SET RHYTHM custom` 或按键盘 `10` 才会播放）。
  - 模板 `T` 是单个字母 `N`、`V`、`L`、`R` 之一（不区分大小写）；`ms` 是纯无符号十进制整数（不带正负号、小数或科学计数法），超出 200–3000 会钳位到边界；1–16 对 `<T>,<ms>`，用逗号分隔，不能有多余字符或尾逗号。
  - 例：`SET SEQ N,800,V,400,N,1200` → `OK seq=N,800,V,400,N,1200`；`SET SEQ n,150,v,5000,L,0500,r,999` → `OK seq=N,200,V,3000,L,500,R,999`（小写转规范大写，150→200，5000→3000，前导零按整数解析）。
  - 整串先校验再一次性写入：格式不对（空参数、缺字段、非法字母、非数字、超过 16 对、尾逗号等）一律回 `ERR bad sequence`，引擎里的旧序列和长度保持不变。
  - 回复里的 `seq=` 就是写入后的规范内容。之后 `GET` 的 `seqlen=` 会反映新的槽位数。

### 测试钩子：KEY 与 UI

这两个命令是给自动化测试用的，不在 `HELP` 里列出（`HELP` 保持旧版字节兼容），但在真实固件上可用。它们操作的是同一套板载 UI 状态和引擎，所以可以用 USB 代替手按键盘做回归。

- `KEY <1..16>`：向板载 UI 的事件队列注入一次对键盘键 `n` 的完整轻点（按下 + 松开），和 CH455 硬件键盘路径进入的是同一个队列。回复 `OK key=<n>`，例如 `KEY 2` → `OK key=2`。参数必须是 1–16 的纯十进制数字，缺失、0、17、负数、带小数/空格/正号等都是 `ERR bad key`，UI 状态不变。注入的按键不会连发，也不会触发 `16` 的长按复位（长按需要硬件持续的按住/松开事件），更不能替代对真实键盘扫描的检查；它会真实改变引擎设置，例如 `KEY 5` 翻转输出、`KEY 10` 打开编辑页并把节律切到 `custom`。
- `UI`：查询板载 UI 当前状态，回复：

  ```
  OK ui page=<main|seq> sel=<0..5> run=<0|1> clip=<0|1> slot=<0..15> field=<tpl|ms> seqlen=<n>
  ```

  默认状态例如 `OK ui page=main sel=0 run=1 clip=0 slot=0 field=tpl seqlen=4`。字段含义：`page` 主页面 `main` 或序列编辑页 `seq`；`sel` 主页面选中的参数行（0 RHYTHM、1 HR、2 AMP、3 BIAS、4 HUM、5 第六行）；`run` 当前输出开关（`EcgEngine_IsRunning`）；`clip` 与 LCD 的 `CLIP` 同一判定，1 表示 `|bias−1.65| + amp/2 + hum/2 > 1.65`；`slot` 编辑页光标（0 起，对应 1–16 号槽位）；`field` 编辑页高亮的字段（模板 `tpl` 或间隔 `ms`）；`seqlen` 自定义序列当前槽位数。

### 遥测帧

`STREAM` 打开（默认开）且 USB 已枚举时，固件持续发送：

```
W,2048,2051,2067,...,2310\r\n
```

- 每个值是 0–4095 的 12 位 DAC 码（就是同一时刻送到 PA4 的码），网页按 `电压 = 值 / 4095 × 3.3 V` 换算成 PA4 输出。输出的 0–3.3 V 范围直接对应 0–4095。
- 2 kSa/s 输出每 5 个样本取 1 个，默认约 400 个值/秒；每帧以 `W` 开头，最多 24 个逗号分隔的十进制值，以 `\r\n` 结尾。遥测队列有空间就发，没有样本时不发空帧；回复队列优先于遥测，所以发命令时 `W,...` 会稍后继续。
- `SET STREAM 0` 停止 USB 遥测（LCD 的波形和引擎输出不受影响）；`SET STREAM 1` 恢复。`RUN 0` 时仍可能有遥测帧，内容为偏置电平的码值。
- 初始帧的数值取决于当时输出（例如默认正常心电下会在基线到 R 峰之间变化），上面只是格式示例。

## WebUI 备用入口

没有键盘或想用电脑看波形时可以用浏览器页面 `web/index.html`（单文件、无外部依赖，不需要 Python）。

- 直接双击 **`web/index.html`**，或双击 **`web/open-webui.cmd`**（自动优先用 Chrome/Edge 打开）。浏览器需要支持 Web Serial 的桌面版 **Chrome / Edge**；Web Serial 在 `file://` 下可用。若某个浏览器策略限制了 `file://`（少见），运行 `python tools/serve_webui.py` 改用本机 `http://127.0.0.1:8000` 静态托管，这只是可选托管，不是控制链路的一部分。
- 点右上角「连接设备」，在弹窗里选择 STM32 的 CDC 端口（`USB 串行设备` / STM32 Virtual COM Port，USB 0x0483:0x5740）。
- **连接只读，不会覆盖板上设置**：连接后页面只发送 `INFO`、`GET`、`SEQ` 读取固件信息和当前状态，**不发送任何 `SET`**。所以先在板上调好参数再连电脑，参数不会被滑条默认值冲掉。页面用 `GET` 的返回值更新下拉框、滑条和统计卡片；如果设备正在回传（`STREAM=1`），同时开始显示波形。
- **只有操作控件才会下发 `SET`**：在下拉框或滑条上做修改才发送对应的 `SET RHYTHM` / `SET HR` / `SET AMP` / `SET HUM`，点「输出」「回传」按钮才发送 `SET RUN` / `SET STREAM`（滑条有 90 ms 合并）。要把页面当前显示的 AMP、HUM、HR、RHYTHM、RUN、STREAM 一次性写给设备，点「同步参数」（它显式发送这 6 条 `SET` 再发 `GET`）。这是显式把整组页面值推给设备的入口，会覆盖设备上不同的值，请确认页面显示的是你想要的。
- 页面功能范围：9 种节律下拉（含「自定义序列（CUSTOM）」）、心率 30–200（步进 1）、幅度 0.1–3.3 Vpp（步进 0.05）、50 Hz 工频 0–3.3 Vpp（步进 0.05）、输出开/关、回传开/关、清空波形、同步参数、设备信息与命令日志；右侧 6 s 纸网格波形（400 Sa/s，纵轴 PA4 实际电压 0–3.3 V）。页面没有 BIAS、CI 和自定义序列编辑控件，这些请在板上或用串口命令设置。
- 若连接后发现没有波形，看页面的「回传」按钮：设备 `STREAM=0` 时页面显示「回传：关」，点一下打开（发送 `SET STREAM 1`）即可；连接本身不再自动打开回传。

没有 Web Serial 或想直接发命令时，用任意串口助手（115200 8N1，行尾 `\r\n`），例如：

```
PING
GET
SET HR 120
SET BIAS 1.20
SET AMP 1.50
SET CI 350
SET RHYTHM bigeminy
SET SEQ N,800,V,400,N,1200
SET RHYTHM custom
SET HUM 0.50
SET STREAM 0
```

## 工作原理

```
MIT-BIH ──► 单心拍模板 (360 Hz, 288 点 ≈ 0.80 s, Q0.001, 正常 R=1000)
                 │
                 ▼
        ┌────────────────────────────┐
        │ 节律引擎 (2000 Hz)         │  每个间隔调度一个心拍 voice
        │  N / V / L / R 模板        │  bigeminy/trigeminy/couplet：CI + 代偿间歇
        │  AFib 真实 RR 序列         │  custom：1..16 槽位，模板 + 到下一拍间隔
        │  + BIAS + 50 Hz 工频       │  voice 各自捕获模板 mid/span；幅度/偏置平滑
        └─────────────┬──────────────┘
                      ▼  求和、硬限幅 0–3.3 V → 12-bit 码
        TIM6 2 kHz ──► DAC1_OUT1 (PA4)，DMA 循环双缓冲 2×128
                      │
                      ├──► 每 5 个样本取 1 个（400 Sa/s）
                      │      ├──► USB CDC "W,..." 帧（STREAM=1 时）
                      │      └──► LCD 显示抽头（始终，128 样本环形缓冲）
                      │
        键盘/KEY1 ──► EcgUi_Task ──► 引擎 setter/getter ◄── EcgProto_Task ◄── USB CDC 命令
```

- **合成**：每个 voice 对应一个心拍模板，以原始 360 Hz 的时长播放，与心率无关；心率只决定相邻模板起始的间隔。引擎有 8 个 voice 槽（HR 200 时最多 4 拍同时叠加，其余留给切换时的尾音）。所有合成都在 DMA 半传输/传输完成中断里做，无动态分配、无三角函数库调用、循环有界。
- **逐 voice 缩放**：每个 voice 在启动时捕获它所属节律的模板范围（`mid_q`/`span_q`），已发声的心拍永远不会被重新缩放。切换节律时，新节律的模板范围与当前不同就让旧 voice 自然放完（不到一个 0.8 s 模板），期间不启动新节拍，放完再从第一拍开始新节律；范围相同的节律可以立即交叠切换（例如 `normal` 与 `afib` 都是正常模板范围；`vt` 和 `bigeminy`/`trigeminy`/`couplet` 的并集都是 PVC 模板范围）。多个 voice 的基线偏移按权重混合并一阶平滑，所以切换处不会出现直流台阶或幅度跳变。
- **平滑**：幅度、偏置、工频三个平滑器的目标值每样本用一阶低通逼近设定值（系数 0.002，2 kSa/s 下时间常数约 0.25 s）。RUN 0 把 ECG 幅度和工频目标都设为 0，于是停在 BIAS；RUN 1 时丢弃暂停前的 voice，等待 50 ms 后从干净心拍开始并淡入。
- **自定义序列快照**：配置侧的槽位由主循环/中断上下文写入；引擎在每次填充缓冲区时检查序列代数（generation），有变化就复制一份私有快照给 ISR 使用，避免读到写了一半的槽位。范围改变时等旧 voice 放完再启用新范围并从槽位 0 开始。
- **显示与遥测**：输出每 5 个样本（400 Sa/s）分出一路抽头。USB 遥测环只在 `STREAM=1` 时入队；显示抽头无条件入队，128 项环形缓冲（最多实际缓存 127 个样本，约 320 ms），满了丢最新样本。LCD 每 4 个显示样本合成一列（10 ms 的最小/最大包络）画到扫描线上。
- **UI 协作式绘制**：`EcgUi_Task()` 严格非阻塞。文字屏幕按 30×15 字符网格比较“想要”和“已显示”的单元，只重画变化的字符；波形区是扫描式局部更新，不做整屏重绘。每次 `EcgUi_Task()` 的绘制预算为 7200 字节（约 3 ms SPI @ 21 Mbit/s，含每次传输开销），单次板级绘制调用不超过 2400 字节（约 1 ms），预算用完就返回、下次继续，因此 USB 回复和遥测在重画时也能持续流动。`ui.c` 不包含任何 HAL 调用，只通过 `board.h` 访问硬件，所以同一份界面逻辑可以在 PC 上跑原生测试。
- **键盘**：CH455 在按键按下时通过 INT#（PC13，下降沿 EXTI）通知，主循环在 I2C 上下文读键码；松开不产生中断，由主循环每 5 ms 重读键码检测。KEY1 每次主循环轮询，20 ms 消抖后取按下沿。I2C 通信只在主循环（`Board_Key_Get` / `Board_Seg_Show`）里进行，不在 EXTI 中断里碰总线。

## 代码结构

```
ECG-Gen/
├─ Core/                    CubeMX 生成（时钟、DAC、DMA、TIM6、SPI5、GPIO、中断；main.c 的 USER CODE 钩子接引擎/协议/板载 UI）
├─ USB_DEVICE/              CubeMX 生成 + USER CODE 钩子（CDC 收发回调转给 ecg_proto）
├─ Middlewares/ST/STM32_USB_Device_Library/
├─ App/
│  ├─ Inc/ecg_engine.h      合成引擎接口、参数范围与默认值
│  ├─ Inc/ecg_proto.h       串口协议接口与命令说明
│  ├─ Inc/ecg_templates.h   模板声明（由 tools/build_templates.py 生成）
│  ├─ Inc/ui.h              板载 UI 接口、键位与页面说明
│  ├─ Inc/board.h           UI 与硬件之间的抽象层（按键、数码管、绘制 API）
│  ├─ Src/ecg_engine.c      TIM6/DAC/DMA 合成、节律调度、自定义序列、工频、遥测与显示抽头
│  ├─ Src/ecg_proto.c       命令解析、回复队列、KEY/UI 测试钩子、遥测发送
│  ├─ Src/ecg_templates.c   MIT-BIH 模板数据（生成）
│  ├─ Src/ui.c              板载界面逻辑（硬件无关：主页面、扫描波形、编辑页、连发/长按、数码管）
│  ├─ Src/board.c           目标板粘合：CH455 键盘/数码管、ST7789 LCD、KEY1 消抖
│  └─ Drv/                  移植的驱动：LCD（ST7789/SPI5 字库与初始化）、CH455、软件 I2C
├─ web/index.html           WebUI（Web Serial + Canvas，单文件无依赖）
├─ web/open-webui.cmd       用 Chrome/Edge 直接打开 index.html 的小脚本
├─ firmware/                重构前 MVP 的恢复用 hex（见 firmware/README.md）
├─ docs/
│  ├─ cubemx-setup.md       CubeMX 配置基线、GUI 参考步骤与命令行流程
│  ├─ templates.png         MIT-BIH 模板预览（tools/build_templates.py --plot 生成）
│  ├─ ui/                   LCD 页面渲染（tests/ui/snapshots 的副本）
├─ tools/
│  ├─ fetch_mitdb.py        从 PhysioNet 下载 MIT-BIH 到 data/mitdb
│  ├─ build_templates.py    提取模板并生成 C 数组，--plot 更新 docs/templates.png
│  ├─ serve_webui.py        可选的本地 HTTP 静态托管（正常直接开 index.html）
│  ├─ check_cubemx.py       只读一致性检查（.ioc / 生成代码 / Keil 工程）
│  ├─ cubemx/apply.ps1      无界面调用 CubeMX 应用板载 UI 外设基线并重新生成
│  ├─ cubemx/add-ui-peripherals.txt  CubeMX 脚本模板（@PROJECT_DIR@ 占位）
│  └─ board/flash_reset.py  Keil 下载 + CMSIS-DAP 复位 + 等待 CDC 口回答 PING
├─ tests/
│  ├─ engine/               原生引擎/协议测试（13 项检查）
│  ├─ ui/                   原生 UI 测试（11 项检查）与 snapshots/
│  ├─ shim.c, stubs/        宿主测试用桩
└─ MDK-ARM/                 Keil 工程（ARMCC 5.06，含自建 App/Board 分组）
```

## 构建与烧录

### 编译（Keil MDK）

用 Keil 打开 `MDK-ARM/ECG-Gen.uvprojx` 按 F7，或在仓库根目录用 PowerShell（`& UV4.exe ...` 不会等待结束，要用 `Start-Process -Wait`）：

```powershell
$p = Start-Process -FilePath 'C:\Keil_v5\UV4\UV4.exe' `
  -ArgumentList '-b','MDK-ARM\ECG-Gen.uvprojx','-j0' -Wait -PassThru
$p.ExitCode    # 0 = 无错误无警告，1 = 有警告，2 = 有错误
```

工具链是 ARMCC 5.06（Keil MDK，V5.06 update 7 build 960）。结果看 `MDK-ARM\ECG-Gen\ECG-Gen.build_log.htm`（`-o` 指定的日志文件在本机不一定可靠写出）。当前 `main`（`74917db`）上是 **0 Error(s), 0 Warning(s)**；具体 Code/RO/RW/ZI 大小以该日志为准。

### 烧录、复位与 USB 重新枚举

推荐在仓库根目录运行：

```sh
python tools/board/flash_reset.py
```

它依次做三件事（需要 Python 包 `pyserial` 与 `hidapi`，后者即 python-hid）：

1. 用 Keil 下载：`UV4.exe -f MDK-ARM\ECG-Gen.uvprojx -j0`。
2. 通过板上的 **CMSIS-DAP** 适配器（SWD，USB HID VID 0xC251 / PID 0xF001）复位目标：建立 SWD 连接、走线复位、上电调试/系统域，然后向 `SCB->AIRCR` 写 `SYSRESETREQ` 让 MCU 从 `main()` 重新运行。本机这个环境里 `UV4 -f` 虽然报 `Programming Done. Verify OK.`，但会把 STM32 留在 Flash 算法里、外设没有初始化，所以必须复位这一步。
3. 最多 `--timeout` 秒（默认 15 s）等待固件 USB CDC 端口（VID 0x0483 / PID 0x5740，Windows 显示为“USB 串行设备”）重新出现，以 115200 8N1 打开并发送 `PING`，收到 `OK PONG` 才以退出码 0 结束（会跳过已在回传的 `W,...` 行）。

可选参数：`--reset-only` 跳过 Keil 下载，只做 CMSIS-DAP 复位并等待 `PING`；`--timeout N` 改等待时间；`-v` 打印细节。

板子的 USB D+ 上拉电阻是外部固定的。之前如果只复位 MCU，Windows 会保留旧的会话、COM 口一直不应答，必须拔插 USB 线；现在固件在每次启动的 `USER CODE SysInit` 里把 PA12（D+）当普通推挽输出拉低 300 ms，强制制造一次断开，然后 `MX_USB_DEVICE_Init()` 再把 PA12 交回 OTG_FS，主机就会看到一次全新的接入并重新枚举出 COM 口。

Windows 端提示：

- PC 需要安装 ST 官方的 **STM32 Virtual COM Port 驱动**。装好后设备管理器“端口 (COM 和 LPT)”里出现 **“USB 串行设备”**，硬件 ID 为 `USB\VID_0483&PID_5740`。
- 没装驱动时设备可能落在“其他设备”或带感叹号，串口助手和网页都找不到端口；装驱动后重新插拔一次即可。
- 在 Keil 图形界面里直接 Download（F8）也可以烧录，但同样要在下载后按复位键或重新上电；USB 口会自动重新枚举。

`firmware/baseline-mvp-2026-12-06/ECG-Gen.hex` 是重构前 MVP 的恢复用镜像，不是当前工程的编译产物；说明见 [`firmware/README.md`](firmware/README.md)。

## 测试

两套原生测试都在 PC 上把固件的 C 源码编译成宿主 DLL 运行（需要 MSVC 与 numpy；第一次运行会自动用 MSVC 构建 `tests/**/build/`，不需要硬件、不打开串口、不启动 Keil）：

```sh
python tests/engine/run_tests.py    # 引擎 + 协议：13 项检查
python tests/ui/run_tests.py        # 板载 UI 逻辑：11 项检查
```

本次文档整理时（2026-12-18）在 `main` 的代码上重跑的结果：`tests/engine/run_tests.py` **13 passed, 0 failed**；`tests/ui/run_tests.py` **11 passed, 0 failed**。

- `tests/engine`（13 项）：心率精度（8 种内置节律 × 9 档心率共 72 组，AFib 容差 ±5%、其它 ±3%）；PVC 联律间期与平均心率（60 组、2095 个 PVC 间期，最坏 CI 误差 0.50 ms）；削顶统计（30–100 bpm 共 568 组 0 削顶；100 bpm 以上 800 组中 89 组有削顶样本）；48,600 次随机时刻节律切换的连续性；自定义序列（默认值、钳位、1–16 槽、实时编辑）；参数斜坡与 RUN 暂停/恢复；50 Hz 频率与幅度；协议解析 244 条断言；暂停电平随 BIAS；摆幅中心随 BIAS；偏置平滑斜坡；改范围的序列编辑等旧心拍放完；显示抽头（与遥测同源，STREAM 关闭仍工作）。
- `tests/ui`（11 项）：主页面选行与 9 种节律双向循环；各行步进与上下限钳位；输出开关（键 5 与 KEY1）；七段数码管（HR、自定义平均心率、输出关熄灭）；序列编辑页（打开、字段切换、改模板/间隔、光标、插入副本、删除、最小 1/最大 16、往返）；长按 16 恢复默认；连发时序（400 ms 首重复、之后 100 ms，两页均测）；重绘纪律与绘制预算；`KEY`/`UI` 协议钩子；USB 改动同步到 LCD/数码管；PNG 快照。测试用 `tests/ui/pcboard.c` 作为 PC 端板级后端（240×240 RGB565 画布 + 模拟时钟），验证的是界面逻辑和绘制输出，不等于实物屏幕/键盘/数码管本身。`tests/ui/snapshots/*.png` 每次运行会重写，`docs/ui/` 是它们的副本。

CubeMX 一致性检查（只读，不启动 CubeMX）：

```sh
python tools/check_cubemx.py
```

它会逐项核对 `.ioc`、生成的 `Core/` 文件和 Keil 工程（时钟、DAC/DMA/TIM6、USB CDC、SPI5/GPIO/EXTI 板载 UI 基线、MDK 引用），并核对全部自建的 Keil 分组与包含路径：`Application/User/App` 的四个源文件（`ecg_engine.c`、`ecg_proto.c`、`ecg_templates.c`、`ui.c`）、`Application/User/Board` 的完整源文件集合（`board.c` 与 `App/Drv/` 下的移植驱动，缺一个或多一个都报 ERROR），以及 `../App/Inc`、`../App/Drv/LCD`、`../App/Drv/CH455`、`../App/Drv/IIC`；通过时输出 `All checks passed.`。

### 真机验证状态（2026-12-18）

已确认（当天在真实板卡上的自动化测试，经 USB CDC）**仅限以下各项**：

- 烧录后能正常启动（boot），并且 **USB 在烧录后能重新枚举**出来；
- `PING`、`GET`、`SEQ`、`UI`、`KEY` 命令行为符合预期；
- 波形遥测为 400 样本/秒；
- 暂停（RUN 0）后输出衰减到偏置（bias）电平；
- 自定义序列的编辑往返（经 `KEY`/`SET SEQ` 改序列后再读回一致）；
- 连续运行 2 分钟稳定。

**当时还没有经过人工确认**的项目：

- LCD 上实际显示的画面（`docs/ui/` 的截图是 PC 端渲染的界面逻辑输出，不是实物屏摄）；
- 物理按键（CH455 矩阵键盘的实际按压、连发、长按）；
- 七段数码管实际亮起的数字；
- 用示波器实测本固件在 PA4 上的波形。

下面这份清单留给板子的负责人逐项手动核对：

- [ ] 上电后 LCD 出现主页面：顶栏左侧 `ECG-Gen 1.1`、右侧绿色 `OUT ON`；中间是绿色心电扫描线；下面六行是 `RHYTHM NORMAL`、`HR 75 bpm`、`AMP 3.00 Vpp`、`BIAS 1.65 V`、`HUM 0.00 Vpp`、`---`，第一行反白。
- [ ] 七段数码管显示 `75`（最左一位不亮）。
- [ ] 示波器 CH1 接 PA4、地接 GND：默认参数下应看到约 75 bpm 的正常心电，波峰约 3.15 V、波谷约 0.15 V、基线约 0.59 V。
- [ ] 按一下 `KEY1`：LCD 顶栏变成 `OUT OFF`、数码管熄灭、示波器上 PA4 停在约 1.65 V 直流；再按一下恢复。
- [ ] 按矩阵键 `2` 或 `8`，反白的选中行应上/下移动；选中 `AMP` 行按 `6`，数值每次 +0.05 Vpp；按住 `6` 不放，约 0.4 s 后应开始连续递增（每 0.1 s 一步）。
- [ ] 选中 `RHYTHM` 行用 `4`/`6` 切到 `BIGEMINY`，第 6 行应出现 `CI 400 ms`；按 `10` 进入 `CUSTOM SEQUENCE  n/16` 编辑页，按 `5` 看模板字母与毫秒字段是否轮流高亮，按 `3` 插入、`9` 删除、`10` 返回；再切回 `NORMAL`。
- [ ] 在主页面按住键 `16` 约 2 秒：所有值恢复默认（`NORMAL`、`75 bpm`、`3.00 Vpp`、`1.65 V`、`0.00 Vpp`，数码管回到 `75`）。短按 `16` 不应有任何变化。
- [ ] 把 `BIAS` 调到 `1.20 V`（或串口发 `SET BIAS 1.20`）：示波器上整个波形（含基线、波峰）应整体下移约 0.45 V（中心 1.65 → 1.20 V，波峰约 2.70 V；波谷理想值 −0.30 V 会被 0 V 削平，这是预期，LCD 也会亮 `CLIP`）；核对完恢复默认。

## CubeMX 配置流程

`ECG-Gen.ioc` 和 `Core/` 里由 CubeMX 生成的部分（时钟、DAC/DMA/TIM6、USB CDC、SPI5、GPIO、EXTI15_10、NVIC）都以 CubeMX 6.18.1 实际生成的输出为准。**不要手改 `.ioc` 或生成代码**，所有 CubeMX 改动只通过它的命令行脚本模式（`-q`，无界面）完成：

```powershell
pwsh -NoProfile -File tools\cubemx\apply.ps1     # 应用板载 UI 外设基线并 project generate（约 25–30 秒）
python tools\check_cubemx.py                    # 只读一致性检查，应为 All checks passed.
# 然后按上文「编译（Keil MDK）」构建，应为 0 Error(s), 0 Warning(s)
```

- `tools/cubemx/apply.ps1` 把路径无关的脚本模板 `tools/cubemx/add-ui-peripherals.txt` 里的 `@PROJECT_DIR@` 替换成工程绝对路径，写到 `%TEMP%\ecg-gen-cubemx\`（不进仓库），用 CubeMX 自带的 JRE 以 `-q <脚本>` 运行并等待结束。脚本是固定的赋值命令 + `project generate`，重复运行幂等。CubeMX 的 `-q` 即使某条命令被拒绝退出码也是 0，所以 runner 逐条统计 `OK`/`KO`、检查是否走到 `Bye bye`，任何 `KO`、`stderr` 非空、退出码非 0 都会报错并以非 0 退出。`-ProjectDir <目录>` 可指向演练副本，`-CubeMxHome <目录>` 可换 CubeMX 安装路径。
- 重新生成会保留 Keil 里自建的分组和包含路径（`Application/User/App`、`Application/User/Board` 以及 `../App/Inc`、`../App/Drv/LCD`、`../App/Drv/CH455`、`../App/Drv/IIC`）。CubeMX 重写 `MDK-ARM/ECG-Gen.uvprojx` 是正常行为，不要手改回旧格式；`tools/check_cubemx.py` 会核对全部自建项并报 ERROR：`Application/User/App` 的四个源文件（`ecg_engine.c`、`ecg_proto.c`、`ecg_templates.c`、`ui.c`）、`Application/User/Board` 的完整源文件集合（`board.c` 与 `App/Drv/` 下的移植驱动，缺少或多余都报错），以及 `../App/Inc`、`../App/Drv/LCD`、`../App/Drv/CH455`、`../App/Drv/IIC` 包含路径。
- 当前基线要点：HSE 25 MHz → PLLM 25 / PLLN 336 / PLLP 2 / **PLLQ 7** → SYSCLK 168 MHz、USB 48 MHz；AHB /1、APB1 /4（42 MHz，TIM6 时钟 84 MHz）、APB2 /2（84 MHz）；DAC1 OUT1 = PA4，Trigger = TIM6 TRGO，Output Buffer 开；DMA1 Stream5 / Channel 7，**Circular**，Half Word；TIM6 PSC 41、ARR 999 → 84 MHz / 42 / 1000 = **2 kHz**；USB OTG FS Device Only（PA11/PA12，VBUS sensing 关）+ USB_DEVICE = CDC；SPI5 只发主机（PF9 MOSI、PH6 SCK、分频 4 = 21.0 Mbit/s、无 DMA）+ PH7 LCD_DC / PH13 LCD_RST / PC13 CH455_INT（EXTI13 下降沿）/ PC14 CH455_SCL / PC15 CH455_SDA / PG6 KEY1 / PG7 KEY2 + 使能 EXTI15_10（抢占优先级 1、子优先级 0）；NVIC 打开 DMA1_Stream5、OTG_FS、EXTI15_10。
- GUI 逐步配置（每个下拉框的精确值、外设参数表、Keil 兜底步骤）见 [`docs/cubemx-setup.md`](docs/cubemx-setup.md)：其中的界面步骤只作为人工复现或按手册重建时的参考，日常流程是上面的命令行三步。

## 数据来源与许可

心拍模板来源：

- **MIT-BIH Arrhythmia Database v1.0.0**，PhysioNet：<https://physionet.org/content/mitdb/1.0.0/>
- Moody GB, Mark RG. *The impact of the MIT-BIH Arrhythmia Database.* IEEE Engineering in Medicine and Biology Magazine 20(3):45–50, May–June 2001. DOI: 10.1109/51.932724
- 许可：**ODC Attribution License v1.0 (ODC-BY 1.0)**

使用的记录：

| 模板 | 记录 | 标注 | 提取方式 |
|---|---|---|---|
| normal 正常心拍 | 100 | `N` | 58 个心拍中位数 |
| pvc 室性早搏 | 119 | `V` | 60 个心拍中位数 |
| lbbb 左束支阻滞 | 109 | `L` | 58 个心拍中位数 |
| rbbb 右束支阻滞 | 118 | `R` | 59 个心拍中位数 |
| AFib R-R 序列 | 202 | `(AFIB` 片段 | 32 个真实 N-N 间期，均值 616 ms |

提取流程见 `tools/fetch_mitdb.py` 和 `tools/build_templates.py`，生成结果在 `App/Src/ecg_templates.c`、`App/Inc/ecg_templates.h`。模板预览见 [`docs/templates.png`](docs/templates.png)（四个心拍模板各自的原始形态与相对幅度：PVC、LBBB、RBBB 的幅度相对正常心拍保持真实比例，映射到输出时再按各自模板范围缩放到 AMP）。

```sh
pip install wfdb scipy numpy matplotlib
python tools/fetch_mitdb.py            # 下载记录 100/109/118/119/202 到 data/mitdb（需联网）
python tools/build_templates.py --plot # 重新生成 C 模板 + docs/templates.png
```

`data/mitdb/` 只是本地缓存（已加入 `.gitignore`）；固件构建不依赖联网，`ecg_templates.c` 已生成好并提交。

许可说明：固件与网页代码为本项目实现，板载驱动（`App/Drv/`）移植自 ECG-IoT 工程的 CH455/LCD/I2C 驱动（头文件注明来源）。心拍模板数据来自 MIT-BIH Arrhythmia Database，按 **ODC-BY 1.0** 使用，再分发时需保留上述出处与引用。MIT-BIH 原始数据本身不包含在本仓库中（`data/` 缓存需脚本下载）。

## 已知限制与常见问题

### 限制

- **高心率模板重叠与削顶**：模板固定 0.8 s，心率超过 100 bpm 后相邻心拍重叠相加，在最大幅度（3.0 Vpp、偏置 1.65 V）下叠加峰值可能超出 0–3.3 V 而削顶。原生引擎测试（8 种内置节律、HR 30–200 每档 60 s，AMP 3.0 Vpp、BIAS 1.65 V、HUM 0、CI 400 ms）里 30–100 bpm 的 568 组全部 0 削顶；100 bpm 以上 800 组中有 89 组出现削顶样本（单组最坏约 2% 的样本）。这是简化模型；QRS 形态不随心率展宽或收窄。`CLIP` 标记只按 `|BIAS−1.65|+AMP/2+HUM/2` 判断，不包含这种重叠峰值，所以高心率时可能没有 `CLIP` 却仍有少量削顶；遇到时降低 AMP、降低心率或给输出留更大余量即可。
- **AFib**：使用正常心拍形态 + 记录 202 的真实不规则 R-R（32 个间期循环缩放），未模拟 f 波；因为是固定的 32 个间期按均值缩放，短窗口实测平均率会偏离设定（原生测试里 45 bpm 实测约 47.1 bpm，最坏偏差 4.68%，在 ±5% 测试容差内），调速幅度大于其它节律（其它节律实测最坏约 0.1%）。
- **输出**：单端 0–3.3 V。BIAS 可在 0–3.3 V 任意设置，引擎不会为了把波形留在电轨内而限制它，只在 DAC 端硬限幅到 0–4095。ECG 与 50 Hz 干扰相加后可能超过 3.3 V 或低于 0 V，BIAS 靠近电轨或幅度/干扰过大时也会削顶，建议留 20% 余量并留意 `CLIP`。`AMP 3.30 Vpp` 仅在 `BIAS 1.65 V`、`HUM 0` 时正好占满量程。
- **DAC 输出无抗镜像滤波**：2 kSa/s 更新，输出台阶含有高频镜像；若接 ECG 前端，建议加低通（如 150 Hz）与隔直电容。它用于替代模拟前端提供整幅信号，不是 mV 级电极信号（需要 mV 级请外加衰减网络）。
- **LCD 文字仅 ASCII**：8×16 点阵只覆盖可打印 ASCII 0x20–0x7E，界面标签和提示都是英文；没有中文、自定义图形或折行排版，主页面一屏 30×15 字符，编辑页同时显示 13 个槽位。
- **CLIP 与 UI 指示**：`CLIP` 只看三个设定值（与 RUN 无关）；高心率模板重叠不在其中。自定义序列编辑没有撤销；`SET SEQ` 和板载编辑都不做持久化，复位/掉电回到默认序列和默认设置。
- **WebUI**：Web Serial 仅支持桌面版 Chrome / Edge；Firefox / Safari 不支持。页面是备用入口，只有节律（含 custom）、HR、AMP、HUM、RUN、STREAM 控件，没有 BIAS、CI 和序列编辑。连接只读不覆盖设备参数；要显式推送页面当前值用「同步参数」。
- **Windows VCP 驱动**：PC 需要安装 ST 的 STM32 Virtual COM Port 驱动，设备才显示为“USB 串行设备”并出现 COM 号（VID 0483 / PID 5740）。没装驱动时网页和串口助手看不到端口；这不是固件问题。若烧录/复位后 COM 口没出现，等 1–2 s 让固件完成 USB 重新枚举和 LCD 初始化，仍不行再检查驱动或换数据线。
- **参数保存**：所有设置只在 RAM，掉电/复位丢失；只有 `firmware/baseline-mvp-2026-12-06/ECG-Gen.hex` 作为旧版本恢复镜像被保存（见 `firmware/README.md`），它不是当前版本。

### 常见问题

**CubeMX 报 “the DAC1 DMA request was not loaded”**  
表示 DAC OUT1 没有真正启用，或 DMA 请求不是在 DAC 的 DMA Settings 页 Add 出来的。本仓库提交的基线和命令行流程不会遇到；如果是按 `docs/cubemx-setup.md` 在界面里手工重建，按该文档 §3.2 重新勾选 OUT1、重新 Add DMA 请求并选 Circular，不要手改 `.ioc`。已提交的工程可直接跑 `pwsh -NoProfile -File tools\cubemx\apply.ps1` 重新应用基线，再用 `python tools/check_cubemx.py` 定位。

**CubeMX 重新生成后 Keil 编译找不到 `ecg_engine.c` / `ui.c` / `board.c` / `usbd_core.c`**  
正常重新生成会保留自建分组和包含路径。若确实缺：先跑 `python tools/check_cubemx.py`——它会核对 `Application/User/App` 的全部四个源文件（`ecg_engine.c`、`ecg_proto.c`、`ecg_templates.c`、`ui.c`）、`Application/User/Board` 的完整源文件集合（`board.c` 与 `App/Drv/` 下的移植驱动，缺一个或多一个都报 ERROR），以及 `../App/Inc`、`../App/Drv/LCD`、`../App/Drv/CH455`、`../App/Drv/IIC` 包含路径；按报出的 ERROR 和 `docs/cubemx-setup.md` §7 的兜底步骤在 Keil 里补回两个分组（`Application/User/App`、`Application/User/Board`）和四个包含路径。USB 库缺失（只有 LICENSE）则检查 CubeMX 的 `Copy all used libraries into the project folder` 并重新 Generate。

**USB 能供电但不识别，或设备管理器没有 COM 口**  
确认用的是带数据线的 USB 线；确认 PLLQ=7（48 MHz）、USB_OTG_FS 为 Device_Only、VBUS sensing 关闭、PA11/PA12 无冲突。PC 上安装 ST 的 STM32 Virtual COM Port 驱动后，设备管理器应出现“USB 串行设备”（VID 0483 / PID 5740）。烧录后不要只看到 `Programming Done. Verify OK.` 就去开串口——目标还停在 Flash 算法里，用 `python tools/board/flash_reset.py` 或手动复位；复位后固件会把 D+ 拉低 300 ms 重新枚举，无需拔线。以前复位后必须拔插数据线 COM 口才恢复，现在固件启动时的 D+ 脉冲会自动重新枚举，不需要再拔线。

**网页显示“未连接”或连接后没有波形**  
先确认串口助手能 `PING` 且返回 `OK PONG`；直接用桌面版 Chrome/Edge 打开 `web/index.html`（不需要服务器），点「连接设备」选 0x0483:0x5740。连接后页面只发 `INFO`、`GET`、`SEQ`，不会自动发 `SET STREAM 1`：如果设备此前被 `SET STREAM 0` 关过回传，页面会显示「回传：关」，点一下该按钮（或发 `SET STREAM 1`）即可。如果波形是一条平线，检查设备是否处于 `OUT OFF`（LCD 顶栏或 `GET` 的 `run=`）以及 `BIAS` 值。

**示波器只有一条直流，不是心电**  
输出被暂停了：按板上的 `5` 或 `KEY1`，或发 `SET RUN 1`。暂停时输出停在 **BIAS 电平**（默认 1.65 V，BIAS 被改过就是别的值，例如 0.84 V），不是 0 V 也不一定是 1.65 V；看 LCD 的 `BIAS` 行或 `GET` 的 `bias=`。如果 RUN 是开的，检查 AMP 是否被调得太小、该节律是否仍在 `CUSTOM` 但序列被清空/改坏，必要时在主页面按住 `16` 恢复默认；再确认 TIM6 已启动、DMA1_Stream5 为 Circular、PA4 为 DAC_OUT1。

**为什么设置 AMP 3.0 Vpp 后波形底端不到 0 V、基线也不是 0 V？**  
正常。输出是单端信号，以 BIAS（默认 1.65 V）为峰峰中心，正常心电模板本身不对称（R 波向上幅度大于向下的 S 波），所以基线在中心之下约 0.59 V、波谷约 0.15 V；这是设计行为，不是直流失调故障。

**网页连接后设备参数会不会被改成网页默认值？**  
不会。现在连接只发送 `INFO`、`GET`、`SEQ` 读取状态；只有你操作某个控件或点「同步参数」才会发送 `SET`。若连接后又在板上改过参数，想让设备回到页面当前显示的值，点「同步参数」（会覆盖设备上的值）。
