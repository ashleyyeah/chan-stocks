"""Tests for SQLite MarketDataStore, W-FRI resampling, and in-memory live bar overlay."""

from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd

from chan_stocks.data.base import LiveBar
from chan_stocks.data.store import (
    MarketDataStore,
    append_live_bar_in_memory,
    resample_daily_to_weekly,
)
from tests.conftest import FakeMarketDataProvider, make_ohlcv_from_closes


def test_sqlite_upsert_load_roundtrip(tmp_path) -> None:
    store = MarketDataStore(tmp_path / "market_data.db")
    daily = make_ohlcv_from_closes([100, 102, 101, 105, 107], start="2024-01-02")

    inserted = store.upsert_bars("spy", "1Day", daily)
    assert inserted == 5

    # Idempotent upsert with updated last close
    updated = daily.copy()
    updated.iloc[-1, updated.columns.get_loc("close")] = 108.5
    store.upsert_bars("SPY", "1Day", updated)

    loaded = store.load_bars("SPY", "1Day")
    assert len(loaded) == 5
    assert float(loaded["close"].iloc[-1]) == 108.5
    assert store.get_latest_timestamp("SPY", "1Day") == daily.index[-1]


def test_resample_daily_to_weekly_w_fri() -> None:
    # Mon Jan 1 -> Fri Jan 5 (5 business days in one W-FRI bucket)
    daily = make_ohlcv_from_closes([100, 104, 98, 106, 103], start="2024-01-01")
    weekly = resample_daily_to_weekly(daily)

    assert len(weekly) == 1
    assert weekly.index[0].weekday() == 4  # Friday
    assert float(weekly["open"].iloc[0]) == float(daily["open"].iloc[0])
    assert float(weekly["high"].iloc[0]) == float(daily["high"].max())
    assert float(weekly["low"].iloc[0]) == float(daily["low"].min())
    assert float(weekly["close"].iloc[0]) == float(daily["close"].iloc[-1])
    assert float(weekly["volume"].iloc[0]) == float(daily["volume"].sum())


def test_append_live_bar_in_memory_does_not_overwrite_sqlite(tmp_path) -> None:
    store = MarketDataStore(tmp_path / "market_data.db")
    daily = make_ohlcv_from_closes([100, 101, 102], start="2024-05-01")
    store.upsert_bars("MSFT", "1Day", daily)

    loaded = store.load_bars("MSFT", "1Day")
    live = LiveBar(
        timestamp=pd.Timestamp("2024-05-06T15:30:00Z"),
        open=102.5,
        high=104.0,
        low=102.0,
        close=103.5,
        volume=500_000.0,
    )
    merged, appended = append_live_bar_in_memory(loaded, live)

    assert appended is True
    assert len(merged) == 4
    assert float(merged["close"].iloc[-1]) == 103.5

    # SQLite must remain untouched with only the 3 completed historical bars
    reloaded = store.load_bars("MSFT", "1Day")
    assert len(reloaded) == 3
    assert float(reloaded["close"].iloc[-1]) == 102.0


def test_sync_symbol_excludes_unfinished_today_bar(tmp_path) -> None:
    store = MarketDataStore(tmp_path / "market_data.db")
    daily = make_ohlcv_from_closes([100, 101, 102, 103, 104], start="2025-01-06")
    provider = FakeMarketDataProvider({"SPY": daily})

    # Sync with 'now' on 2025-01-10 -> only bars strictly before 2025-01-10T00:00Z stored
    counts = store.sync_symbol(
        "SPY",
        provider,
        daily_history_years=5,
        hourly_history_days=10,
        now=datetime(2025, 1, 10, 14, 0, tzinfo=timezone.utc),
    )
    assert counts["1Day"] == 4
    loaded = store.load_bars("SPY", "1Day")
    assert len(loaded) == 4
    assert loaded.index[-1] < pd.Timestamp("2025-01-10T00:00:00Z")
