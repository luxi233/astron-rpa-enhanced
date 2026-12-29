"""
基于 Chrome DevTools Protocol (CDP) 的深度 DOM 穿透引擎。

用于内置浏览器（AstronBrowser / Chromium）及开启了远程调试端口的 Chrome/Edge：
1. 拾取期：通过 `DOM.getNodeForLocation` + `DOM.describeNode(pierce=True)` 直接穿透
   封闭 Shadow DOM 与跨域 iframe，生成兼容星辰 RPA `WEBElement` 的完整选择器；
2. 运行期：通过 `DOM.getDocument(depth=-1, pierce=True)` 遍历完整渲染树（含 closed Shadow DOM
   与 iframe 文档），结合 `DOM.scrollIntoViewIfNeeded` + `DOM.getBoxModel` 返回精确视口矩形。
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any, Optional

DEFAULT_CDP_PORTS: tuple[int, ...] = (9222, 9229, 9230, 9223)

_STABLE_PICK_ATTRS = (
    "id",
    "data-testid",
    "data-test",
    "name",
    "aria-label",
    "placeholder",
    "title",
    "role",
    "type",
    "class",
)


def _get_cdp_ports(port_candidates: Optional[tuple[int, ...]] = None) -> tuple[int, ...]:
    if port_candidates:
        return tuple(port_candidates)
    env_port = os.environ.get("ASTRON_CDP_PORT", "").strip()
    if env_port.isdigit():
        return (int(env_port),) + DEFAULT_CDP_PORTS
    return DEFAULT_CDP_PORTS


def discover_cdp_target(
    port_candidates: Optional[tuple[int, ...]] = None,
    url_hint: str = "",
    title_hint: str = "",
    timeout: float = 0.35,
) -> Optional[dict[str, Any]]:
    """探测本地已开启 CDP 的浏览器页面目标，优先匹配 url_hint / title_hint。"""
    ports = _get_cdp_ports(port_candidates)
    url_hint_low = (url_hint or "").strip().lower()
    title_hint_low = (title_hint or "").strip().lower()

    best_target: Optional[dict[str, Any]] = None
    best_score = -1

    for port in ports:
        endpoint = f"http://127.0.0.1:{port}/json/list"
        try:
            req = urllib.request.Request(endpoint, method="GET")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if resp.status != 200:
                    continue
                targets = json.loads(resp.read().decode("utf-8", errors="ignore"))
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            continue

        if not isinstance(targets, list):
            continue

        for item in targets:
            if not isinstance(item, dict):
                continue
            if item.get("type") != "page":
                continue
            ws_url = item.get("webSocketDebuggerUrl")
            if not ws_url:
                continue
            t_url = str(item.get("url") or "")
            t_title = str(item.get("title") or "")
            if t_url.startswith(("devtools://", "chrome-extension://")):
                continue

            score = 1
            if url_hint_low and url_hint_low == t_url.lower():
                score += 100
            elif url_hint_low and url_hint_low in t_url.lower():
                score += 50
            if title_hint_low and title_hint_low == t_title.lower():
                score += 40
            elif title_hint_low and title_hint_low in t_title.lower():
                score += 20

            if score > best_score:
                best_score = score
                best_target = {
                    "port": port,
                    "ws_url": ws_url,
                    "url": t_url,
                    "title": t_title,
                    "id": item.get("id", ""),
                }

        if best_target is not None and best_score >= 50:
            break

    return best_target


class _CdpSession:
    """轻量同步 CDP WebSocket 客户端（仅在单次拾取/定位内短连接）。"""

    def __init__(self, ws_url: str, timeout: float = 2.0):
        self.ws_url = ws_url
        self.timeout = timeout
        self._ws = None
        self._msg_id = 0

    def __enter__(self) -> "_CdpSession":
        from websockets.sync.client import connect

        self._ws = connect(self.ws_url, open_timeout=self.timeout, close_timeout=0.5, max_size=16 * 1024 * 1024)
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        if self._ws is not None:
            try:
                self._ws.close()
            except Exception:
                pass
            self._ws = None

    def send(self, method: str, params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        if self._ws is None:
            raise RuntimeError("CDP session is not connected")
        self._msg_id += 1
        req_id = self._msg_id
        payload = {"id": req_id, "method": method, "params": params or {}}
        self._ws.send(json.dumps(payload))
        while True:
            raw = self._ws.recv(timeout=self.timeout)
            msg = json.loads(raw)
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method} error: {msg['error']}")
                return msg.get("result") or {}


def _pairs_to_dict(flat_attrs: Optional[list[str]]) -> dict[str, str]:
    out: dict[str, str] = {}
    if not isinstance(flat_attrs, list):
        return out
    for i in range(0, len(flat_attrs) - 1, 2):
        k = str(flat_attrs[i] or "").strip()
        v = str(flat_attrs[i + 1] or "").strip()
        if k:
            out[k] = v
    return out


def _quad_to_rect(quad: list[float]) -> Optional[dict[str, float]]:
    if not isinstance(quad, list) or len(quad) < 8:
        return None
    xs = [float(quad[0]), float(quad[2]), float(quad[4]), float(quad[6])]
    ys = [float(quad[1]), float(quad[3]), float(quad[5]), float(quad[7])]
    left, right = min(xs), max(xs)
    top, bottom = min(ys), max(ys)
    width = max(0.0, right - left)
    height = max(0.0, bottom - top)
    if width <= 0 or height <= 0:
        return None
    return {
        "x": round(left, 2),
        "y": round(top, 2),
        "width": round(width, 2),
        "height": round(height, 2),
        "right": round(right, 2),
        "bottom": round(bottom, 2),
    }


def _extract_node_text(node: dict[str, Any]) -> str:
    parts: list[str] = []
    for child in node.get("children") or []:
        if isinstance(child, dict) and child.get("nodeType") == 3:
            val = str(child.get("nodeValue") or "").strip()
            if val:
                parts.append(val)
    return " ".join(parts).strip()[:80]


def _build_node_segment(node: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    tag = str(node.get("localName") or node.get("nodeName") or "*").lower()
    attrs_map = _pairs_to_dict(node.get("attributes"))
    text = _extract_node_text(node)

    dir_attrs: list[dict[str, Any]] = []
    css_part = tag
    picked_id = False

    for attr_name in _STABLE_PICK_ATTRS:
        if attr_name not in attrs_map:
            continue
        val = attrs_map[attr_name]
        if not val:
            continue
        checked = attr_name in ("id", "data-testid", "data-test", "name", "aria-label", "role", "type")
        dir_attrs.append({"name": attr_name, "value": val, "checked": checked, "type": 0})
        if checked and not picked_id:
            if attr_name == "id":
                css_part = f'{tag}[id="{val}"]'
                picked_id = True
            else:
                css_part += f'[{attr_name}="{val}"]'

    if text:
        dir_attrs.append({"name": "text", "value": text, "checked": not picked_id, "type": 0})

    path_dir = {"tag": tag, "value": tag, "checked": True, "attrs": dir_attrs}
    return css_part, path_dir


def _index_pierced_tree(root: dict[str, Any]) -> tuple[dict[int, dict[str, Any]], dict[int, Optional[int]], dict[int, str]]:
    """
    递归索引 `DOM.getDocument(depth=-1, pierce=True)` 返回的完整穿透 DOM 树：
    - nodes_by_backend: backendNodeId -> node
    - parent_by_backend: backendNodeId -> parent backendNodeId
    - boundary_by_backend: backendNodeId -> 'shadow' | 'iframe' | ''
    """
    nodes_by_backend: dict[int, dict[str, Any]] = {}
    parent_by_backend: dict[int, Optional[int]] = {}
    boundary_by_backend: dict[int, str] = {}

    def walk(node: dict[str, Any], parent_bid: Optional[int], boundary: str) -> None:
        if not isinstance(node, dict):
            return
        bid = node.get("backendNodeId")
        if isinstance(bid, int):
            nodes_by_backend[bid] = node
            parent_by_backend[bid] = parent_bid
            boundary_by_backend[bid] = boundary

        next_parent = bid if isinstance(bid, int) else parent_bid
        for child in node.get("children") or []:
            walk(child, next_parent, "")
        for sr in node.get("shadowRoots") or []:
            walk(sr, next_parent, "shadow")
        content_doc = node.get("contentDocument")
        if isinstance(content_doc, dict):
            walk(content_doc, next_parent, "iframe")

    walk(root, None, "")
    return nodes_by_backend, parent_by_backend, boundary_by_backend


def _build_pierced_chain(
    target_bid: int,
    nodes_by_backend: dict[int, dict[str, Any]],
    parent_by_backend: dict[int, Optional[int]],
    boundary_by_backend: dict[int, str],
) -> tuple[list[dict[str, Any]], list[str], bool, bool]:
    """回溯从文档根到目标节点的穿透链路，标记是否跨越 Shadow DOM 或 iframe。"""
    raw_chain: list[tuple[dict[str, Any], str]] = []
    cur: Optional[int] = target_bid
    seen: set[int] = set()
    has_shadow = False
    has_iframe = False

    while cur is not None and cur not in seen:
        seen.add(cur)
        node = nodes_by_backend.get(cur)
        if node is None:
            break
        boundary = boundary_by_backend.get(cur, "")
        if boundary == "shadow":
            has_shadow = True
        elif boundary == "iframe":
            has_iframe = True
        raw_chain.append((node, boundary))
        cur = parent_by_backend.get(cur)

    raw_chain.reverse()
    path_dirs: list[dict[str, Any]] = []
    shadow_tokens: list[str] = []

    for node, boundary in raw_chain:
        if boundary == "shadow":
            shadow_tokens.append(">>>")
            continue
        if boundary == "iframe":
            shadow_tokens.append(">>iframe>>")
            continue
        if node.get("nodeType") != 1:
            continue
        css_part, pdir = _build_node_segment(node)
        path_dirs.append(pdir)
        shadow_tokens.append(css_part)

    return path_dirs, shadow_tokens, has_shadow, has_iframe


def _node_matches_path_dir(node: dict[str, Any], pdir: dict[str, Any]) -> bool:
    if node.get("nodeType") != 1:
        return False
    expected_tag = str(pdir.get("tag") or pdir.get("value") or "*").lower()
    actual_tag = str(node.get("localName") or node.get("nodeName") or "").lower()
    if expected_tag != "*" and actual_tag != expected_tag:
        return False

    attrs_map = _pairs_to_dict(node.get("attributes"))
    node_text = _extract_node_text(node)

    for attr in pdir.get("attrs") or []:
        if not isinstance(attr, dict) or not attr.get("checked", True):
            continue
        aname = str(attr.get("name") or "").strip().lower()
        aval = str(attr.get("value") or "").strip()
        match_type = attr.get("type", 0)
        if not aname or aname == "index":
            continue
        actual_val = node_text if aname in ("text", "innertext") else attrs_map.get(aname, "")
        if match_type == 1:  # contains
            if aval not in actual_val:
                return False
        else:  # exact
            if actual_val != aval:
                return False
    return True


def match_pierced_nodes(root: dict[str, Any], path_dirs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    在完整穿透 DOM 树（含 closed Shadow DOM 与 iframe）中按 `pathDirs` 匹配所有候选节点。
    """
    checked_dirs = [d for d in (path_dirs or []) if isinstance(d, dict) and d.get("checked", True)]
    if not checked_dirs:
        return []

    nodes_by_backend, parent_by_backend, _ = _index_pierced_tree(root)
    leaf_dir = checked_dirs[-1]
    ancestor_dirs = checked_dirs[:-1]

    matched: list[dict[str, Any]] = []
    for bid, node in nodes_by_backend.items():
        if not _node_matches_path_dir(node, leaf_dir):
            continue
        # 向上校验祖先节点链（允许跨 Shadow / iframe 边界的宽松祖先匹配）
        anc_idx = len(ancestor_dirs) - 1
        cur = parent_by_backend.get(bid)
        seen: set[int] = {bid}
        while anc_idx >= 0 and cur is not None and cur not in seen:
            seen.add(cur)
            pnode = nodes_by_backend.get(cur)
            if pnode is not None and _node_matches_path_dir(pnode, ancestor_dirs[anc_idx]):
                anc_idx -= 1
            cur = parent_by_backend.get(cur)
        if anc_idx < 0:
            matched.append(node)
    return matched


