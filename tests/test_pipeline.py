"""End-to-end offline integration tests for the Morning Report pipeline and CLI."""

from __future__ import annotations

from pathlib import Path

import yaml

from chan_stocks.cli import main
from chan_stocks.config import (
    AppConfig,
    DataConfig,
    EnvSettings,
    PortfolioConfig,
    ReportingConfig,
    WatchlistItem,
)
from chan_stocks.data.store import MarketDataStore
from chan_stocks.models import MorningReportPayload
from chan_stocks.pipeline import run_morning_report
from tests.conftest import FakeMarketDataProvider, make_oscillating_series


def test_offline_morning_report_pipeline_and_charts(tmp_path: Path) -> None:
    spy_df = make_oscillating_series(n_bars=1200, base_price=350.0, drift_per_bar=0.12)
    msft_df = make_oscillating_series(n_bars=1200, base_price=220.0, drift_per_bar=0.15)
    provider = FakeMarketDataProvider({"SPY": spy_df, "MSFT": msft_df})

    db_path = tmp_path / "market_data.db"
    out_dir = tmp_path / "reports"
    config = AppConfig(
        watchlist=[
            WatchlistItem(symbol="SPY", asset_class="core_etf"),
            WatchlistItem(symbol="MSFT", asset_class="individual_stock"),
        ],
        data=DataConfig(db_path=db_path, include_live_bar=False),
        portfolio=PortfolioConfig(strategy_mode="strategy_b"),
        reporting=ReportingConfig(output_dir=out_dir, generate_charts_for="all"),
    )
    env = EnvSettings(llm_provider="template")

    result = run_morning_report(
        config=config,
        env=env,
        sync=True,
        provider=provider,
        report_date="2026-12-26",
    )

    assert result["provider_used"] == "template"
    report_path = Path(result["report_path"])
    html_path = Path(result["html_path"])
    json_path = Path(result["json_path"])
    assert report_path.exists()
    assert html_path.exists()
    assert json_path.exists()

    md = report_path.read_text(encoding="utf-8")
    assert "Action Radar" in md
    assert "SPY" in md and "MSFT" in md

    html_text = html_path.read_text(encoding="utf-8")
    assert "Action Radar" in html_text
    assert "charts/2026-12-26_SPY.png" in html_text
    assert "charts/2026-12-26_SPY_weekly.png" in html_text

    # Deterministic JSON snapshot round-trips cleanly into MorningReportPayload
    parsed = MorningReportPayload.model_validate_json(json_path.read_text(encoding="utf-8"))
    assert len(parsed.tickers) == 2
    for ticker in parsed.tickers:
        assert ticker.chart_path is not None
        chart_file = Path(ticker.chart_path)
        assert chart_file.exists() and chart_file.stat().st_size > 1000
        assert ticker.weekly_chart_path is not None
        weekly_chart_file = Path(ticker.weekly_chart_path)
        assert weekly_chart_file.exists() and weekly_chart_file.stat().st_size > 1000


def test_cli_run_and_analyze_offline(tmp_path: Path, capsys) -> None:
    db_path = tmp_path / "market_data.db"
    out_dir = tmp_path / "reports"
    store = MarketDataStore(db_path)
    store.upsert_bars("SPY", "1Day", make_oscillating_series(n_bars=1200, base_price=400.0))

    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text(
        yaml.safe_dump(
            {
                "watchlist": [{"symbol": "SPY", "asset_class": "core_etf"}],
                "data": {"db_path": str(db_path), "include_live_bar": False},
                "reporting": {"output_dir": str(out_dir), "generate_charts_for": "none"},
            }
        ),
        encoding="utf-8",
    )

    rc_run = main(["--config", str(cfg_path), "run", "--no-sync", "--no-live", "--llm", "template"])
    assert rc_run == 0
    captured = capsys.readouterr()
    assert "Report provider: template" in captured.out

    rc_analyze = main(["--config", str(cfg_path), "analyze", "SPY", "--no-sync", "--json"])
    assert rc_analyze == 0
    captured_json = capsys.readouterr()
    assert '"symbol": "SPY"' in captured_json.out


def test_analyze_ticker_populates_hourly_chan_only_when_hourly_bars_stored(tmp_path: Path) -> None:
    from chan_stocks.pipeline import analyze_ticker

    db_path = tmp_path / "market_data.db"
    store = MarketDataStore(db_path)
    daily_df = make_oscillating_series(n_bars=1200, base_price=400.0)
    store.upsert_bars("SPY", "1Day", daily_df)

    config = AppConfig(
        watchlist=[WatchlistItem(symbol="SPY", asset_class="core_etf")],
        data=DataConfig(db_path=db_path, include_live_bar=False),
        reporting=ReportingConfig(output_dir=tmp_path / "reports", generate_charts_for="none"),
    )

    # Only daily bars stored -> hourly_chan is None.
    analysis = analyze_ticker("SPY", "core_etf", store, None, config, generate_chart=False)
    assert analysis.hourly_chan is None

    # Add hourly bars -> hourly_chan populated with 1Hour timeframe.
    hourly_df = make_oscillating_series(n_bars=800, base_price=400.0)
    store.upsert_bars("SPY", "1Hour", hourly_df)
    analysis_with_hourly = analyze_ticker("SPY", "core_etf", store, None, config, generate_chart=False)
    assert analysis_with_hourly.hourly_chan is not None
    assert analysis_with_hourly.hourly_chan.timeframe == "1Hour"
