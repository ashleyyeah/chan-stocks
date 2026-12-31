"""Local MCP server exposing the Chan-Stocks analysis tools (SPEC Section 7).

Tools: ``get_ohlcv``, ``get_indicators``, ``get_chan_structure``,
``generate_morning_report``, ``run_backtest``. Runs over stdio / SSE /
streamable-HTTP via the ``mcp`` package's ``MCPServer``.
"""

from __future__ import annotations

import logging
from typing import Literal

import pandas as pd
from mcp.server.mcpserver import MCPServer

from chan_stocks.config import (
    AppConfig,
    EnvSettings,
    load_app_config,
    load_env_settings,
)
from chan_stocks.backtest import run_walk_forward_backtest
from chan_stocks.data import (
    MarketDataProvider,
    MarketDataStore,
    resample_daily_to_monthly,
    resample_daily_to_weekly,
    resample_hourly_to_2hour,
)
from chan_stocks.indicators import compute_all_indicators, extract_indicator_snapshot
from chan_stocks.models import AssetClass
from chan_stocks.pipeline import analyze_ticker, run_morning_report

logger = logging.getLogger(__name__)


def _load_timeframe_bars(
    store: MarketDataStore,
    symbol: str,
    timeframe: str,
) -> pd.DataFrame:
    """Load cached bars for a timeframe, resampling 1Day -> 1Month/1Week or 1Hour -> 2Hour."""
    sym = symbol.upper()
    if timeframe == "1Month":
        daily_df = store.load_bars(sym, "1Day")
        return resample_daily_to_monthly(daily_df)
    if timeframe == "1Week":
        daily_df = store.load_bars(sym, "1Day")
        return resample_daily_to_weekly(daily_df)
    if timeframe == "2Hour":
        hourly_df = store.load_bars(sym, "1Hour")
        return resample_hourly_to_2hour(hourly_df)
    if timeframe in ("1Day", "1Hour"):
        return store.load_bars(sym, timeframe)  # type: ignore[arg-type]
    raise ValueError(f"Unsupported timeframe: {timeframe!r} (use 1Month, 1Week, 1Day, 2Hour, or 1Hour)")


