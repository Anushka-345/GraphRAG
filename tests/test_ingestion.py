from io import BytesIO

import pytest
from openpyxl import Workbook

from financial_graphrag.ingestion.parsers import DocumentParseError, parse_document
from financial_graphrag.ingestion.service import IngestionService
from financial_graphrag.llm import LLMClient


def test_csv_keeps_row_provenance_and_extracts_explicit_metrics(settings):
    content = (
        b"symbol,company,period,revenue,net income,unit\n"
        b"TESTCO,Example Test Company,2024,125.50,15.25,USD\n"
    )

    service_store = _RecordingStore()
    result = IngestionService(settings, service_store, LLMClient(settings)).ingest(
        "results.csv", content, "test-user"
    )

    assert result.chunks_created == 1
    assert result.facts_extracted == 2
    assert result.embedding_mode == "disabled"
    chunk = service_store.chunks[0]
    assert chunk.row_number == 2
    assert {fact.metric for fact in chunk.facts} == {"revenue", "net_income"}
    assert {fact.period for fact in chunk.facts} == {"2024"}
    assert all(
        entity.key.startswith(("ticker:", "company:", "metric:", "date:"))
        for entity in chunk.entities
    )


def test_xlsx_keeps_sheet_and_row_provenance(settings):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Annual Report"
    sheet.append(["symbol", "period", "revenue"])
    sheet.append(["TESTCO", "2024", 125])
    output = BytesIO()
    workbook.save(output)
    content = output.getvalue()

    _, segments = parse_document("report.xlsx", content, "a" * 64, 5, 20)

    assert len(segments) == 1
    assert segments[0].sheet_name == "Annual Report"
    assert segments[0].row_number == 2
    assert "revenue: 125" in segments[0].text


@pytest.mark.parametrize(
    ("filename", "content", "message"),
    [
        ("report.exe", b"data", "Supported file types"),
        ("report.pdf", b"not a pdf", "signature is invalid"),
        ("empty.csv", b"", "empty"),
    ],
)
def test_upload_rejects_unsupported_or_malformed_files(filename, content, message):
    with pytest.raises(DocumentParseError, match=message):
        parse_document(filename, content, "a" * 64, 5, 20)


def test_upload_size_limit_is_enforced(settings):
    service = IngestionService(settings, _RecordingStore(), LLMClient(settings))

    with pytest.raises(DocumentParseError, match="configured 1 MiB limit"):
        service.ingest("too-large.csv", b"x" * (1024 * 1024 + 1), "test-user")


def test_long_or_untrusted_table_metadata_does_not_break_entity_extraction(settings):
    store = _RecordingStore()
    content = (
        "company,period,revenue\n" + ("Long Co " * 20) + "," + ("untrusted " * 10) + ",12\n"
    ).encode()

    result = IngestionService(settings, store, LLMClient(settings)).ingest(
        "long.csv", content, "test-user"
    )

    assert result.facts_extracted == 1
    assert all(len(entity.key) <= 108 for entity in store.chunks[0].entities)


class _RecordingStore:
    def __init__(self):
        self.chunks = []

    def insert_document(self, document_id, owner_id, source_name, media_type, chunks):
        self.chunks = chunks
