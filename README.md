# Financial Intelligence GraphRAG

A from-scratch, modular financial research reference application using Python 3.11+, Neo4j, LangGraph, FastAPI, and Streamlit. Upload reports and tables, retrieve source-linked passages, and calculate period-over-period changes only from explicitly labeled, sourced values.

**This is informational research software, not investment advice.** No financial values or live market data are bundled. The unit tests use isolated synthetic values solely to exercise parsing and arithmetic.

## What is included

- PDF, CSV, and XLSX ingestion with upload limits and page/worksheet/row provenance.
- Neo4j document, chunk, entity, and financial-fact graph with constraints, full-text index, and optional vector index.
- LangGraph retrieve → calculate → draft → verify workflow.
- Deterministic Decimal percentage change/CAGR from retrieved facts; missing, conflicting, or ambiguous inputs yield an evidence-gap response.
- Optional OpenAI-compatible chat and embedding endpoint. Without a key, the app runs in evidence-excerpt mode and does not invent an answer.
- Argon2-backed account registration, login, HTTP-only sessions, password reset, profiles, and administrator controls, stored outside Neo4j.
- A responsive Streamlit financial intelligence workspace with private dashboard metrics, source-backed charts and insights, company views, notifications, preferences, and admin health checks.
- FastAPI dashboard endpoints, Docker Compose, setup instructions, and focused tests.

See [architecture](docs/architecture.md) and [Neo4j schema](docs/neo4j-schema.md) for implementation details.

## Step 1: initialize the project and inspect its structure

The project skeleton is already created in this repository. If you are starting from a fresh checkout:

```powershell
git clone <repository-url> financial-intelligence-graphrag
Set-Location financial-intelligence-graphrag
```

The main folders and modules are:

```text
docs/                         Architecture and Neo4j schema
src/financial_graphrag/
  agents/                     LangGraph workflow and grounding checks
  ingestion/                  PDF, CSV, XLSX parsing and ingestion
  storage/                    Neo4j schema, writes, and retrieval queries
  api.py                      FastAPI auth, health, upload, query, and dashboard routes
  auth/                       SQL-backed accounts, sessions, reset tokens, and access control
  dashboard.py                User-scoped analytics, insights, preferences, and admin health
  calculations.py             Deterministic sourced calculations
  config.py                   Environment-backed settings
  llm.py                      Optional OpenAI-compatible adapter
  retrieval.py                Full-text/vector hybrid retrieval
ui/app.py                     Authenticated financial intelligence dashboard
tests/                        Offline unit/API tests with fake storage
docker-compose.yml            Neo4j + API + Streamlit services
```

## Step 2: install prerequisites and configure the environment

- Python 3.11 or newer for local development (the Docker image uses Python 3.11).
- Docker Desktop with Docker Compose v2 for the recommended container setup.
- Optional: an OpenAI-compatible API key/endpoint for LLM drafting and vector embeddings. Without credentials, the app uses source-excerpt mode.

Copy the environment template and edit it before starting services:

```powershell
Copy-Item .env.example .env
notepad .env
```

## Step 3: configure Neo4j

The recommended Docker Compose setup starts Neo4j Community 5.26 with Bolt on host port `17687`, Browser on `17474`, and a persistent `neo4j_data` volume. The API and Streamlit UI are published on `18000` and `18501`; all ports bind to `127.0.0.1`. A separate PostgreSQL database stores authentication, private conversations, notifications, and dashboard preferences; it does not store financial graph data. Set unique `NEO4J_PASSWORD` and `AUTH_DB_PASSWORD` values in `.env`. For local runs, Neo4j defaults to `bolt://localhost:7687` and user `neo4j`; point `NEO4J_URI`, `NEO4J_USER`, and `NEO4J_PASSWORD` at your own Neo4j 5.26 instance as needed. The API creates graph constraints and indexes at startup. See the [schema reference](docs/neo4j-schema.md).

