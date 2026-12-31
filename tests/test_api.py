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


# ---------- pagination / infinite pan-left history ----------


def test_ohlcv_before_cursor_returns_strictly_earlier_bars(client: TestClient) -> None:
    """`before` pages strictly older bars with zero timestamp overlap, and `has_more` is present."""
    first_page = client.get(
        "/api/ohlcv/SPY", params={"timeframe": "1Day", "limit": 100}
    )
    assert first_page.status_code == 200
    fbody = first_page.json()
    assert "has_more" in fbody
    assert fbody["has_more"] is True
    assert len(fbody["bars"]) == 100
    first_time = fbody["bars"][0]["time"]

    older_page = client.get(
        "/api/ohlcv/SPY",
        params={"timeframe": "1Day", "limit": 100, "before": first_time},
    )
    assert older_page.status_code == 200
    obody = older_page.json()
    assert len(obody["bars"]) == 100
    # Strictly earlier than the cursor, and no overlap with the first page.
    first_page_times = {b["time"] for b in fbody["bars"]}
    for bar in obody["bars"]:
        assert bar["time"] < first_time
        assert bar["time"] not in first_page_times
    # Newest returned bar is immediately adjacent-to-older than the cursor.
    assert obody["bars"][-1]["time"] < first_time


def test_indicators_before_cursor_matches_ohlcv_timestamps(client: TestClient) -> None:
    """Indicator `before` pages are strictly earlier and share timestamps with OHLCV pages."""
    ohlcv_page = client.get(
        "/api/ohlcv/SPY", params={"timeframe": "1Day", "limit": 100}
    )
    assert ohlcv_page.status_code == 200
    cursor_time = ohlcv_page.json()["bars"][0]["time"]

    ind = client.get(
        "/api/indicators/SPY",
        params={"timeframe": "1Day", "limit": 100, "before": cursor_time},
    )
    assert ind.status_code == 200
    ibody = ind.json()
    assert "has_more" in ibody
    series = ibody["series"]
    assert len(series) == 100
    for point in series:
        assert point["time"] < cursor_time
    # Moving averages / MACD stay warm across the boundary (computed on full df).
    assert series[-1]["sma_200"] is not None
    assert series[-1]["macd"] is not None

    # Same timestamps as the strictly-earlier OHLCV page.
    older_ohlcv = client.get(
        "/api/ohlcv/SPY",
        params={"timeframe": "1Day", "limit": 100, "before": cursor_time},
    )
    assert older_ohlcv.status_code == 200
    ohlcv_times = [b["time"] for b in older_ohlcv.json()["bars"]]
    assert [p["time"] for p in series] == ohlcv_times


def test_invalid_before_cursor_returns_400(client: TestClient) -> None:
    """Unparseable `before` cursors are rejected with HTTP 400."""
    resp = client.get(
        "/api/ohlcv/SPY", params={"timeframe": "1Day", "before": "not-a-date"}
    )
    assert resp.status_code == 400
    assert resp.json()["detail"] == "Invalid before cursor: not-a-date"

    ind_resp = client.get(
        "/api/indicators/SPY", params={"timeframe": "1Day", "before": "??"}
    )
    assert ind_resp.status_code == 400
    assert ind_resp.json()["detail"] == "Invalid before cursor: ??"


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

def _write_report_files(
    reports_dir: Path, day: str, markdown: str = "# Morning Report\n", with_html: bool = True, with_json: bool = True
) -> None:
    reports_dir.mkdir(parents=True, exist_ok=True)
    (reports_dir / f"{day}_morning_report.md").write_text(markdown, encoding="utf-8")
    if with_html:
        (reports_dir / f"{day}_morning_report.html").write_text("<html></html>", encoding="utf-8")
    if with_json:
        (reports_dir / f"{day}_analysis.json").write_text("{}", encoding="utf-8")


