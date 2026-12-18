# STM32F429 ECG 波形发生器

基于 STM32F429IGT6 的心电波形发生器：USB 虚拟串口接电脑，浏览器 WebUI 控制幅度、心率、异常心电节律与 50 Hz 工频干扰；波形通过 DAC + DMA 从 PA4 输出，心拍形态来自真实的 **MIT-BIH Arrhythmia Database**（PhysioNet）。

![WebUI 界面示意](docs/webui.png)

> 截图中的波形是前端调试注入的演示波形；实际运行时数据由 STM32 回传。

## 功能

- **真实数据**：正常窦性、PVC、LBBB、RBBB 心拍模板由 MIT-BIH 数据库的记录 100 / 119 / 109 / 118 提取；房颤的 R-R 间期来自记录 202 的真实 AFIB 片段。固件里没有拍脑袋编的波形。
- **可控制**：
  - 幅度 0.1–3.3 Vpp（DAC 单端 0–3.3 V 满量程测试输出）
  - 50 Hz 工频干扰 0–3.3 Vpp，与 ECG 幅度独立叠加，用于陷波/滤波测试
  - 心率 30–200 bpm（只改变 R-R 间期，不拉伸 QRS 形态）
  - 8 种节律：正常窦性、PVC 二联律、三联律、成对 PVC、室速 VT、房颤 AFib、LBBB、RBBB
  - 输出开/关、波形回传开/关
- **USB CDC 虚拟串口**：插电脑即可识别，无需额外 USB-TTL。
- **WebUI**：Chrome/Edge 的 Web Serial 直接连 CDC，实时画 ECG 纸网格波形，300 ms 级参数响应。
- **DAC + DMA 连续输出**：TIM6 以 2 kSa/s 触发 DAC1_OUT1(PA4)，DMA1_Stream5 循环搬运，CPU 只在半缓冲中断里合成下一段。
- **波形回传**：400 Sa/s 的 ASCII 批量帧，网页端绘图（50 Hz 干扰有 8 点/周期，便于观察）。

## 硬件

| 项目 | 连接 |
|---|---|
| MCU | STM32F429IGT6，LQFP176，25 MHz HSE，SYSCLK 168 MHz |
| USB | USB1 micro-USB，PA11 = OTG_FS_DM，PA12 = OTG_FS_DP |
| 模拟输出 | PA4 = DAC1_OUT1，GND 共地 |
| 调试/烧录 | ST-LINK SWD |
| 晶振 | 25 MHz（HSE） |

### 输出电平

DAC 为 12 位、单端 0–3.3 V。幅度控件单位是 **Vpp（峰峰值）**，范围 0.1–3.3 Vpp，输出以 **1.65 V 直流偏置为峰峰中心**：

```
span_q = max_q - min_q
mid_q  = (max_q + min_q) / 2
PA4    = 1.65 + (ECG_q − mid_q) × (ECG_Vpp / span_q)
       + sin(2π·50·t) × (工频_Vpp / 2)
```

- 任何幅度下波形的峰峰中心都在 **1.65 V**：1.0 Vpp 覆盖 1.15–2.15 V，0.1 Vpp 覆盖 1.60–1.70 V，3.3 Vpp 覆盖 0–3.3 V 满量程。
- 正常节律设 3.0 Vpp：波形覆盖 **0.15–3.15 V**，峰峰中点 1.65 V；等电位基线约 0.59 V（ECG 波形本身上下不对称，R 波向上幅度大于 S 波向下幅度，基线因此略低于中点）。
- PVC/LBBB/RBBB 等模板按各自节律的 min/max 同样映射；暂停/幅度为 0 时输出稳定在 1.65 V。
- 这个输出用于替代模拟前端、给后级/整机测试提供整幅心电信号，不模拟电极上的微弱 µV–mV 电平；若确实需要 mV 级，外加衰减网络即可。
- 默认参数（75 bpm、3.0 Vpp ECG、工频 0）下，正常 R 波峰值约 3.15 V、谷值约 0.15 V，QRS 宽约 80–100 ms，一个心拍约 0.8 s。

### 50 Hz 工频干扰

