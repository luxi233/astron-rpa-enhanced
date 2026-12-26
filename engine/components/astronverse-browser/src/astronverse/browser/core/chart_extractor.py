"""获取图表元素数据指令集（折线图/柱状图、饼状图）。

支持自动探测主流前端图表引擎实例（ECharts、Highcharts、Chart.js）与 SVG 节点，
并在无实例句柄时自动降级为 Canvas/容器悬停 Tooltip 扫描提取。

包含 2 条原子指令：
1. ChartDataExtractor.extract_line_bar_chart — 获取图表元素数据-折线图/柱状图
2. ChartDataExtractor.extract_pie_chart      — 获取图表元素数据-饼状图
"""

from __future__ import annotations

import json
from typing import Any, Callable

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta
from astronverse.actionlib.atomic import atomicMg

_JS_FIND_CHART_EL = r"""
function __findChartEl(selector) {
  const sel = String(selector || "").trim();
  if (!sel) {
    return (
      document.querySelector("[_echarts_instance_]") ||
      document.querySelector(".highcharts-container") ||
      document.querySelector("canvas") ||
      document.querySelector("svg")
    );
  }
  if (sel.startsWith("/") || sel.startsWith("(")) {
    return document.evaluate(sel, document, null, XPathResult.FIRST_ORDERED_NODE_TYPE, null).singleNodeValue;
  }
  return document.querySelector(sel);
}
function __findEChartsInstance(el) {
  if (!el) return null;
  let cur = el;
  while (cur && cur !== document.body) {
    if (window.echarts && typeof window.echarts.getInstanceByDom === "function") {
      const inst = window.echarts.getInstanceByDom(cur);
      if (inst) return inst;
    }
    if (cur.__echarts_instance__) return cur.__echarts_instance__;
    cur = cur.parentElement;
  }
  if (el.querySelector && window.echarts && typeof window.echarts.getInstanceByDom === "function") {
    const child = el.querySelector("[_echarts_instance_]");
    if (child) {
      const inst = window.echarts.getInstanceByDom(child);
      if (inst) return inst;
    }
  }
  return null;
}
function __findHighcharts(el) {
  if (!window.Highcharts || !Array.isArray(window.Highcharts.charts)) return null;
  for (const ch of window.Highcharts.charts) {
    if (!ch || !ch.renderTo) continue;
    if (ch.renderTo === el || ch.renderTo.contains(el) || (el && el.contains && el.contains(ch.renderTo))) {
      return ch;
    }
  }
  return null;
}
function __findChartJs(el) {
  if (!window.Chart) return null;
  const canvas = (el && el.tagName === "CANVAS") ? el : (el && el.querySelector ? el.querySelector("canvas") : null);
  if (!canvas) return null;
  if (typeof window.Chart.getChart === "function") {
    const inst = window.Chart.getChart(canvas);
    if (inst) return inst;
  }
  return canvas.__chartjs__ || null;
}
function __readTooltipText(tooltipSelector) {
  const candidates = [];
  if (tooltipSelector) {
    document.querySelectorAll(tooltipSelector).forEach((n) => candidates.push(n));
  } else {
    document.querySelectorAll('[class*="tooltip"], [role="tooltip"]').forEach((n) => candidates.push(n));
  }
  for (const node of candidates) {
    const st = window.getComputedStyle(node);
    if (!st || st.display === "none" || st.visibility === "hidden" || parseFloat(st.opacity) <= 0.05) continue;
    const txt = String(node.innerText || node.textContent || "").trim();
    if (txt) return txt;
  }
  return "";
}
"""


def _eval_chart_js(
    browser_obj: Any,
    js_body: str,
    frame_url_match: str = "",
    js_executor: Callable[[str], Any] | None = None,
) -> Any:
    wrapped = f"(() => {{\n{_JS_FIND_CHART_EL}\n{js_body}\n}})()"
    if callable(js_executor):
        raw = js_executor(wrapped)
    elif browser_obj is not None and hasattr(browser_obj, "send_browser_extension"):
        payload: dict[str, Any] = {"code": wrapped, "url": getattr(browser_obj, "url", "") or ""}
        if str(frame_url_match or "").strip():
            payload["frameUrlMatch"] = str(frame_url_match).strip()
        resp = browser_obj.send_browser_extension(
            browser_type=getattr(browser_obj, "browser_type", None),
            key="runJS",
            data=payload,
        )
        if isinstance(resp, dict) and isinstance(resp.get("data"), dict) and "result" in resp["data"]:
            raw = resp["data"]["result"]
        else:
            raw = resp
    elif browser_obj is not None and hasattr(browser_obj, "evaluate"):
        raw = browser_obj.evaluate(wrapped)
    elif isinstance(browser_obj, str) and browser_obj.strip():
        from astronverse.browser.core.cdp_backend import _DEFAULT_MANAGER

        raw = _DEFAULT_MANAGER.evaluate(browser_obj.strip(), wrapped)
    else:
        raise ValueError("必须提供有效的 browser_obj、受控浏览器会话 ID 或 js_executor")

    if isinstance(raw, str):
        s = raw.strip()
        if (s.startswith("{") and s.endswith("}")) or (s.startswith("[") and s.endswith("]")):
            try:
                return json.loads(s)
            except Exception:
                return raw
    return raw


