"""Walk-forward backtester tests: zero look-ahead, metric sanity, and API endpoint."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from chan_stocks.api.server import create_app
from chan_stocks.backtest import (
    default_backtest_variants,
    run_walk_forward_backtest,
)
from chan_stocks.config import AppConfig, EnvSettings
from chan_stocks.data import MarketDataStore
from tests.conftest import FakeMarketDataProvider, make_ohlcv_from_closes, make_oscillating_series


def make_v_shape_daily_df(n_bars: int = 420) -> pd.DataFrame:
    """Deterministic OHLCV: uptrend -> sharp V-bottom pullback -> recovery -> lower-high downturn."""
    closes = np.empty(n_bars, dtype=float)
    closes[:160] = 100.0 * (1.0 + 0.004) ** np.arange(160)  # steady uptrend
    peak = closes[159]
    closes[160:200] = np.linspace(peak, peak * 0.72, 40)  # sharp V-bottom pullback
    trough = closes[199]
    closes[200:320] = np.linspace(trough, peak * 1.05, 120)  # recovery rally
    closes[320:] = np.linspace(closes[319], closes[319] * 0.80, n_bars - 320)  # lower-high downturn
    return make_ohlcv_from_closes(closes, start="2018-01-02")


@pytest.fixture
def v_shape_df() -> pd.DataFrame:
    return make_v_shape_daily_df()


def test_default_variants_contract() -> None:
    variants = default_backtest_variants()
    assert [v.name for v in variants] == [
        "buy_and_hold",
        "strategy_b_strict",
        "strategy_b_unfiltered",
        "strategy_b_zero_tol",
        "strategy_b_reclaim",
        "strategy_b_high_conviction",
        "strategy_a_core_tactical",
        "dca_stockpile_chan",
    ]


def test_backtest_returns_all_variants_and_valid_metrics(v_shape_df: pd.DataFrame) -> None:
    report = run_walk_forward_backtest(v_shape_df, "TEST", step_days=10, warmup_bars=120)

    assert report.symbol == "TEST"
    assert len(report.results) == 8
    assert [r.variant.name for r in report.results] == [
        v.name for v in default_backtest_variants()
    ]

    # buy_and_hold must match pure passive close-to-close return over the evaluated window.
    bh = next(r for r in report.results if r.variant.name == "buy_and_hold")
    start_close = float(v_shape_df["close"].iloc[120])
    end_close = float(v_shape_df["close"].iloc[-1])
    expected = (end_close / start_close - 1.0) * 100.0
    assert abs(bh.total_return_pct - expected) < 0.1

    for r in report.results:
        assert math.isfinite(r.cagr_pct)
        assert math.isfinite(r.total_return_pct)
        assert math.isfinite(r.sharpe_ratio)
        assert math.isfinite(r.xirr_pct)
        # Lump-sum runs: XIRR equals the CAGR (single deposit -> single exit).
        assert abs(r.xirr_pct - r.cagr_pct) < 0.01
        assert r.total_contributed == 100_000.0
        assert r.ending_value == pytest.approx(100_000.0 + r.net_profit, abs=0.02)
        assert r.max_drawdown_pct >= 0.0
        assert 0.0 <= r.time_in_market_pct <= 100.0
        assert r.whipsaw_exits <= r.defensive_switches
        assert len(r.equity_curve) == report.bars_evaluated
        for pt in r.equity_curve:
            assert math.isfinite(pt.equity)
            assert pt.drawdown_pct >= 0.0

    # Strategy A's 70% core is never sold: time in market can never drop below 70%.
    strat_a = next(r for r in report.results if r.variant.name == "strategy_a_core_tactical")
    assert strat_a.time_in_market_pct >= 70.0


def test_zero_lookahead_future_bars_cannot_change_past(v_shape_df: pd.DataFrame) -> None:
    """Mutating bars strictly AFTER index k must not change anything at or before k."""
    base_report = run_walk_forward_backtest(v_shape_df, "TEST", step_days=10, warmup_bars=120)

    k = 250  # a bar well past the first evaluation points
    mutated = v_shape_df.copy()
    factor = 1.0 + 0.25 * np.sin(np.arange(len(mutated) - (k + 1)) * 0.7)
    for col in ("open", "high", "low", "close"):
        arr = np.array(mutated[col].to_numpy(dtype=float), copy=True)
        arr[k + 1 :] *= factor
        mutated[col] = arr
    vol = np.array(mutated["volume"].to_numpy(dtype=float), copy=True)
    vol[k + 1 :] *= 2.0 + factor
    mutated["volume"] = vol

    mutated_report = run_walk_forward_backtest(mutated, "TEST", step_days=10, warmup_bars=120)

    cutoff = v_shape_df.index[k].strftime("%Y-%m-%d")
    assert len(base_report.results) == len(mutated_report.results)
    for base_res, mut_res in zip(base_report.results, mutated_report.results):
        assert len(base_res.equity_curve) == len(mut_res.equity_curve)
        for base_pt, mut_pt in zip(base_res.equity_curve, mut_res.equity_curve):
            if base_pt.date <= cutoff:
                # Same evaluation date -> identical close, equity, weight, and regime.
                assert base_pt == mut_pt, (
                    f"Look-ahead leak: point {base_pt.date} changed for "
                    f"{base_res.variant.name} after mutating bars after index {k}"
                )
            else:
                break


def test_insufficient_bars_raises(v_shape_df: pd.DataFrame) -> None:
    with pytest.raises(ValueError):
        run_walk_forward_backtest(v_shape_df, "TEST", step_days=10, warmup_bars=500)


def test_backtest_dynamic_start_and_end_date_preserves_warmup_and_equivalence(
    v_shape_df: pd.DataFrame,
) -> None:
    """A dynamic start/end window keeps every bar before `start_date` as warmup
    (Day 0 is already fully warmed), caps the report at `end_date`, restarts
    equity at $100k on Day 0, and stays bit-exact between the incremental and
    legacy reference paths."""
    warmup = 120
    start_idx = 220
    end_idx = 360
    start_date = v_shape_df.index[start_idx].strftime("%Y-%m-%d")
    end_date = v_shape_df.index[end_idx].strftime("%Y-%m-%d")

    report = run_walk_forward_backtest(
        v_shape_df,
        "TEST",
        step_days=10,
        warmup_bars=warmup,
        start_date=start_date,
        end_date=end_date,
    )

    # Window bounds: Day 0 on/after start_date, last evaluation on/before end_date.
    assert report.start_date >= start_date
    assert report.end_date <= end_date
    # Selectable-window metadata reflects the FULL frame, not the truncated one.
    assert report.min_start_date == v_shape_df.index[warmup].strftime("%Y-%m-%d")
    assert report.max_end_date == v_shape_df.index[-1].strftime("%Y-%m-%d")

    # Equity starts at exactly $100,000 ON Day 0 (first evaluation point).
    for r in report.results:
        assert len(r.equity_curve) == report.bars_evaluated
        assert r.equity_curve[0].equity == 100000.0
        assert r.equity_curve[0].date >= start_date
        assert r.equity_curve[-1].date <= end_date

    # Bit-exact incremental vs legacy equivalence with the window applied.
    fast = run_walk_forward_backtest(
        v_shape_df,
        "TEST",
        step_days=10,
        warmup_bars=warmup,
        start_date=start_date,
        end_date=end_date,
        _incremental=True,
    )
    legacy = run_walk_forward_backtest(
        v_shape_df,
        "TEST",
        step_days=10,
        warmup_bars=warmup,
        start_date=start_date,
        end_date=end_date,
        _incremental=False,
    )
    assert fast.model_dump() == legacy.model_dump()

    # Invalid / out-of-range windows raise ValueError.
    with pytest.raises(ValueError):
        run_walk_forward_backtest(
            v_shape_df, "TEST", step_days=10, warmup_bars=warmup, start_date="2099-01-01"
        )
    with pytest.raises(ValueError):
        run_walk_forward_backtest(
            v_shape_df, "TEST", step_days=10, warmup_bars=warmup, end_date="not-a-date"
        )


# ---------- Paycheck DCA mode ----------


def test_paycheck_dca_mode_accounting_and_xirr(v_shape_df: pd.DataFrame) -> None:
    """DCA mode: identical paychecks across variants, deposits never corrupt the
    time-weighted metrics, ending_value == total_contributed + net_profit,
    finite/reasonable XIRR, monotonic cost basis, and incremental == legacy."""
    report = run_walk_forward_backtest(
        v_shape_df,
        "TEST",
        step_days=10,
        warmup_bars=120,
        initial_capital=10_000,
        contribution_amount=1_000,
        contribution_freq="biweekly",
    )

    assert report.initial_capital == 10_000.0
    assert report.contribution_amount == 1_000.0
    assert report.contribution_freq == "biweekly"

    contributions: set[float] = set()
    for r in report.results:
        # Paychecks kept arriving well beyond the initial capital.
        assert r.total_contributed > 10_000
        assert (r.total_contributed - 10_000) % 1_000 == 0
        contributions.add(r.total_contributed)
        # Capital accounting identity (within cent rounding).
        assert abs(r.ending_value - (r.total_contributed + r.net_profit)) < 0.02
        # XIRR is finite and in a reasonable money-weighted range.
        assert math.isfinite(r.xirr_pct)
        assert -99.0 < r.xirr_pct < 1_000.0
        assert math.isfinite(r.cagr_pct) and math.isfinite(r.total_return_pct)
        # Cost basis is monotonically non-decreasing and starts at Day 0 deposit.
        contributed = [pt.contributed for pt in r.equity_curve]
        assert contributed[0] == 10_000.0
        assert all(b >= a for a, b in zip(contributed, contributed[1:]))
        assert contributed[-1] == pytest.approx(r.total_contributed, abs=0.01)
    # Every variant receives exactly the same paychecks.
    assert len(contributions) == 1

    # The stockpile variant explicitly: never sells, deploys on recovery/Buy.
    sp = next(r for r in report.results if r.variant.name == "dca_stockpile_chan")
    cv = [pt.contributed for pt in sp.equity_curve]
    assert all(b >= a for a, b in zip(cv, cv[1:]))

    # Incremental fast path matches the legacy reference bit-for-bit under DCA.
    fast = run_walk_forward_backtest(
        v_shape_df,
        "TEST",
        step_days=10,
        warmup_bars=120,
        initial_capital=10_000,
        contribution_amount=1_000,
        contribution_freq="biweekly",
        _incremental=True,
    )
    legacy = run_walk_forward_backtest(
        v_shape_df,
        "TEST",
        step_days=10,
        warmup_bars=120,
        initial_capital=10_000,
        contribution_amount=1_000,
        contribution_freq="biweekly",
        _incremental=False,
    )
    assert fast.model_dump() == legacy.model_dump()

    # Zero initial capital with paychecks: first paycheck injects on Day 0.
    zero_start = run_walk_forward_backtest(
        v_shape_df,
        "TEST",
        step_days=10,
        warmup_bars=120,
        initial_capital=0,
        contribution_amount=500,
        contribution_freq="monthly",
    )
    assert zero_start.results[0].total_contributed > 0
    assert zero_start.results[0].equity_curve[0].contributed == 500.0

    # Invalid capital combinations raise ValueError.
    with pytest.raises(ValueError):
        run_walk_forward_backtest(
            v_shape_df, "TEST", step_days=10, warmup_bars=120, initial_capital=-1
        )
    with pytest.raises(ValueError):
        run_walk_forward_backtest(
            v_shape_df,
            "TEST",
            step_days=10,
            warmup_bars=120,
            contribution_amount=-5,
        )
    with pytest.raises(ValueError):
        run_walk_forward_backtest(
            v_shape_df, "TEST", step_days=10, warmup_bars=120, initial_capital=0
        )


# ---------- API endpoint ----------


def _make_client(tmp_path: Path) -> TestClient:
    spy_df = make_oscillating_series(n_bars=1200)
    db_path = tmp_path / "market_data.db"
    store = MarketDataStore(db_path)
    store.upsert_bars("SPY", "1Day", spy_df)
    provider = FakeMarketDataProvider({"SPY": spy_df})
    config = AppConfig()
    config.data.db_path = db_path
    config.reporting.output_dir = tmp_path / "reports"
    env = EnvSettings(llm_provider="template", data_provider="yfinance")
    app = create_app(config=config, env=env, store=store, provider=provider)
    return TestClient(app)


def test_backtest_api_endpoint(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    resp = client.get("/api/backtest/SPY", params={"step": 10, "warmup": 120})
    assert resp.status_code == 200
    body = resp.json()
    assert body["symbol"] == "SPY"
    assert body["step_days"] == 10
    assert len(body["results"]) == 8
    names = [r["variant"]["name"] for r in body["results"]]
    assert names == [v.name for v in default_backtest_variants()]
    assert body["contribution_freq"] == "none"
    assert body["contribution_amount"] == 0.0
    assert body["initial_capital"] == 100_000.0
    for r in body["results"]:
        assert len(r["equity_curve"]) == body["bars_evaluated"]
        assert r["max_drawdown_pct"] >= 0.0
        assert math.isfinite(r["xirr_pct"])

    # Not enough bars -> 400.
    short = client.get("/api/backtest/SPY", params={"step": 10, "warmup": 5000})
    assert short.status_code == 400

    # Unknown symbol -> 404.
    missing = client.get("/api/backtest/ZZZZ")
    assert missing.status_code == 404


def test_backtest_api_start_date_and_invalid_range(tmp_path: Path) -> None:
    """GET /api/backtest accepts a start_date window (200, filtered report with
    window metadata) and rejects unparseable / out-of-range dates with 400."""
    client = _make_client(tmp_path)

    ok = client.get(
        "/api/backtest/SPY",
        params={"step": 10, "warmup": 120, "start_date": "2021-06-01"},
    )
    assert ok.status_code == 200
    body = ok.json()
    assert body["symbol"] == "SPY"
    assert body["start_date"] >= "2021-06-01"
    assert body["min_start_date"] is not None
    assert body["max_end_date"] is not None
    for r in body["results"]:
        assert len(r["equity_curve"]) == body["bars_evaluated"]
        assert r["equity_curve"][0]["equity"] == 100000.0
        assert r["equity_curve"][0]["date"] >= "2021-06-01"

    # Start date beyond the last cached bar -> no bars on/after -> 400.
    future = client.get(
        "/api/backtest/SPY",
        params={"step": 10, "warmup": 120, "start_date": "2099-01-01"},
    )
    assert future.status_code == 400

    # Unparseable date -> 400 (not a 500).
    bad = client.get(
        "/api/backtest/SPY",
        params={"step": 10, "warmup": 120, "start_date": "not-a-date"},
    )
    assert bad.status_code == 400


def test_backtest_api_dca_params(tmp_path: Path) -> None:
    """GET /api/backtest accepts paycheck DCA params and reports contribution
    accounting per variant."""
    client = _make_client(tmp_path)
    resp = client.get(
        "/api/backtest/SPY",
        params={
            "initial_capital": 0,
            "contribution_amount": 500,
            "contribution_freq": "monthly",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["contribution_freq"] == "monthly"
    assert body["contribution_amount"] == 500.0
    assert body["initial_capital"] == 0.0
    assert len(body["results"]) == 8
    for r in body["results"]:
        assert r["total_contributed"] > 0
        assert r["ending_value"] > 0
        assert math.isfinite(r["xirr_pct"])
        assert abs(r["ending_value"] - (r["total_contributed"] + r["net_profit"])) < 0.02

# ---------- Incremental fast path vs legacy reference equivalence ----------


def test_incremental_fast_path_matches_legacy_reference(v_shape_df: pd.DataFrame) -> None:
    """The incremental Chan tracker + cached-op fast path must produce reports
    identical to the per-prefix legacy reference path (exact zero-lookahead
    semantics, no structural drift)."""
    fast = run_walk_forward_backtest(v_shape_df, "TEST", step_days=10, warmup_bars=120)
    legacy = run_walk_forward_backtest(
        v_shape_df, "TEST", step_days=10, warmup_bars=120, _incremental=False
    )
    assert fast.model_dump() == legacy.model_dump()

    oscillating = make_oscillating_series(n_bars=600)
    fast = run_walk_forward_backtest(oscillating, "TEST", step_days=7, warmup_bars=150)
    legacy = run_walk_forward_backtest(
        oscillating, "TEST", step_days=7, warmup_bars=150, _incremental=False
    )
    assert fast.model_dump() == legacy.model_dump()

    # Volatile random walk: frequent in-week weekly-bar revisions exercise the
    # tracker snapshot/restore path. Smooth series never trigger it, and a
    # version-counter rewind there once made the op caches return stale results.
    rng = np.random.default_rng(5)
    closes_v = 100.0 * np.exp(np.cumsum(rng.normal(0.0, 0.03, 500)))
    volatile = make_ohlcv_from_closes(closes_v, start="2015-01-01")
    fast = run_walk_forward_backtest(volatile, "TEST", step_days=7, warmup_bars=150)
    legacy = run_walk_forward_backtest(
        volatile, "TEST", step_days=7, warmup_bars=150, _incremental=False
    )
    assert fast.model_dump() == legacy.model_dump()


def test_incremental_bundles_match_legacy_on_volatile_data() -> None:
    """Bundle-level equivalence on volatile data: every field the fast path
    computes must equal the legacy per-prefix reference exactly. Report-level
    equivalence is too weak — stale op-cache results can leave the equity curve
    untouched for hundreds of evaluation points before flipping a weight."""
    from chan_stocks.backtest.engine import _build_incremental_bundles, _compute_snapshot_bundle_legacy
    from chan_stocks.indicators.technical import compute_macd

    for seed in (5, 17):
        rng = np.random.default_rng(seed)
        n_bars = 500
        closes_v = 100.0 * np.exp(np.cumsum(rng.normal(0.0, 0.03, n_bars)))
        df = make_ohlcv_from_closes(closes_v, start="2015-01-01")
        prepped = df.copy()
        prepped["macd_hist"] = compute_macd(df["close"])["macd_hist"].to_numpy(dtype=float)
        prepped["sma_200"] = df["close"].rolling(200, min_periods=200).mean()

        eval_indices = list(range(200, n_bars, 7))
        variant_keys = [(0.01, False), (0.0, False), (0.01, True)]
        fast_bundles = _build_incremental_bundles(
            df, prepped, eval_indices=eval_indices, variant_keys=variant_keys
        )
        for idx in eval_indices:
            for tol, reclaim in variant_keys:
                fb = fast_bundles[(idx, tol, reclaim)]
                lb = _compute_snapshot_bundle_legacy(idx, df, tol, allow_reclaim_buy2=reclaim)
                for fi in range(6):
                    fd = fb[fi].model_dump()
                    ld = lb[fi].model_dump()
                    # The optimized snapshots intentionally omit heavy indicators
                    # (rsi/cci/pmo/volume_profile/...); every field the fast path
                    # does compute must match the reference exactly.
                    for k, v in fd.items():
                        if v is not None:
                            assert v == ld.get(k), f"seed={seed} idx={idx} tol={tol} comp{fi}.{k}: {v!r} != {ld.get(k)!r}"


def test_chan_tracker_matches_prefix_recompute(v_shape_df: pd.DataFrame) -> None:
    """_ChanStructureTracker.query() must equal a fresh merge_klines ->
    detect_fractals -> build_strokes run on the prefix at every sampled index."""
    from chan_stocks.backtest.engine import _ChanStructureTracker
    from chan_stocks.chan import build_strokes, detect_fractals, merge_klines
    from chan_stocks.indicators.technical import compute_macd

    for df in (v_shape_df, make_oscillating_series(n_bars=500)):
        macd_hist = compute_macd(df["close"])["macd_hist"].to_numpy(dtype=float)
        highs = df["high"].to_numpy(dtype=float)
        lows = df["low"].to_numpy(dtype=float)
        timestamps = [
            ts.isoformat() if hasattr(ts, "isoformat") else str(ts) for ts in df.index
        ]
        tracker = _ChanStructureTracker(macd_hist.tolist())
        sample = set(range(60, len(df), 7)) | {len(df) - 1}
        for i in range(len(df)):
            tracker.feed_bar(i, timestamps[i], highs[i], lows[i])
            if i not in sample:
                continue
            prefix = df.iloc[: i + 1]
            ref_merged = merge_klines(prefix)
            ref_fractals = detect_fractals(ref_merged)
            ref_strokes = build_strokes(ref_fractals, macd_hist[: i + 1], merged_bars=ref_merged)
            merged_count, fractals, strokes, version = tracker.query()
            assert merged_count == len(ref_merged), f"merged mismatch at {i}"
            assert [f.model_dump() for f in fractals] == [
                f.model_dump() for f in ref_fractals
            ], f"fractals mismatch at {i}"
            assert [s.model_dump() for s in strokes] == [
                s.model_dump() for s in ref_strokes
            ], f"strokes mismatch at {i}"
            assert version >= 0


def test_backtest_api_cache_is_latest_bar_keyed(tmp_path: Path) -> None:
    """Repeated GET /api/backtest returns the cached report; appending a newer
    bar changes the cache key and forces a recompute."""
    spy_df = make_oscillating_series(n_bars=800)
    db_path = tmp_path / "market_data.db"
    store = MarketDataStore(db_path)
    store.upsert_bars("SPY", "1Day", spy_df)
    provider = FakeMarketDataProvider({"SPY": spy_df})
    config = AppConfig()
    config.data.db_path = db_path
    config.reporting.output_dir = tmp_path / "reports"
    env = EnvSettings(llm_provider="template", data_provider="yfinance")
    app = create_app(
        config=config, env=env, store=store, provider=provider, auto_sync=False
    )
    client = TestClient(app)

    first = client.get("/api/backtest/SPY", params={"step": 10, "warmup": 120})
    assert first.status_code == 200
    second = client.get("/api/backtest/SPY", params={"step": 10, "warmup": 120})
    assert second.status_code == 200
    assert first.json() == second.json()  # served from the in-memory cache

    # A newer latest bar must miss the cache and recompute.
    extra = spy_df.iloc[[-1]].copy()
    extra.index = [spy_df.index[-1] + pd.Timedelta(days=1)]
    extra["close"] = extra["close"] * 1.05
    store.upsert_bars("SPY", "1Day", extra)
    third = client.get("/api/backtest/SPY", params={"step": 10, "warmup": 120})
    assert third.status_code == 200
    assert third.json()["end_date"] != first.json()["end_date"]
    assert third.json() != first.json()


def test_weekly_incremental_state_matches_reference() -> None:
    """_WeeklyIncrementalState must equal resample_daily_to_weekly + per-prefix
    merge/fractal/stroke/MACD recomputation on volatile random data (the regime
    where in-week bar revisions cannot be absorbed by inclusion merging)."""
    from chan_stocks.backtest.engine import _WeeklyIncrementalState
    from chan_stocks.chan import build_strokes, detect_fractals, merge_klines
    from chan_stocks.data import resample_daily_to_weekly
    from chan_stocks.indicators.technical import compute_macd

    for seed in (11, 23, 47):
        rng = np.random.default_rng(seed)
        n_bars = 300
        # Volatile random walk: large daily swings force frequent weekly-bar
        # revisions with non-trivial inclusion-merge outcomes.
        closes = 100.0 * np.exp(np.cumsum(rng.normal(0.0, 0.03, n_bars)))
        df = make_ohlcv_from_closes(closes, start="2020-01-01")

        wk = _WeeklyIncrementalState()
        norm_idx = pd.to_datetime(df.index, utc=True)
        opens = df["open"].to_numpy(dtype=float)
        highs = df["high"].to_numpy(dtype=float)
        lows = df["low"].to_numpy(dtype=float)
        cl = df["close"].to_numpy(dtype=float)
        vols = df["volume"].to_numpy(dtype=float)

        for i in range(n_bars):
            wk.advance(norm_idx[i], opens[i], highs[i], lows[i], cl[i], float(vols[i]))
            if (i + 1) % 37 != 0:
                continue
            prefix = df.iloc[: i + 1]
            ref_weekly = resample_daily_to_weekly(prefix)
            w_df, w_snap, w_macd_arr = wk.query()
            pd.testing.assert_frame_equal(ref_weekly, w_df, check_freq=False)

            ref_merged = merge_klines(ref_weekly)
            ref_fractals = detect_fractals(ref_merged)
            ref_macd = compute_macd(ref_weekly["close"])["macd_hist"].to_numpy(dtype=float)
            ref_strokes = build_strokes(ref_fractals, ref_macd, merged_bars=ref_merged)

            w_merged_count, w_fractals, w_strokes, _ = wk.tracker.query()
            assert w_merged_count == len(ref_merged), f"seed={seed} i={i} merged"
            assert [f.model_dump() for f in w_fractals] == [
                f.model_dump() for f in ref_fractals
            ], f"seed={seed} i={i} fractals"
            assert [s.model_dump() for s in w_strokes] == [
                s.model_dump() for s in ref_strokes
            ], f"seed={seed} i={i} strokes"
            assert np.allclose(w_macd_arr, ref_macd, equal_nan=True, atol=1e-9)

            # Latest-bar snapshot equals the reference weekly close + tail SMAs.
            ref_close = round(float(ref_weekly["close"].iloc[-1]), 4)
            assert w_snap.close == ref_close
