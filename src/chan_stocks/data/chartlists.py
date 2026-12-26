"""StockCharts-style ChartLists persisted in SQLite alongside the market data cache."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel, Field


class ChartList(BaseModel):
    """A named collection of symbols, mirroring StockCharts ChartLists."""

    name: str
    description: str = ""
    symbols: list[str] = Field(default_factory=list)
    updated_at: str = ""


def _normalize_symbols(symbols: list[str]) -> list[str]:
    """Uppercase, strip, drop empties, and dedupe while preserving order."""
    seen: set[str] = set()
    out: list[str] = []
    for raw in symbols:
        sym = str(raw).strip().upper()
        if not sym or sym in seen:
            continue
        seen.add(sym)
        out.append(sym)
    return out


class ChartListStore:
    """SQLite-backed store for named ChartLists (name -> symbols)."""

    def __init__(self, db_path: Path | str = "data/market_data.db") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path)

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS chartlists (
                    name TEXT PRIMARY KEY,
                    description TEXT NOT NULL DEFAULT '',
                    symbols_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )

    @staticmethod
    def _row_to_chartlist(row: tuple) -> ChartList:
        name, description, symbols_json, updated_at = row
        try:
            symbols = json.loads(symbols_json)
        except (json.JSONDecodeError, TypeError):
            symbols = []
        if not isinstance(symbols, list):
            symbols = []
        return ChartList(
            name=name,
            description=description or "",
            symbols=[str(s) for s in symbols],
            updated_at=updated_at or "",
        )

    def list_chartlists(self) -> list[ChartList]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT name, description, symbols_json, updated_at "
                "FROM chartlists ORDER BY name ASC"
            ).fetchall()
        return [self._row_to_chartlist(row) for row in rows]

    def get_chartlist(self, name: str) -> ChartList | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT name, description, symbols_json, updated_at "
                "FROM chartlists WHERE name = ?",
                (name,),
            ).fetchone()
        if row is None:
            return None
        return self._row_to_chartlist(row)

    def save_chartlist(
        self,
        name: str,
        symbols: list[str],
        description: str = "",
    ) -> ChartList:
        """Insert or replace a ChartList; symbols are normalized (uppercase, unique, order-preserved)."""
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("ChartList name must not be empty.")
        norm_symbols = _normalize_symbols(symbols)
        updated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO chartlists (name, description, symbols_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    description = excluded.description,
                    symbols_json = excluded.symbols_json,
                    updated_at = excluded.updated_at
                """,
                (clean_name, description, json.dumps(norm_symbols), updated_at),
            )
        return ChartList(
            name=clean_name,
            description=description,
            symbols=norm_symbols,
            updated_at=updated_at,
        )

    def delete_chartlist(self, name: str) -> bool:
        """Delete a ChartList by name; returns True when a row was removed."""
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM chartlists WHERE name = ?", (name,))
        return cur.rowcount > 0

    def ensure_default_chartlist(
        self,
        default_symbols: list[str],
        name: str = "Default Watchlist",
    ) -> ChartList:
        """Create the default ChartList only when the table is still empty."""
        with self._connect() as conn:
            count = conn.execute("SELECT COUNT(*) FROM chartlists").fetchone()[0]
        if count == 0:
            return self.save_chartlist(
                name,
                default_symbols,
                description="Auto-created from the configured watchlist.",
            )
        existing = self.get_chartlist(name)
        if existing is not None:
            return existing
        return self.list_chartlists()[0]