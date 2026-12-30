"""Offline auth tests (Chunk 13): registration/invites, login/logout, Google OAuth PKCE,
and the auth_required=False local-dev fallback. No network, no LLM."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from chan_stocks.api.server import create_app
from chan_stocks.auth.google import GoogleUserInfo
from chan_stocks.auth.security import verify_oauth_state
from chan_stocks.config import AppConfig, EnvSettings
from chan_stocks.data import MarketDataStore
from chan_stocks.db.engine import create_db_engine, create_session_factory, init_db
from chan_stocks.db.repository import AppRepository
from tests.conftest import FakeMarketDataProvider

GOOGLE_CLIENT_ID = "test-google-client-id"
GOOGLE_CLIENT_SECRET = "test-google-client-secret"
FRONTEND = "http://localhost:3000"


class FakeGoogleExchanger:
    """Offline stand-in for the real Google token/userinfo exchange."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str, str, str]] = []
        self.user_info = GoogleUserInfo(
            sub="google-sub-alice",
            email="alice@gmail.com",
            email_verified=True,
            name="Alice",
        )

    def __call__(
        self, code: str, client_id: str, client_secret: str, redirect_uri: str, code_verifier: str
    ) -> GoogleUserInfo:
        self.calls.append((code, client_id, client_secret, redirect_uri, code_verifier))
        return self.user_info


def _make_app(
    tmp_path: Path,
    *,
    auth_required: bool = True,
    exchanger: object | None = None,
):
    """Build an offline app with an isolated SQLite app DB in *tmp_path*."""
    db_path = tmp_path / "chan_app.db"
    engine = create_db_engine(f"sqlite:///{db_path}")
    init_db(engine)
    repo = AppRepository(create_session_factory(engine))

    env = EnvSettings(
        llm_provider="template",
        data_provider="yfinance",
        auth_required=auth_required,
        google_client_id=GOOGLE_CLIENT_ID,
        google_client_secret=GOOGLE_CLIENT_SECRET,
        google_redirect_uri="http://testserver/api/auth/google/callback",
        frontend_base_url=FRONTEND,
    )
    config = AppConfig()
    config.data.db_path = tmp_path / "market_data.db"
    config.reporting.output_dir = tmp_path / "reports"
    store = MarketDataStore(config.data.db_path)

    return create_app(
        config=config,
        env=env,
        store=store,
        provider=FakeMarketDataProvider({}),
        repo=repo,
        google_exchanger=exchanger,  # type: ignore[arg-type]
    )


def _google_start(client: TestClient, invite_code: str = "") -> tuple[str, dict]:
    """Hit /google/start; assert the redirect + PKCE params; return (state, signed payload)."""
    qs = f"?invite_code={invite_code}" if invite_code else ""
    resp = client.get(f"/api/auth/google/start{qs}", follow_redirects=False)
    assert resp.status_code == 302
    location = resp.headers["location"]
    assert location.startswith("https://accounts.google.com/o/oauth2/v2/auth")
    query = parse_qs(urlparse(location).query)
    assert query["client_id"] == [GOOGLE_CLIENT_ID]
    assert query["code_challenge_method"] == ["S256"]
    assert query["code_challenge"]
    state = query["state"][0]

    signed_cookie = client.cookies.get("chan_oauth_state")
    assert signed_cookie, "signed OAuth state cookie must be set"
    payload = verify_oauth_state(signed_cookie, GOOGLE_CLIENT_SECRET)
    assert payload is not None, "state cookie must verify against the client secret"
    assert payload["state"] == state
    return state, payload


# ------------------------------------------------------------- register/invite