- 叠加一个 **精确 50.00 Hz** 的正弦：DAC 更新率 2 kSa/s，每周期正好 40 个样本；与心拍无关、自由运行，模拟市电串扰。
- 幅度独立控制，`SET HUM <0..3.3>`（Vpp，默认 0）；网页对应「50 Hz 工频干扰」滑条。
- ECG 与工频相加后统一限制在 DAC 的 0–3.3 V；两者都开大时会削顶，做滤波测试时建议留 20% 以上余量。
- 典型测试：ECG 1.0 Vpp + 工频 0.5 Vpp，观察后级 50 Hz 陷波器对波形的改善。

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
| AFib R-R 序列 | 202 | `(AFIB` 片段 | 32 个真实 N-N 间期 |

提取流程见 `tools/fetch_mitdb.py` 和 `tools/build_templates.py`，生成结果在 `App/Src/ecg_templates.c`、`App/Inc/ecg_templates.h`。模板预览见 [`docs/templates.png`](docs/templates.png)。

```sh
pip install wfdb scipy matplotlib
python tools/fetch_mitdb.py          # 下载数据到 data/mitdb（需联网）
python tools/build_templates.py --plot   # 重新生成 C 模板 + 预览图
```

`data/mitdb/` 只是本地缓存；固件构建不依赖联网，`ecg_templates.c` 已生成好。

## 工作原理

```
MIT-BIH ──► 单心拍模板 (360 Hz, Q0.001, 正常 R=1000)
                 │
                 ▼
        ┌──────────────────────┐
        │ 节律引擎 (2000 Hz)   │  每个 R-R 调度一个心拍 voice
        │  N / V / L / R 模板  │  最多 4 个 voice 叠加
        │  AFib 真实 RR 序列   │  幅度平滑、暂停/恢复淡入淡出
        │  + 50 Hz 工频正弦    │  独立 Vpp，求和后限制到 0–3.3 V
        └──────────┬───────────┘
                   ▼
        TIM6 2 kHz ──► DAC1_OUT1 (PA4)，DMA 循环双缓冲 2×128
                   │
                   └──► 每 5 个样本取 1 个 ──► USB CDC "W,..." 帧 (400 Sa/s)
```

- 模板按原始 360 Hz 时长播放，和心率无关；心率只改变相邻模板的起始间隔。高心率时相邻心拍会轻微重叠并相加，符合真实快速心律中 P/T 波融合的观感。
- 二联律 `N,V,N,V...`，三联律 `N,N,V...`，成对 `N,N,V,V...`，VT 为连续 `V`，LBBB/RBBB 为对应宽 QRS 模板；房颤用记录 202 的 R-R 间期按心率缩放。
- 幅度变化逐样本平滑，避免滑条拖动时爆音/台阶。
- 暂停时输出淡出到 1.65 V 中点；恢复时重新从干净心拍开始。

## 代码结构

```
ECG-Gen/
├─ Core/                  CubeMX 生成（时钟、DAC、DMA、TIM6、中断）
├─ USB_DEVICE/            CubeMX 生成 + USER CODE 钩子（CDC 收发）
├─ Middlewares/ST/STM32_USB_Device_Library/
├─ App/
│  ├─ Inc/ecg_engine.h    合成引擎接口
│  ├─ Inc/ecg_proto.h     USB 命令协议接口
│  ├─ Inc/ecg_templates.h 模板声明（生成）
│  ├─ Src/ecg_engine.c    TIM6/DAC/DMA 合成、节律调度、遥测
│  ├─ Src/ecg_proto.c     命令解析、回复队列、遥测发送
│  └─ Src/ecg_templates.c MIT-BIH 模板数据（生成）
├─ web/index.html         WebUI（Web Serial + Canvas）
├─ tools/
│  ├─ fetch_mitdb.py      从 PhysioNet 下载 MIT-BIH
│  ├─ build_templates.py  提取模板并生成 C 数组
│  ├─ serve_webui.py      可选的本地 HTTP 托管（正常直接开 index.html）
│  └─ check_cubemx.py     只读一致性检查
└─ MDK-ARM/               Keil 工程
```

## 构建与烧录

### 1. CubeMX（仅在需要重新生成时）

