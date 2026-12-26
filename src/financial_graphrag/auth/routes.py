import hmac
import html
from dataclasses import dataclass
from typing import Annotated
from urllib.parse import quote

from fastapi import (
    APIRouter,
    Cookie,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from financial_graphrag.auth.models import AuthSession, User
from financial_graphrag.auth.security import hash_token, now_epoch
from financial_graphrag.auth.service import (
    AuthenticationError,
    change_password,
    create_user,
    login,
    normalize_email,
    profile_payload,
    request_password_reset,
    reset_password,
    revoke_session,
)
from financial_graphrag.config import Settings

MAX_PROFILE_PHOTO_BYTES = 2 * 1024 * 1024


class RegisterRequest(BaseModel):
    full_name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)
    confirm_password: str = Field(min_length=1, max_length=128)
    terms_accepted: bool


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)
    remember_me: bool = False


class ResetRequest(BaseModel):
    email: EmailStr


class NewPasswordRequest(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    password: str = Field(min_length=1, max_length=128)
    confirm_password: str = Field(min_length=1, max_length=128)


class ProfileRequest(BaseModel):
    full_name: str = Field(min_length=1, max_length=120)
    email: EmailStr


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=1, max_length=128)
    confirm_password: str = Field(min_length=1, max_length=128)


class UserAdminRequest(BaseModel):
    role: str = Field(pattern=r"^(admin|user)$")
    status: str = Field(pattern=r"^(active|disabled)$")


@dataclass(frozen=True)
class AuthComponents:
    router: APIRouter
    db_dependency: object
    current_user: object
    admin_user: object
    verify_csrf: object


