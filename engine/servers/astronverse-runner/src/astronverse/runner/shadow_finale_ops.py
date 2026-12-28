"""ShadowBot Phase 10 finale ops:
- Custom URL Scheme deep-link launcher (astronrpa://run?...) with HMAC + flow whitelist SecurityGate
- Execution Ring-Buffer Video Recorder (saves animated .gif failure replay of the last N frames)
"""

from __future__ import annotations

import collections
import hashlib
import hmac
import json
import secrets
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any


class UrlProtocolSecurityGate:
    """Parse, sign, verify, and register ``astronrpa://`` custom URL scheme deep links safely."""

    SCHEME = "astronrpa"

    def __init__(self, secret_key: str = "", allowed_flows: list[str] | None = None):
        self.secret_key = secret_key.strip() or secrets.token_hex(16)
        self.allowed_flows: set[str] = {str(f).strip() for f in (allowed_flows or []) if str(f).strip()}

    def _sign(self, action: str, flow_id: str, params_json: str, ts: str) -> str:
        msg = f"{action}|{flow_id}|{params_json}|{ts}".encode("utf-8")
        return hmac.new(self.secret_key.encode("utf-8"), msg, hashlib.sha256).hexdigest()[:32]

    def build_signed_link(
        self,
        flow_id: str,
        params: dict[str, Any] | None = None,
        action: str = "run",
        timestamp: int | None = None,
    ) -> str:
        fid = str(flow_id or "").strip()
        if not fid:
            raise ValueError("flow_id is required")
        act = str(action or "run").strip().lower()
        pjson = json.dumps(dict(params or {}), ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        ts = str(int(timestamp if timestamp is not None else time.time()))
        sig = self._sign(act, fid, pjson, ts)
        qs = urllib.parse.urlencode({"flow_id": fid, "params": pjson, "ts": ts, "sig": sig})
        return f"{self.SCHEME}://{act}?{qs}"

    def verify_and_parse(
        self,
        url: str,
        require_signature: bool = True,
        max_age_seconds: int = 300,
        now: float | None = None,
    ) -> dict[str, Any]:
        parsed = urllib.parse.urlparse(str(url or "").strip())
        if parsed.scheme.lower() != self.SCHEME:
            return {"allowed": False, "reason": f"invalid_scheme:{parsed.scheme}"}
        action = (parsed.netloc or parsed.path.lstrip("/")).strip().lower()
        if action not in {"run", "open", "status"}:
            return {"allowed": False, "reason": f"unsupported_action:{action}"}

        q = urllib.parse.parse_qs(parsed.query)
        flow_id = (q.get("flow_id") or [""])[0].strip()
        if not flow_id:
            return {"allowed": False, "reason": "missing_flow_id"}
        if self.allowed_flows and flow_id not in self.allowed_flows:
            return {"allowed": False, "reason": f"flow_not_whitelisted:{flow_id}"}

        raw_params = (q.get("params") or ["{}"])[0]
        try:
            params = json.loads(raw_params) if raw_params else {}
        except Exception:
            return {"allowed": False, "reason": "invalid_params_json"}

        if require_signature:
            ts_str = (q.get("ts") or [""])[0].strip()
            sig = (q.get("sig") or [""])[0].strip()
            if not ts_str or not sig:
                return {"allowed": False, "reason": "missing_signature"}
            cur_ts = float(now) if now is not None else time.time()
            try:
                if abs(cur_ts - float(ts_str)) > float(max_age_seconds):
                    return {"allowed": False, "reason": "signature_expired"}
            except ValueError:
                return {"allowed": False, "reason": "invalid_timestamp"}
            expected = self._sign(action, flow_id, raw_params, ts_str)
            if not hmac.compare_digest(sig, expected):
                return {"allowed": False, "reason": "signature_mismatch"}

        return {
            "allowed": True,
            "action": action,
            "flow_id": flow_id,
            "params": params,
        }

    @classmethod
    def render_windows_reg_script(cls, executable_path: str) -> str:
        escaped = str(executable_path).replace("\\", "\\\\")
        return (
            "Windows Registry Editor Version 5.00\n\n"
            f"[HKEY_CURRENT_USER\\Software\\Classes\\{cls.SCHEME}]\n"
            '@="URL:AstronRPA Protocol"\n'
            '"URL Protocol"=""\n\n'
            f"[HKEY_CURRENT_USER\\Software\\Classes\\{cls.SCHEME}\\shell\\open\\command]\n"
            f'@="\\"{escaped}\\" --open-url \\"%1\\""\n'
        )


class ExecutionVideoRecorder:
    """In-memory ring-buffer frame recorder exporting animated GIF replays on execution failure."""

    def __init__(self, max_frames: int = 30):
        self._lock = threading.Lock()
        self._max_frames = max(2, int(max_frames))
        self._buffers: dict[str, collections.deque[tuple[float, bytes]]] = {}

    def push_frame_file(self, execution_id: str, image_path: Path | str, timestamp: float | None = None) -> dict[str, Any]:
        p = Path(image_path).expanduser().resolve()
        if not p.is_file():
            raise FileNotFoundError(f"Frame image not found: {p}")
        return self.push_frame_bytes(execution_id=execution_id, image_bytes=p.read_bytes(), timestamp=timestamp)

    def push_frame_bytes(self, execution_id: str, image_bytes: bytes, timestamp: float | None = None) -> dict[str, Any]:
        eid = str(execution_id or "default").strip()
        ts = float(timestamp) if timestamp is not None else time.time()
        with self._lock:
            dq = self._buffers.setdefault(eid, collections.deque(maxlen=self._max_frames))
            dq.append((ts, bytes(image_bytes)))
            count = len(dq)
        return {"ok": True, "execution_id": eid, "buffered_frames": count, "max_frames": self._max_frames}

    def export_replay_gif(
        self,
        execution_id: str,
        output_path: Path | str,
        frame_duration_ms: int = 400,
        max_width: int = 960,
    ) -> dict[str, Any]:
        """Encode buffered frames into an animated GIF replay for post-mortem failure debugging."""
        import io
        from PIL import Image

        eid = str(execution_id or "default").strip()
        with self._lock:
            frames_raw = list(self._buffers.get(eid, []))
        if not frames_raw:
            return {"ok": False, "execution_id": eid, "frame_count": 0, "reason": "no_frames_buffered"}

        pil_frames: list[Image.Image] = []
        for _ts, blob in frames_raw:
            with Image.open(io.BytesIO(blob)) as im:
                rgb = im.convert("RGB")
                if max_width > 0 and rgb.width > max_width:
                    scale = max_width / float(rgb.width)
                    rgb = rgb.resize((max_width, max(1, int(round(rgb.height * scale)))))
                pil_frames.append(rgb.copy())

        out = Path(output_path).expanduser().resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        pil_frames[0].save(
            str(out),
            save_all=True,
            append_images=pil_frames[1:],
            duration=max(50, int(frame_duration_ms)),
            loop=0,
            optimize=True,
        )
        return {
            "ok": True,
            "execution_id": eid,
            "frame_count": len(pil_frames),
            "output_path": str(out),
            "size_bytes": out.stat().st_size,
        }
