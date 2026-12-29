"""Offline API tests for the FastAPI backend (no network, no LLM)."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from chan_stocks.api.server import _last_completed_weekday, create_app
from chan_stocks.config import AppConfig, EnvSettings
from chan_stocks.data import MarketDataStore
from tests.conftest import FakeMarketDataProvider, make_oscillating_series


def _make_client(tmp_path: Path) -> TestClient:
    """Build an offline app backed by a tmp SQLite store seeded with synthetic bars."""
    spy_df = make_oscillating_series(n_bars=1200)
    msft_df = make_oscillating_series(n_bars=1200, base_price=320.0, amplitude=40.0)

    db_path = tmp_path / "market_data.db"
    store = MarketDataStore(db_path)
    store.upsert_bars("SPY", "1Day", spy_df)
    store.upsert_bars("MSFT", "1Day", msft_df)

    provider = FakeMarketDataProvider({"SPY": spy_df, "MSFT": msft_df})

    config = AppConfig()
    config.data.db_path = db_path
    config.reporting.output_dir = tmp_path / "reports"

    env = EnvSettings(llm_provider="template", data_provider="yfinance")

    app = create_app(config=config, env=env, store=store, provider=provider)
    return TestClient(app)


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    return _make_client(tmp_path)


def test_ondemand_sync_for_new_ticker(tmp_path: Path) -> None:
    """A brand-new ticker not yet cached in SQLite is synced on demand (no 404)."""
    spy_df = make_oscillating_series(n_bars=1200)
    nvda_df = make_oscillating_series(
        n_bars=800, base_price=90.0, amplitude=12.0
    )

    db_path = tmp_path / "market_data.db"
    store = MarketDataStore(db_path)
    # Seed SQLite with SPY only; NVDA exists solely in the provider.
    store.upsert_bars("SPY", "1Day", spy_df)
    assert store.load_bars("NVDA", "1Day").empty

    provider = FakeMarketDataProvider({"SPY": spy_df, "NVDA": nvda_df})

    config = AppConfig()
    config.data.db_path = db_path
    config.reporting.output_dir = tmp_path / "reports"
    env = EnvSettings(llm_provider="template", data_provider="yfinance")

    app = create_app(config=config, env=env, store=store, provider=provider)
    client = TestClient(app)

    # GET endpoints must auto-sync NVDA on first access instead of returning 404.
    ohlcv = client.get("/api/ohlcv/NVDA", params={"limit": 50})
    assert ohlcv.status_code == 200
    obody = ohlcv.json()
    assert obody["symbol"] == "NVDA"
    assert len(obody["bars"]) == 50

    ind = client.get("/api/indicators/NVDA", params={"limit": 252})
    assert ind.status_code == 200
    assert ind.json()["symbol"] == "NVDA"
    assert len(ind.json()["series"]) > 0

    chan = client.get("/api/chan/NVDA")
    assert chan.status_code == 200
    assert chan.json()["symbol"] == "NVDA"

    # SQLite is now populated with NVDA daily bars.
    cached = store.load_bars("NVDA", "1Day")
    assert not cached.empty

    # Explicit force-sync endpoint works and reports bar counts.
    sync_resp = client.post("/api/sync/NVDA")
    assert sync_resp.status_code == 200
    sbody = sync_resp.json()
    assert sbody["symbol"] == "NVDA"
    assert sbody["daily_bars"] > 0
    assert sbody["hourly_bars"] == len(store.load_bars("NVDA", "1Hour"))

    # Unknown ticker with no provider data still 404s.
    assert client.get("/api/ohlcv/ZZZZ").status_code == 404
    assert client.get("/api/chan/ZZZZ").status_code == 404
    assert client.post("/api/sync/ZZZZ").status_code == 404


def test_health_and_ohlcv_endpoints(client: TestClient) -> None:
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok", "version": "0.1.0"}

    daily = client.get("/api/ohlcv/SPY", params={"timeframe": "1Day", "limit": 10})
    assert daily.status_code == 200
    body = daily.json()
    assert body["symbol"] == "SPY"
    assert body["timeframe"] == "1Day"
    assert body["has_live_bar"] is False
    assert len(body["bars"]) == 10
    first_bar = body["bars"][0]
    assert set(first_bar) == {"time", "open", "high", "low", "close", "volume"}
    assert isinstance(first_bar["time"], str) and len(first_bar["time"]) == 10

    daily_full = client.get("/api/ohlcv/SPY", params={"timeframe": "1Day"})
    assert daily_full.status_code == 200

    weekly = client.get("/api/ohlcv/SPY", params={"timeframe": "1Week"})
    assert weekly.status_code == 200
    wbody = weekly.json()
    assert wbody["timeframe"] == "1Week"
    assert 0 < len(wbody["bars"]) < len(daily_full.json()["bars"])
    assert isinstance(wbody["bars"][-1]["time"], str)

    missing = client.get("/api/ohlcv/ZZZZ")
    assert missing.status_code == 404


def test_indicators_and_chan_endpoints(client: TestClient) -> None:
    ind = client.get("/api/indicators/SPY", params={"timeframe": "1Day", "limit": 252, "bins": 24})
    assert ind.status_code == 200
    ibody = ind.json()
    assert ibody["symbol"] == "SPY"

    snapshot = ibody["snapshot"]
    for key in (
        "timestamp",
        "close",
        "ema_21",
        "sma_50",
        "sma_120",
        "sma_200",
        "rsi_14",
        "cci_20",
        "pmo",
        "macd",
        "macd_signal",
        "macd_hist",
        "slow_stoch_k",
        "stoch_rsi_14",
        "volume_profile",
    ):
        assert key in snapshot
    assert snapshot["volume_profile"] is not None
    assert len(snapshot["volume_profile"]["bins"]) == 24

    series = ibody["series"]
    assert 0 < len(series) <= 252
    for field in (
        "time",
        "ema_21",
        "sma_50",
        "sma_120",
        "sma_200",
        "rsi_14",
        "cci_20",
        "pmo",
        "pmo_signal",
        "pmo_diff",
        "slow_stoch_k",
        "slow_stoch_d",
        "stoch_rsi_14",
        "macd",
        "macd_signal",
        "macd_hist",
    ):
        assert field in series[-1]
    assert series[-1]["ema_21"] is not None

    chan = client.get("/api/chan/SPY")
    assert chan.status_code == 200
    cbody = chan.json()
    assert cbody["symbol"] == "SPY"
    assert "weekly_chan" in cbody and "daily_chan" in cbody
    assert cbody["weekly_chan"]["timeframe"] == "1Week"
    assert cbody["daily_chan"]["timeframe"] == "1Day"
    assert "directive" in cbody
    assert cbody["directive"]["radar_status"] in (
        "Actionable Signal",
        "Watchpoint Test",
        "No Signal",
    )

    missing = client.get("/api/chan/ZZZZ")
    assert missing.status_code == 404


def test_report_endpoint_offline(client: TestClient, tmp_path: Path) -> None:
    resp = client.post(
        "/api/report",
        json={"sync": False, "llm_provider": "template", "generate_charts_for": "none"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["provider_used"] == "template"
    assert body["markdown"].strip()
    assert Path(body["report_path"]).exists()
    assert Path(body["html_path"]).exists()
    assert Path(body["json_path"]).exists()

    payload = body["payload"]
    assert payload["strategy_mode"] == "strategy_b"
    symbols = {t["symbol"] for t in payload["tickers"]}
    assert symbols == {"SPY", "MSFT"}
    for ticker in payload["tickers"]:
        assert "daily_chan" in ticker and "directive" in ticker


# ---------- staleness-based auto refresh ----------


def _daily_df_ending_on(end: pd.Timestamp, n_bars: int = 300) -> pd.DataFrame:
    """Synthetic daily bars whose most recent timestamp is exactly `end` (UTC)."""
    df = make_oscillating_series(n_bars=n_bars)
    shift = end.normalize() - df.index[-1].normalize()
    out = df.copy()
    out.index = out.index + shift
    return out


def _stale_daily_df(days_old: int = 5, n_bars: int = 300) -> pd.DataFrame:
    """Daily bars ending `days_old` calendar days ago.

    The last completed weekday is at most 3 days before today, so a series
    ending >=4 days ago is stale on every possible test-run day.
    """
    end = pd.Timestamp.now(tz="UTC").normalize() - pd.Timedelta(days=days_old)
    return _daily_df_ending_on(end, n_bars=n_bars)


def _fresh_daily_df(n_bars: int = 300) -> pd.DataFrame:
    """Daily bars ending today — never stale regardless of the run day."""
    end = pd.Timestamp.now(tz="UTC").normalize()
    return _daily_df_ending_on(end, n_bars=n_bars)


def _spy_syncs(store: MarketDataStore) -> list[str]:
    """Wrap store.sync_symbol to log each call's symbol; returns the shared log."""
    calls: list[str] = []
    original = store.sync_symbol

    def _spy(symbol: str, *args: object, **kwargs: object) -> object:
        calls.append(str(symbol).upper())
        return original(symbol, *args, **kwargs)  # type: ignore[arg-type]

    store.sync_symbol = _spy  # type: ignore[method-assign]
    return calls