工程已经生成好，`ECG-Gen.ioc` 的关键配置：

- HSE 25 MHz → PLLM 25 / PLLN 336 / PLLP 2 / **PLLQ 7** → SYSCLK 168 MHz，USB 48 MHz
- DAC1 OUT1 = PA4，Trigger = **TIM6 TRGO**，Output Buffer 开
- DMA1 Stream5 / Channel 7，**Circular**，Half Word
- TIM6：PSC 41，ARR 999 → 84 MHz / 42 / 1000 = **2 kHz**
- USB OTG FS Device Only，PA11/PA12，VBUS sensing OFF，USB_DEVICE = CDC
- NVIC：DMA1_Stream5、OTG_FS 打开
- MDK-ARM 工程

> 上面这些请在 **CubeMX 图形界面**里设置，不要手改 `.ioc`；完整的点击步骤（含每个下拉框的值）见 [`docs/cubemx-setup.md`](docs/cubemx-setup.md)。
> 常见错误 **“the DAC1 DMA request was not loaded”** 表示 DAC OUT1 没有真正启用，或 DMA 请求不是在 DAC 的 DMA Settings 页 Add 出来的。按配置文档第 4 步在界面上重新勾选 OUT1、Add DMA 请求即可。

点击 **GENERATE CODE** 生成后，运行只读检查：

```sh
python tools/check_cubemx.py
```

如果 CubeMX 重写了一部分工程，按下面正常步骤处理：

- **USB 中间件缺失**：`Project Manager → Code Generator → Copy all used libraries into the project folder` 必须在生成前选中，重新 Generate。
- **Keil 工程里没有 App 源码组**：在 Keil 用 Project → Manage → Project Items 新建 `Application/User/App` 组，加入 `App/Src` 下三个 .c，并在 Options for Target → C/C++ 的 Include Paths 加 `..\App\Inc`（详见配置文档第 7 步）。

### 2. Keil MDK

用 Keil 打开 `MDK-ARM/ECG-Gen.uvprojx`，F7 编译；或命令行：

```powershell
& "C:\Keil_v5\UV4\UV4.exe" -b "MDK-ARM\ECG-Gen.uvprojx" -j0 -o "MDK-ARM\build.log"
```

当前构建结果（ARMCC 5.06）：

```
Code=27362  RO-data=4098  RW-data=324  ZI-data=11604
0 Error(s), 0 Warning(s)
```

用 ST-LINK 下载 `MDK-ARM/ECG-Gen/ECG-Gen.hex`（或 `.axf`、`.bin`）。

### 3. 运行 WebUI（不需要 Python）

直接双击 **`web/index.html`**，或双击 **`web/open-webui.cmd`**（会自动优先用 Chrome/Edge 打开）。Web Serial 在 `file://` 下可用，浏览器原生直连 USB CDC，不需要本地服务器。

- 浏览器用 **Chrome / Edge**。
- 点右上角「连接设备」，选择 `STM32 Virtual COM Port` / `USB 串行设备`。
- 连接后会自动同步当前控件参数，并开始显示波形。
- 可用示波器接 **PA4 与 GND** 观察模拟输出。

如果某个浏览器策略限制了 `file://`（少见），再运行 `python tools/serve_webui.py` 改用 `http://127.0.0.1:8000` 作为备选；这只是可选的静态托管，不是控制链路的一部分。

没有 Web Serial 时，也可以用任意串口助手（115200 8N1）直接发命令，例如：

```
PING
GET
SET HR 120
SET AMP 1.50
SET HUM 0.50
SET RHYTHM bigeminy
SET STREAM 0
```

## 串口协议

ASCII 行协议，命令以 `\r\n` 结尾；回复以 `OK` / `ERR` 开头。CDC 波特率参数被忽略（USB 全速固定速率）。

