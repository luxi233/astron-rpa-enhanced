"""Finance, e-invoice (XML/OFD/text), ledger aggregation, reconciliation, and tax utilities."""

from __future__ import annotations

import csv
import pathlib
import re
import zipfile
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from xml.etree import ElementTree as ET

from astronverse.actionlib import (
    AtomicFormType,
    AtomicFormTypeMeta,
    AtomicLevel,
    AtomicOption,
)
from astronverse.actionlib.atomic import atomicMg

_EINVOICE_FILE_FORM = AtomicFormTypeMeta(
    type=AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
    params={"filters": [".xml", ".ofd"], "file_type": "file"},
)
_CSV_FILE_FORM = AtomicFormTypeMeta(
    type=AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
    params={"filters": [".csv"], "file_type": "file"},
)
_TAX_MODE_OPTIONS = [
    AtomicOption(label="含税金额反算", value="inclusive"),
    AtomicOption(label="不含税金额正算", value="exclusive"),
]

_CN_DIGITS = "零壹贰叁肆伍陆柒捌玖"
_CN_UNITS = ["", "拾", "佰", "仟"]
_CN_BIG_UNITS = ["", "万", "亿", "兆"]

_USCC_CHARS = "0123456789ABCDEFGHJKLMNPQRTUWXY"
_USCC_WEIGHTS = [1, 3, 9, 27, 19, 26, 16, 17, 20, 29, 25, 13, 8, 24, 10, 30, 28]


def _dec(val: Any) -> Decimal:
    if val is None or val == "":
        return Decimal("0.00")
    cleaned = str(val).replace(",", "").replace("¥", "").replace("￥", "").strip()
    return Decimal(cleaned)


