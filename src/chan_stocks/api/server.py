"""FastAPI backend: OHLCV, indicator series, Chan analysis, morning report, and ChartLists."""

from __future__ import annotations

import json
import logging
import math
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Literal

import pandas as pd
import yfinance as yf
from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field

from chan_stocks.auth.google import GoogleCodeExchanger
from chan_stocks.auth.router import build_auth_dependencies, build_auth_router
from chan_stocks.backtest import run_walk_forward_backtest
from chan_stocks.config import (
    AppConfig,
    EnvSettings,
    WatchlistItem,
    load_app_config,
    load_env_settings,
)
from chan_stocks.data import (
    MarketDataProvider,
    MarketDataStore,
    append_live_bar_in_memory,
    build_data_provider,
    resample_daily_to_monthly,
    resample_daily_to_weekly,
    resample_hourly_to_2hour,
)
from chan_stocks.data.base import StoredTimeframe
from chan_stocks.data.chartlists import ChartList, ChartListStore
from chan_stocks.db.engine import create_db_engine, create_session_factory, init_db
from chan_stocks.db.models import (
    EmailSubscription,
    User,
    UserChartList,
    UserEncryptedVault,
    UserSettings,
)
from chan_stocks.db.repository import LOCAL_DEFAULT_USER_EMAIL, AppRepository
from chan_stocks.indicators import (
    IndicatorParams,
    compute_all_indicators,
    extract_indicator_snapshot,
)
from chan_stocks.models import AssetClass
from chan_stocks.pipeline import analyze_ticker, run_morning_report

logger = logging.getLogger(__name__)

Timeframe = Literal["1Month", "1Week", "1Day", "2Hour", "1Hour"]

_REPORT_FILENAME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})_morning_report\.md$")
_CHART_FILENAME_RE = re.compile(r"^[A-Za-z0-9._-]+\.png$")

SymbolSearcher = Callable[[str, int], list[dict[str, str]]]

_EXCLUDED_QUOTE_TYPES = {"OPTION", "OPTIONS"}


def _yahoo_symbol_search(query: str, max_results: int = 15) -> list[dict[str, str]]:
    """Live ticker/company lookup via Yahoo Finance (`yfinance.Search`)."""
    search = yf.Search(query, max_results=max_results, news_count=0, lists_count=0)
    quotes = getattr(search, "quotes", None) or []
    results: list[dict[str, str]] = []
    seen: set[str] = set()
    for row in quotes:
        if not isinstance(row, dict):
            continue
        sym = str(row.get("symbol") or "").strip()
        if not sym or sym.upper() in seen:
            continue
        quote_type = str(row.get("quoteType") or "").upper()
        type_disp = str(row.get("typeDisp") or "")
        if quote_type in _EXCLUDED_QUOTE_TYPES or type_disp.lower() == "option":
            continue
        seen.add(sym.upper())
        name = (
            str(row.get("shortname") or "").strip()
            or str(row.get("longname") or "").strip()
            or sym
        )
        category = type_disp.strip() or (quote_type.title() if quote_type else "Equity")
        exchange = str(row.get("exchDisp") or row.get("exchange") or "").strip()
        results.append(
            {
                "symbol": sym,
                "name": name,
                "category": category,
                "exchange": exchange,
            }
        )
    return results


class ReportRequest(BaseModel):
    sync: bool = False
    llm_provider: str = "template"
    generate_charts_for: Literal["alerts_only", "all", "none"] = "none"
    chartlist_name: str | None = None


class ChartListUpsert(BaseModel):
    name: str
    symbols: list[str] = Field(default_factory=list)
    description: str = ""


class UserSettingsUpdate(BaseModel):
    """Partial update of one user's saved preferences; only present fields change."""

    strategy_mode: Literal["strategy_a", "strategy_b"] | None = None
    max_individual_stock_pct: int | None = Field(default=None, ge=0, le=100)
    strict_weekly_sell3_filter: bool | None = None
    overlap_tolerance_pct: float | None = Field(default=None, ge=0.0, le=0.05)
    divergence_area_threshold: float | None = Field(default=None, ge=0.5, le=1.2)
    allow_reclaim_buy2: bool | None = None
    theme: Literal["light", "dark"] | None = None
    indicator_settings: dict | None = None


