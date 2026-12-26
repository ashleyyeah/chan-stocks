"""Visible-Range Volume by Price (Volume Profile) with POC and 70% Value Area."""

from __future__ import annotations

import numpy as np
import pandas as pd

from chan_stocks.models import VolumeProfileBin, VolumeProfileResult


def compute_volume_profile(
    df: pd.DataFrame,
    n_bins: int = 24,
    value_area_pct: float = 0.70,
    visible_bars: int | None = None,
) -> VolumeProfileResult | None:
    """Compute visible-range Volume by Price split by up-bar vs down-bar volume.

    Returns POC (Point of Control) and 70% Value Area bounds (VAH / VAL).
    """
    if df is None or df.empty:
        return None
    if n_bins < 2:
        raise ValueError("n_bins must be >= 2")

    window = df.tail(visible_bars) if visible_bars and len(df) > visible_bars else df
    low_min = float(window["low"].min())
    high_max = float(window["high"].max())

    if not np.isfinite(low_min) or not np.isfinite(high_max):
        return None

    if high_max <= low_min:
        high_max = low_min + max(abs(low_min) * 0.01, 0.01)

    edges = np.linspace(low_min, high_max, n_bins + 1)
    bin_width = edges[1] - edges[0]
    up_vol = np.zeros(n_bins, dtype=float)
    down_vol = np.zeros(n_bins, dtype=float)

    opens = window["open"].to_numpy(dtype=float)
    highs = window["high"].to_numpy(dtype=float)
    lows = window["low"].to_numpy(dtype=float)
    closes = window["close"].to_numpy(dtype=float)
    volumes = window["volume"].to_numpy(dtype=float)

    for o, h, l, c, v in zip(opens, highs, lows, closes, volumes):
        if v <= 0 or not np.isfinite(v):
            continue
        is_up = c >= o
        target = up_vol if is_up else down_vol

        if h <= l:
            idx = int(np.clip((c - low_min) / bin_width, 0, n_bins - 1))
            target[idx] += v
            continue

        # Distribute volume proportionally across overlapped price bins
        start_bin = int(np.clip((l - low_min) / bin_width, 0, n_bins - 1))
        end_bin = int(np.clip((h - low_min) / bin_width, 0, n_bins - 1))
        bar_span = h - l
        for b in range(start_bin, end_bin + 1):
            overlap = min(h, edges[b + 1]) - max(l, edges[b])
            if overlap > 0:
                target[b] += v * (overlap / bar_span)

    totals = up_vol + down_vol
    total_volume = float(totals.sum())

    bins = [
        VolumeProfileBin(
            price_low=round(float(edges[i]), 4),
            price_high=round(float(edges[i + 1]), 4),
            price_mid=round(float((edges[i] + edges[i + 1]) / 2.0), 4),
            up_volume=round(float(up_vol[i]), 2),
            down_volume=round(float(down_vol[i]), 2),
            total_volume=round(float(totals[i]), 2),
        )
        for i in range(n_bins)
    ]

    if total_volume <= 0:
        mid = round((low_min + high_max) / 2.0, 4)
        return VolumeProfileResult(
            poc=mid,
            vah=round(high_max, 4),
            val=round(low_min, 4),
            total_volume=0.0,
            value_area_pct=value_area_pct,
            bins=bins,
        )

    poc_idx = int(np.argmax(totals))
    poc_price = bins[poc_idx].price_mid

    # Expand Value Area from POC outward until cumulative volume >= value_area_pct
    target_vol = total_volume * value_area_pct
    cum_vol = float(totals[poc_idx])
    lo_idx = poc_idx
    hi_idx = poc_idx

    while cum_vol < target_vol and (lo_idx > 0 or hi_idx < n_bins - 1):
        vol_below = float(totals[lo_idx - 1]) if lo_idx > 0 else -1.0
        vol_above = float(totals[hi_idx + 1]) if hi_idx < n_bins - 1 else -1.0
        if vol_above >= vol_below and hi_idx < n_bins - 1:
            hi_idx += 1
            cum_vol += vol_above
        elif lo_idx > 0:
            lo_idx -= 1
            cum_vol += vol_below
        else:
            break

    return VolumeProfileResult(
        poc=poc_price,
        vah=bins[hi_idx].price_high,
        val=bins[lo_idx].price_low,
        total_volume=round(total_volume, 2),
        value_area_pct=value_area_pct,
        bins=bins,
    )
