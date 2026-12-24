"""Task Capture: convert recorded desktop/web operation traces into Word SOP docs and Workflow DSL drafts."""

from __future__ import annotations

import datetime
from pathlib import Path
from typing import Any

import yaml
from docx import Document
from docx.shared import Inches
from pydantic import BaseModel, Field


class CaptureEvent(BaseModel):
    """Single user interaction recorded during a Task Capture session."""

    action: str  # open_url | click | input | select_date | wait | custom
    title: str = ""
    selector: str = ""
    anchor_text: str = ""
    value: Any = None
    url: str = ""
    screenshot_path: str = ""
    notes: str = ""
    timestamp: float | None = None


class TaskCaptureExporter:
    """Exports captured operation traces to a formatted Word (.docx) SOP and Workflow DSL v1.0 draft."""

    @staticmethod
    def generate_sop_docx(
        title: str,
        events: list[CaptureEvent | dict[str, Any]],
        output_docx_path: Path | str,
        author: str = "AstronRPA Task Capture",
        description: str = "",
    ) -> dict[str, Any]:
        """Generate a business Standard Operating Procedure (.docx) with step table and embedded screenshots."""
        parsed = [e if isinstance(e, CaptureEvent) else CaptureEvent.model_validate(e) for e in events]
        out_path = Path(output_docx_path).resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)

        doc = Document()
        doc.add_heading(title, level=0)
        if description:
            doc.add_paragraph(description)

        meta_tbl = doc.add_table(rows=3, cols=2)
        meta_rows = [
            ("文档作者", author),
            ("生成时间", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
            ("总操作步骤数", str(len(parsed))),
        ]
        for idx, (k, v) in enumerate(meta_rows):
            meta_tbl.cell(idx, 0).text = k
            meta_tbl.cell(idx, 1).text = v

        doc.add_heading("操作步骤明细", level=1)
        step_tbl = doc.add_table(rows=1, cols=4)
        hdr = step_tbl.rows[0].cells
        hdr[0].text = "序号"
        hdr[1].text = "动作"
        hdr[2].text = "目标 / 选择器"
        hdr[3].text = "输入值 / 说明"

        embedded_images = 0
        for idx, ev in enumerate(parsed, start=1):
            row = step_tbl.add_row().cells
            row[0].text = str(idx)
            row[1].text = ev.title or ev.action
            row[2].text = ev.url or ev.selector or ev.anchor_text or "-"
            row[3].text = str(ev.value if ev.value is not None else (ev.notes or "-"))

        doc.add_heading("分步图文说明", level=1)
        for idx, ev in enumerate(parsed, start=1):
            doc.add_heading(f"步骤 {idx}：{ev.title or ev.action}", level=2)
            detail_parts = [f"动作类型：{ev.action}"]
            if ev.url:
                detail_parts.append(f"页面地址：{ev.url}")
            if ev.selector:
                detail_parts.append(f"定位选择器：{ev.selector}")
            if ev.anchor_text:
                detail_parts.append(f"锚点文本：{ev.anchor_text}")
            if ev.value is not None:
                detail_parts.append(f"操作值：{ev.value}")
            if ev.notes:
                detail_parts.append(f"备注：{ev.notes}")
            doc.add_paragraph("；".join(detail_parts))

            if ev.screenshot_path:
                img_path = Path(ev.screenshot_path)
                if img_path.is_file():
                    doc.add_picture(str(img_path), width=Inches(5.2))
                    embedded_images += 1

        doc.save(str(out_path))
        return {
            "output_path": str(out_path),
            "title": title,
            "step_count": len(parsed),
            "embedded_images": embedded_images,
        }

    @staticmethod
    def generate_dsl_draft(
        flow_id: str,
        name: str,
        events: list[CaptureEvent | dict[str, Any]],
        description: str = "",
    ) -> str:
        """Compile recorded interaction events into a clean Astron Workflow DSL v1.0 YAML draft."""
        parsed = [e if isinstance(e, CaptureEvent) else CaptureEvent.model_validate(e) for e in events]
        has_web = any(e.action in {"open_url", "click", "input", "select_date"} for e in parsed)

        vars_map: dict[str, Any] = {}
        steps: list[dict[str, Any]] = []
        if has_web:
            steps.append(
                {
                    "id": "launch_browser",
                    "name": "启动受控浏览器",
                    "use": "ControlledBrowser.launch_browser",
                    "with": {"headless": False},
                    "out": "browser_session_id",
                    "on_error": "retry",
                    "retries": 1,
                }
            )

        for idx, ev in enumerate(parsed, start=1):
            step_id = f"step_{idx}"
            act = ev.action.strip().lower()
            if act == "open_url":
                url_var = f"url_{idx}"
                vars_map[url_var] = {"type": "Str", "default": ev.url or "https://example.com"}
                steps.append(
                    {
                        "id": step_id,
                        "name": ev.title or f"打开页面 {idx}",
                        "use": "ControlledBrowser.open_url",
                        "with": {"session_id": "${browser_session_id}", "url": f"${{{url_var}}}"},
                        "on_error": "retry",
                        "retries": 2,
                    }
                )
            elif act == "click":
                steps.append(
                    {
                        "id": step_id,
                        "name": ev.title or f"点击元素 {idx}",
                        "use": "SmartLocator.smart_locate_or_repair",
                        "with": {
                            "session_id": "${browser_session_id}",
                            "selector": ev.selector or "button",
                            "anchor_text": ev.anchor_text or ev.title,
                            "click_after": True,
                        },
                        "on_error": "retry",
                        "retries": 2,
                    }
                )
            elif act == "select_date":
                steps.append(
                    {
                        "id": step_id,
                        "name": ev.title or f"选择日期 {idx}",
                        "use": "SmartLocator.select_date_picker",
                        "with": {
                            "session_id": "${browser_session_id}",
                            "selector": ev.selector or "input[type='date']",
                            "target_date": str(ev.value or "2026-12-23"),
                        },
                        "on_error": "retry",
                        "retries": 2,
                    }
                )
            else:
                steps.append(
                    {
                        "id": step_id,
                        "name": ev.title or f"执行自定义脚本 {idx}",
                        "use": "ControlledBrowser.execute_js",
                        "with": {
                            "session_id": "${browser_session_id}",
                            "script": f"() => ({ {'action': act, 'selector': ev.selector, 'value': ev.value}!r})",
                        },
                        "on_error": "continue",
                    }
                )

        doc: dict[str, Any] = {
            "version": "1.0",
            "id": flow_id,
            "name": name,
        }
        if description:
            doc["description"] = description
        if vars_map:
            doc["vars"] = vars_map
        doc["steps"] = steps
        return yaml.safe_dump(doc, allow_unicode=True, sort_keys=False)


class TaskCaptureExportRequest(BaseModel):
    flow_id: str = "captured_flow"
    title: str
    description: str = ""
    author: str = "AstronRPA Task Capture"
    events: list[CaptureEvent] = Field(default_factory=list)
    export_docx: bool = True
    token: str | None = None
