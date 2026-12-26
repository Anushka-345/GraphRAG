from conftest import MemoryStore
from fastapi.testclient import TestClient

from financial_graphrag.api import create_app
from financial_graphrag.llm import LLMClient
from financial_graphrag.models import QueryResponse


class _ResearchGraph:
    def answer(self, question, top_k, owner_id):
        return QueryResponse(
            answer="Insufficient evidence was found.",
            evidence=[],
            calculations=[],
            insufficient_evidence=True,
            grounding_verified=False,
        )


def _register_and_login(client):
    registration = client.post(
        "/auth/register",
        json={
            "full_name": "Research User",
            "email": "research@example.com",
            "password": "StrongPassword7!",
            "confirm_password": "StrongPassword7!",
            "terms_accepted": True,
        },
    )
    assert registration.status_code == 201
    login = client.post(
        "/auth/login",
        json={
            "email": "research@example.com",
            "password": "StrongPassword7!",
            "remember_me": True,
        },
    )
    assert login.status_code == 200
    return login.json()["csrf_token"]


def test_upload_and_query_api_work_without_an_llm(settings):
    store = MemoryStore()
    app = create_app(
        settings=settings,
        store=store,
        llm_client=LLMClient(settings),
        research_graph=_ResearchGraph(),
    )

    with TestClient(app) as client:
        csrf = _register_and_login(client)
        upload = client.post(
            "/documents",
            files={
                "file": (
                    "facts.csv",
                    "symbol,period,revenue\nTESTCO,2024,125\n",
                    "text/csv",
                )
            },
            headers={"X-CSRF-Token": csrf},
        )
        query = client.post(
            "/query",
            json={"question": "What is the revenue?"},
            headers={"X-CSRF-Token": csrf},
        )

    assert upload.status_code == 201
    assert upload.json()["facts_extracted"] == 1
    assert len(store.documents) == 1
    assert query.status_code == 200
    assert query.json()["insufficient_evidence"] is True


def test_api_rejects_bad_file_type(settings):
    app = create_app(
        settings=settings,
        store=MemoryStore(),
        llm_client=LLMClient(settings),
        research_graph=_ResearchGraph(),
    )

    with TestClient(app) as client:
        csrf = _register_and_login(client)
        response = client.post(
            "/documents",
            files={"file": ("file.txt", b"not supported")},
            headers={"X-CSRF-Token": csrf},
        )

    assert response.status_code == 422


def test_langgraph_research_workflow_calculates_and_cites_retrieved_facts(settings):
    from conftest import NoLLM, evidence, fact

    from financial_graphrag.agents.graph import FinancialResearchGraph

    sources = [
        evidence("E1", [fact("revenue-2023", "revenue", "100", "2023")]),
        evidence("E2", [fact("revenue-2024", "revenue", "110", "2024")]),
    ]

    class _Retriever:
        def search(self, question, top_k, owner_id):
            return sources[:top_k]

    graph = FinancialResearchGraph(
        settings,
        store=None,
        llm_client=NoLLM(),
        retriever=_Retriever(),
    )

    response = graph.answer(
        "Calculate revenue percentage change from 2023 to 2024 for TESTCO.",
        5,
        "test-user",
    )

    assert response.grounding_verified is True
    assert response.insufficient_evidence is False
    assert response.calculations[0].value == 10
    assert "[E1]" in response.answer
    assert "[E2]" in response.answer
