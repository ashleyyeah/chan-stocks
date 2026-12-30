"""Authentication: Argon2id passwords, session cookies, Google OAuth (OIDC + PKCE), invites."""

from chan_stocks.auth.google import (
    GoogleCodeExchanger,
    GoogleUserInfo,
    build_google_authorize_url,
    exchange_google_code,
)
from chan_stocks.auth.router import (
    OAUTH_STATE_COOKIE_NAME,
    SESSION_COOKIE_NAME,
    build_auth_dependencies,
    build_auth_router,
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

__all__ = [
    "GoogleCodeExchanger",
    "GoogleUserInfo",
    "OAUTH_STATE_COOKIE_NAME",
    "SESSION_COOKIE_NAME",
    "build_auth_dependencies",
    "build_auth_router",
    "build_google_authorize_url",
    "exchange_google_code",
    "generate_pkce_pair",
    "generate_session_token",
    "hash_password",
    "hash_session_token",
    "sign_oauth_state",
    "verify_oauth_state",
    "verify_password",
]