def test_register_first_user_becomes_admin_and_invite_required_for_second(tmp_path) -> None:
    app = _make_app(tmp_path)
    admin_client = TestClient(app)
    member_client = TestClient(app)

    # First real user bootstraps as admin without any invite.
    resp = admin_client.post(
        "/api/auth/register",
        json={"email": "Admin@Example.com", "password": "password123", "display_name": "Root"},
    )
    assert resp.status_code == 201
    user = resp.json()["user"]
    assert user["role"] == "admin"
    assert user["email"] == "admin@example.com"  # normalized to lowercase
    assert "chan_session" in admin_client.cookies

    me = admin_client.get("/api/auth/me").json()
    assert me["authenticated"] is True
    assert me["user"]["role"] == "admin"

    # Second user without an invite is rejected.
    resp = member_client.post(
        "/api/auth/register",
        json={"email": "second@example.com", "password": "password123"},
    )
    assert resp.status_code == 403

    # Admin mints a single-use invite via the admin API.
    resp = admin_client.post("/api/admin/invites", json={"max_uses": 1, "expires_in_days": 7})
    assert resp.status_code == 201
    code = resp.json()["code"]
    assert code

    # Second user registers with the invite and becomes a member.
    resp = member_client.post(
        "/api/auth/register",
        json={
            "email": "second@example.com",
            "password": "password123",
            "invite_code": code,
        },
    )
    assert resp.status_code == 201
    assert resp.json()["user"]["role"] == "member"

    # The invite is exhausted: reuse fails (fresh email avoids the duplicate 409).
    third_client = TestClient(app)
    resp = third_client.post(
        "/api/auth/register",
        json={
            "email": "third@example.com",
            "password": "password123",
            "invite_code": code,
        },
    )
    assert resp.status_code == 403

    # Members may not create invites.
    resp = member_client.post("/api/admin/invites", json={"max_uses": 1})
    assert resp.status_code == 403


# ---------------------------------------------------------- login/logout/rules


def test_login_logout_and_password_validation(tmp_path) -> None:
    app = _make_app(tmp_path)
    TestClient(app).post(
        "/api/auth/register",
        json={"email": "owner@example.com", "password": "password123"},
    )

    # Short password rejected.
    resp = TestClient(app).post(
        "/api/auth/register",
        json={"email": "new@example.com", "password": "short"},
    )
    assert resp.status_code == 400
    assert "8 characters" in resp.json()["detail"]

    # Duplicate email rejected (case-insensitive).
    resp = TestClient(app).post(
        "/api/auth/register",
        json={"email": "OWNER@example.com", "password": "password123"},
    )
    assert resp.status_code == 409

    anon = TestClient(app)
    # Wrong password -> 401.
    resp = anon.post(
        "/api/auth/login", json={"email": "owner@example.com", "password": "wrongpass1"}
    )
    assert resp.status_code == 401

    # Right password -> 200 + session cookie.
    resp = anon.post(
        "/api/auth/login", json={"email": "owner@example.com", "password": "password123"}
    )
    assert resp.status_code == 200
    assert resp.json()["user"]["email"] == "owner@example.com"
    assert "chan_session" in anon.cookies
    assert anon.get("/api/auth/me").json()["authenticated"] is True

    # Logout revokes the session server-side and clears the cookie.
    resp = anon.post("/api/auth/logout")
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}
    assert "chan_session" not in anon.cookies
    assert anon.get("/api/auth/me").json()["authenticated"] is False


# ------------------------------------------------------------- Google OAuth/PKCE