def create_mcp_server(
    config: AppConfig | None = None,
    env: EnvSettings | None = None,
    store: MarketDataStore | None = None,
    provider: MarketDataProvider | None = None,
) -> MCPServer:
    """Build the Chan-Stocks MCP server with dependency injection for tests."""
    config = config or load_app_config()
    env = env or load_env_settings()
    store = store or MarketDataStore(config.data.db_path)

    server = MCPServer("chan-stocks")

    @server.tool()
    def get_ohlcv(symbol: str, timeframe: str = "1Day", limit: int = 252) -> dict:
        """Fetch cached OHLCV bars for a symbol.

        Weekly bars are resampled from cached daily bars (W-FRI). Returns the
        trailing `limit` bars as a list of {timestamp, open, high, low, close, volume}.
        """
        bars_df = _load_timeframe_bars(store, symbol, timeframe)
        if bars_df.empty:
            raise ValueError(
                f"No cached {timeframe} bars for symbol {symbol.upper()!r}; run `chan-stocks sync` first."
            )
        tail = bars_df.tail(max(1, int(limit)))
        bars = [
            {
                "timestamp": ts.isoformat(),
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
                "volume": float(row["volume"]),
            }
            for ts, row in tail.iterrows()
        ]
        return {
            "symbol": symbol.upper(),
            "timeframe": timeframe,
            "count": len(bars),
            "bars": bars,
        }

    @server.tool()
    def get_indicators(
        symbol: str,
        timeframe: str = "1Day",
        visible_bars: int = 252,
        bins: int = 24,
    ) -> dict:
        """Compute the full deterministic indicator stack for a symbol.

        Returns the latest-bar indicator snapshot (EMAs/SMAs, PMO, MACD, RSI,
        CCI, slow stochastic, Stoch RSI) plus the visible-range Volume by Price
        profile (POC, VAH/VAL) as JSON-serializable data.
        """
        bars_df = _load_timeframe_bars(store, symbol, timeframe)
        if bars_df.empty:
            raise ValueError(
                f"No cached {timeframe} bars for symbol {symbol.upper()!r}; run `chan-stocks sync` first."
            )
        indicator_df = compute_all_indicators(bars_df)
        snapshot = extract_indicator_snapshot(
            indicator_df,
            volume_profile_bins=bins,
            visible_bars=visible_bars,
        )
        return {
            "symbol": symbol.upper(),
            "timeframe": timeframe,
            "snapshot": snapshot.model_dump(),
        }

    @server.tool()
    def get_chan_structure(symbol: str, asset_class: str | None = None) -> dict:
        """Run the full deterministic Chan Theory analysis for a symbol.

        Resolves the asset class from the watchlist (default: individual_stock)
        and returns Weekly/Daily strokes, Zhongshus, divergence & buy/sell
        signals, interval nesting, pivot levels, and the portfolio directive.
        """
        sym = symbol.upper()
        if asset_class is not None:
            resolved_ac: AssetClass = asset_class  # type: ignore[assignment]
        else:
            watchlist_entry = next(
                (item for item in config.watchlist if item.symbol.upper() == sym),
                None,
            )
            resolved_ac = watchlist_entry.asset_class if watchlist_entry else "individual_stock"

        cfg = config
        if provider is None:
            # No live quotes available: analyze completed stored bars only.
            cfg = config.model_copy(deep=True)
            cfg.data.include_live_bar = False

        analysis = analyze_ticker(sym, resolved_ac, store, provider, cfg, generate_chart=False)
        return analysis.model_dump()

    @server.tool()
    def generate_morning_report(
        sync: bool = False,
        llm_provider: str = "template",
        generate_charts_for: str = "none",
    ) -> dict:
        """Generate the Morning Briefing for the configured watchlist.

        `sync` refreshes SQLite caches from the data provider first;
        `llm_provider` selects the report synthesis backend (default template);
        `generate_charts_for` controls chart PNG policy (none/alerts_only/all).
        Returns the Markdown report plus persisted report/HTML/JSON paths.
        """
        env_copy = env.model_copy(update={"llm_provider": llm_provider})  # type: ignore[arg-type]
        cfg = config.model_copy(deep=True)
        cfg.reporting.generate_charts_for = generate_charts_for  # type: ignore[assignment]

        result = run_morning_report(cfg, env_copy, sync=sync, provider=provider, store=store)
        payload = result["payload"]
        return {
            "provider_used": result["provider_used"],
            "report_path": str(result["report_path"]),
            "html_path": str(result["html_path"]),
            "json_path": str(result["json_path"]),
            "markdown": result["markdown"],
            "ticker_count": len(payload.tickers),
        }

    @server.tool()
    def run_backtest(
        symbol: str,
        step_days: int = 5,
        warmup_bars: int = 260,
        sgov_annual_yield: float = 0.04,
        initial_capital: float = 100_000.0,
        contribution_amount: float = 0.0,
        contribution_freq: Literal["none", "weekly", "biweekly", "monthly"] = "none",
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> dict:
        """Zero-lookahead walk-forward backtest of portfolio-rule variants.

        Loads cached daily bars and evaluates all default variants (textbook
        Strategy B baseline plus strict/zero-tolerance/high-conviction/Strategy A
        alternatives, a never-sell DCA stockpile variant, and buy-and-hold).
        Optional `start_date` / `end_date` (ISO "YYYY-MM-DD") select a dynamic
        evaluation window; earlier bars stay as warmup context. Paycheck DCA
        mode: `contribution_amount` > 0 with `contribution_freq` != "none"
        adds scheduled paychecks to the SGOV sleeve mid-window. Returns compact
        per-variant summary metrics without the full equity curve.
        """
        sym = symbol.upper()
        daily_df = store.load_bars(sym, "1Day")  # type: ignore[arg-type]
        if daily_df.empty:
            raise ValueError(
                f"No cached 1Day bars for symbol {sym!r}; run `chan-stocks sync` first."
            )
        report = run_walk_forward_backtest(
            daily_df,
            sym,
            step_days=step_days,
            warmup_bars=warmup_bars,
            sgov_annual_yield=sgov_annual_yield,
            initial_capital=initial_capital,
            contribution_amount=contribution_amount,
            contribution_freq=contribution_freq,
            start_date=start_date,
            end_date=end_date,
        )
        return {
            "symbol": report.symbol,
            "start_date": report.start_date,
            "end_date": report.end_date,
            "min_start_date": report.min_start_date,
            "max_end_date": report.max_end_date,
            "bars_evaluated": report.bars_evaluated,
            "initial_capital": report.initial_capital,
            "contribution_amount": report.contribution_amount,
            "contribution_freq": report.contribution_freq,
            "variants": [
                {
                    "variant": r.variant.name,
                    "total_return_pct": r.total_return_pct,
                    "cagr_pct": r.cagr_pct,
                    "max_drawdown_pct": r.max_drawdown_pct,
                    "sharpe_ratio": r.sharpe_ratio,
                    "calmar_ratio": r.calmar_ratio,
                    "time_in_market_pct": r.time_in_market_pct,
                    "defensive_switches": r.defensive_switches,
                    "whipsaw_exits": r.whipsaw_exits,
                    "trades_count": r.trades_count,
                    "total_contributed": r.total_contributed,
                    "ending_value": r.ending_value,
                    "net_profit": r.net_profit,
                    "xirr_pct": r.xirr_pct,
                }
                for r in report.results
            ],
        }

    return server


def run_mcp_server(config_path: str | None = None, transport: str = "stdio") -> None:
    """Create and run the MCP server (blocks; used by the `chan-stocks mcp` CLI)."""
    config = load_app_config(config_path)
    env = load_env_settings()
    server = create_mcp_server(config, env)
    server.run(transport=transport)  # type: ignore[arg-type]


__all__ = ["create_mcp_server", "run_mcp_server"]