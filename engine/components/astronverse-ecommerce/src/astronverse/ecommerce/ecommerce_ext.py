"""Extended multi-platform e-commerce operations atomics (fulfillment, logistics, SKU, settlement)."""

from __future__ import annotations

import csv
import re
from collections import Counter, defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any

import requests
from astronverse.actionlib.atomic import atomicMg

_CARRIER_PATTERNS: list[tuple[str, str, re.Pattern[str]]] = [
    ("SF", "顺丰速运", re.compile(r"^SF\d{12,15}$", re.IGNORECASE)),
    ("JD", "京东物流", re.compile(r"^(JD|JDV|JDX)[A-Z0-9]{10,16}$", re.IGNORECASE)),
    ("JT", "极兔速递", re.compile(r"^JT\d{12,14}$", re.IGNORECASE)),
    ("YT", "圆通速递", re.compile(r"^(YT|YTO)\d{11,15}$", re.IGNORECASE)),
    ("ZTO", "中通快递", re.compile(r"^(73|75|78)\d{12}$")),
    ("STO", "申通快递", re.compile(r"^77\d{13}$")),
    ("YD", "韵达快递", re.compile(r"^(43|46|31)\d{11,13}$")),
    ("EMS", "中国邮政EMS", re.compile(r"^[A-Z]{2}\d{9}[A-Z]{2}$|^1[01]\d{11}$")),
]

_DEFECT_TAG_KEYWORDS: dict[str, list[str]] = {
    "物流慢": ["物流慢", "发货慢", "快递慢", "催发货", "很久没到"],
    "包装破损": ["破损", "压扁", "漏液", "碎了", "包装烂"],
    "发错货/漏发": ["发错", "漏发", "少发", "少件", "缺件"],
    "色差/质量差": ["色差", "质量差", "线头", "异味", "假货", "起球"],
    "尺码不符": ["尺码偏小", "尺码偏大", "码数不对", "不合身"],
    "客服态度": ["客服差", "不回复", "态度差", "敷衍"],
}


