"""Advanced HTTP/cURL execution, resumable download, and cloud object storage atomics."""

from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import shlex
import time
import urllib.parse
from pathlib import Path
from typing import Any

import requests
from astronverse.actionlib.atomic import atomicMg


def parse_curl_string(curl_cmd: str) -> dict[str, Any]:
    """Parse a browser-copied ``curl`` command string into a structured HTTP request dict."""
    cleaned = str(curl_cmd or "").replace("\\\r\n", " ").replace("\\\n", " ").replace("^\r\n", " ").replace("^\n", " ").strip()
    if not cleaned:
        raise ValueError("cURL command must not be empty")
    tokens = shlex.split(cleaned)
    if tokens and tokens[0].lower() in {"curl", "curl.exe"}:
        tokens = tokens[1:]

    method = ""
    url = ""
    headers: dict[str, str] = {}
    cookies: dict[str, str] = {}
    data_parts: list[str] = []
    auth: tuple[str, str] | None = None

    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok in {"-X", "--request"} and i + 1 < len(tokens):
            method = tokens[i + 1].upper()
            i += 2
        elif tok in {"-H", "--header"} and i + 1 < len(tokens):
            hdr = tokens[i + 1]
            if ":" in hdr:
                k, v = hdr.split(":", 1)
                headers[k.strip()] = v.strip()
            i += 2
        elif tok in {"-b", "--cookie"} and i + 1 < len(tokens):
            for pair in tokens[i + 1].split(";"):
                if "=" in pair:
                    ck, cv = pair.split("=", 1)
                    cookies[ck.strip()] = cv.strip()
            i += 2
        elif tok in {"-d", "--data", "--data-raw", "--data-binary", "--data-urlencode"} and i + 1 < len(tokens):
            data_parts.append(tokens[i + 1])
            i += 2
        elif tok in {"-u", "--user"} and i + 1 < len(tokens):
            u, _, p = tokens[i + 1].partition(":")
            auth = (u, p)
            i += 2
        elif tok in {"-A", "--user-agent"} and i + 1 < len(tokens):
            headers["User-Agent"] = tokens[i + 1]
            i += 2
        elif tok in {"-e", "--referer"} and i + 1 < len(tokens):
            headers["Referer"] = tokens[i + 1]
            i += 2
        elif tok in {"--url"} and i + 1 < len(tokens):
            url = tokens[i + 1]
            i += 2
        elif tok.startswith("-"):
            # Skip known value flags or single boolean flags
            if tok in {"-o", "--output", "-x", "--proxy", "-m", "--max-time", "--connect-timeout"} and i + 1 < len(tokens):
                i += 2
            else:
                i += 1
        else:
            if not url and (tok.startswith("http://") or tok.startswith("https://")):
                url = tok
            elif not url:
                url = tok
            i += 1

    if not url:
        raise ValueError("Unable to extract URL from cURL command")

    body_str = "&".join(data_parts) if len(data_parts) > 1 else (data_parts[0] if data_parts else None)
    if not method:
        method = "POST" if body_str is not None else "GET"

    json_body: Any = None
    if body_str:
        try:
            json_body = json.loads(body_str)
        except Exception:
            json_body = None

    return {
        "method": method,
        "url": url,
        "headers": headers,
        "cookies": cookies,
        "data": body_str,
        "json_body": json_body,
        "auth": list(auth) if auth else None,
    }


