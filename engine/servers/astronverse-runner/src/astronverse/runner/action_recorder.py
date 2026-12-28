"""Web & Desktop Action Recorder engine translating user interactions into AstronRPA flow nodes."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any

BROWSER_RECORDER_INJECT_JS = r"""
(() => {
  if (window.__astronRecorderActive) return;
  window.__astronRecorderActive = true;
  window.__astronRecordedEvents = window.__astronRecordedEvents || [];
  function cssPath(el) {
    if (!el || el.nodeType !== 1) return '';
    if (el.id) return '#' + CSS.escape(el.id);
    const parts = [];
    while (el && el.nodeType === 1 && parts.length < 6) {
      let seg = el.tagName.toLowerCase();
      if (el.className && typeof el.className === 'string') {
        const cls = el.className.trim().split(/\s+/).filter(Boolean).slice(0, 2);
        if (cls.length) seg += '.' + cls.map(c => CSS.escape(c)).join('.');
      }
      parts.unshift(seg);
      el = el.parentElement;
    }
    return parts.join(' > ');
  }
  document.addEventListener('click', (e) => {
    window.__astronRecordedEvents.push({
      target: 'web', action: 'click', selector: cssPath(e.target),
      text: (e.target.innerText || '').trim().slice(0, 60), url: location.href, ts: Date.now()
    });
  }, true);
  document.addEventListener('change', (e) => {
    if (e.target && ('value' in e.target)) {
      window.__astronRecordedEvents.push({
        target: 'web', action: 'input', selector: cssPath(e.target),
        value: String(e.target.value || ''), url: location.href, ts: Date.now()
      });
    }
  }, true);
})();
"""


@dataclass
class RecordedEvent:
    target: str  # web | desktop
    action: str  # navigate | click | input | select | hotkey | scroll | wait
    selector: str = ""
    value: str = ""
    url: str = ""
    text: str = ""
    window_title: str = ""
    x: int | None = None
    y: int | None = None
    ts: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "target": self.target,
            "action": self.action,
            "selector": self.selector,
            "value": self.value,
            "url": self.url,
            "text": self.text,
            "window_title": self.window_title,
            "x": self.x,
            "y": self.y,
            "ts": self.ts,
        }


class ActionRecorderManager:
    """Manages active Web/Desktop recording sessions and compiles events to AstronRPA atomic nodes."""

    def __init__(self) -> None:
        self._sessions: dict[str, dict[str, Any]] = {}

    def start_session(self, mode: str = "web", start_url: str = "") -> dict[str, Any]:
        sid = f"rec_{uuid.uuid4().hex[:8]}"
        events: list[RecordedEvent] = []
        if mode == "web" and start_url.strip():
            events.append(RecordedEvent(target="web", action="navigate", url=start_url.strip()))
        self._sessions[sid] = {
            "session_id": sid,
            "mode": mode,
            "active": True,
            "started_at": time.time(),
            "events": events,
        }
        return {
            "session_id": sid,
            "mode": mode,
            "active": True,
            "browser_inject_js": BROWSER_RECORDER_INJECT_JS if mode == "web" else "",
        }

    def record_event(self, session_id: str, event_data: dict[str, Any]) -> dict[str, Any]:
        sess = self._sessions.get(session_id)
        if sess is None:
            raise KeyError(f"Recorder session '{session_id}' not found")
        if not sess["active"]:
            raise RuntimeError("Recorder session is already stopped")

        ev = RecordedEvent(
            target=str(event_data.get("target") or sess["mode"] or "web"),
            action=str(event_data.get("action") or "click").strip().lower(),
            selector=str(event_data.get("selector") or ""),
            value=str(event_data.get("value") or ""),
            url=str(event_data.get("url") or ""),
            text=str(event_data.get("text") or ""),
            window_title=str(event_data.get("window_title") or ""),
            x=event_data.get("x"),
            y=event_data.get("y"),
        )
        events: list[RecordedEvent] = sess["events"]
        # Smart merge: coalesce consecutive inputs into the same selector
        if ev.action == "input" and events and events[-1].action == "input" and events[-1].selector == ev.selector:
            events[-1].value = ev.value
            events[-1].ts = ev.ts
        else:
            events.append(ev)
        return {"session_id": session_id, "event_count": len(events), "last_event": ev.to_dict()}

    def get_status(self, session_id: str = "") -> dict[str, Any]:
        if session_id:
            sess = self._sessions.get(session_id)
            if sess is None:
                raise KeyError(f"Recorder session '{session_id}' not found")
            return {
                "session_id": session_id,
                "mode": sess["mode"],
                "active": sess["active"],
                "event_count": len(sess["events"]),
                "events": [e.to_dict() for e in sess["events"]],
            }
        return {
            "sessions": [
                {"session_id": sid, "mode": s["mode"], "active": s["active"], "event_count": len(s["events"])}
                for sid, s in self._sessions.items()
            ]
        }

    def stop_and_compile(self, session_id: str) -> dict[str, Any]:
        sess = self._sessions.get(session_id)
        if sess is None:
            raise KeyError(f"Recorder session '{session_id}' not found")
        sess["active"] = False
        nodes = compile_recorded_events_to_nodes(sess["events"])
        return {
            "session_id": session_id,
            "mode": sess["mode"],
            "event_count": len(sess["events"]),
            "node_count": len(nodes),
            "nodes": nodes,
        }


def compile_recorded_events_to_nodes(events: list[RecordedEvent]) -> list[dict[str, Any]]:
    """Compile raw recorded UI events into clean AstronRPA workflow nodes."""
    nodes: list[dict[str, Any]] = []
    browser_opened = False

    for idx, ev in enumerate(events, start=1):
        if ev.target == "web":
            if ev.action == "navigate" or (not browser_opened and ev.url):
                nodes.append(
                    {
                        "id": f"rec_node_{len(nodes) + 1}",
                        "atomic_id": "BrowserSoftware.browser_open",
                        "title": f"打开网页 {ev.url[:40]}",
                        "params": {"url": ev.url, "browser_type": "chromium"},
                        "output": "browser_obj",
                    }
                )
                browser_opened = True
                if ev.action == "navigate":
                    continue
            if ev.action == "click":
                nodes.append(
                    {
                        "id": f"rec_node_{len(nodes) + 1}",
                        "atomic_id": "BrowserElement.click",
                        "title": f"点击网页元素 {ev.text or ev.selector[:30]}",
                        "params": {"browser_obj": "{{browser_obj}}", "selector": ev.selector},
                    }
                )
            elif ev.action == "input":
                nodes.append(
                    {
                        "id": f"rec_node_{len(nodes) + 1}",
                        "atomic_id": "BrowserElement.input",
                        "title": f"网页输入 {ev.selector[:30]}",
                        "params": {"browser_obj": "{{browser_obj}}", "selector": ev.selector, "fill_input": ev.value},
                    }
                )
            elif ev.action == "scroll":
                nodes.append(
                    {
                        "id": f"rec_node_{len(nodes) + 1}",
                        "atomic_id": "BrowserElement.scroll",
                        "title": "滚动网页",
                        "params": {"browser_obj": "{{browser_obj}}", "direction": ev.value or "down"},
                    }
                )
        else:
            if ev.action == "click":
                nodes.append(
                    {
                        "id": f"rec_node_{len(nodes) + 1}",
                        "atomic_id": "WinEle.click_element",
                        "title": f"点击桌面控件 {ev.text or ev.window_title or f'step_{idx}'}",
                        "params": {"window_title": ev.window_title, "selector": ev.selector, "x": ev.x, "y": ev.y},
                    }
                )
            elif ev.action == "input":
                nodes.append(
                    {
                        "id": f"rec_node_{len(nodes) + 1}",
                        "atomic_id": "WinEle.input_text_ele",
                        "title": f"桌面输入 {ev.selector or ev.window_title}",
                        "params": {"window_title": ev.window_title, "selector": ev.selector, "text": ev.value},
                    }
                )
            elif ev.action == "hotkey":
                nodes.append(
                    {
                        "id": f"rec_node_{len(nodes) + 1}",
                        "atomic_id": "Keyboard.hotkey",
                        "title": f"快捷键 {ev.value}",
                        "params": {"keys": ev.value},
                    }
                )
    return nodes
