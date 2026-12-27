import re
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from financial_graphrag.agents.grounding import (
    calculation_answer,
    excerpt_answer,
    verify_answer,
)
from financial_graphrag.calculations import calculate_from_evidence
from financial_graphrag.config import Settings
from financial_graphrag.llm import LLMClient
from financial_graphrag.models import CalculationResult, Evidence, QueryResponse
from financial_graphrag.retrieval import HybridRetriever
from financial_graphrag.storage.neo4j import Neo4jStore

CALCULATION_INTENT = re.compile(r"\b(growth|change|percent|percentage|cagr|compound)\b", re.I)


class ResearchState(TypedDict, total=False):
    question: str
    top_k: int
    owner_id: str
    evidence: list[Evidence]
    calculation: CalculationResult | None
    calculation_error: str | None
    answer: str
    insufficient_evidence: bool
    grounding_verified: bool


class FinancialResearchGraph:
    def __init__(
        self,
        settings: Settings,
        store: Neo4jStore,
        llm_client: LLMClient,
        retriever: HybridRetriever | None = None,
    ):
        self.settings = settings
        self.store = store
        self.llm_client = llm_client
        self.retriever = retriever or HybridRetriever(settings, store, llm_client)
        workflow = StateGraph(ResearchState)
        workflow.add_node("retrieve", self._retrieve)
        workflow.add_node("calculate", self._calculate)
        workflow.add_node("draft", self._draft)
        workflow.add_node("verify", self._verify)
        workflow.add_edge(START, "retrieve")
        workflow.add_edge("retrieve", "calculate")
        workflow.add_edge("calculate", "draft")
        workflow.add_edge("draft", "verify")
        workflow.add_edge("verify", END)
        self.graph = workflow.compile()

    def answer(self, question: str, top_k: int, owner_id: str) -> QueryResponse:
        state = self.graph.invoke(
            {"question": question, "top_k": top_k, "owner_id": owner_id}
        )
        return QueryResponse(
            answer=state["answer"],
            evidence=state.get("evidence", []),
            calculations=[state["calculation"]] if state.get("calculation") else [],
            insufficient_evidence=state.get("insufficient_evidence", False),
            grounding_verified=state.get("grounding_verified", False),
        )

    def _retrieve(self, state: ResearchState) -> dict:
        return {
            "evidence": self.retriever.search(
                state["question"], state["top_k"], state["owner_id"]
            ),
        }

    @staticmethod
    def _calculate(state: ResearchState) -> dict:
        calculation, error = calculate_from_evidence(state["question"], state["evidence"])
        return {"calculation": calculation, "calculation_error": error}

    def _draft(self, state: ResearchState) -> dict:
        evidence = state["evidence"]
        calculation = state.get("calculation")
        if calculation:
            return {"answer": calculation_answer(calculation), "insufficient_evidence": False}
        if not evidence:
            return {
                "answer": excerpt_answer([]),
                "insufficient_evidence": True,
            }
        if state.get("calculation_error"):
            message = (
                f"Insufficient evidence for a reliable calculation: {state['calculation_error']}"
            )
            excerpts = excerpt_answer(evidence)
            return {
                "answer": f"{message}\n{excerpts}",
                "insufficient_evidence": True,
            }
        if self.llm_client.configured:
            answer = self.llm_client.draft_answer(state["question"], evidence)
        else:
            answer = excerpt_answer(evidence)
        return {
            "answer": answer,
            "insufficient_evidence": bool(
                re.search(r"\b(insufficient evidence|not enough evidence)\b", answer, re.I)
            ),
        }

    @staticmethod
    def _verify(state: ResearchState) -> dict:
        answer = state["answer"]
        evidence = state.get("evidence", [])
        if state.get("calculation"):
            return {"grounding_verified": True}
        if not evidence:
            return {"grounding_verified": False}
        verified = verify_answer(answer, evidence)
        if not verified:
            answer = excerpt_answer(evidence)
            verified = verify_answer(answer, evidence)
        return {"answer": answer, "grounding_verified": verified}