def cdp_pick_element_at_point(
    x: int,
    y: int,
    port_candidates: Optional[tuple[int, ...]] = None,
    url_hint: str = "",
    title_hint: str = "",
) -> Optional[dict[str, Any]]:
    """
    通过 CDP 在视口坐标 (x, y) 处拾取元素，支持穿透封闭 Shadow DOM 与跨域 iframe。
    返回可直接构造 `WEBElement` 的 `web_info` 字典。
    """
    target = discover_cdp_target(port_candidates=port_candidates, url_hint=url_hint, title_hint=title_hint)
    if not target:
        return None

    try:
        with _CdpSession(target["ws_url"], timeout=1.5) as cdp:
            cdp.send("DOM.enable")
            loc = cdp.send(
                "DOM.getNodeForLocation",
                {"x": int(x), "y": int(y), "includeUserAgentShadowDOM": False, "ignorePointerEventsNone": False},
            )
            backend_id = loc.get("backendNodeId")
            if not isinstance(backend_id, int):
                return None

            doc = cdp.send("DOM.getDocument", {"depth": -1, "pierce": True})
            root = doc.get("root") or {}
            nodes_by_backend, parent_by_backend, boundary_by_backend = _index_pierced_tree(root)

            if backend_id not in nodes_by_backend:
                desc = cdp.send("DOM.describeNode", {"backendNodeId": backend_id, "depth": 1, "pierce": True})
                node_obj = desc.get("node") or {}
                nodes_by_backend[backend_id] = node_obj
                parent_by_backend[backend_id] = None
                boundary_by_backend[backend_id] = ""

            box = cdp.send("DOM.getBoxModel", {"backendNodeId": backend_id})
            model = box.get("model") or {}
            rect = _quad_to_rect(model.get("border") or model.get("content") or [])
            if rect is None:
                return None

            path_dirs, shadow_tokens, has_shadow, has_iframe = _build_pierced_chain(
                backend_id, nodes_by_backend, parent_by_backend, boundary_by_backend
            )
            leaf_node = nodes_by_backend[backend_id]
            tag = str(leaf_node.get("localName") or leaf_node.get("nodeName") or "div").lower()
            text = _extract_node_text(leaf_node)
            css_selector = " ".join(shadow_tokens) if shadow_tokens else tag

            return {
                "tag": tag,
                "text": text,
                "url": target["url"],
                "tabTitle": target["title"],
                "rect": rect,
                "pathDirs": path_dirs,
                "cssSelector": css_selector,
                "xpath": "",
                "shadowRoot": has_shadow,
                "iframePierced": has_iframe,
                "cdpPierced": True,
                "cdpShadowPath": shadow_tokens,
                "checkType": "visualization" if not has_shadow else "visualization",
            }
    except Exception:
        return None


