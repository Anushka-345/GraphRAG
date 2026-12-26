import logging
import smtplib
import ssl
from dataclasses import dataclass
from datetime import timezone
from email.message import EmailMessage

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from financial_graphrag.auth.models import (
    AuthSession,
    LoginAttempt,
    PasswordResetToken,
    User,
    UserActivity,
)
from financial_graphrag.auth.security import (
    hash_password,
    hash_token,
    now_epoch,
    opaque_token,
    password_needs_rehash,
    validate_password,
    verify_password,
)
from financial_graphrag.config import Settings

logger = logging.getLogger(__name__)
DUMMY_PASSWORD_HASH = hash_password("not-a-real-user-password-7X!q")


@dataclass(frozen=True)
class IssuedSession:
    user: User
    session_token: str
    csrf_token: str
    expires_at: int


class AuthenticationError(ValueError):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def normalize_email(email: str) -> str:
    return email.strip().casefold()


def create_user(
    db: Session,
    full_name: str,
    email: str,
    password: str,
    confirm_password: str,
    terms_accepted: bool,
) -> User:
    name = " ".join(full_name.split())
    if not name or len(name) > 120:
        raise AuthenticationError("Full name must be between 1 and 120 characters.")
    if not terms_accepted:
        raise AuthenticationError("Accept the terms and conditions to create an account.")
    if password != confirm_password:
        raise AuthenticationError("Passwords do not match.")
    validate_password(password)
    normalized = normalize_email(email)
    if db.scalar(select(User.id).where(User.email == normalized)):
        raise AuthenticationError("An account with that email already exists.", 409)
    user = User(
        full_name=name,
        email=normalized,
        password_hash=hash_password(password),
        role="user",
        status="active",
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise AuthenticationError("An account with that email already exists.", 409) from exc
    db.refresh(user)
    db.add(
        UserActivity(
            user_id=user.id,
            kind="account.registered",
            title="Account created",
            summary="Your financial intelligence workspace is ready.",
        )
    )
    db.commit()
    return user


def _login_bucket(email: str, ip_address: str) -> str:
    return hash_token(f"{normalize_email(email)}\0{ip_address}")


def login(
    db: Session,
    settings: Settings,
    email: str,
    password: str,
    ip_address: str,
    remember_me: bool,
) -> IssuedSession:
    now = now_epoch()
    bucket = _login_bucket(email, ip_address)
    cutoff = now - settings.login_rate_window_minutes * 60
    db.execute(
        delete(LoginAttempt).where(
            LoginAttempt.attempted_at < now - settings.login_rate_window_minutes * 120
        )
    )
    attempts = (
        db.scalar(
            select(func.count(LoginAttempt.id)).where(
                LoginAttempt.bucket_hash == bucket,
                LoginAttempt.attempted_at > cutoff,
            )
        )
        or 0
    )
    if attempts >= settings.login_rate_limit:
        raise AuthenticationError("Too many sign-in attempts. Try again later.", 429)

    user = db.scalar(select(User).where(User.email == normalize_email(email)))
    candidate_hash = user.password_hash if user else DUMMY_PASSWORD_HASH
    password_matches = verify_password(candidate_hash, password)
    if user is None or user.status != "active" or not password_matches:
        db.add(LoginAttempt(bucket_hash=bucket, attempted_at=now))
        db.commit()
        raise AuthenticationError("Invalid email or password.", 401)

    db.execute(delete(LoginAttempt).where(LoginAttempt.bucket_hash == bucket))
    if password_needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    raw_session = opaque_token()
    raw_csrf = opaque_token()
    lifetime = (
        settings.remember_session_days * 86400 if remember_me else settings.session_hours * 3600
    )
    expires_at = now + lifetime
    db.add(
        AuthSession(
            user_id=user.id,
            token_hash=hash_token(raw_session),
            csrf_hash=hash_token(raw_csrf),
            expires_at=expires_at,
            last_seen_at=now,
        )
    )
    db.add(
        UserActivity(
            user_id=user.id,
            kind="account.login",
            title="Signed in",
            summary="Successful account sign-in.",
        )
    )
    db.commit()
    return IssuedSession(user, raw_session, raw_csrf, expires_at)


def bootstrap_admin(db: Session, settings: Settings) -> None:
    email = settings.admin_bootstrap_email
    password = settings.admin_bootstrap_password
    if not email and not password:
        return
    if not email or not password:
        raise RuntimeError("Set both ADMIN_BOOTSTRAP_EMAIL and ADMIN_BOOTSTRAP_PASSWORD.")
    secret = password.get_secret_value()
    validate_password(secret)
    normalized = normalize_email(email)
    if db.scalar(select(User.id).where(User.email == normalized)):
        return
    db.add(
        User(
            full_name="Administrator",
            email=normalized,
            password_hash=hash_password(secret),
            role="admin",
            status="active",
        )
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()


def revoke_session(db: Session, session: AuthSession) -> None:
    db.delete(session)
    db.commit()


def revoke_other_sessions(db: Session, user_id: str, current_session_id: str) -> None:
    db.execute(
        delete(AuthSession).where(
            AuthSession.user_id == user_id,
            AuthSession.id != current_session_id,
        )
    )
    db.commit()


def change_password(
    db: Session,
    user: User,
    session: AuthSession,
    current_password: str,
    new_password: str,
    confirm_password: str,
) -> None:
    if not verify_password(user.password_hash, current_password):
        raise AuthenticationError("Current password is incorrect.", 401)
    if new_password != confirm_password:
        raise AuthenticationError("Passwords do not match.")
    validate_password(new_password)
    user.password_hash = hash_password(new_password)
    db.execute(
        delete(AuthSession).where(
            AuthSession.user_id == user.id,
            AuthSession.id != session.id,
        )
    )
    db.commit()


def _send_reset_email(settings: Settings, recipient: str, token: str) -> None:
    if not settings.smtp_host or not settings.smtp_from:
        logger.warning("Password reset requested but SMTP is not configured.")
        return
    link = f"{settings.api_base_url.rstrip('/')}/auth/reset-password-page#token={token}"
    message = EmailMessage()
    message["Subject"] = "Reset your Financial Intelligence GraphRAG password"
    message["From"] = settings.smtp_from
    message["To"] = recipient
    message.set_content(
        "A password reset was requested for your account.\n\n"
        f"Use this single-use link within 30 minutes: {link}\n\n"
        "If you did not request this change, you can ignore this email."
    )
    context = ssl.create_default_context()
    if settings.smtp_port == 465:
        with smtplib.SMTP_SSL(
            settings.smtp_host, settings.smtp_port, context=context, timeout=15
        ) as server:
            if settings.smtp_username:
                server.login(
                    settings.smtp_username,
                    settings.smtp_password.get_secret_value() if settings.smtp_password else "",
                )
            server.send_message(message)
        return
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as server:
        server.ehlo()
        if settings.smtp_starttls:
            server.starttls(context=context)
            server.ehlo()
        if settings.smtp_username:
            server.login(
                settings.smtp_username,
                settings.smtp_password.get_secret_value() if settings.smtp_password else "",
            )
        server.send_message(message)


def request_password_reset(db: Session, settings: Settings, email: str) -> None:
    user = db.scalar(
        select(User).where(
            User.email == normalize_email(email),
            User.status == "active",
        )
    )
    if user is None:
        return
    now = now_epoch()
    db.execute(
        delete(PasswordResetToken).where(
            PasswordResetToken.user_id == user.id,
            PasswordResetToken.used_at.is_(None),
        )
    )
    token = opaque_token()
    db.add(
        PasswordResetToken(
            user_id=user.id,
            token_hash=hash_token(token),
            expires_at=now + 30 * 60,
        )
    )
    db.commit()
    try:
        _send_reset_email(settings, user.email, token)
    except (OSError, smtplib.SMTPException):
        logger.exception("Password reset email delivery failed.")


def reset_password(db: Session, token: str, new_password: str, confirm_password: str) -> None:
    if new_password != confirm_password:
        raise AuthenticationError("Passwords do not match.")
    validate_password(new_password)
    reset = db.scalar(
        select(PasswordResetToken)
        .where(
            PasswordResetToken.token_hash == hash_token(token),
            PasswordResetToken.used_at.is_(None),
            PasswordResetToken.expires_at > now_epoch(),
        )
        .with_for_update()
    )
    if reset is None:
        raise AuthenticationError("This reset link is invalid or expired.", 400)
    reset.used_at = now_epoch()
    user = db.get(User, reset.user_id)
    if user is None or user.status != "active":
        raise AuthenticationError("This reset link is invalid or expired.", 400)
    user.password_hash = hash_password(new_password)
    db.execute(delete(AuthSession).where(AuthSession.user_id == user.id))
    db.execute(update_activity_statement(user.id))
    db.commit()


def update_activity_statement(user_id: str):
    return UserActivity.__table__.insert().values(
        user_id=user_id,
        kind="account.password_reset",
        title="Password changed",
        summary="Your password was reset and existing sessions were revoked.",
    )


def profile_payload(user: User) -> dict:
    created_at = user.created_at
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    return {
        "id": user.id,
        "full_name": user.full_name,
        "email": user.email,
        "role": user.role,
        "status": user.status,
        "created_at": created_at.isoformat(),
        "has_photo": user.photo_data is not None,
    }
