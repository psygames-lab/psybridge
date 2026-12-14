# PsyBridge

[English](README.md) · [PsyGames Lab](https://github.com/psygames-lab/.github/blob/main/profile/README.zh-CN.md)

本机服务同时只允许一局使用设备。需要 Python 3.11+。从本仓库启动（Windows PowerShell）。

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e .
.\.venv\Scripts\python -m psybridge --output ./output
```

将控制台本次生成的配对码粘贴进 Godot 校准界面或 [Web 示例](https://github.com/psygames-lab/psyweb/blob/main/README.zh-CN.md)。也可以设置进程环境变量 `PSY_TOKEN`，此时不回显配对码。一次服务运行可顺序接入多局。只在 `127.0.0.1:18761/v1` 监听。更换网页来源用 `--origin http://127.0.0.1:8000`，浏览器地址需完全匹配。原生 SDK 可不携带 Origin。收到会话关闭回执后再按 Ctrl+C 退出。

## 服务架构

```mermaid
flowchart TB
    subgraph Clients["Event collection SDKs"]
        G("PsyGodot"):::sdk
        W("PsyWeb"):::sdk
    end
    subgraph Bridge[" "]
        B("PsyBridge<br/>Local service"):::bridge
        B --> O("OBS control"):::sdk
        B --> T("Clock observations"):::sdk
        B --> M("Marker queue"):::sdk
    end
    G <-->|WebSocket| B
    W <-->|WebSocket| B
    O <--> OBS("OBS Studio"):::sdk
    O --> D[("Session files")]:::data
    T -->|via SDK| D
    M --> D
    M --> L("LSL or serial<br/>EEG acquisition"):::sdk
    classDef sdk fill:#f6ebe4,stroke:#c8aaa0,color:#873b21
    classDef bridge fill:#deebff,stroke:#4176cf,color:#183f87
    classDef data fill:#f3f4f6,stroke:#94a3b8,color:#273449
    style Clients fill:#dcfce7,stroke:#239862,color:#14532d
    style Bridge fill:#deebff,stroke:#4176cf,color:#183f87
```

SDK 写入行为事件和对时观测，Bridge 管理设备并写入发送记录和录像。

## 设备

默认 mock 无硬件依赖。需要设备或完整测试时用 `.\.venv\Scripts\python -m pip install -e ".[devices]"`，也可按需选装 `lsl`、`serial` 或 `obs`。下面的参数附加在启动命令之后。SDK 的 driver 必须与服务匹配。纯录像使用 driver 为 `none`。

| 服务选项 | 观测含义 |
|---|---|
| `--driver mock` | 软件模拟结果 |
| `--driver loop` | 通过 pyserial 回环读回同一字节，结果为模拟 |
| `--driver lsl` | 就绪前创建不规则采样、单通道 int32 的 PsyGames / Markers 流，以会话 ID 为 source_id。推送时记录 LSL 时间。Bridge 等待最多 15 秒，确认有订阅者后才允许首个锚点。无订阅时报告 lsl_no_consumer |
| `--driver serial --serial-port COM5 --baud 115200` | 示例端口需换为实际端口。仅支持写一个研究码字节的 8N1 设备，码值 1–255。无自动补零、脉宽控制或硬件回执 |
| `--obs --obs-port 4455` | 允许请求录制。先启动 OBS 并配置窗口、应用音频和 WebSocket。密码通过环境变量 `PSY_OBS_PASSWORD` 传入。录制期间保持场景和手动录制状态不变 |

在 `output/<session_id>/` 写入 `bridge.json`、`markers.jsonl` 和启用时的 `gameplay.*`。SDK 文件可存放在独立目录。已存在的打标日志拒绝覆盖。中断时不要重放标记。软件返回不能证明 EEG 收码。

Bridge 每秒及结束时检查 OBS 录制状态。检测到暂停会中断会话并保留已录片段。短于轮询间隔的暂停可能漏检。录像归档时会检查文件非空，实际画面与声音请用实验场景单独确认。

安装设备依赖后运行 `.\.venv\Scripts\python -m unittest discover -s tests -v`。包含真实本机 LSL 收发和串口模拟回环，无需物理设备。对照方法见 [PsySpec](https://github.com/psygames-lab/psyspec/blob/main/README.zh-CN.md)。
