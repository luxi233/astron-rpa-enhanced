"""Clean-room e-commerce operations: Shopify API, order normalization, GMV, tracking, reviews, price diff."""

from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import requests
from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta, AtomicLevel, AtomicOption
from astronverse.actionlib.atomic import atomicMg

_ECOMMERCE_PLATFORM_OPTIONS = [
    AtomicOption(label="淘宝 / 天猫", value="taobao"),
    AtomicOption(label="京东", value="jd"),
    AtomicOption(label="拼多多", value="pdd"),
    AtomicOption(label="抖音电商", value="douyin"),
    AtomicOption(label="Shopify", value="shopify"),
    AtomicOption(label="Amazon", value="amazon"),
    AtomicOption(label="自定义平台", value="custom"),
]
_SHOPIFY_STATUS_OPTIONS = [
    AtomicOption(label="全部状态 (any)", value="any"),
    AtomicOption(label="进行中 (open)", value="open"),
    AtomicOption(label="已关闭 (closed)", value="closed"),
    AtomicOption(label="已取消 (cancelled)", value="cancelled"),
]


_PLATFORM_FIELD_ALIASES: dict[str, dict[str, tuple[str, ...]]] = {
    "default": {
        "order_id": ("order_id", "订单编号", "主订单编号", "订单号", "id", "name"),
        "status": ("status", "订单状态", "financial_status", "售后状态"),
        "buyer": ("buyer", "买家会员名", "收货人姓名", "buyer_nick", "customer"),
        "sku": ("sku", "商家编码", "商品编码", "SKU编码", "sku_id"),
        "qty": ("qty", "quantity", "购买数量", "商品数量"),
        "paid_amount": ("paid_amount", "实付金额", "买家实际支付金额", "total_price", "应付金额"),
        "created_at": ("created_at", "订单创建时间", "下单时间", "付款时间"),
    }
}

_TRACKING_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("SF", re.compile(r"\bSF[0-9]{13}\b")),
    ("YTO", re.compile(r"\bYT[0-9]{13}\b")),
    ("JD", re.compile(r"\bJD[A-Z0-9]{11,13}\b")),
    ("ZTO", re.compile(r"\b(?:73|75|78)[0-9]{12}\b")),
    ("YUNDA", re.compile(r"\b(?:31|43|46)[0-9]{11,13}\b")),
    ("EMS", re.compile(r"\b(?:E[A-Z][0-9]{9}CN|11[0-9]{11})\b")),
    ("UPS", re.compile(r"\b1Z[0-9A-Z]{16}\b")),
)

_POS_WORDS = ("好用", "满意", "很快", "推荐", "质量好", "不错", "喜欢", "好评", "great", "excellent", "fast")
_NEG_WORDS = ("差评", "破损", "退货", "太慢", "质量差", "不合适", "态度差", "假货", "broken", "slow", "refund")
_ISSUE_TAGS: dict[str, tuple[str, ...]] = {
    "logistics": ("物流", "快递", "发货", "太慢", "破损", "shipping", "delivery"),
    "quality": ("质量", "做工", "开线", "坏了", "假货", "broken", "defect"),
    "sizing": ("尺码", "偏小", "偏大", "不合身", "size", "fit"),
    "service": ("客服", "态度", "回复", "售后", "service", "support"),
}


def _dec(val: Any) -> Decimal:
    if val is None or val == "":
        return Decimal("0.00")
    cleaned = str(val).replace(",", "").replace("¥", "").replace("￥", "").replace("$", "").strip()
    return Decimal(cleaned)


