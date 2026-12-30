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
        "strategy_b_high_conviction",
        "strategy_a_core_tactical",
    ]


def test_backtest_returns_all_variants_and_valid_metrics(v_shape_df: pd.DataFrame) -> None:
    report = run_walk_forward_backtest(v_shape_df, "TEST", step_days=10, warmup_bars=120)

    assert report.symbol == "TEST"
    assert len(report.results) == 6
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
    assert len(body["results"]) == 6
    names = [r["variant"]["name"] for r in body["results"]]
    assert names == [v.name for v in default_backtest_variants()]
    for r in body["results"]:
        assert len(r["equity_curve"]) == body["bars_evaluated"]
        assert r["max_drawdown_pct"] >= 0.0

    # Not enough bars -> 400.
    short = client.get("/api/backtest/SPY", params={"step": 10, "warmup": 5000})
    assert short.status_code == 400

    # Unknown symbol -> 404.
    missing = client.get("/api/backtest/ZZZZ")
    assert missing.status_code == 404