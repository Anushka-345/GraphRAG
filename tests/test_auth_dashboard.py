from conftest import MemoryStore
from sqlalchemy import select
from starlette.testclient import TestClient

from financial_graphrag.api import create_app
from financial_graphrag.auth.models import PasswordResetToken, User
from financial_graphrag.auth.security import hash_token, now_epoch
from financial_graphrag.auth.service import AuthenticationError
from financial_graphrag.llm import LLMClient

PASSWORD = "StrongPassword7!"


def _app(settings, store=None):
    return create_app(
        settings=settings,
        store=store or MemoryStore(),
        llm_client=LLMClient(settings),
    )


def _register(client, email="research@example.com"):
    return client.post(
        "/auth/register",
        json={
            "full_name": "Research User",
            "email": email,
            "password": PASSWORD,
            "confirm_password": PASSWORD,
            "terms_accepted": True,
        },
    )


def _login(client, email="research@example.com", password=PASSWORD):
    response = client.post(
        "/auth/login",
        json={"email": email, "password": password, "remember_me": True},
    )
    assert response.status_code == 200
    return response.json()["csrf_token"]


def test_registration_hashes_password_and_rejects_duplicate_email(settings):
    app = _app(settings)
    with TestClient(app) as client:
        created = _register(client)
        duplicate = _register(client, "RESEARCH@example.com")
        db = app.state.auth_session_factory()
        try:
            user = db.scalar(select(User).where(User.email == "research@example.com"))
            assert user is not None
            assert user.password_hash != PASSWORD
            assert user.password_hash.startswith("$argon2")
        finally:
            db.close()

    assert created.status_code == 201
    assert duplicate.status_code == 409


def test_login_sets_http_only_session_and_protected_routes_require_csrf(settings):
    app = _app(settings)
    with TestClient(app) as client:
        assert _register(client).status_code == 201
        login = client.post(
            "/auth/login",
            json={"email": "research@example.com", "password": PASSWORD},
        )
        session_cookie = next(
            value for value in login.headers.get_list("set-cookie") if "figr_session=" in value
        )
        assert "httponly" in session_cookie.lower()
        assert "figr_session" in client.cookies
        assert client.get("/auth/me").status_code == 200
        assert (
            client.post(
                "/dashboard/preferences",
                json={"theme": "light", "range": "30d", "widgets": ["kpis"]},
            ).status_code
            == 405
        )
        assert (
            client.put(
                "/dashboard/preferences",
                json={"theme": "light", "range": "30d", "widgets": ["kpis"]},
            ).status_code
            == 403
        )

        csrf = login.json()["csrf_token"]
        saved = client.put(
            "/dashboard/preferences",
            json={"theme": "light", "range": "30d", "widgets": ["kpis"]},
            headers={"X-CSRF-Token": csrf},
        )
        assert saved.status_code == 200
        assert client.get("/dashboard/preferences").json()["theme"] == "light"


def test_user_dashboard_is_authenticated_and_failed_upload_is_recorded(settings):
    app = _app(settings)
    with TestClient(app) as client:
        assert client.get("/dashboard/overview").status_code == 401
        assert _register(client).status_code == 201
        csrf = _login(client)
        failed = client.post(
            "/documents",
            files={"file": ("unsupported.txt", b"not a supported document")},
            headers={"X-CSRF-Token": csrf},
        )
        activity = client.get("/dashboard/activity").json()["activity"]
        overview = client.get("/dashboard/overview").json()

    assert failed.status_code == 422
    assert activity[0]["kind"] == "document.failed"
    assert overview["failed_documents"] == 1
    assert overview["document_success_rate"] == 0.0


def test_admin_routes_enforce_role_and_report_database_counts(settings):
    admin_settings = settings.model_copy(
        update={
            "admin_bootstrap_email": "admin@example.com",
            "admin_bootstrap_password": type(settings.neo4j_password)(PASSWORD),
        }
    )
    app = _app(admin_settings)
    with TestClient(app) as client:
        assert _register(client).status_code == 201
        user_csrf = _login(client)
        assert client.get("/auth/admin/statistics").status_code == 403
        user_health = client.get("/dashboard/admin/system-health")
        assert user_health.status_code == 403

        client.post("/auth/logout", headers={"X-CSRF-Token": user_csrf})
        admin_csrf = _login(client, "admin@example.com")
        stats = client.get("/auth/admin/statistics")
        health = client.get(
            "/dashboard/admin/system-health",
            headers={"X-CSRF-Token": admin_csrf},
        )

    assert stats.status_code == 200
    assert stats.json()["registered_users"] == 2
    assert stats.json()["active_users"] == 2
    assert health.status_code == 200
    assert health.json()["authentication_database"] == "available"


def test_insights_exclude_periods_with_conflicting_fact_values(settings):
    store = MemoryStore()
    store.facts = [
        {
            "metric": "revenue",
            "company": "Example Co",
            "symbol": "EXM",
            "period": "2022",
            "value": "100",
            "unit": "USD",
        },
        {
            "metric": "revenue",
            "company": "Example Co",
            "symbol": "EXM",
            "period": "2023",
            "value": "110",
            "unit": "USD",
        },
        {
            "metric": "revenue",
            "company": "Example Co",
            "symbol": "EXM",
            "period": "2023",
            "value": "120",
            "unit": "USD",
        },
    ]
    store.get_financial_facts = lambda owner_id, metrics=None, limit=1000: store.facts
    app = _app(settings, store)
    with TestClient(app) as client:
        assert _register(client).status_code == 201
        _login(client)
        response = client.get("/dashboard/insights")

    assert response.status_code == 200
    assert response.json()["insights"] == []


def test_password_reset_token_is_single_use(settings, monkeypatch):
    import financial_graphrag.auth.service as auth_service

    sent_tokens = []
    monkeypatch.setattr(
        auth_service,
        "_send_reset_email",
        lambda _settings, _email, token: sent_tokens.append(token),
    )
    app = _app(settings)
    with TestClient(app) as client:
        assert _register(client).status_code == 201
        with app.state.auth_session_factory() as db:
            user = db.scalar(select(User).where(User.email == "research@example.com"))
            auth_service.request_password_reset(db, settings, user.email)
        token = sent_tokens[0]
        with app.state.auth_session_factory() as db:
            reset_record = db.scalar(
                select(PasswordResetToken).where(PasswordResetToken.token_hash == hash_token(token))
            )
            assert reset_record.expires_at > now_epoch()
            auth_service.reset_password(db, token, "DifferentPassword8!", "DifferentPassword8!")
            try:
                auth_service.reset_password(db, token, "AnotherPassword9!", "AnotherPassword9!")
            except AuthenticationError:
                pass
            else:
                raise AssertionError("A consumed reset token must not be reusable.")

        old_password = client.post(
            "/auth/login",
            json={"email": "research@example.com", "password": PASSWORD},
        )
        new_password = client.post(
            "/auth/login",
            json={
                "email": "research@example.com",
                "password": "DifferentPassword8!",
            },
        )

    assert old_password.status_code == 401
    assert new_password.status_code == 200
