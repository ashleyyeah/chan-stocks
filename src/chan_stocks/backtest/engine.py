"""Zero-lookahead walk-forward historical backtester for Chan Theory portfolio rules.

Evaluates configurable portfolio-rule variants (textbook baseline + alternatives)
over cached daily bars using strictly causal evaluation: the decision made at an
evaluation index `idx` is computed from `daily_df.iloc[: idx + 1]` only, and is
then applied to the forward return between consecutive evaluation points.
"""

from __future__ import annotations

import math
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field

from chan_stocks.chan import analyze_chan_structure, evaluate_interval_nesting
from chan_stocks.config import PortfolioConfig
from chan_stocks.data import resample_daily_to_weekly
from chan_stocks.indicators import compute_all_indicators, extract_indicator_snapshot
from chan_stocks.models import (
    AssetClass,
    ChanTimeframeAnalysis,
    IndicatorSnapshot,
    IntervalNestingResult,
    PivotLevels,
)
from chan_stocks.portfolio import compute_pivot_levels, evaluate_portfolio_rules

# Snapshot extraction tuning for backtest speed (small volume profile, short window).
_SNAPSHOT_BINS = 12
_SNAPSHOT_VISIBLE_BARS = 120

# SPEC Section 5 weight tables: macro regime -> target equity weight.
_WEIGHTS_STRATEGY_B = {
    "weekly_uptrend": 0.70,
    "weekly_zhongshu_chop": 0.50,
    "weekly_downtrend": 0.10,
}
# Strategy A: 70% core is never sold; only the 30% tactical sleeve is re-deployed.
_WEIGHTS_STRATEGY_A = {
    "weekly_uptrend": 1.00,        # 70% core + 30% tactical fully invested
    "weekly_zhongshu_chop": 0.85,  # 70% core + 15% tactical
    "weekly_downtrend": 0.70,      # 70% core untouched, 30% tactical in SGOV
}

# V-bottom / Weekly ZD reclaim re-entry weights in from a near-full-cash position.
_RECLAIM_WEIGHT = 0.50
_RECLAIM_MAX_PREV_WEIGHT = 0.15
_RECLAIM_SIGNALS = {"buy_2", "buy_3", "zhongshu_expansion"}


class BacktestVariant(BaseModel):
    """One portfolio-rule configuration evaluated by the walk-forward backtest."""

    name: str
    description: str = ""
    strategy_mode: Literal["strategy_a", "strategy_b", "buy_and_hold"] = "strategy_b"
    strict_weekly_sell3_filter: bool = True
    overlap_tolerance_pct: float = Field(default=0.01, ge=0.0, le=0.05)
    allow_zhongshu_reclaim_buy2: bool = False
    # Optional regime weight overrides (else fall back to the strategy tables).
    uptrend_weight: float | None = Field(default=None, ge=0.0, le=1.0)
    chop_weight: float | None = Field(default=None, ge=0.0, le=1.0)
    downtrend_weight: float | None = Field(default=None, ge=0.0, le=1.0)


class EquityPoint(BaseModel):
    """Equity-curve sample at one walk-forward evaluation index."""

    date: str
    close: float
    equity: float
    # Positive magnitude of the peak-to-trough drawdown at this point (e.g. 14.2).
    drawdown_pct: float
    # Target equity weight decided at this evaluation index (applied forward).
    equity_weight: float
    macro_regime: str


class BacktestVariantResult(BaseModel):
    """Performance metrics for one variant over the full walk-forward window."""

    variant: BacktestVariant
    total_return_pct: float
    cagr_pct: float
    # Positive magnitude of the maximum drawdown (e.g. 14.2 means -14.2%).
    max_drawdown_pct: float
    sharpe_ratio: float
    calmar_ratio: float
    time_in_market_pct: float
    defensive_switches: int
    whipsaw_exits: int
    trades_count: int
    equity_curve: list[EquityPoint] = Field(default_factory=list)


class BacktestReport(BaseModel):
    """Full walk-forward backtest report for one symbol across all variants."""

    symbol: str
    start_date: str
    end_date: str
    bars_evaluated: int
    step_days: int
    sgov_annual_yield: float
    results: list[BacktestVariantResult] = Field(default_factory=list)