def test_google_oauth_pkce_new_user_invite_and_account_linking(tmp_path) -> None:
    exchanger = FakeGoogleExchanger()
    app = _make_app(tmp_path, exchanger=exchanger)

    # --- /start redirects to Google with PKCE S256 + a signed state cookie ---
    alice = TestClient(app)
    state, payload = _google_start(alice)
    assert payload["invite_code"] == ""

    # Tampered/mismatched state on the callback -> 400.
    resp = alice.get(
        "/api/auth/google/callback?code=abc&state=tampered-state", follow_redirects=False
    )
    assert resp.status_code == 400
    # Missing state cookie entirely -> 400.
    resp = TestClient(app).get(
        f"/api/auth/google/callback?code=abc&state={state}", follow_redirects=False
    )
    assert resp.status_code == 400

    # --- First Google user bootstraps as admin ---
    resp = alice.get(
        "/api/auth/google/callback",
        params={"code": "auth-code-1", "state": state},
        follow_redirects=False,
    )
    assert resp.status_code == 302
    assert resp.headers["location"] == f"{FRONTEND}/"
    assert "chan_session" in alice.cookies
    # State cookie cleared on success.
    set_cookies = resp.headers.get_list("set-cookie")
    assert any("chan_oauth_state=" in sc and "Max-Age=0" in sc for sc in set_cookies)

    me = alice.get("/api/auth/me").json()
    assert me["authenticated"] is True
    assert me["user"]["role"] == "admin"
    assert me["user"]["has_google"] is True
    assert me["user"]["email"] == "alice@gmail.com"

    # The exchanger received the PKCE verifier bound into the signed cookie.
    assert exchanger.calls[-1][4] == payload["verifier"]
    assert exchanger.calls[-1][1] == GOOGLE_CLIENT_ID

    # --- Non-first Google user without an invite -> invite_required redirect ---
    exchanger.user_info = GoogleUserInfo(
        sub="google-sub-bob", email="bob@gmail.com", email_verified=True, name="Bob"
    )
    bob = TestClient(app)
    state_b, _ = _google_start(bob)
    resp = bob.get(
        "/api/auth/google/callback",
        params={"code": "auth-code-2", "state": state_b},
        follow_redirects=False,
    )
    assert resp.status_code == 302
    assert resp.headers["location"] == f"{FRONTEND}/login?error=invite_required"

    # --- Admin invite lets the Google signup through as a member ---
    resp = alice.post("/api/admin/invites", json={"max_uses": 1})
    assert resp.status_code == 201
    invite_code = resp.json()["code"]

    bob2 = TestClient(app)
    state_b2, payload_b2 = _google_start(bob2, invite_code=invite_code)
    assert payload_b2["invite_code"] == invite_code
    resp = bob2.get(
        "/api/auth/google/callback",
        params={"code": "auth-code-3", "state": state_b2},
        follow_redirects=False,
    )
    assert resp.status_code == 302
    assert resp.headers["location"] == f"{FRONTEND}/"
    me = bob2.get("/api/auth/me").json()
    assert me["user"]["role"] == "member"
    assert me["user"]["email"] == "bob@gmail.com"

    # --- Account linking: same verified email over Google links the sub ---
    exchanger.user_info = GoogleUserInfo(
        sub="google-sub-carol", email="carol@example.com", email_verified=True, name="Carol"
    )
    resp = alice.post("/api/admin/invites", json={"max_uses": 1})
    invite_code_2 = resp.json()["code"]
    carol = TestClient(app)
    resp = carol.post(
        "/api/auth/register",
        json={
            "email": "carol@example.com",
            "password": "password123",
            "invite_code": invite_code_2,
        },
    )
    assert resp.status_code == 201

    state_c, _ = _google_start(carol)
    resp = carol.get(
        "/api/auth/google/callback",
        params={"code": "auth-code-4", "state": state_c},
        follow_redirects=False,
    )
    assert resp.status_code == 302
    assert resp.headers["location"] == f"{FRONTEND}/"
    me = carol.get("/api/auth/me").json()
    # Same account: password login still works AND Google is linked; no invite needed.
    assert me["user"]["email"] == "carol@example.com"
    assert me["user"]["has_password"] is True
    assert me["user"]["has_google"] is True
    assert me["user"]["role"] == "member"


# ------------------------------------------------------------- dev-mode fallback


def test_auth_required_false_falls_back_to_local_default_user(tmp_path) -> None:
    app = _make_app(tmp_path, auth_required=False)
    client = TestClient(app)

    me = client.get("/api/auth/me").json()
    assert me["authenticated"] is True
    assert me["auth_required"] is False
    assert me["user"]["email"] == "local@chan-stocks.local"
    assert me["user"]["role"] == "admin"
    assert me["is_first_user"] is True