import json
import re
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from neo4j.exceptions import Neo4jError
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from financial_graphrag.auth.models import (
    AuthSession,
    Conversation,
    DashboardPreference,
    User,
    UserActivity,
    UserNotification,
)
from financial_graphrag.auth.routes import AuthComponents
from financial_graphrag.auth.security import now_epoch
from financial_graphrag.config import Settings
from financial_graphrag.storage.neo4j import Neo4jStore

ALLOWED_WIDGETS = {
    "kpis",
    "financial_trends",
    "company_intelligence",
    "graph",
    "documents",
    "activity",
    "insights",
}


class PreferenceRequest(BaseModel):
    theme: Literal["dark", "light"] = "dark"
    range: Literal["7d", "30d", "90d", "12m", "custom"] = "30d"
    start_date: date | None = None
    end_date: date | None = None
    widgets: list[str] = Field(
        default_factory=lambda: sorted(ALLOWED_WIDGETS), max_length=len(ALLOWED_WIDGETS)
    )

    @model_validator(mode="after")
    def validate_custom_range(self):
        if self.range == "custom" and (
            self.start_date is None or self.end_date is None or self.start_date > self.end_date
        ):
            raise ValueError("Custom date ranges require valid start and end dates.")
        if len(set(self.widgets)) != len(self.widgets):
            raise ValueError("Dashboard widgets must not contain duplicates.")
        return self


def _date_range(range_name: str, start: date | None, end: date | None):
    today = datetime.now(timezone.utc).date()
    if range_name == "custom":
        if not start or not end or start > end:
            raise HTTPException(
                status_code=422,
                detail="Custom ranges require valid start and end dates, with start before end.",
            )
        return start, end
    days = {"7d": 7, "30d": 30, "90d": 90, "12m": 365}[range_name]
    return today - timedelta(days=days - 1), today


