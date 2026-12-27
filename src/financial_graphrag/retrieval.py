import re
from decimal import Decimal

from financial_graphrag.config import Settings
from financial_graphrag.llm import LLMClient
from financial_graphrag.models import Evidence, FinancialFact
from financial_graphrag.storage.neo4j import Neo4jStore


class HybridRetriever:
    def __init__(self, settings: Settings, store: Neo4jStore, llm_client: LLMClient):
        self.settings = settings
        self.store = store
        self.llm_client = llm_client

    def search(self, question: str, top_k: int, owner_id: str) -> list[Evidence]:
        fulltext = self.store.search_fulltext(question, top_k * 3, owner_id)
        vector = []
        if self.llm_client.configured:
            query_embedding = self.llm_client.embed_texts([question])[0]
            if len(query_embedding) != self.settings.vector_dimensions:
                raise RuntimeError("Query embedding dimension does not match VECTOR_DIMENSIONS.")
            vector = self.store.search_vector(
                query_embedding, min(1000, top_k * 20), owner_id
            )

        fused: dict[str, dict] = {}
        for results in (fulltext, vector):
            for rank, item in enumerate(results, start=1):
                current = fused.setdefault(
                    item["id"],
                    {**item, "rrf_score": 0.0},
                )
                current["rrf_score"] += 1.0 / (60 + rank)
        ranked = sorted(fused.values(), key=lambda item: item["rrf_score"], reverse=True)

        evidence = []
        for index, item in enumerate(ranked[:top_k], start=1):
            facts = [
                FinancialFact.model_validate(
                    {
                        **fact,
                        "value": Decimal(str(fact["value"])),
                    }
                )
                for fact in item["facts"]
            ]
            evidence.append(
                Evidence(
                    evidence_id=f"E{index}",
                    source_name=item["source_name"],
                    page_number=item["page_number"],
                    sheet_name=item["sheet_name"],
                    row_number=item["row_number"],
                    excerpt=re.sub(r"\s+", " ", item["text"]).strip()[:1800],
                    score=item["rrf_score"],
                    facts=facts,
                )
            )
        return evidence