def _page(title: str, content: str) -> str:
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)} · Financial Intelligence</title>
<style>
:root{{color-scheme:dark;font-family:Inter,ui-sans-serif,system-ui,Segoe UI,sans-serif;background:#0b1020;color:#d4af37}}
*{{box-sizing:border-box}}body{{margin:0;min-height:100vh;display:grid;place-items:center;padding:24px}}
.card{{width:min(460px,100%);background:#111827;border:1px solid #29334b;border-radius:20px;padding:32px;box-shadow:0 24px 80px #0006}}
.brand{{color:#d4af37;font-size:13px;font-weight:700;letter-spacing:.12em;text-transform:uppercase}}
h1{{font-size:26px;margin:12px 0 8px}}p{{color:#94a3b8;line-height:1.6}}
label{{display:block;margin:18px 0 7px;color:#d4af37;font-size:13px}}
input{{width:100%;padding:12px 14px;border:1px solid #334155;border-radius:10px;background:#0b1020;color:#d4af37;font:inherit}}
input:focus{{outline:2px solid #6366f1;border-color:transparent}}
input[type=checkbox]{{width:auto;margin-right:8px;accent-color:#6366f1}}
button,.button{{display:block;width:100%;margin-top:22px;padding:12px 16px;border:0;border-radius:10px;background:#6366f1;color:white;font:inherit;font-weight:700;text-align:center;text-decoration:none;cursor:pointer}}
.links{{display:flex;justify-content:space-between;gap:12px;margin-top:18px;font-size:13px}}
a{{color:#d4af37}}.message{{border:1px solid #374151;background:#172033;border-radius:10px;padding:12px;color:#d4af37}}
.terms{{display:flex;align-items:flex-start;gap:7px;color:#94a3b8;font-size:13px}}
</style></head><body><main class="card"><div class="brand">Financial Intelligence</div>{content}</main></body></html>"""


def create_auth_router(
    settings: Settings,
    session_factory: sessionmaker,
) -> AuthComponents:
    router = APIRouter(prefix="/auth", tags=["authentication"])

    def db_dependency():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    def current_user(
        request: Request,
        db: Session = Depends(db_dependency),
        session_token: Annotated[str | None, Cookie(alias=settings.session_cookie_name)] = None,
    ) -> User:
        if not session_token:
            raise HTTPException(status_code=401, detail="Sign in to continue.")
        auth_session = db.scalar(
            select(AuthSession).where(
                AuthSession.token_hash == hash_token(session_token),
                AuthSession.expires_at > now_epoch(),
            )
        )
        if auth_session is None:
            raise HTTPException(status_code=401, detail="Your session has expired. Sign in again.")
        user = db.get(User, auth_session.user_id)
        if user is None or user.status != "active":
            raise HTTPException(status_code=401, detail="This account is unavailable.")
        auth_session.last_seen_at = now_epoch()
        request.state.auth_session = auth_session
        request.state.auth_csrf_hash = auth_session.csrf_hash
        db.commit()
        return user

    def admin_user(user: User = Depends(current_user)) -> User:
        if user.role != "admin":
            raise HTTPException(status_code=403, detail="Administrator access is required.")
        return user

    def verify_csrf(
        request: Request,
        user: User = Depends(current_user),
        csrf_header: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
    ) -> User:
        csrf_cookie = request.cookies.get(settings.csrf_cookie_name)
        if (
            not csrf_header
            or not csrf_cookie
            or not hmac.compare_digest(csrf_header, csrf_cookie)
            or not hmac.compare_digest(hash_token(csrf_cookie), request.state.auth_csrf_hash)
        ):
            raise HTTPException(status_code=403, detail="CSRF verification failed.")
        return user

    def auth_error(exc: AuthenticationError) -> HTTPException:
        return HTTPException(status_code=exc.status_code, detail=str(exc))

    def issue_cookies(response: Response, issued) -> None:
        max_age = max(0, issued.expires_at - now_epoch())
        response.set_cookie(
            settings.session_cookie_name,
            issued.session_token,
            max_age=max_age,
            httponly=True,
            secure=settings.secure_cookies,
            samesite="lax",
            path="/",
        )
        response.set_cookie(
            settings.csrf_cookie_name,
            issued.csrf_token,
            max_age=max_age,
            httponly=False,
            secure=settings.secure_cookies,
            samesite="strict",
            path="/",
        )

    def validate_browser_origin(request: Request) -> None:
        origin = request.headers.get("origin")
        allowed = {settings.api_base_url.rstrip("/"), settings.ui_base_url.rstrip("/")}
        if origin and origin.rstrip("/") not in allowed:
            raise HTTPException(status_code=403, detail="Request origin is not allowed.")

    @router.post("/register", status_code=201)
    def register(payload: RegisterRequest, db: Session = Depends(db_dependency)) -> dict:
        try:
            user = create_user(
                db,
                payload.full_name,
                str(payload.email),
                payload.password,
                payload.confirm_password,
                payload.terms_accepted,
            )
        except AuthenticationError as exc:
            raise auth_error(exc) from exc
        return {"user": profile_payload(user), "message": "Account created. You can now sign in."}

    @router.post("/login")
    def login_api(
        payload: LoginRequest,
        request: Request,
        response: Response,
        db: Session = Depends(db_dependency),
    ) -> dict:
        try:
            issued = login(
                db,
                settings,
                str(payload.email),
                payload.password,
                request.client.host if request.client else "unknown",
                payload.remember_me,
            )
        except AuthenticationError as exc:
            raise auth_error(exc) from exc
        issue_cookies(response, issued)
        return {
            "user": profile_payload(issued.user),
            "csrf_token": issued.csrf_token,
            "expires_at": issued.expires_at,
        }

    @router.get("/login-page", response_class=HTMLResponse, include_in_schema=False)
    def login_page(message: str | None = Query(default=None)) -> str:
        notice = f'<div class="message">{html.escape(message)}</div>' if message else ""
        content = f"""<h1>Welcome back</h1><p>Sign in to your private research workspace.</p>{notice}
<form method="post" action="/auth/login/form">
<label>Email</label><input type="email" name="email" autocomplete="email" required maxlength="254">
<label>Password</label><input type="password" name="password" autocomplete="current-password" required maxlength="128">
<label class="terms"><input type="checkbox" name="remember_me" value="true">Remember me for 30 days</label>
<button type="submit">Sign in</button></form>
<div class="links"><a href="/auth/forgot-password-page">Forgot password?</a>
<a href="/auth/register-page">Create account</a></div>"""
        return _page("Sign in", content)

    @router.post("/login/form", include_in_schema=False)
    def login_form(
        request: Request,
        email: Annotated[str, Form()],
        password: Annotated[str, Form()],
        remember_me: Annotated[bool, Form()] = False,
        db: Session = Depends(db_dependency),
    ):
        validate_browser_origin(request)
        try:
            issued = login(
                db,
                settings,
                email,
                password,
                request.client.host if request.client else "unknown",
                remember_me,
            )
        except AuthenticationError:
            return RedirectResponse(
                "/auth/login-page?message=Invalid%20email%20or%20password",
                status_code=303,
            )
        response = RedirectResponse(f"{settings.ui_base_url.rstrip('/')}/", status_code=303)
        issue_cookies(response, issued)
        return response

    @router.get("/register-page", response_class=HTMLResponse, include_in_schema=False)
    def register_page(message: str | None = Query(default=None)) -> str:
        notice = f'<div class="message">{html.escape(message)}</div>' if message else ""
        content = f"""<h1>Create your account</h1><p>Your reports and research history stay in your workspace.</p>{notice}
<form method="post" action="/auth/register/form">
<label>Full name</label><input name="full_name" autocomplete="name" required maxlength="120">
<label>Email address</label><input type="email" name="email" autocomplete="email" required maxlength="254">
<label>Password</label><input type="password" name="password" autocomplete="new-password" required minlength="12" maxlength="128">
<p>Use 12+ characters with lowercase, uppercase, a number, and a symbol.</p>
<label>Confirm password</label><input type="password" name="confirm_password" autocomplete="new-password" required maxlength="128">
<label class="terms"><input type="checkbox" name="terms_accepted" value="true" required>
I accept the terms and conditions.</label><button type="submit">Create account</button></form>
<div class="links"><a href="/auth/login-page">Already have an account? Sign in</a></div>"""
        return _page("Create account", content)

    @router.post("/register/form", include_in_schema=False)
    def register_form(
        request: Request,
        full_name: Annotated[str, Form()],
        email: Annotated[str, Form()],
        password: Annotated[str, Form()],
        confirm_password: Annotated[str, Form()],
        terms_accepted: Annotated[bool, Form()] = False,
        db: Session = Depends(db_dependency),
    ):
        validate_browser_origin(request)
        try:
            create_user(
                db,
                full_name,
                email,
                password,
                confirm_password,
                terms_accepted,
            )
        except AuthenticationError as exc:
            message = quote(str(exc))
            return RedirectResponse(f"/auth/register-page?message={message}", status_code=303)
        return RedirectResponse(
            "/auth/login-page?message=Account%20created%20-%20sign%20in%20to%20continue",
            status_code=303,
        )

    @router.get("/forgot-password-page", response_class=HTMLResponse, include_in_schema=False)
    def forgot_password_page(message: str | None = Query(default=None)) -> str:
        notice = f'<div class="message">{html.escape(message)}</div>' if message else ""
        content = f"""<h1>Reset your password</h1><p>We'll email a secure, single-use reset link if the account exists.</p>{notice}
<form method="post" action="/auth/forgot-password/form">
<label>Email address</label><input type="email" name="email" autocomplete="email" required maxlength="254">
<button type="submit">Send reset link</button></form>
<div class="links"><a href="/auth/login-page">Back to sign in</a></div>"""
        return _page("Reset password", content)

    @router.post("/forgot-password")
    def forgot_password_api(
        payload: ResetRequest,
        db: Session = Depends(db_dependency),
    ) -> dict:
        request_password_reset(db, settings, str(payload.email))
        return {"message": "If an active account exists, password reset instructions will be sent."}

    @router.post("/forgot-password/form", include_in_schema=False)
    def forgot_password_form(
        request: Request,
        email: Annotated[str, Form()],
        db: Session = Depends(db_dependency),
    ):
        validate_browser_origin(request)
        request_password_reset(db, settings, email)
        return RedirectResponse(
            "/auth/forgot-password-page?message=If%20the%20account%20exists%2C%20check%20your%20email",
            status_code=303,
        )

    @router.get("/reset-password-page", response_class=HTMLResponse, include_in_schema=False)
    def reset_password_page() -> str:
        content = """<h1>Choose a new password</h1><p>This one-time link expires after 30 minutes.</p>
<form method="post" action="/auth/reset-password/form">
<input type="hidden" name="token" value="">
<label>New password</label><input type="password" name="password" autocomplete="new-password" required minlength="12" maxlength="128">
<label>Confirm new password</label><input type="password" name="confirm_password" autocomplete="new-password" required maxlength="128">
<button type="submit">Update password</button></form>
<script>
const params=new URLSearchParams(location.hash.slice(1));
document.querySelector('[name="token"]').value=params.get("token")||"";
history.replaceState(null,"",location.pathname);
</script>"""
        return _page("Choose a new password", content)

    @router.post("/reset-password")
    def reset_password_api(
        payload: NewPasswordRequest, db: Session = Depends(db_dependency)
    ) -> dict:
        try:
            reset_password(db, payload.token, payload.password, payload.confirm_password)
        except AuthenticationError as exc:
            raise auth_error(exc) from exc
        return {"message": "Password updated. Sign in with your new password."}

    @router.post("/reset-password/form", include_in_schema=False)
    def reset_password_form(
        request: Request,
        token: Annotated[str, Form()],
        password: Annotated[str, Form()],
        confirm_password: Annotated[str, Form()],
        db: Session = Depends(db_dependency),
    ):
        validate_browser_origin(request)
        try:
            reset_password(db, token, password, confirm_password)
        except AuthenticationError as exc:
            message = quote(str(exc))
            return RedirectResponse(f"/auth/login-page?message={message}", status_code=303)
        return RedirectResponse(
            "/auth/login-page?message=Password%20updated%20-%20sign%20in%20again",
            status_code=303,
        )

    @router.get("/me")
    def me(
        request: Request,
        user: User = Depends(current_user),
    ) -> dict:
        csrf_cookie = request.cookies.get(settings.csrf_cookie_name, "")
        csrf_hash = request.state.auth_csrf_hash
        csrf_token = (
            csrf_cookie
            if csrf_cookie and hmac.compare_digest(hash_token(csrf_cookie), csrf_hash)
            else None
        )
        return {"user": profile_payload(user), "csrf_token": csrf_token}

    @router.post("/logout")
    def logout(
        request: Request,
        response: Response,
        user: User = Depends(verify_csrf),
        db: Session = Depends(db_dependency),
    ) -> dict:
        auth_session: AuthSession = request.state.auth_session
        revoke_session(db, auth_session)
        clear_cookies(response)
        return {"message": "Signed out."}

    @router.get("/logout-page", response_class=HTMLResponse, include_in_schema=False)
    def logout_page(request: Request) -> str:
        csrf_cookie = html.escape(request.cookies.get(settings.csrf_cookie_name, ""), quote=True)
        content = f"""<h1>Sign out</h1><p>End this account session on this device?</p>
<form method="post" action="/auth/logout/form">
<input type="hidden" name="csrf_token" value="{csrf_cookie}">
<button type="submit">Sign out</button></form>"""
        return _page("Sign out", content)

    @router.post("/logout/form", include_in_schema=False)
    def logout_form(
        request: Request,
        csrf_token: Annotated[str, Form()],
        response: Response,
        user: User = Depends(current_user),
        db: Session = Depends(db_dependency),
    ):
        validate_browser_origin(request)
        if (
            not csrf_token
            or not hmac.compare_digest(hash_token(csrf_token), request.state.auth_csrf_hash)
            or not hmac.compare_digest(
                csrf_token, request.cookies.get(settings.csrf_cookie_name, "")
            )
        ):
            raise HTTPException(status_code=403, detail="CSRF verification failed.")
        revoke_session(db, request.state.auth_session)
        redirect = RedirectResponse(
            f"{settings.api_base_url.rstrip('/')}/auth/login-page", status_code=303
        )
        clear_cookies(redirect)
        return redirect

    @router.put("/profile")
    def update_profile(
        payload: ProfileRequest,
        user: User = Depends(verify_csrf),
        db: Session = Depends(db_dependency),
    ) -> dict:
        name = " ".join(payload.full_name.split())
        if not name:
            raise HTTPException(status_code=422, detail="Full name cannot be empty.")
        email = normalize_email(str(payload.email))
        duplicate = db.scalar(select(User.id).where(User.email == email, User.id != user.id))
        if duplicate:
            raise HTTPException(
                status_code=409, detail="An account with that email already exists."
            )
        user.full_name = name
        user.email = email
        try:
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(
                status_code=409, detail="An account with that email already exists."
            ) from exc
        db.refresh(user)
        return {"user": profile_payload(user)}

    @router.put("/password")
    def update_password(
        payload: ChangePasswordRequest,
        request: Request,
        user: User = Depends(verify_csrf),
        db: Session = Depends(db_dependency),
    ) -> dict:
        try:
            change_password(
                db,
                user,
                request.state.auth_session,
                payload.current_password,
                payload.new_password,
                payload.confirm_password,
            )
        except AuthenticationError as exc:
            raise auth_error(exc) from exc
        return {"message": "Password updated. Other sessions were signed out."}

    @router.post("/profile/photo")
    async def upload_profile_photo(
        user: User = Depends(verify_csrf),
        file: UploadFile = File(...),
        db: Session = Depends(db_dependency),
    ) -> dict:
        content = await file.read(MAX_PROFILE_PHOTO_BYTES + 1)
        if len(content) > MAX_PROFILE_PHOTO_BYTES:
            raise HTTPException(status_code=413, detail="Profile photos must be 2 MiB or smaller.")
        detected = None
        if content.startswith(b"\x89PNG\r\n\x1a\n"):
            detected = "image/png"
        elif content.startswith(b"\xff\xd8\xff"):
            detected = "image/jpeg"
        elif len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP":
            detected = "image/webp"
        if detected is None:
            raise HTTPException(status_code=415, detail="Use a valid PNG, JPEG, or WebP image.")
        user.photo_mime = detected
        user.photo_data = content
        db.commit()
        return {"message": "Profile photo updated."}

    @router.get("/profile/photo")
    def get_profile_photo(
        user: User = Depends(current_user),
    ) -> Response:
        if not user.photo_data or not user.photo_mime:
            raise HTTPException(status_code=404, detail="No profile photo is set.")
        return Response(
            user.photo_data,
            media_type=user.photo_mime,
            headers={"Cache-Control": "private, max-age=300"},
        )

    @router.get("/admin/users")
    def list_users(
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=25, ge=1, le=100),
        _: User = Depends(admin_user),
        db: Session = Depends(db_dependency),
    ) -> dict:
        total = db.scalar(select(func.count(User.id))) or 0
        users = db.scalars(
            select(User)
            .order_by(User.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
        return {
            "users": [profile_payload(item) for item in users],
            "page": page,
            "page_size": page_size,
            "total": total,
        }

    @router.put("/admin/users/{user_id}")
    def edit_user(
        user_id: str,
        payload: UserAdminRequest,
        admin: User = Depends(verify_csrf),
        db: Session = Depends(db_dependency),
    ) -> dict:
        if admin.role != "admin":
            raise HTTPException(status_code=403, detail="Administrator access is required.")
        target = db.get(User, user_id)
        if target is None:
            raise HTTPException(status_code=404, detail="User not found.")
        if target.id == admin.id and (payload.role != "admin" or payload.status != "active"):
            raise HTTPException(status_code=409, detail="You cannot disable or demote yourself.")
        if target.role == "admin" and payload.role != "admin":
            remaining = (
                db.scalar(
                    select(func.count(User.id)).where(
                        User.role == "admin",
                        User.status == "active",
                        User.id != target.id,
                    )
                )
                or 0
            )
            if remaining == 0:
                raise HTTPException(
                    status_code=409, detail="At least one active administrator is required."
                )
        target.role = payload.role
        target.status = payload.status
        if target.status == "disabled":
            db.query(AuthSession).filter(AuthSession.user_id == target.id).delete(
                synchronize_session=False
            )
        db.commit()
        db.refresh(target)
        return {"user": profile_payload(target)}

    @router.get("/admin/statistics")
    def admin_statistics(
        _: User = Depends(admin_user),
        db: Session = Depends(db_dependency),
    ) -> dict:
        today = datetime_now_utc().date()
        from financial_graphrag.auth.models import Conversation

        return {
            "registered_users": db.scalar(select(func.count(User.id))) or 0,
            "active_users": db.scalar(select(func.count(User.id)).where(User.status == "active"))
            or 0,
            "new_registrations_today": db.scalar(
                select(func.count(User.id)).where(func.date(User.created_at) == today.isoformat())
            )
            or 0,
            "users_by_role": {
                role: db.scalar(select(func.count(User.id)).where(User.role == role)) or 0
                for role in ("admin", "user")
            },
            "research_queries": db.scalar(select(func.count(Conversation.id))) or 0,
        }

    def clear_cookies(response: Response) -> None:
        response.delete_cookie(
            settings.session_cookie_name,
            path="/",
            secure=settings.secure_cookies,
            httponly=True,
            samesite="lax",
        )
        response.delete_cookie(
            settings.csrf_cookie_name,
            path="/",
            secure=settings.secure_cookies,
            httponly=False,
            samesite="strict",
        )

    return AuthComponents(router, db_dependency, current_user, admin_user, verify_csrf)


def datetime_now_utc():
    from datetime import datetime, timezone

    return datetime.now(timezone.utc)
