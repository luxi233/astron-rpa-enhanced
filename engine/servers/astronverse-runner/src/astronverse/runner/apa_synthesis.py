"""APA (API Process Automation) synthesis engine — clean-room HAR-to-API workflow generator.

Analyzes recorded HTTP Archive (HAR 1.2) traffic or structured HTTP captures, tags every
extracted parameter with explicit provenance (``captured`` / ``user-input`` / ``unknown``),
detects authentication patterns, scaffolds runnable Python API automation flows (zero UI
clicking), and validates replay contracts against captured baselines.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

STATIC_EXTENSIONS = frozenset(
    {
        ".js",
        ".mjs",
        ".css",
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".svg",
        ".webp",
        ".ico",
        ".woff",
        ".woff2",
        ".ttf",
        ".eot",
        ".map",
        ".mp4",
        ".webm",
        ".mp3",
    }
)

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)
INT_ID_RE = re.compile(r"^\d{2,}$")
SENSITIVE_HEADER_KEYS = frozenset(
    {
        "authorization",
        "cookie",
        "x-api-key",
        "api-key",
        "x-auth-token",
        "x-access-token",
        "x-csrf-token",
        "x-xsrf-token",
        "token",
    }
)


@dataclass
class FieldProvenance:
    name: str
    location: str  # query | header | body | path
    value_type: str
    source: str  # captured | user-input | runtime-derived | unknown
    required: bool = False
    sensitive: bool = False
    sample: Any = None


@dataclass
class DiscoveredEndpoint:
    endpoint_id: str
    method: str
    origin: str
    path_template: str
    sample_url: str
    status_codes: list[int] = field(default_factory=list)
    auth_schemes: list[str] = field(default_factory=list)
    fields: list[FieldProvenance] = field(default_factory=list)
    response_content_type: str = ""
    response_keys: list[str] = field(default_factory=list)
    call_count: int = 1


def _normalize_path(path: str) -> tuple[str, list[str]]:
    segments = [seg for seg in path.split("/") if seg]
    norm_segments: list[str] = []
    path_params: list[str] = []
    id_idx = 0
    for seg in segments:
        if UUID_RE.match(seg) or INT_ID_RE.match(seg):
            id_idx += 1
            param_name = f"id_{id_idx}" if id_idx > 1 else "id"
            norm_segments.append("{" + param_name + "}")
            path_params.append(param_name)
        else:
            norm_segments.append(seg)
    return "/" + "/".join(norm_segments), path_params


def _infer_type(val: Any) -> str:
    if isinstance(val, bool):
        return "boolean"
    if isinstance(val, int):
        return "integer"
    if isinstance(val, float):
        return "number"
    if isinstance(val, list):
        return "array"
    if isinstance(val, dict):
        return "object"
    return "string"


def _detect_auth_schemes(headers: dict[str, str]) -> list[str]:
    schemes: list[str] = []
    lower = {k.lower(): v for k, v in headers.items()}
    auth = lower.get("authorization", "")
    if auth:
        prefix = auth.split(" ", 1)[0].strip()
        schemes.append(f"Authorization:{prefix}" if prefix else "Authorization")
    if "cookie" in lower:
        schemes.append("CookieSession")
    for key in ("x-api-key", "api-key", "x-auth-token", "x-access-token"):
        if key in lower:
            schemes.append(f"Header:{key}")
    for key in ("x-csrf-token", "x-xsrf-token"):
        if key in lower:
            schemes.append(f"CSRF:{key}")
    return sorted(set(schemes))


class ApaSynthesisEngine:
    """Inspect HAR captures and synthesize zero-UI API automation scripts."""

    def inspect_har(self, har_payload: dict[str, Any] | str | Path) -> dict[str, Any]:
        if isinstance(har_payload, (str, Path)):
            p = Path(har_payload)
            if p.is_file():
                data = json.loads(p.read_text(encoding="utf-8"))
            else:
                data = json.loads(str(har_payload))
        elif isinstance(har_payload, dict):
            data = har_payload
        else:
            raise ValueError("har_payload must be a HAR dict, JSON string, or file path")

        entries = data.get("log", {}).get("entries")
        if entries is None:
            entries = data.get("entries", [])
        if not isinstance(entries, list):
            raise ValueError("HAR payload missing log.entries list")

        grouped: dict[tuple[str, str, str], DiscoveredEndpoint] = {}
        skipped_static = 0

        for entry in entries:
            if not isinstance(entry, dict):
                continue
            req = entry.get("request") or {}
            resp = entry.get("response") or {}
            url = str(req.get("url") or "").strip()
            method = str(req.get("method") or "GET").upper()
            if not url or not url.startswith(("http://", "https://")):
                continue

            parsed = urlparse(url)
            lower_path = parsed.path.lower()
            if any(lower_path.endswith(ext) for ext in STATIC_EXTENSIONS):
                skipped_static += 1
                continue

            origin = f"{parsed.scheme}://{parsed.netloc}"
            path_template, path_params = _normalize_path(parsed.path or "/")
            key = (method, origin, path_template)

            raw_headers = req.get("headers") or []
            headers: dict[str, str] = {}
            if isinstance(raw_headers, list):
                for h in raw_headers:
                    if isinstance(h, dict) and h.get("name"):
                        headers[str(h["name"])] = str(h.get("value") or "")
            elif isinstance(raw_headers, dict):
                headers = {str(k): str(v) for k, v in raw_headers.items()}

            status = int(resp.get("status") or 0)
            auth_schemes = _detect_auth_schemes(headers)

            resp_content = resp.get("content") or {}
            resp_mime = str(resp_content.get("mimeType") or "")
            resp_keys: list[str] = []
            resp_text = resp_content.get("text")
            if isinstance(resp_text, str) and resp_text.strip().startswith("{"):
                try:
                    parsed_resp = json.loads(resp_text)
                    if isinstance(parsed_resp, dict):
                        resp_keys = sorted(parsed_resp.keys())[:30]
                except Exception:
                    pass

            if key in grouped:
                ep = grouped[key]
                ep.call_count += 1
                if status and status not in ep.status_codes:
                    ep.status_codes.append(status)
                for sc in auth_schemes:
                    if sc not in ep.auth_schemes:
                        ep.auth_schemes.append(sc)
                continue

            fields: list[FieldProvenance] = []
            for pp in path_params:
                fields.append(
                    FieldProvenance(
                        name=pp,
                        location="path",
                        value_type="string",
                        source="user-input",
                        required=True,
                    )
                )

            for qk, qvals in parse_qs(parsed.query, keep_blank_values=True).items():
                sample = qvals[0] if qvals else ""
                fields.append(
                    FieldProvenance(
                        name=qk,
                        location="query",
                        value_type="string",
                        source="captured",
                        sample=sample[:80],
                    )
                )

            for hk, hv in headers.items():
                if hk.lower() in SENSITIVE_HEADER_KEYS:
                    fields.append(
                        FieldProvenance(
                            name=hk,
                            location="header",
                            value_type="string",
                            source="user-input",
                            required=True,
                            sensitive=True,
                            sample="<REDACTED>",
                        )
                    )

            post_data = req.get("postData") or {}
            body_text = post_data.get("text") if isinstance(post_data, dict) else None
            if isinstance(body_text, str) and body_text.strip().startswith("{"):
                try:
                    body_obj = json.loads(body_text)
                    if isinstance(body_obj, dict):
                        for bk, bv in body_obj.items():
                            is_sens = any(s in bk.lower() for s in ("pass", "secret", "token", "key"))
                            fields.append(
                                FieldProvenance(
                                    name=bk,
                                    location="body",
                                    value_type=_infer_type(bv),
                                    source="user-input" if is_sens else "captured",
                                    required=True,
                                    sensitive=is_sens,
                                    sample="<REDACTED>" if is_sens else (bv if not isinstance(bv, (dict, list)) else None),
                                )
                            )
                except Exception:
                    pass

            ep_id = f"{method.lower()}_{re.sub(r'[^a-zA-Z0-9]+', '_', path_template).strip('_') or 'root'}"
            grouped[key] = DiscoveredEndpoint(
                endpoint_id=ep_id,
                method=method,
                origin=origin,
                path_template=path_template,
                sample_url=url,
                status_codes=[status] if status else [],
                auth_schemes=auth_schemes,
                fields=fields,
                response_content_type=resp_mime,
                response_keys=resp_keys,
            )

        endpoints = [asdict(ep) for ep in grouped.values()]
        all_auth = sorted({sc for ep in grouped.values() for sc in ep.auth_schemes})
        return {
            "total_entries": len(entries),
            "skipped_static_assets": skipped_static,
            "discovered_endpoints": len(endpoints),
            "auth_schemes": all_auth,
            "endpoints": endpoints,
        }

    def scaffold_apa_flow(
        self,
        inspection: dict[str, Any],
        *,
        flow_name: str = "apa_generated_flow",
        selected_endpoint_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        endpoints = inspection.get("endpoints") or []
        if selected_endpoint_ids:
            wanted = set(selected_endpoint_ids)
            endpoints = [ep for ep in endpoints if ep.get("endpoint_id") in wanted]
        if not endpoints:
            raise ValueError("No API endpoints available to scaffold")

        safe_name = re.sub(r"[^a-zA-Z0-9_\u4e00-\u9fff-]+", "_", flow_name).strip("_") or "apa_flow"
        manifest = {
            "schema_version": 1,
            "flow_name": safe_name,
            "kind": "apa_api_workflow",
            "auth_schemes": inspection.get("auth_schemes", []),
            "steps": [
                {
                    "step_id": f"step_{idx}",
                    "endpoint_id": ep["endpoint_id"],
                    "method": ep["method"],
                    "origin": ep["origin"],
                    "path_template": ep["path_template"],
                    "fields": ep.get("fields", []),
                    "expected_statuses": ep.get("status_codes") or [200],
                    "expected_response_keys": ep.get("response_keys", []),
                }
                for idx, ep in enumerate(endpoints, 1)
            ],
        }

        manifest_json = json.dumps(manifest, ensure_ascii=False, indent=2)
        source_code = f'''"""Auto-generated AstronRPA APA (API Process Automation) workflow: {safe_name}."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

