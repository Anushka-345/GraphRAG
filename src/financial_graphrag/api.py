import json
import logging
from contextlib import asynccontextmanager
from time import perf_counter
from typing import Annotated

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from neo4j.exceptions import Neo4jError
from openai import APIError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from financial_graphrag.agents.graph import FinancialResearchGraph
from financial_graphrag.auth.database import Base, create_auth_engine, create_session_factory
from financial_graphrag.auth.models import Conversation, UserActivity, UserNotification
from financial_graphrag.auth.routes import AuthComponents, create_auth_router
from financial_graphrag.auth.service import bootstrap_admin
from financial_graphrag.config import Settings, get_settings
from financial_graphrag.dashboard import create_dashboard_router
from financial_graphrag.ingestion.parsers import DocumentParseError
from financial_graphrag.ingestion.service import IngestionService
from financial_graphrag.llm import LLMClient
from financial_graphrag.models import IngestResponse, QueryRequest, QueryResponse
from financial_graphrag.storage.neo4j import Neo4jStore

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    store: Neo4jStore | None = None,
    llm_client: LLMClient | None = None,
    research_graph: FinancialResearchGraph | None = None,
    auth_engine=None,
) -> FastAPI:
    config = settings or get_settings()
    injected_store = store is not None
    neo4j_store = store or Neo4jStore(config)
    database_engine = auth_engine or create_auth_engine(config.auth_database_url)
    session_factory = create_session_factory(database_engine)
    model_client = llm_client or LLMClient(config)
    ingestion_service = IngestionService(config, neo4j_store, model_client)
    graph = research_graph or FinancialResearchGraph(config, neo4j_store, model_client)
    auth: AuthComponents = create_auth_router(config, session_factory)
    dashboard_router = create_dashboard_router(config, neo4j_store, session_factory, auth)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        Base.metadata.create_all(bind=database_engine)
        with session_factory() as db:
            bootstrap_admin(db, config)
        if not injected_store:
            if not config.neo4j_password.get_secret_value():
                raise RuntimeError("Set NEO4J_PASSWORD before starting the API.")
            neo4j_store.verify_connectivity()
            neo4j_store.ensure_schema()
        yield
        if not injected_store:
            neo4j_store.close()
        database_engine.dispose()

    application = FastAPI(
        title=config.app_name,
        description=(
            "Evidence-grounded financial research. Outputs are informational, "
            "not investment advice."
        ),
        version="0.1.0",
        lifespan=lifespan,
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=[
            config.ui_base_url.rstrip("/"),
            config.api_base_url.rstrip("/"),
        ],
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "X-CSRF-Token"],
    )
    application.include_router(auth.router)
    application.include_router(dashboard_router)
    application.state.store = neo4j_store
    application.state.ingestion_service = ingestion_service
    application.state.research_graph = graph
    application.state.auth_engine = database_engine
    application.state.auth_session_factory = session_factory
    application.state.auth = auth

    @application.get("/health/live", tags=["health"])
    def liveness() -> dict[str, str]:
        return {"status": "alive"}

    @application.get("/health/ready", tags=["health"])
    def readiness() -> dict[str, str]:
        try:
            neo4j_store.verify_connectivity()
            with database_engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        except (Neo4jError, SQLAlchemyError, OSError) as exc:
            raise HTTPException(
                status_code=503, detail="A required database is not ready."
            ) from exc
        return {"status": "ready"}

    @application.post(
        "/documents",
        response_model=IngestResponse,
        status_code=201,
        tags=["documents"],
    )
    async def ingest_document(
        file: Annotated[UploadFile, File(description="PDF, CSV, or XLSX document")],
        user=Depends(auth.verify_csrf),
        db: Session = Depends(auth.db_dependency),
    ) -> IngestResponse:
        content = await file.read(config.max_upload_bytes + 1)
        if len(content) > config.max_upload_bytes:
            record_failed_upload(
                db, user.id, file.filename or "upload", "Upload size limit exceeded."
            )
            db.commit()
            raise HTTPException(
                status_code=413,
                detail=f"Upload exceeds the configured {config.max_upload_mb} MiB limit.",
            )
        try:
            result = await run_in_threadpool(
                ingestion_service.ingest,
                file.filename or "",
                content,
                user.id,
            )
        except DocumentParseError as exc:
            record_failed_upload(db, user.id, file.filename or "upload", str(exc))
            db.commit()
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Neo4jError as exc:
            logger.exception("Neo4j document ingestion failed.")
            record_failed_upload(
                db, user.id, file.filename or "upload", "Graph database write failed."
            )
            db.commit()
            raise HTTPException(
                status_code=503, detail="The document could not be indexed."
            ) from exc
        except APIError as exc:
            logger.exception("Embedding provider failed during document ingestion.")
            record_failed_upload(
                db, user.id, file.filename or "upload", "Embedding provider failed."
            )
            db.commit()
            raise HTTPException(
                status_code=502, detail="The configured embedding provider failed."
            ) from exc
        db.add(
            UserActivity(
                user_id=user.id,
                kind="document.uploaded",
                title="Financial report indexed",
                summary=f"{result.source_name} was indexed with source provenance.",
                related_id=result.document_id,
            )
        )
        db.add(
            UserNotification(
                user_id=user.id,
                kind="document.completed",
                title="Document processing completed",
                message=f"{result.source_name} is ready for research.",
                related_id=result.document_id,
            )
        )
        db.commit()
        return result

    @application.post(
        "/query",
        response_model=QueryResponse,
        tags=["research"],
    )
    def query_research(
        request: QueryRequest,
        user=Depends(auth.verify_csrf),
        db: Session = Depends(auth.db_dependency),
    ) -> QueryResponse:
        started = perf_counter()
        result = graph.answer(request.question, request.top_k, user.id)
        elapsed_ms = round((perf_counter() - started) * 1000)
        db.add(
            Conversation(
                user_id=user.id,
                question=request.question,
                answer=result.answer,
                evidence_json=json.dumps(
                    [item.model_dump(mode="json") for item in result.evidence]
                ),
                response_ms=elapsed_ms,
            )
        )
        db.add(
            UserActivity(
                user_id=user.id,
                kind="research.completed",
                title="Research query completed",
                summary=request.question[:500],
            )
        )
        db.commit()
        return result

    return application


def record_failed_upload(db: Session, user_id: str, filename: str, reason: str) -> None:
    safe_filename = filename.replace("\r", " ").replace("\n", " ")[:255]
    db.add(
        UserActivity(
            user_id=user_id,
            kind="document.failed",
            title="Document processing failed",
            summary=f"{safe_filename}: {reason[:240]}",
        )
    )
    db.add(
        UserNotification(
            user_id=user_id,
            kind="document.failed",
            title="Document processing failed",
            message=f"{safe_filename} could not be indexed.",
        )
    )


app = create_app()