def test_list_reports_returns_newest_first_metadata(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    reports_dir = tmp_path / "reports"

    # Empty output_dir -> empty list (directory may not even exist yet).
    assert client.get("/api/reports").json() == {"reports": []}

    _write_report_files(reports_dir, "2024-06-03")
    _write_report_files(reports_dir, "2024-06-04", with_html=False)
    # Non-matching files must be ignored.
    (reports_dir / "notes.txt").write_text("ignore me", encoding="utf-8")

    resp = client.get("/api/reports")
    assert resp.status_code == 200
    reports = resp.json()["reports"]
    assert [r["filename"] for r in reports] == [
        "2024-06-04_morning_report.md",
        "2024-06-03_morning_report.md",
    ]

    newest, oldest = reports[0], reports[1]
    assert newest["date"] == "2024-06-04"
    assert newest["has_html"] is False
    assert newest["has_json"] is True
    assert newest["size_bytes"] == len("# Morning Report\n")

    assert oldest["date"] == "2024-06-03"
    assert oldest["has_html"] is True
    assert oldest["has_json"] is True


def test_get_report_content_and_validation_errors(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    reports_dir = tmp_path / "reports"
    _write_report_files(reports_dir, "2024-06-03", markdown="# Morning Report\n\nBody text.\n")

    ok = client.get("/api/reports/2024-06-03_morning_report.md")
    assert ok.status_code == 200
    body = ok.json()
    assert body["filename"] == "2024-06-03_morning_report.md"
    assert body["date"] == "2024-06-03"
    assert body["markdown"] == "# Morning Report\n\nBody text.\n"

    # Valid format but missing file -> 404.
    missing = client.get("/api/reports/2025-01-01_morning_report.md")
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Report not found."

    # Invalid filenames (wrong shape) -> 400. Path traversal is rejected too:
    # literal `../` and percent-encoded `%2F` never reach the handler's file
    # access (httpx/Starlette normalize or 404 them before reading any file).
    for bad in ("foo.md", "2024-6-3_morning_report.md", "2024-06-03_morning_report.html"):
        resp = client.get(f"/api/reports/{bad}")
        assert resp.status_code == 400, f"expected 400 for {bad!r}, got {resp.status_code}"
        assert resp.json()["detail"] == "Invalid report filename."

    # Traversal attempts must not leak file contents (400 or router 404).
    for bad in ("../secrets.txt", "..%2Fsecrets.txt"):
        resp = client.get(f"/api/reports/{bad}")
        assert resp.status_code in (400, 404)


def test_report_charts_endpoint_and_payload_in_report_detail(tmp_path: Path) -> None:
    """`/api/reports/charts/{filename}` serves report PNGs safely, and report
    detail responses carry the deterministic JSON `payload`."""
    client = _make_client(tmp_path)

    # Generate a report with charts for every ticker to guarantee PNG output.
    resp = client.post(
        "/api/report",
        json={"sync": False, "llm_provider": "template", "generate_charts_for": "all"},
    )
    assert resp.status_code == 200
    body = resp.json()
    report_id = body["report_id"]

    # Detail endpoint returns the full JSON payload with tickers.
    detail = client.get(f"/api/reports/{report_id}")
    assert detail.status_code == 200
    dbody = detail.json()
    assert dbody["payload"] is not None
    assert {t["symbol"] for t in dbody["payload"]["tickers"]} == {"SPY", "MSFT"}

    # Collect the chart PNG filenames written for this report.
    png_names: list[str] = []
    for ticker in body["payload"]["tickers"]:
        for key in ("chart_path", "weekly_chart_path"):
            p = ticker.get(key)
            if p:
                png_names.append(Path(p).name)
    assert png_names, "expected at least one chart PNG with generate_charts_for='all'"

    # Valid chart filename -> 200 image/png with real PNG magic bytes.
    chart_resp = client.get(f"/api/reports/charts/{png_names[0]}")
    assert chart_resp.status_code == 200
    assert chart_resp.headers["content-type"] == "image/png"
    assert chart_resp.content[:8] == b"\x89PNG\r\n\x1a\n"

    # Non-PNG filenames are rejected with 400.
    bad = client.get("/api/reports/charts/notes.txt")
    assert bad.status_code == 400
    assert bad.json()["detail"] == "Invalid chart filename."

    # Path-traversal attempts never escape the output dir (400 at the handler,
    # or normalized to a router 404 before any file is read).
    for bad_name in ("..%2Fsecret.png", "../secret.png"):
        r = client.get(f"/api/reports/charts/{bad_name}")
        assert r.status_code in (400, 404), f"expected 400/404 for {bad_name!r}"

    # Well-formed but missing PNG -> 404.
    missing = client.get("/api/reports/charts/2024-01-01_ZZZZ.png")
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Chart image not found."


def test_symbols_search_empty_returns_cached_symbols(client: TestClient) -> None:
    """Empty query returns locally cached SQLite symbols (SPY and MSFT), not a static list."""
    resp = client.get("/api/symbols/search")
    assert resp.status_code == 200
    body = resp.json()
    assert body["source"] == "cached"
    symbols = body["symbols"]
    by_symbol = {item["symbol"]: item for item in symbols}
    assert set(by_symbol) == {"SPY", "MSFT"}
    for item in symbols:
        assert set(item) == {"symbol", "name", "category", "exchange"}
        assert item["category"] == "Cached"


def test_symbols_search_queries_online_searcher_and_caches(tmp_path: Path) -> None:
    """Non-empty query calls the live online searcher, merges cached matches, and caches hits."""
    calls: list[str] = []

    def fake_searcher(q: str, max_results: int) -> list[dict[str, str]]:
        calls.append(q)
        return [
            {
                "symbol": "SHOP",
                "name": "Shopify Inc.",
                "category": "Equity",
                "exchange": "NYSE",
            },
            {
                "symbol": "SHY",
                "name": "iShares 1-3 Year Treasury Bond ETF",
                "category": "ETF",
                "exchange": "NASDAQ",
            },
        ]

    db_path = tmp_path / "market_data.db"
    store = MarketDataStore(db_path)
    config = AppConfig()
    config.data.db_path = db_path
    config.reporting.output_dir = tmp_path / "reports"
    app = create_app(
        config=config,
        store=store,
        auto_sync=False,
        symbol_searcher=fake_searcher,
    )
    test_client = TestClient(app)

    r1 = test_client.get("/api/symbols/search", params={"q": "shopify"})
    assert r1.status_code == 200
    b1 = r1.json()
    assert b1["source"] == "live"
    assert any(item["symbol"] == "SHOP" and item["exchange"] == "NYSE" for item in b1["symbols"])
    assert calls == ["shopify"]

    # Repeat case-insensitive query hits the in-memory TTL cache.
    r2 = test_client.get("/api/symbols/search", params={"q": "SHOPIFY"})
    assert r2.status_code == 200
    assert r2.json()["source"] == "live"
    assert calls == ["shopify"]


def test_symbols_search_fallback_when_online_errors(tmp_path: Path) -> None:
    """If the online searcher fails, /api/symbols/search still returns 200 with cached + custom."""
    def failing_searcher(q: str, max_results: int) -> list[dict[str, str]]:
        raise RuntimeError("network down")

    db_path = tmp_path / "market_data.db"
    store = MarketDataStore(db_path)
    store.upsert_bars("SPY", "1Day", make_oscillating_series(n_bars=30))
    config = AppConfig()
    config.data.db_path = db_path
    config.reporting.output_dir = tmp_path / "reports"
    app = create_app(
        config=config,
        store=store,
        auto_sync=False,
        symbol_searcher=failing_searcher,
    )
    test_client = TestClient(app)

    resp = test_client.get("/api/symbols/search", params={"q": "SPY"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["source"] == "cached"
    assert any(item["symbol"] == "SPY" for item in body["symbols"])

    resp_custom = test_client.get("/api/symbols/search", params={"q": "ZZZZ"})
    assert resp_custom.status_code == 200
    custom = [item for item in resp_custom.json()["symbols"] if item["category"] == "Custom"]
    assert any(item["symbol"] == "ZZZZ" for item in custom)


def test_indicators_endpoint_accepts_custom_periods(client: TestClient) -> None:
    """Custom period query params recompute indicators cleanly without breaking canonical keys."""
    default_resp = client.get("/api/indicators/SPY", params={"timeframe": "1Day", "limit": 60})
    assert default_resp.status_code == 200
    custom_resp = client.get(
        "/api/indicators/SPY",
        params={
            "timeframe": "1Day",
            "limit": 60,
            "ema_period": 9,
            "rsi_period": 7,
            "macd_fast": 8,
            "macd_slow": 17,
            "macd_signal": 5,
            "cci_period": 14,
            "stoch_k": 9,
            "stoch_rsi_period": 10,
        },
    )
    assert custom_resp.status_code == 200
    d_last = default_resp.json()["series"][-1]
    c_last = custom_resp.json()["series"][-1]
    assert d_last["time"] == c_last["time"]
    assert c_last["ema_21"] != d_last["ema_21"]
    assert c_last["rsi_14"] != d_last["rsi_14"]
    assert c_last["macd"] != d_last["macd"]


def test_2hour_timeframe_ohlcv_indicators_and_chan(tmp_path: Path) -> None:
    """2Hour resamples cleanly from cached 1Hour bars across OHLCV, indicators, and Chan."""
    daily_df = make_oscillating_series(n_bars=260)
    hourly_idx = pd.date_range("2026-01-05 14:00:00", periods=48, freq="1h", tz="UTC")
    closes = [100.0 + (i % 7) * 0.5 for i in range(48)]
    hourly_df = pd.DataFrame(
        {
            "open": closes,
            "high": [c + 0.8 for c in closes],
            "low": [c - 0.8 for c in closes],
            "close": [c + 0.2 for c in closes],
            "volume": [10_000.0] * 48,
        },
        index=hourly_idx,
    )
    hourly_df.index.name = "timestamp"

    store = MarketDataStore(tmp_path / "market.db")
    store.upsert_bars("SPY", "1Day", daily_df)
    store.upsert_bars("SPY", "1Hour", hourly_df)
    config = AppConfig()
    config.data.db_path = tmp_path / "market.db"
    config.reporting.output_dir = tmp_path / "reports"
    env = EnvSettings(llm_provider="template", data_provider="yfinance")
    app = create_app(
        config=config,
        env=env,
        store=store,
        provider=FakeMarketDataProvider({"SPY": daily_df}),
        auto_sync=False,
    )
    test_client = TestClient(app)

    ohlcv_1h = test_client.get("/api/ohlcv/SPY", params={"timeframe": "1Hour", "limit": 200})
    ohlcv_2h = test_client.get("/api/ohlcv/SPY", params={"timeframe": "2Hour", "limit": 200})
    assert ohlcv_1h.status_code == 200
    assert ohlcv_2h.status_code == 200
    body_2h = ohlcv_2h.json()
    assert body_2h["timeframe"] == "2Hour"
    assert len(body_2h["bars"]) == 24
    assert body_2h["bars"][-1]["volume"] == 20_000.0
    assert isinstance(body_2h["bars"][-1]["time"], int)

    ind_2h = test_client.get("/api/indicators/SPY", params={"timeframe": "2Hour", "limit": 60})
    assert ind_2h.status_code == 200
    assert ind_2h.json()["timeframe"] == "2Hour"
    assert len(ind_2h.json()["series"]) == 24

    chan_resp = test_client.get("/api/chan/SPY")
    assert chan_resp.status_code == 200
    two_h = chan_resp.json()["two_hour_chan"]
    assert two_h is not None
    assert two_h["timeframe"] == "2Hour"

    # 1Month resamples cleanly from cached 1Day bars
    ohlcv_1m = test_client.get("/api/ohlcv/SPY", params={"timeframe": "1Month", "limit": 200})
    assert ohlcv_1m.status_code == 200
    assert ohlcv_1m.json()["timeframe"] == "1Month"
    assert len(ohlcv_1m.json()["bars"]) > 0
    assert isinstance(ohlcv_1m.json()["bars"][-1]["time"], str)

    ind_1m = test_client.get("/api/indicators/SPY", params={"timeframe": "1Month", "limit": 60})
    assert ind_1m.status_code == 200
    assert ind_1m.json()["timeframe"] == "1Month"

    monthly = chan_resp.json()["monthly_chan"]
    assert monthly is not None
    assert monthly["timeframe"] == "1Month"