def _make_spy_client(
    tmp_path: Path, daily_by_symbol: dict[str, pd.DataFrame]
) -> tuple[TestClient, MarketDataStore]:
    db_path = tmp_path / "market_data.db"
    store = MarketDataStore(db_path)
    provider = FakeMarketDataProvider(daily_by_symbol)
    config = AppConfig()
    config.data.db_path = db_path
    config.reporting.output_dir = tmp_path / "reports"
    env = EnvSettings(llm_provider="template", data_provider="yfinance")
    app = create_app(config=config, env=env, store=store, provider=provider)
    return TestClient(app), store


@pytest.mark.parametrize(
    ("weekday", "expected_offset"),
    [(0, 3), (1, 1), (2, 1), (3, 1), (4, 1), (5, 1), (6, 2)],
)
def test_last_completed_weekday(weekday: int, expected_offset: int) -> None:
    """Mon->Fri(-3), Sun->Fri(-2), Sat->Fri(-1), Tue-Fri->yesterday."""
    # 2024-01-01 was a Monday, so this anchors each weekday deterministically.
    ref = date(2024, 1, 1) + timedelta(days=weekday)
    assert _last_completed_weekday(ref) == ref - timedelta(days=expected_offset)


def test_stale_cache_auto_syncs_once_then_respects_cooldown(tmp_path: Path) -> None:
    """Stale cached 1Day bars trigger a sync on GET; the cooldown blocks a re-sync."""
    stale_df = _stale_daily_df(days_old=5)
    client, store = _make_spy_client(tmp_path, {"SPY": stale_df})
    store.upsert_bars("SPY", "1Day", stale_df)
    sync_calls = _spy_syncs(store)

    # First GET: cache is stale -> automatic sync fires.
    first = client.get("/api/ohlcv/SPY", params={"limit": 10})
    assert first.status_code == 200
    assert len(first.json()["bars"]) == 10
    assert sync_calls == ["SPY"]

    # Immediate second GET: still stale, but within the cooldown window -> no re-sync.
    second = client.get("/api/ohlcv/SPY", params={"limit": 10})
    assert second.status_code == 200
    assert sync_calls == ["SPY"]

    # Third request on another endpoint stays cached as well (shared per-symbol cooldown).
    third = client.get("/api/indicators/SPY", params={"limit": 50})
    assert third.status_code == 200
    assert sync_calls == ["SPY"]


