# Architecture

## Runtime shape

```text
Browser
  └── Streamlit UI (ui/app.py)
       ├── FastAPI auth pages (login/register/reset; browser cookies)
       └── FastAPI API (src/financial_graphrag/api.py)
            ├── Ingestion service ── PDF / CSV / XLSX parsers
            ├── LangGraph question workflow
            │    ├── retrieve evidence ── Neo4j full-text + optional vector search
            │    ├── calculate ── deterministic Decimal arithmetic over sourced facts
            │    ├── draft ── optional OpenAI-compatible LLM or exact evidence excerpts
            │    └── verify ── validate citations and numeric claims
            ├── Neo4j ── tenant-scoped documents, chunks, entities, facts, indexes
            └── PostgreSQL/SQLite ── accounts, sessions, conversations, preferences,
                                      notifications, and activity
```

The API owns validation, authentication, authorization, parsing, retrieval, calculations, and answer provenance. The UI is an authenticated client and never connects directly to Neo4j. SQL authentication data is separate from the financial graph. Each document, chunk, retrieval, dashboard query, and financial fact is scoped to its authenticated user. Re-ingestion of identical content by one user is idempotent; another user's content gets a distinct document identity.

## Authentication and session boundaries

- User passwords are hashed with Argon2; session and reset tokens are random opaque values stored only as SHA-256 hashes in SQL.
- Browser sessions use HTTP-only cookies. Mutating authenticated API requests require the CSRF cookie/header pair. Login attempts are rate-limited by a hash of email and client address.
- Roles and account status are checked on server routes. Administrative user and health routes require an active administrator; disabling an account revokes its sessions.
- Password reset links are single-use and expire after 30 minutes. Configure SMTP to deliver them; API responses do not reveal whether an email is registered.
- In development the authentication schema is created on startup; Compose uses PostgreSQL, while local defaults use SQLite. Set secure cookies and HTTPS for deployment.

## Dashboard data boundaries

Dashboard values come from owner-scoped Neo4j facts and document properties, and the SQL account, conversation, notification, and activity records. Financial insight percentages are deterministically derived only from non-conflicting positive starting values in matching reported units and distinct periods. The UI excludes conflicting chart observations and does not normalize units or currencies.

The current ingestion pipeline does not collect risk classifications, graph expansion events, background-stage telemetry, retrieval-mode/token usage, or general API error summaries. The dashboard reports those as unavailable instead of inventing values. Graph snapshots are bounded and are not a full-graph visualization.

## Request/data flow

1. An upload is checked for extension, size, signature/decoding, and page/row limits.
2. Parsers emit text segments with original filename and page or worksheet/row coordinates. Structured table rows can produce validated financial facts and explicit ticker mentions; values are never inferred from unlabelled numbers.
3. Segments are chunked without crossing source-page boundaries. The API persists chunks, facts, and entity relationships with stable content-derived IDs. Embeddings are stored only when a configured OpenAI-compatible endpoint is available.
4. A question runs through a LangGraph state machine. Retrieval combines sanitized Neo4j full-text results with vector results when embeddings are configured. Numeric calculations require matching, sourced facts for the same metric/entity across distinct periods.
5. The answer includes evidence IDs and source locations. Calculated answers carry formula and input references. If evidence is absent or ambiguous, the response says so rather than supplying a number.

## Safety and operating boundaries

- Cypher templates and index names are fixed in code; user text and document values are parameters.
- Upload formats and sizes are allowlisted. PDF and workbook parsing are bounded.
- The optional LLM is a drafting aid, not the source of financial values. Drafts must cite returned evidence; unsupported citations or numeric claims fall back to source excerpts.
- No trading, portfolio, or investment recommendations are generated. Outputs are informational research and not financial advice.
- API keys and Neo4j credentials come from environment configuration. Do not commit `.env` or real customer documents.

## Main modules

| Module | Responsibility |
|---|---|
| `config.py` | Validated environment-backed configuration |
| `ingestion/parsers.py` | PDF, CSV, XLSX parsing and provenance |
| `ingestion/service.py` | Upload validation, chunking, and extracted facts/entities |
| `storage/neo4j.py` | Neo4j schema, writes, probes, and allowlisted searches |
| `retrieval.py` | Hybrid result fusion and grounded evidence formatting |
| `calculations.py` | Deterministic sourced-fact calculations |
| `agents/graph.py` | LangGraph retrieve/calculate/draft/verify workflow |
| `auth/` | SQL user/session/reset-token models, Argon2 security, and role-protected routes |
| `dashboard.py` | Authenticated user-scoped dashboard, preferences, activity, and admin health APIs |
| `api.py` | FastAPI lifecycle, health, authentication, upload, query, and dashboard integration |
| `ui/app.py` | Authenticated, themeable dashboard and GraphRAG workspace |

See [Neo4j schema](neo4j-schema.md) for node constraints, indexes, and relationships.
