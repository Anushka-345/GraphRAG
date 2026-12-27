from financial_graphrag.models import DocumentChunk
from financial_graphrag.storage.neo4j import Neo4jStore


class _FakeResult:
    def __iter__(self):
        return iter(())

    def consume(self):
        return None


class _FakeSession:
    def __init__(self, calls):
        self.calls = calls

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def run(self, cypher, **parameters):
        self.calls.append((cypher, parameters))
        return _FakeResult()

    def execute_read(self, operation):
        return operation(self)

    def execute_write(self, operation):
        return operation(self)


class _FakeDriver:
    def __init__(self):
        self.calls = []

    def session(self):
        return _FakeSession(self.calls)


def test_user_document_text_is_a_parameter_not_cypher(settings):
    driver = _FakeDriver()
    store = Neo4jStore(settings, driver=driver)
    hostile_text = "'); MATCH (n) DETACH DELETE n //"
    chunk = DocumentChunk(
        id="a" * 64,
        document_id="b" * 64,
        text=hostile_text,
        source_name="filing.csv",
        row_number=2,
    )

    store.insert_document("b" * 64, "test-user", "filing.csv", "text/csv", [chunk])
    query, parameters = driver.calls[-1]

    assert hostile_text not in query
    assert parameters["chunks"][0]["text"] == hostile_text
    assert "d.source_names" in query


def test_fulltext_search_only_uses_fixed_query_template_and_parameters(settings):
    driver = _FakeDriver()
    store = Neo4jStore(settings, driver=driver)
    hostile_query = 'revenue") CALL dbms.security.listUsers() //'

    assert store.search_fulltext(hostile_query, 5, "test-user") == []
    query, parameters = driver.calls[-1]

    assert "db.index.fulltext.queryNodes('chunk_text', $search_query)" in query
    assert hostile_query not in query
    assert parameters["search_query"] == (
        '"revenue" OR "CALL" OR "dbms" OR "security" OR "listUsers"'
    )
    assert parameters["limit"] == 5
