import csv
import hashlib
import io
import json
import re
from decimal import Decimal, InvalidOperation
from pathlib import PurePath
from zipfile import BadZipFile

from openpyxl import load_workbook
from pypdf import PdfReader

from financial_graphrag.models import ParsedSegment

SUPPORTED_EXTENSIONS = {".pdf", ".csv", ".xlsx"}
METRIC_ALIASES = {
    "cashandcashequivalents": "cash_and_cash_equivalents",
    "closeprice": "close_price",
    "eps": "eps",
    "ebitda": "ebitda",
    "freecashflow": "free_cash_flow",
    "longtermdebt": "long_term_debt",
    "marketcap": "market_cap",
    "netincome": "net_income",
    "operatingincome": "operating_income",
    "revenue": "revenue",
    "sharesoutstanding": "shares_outstanding",
    "totalassets": "total_assets",
    "totalequity": "total_equity",
    "totalliabilities": "total_liabilities",
}
EXPLICIT_METRICS = {
    "cash",
    "cash_and_cash_equivalents",
    "close_price",
    "debt",
    "dividend_per_share",
    "ebitda",
    "eps",
    "free_cash_flow",
    "long_term_debt",
    "market_cap",
    "net_income",
    "operating_income",
    "revenue",
    "shares_outstanding",
    "total_assets",
    "total_equity",
    "total_liabilities",
}


class DocumentParseError(ValueError):
    """Raised when an upload is validly sized but cannot be safely parsed."""


def _header_key(value: object) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(value or "").strip().lower()).strip("_")


def _metric_name(value: object) -> str | None:
    raw = str(value or "").strip().lower()
    compact = re.sub(r"[^a-z0-9]+", "", raw)
    if compact in METRIC_ALIASES:
        return METRIC_ALIASES[compact]
    normalized = _header_key(raw)
    if normalized and re.fullmatch(r"[a-z][a-z0-9_]{0,49}", normalized):
        return normalized
    return None


def _parse_decimal(value: object):
    text = str(value or "").strip()
    if not text:
        return None
    negative = text.startswith("(") and text.endswith(")")
    cleaned = re.sub(r"[\s,$€£¥₹]", "", text.strip("()"))
    cleaned = cleaned.replace("%", "")
    try:
        number = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not number.is_finite():
        return None
    if len(number.as_tuple().digits) > 28 or number.adjusted() > 30 or number.adjusted() < -18:
        return None
    return -number if negative else number


def _row_facts(
    row: dict[str, str], row_number: int, document_id: str, source_name: str, sheet_name: str | None
) -> list[dict]:
    normalized = {_header_key(key): value for key, value in row.items() if key is not None}
    period = next(
        (
            str(normalized[key]).strip()
            for key in ("period", "fiscal_period", "date", "year")
            if normalized.get(key)
        ),
        None,
    )
    if period and len(period) > 40:
        period = None
    symbol = next(
        (
            str(normalized[key]).strip().upper()
            for key in ("ticker", "symbol")
            if normalized.get(key)
        ),
        None,
    )
    if symbol and not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,9}", symbol):
        symbol = None
    company = next(
        (
            str(normalized[key]).strip()
            for key in ("company", "company_name", "issuer")
            if normalized.get(key)
        ),
        None,
    )
    company = company[:120] if company else None
    unit = str(normalized.get("unit") or normalized.get("currency") or "").strip() or None
    if unit and len(unit) > 30:
        unit = None

    facts: list[dict] = []
    metric_key = next((key for key in ("metric", "name", "field") if key in normalized), None)
    value_key = next((key for key in ("value", "amount") if key in normalized), None)
    candidates: list[tuple[str, object]] = []
    if metric_key and value_key:
        metric = _metric_name(normalized[metric_key])
        if metric:
            candidates.append((metric, normalized[value_key]))
    else:
        for key, value in normalized.items():
            metric = _metric_name(key)
            if metric in EXPLICIT_METRICS:
                candidates.append((metric, value))

    for metric, raw_value in candidates:
        number = _parse_decimal(raw_value)
        if number is None:
            continue
        stable = f"{document_id}:{sheet_name or ''}:{row_number}:{metric}"
        facts.append(
            {
                "id": hashlib.sha256(stable.encode("utf-8")).hexdigest(),
                "metric": metric,
                "value": number,
                "period": period,
                "unit": unit,
                "symbol": symbol,
                "company": company,
                "source_name": source_name,
                "sheet_name": sheet_name,
                "row_number": row_number,
            }
        )
    return facts