class SubscriptionUpsert(BaseModel):
    """Create/update the caller's scheduled-email subscription for one ChartList."""

    recipient_email: str | None = None  # defaults to the current user's email
    chartlist_name: str = "Default Watchlist"
    enabled: bool = True
    llm_mode: Literal["template", "auto"] = "template"
    schedule_time: str = "07:00"


class EncryptedVaultUpsert(BaseModel):
    """Opaque zero-knowledge vault blob (Chunk 21).

    Produced entirely in the browser via Web Crypto (PBKDF2-SHA256 → AES-256-
    GCM); the server never sees the passphrase, key, or plaintext — only these
    base64 fields, stored strictly scoped to the authenticated user.
    """

    version: int = 1
    kdf_iterations: int = 600000
    salt_b64: str
    iv_b64: str
    ciphertext_b64: str


def _serialize_chartlist(c: UserChartList) -> dict:
    return {
        "name": c.name,
        "description": c.description,
        "symbols": list(c.symbols),
        "updated_at": c.updated_at.isoformat() if c.updated_at else "",
    }


def _serialize_settings(s: UserSettings) -> dict:
    return {
        "strategy_mode": s.strategy_mode,
        "max_individual_stock_pct": s.max_individual_stock_pct,
        "strict_weekly_sell3_filter": s.strict_weekly_sell3_filter,
        "overlap_tolerance_pct": s.overlap_tolerance_pct,
        "divergence_area_threshold": s.divergence_area_threshold,
        "allow_reclaim_buy2": s.allow_reclaim_buy2,
        "theme": s.theme,
        "indicator_settings": s.indicator_settings,
        "updated_at": s.updated_at.isoformat() if s.updated_at else None,
    }


def _serialize_vault(v: UserEncryptedVault) -> dict[str, Any]:
    """Opaque vault metadata for authenticated responses; never contains plaintext."""
    return {
        "version": v.version,
        "kdf_iterations": v.kdf_iterations,
        "salt_b64": v.salt_b64,
        "iv_b64": v.iv_b64,
        "ciphertext_b64": v.ciphertext_b64,
        "updated_at": v.updated_at.isoformat() if v.updated_at else None,
    }


def _serialize_sub(sub: EmailSubscription) -> dict:
    """Subscription JSON for authenticated responses; NEVER leaks ``unsubscribe_token``."""
    return {
        "id": sub.id,
        "chartlist_name": sub.chartlist_name,
        "recipient_email": sub.recipient_email,
        "enabled": sub.enabled,
        "llm_mode": sub.llm_mode,
        "schedule_time": sub.schedule_time,
        "last_sent_at": sub.last_sent_at.isoformat() if sub.last_sent_at else None,
    }


def _apply_settings_to_config(
    base_config: AppConfig, repo: AppRepository, user_id: str
) -> AppConfig:
    """Deep-copy *base_config* with the user's saved portfolio/Chan preferences applied.

    Values are clamped into the same ranges the config schema enforces so a
    hand-edited database row can never produce an invalid analysis config.
    """
    s = repo.get_or_create_settings(user_id)
    cfg = base_config.model_copy(deep=True)
    if s.strategy_mode in ("strategy_a", "strategy_b"):
        cfg.portfolio.strategy_mode = s.strategy_mode
    cfg.portfolio.max_individual_stock_pct = max(
        0, min(100, int(s.max_individual_stock_pct))
    )
    cfg.portfolio.strict_weekly_sell3_filter = bool(s.strict_weekly_sell3_filter)
    cfg.chan.overlap_tolerance_pct = max(0.0, min(0.05, float(s.overlap_tolerance_pct)))
    cfg.chan.divergence_area_threshold = max(
        0.5, min(1.2, float(s.divergence_area_threshold))
    )
    cfg.chan.allow_reclaim_buy2 = bool(s.allow_reclaim_buy2)
    return cfg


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
    if timeframe in ("1Day", "1Week", "1Month"):
        return ts.strftime("%Y-%m-%d")
    return int(pd.Timestamp(ts).timestamp())