def test_fresh_cache_does_not_trigger_sync(tmp_path: Path) -> None:
    """Up-to-date cached 1Day bars (>= last completed weekday) never sync."""
    fresh_df = _fresh_daily_df()
    client, store = _make_spy_client(tmp_path, {"SPY": fresh_df})
    store.upsert_bars("SPY", "1Day", fresh_df)
    sync_calls = _spy_syncs(store)

    resp = client.get("/api/ohlcv/SPY", params={"limit": 10})
    assert resp.status_code == 200
    assert len(resp.json()["bars"]) == 10
    assert sync_calls == []

    # Repeated requests stay quiet too.
    assert client.get("/api/ohlcv/SPY", params={"limit": 10}).status_code == 200
    assert sync_calls == []


def test_force_sync_endpoint_bypasses_cooldown(tmp_path: Path) -> None:
    """POST /api/sync/{sym} forces a sync even inside the cooldown window."""
    stale_df = _stale_daily_df(days_old=5)
    client, store = _make_spy_client(tmp_path, {"SPY": stale_df})
    store.upsert_bars("SPY", "1Day", stale_df)
    sync_calls = _spy_syncs(store)

    # Prime the cooldown with an automatic (staleness-triggered) sync.
    assert client.get("/api/ohlcv/SPY", params={"limit": 10}).status_code == 200
    assert sync_calls == ["SPY"]

    # Immediate forced sync must run regardless of the cooldown.
    forced = client.post("/api/sync/SPY")
    assert forced.status_code == 200
    body = forced.json()
    assert body["symbol"] == "SPY"
    assert body["daily_bars"] > 0
    assert sync_calls == ["SPY", "SPY"]


def test_chartlists_crud(client: TestClient) -> None:
    # First GET seeds the default watchlist ChartList.
    seeded = client.get("/api/chartlists")
    assert seeded.status_code == 200
    chartlists = seeded.json()["chartlists"]
    assert len(chartlists) == 1
    assert chartlists[0]["name"] == "Default Watchlist"
    assert set(chartlists[0]["symbols"]) == {"SPY", "MSFT"}

    # Seeding is idempotent: the default list is not duplicated.
    again = client.get("/api/chartlists")
    assert len(again.json()["chartlists"]) == 1

    # Create with messy symbols -> normalized to uppercase, unique, order-preserved.
    created = client.post(
        "/api/chartlists",
        json={"name": "Growth", "symbols": ["aapl", "MSFT", "AAPL ", "tsla"], "description": "tech"},
    )
    assert created.status_code == 200
    cblob = created.json()
    assert cblob["name"] == "Growth"
    assert cblob["symbols"] == ["AAPL", "MSFT", "TSLA"]
    assert cblob["description"] == "tech"

    # Update (same name replaces).
    updated = client.post(
        "/api/chartlists",
        json={"name": "Growth", "symbols": ["nvda"], "description": "ai"},
    )
    assert updated.status_code == 200
    assert updated.json()["symbols"] == ["NVDA"]
    assert updated.json()["description"] == "ai"

    listing = client.get("/api/chartlists")
    names = {c["name"] for c in listing.json()["chartlists"]}
    assert names == {"Default Watchlist", "Growth"}

    # Delete existing -> true, delete missing -> false.
    deleted = client.delete("/api/chartlists/Growth")
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": True}

    missing = client.delete("/api/chartlists/Growth")
    assert missing.status_code == 200
    assert missing.json() == {"deleted": False}

    final = client.get("/api/chartlists")
    assert [c["name"] for c in final.json()["chartlists"]] == ["Default Watchlist"]