def _q2(val: Decimal) -> float:
    return float(val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _first_present(row: dict[str, Any], candidates: tuple[str, ...], default: Any = "") -> Any:
    for key in candidates:
        if key in row and row[key] not in (None, ""):
            return row[key]
    return default


class EcommerceOps:
    """Atomic e-commerce API and operations analytics."""

    @staticmethod
    @atomicMg.atomic(
        "EcommerceOps",
        inputList=[
            atomicMg.param(
                "shop_domain", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "access_token", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param(
                "status",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_SHOPIFY_STATUS_OPTIONS,
            ),
            atomicMg.param(
                "limit",
                types="Int",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "api_version",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("orders", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def shopify_list_orders(
        shop_domain: str,
        access_token: str,
        status: str = "any",
        limit: int = 50,
        api_version: str = "2025-01",
        timeout: int = 20,
    ) -> list[dict[str, Any]]:
        """List orders from Shopify Admin REST API."""
        domain = shop_domain.strip().removeprefix("https://").removeprefix("http://").rstrip("/")
        url = f"https://{domain}/admin/api/{api_version}/orders.json"
        resp = requests.get(
            url,
            headers={"X-Shopify-Access-Token": access_token},
            params={"status": status, "limit": max(1, min(250, int(limit)))},
            timeout=timeout,
        )
        resp.raise_for_status()
        return list(resp.json().get("orders", []))

    @staticmethod
    @atomicMg.atomic(
        "EcommerceOps",
        inputList=[
            atomicMg.param(
                "shop_domain", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "access_token", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param(
                "location_id", types="Int", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "inventory_item_id",
                types="Int",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "available", types="Int", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "api_version",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param(
                "inventory_level", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value)
            )
        ],
    )
    def shopify_update_inventory(
        shop_domain: str,
        access_token: str,
        location_id: int,
        inventory_item_id: int,
        available: int,
        api_version: str = "2025-01",
        timeout: int = 20,
    ) -> dict[str, Any]:
        """Set available inventory quantity for a Shopify location."""
        domain = shop_domain.strip().removeprefix("https://").removeprefix("http://").rstrip("/")
        url = f"https://{domain}/admin/api/{api_version}/inventory_levels/set.json"
        resp = requests.post(
            url,
            headers={"X-Shopify-Access-Token": access_token, "Content-Type": "application/json"},
            json={
                "location_id": int(location_id),
                "inventory_item_id": int(inventory_item_id),
                "available": int(available),
            },
            timeout=timeout,
        )
        resp.raise_for_status()
        return dict(resp.json().get("inventory_level", {}))

    @staticmethod
    @atomicMg.atomic(
        "EcommerceOps",
        inputList=[
            atomicMg.param(
                "raw_orders", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "platform",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_ECOMMERCE_PLATFORM_OPTIONS,
            ),
            atomicMg.param(
                "field_mapping",
                types="Dict",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("orders", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def normalize_orders(
        raw_orders: list[dict[str, Any]],
        platform: str,
        field_mapping: dict[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        """Normalize raw platform order rows into AstronRPA's canonical order schema."""
        custom = dict(field_mapping or {})
        aliases = _PLATFORM_FIELD_ALIASES["default"]
        normalized: list[dict[str, Any]] = []

        for row in raw_orders:

            def _pick(field: str, default: Any = "", _row: dict[str, Any] = row) -> Any:
                if field in custom and custom[field] in _row:
                    return _row[custom[field]]
                return _first_present(_row, aliases[field], default)

            qty_raw = _pick("qty", 1)
            try:
                qty = int(float(qty_raw))
            except (TypeError, ValueError):
                qty = 1

            normalized.append(
                {
                    "order_id": str(_pick("order_id", "")).strip(),
                    "platform": platform.strip().lower(),
                    "status": str(_pick("status", "unknown")).strip(),
                    "buyer": str(_pick("buyer", "")).strip(),
                    "sku": str(_pick("sku", "")).strip(),
                    "qty": qty,
                    "paid_amount": _q2(_dec(_pick("paid_amount", 0))),
                    "created_at": str(_pick("created_at", "")).strip(),
                }
            )
        return normalized

    @staticmethod
    @atomicMg.atomic(
        "EcommerceOps",
        inputList=[
            atomicMg.param(
                "orders", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "refund_statuses",
                types="List",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("summary", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def aggregate_sales_summary(
        orders: list[dict[str, Any]],
        refund_statuses: list[str] | None = None,
    ) -> dict[str, Any]:
        """Compute GMV, order count, AOV, refund rate, platform breakdown, and top SKUs."""
        refund_set = {s.lower() for s in (refund_statuses or ["refunded", "退款", "已退款", "cancelled", "已关闭"])}
        total_gmv = Decimal("0.00")
        refund_count = 0
        by_platform: dict[str, Decimal] = {}
        sku_qty: dict[str, int] = {}

        for o in orders:
            amt = _dec(o.get("paid_amount", 0))
            total_gmv += amt
            plat = str(o.get("platform", "unknown"))
            by_platform[plat] = by_platform.get(plat, Decimal("0.00")) + amt
            sku = str(o.get("sku", ""))
            if sku:
                sku_qty[sku] = sku_qty.get(sku, 0) + int(o.get("qty", 1))
            status_low = str(o.get("status", "")).lower()
            if any(rs in status_low for rs in refund_set):
                refund_count += 1

        count = len(orders)
        aov = _q2(total_gmv / Decimal(count)) if count > 0 else 0.0
        refund_rate = round(refund_count / count, 4) if count > 0 else 0.0
        top_skus = sorted(
            [{"sku": k, "qty": v} for k, v in sku_qty.items()],
            key=lambda x: (-x["qty"], x["sku"]),
        )[:10]

        return {
            "order_count": count,
            "total_gmv": _q2(total_gmv),
            "aov": aov,
            "refund_count": refund_count,
            "refund_rate": refund_rate,
            "by_platform": {k: _q2(v) for k, v in by_platform.items()},
            "top_skus": top_skus,
        }

    @staticmethod
    @atomicMg.atomic(
        "EcommerceOps",
        inputList=[
            atomicMg.param(
                "text",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            )
        ],
        outputList=[
            atomicMg.param(
                "tracking_items", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value)
            )
        ],
    )
    def extract_tracking_numbers(text: str) -> list[dict[str, str]]:
        """Extract and classify express tracking numbers from order text/notes."""
        found: list[dict[str, str]] = []
        seen: set[str] = set()
        for carrier, pattern in _TRACKING_PATTERNS:
            for match in pattern.findall(text):
                code = str(match).strip()
                if code not in seen:
                    seen.add(code)
                    found.append({"carrier": carrier, "tracking_number": code})
        return found

    @staticmethod
    @atomicMg.atomic(
        "EcommerceOps",
        inputList=[
            atomicMg.param(
                "reviews", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            )
        ],
        outputList=[
            atomicMg.param("analysis", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def classify_customer_reviews(reviews: list[str]) -> dict[str, Any]:
        """Classify buyer reviews by sentiment (positive/neutral/negative) and issue tags."""
        items: list[dict[str, Any]] = []
        counts = {"positive": 0, "neutral": 0, "negative": 0}
        tag_counts: dict[str, int] = {}

        for rev in reviews:
            text = str(rev)
            low = text.lower()
            pos_hits = sum(1 for w in _POS_WORDS if w in low)
            neg_hits = sum(1 for w in _NEG_WORDS if w in low)
            if neg_hits > pos_hits:
                sentiment = "negative"
            elif pos_hits > neg_hits:
                sentiment = "positive"
            else:
                sentiment = "neutral"
            counts[sentiment] += 1

            tags = [tag for tag, kws in _ISSUE_TAGS.items() if any(kw in low for kw in kws)]
            for t in tags:
                tag_counts[t] = tag_counts.get(t, 0) + 1
            items.append({"text": text, "sentiment": sentiment, "tags": tags})

        return {
            "total": len(items),
            "sentiment_counts": counts,
            "issue_tag_counts": tag_counts,
            "items": items,
        }

    @staticmethod
    @atomicMg.atomic(
        "EcommerceOps",
        inputList=[
            atomicMg.param(
                "previous_snapshot",
                types="List",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "current_snapshot",
                types="List",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "sku_key",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("diff", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def generate_price_monitor_diff(
        previous_snapshot: list[dict[str, Any]],
        current_snapshot: list[dict[str, Any]],
        sku_key: str = "sku",
    ) -> dict[str, Any]:
        """Compare two SKU price/stock snapshots and report drops, hikes, and out-of-stock alerts."""
        prev_map = {str(item.get(sku_key, "")): item for item in previous_snapshot if item.get(sku_key)}
        price_drops: list[dict[str, Any]] = []
        price_hikes: list[dict[str, Any]] = []
        out_of_stock: list[dict[str, Any]] = []

        for cur in current_snapshot:
            sku = str(cur.get(sku_key, ""))
            if not sku:
                continue
            cur_stock = int(cur.get("stock", 1))
            if cur_stock <= 0:
                out_of_stock.append({"sku": sku, "stock": cur_stock})

            if sku not in prev_map:
                continue
            prev_price = _dec(prev_map[sku].get("price", 0))
            cur_price = _dec(cur.get("price", 0))
            delta = cur_price - prev_price
            if delta < 0:
                price_drops.append(
                    {
                        "sku": sku,
                        "old_price": _q2(prev_price),
                        "new_price": _q2(cur_price),
                        "delta": _q2(delta),
                    }
                )
            elif delta > 0:
                price_hikes.append(
                    {
                        "sku": sku,
                        "old_price": _q2(prev_price),
                        "new_price": _q2(cur_price),
                        "delta": _q2(delta),
                    }
                )

        return {
            "price_drops": price_drops,
            "price_hikes": price_hikes,
            "out_of_stock": out_of_stock,
            "alert_count": len(price_drops) + len(price_hikes) + len(out_of_stock),
        }
