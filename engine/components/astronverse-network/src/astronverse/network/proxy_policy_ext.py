"""Unified network proxy policy center: CIDR/wildcard bypass matcher, multi-runtime exporters, and health-aware proxy pool."""

from __future__ import annotations

import fnmatch
import ipaddress
import json
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from astronverse.actionlib.atomic import atomicMg


def _extract_host_port(target_url: str) -> tuple[str, int | None]:
    raw = str(target_url or "").strip()
    if not raw:
        return "", None
    parsed = urlparse(raw if "://" in raw else f"http://{raw}")
    host = (parsed.hostname or "").strip().lower()
    port = parsed.port
    return host, port


def _parse_bypass_rules(bypass_rules: str | list[str]) -> list[str]:
    if isinstance(bypass_rules, list):
        return [str(r).strip().lower() for r in bypass_rules if str(r).strip()]
    return [r.strip().lower() for r in str(bypass_rules or "").replace(";", ",").split(",") if r.strip()]


def match_proxy_bypass(target_url: str, bypass_rules: str | list[str]) -> tuple[bool, str]:
    """Return (matched, matched_rule) for exact host, wildcard, suffix, host:port, or IP/CIDR rules."""
    host, port = _extract_host_port(target_url)
    if not host:
        return False, ""
    rules = _parse_bypass_rules(bypass_rules)
    host_ip = None
    try:
        host_ip = ipaddress.ip_address(host)
    except ValueError:
        host_ip = None

    for rule in rules:
        if rule in {"*", "<local>"}:
            if rule == "*" or ("." not in host and host != ""):
                return True, rule
            continue

        # CIDR match
        if "/" in rule and host_ip is not None:
            try:
                if host_ip in ipaddress.ip_network(rule, strict=False):
                    return True, rule
            except ValueError:
                pass
            continue

        # host:port exact/wildcard
        if ":" in rule and not rule.startswith("["):
            try:
                r_ip = ipaddress.ip_address(rule)
                if host_ip is not None and host_ip == r_ip:
                    return True, rule
                continue
            except ValueError:
                r_host, r_port = rule.rsplit(":", 1)
                if port is not None and str(port) == r_port and fnmatch.fnmatch(host, r_host):
                    return True, rule
                continue

        # Leading dot suffix rule (.corp.internal matches a.corp.internal and corp.internal)
        if rule.startswith("."):
            bare = rule[1:]
            if host == bare or host.endswith(rule):
                return True, rule
            continue

        # Wildcard or exact hostname
        if fnmatch.fnmatch(host, rule) or host == rule:
            return True, rule

    return False, ""


def _load_pool(pool_path: Path) -> dict[str, Any]:
    if not pool_path.exists():
        return {"cursor": 0, "proxies": []}
    try:
        data = json.loads(pool_path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("proxies"), list):
            return data
    except Exception:
        pass
    return {"cursor": 0, "proxies": []}


def _save_pool(pool_path: Path, data: dict[str, Any]) -> None:
    pool_path.parent.mkdir(parents=True, exist_ok=True)
    pool_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