def _sign_s3_v4_headers(
    method: str,
    url: str,
    access_key: str,
    secret_key: str,
    region: str,
    payload_bytes: bytes,
    content_type: str = "application/octet-stream",
) -> dict[str, str]:
    parsed = urllib.parse.urlsplit(url)
    host = parsed.netloc
    canonical_uri = parsed.path or "/"
    canonical_query = parsed.query or ""

    now = datetime.datetime.now(datetime.timezone.utc)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")
    payload_hash = hashlib.sha256(payload_bytes).hexdigest()

    canonical_headers = (
        f"content-type:{content_type}\n"
        f"host:{host}\n"
        f"x-amz-content-sha256:{payload_hash}\n"
        f"x-amz-date:{amz_date}\n"
    )
    signed_headers = "content-type;host;x-amz-content-sha256;x-amz-date"
    canonical_request = "\n".join(
        [method.upper(), canonical_uri, canonical_query, canonical_headers, signed_headers, payload_hash]
    )
    credential_scope = f"{date_stamp}/{region}/s3/aws4_request"
    string_to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            credential_scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ]
    )

    def _hmac(key: bytes, msg: str) -> bytes:
        return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()

    k_date = _hmac(f"AWS4{secret_key}".encode("utf-8"), date_stamp)
    k_region = _hmac(k_date, region)
    k_service = _hmac(k_region, "s3")
    k_signing = _hmac(k_service, "aws4_request")
    signature = hmac.new(k_signing, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

    auth_header = (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )
    return {
        "Content-Type": content_type,
        "x-amz-content-sha256": payload_hash,
        "x-amz-date": amz_date,
        "Authorization": auth_header,
    }


class CurlStorageExt:
    """cURL parser/runner, resumable HTTP download, and Qiniu/S3-compatible object storage."""

    @staticmethod
    @atomicMg.atomic(
        "CurlStorageExt",
        inputList=[atomicMg.param("curl_cmd", types="Str")],
        outputList=[atomicMg.param("parsed_request", types="Dict")],
    )
    def parse_curl_command(curl_cmd: str) -> dict[str, Any]:
        """Parse a browser-copied cURL command into method, URL, headers, cookies, and body."""
        return parse_curl_string(curl_cmd)

    @staticmethod
    @atomicMg.atomic(
        "CurlStorageExt",
        inputList=[
            atomicMg.param("curl_cmd", types="Str"),
            atomicMg.param("timeout", types="Int", required=False),
            atomicMg.param("verify_ssl", types="Bool", required=False),
            atomicMg.param("proxy", types="Str", required=False),
        ],
        outputList=[atomicMg.param("response", types="Dict")],
    )
    def execute_curl_command(
        curl_cmd: str,
        timeout: int = 30,
        verify_ssl: bool = True,
        proxy: str = "",
    ) -> dict[str, Any]:
        """Parse and immediately execute a browser-copied cURL command."""
        spec = parse_curl_string(curl_cmd)
        proxies = {"http": proxy, "https": proxy} if proxy.strip() else None
        auth = tuple(spec["auth"]) if spec.get("auth") else None
        t0 = time.monotonic()
        resp = requests.request(
            method=spec["method"],
            url=spec["url"],
            headers=spec["headers"] or None,
            cookies=spec["cookies"] or None,
            data=spec["data"].encode("utf-8") if isinstance(spec["data"], str) else None,
            auth=auth,
            timeout=int(timeout),
            verify=bool(verify_ssl),
            proxies=proxies,
        )
        elapsed_ms = round((time.monotonic() - t0) * 1000, 2)
        try:
            json_val = resp.json()
        except Exception:
            json_val = None
        return {
            "status_code": resp.status_code,
            "ok": resp.ok,
            "headers": dict(resp.headers),
            "text": resp.text,
            "json": json_val,
            "elapsed_ms": elapsed_ms,
        }

    @staticmethod
    @atomicMg.atomic(
        "CurlStorageExt",
        inputList=[
            atomicMg.param("url", types="Str"),
            atomicMg.param("output_path", types="Str"),
            atomicMg.param("headers", types="Dict", required=False),
            atomicMg.param("chunk_size", types="Int", required=False),
            atomicMg.param("timeout", types="Int", required=False),
        ],
        outputList=[atomicMg.param("download_info", types="Dict")],
    )
    def resumable_download(
        url: str,
        output_path: str,
        headers: dict[str, str] | None = None,
        chunk_size: int = 262144,
        timeout: int = 60,
    ) -> dict[str, Any]:
        """Download a file with HTTP Range resumable support."""
        dst = Path(output_path).expanduser().resolve()
        dst.parent.mkdir(parents=True, exist_ok=True)
        existing_size = dst.stat().st_size if dst.is_file() else 0

        req_headers = dict(headers or {})
        if existing_size > 0:
            req_headers["Range"] = f"bytes={existing_size}-"

        with requests.get(url, headers=req_headers, stream=True, timeout=int(timeout)) as resp:
            if resp.status_code == 416 and existing_size > 0:
                return {"path": str(dst), "bytes_written": 0, "total_size": existing_size, "resumed": True}
            resp.raise_for_status()
            resumed = resp.status_code == 206 and existing_size > 0
            mode = "ab" if resumed else "wb"
            written = 0
            with open(dst, mode) as fh:
                for chunk in resp.iter_content(chunk_size=max(4096, int(chunk_size))):
                    if chunk:
                        fh.write(chunk)
                        written += len(chunk)
        return {
            "path": str(dst),
            "bytes_written": written,
            "total_size": dst.stat().st_size,
            "resumed": resumed,
        }

    @staticmethod
    @atomicMg.atomic(
        "CurlStorageExt",
        inputList=[
            atomicMg.param("access_key", types="Str"),
            atomicMg.param("secret_key", types="Str"),
            atomicMg.param("bucket_name", types="Str"),
            atomicMg.param("local_path", types="Str"),
            atomicMg.param("remote_key", types="Str", required=False),
            atomicMg.param("expires", types="Int", required=False),
        ],
        outputList=[atomicMg.param("upload_result", types="Dict")],
    )
    def qiniu_upload_file(
        access_key: str,
        secret_key: str,
        bucket_name: str,
        local_path: str,
        remote_key: str = "",
        expires: int = 3600,
    ) -> dict[str, Any]:
        """Upload a local file to Qiniu Cloud object storage via the official ``qiniu`` SDK."""
        src = Path(local_path).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Local file not found: {src}")
        try:
            import qiniu
        except ImportError as exc:
            raise RuntimeError("七牛云 SDK 未安装，请执行 `pip install qiniu`。") from exc

        key = remote_key.strip() or src.name
        auth = qiniu.Auth(access_key, secret_key)
        token = auth.upload_token(bucket_name, key, int(expires))
        ret, info = qiniu.put_file(token, key, str(src))
        if info.status_code not in {200, 201}:
            raise RuntimeError(f"Qiniu upload failed (status={info.status_code}): {info.error}")
        return {"ok": True, "bucket": bucket_name, "key": key, "hash": (ret or {}).get("hash", ""), "raw": ret}

    @staticmethod
    @atomicMg.atomic(
        "CurlStorageExt",
        inputList=[
            atomicMg.param("endpoint_url", types="Str"),
            atomicMg.param("access_key", types="Str"),
            atomicMg.param("secret_key", types="Str"),
            atomicMg.param("bucket_name", types="Str"),
            atomicMg.param("local_path", types="Str"),
            atomicMg.param("remote_key", types="Str", required=False),
            atomicMg.param("region", types="Str", required=False),
            atomicMg.param("timeout", types="Int", required=False),
        ],
        outputList=[atomicMg.param("upload_result", types="Dict")],
    )
    def s3_compatible_upload(
        endpoint_url: str,
        access_key: str,
        secret_key: str,
        bucket_name: str,
        local_path: str,
        remote_key: str = "",
        region: str = "us-east-1",
        timeout: int = 60,
    ) -> dict[str, Any]:
        """Upload a local file to S3 / Aliyun OSS / Tencent COS / MinIO using AWS SigV4."""
        src = Path(local_path).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Local file not found: {src}")
        key = (remote_key.strip() or src.name).lstrip("/")
        base = endpoint_url.rstrip("/")
        url = f"{base}/{bucket_name}/{urllib.parse.quote(key, safe='/')}"
        payload = src.read_bytes()
        headers = _sign_s3_v4_headers(
            method="PUT",
            url=url,
            access_key=access_key,
            secret_key=secret_key,
            region=region,
            payload_bytes=payload,
        )
        resp = requests.put(url, data=payload, headers=headers, timeout=int(timeout))
        resp.raise_for_status()
        return {
            "ok": True,
            "url": url,
            "bucket": bucket_name,
            "key": key,
            "size": len(payload),
            "etag": resp.headers.get("ETag", "").strip('"'),
        }
