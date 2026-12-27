from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ParsedSegment(BaseModel):
    text: str = Field(min_length=1)
    page_number: int | None = Field(default=None, ge=1)
    sheet_name: str | None = None
    row_number: int | None = Field(default=None, ge=1)
    table_values: dict[str, str] = Field(default_factory=dict)


class ExtractedEntity(BaseModel):
    key: str = Field(pattern=r"^(ticker|company|metric|date):[a-z0-9._-]{1,100}$")
    name: str = Field(min_length=1, max_length=120)
    entity_type: Literal["ticker", "company", "metric", "date"]


class FinancialFact(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    id: str = Field(pattern=r"^[a-f0-9]{64}$")
    metric: str = Field(pattern=r"^[a-z][a-z0-9_]{0,49}$")
    value: Decimal
    period: str | None = Field(default=None, max_length=40)
    unit: str | None = Field(default=None, max_length=30)
    symbol: str | None = Field(default=None, pattern=r"^[A-Z][A-Z0-9.-]{0,9}$", max_length=10)
    company: str | None = Field(default=None, max_length=120)
    source_name: str = Field(min_length=1, max_length=255)
    page_number: int | None = Field(default=None, ge=1)
    sheet_name: str | None = Field(default=None, max_length=120)
    row_number: int | None = Field(default=None, ge=1)


class DocumentChunk(BaseModel):
    id: str = Field(pattern=r"^[a-f0-9]{64}$")
    document_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    text: str = Field(min_length=1)
    source_name: str = Field(min_length=1, max_length=255)
    page_number: int | None = Field(default=None, ge=1)
    sheet_name: str | None = Field(default=None, max_length=120)
    row_number: int | None = Field(default=None, ge=1)
    embedding: list[float] | None = None
    facts: list[FinancialFact] = Field(default_factory=list)
    entities: list[ExtractedEntity] = Field(default_factory=list)


class Evidence(BaseModel):
    evidence_id: str
    source_name: str
    page_number: int | None = None
    sheet_name: str | None = None
    row_number: int | None = None
    excerpt: str
    score: float
    facts: list[FinancialFact] = Field(default_factory=list)


class CalculationResult(BaseModel):
    metric: str
    formula: str
    value: Decimal
    unit: str
    periods: list[str]
    input_values: list[Decimal]
    evidence_ids: list[str]


class IngestResponse(BaseModel):
    document_id: str
    source_name: str
    chunks_created: int
    facts_extracted: int
    entities_extracted: int
    embedding_mode: Literal["enabled", "disabled"]


class QueryRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=10)


class QueryResponse(BaseModel):
    answer: str
    evidence: list[Evidence]
    calculations: list[CalculationResult]
    insufficient_evidence: bool
    grounding_verified: bool
    disclaimer: str = "Informational research only; not financial advice."
