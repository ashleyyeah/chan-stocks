"""FastAPI backend: OHLCV, indicator series, Chan analysis, morning report, and ChartLists."""

from __future__ import annotations

import logging
import math
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

import pandas as pd
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from chan_stocks.backtest import run_walk_forward_backtest
from chan_stocks.config import (
    AppConfig,
    EnvSettings,
    load_app_config,
    load_env_settings,
)
from chan_stocks.data import (
    MarketDataProvider,
    MarketDataStore,
    append_live_bar_in_memory,
    build_data_provider,
    resample_daily_to_weekly,
)
from chan_stocks.data.base import StoredTimeframe
from chan_stocks.data.chartlists import ChartList, ChartListStore
from chan_stocks.indicators import compute_all_indicators, extract_indicator_snapshot
from chan_stocks.models import AssetClass
from chan_stocks.pipeline import analyze_ticker, run_morning_report

logger = logging.getLogger(__name__)

Timeframe = Literal["1Week", "1Day", "1Hour"]

_REPORT_FILENAME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})_morning_report\.md$")

# Curated ticker catalog for the dashboard's searchable ticker picker: major
# ETFs and stocks, grouped into display categories.
_POPULAR_SYMBOLS: list[dict[str, str]] = [
    # Core ETFs
    {"symbol": "SPY", "name": "SPDR S&P 500 ETF Trust", "category": "Core ETFs"},
    {"symbol": "QQQ", "name": "Invesco QQQ Trust (Nasdaq 100)", "category": "Core ETFs"},
    {"symbol": "VOO", "name": "Vanguard S&P 500 ETF", "category": "Core ETFs"},
    {"symbol": "VTI", "name": "Vanguard Total Stock Market ETF", "category": "Core ETFs"},
    {"symbol": "IWM", "name": "iShares Russell 2000 ETF", "category": "Core ETFs"},
    {"symbol": "DIA", "name": "SPDR Dow Jones Industrial Average ETF", "category": "Core ETFs"},
    {"symbol": "SGOV", "name": "iShares 0-3 Month Treasury Bond ETF", "category": "Core ETFs"},
    {"symbol": "TLT", "name": "iShares 20+ Year Treasury Bond ETF", "category": "Core ETFs"},
    {"symbol": "GLD", "name": "SPDR Gold Shares", "category": "Core ETFs"},
    {"symbol": "SMH", "name": "VanEck Semiconductor ETF", "category": "Core ETFs"},
    {"symbol": "XLK", "name": "Technology Select Sector SPDR Fund", "category": "Core ETFs"},
    {"symbol": "XLF", "name": "Financial Select Sector SPDR Fund", "category": "Core ETFs"},
    {"symbol": "XLE", "name": "Energy Select Sector SPDR Fund", "category": "Core ETFs"},
    {"symbol": "XLV", "name": "Health Care Select Sector SPDR Fund", "category": "Core ETFs"},
    # Mega-Cap Tech
    {"symbol": "AAPL", "name": "Apple Inc.", "category": "Mega-Cap Tech"},
    {"symbol": "MSFT", "name": "Microsoft Corp.", "category": "Mega-Cap Tech"},
    {"symbol": "NVDA", "name": "NVIDIA Corp.", "category": "Mega-Cap Tech"},
    {"symbol": "GOOGL", "name": "Alphabet Inc. (Class A)", "category": "Mega-Cap Tech"},
    {"symbol": "AMZN", "name": "Amazon.com Inc.", "category": "Mega-Cap Tech"},
    {"symbol": "META", "name": "Meta Platforms Inc.", "category": "Mega-Cap Tech"},
    {"symbol": "TSLA", "name": "Tesla Inc.", "category": "Mega-Cap Tech"},
    {"symbol": "AVGO", "name": "Broadcom Inc.", "category": "Mega-Cap Tech"},
    {"symbol": "TSM", "name": "Taiwan Semiconductor Manufacturing Co.", "category": "Mega-Cap Tech"},
    {"symbol": "AMD", "name": "Advanced Micro Devices Inc.", "category": "Mega-Cap Tech"},
    {"symbol": "ORCL", "name": "Oracle Corp.", "category": "Mega-Cap Tech"},
    {"symbol": "CRM", "name": "Salesforce Inc.", "category": "Mega-Cap Tech"},
    {"symbol": "NFLX", "name": "Netflix Inc.", "category": "Mega-Cap Tech"},
    {"symbol": "UBER", "name": "Uber Technologies Inc.", "category": "Mega-Cap Tech"},
    {"symbol": "PLTR", "name": "Palantir Technologies Inc.", "category": "Mega-Cap Tech"},
    {"symbol": "ADBE", "name": "Adobe Inc.", "category": "Mega-Cap Tech"},
    # Blue Chips
    {"symbol": "BRK-B", "name": "Berkshire Hathaway Inc. (Class B)", "category": "Blue Chips"},
    {"symbol": "JPM", "name": "JPMorgan Chase & Co.", "category": "Blue Chips"},
    {"symbol": "V", "name": "Visa Inc.", "category": "Blue Chips"},
    {"symbol": "MA", "name": "Mastercard Inc.", "category": "Blue Chips"},
    {"symbol": "COST", "name": "Costco Wholesale Corp.", "category": "Blue Chips"},
    {"symbol": "WMT", "name": "Walmart Inc.", "category": "Blue Chips"},
    {"symbol": "LLY", "name": "Eli Lilly and Co.", "category": "Blue Chips"},
    {"symbol": "UNH", "name": "UnitedHealth Group Inc.", "category": "Blue Chips"},
    {"symbol": "XOM", "name": "Exxon Mobil Corp.", "category": "Blue Chips"},
    {"symbol": "HD", "name": "Home Depot Inc.", "category": "Blue Chips"},
    {"symbol": "COIN", "name": "Coinbase Global Inc.", "category": "Blue Chips"},
    {"symbol": "MSTR", "name": "MicroStrategy Inc.", "category": "Blue Chips"},
]


