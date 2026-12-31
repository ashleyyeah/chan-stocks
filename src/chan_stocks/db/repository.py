"""Strictly tenant-scoped repository for the multi-tenant Chan-Stocks database.

Every method that touches user-owned data takes ``user_id`` and filters by it,
so one tenant can never read or mutate another tenant's rows. Only two methods
are intentionally cross-tenant: ``ensure_local_default_user``/``count_users``
(bootstrap/admin) and ``list_active_subscriptions`` (scheduled email job).
"""

from __future__ import annotations

import secrets
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session, sessionmaker

from chan_stocks.db.models import (
    EmailSubscription,
    InviteCode,
    User,
    UserChartList,
    UserEncryptedVault,
    UserReport,
    UserSession,
    UserSettings,
    utcnow,
)

DEFAULT_CHARTLIST_NAME = "Default Watchlist"
LOCAL_DEFAULT_USER_EMAIL = "local@chan-stocks.local"

_UPDATABLE_SETTINGS_FIELDS = {
    "strategy_mode",
    "max_individual_stock_pct",
    "strict_weekly_sell3_filter",
    "overlap_tolerance_pct",
    "divergence_area_threshold",
    "allow_reclaim_buy2",
    "theme",
    "indicator_settings",
}


def _normalize_symbols(symbols: list[str]) -> list[str]:
    """Uppercase, strip, drop empties, and dedupe while preserving order.

    Mirrors ``chan_stocks.data.chartlists._normalize_symbols``.
    """
    seen: set[str] = set()
    out: list[str] = []
    for raw in symbols:
        sym = str(raw).strip().upper()
        if not sym or sym in seen:
            continue
        seen.add(sym)
        out.append(sym)
    return out