class ProxyPolicyExt:
    """Unified Network Proxy Policy Center inspired by enterprise RPA networking proxy architecture."""

    @staticmethod
    @atomicMg.atomic("ProxyPolicyExt", outputList=[atomicMg.param("bypass_result", types="Dict")])
    def proxy_bypass_match(
        target_url: str,
        bypass_rules: str = "localhost,127.0.0.1,::1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,*.local",
    ) -> dict[str, Any]:
        """Evaluate whether a target URL should bypass the corporate proxy using CIDR, suffix, and wildcard rules."""
        host, port = _extract_host_port(target_url)
        matched, rule = match_proxy_bypass(target_url, bypass_rules)
        return {
            "ok": True,
            "target_url": target_url,
            "host": host,
            "port": port,
            "bypass": matched,
            "matched_rule": rule,
            "rule_count": len(_parse_bypass_rules(bypass_rules)),
        }

    @staticmethod
    @atomicMg.atomic("ProxyPolicyExt", outputList=[atomicMg.param("adapters_result", types="Dict")])
    def proxy_export_adapters(
        proxy_url: str,
        bypass_rules: str = "localhost,127.0.0.1,::1",
        target_url: str = "",
    ) -> dict[str, Any]:
        """Generate consistent proxy settings for OS env vars, Chromium CLI flags, and Python HTTP clients."""
        proxy = str(proxy_url or "").strip()
        rules = _parse_bypass_rules(bypass_rules)
        no_proxy_csv = ",".join(rules)
        chromium_bypass = ";".join(rules)
        bypassed = False
        matched_rule = ""
        if target_url:
            bypassed, matched_rule = match_proxy_bypass(target_url, rules)

        effective_proxy = "" if bypassed else proxy
        env_vars = (
            {
                "HTTP_PROXY": effective_proxy,
                "HTTPS_PROXY": effective_proxy,
                "http_proxy": effective_proxy,
                "https_proxy": effective_proxy,
                "NO_PROXY": no_proxy_csv,
                "no_proxy": no_proxy_csv,
            }
            if effective_proxy
            else {"NO_PROXY": no_proxy_csv, "no_proxy": no_proxy_csv}
        )
        chromium_args = [f"--proxy-server={effective_proxy}"] if effective_proxy else []
        if effective_proxy and chromium_bypass:
            chromium_args.append(f"--proxy-bypass-list={chromium_bypass}")
        http_client_proxies = {"http": effective_proxy, "https": effective_proxy} if effective_proxy else {}

        return {
            "ok": True,
            "proxy_url": proxy,
            "target_url": target_url,
            "bypassed": bypassed,
            "matched_rule": matched_rule,
            "env_vars": env_vars,
            "chromium_args": chromium_args,
            "http_client_proxies": http_client_proxies,
        }

    @staticmethod
    @atomicMg.atomic("ProxyPolicyExt", outputList=[atomicMg.param("pool_result", types="Dict")])
    def proxy_pool_select(
        pool_config_path: str,
        action: str = "next",
        proxy_entries: list[str] | str = "",
        strategy: str = "round_robin",
        proxy_url: str = "",
        mark_failed: bool = False,
    ) -> dict[str, Any]:
        """Manage a persistent multi-proxy pool with round-robin/healthiest selection and automatic failure tracking."""
        p = Path(pool_config_path).expanduser().resolve()
        act = str(action or "next").strip().lower()
        data = _load_pool(p)
        proxies: list[dict[str, Any]] = data["proxies"]

        if act == "clear":
            data = {"cursor": 0, "proxies": []}
            _save_pool(p, data)
            return {"ok": True, "action": "clear", "count": 0}

        if act == "add":
            if isinstance(proxy_entries, str):
                raw_list = [x.strip() for x in re.split(r"[\n,;]+", proxy_entries) if x.strip()]
            else:
                raw_list = [str(x).strip() for x in (proxy_entries or []) if str(x).strip()]
            existing = {item["url"] for item in proxies}
            added = 0
            for url in raw_list:
                if url not in existing:
                    proxies.append(
                        {
                            "url": url,
                            "success_count": 0,
                            "fail_count": 0,
                            "consecutive_failures": 0,
                            "disabled": False,
                            "updated_at": int(time.time()),
                        }
                    )
                    existing.add(url)
                    added += 1
            _save_pool(p, data)
            return {"ok": True, "action": "add", "added": added, "total": len(proxies)}

        if act == "remove":
            target = str(proxy_url or "").strip()
            before = len(proxies)
            data["proxies"] = [x for x in proxies if x["url"] != target]
            _save_pool(p, data)
            return {"ok": True, "action": "remove", "removed": before - len(data["proxies"]), "total": len(data["proxies"])}

        if act == "report":
            target = str(proxy_url or "").strip()
            updated = None
            for item in proxies:
                if item["url"] == target:
                    if mark_failed:
                        item["fail_count"] = int(item.get("fail_count", 0)) + 1
                        item["consecutive_failures"] = int(item.get("consecutive_failures", 0)) + 1
                        if item["consecutive_failures"] >= 3:
                            item["disabled"] = True
                    else:
                        item["success_count"] = int(item.get("success_count", 0)) + 1
                        item["consecutive_failures"] = 0
                        item["disabled"] = False
                    item["updated_at"] = int(time.time())
                    updated = item
                    break
            _save_pool(p, data)
            if updated is None:
                raise ValueError(f"Proxy not found in pool: {target}")
            return {"ok": True, "action": "report", "proxy": updated}

        if act == "list":
            return {"ok": True, "action": "list", "count": len(proxies), "proxies": proxies}

        if act == "next":
            healthy = [x for x in proxies if not x.get("disabled")]
            candidates = healthy if healthy else proxies
            if not candidates:
                return {"ok": True, "action": "next", "selected": None, "healthy_count": 0}
            strat = str(strategy or "round_robin").strip().lower()
            if strat == "healthiest":
                chosen = min(
                    candidates,
                    key=lambda x: (int(x.get("consecutive_failures", 0)), int(x.get("fail_count", 0)), -int(x.get("success_count", 0))),
                )
            else:
                cursor = int(data.get("cursor", 0)) % len(candidates)
                chosen = candidates[cursor]
                data["cursor"] = (cursor + 1) % len(candidates)
                _save_pool(p, data)
            return {
                "ok": True,
                "action": "next",
                "strategy": strat,
                "selected": chosen["url"],
                "healthy_count": len(healthy),
                "total": len(proxies),
            }

        raise ValueError(f"Unsupported proxy pool action: {action}")
