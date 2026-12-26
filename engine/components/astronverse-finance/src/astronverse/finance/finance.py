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

    # ------------------------------------------------------------------
    # E-Invoice, Railway E-Ticket & Customs Declaration Recognition
    # ------------------------------------------------------------------

    @staticmethod
    def _load_document_content(
        file_path: str = "",
        raw_text: str = "",
        _ocr_fn: Any = None,
    ) -> tuple[str, ET.Element | None, str]:
        """Extract plain text (and optional XML root) from XML, OFD, PDF, image, or raw text."""
        if raw_text and raw_text.strip():
            return raw_text, None, ""
        if not file_path or not file_path.strip():
            raise ValueError("file_path or raw_text is required.")

        path = pathlib.Path(file_path).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"Document file not found: {path}")

        suffix = path.suffix.lower()
        if suffix in (".xml", ".ofd") or zipfile.is_zipfile(path):
            xml_bytes: bytes
            if zipfile.is_zipfile(path):
                with zipfile.ZipFile(path, "r") as zf:
                    candidates = [
                        n
                        for n in zf.namelist()
                        if n.lower().endswith(".xml")
                        and any(k in n.lower() for k in ("invoice", "attach", "fapiao", "e_invoice", "railway", "ticket"))
                    ]
                    if not candidates:
                        candidates = [n for n in zf.namelist() if n.lower().endswith(".xml")]
                    if not candidates:
                        raise ValueError(f"No XML content found inside archive: {path}")
                    xml_bytes = zf.read(candidates[0])
            else:
                xml_bytes = path.read_bytes()
            root = ET.fromstring(xml_bytes)
            text_parts = [elem.text.strip() for elem in root.iter() if elem.text and elem.text.strip()]
            return "\n".join(text_parts), root, str(path)

        if suffix == ".pdf":
            extracted = ""
            try:
                from pypdf import PdfReader

                reader = PdfReader(str(path))
                extracted = "\n".join((page.extract_text() or "") for page in reader.pages).strip()
            except Exception:
                extracted = ""
            if not extracted:
                try:
                    import pdfplumber

                    with pdfplumber.open(str(path)) as pdf:
                        extracted = "\n".join((page.extract_text() or "") for page in pdf.pages).strip()
                except Exception:
                    extracted = ""
            if not extracted and _ocr_fn is not None:
                extracted = str(_ocr_fn(str(path)))
            return extracted, None, str(path)

        if suffix in (".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"):
            if _ocr_fn is not None:
                return str(_ocr_fn(str(path))), None, str(path)
            from astronverse.vision.offline_ocr import OfflineOCR

            ocr_res = OfflineOCR.recognize_image(image_path=str(path))
            return str(ocr_res.get("text", "")), None, str(path)

        return path.read_text(encoding="utf-8", errors="ignore"), None, str(path)

    @staticmethod
    def _extract_xml_items(root: ET.Element | None) -> list[dict[str, Any]]:
        if root is None:
            return []
        items: list[dict[str, Any]] = []
        item_tags = {"issuiteminformation", "goodsdetail", "detail", "item", "sph"}
        for elem in root.iter():
            if _strip_ns(elem.tag).lower() in item_tags:
                name = _find_first_text(elem, ("ItemName", "GoodsName", "Spmc", "Name"))
                if not name:
                    continue
                items.append(
                    {
                        "name": name,
                        "spec": _find_first_text(elem, ("SpecMod", "Specification", "Ggxh")),
                        "unit": _find_first_text(elem, ("MeaUnits", "Unit", "Dw")),
                        "quantity": _find_first_text(elem, ("Quantity", "Num", "Sl")),
                        "unit_price": _find_first_text(elem, ("UnPrice", "Price", "Dj")),
                        "amount": _find_first_text(elem, ("Amount", "Je")),
                        "tax_rate": _find_first_text(elem, ("TaxRate", "Slv")),
                        "tax_amount": _find_first_text(elem, ("ComTaxAm", "TaxAmount", "Se")),
                    }
                )
        return items

    @staticmethod
    def _parse_vat_einvoice_core(
        text: str,
        root: ET.Element | None,
        source_file: str,
        invoice_type: str,
    ) -> dict[str, Any]:
        def _grab(pattern: str) -> str:
            m = re.search(pattern, text)
            return m.group(1).strip() if m else ""

        if root is not None:
            amount = _q2(_dec(_find_first_text(root, ("TotalAmWithoutTax", "TaxExclusiveTotalAmount", "Amount", "Hjje"))))
            tax = _q2(_dec(_find_first_text(root, ("TotalTaxAm", "TaxTotalAmount", "TaxAmount", "Hjse"))))
            total = _q2(
                _dec(_find_first_text(root, ("TotalTax-includedAmount", "TaxInclusiveTotalAmount", "TotalAmount", "Jshj")))
            )
            if total == Decimal("0.00") and (amount != Decimal("0.00") or tax != Decimal("0.00")):
                total = _q2(amount + tax)
            return {
                "ok": True,
                "invoice_type": invoice_type,
                "source_file": source_file,
                "invoice_no": _find_first_text(root, ("InvoiceNumber", "InvoiceNo", "Fphm")),
                "invoice_code": _find_first_text(root, ("InvoiceCode", "Fpdm")),
                "check_code": _find_first_text(root, ("CheckCode", "Jym")),
                "issue_date": _find_first_text(root, ("IssueTime", "IssueDate", "Kprq")),
                "buyer_name": _find_first_text(root, ("BuyerName", "GmfMc")),
                "buyer_tax_id": _find_first_text(root, ("BuyerIdNum", "BuyerTaxID", "GmfNsrsbh")),
                "buyer_address_phone": _find_first_text(root, ("BuyerAddrTel", "GmfDzdh")),
                "buyer_bank_account": _find_first_text(root, ("BuyerBankAccount", "GmfYhzh")),
                "seller_name": _find_first_text(root, ("SellerName", "XsfMc")),
                "seller_tax_id": _find_first_text(root, ("SellerIdNum", "SellerTaxID", "XsfNsrsbh")),
                "seller_address_phone": _find_first_text(root, ("SellerAddrTel", "XsfDzdh")),
                "seller_bank_account": _find_first_text(root, ("SellerBankAccount", "XsfYhzh")),
                "amount_without_tax": float(amount),
                "tax_amount": float(tax),
                "total_amount": float(total),
                "total_amount_upper": _find_first_text(root, ("TotalTax-includedAmountInChinese", "JshjDx"))
                or FinanceOps.amount_to_chinese_upper(float(total)),
                "drawer": _find_first_text(root, ("Drawer", "Kpr")),
                "payee": _find_first_text(root, ("Payee", "Skr")),
                "reviewer": _find_first_text(root, ("Reviewer", "Fhr")),
                "remarks": _find_first_text(root, ("Remark", "Bz")),
                "items": FinanceOps._extract_xml_items(root),
            }

        invoice_no = _grab(r"发票号码[：:\s]*([0-9]{8,20})")
        invoice_code = _grab(r"发票代码[：:\s]*([0-9]{10,12})")
        check_code = _grab(r"校\s*验\s*码[：:\s]*([0-9A-Za-z\s]{6,25})")
        issue_date = _grab(r"开票日期[：:\s]*([0-9]{4}[年\-/][0-9]{1,2}[月\-/][0-9]{1,2}日?)")
        names = re.findall(r"名\s*称[：:\s]*([^\n\r]+)", text)
        buyer_name = _grab(r"购买方[^\n]*?名\s*称[：:\s]*([^\n\r]+)") or (names[0].strip() if len(names) >= 1 else "")
        seller_name = _grab(r"销售方[^\n]*?名\s*称[：:\s]*([^\n\r]+)") or (names[1].strip() if len(names) >= 2 else "")
        tax_ids = re.findall(r"\b[0-9A-HJ-NPQRTUWXY]{18}\b", text)
        buyer_tax_id = tax_ids[0] if len(tax_ids) >= 1 else ""
        seller_tax_id = tax_ids[1] if len(tax_ids) >= 2 else ""

        total_str = _grab(r"(?:价税合计|小写)[（(]?[^0-9\n]*?[）)]?[：:\s]*[¥￥]?\s*([0-9,]+\.[0-9]{2})")
        amount_str = _grab(r"(?:合计金额|不含税金额|合\s*计)[：:\s]*[¥￥]?\s*([0-9,]+\.[0-9]{2})")
        tax_str = _grab(r"(?:合计税额|税\s*额)[：:\s]*[¥￥]?\s*([0-9,]+\.[0-9]{2})")
        tax_rate = _grab(r"税\s*率[：:\s]*([0-9]+(?:\.[0-9]+)?%|免税|不征税)")

        total_dec = _q2(_dec(total_str)) if total_str else Decimal("0.00")
        tax_dec = _q2(_dec(tax_str)) if tax_str else Decimal("0.00")
        amount_dec = _q2(_dec(amount_str)) if amount_str else Decimal("0.00")
        if amount_dec == Decimal("0.00") and total_dec > Decimal("0.00") and tax_dec > Decimal("0.00"):
            amount_dec = _q2(total_dec - tax_dec)
        elif total_dec == Decimal("0.00") and (amount_dec > Decimal("0.00") or tax_dec > Decimal("0.00")):
            total_dec = _q2(amount_dec + tax_dec)

        return {
            "ok": True,
            "invoice_type": invoice_type,
            "source_file": source_file,
            "invoice_no": invoice_no,
            "invoice_code": invoice_code,
            "check_code": check_code.replace(" ", ""),
            "issue_date": issue_date,
            "buyer_name": buyer_name,
            "buyer_tax_id": buyer_tax_id,
            "buyer_address_phone": _grab(r"购买方[\s\S]{0,120}?地址[、,\s]*电话[：:\s]*([^\n\r]+)"),
            "buyer_bank_account": _grab(r"购买方[\s\S]{0,160}?开户行及账号[：:\s]*([^\n\r]+)"),
            "seller_name": seller_name,
            "seller_tax_id": seller_tax_id,
            "seller_address_phone": _grab(r"销售方[\s\S]{0,120}?地址[、,\s]*电话[：:\s]*([^\n\r]+)"),
            "seller_bank_account": _grab(r"销售方[\s\S]{0,160}?开户行及账号[：:\s]*([^\n\r]+)"),
            "tax_rate": tax_rate,
            "amount_without_tax": float(amount_dec),
            "tax_amount": float(tax_dec),
            "total_amount": float(total_dec),
            "total_amount_upper": FinanceOps.amount_to_chinese_upper(float(total_dec)) if total_dec else "",
            "drawer": _grab(r"开票人[：:\s]*([^\s\n\r]+)"),
            "payee": _grab(r"收款人[：:\s]*([^\s\n\r]+)"),
            "reviewer": _grab(r"复\s*核[：:\s]*([^\s\n\r]+)"),
            "remarks": _grab(r"备\s*注[：:\s]*([^\n\r]+)"),
            "items": [],
        }

    @staticmethod
    @atomicMg.atomic(
        "FinanceOps",
        inputList=[
            atomicMg.param(
                "file_path",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(
                    type=AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"filters": [".pdf", ".ofd", ".xml", ".png", ".jpg", ".jpeg", ".bmp", ".webp"], "file_type": "file"},
                ),
            ),
            atomicMg.param(
                "raw_text",
                types="Str",
                required=False,
                level=AtomicLevel.ADVANCED.value,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
        ],
        outputList=[
            atomicMg.param("invoice", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def recognize_einvoice_general(
        file_path: str = "",
        raw_text: str = "",
        _ocr_fn: Any = None,
    ) -> dict[str, Any]:
        """Recognize China General E-Invoice (电子发票-普通发票) from XML/OFD/PDF/image/text."""
        text, root, source_file = FinanceOps._load_document_content(file_path=file_path, raw_text=raw_text, _ocr_fn=_ocr_fn)
        return FinanceOps._parse_vat_einvoice_core(
            text=text,
            root=root,
            source_file=source_file,
            invoice_type="电子发票(普通发票)",
        )

    @staticmethod
    @atomicMg.atomic(
        "FinanceOps",
        inputList=[
            atomicMg.param(
                "file_path",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(
                    type=AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"filters": [".pdf", ".ofd", ".xml", ".png", ".jpg", ".jpeg", ".bmp", ".webp"], "file_type": "file"},
                ),
            ),
            atomicMg.param(
                "raw_text",
                types="Str",
                required=False,
                level=AtomicLevel.ADVANCED.value,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
        ],
        outputList=[
            atomicMg.param("invoice", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def recognize_einvoice_special(
        file_path: str = "",
        raw_text: str = "",
        _ocr_fn: Any = None,
    ) -> dict[str, Any]:
        """Recognize China VAT Special E-Invoice (电子发票-增值税专用发票) from XML/OFD/PDF/image/text."""
        text, root, source_file = FinanceOps._load_document_content(file_path=file_path, raw_text=raw_text, _ocr_fn=_ocr_fn)
        return FinanceOps._parse_vat_einvoice_core(
            text=text,
            root=root,
            source_file=source_file,
            invoice_type="电子发票(增值税专用发票)",
        )

    @staticmethod
    @atomicMg.atomic(
        "FinanceOps",
        inputList=[
            atomicMg.param(
                "file_path",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(
                    type=AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"filters": [".pdf", ".ofd", ".xml", ".png", ".jpg", ".jpeg", ".bmp", ".webp"], "file_type": "file"},
                ),
            ),
            atomicMg.param(
                "raw_text",
                types="Str",
                required=False,
                level=AtomicLevel.ADVANCED.value,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
        ],
        outputList=[
            atomicMg.param("ticket", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def recognize_railway_eticket(
        file_path: str = "",
        raw_text: str = "",
        _ocr_fn: Any = None,
    ) -> dict[str, Any]:
        """Recognize China Railway E-Ticket (铁路电子客票) from XML/OFD/PDF/image/text."""
        text, root, source_file = FinanceOps._load_document_content(file_path=file_path, raw_text=raw_text, _ocr_fn=_ocr_fn)

        def _grab(pattern: str) -> str:
            m = re.search(pattern, text)
            return m.group(1).strip() if m else ""

        if root is not None:
            fare = _q2(_dec(_find_first_text(root, ("Fare", "TotalTax-includedAmount", "Pj", "TicketPrice"))))
            tax_rate_str = _find_first_text(root, ("TaxRate", "Slv")) or "9%"
            excl = _q2(_dec(_find_first_text(root, ("TotalAmWithoutTax", "Amount"))))
            tax = _q2(_dec(_find_first_text(root, ("TotalTaxAm", "TaxAmount"))))
            if fare > Decimal("0.00") and excl == Decimal("0.00") and tax == Decimal("0.00"):
                bd = FinanceOps.calculate_tax_breakdown(float(fare), 0.09, mode="inclusive")
                excl, tax = _dec(bd["amount_without_tax"]), _dec(bd["tax_amount"])
            return {
                "ok": True,
                "invoice_type": "铁路电子客票",
                "source_file": source_file,
                "invoice_no": _find_first_text(root, ("InvoiceNumber", "Fphm")),
                "ticket_no": _find_first_text(root, ("ElectronicTicketNumber", "TicketNo", "Dzkph")),
                "issue_date": _find_first_text(root, ("IssueTime", "IssueDate", "Kprq")),
                "business_type": _find_first_text(root, ("BusinessType", "Ywlx")) or "售票",
                "train_no": _find_first_text(root, ("TrainNumber", "TrainNo", "Cc")),
                "departure_station": _find_first_text(root, ("DepartureStation", "Cfz")),
                "arrival_station": _find_first_text(root, ("ArrivalStation", "Ddz")),
                "departure_date": _find_first_text(root, ("DepartureDate", "TravelDate", "Ccrq")),
                "departure_time": _find_first_text(root, ("DepartureTime", "Kcsj")),
                "seat_class": _find_first_text(root, ("SeatClass", "Xb")),
                "coach_seat": _find_first_text(root, ("SeatNumber", "Zwh")),
                "passenger_name": _find_first_text(root, ("PassengerName", "Lkxm")),
                "passenger_id": _find_first_text(root, ("PassengerIdNum", "Zjhm")),
                "fare": float(fare),
                "tax_rate": tax_rate_str,
                "amount_without_tax": float(excl),
                "tax_amount": float(tax),
                "buyer_name": _find_first_text(root, ("BuyerName", "GmfMc")),
                "buyer_tax_id": _find_first_text(root, ("BuyerIdNum", "GmfNsrsbh")),
            }

        invoice_no = _grab(r"发票号码[：:\s]*([0-9]{8,20})")
        ticket_no = _grab(r"电子客票号[：:\s]*([0-9A-Za-z]{12,25})")
        issue_date = _grab(r"开票日期[：:\s]*([0-9]{4}[年\-/][0-9]{1,2}[月\-/][0-9]{1,2}日?)")
        train_no = _grab(r"(?<![A-Za-z0-9])([GDZTKCY]\d{1,4})(?![A-Za-z0-9])")
        stations_m = re.search(r"([\u4e00-\u9fa5]{2,10}站)\s*(?:[-—>→至到]+\s*|\s+)([\u4e00-\u9fa5]{2,10}站)", text)
        dep_station = _grab(r"出发站[：:\s]*([\u4e00-\u9fa5]+站?)") or (stations_m.group(1) if stations_m else "")
        arr_station = _grab(r"到达站[：:\s]*([\u4e00-\u9fa5]+站?)") or (stations_m.group(2) if stations_m else "")
        dep_date = _grab(r"(?:乘车日期|发车日期)[：:\s]*([0-9]{4}[年\-/][0-9]{1,2}[月\-/][0-9]{1,2}日?)")
        dep_time = _grab(r"([0-2]?\d:[0-5]\d)\s*开") or _grab(r"开车时间[：:\s]*([0-2]?\d:[0-5]\d)")
        seat_class = _grab(r"(商务座|特等座|一等座|二等座|一等卧|二等卧|高级软卧|软卧|硬卧|软座|硬座|无座)")
        coach_seat = _grab(r"(\d{1,2}车\d{1,3}[A-Za-z]?号?(?:上铺|中铺|下铺)?)")
        passenger_name = _grab(r"(?:旅客姓名|姓名)[：:\s]*([\u4e00-\u9fa5A-Za-z·]{2,20})")
        passenger_id = _grab(r"(\d{6}[\d*]{8,10}[\dXx])")
        fare_str = _grab(r"(?:票\s*价|金额)[：:\s]*[¥￥]?\s*([0-9,]+\.[0-9]{1,2})") or _grab(r"[¥￥]\s*([0-9,]+\.[0-9]{1,2})")
        fare_dec = _q2(_dec(fare_str)) if fare_str else Decimal("0.00")
        bd = FinanceOps.calculate_tax_breakdown(float(fare_dec), 0.09, mode="inclusive") if fare_dec > 0 else {
            "amount_without_tax": 0.0,
            "tax_amount": 0.0,
        }
        tax_ids = re.findall(r"\b[0-9A-HJ-NPQRTUWXY]{18}\b", text)
        biz_type = "退票" if "退票" in text else ("改签" if "改签" in text else "售票")

        return {
            "ok": True,
            "invoice_type": "铁路电子客票",
            "source_file": source_file,
            "invoice_no": invoice_no,
            "ticket_no": ticket_no,
            "issue_date": issue_date,
            "business_type": biz_type,
            "train_no": train_no,
            "departure_station": dep_station,
            "arrival_station": arr_station,
            "departure_date": dep_date,
            "departure_time": dep_time,
            "seat_class": seat_class,
            "coach_seat": coach_seat,
            "passenger_name": passenger_name,
            "passenger_id": passenger_id,
            "fare": float(fare_dec),
            "tax_rate": "9%",
            "amount_without_tax": float(bd["amount_without_tax"]),
            "tax_amount": float(bd["tax_amount"]),
            "buyer_name": _grab(r"购买方名称[：:\s]*([^\n\r]+)"),
            "buyer_tax_id": tax_ids[0] if tax_ids else "",
        }

    @staticmethod
    @atomicMg.atomic(
        "FinanceOps",
        inputList=[
            atomicMg.param(
                "file_path",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(
                    type=AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"filters": [".pdf", ".png", ".jpg", ".jpeg", ".bmp", ".webp", ".xml", ".txt"], "file_type": "file"},
                ),
            ),
            atomicMg.param(
                "raw_text",
                types="Str",
                required=False,
                level=AtomicLevel.ADVANCED.value,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
        ],
        outputList=[
            atomicMg.param("declaration", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def recognize_customs_declaration(
        file_path: str = "",
        raw_text: str = "",
        _ocr_fn: Any = None,
    ) -> dict[str, Any]:
        """Recognize China Customs Import/Export Declaration (报关单识别) from PDF/image/XML/text."""
        text, _root, source_file = FinanceOps._load_document_content(file_path=file_path, raw_text=raw_text, _ocr_fn=_ocr_fn)

        def _grab(pattern: str) -> str:
            m = re.search(pattern, text)
            return m.group(1).strip() if m else ""

        decl_type = "出口货物报关单" if "出口货物报关单" in text or "出境关别" in text else "进口货物报关单"
        items: list[dict[str, Any]] = []
        for m in re.finditer(
            r"(?m)^\s*(\d{1,3})\s+(\d{8,10})\s+([^\s]+)\s+([0-9,.]+)\s+([0-9,.]+)\s+([0-9,.]+)\s*([A-Z]{3}|人民币|美元|欧元)?",
            text,
        ):
            items.append(
                {
                    "item_no": int(m.group(1)),
                    "hs_code": m.group(2),
                    "goods_name": m.group(3),
                    "quantity": m.group(4),
                    "unit_price": m.group(5),
                    "total_price": m.group(6),
                    "currency": (m.group(7) or "").strip(),
                }
            )

        return {
            "ok": True,
            "invoice_type": "报关单",
            "declaration_type": decl_type,
            "source_file": source_file,
            "customs_no": _grab(r"海关编号[：:\s]*([0-9]{18})"),
            "pre_entry_no": _grab(r"预录入编号[：:\s]*([0-9A-Za-z]{8,24})"),
            "entry_exit_port": _grab(r"(?:进境关别|出境关别)[：:\s]*([^\s\n\r]+)"),
            "import_export_date": _grab(r"(?:进口日期|出口日期)[：:\s]*([0-9]{4}[-/年]?[0-9]{2}[-/月]?[0-9]{2}日?)"),
            "declare_date": _grab(r"申报日期[：:\s]*([0-9]{4}[-/年]?[0-9]{2}[-/月]?[0-9]{2}日?)"),
            "record_no": _grab(r"备案号[：:\s]*([0-9A-Za-z]+)"),
            "consignee_consignor": _grab(r"(?:境内收货人|境内发货人|收发货人)[：:\s]*([^\n\r]+)"),
            "overseas_party": _grab(r"(?:境外发货人|境外收货人)[：:\s]*([^\n\r]+)"),
            "transport_mode": _grab(r"运输方式[：:\s]*([^\s\n\r]+)"),
            "vessel_voyage": _grab(r"运输工具名称及航次号[：:\s]*([^\n\r]+)"),
            "bill_of_lading_no": _grab(r"提运单号[：:\s]*([0-9A-Za-z\-]+)"),
            "supervision_mode": _grab(r"监管方式[：:\s]*([^\s\n\r]+)"),
            "exemption_nature": _grab(r"征免性质[：:\s]*([^\s\n\r]+)"),
            "contract_no": _grab(r"合同协议号[：:\s]*([0-9A-Za-z\-_/]+)"),
            "trade_country": _grab(r"贸易国[（(]?地区[）)]?[：:\s]*([^\s\n\r]+)"),
            "origin_dest_country": _grab(r"(?:启运国|运抵国)[（(]?地区[）)]?[：:\s]*([^\s\n\r]+)"),
            "loading_port": _grab(r"(?:装货港|指运港|经停港)[：:\s]*([^\s\n\r]+)"),
            "transaction_mode": _grab(r"成交方式[：:\s]*([A-Za-z]+|[^\s\n\r]+)"),
            "freight": _grab(r"运\s*费[：:\s]*([^\s\n\r]+)"),
            "insurance": _grab(r"保\s*费[：:\s]*([^\s\n\r]+)"),
            "misc_fee": _grab(r"杂\s*费[：:\s]*([^\s\n\r]+)"),
            "packages": _grab(r"件\s*数[：:\s]*([0-9,]+)"),
            "gross_weight": _grab(r"毛重[（(]?千克[）)]?[：:\s]*([0-9,.]+)"),
            "net_weight": _grab(r"净重[（(]?千克[）)]?[：:\s]*([0-9,.]+)"),
            "currency": _grab(r"币\s*制[：:\s]*([A-Z]{3}|人民币|美元|欧元|日元|港币)"),
            "items": items,
        }

    @staticmethod
    @atomicMg.atomic(
        "FinanceOps",
        inputList=[
            atomicMg.param(
                "file_path",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(
                    type=AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"filters": [".pdf", ".ofd", ".xml", ".png", ".jpg", ".jpeg", ".bmp", ".webp"], "file_type": "file"},
                ),
            ),
            atomicMg.param(
                "raw_text",
                types="Str",
                required=False,
                level=AtomicLevel.ADVANCED.value,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
        ],
        outputList=[
            atomicMg.param("invoice", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def recognize_einvoice(
        file_path: str = "",
        raw_text: str = "",
        _ocr_fn: Any = None,
    ) -> dict[str, Any]:
        """Auto-detect and recognize e-invoices (VAT Special, General, Railway E-Ticket, Customs Declaration)."""
        text, root, source_file = FinanceOps._load_document_content(file_path=file_path, raw_text=raw_text, _ocr_fn=_ocr_fn)
        if "报关单" in text or "海关编号" in text:
            return FinanceOps.recognize_customs_declaration(raw_text=text) | {"source_file": source_file}
        if "铁路电子客票" in text or "电子客票号" in text or (re.search(r"(?<![A-Za-z0-9])[GDZTKCY]\d{1,4}(?![A-Za-z0-9])", text) and "站" in text):
            return FinanceOps.recognize_railway_eticket(
                file_path=file_path if root is not None else "",
                raw_text="" if root is not None else text,
                _ocr_fn=_ocr_fn,
            )
        if "专用发票" in text or "增值税专用发票" in text:
            return FinanceOps._parse_vat_einvoice_core(
                text=text,
                root=root,
                source_file=source_file,
                invoice_type="电子发票(增值税专用发票)",
            )
        if "普通发票" in text:
            return FinanceOps._parse_vat_einvoice_core(
                text=text,
                root=root,
                source_file=source_file,
                invoice_type="电子发票(普通发票)",
            )
        return FinanceOps._parse_vat_einvoice_core(
            text=text,
            root=root,
            source_file=source_file,
            invoice_type="电子发票",
        )