When reusing an existing `neo4j_data` volume, `NEO4J_PASSWORD` must match the password already stored in that database; changing the Compose environment alone does not reset an existing Neo4j credential. Keep the graph volume intact and restore the correct credential before starting the API. If the stored password is unavailable, do not delete or initialize a replacement volume: stop all database clients, create and verify an offline backup, then follow the [official Neo4j password and user recovery procedure](https://neo4j.com/docs/operations-manual/current/authentication-authorization/password-and-user-recovery/). Perform authentication-disabled recovery only in an isolated maintenance instance with HTTP disabled and Bolt restricted to loopback; change only the Neo4j system user's password, restore normal authentication, and verify Bolt before starting the API. Never use `docker compose down -v` as a password-recovery step.

To enable the first administrator, set `ADMIN_BOOTSTRAP_EMAIL` and a strong `ADMIN_BOOTSTRAP_PASSWORD` in `.env` before the first API startup. Regular account registration creates a `user` role. Configure SMTP to deliver password-reset links; reset requests remain generic when mail is not configured.

Do not commit `.env`. Keep the default embedding model/dimension pair (`text-embedding-3-small`, `1536`) together unless the selected model emits a different dimension; changing dimensions requires recreating the vector index and re-embedding documents.

## Step 4: start the application with Docker Compose

From the repository root in **PowerShell**, after completing the `.env` setup above, optionally set `OPENAI_API_KEY`; leave it blank to disable external LLM and embedding calls.

Build and start Neo4j, the API, and the UI:

```powershell
docker compose up --build -d
docker compose ps
Invoke-RestMethod http://localhost:18000/health/live
Invoke-RestMethod http://localhost:18000/health/ready
```

Open:

- Streamlit dashboard: <http://localhost:18501>
- FastAPI docs: <http://localhost:18000/docs>
- Neo4j Browser: <http://localhost:17474> (user `neo4j`; password from `.env`)

Neo4j schema constraints and indexes are initialized by the API on startup. Upload documents through the UI or `POST /documents`; ask a question through the UI or `POST /query`. A question requesting percentage change or CAGR is calculated only when the retrieved source facts identify one metric, one entity, and enough unambiguous periods.

Useful Compose commands:

```powershell
docker compose logs -f api
docker compose logs -f auth-db
docker compose down
```

`docker compose down` preserves the named Neo4j data volume. **`docker compose down -v` permanently deletes that database volume**; only use it when you intend to reset the local graph.

### Linux/macOS shell equivalent

```bash
cp .env.example .env
# Edit .env and set a unique NEO4J_PASSWORD.
docker compose up --build -d
docker compose ps
curl http://localhost:18000/health/live
curl http://localhost:18000/health/ready
```

## Alternative: initialize and run locally (without containers)

This route still requires a reachable Neo4j 5.26 instance. Set `NEO4J_URI`, `NEO4J_USER`, and `NEO4J_PASSWORD` in `.env` to that instance. In PowerShell:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
Copy-Item .env.example .env
notepad .env
```

After setting Neo4j credentials, start the API:

```powershell
$env:API_BASE_URL = "http://localhost:8000"
$env:UI_BASE_URL = "http://localhost:8501"
python -m uvicorn financial_graphrag.api:app --app-dir src --reload --host 127.0.0.1 --port 8000
```

In a second PowerShell window, activate the same virtual environment and start Streamlit:

```powershell
.\.venv\Scripts\Activate.ps1
$env:API_BASE_URL = "http://localhost:8000"
$env:API_BROWSER_URL = "http://localhost:8000"
streamlit run ui/app.py
```

On Linux/macOS, create/activate the environment with `python3.11 -m venv .venv` and `source .venv/bin/activate`; install the same editable package and run the same `uvicorn` and `streamlit` commands.

## Document and evidence behavior

- Only `.pdf`, `.csv`, and `.xlsx` files are accepted. Uploads are limited by `MAX_UPLOAD_MB`; PDFs and workbooks/CSVs also have page/row caps.
- Text PDFs are supported; scanned PDFs that need OCR are rejected with an explicit message.
- Table facts are extracted only from an explicit `metric`/`value` (or `name`/`amount`) pair or known financial metric columns such as `revenue`, `net_income`, and `total_assets`. A `period`, `date`, or `year` column is needed for calculations. Optional `symbol`/`ticker`, `company`, and `unit` columns preserve context.
- Original filename and source coordinates remain attached to indexed text and facts. Re-ingesting identical bytes is idempotent; the first citation filename is retained and additional filenames remain in the document's source history. Facts from separately sourced files are not merged over one another.
- Query results cite evidence IDs and filenames with PDF page or sheet/row coordinates. The API response flags missing/conflicting evidence. Calculations expose their formula, input values, periods, and evidence IDs.
- If an LLM is not configured, retrieved excerpts are returned verbatim with source citations. If an LLM is configured but its answer fails citation/numeric checks, the system falls back to those excerpts.
- The optional vector index dimension defaults to 1536 for `text-embedding-3-small`. When using another embedding model, set `VECTOR_DIMENSIONS` to its actual output dimension and recreate the vector index/database before indexing incompatible vectors.

No sample company facts are shipped. Add your own appropriately licensed documents using the UI or API. Authentication protects account and research routes; production deployments still require HTTPS, secure-cookie configuration, backups, audit/retention policy, secret management, observability, and security review.

## Authentication and dashboard

Open the Streamlit UI and register or sign in from its welcome screen. Sessions use HTTP-only cookies with CSRF protection; user accounts, private conversations, preferences, and notifications are stored in the separate authentication database. Password reset is single-use and expires after 30 minutes; SMTP settings are required to deliver the link.

The dashboard reads company/fact/entity/document counts and source-linked graph data from Neo4j, and reads query history, response times, account activity, notifications, and preferences from the authenticated SQL database. Financial charts and insights use only facts extracted from uploaded reports. Conflicting observations are omitted from charts; risk categories, currency normalization, retrieval-mode analytics, graph expansion events, and background processing stages are not tracked by the current ingestion pipeline and are shown as unavailable rather than synthesized. Graph snapshots are limited to 100 relationships by default (up to 500 via the API).

Main dashboard endpoints (all require an authenticated session; write operations also require CSRF):

- `GET /dashboard/overview?range=30d`
- `GET /dashboard/financial-trends`
- `GET /dashboard/companies`, `/graph`, `/documents`, `/activity`, `/conversations`
- `GET /dashboard/insights`, `/notifications`, `/preferences`, `/search?q=...`
- `PUT /dashboard/preferences`
- `GET /dashboard/admin/system-health` (administrator only)
- `/auth/admin/users` and `/auth/admin/statistics` (administrator only)

## API examples

All account, document, query, and dashboard routes require an authenticated session. Browser clients receive an HTTP-only session cookie and a CSRF token from `POST /auth/login`; use the Streamlit UI for uploads and research, or preserve both cookies and send the CSRF token in `X-CSRF-Token` for direct API mutations. The question endpoint accepts `question` (3–2000 characters) and optional `top_k` (1–10). It returns `answer`, `evidence`, `calculations`, `insufficient_evidence`, `grounding_verified`, and an informational-only disclaimer.

Example registration and login in PowerShell:

```powershell
$session = New-Object Microsoft.PowerShell.Commands.WebRequestSession
$account = @{
  full_name = "Research User"
  email = "research@example.com"
  password = "Use-A-Unique-Strong-Password7!"
  confirm_password = "Use-A-Unique-Strong-Password7!"
  terms_accepted = $true
} | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://localhost:18000/auth/register `
  -ContentType "application/json" -Body $account -WebSession $session
$login = @{
  email = "research@example.com"
  password = "Use-A-Unique-Strong-Password7!"
} | ConvertTo-Json
$auth = Invoke-RestMethod -Method Post -Uri http://localhost:18000/auth/login `
  -ContentType "application/json" -Body $login -WebSession $session
$csrf = $auth.csrf_token
```

For a direct authenticated question request, reuse `$session` and `$csrf`:

```powershell
$question = @{ question = "What does the report say about revenue?"; top_k = 5 } |
  ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://localhost:18000/query `
  -ContentType "application/json" -Body $question -WebSession $session `
  -Headers @{ "X-CSRF-Token" = $csrf }
```

## Tests and lint

From an activated virtual environment:

```powershell
python -m pip install -e ".[dev]"
python -m pytest
ruff check src tests
```

The focused tests run without Neo4j or an LLM account. They use in-memory fake storage and synthetic values that are not exposed as application sample data.

## Implementation phases

1. **Foundation and schema:** package setup, settings, architecture, and Neo4j constraints/indexes.
2. **Ingestion and retrieval:** validated PDF/CSV/XLSX parsing, provenance, explicit entity/fact extraction, Neo4j writes, and safe full-text/vector retrieval.
3. **Grounded intelligence:** LangGraph orchestration, deterministic sourced calculations, optional LLM drafting, and citation/numeric verification.
4. **Application experience:** FastAPI, Streamlit, Docker Compose, and these initialization/setup/run instructions.
5. **Verification:** isolated tests for ingestion, provenance, calculations, retrieval sanitization, grounding, and API behavior.
