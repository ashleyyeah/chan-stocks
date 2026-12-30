"""FastAPI auth router: email+password registration/login, session cookies,
Google OAuth (OIDC + PKCE) callbacks, and the admin invite API.

Sessions are HttpOnly cookies (``chan_session``) whose SHA-256 hash is stored
server-side; the Google round-trip state is a signed, HMAC-bound cookie
(``chan_oauth_state``) so the callback can prove it originated from our own
``/google/start`` endpoint.
"""

from __future__ import annotations

import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Callable

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel

from chan_stocks.auth.google import (
    GoogleCodeExchanger,
    build_google_authorize_url,
    exchange_google_code,
)
from chan_stocks.auth.security import (
    generate_pkce_pair,
    generate_session_token,
    hash_password,
    hash_session_token,
    sign_oauth_state,
    verify_oauth_state,
    verify_password,
)
from chan_stocks.config import EnvSettings
from chan_stocks.db.models import InviteCode, User
from chan_stocks.db.repository import LOCAL_DEFAULT_USER_EMAIL, AppRepository

SESSION_COOKIE_NAME = "chan_session"
OAUTH_STATE_COOKIE_NAME = "chan_oauth_state"

AuthDependencies = tuple[Callable[..., User | None], Callable[..., User], Callable[..., User]]


# --------------------------------------------------------------------- helpers


def _is_first_real_user(repo: AppRepository) -> bool:
    """True while no *real* account exists yet.

    The implicit local-dev admin (``local@chan-stocks.local``) does not count, so
    the first genuine registrant still bootstraps as ``admin`` even on a machine
    where dev mode already auto-created the local default user.
    """
    if repo.count_users() == 0:
        return True
    return repo.count_users() == 1 and (
        repo.get_user_by_email(LOCAL_DEFAULT_USER_EMAIL) is not None
    )


def _serialize_user(u: User) -> dict:
    return {
        "id": u.id,
        "email": u.email,
        "display_name": u.display_name,
        "role": u.role,
        "has_password": bool(u.password_hash),
        "has_google": bool(u.google_sub),
    }


def _serialize_invite(invite: InviteCode) -> dict:
    return {
        "code": invite.code,
        "created_by_user_id": invite.created_by_user_id,
        "max_uses": invite.max_uses,
        "uses_count": invite.uses_count,
        "expires_at": invite.expires_at.isoformat() if invite.expires_at else None,
        "created_at": invite.created_at.isoformat() if invite.created_at else None,
    }


# ------------------------------------------------------------------ dependencies


def build_auth_dependencies(
    repo: AppRepository, env: EnvSettings
) -> AuthDependencies:
    """Build ``(get_optional_user, get_current_user, require_admin)`` closures."""

    def get_optional_user(request: Request) -> User | None:
        raw_token = request.cookies.get(SESSION_COOKIE_NAME)
        if not raw_token:
            return None
        return repo.get_user_by_session_token_hash(hash_session_token(raw_token))

    def get_current_user(request: Request) -> User:
        user = get_optional_user(request)
        if user is not None:
            return user
        if not env.auth_required:
            # Single-user local-dev mode: fall back to the implicit local admin.
            return repo.ensure_local_default_user()
        raise HTTPException(status_code=401, detail="Authentication required.")

    def require_admin(user: User = Depends(get_current_user)) -> User:
        if user.role != "admin":
            raise HTTPException(status_code=403, detail="Admin access required.")
        return user

    return get_optional_user, get_current_user, require_admin


# ----------------------------------------------------------------- request bodies


class RegisterBody(BaseModel):
    email: str
    password: str
    display_name: str = ""
    invite_code: str = ""


class LoginBody(BaseModel):
    email: str
    password: str


class CreateInviteBody(BaseModel):
    max_uses: int = 1
    expires_in_days: int | None = 7


# ----------------------------------------------------------------------- router