class ReportRequest(BaseModel):
    sync: bool = False
    llm_provider: str = "template"
    generate_charts_for: Literal["alerts_only", "all", "none"] = "none"


class ChartListUpsert(BaseModel):
    name: str
    symbols: list[str] = Field(default_factory=list)
    description: str = ""


def _clean_float(val: object) -> float | None:
    """Return None for NaN/None/inf, else a float rounded to 4 decimals."""
    if val is None:
        return None
    try:
        fval = float(val)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if math.isnan(fval) or math.isinf(fval):
        return None
    return round(fval, 4)


def _bar_time(ts: pd.Timestamp, timeframe: str) -> str | int:
    """TradingView Lightweight Charts v5 time format per timeframe."""
    if timeframe in ("1Day", "1Week"):
        return ts.strftime("%Y-%m-%d")
    return int(pd.Timestamp(ts).timestamp())


def _parse_before_param(before: str, timeframe: Timeframe) -> pd.Timestamp:
    """Parse a `before` pagination cursor into a UTC-aware pandas Timestamp.

    Hourly cursors are unix seconds (matching the chart's 1H time format);
    daily/weekly cursors are ISO date strings. Raises HTTP 400 when unparseable.
    """
    try:
        if timeframe == "1Hour":
            try:
                return pd.Timestamp(int(float(before)), unit="s", tz="UTC")
            except (ValueError, OverflowError):
                ts = pd.Timestamp(before)
                return (
                    ts.tz_convert("UTC") if ts.tzinfo is not None else ts.tz_localize("UTC")
                )
        ts = pd.Timestamp(before)
        return ts.tz_convert("UTC") if ts.tzinfo is not None else ts.tz_localize("UTC")
    except (ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=400, detail=f"Invalid before cursor: {before}"
        ) from exc