def default_backtest_variants() -> list[BacktestVariant]:
    """The 6 textbook + alternative variants evaluated by default."""
    return [
        BacktestVariant(
            name="buy_and_hold",
            description="100% passive benchmark",
            strategy_mode="buy_and_hold",
        ),
        BacktestVariant(
            name="strategy_b_strict",
            description="Textbook Strategy B (70/50/10) + Strict Weekly 3rd Sell filter",
            strategy_mode="strategy_b",
            strict_weekly_sell3_filter=True,
            overlap_tolerance_pct=0.01,
        ),
        BacktestVariant(
            name="strategy_b_unfiltered",
            description="Strategy B without Strict Weekly 3rd Sell filter (whipsaw benchmark)",
            strategy_mode="strategy_b",
            strict_weekly_sell3_filter=False,
            overlap_tolerance_pct=0.01,
        ),
        BacktestVariant(
            name="strategy_b_zero_tol",
            description="Strategy B + Strict filter + 0.0% strict textbook boundary tolerance",
            strategy_mode="strategy_b",
            strict_weekly_sell3_filter=True,
            overlap_tolerance_pct=0.0,
        ),
        BacktestVariant(
            name="strategy_b_high_conviction",
            description="Higher-exposure Strategy B (90/60/10) + Strict filter",
            strategy_mode="strategy_b",
            strict_weekly_sell3_filter=True,
            overlap_tolerance_pct=0.01,
            uptrend_weight=0.90,
            chop_weight=0.60,
            downtrend_weight=0.10,
        ),
        BacktestVariant(
            name="strategy_a_core_tactical",
            description="Strategy A (70% core untouched + 30% tactical sleeve: 100/85/70) + Strict filter",
            strategy_mode="strategy_a",
            strict_weekly_sell3_filter=True,
            overlap_tolerance_pct=0.01,
        ),
    ]


def _fmt_date(ts: object) -> str:
    return pd.Timestamp(ts).strftime("%Y-%m-%d")


SnapshotBundle = tuple[
    ChanTimeframeAnalysis,  # weekly_chan
    ChanTimeframeAnalysis,  # daily_chan
    IndicatorSnapshot,      # weekly_snap
    IndicatorSnapshot,      # daily_snap
    IntervalNestingResult,  # nesting
    PivotLevels,            # pivots
]


def _compute_snapshot_bundle(
    idx: int,
    daily_df: pd.DataFrame,
    overlap_tolerance_pct: float,
) -> SnapshotBundle:
    """Compute all analysis artifacts using ONLY bars up to and including `idx`.

    Strict zero look-ahead: the prefix slice guarantees no future bar can leak
    into indicators, Chan structure, interval nesting, or pivot levels.
    """
    prefix = daily_df.iloc[: idx + 1]
    weekly = resample_daily_to_weekly(prefix)

    daily_ind = compute_all_indicators(prefix)
    weekly_ind = compute_all_indicators(weekly) if not weekly.empty else weekly

    daily_snap = extract_indicator_snapshot(
        daily_ind,
        volume_profile_bins=_SNAPSHOT_BINS,
        visible_bars=_SNAPSHOT_VISIBLE_BARS,
    )
    if weekly_ind.empty:
        # Degenerate warmup with no full weekly bar yet: neutral fallback state.
        weekly_snap = IndicatorSnapshot(timestamp=daily_snap.timestamp, close=daily_snap.close)
        weekly_chan = ChanTimeframeAnalysis(
            timeframe="1Week", merged_bar_count=0, fractal_count=0, stroke_count=0
        )
    else:
        weekly_snap = extract_indicator_snapshot(
            weekly_ind,
            volume_profile_bins=_SNAPSHOT_BINS,
            visible_bars=_SNAPSHOT_VISIBLE_BARS,
        )
        weekly_chan = analyze_chan_structure(
            weekly_ind, "1Week", overlap_tolerance_pct=overlap_tolerance_pct
        )

    daily_chan = analyze_chan_structure(
        daily_ind, "1Day", overlap_tolerance_pct=overlap_tolerance_pct
    )
    nesting = evaluate_interval_nesting(weekly_chan, daily_chan, weekly_snap, daily_snap)
    pivots = compute_pivot_levels(weekly_chan, daily_chan, daily_snap)
    return weekly_chan, daily_chan, weekly_snap, daily_snap, nesting, pivots