def _parse_before_param(before: str, timeframe: Timeframe) -> pd.Timestamp:
    """Parse a `before` pagination cursor into a UTC-aware pandas Timestamp.

    Hourly cursors are unix seconds (matching the chart's 1H time format);
    daily/weekly cursors are ISO date strings. Raises HTTP 400 when unparseable.
    """
    try:
        if timeframe in ("1Hour", "2Hour"):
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


_DEFAULT_DATABASE_URL = "sqlite:///data/chan_app.db"


def create_app(
    config: AppConfig | None = None,
    env: EnvSettings | None = None,
    store: MarketDataStore | None = None,
    provider: MarketDataProvider | None = None,
    auto_sync: bool = True,
    sync_cooldown_seconds: float = 300.0,
    symbol_searcher: SymbolSearcher | None = None,
    repo: AppRepository | None = None,
    google_exchanger: GoogleCodeExchanger | None = None,
) -> FastAPI:
    """Build the Chan-Stocks FastAPI application with injected dependencies."""
    _store_provided = store is not None
    config = config or load_app_config()
    env = env or load_env_settings()
    store = store or MarketDataStore(config.data.db_path)
    chartlist_store = ChartListStore(store.db_path)

    # Keep an injected provider (tests stay fully offline); otherwise build the
    # configured one so on-demand sync works for `chan-stocks serve`.
    active_provider: MarketDataProvider | None = (
        provider if provider is not None else build_data_provider(env)
    )
    active_symbol_searcher: SymbolSearcher | None = (
        symbol_searcher
        if symbol_searcher is not None
        else (_yahoo_symbol_search if auto_sync else None)
    )
    _search_cache: dict[str, tuple[float, list[dict[str, str]]]] = {}
    _search_cache_lock = threading.Lock()
    _SEARCH_CACHE_TTL_SECONDS = 300.0
    _SEARCH_CACHE_MAX_ENTRIES = 128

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
    _backtest_cache: dict[
        tuple[str, int, int, float, str, str, str, float, float, str], dict
    ] = {}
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

    # --- Multi-user application database (Chunk 13) -------------------------
    # An explicit repo wins; otherwise derive one from env.database_url. When a
    # store was injected (tests pointing at a tmp dir) and the URL is still the
    # dev default, keep the app DB next to it so each test gets an isolated DB.
    active_repo = repo
    if active_repo is None:
        db_url = env.database_url
        if _store_provided and db_url == _DEFAULT_DATABASE_URL:
            db_url = f"sqlite:///{store.db_path.parent / 'chan_app.db'}"
        engine = create_db_engine(db_url)
        init_db(engine)
        active_repo = AppRepository(create_session_factory(engine))

    app = FastAPI(title="Chan-Stocks API", version="0.1.0")
    app.state.repo = active_repo
    app.state.auth_deps = build_auth_dependencies(active_repo, env)
    get_optional_user, get_current_user, require_admin = app.state.auth_deps

    def _apply_user_settings_to_config(base_config: AppConfig, user_id: str) -> AppConfig:
        """Deep-copy *base_config* with this tenant's saved analysis preferences applied."""
        return _apply_settings_to_config(base_config, active_repo, user_id)
    # Cookie-capable CORS: explicit origins (plus a localhost/Tailscale/LAN regex)
    # instead of "*", because credentialed requests reject wildcard origins.
    _allowed_origins = list(
        dict.fromkeys(
            [
                env.frontend_base_url.rstrip("/"),
                "http://localhost:3000",
                "http://127.0.0.1:3000",
            ]
        )
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_allowed_origins,
        allow_origin_regex=(
            r"^https?://(localhost|127\.0\.0\.1|100\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+)(:\d+)?$"
        ),
        allow_methods=["*"],
        allow_headers=["*"],
        allow_credentials=True,
    )
    app.include_router(build_auth_router(active_repo, env, google_exchanger=google_exchanger))

    def _load_tf_df(
        symbol: str,
        timeframe: Timeframe,
        include_live: bool,
    ) -> tuple[pd.DataFrame, bool]:
        """Load bars for a timeframe; optionally overlay an in-memory live bar.

        Returns ``(df, has_live_bar)``. Raises 404 when no bars are available.
        """
        source_tf: StoredTimeframe = "1Hour" if timeframe in ("1Hour", "2Hour") else "1Day"
        df = _ensure_synced(symbol, source_tf)

        has_live_bar = False
        if include_live and active_provider is not None and source_tf == "1Day":
            try:
                live_bar = active_provider.fetch_live_bar(symbol)
            except Exception:  # noqa: BLE001 - live quote failures must not break the API
                live_bar = None
            df, has_live_bar = append_live_bar_in_memory(df, live_bar)

        if timeframe == "1Month":
            df = resample_daily_to_monthly(df)
        elif timeframe == "1Week":
            df = resample_daily_to_weekly(df)
        elif timeframe == "2Hour":
            df = resample_hourly_to_2hour(df)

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
        source_tf: StoredTimeframe = "1Hour" if timeframe in ("1Hour", "2Hour") else "1Day"

        def _resample(raw: pd.DataFrame) -> pd.DataFrame:
            if timeframe == "1Month":
                return resample_daily_to_monthly(raw)
            if timeframe == "1Week":
                return resample_daily_to_weekly(raw)
            if timeframe == "2Hour":
                return resample_hourly_to_2hour(raw)
            return raw

        raw_df = _ensure_synced(sym, source_tf)
        df = _resample(raw_df)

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
                df = _resample(raw_df)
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
        source_tf = "1Hour" if timeframe in ("1Hour", "2Hour") else "1Day"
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
        ema_period: int = 21,
        sma1_period: int = 50,
        sma2_period: int = 120,
        sma3_period: int = 200,
        pmo_roc: int = 35,
        pmo_smooth: int = 20,
        pmo_signal: int = 10,
        macd_fast: int = 12,
        macd_slow: int = 26,
        macd_signal: int = 9,
        rsi_period: int = 14,
        cci_period: int = 20,
        stoch_k: int = 14,
        stoch_smooth: int = 3,
        stoch_d: int = 3,
        stoch_rsi_period: int = 14,
    ) -> dict:
        def _clamp(val: int, lo: int = 2, hi: int = 500) -> int:
            return max(lo, min(hi, int(val)))

        ind_params = IndicatorParams(
            ema_period=_clamp(ema_period),
            sma1_period=_clamp(sma1_period),
            sma2_period=_clamp(sma2_period),
            sma3_period=_clamp(sma3_period),
            pmo_roc=_clamp(pmo_roc),
            pmo_smooth=_clamp(pmo_smooth),
            pmo_signal=_clamp(pmo_signal, lo=1),
            macd_fast=_clamp(macd_fast),
            macd_slow=_clamp(macd_slow),
            macd_signal=_clamp(macd_signal, lo=1),
            rsi_period=_clamp(rsi_period),
            cci_period=_clamp(cci_period),
            stoch_k=_clamp(stoch_k),
            stoch_smooth=_clamp(stoch_smooth, lo=1),
            stoch_d=_clamp(stoch_d, lo=1),
            stoch_rsi_period=_clamp(stoch_rsi_period),
        )
        if before is not None:
            before_ts = _parse_before_param(before, timeframe)
            df = _ensure_history_before(symbol, timeframe, before_ts, limit)
        else:
            df, _ = _load_tf_df(symbol, timeframe, include_live=False)
        # Compute indicators on the FULL dataframe so moving averages / PMO / MACD
        # remain 100% seamless across the pagination boundary.
        ind_df = compute_all_indicators(df, params=ind_params)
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

        source_tf = "1Hour" if timeframe in ("1Hour", "2Hour") else "1Day"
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
        current_user: User = Depends(get_current_user),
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

        # Each tenant's saved Chan & portfolio settings govern their analysis.
        ticker_config = _apply_user_settings_to_config(config, current_user.id)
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
        initial_capital: float = 100_000.0,
        contribution_amount: float = 0.0,
        contribution_freq: Literal["none", "weekly", "biweekly", "monthly"] = "none",
        start_date: str | None = None,
        end_date: str | None = None,
        current_user: User = Depends(get_current_user),
    ) -> dict:
        """Zero-lookahead walk-forward backtest of portfolio-rule variants.

        Paycheck DCA mode: `contribution_amount` > 0 with `contribution_freq`
        != "none" adds scheduled paychecks to the SGOV sleeve mid-window.
        """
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
        # (or param change / selected date window) naturally misses and recomputes.
        cache_key = (
            sym,
            step,
            warmup,
            round(sgov_yield, 6),
            daily_df.index[-1].isoformat(),
            start_date or "",
            end_date or "",
            round(float(initial_capital), 6),
            round(float(contribution_amount), 6),
            contribution_freq,
        )
        with _backtest_cache_lock:
            cached = _backtest_cache.get(cache_key)
        if cached is not None:
            return cached

        try:
            report = run_walk_forward_backtest(
                daily_df,
                sym,
                step_days=step,
                warmup_bars=warmup,
                sgov_annual_yield=sgov_yield,
                initial_capital=initial_capital,
                contribution_amount=contribution_amount,
                contribution_freq=contribution_freq,
                start_date=start_date,
                end_date=end_date,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        result = report.model_dump()
        with _backtest_cache_lock:
            if len(_backtest_cache) >= _BACKTEST_CACHE_MAX_ENTRIES:
                oldest_key = next(iter(_backtest_cache))
                del _backtest_cache[oldest_key]
            _backtest_cache[cache_key] = result
        return result

    @app.post("/api/sync/{symbol}")
    def sync_symbol(
        symbol: str,
        current_user: User = Depends(get_current_user),
    ) -> dict:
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
    def report(
        body: ReportRequest | None = None,
        current_user: User = Depends(get_current_user),
    ) -> dict:
        req = body or ReportRequest()

        # The requesting tenant's saved settings govern their report analysis.
        report_config = _apply_user_settings_to_config(config, current_user.id)
        report_config.reporting.generate_charts_for = req.generate_charts_for

        user_chartlists = active_repo.list_chartlists(current_user.id)
        chosen_chartlist = None
        if req.chartlist_name:
            chosen_chartlist = next(
                (c for c in user_chartlists if c.name == req.chartlist_name),
                None,
            )
            if chosen_chartlist is None:
                raise HTTPException(status_code=404, detail="ChartList not found.")
        elif user_chartlists:
            # Prefer the user's saved Default Watchlist over static config.yaml.
            chosen_chartlist = next(
                (c for c in user_chartlists if c.name == "Default Watchlist"),
                None,
            )

        if chosen_chartlist is not None and chosen_chartlist.symbols:
            asset_class_by_symbol = {
                item.symbol.upper(): item.asset_class for item in config.watchlist
            }
            report_config.watchlist = [
                WatchlistItem(
                    symbol=sym,
                    asset_class=asset_class_by_symbol.get(sym.upper(), "individual_stock"),
                )
                for sym in chosen_chartlist.symbols
            ]
        resolved_chartlist_name = (
            chosen_chartlist.name
            if chosen_chartlist is not None
            else (req.chartlist_name or "Default Watchlist")
        )

        report_env = env.model_copy(update={"llm_provider": req.llm_provider})

        result = run_morning_report(
            report_config,
            report_env,
            sync=req.sync,
            provider=provider,
            store=store,
        )
        payload = result["payload"]

        html_file = Path(result["html_path"])
        saved_report = active_repo.save_report(
            current_user.id,
            report_date=(payload.as_of or payload.generated_at)[:10],
            chartlist_name=resolved_chartlist_name,
            provider_used=result["provider_used"],
            markdown=result["markdown"],
            html=html_file.read_text(encoding="utf-8") if html_file.is_file() else "",
            payload=payload.model_dump(),
        )

        return {
            "report_id": saved_report.id,
            "provider_used": result["provider_used"],
            "report_path": str(result["report_path"]),
            "html_path": str(result["html_path"]),
            "json_path": str(result["json_path"]),
            "markdown": result["markdown"],
            "payload": payload.model_dump(),
        }

    @app.get("/api/reports")
    def list_reports(current_user: User = Depends(get_current_user)) -> dict:
        """List the caller's saved Morning Reports (newest first) with metadata."""
        reports: list[dict] = [
            {
                "id": r.id,
                "filename": r.id,
                "date": r.report_date,
                "chartlist_name": r.chartlist_name,
                "provider_used": r.provider_used,
                "has_html": bool(r.html),
                "has_json": bool(r.payload),
                "size_bytes": len(r.markdown.encode("utf-8")),
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in active_repo.list_reports(current_user.id)
        ]

        # Legacy local-dev compatibility ONLY: the implicit local admin (and only
        # when auth is not required) also sees pre-multi-user disk reports. Real
        # authenticated users NEVER read from the shared disk directory.
        if not env.auth_required and current_user.email == LOCAL_DEFAULT_USER_EMAIL:
            out_dir = Path(config.reporting.output_dir)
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

    @app.get("/api/reports/charts/{filename}")
    def get_report_chart(
        filename: str,
        current_user: User = Depends(get_current_user),
    ) -> FileResponse:
        """Serve one annotated chart PNG attached to a saved Morning Report.

        Registered BEFORE `/api/reports/{report_ref}` so the two-segment
        `/charts/` path always wins the route match. Filenames are validated
        against a strict allowlist regex and the resolved path must stay inside
        the reporting output directory (no traversal, no absolute escapes).
        """
        if not _CHART_FILENAME_RE.match(filename):
            raise HTTPException(status_code=400, detail="Invalid chart filename.")
        out_dir = Path(config.reporting.output_dir)
        resolved_root = out_dir.resolve()
        # Charts normally live in <output_dir>/charts/, but fall back to the
        # output directory root for reports stored directly there.
        candidates = (out_dir / "charts" / filename, out_dir / filename)
        for candidate in candidates:
            resolved = candidate.resolve()
            if resolved.is_file() and resolved.is_relative_to(resolved_root):
                return FileResponse(resolved, media_type="image/png")
        raise HTTPException(status_code=404, detail="Chart image not found.")

    @app.get("/api/reports/{report_ref}")
    def get_report(
        report_ref: str,
        current_user: User = Depends(get_current_user),
    ) -> dict:
        """Return the Markdown content of one of the caller's saved Morning Reports."""
        r = active_repo.get_report(current_user.id, report_ref)
        if r is not None:
            return {
                "id": r.id,
                "filename": r.id,
                "date": r.report_date,
                "chartlist_name": r.chartlist_name,
                "provider_used": r.provider_used,
                "markdown": r.markdown,
                "payload": r.payload or None,
            }

        # Legacy local-dev disk fallback for the implicit local admin only.
        if not env.auth_required and current_user.email == LOCAL_DEFAULT_USER_EMAIL:
            m = _REPORT_FILENAME_RE.match(report_ref)
            if not m:
                raise HTTPException(status_code=400, detail="Invalid report filename.")
            path = Path(config.reporting.output_dir) / report_ref
            if not path.is_file():
                raise HTTPException(status_code=404, detail="Report not found.")
            # Companion deterministic JSON snapshot powers the Visual Digest.
            payload: dict | None = None
            json_path = Path(config.reporting.output_dir) / f"{m.group(1)}_analysis.json"
            if json_path.is_file():
                try:
                    payload = json.loads(json_path.read_text(encoding="utf-8"))
                except (json.JSONDecodeError, OSError):
                    payload = None
            return {
                "filename": report_ref,
                "date": m.group(1),
                "markdown": path.read_text(encoding="utf-8"),
                "payload": payload,
            }

        # Strictly hides other tenants' reports (and bogus refs) behind a 404.
        raise HTTPException(status_code=404, detail="Report not found.")

    @app.get("/api/chartlists")
    def list_chartlists(current_user: User = Depends(get_current_user)) -> dict:
        # One-time migration: local-dev users keep their pre-multi-user watchlists
        # by copying legacy ChartListStore rows into the tenant DB on first use.
        if (
            not env.auth_required
            and current_user.email == LOCAL_DEFAULT_USER_EMAIL
            and not active_repo.list_chartlists(current_user.id)
        ):
            for legacy in chartlist_store.list_chartlists():
                active_repo.save_chartlist(
                    current_user.id,
                    legacy.name,
                    legacy.symbols,
                    description=legacy.description,
                )

        active_repo.ensure_default_chartlist(
            current_user.id, [item.symbol for item in config.watchlist]
        )
        return {
            "chartlists": [
                _serialize_chartlist(c)
                for c in active_repo.list_chartlists(current_user.id)
            ]
        }

    @app.post("/api/chartlists")
    def upsert_chartlist(
        body: ChartListUpsert,
        current_user: User = Depends(get_current_user),
    ) -> dict:
        saved = active_repo.save_chartlist(
            current_user.id,
            body.name,
            body.symbols,
            description=body.description,
        )
        return _serialize_chartlist(saved)

    @app.delete("/api/chartlists/{name}")
    def delete_chartlist(
        name: str,
        current_user: User = Depends(get_current_user),
    ) -> dict:
        deleted = active_repo.delete_chartlist(current_user.id, name)
        return {"deleted": deleted}

    # ------------------------------------------------- per-user settings (Chunk 14)

    @app.get("/api/settings")
    def get_settings(current_user: User = Depends(get_current_user)) -> dict:
        return _serialize_settings(active_repo.get_or_create_settings(current_user.id))

    @app.put("/api/settings")
    def update_settings(
        body: UserSettingsUpdate,
        current_user: User = Depends(get_current_user),
    ) -> dict:
        updated = active_repo.update_settings(
            current_user.id, **body.model_dump(exclude_none=True)
        )
        return _serialize_settings(updated)

    # --------------------------------------- email subscriptions (Chunk 14)

    @app.get("/api/subscriptions")
    def list_subscriptions(current_user: User = Depends(get_current_user)) -> dict:
        return {
            "subscriptions": [
                _serialize_sub(s) for s in active_repo.list_subscriptions(current_user.id)
            ]
        }

    @app.post("/api/subscriptions")
    def upsert_subscription(
        body: SubscriptionUpsert,
        current_user: User = Depends(get_current_user),
    ) -> dict:
        email = (body.recipient_email or current_user.email).strip()
        if "@" not in email:
            raise HTTPException(
                status_code=400, detail="Please provide a valid email address."
            )
        sub = active_repo.upsert_subscription(
            current_user.id,
            recipient_email=email,
            chartlist_name=body.chartlist_name.strip() or "Default Watchlist",
            enabled=body.enabled,
            llm_mode=body.llm_mode,
            schedule_time=body.schedule_time,
        )
        return _serialize_sub(sub)

    @app.delete("/api/subscriptions/{sub_id}")
    def delete_subscription(
        sub_id: str,
        current_user: User = Depends(get_current_user),
    ) -> dict:
        deleted = active_repo.delete_subscription(current_user.id, sub_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Subscription not found.")
        return {"deleted": True}

    @app.get("/api/subscriptions/unsubscribe/{token}")
    def unsubscribe(token: str) -> HTMLResponse:
        """Public 1-click unsubscribe from an email link; no authentication."""
        if not active_repo.disable_by_unsubscribe_token(token):
            return HTMLResponse(
                "<h1>Invalid or already-unsubscribed link</h1>", status_code=404
            )
        return HTMLResponse(
            "<h1>Unsubscribed</h1>"
            "<p>You have been unsubscribed from Chan Stocks Morning Reports.</p>",
            status_code=200,
        )

    # --------------------- zero-knowledge encrypted vault (Chunk 21)

    @app.get("/api/vault")
    def get_vault(current_user: User = Depends(get_current_user)) -> dict:
        """Whether the caller has a cloud vault backup, plus its opaque metadata."""
        vault = active_repo.get_encrypted_vault(current_user.id)
        if vault is None:
            return {"exists": False, "vault": None}
        return {"exists": True, "vault": _serialize_vault(vault)}

    @app.put("/api/vault")
    def put_vault(
        body: EncryptedVaultUpsert,
        current_user: User = Depends(get_current_user),
    ) -> dict:
        if body.version != 1:
            raise HTTPException(
                status_code=400, detail="Unsupported vault version — only version 1 is accepted."
            )
        if not 100_000 <= body.kdf_iterations <= 5_000_000:
            raise HTTPException(
                status_code=400,
                detail="kdf_iterations must be between 100000 and 5000000.",
            )
        if not body.salt_b64.strip() or len(body.salt_b64) > 128:
            raise HTTPException(
                status_code=400, detail="salt_b64 must be 1–128 characters."
            )
        if not body.iv_b64.strip() or len(body.iv_b64) > 64:
            raise HTTPException(
                status_code=400, detail="iv_b64 must be 1–64 characters."
            )
        if not body.ciphertext_b64.strip() or len(body.ciphertext_b64) > 512_000:
            raise HTTPException(
                status_code=400,
                detail="ciphertext_b64 must be 1–512000 characters.",
            )
        saved = active_repo.upsert_encrypted_vault(
            current_user.id,
            version=body.version,
            kdf_iterations=body.kdf_iterations,
            salt_b64=body.salt_b64,
            iv_b64=body.iv_b64,
            ciphertext_b64=body.ciphertext_b64,
        )
        return {"exists": True, "vault": _serialize_vault(saved)}

    @app.delete("/api/vault")
    def delete_vault(current_user: User = Depends(get_current_user)) -> dict:
        deleted = active_repo.delete_encrypted_vault(current_user.id)
        return {"deleted": deleted}

    @app.get("/api/symbols/search")
    def search_symbols(q: str = "") -> dict:
        """Live online ticker/company search via Yahoo Finance + cached SQLite symbols.

        When `q` is empty, returns tickers already cached in SQLite so the user
        can quickly pick recently viewed symbols without a static catalog. When
        `q` is non-empty, runs a live online lookup (cached in-memory for 5 min),
        merges any matching locally cached symbols, and appends a fallback
        "Custom" ticker option if `q` looks like a ticker not yet in results.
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

        query = q.strip()
        if not query:
            return {
                "source": "cached",
                "symbols": [
                    {
                        "symbol": sym,
                        "name": "Cached in database",
                        "category": "Cached",
                        "exchange": "",
                    }
                    for sym in cached_symbols
                ],
            }

        matches: list[dict[str, str]] = []
        source: Literal["live", "cached"] = "cached"
        cache_key = query.lower()

        if active_symbol_searcher is not None:
            now_mono = time.monotonic()
            cached_hit: list[dict[str, str]] | None = None
            with _search_cache_lock:
                entry = _search_cache.get(cache_key)
                if entry is not None and (now_mono - entry[0]) < _SEARCH_CACHE_TTL_SECONDS:
                    cached_hit = list(entry[1])

            if cached_hit is not None:
                matches = cached_hit
                source = "live"
            else:
                try:
                    live_results = active_symbol_searcher(query, 15)
                    matches = list(live_results)
                    source = "live"
                    with _search_cache_lock:
                        if len(_search_cache) >= _SEARCH_CACHE_MAX_ENTRIES:
                            oldest = next(iter(_search_cache))
                            _search_cache.pop(oldest, None)
                        _search_cache[cache_key] = (now_mono, list(live_results))
                except Exception as exc:  # noqa: BLE001 - fall back cleanly if offline
                    logger.warning("Online symbol search failed for %r: %s", query, exc)

        # Merge any matching locally cached symbols not already returned online.
        seen = {item["symbol"].upper() for item in matches}
        qu = query.upper()
        for sym in cached_symbols:
            sym_u = sym.upper()
            if sym_u not in seen and qu in sym_u:
                seen.add(sym_u)
                matches.append(
                    {
                        "symbol": sym,
                        "name": "Cached in database",
                        "category": "Cached",
                        "exchange": "",
                    }
                )

        if re.fullmatch(r"[A-Za-z][A-Za-z0-9.=^-]{0,11}", query):
            candidate = qu
            if candidate not in seen:
                matches.append(
                    {
                        "symbol": candidate,
                        "name": "Add custom ticker",
                        "category": "Custom",
                        "exchange": "",
                    }
                )
        return {"source": source, "symbols": matches}

    return app


app = create_app()