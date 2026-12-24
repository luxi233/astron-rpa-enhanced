# Open-Source Windows Picture-in-Picture (PiP) Virtual Desktop Host

Clean-room replacement for the missing Windows virtual desktop binaries referenced by
`engine/servers/astronverse-scheduler/src/astronverse/scheduler/core/executor/virtual_desk.py`.

## Components

1. **`virtual_engine.py`** — Loopback HTTP worker daemon implementing the exact `/is_alive`, `/run`, and `/kill` contract consumed by `WindowVirtualDeskSubprocessAdapter`.
2. **`src/child_session_host.cpp`** (`astron_pip_host.exe`) — Win32 host using Microsoft's documented `WTSEnableChildSessions`, `WTSGetChildSessionId`, `WTSQueryUserToken`, and `CreateProcessAsUserW` APIs to run `virtual_engine.py` inside an isolated Windows Child Session without taking over the user's physical mouse or keyboard.

## Build on Windows 10/11 Pro/Enterprise

```powershell
cd engine/native/win-virtual-desktop
cmake -B build -G "Visual Studio 17 2022" -A x64
cmake --build build --config Release
```

Place `build/Release/astron_pip_host.exe` and `virtual_engine.py` alongside `virtual_desktop/` (or set `ASTRON_PIP_HOST_PATH`).
