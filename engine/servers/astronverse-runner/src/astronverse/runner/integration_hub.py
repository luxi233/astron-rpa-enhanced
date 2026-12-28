"""Local API Key lifecycle governance, dynamic Flow-to-MCP tool registration, and Studio DevKit (Regex & Cookie tools)."""

from __future__ import annotations

import datetime as _dt
import hashlib
import hmac
import json
import re
import secrets
import uuid
from pathlib import Path
from typing import Any


class LocalApiKeyManager:
    """Issues once-only prefixed API keys stored exclusively as SHA-256 hashes with scopes, expiry, and code examples."""

    def __init__(self, store_path: Path | str) -> None:
        self.store_path = Path(store_path).expanduser().resolve()
        self.store_path.parent.mkdir(parents=True, exist_ok=True)

    def _load(self) -> dict[str, Any]:
        if not self.store_path.exists():
            return {"keys": {}}
        try:
            data = json.loads(self.store_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("keys"), dict):
                return data
        except Exception:
            pass
        return {"keys": {}}

    def _save(self, data: dict[str, Any]) -> None:
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        self.store_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    @staticmethod
    def _hash_token(raw_token: str) -> str:
        return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

    def create_key(
        self,
        name: str,
        scopes: list[str] | str | None = None,
        expires_in_days: int = 90,
    ) -> dict[str, Any]:
        nm = str(name or "").strip()
        if not nm:
            raise ValueError("API key name is required")
        if isinstance(scopes, str):
            scope_list = [s.strip() for s in scopes.split(",") if s.strip()]
        else:
            scope_list = [str(s).strip() for s in (scopes or ["flows:run", "flows:read"]) if str(s).strip()]

        key_id = f"ak_{uuid.uuid4().hex[:10]}"
        raw_token = f"astk_{secrets.token_urlsafe(24)}"
        prefix = raw_token[:12] + "..."
        now = _dt.datetime.now(_dt.timezone.utc)
        expires_at = (now + _dt.timedelta(days=max(1, int(expires_in_days)))).isoformat() if int(expires_in_days) > 0 else ""

        record = {
            "key_id": key_id,
            "name": nm,
            "prefix": prefix,
            "sha256": self._hash_token(raw_token),
            "scopes": scope_list,
            "created_at": now.isoformat(),
            "expires_at": expires_at,
            "revoked": False,
        }
        data = self._load()
        data["keys"][key_id] = record
        self._save(data)
        return {
            "ok": True,
            "key_id": key_id,
            "name": nm,
            "prefix": prefix,
            "api_key": raw_token,  # Returned ONCE on creation only
            "scopes": scope_list,
            "expires_at": expires_at,
        }

    def list_keys(self) -> list[dict[str, Any]]:
        data = self._load()
        out = []
        for rec in data["keys"].values():
            out.append({k: v for k, v in rec.items() if k != "sha256"})
        return out

    def revoke_key(self, key_id: str) -> dict[str, Any]:
        kid = str(key_id or "").strip()
        data = self._load()
        if kid not in data["keys"]:
            raise ValueError(f"API key not found: {kid}")
        data["keys"][kid]["revoked"] = True
        data["keys"][kid]["revoked_at"] = _dt.datetime.now(_dt.timezone.utc).isoformat()
        self._save(data)
        return {"ok": True, "key_id": kid, "revoked": True}

    def verify_key(self, raw_token: str, required_scope: str = "") -> dict[str, Any]:
        tok = str(raw_token or "").strip()
        if not tok:
            return {"ok": True, "valid": False, "reason": "empty_token"}
        digest = self._hash_token(tok)
        data = self._load()
        now = _dt.datetime.now(_dt.timezone.utc)
        for rec in data["keys"].values():
            if hmac.compare_digest(str(rec.get("sha256") or ""), digest):
                if rec.get("revoked"):
                    return {"ok": True, "valid": False, "reason": "revoked", "key_id": rec["key_id"]}
                exp = rec.get("expires_at")
                if exp:
                    try:
                        if _dt.datetime.fromisoformat(exp) < now:
                            return {"ok": True, "valid": False, "reason": "expired", "key_id": rec["key_id"]}
                    except Exception:
                        pass
                req_sc = str(required_scope or "").strip()
                scopes = list(rec.get("scopes") or [])
                if req_sc and "*" not in scopes and req_sc not in scopes:
                    return {"ok": True, "valid": False, "reason": f"missing_scope:{req_sc}", "key_id": rec["key_id"]}
                return {"ok": True, "valid": True, "key_id": rec["key_id"], "name": rec["name"], "scopes": scopes}
        return {"ok": True, "valid": False, "reason": "not_found"}

    @staticmethod
    def generate_call_examples(
        endpoint: str = "/local-api/v1/flows/run",
        method: str = "POST",
        base_url: str = "http://127.0.0.1:32742",
        sample_body: dict[str, Any] | None = None,
        token_placeholder: str = "astk_YOUR_API_KEY",
    ) -> dict[str, Any]:
        m = str(method or "POST").upper()
        url = f"{base_url.rstrip('/')}/{endpoint.lstrip('/')}"
        body = sample_body if isinstance(sample_body, dict) else {"flow_id": "demo_flow", "params": {}}
        body_json = json.dumps(body, ensure_ascii=False)
        curl_cmd = (
            f"curl -X {m} '{url}' \\\n"
            f"  -H 'Authorization: Bearer {token_placeholder}' \\\n"
            f"  -H 'Content-Type: application/json'"
        )
        if m in {"POST", "PUT", "PATCH"}:
            curl_cmd += f" \\\n  -d '{body_json}'"

        py_code = (
            "import requests\n\n"
            f"resp = requests.request(\n"
            f"    '{m}',\n"
            f"    '{url}',\n"
            f"    headers={{'Authorization': 'Bearer {token_placeholder}'}},\n"
            f"    json={json.dumps(body, ensure_ascii=False)},\n"
            f"    timeout=30,\n"
            f")\n"
            "print(resp.status_code, resp.json())"
        )
        js_code = (
            f"const resp = await fetch('{url}', {{\n"
            f"  method: '{m}',\n"
            f"  headers: {{ 'Authorization': 'Bearer {token_placeholder}', 'Content-Type': 'application/json' }},\n"
            + (f"  body: JSON.stringify({body_json}),\n" if m in {"POST", "PUT", "PATCH"} else "")
            + "});\nconsole.log(await resp.json());"
        )
        return {"ok": True, "url": url, "method": m, "curl": curl_cmd, "python": py_code, "javascript": js_code}


