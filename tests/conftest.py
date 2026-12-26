from decimal import Decimal

import pytest
from pydantic import SecretStr

from financial_graphrag.config import Settings
from financial_graphrag.models import Evidence, FinancialFact


class MemoryStore:
    def __init__(self):
        self.documents = []
        self.fulltext_results = []
        self.vector_results = []

    def verify_connectivity(self):
        return None

    def insert_document(self, document_id, owner_id, source_name, media_type, chunks):
        self.documents.append(
            {
                "document_id": document_id,
                "owner_id": owner_id,
                "source_name": source_name,
                "media_type": media_type,
                "chunks": chunks,
            }
        )

    def search_fulltext(self, query, limit, owner_id):
        return self.fulltext_results[:limit]

    def search_vector(self, embedding, limit, owner_id):
        return self.vector_results[:limit]

    def get_dashboard_overview(self, owner_id):
        return {
            "documents": 0,
            "completed_documents": 0,
            "failed_documents": 0,
            "pending_documents": 0,
            "entities": 0,
            "companies": 0,
            "tickers": 0,
            "metrics": 0,
            "investors": 0,
            "people": 0,
            "graph_relationships": 0,
            "facts": 0,
        }

    def get_dashboard_documents(self, owner_id, limit=20):
        return []

    def get_financial_facts(self, owner_id, metrics=None, limit=1000):
        return []

    def get_graph_overview(self, owner_id, limit=100):
        return {"nodes": [], "edges": []}


class NoLLM:
    configured = False


@pytest.fixture
def settings():
    return Settings(
        _env_file=None,
        auth_database_url="sqlite://",
        neo4j_password=SecretStr("test-only-password"),
        max_upload_mb=1,
        max_pdf_pages=5,
        max_table_rows=20,
        chunk_size=300,
        chunk_overlap=20,
    )


def fact(identifier: str, metric: str, value: str, period: str, symbol: str = "TESTCO"):
    import hashlib

    return FinancialFact(
        id=hashlib.sha256(identifier.encode()).hexdigest(),
        metric=metric,
        value=Decimal(value),
        period=period,
        symbol=symbol,
        source_name="unit-test.csv",
        row_number=2,
    )


def evidence(evidence_id: str, facts: list[FinancialFact], excerpt: str = ""):
    return Evidence(
        evidence_id=evidence_id,
        source_name="unit-test.csv",
        row_number=2,
        excerpt=excerpt,
        score=0.01,
        facts=facts,
    )
