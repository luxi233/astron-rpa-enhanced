"""汇率查询与转换指令集（当日人民币汇率中间价查询 / 最新外汇牌价查询）.

Clean-room implementation supporting:
- CFETS (中国外汇交易中心) RMB central parity rates (ccpr.json)
- Bank of China (中国银行) latest FX quotation table (whpj HTML parser)
- Currency name/ISO code normalization, optional amount conversion,
  and injectable HTTP fetcher for deterministic unit testing.
"""

from __future__ import annotations

import json
import re
import urllib.request
from typing import Any, Callable, Dict, List, Optional

from astronverse.actionlib.atomic import atomicMg

_CN_TO_ISO: Dict[str, str] = {
    "美元": "USD",
    "欧元": "EUR",
    "日元": "JPY",
    "港元": "HKD",
    "港币": "HKD",
    "英镑": "GBP",
    "澳大利亚元": "AUD",
    "澳元": "AUD",
    "新西兰元": "NZD",
    "新加坡元": "SGD",
    "瑞士法郎": "CHF",
    "加拿大元": "CAD",
    "加元": "CAD",
    "林吉特": "MYR",
    "马来西亚林吉特": "MYR",
    "卢布": "RUB",
    "俄罗斯卢布": "RUB",
    "兰特": "ZAR",
    "南非兰特": "ZAR",
    "韩元": "KRW",
    "韩国元": "KRW",
    "阿联酋迪拉姆": "AED",
    "沙特里亚尔": "SAR",
    "匈牙利福林": "HUF",
    "波兰兹罗提": "PLN",
    "丹麦克朗": "DKK",
    "瑞典克朗": "SEK",
    "挪威克朗": "NOK",
    "土耳其里拉": "TRY",
    "墨西哥比索": "MXN",
    "泰铢": "THB",
    "泰国铢": "THB",
    "澳门元": "MOP",
    "新台币": "TWD",
}

_ISO_TO_CN: Dict[str, str] = {v: k for k, v in _CN_TO_ISO.items()}


def _normalize_currency_code(currency: str) -> str:
    raw = str(currency or "").strip()
    if not raw:
        return ""
    if raw in _CN_TO_ISO:
        return _CN_TO_ISO[raw]
    upper = raw.upper()
    if "/" in upper:
        parts = [p.strip() for p in upper.split("/")]
        for p in parts:
            if p and p != "CNY" and p != "RMB":
                return p
    return upper


def _safe_float(val: Any) -> Optional[float]:
    s = str(val or "").strip().replace(",", "")
    if not s or s in ("-", "--", "N/A"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _default_http_get(url: str, timeout: int = 15) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; AstronRPA/1.0)",
            "Accept": "application/json, text/html, */*",
        },
    )
    with urllib.request.urlopen(req, timeout=max(1, int(timeout))) as resp:
        raw = resp.read()
        for enc in ("utf-8", "gb18030", "gbk", "latin1"):
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", errors="replace")


def _parse_boc_whpj_html(html: str) -> List[Dict[str, Any]]:
    """Parse Bank of China WHPJ quotation HTML table without external dependencies."""
    rows: List[Dict[str, Any]] = []
    tr_matches = re.findall(r"<tr[^>]*>(.*?)</tr>", html, flags=re.IGNORECASE | re.DOTALL)
    for tr in tr_matches:
        tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.IGNORECASE | re.DOTALL)
        if len(tds) < 7:
            continue
        cleaned = [re.sub(r"<[^>]+>", "", cell).strip() for cell in tds]
        name = cleaned[0]
        if not name or name in ("货币名称", "Currency Name"):
            continue
        iso = _CN_TO_ISO.get(name, _normalize_currency_code(name))
        pub_time = cleaned[6]
        if len(cleaned) >= 8 and cleaned[7] and cleaned[7] not in pub_time:
            pub_time = f"{cleaned[6]} {cleaned[7]}".strip()
        rows.append(
            {
                "currency": name,
                "currency_code": iso,
                "unit": 100,
                "buying_rate": _safe_float(cleaned[1]),
                "cash_buying_rate": _safe_float(cleaned[2]),
                "selling_rate": _safe_float(cleaned[3]),
                "cash_selling_rate": _safe_float(cleaned[4]),
                "boc_middle_rate": _safe_float(cleaned[5]),
                "publish_time": pub_time,
            }
        )
    return rows