| 命令 | 说明 |
|---|---|
| `PING` | 连通性测试 |
| `INFO` | 固件/数据源/节律列表 |
| `GET` | 当前状态：`OK run=1 amp=3.00 hum=0.00 hr=75.0 rhythm=normal stream=1 amp_unit=Vpp` |
| `LIST` | 可用的节律 key |
| `HELP` | 命令帮助 |
| `SET AMP <0.1..3.3>` | ECG 幅度，单位 Vpp（峰峰值） |
| `SET HUM <0..3.3>` | 叠加的 50 Hz 工频干扰幅度，单位 Vpp；0 = 关闭 |
| `SET HR <30..200>` | 心率 bpm |
| `SET RHYTHM <key>` | `normal` `bigeminy` `trigeminy` `couplet` `vt` `afib` `lbbb` `rbbb` |
| `SET RUN <0\|1>` | DAC 输出开/关（淡入淡出） |
| `SET STREAM <0\|1>` | 波形遥测开/关 |

遥测帧：

```
W,2048,2051,2067,...,2310\r\n
```

每个值是 0–4095 的 DAC 码，网页按 `电压 = 值 / 4095 × 3.3 V` 换算成 PA4 实际电压。默认 400 帧值/秒，每帧最多 24 个值。

## 验证与已知限制

已验证：

- Keil 构建 0 error / 0 warning。
- WebUI 在 Chrome 中加载无控制台错误；Canvas 网格与波形绘制正常（见截图）。
- `tools/check_cubemx.py` 对时钟、DAC/DMA/TIM6、USB、NVIC、MDK 引用逐项检查通过。

未验证（需要实际硬件）：

- USB 枚举与 CDC 收发、PA4 实际波形、示波器幅度/心率测量。烧录后建议先执行：
  1. 设备管理器应出现 `STM32 Virtual ComPort`；
  2. 串口助手发 `PING` 应回 `OK PONG`；
  3. 示波器看 PA4：默认 75 bpm、3.0 Vpp，正常波形约 0.15–3.15 V，峰峰中点 1.65 V；
  4. WebUI 连接后波形应与示波器一致（网页 400 Sa/s 抽样）。

限制：

- 输出为单端 0–3.3 V，以 1.65 V 为峰峰中心；3.3 Vpp 时正好占满量程。ECG 与 50 Hz 干扰相加后可能超过 3.3 V 或低于 0 V 而削顶，建议两者总和留余量。
- 心率极高时心拍模板会重叠相加，属于简化模型；QRS 形态不会随心率展宽/收窄。
- 房颤模式使用正常心拍形态 + 记录 202 的真实不规则 R-R，未模拟 f 波。
- Web Serial 仅 Chrome/Edge 桌面版；Firefox/Safari 不支持。
- DAC 输出无抗镜像滤波；若接 ECG 前端，建议加低通（如 150 Hz）与隔直电容。

## 常见问题

**CubeMX 报 “the DAC1 DMA request was not loaded”**  
`.ioc` 缺 `SH.COMP_DAC1_group.*` 两行，或 DMA 请求写成 `Dma.DAC1.1`。修正后重新打开工程。运行 `tools/check_cubemx.py` 可直接定位。

**Generate 后 Keil 编译找不到 `ecg_engine.c` / `usbd_core.c`**  
App 源码组需要在 Keil 里正常添加（见 `docs/cubemx-setup.md` 第 7 步）；USB 库缺失则检查 CubeMX 的 `Copy all used libraries into the project folder` 并重新 Generate。

**USB 能供电但不识别**  
确认 USB 线是数据线；确认 PLLQ=7（48 MHz）、USB_OTG_FS 为 Device_Only、VBUS sensing 关闭；PA11/PA12 无冲突。Windows 设备管理器里应出现虚拟串口。

**网页显示“未连接”或没有波形**  
先确认串口助手能 `PING`；直接用 Chrome/Edge 打开 `web/index.html`（不需要服务器），连接设备后发送 `SET STREAM 1`（页面会自动发）。

**示波器只有 1.65 V 直流**  
输出被暂停或幅度为 0：发 `SET RUN 1`；确认 TIM6 已启动、DMA1_Stream5 为 Circular、PA4 为 DAC_OUT1。

## 许可

固件与网页代码为本项目实现。心拍模板数据来自 MIT-BIH Arrhythmia Database，按 **ODC-BY 1.0** 使用，需保留上述出处与引用。MIT-BIH 数据本身不包含在本仓库的 `data/` 缓存之外（首次运行下载脚本获取）。