class EcommerceExt:
    """Extended e-commerce fulfillment, logistics, SKU, review alerting, and settlement atomics."""

    @staticmethod
    @atomicMg.atomic(
        "EcommerceExt",
        inputList=[atomicMg.param("tracking_no", types="Str")],
        outputList=[atomicMg.param("carrier_info", types="Dict")],
    )
    def detect_carrier_from_tracking(tracking_no: str) -> dict[str, Any]:
        """Auto-detect major Chinese courier carrier code and name from a tracking number."""
        num = str(tracking_no or "").strip()
        for code, cname, pat in _CARRIER_PATTERNS:
            if pat.match(num):
                return {"tracking_no": num, "carrier_code": code, "carrier_name": cname, "matched": True}
        return {"tracking_no": num, "carrier_code": "UNKNOWN", "carrier_name": "未知快递", "matched": False}

    @staticmethod
    @atomicMg.atomic(
        "EcommerceExt",
        inputList=[
            atomicMg.param("tracking_no", types="Str"),
            atomicMg.param("carrier_code", types="Str", required=False),
            atomicMg.param("api_url", types="Str", required=False),
            atomicMg.param("api_key", types="Str", required=False),
        ],
        outputList=[atomicMg.param("tracking_result", types="Dict")],
    )
    def query_express_tracking(
        tracking_no: str,
        carrier_code: str = "",
        api_url: str = "",
        api_key: str = "",
        _http_get: Callable[[str, dict[str, Any], dict[str, str]], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Query courier logistics status for a tracking number via configurable tracking API."""
        detected = EcommerceExt.detect_carrier_from_tracking(tracking_no=tracking_no)
        code = carrier_code.strip().upper() or detected["carrier_code"]
        endpoint = api_url.strip() or "https://www.kuaidi100.com/query"
        params = {"type": code.lower(), "postid": tracking_no.strip()}
        headers = {"Authorization": f"Bearer {api_key}"} if api_key.strip() else {}

        if _http_get is not None:
            raw = _http_get(endpoint, params, headers)
        else:
            resp = requests.get(endpoint, params=params, headers=headers, timeout=15)
            resp.raise_for_status()
            raw = resp.json()

        traces = raw.get("data") if isinstance(raw.get("data"), list) else []
        latest = traces[0] if traces else {}
        return {
            "tracking_no": tracking_no.strip(),
            "carrier_code": code,
            "carrier_name": detected["carrier_name"],
            "state": str(raw.get("state") or raw.get("status") or ""),
            "latest_time": str(latest.get("time") or latest.get("ftime") or ""),
            "latest_context": str(latest.get("context") or ""),
            "traces": traces,
        }

    @staticmethod
    @atomicMg.atomic(
        "EcommerceExt",
        inputList=[
            atomicMg.param("orders", types="List"),
            atomicMg.param("shipments", types="List"),
            atomicMg.param("amount_tolerance", types="Float", required=False),
        ],
        outputList=[atomicMg.param("reconcile_report", types="Dict")],
    )
    def reconcile_shipping_orders(
        orders: list[dict[str, Any]],
        shipments: list[dict[str, Any]],
        amount_tolerance: float = 0.01,
    ) -> dict[str, Any]:
        """Reconcile e-commerce orders against courier shipment records."""
        ship_map = {str(s.get("order_id") or "").strip(): s for s in shipments if str(s.get("order_id") or "").strip()}
        matched: list[dict[str, Any]] = []
        unshipped: list[dict[str, Any]] = []
        amount_mismatch: list[dict[str, Any]] = []
        seen_ids: set[str] = set()

        for order in orders:
            oid = str(order.get("order_id") or "").strip()
            seen_ids.add(oid)
            ship = ship_map.get(oid)
            if ship is None:
                unshipped.append(order)
                continue
            ord_amt = float(order.get("paid_amount", order.get("amount", 0.0)) or 0.0)
            ship_amt = float(ship.get("amount", ord_amt) or 0.0)
            if abs(ord_amt - ship_amt) > float(amount_tolerance):
                amount_mismatch.append({"order_id": oid, "order_amount": ord_amt, "shipment_amount": ship_amt, "diff": round(ord_amt - ship_amt, 2)})
            else:
                matched.append({"order_id": oid, "tracking_no": str(ship.get("tracking_no") or ""), "amount": ord_amt})

        orphan_shipments = [s for oid, s in ship_map.items() if oid not in seen_ids]
        return {
            "matched_count": len(matched),
            "unshipped_count": len(unshipped),
            "amount_mismatch_count": len(amount_mismatch),
            "orphan_shipment_count": len(orphan_shipments),
            "matched": matched,
            "unshipped": unshipped,
            "amount_mismatch": amount_mismatch,
            "orphan_shipments": orphan_shipments,
        }

    @staticmethod
    @atomicMg.atomic(
        "EcommerceExt",
        inputList=[
            atomicMg.param("sku_rows", types="List"),
            atomicMg.param("low_stock_threshold", types="Int", required=False),
        ],
        outputList=[atomicMg.param("catalog_summary", types="Dict")],
    )
    def clean_sku_catalog(
        sku_rows: list[dict[str, Any]],
        low_stock_threshold: int = 10,
    ) -> dict[str, Any]:
        """Deduplicate SKUs, normalize price/cost/stock, calculate gross margin %, and flag low stock."""
        dedup: dict[str, dict[str, Any]] = {}
        duplicates = 0
        for row in sku_rows or []:
            sku = str(row.get("sku") or row.get("sku_id") or "").strip().upper()
            if not sku:
                continue
            if sku in dedup:
                duplicates += 1
            price = float(str(row.get("price", 0)).replace("¥", "").replace(",", "").strip() or 0.0)
            cost = float(str(row.get("cost", 0)).replace("¥", "").replace(",", "").strip() or 0.0)
            stock = int(float(row.get("stock", 0) or 0))
            margin_pct = round(((price - cost) / price) * 100.0, 2) if price > 0 else 0.0
            dedup[sku] = {
                "sku": sku,
                "title": str(row.get("title") or row.get("name") or "").strip(),
                "price": round(price, 2),
                "cost": round(cost, 2),
                "stock": stock,
                "gross_margin_pct": margin_pct,
                "low_stock": stock <= int(low_stock_threshold),
            }
        items = list(dedup.values())
        low_stock_items = [it for it in items if it["low_stock"]]
        return {
            "unique_sku_count": len(items),
            "duplicate_count": duplicates,
            "low_stock_count": len(low_stock_items),
            "items": items,
            "low_stock_skus": [it["sku"] for it in low_stock_items],
        }

    @staticmethod
    @atomicMg.atomic(
        "EcommerceExt",
        inputList=[
            atomicMg.param("orders", types="List"),
            atomicMg.param("output_csv_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("manifest", types="Dict")],
    )
    def generate_picking_manifest(
        orders: list[dict[str, Any]],
        output_csv_path: str = "",
    ) -> dict[str, Any]:
        """Aggregate SKU picking quantities grouped by warehouse and carrier, with optional CSV export."""
        grouped: dict[tuple[str, str, str], int] = defaultdict(int)
        for o in orders or []:
            wh = str(o.get("warehouse") or "默认仓").strip()
            carrier = str(o.get("carrier") or "默认快递").strip()
            sku = str(o.get("sku") or "").strip()
            qty = int(o.get("qty", o.get("quantity", 1)) or 1)
            if sku:
                grouped[(wh, carrier, sku)] += qty

        rows = [
            {"warehouse": wh, "carrier": car, "sku": sku, "total_qty": qty}
            for (wh, car, sku), qty in sorted(grouped.items())
        ]
        saved_path = ""
        if output_csv_path.strip():
            dst = Path(output_csv_path).expanduser().resolve()
            dst.parent.mkdir(parents=True, exist_ok=True)
            with open(dst, "w", encoding="utf-8-sig", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=["warehouse", "carrier", "sku", "total_qty"])
                writer.writeheader()
                writer.writerows(rows)
            saved_path = str(dst)
        return {"line_count": len(rows), "total_units": sum(r["total_qty"] for r in rows), "rows": rows, "csv_path": saved_path}

    @staticmethod
    @atomicMg.atomic(
        "EcommerceExt",
        inputList=[atomicMg.param("reviews", types="List")],
        outputList=[atomicMg.param("alert_report", types="Dict")],
    )
    def detect_negative_review_alerts(reviews: list[dict[str, Any] | str]) -> dict[str, Any]:
        """Extract defect tags from customer reviews and generate negative-review alert tickets."""
        tag_counts: Counter[str] = Counter()
        alerts: list[dict[str, Any]] = []
        for idx, rev in enumerate(reviews or []):
            text = str(rev.get("content", rev.get("text", "")) if isinstance(rev, dict) else rev)
            rating = int(rev.get("rating", 5)) if isinstance(rev, dict) and rev.get("rating") is not None else 5
            matched_tags = [tag for tag, kws in _DEFECT_TAG_KEYWORDS.items() if any(kw in text for kw in kws)]
            for t in matched_tags:
                tag_counts[t] += 1
            if matched_tags or rating <= 2:
                alerts.append(
                    {
                        "index": idx,
                        "order_id": str(rev.get("order_id", "")) if isinstance(rev, dict) else "",
                        "rating": rating,
                        "tags": matched_tags or ["低分差评"],
                        "content": text,
                    }
                )
        return {
            "total_reviews": len(reviews or []),
            "alert_count": len(alerts),
            "tag_summary": dict(tag_counts.most_common()),
            "alerts": alerts,
        }

    @staticmethod
    @atomicMg.atomic(
        "EcommerceExt",
        inputList=[
            atomicMg.param("orders", types="List"),
            atomicMg.param("commission_rate", types="Float", required=False),
            atomicMg.param("freight_cost_per_order", types="Float", required=False),
        ],
        outputList=[atomicMg.param("settlement", types="Dict")],
    )
    def compute_platform_settlement(
        orders: list[dict[str, Any]],
        commission_rate: float = 0.05,
        freight_cost_per_order: float = 0.0,
    ) -> dict[str, Any]:
        """Calculate GMV, refunds, platform commission, freight cost, and net settlement amount."""
        gmv = 0.0
        refunds = 0.0
        valid_count = 0
        for o in orders or []:
            amt = float(o.get("paid_amount", o.get("amount", 0.0)) or 0.0)
            ref = float(o.get("refund_amount", 0.0) or 0.0)
            gmv += amt
            refunds += ref
            if amt > ref:
                valid_count += 1
        net_sales = max(0.0, gmv - refunds)
        commission = round(net_sales * float(commission_rate), 2)
        freight_total = round(valid_count * float(freight_cost_per_order), 2)
        net_settlement = round(net_sales - commission - freight_total, 2)
        return {
            "order_count": len(orders or []),
            "valid_order_count": valid_count,
            "gmv": round(gmv, 2),
            "refunds": round(refunds, 2),
            "net_sales": round(net_sales, 2),
            "commission": commission,
            "freight_total": freight_total,
            "net_settlement": net_settlement,
        }
