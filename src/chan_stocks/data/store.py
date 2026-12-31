"""SQLite market data cache, W-FRI weekly resampling, and in-memory live bar overlay."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from chan_stocks.data.base import (
    LiveBar,
    MarketDataProvider,
    OHLCV_COLUMNS,
    StoredTimeframe,
    normalize_ohlcv_df,
)


def resample_daily_to_weekly(daily_df: pd.DataFrame) -> pd.DataFrame:
    """Resample 1Day bars to 1Week using pandas.resample('W-FRI') for guaranteed sync."""
    if daily_df is None or daily_df.empty:
        return normalize_ohlcv_df(pd.DataFrame())

    df = normalize_ohlcv_df(daily_df)
    weekly = (
        df.resample("W-FRI")
        .agg(
            {
                "open": "first",
                "high": "max",
                "low": "min",
                "close": "last",
                "volume": "sum",
            }
        )
        .dropna(subset=["open", "high", "low", "close"])
    )
    weekly.index.name = "timestamp"
    return weekly


def resample_daily_to_monthly(daily_df: pd.DataFrame) -> pd.DataFrame:
    """Resample 1Day bars to 1Month using pandas.resample('ME') (month-end)."""
    if daily_df is None or daily_df.empty:
        return normalize_ohlcv_df(pd.DataFrame())

    df = normalize_ohlcv_df(daily_df)
    monthly = (
        df.resample("ME")
        .agg(
            {
                "open": "first",
                "high": "max",
                "low": "min",
                "close": "last",
                "volume": "sum",
            }
        )
        .dropna(subset=["open", "high", "low", "close"])
    )
    monthly.index.name = "timestamp"
    return monthly


def resample_hourly_to_2hour(hourly_df: pd.DataFrame) -> pd.DataFrame:
    """Resample 1Hour bars to 2Hour using pandas.resample('2h')."""
    if hourly_df is None or hourly_df.empty:
        return normalize_ohlcv_df(pd.DataFrame())

    df = normalize_ohlcv_df(hourly_df)
    two_hour = (
        df.resample("2h")
        .agg(
            {
                "open": "first",
                "high": "max",
                "low": "min",
                "close": "last",
                "volume": "sum",
            }
        )
        .dropna(subset=["open", "high", "low", "close"])
    )
    two_hour.index.name = "timestamp"
    return two_hour


def append_live_bar_in_memory(
    daily_df: pd.DataFrame,
    live_bar: LiveBar | None,
) -> tuple[pd.DataFrame, bool]:
    """Append or merge today's unfinished bar strictly in memory (never mutates SQLite).

    If the live bar falls on a newer calendar date (UTC/trading date) than the last stored
    bar, appends it as the latest unfinished row. If it matches the last bar's date,
    updates the in-memory copy only when the live timestamp is newer.
    """
    base = normalize_ohlcv_df(daily_df)
    if live_bar is None:
        return base, False

    live_ts = (
        live_bar.timestamp.tz_convert("UTC")
        if live_bar.timestamp.tzinfo is not None
        else live_bar.timestamp.tz_localize("UTC")
    )
    live_row = pd.DataFrame(
        [
            {
                "open": live_bar.open,
                "high": live_bar.high,
                "low": live_bar.low,
                "close": live_bar.close,
                "volume": live_bar.volume,
            }
        ],
        index=pd.DatetimeIndex([live_ts], tz="UTC", name="timestamp"),
    )

    if base.empty:
        return live_row, True

    last_ts = base.index[-1]
    if live_ts.date() < last_ts.date():
        return base, False

    if live_ts.date() == last_ts.date():
        # Update only the in-memory copy of today's bar if it was already present.
        out = base.copy()
        out.iloc[-1] = [
            live_bar.open,
            max(float(out["high"].iloc[-1]), live_bar.high),
            min(float(out["low"].iloc[-1]), live_bar.low),
            live_bar.close,
            max(float(out["volume"].iloc[-1]), live_bar.volume),
        ]
        return out, True

    out = pd.concat([base, live_row]).sort_index()
    out.index.name = "timestamp"
    return out, True


class MarketDataStore:
    """SQLite-backed cache for raw 1Day and 1Hour OHLCV bars."""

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
                CREATE TABLE IF NOT EXISTS ohlcv_bars (
                    symbol TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    open REAL NOT NULL,
                    high REAL NOT NULL,
                    low REAL NOT NULL,
                    close REAL NOT NULL,
                    volume REAL NOT NULL,
                    PRIMARY KEY (symbol, timeframe, timestamp)
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_ohlcv_lookup
                ON ohlcv_bars (symbol, timeframe, timestamp)
                """
            )

    def upsert_bars(
        self,
        symbol: str,
        timeframe: StoredTimeframe,
        df: pd.DataFrame,
    ) -> int:
        """Persist completed OHLCV bars into SQLite."""
        norm = normalize_ohlcv_df(df)
        if norm.empty:
            return 0

        sym = symbol.upper()
        records = [
            (
                sym,
                timeframe,
                ts.isoformat(),
                float(row["open"]),
                float(row["high"]),
                float(row["low"]),
                float(row["close"]),
                float(row["volume"]),
            )
            for ts, row in norm.iterrows()
        ]
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO ohlcv_bars (
                    symbol, timeframe, timestamp, open, high, low, close, volume
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol, timeframe, timestamp) DO UPDATE SET
                    open = excluded.open,
                    high = excluded.high,
                    low = excluded.low,
                    close = excluded.close,
                    volume = excluded.volume
                """,
                records,
            )
        return len(records)

    def load_bars(
        self,
        symbol: str,
        timeframe: StoredTimeframe,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> pd.DataFrame:
        """Load cached bars from SQLite."""
        query = (
            "SELECT timestamp, open, high, low, close, volume "
            "FROM ohlcv_bars WHERE symbol = ? AND timeframe = ?"
        )
        params: list[str] = [symbol.upper(), timeframe]
        if start is not None:
            start_utc = start.astimezone(timezone.utc) if start.tzinfo else start.replace(tzinfo=timezone.utc)
            query += " AND timestamp >= ?"
            params.append(start_utc.isoformat())
        if end is not None:
            end_utc = end.astimezone(timezone.utc) if end.tzinfo else end.replace(tzinfo=timezone.utc)
            query += " AND timestamp <= ?"
            params.append(end_utc.isoformat())
        query += " ORDER BY timestamp ASC"

        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()

        if not rows:
            return normalize_ohlcv_df(pd.DataFrame())

        df = pd.DataFrame(rows, columns=["timestamp", *OHLCV_COLUMNS])
        df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
        df = df.set_index("timestamp")
        return normalize_ohlcv_df(df)

    def get_latest_timestamp(
        self,
        symbol: str,
        timeframe: StoredTimeframe,
    ) -> pd.Timestamp | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT MAX(timestamp) FROM ohlcv_bars WHERE symbol = ? AND timeframe = ?",
                (symbol.upper(), timeframe),
            ).fetchone()
        if not row or not row[0]:
            return None
        return pd.Timestamp(row[0], tz="UTC") if pd.Timestamp(row[0]).tzinfo is None else pd.Timestamp(row[0]).tz_convert("UTC")

    def get_earliest_timestamp(
        self,
        symbol: str,
        timeframe: StoredTimeframe,
    ) -> pd.Timestamp | None:
        """Return the oldest cached bar timestamp (UTC), or None when no bars exist."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT MIN(timestamp) FROM ohlcv_bars WHERE symbol = ? AND timeframe = ?",
                (symbol.upper(), timeframe),
            ).fetchone()
        if not row or not row[0]:
            return None
        return pd.Timestamp(row[0], tz="UTC") if pd.Timestamp(row[0]).tzinfo is None else pd.Timestamp(row[0]).tz_convert("UTC")

    def backfill_older_bars(
        self,
        symbol: str,
        timeframe: StoredTimeframe,
        provider: MarketDataProvider,
        before_ts: pd.Timestamp,
        years: int = 8,
        hourly_days: int = 60,
    ) -> int:
        """Fetch and persist bars strictly older than `before_ts` from the provider.

        Returns the number of bars upserted (0 when the provider has no older data).
        """
        before_utc = (
            before_ts.tz_convert("UTC")
            if before_ts.tzinfo is not None
            else before_ts.tz_localize("UTC")
        )
        if timeframe == "1Day":
            start = (before_utc - timedelta(days=years * 366)).to_pydatetime()
        else:  # "1Hour"
            start = (before_utc - timedelta(days=hourly_days)).to_pydatetime()

        fetched = provider.fetch_bars(
            symbol, timeframe, start=start, end=before_utc.to_pydatetime()
        )
        if not fetched.empty:
            fetched = fetched[fetched.index < before_utc]
        if fetched.empty:
            return 0
        return self.upsert_bars(symbol, timeframe, fetched)

    def sync_symbol(
        self,
        symbol: str,
        provider: MarketDataProvider,
        daily_history_years: int = 8,
        hourly_history_days: int = 60,
        now: datetime | None = None,
    ) -> dict[str, int]:
        """Incrementally sync completed 1Day and 1Hour bars into SQLite.

        Never persists the current unfinished trading day as a finalized 1Day bar.
        """
        now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        # Cutoff at start of today (UTC) so completed daily closes are stored cleanly
        completed_day_cutoff = datetime(now_utc.year, now_utc.month, now_utc.day, tzinfo=timezone.utc)

        counts: dict[str, int] = {"1Day": 0, "1Hour": 0}

        # 1Day sync
        latest_daily = self.get_latest_timestamp(symbol, "1Day")
        if latest_daily is None:
            daily_start = now_utc - timedelta(days=daily_history_years * 366)
        else:
            daily_start = (latest_daily - timedelta(days=5)).to_pydatetime()

        daily_df = provider.fetch_bars(symbol, "1Day", start=daily_start, end=completed_day_cutoff)
        if not daily_df.empty:
            daily_df = daily_df[daily_df.index < pd.Timestamp(completed_day_cutoff)]
            counts["1Day"] = self.upsert_bars(symbol, "1Day", daily_df)

        # 1Hour sync
        latest_hourly = self.get_latest_timestamp(symbol, "1Hour")
        if latest_hourly is None:
            hourly_start = now_utc - timedelta(days=hourly_history_days)
        else:
            hourly_start = (latest_hourly - timedelta(days=2)).to_pydatetime()

        hourly_df = provider.fetch_bars(symbol, "1Hour", start=hourly_start, end=now_utc)
        if not hourly_df.empty:
            counts["1Hour"] = self.upsert_bars(symbol, "1Hour", hourly_df)

        return counts