def _ensure_utc(dt: datetime) -> datetime:
    """SQLite returns naive datetimes; treat them as UTC so comparisons are safe."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


class AppRepository:
    """Tenant-scoped data access. Construct with a ``sessionmaker[Session]``."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    # ------------------------------------------------------------------ helpers

    def _normalize_email(self, email: str) -> str:
        return email.strip().lower()

    # ------------------------------------------------------- users & bootstrap

    def create_user(
        self,
        email: str,
        *,
        password_hash: str | None = None,
        google_sub: str | None = None,
        display_name: str = "",
        role: str = "member",
        is_active: bool = True,
    ) -> User:
        with self._session_factory() as session:
            user = User(
                email=self._normalize_email(email),
                password_hash=password_hash,
                google_sub=google_sub,
                display_name=display_name,
                role=role,
                is_active=is_active,
            )
            session.add(user)
            session.commit()
            return user

    def get_user_by_id(self, user_id: str) -> User | None:
        with self._session_factory() as session:
            return session.get(User, user_id)

    def get_user_by_email(self, email: str) -> User | None:
        with self._session_factory() as session:
            stmt = select(User).where(User.email == self._normalize_email(email))
            return session.execute(stmt).scalar_one_or_none()

    def get_user_by_google_sub(self, google_sub: str) -> User | None:
        with self._session_factory() as session:
            stmt = select(User).where(User.google_sub == google_sub)
            return session.execute(stmt).scalar_one_or_none()

    def link_google_sub(self, user_id: str, google_sub: str) -> User | None:
        """Attach a Google account id to an existing user; ``None`` if the user is unknown."""
        with self._session_factory() as session:
            user = session.get(User, user_id)
            if user is None:
                return None
            user.google_sub = google_sub
            session.commit()
            return user

    def count_users(self) -> int:
        with self._session_factory() as session:
            return session.execute(select(func.count()).select_from(User)).scalar_one()

    def delete_user(self, user_id: str) -> bool:
        """Delete a user row; dependent rows cascade via FK ``ON DELETE CASCADE``."""
        with self._session_factory() as session:
            result = session.execute(delete(User).where(User.id == user_id))
            session.commit()
            return result.rowcount > 0

    def ensure_local_default_user(self) -> User:
        """Return (creating if needed) the implicit local admin used when ``auth_required=False``."""
        existing = self.get_user_by_email(LOCAL_DEFAULT_USER_EMAIL)
        if existing is not None:
            return existing
        with self._session_factory() as session:
            user = User(
                email=LOCAL_DEFAULT_USER_EMAIL,
                display_name="Local Admin",
                role="admin",
                is_active=True,
            )
            session.add(user)
            session.commit()
            return user

    # --------------------------------------------------------------- sessions

    def create_session(
        self,
        user_id: str,
        token_hash: str,
        expires_at: datetime,
        user_agent: str = "",
    ) -> UserSession:
        with self._session_factory() as session:
            sess = UserSession(
                user_id=user_id,
                token_hash=token_hash,
                expires_at=expires_at,
                user_agent=user_agent[:300],
            )
            session.add(sess)
            session.commit()
            return sess

    def get_user_by_session_token_hash(self, token_hash: str) -> User | None:
        """Resolve a cookie token to its active user; ``None`` if expired or the user is inactive."""
        now = utcnow()
        with self._session_factory() as session:
            stmt = select(UserSession).where(UserSession.token_hash == token_hash)
            sess = session.execute(stmt).scalar_one_or_none()
            if sess is None:
                return None
            user = session.get(User, sess.user_id)
            if user is None or not user.is_active:
                return None
            if _ensure_utc(sess.expires_at) <= now:
                return None
            return user

    def delete_session(self, token_hash: str) -> bool:
        with self._session_factory() as session:
            result = session.execute(delete(UserSession).where(UserSession.token_hash == token_hash))
            session.commit()
            return result.rowcount > 0

    # ---------------------------------------------------------------- invites

    def create_invite(
        self,
        created_by_user_id: str | None = None,
        max_uses: int = 1,
        expires_at: datetime | None = None,
    ) -> InviteCode:
        """Create an invite with a fresh URL-safe code (retries on the astronomically rare collision)."""
        for _ in range(5):
            code = secrets.token_urlsafe(24)[:32]
            with self._session_factory() as session:
                if session.get(InviteCode, code) is None:
                    invite = InviteCode(
                        code=code,
                        created_by_user_id=created_by_user_id,
                        max_uses=max_uses,
                        expires_at=expires_at,
                    )
                    session.add(invite)
                    session.commit()
                    return invite
        raise RuntimeError("Could not generate a unique invite code.")

    def list_invites(self) -> list[InviteCode]:
        with self._session_factory() as session:
            stmt = select(InviteCode).order_by(InviteCode.created_at.asc())
            return list(session.execute(stmt).scalars().all())

    def consume_invite(self, code: str) -> bool:
        """Validate and atomically redeem an invite; ``False`` when missing, exhausted, or expired."""
        now = utcnow()
        with self._session_factory() as session:
            invite = session.get(InviteCode, code)
            if invite is None:
                return False
            if invite.uses_count >= invite.max_uses:
                return False
            if invite.expires_at is not None and _ensure_utc(invite.expires_at) <= now:
                return False
            result = session.execute(
                update(InviteCode)
                .where(InviteCode.code == code, InviteCode.uses_count < InviteCode.max_uses)
                .values(uses_count=InviteCode.uses_count + 1)
            )
            session.commit()
            return result.rowcount > 0

    # ------------------------------------------------------------- settings

    def get_or_create_settings(self, user_id: str) -> UserSettings:
        with self._session_factory() as session:
            settings = session.get(UserSettings, user_id)
            if settings is None:
                settings = UserSettings(user_id=user_id)
                session.add(settings)
                session.commit()
            return settings

    def update_settings(self, user_id: str, **fields: Any) -> UserSettings:
        """Update any subset of editable settings columns; unknown keys are rejected."""
        unknown = set(fields) - _UPDATABLE_SETTINGS_FIELDS
        if unknown:
            raise ValueError(f"Unknown settings fields: {sorted(unknown)}")
        with self._session_factory() as session:
            settings = session.get(UserSettings, user_id)
            if settings is None:
                settings = UserSettings(user_id=user_id)
                session.add(settings)
            for key, value in fields.items():
                setattr(settings, key, value)
            settings.updated_at = utcnow()
            session.commit()
            return settings

    # ----------------------------------------------------------- chart lists

    def list_chartlists(self, user_id: str) -> list[UserChartList]:
        with self._session_factory() as session:
            stmt = (
                select(UserChartList)
                .where(UserChartList.user_id == user_id)
                .order_by(UserChartList.name.asc())
            )
            return list(session.execute(stmt).scalars().all())

    def ensure_default_chartlist(
        self,
        user_id: str,
        default_symbols: list[str],
        name: str = DEFAULT_CHARTLIST_NAME,
    ) -> UserChartList:
        """Create the user's default ChartList only when it does not exist yet."""
        with self._session_factory() as session:
            stmt = select(UserChartList).where(
                UserChartList.user_id == user_id, UserChartList.name == name
            )
            existing = session.execute(stmt).scalar_one_or_none()
            if existing is not None:
                return existing
        return self.save_chartlist(user_id, name, default_symbols)

    def save_chartlist(
        self,
        user_id: str,
        name: str,
        symbols: list[str],
        description: str = "",
    ) -> UserChartList:
        """Insert-or-update a ChartList; symbols are normalized (uppercase, deduped, order-preserved)."""
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("ChartList name must not be empty.")
        norm_symbols = _normalize_symbols(symbols)
        with self._session_factory() as session:
            stmt = select(UserChartList).where(
                UserChartList.user_id == user_id, UserChartList.name == clean_name
            )
            chartlist = session.execute(stmt).scalar_one_or_none()
            if chartlist is None:
                chartlist = UserChartList(user_id=user_id, name=clean_name)
                session.add(chartlist)
            chartlist.description = description
            chartlist.symbols = norm_symbols
            chartlist.updated_at = utcnow()
            session.commit()
            return chartlist

    def delete_chartlist(self, user_id: str, name: str) -> bool:
        with self._session_factory() as session:
            result = session.execute(
                delete(UserChartList).where(
                    UserChartList.user_id == user_id, UserChartList.name == name
                )
            )
            session.commit()
            return result.rowcount > 0

    # -------------------------------------------------------------- reports

    def save_report(
        self,
        user_id: str,
        report_date: str,
        chartlist_name: str,
        provider_used: str,
        markdown: str,
        html: str = "",
        payload: dict | None = None,
    ) -> UserReport:
        with self._session_factory() as session:
            report = UserReport(
                user_id=user_id,
                report_date=report_date,
                chartlist_name=chartlist_name,
                provider_used=provider_used,
                markdown=markdown,
                html=html,
                payload=payload if payload is not None else {},
            )
            session.add(report)
            session.commit()
            return report

    def list_reports(self, user_id: str) -> list[UserReport]:
        with self._session_factory() as session:
            stmt = (
                select(UserReport)
                .where(UserReport.user_id == user_id)
                .order_by(UserReport.report_date.desc(), UserReport.created_at.desc())
            )
            return list(session.execute(stmt).scalars().all())

    def get_report(self, user_id: str, report_id: str) -> UserReport | None:
        """Fetch one report; ``None`` when missing OR when it belongs to another user."""
        with self._session_factory() as session:
            stmt = select(UserReport).where(
                UserReport.id == report_id, UserReport.user_id == user_id
            )
            return session.execute(stmt).scalar_one_or_none()

    # ----------------------------------------------------- email subscriptions

    def list_subscriptions(self, user_id: str) -> list[EmailSubscription]:
        with self._session_factory() as session:
            stmt = (
                select(EmailSubscription)
                .where(EmailSubscription.user_id == user_id)
                .order_by(EmailSubscription.chartlist_name.asc())
            )
            return list(session.execute(stmt).scalars().all())

    def upsert_subscription(
        self,
        user_id: str,
        recipient_email: str,
        chartlist_name: str = DEFAULT_CHARTLIST_NAME,
        enabled: bool = True,
        llm_mode: str = "template",
        schedule_time: str = "07:00",
    ) -> EmailSubscription:
        """Insert or update the user's subscription for *chartlist_name* (keyed on user + list)."""
        with self._session_factory() as session:
            stmt = select(EmailSubscription).where(
                EmailSubscription.user_id == user_id,
                EmailSubscription.chartlist_name == chartlist_name,
            )
            sub = session.execute(stmt).scalar_one_or_none()
            if sub is None:
                sub = EmailSubscription(
                    user_id=user_id,
                    chartlist_name=chartlist_name,
                    recipient_email=self._normalize_email(recipient_email),
                    unsubscribe_token=secrets.token_urlsafe(32)[:48],
                )
                session.add(sub)
            sub.recipient_email = self._normalize_email(recipient_email)
            sub.enabled = enabled
            sub.llm_mode = llm_mode
            sub.schedule_time = schedule_time
            session.commit()
            return sub

    def delete_subscription(self, user_id: str, sub_id: str) -> bool:
        with self._session_factory() as session:
            result = session.execute(
                delete(EmailSubscription).where(
                    EmailSubscription.id == sub_id, EmailSubscription.user_id == user_id
                )
            )
            session.commit()
            return result.rowcount > 0

    def disable_by_unsubscribe_token(self, token: str) -> bool:
        """1-click unsubscribe from a mail link; ``False`` for bogus or already-disabled tokens."""
        with self._session_factory() as session:
            stmt = select(EmailSubscription).where(EmailSubscription.unsubscribe_token == token)
            sub = session.execute(stmt).scalar_one_or_none()
            if sub is None or not sub.enabled:
                return False
            sub.enabled = False
            session.commit()
            return True

    def list_active_subscriptions(self) -> list[EmailSubscription]:
        """All enabled subscriptions across users (for the scheduled email job)."""
        with self._session_factory() as session:
            stmt = select(EmailSubscription).where(EmailSubscription.enabled.is_(True))
            return list(session.execute(stmt).scalars().all())

    # --------------------------------------------------- encrypted vault (Chunk 21)

    def get_encrypted_vault(self, user_id: str) -> UserEncryptedVault | None:
        """Fetch the caller's opaque ciphertext blob; ``None`` when no backup exists."""
        with self._session_factory() as session:
            return session.get(UserEncryptedVault, user_id)

    def upsert_encrypted_vault(
        self,
        user_id: str,
        *,
        version: int,
        kdf_iterations: int,
        salt_b64: str,
        iv_b64: str,
        ciphertext_b64: str,
    ) -> UserEncryptedVault:
        """Insert-or-replace the user's single vault row (one blob per user)."""
        with self._session_factory() as session:
            vault = session.get(UserEncryptedVault, user_id)
            if vault is None:
                vault = UserEncryptedVault(user_id=user_id)
                session.add(vault)
            vault.version = version
            vault.kdf_iterations = kdf_iterations
            vault.salt_b64 = salt_b64
            vault.iv_b64 = iv_b64
            vault.ciphertext_b64 = ciphertext_b64
            vault.updated_at = utcnow()
            session.commit()
            return vault

    def delete_encrypted_vault(self, user_id: str) -> bool:
        with self._session_factory() as session:
            result = session.execute(
                delete(UserEncryptedVault).where(UserEncryptedVault.user_id == user_id)
            )
            session.commit()
            return result.rowcount > 0