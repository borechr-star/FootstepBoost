<p align="center">
  <img src="https://cdn.jsdelivr.net/gh/borechr-star/footstepboost@main/docs/banner.png" alt="FootstepBoost">
</p>

<h1 align="center">FootstepBoost</h1>

<p align="center">PUBG 脚步声增强 · 基于 WASAPI 进程回环的实时音频后处理器</p>

<p align="center">
  <a href="https://github.com/borechr-star/footstepboost/releases/latest"><img src="https://img.shields.io/github/v/release/borechr-star/footstepboost?label=release" alt="Release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/borechr-star/footstepboost" alt="License"></a>
  <img src="https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-0078D4" alt="Platform">
  <img src="https://img.shields.io/badge/python-3.11%2B-3776AB" alt="Python">
</p>

## 简介

FootstepBoost 在系统音频层对 PUBG 的输出做实时后处理：增强脚步与远距离细节，抑制枪声、回音与载具低频。

程序仅抓取目标进程的音频流，处理完成后回放到当前输出设备；**不读写游戏内存、不注入进程、不修改游戏文件**。

## 界面

![界面预览](https://cdn.jsdelivr.net/gh/borechr-star/footstepboost@main/docs/preview.png)

- 系统原生标题栏，默认 560 × 720，最小 480 × 560，支持拖拽边缘缩放
- 参数按「脚步 / 保护 / 空间与输出」分组，圆角轨道与数值胶囊统一由 Canvas 绘制
- 电平表带分贝刻度、峰值保持与削顶提示，底部显示延迟 / 处理器 / 缓冲
- 正文可滚动、操作栏固定；滚轮滚动页面，`Ctrl + 滚轮` 微调滑杆

## 核心特性

### 音频处理

- **三段分频**：300 Hz / 1200 Hz 的 Linkwitz-Riley 树状分频，三路相加幅度平坦
- **枪声前瞻**：检测使用未延迟信号，处理使用延迟 21.3 ms 的信号，在峰值到达前完成增益衰减
- **枪声与回音抑制**：依据低频能量与瞬态特征识别枪声，回音窗内持续压制混响尾，最长 2.2 s
- **瞬态增强**：仅提升短促起跳的高频成分，引擎、轮胎等低频持续声不计入
- **远距离细节**：对明显低于近期电平的高频细节做安静提升
- **载具抑制**：低频持续主导且非瞬态时，按低频 → 中频 → 高频递减压制
- **立体声宽**：Mid/Side 处理，调整左右通道差异
- **前瞻限幅**：与检测共用前瞻信号，降低连发硬削顶

### 运行与设备

- **进程选择**：汇总正在出声的进程，支持按名称或 PID 搜索，并记住上次选择
- **断线重挂**：目标进程退出后按 exe 名自动重新挂上，无需手动停止再开始
- **延迟档位**：标准（前瞻 21.3 ms / 缓冲 30 ms）与低延迟（10.7 ms / 18 ms）
- **托盘常驻**：关闭窗口不中断音频，托盘菜单可启停、旁通与退出
- **开机自启**：写入当前用户启动项，不使用服务或计划任务
- **配置恢复**：退出或异常退出后还原被压低的游戏会话音量

### 交互

- 参数修改后自动保存，右下角显示保存状态
- 运行中锁定音源、端点、输出与进程选择，更换前需先停止
- 三组预设（竞技均衡 / 近战贴脸 / 远距听风），改动后自动切换为「自定义」

## 工作原理

```text
TslGame.exe
    │  WASAPI 进程回环（48 kHz / 512 样本）
    ▼
三段分频（LR4，300 Hz / 1200 Hz）
    │
    ├─ 瞬态与枪声检测（未延迟信号，前瞻 21.3 ms）
    ▼
分带动态增益 → 立体声宽度 → 前瞻限幅
    │
    ▼
输出设备（共享模式）
```

标准档端到端延迟 64–73 ms，低延迟档 50–52 ms；处理器占用约 5–6% 单核。

## 系统要求

| 项目 | 要求 |
|---|---|
| 操作系统 | Windows 10 / 11 64 位 |
| 音频设备 | 48 kHz 输出设备（其他采样率由系统重采样） |
| 运行权限 | 常规用户；游戏以管理员运行时需同级权限 |
| 运行库 | 无，单文件免安装 |

## 下载与安装

1. 打开 [Releases](https://github.com/borechr-star/footstepboost/releases/latest)，下载 `FootstepBoost.exe`
2. 放到任意目录，双击运行；首次启动解包约 2–3 秒
3. 覆盖旧版即可升级；若旧版驻留托盘，先从托盘菜单退出
4. 校验文件：比对发布页 SHA256，或执行 `Get-AuthenticodeSignature .\FootstepBoost.exe`

发布附件使用项目自签名证书（`CN=FootstepBoost`）并带 RFC 3161 时间戳，公钥见 [`docs/code-signing.cer`](docs/code-signing.cer)。自签名证书不进入公共信任链，如需在本机显示为可信发布者，将证书安装到「受信任的根证书颁发机构」。

## 使用

1. 启动 PUBG，进入有音频输出的界面（大厅即可）
2. 「音频源」选择「仅游戏进程」，「目标」选择 `TslGame.exe`；未出现时点击「选择进程」
3. 「输出」选择实际在用的耳机或音箱
4. 选择预设或手动调参，点击「开始增强」
5. 需要更低延迟时切换到「延迟 → 低延迟」，停止后重新开始生效

「选择进程」可列出系统全部进程，按名称或 PID 搜索，「出声」列标记当前存在音频会话的进程，双击选中后记住程序名。

### 工作模式

| 模式 | 适用场景 | 说明 |
|---|---|---|
| 进程回环（默认，免驱） | 未安装虚拟声卡 | 将游戏会话音量压至 3%，链路内补偿 +30.5 dB，停止或退出时还原 |
| 虚拟声卡 | 已安装 VB-Cable / VoiceMeeter | 游戏输出到 `CABLE Input`，程序抓取 `CABLE Output`，不压低原声 |
| 试听示例 | 未启动游戏 | 内置合成脚步与枪声，用于对比处理前后差异 |

### 参数

| 参数 | 默认 | 说明 |
|---|---|---|
| 脚步声增强 | 9 dB | 动态范围 8–15，仅对瞬态生效 |
| 低频压制 | 5 dB | 建议 3–6，过高会削弱距离感 |
| 安静提升 | 7 dB | 建议 5–9，主要用于远距离脚步 |
| 枪声保护 | 10 dB | 建议 9–14，影响首发与回音压制深度 |
| 载具压抑 | 10 dB | 范围 0–14 |
| 立体声宽 | 130% | 建议 120–140 |
| 输出增益 | +2 dB | 以电平表不长期顶满为准 |

### 快捷键

| 组合 | 作用 |
|---|---|
| `Ctrl+Alt+B` | 旁通对比（保留 -30 dB 补偿，两侧等响度） |
| `Ctrl+Alt+1` / `2` / `3` | 切换三个预设 |
| `Ctrl+Alt+↑` / `↓` | 脚步声增强 ±1 dB |
| `Ctrl+Alt+空格` | 开始 / 停止 |

组合被其他程序占用时自动跳过，界面底部仅显示实际注册成功的项。

## 常见问题

**列表中没有游戏**：先进入有声音的界面并点击「刷新列表」；仍没有则用「选择进程」手动选择 `TslGame.exe`。

**启动提示「拒绝访问 0x80070005」**：游戏以管理员运行时，右键本程序选择「以管理员身份运行」。

**开始后没有声音**：确认「输出」是实际在用的设备；虚拟声卡模式下确认游戏已输出到 `CABLE Input`。

**Windows 提示未知发布者**：自签名证书未导入受信任根，选择「更多信息 → 仍要运行」，或按上文导入证书。

**退出后游戏声音变小**：正常会自动还原；若曾异常退出，重新打开一次程序触发恢复。

**枪声仍然刺耳**：检查「枪声保护」是否为 0（0 表示不处理），正常范围 10–13。

## 从源码构建

```powershell
pip install -r requirements.txt
python app.py            # 源码运行
.\build.ps1              # 打包到 dist\FootstepBoost.exe
```

`build.ps1` 使用 PyInstaller onefile 模式，可选参数 `-Python` 指定解释器、`-Sign` 调用 `tools\sign.ps1` 签名。

| 路径 | 说明 |
|---|---|
| `app.py` | 界面、状态管理与启停控制 |
| `ui_theme.py` | Canvas 控件与主题 |
| `core/dsp.py` | 分频、检测与增益 |
| `core/engine.py` | 音频引擎与处理线程 |
| `core/wasapi.py` | 进程回环抓取 |
| `core/winproc.py` | 进程枚举与音频会话 |
| `tools/` | 离线测试、压力测试与抓图脚本 |
| `assets/` | 图标与版本资源 |

## 性能

| 档位 | 前瞻 | 缓冲 | 端到端延迟 | 处理器占用 |
|---|---|---|---|---|
| 标准 | 21.3 ms | 30 ms | 64–73 ms | 约 5–6% 单核 |
| 低延迟 | 10.7 ms | 18 ms | 50–52 ms | 约 5–6% 单核 |

测试环境：Windows 11、48 kHz 输出、「竞技均衡」预设，连发 8 发无削顶。

## 代码签名

项目正在申请 [SignPath Foundation](https://signpath.org) 的开源项目免费代码签名。当前发布附件使用自签名证书签名并带 RFC 3161 时间戳；`Get-AuthenticodeSignature` 可查看签名者与时间戳，校验值请以对应 Release 页面为准。

## 免责声明

本项目仅做系统层音频后处理，不读写游戏内存、不注入进程，也不保证在任何环境下获得游戏内优势。使用前请确认所在平台与游戏的服务条款。

## 许可证

[MIT](LICENSE) © 2026 borechr-star
