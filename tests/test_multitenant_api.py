"""End-to-end multi-tenant API isolation tests (Chunk 14).

Every app here runs with ``auth_required=True``: ChartLists, settings, reports,
and subscriptions must be strictly scoped to the authenticated tenant, and the
1-click unsubscribe link must work without any session cookie. Fully offline.
"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from chan_stocks.api.server import create_app
from chan_stocks.config import AppConfig, EnvSettings
from chan_stocks.data import MarketDataStore
from chan_stocks.db.engine import create_db_engine, create_session_factory, init_db
from chan_stocks.db.repository import AppRepository
from tests.conftest import FakeMarketDataProvider, make_oscillating_series

FRONTEND = "http://localhost:3000"


def _build_app(tmp_path: Path) -> tuple[object, AppRepository]:
    """Offline auth-required app with an isolated tenant DB and seeded bars."""
    spy_df = make_oscillating_series(n_bars=1200)
    msft_df = make_oscillating_series(n_bars=1200, base_price=320.0, amplitude=40.0)

    db_path = tmp_path / "market_data.db"
    store = MarketDataStore(db_path)
    store.upsert_bars("SPY", "1Day", spy_df)
    store.upsert_bars("MSFT", "1Day", msft_df)
    provider = FakeMarketDataProvider({"SPY": spy_df, "MSFT": msft_df})

    engine = create_db_engine(f"sqlite:///{tmp_path / 'chan_app.db'}")
    init_db(engine)
    repo = AppRepository(create_session_factory(engine))

    config = AppConfig()
    config.data.db_path = db_path
    config.reporting.output_dir = tmp_path / "reports"

    env = EnvSettings(
        llm_provider="template",
        data_provider="yfinance",
        auth_required=True,
        frontend_base_url=FRONTEND,
    )
    app = create_app(config=config, env=env, store=store, provider=provider, repo=repo)
    return app, repo


def _register(client: TestClient, email: str, *, invite_code: str = "") -> dict:
    payload: dict = {"email": email, "password": "password123"}
    if invite_code:
        payload["invite_code"] = invite_code
    resp = client.post("/api/auth/register", json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()["user"]


# --------------------------------------------------------------- auth required


def test_unauthenticated_requests_rejected_when_auth_required(tmp_path: Path) -> None:
    app, _repo = _build_app(tmp_path)
    anon = TestClient(app)

    for path in ("/api/chartlists", "/api/settings", "/api/reports", "/api/subscriptions"):
        resp = anon.get(path)
        assert resp.status_code == 401, f"{path} must require auth, got {resp.status_code}"

    # The encrypted vault endpoints are tenant-scoped too.
    assert anon.get("/api/vault").status_code == 401
    assert (
        anon.put("/api/vault", json={"salt_b64": "eA==", "iv_b64": "eQ==", "ciphertext_b64": "eg=="}).status_code
        == 401
    )
    assert anon.delete("/api/vault").status_code == 401


# ----------------------------------------------------------- tenant isolation


def test_alice_and_bob_full_tenant_isolation(tmp_path: Path) -> None:
    app, repo = _build_app(tmp_path)
    alice_client = TestClient(app)
    bob_client = TestClient(app)

    # First real user bootstraps as admin (no invite); Bob joins via invite.
    alice = _register(alice_client, "alice@example.com")
    assert alice["role"] == "admin"
    invite = alice_client.post("/api/admin/invites", json={"max_uses": 1})
    assert invite.status_code == 201
    bob = _register(bob_client, "bob@example.com", invite_code=invite.json()["code"])
    assert bob["role"] == "member"

    # --- Alice builds out her tenant -------------------------------------
    saved = alice_client.post(
        "/api/chartlists",
        json={"name": "Tech", "symbols": ["SPY", "MSFT"], "description": "tech names"},
    )
    assert saved.status_code == 200
    assert saved.json()["name"] == "Tech"

    upd = alice_client.put(
        "/api/settings", json={"strategy_mode": "strategy_a", "theme": "dark"}
    )
    assert upd.status_code == 200
    assert upd.json()["strategy_mode"] == "strategy_a"
    assert upd.json()["theme"] == "dark"

    report_resp = alice_client.post(
        "/api/report",
        json={"sync": False, "llm_provider": "template", "generate_charts_for": "none"},
    )
    assert report_resp.status_code == 200
    report_body = report_resp.json()
    report_id = report_body["report_id"]
    assert report_id
    assert report_body["payload"]["strategy_mode"] == "strategy_a"  # her settings applied

    sub_resp = alice_client.post("/api/subscriptions", json={})
    assert sub_resp.status_code == 200
    sub_body = sub_resp.json()
    sub_id = sub_body["id"]
    assert sub_body["recipient_email"] == "alice@example.com"
    # The unsubscribe token must never leak through the authenticated API.
    assert "unsubscribe_token" not in sub_body

    # Invalid recipient email is rejected cleanly.
    bad_sub = alice_client.post(
        "/api/subscriptions", json={"recipient_email": "not-an-email"}
    )
    assert bad_sub.status_code == 400

    # --- Bob sees only his own tenant ------------------------------------
    bob_lists = bob_client.get("/api/chartlists").json()["chartlists"]
    assert [c["name"] for c in bob_lists] == ["Default Watchlist"]

    bob_settings = bob_client.get("/api/settings").json()
    assert bob_settings["strategy_mode"] == "strategy_b"
    assert bob_settings["theme"] == "light"

    # Alice's report was written to the SHARED disk output dir too, but Bob's
    # listing is DB-scoped and must not expose it.
    assert bob_client.get("/api/reports").json() == {"reports": []}

    resp = bob_client.get(f"/api/reports/{report_id}")
    assert resp.status_code == 404

    assert bob_client.get("/api/subscriptions").json() == {"subscriptions": []}

    resp = bob_client.delete(f"/api/subscriptions/{sub_id}")
    assert resp.status_code == 404

    # --- Alice still owns everything; Bob's probes changed nothing -------
    alice_lists = alice_client.get("/api/chartlists").json()["chartlists"]
    assert {c["name"] for c in alice_lists} == {"Default Watchlist", "Tech"}

    alice_reports = alice_client.get("/api/reports").json()["reports"]
    assert [r["id"] for r in alice_reports] == [report_id]
    assert alice_reports[0]["chartlist_name"] == "Default Watchlist"

    one = alice_client.get(f"/api/reports/{report_id}").json()
    assert one["markdown"].strip()

    alice_subs = alice_client.get("/api/subscriptions").json()["subscriptions"]
    assert [s["id"] for s in alice_subs] == [sub_id]
    assert len(repo.list_subscriptions(alice["id"])) == 1  # Bob's DELETE was a no-op


# ------------------------------------------------- encrypted vault (Chunk 21)


def test_vault_tenant_isolation_and_validation(tmp_path: Path) -> None:
    app, repo = _build_app(tmp_path)
    alice_client = TestClient(app)
    bob_client = TestClient(app)

    alice = _register(alice_client, "alice@example.com")
    invite = alice_client.post("/api/admin/invites", json={"max_uses": 1})
    assert invite.status_code == 201
    _register(bob_client, "bob@example.com", invite_code=invite.json()["code"])

    blob = {
        "version": 1,
        "kdf_iterations": 600000,
        "salt_b64": "c2FsdC1hbGljZQ==",
        "iv_b64": "aXYtYWxpY2U=",
        "ciphertext_b64": "YWxpY2Utb3BhcXVlLWNpcGhlcnRleHQ=",
    }

    # No vault yet for either tenant.
    assert alice_client.get("/api/vault").json() == {"exists": False, "vault": None}

    put = alice_client.put("/api/vault", json=blob)
    assert put.status_code == 200, put.text
    body = put.json()
    assert body["exists"] is True
    assert body["vault"]["ciphertext_b64"] == blob["ciphertext_b64"]
    assert body["vault"]["kdf_iterations"] == 600000
    assert body["vault"]["updated_at"]
    assert len(repo.get_encrypted_vault(alice["id"]).ciphertext_b64) > 0

    # Alice's ciphertext is invisible to Bob: he simply has no vault.
    assert bob_client.get("/api/vault").json() == {"exists": False, "vault": None}

    # Bob's DELETE cannot touch Alice's vault...
    assert bob_client.delete("/api/vault").json() == {"deleted": False}
    assert alice_client.get("/api/vault").json()["exists"] is True

    # ...and the API rejects weak KDF params and oversized ciphertexts.
    bad_kdf = alice_client.put("/api/vault", json={**blob, "kdf_iterations": 99_999})
    assert bad_kdf.status_code == 400
    too_big = alice_client.put(
        "/api/vault", json={**blob, "ciphertext_b64": "eA==" * 256_001}
    )
    assert too_big.status_code == 400
    bad_version = alice_client.put("/api/vault", json={**blob, "version": 2})
    assert bad_version.status_code == 400

    # Alice's vault survived the rejected writes; she can delete her own.
    assert alice_client.get("/api/vault").json()["exists"] is True
    assert alice_client.delete("/api/vault").json() == {"deleted": True}
    assert alice_client.get("/api/vault").json() == {"exists": False, "vault": None}


# ------------------------------------------------------- 1-click unsubscribe


def test_one_click_unsubscribe_without_auth(tmp_path: Path) -> None:
    app, repo = _build_app(tmp_path)
    alice_client = TestClient(app)
    alice = _register(alice_client, "alice@example.com")

    sub_resp = alice_client.post(
        "/api/subscriptions", json={"chartlist_name": "Default Watchlist"}
    )
    assert sub_resp.status_code == 200

    subs = repo.list_subscriptions(alice["id"])
    assert len(subs) == 1
    token = subs[0].unsubscribe_token
    assert token and token != sub_resp.json()["id"]

    # Public, cookie-free GET: disables the subscription and returns HTML.
    anon = TestClient(app)
    resp = anon.get(f"/api/subscriptions/unsubscribe/{token}")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    assert "Unsubscribed" in resp.text
    assert repo.list_subscriptions(alice["id"])[0].enabled is False

    # The token is single-use: a second hit reports an invalid link.
    resp2 = anon.get(f"/api/subscriptions/unsubscribe/{token}")
    assert resp2.status_code == 404

    # A bogus token is rejected the same way.
    assert anon.get("/api/subscriptions/unsubscribe/does-not-exist").status_code == 404