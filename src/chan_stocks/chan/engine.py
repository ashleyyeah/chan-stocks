"""Deterministic Chan Theory (缠论) structure engine.

Computes:
1. K-Line Inclusion Merging (包含处理)
2. Top/Bottom Fractals (顶/底分型)
3. Strokes (笔) with MACD histogram area & peak
4. Zhongshu (中枢) with ZG/ZD/GG/DD boundaries
5. Top/Bottom Divergence (顶/底背驰)
6. Buy/Sell 1-3 Signals & Zhongshu Expansion (一二三买卖点 & 中枢扩展)
7. Weekly + Daily Interval Nesting (区间套) & Strict Weekly 3rd Sell filter
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np
import pandas as pd

from chan_stocks.indicators.technical import compute_macd
from chan_stocks.models import (
    ChanSignal,
    ChanTimeframeAnalysis,
    DevelopingStroke,
    DivergenceSignal,
    Fractal,
    IndicatorSnapshot,
    IntervalNestingResult,
    Stroke,
    Timeframe,
    Zhongshu,
)


@dataclass
class MergedBar:
    merged_index: int
    raw_index: int
    timestamp: str
    high: float
    low: float


def merge_klines(df: pd.DataFrame) -> list[MergedBar]:
    """Perform Chan Theory K-line inclusion merging (包含处理)."""
    if df is None or df.empty:
        return []

    highs = df["high"].to_numpy(dtype=float)
    lows = df["low"].to_numpy(dtype=float)
    timestamps = [ts.isoformat() if hasattr(ts, "isoformat") else str(ts) for ts in df.index]

    merged: list[MergedBar] = [
        MergedBar(
            merged_index=0,
            raw_index=0,
            timestamp=timestamps[0],
            high=float(highs[0]),
            low=float(lows[0]),
        )
    ]
    direction = 1  # +1 up, -1 down

    for raw_idx in range(1, len(df)):
        h = float(highs[raw_idx])
        l = float(lows[raw_idx])
        prev = merged[-1]

        prev_contains_curr = prev.high >= h and prev.low <= l
        curr_contains_prev = h >= prev.high and l <= prev.low

        if prev_contains_curr or curr_contains_prev:
            if direction >= 0:
                new_high = max(prev.high, h)
                new_low = max(prev.low, l)
                if h >= prev.high:
                    prev.raw_index = raw_idx
                    prev.timestamp = timestamps[raw_idx]
            else:
                new_high = min(prev.high, h)
                new_low = min(prev.low, l)
                if l <= prev.low:
                    prev.raw_index = raw_idx
                    prev.timestamp = timestamps[raw_idx]
            prev.high = new_high
            prev.low = new_low
        else:
            if h > prev.high and l > prev.low:
                direction = 1
            elif h < prev.high and l < prev.low:
                direction = -1
            merged.append(
                MergedBar(
                    merged_index=len(merged),
                    raw_index=raw_idx,
                    timestamp=timestamps[raw_idx],
                    high=h,
                    low=l,
                )
            )

    return merged


def detect_fractals(merged: list[MergedBar]) -> list[Fractal]:
    """Detect Top (顶分型) and Bottom (底分型) fractals on merged K-lines."""
    fractals: list[Fractal] = []
    if len(merged) < 3:
        return fractals

    for i in range(1, len(merged) - 1):
        left, mid, right = merged[i - 1], merged[i], merged[i + 1]
        if mid.high > left.high and mid.high > right.high and mid.low > left.low and mid.low > right.low:
            fractals.append(
                Fractal(
                    kind="top",
                    merged_index=mid.merged_index,
                    raw_index=mid.raw_index,
                    timestamp=mid.timestamp,
                    price=round(mid.high, 4),
                    high=round(mid.high, 4),
                    low=round(mid.low, 4),
                )
            )
        elif mid.low < left.low and mid.low < right.low and mid.high < left.high and mid.high < right.high:
            fractals.append(
                Fractal(
                    kind="bottom",
                    merged_index=mid.merged_index,
                    raw_index=mid.raw_index,
                    timestamp=mid.timestamp,
                    price=round(mid.low, 4),
                    high=round(mid.high, 4),
                    low=round(mid.low, 4),
                )
            )

    return fractals


def _stroke_macd_metrics(
    macd_hist: np.ndarray,
    start_raw_idx: int,
    end_raw_idx: int,
    direction: str,
) -> tuple[float, float]:
    """Compute cumulative MACD histogram area and peak height for a stroke."""
    lo = max(0, min(start_raw_idx, end_raw_idx))
    hi = min(len(macd_hist) - 1, max(start_raw_idx, end_raw_idx))
    segment = macd_hist[lo : hi + 1]
    segment = segment[~np.isnan(segment)]
    if segment.size == 0:
        return 0.0, 0.0

    if direction == "up":
        pos = np.clip(segment, 0.0, None)
        return round(float(np.sum(pos)), 6), round(float(np.max(pos)), 6)
    neg = np.clip(-segment, 0.0, None)
    return round(float(np.sum(neg)), 6), round(float(np.max(neg)), 6)


def _bar_to_fractal(bar: MergedBar, kind: Literal["top", "bottom"]) -> Fractal:
    """Build a Fractal representing an interior extreme merged bar."""
    price = bar.high if kind == "top" else bar.low
    return Fractal(
        kind=kind,
        merged_index=bar.merged_index,
        raw_index=bar.raw_index,
        timestamp=bar.timestamp,
        price=round(price, 4),
        high=round(bar.high, 4),
        low=round(bar.low, 4),
    )


def _is_valid_opposite_stroke(
    start: Fractal,
    end: Fractal,
    merged_bars: list[MergedBar] | None,
    min_merged_gap: int,
    min_raw_gap: int,
) -> bool:
    """Check Lesson 77 New-Stroke validity from `start` to opposite-kind `end`."""
    if end.merged_index - start.merged_index < min_merged_gap:
        return False
    if merged_bars is not None and end.raw_index - start.raw_index < min_raw_gap:
        return False

    if start.kind == "bottom" and end.kind == "top":
        if not (end.high > start.high and end.low > start.low):
            return False
        if merged_bars is not None:
            span_max = max(
                merged_bars[i].high
                for i in range(start.merged_index, end.merged_index + 1)
            )
            if merged_bars[end.merged_index].high < span_max:
                return False
        return True

    if start.kind == "top" and end.kind == "bottom":
        if not (end.low < start.low and end.high < start.high):
            return False
        if merged_bars is not None:
            span_min = min(
                merged_bars[i].low
                for i in range(start.merged_index, end.merged_index + 1)
            )
            if merged_bars[end.merged_index].low > span_min:
                return False
        return True

    return False


def _apply_fractal_to_pivots(
    pivots: list[Fractal],
    f: Fractal,
    merged_bars: list[MergedBar] | None,
    min_merged_gap: int = 3,
    min_raw_gap: int = 3,
) -> Literal["none", "init", "append", "replace_last", "snap_prev", "pop_extend_prev"]:
    """Apply one fractal to `pivots` in-place under Lesson 77 New-Stroke rules.

    Shared verbatim by `build_strokes` and `_ChanStructureTracker._apply_fractal`
    so batch and incremental backtest structures are guaranteed bit-identical.

    Stateless start-pivot guard: when extending `pivots[-1]` to a more extreme
    same-side fractal `f`, scans `merged_bars` strictly between `pivots[-2]` and
    `f` for an interior bar that broke `pivots[-2]`. If found (and safe against
    `pivots[-3]`), either snaps `(pivots[-2]=extreme, pivots[-1]=f)` when
    `extreme -> f` forms a valid stroke, or pops `pivots[-1]` and extends
    `pivots[-2]` to `extreme` so the next stroke measures cleanly from it.
    """
    if not pivots:
        pivots.append(f)
        return "init"

    last = pivots[-1]
    if f.kind == last.kind:
        extends = (f.kind == "top" and f.high >= last.high) or (
            f.kind == "bottom" and f.low <= last.low
        )
        if not extends:
            return "none"

        if merged_bars is not None and len(pivots) >= 2:
            prev = pivots[-2]
            lo_idx = prev.merged_index + 1
            hi_idx = f.merged_index
            if lo_idx < hi_idx:
                if prev.kind == "bottom":
                    best_i = min(range(lo_idx, hi_idx), key=lambda i: merged_bars[i].low)
                    broke_prev = merged_bars[best_i].low < merged_bars[prev.merged_index].low
                else:
                    best_i = max(range(lo_idx, hi_idx), key=lambda i: merged_bars[i].high)
                    broke_prev = merged_bars[best_i].high > merged_bars[prev.merged_index].high

                if broke_prev:
                    # Verify snapping prev -> best_i won't violate pivots[-3]'s extreme.
                    prev3_ok = True
                    if len(pivots) >= 3:
                        p3 = pivots[-3]
                        if p3.kind == "top":
                            span_max = max(
                                merged_bars[i].high
                                for i in range(p3.merged_index, best_i + 1)
                            )
                            prev3_ok = merged_bars[p3.merged_index].high >= span_max
                        else:
                            span_min = min(
                                merged_bars[i].low
                                for i in range(p3.merged_index, best_i + 1)
                            )
                            prev3_ok = merged_bars[p3.merged_index].low <= span_min

                    if prev3_ok:
                        cand_prev = _bar_to_fractal(merged_bars[best_i], prev.kind)
                        if _is_valid_opposite_stroke(
                            cand_prev, f, merged_bars, min_merged_gap, min_raw_gap
                        ):
                            pivots[-2] = cand_prev
                            pivots[-1] = f
                            return "snap_prev"
                        # Too close to form cand_prev -> f yet: drop stale `last`
                        # and extend `prev` to the true interior extreme.
                        pivots[-2] = cand_prev
                        pivots.pop()
                        return "pop_extend_prev"

        pivots[-1] = f
        return "replace_last"

    if _is_valid_opposite_stroke(last, f, merged_bars, min_merged_gap, min_raw_gap):
        pivots.append(f)
        return "append"

    return "none"


def build_strokes(
    fractals: list[Fractal],
    macd_hist: np.ndarray,
    min_merged_gap: int = 3,
    merged_bars: list[MergedBar] | None = None,
    min_raw_gap: int = 3,
) -> list[Stroke]:
    """Construct alternating Chan Theory strokes (新笔, Lesson 77) from fractals.

    Uses Lesson 77 New-Stroke spacing (`min_merged_gap=3` non-sharing merged
    bars AND `min_raw_gap=3`, i.e. ≥4 bars inclusive from start extreme to end
    extreme so top/bottom 3-bar fractals never share bars) paired with
    stateless start- and end-pivot span-extreme enforcement when `merged_bars`
    is provided.
    """
    if len(fractals) < 2:
        return []

    pivots: list[Fractal] = []
    for f in fractals:
        _apply_fractal_to_pivots(
            pivots,
            f,
            merged_bars,
            min_merged_gap=min_merged_gap,
            min_raw_gap=min_raw_gap,
        )

    strokes: list[Stroke] = []
    for idx in range(len(pivots) - 1):
        p0, p1 = pivots[idx], pivots[idx + 1]
        direction = "up" if p0.kind == "bottom" else "down"
        area, peak = _stroke_macd_metrics(macd_hist, p0.raw_index, p1.raw_index, direction)
        strokes.append(
            Stroke(
                index=idx,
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
        )

    return strokes


def compute_developing_stroke(
    df: pd.DataFrame,
    strokes: list[Stroke],
    macd_hist: np.ndarray,
) -> DevelopingStroke | None:
    """Detect the forward-looking (unconfirmed) Developing Stroke (未完成笔).

    The last confirmed stroke ends at a fractal pivot; price action after that
    pivot has not yet formed a new confirmed stroke. This helper models the
    live swing from `last_stroke.end_raw_index` to the latest bar, in the
    opposite direction of the last confirmed stroke, and flags an early
    Developing MACD Divergence (背驰预警) against the prior same-direction
    confirmed stroke when price makes a new extreme on weaker MACD area.
    """
    if df is None or df.empty or not strokes:
        return None

    last_stroke = strokes[-1]
    last_idx = len(df) - 1

    # Nothing developing yet: the latest bar IS the last confirmed pivot.
    if last_stroke.end_raw_index >= last_idx:
        return None

    end_ts_obj = df.index[last_idx]
    end_timestamp = (
        end_ts_obj.isoformat() if hasattr(end_ts_obj, "isoformat") else str(end_ts_obj)
    )
    end_price = round(float(df["close"].iloc[last_idx]), 4)

    # If the latest close pushed past the last confirmed pivot, the last stroke
    # is still extending in the same direction rather than reversing.
    still_extending = (
        (last_stroke.direction == "down" and end_price < last_stroke.end_price)
        or (last_stroke.direction == "up" and end_price > last_stroke.end_price)
    )
    if still_extending:
        direction: Literal["up", "down"] = last_stroke.direction
        start_raw = last_stroke.start_raw_index
        start_ts = last_stroke.start_timestamp
        start_price = last_stroke.start_price
        bars_since_pivot = last_idx - last_stroke.end_raw_index
        prev_same = (
            strokes[-3]
            if len(strokes) >= 3 and strokes[-3].direction == direction
            else None
        )
    else:
        direction = "down" if last_stroke.direction == "up" else "up"
        start_raw = last_stroke.end_raw_index
        start_ts = last_stroke.end_timestamp
        start_price = last_stroke.end_price
        bars_since_pivot = last_idx - start_raw
        prev_same = (
            strokes[-2]
            if len(strokes) >= 2 and strokes[-2].direction == direction
            else None
        )

    area, peak = _stroke_macd_metrics(macd_hist, start_raw, last_idx, direction)

    # --- Early Developing MACD Divergence (背驰预警) vs prior same-direction stroke ---
    developing_div: Literal["top_divergence", "bottom_divergence"] | None = None
    area_ratio: float | None = None
    peak_ratio: float | None = None
    ref_idx: int | None = None

    if prev_same is not None and prev_same.macd_area > 0 and area > 0:
        ref_idx = prev_same.index
        area_ratio = round(area / prev_same.macd_area, 4)
        peak_ratio = (
            round(peak / prev_same.macd_peak, 4) if prev_same.macd_peak > 0 else 1.0
        )
        tail_slice = df.iloc[last_stroke.end_raw_index + 1 :]
        if (
            direction == "up"
            and float(tail_slice["high"].max()) > prev_same.high
            and area_ratio < 0.90
        ):
            developing_div = "top_divergence"
        elif (
            direction == "down"
            and float(tail_slice["low"].min()) < prev_same.low
            and area_ratio < 0.90
        ):
            developing_div = "bottom_divergence"

    return DevelopingStroke(
        direction=direction,
        start_timestamp=start_ts,
        end_timestamp=end_timestamp,
        start_raw_index=start_raw,
        end_raw_index=last_idx,
        start_price=start_price,
        end_price=end_price,
        bars_since_pivot=bars_since_pivot,
        macd_area=area,
        macd_peak=peak,
        developing_divergence=developing_div,
        area_ratio=area_ratio,
        peak_ratio=peak_ratio,
        reference_stroke_index=ref_idx,
    )


def _merge_overlapping_zhongshus(
    zhongshus: list[Zhongshu],
    overlap_tolerance_pct: float,
    max_extension_strokes: int = 9,
) -> list[Zhongshu]:
    """Merge consecutive Zhongshus whose core [ZD, ZG] zones overlap within tolerance.

    Respects the textbook 9-stroke upgrade cap: never merges an already-upgraded
    Zhongshu or merges past `max_extension_strokes`.
    """
    if len(zhongshus) <= 1:
        return zhongshus

    merged: list[Zhongshu] = [zhongshus[0]]
    for curr in zhongshus[1:]:
        prev = merged[-1]
        core_overlaps = (
            curr.zd <= prev.zg * (1.0 + overlap_tolerance_pct)
            and curr.zg >= prev.zd * (1.0 - overlap_tolerance_pct)
        )
        merged_count = curr.end_stroke_index - prev.start_stroke_index + 1
        if (
            core_overlaps
            and not prev.upgraded
            and prev.stroke_count < max_extension_strokes
            and merged_count <= max_extension_strokes
        ):
            is_upgraded = merged_count >= max_extension_strokes
            merged[-1] = Zhongshu(
                index=prev.index,
                start_timestamp=prev.start_timestamp,
                end_timestamp=curr.end_timestamp,
                start_stroke_index=prev.start_stroke_index,
                end_stroke_index=curr.end_stroke_index,
                zg=round(max(prev.zg, curr.zg), 4),
                zd=round(min(prev.zd, curr.zd), 4),
                gg=round(max(prev.gg, curr.gg), 4),
                dd=round(min(prev.dd, curr.dd), 4),
                stroke_count=merged_count,
                level=2 if is_upgraded else 1,
                upgraded=is_upgraded,
            )
        else:
            merged.append(curr)

    return [zs.model_copy(update={"index": idx}) for idx, zs in enumerate(merged)]


def _fuzzy_bounds(zg: float, zd: float, overlap_tolerance_pct: float) -> tuple[float, float]:
    """Compute inward fuzzy support/resistance thresholds for ZG and ZD.

    Allows a tiny spike back into ZG (on a Buy 3 retest) or into ZD (on a Sell 3
    retest) to still count as holding support/resistance at that boundary.
    Capped at 25% of box height so `zg_support > zd_resistance` always holds.
    """
    box_h = max(zg - zd, 0.0)
    zg_margin = min(zg * overlap_tolerance_pct, box_h * 0.25)
    zd_margin = min(zd * overlap_tolerance_pct, box_h * 0.25)
    return zg - zg_margin, zd + zd_margin


def detect_zhongshus(
    strokes: list[Stroke],
    overlap_tolerance_pct: float = 0.0,
    merge_overlapping: bool = False,
    max_extension_strokes: int = 9,
) -> list[Zhongshu]:
    """Identify consolidation centers (中枢) from 3+ overlapping consecutive strokes.

    Per textbook Chan Theory:
    - Entering-impulse rule (Lesson 17): if `s0` starts strictly outside `s1..s3`, spans
      `> 1.5 * (s1.high - s1.low)`, and `s1..s3` overlap validly, treat `s0` as the entering
      stroke (进入段) and start the Zhongshu at `s1`.
    - Core Zhongshu is formed by strokes `i, i+1, i+2` with `ZG = min(highs) > ZD = max(lows)`.
    - Inward fuzzy boundary (`overlap_tolerance_pct`): a breakout retest with only a tiny
      spike back into `ZG` (`low >= zg_support`) or `ZD` (`high <= zd_resistance`) still
      counts as exiting the box (showing support/resistance at that level). Only a deeper
      re-entry extends the box, up to `max_extension_strokes` (default 9, 九段升级).
    - When `stroke_count >= max_extension_strokes`, marks `level=2, upgraded=True`.
    """
    zhongshus: list[Zhongshu] = []
    n = len(strokes)
    if n < 3:
        return zhongshus

    i = 1 if n >= 4 else 0

    while i <= n - 3:
        s0, s1, s2 = strokes[i], strokes[i + 1], strokes[i + 2]

        # Lesson 17 staircase guard: a pure 1-pullback continuation
        # (Up -> Dip -> Higher Up or Down -> Bounce -> Lower Down) has only one
        # counter-swing; `s0` is an entering trend stroke, never a Zhongshu member.
        is_up_staircase = (
            s0.direction == "up"
            and s1.direction == "down"
            and s2.direction == "up"
            and s0.low < s1.low
            and s2.high > s0.high
        )
        is_down_staircase = (
            s0.direction == "down"
            and s1.direction == "up"
            and s2.direction == "down"
            and s0.high > s1.high
            and s2.low < s0.low
        )
        if is_up_staircase or is_down_staircase:
            i += 1
            continue

        # Textbook entering-impulse rule (进入段 — Lesson 17)
        if i + 3 < n:
            s3 = strokes[i + 3]
            s0_span = s0.high - s0.low
            s1_span = s1.high - s1.low
            is_entering_up = (
                s0.direction == "up"
                and s0.low < min(s1.low, s2.low, s3.low)
                and s0_span > 1.5 * s1_span
            )
            is_entering_down = (
                s0.direction == "down"
                and s0.high > max(s1.high, s2.high, s3.high)
                and s0_span > 1.5 * s1_span
            )
            if (is_entering_up or is_entering_down) and min(s1.high, s2.high, s3.high) > max(
                s1.low, s2.low, s3.low
            ):
                i += 1
                continue

        zg = min(s0.high, s1.high, s2.high)
        zd = max(s0.low, s1.low, s2.low)

        if zg > zd:
            gg = max(s0.high, s1.high, s2.high)
            dd = min(s0.low, s1.low, s2.low)
            end_idx = i + 2
            zg_support, zd_resistance = _fuzzy_bounds(zg, zd, overlap_tolerance_pct)

            # Extend Zhongshu until a leaving stroke exits [ZD, ZG] (allowing a small inward
            # spike on retest to confirm support/resistance) or the 9-stroke upgrade cap hits
            j = i + 3
            while j < n and (end_idx - i + 1) < max_extension_strokes:
                sj = strokes[j]
                if overlap_tolerance_pct > 0:
                    retest_held_above = j + 1 >= n or strokes[j + 1].low >= zg_support
                    retest_held_below = j + 1 >= n or strokes[j + 1].high <= zd_resistance
                    reenters_box = sj.low < zg_support and sj.high > zd_resistance
                else:
                    retest_held_above = j + 1 >= n or strokes[j + 1].low > zg
                    retest_held_below = j + 1 >= n or strokes[j + 1].high < zd
                    reenters_box = sj.low <= zg and sj.high >= zd

                exits_above = sj.direction == "up" and sj.high > zg and retest_held_above
                exits_below = sj.direction == "down" and sj.low < zd and retest_held_below
                if exits_above or exits_below:
                    break

                if reenters_box:
                    gg = max(gg, sj.high)
                    dd = min(dd, sj.low)
                    end_idx = j
                    j += 1
                else:
                    break

            stroke_count = end_idx - i + 1
            upgraded = stroke_count >= max_extension_strokes
            zhongshus.append(
                Zhongshu(
                    index=len(zhongshus),
                    start_timestamp=s0.start_timestamp,
                    end_timestamp=strokes[end_idx].end_timestamp,
                    start_stroke_index=i,
                    end_stroke_index=end_idx,
                    zg=round(zg, 4),
                    zd=round(zd, 4),
                    gg=round(gg, 4),
                    dd=round(dd, 4),
                    stroke_count=stroke_count,
                    level=2 if upgraded else 1,
                    upgraded=upgraded,
                )
            )
            # Advance to the start of the next Zhongshu. Normally `end_idx + 1` is the
            # leaving stroke (and entering stroke of the next Zhongshu), so we start at
            # `end_idx + 2`. However, when `strokes[end_idx]` ITSELF already broke outside
            # [ZD, ZG] and `strokes[end_idx + 1]` failed to re-enter [ZD, ZG], `end_idx`
            # already served as the leaving/entering stroke and `end_idx + 1` is the first
            # core stroke of the next Zhongshu (textbook Lesson 20/21).
            next_idx = end_idx + 1
            if next_idx < n:
                s_end = strokes[end_idx]
                s_next = strokes[next_idx]
                already_left_below = (
                    s_end.direction == "down"
                    and s_end.low < zd
                    and s_next.direction == "up"
                    and (s_next.high <= zd_resistance if overlap_tolerance_pct > 0 else s_next.high < zd)
                )
                already_left_above = (
                    s_end.direction == "up"
                    and s_end.high > zg
                    and s_next.direction == "down"
                    and (s_next.low >= zg_support if overlap_tolerance_pct > 0 else s_next.low > zg)
                )
                i = next_idx if (already_left_below or already_left_above) else end_idx + 2
            else:
                i = end_idx + 2
        else:
            i += 1

    if merge_overlapping:
        return _merge_overlapping_zhongshus(zhongshus, overlap_tolerance_pct, max_extension_strokes)
    return zhongshus


def _resolve_zhongshu_exit(
    strokes: list[Stroke],
    zs: Zhongshu,
    overlap_tolerance_pct: float = 0.0,
) -> tuple[int, int | None] | None:
    """Resolve the (leave_idx, retest_idx) stroke indices for a Zhongshu.

    Normally `end_stroke_index + 1` is the leaving stroke and `+ 2` is the
    retest. When `strokes[end_stroke_index]` itself already broke out of
    `[ZD, ZG]` and `end_stroke_index + 1` failed to re-enter, that pair IS
    the leaving/retest pair (Lesson 20/21). Returns `None` if no leaving
    stroke exists yet, or `(leave_idx, None)` if the retest stroke has not
    formed yet.
    """
    end_idx = zs.end_stroke_index
    n = len(strokes)
    if end_idx + 1 >= n:
        return None

    zg_support, zd_resistance = _fuzzy_bounds(zs.zg, zs.zd, overlap_tolerance_pct)
    s_end = strokes[end_idx]
    s_after = strokes[end_idx + 1]
    end_already_left_above = (
        s_end.direction == "up"
        and s_end.high > zs.zg
        and s_after.direction == "down"
        and (s_after.low >= zg_support if overlap_tolerance_pct > 0 else s_after.low > zs.zg)
    )
    end_already_left_below = (
        s_end.direction == "down"
        and s_end.low < zs.zd
        and s_after.direction == "up"
        and (s_after.high <= zd_resistance if overlap_tolerance_pct > 0 else s_after.high < zs.zd)
    )

    if end_already_left_above or end_already_left_below:
        return end_idx, end_idx + 1

    leave_idx = end_idx + 1
    retest_idx = end_idx + 2 if end_idx + 2 < n else None
    return leave_idx, retest_idx


def expand_l2_zhongshus(
    zhongshus: list[Zhongshu],
    min_env_overlap_ratio: float = 0.15,
) -> tuple[list[Zhongshu], dict[int, int]]:
    """Pairwise Lesson 20 Zhongshu Expansion (中枢扩展) for consecutive boxes.

    Two merge triggers unify consecutive boxes into a single Level-2 Zhongshu
    (`level=2, upgraded=True`) with:
      - `zd = max(prev.dd, curr.dd)`
      - `zg = min(prev.gg, curr.gg)`  (strictly `zg > zd`)
      - `dd = min(prev.dd, curr.dd)`
      - `gg = max(prev.gg, curr.gg)`

    1. Outer envelope overlap: two consecutive Level-1 Zhongshus whose outer
       fluctuation envelopes strictly overlap (`curr.dd < prev.gg` and
       `curr.gg > prev.dd`) AND whose overlap is meaningful relative to the
       thinner envelope:
       `overlap_h = min(prev.gg, curr.gg) - max(prev.dd, curr.dd)` must be
       positive and `overlap_h / min_env_h >= min_env_overlap_ratio` where
       `min_env_h = min(prev.gg - prev.dd, curr.gg - curr.dd)`. The ratio guard
       prevents 1-day wick grazes (e.g. GOOGL Daily L1 67/L1 68's $4.19 sliver,
       8.9% of the thinner envelope) from fusing two distinct price tiers into
       one giant box with a paper-thin core. Kept strictly pairwise same-level
       L1 only so an already-upgraded `[L2]` slot never chains with arbitrary
       outer-wick touches of a following box, preventing runaway chart collapse.
    2. True CORE overlap: at least one of the two boxes is still an unmerged
       `level == 1` box (a single-box 九段升级 counts) AND the previous slot is
       a single original box (`len(slot_sources[-1]) == 1`) AND their cores
       strictly overlap (`curr.zd < prev.zg` and `curr.zg > prev.zd`). This
       merges an unmerged L1 with a following 9-stroke L2 (or vice versa) into
       one unified `[L2]` box, while an already-merged (2+ sources) `[L2]`
       never chains into a third box. Core overlap ALWAYS merges regardless of
       `min_env_overlap_ratio` — strictly overlapping cores are physically the
       same consolidation zone.
    Returns `(merged_zhongshus, old_index_to_new_index)`.
    """
    if not zhongshus:
        return [], {}

    merged: list[Zhongshu] = []
    # Track which original indices map into each slot of `merged`.
    slot_sources: list[list[int]] = []

    for zs in zhongshus:
        if merged:
            prev = merged[-1]
            # Outer [DD, GG] envelope expansion: strictly pairwise same-level L1
            # with a meaningful overlap ratio (rejects shallow wick grazes).
            env_overlap_h = min(prev.gg, zs.gg) - max(prev.dd, zs.dd)
            min_env_h = min(prev.gg - prev.dd, zs.gg - zs.dd)
            l1_env_overlaps = (
                prev.level == 1
                and zs.level == 1
                and env_overlap_h > 0
                and min_env_h > 0
                and (env_overlap_h / min_env_h) >= min_env_overlap_ratio
            )
            # True CORE [ZD, ZG] overlap: at least one box is an unmerged L1 and
            # the previous slot is still a single original box, so an unmerged
            # L1 + 9-stroke L2 (either order) with strictly overlapping cores
            # unifies — but an already-merged (2+ sources) L2 never chains.
            core_overlaps = (
                len(slot_sources[-1]) == 1
                and (prev.level == 1 or zs.level == 1)
                and zs.zd < prev.zg
                and zs.zg > prev.zd
            )
            if l1_env_overlaps or core_overlaps:
                zd_l2 = round(max(prev.dd, zs.dd), 4)
                zg_l2 = round(min(prev.gg, zs.gg), 4)
                if zg_l2 > zd_l2:
                    merged[-1] = Zhongshu(
                        index=prev.index,
                        start_timestamp=prev.start_timestamp,
                        end_timestamp=zs.end_timestamp,
                        start_stroke_index=prev.start_stroke_index,
                        end_stroke_index=zs.end_stroke_index,
                        zg=zg_l2,
                        zd=zd_l2,
                        gg=round(max(prev.gg, zs.gg), 4),
                        dd=round(min(prev.dd, zs.dd), 4),
                        stroke_count=zs.end_stroke_index - prev.start_stroke_index + 1,
                        level=2,
                        upgraded=True,
                    )
                    slot_sources[-1].append(zs.index)
                    continue
        merged.append(zs)
        slot_sources.append([zs.index])

    reindexed: list[Zhongshu] = []
    index_map: dict[int, int] = {}
    for new_idx, (zs, sources) in enumerate(zip(merged, slot_sources)):
        reindexed.append(zs.model_copy(update={"index": new_idx}))
        for old_idx in sources:
            index_map[old_idx] = new_idx
    return reindexed, index_map


def _remap_signal_zhongshu_indices(
    signals: list[ChanSignal],
    index_map: dict[int, int],
) -> list[ChanSignal]:
    """Remap `signal.zhongshu_index` after pairwise L1->L2 expansion."""
    if not index_map or not signals:
        return signals
    remapped: list[ChanSignal] = []
    for sig in signals:
        if sig.zhongshu_index is not None and sig.zhongshu_index in index_map:
            new_idx = index_map[sig.zhongshu_index]
            if new_idx != sig.zhongshu_index:
                remapped.append(sig.model_copy(update={"zhongshu_index": new_idx}))
                continue
        remapped.append(sig)
    return remapped


def _prune_merged_l2_signals(
    signals: list[ChanSignal],
    zhongshus: list[Zhongshu],
    zs_index_map: dict[int, int],
) -> list[ChanSignal]:
    """Drop stale internal signals stamped inside boxes created by L1->L2 merging.

    When `expand_l2_zhongshus` merges 2+ consecutive L1 sub-boxes into one
    purple `[L2]` box, the sub-box boundaries vanish but their internal signals
    remain stamped across the middle of the merged box. New-index slots fed by
    2+ old boxes (values appearing >= 2 times in `zs_index_map`) identify the
    merged boxes; single unmerged L1 boxes and 9-stroke single-box upgrades are
    never touched. For each merged box `z` spanning
    `[z.start_stroke_index, z.end_stroke_index]`:

    - Rule A: drop `buy_3`/`sell_3` whose stroke lies inside the span AND whose
      `zhongshu_index == z.index` — an internal retest of a superseded sub-box.
      A Buy 3 of the *previous* box landing on `z.start_stroke_index` carries a
      different `zhongshu_index` and is cleanly preserved.
    - Rule B: among `sell_1`s inside the span, keep only the highest-priced one
      (ties -> latest stroke) and drop the superseded ones plus their paired
      `sell_2` (`stroke_index + 2`); symmetrically, among `buy_1`s keep only the
      lowest-priced one (ties -> latest stroke) and drop the superseded ones
      plus their paired `buy_2`.
    """
    if not signals or not zs_index_map:
        return signals

    merge_counts: dict[int, int] = {}
    for new_idx in zs_index_map.values():
        merge_counts[new_idx] = merge_counts.get(new_idx, 0) + 1

    merged_spans: list[tuple[int, int, int]] = [
        (zs.index, zs.start_stroke_index, zs.end_stroke_index)
        for zs in zhongshus
        if merge_counts.get(zs.index, 0) >= 2
    ]
    if not merged_spans:
        return signals

    dropped_ids: set[int] = set()
    for z_index, lo, hi in merged_spans:
        # Rule A: internal Buy 3 / Sell 3 retests of superseded sub-boxes.
        for s in signals:
            if (
                s.signal_type in ("buy_3", "sell_3")
                and s.zhongshu_index == z_index
                and lo <= s.stroke_index <= hi
            ):
                dropped_ids.add(id(s))

        # Rule B: superseded Sell 1 / Buy 1 divergence pairs inside the span.
        for kind, partner_kind, keep_max in (
            ("sell_1", "sell_2", True),
            ("buy_1", "buy_2", False),
        ):
            candidates = [
                s
                for s in signals
                if s.signal_type == kind and lo <= s.stroke_index <= hi
            ]
            if len(candidates) < 2:
                continue
            if keep_max:
                keeper = max(candidates, key=lambda s: (s.price, s.stroke_index))
            else:
                keeper = min(candidates, key=lambda s: (s.price, -s.stroke_index))
            for s in candidates:
                if s is keeper:
                    continue
                dropped_ids.add(id(s))
                for partner in signals:
                    if (
                        partner.signal_type == partner_kind
                        and partner.stroke_index == s.stroke_index + 2
                    ):
                        dropped_ids.add(id(partner))

    if not dropped_ids:
        return signals
    return [s for s in signals if id(s) not in dropped_ids]


def _filter_invalidated_tail(
    strokes: list[Stroke],
    divergences: list[DivergenceSignal],
    signals: list[ChanSignal],
    developing_stroke: DevelopingStroke | None,
) -> tuple[list[DivergenceSignal], list[ChanSignal]]:
    """Drop stale divergences/signals pinned to an actively-extending final stroke.

    When `developing_stroke` shares `strokes[-1]`'s direction and start bar,
    live price has already broken past `strokes[-1]`'s end pivot — so that
    pivot is not a completed turning point and any `buy_1/sell_1/...` pinned
    to `strokes[-1]` is causally invalidated.
    """
    if not strokes or developing_stroke is None:
        return divergences, signals
    last = strokes[-1]
    extending_last = (
        developing_stroke.direction == last.direction
        and developing_stroke.start_raw_index == last.start_raw_index
    )
    if not extending_last:
        return divergences, signals

    clean_divs = [d for d in divergences if d.leaving_stroke_index != last.index]
    clean_sigs = [s for s in signals if s.stroke_index != last.index]
    return clean_divs, clean_sigs


def _derive_trend_state(
    strokes: list[Stroke],
    zhongshus: list[Zhongshu],
    signals: list[ChanSignal],
    price_vs_zs: str,
    latest_close: float,
) -> Literal["uptrend", "zhongshu_chop", "downtrend"]:
    """Classify structural trend state under Lesson 17/29 (shared by live & backtest).

    - Downside-safe Lesson 17/29: a shallow dip inside `[DD, ZD]` with no
      `sell_3` on `active_zs` and no descending non-overlapping box pair stays
      `zhongshu_chop` rather than flipping immediately to `downtrend`.
    - Expanded `[L2]` mid-range guard: an `[L2]` box's inner `ZG` can sit
      deep inside its wide `[DD, GG]` range, so `ZG < close <= GG` without a
      post-box `buy_3` stays `zhongshu_chop` rather than falsely reading
      `uptrend`. Level-1 boxes keep `above_zg -> uptrend`.
    """
    active_zs = zhongshus[-1] if zhongshus else None
    if active_zs is not None:
        if price_vs_zs == "above_zg":
            if active_zs.level >= 2:
                has_post_box_buy3 = any(
                    s.signal_type == "buy_3"
                    and s.zhongshu_index == active_zs.index
                    and s.stroke_index > active_zs.end_stroke_index
                    for s in signals
                )
                if latest_close > active_zs.gg or has_post_box_buy3:
                    return "uptrend"
                return "zhongshu_chop"
            return "uptrend"
        if price_vs_zs == "below_zd":
            has_active_sell3 = any(
                s.signal_type == "sell_3" and s.zhongshu_index == active_zs.index
                for s in signals
            )
            broke_outer_floor = latest_close < active_zs.dd
            descending_boxes = (
                len(zhongshus) >= 2 and zhongshus[-1].gg < zhongshus[-2].dd
            )
            if has_active_sell3 or broke_outer_floor or descending_boxes:
                return "downtrend"
            return "zhongshu_chop"
        return "zhongshu_chop"

    if len(strokes) >= 2:
        if strokes[-1].end_price > strokes[0].start_price and strokes[-1].direction == "up":
            return "uptrend"
        if strokes[-1].end_price < strokes[0].start_price and strokes[-1].direction == "down":
            return "downtrend"
    return "zhongshu_chop"


def detect_divergences(
    strokes: list[Stroke],
    zhongshus: list[Zhongshu],
    area_threshold: float = 0.95,
    overlap_tolerance_pct: float = 0.0,
) -> list[DivergenceSignal]:
    """Detect Top/Bottom Divergence (顶/底背驰) by comparing entering vs leaving MACD area & peak.

    `area_threshold` tunes the entering-vs-leaving Zhongshu divergence sensitivity
    (textbook default 0.95). The stricter consolidation-divergence and latest-pair
    checks stay capped at `min(0.90, area_threshold)`, so the default behavior is
    unchanged.
    """
    divergences: list[DivergenceSignal] = []
    seen_leaving: set[int] = set()
    # Consolidation-divergence / latest-pair checks keep the stricter 0.90 cap
    # unless a tighter threshold is explicitly configured.
    inner_threshold = min(0.90, area_threshold)

    for zs in zhongshus:
        enter_idx = zs.start_stroke_index - 1
        exit_pair = _resolve_zhongshu_exit(strokes, zs, overlap_tolerance_pct=overlap_tolerance_pct)
        leave_idx = exit_pair[0] if exit_pair is not None else zs.end_stroke_index + 1

        # 1. Consolidation Divergence (盘整背驰) inside extended Zhongshus (stroke_count >= 5)
        if zs.stroke_count >= 5 and enter_idx >= 0:
            entering = strokes[enter_idx]
            if entering.macd_area > 0:
                inner_same = [
                    s
                    for s in strokes[zs.start_stroke_index : zs.end_stroke_index + 1]
                    if s.direction == entering.direction and s.macd_area > 0
                ]
                if entering.direction == "up" and inner_same:
                    peak_s = max(inner_same, key=lambda s: s.high)
                    if peak_s.index not in seen_leaving and peak_s.high > entering.high:
                        area_ratio = peak_s.macd_area / entering.macd_area
                        peak_ratio = (peak_s.macd_peak / entering.macd_peak) if entering.macd_peak > 0 else 1.0
                        if area_ratio < inner_threshold:
                            divergences.append(
                                DivergenceSignal(
                                    kind="top_divergence",
                                    timestamp=peak_s.end_timestamp,
                                    price=peak_s.high,
                                    entering_stroke_index=entering.index,
                                    leaving_stroke_index=peak_s.index,
                                    entering_macd_area=entering.macd_area,
                                    leaving_macd_area=peak_s.macd_area,
                                    entering_macd_peak=entering.macd_peak,
                                    leaving_macd_peak=peak_s.macd_peak,
                                    area_ratio=round(area_ratio, 4),
                                    peak_ratio=round(peak_ratio, 4),
                                )
                            )
                            seen_leaving.add(peak_s.index)
                elif entering.direction == "down" and inner_same:
                    trough_s = min(inner_same, key=lambda s: s.low)
                    if trough_s.index not in seen_leaving and trough_s.low < entering.low:
                        area_ratio = trough_s.macd_area / entering.macd_area
                        peak_ratio = (trough_s.macd_peak / entering.macd_peak) if entering.macd_peak > 0 else 1.0
                        if area_ratio < inner_threshold:
                            divergences.append(
                                DivergenceSignal(
                                    kind="bottom_divergence",
                                    timestamp=trough_s.end_timestamp,
                                    price=trough_s.low,
                                    entering_stroke_index=entering.index,
                                    leaving_stroke_index=trough_s.index,
                                    entering_macd_area=entering.macd_area,
                                    leaving_macd_area=trough_s.macd_area,
                                    entering_macd_peak=entering.macd_peak,
                                    leaving_macd_peak=trough_s.macd_peak,
                                    area_ratio=round(area_ratio, 4),
                                    peak_ratio=round(peak_ratio, 4),
                                )
                            )
                            seen_leaving.add(trough_s.index)

        if enter_idx < 0 or leave_idx >= len(strokes):
            continue

        entering = strokes[enter_idx]
        leaving = strokes[leave_idx]
        if entering.direction != leaving.direction:
            continue

        if entering.macd_area <= 0 or leaving.macd_area <= 0:
            continue

        area_ratio = leaving.macd_area / entering.macd_area
        peak_ratio = (leaving.macd_peak / entering.macd_peak) if entering.macd_peak > 0 else 1.0

        if entering.direction == "up" and leaving.high > entering.high:
            if area_ratio < area_threshold or (area_ratio < area_threshold + 0.10 and peak_ratio < 0.90):
                divergences.append(
                    DivergenceSignal(
                        kind="top_divergence",
                        timestamp=leaving.end_timestamp,
                        price=leaving.high,
                        entering_stroke_index=entering.index,
                        leaving_stroke_index=leaving.index,
                        entering_macd_area=entering.macd_area,
                        leaving_macd_area=leaving.macd_area,
                        entering_macd_peak=entering.macd_peak,
                        leaving_macd_peak=leaving.macd_peak,
                        area_ratio=round(area_ratio, 4),
                        peak_ratio=round(peak_ratio, 4),
                    )
                )
                seen_leaving.add(leaving.index)
        elif entering.direction == "down" and leaving.low < entering.low:
            if area_ratio < area_threshold or (area_ratio < area_threshold + 0.10 and peak_ratio < 0.90):
                divergences.append(
                    DivergenceSignal(
                        kind="bottom_divergence",
                        timestamp=leaving.end_timestamp,
                        price=leaving.low,
                        entering_stroke_index=entering.index,
                        leaving_stroke_index=leaving.index,
                        entering_macd_area=entering.macd_area,
                        leaving_macd_area=leaving.macd_area,
                        entering_macd_peak=entering.macd_peak,
                        leaving_macd_peak=leaving.macd_peak,
                        area_ratio=round(area_ratio, 4),
                        peak_ratio=round(peak_ratio, 4),
                    )
                )
                seen_leaving.add(leaving.index)

    # Also check the latest pair of same-direction strokes for fresh swing divergence
    if len(strokes) >= 3:
        latest = strokes[-1]
        prev_same = strokes[-3]
        if (
            latest.index not in seen_leaving
            and latest.direction == prev_same.direction
            and prev_same.macd_area > 0
            and latest.macd_area > 0
        ):
            area_ratio = latest.macd_area / prev_same.macd_area
            peak_ratio = (latest.macd_peak / prev_same.macd_peak) if prev_same.macd_peak > 0 else 1.0
            if latest.direction == "up" and latest.high > prev_same.high and area_ratio < inner_threshold:
                divergences.append(
                    DivergenceSignal(
                        kind="top_divergence",
                        timestamp=latest.end_timestamp,
                        price=latest.high,
                        entering_stroke_index=prev_same.index,
                        leaving_stroke_index=latest.index,
                        entering_macd_area=prev_same.macd_area,
                        leaving_macd_area=latest.macd_area,
                        entering_macd_peak=prev_same.macd_peak,
                        leaving_macd_peak=latest.macd_peak,
                        area_ratio=round(area_ratio, 4),
                        peak_ratio=round(peak_ratio, 4),
                    )
                )
            elif latest.direction == "down" and latest.low < prev_same.low and area_ratio < inner_threshold:
                divergences.append(
                    DivergenceSignal(
                        kind="bottom_divergence",
                        timestamp=latest.end_timestamp,
                        price=latest.low,
                        entering_stroke_index=prev_same.index,
                        leaving_stroke_index=latest.index,
                        entering_macd_area=prev_same.macd_area,
                        leaving_macd_area=latest.macd_area,
                        entering_macd_peak=prev_same.macd_peak,
                        leaving_macd_peak=latest.macd_peak,
                        area_ratio=round(area_ratio, 4),
                        peak_ratio=round(peak_ratio, 4),
                    )
                )

    return divergences


def classify_chan_signals(
    strokes: list[Stroke],
    zhongshus: list[Zhongshu],
    divergences: list[DivergenceSignal],
    overlap_tolerance_pct: float = 0.0,
    allow_reclaim_buy2: bool = False,
    min_env_overlap_ratio: float = 0.15,
) -> list[ChanSignal]:
    """Classify Chan Theory Buy/Sell 1-3 signals and Zhongshu Expansion.

    With `allow_reclaim_buy2=True`, a V-bottom recovery that breaks below a
    Zhongshu ZD, reclaims back above it, and holds a higher-low pullback also
    emits a secondary Buy 2 (二买 · Reclaim Higher-Low).

    The envelope-overlap Expansion signal requires the same meaningful overlap
    ratio as `expand_l2_zhongshus` (`overlap_h / min_env_h >=
    min_env_overlap_ratio`) so a tiny 1-day wick graze never stamps a stray
    `Exp` pill on two boxes that did not merge.
    """
    signals: list[ChanSignal] = []

    # 1. Buy 1 (一买) & Sell 1 (一卖) from divergences, plus Buy 2 (二买) & Sell 2 (二卖)
    for div in divergences:
        leave_idx = div.leaving_stroke_index
        if div.kind == "bottom_divergence":
            signals.append(
                ChanSignal(
                    signal_type="buy_1",
                    label="1st Buy (一买 · Bottom Divergence)",
                    timestamp=div.timestamp,
                    price=div.price,
                    stroke_index=leave_idx,
                    details=(
                        f"Bottom divergence: MACD area ratio {div.area_ratio:.2f}, "
                        f"peak ratio {div.peak_ratio:.2f}"
                    ),
                )
            )
            # Buy 2: pullback down-stroke (leave_idx + 2) holding Buy 1 support (allowing tiny inward spike)
            if leave_idx + 2 < len(strokes):
                pullback = strokes[leave_idx + 2]
                buy1_floor = div.price * (1.0 - overlap_tolerance_pct)
                held_support = pullback.low >= buy1_floor if overlap_tolerance_pct > 0 else pullback.low > div.price
                if pullback.direction == "down" and held_support:
                    note = (
                        f"Higher low {pullback.low:.2f} above Buy 1 low {div.price:.2f}"
                        if pullback.low > div.price
                        else f"Held Buy 1 support {div.price:.2f} (minor spike to {pullback.low:.2f} within {overlap_tolerance_pct:.1%} tolerance)"
                    )
                    signals.append(
                        ChanSignal(
                            signal_type="buy_2",
                            label="2nd Buy (二买 · Higher-Low Pullback)",
                            timestamp=pullback.end_timestamp,
                            price=pullback.low,
                            stroke_index=pullback.index,
                            details=note,
                        )
                    )
        else:
            signals.append(
                ChanSignal(
                    signal_type="sell_1",
                    label="1st Sell (一卖 · Top Divergence)",
                    timestamp=div.timestamp,
                    price=div.price,
                    stroke_index=leave_idx,
                    details=(
                        f"Top divergence: MACD area ratio {div.area_ratio:.2f}, "
                        f"peak ratio {div.peak_ratio:.2f}"
                    ),
                )
            )
            # Sell 2: rebound up-stroke (leave_idx + 2) holding Sell 1 resistance (allowing tiny inward spike)
            if leave_idx + 2 < len(strokes):
                rebound = strokes[leave_idx + 2]
                sell1_ceil = div.price * (1.0 + overlap_tolerance_pct)
                held_resistance = rebound.high <= sell1_ceil if overlap_tolerance_pct > 0 else rebound.high < div.price
                if rebound.direction == "up" and held_resistance:
                    note = (
                        f"Lower high {rebound.high:.2f} below Sell 1 high {div.price:.2f}"
                        if rebound.high < div.price
                        else f"Held Sell 1 resistance {div.price:.2f} (minor spike to {rebound.high:.2f} within {overlap_tolerance_pct:.1%} tolerance)"
                    )
                    signals.append(
                        ChanSignal(
                            signal_type="sell_2",
                            label="2nd Sell (二卖 · Lower-High Bounce)",
                            timestamp=rebound.end_timestamp,
                            price=rebound.high,
                            stroke_index=rebound.index,
                            details=note,
                        )
                    )

    # 1b. V-bottom / Zhongshu ZD reclaim Buy 2 (allow_reclaim_buy2): a down-stroke
    # breakdown below ZD, an up-stroke reclaim back above ZD, and a subsequent
    # higher-low pullback that holds -> secondary Buy 2 re-entry cue.
    buy2_strokes: set[int] = {s.stroke_index for s in signals if s.signal_type == "buy_2"}
    if allow_reclaim_buy2:
        for zs in zhongshus:
            k_hi = min(zs.end_stroke_index + 3, len(strokes) - 3)
            for k in range(zs.end_stroke_index, k_hi + 1):
                s_down = strokes[k]
                s_reclaim = strokes[k + 1]
                s_pullback = strokes[k + 2]
                if not (
                    s_down.direction == "down"
                    and s_down.low < zs.zd
                    and s_reclaim.direction == "up"
                    and s_reclaim.high >= zs.zd
                    and s_pullback.direction == "down"
                ):
                    continue
                floor = s_down.low * (1.0 - overlap_tolerance_pct)
                held = (
                    s_pullback.low >= floor
                    if overlap_tolerance_pct > 0
                    else s_pullback.low > s_down.low
                )
                if held and s_pullback.index not in buy2_strokes:
                    buy2_strokes.add(s_pullback.index)
                    signals.append(
                        ChanSignal(
                            signal_type="buy_2",
                            label="2nd Buy (二买 · Reclaim Higher-Low)",
                            timestamp=s_pullback.end_timestamp,
                            price=s_pullback.low,
                            stroke_index=s_pullback.index,
                            zhongshu_index=zs.index,
                            details=f"Reclaimed ZD {zs.zd:.2f} after breakdown to {s_down.low:.2f}; higher-low pullback held {s_pullback.low:.2f}",
                        )
                    )
                    break

    # 2. Buy 3 (三买), Sell 3 (三卖), and symmetric Zhongshu Expansion (中枢扩展)
    emitted_signals: set[tuple[str, int]] = set()
    for zs in zhongshus:
        zg_support, zd_resistance = _fuzzy_bounds(zs.zg, zs.zd, overlap_tolerance_pct)

        # Normally the leaving stroke is `end_stroke_index + 1` and retest is `+ 2`.
        exit_pair = _resolve_zhongshu_exit(strokes, zs, overlap_tolerance_pct=overlap_tolerance_pct)
        if exit_pair is None or exit_pair[1] is None:
            continue
        leave_idx, retest_idx = exit_pair

        leaving = strokes[leave_idx]
        retest = strokes[retest_idx]

        # Buy 3: breakout above ZG with pullback holding ZG support (allowing small spike back into ZG)
        buy3_held = retest.low >= zg_support if overlap_tolerance_pct > 0 else retest.low > zs.zg
        if leaving.direction == "up" and leaving.high > zs.zg and retest.direction == "down" and buy3_held:
            buy3_note = (
                f"Pullback low {retest.low:.2f} held above ZG {zs.zg:.2f}"
                if retest.low > zs.zg
                else f"Pullback low {retest.low:.2f} held ZG {zs.zg:.2f} support (minor spike within {overlap_tolerance_pct:.1%} tolerance)"
            )
            signals.append(
                ChanSignal(
                    signal_type="buy_3",
                    label="3rd Buy (三买 · Breakout Pullback)",
                    timestamp=retest.end_timestamp,
                    price=retest.low,
                    stroke_index=retest.index,
                    zhongshu_index=zs.index,
                    details=buy3_note,
                )
            )
            # Symmetric Zhongshu Expansion: subsequent down-stroke penetrates back inside ZG after Buy 3
            for k in range(retest_idx + 1, min(retest_idx + 4, len(strokes))):
                later = strokes[k]
                reentered = later.low < zg_support if overlap_tolerance_pct > 0 else later.low <= zs.zg
                if later.direction == "down" and reentered:
                    key = ("zhongshu_expansion", later.index)
                    if key not in emitted_signals:
                        emitted_signals.add(key)
                        signals.append(
                            ChanSignal(
                                signal_type="zhongshu_expansion",
                                label="Range Expansion (中枢扩展)",
                                timestamp=later.end_timestamp,
                                price=later.low,
                                stroke_index=later.index,
                                zhongshu_index=zs.index,
                                details=f"Pullback {later.low:.2f} re-entered ZG {zs.zg:.2f} after Buy 3",
                            )
                        )
                    break

        # Sell 3: breakdown below ZD with rebound rejecting at ZD resistance (allowing small spike back into ZD)
        sell3_held = retest.high <= zd_resistance if overlap_tolerance_pct > 0 else retest.high < zs.zd
        if leaving.direction == "down" and leaving.low < zs.zd and retest.direction == "up" and sell3_held:
            sell3_note = (
                f"Rebound high {retest.high:.2f} rejected below ZD {zs.zd:.2f}"
                if retest.high < zs.zd
                else f"Rebound high {retest.high:.2f} rejected at ZD {zs.zd:.2f} (minor spike within {overlap_tolerance_pct:.1%} tolerance)"
            )
            signals.append(
                ChanSignal(
                    signal_type="sell_3",
                    label="3rd Sell (三卖 · Breakdown Rejection)",
                    timestamp=retest.end_timestamp,
                    price=retest.high,
                    stroke_index=retest.index,
                    zhongshu_index=zs.index,
                    details=sell3_note,
                )
            )
            # Zhongshu Expansion: subsequent up-stroke penetrates back above ZD after Sell 3
            for k in range(retest_idx + 1, min(retest_idx + 4, len(strokes))):
                later = strokes[k]
                reclaimed = later.high > zd_resistance if overlap_tolerance_pct > 0 else later.high >= zs.zd
                if later.direction == "up" and reclaimed:
                    key = ("zhongshu_expansion", later.index)
                    if key not in emitted_signals:
                        emitted_signals.add(key)
                        signals.append(
                            ChanSignal(
                                signal_type="zhongshu_expansion",
                                label="Range Expansion (中枢扩展)",
                                timestamp=later.end_timestamp,
                                price=later.high,
                                stroke_index=later.index,
                                zhongshu_index=zs.index,
                                details=f"Rebound {later.high:.2f} reclaimed ZD {zs.zd:.2f} after Sell 3",
                            )
                        )
                    break

    # 3. Consecutive-Zhongshu [DD, GG] strict envelope-overlap Expansion (Lesson 20)
    for prev_zs, curr_zs in zip(zhongshus, zhongshus[1:]):
        overlap_h = min(prev_zs.gg, curr_zs.gg) - max(prev_zs.dd, curr_zs.dd)
        min_env_h = min(prev_zs.gg - prev_zs.dd, curr_zs.gg - curr_zs.dd)
        if (
            overlap_h > 0
            and min_env_h > 0
            and (overlap_h / min_env_h) >= min_env_overlap_ratio
        ):
            key = ("zhongshu_expansion", curr_zs.end_stroke_index)
            if key not in emitted_signals:
                emitted_signals.add(key)
                exp_price = (
                    strokes[curr_zs.end_stroke_index].end_price
                    if 0 <= curr_zs.end_stroke_index < len(strokes)
                    else curr_zs.zg
                )
                signals.append(
                    ChanSignal(
                        signal_type="zhongshu_expansion",
                        label="Range Expansion (中枢扩展)",
                        timestamp=curr_zs.end_timestamp,
                        price=exp_price,
                        stroke_index=curr_zs.end_stroke_index,
                        zhongshu_index=curr_zs.index,
                        details=(
                            f"Volatility envelope [{curr_zs.dd:.2f}, {curr_zs.gg:.2f}] overlapped "
                            f"prior Zhongshu [{prev_zs.dd:.2f}, {prev_zs.gg:.2f}]"
                        ),
                    )
                )

    signals.sort(key=lambda s: (s.stroke_index, s.timestamp))
    return signals


def analyze_chan_structure(
    df: pd.DataFrame,
    timeframe: Timeframe,
    overlap_tolerance_pct: float = 0.01,
    merge_overlapping_zhongshus: bool = False,
    max_extension_strokes: int = 9,
    divergence_area_threshold: float = 0.95,
    allow_reclaim_buy2: bool = False,
) -> ChanTimeframeAnalysis:
    """Run full deterministic Chan Theory analysis for a single timeframe."""
    if df is None or df.empty:
        return ChanTimeframeAnalysis(
            timeframe=timeframe,
            merged_bar_count=0,
            fractal_count=0,
            stroke_count=0,
        )

    if "macd_hist" in df.columns:
        macd_hist = df["macd_hist"].to_numpy(dtype=float)
    else:
        macd_hist = compute_macd(df["close"])["macd_hist"].to_numpy(dtype=float)

    merged = merge_klines(df)
    fractals = detect_fractals(merged)
    strokes = build_strokes(fractals, macd_hist, merged_bars=merged)
    l1_zhongshus = detect_zhongshus(
        strokes,
        overlap_tolerance_pct=overlap_tolerance_pct,
        merge_overlapping=merge_overlapping_zhongshus,
        max_extension_strokes=max_extension_strokes,
    )
    divergences = detect_divergences(
        strokes,
        l1_zhongshus,
        area_threshold=divergence_area_threshold,
        overlap_tolerance_pct=overlap_tolerance_pct,
    )
    if overlap_tolerance_pct > 0 or merge_overlapping_zhongshus:
        strict_zss = detect_zhongshus(
            strokes,
            overlap_tolerance_pct=0.0,
            merge_overlapping=False,
            max_extension_strokes=max_extension_strokes,
        )
        all_divs = [
            *divergences,
            *detect_divergences(
                strokes,
                strict_zss,
                area_threshold=divergence_area_threshold,
                overlap_tolerance_pct=0.0,
            ),
        ]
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
        divergences = sorted(combined.values(), key=lambda d: d.leaving_stroke_index)
    l1_signals = classify_chan_signals(
        strokes,
        l1_zhongshus,
        divergences,
        overlap_tolerance_pct=overlap_tolerance_pct,
        allow_reclaim_buy2=allow_reclaim_buy2,
    )
    zhongshus, zs_index_map = expand_l2_zhongshus(l1_zhongshus)
    signals = _remap_signal_zhongshu_indices(l1_signals, zs_index_map)
    signals = _prune_merged_l2_signals(signals, zhongshus, zs_index_map)
    developing_stroke = compute_developing_stroke(df, strokes, macd_hist)
    divergences, signals = _filter_invalidated_tail(
        strokes, divergences, signals, developing_stroke
    )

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

    latest_signal = signals[-1] if signals else None
    trend_state = _derive_trend_state(strokes, zhongshus, signals, price_vs_zs, latest_close)

    return ChanTimeframeAnalysis(
        timeframe=timeframe,
        merged_bar_count=len(merged),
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
        price_vs_zhongshu=price_vs_zs,
        strokes=strokes[-12:],
        developing_stroke=developing_stroke,
    )


def evaluate_interval_nesting(
    weekly_chan: ChanTimeframeAnalysis,
    daily_chan: ChanTimeframeAnalysis,
    weekly_indicators: IndicatorSnapshot,
    daily_indicators: IndicatorSnapshot,
    hourly_chan: ChanTimeframeAnalysis | None = None,
) -> IntervalNestingResult:
    """Cross-reference Weekly structure/key SMAs with Daily Buy/Sell 1-3 signals (区间套)."""
    close = daily_indicators.close
    near_smas: list[str] = []
    for label, sma_val in [
        ("50W SMA", weekly_indicators.sma_50),
        ("120W SMA", weekly_indicators.sma_120),
        ("200W SMA", weekly_indicators.sma_200),
    ]:
        if sma_val and sma_val > 0:
            dist_pct = abs(close - sma_val) / sma_val
            if dist_pct <= 0.04:
                near_smas.append(f"{label} ({sma_val:.2f})")

    w_sig = weekly_chan.latest_signal.signal_type if weekly_chan.latest_signal else None
    d_sig = daily_chan.latest_signal.signal_type if daily_chan.latest_signal else None

    # Strict Weekly 3rd Sell Filter:
    # Confirmed break below Weekly ZD PLUS a failed Daily-level retest
    weekly_below_zd = (
        weekly_chan.active_zhongshu is not None
        and close < weekly_chan.active_zhongshu.zd
    )
    weekly_has_sell3_pressure = w_sig == "sell_3" or weekly_below_zd

    # A fresh Daily Buy signal (bottom divergence, higher low, or pullback support) negates
    # failed-retest confirmation: a straight-down break below Weekly ZD is NOT by itself a
    # failed Daily retest (that would confirm the Weekly Sell 3 on every V-bottom whipsaw).
    daily_retest_failed = False
    if weekly_chan.active_zhongshu is not None:
        w_zd = weekly_chan.active_zhongshu.zd
        if close < w_zd and d_sig not in {"buy_1", "buy_2", "buy_3"}:
            if d_sig in {"sell_2", "sell_3"}:
                # Explicit Daily Sell 2/3 below Weekly ZD.
                daily_retest_failed = True
            elif (
                daily_chan.latest_stroke is not None
                and daily_chan.latest_stroke.direction == "up"
                and daily_chan.latest_stroke.high < w_zd
                and (
                    daily_chan.price_vs_zhongshu == "below_zd"
                    or daily_chan.trend_state == "downtrend"
                )
            ):
                # Daily rebound that failed to reclaim Weekly ZD.
                daily_retest_failed = True
            elif len(daily_chan.strokes) >= 2:
                retest_up = daily_chan.strokes[-2]
                roll_down = daily_chan.strokes[-1]
                if (
                    retest_up.direction == "up"
                    and retest_up.high < w_zd
                    and roll_down.direction == "down"
                    and roll_down.low < retest_up.start_price
                    and (
                        daily_chan.price_vs_zhongshu == "below_zd"
                        or daily_chan.trend_state == "downtrend"
                    )
                ):
                    # Daily rebound failed below Weekly ZD and rolled over to a lower low.
                    daily_retest_failed = True

    strict_weekly_sell3_confirmed = bool(weekly_has_sell3_pressure and daily_retest_failed)

    bullish_weekly = w_sig in {"buy_1", "buy_2", "buy_3"} or weekly_chan.trend_state == "uptrend"
    bearish_weekly = w_sig in {"sell_1", "sell_2", "sell_3"} or weekly_chan.trend_state == "downtrend"
    bullish_daily = d_sig in {"buy_1", "buy_2", "buy_3"}
    bearish_daily = d_sig in {"sell_1", "sell_2", "sell_3"}

    aligned = (bullish_weekly and bullish_daily) or (bearish_weekly and bearish_daily) or strict_weekly_sell3_confirmed

    trend_labels = {
        "uptrend": "uptrend",
        "zhongshu_chop": "consolidation (盘整)",
        "downtrend": "downtrend",
    }
    weekly_trend_text = trend_labels.get(weekly_chan.trend_state, weekly_chan.trend_state)
    daily_trend_text = trend_labels.get(daily_chan.trend_state, daily_chan.trend_state)

    weekly_context = (
        f"Weekly trend: {weekly_trend_text}"
        + (f" (latest signal: {weekly_chan.latest_signal.label})" if weekly_chan.latest_signal else "")
        + (f"; price is near {', '.join(near_smas)}" if near_smas else "")
    )
    daily_confirmation = (
        f"Daily trend: {daily_trend_text}"
        + (f" (latest signal: {daily_chan.latest_signal.label})" if daily_chan.latest_signal else "")
    )

    if strict_weekly_sell3_confirmed:
        summary = (
            "Weekly breakdown confirmed: price fell below weekly range support and failed its daily bounce."
        )
    elif bullish_weekly and bullish_daily:
        summary = "Bullish alignment: weekly uptrend/support is backed by a daily buy signal."
    elif bearish_weekly and bearish_daily:
        summary = "Bearish alignment: weekly weakness is confirmed by a daily sell signal."
    elif near_smas and bullish_daily:
        summary = f"Strong support zone: daily buy signal near {', '.join(near_smas)}."
    else:
        summary = (
            "Weekly and daily trends aren't aligned yet — follow the weekly position cap and watch the "
            "daily support/resistance levels."
        )

    # Hourly (1H) interval-nesting confirmation.
    hourly_confirmation: str | None = None
    if hourly_chan is not None:
        hourly_trend_text = trend_labels.get(hourly_chan.trend_state, hourly_chan.trend_state)
        hourly_confirmation = f"Hourly trend: {hourly_trend_text}" + (
            f" (latest signal: {hourly_chan.latest_signal.label})" if hourly_chan.latest_signal else ""
        )

        # Is Daily close within 2.5% of any key Weekly/Daily pivot?
        candidate_pivots: list[float] = []
        if weekly_chan.active_zhongshu is not None:
            candidate_pivots.extend(
                [weekly_chan.active_zhongshu.zg, weekly_chan.active_zhongshu.zd]
            )
        if daily_chan.active_zhongshu is not None:
            candidate_pivots.extend([daily_chan.active_zhongshu.zg, daily_chan.active_zhongshu.zd])
        if daily_indicators.volume_profile and daily_indicators.volume_profile.poc:
            candidate_pivots.append(daily_indicators.volume_profile.poc)
        near_key_pivot = any(
            abs(close - pivot) / pivot <= 0.025 for pivot in candidate_pivots if pivot
        ) or bool(near_smas)

        if (
            near_key_pivot
            and hourly_chan.latest_signal is not None
            and hourly_chan.latest_signal.signal_type
            in {"buy_1", "buy_2", "buy_3", "sell_1", "sell_2", "sell_3"}
        ):
            hourly_confirmation += (
                f" — early 1H {hourly_chan.latest_signal.label} firing near key pivot"
            )
            if not (
                strict_weekly_sell3_confirmed
                or (bullish_weekly and bullish_daily)
                or (bearish_weekly and bearish_daily)
                or (near_smas and bullish_daily)
            ):
                summary = (
                    f"Early 1H timing cue: {hourly_chan.latest_signal.label} near a key "
                    "Weekly/Daily pivot — follow the weekly position cap and watch confirmation."
                )

    return IntervalNestingResult(
        aligned=aligned,
        summary=summary,
        weekly_context=weekly_context,
        daily_confirmation=daily_confirmation,
        near_weekly_key_smas=near_smas,
        strict_weekly_sell3_confirmed=strict_weekly_sell3_confirmed,
        hourly_confirmation=hourly_confirmation,
    )
