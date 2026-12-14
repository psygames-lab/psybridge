<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/psygames-lab/.github/main/profile/assets/marks/dark/psybridge.png">
    <img align="absmiddle" src="https://raw.githubusercontent.com/psygames-lab/.github/main/profile/assets/marks/psybridge.png?v=2" width="56" height="56" alt="">
  </picture>
  PsyBridge
</h1>

[简体中文](README.zh-CN.md) · [Website](https://psygames-lab.github.io/) · [PsyGames Lab](https://github.com/psygames-lab)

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

The diagram follows one accepted marker request. The SDK samples the clocks at the start, every five seconds and at the end of the session.

![The SDK pairs, opens a session, exchanges clock readings, requests a marker and closes the session. PsyBridge replies at each step and keeps its own logs.](docs/assets/session.png)

`marker.accepted` means the request entered the queue. `marker.result` reports the driver outcome. Check the EEG recording for receipt. A rejected request returns `marker.rejected` instead. The SDK never retries automatically.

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
