<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/psygames-lab/.github/main/profile/assets/marks/dark/psybridge.png">
    <img align="absmiddle" src="https://raw.githubusercontent.com/psygames-lab/.github/main/profile/assets/marks/psybridge.png?v=2" width="56" height="56" alt="">
  </picture>
  PsyBridge
</h1>

[English](README.md) · [官网](https://psygames-lab.github.io/) · [PsyGames Lab](https://github.com/psygames-lab/.github/blob/main/profile/README.zh-CN.md)

## Windows 桌面端

解压后运行 **PsyBridge Desktop.exe**，保留旁边的 `_internal` 目录。关窗后服务驻留托盘，**Settings → Quit** 退出。源码运行用 `python -m pip install -e ".[desktop]"` 和 `python -m psybridge --desktop`。

- 网页选择视频或 Mock 后会自动连接。在桌面端核对完整网址后点击 **Trust site**。同一来源的所有页面都可以请求录制与打标，**Revoke** 可撤销并断开连接。打包版可勾选 **Allow browser launch** 为当前用户注册网页唤起，移动目录前请先取消勾选。
- 请用独立浏览器窗口。视频含浏览器边框，音频可能含其他标签页的声音。切换标签会中断采集。已有便携版 OBS 可自动启动，常规版请先打开并启用 WebSocket。退出工作室模式，停止其他输出，静音全局桌面音频和麦克风。游戏启动后使用临时窗口场景，结束时恢复原场景。
- **Open folder** 打开最近会话。网页视频默认存入 `~/Documents/PsyBridge`，行为日志在网页内另行导出。原生游戏沿用游戏输出目录。LSL 或串口需先在桌面端选择并点击 **Apply**，Mock 无需实体设备。

### Unity 游戏

[PsyUnity](https://github.com/psygames-lab/psyunity) 0.2.0 支持 Windows 独立播放器。桌面端在本机 `desktop.json` 的 `native_windows` 中声明支持的 SDK。请勿分享这个含临时凭证的文件。游戏也可随包提供命令行版 `PsyBridge/PsyBridge.exe` 和同目录的依赖，按需启动私有服务。旧桌面端仍可连接 Mock，Unity 录像需新版桌面端或新版私有服务。

在 Pearl Drift 的 F1 设置中打开行为记录，按需独立勾选 **MOCK** 和 **OBS**。仅录像时使用 `none`，不会发出设备标记。请保持独立游戏窗口标题唯一。仅采集游戏窗口及应用音频，缺少窗口或标题重复会终止采集。F2 后等待归档，录像、标记和行为文件共用游戏会话目录。

### 实时标记

首次连接前，**Preview 243** 可以预览本地模拟效果，不发送也不写日志。游戏内选择 **Mock**，发送测试码或开始游戏，面板会显示本局最近 100 条结果，包括拒绝与失败。点击一行查看对应数据，点击 **Latest** 跟随最新标记。新会话会清空面板，**Open folder** 可查看完整的 `markers.jsonl`。

例如，标记 10 在模拟接收端显示为 LSL 单通道整型样本 `[10]`、串口字节 `0x0A`、TTL 八位电平 `00001010`（高位在左）。这些格式在内存中模拟，不打开串口、不发布 LSL 流、不模拟物理时延。**Echo verified** 表示软件回环已收到相同字节，**Driver returned** 表示驱动调用完成。真实设备是否收到，需要在采集端核对。

## 命令行服务

本机服务同时只允许一局使用设备。需要 Python 3.11+。从本仓库启动（Windows PowerShell）。

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e .
.\.venv\Scripts\python -m psybridge --output ./output
```

将控制台本次生成的配对码粘贴进 Godot 校准界面或 [Web 示例](https://github.com/psygames-lab/psyweb/blob/main/README.zh-CN.md)。也可以设置进程环境变量 `PSY_TOKEN`，此时不回显配对码。一次服务运行可顺序接入多局。只在 `127.0.0.1:18761/v1` 监听。更换网页来源用 `--origin http://127.0.0.1:8000`，浏览器地址需完全匹配。原生 SDK 可不携带 Origin。收到会话关闭回执后再按 Ctrl+C 退出。

桌面游戏可以通过私有管道启动 `--managed` 模式。服务为本次运行分配本地端口和临时凭证，游戏退出或关闭管道时自动停止。授权后可以查询 OBS 录制状态、串口是否存在和 LSL 库是否可用。检查不录制、不发标记。Mock 模式无需硬件。

## 视频依赖检查

PsyBridge 负责发现和连接 OBS。安装 `.[obs]` 会提供 WebSocket 客户端，OBS Studio 由使用者在本机提供。只玩游戏、记录行为或打标时均无需 OBS。

运行 `python -m psybridge --check-obs` 或 `.\PsyBridge.exe --check-obs` 会按游戏托管模式检查，成功授权且空闲时退出码为 0。检查不会开始或停止录像。无法连接时请按需[安装 OBS Studio](https://obsproject.com/download)、启动并启用 WebSocket。已有服务可指定 `--obs-port` 和进程环境变量 `PSY_OBS_PASSWORD`。画面和声音需要另行确认。

在本仓库的全新 Python 3.11+ 虚拟环境中执行 `python -m pip install ".[devices]" "pyinstaller>=6,<7"` 和 `python build_windows.py`。完整分发 `dist/PsyBridge` 目录即可，目标机无需安装 Python，包中不含 OBS 或个人配置。

## 服务架构

下图以一次成功入队的打标请求为例。SDK 在会话首尾及期间每五秒采集一次对时观测。

![SDK 与 PsyBridge 依次配对、打开会话、交换时钟读数、请求打标和关闭会话。双方分别保留日志。](docs/assets/session.png)

`marker.accepted` 表示请求已经入队，`marker.result` 报告驱动的执行结果。是否收到标记要查 EEG 采集记录。如果请求被拒绝，Bridge 会返回 `marker.rejected`。SDK 不会自动重发。

SDK 写入行为事件和对时观测，Bridge 管理设备并写入发送记录和录像。

## 设备

默认 mock 无硬件依赖。需要设备或完整测试时用 `.\.venv\Scripts\python -m pip install -e ".[devices]"`，也可按需选装 `lsl`、`serial` 或 `obs`。下面的参数附加在启动命令之后。SDK 的 driver 必须与服务匹配。纯录像使用 driver 为 `none`。

| 服务选项 | 观测含义 |
|---|---|
| `--driver mock` | 软件模拟结果 |
| `--driver loop` | 通过 pyserial 回环读回同一字节，结果为模拟 |
| `--driver lsl` | 就绪前创建不规则采样、单通道 int32 的 PsyGames / Markers 流，网络发现使用随机 source_id，见 `bridge.json` 的 `lsl_source_id`。推送时记录 LSL 时间。Bridge 等待最多 15 秒，确认有订阅者后才允许首个锚点。无订阅时报告 lsl_no_consumer |
| `--driver serial --serial-port COM5 --baud 115200` | 示例端口需换为实际端口。仅支持写一个研究码字节的 8N1 设备，码值 1–255。无自动补零、脉宽控制或硬件回执 |
| `--obs --obs-port 4455` | 允许请求录制。先启动 OBS 并配置窗口、应用音频和 WebSocket。密码通过环境变量 `PSY_OBS_PASSWORD` 传入。录制期间保持场景和手动录制状态不变 |

在 `output/<session_id>/` 写入 `bridge.json`、`markers.jsonl` 和启用时的 `<session_id>_gameplay.*`。SDK 文件可存放在独立目录。已存在的打标日志拒绝覆盖。中断时不要重放标记。软件返回不能证明 EEG 收码。

Bridge 每秒及结束时检查 OBS 录制状态。检测到暂停会中断会话并保留已录片段。短于轮询间隔的暂停可能漏检。录像归档时会检查文件非空，实际画面与声音请用实验场景单独确认。

安装设备依赖后运行 `.\.venv\Scripts\python -m unittest discover -s tests -v`。包含真实本机 LSL 收发和串口模拟回环，无需物理设备。对照方法见 [PsySpec](https://github.com/psygames-lab/psyspec/blob/main/README.zh-CN.md)。
