"""Flow runtime parameter cache/presets and Studio favorites & Copilot Prompt presets store."""

from __future__ import annotations

import datetime as _dt
import json
import re
import uuid
from pathlib import Path
from typing import Any

_SENSITIVE_KEY_RE = re.compile(r"(password|passwd|pwd|secret|token|api[_-]?key|private[_-]?key|credential)", re.I)


def _strip_sensitive_params(params: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    clean: dict[str, Any] = {}
    excluded: list[str] = []
    for k, v in (params or {}).items():
        if _SENSITIVE_KEY_RE.search(str(k)):
            excluded.append(str(k))
        else:
            clean[str(k)] = v
    return clean, excluded


class FlowParameterCacheStore:
    """Remembers last-used flow parameters (auto-stripping secrets), named parameter presets, and run parameter history."""

    def __init__(self, store_path: Path | str) -> None:
        self.store_path = Path(store_path).expanduser().resolve()
        self.store_path.parent.mkdir(parents=True, exist_ok=True)

    def _load(self) -> dict[str, Any]:
        if not self.store_path.exists():
            return {"flows": {}}
        try:
            data = json.loads(self.store_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("flows"), dict):
                return data
        except Exception:
            pass
        return {"flows": {}}

    def _save(self, data: dict[str, Any]) -> None:
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        self.store_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def save_last_params(self, flow_id: str, params: dict[str, Any], remember: bool = True) -> dict[str, Any]:
        fid = str(flow_id or "").strip()
        if not fid:
            raise ValueError("flow_id is required")
        clean_params, excluded = _strip_sensitive_params(params if isinstance(params, dict) else {})
        now = _dt.datetime.now(_dt.timezone.utc).isoformat()
        data = self._load()
        bucket = data["flows"].setdefault(fid, {"remember": True, "last_params": {}, "presets": {}, "history": []})
        bucket["remember"] = bool(remember)
        if remember:
            bucket["last_params"] = clean_params
            bucket["updated_at"] = now
        bucket["history"].append({"ts": now, "params": clean_params})
        if len(bucket["history"]) > 30:
            bucket["history"] = bucket["history"][-30:]
        self._save(data)
        return {
            "ok": True,
            "flow_id": fid,
            "remember": bool(remember),
            "saved_params": clean_params,
            "excluded_sensitive_keys": excluded,
            "history_count": len(bucket["history"]),
        }

    def get_last_params(self, flow_id: str) -> dict[str, Any]:
        fid = str(flow_id or "").strip()
        data = self._load()
        bucket = data["flows"].get(fid)
        if not bucket:
            return {"ok": True, "flow_id": fid, "remember": True, "last_params": {}, "presets": [], "history": []}
        return {
            "ok": True,
            "flow_id": fid,
            "remember": bool(bucket.get("remember", True)),
            "last_params": bucket.get("last_params") or {},
            "presets": list((bucket.get("presets") or {}).values()),
            "history": list(reversed((bucket.get("history") or [])[-20:])),
        }

    def save_preset(self, flow_id: str, preset_name: str, params: dict[str, Any]) -> dict[str, Any]:
        fid = str(flow_id or "").strip()
        pname = str(preset_name or "").strip()
        if not fid or not pname:
            raise ValueError("flow_id and preset_name are required")
        clean_params, excluded = _strip_sensitive_params(params if isinstance(params, dict) else {})
        data = self._load()
        bucket = data["flows"].setdefault(fid, {"remember": True, "last_params": {}, "presets": {}, "history": []})
        preset = {
            "name": pname,
            "params": clean_params,
            "updated_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        }
        bucket["presets"][pname] = preset
        self._save(data)
        return {"ok": True, "flow_id": fid, "preset": preset, "excluded_sensitive_keys": excluded}

    def list_presets(self, flow_id: str) -> list[dict[str, Any]]:
        fid = str(flow_id or "").strip()
        data = self._load()
        bucket = data["flows"].get(fid) or {}
        return list((bucket.get("presets") or {}).values())

    def delete_preset(self, flow_id: str, preset_name: str) -> dict[str, Any]:
        fid = str(flow_id or "").strip()
        pname = str(preset_name or "").strip()
        data = self._load()
        bucket = data["flows"].get(fid)
        deleted = False
        if bucket and pname in (bucket.get("presets") or {}):
            bucket["presets"].pop(pname, None)
            deleted = True
            self._save(data)
        return {"ok": True, "flow_id": fid, "preset_name": pname, "deleted": deleted}


class _SafeDict(dict):
    def __missing__(self, missing_key: str) -> str:
        return "{" + missing_key + "}"


class StudioFavoritesPresetsStore:
    """Manages personal favorite atomic commands and reusable AI Copilot Prompt presets."""

    def __init__(self, store_path: Path | str) -> None:
        self.store_path = Path(store_path).expanduser().resolve()
        self.store_path.parent.mkdir(parents=True, exist_ok=True)

    def _load(self) -> dict[str, Any]:
        if not self.store_path.exists():
            return {"favorites": {}, "prompt_presets": {}}
        try:
            data = json.loads(self.store_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("favorites", {})
                data.setdefault("prompt_presets", {})
                return data
        except Exception:
            pass
        return {"favorites": {}, "prompt_presets": {}}

    def _save(self, data: dict[str, Any]) -> None:
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        self.store_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def toggle_favorite(self, atomic_key: str, label: str = "", group: str = "常用") -> dict[str, Any]:
        ak = str(atomic_key or "").strip()
        if not ak:
            raise ValueError("atomic_key is required")
        data = self._load()
        if ak in data["favorites"]:
            data["favorites"].pop(ak, None)
            self._save(data)
            return {"ok": True, "atomic_key": ak, "favorited": False, "count": len(data["favorites"])}
        item = {
            "atomic_key": ak,
            "label": str(label or ak).strip(),
            "group": str(group or "常用").strip(),
            "added_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        }
        data["favorites"][ak] = item
        self._save(data)
        return {"ok": True, "atomic_key": ak, "favorited": True, "item": item, "count": len(data["favorites"])}

    def list_favorites(self, group: str = "") -> list[dict[str, Any]]:
        data = self._load()
        grp = str(group or "").strip()
        items = list(data["favorites"].values())
        if grp:
            items = [x for x in items if str(x.get("group") or "") == grp]
        return items

    def upsert_prompt_preset(
        self,
        title: str,
        prompt_template: str,
        category: str = "general",
        tags: list[str] | str | None = None,
        preset_id: str = "",
    ) -> dict[str, Any]:
        ttl = str(title or "").strip()
        tpl = str(prompt_template or "").strip()
        if not ttl or not tpl:
            raise ValueError("title and prompt_template are required")
        if isinstance(tags, str):
            tag_list = [t.strip() for t in tags.split(",") if t.strip()]
        else:
            tag_list = [str(t).strip() for t in (tags or []) if str(t).strip()]
        pid = str(preset_id or "").strip() or f"prm_{uuid.uuid4().hex[:8]}"
        entry = {
            "preset_id": pid,
            "title": ttl,
            "prompt_template": tpl,
            "category": str(category or "general").strip(),
            "tags": tag_list,
            "updated_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        }
        data = self._load()
        data["prompt_presets"][pid] = entry
        self._save(data)
        return {"ok": True, "preset": entry}

    def list_prompt_presets(self, category: str = "", keyword: str = "") -> list[dict[str, Any]]:
        data = self._load()
        cat = str(category or "").strip().lower()
        kw = str(keyword or "").strip().lower()
        out = []
        for item in data["prompt_presets"].values():
            if cat and str(item.get("category") or "").lower() != cat:
                continue
            if kw:
                hay = f"{item.get('title', '')} {item.get('prompt_template', '')} {' '.join(item.get('tags') or [])}".lower()
                if kw not in hay:
                    continue
            out.append(item)
        return out

    def render_prompt_preset(self, preset_id: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        pid = str(preset_id or "").strip()
        data = self._load()
        item = data["prompt_presets"].get(pid)
        if not item:
            raise ValueError(f"Prompt preset not found: {pid}")
        rendered = str(item["prompt_template"]).format_map(_SafeDict(variables or {}))
        return {"ok": True, "preset_id": pid, "title": item["title"], "rendered": rendered}