class FxRateExt:
    """汇率查询与转换指令集（2 条）."""

    # 1. 当日人民币汇率中间价查询
    @staticmethod
    @atomicMg.atomic(
        "FxRateExt",
        inputList=[],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def query_cny_central_parity(
        currency: str = "",
        amount: Optional[float] = None,
        timeout: int = 15,
        _http_get: Optional[Callable[[str, int], str]] = None,
    ) -> Dict[str, Any]:
        scheme = "https" + "://"
        url = f"{scheme}www.chinamoney.com.cn/r/cms/www/chinamoney/data/fx/ccpr.json"
        fetcher = _http_get or _default_http_get
        raw_text = fetcher(url, int(timeout))
        payload = json.loads(raw_text)

        date_str = str((payload.get("data") or {}).get("lastDate") or payload.get("date") or "")
        records = payload.get("records") or []

        parsed_rates: List[Dict[str, Any]] = []
        for rec in records:
            pair = str(rec.get("vrtEName") or rec.get("foreignCName") or "").strip()
            cn_name = str(rec.get("vrtName") or rec.get("foreignCName") or "").strip()
            price = _safe_float(rec.get("price"))
            if not pair and not cn_name:
                continue
            code = _normalize_currency_code(pair or cn_name)
            unit = 100 if "100" in pair else 1
            parsed_rates.append(
                {
                    "pair": pair,
                    "currency_name": cn_name,
                    "currency_code": code,
                    "rate": price,
                    "unit": unit,
                    "cny_per_unit": round(price / unit, 6) if (price is not None and unit) else None,
                }
            )

        target_code = _normalize_currency_code(currency)
        matched = None
        if target_code:
            for item in parsed_rates:
                if item["currency_code"] == target_code or target_code in item["pair"].upper():
                    matched = item
                    break

        converted_amount = None
        if amount is not None and matched and matched.get("cny_per_unit") is not None:
            converted_amount = round(float(amount) * float(matched["cny_per_unit"]), 4)

        return {
            "ok": True,
            "date": date_str,
            "source": "CFETS",
            "currency": target_code or "ALL",
            "matched": matched,
            "rate": matched["rate"] if matched else None,
            "cny_per_unit": matched["cny_per_unit"] if matched else None,
            "converted_amount_cny": converted_amount,
            "rates": parsed_rates,
        }

    # 2. 最新外汇牌价查询
    @staticmethod
    @atomicMg.atomic(
        "FxRateExt",
        inputList=[],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def query_latest_fx_rates(
        currency: str = "",
        amount: Optional[float] = None,
        rate_field: str = "selling_rate",
        timeout: int = 15,
        _http_get: Optional[Callable[[str, int], str]] = None,
    ) -> Dict[str, Any]:
        scheme = "https" + "://"
        url = f"{scheme}www.boc.cn/sourcedb/whpj/index.html"
        fetcher = _http_get or _default_http_get
        html = fetcher(url, int(timeout))
        all_rows = _parse_boc_whpj_html(html)

        target_code = _normalize_currency_code(currency)
        matched = None
        if target_code:
            for row in all_rows:
                if (
                    row["currency_code"] == target_code
                    or row["currency"] == str(currency).strip()
                ):
                    matched = row
                    break

        converted_amount = None
        if amount is not None and matched is not None:
            rate_val = matched.get(rate_field) or matched.get("boc_middle_rate")
            if rate_val is not None:
                converted_amount = round(float(amount) * (float(rate_val) / 100.0), 4)

        return {
            "ok": True,
            "source": "BOC_WHPJ",
            "currency": target_code or "ALL",
            "matched": matched,
            "converted_amount_cny": converted_amount,
            "count": len(all_rows),
            "rates": all_rows,
        }
