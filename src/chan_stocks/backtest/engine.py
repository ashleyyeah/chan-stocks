"""Zero-lookahead walk-forward historical backtester for Chan Theory portfolio rules.

Evaluates configurable portfolio-rule variants (textbook baseline + alternatives)
over cached daily bars using strictly causal evaluation: the decision made at an
evaluation index `idx` is computed from `daily_df.iloc[: idx + 1]` only, and is
then applied to the forward return between consecutive evaluation points.

Performance: the hot path replaces the per-evaluation-index full indicator stack
and Chan recomputation with (a) once-precomputed strictly causal daily columns
(`macd_hist`, `sma_200`) and (b) an incremental Chan structure tracker that
maintains merged bars -> fractals -> strokes in O(1) amortized time per bar
instead of rescanning the whole prefix at every index. Strict zero look-ahead is
preserved: every artifact at `idx` derives from bars `0..idx` only, and the
incremental results are pinned equal to per-prefix recomputation by
tests/test_backtest.py (see `_compute_snapshot_bundle_legacy`).
"""

from __future__ import annotations

import math
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field

from chan_stocks.chan import (
    MergedBar,
    analyze_chan_structure,
    classify_chan_signals,
    compute_developing_stroke,
    detect_divergences,
    detect_zhongshus,
    evaluate_interval_nesting,
)
from chan_stocks.chan.engine import (
    _apply_fractal_to_pivots,
    _derive_trend_state,
    _filter_invalidated_tail,
    _prune_merged_l2_signals,
    _remap_signal_zhongshu_indices,
    expand_l2_zhongshus,
)
from chan_stocks.config import PortfolioConfig
from chan_stocks.data import resample_daily_to_weekly
from chan_stocks.indicators import compute_all_indicators, extract_indicator_snapshot
from chan_stocks.indicators.technical import compute_macd
from chan_stocks.models import (
    AssetClass,
    ChanSignal,
    ChanTimeframeAnalysis,
    DivergenceSignal,
    DevelopingStroke,
    Fractal,
    IndicatorSnapshot,
    IntervalNestingResult,
    PivotLevels,
    Stroke,
    Zhongshu,
)
from chan_stocks.portfolio import compute_pivot_levels, evaluate_portfolio_rules

# Snapshot extraction tuning for the legacy (reference) path: small volume profile,
# short window.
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

# Daily signals that deploy the DCA stockpile even inside a Weekly Downtrend.
_STOCKPILE_DEPLOY_SIGNALS = {"buy_1", "buy_2", "buy_3", "zhongshu_expansion"}

# Paycheck contribution cadence for DCA mode.
ContributionFreq = Literal["none", "weekly", "biweekly", "monthly"]


class BacktestVariant(BaseModel):
    """One portfolio-rule configuration evaluated by the walk-forward backtest."""

    name: str
    description: str = ""
    strategy_mode: Literal[
        "strategy_a", "strategy_b", "buy_and_hold", "dca_stockpile"
    ] = "strategy_b"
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
    # Cumulative capital contributed up to this date (initial deposit + paychecks).
    contributed: float = 0.0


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
    # Capital accounting for paycheck DCA mode (zero in pure lump-sum runs).
    total_contributed: float = 0.0
    ending_value: float = 0.0
    net_profit: float = 0.0
    # Money-weighted annualized return (XIRR) over the evaluated window.
    xirr_pct: float = 0.0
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
    # Earliest selectable Day 0 (first fully-warmed bar) and the latest bar
    # date of the full input frame; None when the report was built without a
    # window. Populated by run_walk_forward_backtest for the web date-range UI.
    min_start_date: str | None = None
    max_end_date: str | None = None
    # Paycheck DCA settings this report was produced with.
    initial_capital: float = 100_000.0
    contribution_amount: float = 0.0
    contribution_freq: ContributionFreq = "none"


def default_backtest_variants() -> list[BacktestVariant]:
    """The 8 textbook + alternative variants evaluated by default."""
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
            name="strategy_b_reclaim",
            description="Strategy B + Strict filter + V-bottom / Weekly ZD reclaim Buy-2 re-entry",
            strategy_mode="strategy_b",
            strict_weekly_sell3_filter=True,
            overlap_tolerance_pct=0.01,
            allow_zhongshu_reclaim_buy2=True,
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
        BacktestVariant(
            name="dca_stockpile_chan",
            description="Never sells shares; pauses new paychecks into SGOV in Weekly Downtrend & deploys stockpile on recovery/Buy signal",
            strategy_mode="dca_stockpile",
            strict_weekly_sell3_filter=True,
            overlap_tolerance_pct=0.01,
        ),
    ]


def _fmt_date(ts: object) -> str:
    return pd.Timestamp(ts).strftime("%Y-%m-%d")


def _opt_float(val: object) -> float | None:
    """Return None for None/NaN, else a float rounded to 4 decimals."""
    if val is None or pd.isna(val):
        return None
    return round(float(val), 4)


def _compute_xirr(cashflows: list[tuple[pd.Timestamp, float]]) -> float:
    """Money-weighted annualized return (XIRR) in percent via robust bisection.

    `cashflows` are `(date, amount)` pairs where deposits are negative and the
    final portfolio value on the end date is positive. Solves
    `NPV(r) = sum(amount / (1 + r) ** ((date - t0).days / 365.25)) = 0` over
    `r in (-0.99, 10.0)` with 60 bisection iterations and returns `r * 100`.
    For a single lump sum this matches the CAGR exactly; for DCA streams it is
    the textbook money-weighted return. Returns 0.0 for degenerate inputs
    (fewer than two cashflows, non-positive span, or no deposits).
    """
    if len(cashflows) < 2:
        return 0.0
    t0 = cashflows[0][0]
    span_days = (cashflows[-1][0] - t0).days
    if span_days <= 0:
        return 0.0
    deposits = sum(-amount for _, amount in cashflows if amount < 0)
    if deposits <= 0:
        return 0.0

    def _npv(rate: float) -> float:
        total = 0.0
        for ts, amount in cashflows:
            years = (ts - t0).days / 365.25
            total += amount / (1.0 + rate) ** years
        return total

    lo, hi = -0.99, 10.0
    f_lo = _npv(lo)
    f_hi = _npv(hi)
    if f_lo == 0.0:
        return lo * 100.0
    if f_hi == 0.0:
        return hi * 100.0
    if (f_lo > 0) == (f_hi > 0):
        # No sign change inside the bracket: degenerate stream.
        return 0.0
    for _ in range(60):
        mid = (lo + hi) / 2.0
        f_mid = _npv(mid)
        if f_mid == 0.0:
            return mid * 100.0
        if (f_mid > 0) == (f_lo > 0):
            lo, f_lo = mid, f_mid
        else:
            hi = mid
    return ((lo + hi) / 2.0) * 100.0