def _build_line_bar_rows(x_axis: list[Any], series: list[dict[str, Any]]) -> list[dict[str, Any]]:
    max_len = len(x_axis)
    for s in series:
        data = s.get("data") or []
        if len(data) > max_len:
            max_len = len(data)
    rows: list[dict[str, Any]] = []
    for i in range(max_len):
        row: dict[str, Any] = {"category": x_axis[i] if i < len(x_axis) else str(i)}
        for idx, s in enumerate(series):
            sname = str(s.get("name") or f"series_{idx + 1}")
            data = s.get("data") or []
            val = data[i] if i < len(data) else None
            if isinstance(val, dict) and "value" in val:
                val = val["value"]
            row[sname] = val
        rows.append(row)
    return rows


def _normalize_pie_slices(slices: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], float]:
    cleaned: list[dict[str, Any]] = []
    total = 0.0
    for item in slices:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        raw_val = item.get("value")
        num_val: float | None = None
        if isinstance(raw_val, (int, float)):
            num_val = float(raw_val)
        elif isinstance(raw_val, str):
            try:
                num_val = float(raw_val.replace(",", "").strip())
            except ValueError:
                num_val = None
        if num_val is not None:
            total += num_val
        cleaned.append(
            {
                "name": name,
                "value": num_val if num_val is not None else raw_val,
                "percent": item.get("percent"),
            }
        )

    for entry in cleaned:
        if entry["percent"] is None and total > 0 and isinstance(entry["value"], (int, float)):
            entry["percent"] = round((float(entry["value"]) / total) * 100.0, 2)
    return cleaned, round(total, 6)


