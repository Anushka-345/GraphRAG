# Neo4j schema and initialization

The application creates its schema during API startup with idempotent `IF NOT EXISTS` DDL. The same initialization is used by local and Compose deployments.

## Nodes

| Label | Key | Important properties |
|---|---|---|
| `Document` | `id` (SHA-256 of uploaded bytes) | Original `source_name`, retained `source_names`, `media_type`, first/last ingest timestamps |
| `Chunk` | `id` (content-derived) | `text`, `document_id`, `source_name`, `page_number`, `sheet_name`, `row_number`, optional `embedding` |
| `Entity` | `key` (`type:normalized-value`) | `name`, `type` (`ticker`, `company`, `metric`, or `date`) |
| `FinancialFact` | `id` (document/row/metric-derived) | `metric`, decimal `value` stored as text, `period`, `unit`, `symbol`, `company`, provenance coordinates |

## Relationships

- `(Document)-[:HAS_CHUNK]->(Chunk)`
- `(Chunk)-[:MENTIONS]->(Entity)`
- `(Chunk)-[:CONTAINS_FACT]->(FinancialFact)`
- `(FinancialFact)-[:ABOUT]->(Entity)` for a validated explicit ticker/company, when present

No values are overwritten by matching only on company/period. Identical document re-ingestion is idempotent; its first filename is retained for evidence citations and additional filenames are preserved in `Document.source_names`. Separately sourced facts retain their own IDs and provenance.

## Constraints and indexes

- Unique constraints on `Document.id`, `Chunk.id`, `Entity.key`, and `FinancialFact.id`.
- Full-text index `chunk_text` over `Chunk.text`.
- Vector index `chunk_embedding` over `Chunk.embedding`, cosine similarity, with configured `VECTOR_DIMENSIONS` (default 1536).

Neo4j Community 5.26 supports the constraints, full-text index, and vector index used here. If changing embedding models/dimensions, set a matching `VECTOR_DIMENSIONS` and rebuild the vector index against an empty/recreated development database; existing vectors are not automatically compatible with a changed dimension.

The schema uses no user-controlled labels, relationship types, property keys, or index identifiers in Cypher. Document content and search values are passed as parameters.