def _decide_variant_weight(
    variant: BacktestVariant,
    symbol: str,
    asset_class: AssetClass,
    prev_weight: float,
    bundle: SnapshotBundle,
) -> tuple[float, str]:
    """Target equity weight + macro regime for one evaluation point.

    Uses only the (already zero-lookahead) cached analysis bundle.
    """
    weekly_chan, daily_chan, weekly_snap, daily_snap, nesting, pivots = bundle

    config = PortfolioConfig(
        strategy_mode=variant.strategy_mode,  # type: ignore[arg-type]
        strict_weekly_sell3_filter=variant.strict_weekly_sell3_filter,
    )
    directive = evaluate_portfolio_rules(
        symbol,
        asset_class,
        weekly_chan,
        daily_chan,
        weekly_snap,
        daily_snap,
        nesting,
        pivots,
        config,
    )
    regime = directive.macro_regime

    # Regime-specific override on the variant wins; else fall back to strategy tables.
    overrides = {
        "weekly_uptrend": variant.uptrend_weight,
        "weekly_zhongshu_chop": variant.chop_weight,
        "weekly_downtrend": variant.downtrend_weight,
    }
    if overrides.get(regime) is not None:
        weight = float(overrides[regime])
    else:
        weights = (
            _WEIGHTS_STRATEGY_A
            if variant.strategy_mode == "strategy_a"
            else _WEIGHTS_STRATEGY_B
        )
        weight = weights.get(regime, 0.50)

    # V-bottom / Weekly ZD reclaim re-entry: step back up from near-cash when the
    # weekly Zhongshu is reclaimed and a daily Buy-2/Buy-3/expansion signal fires.
    if (
        variant.allow_zhongshu_reclaim_buy2
        and prev_weight <= _RECLAIM_MAX_PREV_WEIGHT
        and weekly_chan.active_zhongshu is not None
        and float(daily_snap.close) >= weekly_chan.active_zhongshu.zd
        and daily_chan.latest_signal is not None
        and daily_chan.latest_signal.signal_type in _RECLAIM_SIGNALS
    ):
        weight = _RECLAIM_WEIGHT

    return weight, regime