APA_MANIFEST: dict[str, Any] = json.loads({manifest_json!r})


def _execute_step(step: dict[str, Any], params: dict[str, Any], timeout: float = 15.0) -> dict[str, Any]:
    path = step["path_template"]
    query: dict[str, str] = {{}}
    headers: dict[str, str] = {{"Accept": "application/json"}}
    body: dict[str, Any] = {{}}

    for f in step.get("fields", []):
        name = f["name"]
        loc = f["location"]
        val = params.get(name, None if f.get("sensitive") else f.get("sample"))
        if val is None:
            if f.get("required"):
                raise ValueError(f"Missing required APA parameter '{{name}}' (source={{f.get('source')}})")
            continue
        if loc == "path":
            path = path.replace("{{" + name + "}}", urllib.parse.quote(str(val), safe=""))
        elif loc == "query":
            query[name] = str(val)
        elif loc == "header":
            headers[name] = str(val)
        elif loc == "body":
            body[name] = val

    url = step["origin"].rstrip("/") + path
    if query:
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(query)

    data_bytes = None
    if body and step["method"] not in ("GET", "HEAD"):
        headers.setdefault("Content-Type", "application/json")
        data_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8")

    req = urllib.request.Request(url, data=data_bytes, headers=headers, method=step["method"])
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = raw
        return {{"status": resp.status, "url": url, "data": parsed}}


