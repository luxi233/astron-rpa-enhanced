"""Self-contained HTML & formal DOCX deliverable report exporter for RPA automation outputs."""

from __future__ import annotations

import html
import json
from datetime import datetime
from pathlib import Path
from typing import Any

from astronverse.actionlib import AtomicLevel
from astronverse.actionlib.atomic import atomicMg


def _parse_json_list(val: Any) -> list[dict[str, Any]]:
    if not val:
        return []
    if isinstance(val, str):
        parsed = json.loads(val)
        return parsed if isinstance(parsed, list) else []
    return list(val) if isinstance(val, list) else []


class ReportExportExt:
    """Render structured KPIs, prose sections, and tables into polished self-contained HTML or DOCX reports."""

    @staticmethod
    @atomicMg.atomic(
        "ReportExportExt",
        inputList=[
            atomicMg.param("title", types="Str"),
            atomicMg.param("output_path", types="Str"),
            atomicMg.param("subtitle", types="Str", required=False),
            atomicMg.param("kpis", types="Any", required=False, level=AtomicLevel.NORMAL),
            atomicMg.param("sections", types="Any", required=False, level=AtomicLevel.NORMAL),
            atomicMg.param("tables", types="Any", required=False, level=AtomicLevel.NORMAL),
        ],
        outputList=[atomicMg.param("export_result", types="Dict")],
    )
    def export_html_report(
        title: str,
        output_path: str,
        subtitle: str = "",
        kpis: list[dict[str, Any]] | str | None = None,
        sections: list[dict[str, Any]] | str | None = None,
        tables: list[dict[str, Any]] | str | None = None,
    ) -> dict[str, Any]:
        """Generate a zero-CDN, self-contained HTML business report with KPI cards, sections, and tables."""
        kpi_list = _parse_json_list(kpis)
        sec_list = _parse_json_list(sections)
        tbl_list = _parse_json_list(tables)
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        kpi_html = ""
        if kpi_list:
            cards = []
            for k in kpi_list:
                label = html.escape(str(k.get("label", "")))
                value = html.escape(str(k.get("value", "")))
                delta = html.escape(str(k.get("delta", "")))
                delta_html = f'<div class="kpi-delta">{delta}</div>' if delta else ""
                cards.append(f'<div class="kpi-card"><div class="kpi-label">{label}</div><div class="kpi-value">{value}</div>{delta_html}</div>')
            kpi_html = f'<section class="kpi-grid">{"".join(cards)}</section>'

        sec_html_parts = []
        for s in sec_list:
            h = html.escape(str(s.get("heading", "")))
            body = html.escape(str(s.get("body", ""))).replace("\n", "<br/>")
            sec_html_parts.append(f'<section class="card"><h2>{h}</h2><p>{body}</p></section>')

        tbl_html_parts = []
        for t in tbl_list:
            t_title = html.escape(str(t.get("title", "")))
            headers = [str(c) for c in (t.get("headers") or [])]
            rows = t.get("rows") or []
            thead = "".join(f"<th>{html.escape(h)}</th>" for h in headers)
            tbody_rows = []
            for r in rows:
                cells = "".join(f"<td>{html.escape(str(c))}</td>" for c in (r if isinstance(r, list) else [r.get(h, "") for h in headers]))
                tbody_rows.append(f"<tr>{cells}</tr>")
            title_tag = f"<h2>{t_title}</h2>" if t_title else ""
            tbl_html_parts.append(
                f'<section class="card">{title_tag}<table><thead><tr>{thead}</tr></thead><tbody>{"".join(tbody_rows)}</tbody></table></section>'
            )

        doc = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>{html.escape(title)}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif; margin: 0; background: #f8fafc; color: #0f172a; line-height: 1.6; }}
  .wrap {{ max-width: 980px; margin: 28px auto; padding: 0 20px; }}
  header {{ background: linear-gradient(135deg, #1e3a8a, #2563eb); color: #fff; padding: 28px 32px; border-radius: 12px; margin-bottom: 20px; }}
  header h1 {{ margin: 0 0 6px; font-size: 24px; }}
  header .sub {{ opacity: 0.9; font-size: 13px; }}
  .kpi-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 14px; margin-bottom: 20px; }}
  .kpi-card {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 16px; }}
  .kpi-label {{ font-size: 12px; color: #64748b; }}
  .kpi-value {{ font-size: 24px; font-weight: 700; margin-top: 4px; color: #0f172a; }}
  .kpi-delta {{ font-size: 12px; color: #059669; margin-top: 4px; }}
  .card {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 20px 24px; margin-bottom: 16px; }}
  .card h2 {{ margin: 0 0 10px; font-size: 16px; color: #1e293b; border-left: 3px solid #2563eb; padding-left: 10px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ border: 1px solid #e2e8f0; padding: 8px 10px; text-align: left; }}
  th {{ background: #f1f5f9; font-weight: 600; }}
  footer {{ text-align: center; font-size: 12px; color: #94a3b8; margin: 24px 0; }}
</style>
</head>
<body>
  <div class="wrap">
    <header>
      <h1>{html.escape(title)}</h1>
      <div class="sub">{html.escape(subtitle) if subtitle else "AstronRPA 自动化交付报告"} · 生成时间：{ts}</div>
    </header>
    {kpi_html}
    {"".join(sec_html_parts)}
    {"".join(tbl_html_parts)}
    <footer>Generated by AstronRPA ReportExportExt (Self-Contained HTML)</footer>
  </div>
</body>
</html>
"""
        dst = Path(output_path)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(doc, encoding="utf-8")
        return {
            "output_path": str(dst),
            "format": "html",
            "bytes": dst.stat().st_size,
            "kpi_count": len(kpi_list),
            "section_count": len(sec_list),
            "table_count": len(tbl_list),
        }

    @staticmethod
    @atomicMg.atomic(
        "ReportExportExt",
        inputList=[
            atomicMg.param("title", types="Str"),
            atomicMg.param("output_path", types="Str"),
            atomicMg.param("subtitle", types="Str", required=False),
            atomicMg.param("kpis", types="Any", required=False, level=AtomicLevel.NORMAL),
            atomicMg.param("sections", types="Any", required=False, level=AtomicLevel.NORMAL),
            atomicMg.param("tables", types="Any", required=False, level=AtomicLevel.NORMAL),
        ],
        outputList=[atomicMg.param("export_result", types="Dict")],
    )
    def export_docx_report(
        title: str,
        output_path: str,
        subtitle: str = "",
        kpis: list[dict[str, Any]] | str | None = None,
        sections: list[dict[str, Any]] | str | None = None,
        tables: list[dict[str, Any]] | str | None = None,
    ) -> dict[str, Any]:
        """Generate a formal .docx business report with cover heading, KPI summary table, sections, and data tables."""
        from docx import Document

        kpi_list = _parse_json_list(kpis)
        sec_list = _parse_json_list(sections)
        tbl_list = _parse_json_list(tables)

        doc = Document()
        doc.add_heading(title, level=0)
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        doc.add_paragraph(f"{subtitle or 'AstronRPA 自动化交付报告'}  |  生成时间：{ts}")

        if kpi_list:
            doc.add_heading("核心指标概览", level=1)
            kt = doc.add_table(rows=1, cols=3)
            hdr = kt.rows[0].cells
            hdr[0].text, hdr[1].text, hdr[2].text = "指标", "数值", "变化"
            for k in kpi_list:
                row = kt.add_row().cells
                row[0].text = str(k.get("label", ""))
                row[1].text = str(k.get("value", ""))
                row[2].text = str(k.get("delta", ""))

        for s in sec_list:
            doc.add_heading(str(s.get("heading", "")), level=1)
            for para_line in str(s.get("body", "")).splitlines():
                if para_line.strip():
                    doc.add_paragraph(para_line.strip())

        for t in tbl_list:
            if t.get("title"):
                doc.add_heading(str(t["title"]), level=1)
            headers = [str(c) for c in (t.get("headers") or [])]
            rows = t.get("rows") or []
            if headers:
                dt = doc.add_table(rows=1, cols=len(headers))
                for idx, h in enumerate(headers):
                    dt.rows[0].cells[idx].text = h
                for r in rows:
                    vals = r if isinstance(r, list) else [r.get(h, "") for h in headers]
                    rc = dt.add_row().cells
                    for idx, v in enumerate(vals[: len(headers)]):
                        rc[idx].text = str(v)

        dst = Path(output_path)
        dst.parent.mkdir(parents=True, exist_ok=True)
        doc.save(str(dst))
        return {
            "output_path": str(dst),
            "format": "docx",
            "bytes": dst.stat().st_size,
            "kpi_count": len(kpi_list),
            "section_count": len(sec_list),
            "table_count": len(tbl_list),
        }
