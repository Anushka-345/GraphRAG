import re
from decimal import Decimal
from typing import Any

from neo4j import GraphDatabase

from financial_graphrag.config import Settings
from financial_graphrag.models import DocumentChunk


class Neo4jStore:
    def __init__(self, settings: Settings, driver=None):
        self.settings = settings
        self.driver = driver or GraphDatabase.driver(
            settings.neo4j_uri,
            auth=(settings.neo4j_user, settings.neo4j_password.get_secret_value()),
        )

    def close(self) -> None:
        self.driver.close()

    def verify_connectivity(self) -> None:
        self.driver.verify_connectivity()

    def ensure_schema(self) -> None:
        vector_dimensions = self.settings.vector_dimensions
        statements = [
            "CREATE CONSTRAINT document_id IF NOT EXISTS FOR (d:Document) REQUIRE d.id IS UNIQUE",
            "CREATE CONSTRAINT chunk_id IF NOT EXISTS FOR (c:Chunk) REQUIRE c.id IS UNIQUE",
            "CREATE CONSTRAINT entity_key IF NOT EXISTS FOR (e:Entity) REQUIRE e.key IS UNIQUE",
            "CREATE CONSTRAINT fact_id IF NOT EXISTS FOR (f:FinancialFact) REQUIRE f.id IS UNIQUE",
            "CREATE FULLTEXT INDEX chunk_text IF NOT EXISTS FOR (c:Chunk) ON EACH [c.text]",
            f"CREATE VECTOR INDEX chunk_embedding IF NOT EXISTS "
            f"FOR (c:Chunk) ON (c.embedding) OPTIONS {{indexConfig: "
            f"{{`vector.dimensions`: {vector_dimensions}, "
            "`vector.similarity_function`: 'cosine'}}",
        ]
        with self.driver.session() as session:
            for statement in statements:
                session.run(statement).consume()
            session.run("CALL db.awaitIndexes(300)").consume()

    def insert_document(
        self,
        document_id: str,
        owner_id: str,
        source_name: str,
        media_type: str,
        chunks: list[DocumentChunk],
    ) -> None:
        chunk_rows = []
        for chunk in chunks:
            facts = []
            for fact in chunk.facts:
                properties = fact.model_dump(exclude={"id", "value"})
                properties["value"] = format(fact.value, "f")
                properties["owner_id"] = owner_id
                if fact.company:
                    slug = re.sub(r"[^a-z0-9._-]+", "-", fact.company.lower()).strip("-")[:100]
                    if slug:
                        properties["company_entity_key"] = f"company:{slug}"
                facts.append({"id": fact.id, "properties": properties})
            chunk_rows.append(
                {
                    "id": chunk.id,
                    "text": chunk.text,
                    "source_name": chunk.source_name,
                    "document_id": chunk.document_id,
                    "owner_id": owner_id,
                    "page_number": chunk.page_number,
                    "sheet_name": chunk.sheet_name,
                    "row_number": chunk.row_number,
                    "embedding": chunk.embedding,
                    "facts": facts,
                    "entities": [
                        {
                            "key": entity.key,
                            "name": entity.name,
                            "type": entity.entity_type,
                        }
                        for entity in chunk.entities
                    ],
                }
            )
        query = """
        MERGE (d:Document {id: $document_id})
        ON CREATE SET d.source_name = $source_name,
                      d.source_names = [$source_name],
                      d.first_ingested_at = datetime(),
                      d.owner_id = $owner_id,
                      d.status = 'completed'
        SET d.source_names = CASE
                WHEN $source_name IN coalesce(d.source_names, [])
                THEN coalesce(d.source_names, [])
                ELSE coalesce(d.source_names, []) + $source_name
            END,
            d.last_ingested_at = datetime(),
            d.media_type = $media_type
        WITH d
        UNWIND $chunks AS chunk_data
        MERGE (c:Chunk {id: chunk_data.id})
        ON CREATE SET c.source_name = chunk_data.source_name
        SET c.text = chunk_data.text,
            c.document_id = chunk_data.document_id,
            c.owner_id = chunk_data.owner_id,
            c.page_number = chunk_data.page_number,
            c.sheet_name = chunk_data.sheet_name,
            c.row_number = chunk_data.row_number,
            c.embedding = chunk_data.embedding
        MERGE (d)-[:HAS_CHUNK]->(c)
        WITH c, chunk_data
        FOREACH (fact_data IN chunk_data.facts |
            MERGE (f:FinancialFact {id: fact_data.id})
            SET f += fact_data.properties
            MERGE (c)-[:CONTAINS_FACT]->(f)
            FOREACH (key IN CASE
                WHEN fact_data.properties.symbol IS NOT NULL
                    AND fact_data.properties.symbol <> ''
                THEN ['ticker:' + toLower(fact_data.properties.symbol)]
                ELSE [] END |
                MERGE (e:Entity {key: key})
                ON CREATE SET e.name = fact_data.properties.symbol, e.type = 'ticker'
                MERGE (f)-[:ABOUT]->(e)
            )
            FOREACH (key IN CASE
                WHEN fact_data.properties.company IS NOT NULL
                    AND fact_data.properties.company <> ''
                    AND fact_data.properties.company_entity_key IS NOT NULL
                THEN [fact_data.properties.company_entity_key]
                ELSE [] END |
                MERGE (e:Entity {key: key})
                ON CREATE SET e.name = fact_data.properties.company, e.type = 'company'
                MERGE (f)-[:ABOUT]->(e)
            )
        )
        FOREACH (entity_data IN chunk_data.entities |
            MERGE (e:Entity {key: entity_data.key})
            SET e.name = entity_data.name, e.type = entity_data.type
            MERGE (c)-[:MENTIONS]->(e)
        )
        """
        with self.driver.session() as session:
            session.execute_write(
                lambda tx: tx.run(
                    query,
                    document_id=document_id,
                    owner_id=owner_id,
                    source_name=source_name,
                    media_type=media_type,
                    chunks=chunk_rows,
                ).consume()
            )

    def search_fulltext(
        self, query: str, limit: int, owner_id: str
    ) -> list[dict[str, Any]]:
        safe_query = self._fulltext_query(query)
        if not safe_query:
            return []
        cypher = """
        CALL db.index.fulltext.queryNodes('chunk_text', $search_query)
        YIELD node, score
        WHERE node.owner_id = $owner_id
        OPTIONAL MATCH (node)-[:CONTAINS_FACT]->(f:FinancialFact)
        RETURN node.id AS id, node.text AS text, node.source_name AS source_name,
               node.page_number AS page_number, node.sheet_name AS sheet_name,
               node.row_number AS row_number, score,
               collect(DISTINCT properties(f)) AS facts
        ORDER BY score DESC
        LIMIT $limit
        """
        with self.driver.session() as session:
            records = session.execute_read(
                lambda tx: list(
                    tx.run(cypher, search_query=safe_query, limit=limit, owner_id=owner_id)
                )
            )
        return [self._record_to_dict(record) for record in records]

    def search_vector(
        self, embedding: list[float], limit: int, owner_id: str
    ) -> list[dict[str, Any]]:
        cypher = """
        CALL db.index.vector.queryNodes('chunk_embedding', $limit, $embedding)
        YIELD node, score
        WHERE node.owner_id = $owner_id
        OPTIONAL MATCH (node)-[:CONTAINS_FACT]->(f:FinancialFact)
        RETURN node.id AS id, node.text AS text, node.source_name AS source_name,
               node.page_number AS page_number, node.sheet_name AS sheet_name,
               node.row_number AS row_number, score,
               collect(DISTINCT properties(f)) AS facts
        ORDER BY score DESC
        """
        with self.driver.session() as session:
            records = session.execute_read(
                lambda tx: list(
                    tx.run(cypher, limit=limit, embedding=embedding, owner_id=owner_id)
                )
            )
        return [self._record_to_dict(record) for record in records]

    def get_dashboard_overview(self, owner_id: str | None) -> dict[str, int]:
        cypher = """
        CALL {
            MATCH (d:Document)
            WHERE $owner_id IS NULL OR d.owner_id = $owner_id
            RETURN count(d) AS documents,
                   count(CASE WHEN d.status = 'completed' THEN 1 END) AS completed_documents,
                   count(CASE WHEN d.status = 'failed' THEN 1 END) AS failed_documents,
                   count(CASE WHEN d.status = 'pending' THEN 1 END) AS pending_documents
        }
        CALL {
            MATCH (c:Chunk)-[:MENTIONS]->(e:Entity)
            WHERE $owner_id IS NULL OR c.owner_id = $owner_id
            RETURN count(DISTINCT e) AS entities,
                   count(DISTINCT CASE WHEN e.type = 'company' THEN e END) AS companies,
                   count(DISTINCT CASE WHEN e.type = 'ticker' THEN e END) AS tickers,
                   count(DISTINCT CASE WHEN e.type = 'metric' THEN e END) AS metrics,
                   count(DISTINCT CASE WHEN e.type = 'investor' THEN e END) AS investors,
                   count(DISTINCT CASE WHEN e.type = 'person' THEN e END) AS people
        }
        CALL {
            MATCH (c:Chunk)-[r:MENTIONS|CONTAINS_FACT]->()
            WHERE $owner_id IS NULL OR c.owner_id = $owner_id
            RETURN count(r) AS graph_relationships
        }
        CALL {
            MATCH (c:Chunk)-[:CONTAINS_FACT]->(f:FinancialFact)
            WHERE $owner_id IS NULL OR c.owner_id = $owner_id
            RETURN count(DISTINCT f) AS facts
        }
        RETURN documents, completed_documents, failed_documents, pending_documents,
               entities, companies, tickers, metrics, investors, people,
               graph_relationships, facts
        """
        with self.driver.session() as session:
            record = session.execute_read(
                lambda tx: tx.run(cypher, owner_id=owner_id).single()
            )
        return {key: int(record[key] or 0) for key in record.keys()} if record else {}

    def get_dashboard_documents(self, owner_id: str, limit: int = 20) -> list[dict[str, Any]]:
        cypher = """
        MATCH (d:Document {owner_id: $owner_id})
        RETURN d.id AS id, d.source_name AS source_name, d.media_type AS media_type,
               d.status AS status, d.first_ingested_at AS created_at,
               d.last_ingested_at AS updated_at
        ORDER BY d.last_ingested_at DESC
        LIMIT $limit
        """
        with self.driver.session() as session:
            records = session.execute_read(
                lambda tx: list(tx.run(cypher, owner_id=owner_id, limit=limit))
            )
        return [dict(record) for record in records]

    def get_financial_facts(
        self, owner_id: str, metrics: list[str] | None = None, limit: int = 1000
    ) -> list[dict[str, Any]]:
        cypher = """
        MATCH (c:Chunk {owner_id: $owner_id})-[:CONTAINS_FACT]->(f:FinancialFact)
        WHERE $metrics IS NULL OR f.metric IN $metrics
        RETURN DISTINCT f.id AS id, f.metric AS metric, f.value AS value,
               f.period AS period, f.unit AS unit, f.symbol AS symbol,
               f.company AS company, f.source_name AS source_name,
               f.page_number AS page_number, f.sheet_name AS sheet_name,
               f.row_number AS row_number
        ORDER BY f.period DESC
        LIMIT $limit
        """
        with self.driver.session() as session:
            records = session.execute_read(
                lambda tx: list(
                    tx.run(cypher, owner_id=owner_id, metrics=metrics, limit=limit)
                )
            )
        return [dict(record) for record in records]

    def get_graph_overview(
        self, owner_id: str | None, limit: int = 100
    ) -> dict[str, list[dict]]:
        cypher = """
        MATCH (c:Chunk)-[r:MENTIONS|CONTAINS_FACT]->(target)
        WHERE $owner_id IS NULL OR c.owner_id = $owner_id
        WITH c, r, target
        RETURN DISTINCT c.id AS source_id, c.source_name AS source_name,
               type(r) AS relationship, coalesce(target.key, target.id) AS target_id,
               coalesce(target.name, target.metric) AS target_name,
               labels(target) AS target_labels
        LIMIT $limit
        """
        with self.driver.session() as session:
            records = session.execute_read(
                lambda tx: list(tx.run(cypher, owner_id=owner_id, limit=limit))
            )
        rows = [dict(record) for record in records]
        nodes: dict[str, dict] = {}
        edges = []
        for row in rows:
            source_id = row["source_id"]
            target_id = row["target_id"]
            nodes[source_id] = {"id": source_id, "label": row["source_name"], "type": "chunk"}
            if target_id:
                nodes[target_id] = {
                    "id": target_id,
                    "label": row["target_name"] or target_id,
                    "type": (row["target_labels"] or ["entity"])[0].lower(),
                }
                edges.append(
                    {
                        "source": source_id,
                        "target": target_id,
                        "relationship": row["relationship"],
                    }
                )
        return {"nodes": list(nodes.values()), "edges": edges}

    @staticmethod
    def _fulltext_query(query: str) -> str:
        tokens = re.findall(r"[A-Za-z0-9]{2,}", query[:2000])
        return " OR ".join(f'"{token}"' for token in tokens[:40])

    @staticmethod
    def _record_to_dict(record) -> dict[str, Any]:
        facts = []
        for fact in record["facts"] or []:
            if not fact:
                continue
            fact = dict(fact)
            raw_value = fact.get("value")
            if raw_value is not None:
                fact["value"] = Decimal(str(raw_value))
            facts.append(fact)
        return {
            "id": record["id"],
            "text": record["text"],
            "source_name": record["source_name"],
            "page_number": record["page_number"],
            "sheet_name": record["sheet_name"],
            "row_number": record["row_number"],
            "score": float(record["score"]),
            "facts": facts,
        }