def _table_segment(
    row: dict[str, str],
    row_number: int,
    document_id: str,
    source_name: str,
    sheet_name: str | None,
) -> ParsedSegment:
    values = {
        str(key): str(value) for key, value in row.items() if key is not None and value is not None
    }
    rendered = ", ".join(f"{key}: {value}" for key, value in values.items())
    return ParsedSegment(
        text=rendered,
        sheet_name=sheet_name,
        row_number=row_number,
        table_values={
            **values,
            "__facts_json__": json.dumps(
                [
                    {**fact, "value": str(fact["value"])}
                    for fact in _row_facts(row, row_number, document_id, source_name, sheet_name)
                ]
            ),
        },
    )


def parse_document(
    filename: str,
    content: bytes,
    document_id: str,
    max_pdf_pages: int,
    max_table_rows: int,
) -> tuple[str, list[ParsedSegment]]:
    extension = PurePath(filename).suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS:
        raise DocumentParseError("Supported file types are PDF, CSV, and XLSX.")
    if not content:
        raise DocumentParseError("The uploaded file is empty.")

    if extension == ".pdf":
        if not content.startswith(b"%PDF-"):
            raise DocumentParseError("The file extension is PDF but its signature is invalid.")
        try:
            reader = PdfReader(io.BytesIO(content), strict=True)
            if len(reader.pages) > max_pdf_pages:
                raise DocumentParseError(f"PDF page limit exceeded ({max_pdf_pages}).")
            segments = []
            for page_number, page in enumerate(reader.pages, start=1):
                text = (page.extract_text() or "").strip()
                if text:
                    segments.append(ParsedSegment(text=text, page_number=page_number))
        except DocumentParseError:
            raise
        except Exception as exc:
            raise DocumentParseError("The PDF could not be parsed as a valid document.") from exc
        if not segments:
            raise DocumentParseError(
                "No selectable text was found in the PDF. Scanned/OCR-only files are not supported."
            )
        return "application/pdf", segments

    if extension == ".csv":
        try:
            text = content.decode("utf-8-sig")
            rows = list(csv.DictReader(io.StringIO(text)))
        except (UnicodeDecodeError, csv.Error) as exc:
            raise DocumentParseError("CSV files must be valid UTF-8 with a header row.") from exc
        if not rows:
            raise DocumentParseError("CSV must contain a header and at least one data row.")
        if len(rows) > max_table_rows:
            raise DocumentParseError(f"CSV row limit exceeded ({max_table_rows}).")
        if not rows[0] or not any(key for key in rows[0] if key):
            raise DocumentParseError("CSV must contain at least one named column.")
        return "text/csv", [
            _table_segment(row, row_number, document_id, filename, None)
            for row_number, row in enumerate(rows, start=2)
            if any(value not in (None, "") for value in row.values())
        ]

    if not content.startswith(b"PK"):
        raise DocumentParseError("The file extension is XLSX but its ZIP signature is invalid.")
    workbook = None
    try:
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        segments: list[ParsedSegment] = []
        total_rows = 0
        for sheet in workbook.worksheets:
            iterator = sheet.iter_rows(values_only=True)
            header_row = next(iterator, None)
            if not header_row or not any(value is not None for value in header_row):
                continue
            headers = [_header_key(value) for value in header_row]
            if not any(headers):
                continue
            for row_number, values in enumerate(iterator, start=2):
                if not any(value is not None for value in values):
                    continue
                total_rows += 1
                if total_rows > max_table_rows:
                    raise DocumentParseError(f"Workbook row limit exceeded ({max_table_rows}).")
                row = {
                    headers[index]: str(value)
                    for index, value in enumerate(values)
                    if index < len(headers) and headers[index] and value is not None
                }
                segments.append(_table_segment(row, row_number, document_id, filename, sheet.title))
    except DocumentParseError:
        raise
    except (BadZipFile, OSError, ValueError, KeyError) as exc:
        raise DocumentParseError("The XLSX file could not be parsed as a valid workbook.") from exc
    finally:
        if workbook is not None:
            workbook.close()
    if not segments:
        raise DocumentParseError("The workbook has no non-empty data rows with headers.")
    return (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        segments,
    )
