
# 💹 Financial Intelligence GraphRAG

### 🧠 Turning Financial Documents into Evidence-Driven Intelligence

An intelligent financial analysis platform that combines **Graph Retrieval-Augmented Generation (GraphRAG), Neo4j, and LangGraph** to transform financial documents into connected knowledge and evidence-backed insights.

Upload financial reports, explore relationships between companies and financial facts, calculate key metrics, and ask questions using a structured AI workflow designed to prioritize accuracy and traceability.

---

## 🌟 Key Features

### 📂 1. Multi-Format Document Ingestion
- Upload financial documents in **PDF, CSV, and XLSX** formats.
- Enforce upload limits and validate supported files.
- Preserve source provenance at the page, worksheet, and row levels.
- Organize extracted information into structured chunks and financial facts.

### 🕸️ 2. Neo4j Knowledge Graph
- Build a financial knowledge graph using Neo4j.
- Represent documents, chunks, entities, and financial facts as connected graph elements.
- Apply database constraints for data consistency.
- Support full-text indexing and optional vector indexing.
- Maintain relationships between extracted information and its original sources.

### 🔄 3. LangGraph-Powered AI Workflow

Orchestrate financial question answering through a structured four-stage workflow:

**Retrieve → Calculate → Draft → Verify**

| Stage | Responsibility |
|---|---|
| 🔍 Retrieve | Retrieve relevant financial facts and supporting evidence. |
| 🧮 Calculate | Perform deterministic financial calculations. |
| ✍️ Draft | Generate a response using retrieved information. |
| ✅ Verify | Check the response against available evidence. |

### 📊 4. Deterministic Financial Calculations
- Calculate percentage changes using Python's `Decimal`.
- Calculate Compound Annual Growth Rate (CAGR).
- Use retrieved financial facts as calculation inputs.
- Handle missing, conflicting, or ambiguous values through evidence-gap responses.

### 🤖 5. AI Integration
- Support optional OpenAI-compatible chat and embedding endpoints.
- Run without an API key using evidence-excerpt mode.
- Avoid presenting unsupported generated answers when AI services are unavailable.

### 🔐 6. Authentication & Security
- Account registration and login.
- Argon2-backed password hashing.
- HTTP-only session cookies.
- Password reset and user profile management.
- Administrator controls.
- Store authentication data separately from Neo4j.

### 📈 7. Financial Intelligence Dashboard
A responsive Streamlit workspace featuring:

- 📊 Private dashboard metrics.
- 📉 Source-backed charts and insights.
- 🏢 Company-level financial views.
- 🔔 Notifications.
- ⚙️ User preferences.
- 🛠️ Administrator health checks.

### ⚡ 8. Backend & Deployment
- FastAPI dashboard endpoints.
- Docker Compose-based environment.
- Setup and configuration instructions.
- Focused automated tests.

---

## 🏗️ System Architecture

```mermaid
flowchart TD
    A[📂 Financial Documents] --> B[Document Ingestion]
    B --> C[PDF / CSV / XLSX Processing]
    C --> D[Chunking & Provenance]
    D --> E[(Neo4j Knowledge Graph)]

    E --> F[LangGraph Workflow]

    F --> G[🔍 Retrieve]
    G --> H[🧮 Calculate]
    H --> I[✍️ Draft]
    I --> J[✅ Verify]

    J --> K[Evidence-Backed Response]

    K --> L[Streamlit Dashboard]
    K --> M[FastAPI Endpoints]

    N[Optional AI Endpoints] --> F
```

---

## 🛠️ Technology Stack

| Category | Technologies |
|---|---|
| 🐍 Programming Language | Python |
| 🕸️ Graph Database | Neo4j |
| 🧠 AI Workflow Orchestration | LangGraph |
| ⚡ Backend API | FastAPI |
| 🎨 Frontend & Dashboard | Streamlit |
| 📄 Document Processing | PDF, CSV, XLSX |
| 🧮 Financial Computation | Python Decimal |
| 🤖 AI Integration | OpenAI-compatible endpoints |
| 🔐 Authentication | Argon2, HTTP-only sessions |
| 🐳 Containerization | Docker Compose |
| 🧪 Testing | Python testing tools |

---

## 🎯 Example Use Cases

- 📑 Extract financial information from company reports.
- 🔗 Explore relationships between companies, documents, and financial facts.
- 📊 Analyze financial metrics across reporting periods.
- 🧮 Calculate percentage changes and CAGR.
- 🔍 Retrieve evidence supporting financial answers.
- ⚠️ Identify missing or conflicting financial information.
- 💡 Explore company-level insights through an interactive dashboard.

---

## 🔎 What Makes This Project Different?

Traditional document-based question-answering systems often focus on retrieving text passages.

**Financial Intelligence GraphRAG** combines several approaches:

| Capability | Purpose |
|---|---|
| Graph-Based Retrieval | Connect related financial entities and facts. |
| Source Provenance | Trace information back to its original document location. |
| Workflow Orchestration | Separate retrieval, calculation, drafting, and verification. |
| Deterministic Computation | Use precise calculations instead of relying on generated arithmetic. |
| Evidence-Gap Handling | Avoid unsupported conclusions when information is insufficient. |

The goal is not just to generate answers, but to make financial insights **traceable, structured, and evidence-driven.**

---

## 🚀 Getting Started

### 1. Clone the Repository

```bash
git clone -b anushka-345-financial-intelligence-graphrag https://github.com/Anushka-345/graph-financial-intelligence.git
cd graph-financial-intelligence
```

### 2. Configure Environment Variables

Create your environment configuration using the provided example:

```bash
cp .env.example .env
```

Update the configuration with your Neo4j connection details and optional AI endpoint settings.

### 3. Start the Application

If Docker Compose is configured in the repository:

```bash
docker compose up --build
```

### 4. Run Tests

```bash
pytest
```

> 📌 Follow the repository's setup instructions and `.env.example` for the exact required configuration and application commands.

---

## 🔮 Future Enhancements

- 📊 Advanced financial trend analysis.
- 🧠 More sophisticated graph-based retrieval.
- 🔎 Improved hybrid search and reranking.
- 📈 Cross-company financial comparisons.
- 🤖 More advanced agentic financial analysis.
- 📑 Enhanced reporting and export capabilities.

---

## 👩‍💻 Author

**Anushka Bisney**

🎓 B.Tech — Electronics & Telecommunication Engineering

💡 Interested in Software Engineering, Backend Development, AI, and Generative AI.

🔗 **GitHub:** [Anushka-345](https://github.com/Anushka-345)


