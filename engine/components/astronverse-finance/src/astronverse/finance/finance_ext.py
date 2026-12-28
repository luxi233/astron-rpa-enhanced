"""Extended finance & accounting atomics (bank statement normalization, 3-way reconciliation, ERP vouchers, aging)."""

from __future__ import annotations

import csv
import datetime
from collections import defaultdict
from pathlib import Path
from typing import Any

from astronverse.actionlib.atomic import atomicMg

_BANK_HEADER_ALIASES = {
    "date": ("交易日期", "交易时间", "记账日期", "入账时间", "date", "time", "transaction_date"),
    "counterparty": ("对方户名", "对方名称", "交易对方", "对手方", "收付款人", "counterparty", "merchant"),
    "summary": ("摘要", "附言", "备注", "用途", "商品说明", "summary", "remark", "description"),
    "debit": ("借方发生额", "支出", "支出金额", "付款金额", "借方金额", "debit", "outflow"),
    "credit": ("贷方发生额", "收入", "收入金额", "收款金额", "贷方金额", "credit", "inflow"),
    "amount": ("金额", "交易金额", "发生额", "amount"),
    "direction": ("收/支", "借贷标志", "收支方向", "direction", "type"),
    "balance": ("余额", "账户余额", "当前余额", "balance"),
    "ref_no": ("流水号", "交易流水号", "单号", "商户订单号", "ref_no", "serial_no"),
}

_CN_BIN_PREFIXES: dict[str, str] = {
    "622202": "中国工商银行",
    "622208": "中国工商银行",
    "622848": "中国农业银行",
    "621700": "中国建设银行",
    "622700": "中国建设银行",
    "621661": "中国银行",
    "622588": "招商银行",
    "621483": "招商银行",
    "622262": "交通银行",
    "622150": "中国邮政储蓄银行",
}


def _to_float(val: Any) -> float:
    s = str(val or "").replace("¥", "").replace("￥", "").replace(",", "").strip()
    if not s or s in {"-", "--"}:
        return 0.0
    try:
        return round(float(s), 2)
    except ValueError:
        return 0.0


def _pick_field(row: dict[str, Any], aliases: tuple[str, ...]) -> Any:
    lower_map = {str(k).strip().lower(): v for k, v in row.items()}
    for a in aliases:
        if a.lower() in lower_map and str(lower_map[a.lower()] or "").strip() != "":
            return lower_map[a.lower()]
    return ""


def _parse_date_only(raw: str) -> datetime.date | None:
    text = str(raw or "").strip().replace("/", "-").replace(".", "-")
    if len(text) >= 10:
        try:
            return datetime.date.fromisoformat(text[:10])
        except ValueError:
            pass
    digits = "".join(c for c in text if c.isdigit())
    if len(digits) >= 8:
        try:
            return datetime.date(int(digits[:4]), int(digits[4:6]), int(digits[6:8]))
        except ValueError:
            return None
    return None