class ChartDataExtractor:
    """获取网页图表元素数据指令集（折线图/柱状图、饼状图）。"""

    @staticmethod
    @atomicMg.atomic(
        "ChartDataExtractor",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("selector", types="Str", required=False),
            atomicMg.param(
                "extract_mode",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.SELECT.value,
                    params={
                        "filters": [
                            {"label": "自动探测引擎并降级悬停 (auto)", "value": "auto"},
                            {"label": "仅图表实例数据 (instance)", "value": "instance"},
                            {"label": "仅悬停 Tooltip 扫描 (tooltip)", "value": "tooltip"},
                        ]
                    },
                ),
                required=False,
            ),
            atomicMg.param("tooltip_selector", types="Str", required=False),
            atomicMg.param("sample_steps", types="Int", required=False),
            atomicMg.param("frame_url_match", types="Str", required=False),
        ],
        outputList=[atomicMg.param("chart_data", types="Dict")],
    )
    def extract_line_bar_chart(
        browser_obj: Any,
        selector: str = "",
        extract_mode: str = "auto",
        tooltip_selector: str = "",
        sample_steps: int = 24,
        frame_url_match: str = "",
        js_executor: Callable[[str], Any] | None = None,
    ) -> dict[str, Any]:
        """获取网页折线图/柱状图数据（支持 ECharts、Highcharts、Chart.js、SVG 及悬停 Tooltip 扫描）。"""
        mode = str(extract_mode or "auto").strip().lower()
        steps = max(4, min(200, int(sample_steps or 24)))
        js_body = (
            f"const el = __findChartEl({json.dumps(str(selector or ''))});"
            "if (!el) return { found: false, error: '未找到图表元素' };"
            f"const mode = {json.dumps(mode)};"
            "if (mode !== 'tooltip') {"
            "  const ec = __findEChartsInstance(el);"
            "  if (ec && typeof ec.getOption === 'function') {"
            "    const opt = ec.getOption() || {};"
            "    const titleObj = Array.isArray(opt.title) ? opt.title[0] : opt.title;"
            "    const xObj = Array.isArray(opt.xAxis) ? opt.xAxis[0] : opt.xAxis;"
            "    const xData = (xObj && Array.isArray(xObj.data)) ? xObj.data : [];"
            "    const series = (Array.isArray(opt.series) ? opt.series : []).map((s) => ({"
            "      name: String(s.name || ''), type: String(s.type || ''), data: Array.isArray(s.data) ? s.data : []"
            "    }));"
            "    return { found: true, engine: 'echarts', title: String((titleObj && titleObj.text) || ''), x_axis: xData, series, tooltips: [] };"
            "  }"
            "  const hc = __findHighcharts(el);"
            "  if (hc) {"
            "    const xCats = (hc.xAxis && hc.xAxis[0] && Array.isArray(hc.xAxis[0].categories)) ? hc.xAxis[0].categories : [];"
            "    const series = (hc.series || []).map((s) => ({"
            "      name: String(s.name || ''), type: String(s.type || ''), data: (s.data || []).map((pt) => (pt && pt.y !== undefined ? pt.y : pt))"
            "    }));"
            "    return { found: true, engine: 'highcharts', title: String((hc.title && hc.title.textStr) || ''), x_axis: xCats, series, tooltips: [] };"
            "  }"
            "  const cj = __findChartJs(el);"
            "  if (cj && cj.data) {"
            "    const labels = Array.isArray(cj.data.labels) ? cj.data.labels : [];"
            "    const series = (Array.isArray(cj.data.datasets) ? cj.data.datasets : []).map((d) => ({"
            "      name: String(d.label || ''), type: String(d.type || (cj.config && cj.config.type) || ''), data: Array.isArray(d.data) ? d.data : []"
            "    }));"
            "    return { found: true, engine: 'chartjs', title: '', x_axis: labels, series, tooltips: [] };"
            "  }"
            "}"
            "if (mode === 'instance') return { found: false, error: '未检测到 ECharts/Highcharts/Chart.js 图表实例' };"
            "const rect = el.getBoundingClientRect();"
            "const target = (el.tagName === 'CANVAS') ? el : (el.querySelector('canvas') || el);"
            "const seen = new Set(); const tooltips = [];"
            f"for (let i = 0; i < {steps}; i++) {{"
            f"  const ratio = (i + 0.5) / {steps};"
            "  const cx = rect.left + rect.width * (0.08 + 0.84 * ratio);"
            "  const cy = rect.top + rect.height * 0.5;"
            "  target.dispatchEvent(new MouseEvent('mousemove', { bubbles: true, cancelable: true, clientX: cx, clientY: cy }));"
            f"  const txt = __readTooltipText({json.dumps(str(tooltip_selector or ''))});"
            "  if (txt && !seen.has(txt)) { seen.add(txt); tooltips.push(txt); }"
            "}"
            "return { found: true, engine: 'tooltip_sweep', title: '', x_axis: [], series: [], tooltips };"
        )
        raw = _eval_chart_js(browser_obj, js_body, frame_url_match=frame_url_match, js_executor=js_executor)
        if not isinstance(raw, dict) or not raw.get("found"):
            err = raw.get("error") if isinstance(raw, dict) else "未知返回"
            raise LookupError(f"获取折线图/柱状图数据失败: {err}")

        x_axis = list(raw.get("x_axis") or [])
        series = list(raw.get("series") or [])
        return {
            "chart_type": "line_bar",
            "engine": str(raw.get("engine") or "unknown"),
            "title": str(raw.get("title") or ""),
            "x_axis": x_axis,
            "series": series,
            "rows": _build_line_bar_rows(x_axis, series),
            "tooltips": list(raw.get("tooltips") or []),
        }

    @staticmethod
    @atomicMg.atomic(
        "ChartDataExtractor",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("selector", types="Str", required=False),
            atomicMg.param(
                "extract_mode",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.SELECT.value,
                    params={
                        "filters": [
                            {"label": "自动探测引擎并降级悬停 (auto)", "value": "auto"},
                            {"label": "仅图表实例数据 (instance)", "value": "instance"},
                            {"label": "仅悬停 Tooltip 扫描 (tooltip)", "value": "tooltip"},
                        ]
                    },
                ),
                required=False,
            ),
            atomicMg.param("tooltip_selector", types="Str", required=False),
            atomicMg.param("angle_steps", types="Int", required=False),
            atomicMg.param("frame_url_match", types="Str", required=False),
        ],
        outputList=[atomicMg.param("chart_data", types="Dict")],
    )
    def extract_pie_chart(
        browser_obj: Any,
        selector: str = "",
        extract_mode: str = "auto",
        tooltip_selector: str = "",
        angle_steps: int = 24,
        frame_url_match: str = "",
        js_executor: Callable[[str], Any] | None = None,
    ) -> dict[str, Any]:
        """获取网页饼状图数据（支持 ECharts、Highcharts、Chart.js 及环形悬停 Tooltip 扫描）。"""
        mode = str(extract_mode or "auto").strip().lower()
        steps = max(6, min(180, int(angle_steps or 24)))
        js_body = (
            f"const el = __findChartEl({json.dumps(str(selector or ''))});"
            "if (!el) return { found: false, error: '未找到饼状图元素' };"
            f"const mode = {json.dumps(mode)};"
            "if (mode !== 'tooltip') {"
            "  const ec = __findEChartsInstance(el);"
            "  if (ec && typeof ec.getOption === 'function') {"
            "    const opt = ec.getOption() || {};"
            "    const titleObj = Array.isArray(opt.title) ? opt.title[0] : opt.title;"
            "    const pieSeries = (Array.isArray(opt.series) ? opt.series : []).find((s) => String(s.type || '').toLowerCase() === 'pie') || (opt.series && opt.series[0]);"
            "    const rawData = (pieSeries && Array.isArray(pieSeries.data)) ? pieSeries.data : [];"
            "    const slices = rawData.map((d, idx) => (typeof d === 'object' && d !== null) ? { name: String(d.name || idx), value: d.value } : { name: String(idx), value: d });"
            "    return { found: true, engine: 'echarts', title: String((titleObj && titleObj.text) || ''), slices, tooltips: [] };"
            "  }"
            "  const hc = __findHighcharts(el);"
            "  if (hc && hc.series && hc.series[0]) {"
            "    const slices = (hc.series[0].data || []).map((pt, idx) => ({ name: String((pt && pt.name) || idx), value: pt && pt.y, percent: pt && pt.percentage !== undefined ? Number(pt.percentage.toFixed(2)) : null }));"
            "    return { found: true, engine: 'highcharts', title: String((hc.title && hc.title.textStr) || ''), slices, tooltips: [] };"
            "  }"
            "  const cj = __findChartJs(el);"
            "  if (cj && cj.data) {"
            "    const labels = Array.isArray(cj.data.labels) ? cj.data.labels : [];"
            "    const ds = (Array.isArray(cj.data.datasets) && cj.data.datasets[0]) ? cj.data.datasets[0].data : [];"
            "    const slices = (ds || []).map((v, idx) => ({ name: String(labels[idx] !== undefined ? labels[idx] : idx), value: v }));"
            "    return { found: true, engine: 'chartjs', title: '', slices, tooltips: [] };"
            "  }"
            "}"
            "if (mode === 'instance') return { found: false, error: '未检测到 ECharts/Highcharts/Chart.js 饼状图实例' };"
            "const rect = el.getBoundingClientRect();"
            "const target = (el.tagName === 'CANVAS') ? el : (el.querySelector('canvas') || el);"
            "const cx0 = rect.left + rect.width / 2, cy0 = rect.top + rect.height / 2;"
            "const rad = Math.min(rect.width, rect.height) * 0.32;"
            "const seen = new Set(); const tooltips = [];"
            f"for (let i = 0; i < {steps}; i++) {{"
            f"  const theta = (2 * Math.PI * i) / {steps};"
            "  const cx = cx0 + Math.cos(theta) * rad, cy = cy0 + Math.sin(theta) * rad;"
            "  target.dispatchEvent(new MouseEvent('mousemove', { bubbles: true, cancelable: true, clientX: cx, clientY: cy }));"
            f"  const txt = __readTooltipText({json.dumps(str(tooltip_selector or ''))});"
            "  if (txt && !seen.has(txt)) { seen.add(txt); tooltips.push(txt); }"
            "}"
            "return { found: true, engine: 'tooltip_sweep', title: '', slices: [], tooltips };"
        )
        raw = _eval_chart_js(browser_obj, js_body, frame_url_match=frame_url_match, js_executor=js_executor)
        if not isinstance(raw, dict) or not raw.get("found"):
            err = raw.get("error") if isinstance(raw, dict) else "未知返回"
            raise LookupError(f"获取饼状图数据失败: {err}")

        slices, total = _normalize_pie_slices(list(raw.get("slices") or []))
        return {
            "chart_type": "pie",
            "engine": str(raw.get("engine") or "unknown"),
            "title": str(raw.get("title") or ""),
            "total": total,
            "slices": slices,
            "tooltips": list(raw.get("tooltips") or []),
        }