def _last_completed_weekday(today: date) -> date:
    """Most recent weekday session that has fully completed, relative to `today`.

    Monday -> Friday (3 days back), Sunday -> Friday (2 days back),
    Saturday -> Friday (1 day back), Tue-Fri -> yesterday.
    """
    weekday = today.weekday()
    if weekday == 0:  # Monday
        return today - timedelta(days=3)
    if weekday == 5:  # Saturday
        return today - timedelta(days=1)
    if weekday == 6:  # Sunday
        return today - timedelta(days=2)
    # Tuesday through Friday (1..4): yesterday is the last completed session.
    return today - timedelta(days=1)


def _is_stale(df: pd.DataFrame, source_tf: Timeframe, now: datetime) -> bool:
    """True when cached bars lag behind the most recent completed trading session."""
    if df.empty:
        return True
    latest_ts = df.index[-1]
    if source_tf == "1Day":
        return latest_ts.date() < _last_completed_weekday(now.date())
    # source_tf == "1Hour"
    if now.weekday() < 5:
        # On weekdays an hourly series is fresh if its latest bar is within an hour.
        return (now - latest_ts.to_pydatetime()) > timedelta(hours=1)
    return latest_ts.date() < _last_completed_weekday(now.date())


def create_app(
    config: AppConfig | None = None,
    env: EnvSettings | None = None,
    store: MarketDataStore | None = None,
    provider: MarketDataProvider | None = None,
    auto_sync: bool = True,
    sync_cooldown_seconds: float = 300.0,
) -> FastAPI:
    """Build the Chan-Stocks FastAPI application with injected dependencies."""
    config = config or load_app_config()
    env = env or load_env_settings()
    store = store or MarketDataStore(config.data.db_path)
    chartlist_store = ChartListStore(store.db_path)

    # Keep an injected provider (tests stay fully offline); otherwise build the
    # configured one so on-demand sync works for `chan-stocks serve`.
    active_provider: MarketDataProvider | None = (
        provider if provider is not None else build_data_provider(env)
    )

    # Per-symbol sync locks so concurrent requests for the same new ticker only
    # trigger a single on-demand sync.
    _sync_locks: dict[str, threading.Lock] = {}
    _locks_guard = threading.Lock()

    def _get_sync_lock(symbol: str) -> threading.Lock:
        with _locks_guard:
            lock = _sync_locks.get(symbol)
            if lock is None:
                lock = threading.Lock()
                _sync_locks[symbol] = lock
            return lock

    # Monotonic timestamps of the last sync attempt per symbol, used to enforce
    # the staleness-refresh cooldown (avoids hammering providers on holidays or
    # for persistently failing tickers).
    _last_sync_at: dict[str, float] = {}

    # (symbol, source_tf) pairs whose older-history backfill has been exhausted,
    # so panning past the earliest cached bar doesn't spin on provider errors.
    _backfill_exhausted: set[tuple[str, str]] = set()

    # Latest-bar-keyed in-memory cache for walk-forward backtests: a repeat
    # request with identical params and no newer cached bar returns instantly.
    # Bounded FIFO (dict insertion order): evict the oldest entry when full.
    _backtest_cache: dict[tuple[str, int, int, float, str], dict] = {}
    _backtest_cache_lock = threading.Lock()
    _BACKTEST_CACHE_MAX_ENTRIES = 64

    def _ensure_synced(
        symbol: str,
        source_tf: Timeframe,
        force: bool = False,
    ) -> pd.DataFrame:
        """Load cached bars, auto-refreshing when the cache is new or stale.

        A sync runs when the ticker has no bars at all, or when the cached
        series is stale AND at least `sync_cooldown_seconds` have passed since
        the last sync attempt for this symbol. `force=True` always syncs.
        """
        sym = symbol.upper()

        def _needs_sync(current: pd.DataFrame) -> bool:
            if force:
                return True
            if not auto_sync:
                return False
            if current.empty:
                return True
            cooldown_elapsed = (
                time.monotonic() - _last_sync_at.get(sym, float("-inf"))
            ) >= sync_cooldown_seconds
            return _is_stale(current, source_tf, datetime.now(timezone.utc)) and cooldown_elapsed

        df = store.load_bars(sym, source_tf)
        # Fast path: fresh (or auto-sync disabled) cache returns without locking.
        if not _needs_sync(df):
            return df

        lock = _get_sync_lock(sym)
        with lock:
            # Re-check: a concurrent request may have finished syncing already.
            df = store.load_bars(sym, source_tf)
            if _needs_sync(df):
                try:
                    store.sync_symbol(
                        sym,
                        active_provider,
                        daily_history_years=config.data.daily_history_years,
                        hourly_history_days=config.data.hourly_history_days,
                    )
                except Exception as exc:  # noqa: BLE001 - sync failures must not crash the API
                    logger.warning("On-demand sync failed for %s (%s): %s", sym, source_tf, exc)
            # Always record the attempt so a failing/holiday ticker doesn't
            # re-sync on every request.
            _last_sync_at[sym] = time.monotonic()
            return store.load_bars(sym, source_tf)

    app = FastAPI(title="Chan-Stocks API", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def _load_tf_df(
        symbol: str,
        timeframe: Timeframe,
        include_live: bool,
    ) -> tuple[pd.DataFrame, bool]:
        """Load bars for a timeframe; optionally overlay an in-memory live bar.

        Returns ``(df, has_live_bar)``. Raises 404 when no bars are available.
        """
        source_tf: Timeframe = "1Hour" if timeframe == "1Hour" else "1Day"
        df = _ensure_synced(symbol, source_tf)

        has_live_bar = False
        if include_live and active_provider is not None and source_tf == "1Day":
            try:
                live_bar = active_provider.fetch_live_bar(symbol)
            except Exception:  # noqa: BLE001 - live quote failures must not break the API
                live_bar = None
            df, has_live_bar = append_live_bar_in_memory(df, live_bar)

        if timeframe == "1Week":
            df = resample_daily_to_weekly(df)

        if df.empty:
            raise HTTPException(
                status_code=404,
                detail=f"No bars available for {symbol.upper()} ({timeframe}).",
            )
        return df, has_live_bar

    @app.get("/api/health")
    def health() -> dict:
        return {"status": "ok", "version": "0.1.0"}

    def _ensure_history_before(
        symbol: str,
        timeframe: Timeframe,
        before_ts: pd.Timestamp,
        limit: int,
    ) -> pd.DataFrame:
        """Load bars for a timeframe including older-than-cursor history.

        When fewer than `limit` bars exist strictly before `before_ts`, attempts a
        one-shot provider backfill of older history into SQLite (unless the pair is
        already known exhausted). Returns the full working dataframe.
        """
        sym = symbol.upper()
        source_tf: StoredTimeframe = "1Hour" if timeframe == "1Hour" else "1Day"

        raw_df = _ensure_synced(sym, source_tf)
        df = resample_daily_to_weekly(raw_df) if timeframe == "1Week" else raw_df

        older_count = int((df.index < before_ts).sum())
        if (
            older_count < limit
            and auto_sync
            and active_provider is not None
            and (sym, source_tf) not in _backfill_exhausted
        ):
            lock = _get_sync_lock(sym)
            with lock:
                raw_df = store.load_bars(sym, source_tf)
                earliest = store.get_earliest_timestamp(sym, source_tf)
                if earliest is not None:
                    try:
                        added = store.backfill_older_bars(
                            sym,
                            source_tf,
                            active_provider,
                            earliest,
                            years=config.data.daily_history_years,
                            hourly_days=config.data.hourly_history_days,
                        )
                        new_earliest = store.get_earliest_timestamp(sym, source_tf)
                        if (
                            added == 0
                            or new_earliest is None
                            or new_earliest >= earliest
                        ):
                            _backfill_exhausted.add((sym, source_tf))
                    except Exception as exc:  # noqa: BLE001 - provider errors must not crash the API
                        logger.warning(
                            "Older-history backfill failed for %s (%s): %s",
                            sym,
                            source_tf,
                            exc,
                        )
                        _backfill_exhausted.add((sym, source_tf))
                raw_df = store.load_bars(sym, source_tf)
                df = resample_daily_to_weekly(raw_df) if timeframe == "1Week" else raw_df
        return df

    @app.get("/api/ohlcv/{symbol}")
    def ohlcv(
        symbol: str,
        timeframe: Timeframe = "1Day",
        limit: int = 252,
        include_live: bool = False,
        before: str | None = None,
    ) -> dict:
        if before is not None:
            before_ts = _parse_before_param(before, timeframe)
            df = _ensure_history_before(symbol, timeframe, before_ts, limit)
            older = df[df.index < before_ts]
            has_live_bar = False
        else:
            df, has_live_bar = _load_tf_df(symbol, timeframe, include_live)
            older = df
        tail = older.tail(max(1, limit))
        bars = [
            {
                "time": _bar_time(ts, timeframe),
                "open": _clean_float(row["open"]),
                "high": _clean_float(row["high"]),
                "low": _clean_float(row["low"]),
                "close": _clean_float(row["close"]),
                "volume": _clean_float(row["volume"]),
            }
            for ts, row in tail.iterrows()
        ]
        source_tf = "1Hour" if timeframe == "1Hour" else "1Day"
        has_more = bool(
            len(older) > len(tail)
            or (
                len(tail) > 0
                and auto_sync
                and active_provider is not None
                and (symbol.upper(), source_tf) not in _backfill_exhausted
            )
        )
        return {
            "symbol": symbol.upper(),
            "timeframe": timeframe,
            "has_live_bar": has_live_bar,
            "has_more": has_more,
            "bars": bars,
        }

    @app.get("/api/indicators/{symbol}")
    def indicators(
        symbol: str,
        timeframe: Timeframe = "1Day",
        limit: int = 252,
        bins: int = 24,
        before: str | None = None,
    ) -> dict:
        if before is not None:
            before_ts = _parse_before_param(before, timeframe)
            df = _ensure_history_before(symbol, timeframe, before_ts, limit)
        else:
            df, _ = _load_tf_df(symbol, timeframe, include_live=False)
        # Compute indicators on the FULL dataframe so moving averages / PMO / MACD
        # remain 100% seamless across the pagination boundary.
        ind_df = compute_all_indicators(df)
        snap = extract_indicator_snapshot(
            ind_df,
            volume_profile_bins=bins,
            visible_bars=limit,
        )

        older_ind = ind_df[ind_df.index < before_ts] if before is not None else ind_df
        tail = older_ind.tail(max(1, limit))
        series_fields = [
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
        ]
        series = []
        for ts, row in tail.iterrows():
            point: dict = {"time": _bar_time(ts, timeframe)}
            for field in series_fields:
                point[field] = _clean_float(row.get(field))
            series.append(point)

        source_tf = "1Hour" if timeframe == "1Hour" else "1Day"
        has_more = bool(
            len(older_ind) > len(tail)
            or (
                len(tail) > 0
                and auto_sync
                and active_provider is not None
                and (symbol.upper(), source_tf) not in _backfill_exhausted
            )
        )
        return {
            "symbol": symbol.upper(),
            "timeframe": timeframe,
            "has_more": has_more,
            "snapshot": snap.model_dump(),
            "series": series,
        }

    @app.get("/api/chan/{symbol}")
    def chan(
        symbol: str,
        asset_class: AssetClass | None = None,
        include_live: bool = False,
    ) -> dict:
        sym = symbol.upper()
        daily_df = _ensure_synced(sym, "1Day")
        if daily_df.empty:
            raise HTTPException(status_code=404, detail=f"No daily bars for {sym}.")

        resolved_class: AssetClass | None = asset_class
        if resolved_class is None:
            for item in config.watchlist:
                if item.symbol.upper() == sym:
                    resolved_class = item.asset_class
                    break
        if resolved_class is None:
            resolved_class = "individual_stock"

        ticker_config = config.model_copy(deep=True)
        ticker_config.data.include_live_bar = include_live

        analysis = analyze_ticker(
            sym,
            resolved_class,
            store,
            active_provider,
            ticker_config,
            generate_chart=False,
        )
        return analysis.model_dump()

    @app.get("/api/backtest/{symbol}")
    def backtest(
        symbol: str,
        step: int = 5,
        warmup: int = 260,
        sgov_yield: float = 0.04,
    ) -> dict:
        """Zero-lookahead walk-forward backtest of portfolio-rule variants."""
        sym = symbol.upper()
        daily_df = _ensure_synced(sym, "1Day")
        if daily_df.empty:
            raise HTTPException(
                status_code=404,
                detail=f"No daily bars available for {sym}.",
            )
        if len(daily_df) <= warmup + max(1, step):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Not enough bars for {sym}: need more than warmup ({warmup}) "
                    f"+ step ({step}), got {len(daily_df)}."
                ),
            )
        # Cache key includes the latest bar timestamp: any new session's bar
        # (or param change) naturally misses and recomputes.
        cache_key = (
            sym,
            step,
            warmup,
            round(sgov_yield, 6),
            daily_df.index[-1].isoformat(),
        )
        with _backtest_cache_lock:
            cached = _backtest_cache.get(cache_key)
        if cached is not None:
            return cached

        report = run_walk_forward_backtest(
            daily_df,
            sym,
            step_days=step,
            warmup_bars=warmup,
            sgov_annual_yield=sgov_yield,
        )
        result = report.model_dump()
        with _backtest_cache_lock:
            if len(_backtest_cache) >= _BACKTEST_CACHE_MAX_ENTRIES:
                oldest_key = next(iter(_backtest_cache))
                del _backtest_cache[oldest_key]
            _backtest_cache[cache_key] = result
        return result

    @app.post("/api/sync/{symbol}")
    def sync_symbol(symbol: str) -> dict:
        """Force an on-demand sync of a ticker into SQLite."""
        sym = symbol.upper()
        _ensure_synced(sym, "1Day", force=True)
        daily_df = store.load_bars(sym, "1Day")
        if daily_df.empty:
            raise HTTPException(
                status_code=404,
                detail=f"No bars available for {sym} after sync.",
            )
        return {
            "symbol": sym,
            "daily_bars": len(daily_df),
            "hourly_bars": len(store.load_bars(sym, "1Hour")),
        }

    @app.post("/api/report")
    def report(body: ReportRequest | None = None) -> dict:
        req = body or ReportRequest()

        report_config = config.model_copy(deep=True)
        report_config.reporting.generate_charts_for = req.generate_charts_for

        report_env = env.model_copy(update={"llm_provider": req.llm_provider})

        result = run_morning_report(
            report_config,
            report_env,
            sync=req.sync,
            provider=provider,
            store=store,
        )
        payload = result["payload"]
        return {
            "provider_used": result["provider_used"],
            "report_path": str(result["report_path"]),
            "html_path": str(result["html_path"]),
            "json_path": str(result["json_path"]),
            "markdown": result["markdown"],
            "payload": payload.model_dump(),
        }

    @app.get("/api/reports")
    def list_reports() -> dict:
        """List saved Morning Reports (newest first) with companion-file metadata."""
        out_dir = Path(config.reporting.output_dir)
        reports: list[dict] = []
        if out_dir.exists():
            for f in sorted(out_dir.iterdir(), reverse=True):
                m = _REPORT_FILENAME_RE.match(f.name)
                if not m or not f.is_file():
                    continue
                day = m.group(1)
                reports.append(
                    {
                        "filename": f.name,
                        "date": day,
                        "has_html": (out_dir / f"{day}_morning_report.html").exists(),
                        "has_json": (out_dir / f"{day}_analysis.json").exists(),
                        "size_bytes": f.stat().st_size,
                    }
                )
        return {"reports": reports}

    @app.get("/api/reports/{filename}")
    def get_report(filename: str) -> dict:
        """Return the Markdown content of one saved Morning Report."""
        m = _REPORT_FILENAME_RE.match(filename)
        if not m:
            raise HTTPException(status_code=400, detail="Invalid report filename.")
        path = Path(config.reporting.output_dir) / filename
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Report not found.")
        return {
            "filename": filename,
            "date": m.group(1),
            "markdown": path.read_text(encoding="utf-8"),
        }

    @app.get("/api/chartlists")
    def list_chartlists() -> dict:
        chartlist_store.ensure_default_chartlist(
            [item.symbol for item in config.watchlist]
        )
        return {"chartlists": [c.model_dump() for c in chartlist_store.list_chartlists()]}

    @app.post("/api/chartlists")
    def upsert_chartlist(body: ChartListUpsert) -> dict:
        saved = chartlist_store.save_chartlist(
            body.name,
            body.symbols,
            description=body.description,
        )
        return saved.model_dump()

    @app.delete("/api/chartlists/{name}")
    def delete_chartlist(name: str) -> dict:
        deleted = chartlist_store.delete_chartlist(name)
        return {"deleted": deleted}

    @app.get("/api/symbols/search")
    def search_symbols(q: str = "") -> dict:
        """Searchable ticker catalog for the dashboard's ticker picker.

        Merges the curated `_POPULAR_SYMBOLS` list with any extra symbols already
        cached in SQLite, then filters by `q` (case-insensitive match on symbol,
        name, or category; exact and prefix symbol matches rank first). A query
        that looks like a ticker but has no match yet is offered as a "Custom"
        add-on option.
        """
        try:
            with store._connect() as conn:
                rows = conn.execute(
                    "SELECT DISTINCT symbol FROM ohlcv_bars ORDER BY symbol"
                ).fetchall()
            cached_symbols = [row[0] for row in rows if row[0]]
        except Exception:  # noqa: BLE001 - a broken cache must not break the picker
            logger.warning("Failed to list cached symbols for /api/symbols/search")
            cached_symbols = []

        options: list[dict[str, str]] = [dict(item) for item in _POPULAR_SYMBOLS]
        popular_syms = {item["symbol"].upper() for item in _POPULAR_SYMBOLS}
        for sym in cached_symbols:
            if sym.upper() not in popular_syms:
                options.append(
                    {
                        "symbol": sym,
                        "name": "Cached in database",
                        "category": "Cached",
                    }
                )

        query = q.strip()
        matches = options
        if query:
            qu = query.upper()
            ql = query.lower()

            def _rank(item: dict[str, str]) -> int:
                sym_u = item["symbol"].upper()
                if sym_u == qu:
                    return 0
                if sym_u.startswith(qu):
                    return 1
                if ql in item["name"].lower() or ql in item["category"].lower():
                    return 2
                return -1

            matches = [item for item in options if _rank(item) >= 0]
            matches.sort(key=_rank)

        if query and re.fullmatch(r"[A-Za-z][A-Za-z0-9.-]{0,9}", query):
            candidate = query.upper()
            if not any(item["symbol"].upper() == candidate for item in matches):
                matches.append(
                    {
                        "symbol": candidate,
                        "name": "Add custom ticker",
                        "category": "Custom",
                    }
                )
        return {"symbols": matches}

    return app


app = create_app()