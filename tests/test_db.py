"""Tests for the Chunk 12 multi-tenant data layer: Alembic migrations, tenant isolation,
CASCADE deletes, invite lifecycle, session expiry, and 1-click unsubscribe."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy import create_engine, inspect

from chan_stocks.db.engine import create_db_engine, create_session_factory, init_db
from chan_stocks.db.models import User
from chan_stocks.db.repository import AppRepository, LOCAL_DEFAULT_USER_EMAIL

REPO_ROOT = Path(__file__).resolve().parents[1]

EXPECTED_TABLES = {
    "users",
    "sessions",
    "invite_codes",
    "user_settings",
    "user_chartlists",
    "user_reports",
    "email_subscriptions",
    "user_encrypted_vaults",
}


def make_repo(tmp_path: Path, name: str = "app.db") -> tuple[AppRepository, object]:
    """Build a repository backed by a fresh SQLite file with the ORM schema created."""
    db_path = tmp_path / name
    engine = create_db_engine(f"sqlite:///{db_path}")
    init_db(engine)
    return AppRepository(create_session_factory(engine)), engine


def run_alembic(db_url: str) -> None:
    cfg = AlembicConfig(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    command.upgrade(cfg, "head")


# --------------------------------------------------------------- migrations


def test_alembic_upgrade_head_creates_all_tables(tmp_path, monkeypatch):
    db_path = tmp_path / "migrated.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")
    assert db_path.exists() is False  # env.py/engine creates it via SQLAlchemy

    run_alembic(f"sqlite:///{db_path}")

    engine = create_engine(f"sqlite:///{db_path}")
    tables = set(inspect(engine).get_table_names())
    assert EXPECTED_TABLES <= tables
    assert "alembic_version" in tables


def test_alembic_downgrade_base_drops_all_tables(tmp_path, monkeypatch):
    db_path = tmp_path / "downgraded.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")

    cfg = AlembicConfig(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")

    engine = create_engine(f"sqlite:///{db_path}")
    tables = set(inspect(engine).get_table_names())
    assert not (EXPECTED_TABLES & tables)


def test_init_db_creates_all_tables(tmp_path):
    _, engine = make_repo(tmp_path)
    tables = set(inspect(engine).get_table_names())
    assert EXPECTED_TABLES <= tables


# -------------------------------------------------------- tenant isolation


def test_strict_tenant_isolation(tmp_path):
    repo, _ = make_repo(tmp_path)

    alice = repo.create_user(email="Alice@Example.com", display_name="Alice")
    bob = repo.create_user(email="bob@example.com", display_name="Bob")
    assert alice.email == "alice@example.com"  # always lowercased
    assert bob.email == "bob@example.com"

    # Both users can own a ChartList with the SAME name (UNIQUE is per-user).
    repo.ensure_default_chartlist(alice.id, ["SPY", "qqq", "SPY"])
    repo.ensure_default_chartlist(bob.id, ["MSFT"])
    assert [c.name for c in repo.list_chartlists(alice.id)] == ["Default Watchlist"]
    assert [c.name for c in repo.list_chartlists(bob.id)] == ["Default Watchlist"]
    alice_list = repo.list_chartlists(alice.id)[0]
    assert alice_list.symbols == ["SPY", "QQQ"]  # normalized & deduped

    # Reports are strictly scoped: Bob cannot fetch Alice's report by id.
    a_report = repo.save_report(alice.id, "2026-01-05", "Default Watchlist", "template", "# Alice")
    b_report = repo.save_report(bob.id, "2026-01-05", "Default Watchlist", "template", "# Bob")
    assert repo.get_report(alice.id, a_report.id) is not None
    assert repo.get_report(bob.id, b_report.id) is not None
    assert repo.get_report(alice.id, b_report.id) is None  # cross-tenant read blocked
    assert repo.get_report(bob.id, a_report.id) is None
    assert [r.id for r in repo.list_reports(alice.id)] == [a_report.id]
    assert [r.id for r in repo.list_reports(bob.id)] == [b_report.id]

    # Subscriptions are strictly scoped: Bob cannot delete Alice's.
    a_sub = repo.upsert_subscription(alice.id, "alice@example.com")
    b_sub = repo.upsert_subscription(bob.id, "bob@example.com")
    assert repo.delete_subscription(bob.id, a_sub.id) is False  # cross-tenant delete blocked
    assert repo.delete_subscription(alice.id, b_sub.id) is False
    assert [s.id for s in repo.list_subscriptions(alice.id)] == [a_sub.id]
    assert [s.id for s in repo.list_subscriptions(bob.id)] == [b_sub.id]

    # Settings updates are per-user: Bob's change must not affect Alice.
    repo.update_settings(alice.id, max_individual_stock_pct=20, theme="dark")
    repo.update_settings(bob.id, max_individual_stock_pct=80)
    alice_s = repo.get_or_create_settings(alice.id)
    bob_s = repo.get_or_create_settings(bob.id)
    assert (alice_s.max_individual_stock_pct, alice_s.theme) == (20, "dark")
    assert (bob_s.max_individual_stock_pct, bob_s.theme) == (80, "light")  # untouched defaults

    # Bob deleting his own chartlist leaves Alice's intact.
    assert repo.delete_chartlist(bob.id, "Default Watchlist") is True
    assert repo.list_chartlists(bob.id) == []
    assert len(repo.list_chartlists(alice.id)) == 1


def test_chartlist_and_session_cross_tenant_guards(tmp_path):
    repo, _ = make_repo(tmp_path)
    alice = repo.create_user(email="alice@example.com")
    bob = repo.create_user(email="bob@example.com")

    # Bob cannot delete Alice's chartlist even by exact name.
    repo.save_chartlist(alice.id, "Momentum", ["NVDA"])
    assert repo.delete_chartlist(bob.id, "Momentum") is False
    assert len(repo.list_chartlists(alice.id)) == 1


# ----------------------------------------------------------- cascade delete


def test_delete_user_cascades_but_leaves_other_users(tmp_path):
    repo, _ = make_repo(tmp_path)
    alice = repo.create_user(email="alice@example.com")
    bob = repo.create_user(email="bob@example.com")

    now = datetime.now(timezone.utc)
    repo.create_session(alice.id, "a" * 64, now + timedelta(days=1))
    repo.create_session(bob.id, "b" * 64, now + timedelta(days=1))
    repo.update_settings(alice.id, theme="dark")
    repo.update_settings(bob.id, theme="light")
    repo.save_chartlist(alice.id, "Default Watchlist", ["SPY"])
    repo.save_chartlist(bob.id, "Default Watchlist", ["QQQ"])
    a_report = repo.save_report(alice.id, "2026-01-05", "Default Watchlist", "template", "# A")
    b_report = repo.save_report(bob.id, "2026-01-05", "Default Watchlist", "template", "# B")
    repo.upsert_subscription(alice.id, "alice@example.com")
    repo.upsert_subscription(bob.id, "bob@example.com")

    assert repo.delete_user(alice.id) is True

    # Alice's dependent rows are gone via ON DELETE CASCADE.
    assert repo.get_user_by_id(alice.id) is None
    assert repo.get_user_by_session_token_hash("a" * 64) is None
    assert repo.get_report(alice.id, a_report.id) is None
    assert repo.list_chartlists(alice.id) == []
    assert repo.list_subscriptions(alice.id) == []
    assert [s for s in repo.list_active_subscriptions() if s.user_id == alice.id] == []

    # Bob is completely untouched.
    assert repo.get_user_by_id(bob.id) is not None
    assert repo.get_user_by_session_token_hash("b" * 64) is not None
    assert repo.get_or_create_settings(bob.id).theme == "light"
    assert len(repo.list_chartlists(bob.id)) == 1
    assert repo.get_report(bob.id, b_report.id) is not None
    assert len(repo.list_subscriptions(bob.id)) == 1


# -------------------------------------------------------- invite lifecycle


def test_invite_single_use_then_rejected(tmp_path):
    repo, _ = make_repo(tmp_path)
    inviter = repo.create_user(email="admin@example.com", role="admin")
    invite = repo.create_invite(created_by_user_id=inviter.id, max_uses=1)

    assert repo.consume_invite(invite.code) is True
    assert repo.consume_invite(invite.code) is False  # second use rejected
    stored = next(i for i in repo.list_invites() if i.code == invite.code)
    assert stored.uses_count == 1


def test_invite_multi_use_and_expiry(tmp_path):
    repo, _ = make_repo(tmp_path)
    multi = repo.create_invite(max_uses=2)
    assert repo.consume_invite(multi.code) is True
    assert repo.consume_invite(multi.code) is True
    assert repo.consume_invite(multi.code) is False

    expired = repo.create_invite(
        max_uses=5, expires_at=datetime.now(timezone.utc) - timedelta(hours=1)
    )
    assert repo.consume_invite(expired.code) is False  # expired invites rejected

    future = repo.create_invite(
        max_uses=1, expires_at=datetime.now(timezone.utc) + timedelta(days=1)
    )
    assert repo.consume_invite(future.code) is True
    assert repo.consume_invite("no-such-code") is False


# ------------------------------------------------------- session lifecycle


def test_session_expiry_and_revocation(tmp_path):
    repo, _ = make_repo(tmp_path)
    user = repo.create_user(email="user@example.com")
    now = datetime.now(timezone.utc)

    valid_token = "v" * 64
    expired_token = "e" * 64
    repo.create_session(user.id, valid_token, now + timedelta(days=30), user_agent="pytest")
    repo.create_session(user.id, expired_token, now - timedelta(seconds=1))

    assert repo.get_user_by_session_token_hash(valid_token) is not None
    assert repo.get_user_by_session_token_hash(expired_token) is None  # expired -> None
    assert repo.get_user_by_session_token_hash("unknown-token-hash") is None

    # delete_session revokes immediately.
    assert repo.delete_session(valid_token) is True
    assert repo.get_user_by_session_token_hash(valid_token) is None
    assert repo.delete_session(valid_token) is False  # already gone

    # Inactive users cannot log in even with a valid session.
    repo.create_session(user.id, "i" * 64, now + timedelta(days=1))
    with repo._session_factory() as session:  # noqa: SLF001 - test-only access
        u = session.get(User, user.id)
        assert u is not None
        u.is_active = False
        session.commit()
    assert repo.get_user_by_session_token_hash("i" * 64) is None


# --------------------------------------------------- unsubscribe lifecycle


def test_one_click_unsubscribe(tmp_path):
    repo, _ = make_repo(tmp_path)
    user = repo.create_user(email="user@example.com")
    sub = repo.upsert_subscription(user.id, "user@example.com")

    assert sub.unsubscribe_token
    assert sub.enabled is True
    assert repo.disable_by_unsubscribe_token(sub.unsubscribe_token) is True
    refreshed = repo.list_subscriptions(user.id)[0]
    assert refreshed.enabled is False

    # Bogus and already-disabled tokens both return False.
    assert repo.disable_by_unsubscribe_token("bogus-token") is False
    assert repo.disable_by_unsubscribe_token(sub.unsubscribe_token) is False
    assert [s for s in repo.list_active_subscriptions() if s.id == sub.id] == []


# ------------------------------------------------------ encrypted vault


def test_encrypted_vault_upsert_get_delete(tmp_path):
    repo, _ = make_repo(tmp_path)
    user = repo.create_user(email="vault@example.com")

    assert repo.get_encrypted_vault(user.id) is None

    saved = repo.upsert_encrypted_vault(
        user.id,
        version=1,
        kdf_iterations=600000,
        salt_b64="c2FsdC1vbmU=",
        iv_b64="aXYtb25l",
        ciphertext_b64="eW9wZS1jaXBoZXJ0ZXh0",
    )
    assert saved.version == 1
    assert saved.kdf_iterations == 600000

    fetched = repo.get_encrypted_vault(user.id)
    assert fetched is not None
    assert fetched.ciphertext_b64 == "eW9wZS1jaXBoZXJ0ZXh0"
    assert fetched.updated_at is not None

    # Upsert replaces the blob in place (still exactly one row per user).
    repo.upsert_encrypted_vault(
        user.id,
        version=1,
        kdf_iterations=700000,
        salt_b64="c2FsdC10d28=",
        iv_b64="aXYtdHdv",
        ciphertext_b64="bmV3LWNpcGhlcnRleHQ=",
    )
    refreshed = repo.get_encrypted_vault(user.id)
    assert refreshed.kdf_iterations == 700000
    assert refreshed.salt_b64 == "c2FsdC10d28="
    assert refreshed.ciphertext_b64 == "bmV3LWNpcGhlcnRleHQ="

    assert repo.delete_encrypted_vault(user.id) is True
    assert repo.get_encrypted_vault(user.id) is None
    assert repo.delete_encrypted_vault(user.id) is False  # already gone


def test_encrypted_vault_tenant_isolation_and_cascade(tmp_path):
    repo, _ = make_repo(tmp_path)
    alice = repo.create_user(email="alice-vault@example.com")
    bob = repo.create_user(email="bob-vault@example.com")

    repo.upsert_encrypted_vault(
        alice.id,
        version=1,
        kdf_iterations=600000,
        salt_b64="YWxpY2U=",
        iv_b64="aXY=",
        ciphertext_b64="YWxpY2Utb3BhcXVl",
    )
    repo.upsert_encrypted_vault(
        bob.id,
        version=1,
        kdf_iterations=600000,
        salt_b64="Ym9i",
        iv_b64="aXY=",
        ciphertext_b64="Ym9iLW9wYXF1ZQ==",
    )

    # Each user sees only their own blob.
    assert repo.get_encrypted_vault(alice.id).ciphertext_b64 == "YWxpY2Utb3BhcXVl"
    assert repo.get_encrypted_vault(bob.id).ciphertext_b64 == "Ym9iLW9wYXF1ZQ=="

    # Deleting a user cascades their vault row away; the other tenant is untouched.
    assert repo.delete_user(alice.id) is True
    assert repo.get_encrypted_vault(alice.id) is None
    assert repo.get_encrypted_vault(bob.id) is not None


# ------------------------------------------------------------- bootstrap


def test_ensure_local_default_user(tmp_path):
    repo, _ = make_repo(tmp_path)
    assert repo.count_users() == 0
    user = repo.ensure_local_default_user()
    assert user.email == LOCAL_DEFAULT_USER_EMAIL
    assert user.role == "admin"
    # Idempotent: second call returns the same row.
    again = repo.ensure_local_default_user()
    assert again.id == user.id
    assert repo.count_users() == 1