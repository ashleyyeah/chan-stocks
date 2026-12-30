"""Offline tests for the local MCP server and the CLI `serve` / `mcp` subcommands."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from chan_stocks.cli import _build_parser
from chan_stocks.config import (
    AppConfig,
    DataConfig,
    EnvSettings,
    ReportingConfig,
    WatchlistItem,
)
from chan_stocks.data.store import MarketDataStore
from chan_stocks.mcp_server import create_mcp_server
from tests.conftest import FakeMarketDataProvider, make_oscillating_series


def _seeded_env(tmp_path: Path):
    """Build a fully offline config/store/provider seeded with oscillating bars."""
    spy_df = make_oscillating_series(n_bars=1200, base_price=350.0, drift_per_bar=0.12)
    msft_df = make_oscillating_series(n_bars=1200, base_price=220.0, drift_per_bar=0.15)
    provider = FakeMarketDataProvider({"SPY": spy_df, "MSFT": msft_df})

    db_path = tmp_path / "market_data.db"
    store = MarketDataStore(db_path)
    store.upsert_bars("SPY", "1Day", spy_df)
    store.upsert_bars("MSFT", "1Day", msft_df)

    config = AppConfig(
        watchlist=[
            WatchlistItem(symbol="SPY", asset_class="core_etf"),
            WatchlistItem(symbol="MSFT", asset_class="individual_stock"),
        ],
        data=DataConfig(db_path=db_path, include_live_bar=False),
        reporting=ReportingConfig(output_dir=tmp_path / "reports", generate_charts_for="none"),
    )
    env = EnvSettings(llm_provider="template")
    return config, env, store, provider


def _call_tool(server, name: str, arguments: dict) -> dict:
    """Invoke an MCP tool and parse its JSON text content."""

    async def _run():
        return await server.call_tool(name, arguments)

    result = asyncio.run(_run())
    assert not result.is_error, f"{name} failed: {result.content}"
    assert result.content, f"{name} returned no content"
    return json.loads(result.content[0].text)


def test_mcp_lists_spec_tools_including_backtest(tmp_path: Path) -> None:
    config, env, store, provider = _seeded_env(tmp_path)
    server = create_mcp_server(config, env, store=store, provider=provider)

    async def _list():
        return await server.list_tools()

    tools = asyncio.run(_list())
    names = {tool.name for tool in tools}
    assert {
        "get_ohlcv",
        "get_indicators",
        "get_chan_structure",
        "generate_morning_report",
        "run_backtest",
    } <= names


def test_mcp_call_ohlcv_and_indicators(tmp_path: Path) -> None:
    config, env, store, provider = _seeded_env(tmp_path)
    server = create_mcp_server(config, env, store=store, provider=provider)

    # Daily OHLCV, trailing limit.
    daily = _call_tool(server, "get_ohlcv", {"symbol": "SPY", "timeframe": "1Day", "limit": 100})
    assert daily["symbol"] == "SPY"
    assert daily["timeframe"] == "1Day"
    assert daily["count"] == 100
    assert len(daily["bars"]) == 100
    first_bar = daily["bars"][0]
    assert {"timestamp", "open", "high", "low", "close", "volume"} <= set(first_bar)

    # Weekly bars resampled from daily (W-FRI): fewer bars than the full daily series.
    full_daily = _call_tool(
        server, "get_ohlcv", {"symbol": "SPY", "timeframe": "1Day", "limit": 5000}
    )
    assert full_daily["count"] == 1200
    weekly = _call_tool(server, "get_ohlcv", {"symbol": "SPY", "timeframe": "1Week"})
    assert weekly["timeframe"] == "1Week"
    assert 0 < weekly["count"] < full_daily["count"]

    # Indicator snapshot with volume profile.
    ind = _call_tool(server, "get_indicators", {"symbol": "MSFT", "timeframe": "1Day"})
    assert ind["symbol"] == "MSFT"
    snap = ind["snapshot"]
    assert snap["close"] > 0
    assert snap["rsi_14"] is not None
    assert snap["volume_profile"] is not None
    assert snap["volume_profile"]["poc"] is not None

    # Unknown symbol: the tool raises ValueError (wrapped by the MCP layer).
    from mcp.server.mcpserver.exceptions import UnexpectedToolError

    async def _missing():
        return await server.call_tool("get_ohlcv", {"symbol": "NOPE"})

    with pytest.raises(UnexpectedToolError) as exc_info:
        asyncio.run(_missing())
    assert isinstance(exc_info.value.__cause__, ValueError)
    assert "NOPE" in str(exc_info.value.__cause__)


def test_mcp_call_chan_structure_and_report(tmp_path: Path) -> None:
    config, env, store, provider = _seeded_env(tmp_path)
    server = create_mcp_server(config, env, store=store, provider=provider)

    chan = _call_tool(server, "get_chan_structure", {"symbol": "SPY"})
    assert chan["symbol"] == "SPY"
    assert chan["asset_class"] == "core_etf"  # resolved from watchlist
    assert "weekly_chan" in chan and chan["weekly_chan"]
    assert "daily_chan" in chan and chan["daily_chan"]
    assert "trend_state" in chan["weekly_chan"]

    report = _call_tool(
        server,
        "generate_morning_report",
        {"sync": False, "llm_provider": "template", "generate_charts_for": "none"},
    )
    assert report["provider_used"] == "template"
    assert report["ticker_count"] == 2
    assert "Action Radar" in report["markdown"]
    assert Path(report["report_path"]).exists()
    assert Path(report["html_path"]).exists()
    assert Path(report["json_path"]).exists()


def test_mcp_run_backtest_returns_all_variants(tmp_path: Path) -> None:
    config, env, store, provider = _seeded_env(tmp_path)
    server = create_mcp_server(config, env, store=store, provider=provider)

    result = _call_tool(
        server, "run_backtest", {"symbol": "SPY", "step_days": 10, "warmup_bars": 120}
    )
    assert result["symbol"] == "SPY"
    assert result["bars_evaluated"] > 0
    variant_names = [v["variant"] for v in result["variants"]]
    assert len(variant_names) == 8
    assert variant_names == [
        "buy_and_hold",
        "strategy_b_strict",
        "strategy_b_unfiltered",
        "strategy_b_zero_tol",
        "strategy_b_reclaim",
        "strategy_b_high_conviction",
        "strategy_a_core_tactical",
        "dca_stockpile_chan",
    ]
    for v in result["variants"]:
        assert {
            "total_return_pct",
            "cagr_pct",
            "max_drawdown_pct",
            "sharpe_ratio",
            "total_contributed",
            "ending_value",
            "net_profit",
            "xirr_pct",
        } <= set(v)

    # Paycheck DCA params flow through the MCP layer.
    dca_result = _call_tool(
        server,
        "run_backtest",
        {
            "symbol": "SPY",
            "step_days": 10,
            "warmup_bars": 120,
            "initial_capital": 10_000,
            "contribution_amount": 500,
            "contribution_freq": "biweekly",
        },
    )
    assert dca_result["contribution_freq"] == "biweekly"
    assert dca_result["initial_capital"] == 10_000
    for v in dca_result["variants"]:
        assert v["total_contributed"] > 10_000
        assert abs(v["ending_value"] - (v["total_contributed"] + v["net_profit"])) < 0.02

    # Unknown symbol: ValueError surfaced through the MCP layer.
    from mcp.server.mcpserver.exceptions import UnexpectedToolError

    async def _missing():
        return await server.call_tool("run_backtest", {"symbol": "NOPE"})

    with pytest.raises(UnexpectedToolError) as exc_info:
        asyncio.run(_missing())
    assert isinstance(exc_info.value.__cause__, ValueError)
    assert "NOPE" in str(exc_info.value.__cause__)


def test_cli_backtest_dca_args() -> None:
    """The backtest subcommand exposes --initial / --dca / --freq."""
    parser = _build_parser()
    args = parser.parse_args(
        [
            "backtest",
            "SPY",
            "--start",
            "2020-01-01",
            "--initial",
            "10000",
            "--dca",
            "1000",
            "--freq",
            "biweekly",
        ]
    )
    assert args.command == "backtest"
    assert args.initial_capital == 10_000
    assert args.contribution_amount == 1_000
    assert args.freq == "biweekly"

    # Defaults: lump sum on $100k.
    defaults = parser.parse_args(["backtest", "SPY"])
    assert defaults.initial_capital == 100_000
    assert defaults.contribution_amount == 0.0
    assert defaults.freq == "none"

    with pytest.raises(SystemExit):
        parser.parse_args(["backtest", "SPY", "--freq", "daily"])


def test_cli_help_includes_serve_and_mcp() -> None:
    parser = _build_parser()

    serve_args = parser.parse_args(["serve", "--port", "9000"])
    assert serve_args.command == "serve"
    assert serve_args.port == 9000
    assert serve_args.host == "127.0.0.1"
    assert serve_args.reload is False

    mcp_args = parser.parse_args(["mcp", "--transport", "stdio"])
    assert mcp_args.command == "mcp"
    assert mcp_args.transport == "stdio"

    # Real CLI entry points expose both subcommands in --help.
    src_path = str(Path(__file__).resolve().parents[1] / "src")
    env = dict(os.environ, PYTHONPATH=src_path)
    for cmd in ("serve", "mcp"):
        proc = subprocess.run(
            [sys.executable, "-m", "chan_stocks.cli", cmd, "--help"],
            capture_output=True,
            text=True,
            timeout=60,
            env=env,
        )
        assert proc.returncode == 0, proc.stderr
        assert "usage" in proc.stdout.lower()