def _count_contributions_in_step(
    prev_ts: pd.Timestamp,
    curr_ts: pd.Timestamp,
    start_ts: pd.Timestamp,
    freq: ContributionFreq,
) -> int:
    """Number of scheduled paychecks arriving in the open interval `(prev_ts, curr_ts]`.

    `"weekly"` (7d) / `"biweekly"` (14d) count integer multiples `k >= 1` with
    `prev_ts < start_ts + k * period <= curr_ts`; `"monthly"` counts the calendar
    month boundaries crossed between `prev_ts` and `curr_ts`. `"none"` never
    contributes.
    """
    if freq == "none":
        return 0
    if freq == "monthly":
        return (curr_ts.year * 12 + curr_ts.month) - (prev_ts.year * 12 + prev_ts.month)
    period_seconds = 7 * 86_400 if freq == "weekly" else 14 * 86_400
    k_curr = int((curr_ts - start_ts).total_seconds() // period_seconds)
    k_prev = int((prev_ts - start_ts).total_seconds() // period_seconds)
    return max(0, k_curr - k_prev)


SnapshotBundle = tuple[
    ChanTimeframeAnalysis,  # weekly_chan
    ChanTimeframeAnalysis,  # daily_chan
    IndicatorSnapshot,      # weekly_snap
    IndicatorSnapshot,      # daily_snap
    IntervalNestingResult,  # nesting
    PivotLevels,            # pivots
]


def _compute_snapshot_bundle_legacy(
    idx: int,
    daily_df: pd.DataFrame,
    overlap_tolerance_pct: float,
    allow_reclaim_buy2: bool = False,
) -> SnapshotBundle:
    """Reference implementation: compute all artifacts from scratch on the prefix.

    Strict zero look-ahead: the prefix slice guarantees no future bar can leak
    into indicators, Chan structure, interval nesting, or pivot levels. This is
    the slow path kept for inputs the incremental tracker cannot handle and as
    the equivalence oracle in tests.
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
            weekly_ind,
            "1Week",
            overlap_tolerance_pct=overlap_tolerance_pct,
            allow_reclaim_buy2=allow_reclaim_buy2,
        )

    daily_chan = analyze_chan_structure(
        daily_ind,
        "1Day",
        overlap_tolerance_pct=overlap_tolerance_pct,
        allow_reclaim_buy2=allow_reclaim_buy2,
    )
    nesting = evaluate_interval_nesting(weekly_chan, daily_chan, weekly_snap, daily_snap)
    pivots = compute_pivot_levels(weekly_chan, daily_chan, daily_snap)
    return weekly_chan, daily_chan, weekly_snap, daily_snap, nesting, pivots


# ---------------------------------------------------------------------------
# Incremental Chan structure tracking (hot path)
# ---------------------------------------------------------------------------


def _ema_step(state: tuple[int, float | None], alpha: float, min_periods: int, x: float) -> tuple[tuple[int, float | None], float]:
    """One step of `ewm(span=..., adjust=False, min_periods=...)` recursion.

    Returns the updated state and the output value (NaN until `min_periods`
    valid observations). NaN inputs leave the state untouched, matching pandas
    ewm behavior on missing values. Verified equal to
    `chan_stocks.indicators.technical.compute_macd` within float assoc noise
    (<< the 6-decimal rounding used by stroke metrics).
    """
    count, prev = state
    if np.isnan(x):
        return state, math.nan
    count += 1
    value = x if prev is None else prev + alpha * (x - prev)
    return (count, value), (value if count >= min_periods else math.nan)


class _ChanStructureTracker:
    """Incremental equivalent of merge_klines -> detect_fractals -> build_strokes.

    Merged-bar inclusion merging, fractal confirmation, and stroke-pivot
    construction all evolve strictly left-to-right, and a merged bar can only
    mutate while it is the last element — once a newer merged bar exists it is
    frozen forever. The tracker therefore maintains the three stages in O(1)
    amortized time per fed bar instead of rescanning the whole prefix at every
    walk-forward evaluation index, while producing structures identical to
    per-prefix recomputation (pinned by tests/test_backtest.py).

    Invariants maintained across `feed_bar` calls:
      * `merged` mirrors `merge_klines(df[:t+1])` exactly.
      * `stable_fractals` holds fractal verdicts at merged positions whose
        three neighbors are frozen (never re-derived); `provisional` is the
        verdict at the highest checkable position, which may flip while the
        last merged bar can still mutate.
      * `pivots` / `strokes` mirror `build_strokes(stable_fractals + provisional)`;
        `_backup_pivots` / `_backup_strokes` hold the state before the current
        provisional verdict so a flip can roll back and re-apply in O(1).
      * `version` bumps on every structural change; equal versions guarantee
        identical stroke lists, which keys the pure-function op caches.

    `macd_hist` is a growable list indexed by raw bar position (the weekly
    driver replaces its last entry as the current week evolves); stroke MACD
    metrics read it through the same clamp/NaN-filter as the reference engine.
    """

    def __init__(
        self,
        macd_hist: list[float],
        min_merged_gap: int = 3,
        min_raw_gap: int = 3,
    ) -> None:
        self.macd_hist = macd_hist
        self.min_merged_gap = min_merged_gap
        self.min_raw_gap = min_raw_gap
        self.merged: list[MergedBar] = []
        self.direction = 1  # +1 up, -1 down (merge_klines state)
        self.stable_fractals: list[Fractal] = []
        self.provisional: Fractal | None = None
        self.pivots: list[Fractal] = []
        self._backup_pivots: list[Fractal] = []
        self._backup_strokes: list[Stroke] = []
        self.strokes: list[Stroke] = []
        self.version = 0
        # Highest version ever assigned. Versions are unique per structural
        # epoch: restore() must never hand out a number that previously keyed
        # a different stroke structure, or the pure-function op caches would
        # return stale results after a weekly-bar revision rewinds state.
        self._max_version = 0

    def _bump_version(self) -> None:
        self.version = self._max_version + 1
        self._max_version = self.version

    # -- merge stage (verbatim merge_klines inner loop) ---------------------
    def feed_bar(self, raw_index: int, timestamp: str, high: float, low: float) -> None:
        h = float(high)
        l = float(low)
        if not self.merged:
            self.merged.append(
                MergedBar(merged_index=0, raw_index=raw_index, timestamp=timestamp, high=h, low=l)
            )
            appended = True
        else:
            prev = self.merged[-1]
            prev_contains_curr = prev.high >= h and prev.low <= l
            curr_contains_prev = h >= prev.high and l <= prev.low
            if prev_contains_curr or curr_contains_prev:
                if self.direction >= 0:
                    new_high = max(prev.high, h)
                    new_low = max(prev.low, l)
                    if h >= prev.high:
                        prev.raw_index = raw_index
                        prev.timestamp = timestamp
                else:
                    new_high = min(prev.high, h)
                    new_low = min(prev.low, l)
                    if l <= prev.low:
                        prev.raw_index = raw_index
                        prev.timestamp = timestamp
                prev.high = new_high
                prev.low = new_low
                appended = False
            else:
                if h > prev.high and l > prev.low:
                    self.direction = 1
                elif h < prev.high and l < prev.low:
                    self.direction = -1
                self.merged.append(
                    MergedBar(
                        merged_index=len(self.merged),
                        raw_index=raw_index,
                        timestamp=timestamp,
                        high=h,
                        low=l,
                    )
                )
                appended = True
        self._update_fractals(appended)

        if not appended:
            # Revised (non-append) merge bar: MACD values inside its raw range
            # may have changed (weekly provisional bars get re-stamped as daily
            # bars arrive), which would make the covering stroke's macd metrics
            # stale. Only the latest stroke can reach the newest raw index.
            if (
                self.strokes
                and len(self.pivots) >= 2
                and self.strokes[-1].end_raw_index >= raw_index
            ):
                old_stroke = self.strokes[-1]
                self.strokes[-1] = self._make_stroke(
                    self.pivots[-2], self.pivots[-1], len(self.strokes) - 1
                )
                if self.strokes[-1].model_dump() != old_stroke.model_dump():
                    self._bump_version()

    # -- fractal stage (verbatim detect_fractals conditions) ----------------
    def _fractal_at(self, i: int) -> Fractal | None:
        left, mid, right = self.merged[i - 1], self.merged[i], self.merged[i + 1]
        if mid.high > left.high and mid.high > right.high and mid.low > left.low and mid.low > right.low:
            return Fractal(
                kind="top",
                merged_index=mid.merged_index,
                raw_index=mid.raw_index,
                timestamp=mid.timestamp,
                price=round(mid.high, 4),
                high=round(mid.high, 4),
                low=round(mid.low, 4),
            )
        if mid.low < left.low and mid.low < right.low and mid.high < left.high and mid.high < right.high:
            return Fractal(
                kind="bottom",
                merged_index=mid.merged_index,
                raw_index=mid.raw_index,
                timestamp=mid.timestamp,
                price=round(mid.low, 4),
                high=round(mid.high, 4),
                low=round(mid.low, 4),
            )
        return None

    def _update_fractals(self, appended: bool) -> None:
        length = len(self.merged)
        if length < 3:
            self.provisional = None
            return
        if appended:
            # Rollback baseline = canonical state with every non-provisional
            # fractal consumed (the old provisional just became stable with
            # identical values, so the canonical state is already correct).
            self._backup_pivots = list(self.pivots)
            self._backup_strokes = list(self.strokes)
            if self.provisional is not None:
                self.stable_fractals.append(self.provisional)
            self.provisional = self._fractal_at(length - 2)
        else:
            # Last merged bar mutated: the provisional verdict may flip. If it
            # did not, nothing downstream changes and no rollback is needed.
            new_prov = self._fractal_at(length - 2)
            if new_prov == self.provisional:
                return
            old_pivots = self.pivots
            old_version = self.version
            self.pivots = list(self._backup_pivots)
            self.strokes = list(self._backup_strokes)
            self._bump_version()
            self.provisional = new_prov
            if new_prov is not None:
                self._apply_fractal(self.provisional)
            # A rollback + single re-apply can touch up to the last 3 pivots
            # (when a start-pivot snap or pop-extend fires). Keep the old
            # version only when both length and the trailing 3 pivots match.
            if len(self.pivots) == len(old_pivots) and (
                self.pivots[-3:] == old_pivots[-3:]
            ):
                self.version = old_version
            return
        if self.provisional is not None:
            self._apply_fractal(self.provisional)

    # -- stroke stage (shared Lesson 77 build_strokes pivot logic) ----------
    def _apply_fractal(self, f: Fractal) -> None:
        action = _apply_fractal_to_pivots(
            self.pivots,
            f,
            self.merged,
            min_merged_gap=self.min_merged_gap,
            min_raw_gap=self.min_raw_gap,
        )
        if action == "none":
            return
        self._bump_version()
        if action == "init":
            return
        if action == "append":
            self.strokes.append(
                self._make_stroke(self.pivots[-2], self.pivots[-1], len(self.strokes))
            )
        elif action == "replace_last":
            if self.strokes:
                self.strokes[-1] = self._make_stroke(
                    self.pivots[-2], self.pivots[-1], len(self.strokes) - 1
                )
        elif action == "snap_prev":
            if len(self.strokes) >= 2:
                self.strokes[-2] = self._make_stroke(
                    self.pivots[-3], self.pivots[-2], len(self.strokes) - 2
                )
            if self.strokes:
                self.strokes[-1] = self._make_stroke(
                    self.pivots[-2], self.pivots[-1], len(self.strokes) - 1
                )
        elif action == "pop_extend_prev":
            if self.strokes:
                self.strokes.pop()
            if self.strokes and len(self.pivots) >= 2:
                self.strokes[-1] = self._make_stroke(
                    self.pivots[-2], self.pivots[-1], len(self.strokes) - 1
                )

    def _make_stroke(self, p0: Fractal, p1: Fractal, index: int) -> Stroke:
        direction = "up" if p0.kind == "bottom" else "down"
        area, peak = self._stroke_metrics(p0.raw_index, p1.raw_index, direction)
        return Stroke(
            index=index,
            direction=direction,
            start_timestamp=p0.timestamp,
            end_timestamp=p1.timestamp,
            start_raw_index=p0.raw_index,
            end_raw_index=p1.raw_index,
            start_price=p0.price,
            end_price=p1.price,
            high=round(max(p0.price, p1.price), 4),
            low=round(min(p0.price, p1.price), 4),
            macd_area=area,
            macd_peak=peak,
        )

    def _stroke_metrics(self, start_raw: int, end_raw: int, direction: str) -> tuple[float, float]:
        """Same clamp/NaN-filter/rounding as chan.engine._stroke_macd_metrics."""
        arr = self.macd_hist
        lo = max(0, min(start_raw, end_raw))
        hi = min(len(arr) - 1, max(start_raw, end_raw))
        if hi < lo:
            return 0.0, 0.0
        segment = np.asarray(arr[lo : hi + 1], dtype=float)
        segment = segment[~np.isnan(segment)]
        if segment.size == 0:
            return 0.0, 0.0
        if direction == "up":
            pos = np.clip(segment, 0.0, None)
            return round(float(np.sum(pos)), 6), round(float(np.max(pos)), 6)
        neg = np.clip(-segment, 0.0, None)
        return round(float(np.sum(neg)), 6), round(float(np.max(neg)), 6)

    # -- queries / snapshots --------------------------------------------------
    def query(self) -> tuple[int, list[Fractal], list[Stroke], int]:
        """Current (merged_count, fractals, strokes, version), equal to what a
        fresh merge_klines/detect_fractals/build_strokes run on the fed bars
        would produce."""
        fractals = list(self.stable_fractals)
        if self.provisional is not None:
            fractals.append(self.provisional)
        return len(self.merged), fractals, list(self.strokes), self.version

    def snapshot(self) -> dict:
        """Copy of the mutable state (for weekly last-bar replacement rollbacks).

        Only the last merged bar can mutate after this point, so only it is
        deep-copied; Fractal/Stroke objects are never mutated in place.
        """
        merged_copy = list(self.merged)
        if merged_copy:
            last = merged_copy[-1]
            merged_copy[-1] = MergedBar(
                merged_index=last.merged_index,
                raw_index=last.raw_index,
                timestamp=last.timestamp,
                high=last.high,
                low=last.low,
            )
        return {
            "merged": merged_copy,
            "direction": self.direction,
            "stable_fractals": list(self.stable_fractals),
            "provisional": self.provisional,
            "pivots": list(self.pivots),
            "backup_pivots": list(self._backup_pivots),
            "backup_strokes": list(self._backup_strokes),
            "strokes": list(self.strokes),
            "version": self.version,
        }

    def restore(self, snap: dict) -> None:
        merged = list(snap["merged"])
        if merged:
            # Re-copy the last bar: live feeds mutate it in place, which would
            # otherwise corrupt the shared snapshot object for later revisions.
            last = merged[-1]
            merged[-1] = MergedBar(
                merged_index=last.merged_index,
                raw_index=last.raw_index,
                timestamp=last.timestamp,
                high=last.high,
                low=last.low,
            )
        self.merged = merged
        self.direction = snap["direction"]
        self.stable_fractals = list(snap["stable_fractals"])
        self.provisional = snap["provisional"]
        self.pivots = list(snap["pivots"])
        self._backup_pivots = list(snap["backup_pivots"])
        self._backup_strokes = list(snap["backup_strokes"])
        self.strokes = list(snap["strokes"])
        self.version = snap["version"]


class _WeeklyIncrementalState:
    """Incrementally resamples normalized daily bars to W-FRI weekly bars and
    maintains an incremental Chan tracker + MACD histogram over them.

    `advance()` consumes one normalized daily bar per call. The current (in
    progress) weekly bar mutates as the week progresses; because a replacement
    of the last input bar can retroactively change merge decisions, the tracker
    state from before the provisional bar was fed is snapshotted at each week
    boundary and restored before re-feeding a revised bar. Weekly MACD uses the
    same strictly causal EMA recursion as `compute_macd` with saved
    pre-bar states for last-bar replacement (verified equal to compute_macd).

    Equivalence to `resample_daily_to_weekly(prefix)` + per-prefix indicator
    recomputation is pinned by tests/test_backtest.py.
    """

    _A12 = 2.0 / 13.0
    _A26 = 2.0 / 27.0
    _A9 = 2.0 / 10.0

    def __init__(self) -> None:
        # Parallel weekly-bar columns (W-FRI week_end key + OHLCV); the last row
        # mutates while the current week is in progress.
        self._keys: list[pd.Timestamp] = []
        self._o: list[float] = []
        self._h: list[float] = []
        self._l: list[float] = []
        self._c: list[float] = []
        self._v: list[float] = []
        self._w_index: pd.DatetimeIndex | None = None
        self.macd: list[float] = []  # macd_hist per weekly bar; last entry mutates in-week
        self.tracker = _ChanStructureTracker(self.macd)
        self._cur_key: pd.Timestamp | None = None
        self._s12: tuple[int, float | None] = (0, None)
        self._s26: tuple[int, float | None] = (0, None)
        self._s9: tuple[int, float | None] = (0, None)
        # EMA states as of before the current provisional weekly bar was fed.
        self._saved_ema: tuple[tuple[int, float | None], tuple[int, float | None], tuple[int, float | None]] = (
            (0, None),
            (0, None),
            (0, None),
        )
        self._tracker_snapshot: dict | None = None

    def advance(self, ts_utc: pd.Timestamp, open_: float, high: float, low: float, close: float, volume: float) -> None:
        key = ts_utc.normalize() + pd.Timedelta(days=(4 - ts_utc.weekday()) % 7)
        if self._cur_key is None or key != self._cur_key:
            # Week boundary: the previous weekly bar is now final; snapshot the
            # tracker state that precedes the new provisional bar.
            self._cur_key = key
            self._keys.append(key)
            self._o.append(float(open_))
            self._h.append(float(high))
            self._l.append(float(low))
            self._c.append(float(close))
            self._v.append(float(volume))
            self._w_index = pd.DatetimeIndex(self._keys, name="timestamp")
            # Snapshot BEFORE feeding the new provisional bar: revisions of this
            # bar must restore this baseline and re-feed exactly once.
            self._tracker_snapshot = self.tracker.snapshot()
            self._feed_weekly_bar(append=True)
        else:
            # Same week: revise the current weekly bar (W-FRI first/max/min/last/sum).
            self._h[-1] = max(self._h[-1], float(high))
            self._l[-1] = min(self._l[-1], float(low))
            self._c[-1] = float(close)
            self._v[-1] += float(volume)
            self.tracker.restore(self._tracker_snapshot)
            self._feed_weekly_bar(append=False)

    def _feed_weekly_bar(self, append: bool) -> None:
        h = self._h[-1]
        l = self._l[-1]
        c = self._c[-1]
        if append:
            self._saved_ema = (self._s12, self._s26, self._s9)
            self.macd.append(math.nan)
        else:
            # Restore states as of before this (provisional) bar, then re-step.
            self._s12, self._s26, self._s9 = self._saved_ema
        self._s12, e12 = _ema_step(self._s12, self._A12, 26, c)
        self._s26, e26 = _ema_step(self._s26, self._A26, 26, c)
        macd_val = math.nan if (math.isnan(e12) or math.isnan(e26)) else e12 - e26
        self._s9, sig = _ema_step(self._s9, self._A9, 9, macd_val)
        hist_val = math.nan if (math.isnan(macd_val) or math.isnan(sig)) else macd_val - sig
        idx = len(self.macd) - 1
        self.macd[idx] = hist_val

        raw_index = idx
        ts = self._keys[-1]
        timestamp = ts.isoformat() if hasattr(ts, "isoformat") else str(ts)
        self.tracker.feed_bar(raw_index, timestamp, h, l)

    def query(self) -> tuple[pd.DataFrame | None, IndicatorSnapshot | None, np.ndarray]:
        """Current weekly bars DataFrame, latest-bar snapshot, and MACD array."""
        if not self._keys:
            return None, None, np.asarray([], dtype=float)
        w_df = pd.DataFrame(
            {
                "open": np.asarray(self._o, dtype=float),
                "high": np.asarray(self._h, dtype=float),
                "low": np.asarray(self._l, dtype=float),
                "close": np.asarray(self._c, dtype=float),
                "volume": np.asarray(self._v, dtype=float),
            },
            index=self._w_index,
        )
        closes = np.asarray(self._c, dtype=float)
        last_ts = self._keys[-1]
        snap = IndicatorSnapshot(
            timestamp=last_ts.isoformat() if hasattr(last_ts, "isoformat") else str(last_ts),
            close=round(float(closes[-1]), 4),
            sma_50=_opt_float(closes[-50:].mean()) if len(closes) >= 50 else None,
            sma_120=_opt_float(closes[-120:].mean()) if len(closes) >= 120 else None,
            sma_200=_opt_float(closes[-200:].mean()) if len(closes) >= 200 else None,
        )
        return w_df, snap, np.asarray(self.macd, dtype=float)


def _combine_divergences(
    divergences: list[DivergenceSignal],
    strict_divergences: list[DivergenceSignal],
) -> list[DivergenceSignal]:
    """Merge tolerance-based and strict (0.0%) divergence sets (verbatim from
    analyze_chan_structure's overlap_tolerance_pct > 0 branch)."""
    all_divs = [*divergences, *strict_divergences]
    combined: dict[tuple[str, int], DivergenceSignal] = {}
    for d in all_divs:
        key = (d.kind, d.entering_stroke_index)
        prev = combined.get(key)
        if prev is None:
            combined[key] = d
        elif (d.kind == "top_divergence" and d.price > prev.price) or (
            d.kind == "bottom_divergence" and d.price < prev.price
        ):
            combined[key] = d
    return sorted(combined.values(), key=lambda d: d.leaving_stroke_index)


def _chan_analysis_from_parts(
    timeframe: str,
    df: pd.DataFrame,
    merged_count: int,
    fractals: list[Fractal],
    strokes: list[Stroke],
    zhongshus: list[Zhongshu],
    divergences: list[DivergenceSignal],
    signals: list[ChanSignal],
    developing_stroke: DevelopingStroke | None,
) -> ChanTimeframeAnalysis:
    """Assemble the analysis object exactly as analyze_chan_structure does from
    precomputed structure parts (verbatim tail of analyze_chan_structure)."""
    active_zs = zhongshus[-1] if zhongshus else None
    latest_close = float(df["close"].iloc[-1])

    price_vs_zs: str = "no_zs"
    if active_zs is not None:
        if latest_close > active_zs.zg:
            price_vs_zs = "above_zg"
        elif latest_close < active_zs.zd:
            price_vs_zs = "below_zd"
        else:
            price_vs_zs = "inside_zs"

    divergences, signals = _filter_invalidated_tail(
        strokes, divergences, signals, developing_stroke
    )
    latest_signal = signals[-1] if signals else None
    trend_state = _derive_trend_state(strokes, zhongshus, signals, price_vs_zs, latest_close)

    return ChanTimeframeAnalysis(
        timeframe=timeframe,  # type: ignore[arg-type]
        merged_bar_count=merged_count,
        fractal_count=len(fractals),
        stroke_count=len(strokes),
        latest_fractal=fractals[-1] if fractals else None,
        latest_stroke=strokes[-1] if strokes else None,
        active_zhongshu=active_zs,
        recent_zhongshus=zhongshus[-3:],
        divergences=divergences[-5:],
        signals=signals[-8:],
        latest_signal=latest_signal,
        trend_state=trend_state,
        price_vs_zhongshu=price_vs_zs,  # type: ignore[arg-type]
        strokes=strokes[-12:],
        developing_stroke=developing_stroke,
    )


def _build_incremental_bundles(
    daily_df: pd.DataFrame,
    daily_prepped: pd.DataFrame,
    eval_indices: list[int],
    variant_keys: list[tuple[float, bool]],
) -> dict[tuple[int, float, bool], SnapshotBundle]:
    """Single forward pass producing every (idx, tolerance, allow_reclaim_buy2)
    analysis bundle.

    Level 1 (per idx, shared across ALL variant keys): incremental structure
    queries + daily/weekly snapshots. Level 2: the returned cache keyed by
    (idx, overlap_tolerance_pct, allow_reclaim_buy2). Zhongshu/divergence
    results are pure functions of (stroke structure, tolerance) and cached by
    tracker version; signal results additionally depend on allow_reclaim_buy2
    and are cached by (version, tolerance, allow_reclaim_buy2), so evaluation
    steps that add no new stroke skip them entirely; the strict (0.0%)
    Zhongshu/divergence pass inside a tolerance>0 bundle is shared with the
    0.0% bundle for the same version.

    Strict zero look-ahead: every artifact derives from bars 0..idx only — the
    trackers are fed left-to-right and queried at the evaluation index, and the
    precomputed daily columns are strictly causal.
    """
    eval_set = set(eval_indices)

    closes = daily_df["close"].to_numpy(dtype=float)
    opens = daily_df["open"].to_numpy(dtype=float)
    highs = daily_df["high"].to_numpy(dtype=float)
    lows = daily_df["low"].to_numpy(dtype=float)
    volumes_raw = daily_df["volume"].to_numpy(dtype=float)
    sma200 = daily_prepped["sma_200"].to_numpy(dtype=float)
    daily_macd_arr = daily_prepped["macd_hist"].to_numpy(dtype=float)

    # Weekly bin keys from the UTC-normalized index (matches resample('W-FRI'));
    # the caller guarantees sorted/unique/OHLC-complete input, so normalization
    # cannot drop or reorder rows and stays aligned with the raw daily index.
    norm_idx = pd.to_datetime(daily_df.index, utc=True)
    raw_index = list(daily_df.index)

    daily_tracker = _ChanStructureTracker(daily_macd_arr.tolist())
    weekly = _WeeklyIncrementalState()

    # Pure-function op caches keyed by (structure version, tolerance); the signal
    # caches additionally key by allow_reclaim_buy2.
    daily_zs: dict[tuple[int, float], list[Zhongshu]] = {}
    daily_exp_zs: dict[tuple[int, float], tuple[list[Zhongshu], dict[int, int]]] = {}
    daily_divs: dict[tuple[int, float], list[DivergenceSignal]] = {}
    daily_sigs: dict[tuple[int, float, bool], list[ChanSignal]] = {}
    weekly_zs: dict[tuple[int, float], list[Zhongshu]] = {}
    weekly_exp_zs: dict[tuple[int, float], tuple[list[Zhongshu], dict[int, int]]] = {}
    weekly_divs: dict[tuple[int, float], list[DivergenceSignal]] = {}
    weekly_sigs: dict[tuple[int, float, bool], list[ChanSignal]] = {}

    def _chan_for(
        timeframe: str,
        df: pd.DataFrame,
        merged_count: int,
        fractals: list[Fractal],
        strokes: list[Stroke],
        version: int,
        macd_arr: np.ndarray,
        zs_c: dict[tuple[int, float], list[Zhongshu]],
        exp_c: dict[tuple[int, float], tuple[list[Zhongshu], dict[int, int]]],
        divs_c: dict[tuple[int, float], list[DivergenceSignal]],
        sig_c: dict[tuple[int, float, bool], list[ChanSignal]],
        tol: float,
        allow_reclaim_buy2: bool,
        developing: DevelopingStroke | None,
    ) -> ChanTimeframeAnalysis:
        key = (version, tol)
        if key not in zs_c:
            zs_c[key] = detect_zhongshus(
                strokes, overlap_tolerance_pct=tol, merge_overlapping=False, max_extension_strokes=9
            )
            exp_c[key] = expand_l2_zhongshus(zs_c[key])
        if key not in divs_c:
            divs_c[key] = detect_divergences(strokes, zs_c[key], overlap_tolerance_pct=tol)
        if tol > 0:
            strict_key = (version, 0.0)
            if strict_key not in zs_c:
                zs_c[strict_key] = detect_zhongshus(
                    strokes, overlap_tolerance_pct=0.0, merge_overlapping=False, max_extension_strokes=9
                )
                exp_c[strict_key] = expand_l2_zhongshus(zs_c[strict_key])
            if strict_key not in divs_c:
                divs_c[strict_key] = detect_divergences(
                    strokes, zs_c[strict_key], overlap_tolerance_pct=0.0
                )
            divergences = _combine_divergences(divs_c[key], divs_c[strict_key])
        else:
            divergences = divs_c[key]
        display_zss, zs_idx_map = exp_c[key]
        sig_key = (version, tol, allow_reclaim_buy2)
        if sig_key not in sig_c:
            raw_sigs = classify_chan_signals(
                strokes,
                zs_c[key],
                divergences,
                overlap_tolerance_pct=tol,
                allow_reclaim_buy2=allow_reclaim_buy2,
            )
            sig_c[sig_key] = _prune_merged_l2_signals(
                _remap_signal_zhongshu_indices(raw_sigs, zs_idx_map), display_zss, zs_idx_map
            )
        return _chan_analysis_from_parts(
            timeframe, df, merged_count, fractals, strokes, display_zss, divergences, sig_c[sig_key], developing
        )

    bundles: dict[tuple[int, float, bool], SnapshotBundle] = {}

    for idx in range(len(daily_df)):
        ts_raw = raw_index[idx]
        daily_tracker.feed_bar(
            idx,
            ts_raw.isoformat() if hasattr(ts_raw, "isoformat") else str(ts_raw),
            highs[idx],
            lows[idx],
        )
        vol = volumes_raw[idx]
        weekly.advance(
            norm_idx[idx],
            opens[idx],
            highs[idx],
            lows[idx],
            closes[idx],
            0.0 if math.isnan(vol) else float(vol),
        )

        if idx not in eval_set:
            continue

        # --- Level 1: per-index artifacts shared across all tolerances ---
        daily_snap = IndicatorSnapshot(
            timestamp=ts_raw.isoformat() if hasattr(ts_raw, "isoformat") else str(ts_raw),
            close=round(float(closes[idx]), 4),
            sma_200=_opt_float(sma200[idx]),
        )
        w_df, weekly_snap, weekly_macd_arr = weekly.query()
        daily_merged, daily_fractals, daily_strokes, daily_version = daily_tracker.query()
        daily_prefix = daily_prepped.iloc[: idx + 1]

        # Level-1 artifacts shared across all tolerances: structure queries and
        # the tolerance-independent developing strokes.
        if w_df is not None and weekly_snap is not None:
            w_merged, w_fractals, w_strokes, w_version = weekly.tracker.query()
            w_developing = compute_developing_stroke(w_df, w_strokes, weekly_macd_arr)
        else:
            w_merged, w_fractals, w_strokes = [], [], []
            w_version = 0
            w_developing = None

        daily_developing = compute_developing_stroke(
            daily_prefix, daily_strokes, daily_macd_arr
        )

        for tol, allow_reclaim_buy2 in variant_keys:
            if w_df is None or weekly_snap is None:
                # Degenerate warmup with no full weekly bar yet: neutral fallback.
                weekly_chan = ChanTimeframeAnalysis(
                    timeframe="1Week", merged_bar_count=0, fractal_count=0, stroke_count=0
                )
                w_snap = IndicatorSnapshot(timestamp=daily_snap.timestamp, close=daily_snap.close)
            else:
                weekly_chan = _chan_for(
                    "1Week", w_df, w_merged, w_fractals, w_strokes, w_version,
                    weekly_macd_arr, weekly_zs, weekly_exp_zs, weekly_divs, weekly_sigs, tol,
                    allow_reclaim_buy2, w_developing,
                )
                w_snap = weekly_snap
            daily_chan = _chan_for(
                "1Day", daily_prefix, daily_merged, daily_fractals, daily_strokes, daily_version,
                daily_macd_arr, daily_zs, daily_exp_zs, daily_divs, daily_sigs, tol,
                allow_reclaim_buy2, daily_developing,
            )
            nesting = evaluate_interval_nesting(weekly_chan, daily_chan, w_snap, daily_snap)
            pivots = compute_pivot_levels(weekly_chan, daily_chan, daily_snap)
            bundles[(idx, tol, allow_reclaim_buy2)] = (
                weekly_chan,
                daily_chan,
                w_snap,
                daily_snap,
                nesting,
                pivots,
            )

    return bundles


def _decide_variant_weight(
    variant: BacktestVariant,
    symbol: str,
    asset_class: AssetClass,
    prev_weight: float,
    bundle: SnapshotBundle,
) -> tuple[float, str, str | None]:
    """Target equity weight + macro regime + latest daily signal for one point.

    Uses only the (already zero-lookahead) cached analysis bundle. `dca_stockpile`
    variants borrow the Strategy B rule engine purely for weekly-regime and daily
    signal classification (the returned target weight is unused: stockpile
    accounting never sells shares).
    """
    weekly_chan, daily_chan, weekly_snap, daily_snap, nesting, pivots = bundle

    config = PortfolioConfig(
        strategy_mode=(
            "strategy_b" if variant.strategy_mode == "dca_stockpile" else variant.strategy_mode
        ),  # type: ignore[arg-type]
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

    latest_daily_signal = (
        daily_chan.latest_signal.signal_type if daily_chan.latest_signal is not None else None
    )
    return weight, regime, latest_daily_signal


def run_walk_forward_backtest(
    daily_df: pd.DataFrame,
    symbol: str,
    asset_class: AssetClass = "core_etf",
    variants: list[BacktestVariant] | None = None,
    step_days: int = 5,
    warmup_bars: int = 260,
    initial_capital: float = 100_000.0,
    sgov_annual_yield: float = 0.04,
    contribution_amount: float = 0.0,
    contribution_freq: ContributionFreq = "none",
    start_date: str | None = None,
    end_date: str | None = None,
    _incremental: bool = True,
) -> BacktestReport:
    """Walk-forward backtest of portfolio-rule variants with strict zero look-ahead.

    Evaluation indices are pre-computed from `warmup_bars` forward at `step_days`
    (always including the final bar). At each index, analysis runs on the prefix
    slice only; the decision made at `idx_prev` is applied to the forward return
    into `idx_curr`, with cash accruing the SGOV yield prorated by calendar days.

    Paycheck DCA mode: `contribution_amount` > 0 with `contribution_freq` in
    {"weekly", "biweekly", "monthly"} adds scheduled paychecks to the SGOV
    sleeve mid-window. Period returns stay time-weighted (deposits never count
    toward performance), and each result additionally reports the money-weighted
    `xirr_pct` alongside the time-weighted CAGR.

    Optional `start_date` / `end_date` (ISO "YYYY-MM-DD") select a dynamic
    evaluation window: ALL bars before `start_date` are kept inside the working
    frame so Weekly/Daily Zhongshus, strokes, and the 200D SMA are already warm
    on Day 0 (`start_date`), while bars after `end_date` are cut so they can
    never be seen by indicators, the incremental tracker, or whipsaw lookahead.

    `_incremental=False` forces the legacy per-prefix reference path (used by
    tests to pin incremental/fast-path equivalence).
    """
    if daily_df is None or daily_df.empty:
        raise ValueError("daily_df must be a non-empty DataFrame of daily bars.")
    if initial_capital < 0:
        raise ValueError(f"initial_capital must be >= 0, got {initial_capital}.")
    if contribution_amount < 0:
        raise ValueError(f"contribution_amount must be >= 0, got {contribution_amount}.")
    if not (initial_capital > 0 or (contribution_amount > 0 and contribution_freq != "none")):
        raise ValueError(
            "Need initial_capital > 0, or contribution_amount > 0 with "
            "contribution_freq != 'none' for paycheck DCA mode."
        )
    if len(daily_df) <= warmup_bars + max(1, step_days):
        raise ValueError(
            f"Not enough bars for backtest: need > warmup_bars ({warmup_bars}) "
            f"+ step_days ({step_days}), got {len(daily_df)}."
        )

    step = max(1, int(step_days))
    variants = list(variants) if variants is not None else default_backtest_variants()

    # --- Dynamic start/end window (Day 0 selection), warmup-preserving ---
    timestamps = daily_df.index
    min_start_date = _fmt_date(timestamps[warmup_bars])
    max_end_date = _fmt_date(timestamps[-1])

    last_idx = len(daily_df) - 1
    if end_date:
        try:
            end_d = pd.Timestamp(end_date).date()
        except (ValueError, OverflowError, TypeError) as exc:
            raise ValueError(f"Invalid end_date: {end_date}") from exc
        matching = [
            i for i in range(len(daily_df)) if pd.Timestamp(timestamps[i]).date() <= end_d
        ]
        if not matching:
            raise ValueError(f"No bars on or before end_date {end_date}.")
        last_idx = matching[-1]

    # Slice off every bar after `end_date` FIRST: no future bar can reach the
    # indicators, the incremental tracker, or the whipsaw lookahead.
    work_df = daily_df.iloc[: last_idx + 1]
    daily_df = work_df

    first_idx = warmup_bars
    if start_date:
        try:
            start_d = pd.Timestamp(start_date).date()
        except (ValueError, OverflowError, TypeError) as exc:
            raise ValueError(f"Invalid start_date: {start_date}") from exc
        work_index = work_df.index
        matching = [
            i for i in range(len(work_df)) if pd.Timestamp(work_index[i]).date() >= start_d
        ]
        if not matching:
            raise ValueError(f"No bars on or after start_date {start_date}.")
        # Warmup-preserving: earlier bars stay in the frame as warmup context.
        first_idx = max(warmup_bars, matching[0])

    if first_idx >= len(work_df) - 1:
        raise ValueError("Selected date range is too short for walk-forward evaluation.")

    # Strict zero look-ahead: evaluation indices span the selected window only.
    eval_indices = list(range(first_idx, len(work_df), step))
    if eval_indices[-1] != len(work_df) - 1:
        eval_indices.append(len(work_df) - 1)

    closes = daily_df["close"].to_numpy(dtype=float)
    timestamps = daily_df.index

    needs_analysis = any(v.strategy_mode != "buy_and_hold" for v in variants)

    # Precompute the strictly causal daily columns ONCE: EMA MACD and rolling SMA
    # depend only on bars 0..i, so slicing this column per prefix is numerically
    # identical to recomputing per prefix.
    daily_prepped = daily_df.copy()
    daily_prepped["macd_hist"] = compute_macd(daily_prepped["close"])["macd_hist"]
    daily_prepped["sma_200"] = daily_prepped["close"].rolling(
        window=200, min_periods=200
    ).mean()

    # The incremental fast path needs sorted, unique, OHLC-complete input so the
    # weekly resample and Chan merges can be maintained incrementally; anything
    # else falls back to the exact legacy per-prefix path.
    incremental_ok = bool(
        _incremental
        and needs_analysis
        and daily_df.index.is_monotonic_increasing
        and daily_df.index.is_unique
        and not daily_df[["open", "high", "low", "close"]].isna().any().any()
    )

    bundles: dict[tuple[int, float, bool], SnapshotBundle] = {}
    legacy_cache: dict[tuple[int, float, bool], SnapshotBundle] = {}
    if incremental_ok:
        variant_keys = sorted(
            {
                (v.overlap_tolerance_pct, v.allow_zhongshu_reclaim_buy2)
                for v in variants
                if v.strategy_mode != "buy_and_hold"
            }
        )
        bundles = _build_incremental_bundles(daily_df, daily_prepped, eval_indices, variant_keys)

    def _bundle(idx: int, tol: float, allow_reclaim_buy2: bool) -> SnapshotBundle:
        key = (idx, tol, allow_reclaim_buy2)
        if key in bundles:
            return bundles[key]
        if key not in legacy_cache:
            legacy_cache[key] = _compute_snapshot_bundle_legacy(
                idx, daily_df, tol, allow_reclaim_buy2=allow_reclaim_buy2
            )
        return legacy_cache[key]

    results: list[BacktestVariantResult] = []
    dca_active = float(contribution_amount) > 0 and contribution_freq != "none"

    for variant in variants:
        is_stockpile = variant.strategy_mode == "dca_stockpile"
        # --- Decisions: one causal decision per evaluation index ---
        decisions: list[tuple[int, float, str, str | None]] = []  # (idx, weight, regime, daily_signal)
        prev_weight = 0.0
        for idx in eval_indices:
            if variant.strategy_mode == "buy_and_hold":
                decisions.append((idx, 1.0, "buy_and_hold", None))
                continue
            bundle = _bundle(idx, variant.overlap_tolerance_pct, variant.allow_zhongshu_reclaim_buy2)
            weight, regime, daily_signal = _decide_variant_weight(
                variant, symbol.upper(), asset_class, prev_weight, bundle
            )
            decisions.append((idx, weight, regime, daily_signal))
            prev_weight = weight

        # --- Equity walk: stock/ETF + SGOV sleeves so scheduled paychecks can
        # join mid-window without corrupting time-weighted performance. ---
        equity_val = 0.0  # invested in stock/ETF
        cash_val = 0.0  # parked in SGOV
        total_contributed = 0.0
        nav = 1.0  # deposit-free time-weighted NAV (Day 0 = 1.0)
        peak_nav = 1.0
        cashflows: list[tuple[pd.Timestamp, float]] = []
        curve: list[EquityPoint] = []
        period_rets: list[float] = []
        trades_count = 0
        defensive_switches = 0
        whipsaw_exits = 0

        prev_w = 0.0
        prev_regime: str | None = None
        for i, (idx, weight, regime, daily_signal) in enumerate(decisions):
            if i == 0:
                # Day 0 deposit; with zero initial capital the first paycheck is
                # injected immediately so the portfolio never divides by zero.
                day0_deposit = float(initial_capital) + (
                    float(contribution_amount)
                    if float(initial_capital) == 0
                    and float(contribution_amount) > 0
                    and contribution_freq != "none"
                    else 0.0
                )
                total_contributed = day0_deposit
                cashflows.append((timestamps[idx], -day0_deposit))
                if is_stockpile:
                    if regime == "weekly_downtrend":
                        cash_val = day0_deposit
                        equity_val = 0.0
                    else:
                        equity_val = day0_deposit
                        cash_val = 0.0
                else:
                    equity_val = weight * day0_deposit
                    cash_val = (1.0 - weight) * day0_deposit
            else:
                p_idx = decisions[i - 1][0]
                prev_total = equity_val + cash_val
                # Grow existing holdings BEFORE adding the new paycheck.
                equity_val *= float(closes[idx] / closes[p_idx])
                dt_days = max(1, (timestamps[idx] - timestamps[p_idx]).days)
                cash_ret = (1.0 + sgov_annual_yield) ** (dt_days / 365.25) - 1.0
                cash_val *= 1.0 + cash_ret
                total_before_deposit = equity_val + cash_val
                # Time-weighted period return: uncorrupted by deposits.
                port_ret = (total_before_deposit / prev_total - 1.0) if prev_total > 0 else 0.0
                period_rets.append(port_ret)
                nav *= 1.0 + port_ret

                # Scheduled paychecks arriving in (p_idx, idx].
                n_paychecks = _count_contributions_in_step(
                    timestamps[p_idx],
                    timestamps[idx],
                    timestamps[eval_indices[0]],
                    contribution_freq,
                )
                deposit = n_paychecks * float(contribution_amount)
                if deposit > 0:
                    cash_val += deposit
                    total_contributed += deposit
                    cashflows.append((timestamps[idx], -deposit))

                # Apply this variant's allocation rule on the post-deposit total.
                total_after = equity_val + cash_val
                if is_stockpile:
                    # Never sell existing shares; deploy the whole cash stockpile
                    # whenever the weekly regime recovers or a daily Buy signal fires.
                    deployed = False
                    if regime != "weekly_downtrend" or daily_signal in _STOCKPILE_DEPLOY_SIGNALS:
                        if cash_val > 0:
                            equity_val += cash_val
                            cash_val = 0.0
                            deployed = True
                    if deployed or (prev_regime is not None and regime != prev_regime):
                        trades_count += 1
                else:
                    equity_val = weight * total_after
                    cash_val = (1.0 - weight) * total_after

            peak_nav = max(peak_nav, nav)
            drawdown_pct = (peak_nav - nav) / peak_nav * 100.0 if peak_nav > 0 else 0.0
            total_val = equity_val + cash_val
            curve.append(
                EquityPoint(
                    date=_fmt_date(timestamps[idx]),
                    close=round(float(closes[idx]), 4),
                    equity=round(total_val, 4),
                    drawdown_pct=round(drawdown_pct, 4),
                    equity_weight=(equity_val / total_val if total_val > 0 else 0.0)
                    if is_stockpile
                    else weight,
                    macro_regime=regime,
                    contributed=round(total_contributed, 4),
                )
            )

            if not is_stockpile and abs(weight - prev_w) > 1e-6:
                trades_count += 1
            if regime == "weekly_downtrend" and prev_regime != "weekly_downtrend":
                defensive_switches += 1
                future_idx = min(idx + 20, len(daily_df) - 1)
                if closes[future_idx] > closes[idx]:
                    whipsaw_exits += 1
            prev_w = weight
            prev_regime = regime

        # --- Summary metrics ---
        final_total = equity_val + cash_val
        ending_value = round(final_total, 2)
        net_profit = round(ending_value - total_contributed, 2)

        span_days = (timestamps[eval_indices[-1]] - timestamps[eval_indices[0]]).days
        years = span_days / 365.25
        if dca_active:
            total_return_pct = (
                (ending_value / total_contributed - 1.0) * 100.0
                if total_contributed > 0
                else 0.0
            )
            # Time-weighted CAGR from the deposit-free NAV path; the money-weighted
            # annualized return is reported separately as xirr_pct.
            cagr_pct = ((nav ** (1.0 / years)) - 1.0) * 100.0 if years > 0 and nav > 0 else 0.0
        else:
            total_return_pct = (final_total / initial_capital - 1.0) * 100.0
            if years > 0 and final_total > 0:
                cagr_pct = ((final_total / initial_capital) ** (1.0 / years) - 1.0) * 100.0
            else:
                cagr_pct = 0.0

        # Money-weighted XIRR over the full cashflow stream (deposits negative,
        # final portfolio value positive). Equals the lump-sum CAGR when no DCA.
        xirr_pct = _compute_xirr([*cashflows, (timestamps[eval_indices[-1]], ending_value)])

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
            float(np.mean([pt.equity_weight for pt in curve])) * 100.0 if curve else 0.0
        )

        results.append(
            BacktestVariantResult(
                variant=variant,
                total_return_pct=round(total_return_pct, 2 if dca_active else 4),
                cagr_pct=round(cagr_pct, 4),
                max_drawdown_pct=round(max_drawdown_pct, 4),
                sharpe_ratio=round(sharpe_ratio, 4),
                calmar_ratio=round(calmar_ratio, 4),
                time_in_market_pct=round(time_in_market_pct, 4),
                defensive_switches=defensive_switches,
                whipsaw_exits=whipsaw_exits,
                trades_count=trades_count,
                total_contributed=round(total_contributed, 2),
                ending_value=ending_value,
                net_profit=net_profit,
                xirr_pct=round(xirr_pct, 2),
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
        min_start_date=min_start_date,
        max_end_date=max_end_date,
        initial_capital=float(initial_capital),
        contribution_amount=float(contribution_amount),
        contribution_freq=contribution_freq,
    )