def _q2(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _find_first_text(root: ET.Element, candidate_tags: tuple[str, ...]) -> str:
    wanted = {t.lower() for t in candidate_tags}
    for elem in root.iter():
        if _strip_ns(elem.tag).lower() in wanted and elem.text and elem.text.strip():
            return elem.text.strip()
    return ""


def _convert_four_digits(num: int) -> str:
    if num == 0:
        return ""
    parts: list[str] = []
    zero_pending = False
    for idx in range(3, -1, -1):
        digit = (num // (10**idx)) % 10
        if digit == 0:
            if parts:
                zero_pending = True
        else:
            if zero_pending:
                parts.append("零")
                zero_pending = False
            parts.append(_CN_DIGITS[digit] + _CN_UNITS[idx])
    return "".join(parts)


class FinanceOps:
    """Atomic financial, e-invoice, reconciliation, and tax compliance operations."""

    @staticmethod
    @atomicMg.atomic(
        "FinanceOps",
        inputList=[atomicMg.param("file_path", types="Str", formType=_EINVOICE_FILE_FORM)],
        outputList=[
            atomicMg.param("invoice", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def parse_einvoice_xml_or_ofd(file_path: str) -> dict[str, Any]:
        """Parse a China digital e-invoice XML or OFD archive into structured fields."""
        path = pathlib.Path(file_path).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"Invoice file not found: {path}")

        xml_bytes: bytes | None = None
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path, "r") as zf:
                candidates = [
                    n
                    for n in zf.namelist()
                    if n.lower().endswith(".xml")
                    and any(k in n.lower() for k in ("invoice", "attach", "fapiao", "e_invoice"))
                ]
                if not candidates:
                    candidates = [n for n in zf.namelist() if n.lower().endswith(".xml")]
                if not candidates:
                    raise ValueError(f"No XML invoice metadata found inside OFD archive: {path}")
                xml_bytes = zf.read(candidates[0])
        else:
            xml_bytes = path.read_bytes()

        root = ET.fromstring(xml_bytes)
        amount = _q2(_dec(_find_first_text(root, ("TotalAmWithoutTax", "TaxExclusiveTotalAmount", "Amount"))))
        tax = _q2(_dec(_find_first_text(root, ("TotalTaxAm", "TaxTotalAmount", "TaxAmount"))))
        total = _q2(_dec(_find_first_text(root, ("TotalTax-includedAmount", "TaxInclusiveTotalAmount", "TotalAmount"))))
        if total == Decimal("0.00") and (amount != Decimal("0.00") or tax != Decimal("0.00")):
            total = _q2(amount + tax)

        return {
            "source_file": str(path),
            "invoice_no": _find_first_text(root, ("InvoiceNumber", "InvoiceNo", "Fphm")),
            "invoice_code": _find_first_text(root, ("InvoiceCode", "Fpdm")),
            "issue_date": _find_first_text(root, ("IssueTime", "IssueDate", "Kprq")),
            "buyer_name": _find_first_text(root, ("BuyerName", "GmfMc")),
            "buyer_tax_id": _find_first_text(root, ("BuyerIdNum", "BuyerTaxID", "GmfNsrsbh")),
            "seller_name": _find_first_text(root, ("SellerName", "XsfMc")),
            "seller_tax_id": _find_first_text(root, ("SellerIdNum", "SellerTaxID", "XsfNsrsbh")),
            "amount_without_tax": float(amount),
            "tax_amount": float(tax),
            "total_amount": float(total),
        }

    @staticmethod
    @atomicMg.atomic(
        "FinanceOps",
        inputList=[
            atomicMg.param(
                "text",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            )
        ],
        outputList=[
            atomicMg.param("invoice", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def parse_invoice_text(text: str) -> dict[str, Any]:
        """Extract key VAT invoice fields from OCR or PDF plain text."""

        def _grab(pattern: str) -> str:
            m = re.search(pattern, text)
            return m.group(1).strip() if m else ""

        invoice_no = _grab(r"发票号码[：:\s]*([0-9]{8,20})")
        invoice_code = _grab(r"发票代码[：:\s]*([0-9]{10,12})")
        issue_date = _grab(r"开票日期[：:\s]*([0-9]{4}[年\-/][0-9]{1,2}[月\-/][0-9]{1,2}日?)")
        total_str = _grab(r"(?:价税合计|小写)[（(]?[^0-9]*?[）)]?[：:\s]*[¥￥]?\s*([0-9,]+\.[0-9]{2})")
        tax_str = _grab(r"税额[：:\s]*[¥￥]?\s*([0-9,]+\.[0-9]{2})")
        tax_ids = re.findall(r"\b[0-9A-HJ-NPQRTUWXY]{18}\b", text)

        return {
            "invoice_no": invoice_no,
            "invoice_code": invoice_code,
            "issue_date": issue_date,
            "buyer_tax_id": tax_ids[0] if len(tax_ids) >= 1 else "",
            "seller_tax_id": tax_ids[1] if len(tax_ids) >= 2 else "",
            "tax_amount": float(_q2(_dec(tax_str))) if tax_str else 0.0,
            "total_amount": float(_q2(_dec(total_str))) if total_str else 0.0,
        }

    @staticmethod
    @atomicMg.atomic(
        "FinanceOps",
        inputList=[
            atomicMg.param(
                "invoices", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "output_csv", types="Str", formType=_CSV_FILE_FORM, level=AtomicLevel.ADVANCED.value, required=False
            ),
        ],
        outputList=[
            atomicMg.param("ledger", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def build_invoice_ledger(
        invoices: list[dict[str, Any]],
        output_csv: str = "",
    ) -> dict[str, Any]:
        """Deduplicate invoices by ``invoice_no``, compute totals & seller breakdown, optionally export CSV."""
        deduped: list[dict[str, Any]] = []
        seen_nos: set[str] = set()
        duplicate_count = 0

        for inv in invoices:
            no = str(inv.get("invoice_no", "")).strip()
            if no and no in seen_nos:
                duplicate_count += 1
                continue
            if no:
                seen_nos.add(no)
            deduped.append(dict(inv))

        total_without_tax = Decimal("0.00")
        total_tax = Decimal("0.00")
        grand_total = Decimal("0.00")
        by_seller: dict[str, Decimal] = {}

        for inv in deduped:
            amt = _dec(inv.get("amount_without_tax", 0))
            tax = _dec(inv.get("tax_amount", 0))
            tot = _dec(inv.get("total_amount", 0))
            total_without_tax += amt
            total_tax += tax
            grand_total += tot
            seller = str(inv.get("seller_name") or inv.get("seller_tax_id") or "Unknown")
            by_seller[seller] = by_seller.get(seller, Decimal("0.00")) + tot

        exported_path = ""
        if output_csv:
            out_p = pathlib.Path(output_csv).expanduser().resolve()
            out_p.parent.mkdir(parents=True, exist_ok=True)
            cols = [
                "invoice_no",
                "invoice_code",
                "issue_date",
                "buyer_name",
                "buyer_tax_id",
                "seller_name",
                "seller_tax_id",
                "amount_without_tax",
                "tax_amount",
                "total_amount",
            ]
            with out_p.open("w", encoding="utf-8-sig", newline="") as fp:
                writer = csv.DictWriter(fp, fieldnames=cols, extrasaction="ignore")
                writer.writeheader()
                writer.writerows(deduped)
            exported_path = str(out_p)

        return {
            "count": len(deduped),
            "duplicate_count": duplicate_count,
            "total_without_tax": float(_q2(total_without_tax)),
            "total_tax": float(_q2(total_tax)),
            "grand_total": float(_q2(grand_total)),
            "by_seller": {k: float(_q2(v)) for k, v in by_seller.items()},
            "output_csv": exported_path,
            "records": deduped,
        }

    @staticmethod
    @atomicMg.atomic(
        "FinanceOps",
        inputList=[
            atomicMg.param(
                "bank_rows", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "ledger_rows",
                types="List",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "amount_key",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
            atomicMg.param(
                "counterparty_key",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
            atomicMg.param(
                "tolerance",
                types="Float",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
        ],
        outputList=[
            atomicMg.param("report", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def reconcile_statements(
        bank_rows: list[dict[str, Any]],
        ledger_rows: list[dict[str, Any]],
        amount_key: str = "amount",
        counterparty_key: str = "counterparty",
        tolerance: float = 0.01,
    ) -> dict[str, Any]:
        """Auto-reconcile bank statement rows against internal ledger rows."""
        tol = Decimal(str(tolerance))
        matched: list[dict[str, Any]] = []
        used_ledger: set[int] = set()
        unmatched_bank: list[dict[str, Any]] = []

        for b_row in bank_rows:
            b_amt = _dec(b_row.get(amount_key, 0))
            b_cp = str(b_row.get(counterparty_key, "")).strip().lower()
            found_idx = -1
            for idx, l_row in enumerate(ledger_rows):
                if idx in used_ledger:
                    continue
                l_amt = _dec(l_row.get(amount_key, 0))
                if abs(b_amt - l_amt) > tol:
                    continue
                l_cp = str(l_row.get(counterparty_key, "")).strip().lower()
                if b_cp and l_cp and b_cp not in l_cp and l_cp not in b_cp:
                    continue
                found_idx = idx
                break
            if found_idx >= 0:
                used_ledger.add(found_idx)
                matched.append({"bank": b_row, "ledger": ledger_rows[found_idx]})
            else:
                unmatched_bank.append(b_row)

        unmatched_ledger = [row for idx, row in enumerate(ledger_rows) if idx not in used_ledger]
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
        "FinanceOps",
        inputList=[
            atomicMg.param(
                "amount", types="Float", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            )
        ],
        outputList=[
            atomicMg.param("chinese_upper", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def amount_to_chinese_upper(amount: float | str) -> str:
        """Convert a numeric currency amount to standard Chinese financial uppercase words."""
        val = _q2(_dec(amount))
        negative = val < 0
        val = abs(val)
        cents_total = int((val * 100).to_integral_value(rounding=ROUND_HALF_UP))
        yuan = cents_total // 100
        jiao = (cents_total // 10) % 10
        fen = cents_total % 10

        if cents_total == 0:
            return "零元整"

        yuan_parts: list[str] = []
        if yuan > 0:
            groups: list[int] = []
            tmp = yuan
            while tmp > 0:
                groups.append(tmp % 10000)
                tmp //= 10000
            need_zero = False
            for g_idx in range(len(groups) - 1, -1, -1):
                g_val = groups[g_idx]
                if g_val == 0:
                    need_zero = True
                else:
                    if need_zero or (yuan_parts and g_val < 1000):
                        yuan_parts.append("零")
                    yuan_parts.append(_convert_four_digits(g_val) + _CN_BIG_UNITS[g_idx])
                    need_zero = False
            yuan_str = "".join(yuan_parts) + "元"
        else:
            yuan_str = ""

        if jiao == 0 and fen == 0:
            frac_str = "整"
        elif jiao == 0:
            frac_str = ("零" if yuan_str else "") + f"{_CN_DIGITS[fen]}分"
        elif fen == 0:
            frac_str = f"{_CN_DIGITS[jiao]}角整"
        else:
            frac_str = f"{_CN_DIGITS[jiao]}角{_CN_DIGITS[fen]}分"

        return ("负" if negative else "") + yuan_str + frac_str

    @staticmethod
    @atomicMg.atomic(
        "FinanceOps",
        inputList=[
            atomicMg.param(
                "amount", types="Float", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "tax_rate", types="Float", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "mode",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_TAX_MODE_OPTIONS,
                required=False,
            ),
        ],
        outputList=[
            atomicMg.param("breakdown", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def calculate_tax_breakdown(
        amount: float | str,
        tax_rate: float | str,
        mode: str = "inclusive",
    ) -> dict[str, float]:
        """Compute exact Decimal tax-exclusive amount, tax amount, and tax-inclusive total."""
        amt = _dec(amount)
        rate = _dec(tax_rate)
        if rate > Decimal(1):
            rate = rate / Decimal(100)

        m = mode.strip().lower()
        if m == "inclusive":
            excl = _q2(amt / (Decimal(1) + rate))
            tax = _q2(amt - excl)
            incl = _q2(amt)
        elif m == "exclusive":
            excl = _q2(amt)
            tax = _q2(excl * rate)
            incl = _q2(excl + tax)
        else:
            raise ValueError(f"Unsupported mode '{mode}'. Expected 'inclusive' or 'exclusive'.")

        return {
            "amount_without_tax": float(excl),
            "tax_amount": float(tax),
            "total_amount": float(incl),
            "tax_rate": float(rate),
        }

    @staticmethod
    @atomicMg.atomic(
        "FinanceOps",
        inputList=[
            atomicMg.param(
                "tax_id", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            )
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def validate_china_tax_id(tax_id: str) -> dict[str, Any]:
        """Validate 18-char GB 32100-2015 Unified Social Credit Code or 15-digit legacy tax ID."""
        code = tax_id.strip().upper()
        if len(code) == 15 and code.isdigit():
            return {"tax_id": code, "valid": True, "kind": "legacy_15"}
        if len(code) != 18:
            return {"tax_id": code, "valid": False, "kind": "invalid_length"}
        if any(ch not in _USCC_CHARS for ch in code):
            return {"tax_id": code, "valid": False, "kind": "invalid_chars"}

        total = sum(_USCC_CHARS.index(code[i]) * _USCC_WEIGHTS[i] for i in range(17))
        check_idx = (31 - (total % 31)) % 31
        expected = _USCC_CHARS[check_idx]
        return {
            "tax_id": code,
            "valid": code[17] == expected,
            "kind": "uscc_18",
            "expected_check_char": expected,
        }
