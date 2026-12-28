"""Visual Custom Dialog Form Designer schema validator, HTML renderer, and atomic node compiler."""

from __future__ import annotations

import html
import re
from typing import Any

SUPPORTED_FIELD_TYPES = {"text", "password", "number", "textarea", "select", "checkbox", "date", "file"}


def normalize_form_schema(schema: dict[str, Any]) -> dict[str, Any]:
    title = str(schema.get("title") or "自定义参数表单").strip()
    description = str(schema.get("description") or "").strip()
    raw_fields = schema.get("fields") or []
    fields: list[dict[str, Any]] = []
    for idx, f in enumerate(raw_fields):
        if not isinstance(f, dict):
            continue
        ftype = str(f.get("type") or "text").strip().lower()
        if ftype not in SUPPORTED_FIELD_TYPES:
            ftype = "text"
        name = str(f.get("name") or f"field_{idx + 1}").strip()
        fields.append(
            {
                "name": name,
                "label": str(f.get("label") or name).strip(),
                "type": ftype,
                "required": bool(f.get("required", False)),
                "default": f.get("default", False if ftype == "checkbox" else ""),
                "placeholder": str(f.get("placeholder") or ""),
                "options": [str(o) for o in (f.get("options") or [])],
                "regex": str(f.get("regex") or ""),
            }
        )
    return {"title": title, "description": description, "fields": fields}


def validate_form_submission(schema: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
    """Validate submitted user input against a CustomFormSchema."""
    norm = normalize_form_schema(schema)
    vals = dict(values or {})
    errors: list[dict[str, str]] = []
    cleaned: dict[str, Any] = {}

    for f in norm["fields"]:
        name = f["name"]
        raw = vals.get(name, f["default"])
        ftype = f["type"]

        if f["required"] and (raw is None or (isinstance(raw, str) and not raw.strip())):
            errors.append({"field": name, "error": f"字段「{f['label']}」为必填项"})
            continue

        if ftype == "number" and raw not in (None, ""):
            try:
                raw = float(raw) if "." in str(raw) else int(raw)
            except ValueError:
                errors.append({"field": name, "error": f"字段「{f['label']}」必须为数字"})
                continue
        elif ftype == "checkbox":
            raw = bool(raw)
        elif ftype == "select" and f["options"] and raw not in (None, "") and str(raw) not in f["options"]:
            errors.append({"field": name, "error": f"字段「{f['label']}」取值不在可选项中"})
            continue

        if f["regex"] and raw not in (None, "") and not re.search(f["regex"], str(raw)):
            errors.append({"field": name, "error": f"字段「{f['label']}」格式不符合校验规则"})
            continue

        cleaned[name] = raw

    return {"valid": len(errors) == 0, "errors": errors, "values": cleaned}


def compile_form_to_atomic_and_html(schema: dict[str, Any], output_var: str = "form_data") -> dict[str, Any]:
    """Compile a visual custom dialog schema into a ready-to-insert AstronRPA Dialog node + HTML preview."""
    norm = normalize_form_schema(schema)
    node = {
        "id": "custom_form_dialog",
        "atomic_id": "Dialog.custom_box",
        "title": f"弹窗表单：{norm['title']}",
        "params": {
            "box_title": norm["title"],
            "description": norm["description"],
            "fields": norm["fields"],
        },
        "output": output_var,
    }

    rows_html: list[str] = []
    for f in norm["fields"]:
        lbl = html.escape(f["label"])
        req = ' <span style="color:#ef4444">*</span>' if f["required"] else ""
        nm = html.escape(f["name"])
        ph = html.escape(f["placeholder"])
        if f["type"] == "select":
            opts = "".join(f"<option value='{html.escape(o)}'>{html.escape(o)}</option>" for o in f["options"])
            ctrl = f"<select name='{nm}'>{opts}</select>"
        elif f["type"] == "textarea":
            ctrl = f"<textarea name='{nm}' placeholder='{ph}'></textarea>"
        elif f["type"] == "checkbox":
            ctrl = f"<input type='checkbox' name='{nm}' />"
        else:
            itype = "text" if f["type"] == "file" else f["type"]
            ctrl = f"<input type='{itype}' name='{nm}' placeholder='{ph}' />"
        rows_html.append(f"<div class='field'><label>{lbl}{req}</label>{ctrl}</div>")

    preview_html = (
        f"<form class='astron-custom-form'><h3>{html.escape(norm['title'])}</h3>"
        + (f"<p>{html.escape(norm['description'])}</p>" if norm["description"] else "")
        + "".join(rows_html)
        + "<button type='submit'>确认提交</button></form>"
    )
    return {"schema": norm, "node": node, "preview_html": preview_html}
