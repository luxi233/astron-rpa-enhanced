"""Programmable Serial/Network USB-Hub port switcher (U-Key bank automation) & Business ROI Metrics."""

from __future__ import annotations

import os
import socket
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from astronverse.actionlib.atomic import atomicMg


def _default_roi_db() -> Path:
    env_p = os.environ.get("ASTRON_ROI_DB", "").strip()
    if env_p:
        return Path(env_p).expanduser().resolve()
    return Path.home() / ".astron-rpa" / "business_roi.sqlite3"


class UsbHubExt:
    """Control programmable local (RS-232 COM) or network (TCP) multi-port USB Hubs for banking U-Keys."""

    @staticmethod
    def build_port_frame(port_num: int, enable: bool) -> bytes:
        p = int(port_num)
        if not (1 <= p <= 64):
            raise ValueError("port_num must be in 1..64")
        state = "ON" if enable else "OFF"
        return f"USB_PORT {p:02d} {state}\r\n".encode("ascii")

    @staticmethod
    @atomicMg.atomic(
        "UsbHubExt",
        inputList=[
            atomicMg.param("port_num", types="Int"),
            atomicMg.param("enable", types="Bool", required=False),
            atomicMg.param("transport", types="Str", required=False),
            atomicMg.param("target", types="Str", required=False),
            atomicMg.param("tcp_port", types="Int", required=False),
            atomicMg.param("baudrate", types="Int", required=False),
            atomicMg.param("dry_run", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("switch_result", types="Dict")],
    )
    def switch_usb_port(
        port_num: int,
        enable: bool = True,
        transport: str = "serial",
        target: str = "COM3",
        tcp_port: int = 5000,
        baudrate: int = 9600,
        dry_run: bool = False,
        _send_fn: Callable[[bytes], bytes] | None = None,
    ) -> dict[str, Any]:
        """Switch a programmable USB-Hub port ON/OFF over local serial COM or network TCP."""
        frame = UsbHubExt.build_port_frame(port_num, bool(enable))
        tr = str(transport or "serial").strip().lower()
        response_hex = ""

        if not dry_run:
            if _send_fn is not None:
                resp = _send_fn(frame)
                response_hex = resp.hex() if isinstance(resp, (bytes, bytearray)) else ""
            elif tr == "network":
                with socket.create_connection((str(target), int(tcp_port)), timeout=5.0) as sock:
                    sock.sendall(frame)
                    sock.settimeout(1.5)
                    try:
                        response_hex = sock.recv(256).hex()
                    except socket.timeout:
                        response_hex = ""
            else:
                import serial  # type: ignore[import-not-found]

                with serial.Serial(port=str(target), baudrate=int(baudrate), timeout=2.0) as ser:
                    ser.write(frame)
                    response_hex = ser.read(128).hex()

        return {
            "ok": True,
            "dry_run": bool(dry_run),
            "transport": tr,
            "target": str(target),
            "port_num": int(port_num),
            "enabled": bool(enable),
            "command_ascii": frame.decode("ascii").strip(),
            "response_hex": response_hex,
        }


class BusinessRoiStore:
    """SQLite-backed enterprise RPA business order volume & ROI savings tracker."""

    def __init__(self, db_path: Path | str | None = None):
        self.db_path = Path(db_path).resolve() if db_path else _default_roi_db()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS business_orders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    flow_id TEXT NOT NULL,
                    label TEXT NOT NULL DEFAULT '',
                    order_count INTEGER NOT NULL,
                    manual_minutes_per_order REAL NOT NULL,
                    recorded_at REAL NOT NULL
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def record(
        self,
        flow_id: str,
        order_count: int = 1,
        manual_minutes_per_order: float = 5.0,
        label: str = "",
    ) -> dict[str, Any]:
        fid = str(flow_id or "default_flow").strip()
        cnt = max(1, int(order_count))
        mins = max(0.0, float(manual_minutes_per_order))
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO business_orders (flow_id, label, order_count, manual_minutes_per_order, recorded_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (fid, str(label or ""), cnt, mins, now),
            )
        return {
            "ok": True,
            "flow_id": fid,
            "order_count": cnt,
            "saved_minutes": round(cnt * mins, 2),
            "recorded_at": now,
        }

    def summary(self, flow_id: str = "", hourly_wage_cny: float = 60.0) -> dict[str, Any]:
        with self._connect() as conn:
            if flow_id.strip():
                rows = conn.execute(
                    "SELECT flow_id, SUM(order_count) AS total_orders, SUM(order_count * manual_minutes_per_order) AS total_mins "
                    "FROM business_orders WHERE flow_id = ? GROUP BY flow_id",
                    (flow_id.strip(),),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT flow_id, SUM(order_count) AS total_orders, SUM(order_count * manual_minutes_per_order) AS total_mins "
                    "FROM business_orders GROUP BY flow_id ORDER BY total_orders DESC"
                ).fetchall()

        per_flow: list[dict[str, Any]] = []
        grand_orders = 0
        grand_mins = 0.0
        for r in rows:
            ords = int(r["total_orders"] or 0)
            mins = float(r["total_mins"] or 0.0)
            hrs = round(mins / 60.0, 2)
            grand_orders += ords
            grand_mins += mins
            per_flow.append({
                "flow_id": str(r["flow_id"]),
                "total_orders": ords,
                "saved_hours": hrs,
                "saved_person_days": round(hrs / 8.0, 2),
                "estimated_savings_cny": round(hrs * float(hourly_wage_cny), 2),
            })

        total_hours = round(grand_mins / 60.0, 2)
        return {
            "ok": True,
            "total_orders": grand_orders,
            "saved_hours": total_hours,
            "saved_person_days": round(total_hours / 8.0, 2),
            "estimated_savings_cny": round(total_hours * float(hourly_wage_cny), 2),
            "flows": per_flow,
        }


class BusinessMetricsExt:
    """Atomic instructions for recording business order counts and querying RPA ROI savings."""

    @staticmethod
    @atomicMg.atomic(
        "BusinessMetricsExt",
        inputList=[
            atomicMg.param("flow_id", types="Str"),
            atomicMg.param("order_count", types="Int", required=False),
            atomicMg.param("manual_minutes_per_order", types="Float", required=False),
            atomicMg.param("label", types="Str", required=False),
            atomicMg.param("db_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("record_result", types="Dict")],
    )
    def record_business_order(
        flow_id: str,
        order_count: int = 1,
        manual_minutes_per_order: float = 5.0,
        label: str = "",
        db_path: str = "",
    ) -> dict[str, Any]:
        """Record processed business order volume (invoices/orders/tickets) for enterprise ROI reporting."""
        return BusinessRoiStore(db_path=db_path or None).record(
            flow_id=flow_id,
            order_count=order_count,
            manual_minutes_per_order=manual_minutes_per_order,
            label=label,
        )

    @staticmethod
    @atomicMg.atomic(
        "BusinessMetricsExt",
        inputList=[
            atomicMg.param("flow_id", types="Str", required=False),
            atomicMg.param("hourly_wage_cny", types="Float", required=False),
            atomicMg.param("db_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("roi_summary", types="Dict")],
    )
    def get_roi_summary(flow_id: str = "", hourly_wage_cny: float = 60.0, db_path: str = "") -> dict[str, Any]:
        """Aggregate total processed orders, saved hours/person-days, and estimated ROI savings."""
        return BusinessRoiStore(db_path=db_path or None).summary(flow_id=flow_id, hourly_wage_cny=hourly_wage_cny)
