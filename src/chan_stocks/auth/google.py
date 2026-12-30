"""Google OAuth 2.0 / OpenID Connect helpers (authorization code + PKCE S256).

The actual network exchange is isolated behind ``exchange_google_code`` and the
``GoogleCodeExchanger`` callable type, so tests inject a fake and stay offline.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx

GOOGLE_AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"


@dataclass(frozen=True)
class GoogleUserInfo:
    """Normalized subset of the OIDC userinfo response we rely on."""

    sub: str
    email: str
    email_verified: bool
    name: str


# (code, client_id, client_secret, redirect_uri, code_verifier) -> GoogleUserInfo
GoogleCodeExchanger = Callable[[str, str, str, str, str], GoogleUserInfo]


def build_google_authorize_url(
    client_id: str,
    redirect_uri: str,
    state: str,
    code_challenge: str,
) -> str:
    """Build the ``accounts.google.com`` authorization URL (PKCE S256 + account picker)."""
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "prompt": "select_account",
    }
    return f"{GOOGLE_AUTHORIZE_URL}?{urlencode(params)}"


def exchange_google_code(
    code: str,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
    code_verifier: str,
) -> GoogleUserInfo:
    """Swap an authorization *code* for tokens, then fetch the OIDC userinfo.

    Raises ``httpx.HTTPStatusError`` (or ``ValueError`` when Google omits the
    access token) so the router can surface a clean 400/502 to the browser.
    """
    token_response = httpx.post(
        GOOGLE_TOKEN_URL,
        data={
            "grant_type": "authorization_code",
            "code": code,
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": redirect_uri,
            "code_verifier": code_verifier,
        },
        timeout=15.0,
    )
    token_response.raise_for_status()
    tokens = token_response.json()
    access_token = tokens.get("access_token")
    if not access_token:
        raise ValueError("Google token response did not include an access_token.")

    userinfo_response = httpx.get(
        GOOGLE_USERINFO_URL,
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=15.0,
    )
    userinfo_response.raise_for_status()
    info = userinfo_response.json()
    return GoogleUserInfo(
        sub=str(info.get("sub", "")),
        email=str(info.get("email", "")),
        email_verified=bool(info.get("email_verified", False)),
        name=str(info.get("name") or info.get("email") or ""),
    )