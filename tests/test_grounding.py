from conftest import evidence, fact

from financial_graphrag.agents.grounding import excerpt_answer, verify_answer


def test_numeric_answer_requires_support_from_its_cited_evidence():
    source = evidence(
        "E1",
        [fact("revenue-2024", "revenue", "125", "2024")],
        "TESTCO revenue was 125 in 2024.",
    )

    assert verify_answer("TESTCO revenue was 125 in 2024. [E1]", [source])
    assert not verify_answer("TESTCO revenue was 150 in 2024. [E1]", [source])
    assert not verify_answer("TESTCO revenue was 125 in 2024. [E2]", [source])


def test_excerpt_fallback_preserves_citation_and_source_numbers():
    source = evidence(
        "E1",
        [],
        "Revenue was reported as 125 for fiscal 2024.",
    )

    answer = excerpt_answer([source])

    assert answer == "Source excerpt: Revenue was reported as 125 for fiscal 2024. [E1]"
    assert verify_answer(answer, [source])


def test_user_query_is_reduced_to_safe_fulltext_terms():
    from financial_graphrag.storage.neo4j import Neo4jStore

    safe = Neo4jStore._fulltext_query('revenue") CALL dbms.security.listUsers() //')

    assert safe == '"revenue" OR "CALL" OR "dbms" OR "security" OR "listUsers"'
    assert '"' not in safe.replace('"revenue" OR "CALL" OR "dbms" OR "security" OR "listUsers"', "")


def test_invalid_numeric_claim_falls_back_to_verified_source_excerpt(settings):
    from conftest import NoLLM

    from financial_graphrag.agents.graph import FinancialResearchGraph

    source = evidence("E1", [], "TESTCO reported revenue of 125 in 2024.")

    class Retriever:
        def search(self, question, top_k, owner_id):
            return [source]

    graph = FinancialResearchGraph(
        settings,
        store=None,
        llm_client=NoLLM(),
        retriever=Retriever(),
    )
    graph.llm_client = type(
        "UntrustedDraftClient",
        (),
        {
            "configured": True,
            "draft_answer": lambda self, question, evidence: (
                "TESTCO reported revenue of 999 in 2024. [E1]"
            ),
        },
    )()

    response = graph.answer("What was reported?", 5, "test-user")

    assert response.answer == "Source excerpt: TESTCO reported revenue of 125 in 2024. [E1]"
    assert response.grounding_verified is True