def cdp_locate_element(
    element: dict[str, Any],
    scroll_into_view: bool = True,
    port_candidates: Optional[tuple[int, ...]] = None,
) -> Optional[list[dict[str, float]]]:
    """
    通过 CDP 穿透定位元素（含 closed Shadow DOM 与 iframe），返回视口坐标矩形列表。
    """
    path_data = element.get("path") if isinstance(element, dict) else None
    if not isinstance(path_data, dict):
        return None

    path_dirs = path_data.get("pathDirs")
    if not isinstance(path_dirs, list) or not path_dirs:
        return None

    target = discover_cdp_target(
        port_candidates=port_candidates,
        url_hint=str(path_data.get("url") or ""),
        title_hint=str(path_data.get("tabTitle") or ""),
    )
    if not target:
        return None

    try:
        with _CdpSession(target["ws_url"], timeout=2.0) as cdp:
            cdp.send("DOM.enable")
            doc = cdp.send("DOM.getDocument", {"depth": -1, "pierce": True})
            root = doc.get("root") or {}
            matched_nodes = match_pierced_nodes(root, path_dirs)
            if not matched_nodes:
                return None

            rects: list[dict[str, float]] = []
            for idx, node in enumerate(matched_nodes):
                bid = node.get("backendNodeId")
                if not isinstance(bid, int):
                    continue
                if scroll_into_view and idx == 0:
                    try:
                        cdp.send("DOM.scrollIntoViewIfNeeded", {"backendNodeId": bid})
                    except Exception:
                        pass
                try:
                    box = cdp.send("DOM.getBoxModel", {"backendNodeId": bid})
                    model = box.get("model") or {}
                    rect = _quad_to_rect(model.get("border") or model.get("content") or [])
                    if rect is not None:
                        rects.append(rect)
                except Exception:
                    continue

            return rects if rects else None
    except Exception:
        return None
