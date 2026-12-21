"""Local PDF reading and invoice metadata shared by preview and confirmation."""
import re
from datetime import date
from io import BytesIO
from threading import Lock

_pdf_lock = Lock()


def read_pdf(content, read_image):
    import pypdfium2 as pdf

    pages = []
    # PDFium is not thread-safe. Release the lock before running OCR.
    with _pdf_lock, pdf.PdfDocument(content) as doc:
        if len(doc) > 10:
            raise ValueError("PDF exceeds preview limit")
        for page in doc:
            text = page.get_textpage().get_text_bounded().strip()
            if len(text) < 30:
                buf = BytesIO()
                page.render(scale=min(2, 1800 / max(page.get_size()))).to_pil().save(buf, "PNG")
                pages.append(buf.getvalue())
            else:
                pages.append(text[:30000])
            page.close()
    engine = "pdfium"
    for i, page in enumerate(pages):
        if isinstance(page, bytes):
            result = read_image(page)
            if not result["text"]:
                raise ValueError("Unreadable PDF page")
            engine = "pdfium+" + result["engine"]
            pages[i] = result["text"]
    return {"text": "\n".join(pages), "engine": engine, "confidence": None}


_NUMBER = re.compile(
    r"\b(?:invoice|inv\.?|facture)\s*(?:(?:number|no\.?|id|numéro)\s*[:#-]?|[#:]|(?=\d))"
    r"\s*([\w][\w./-]{0,79})", re.I)
_TOTAL = re.compile(
    r"^(?:(?:grand|invoice|gross|overall)\s+total|total(?:\s+(?:including tax|incl\.? tax|ttc|amount))?"
    r"|amount due|balance due|total due|amount payable|net payable)\s*[:=-]?\s*"
    r"(?:(?:USD|CAD|EUR|GBP|AUD|NZD|JPY|INR|CHF|CNY|MXN|US|CA)\s*)?[$€£]?\s*(\d[\d., ]*\d|\d)"
    r"(?:\s*(?:USD|CAD|EUR|GBP|AUD|NZD|JPY|INR|CHF|CNY|MXN|[$€£]))?$", re.I)


def money(raw):
    value = raw.replace(" ", "")
    if len(value) > 18:
        return None
    if re.search(r"[.,]\d{2}$", value):
        return float(re.sub("[.,]", "", value[:-3]) + "." + value[-2:])
    return float(re.sub("[.,]", "", value))


def invoice_fields(text, parse_date):
    lines = [s.strip() for s in text.splitlines() if s.strip()]
    header = "\n".join(lines[:25])
    number = _NUMBER.search(header)
    if re.search(r"^(?:payment |sales |tax )?receipt\b", header, re.I | re.M):
        return {"purchase_kind": "receipt"}
    if not (number or re.search(r"\b(?:invoice|facture)\b", header, re.I)):
        return {"purchase_kind": "receipt" if re.search(r"\b(receipt|cashier|change|thank you)\b", text, re.I) else "unknown"}
    fields = {"purchase_kind": "invoice", "invoice_number": number[1] if number else None}
    currency = re.search(r"\b(USD|CAD|EUR|GBP|AUD|NZD|JPY|INR|CHF|CNY|MXN)\b", text, re.I)
    if currency:
        fields["suggested_currency"] = currency[1].upper()
    if re.search(r"\b(?:due date|date due|payment due)\b", text, re.I):
        fields["suggested_date"] = None
    totals = []
    vendor = None
    for i, line in enumerate(lines):
        following = lines[i+1] if i+1 < len(lines) else ""
        pair = line + " " + following
        if re.match(r"^(invoice date|date of issue|issued on|issue date|date issued|date de facture|date:)", line, re.I):
            issued = parse_date(pair)
            if issued:
                fields["suggested_date"] = issued.isoformat()
        seller = re.match(r"^(?:from|vendor|supplier|seller|issued by)\s*:?\s+(.+)", pair if line.endswith(":") or line.lower() in ("from","vendor","supplier","seller") else line, re.I)
        if seller:
            fields.setdefault("suggested_vendor", seller[1][:160])
        if i < 15 and not vendor and re.match(r"^[^\W\d_]", line) and not re.search(
            r"\b(invoice|facture|inv|due|date|issued|bill|billing|ship|customer|total|amount|payment|description|tax|page|terms|order|account)\b|@", line, re.I
        ) and not (re.search(r"\d", line) and parse_date(line)):
            vendor = line[:160]
        match = _TOTAL.fullmatch(line) or _TOTAL.fullmatch(pair)
        if match and (value := money(match[1])) is not None:
            totals.append((bool(re.search(r"due|payable", line, re.I)), value))
        if re.match(r"^(?:GST/)?HST\b", line, re.I):
            tax = re.search(r"[$]?([\d,]+\.\d{2})$", line) or re.fullmatch(r"[$]?([\d,]+\.\d{2})", following)
            if tax:
                fields["suggested_hst_amount"] = money(tax[1])
    fields.setdefault("suggested_vendor", vendor)
    fields["suggested_amount"] = next((v for due, v in reversed(totals) if not due),
                                      totals[-1][1] if totals else None)
    return fields


def fill_missing(result, model):
    if result["purchase_kind"] == "unknown" and model.get("kind") in ("invoice", "receipt"):
        result["purchase_kind"] = model["kind"]
    if result["purchase_kind"] != "invoice":
        return
    for key, target, limit in (("vendor", "suggested_vendor", 160), ("invoice_number", "invoice_number", 80)):
        value = model.get(key)
        if not result.get(target) and isinstance(value, str) and value.isprintable():
            result[target] = value.strip()[:limit]
    if not result.get("suggested_date"):
        try:
            result["suggested_date"] = date.fromisoformat(model.get("issue_date")).isoformat()
        except (TypeError, ValueError):
            pass
    if model.get("currency") in ("CAD", "USD", "GBP", "EUR", "AUD", "NZD", "JPY", "INR", "CHF", "CNY", "MXN") and not re.search(
            r"\b(CAD|USD|EUR|GBP)\b", result["ocr_text"], re.I):
        result["suggested_currency"] = model["currency"]