class FinanceExt:
    """Extended finance automation: bank reconciliation, invoice dedup, ERP vouchers, aging reports."""

    @staticmethod
    @atomicMg.atomic(
        "FinanceExt",
        inputList=[
            atomicMg.param("rows_or_csv_path", types="Any"),
            atomicMg.param("channel_name", types="Str", required=False),
        ],
        outputList=[atomicMg.param("normalized_rows", types="List")],
    )
    def normalize_bank_statement(
        rows_or_csv_path: list[dict[str, Any]] | str,
        channel_name: str = "bank",
    ) -> list[dict[str, Any]]:
        """Standardize ICBC/ABC/BOC/CCB/CMB/Alipay/WeChat statements into a unified schema."""
        raw_rows: list[dict[str, Any]]
        if isinstance(rows_or_csv_path, str):
            p = Path(rows_or_csv_path).expanduser().resolve()
            if not p.is_file():
                raise FileNotFoundError(f"Bank statement file not found: {p}")
            with open(p, encoding="utf-8-sig", newline="") as fh:
                raw_rows = list(csv.DictReader(fh))
        else:
            raw_rows = list(rows_or_csv_path or [])

        normalized: list[dict[str, Any]] = []
        for row in raw_rows:
            if not isinstance(row, dict):
                continue
            debit = _to_float(_pick_field(row, _BANK_HEADER_ALIASES["debit"]))
            credit = _to_float(_pick_field(row, _BANK_HEADER_ALIASES["credit"]))
            if debit == 0.0 and credit == 0.0:
                amt = _to_float(_pick_field(row, _BANK_HEADER_ALIASES["amount"]))
                direction = str(_pick_field(row, _BANK_HEADER_ALIASES["direction"])).strip()
                if direction in {"支出", "借", "借方", "D", "out", "debit"} or amt < 0:
                    debit = abs(amt)
                elif amt > 0:
                    credit = abs(amt)
            normalized.append(
                {
                    "date": str(_pick_field(row, _BANK_HEADER_ALIASES["date"])).strip(),
                    "counterparty": str(_pick_field(row, _BANK_HEADER_ALIASES["counterparty"])).strip(),
                    "summary": str(_pick_field(row, _BANK_HEADER_ALIASES["summary"])).strip(),
                    "debit": debit,
                    "credit": credit,
                    "net_amount": round(credit - debit, 2),
                    "balance": _to_float(_pick_field(row, _BANK_HEADER_ALIASES["balance"])),
                    "ref_no": str(_pick_field(row, _BANK_HEADER_ALIASES["ref_no"])).strip(),
                    "channel": channel_name,
                }
            )
        return normalized

    @staticmethod
    @atomicMg.atomic(
        "FinanceExt",
        inputList=[
            atomicMg.param("bank_rows", types="List"),
            atomicMg.param("ledger_rows", types="List"),
            atomicMg.param("amount_tolerance", types="Float", required=False),
            atomicMg.param("date_window_days", types="Int", required=False),
        ],
        outputList=[atomicMg.param("reconcile_result", types="Dict")],
    )
    def reconcile_bank_vs_ledger(
        bank_rows: list[dict[str, Any]],
        ledger_rows: list[dict[str, Any]],
        amount_tolerance: float = 0.01,
        date_window_days: int = 3,
    ) -> dict[str, Any]:
        """Match normalized bank statement transactions against ERP ledger entries by amount, date window, and party."""
        used_ledger: set[int] = set()
        matched: list[dict[str, Any]] = []
        unmatched_bank: list[dict[str, Any]] = []

        for b_idx, b in enumerate(bank_rows or []):
            b_amt = float(b.get("net_amount", b.get("credit", 0.0) - b.get("debit", 0.0)) or 0.0)
            b_date = _parse_date_only(str(b.get("date") or ""))
            b_party = str(b.get("counterparty") or "").strip().lower()

            best_idx: int | None = None
            best_score = -1
            for l_idx, lg in enumerate(ledger_rows or []):
                if l_idx in used_ledger:
                    continue
                l_amt = float(lg.get("net_amount", lg.get("amount", 0.0)) or 0.0)
                if abs(b_amt - l_amt) > float(amount_tolerance):
                    continue
                l_date = _parse_date_only(str(lg.get("date") or ""))
                if b_date and l_date and abs((b_date - l_date).days) > int(date_window_days):
                    continue
                l_party = str(lg.get("counterparty") or lg.get("customer") or "").strip().lower()
                score = 1
                if b_party and l_party and (b_party in l_party or l_party in b_party):
                    score += 5
                if b_date and l_date and b_date == l_date:
                    score += 2
                if score > best_score:
                    best_score = score
                    best_idx = l_idx

            if best_idx is not None:
                used_ledger.add(best_idx)
                matched.append({"bank_index": b_idx, "ledger_index": best_idx, "amount": round(b_amt, 2), "bank": b, "ledger": ledger_rows[best_idx]})
            else:
                unmatched_bank.append(b)

        unmatched_ledger = [lg for i, lg in enumerate(ledger_rows or []) if i not in used_ledger]
        return {
            "matched_count": len(matched),
            "unmatched_bank_count": len(unmatched_bank),
            "unmatched_ledger_count": len(unmatched_ledger),
            "matched": matched,
            "unmatched_bank": unmatched_bank,
            "unmatched_ledger": unmatched_ledger,
        }

    @staticmethod
    @atomicMg.atomic(
        "FinanceExt",
        inputList=[
            atomicMg.param("invoices", types="List"),
            atomicMg.param("valid_tax_rates", types="List", required=False),
        ],
        outputList=[atomicMg.param("audit_report", types="Dict")],
    )
    def batch_dedup_invoices(
        invoices: list[dict[str, Any]],
        valid_tax_rates: list[float] | None = None,
    ) -> dict[str, Any]:
        """Deduplicate VAT / digital invoices by invoice key and flag tax-rate anomalies."""
        allowed_rates = set(valid_tax_rates or [0.0, 0.01, 0.03, 0.05, 0.06, 0.09, 0.13])
        seen: dict[str, dict[str, Any]] = {}
        duplicates: list[dict[str, Any]] = []
        tax_anomalies: list[dict[str, Any]] = []
        unique: list[dict[str, Any]] = []

        for inv in invoices or []:
            code = str(inv.get("invoice_code") or "").strip()
            num = str(inv.get("invoice_no") or inv.get("number") or "").strip()
            key = f"{code}:{num}" if code else num
            if not key:
                continue
            if key in seen:
                duplicates.append({"invoice_key": key, "invoice": inv})
                continue
            seen[key] = inv
            unique.append(inv)
            excl = _to_float(inv.get("amount_excl_tax", 0.0))
            tax = _to_float(inv.get("tax_amount", 0.0))
            if excl > 0:
                rate = round(tax / excl, 2)
                if not any(abs(rate - r) <= 0.005 for r in allowed_rates):
                    tax_anomalies.append({"invoice_key": key, "computed_rate": rate, "amount_excl_tax": excl, "tax_amount": tax})

        total_amount = round(sum(_to_float(i.get("total_amount", 0.0)) for i in unique), 2)
        return {
            "unique_count": len(unique),
            "duplicate_count": len(duplicates),
            "tax_anomaly_count": len(tax_anomalies),
            "total_unique_amount": total_amount,
            "unique_invoices": unique,
            "duplicates": duplicates,
            "tax_anomalies": tax_anomalies,
        }

    @staticmethod
    @atomicMg.atomic(
        "FinanceExt",
        inputList=[
            atomicMg.param("voucher_date", types="Str"),
            atomicMg.param("voucher_word", types="Str"),
            atomicMg.param("entries", types="List"),
            atomicMg.param("erp_format", types="Str", required=False),
            atomicMg.param("output_csv_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("voucher", types="Dict")],
    )
    def generate_erp_voucher(
        voucher_date: str,
        voucher_word: str,
        entries: list[dict[str, Any]],
        erp_format: str = "kingdee",
        output_csv_path: str = "",
    ) -> dict[str, Any]:
        """Generate a double-entry balanced accounting voucher for Kingdee or Yonyou ERP import."""
        rows: list[dict[str, Any]] = []
        total_debit = 0.0
        total_credit = 0.0
        for idx, e in enumerate(entries or [], start=1):
            debit = _to_float(e.get("debit", 0.0))
            credit = _to_float(e.get("credit", 0.0))
            total_debit += debit
            total_credit += credit
            rows.append(
                {
                    "erp": erp_format.lower(),
                    "line_no": idx,
                    "voucher_date": voucher_date,
                    "voucher_word": voucher_word,
                    "account_code": str(e.get("account_code") or "").strip(),
                    "account_name": str(e.get("account_name") or "").strip(),
                    "summary": str(e.get("summary") or "").strip(),
                    "debit": debit,
                    "credit": credit,
                    "currency": str(e.get("currency") or "CNY"),
                }
            )

        diff = round(total_debit - total_credit, 2)
        if abs(diff) > 0.005:
            raise ValueError(f"会计凭证借贷不平衡：借方合计 {total_debit:.2f} ≠ 贷方合计 {total_credit:.2f}（差额 {diff:.2f}）")

        saved_path = ""
        if output_csv_path.strip():
            dst = Path(output_csv_path).expanduser().resolve()
            dst.parent.mkdir(parents=True, exist_ok=True)
            fieldnames = ["erp", "line_no", "voucher_date", "voucher_word", "account_code", "account_name", "summary", "debit", "credit", "currency"]
            with open(dst, "w", encoding="utf-8-sig", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(rows)
            saved_path = str(dst)

        return {
            "balanced": True,
            "erp_format": erp_format.lower(),
            "voucher_date": voucher_date,
            "voucher_word": voucher_word,
            "total_debit": round(total_debit, 2),
            "total_credit": round(total_credit, 2),
            "entry_count": len(rows),
            "rows": rows,
            "csv_path": saved_path,
        }

    @staticmethod
    @atomicMg.atomic(
        "FinanceExt",
        inputList=[
            atomicMg.param("receivables", types="List"),
            atomicMg.param("as_of_date", types="Str", required=False),
        ],
        outputList=[atomicMg.param("aging_report", types="Dict")],
    )
    def build_aging_report(
        receivables: list[dict[str, Any]],
        as_of_date: str = "",
    ) -> dict[str, Any]:
        """Compute AR/AP aging buckets (0-30, 31-60, 61-90, 90+ days) grouped by counterparty."""
        ref_date = _parse_date_only(as_of_date) or datetime.date.today()
        buckets: dict[str, dict[str, float]] = defaultdict(
            lambda: {"0_30": 0.0, "31_60": 0.0, "61_90": 0.0, "over_90": 0.0, "total": 0.0}
        )
        for item in receivables or []:
            party = str(item.get("customer") or item.get("counterparty") or "未命名客户").strip()
            amt = _to_float(item.get("amount", 0.0))
            due = _parse_date_only(str(item.get("due_date") or item.get("date") or ""))
            days = max(0, (ref_date - due).days) if due else 0
            if days <= 30:
                key = "0_30"
            elif days <= 60:
                key = "31_60"
            elif days <= 90:
                key = "61_90"
            else:
                key = "over_90"
            buckets[party][key] = round(buckets[party][key] + amt, 2)
            buckets[party]["total"] = round(buckets[party]["total"] + amt, 2)

        rows = [{"customer": k, **v} for k, v in sorted(buckets.items())]
        return {
            "as_of_date": ref_date.isoformat(),
            "customer_count": len(rows),
            "grand_total": round(sum(r["total"] for r in rows), 2),
            "rows": rows,
        }

    @staticmethod
    @atomicMg.atomic(
        "FinanceExt",
        inputList=[atomicMg.param("card_number", types="Str")],
        outputList=[atomicMg.param("validation", types="Dict")],
    )
    def verify_bank_card_luhn(card_number: str) -> dict[str, Any]:
        """Validate a bank card number via Luhn checksum and identify major Chinese issuing bank."""
        digits = "".join(c for c in str(card_number or "") if c.isdigit())
        if len(digits) < 12 or len(digits) > 19:
            return {"valid": False, "card_number": digits, "bank_name": "未知银行"}
        total = 0
        rev = digits[::-1]
        for idx, ch in enumerate(rev):
            n = int(ch)
            if idx % 2 == 1:
                n *= 2
                if n > 9:
                    n -= 9
            total += n
        valid = total % 10 == 0
        bank_name = _CN_BIN_PREFIXES.get(digits[:6], "其他银行")
        return {"valid": valid, "card_number": digits, "bin": digits[:6], "bank_name": bank_name}
