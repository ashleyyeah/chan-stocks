"""Database layer: ORM models, engine/session factories, and the tenant-scoped repository."""

from chan_stocks.db.engine import create_db_engine, create_session_factory, init_db
from chan_stocks.db.models import (
    JSONBVariant,
    Base,
    EmailSubscription,
    InviteCode,
    User,
    UserChartList,
    UserEncryptedVault,
    UserReport,
    UserSession,
    UserSettings,
)
from chan_stocks.db.repository import AppRepository

__all__ = [
    "AppRepository",
    "Base",
    "EmailSubscription",
    "InviteCode",
    "JSONBVariant",
    "User",
    "UserChartList",
    "UserEncryptedVault",
    "UserReport",
    "UserSession",
    "UserSettings",
    "create_db_engine",
    "create_session_factory",
    "init_db",
]