def _json_datetime(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat()
    return str(value)


def _period_key(period: str | None) -> tuple[int, int, int] | None:
    if not period:
        return None
    normalized = period.strip().upper().replace("FY", "")
    match = re.fullmatch(
        r"(?P<year>(?:19|20)\d{2})(?:-Q(?P<quarter>[1-4])|Q(?P<quarter2>[1-4]))?",
        normalized,
    )
    if not match:
        return None
    return int(match.group("year")), int(match.group("quarter") or match.group("quarter2") or 0), 0


def create_dashboard_router(
    settings: Settings,
    store: Neo4jStore,
    session_factory: sessionmaker,
    auth: AuthComponents,
) -> APIRouter:
    router = APIRouter(prefix="/dashboard", tags=["dashboard"])

    def db_dependency():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    @router.get("/overview")
    def overview(
        range_name: Literal["7d", "30d", "90d", "12m", "custom"] = Query(
            default="30d", alias="range"
        ),
        start: date | None = None,
        end: date | None = None,
        user: User = Depends(auth.current_user),
        db: Session = Depends(db_dependency),
    ) -> dict:
        range_start, range_end = _date_range(range_name, start, end)
        period_start = datetime.combine(range_start, time.min, tzinfo=timezone.utc)
        period_end = datetime.combine(range_end + timedelta(days=1), time.min, tzinfo=timezone.utc)
        graph_counts = store.get_dashboard_overview(user.id)
        query_count = (
            db.scalar(
                select(func.count(Conversation.id)).where(
                    Conversation.user_id == user.id,
                    Conversation.created_at >= period_start,
                    Conversation.created_at < period_end,
                )
            )
            or 0
        )
        queries_today = (
            db.scalar(
                select(func.count(Conversation.id)).where(
                    Conversation.user_id == user.id,
                    Conversation.created_at
                    >= datetime.combine(
                        datetime.now(timezone.utc).date(), time.min, tzinfo=timezone.utc
                    ),
                )
            )
            or 0
        )
        average_ms = db.scalar(
            select(func.avg(Conversation.response_ms)).where(
                Conversation.user_id == user.id,
                Conversation.created_at >= period_start,
                Conversation.created_at < period_end,
            )
        )
        active_sessions = (
            db.scalar(
                select(func.count(AuthSession.id)).where(
                    AuthSession.expires_at > now_epoch(),
                    AuthSession.user_id == user.id,
                )
            )
            or 0
        )
        total_processed = graph_counts.get("completed_documents", 0) + graph_counts.get(
            "failed_documents", 0
        )
        failed_uploads = (
            db.scalar(
                select(func.count(UserActivity.id)).where(
                    UserActivity.user_id == user.id,
                    UserActivity.kind == "document.failed",
                )
            )
            or 0
        )
        graph_counts["failed_documents"] = graph_counts.get("failed_documents", 0) + failed_uploads
        graph_counts["documents"] = graph_counts.get("documents", 0) + failed_uploads
        total_processed += failed_uploads
        success_rate = (
            round(graph_counts.get("completed_documents", 0) / total_processed * 100, 2)
            if total_processed
            else None
        )
        result = {
            **graph_counts,
            "queries": query_count,
            "queries_today": queries_today,
            "average_response_ms": round(average_ms, 2) if average_ms is not None else None,
            "active_sessions": active_sessions,
            "document_success_rate": success_rate,
            "range": range_name,
            "range_start": range_start.isoformat(),
            "range_end": range_end.isoformat(),
            "synced_at": datetime.now(timezone.utc).isoformat(),
        }
        if user.role == "admin":
            result["active_users"] = (
                db.scalar(select(func.count(User.id)).where(User.status == "active")) or 0
            )
        return result

    @router.get("/financial-trends")
    def financial_trends(
        metrics: str = Query(default="revenue,net_income,operating_income", max_length=200),
        user: User = Depends(auth.current_user),
    ) -> dict:
        metric_names = list(
            dict.fromkeys(
                item.strip().lower()
                for item in metrics.split(",")
                if re.fullmatch(r"[a-z][a-z0-9_]{0,49}", item.strip().lower())
            )
        )[:10]
        rows = store.get_financial_facts(user.id, metric_names or None, limit=1000)
        series = []
        for row in rows:
            try:
                value = Decimal(str(row["value"]))
                if not value.is_finite():
                    continue
            except (InvalidOperation, TypeError, ValueError):
                continue
            series.append(
                {
                    "metric": row["metric"],
                    "company": row.get("company"),
                    "symbol": row.get("symbol"),
                    "period": row.get("period"),
                    "value": float(value),
                    "unit": row.get("unit"),
                    "source_name": row.get("source_name"),
                    "page_number": row.get("page_number"),
                    "sheet_name": row.get("sheet_name"),
                    "row_number": row.get("row_number"),
                }
            )
        return {"metrics": metric_names, "series": series, "available": bool(series)}

    @router.get("/companies")
    def companies(user: User = Depends(auth.current_user)) -> dict:
        rows = store.get_financial_facts(user.id, limit=1000)
        grouped: dict[str, dict] = {}
        for row in rows:
            symbol = row.get("symbol")
            name = row.get("company")
            key = (symbol or name or "").casefold()
            if not key:
                continue
            company = grouped.setdefault(
                key,
                {
                    "name": name or symbol,
                    "symbol": symbol,
                    "latest_period": None,
                    "latest_revenue": None,
                    "latest_net_income": None,
                    "sources": [],
                },
            )
            metric = row["metric"]
            period = row.get("period")
            current_period = company["latest_period"]
            if period and (
                current_period is None
                or (
                    _period_key(period)
                    and (
                        not _period_key(current_period)
                        or _period_key(period) > _period_key(current_period)
                    )
                )
            ):
                company["latest_period"] = period
            if metric in {"revenue", "net_income"} and period == company["latest_period"]:
                company["latest_revenue" if metric == "revenue" else "latest_net_income"] = {
                    "value": str(row["value"]),
                    "unit": row.get("unit"),
                    "period": period,
                }
            if row.get("source_name"):
                source = {
                    "source_name": row["source_name"],
                    "page_number": row.get("page_number"),
                    "sheet_name": row.get("sheet_name"),
                    "row_number": row.get("row_number"),
                }
                if source not in company["sources"]:
                    company["sources"].append(source)
        values = sorted(grouped.values(), key=lambda item: item["name"].casefold())
        return {"companies": values, "total": len(values)}

    @router.get("/graph")
    def graph_overview(
        user: User = Depends(auth.current_user),
        limit: int = Query(default=100, ge=1, le=500),
    ) -> dict:
        stats = store.get_dashboard_overview(user.id)
        graph = store.get_graph_overview(user.id, limit=limit)
        return {"statistics": stats, **graph}

    @router.get("/documents")
    def documents(
        user: User = Depends(auth.current_user),
        limit: int = Query(default=50, ge=1, le=200),
    ) -> dict:
        records = store.get_dashboard_documents(user.id, limit=limit)
        return {
            "documents": [
                {
                    **item,
                    "created_at": _json_datetime(item.get("created_at")),
                    "updated_at": _json_datetime(item.get("updated_at")),
                }
                for item in records
            ],
            "total": len(records),
        }

    @router.get("/activity")
    def activity(
        user: User = Depends(auth.current_user),
        limit: int = Query(default=30, ge=1, le=100),
        db: Session = Depends(db_dependency),
    ) -> dict:
        items = db.scalars(
            select(UserActivity)
            .where(UserActivity.user_id == user.id)
            .order_by(UserActivity.created_at.desc())
            .limit(limit)
        ).all()
        return {
            "activity": [
                {
                    "id": item.id,
                    "kind": item.kind,
                    "title": item.title,
                    "summary": item.summary,
                    "related_id": item.related_id,
                    "created_at": _json_datetime(item.created_at),
                }
                for item in items
            ]
        }

    @router.get("/conversations")
    def conversations(
        user: User = Depends(auth.current_user),
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=20, ge=1, le=100),
        db: Session = Depends(db_dependency),
    ) -> dict:
        total = (
            db.scalar(select(func.count(Conversation.id)).where(Conversation.user_id == user.id))
            or 0
        )
        items = db.scalars(
            select(Conversation)
            .where(Conversation.user_id == user.id)
            .order_by(Conversation.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
        return {
            "conversations": [
                {
                    "id": item.id,
                    "question": item.question,
                    "answer": item.answer,
                    "evidence": json.loads(item.evidence_json),
                    "response_ms": item.response_ms,
                    "created_at": _json_datetime(item.created_at),
                }
                for item in items
            ],
            "total": total,
            "page": page,
            "page_size": page_size,
        }

    @router.delete("/conversations/{conversation_id}", status_code=204)
    def delete_conversation(
        conversation_id: str,
        user: User = Depends(auth.verify_csrf),
        db: Session = Depends(db_dependency),
    ):
        item = db.scalar(
            select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.user_id == user.id,
            )
        )
        if item is None:
            raise HTTPException(status_code=404, detail="Conversation not found.")
        db.delete(item)
        db.commit()

    @router.get("/notifications")
    def notifications(
        user: User = Depends(auth.current_user),
        limit: int = Query(default=30, ge=1, le=100),
        db: Session = Depends(db_dependency),
    ) -> dict:
        items = db.scalars(
            select(UserNotification)
            .where(UserNotification.user_id == user.id)
            .order_by(UserNotification.created_at.desc())
            .limit(limit)
        ).all()
        unread = (
            db.scalar(
                select(func.count(UserNotification.id)).where(
                    UserNotification.user_id == user.id,
                    UserNotification.read_at.is_(None),
                )
            )
            or 0
        )
        return {
            "unread": unread,
            "notifications": [
                {
                    "id": item.id,
                    "kind": item.kind,
                    "title": item.title,
                    "message": item.message,
                    "related_id": item.related_id,
                    "read": item.read_at is not None,
                    "created_at": _json_datetime(item.created_at),
                }
                for item in items
            ],
        }

    @router.post("/notifications/read-all")
    def read_all_notifications(
        user: User = Depends(auth.verify_csrf),
        db: Session = Depends(db_dependency),
    ) -> dict:
        now = int(datetime.now(timezone.utc).timestamp())
        db.query(UserNotification).filter(
            UserNotification.user_id == user.id,
            UserNotification.read_at.is_(None),
        ).update({"read_at": now}, synchronize_session=False)
        db.commit()
        return {"message": "Notifications marked as read."}

    @router.post("/notifications/{notification_id}/read")
    def read_notification(
        notification_id: str,
        user: User = Depends(auth.verify_csrf),
        db: Session = Depends(db_dependency),
    ) -> dict:
        item = db.scalar(
            select(UserNotification).where(
                UserNotification.id == notification_id,
                UserNotification.user_id == user.id,
            )
        )
        if item is None:
            raise HTTPException(status_code=404, detail="Notification not found.")
        item.read_at = int(datetime.now(timezone.utc).timestamp())
        db.commit()
        return {"message": "Notification marked as read."}

    @router.get("/preferences")
    def get_preferences(
        user: User = Depends(auth.current_user),
        db: Session = Depends(db_dependency),
    ) -> dict:
        item = db.get(DashboardPreference, user.id)
        if item is None:
            return {
                "theme": "dark",
                "range": "30d",
                "start_date": None,
                "end_date": None,
                "widgets": sorted(ALLOWED_WIDGETS),
            }
        try:
            value = json.loads(item.preferences_json)
        except json.JSONDecodeError:
            value = {}
        if not isinstance(value, dict):
            value = {}
        return {
            "theme": value.get("theme", "dark"),
            "range": value.get("range", "30d"),
            "start_date": value.get("start_date"),
            "end_date": value.get("end_date"),
            "widgets": [w for w in value.get("widgets", []) if w in ALLOWED_WIDGETS],
        }

    @router.put("/preferences")
    def save_preferences(
        payload: PreferenceRequest,
        user: User = Depends(auth.verify_csrf),
        db: Session = Depends(db_dependency),
    ) -> dict:
        invalid = set(payload.widgets) - ALLOWED_WIDGETS
        if invalid:
            raise HTTPException(status_code=422, detail="Unknown dashboard widget.")
        item = db.get(DashboardPreference, user.id)
        data = payload.model_dump()
        if item is None:
            item = DashboardPreference(
                user_id=user.id,
                preferences_json=json.dumps(data),
            )
            db.add(item)
        else:
            item.preferences_json = json.dumps(data)
        db.commit()
        return data

    @router.get("/search")
    def search(
        q: str = Query(min_length=2, max_length=160),
        user: User = Depends(auth.current_user),
        db: Session = Depends(db_dependency),
    ) -> dict:
        chunks = store.search_fulltext(q, 8, user.id)
        conversations = db.scalars(
            select(Conversation)
            .where(
                Conversation.user_id == user.id,
                Conversation.question.ilike(f"%{q}%"),
            )
            .order_by(Conversation.created_at.desc())
            .limit(5)
        ).all()
        return {
            "documents": [
                {
                    "source_name": item["source_name"],
                    "excerpt": item["text"][:500],
                    "page_number": item.get("page_number"),
                    "sheet_name": item.get("sheet_name"),
                    "row_number": item.get("row_number"),
                }
                for item in chunks
            ],
            "conversations": [
                {
                    "id": item.id,
                    "question": item.question,
                    "created_at": _json_datetime(item.created_at),
                }
                for item in conversations
            ],
        }

    @router.get("/insights")
    def insights(
        user: User = Depends(auth.current_user),
        limit: int = Query(default=25, ge=1, le=100),
    ) -> dict:
        facts = store.get_financial_facts(
            user.id,
            metrics=["revenue", "net_income", "operating_income"],
            limit=1000,
        )
        grouped: dict[tuple[str, str], list[dict]] = {}
        for item in facts:
            entity = (item.get("symbol") or item.get("company") or "").strip()
            if entity and item.get("period"):
                grouped.setdefault((entity, item["metric"]), []).append(item)
        results = []
        for (entity, metric), items in grouped.items():
            by_period: dict[str, dict] = {}
            for item in items:
                period = str(item["period"])
                key = _period_key(period)
                if key is not None:
                    current = by_period.get(period)
                    try:
                        item_value = Decimal(str(item["value"]))
                        current_value = (
                            Decimal(str(current["value"]))
                            if current and not current.get("conflict")
                            else None
                        )
                    except (InvalidOperation, TypeError, ValueError):
                        by_period[period] = {"conflict": True}
                        continue
                    if current and current.get("conflict"):
                        continue
                    if not item_value.is_finite() or (
                        current_value is not None
                        and (not current_value.is_finite() or current_value != item_value)
                    ):
                        by_period[period] = {"conflict": True}
                    elif not current:
                        by_period[period] = item
            ordered = sorted(
                (period for period, item in by_period.items() if not item.get("conflict")),
                key=lambda item: _period_key(item),
            )
            if len(ordered) < 2:
                continue
            start_item = by_period[ordered[0]]
            end_item = by_period[ordered[-1]]
            start_value, end_value = (
                Decimal(str(start_item["value"])),
                Decimal(str(end_item["value"])),
            )
            if (
                not start_value.is_finite()
                or not end_value.is_finite()
                or start_value <= 0
                or start_item.get("unit") != end_item.get("unit")
            ):
                continue
            pct_change = ((end_value - start_value) / start_value * Decimal(100)).quantize(
                Decimal("0.01")
            )
            results.append(
                {
                    "title": f"{metric.replace('_', ' ').title()} changed across reported periods",
                    "company": entity,
                    "metric": metric,
                    "periods": [ordered[0], ordered[-1]],
                    "change_percent": str(pct_change),
                    "values": [str(start_value), str(end_value)],
                    "unit": start_item.get("unit"),
                    "evidence": [
                        {
                            "source_name": row.get("source_name"),
                            "page_number": row.get("page_number"),
                            "sheet_name": row.get("sheet_name"),
                            "row_number": row.get("row_number"),
                        }
                        for row in (start_item, end_item)
                    ],
                    "verified": True,
                }
            )
        results.sort(key=lambda item: abs(Decimal(item["change_percent"])), reverse=True)
        return {"insights": results[:limit], "available": bool(results)}

    @router.get("/admin/system-health")
    def system_health(
        _: User = Depends(auth.admin_user),
        db: Session = Depends(db_dependency),
    ) -> dict:
        neo4j_ok, auth_db_ok = False, False
        try:
            store.verify_connectivity()
            neo4j_ok = True
        except (Neo4jError, OSError):
            neo4j_ok = False
        try:
            db.execute(select(1))
            auth_db_ok = True
        except SQLAlchemyError:
            auth_db_ok = False
        counts = store.get_dashboard_overview(None)
        all_queries = db.scalar(select(func.count(Conversation.id))) or 0
        total_users = db.scalar(select(func.count(User.id))) or 0
        active_users = db.scalar(select(func.count(User.id)).where(User.status == "active")) or 0
        failed_jobs = counts.get("failed_documents", 0)
        return {
            "neo4j": "available" if neo4j_ok else "unavailable",
            "authentication_database": "available" if auth_db_ok else "unavailable",
            "registered_users": total_users,
            "active_users": active_users,
            "research_queries": all_queries,
            "documents_failed": failed_jobs,
            "document_processing": (
                "healthy" if failed_jobs == 0 else f"{failed_jobs} failed upload(s)"
            ),
            "note": "Application error summaries are not collected by this deployment.",
        }

    return router