class DynamicMcpFlowRegistry:
    """Publishes local RPA flows as callable MCP tools with auto-generated input schemas and prompt descriptions."""

    def __init__(self, store_path: Path | str) -> None:
        self.store_path = Path(store_path).expanduser().resolve()
        self.store_path.parent.mkdir(parents=True, exist_ok=True)

    def _load(self) -> dict[str, Any]:
        if not self.store_path.exists():
            return {"tools": {}}
        try:
            data = json.loads(self.store_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("tools"), dict):
                return data
        except Exception:
            pass
        return {"tools": {}}

    def _save(self, data: dict[str, Any]) -> None:
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        self.store_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def register_flow_tool(
        self,
        flow_id: str,
        tool_name: str = "",
        description: str = "",
        input_params: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        fid = str(flow_id or "").strip()
        if not fid:
            raise ValueError("flow_id is required")
        slug = re.sub(r"[^a-zA-Z0-9_]+", "_", str(tool_name or fid).strip()).strip("_").lower()
        if not slug:
            slug = "custom_flow"
        final_name = slug if slug.startswith("astron_flow_") else f"astron_flow_{slug}"

        props: dict[str, Any] = {}
        required: list[str] = []
        for p in input_params or []:
            if isinstance(p, dict) and str(p.get("name") or "").strip():
                pname = str(p["name"]).strip()
                props[pname] = {
                    "type": str(p.get("type") or "string"),
                    "description": str(p.get("description") or f"Flow parameter {pname}"),
                }
                if p.get("required"):
                    required.append(pname)

        input_schema = {"type": "object", "properties": props, "required": required}
        desc = str(description or "").strip() or f"Execute registered AstronRPA local flow '{fid}'."
        prompt_guide = f"Tool `{final_name}` triggers RPA flow `{fid}`. Parameters: {', '.join(props.keys()) or 'none'}."

        entry = {
            "tool_name": final_name,
            "flow_id": fid,
            "description": desc,
            "inputSchema": input_schema,
            "prompt_guide": prompt_guide,
            "updated_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        }
        data = self._load()
        data["tools"][final_name] = entry
        self._save(data)
        return {"ok": True, "registration": entry}

    def list_tools(self) -> list[dict[str, Any]]:
        return list(self._load()["tools"].values())

    def unregister_tool(self, tool_name: str) -> dict[str, Any]:
        tn = str(tool_name or "").strip()
        data = self._load()
        existed = tn in data["tools"]
        data["tools"].pop(tn, None)
        self._save(data)
        return {"ok": True, "tool_name": tn, "deleted": existed}


class StudioDevKit:
    """Interactive developer utilities for Studio: Regex tester/replacer and multi-format Cookie converter/redactor."""

    @staticmethod
    def test_regex(
        pattern: str,
        text: str,
        flags: str = "",
        replacement: str | None = None,
    ) -> dict[str, Any]:
        flag_bits = 0
        fstr = str(flags or "").lower()
        if "i" in fstr:
            flag_bits |= re.IGNORECASE
        if "m" in fstr:
            flag_bits |= re.MULTILINE
        if "s" in fstr:
            flag_bits |= re.DOTALL

        try:
            compiled = re.compile(str(pattern or ""), flag_bits)
        except re.error as exc:
            return {"ok": False, "valid": False, "error": str(exc), "matches": [], "match_count": 0}

        src = str(text or "")
        matches = []
        for m in compiled.finditer(src):
            matches.append(
                {
                    "match": m.group(0),
                    "start": m.start(),
                    "end": m.end(),
                    "groups": list(m.groups()),
                    "groupdict": m.groupdict(),
                }
            )
        replaced = compiled.sub(str(replacement), src) if replacement is not None else None
        return {
            "ok": True,
            "valid": True,
            "pattern": pattern,
            "match_count": len(matches),
            "matches": matches,
            "replaced_text": replaced,
        }

    @staticmethod
    def convert_cookies(
        raw_cookies: str | list[dict[str, Any]],
        input_format: str = "auto",
        output_format: str = "json",
        redact_values: bool = False,
        default_domain: str = "example.com",
    ) -> dict[str, Any]:
        items: list[dict[str, Any]] = []
        infmt = str(input_format or "auto").strip().lower()

        if isinstance(raw_cookies, list):
            for c in raw_cookies:
                if isinstance(c, dict) and c.get("name"):
                    items.append(
                        {
                            "name": str(c["name"]),
                            "value": str(c.get("value", "")),
                            "domain": str(c.get("domain") or default_domain),
                            "path": str(c.get("path") or "/"),
                            "secure": bool(c.get("secure", False)),
                            "expires": int(c.get("expires", 0) or 0),
                        }
                    )
        else:
            src = str(raw_cookies or "").strip()
            if infmt == "auto":
                if src.startswith("[") or src.startswith("{"):
                    infmt = "json"
                elif "\t" in src or src.startswith("# Netscape"):
                    infmt = "netscape"
                else:
                    infmt = "header"

            if infmt == "json":
                parsed = json.loads(src) if src else []
                if isinstance(parsed, dict):
                    for k, v in parsed.items():
                        items.append({"name": str(k), "value": str(v), "domain": default_domain, "path": "/", "secure": False, "expires": 0})
                elif isinstance(parsed, list):
                    for c in parsed:
                        if isinstance(c, dict) and c.get("name"):
                            items.append(
                                {
                                    "name": str(c["name"]),
                                    "value": str(c.get("value", "")),
                                    "domain": str(c.get("domain") or default_domain),
                                    "path": str(c.get("path") or "/"),
                                    "secure": bool(c.get("secure", False)),
                                    "expires": int(c.get("expires", 0) or 0),
                                }
                            )
            elif infmt == "netscape":
                for line in src.splitlines():
                    ln = line.strip()
                    if not ln or ln.startswith("#"):
                        continue
                    cols = ln.split("\t")
                    if len(cols) >= 7:
                        items.append(
                            {
                                "domain": cols[0],
                                "path": cols[2],
                                "secure": cols[3].upper() == "TRUE",
                                "expires": int(cols[4]) if cols[4].isdigit() else 0,
                                "name": cols[5],
                                "value": cols[6],
                            }
                        )
            else:
                cleaned = re.sub(r"^cookie\s*:\s*", "", src, flags=re.I)
                for part in cleaned.split(";"):
                    if "=" in part:
                        k, v = part.split("=", 1)
                        if k.strip():
                            items.append(
                                {
                                    "name": k.strip(),
                                    "value": v.strip(),
                                    "domain": default_domain,
                                    "path": "/",
                                    "secure": False,
                                    "expires": 0,
                                }
                            )

        if redact_values:
            for item in items:
                val = item["value"]
                item["value"] = f"{val[:2]}***{val[-2:]}" if len(val) > 6 else "***"

        outfmt = str(output_format or "json").strip().lower()
        if outfmt == "header":
            output: Any = "; ".join(f"{c['name']}={c['value']}" for c in items)
        elif outfmt == "netscape":
            lines = ["# Netscape HTTP Cookie File"]
            for c in items:
                inc_sub = "TRUE" if str(c["domain"]).startswith(".") else "FALSE"
                sec = "TRUE" if c.get("secure") else "FALSE"
                lines.append(f"{c['domain']}\t{inc_sub}\t{c['path']}\t{sec}\t{c.get('expires', 0)}\t{c['name']}\t{c['value']}")
            output = "\n".join(lines)
        else:
            output = items

        return {
            "ok": True,
            "input_format": infmt,
            "output_format": outfmt,
            "cookie_count": len(items),
            "cookies": items,
            "output": output,
        }