def build_auth_router(
    repo: AppRepository,
    env: EnvSettings,
    google_exchanger: GoogleCodeExchanger | None = None,
) -> APIRouter:
    """Build the auth + admin-invite router bound to *repo* and *env*.

    ``google_exchanger`` defaults to the real network implementation; tests inject
    a fake so the whole flow stays offline.
    """
    router = APIRouter()
    get_optional_user, get_current_user, require_admin = build_auth_dependencies(repo, env)
    exchange_fn: GoogleCodeExchanger = google_exchanger or exchange_google_code

    # ------------------------------------------------------------- cookie helpers

    def _set_session_cookie(response: Response, raw_token: str) -> None:
        response.set_cookie(
            SESSION_COOKIE_NAME,
            raw_token,
            httponly=True,
            samesite="lax",
            secure=env.session_cookie_secure,
            max_age=env.session_ttl_days * 86400,
            path="/",
        )

    def _create_session(user_id: str, user_agent: str = "") -> str:
        """Persist a session row and return the raw cookie token."""
        raw_token, token_hash = generate_session_token()
        expires_at = datetime.now(timezone.utc) + timedelta(days=env.session_ttl_days)
        repo.create_session(user_id, token_hash, expires_at, user_agent=user_agent)
        return raw_token

    def _frontend_url(path: str = "/") -> str:
        return f"{env.frontend_base_url.rstrip('/')}{path}"

    # ------------------------------------------------------------------- /me

    @router.get("/api/auth/me")
    def auth_me(request: Request) -> dict:
        user = get_optional_user(request)
        if user is None and not env.auth_required:
            user = repo.ensure_local_default_user()
        return {
            "authenticated": user is not None,
            "auth_required": env.auth_required,
            "google_oauth_enabled": bool(env.google_client_id and env.google_client_secret),
            "is_first_user": _is_first_real_user(repo),
            "user": _serialize_user(user) if user else None,
        }

    # -------------------------------------------------------------- register

    @router.post("/api/auth/register")
    def register(body: RegisterBody) -> Response:
        email = body.email.strip().lower()
        if "@" not in email or "." not in email.split("@")[-1]:
            raise HTTPException(status_code=400, detail="Please provide a valid email address.")
        if len(body.password) < 8:
            raise HTTPException(
                status_code=400, detail="Password must be at least 8 characters."
            )
        if repo.get_user_by_email(email) is not None:
            raise HTTPException(
                status_code=409, detail="An account with this email already exists."
            )

        if _is_first_real_user(repo):
            # Bootstrap: the very first real account owns the instance.
            role = "admin"
        else:
            invite_code = body.invite_code.strip()
            if not invite_code or not repo.consume_invite(invite_code):
                raise HTTPException(
                    status_code=403, detail="Valid invite code required."
                )
            role = "member"

        user = repo.create_user(
            email,
            password_hash=hash_password(body.password),
            display_name=body.display_name.strip(),
            role=role,
        )
        repo.get_or_create_settings(user.id)
        raw_token = _create_session(user.id)
        response = JSONResponse({"user": _serialize_user(user)}, status_code=201)
        _set_session_cookie(response, raw_token)
        return response

    # ---------------------------------------------------------------- login

    @router.post("/api/auth/login")
    def login(body: LoginBody, request: Request) -> Response:
        user = repo.get_user_by_email(body.email.strip())
        if (
            user is None
            or not user.is_active
            or user.password_hash is None
            or not verify_password(body.password, user.password_hash)
        ):
            raise HTTPException(status_code=401, detail="Invalid email or password.")
        raw_token = _create_session(user.id, user_agent=request.headers.get("user-agent", ""))
        response = JSONResponse({"user": _serialize_user(user)})
        _set_session_cookie(response, raw_token)
        return response

    # --------------------------------------------------------------- logout

    @router.post("/api/auth/logout")
    def logout(request: Request) -> Response:
        raw_token = request.cookies.get(SESSION_COOKIE_NAME)
        if raw_token:
            repo.delete_session(hash_session_token(raw_token))
        response = JSONResponse({"ok": True})
        response.delete_cookie(SESSION_COOKIE_NAME, path="/")
        return response

    # --------------------------------------------------------- Google OAuth

    @router.get("/api/auth/google/start")
    def google_start(invite_code: str = "") -> Response:
        if not (env.google_client_id and env.google_client_secret):
            raise HTTPException(
                status_code=503, detail="Google OAuth is not configured."
            )
        state = secrets.token_urlsafe(24)
        verifier, challenge = generate_pkce_pair()
        signed_state = sign_oauth_state(
            {"state": state, "verifier": verifier, "invite_code": invite_code.strip()},
            env.google_client_secret,
        )
        authorize_url = build_google_authorize_url(
            env.google_client_id, env.google_redirect_uri, state, challenge
        )
        response = RedirectResponse(url=authorize_url, status_code=302)
        response.set_cookie(
            OAUTH_STATE_COOKIE_NAME,
            signed_state,
            httponly=True,
            samesite="lax",
            secure=env.session_cookie_secure,
            max_age=600,
            path="/",
        )
        return response

    @router.get("/api/auth/google/callback")
    def google_callback(
        request: Request,
        code: str | None = None,
        state: str | None = None,
        error: str | None = None,
    ) -> Response:
        if error or not code or not state:
            raise HTTPException(
                status_code=400, detail="Google sign-in failed or was cancelled."
            )

        signed_cookie = request.cookies.get(OAUTH_STATE_COOKIE_NAME)
        payload = (
            verify_oauth_state(signed_cookie, env.google_client_secret)
            if signed_cookie
            else None
        )
        cookie_state = str(payload.get("state", "")) if payload else ""
        if not payload or not hmac.compare_digest(cookie_state, state):
            raise HTTPException(
                status_code=400, detail="Invalid or expired OAuth state."
            )

        try:
            info = exchange_fn(
                code,
                env.google_client_id,
                env.google_client_secret,
                env.google_redirect_uri,
                str(payload.get("verifier", "")),
            )
        except Exception as exc:  # noqa: BLE001 - provider failures become a clean 400
            raise HTTPException(
                status_code=400, detail="Google sign-in failed."
            ) from exc

        if not info.email_verified or not info.email or not info.sub:
            raise HTTPException(
                status_code=400,
                detail="Google account must have a verified email address.",
            )

        user = repo.get_user_by_google_sub(info.sub)
        if user is None:
            existing = repo.get_user_by_email(info.email)
            if existing is not None:
                # Same verified email already registered: link the Google identity.
                user = repo.link_google_sub(existing.id, info.sub) or existing
            else:
                if _is_first_real_user(repo):
                    role = "admin"
                else:
                    invite_code = str(payload.get("invite_code", "")).strip()
                    if not invite_code or not repo.consume_invite(invite_code):
                        redirect = RedirectResponse(
                            url=_frontend_url("/login?error=invite_required"),
                            status_code=302,
                        )
                        redirect.delete_cookie(OAUTH_STATE_COOKIE_NAME, path="/")
                        return redirect
                    role = "member"
                user = repo.create_user(
                    info.email,
                    google_sub=info.sub,
                    display_name=info.name,
                    role=role,
                )
                repo.get_or_create_settings(user.id)

        if not user.is_active:
            raise HTTPException(status_code=403, detail="Account is inactive.")

        raw_token = _create_session(
            user.id, user_agent=request.headers.get("user-agent", "")
        )
        redirect = RedirectResponse(url=_frontend_url("/"), status_code=302)
        _set_session_cookie(redirect, raw_token)
        redirect.delete_cookie(OAUTH_STATE_COOKIE_NAME, path="/")
        return redirect

    # -------------------------------------------------------- admin invites

    @router.post("/api/admin/invites", status_code=201)
    def create_invite(
        body: CreateInviteBody,
        admin: User = Depends(require_admin),
    ) -> dict:
        expires_at = (
            datetime.now(timezone.utc) + timedelta(days=body.expires_in_days)
            if body.expires_in_days is not None
            else None
        )
        invite = repo.create_invite(
            admin.id, max_uses=max(1, body.max_uses), expires_at=expires_at
        )
        return _serialize_invite(invite)

    @router.get("/api/admin/invites")
    def list_invites(admin: User = Depends(require_admin)) -> dict:
        return {"invites": [_serialize_invite(i) for i in repo.list_invites()]}

    return router