def run_flow(init_params: dict[str, Any] | None = None, step_hook=None) -> dict[str, Any]:
    params = dict(init_params or {{}})
    results: list[dict[str, Any]] = []
    for step in APA_MANIFEST["steps"]:
        if step_hook:
            step_hook(step["step_id"], f"APA.{{step['endpoint_id']}}")
        results.append({{"step_id": step["step_id"], **_execute_step(step, params)}})
    return {{"flow_name": APA_MANIFEST["flow_name"], "steps_completed": len(results), "results": results}}
'''
        return {
            "flow_name": safe_name,
            "manifest": manifest,
            "source_code": source_code,
            "step_count": len(manifest["steps"]),
        }

    def validate_apa_contract(
        self,
        manifest: dict[str, Any],
        *,
        replay_observations: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        issues: list[dict[str, Any]] = []
        steps = manifest.get("steps") or []
        if not steps:
            issues.append({"severity": "error", "code": "empty_steps", "message": "APA manifest has no steps"})

        for step in steps:
            sid = step.get("step_id", "unknown")
            for f in step.get("fields", []):
                if f.get("source") == "unknown":
                    issues.append(
                        {
                            "severity": "error",
                            "step_id": sid,
                            "field": f.get("name"),
                            "code": "unresolved_field_source",
                            "message": f"Field '{f.get('name')}' has unknown provenance and must be resolved before production",
                        }
                    )
                if f.get("sensitive") and f.get("sample") not in (None, "", "<REDACTED>"):
                    issues.append(
                        {
                            "severity": "error",
                            "step_id": sid,
                            "field": f.get("name"),
                            "code": "plaintext_secret_leak",
                            "message": f"Sensitive field '{f.get('name')}' contains a plaintext sample value",
                        }
                    )

        if replay_observations:
            by_step = {str(o.get("step_id")): o for o in replay_observations if isinstance(o, dict)}
            for step in steps:
                sid = step.get("step_id", "")
                obs = by_step.get(sid)
                if not obs:
                    continue
                expected_statuses = step.get("expected_statuses") or [200]
                actual_status = obs.get("status")
                if actual_status is not None and actual_status not in expected_statuses:
                    issues.append(
                        {
                            "severity": "warn",
                            "step_id": sid,
                            "code": "status_drift",
                            "message": f"Replay status {actual_status} differs from captured {expected_statuses}",
                        }
                    )
                expected_keys = set(step.get("expected_response_keys") or [])
                obs_data = obs.get("data")
                if expected_keys and isinstance(obs_data, dict):
                    missing_keys = sorted(expected_keys - set(obs_data.keys()))
                    if missing_keys:
                        issues.append(
                            {
                                "severity": "warn",
                                "step_id": sid,
                                "code": "response_schema_drift",
                                "message": f"Replay response missing captured keys: {missing_keys}",
                            }
                        )

        error_count = sum(1 for i in issues if i["severity"] == "error")
        return {
            "valid": error_count == 0,
            "error_count": error_count,
            "warning_count": sum(1 for i in issues if i["severity"] == "warn"),
            "issues": issues,
        }