def run_walk_forward_backtest(
    daily_df: pd.DataFrame,
    symbol: str,
    asset_class: AssetClass = "core_etf",
    variants: list[BacktestVariant] | None = None,
    step_days: int = 5,
    warmup_bars: int = 260,
    initial_capital: float = 100_000.0,
    sgov_annual_yield: float = 0.04,
) -> BacktestReport:
    """Walk-forward backtest of portfolio-rule variants with strict zero look-ahead.

    Evaluation indices are pre-computed from `warmup_bars` forward at `step_days`
    (always including the final bar). At each index, analysis runs on the prefix
    slice only; the decision made at `idx_prev` is applied to the forward return
    into `idx_curr`, with cash accruing the SGOV yield prorated by calendar days.
    """
    if daily_df is None or daily_df.empty:
        raise ValueError("daily_df must be a non-empty DataFrame of daily bars.")
    if len(daily_df) <= warmup_bars + max(1, step_days):
        raise ValueError(
            f"Not enough bars for backtest: need > warmup_bars ({warmup_bars}) "
            f"+ step_days ({step_days}), got {len(daily_df)}."
        )

    step = max(1, int(step_days))
    variants = list(variants) if variants is not None else default_backtest_variants()

    # Strict zero look-ahead: pre-compute evaluation indices from the full length.
    eval_indices = list(range(warmup_bars, len(daily_df), step))
    if eval_indices[-1] != len(daily_df) - 1:
        eval_indices.append(len(daily_df) - 1)

    closes = daily_df["close"].to_numpy(dtype=float)
    timestamps = daily_df.index

    needs_analysis = any(v.strategy_mode != "buy_and_hold" for v in variants)
    # Cache analysis artifacts per (idx, overlap_tolerance_pct) so variants that
    # share a tolerance never recompute indicators / Chan structure for an index.
    cache: dict[tuple[int, float], SnapshotBundle] = {}

    def _bundle(idx: int, tol: float) -> SnapshotBundle:
        key = (idx, tol)
        if key not in cache:
            cache[key] = _compute_snapshot_bundle(idx, daily_df, tol)
        return cache[key]

    results: list[BacktestVariantResult] = []

    for variant in variants:
        # --- Decisions: one causal decision per evaluation index ---
        decisions: list[tuple[int, float, str]] = []  # (idx, weight, regime)
        prev_weight = 0.0
        for idx in eval_indices:
            if variant.strategy_mode == "buy_and_hold":
                decisions.append((idx, 1.0, "buy_and_hold"))
                continue
            bundle = _bundle(idx, variant.overlap_tolerance_pct)
            weight, regime = _decide_variant_weight(
                variant, symbol.upper(), asset_class, prev_weight, bundle
            )
            decisions.append((idx, weight, regime))
            prev_weight = weight

        # --- Equity walk: apply decision at idx_prev to (idx_prev, idx_curr] ---
        equity = float(initial_capital)
        peak = equity
        curve: list[EquityPoint] = []
        period_rets: list[float] = []
        trades_count = 0
        defensive_switches = 0
        whipsaw_exits = 0

        prev_w = 0.0
        prev_regime: str | None = None
        for i, (idx, weight, regime) in enumerate(decisions):
            if i > 0:
                p_idx = decisions[i - 1][0]
                p_w = decisions[i - 1][1]
                asset_ret = float(closes[idx] / closes[p_idx] - 1.0)
                dt_days = max(1, (timestamps[idx] - timestamps[p_idx]).days)
                cash_ret = (1.0 + sgov_annual_yield) ** (dt_days / 365.25) - 1.0
                port_ret = p_w * asset_ret + (1.0 - p_w) * cash_ret
                equity *= 1.0 + port_ret
                period_rets.append(port_ret)

            peak = max(peak, equity)
            drawdown_pct = (peak - equity) / peak * 100.0 if peak > 0 else 0.0
            curve.append(
                EquityPoint(
                    date=_fmt_date(timestamps[idx]),
                    close=round(float(closes[idx]), 4),
                    equity=round(equity, 4),
                    drawdown_pct=round(drawdown_pct, 4),
                    equity_weight=weight,
                    macro_regime=regime,
                )
            )

            if abs(weight - prev_w) > 1e-6:
                trades_count += 1
            if regime == "weekly_downtrend" and prev_regime != "weekly_downtrend":
                defensive_switches += 1
                future_idx = min(idx + 20, len(daily_df) - 1)
                if closes[future_idx] > closes[idx]:
                    whipsaw_exits += 1
            prev_w = weight
            prev_regime = regime

        # --- Summary metrics ---
        total_return_pct = (equity / initial_capital - 1.0) * 100.0

        span_days = (timestamps[eval_indices[-1]] - timestamps[eval_indices[0]]).days
        years = span_days / 365.25
        if years > 0 and equity > 0:
            cagr_pct = ((equity / initial_capital) ** (1.0 / years) - 1.0) * 100.0
        else:
            cagr_pct = 0.0

        max_drawdown_pct = max((pt.drawdown_pct for pt in curve), default=0.0)

        periods_per_year = 252.0 / step
        if len(period_rets) >= 2:
            arr = np.asarray(period_rets, dtype=float)
            std = float(arr.std(ddof=1))
            sharpe_ratio = (
                float(arr.mean()) / std * math.sqrt(periods_per_year) if std > 0 else 0.0
            )
        else:
            sharpe_ratio = 0.0

        calmar_ratio = cagr_pct / max_drawdown_pct if max_drawdown_pct > 0 else 0.0
        time_in_market_pct = (
            float(np.mean([d[1] for d in decisions])) * 100.0 if decisions else 0.0
        )

        results.append(
            BacktestVariantResult(
                variant=variant,
                total_return_pct=round(total_return_pct, 4),
                cagr_pct=round(cagr_pct, 4),
                max_drawdown_pct=round(max_drawdown_pct, 4),
                sharpe_ratio=round(sharpe_ratio, 4),
                calmar_ratio=round(calmar_ratio, 4),
                time_in_market_pct=round(time_in_market_pct, 4),
                defensive_switches=defensive_switches,
                whipsaw_exits=whipsaw_exits,
                trades_count=trades_count,
                equity_curve=curve,
            )
        )

    return BacktestReport(
        symbol=symbol.upper(),
        start_date=_fmt_date(timestamps[eval_indices[0]]),
        end_date=_fmt_date(timestamps[-1]),
        bars_evaluated=len(eval_indices),
        step_days=step,
        sgov_annual_yield=sgov_annual_yield,
        results=results,
    )