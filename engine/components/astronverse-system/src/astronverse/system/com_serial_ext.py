"""Generic COM/ActiveX dynamic invocation bridge and Industrial Serial Port (COM/RS-232) atomics."""

from __future__ import annotations

import sys
from collections.abc import Callable
from typing import Any

from astronverse.actionlib.atomic import atomicMg


class ComSerialExt:
    """Dynamic Windows COM/OLE automation bridge and RS-232/USB-COM serial port I/O."""

    @staticmethod
    @atomicMg.atomic(
        "ComSerialExt",
        inputList=[
            atomicMg.param("prog_id", types="Str"),
            atomicMg.param("member_name", types="Str"),
            atomicMg.param("mode", types="Str", required=False),
            atomicMg.param("args", types="List", required=False),
            atomicMg.param("value", types="Any", required=False),
            atomicMg.param("attach_active", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("com_result", types="Dict")],
    )
    def com_invoke(
        prog_id: str,
        member_name: str,
        mode: str = "call",
        args: list[Any] | None = None,
        value: Any = None,
        attach_active: bool = False,
        _com_factory: Callable[[str, bool], Any] | None = None,
    ) -> dict[str, Any]:
        """Dynamically instantiate/attach a Windows COM/ActiveX ProgID and call a method or get/set a property."""
        pid = str(prog_id or "").strip()
        member = str(member_name or "").strip()
        if not pid or not member:
            raise ValueError("prog_id and member_name are required")

        if _com_factory is not None:
            obj = _com_factory(pid, bool(attach_active))
        else:
            if sys.platform != "win32":
                raise RuntimeError("Windows COM automation requires a Windows environment with pywin32 installed.")
            import win32com.client  # type: ignore[import-not-found]

            obj = win32com.client.GetActiveObject(pid) if attach_active else win32com.client.Dispatch(pid)

        act = str(mode or "call").strip().lower()
        if act == "get":
            res = getattr(obj, member)
        elif act == "set":
            setattr(obj, member, value)
            res = value
        elif act == "call":
            fn = getattr(obj, member)
            res = fn(*list(args or []))
        else:
            raise ValueError(f"Unsupported COM invoke mode: {mode} (use call|get|set)")

        return {
            "ok": True,
            "prog_id": pid,
            "member": member,
            "mode": act,
            "result": res,
        }

    @staticmethod
    @atomicMg.atomic(
        "ComSerialExt",
        inputList=[],
        outputList=[atomicMg.param("ports", types="List")],
    )
    def list_serial_ports(
        _port_lister: Callable[[], list[dict[str, Any]]] | None = None,
    ) -> list[dict[str, Any]]:
        """Enumerate available RS-232 / USB-COM serial ports on the machine."""
        if _port_lister is not None:
            return list(_port_lister())
        try:
            import serial.tools.list_ports as lp  # type: ignore[import-not-found]

            return [
                {
                    "device": p.device,
                    "description": p.description,
                    "hwid": p.hwid,
                }
                for p in lp.comports()
            ]
        except ImportError:
            return []

    @staticmethod
    @atomicMg.atomic(
        "ComSerialExt",
        inputList=[
            atomicMg.param("port", types="Str"),
            atomicMg.param("payload", types="Str", required=False),
            atomicMg.param("baudrate", types="Int", required=False),
            atomicMg.param("timeout", types="Float", required=False),
            atomicMg.param("read_bytes", types="Int", required=False),
            atomicMg.param("encoding", types="Str", required=False),
            atomicMg.param("hex_mode", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("serial_result", types="Dict")],
    )
    def serial_exchange(
        port: str,
        payload: str = "",
        baudrate: int = 9600,
        timeout: float = 2.0,
        read_bytes: int = 256,
        encoding: str = "utf-8",
        hex_mode: bool = False,
        _serial_factory: Callable[..., Any] | None = None,
    ) -> dict[str, Any]:
        """Write an optional command and read a response from an RS-232 / USB-COM device (scanner, scale, PLC)."""
        p = str(port or "").strip()
        if not p:
            raise ValueError("port is required (e.g. COM3 or /dev/ttyUSB0)")

        if _serial_factory is not None:
            ser = _serial_factory(port=p, baudrate=int(baudrate), timeout=float(timeout))
        else:
            try:
                import serial  # type: ignore[import-not-found]
            except ImportError as exc:
                raise RuntimeError("串口通信需要安装 pyserial (`pip install pyserial`)。") from exc
            ser = serial.Serial(port=p, baudrate=int(baudrate), timeout=float(timeout))

        written = 0
        raw_out = b""
        try:
            if payload:
                tx_bytes = bytes.fromhex(payload.replace(" ", "")) if hex_mode else payload.encode(encoding)
                written = int(ser.write(tx_bytes) or len(tx_bytes))
            if int(read_bytes) > 0:
                raw_out = bytes(ser.read(int(read_bytes)) or b"")
        finally:
            if hasattr(ser, "close"):
                ser.close()

        return {
            "ok": True,
            "port": p,
            "baudrate": int(baudrate),
            "bytes_written": written,
            "bytes_read": len(raw_out),
            "hex": raw_out.hex(),
            "text": raw_out.decode(encoding, errors="replace"),
        }
