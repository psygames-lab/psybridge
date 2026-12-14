# PsyBridge

[简体中文](README.zh-CN.md) · [PsyGames Lab](https://github.com/psygames-lab)

Connect an experiment to LSL, a serial device or OBS Studio. PsyBridge runs on the experiment computer and handles one active device session at a time.

## Start a local service

Use Python 3.11 or later. From the repository root, run these commands in PowerShell. On macOS and Linux, use `.venv/bin/python` in place of `.\.venv\Scripts\python`.

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e .
.\.venv\Scripts\python -m psybridge --output ./output
```

The default `mock` driver needs no equipment. Copy the pairing code into the [PsyWeb demo](https://github.com/psygames-lab/psyweb) or the [PsyGodot calibration scene](https://github.com/psygames-lab/psygodot#calibration). Select the matching driver. If you set `PSY_TOKEN` in the process environment, the service uses that value and keeps it out of the console.

The default endpoint is `ws://127.0.0.1:18761/v1`. The browser origin must match `http://127.0.0.1:8000` exactly. Set `--origin` for another local origin. Native clients can omit the Origin header.

## How a session works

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

The SDK writes the events and clock observations. PsyBridge writes `bridge.json`, `markers.jsonl` and any `gameplay.*` recording under `output/<session_id>/`. You can keep the two folders separate. The service refuses to overwrite a marker log.

Wait for the client to finish closing the session before starting another run or pressing Ctrl+C. After an interruption, keep both sets of files and start a new session. Replaying markers would give them the wrong acquisition time.

## Devices

Install all optional drivers with `.\.venv\Scripts\python -m pip install -e ".[devices]"` or select an individual extra such as `.[lsl]`, `.[serial]` or `.[obs]`. Append these options to the service command.

| Option | Behavior |
|---|---|
| `--driver mock` | Simulates the output and records each result. |
| `--driver loop` | Writes and reads back one byte through a pyserial software loop. |
| `--driver lsl` | Publishes a single-channel, irregular-rate int32 stream named `PsyGames` of type `Markers`. The session ID is the `source_id`. Connect a receiver within 15 seconds or startup fails with `lsl_no_consumer`. Each result includes the LSL timestamp. |
| `--driver serial --serial-port COM5 --baud 115200` | Substitute your port. The device must accept one byte per marker (1–255, 8N1). The driver does not issue a reset byte, set pulse width or wait for a hardware acknowledgment. |
| `--obs --obs-port 4455` | Allow an SDK to request recording. Start OBS, configure window and audio sources, enable its WebSocket server and set `PSY_OBS_PASSWORD` in the Bridge environment. For recording alone, select `none` in the SDK. |

Leave the OBS scene and recording controls unchanged during the task. Bridge checks OBS once per second and at close. A detected pause interrupts the session and preserves the partial recording. A shorter pause can escape detection. Archiving checks for a nonempty file. Verify the actual picture and sound separately.

## Verification

Run `.\.venv\Scripts\python -m unittest discover -s tests -v` with the device extras installed. Tests include a local LSL receiver and a serial software loop. Use [PsySpec](https://github.com/psygames-lab/psyspec#check-a-session) to compare SDK and Bridge files. Only the acquisition system can establish which markers reached the EEG recording.
