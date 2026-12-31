"""StockCharts SharpCharts-style annotated PNG chart renderer using matplotlib GridSpec."""

from __future__ import annotations

import matplotlib

matplotlib.use("Agg")  # headless backend, must precede pyplot imports

from pathlib import Path  # noqa: E402

import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.gridspec import GridSpec  # noqa: E402
from matplotlib.patches import FancyArrowPatch, Rectangle  # noqa: E402

from chan_stocks.indicators.volume_profile import compute_volume_profile  # noqa: E402
from chan_stocks.models import (  # noqa: E402
    ChanSignal,
    ChanTimeframeAnalysis,
    IndicatorSnapshot,
    PivotLevels,
    VolumeProfileResult,
)

# StockCharts-inspired light palette matching the visual reference
_FIG_BG = "#e9eef3"
_HEADER_BG = "#dbe3ec"
_PANEL_BG = "#ffffff"
_GRID_COLOR = "#e2e8f0"
_BORDER_COLOR = "#475569"
_TEXT_DARK = "#0f172a"
_TEXT_MUTED = "#475569"

_UP_CANDLE_FACE = "#ffffff"
_UP_CANDLE_EDGE = "#111827"
_DOWN_CANDLE_COLOR = "#b91c1c"
_VOL_UP_COLOR = "#86efac"
_VOL_DOWN_COLOR = "#fca5a5"
_VOL_EMA_COLOR = "#475569"
_VBP_UP_COLOR = "#6ea87d"
_VBP_DOWN_COLOR = "#c97b8e"

_MA_SPECS: list[tuple[str, str, str, float]] = [
    ("sma_50", "SMA(50)", "#2563eb", 1.35),
    ("sma_200", "SMA(200)", "#d97706", 1.55),
    ("ema_21", "EMA(21)", "#c026d3", 1.35),
    ("sma_120", "SMA(120)", "#15803d", 1.35),
]

_ZS_FILL = "#bfdbfe"
_ZS_EDGE = "#2563eb"
_WATCHPOINT_COLOR = "#ea580c"
_TEAL_POS = "#2d8a8a"
_TEAL_NEG = "#5b8c9a"
_TEAL_FILL = "#a7d3d4"


def _has_signal(df: pd.DataFrame, col: str) -> bool:
    return col in df.columns and bool(pd.to_numeric(df[col], errors="coerce").notna().any())


def _fmt_price(val: float | None, digits: int = 2) -> str:
    if val is None or not np.isfinite(val):
        return "n/a"
    return f"{val:,.{digits}f}"


def _fmt_vol(val: float) -> str:
    if not np.isfinite(val):
        return "0"
    if val >= 1e9:
        return f"{val / 1e9:.2f}B"
    if val >= 1e6:
        return f"{val / 1e6:.2f}M"
    if val >= 1e3:
        return f"{val / 1e3:.1f}K"
    return f"{val:.0f}"


def _normalize_window(df: pd.DataFrame, visible_bars: int) -> pd.DataFrame:
    """Return trailing `visible_bars` with lowercase columns and UTC-naive DatetimeIndex."""
    win = df.tail(visible_bars).copy()
    win.columns = [str(c).lower() for c in win.columns]
    if isinstance(win.index, pd.DatetimeIndex) and win.index.tz is not None:
        win.index = win.index.tz_convert("UTC").tz_localize(None)
    return win


def _parse_naive_ts(timestamp: str) -> pd.Timestamp | None:
    try:
        ts = pd.Timestamp(timestamp)
    except (ValueError, TypeError):
        return None
    if pd.isna(ts):
        return None
    if ts.tzinfo is not None:
        ts = ts.tz_convert("UTC").tz_localize(None)
    return ts


def _locate_visible_index(
    index: pd.DatetimeIndex,
    timestamp: str,
    max_gap_days: int = 10,
) -> int | None:
    """Map a timestamp to an integer bar position inside the visible window.

    Returns None when the timestamp lies outside `[index[0] - gap, index[-1] + gap]`
    so historical out-of-window events never clump at x = 0.
    """
    if len(index) == 0:
        return None
    ts = _parse_naive_ts(timestamp)
    if ts is None:
        return None
    gap = pd.Timedelta(days=max_gap_days)
    if ts < index[0] - gap or ts > index[-1] + gap:
        return None
    pos = int(index.get_indexer([ts], method="nearest")[0])
    return max(0, min(len(index) - 1, pos))


def _month_ticks(index: pd.DatetimeIndex) -> tuple[list[int], list[str]]:
    """Build StockCharts-style month abbreviations with 4-digit year on January."""
    positions: list[int] = []
    labels: list[str] = []
    if len(index) == 0:
        return positions, labels

    prev_ym: tuple[int, int] | None = None
    month_positions: list[tuple[int, pd.Timestamp]] = []
    for i, ts in enumerate(index):
        ym = (ts.year, ts.month)
        if ym != prev_ym:
            month_positions.append((i, ts))
            prev_ym = ym

    # Keep ticks readable on long multi-year weekly windows and drop crowded neighbors
    step = max(1, int(np.ceil(len(month_positions) / 14)))
    min_pos_gap = max(3, int(len(index) * 0.055))
    filtered: list[tuple[int, pd.Timestamp]] = []
    for idx_in_list, (pos, ts) in enumerate(month_positions):
        if idx_in_list % step != 0:
            continue
        if filtered and (pos - filtered[-1][0]) < min_pos_gap:
            # Prefer keeping January year transition over an adjacent month label
            if ts.month == 1:
                filtered[-1] = (pos, ts)
            continue
        filtered.append((pos, ts))

    for pos, ts in filtered:
        if ts.month == 1:
            labels.append(str(ts.year))
        else:
            labels.append(ts.strftime("%b"))
        positions.append(pos)
    return positions, labels


def _draw_header(
    fig: plt.Figure,
    symbol: str,
    timeframe_label: str,
    title: str | None,
    df: pd.DataFrame,
) -> None:
    """Draw cool grey-blue SharpCharts header bar at the top of the figure."""
    header_ax = fig.add_axes([0.0, 0.935, 1.0, 0.065], frameon=False)
    header_ax.set_xlim(0, 1)
    header_ax.set_ylim(0, 1)
    header_ax.set_xticks([])
    header_ax.set_yticks([])
    header_ax.add_patch(
        Rectangle((0, 0), 1, 1, facecolor=_HEADER_BG, edgecolor="#94a3b8", linewidth=0.8)
    )

    last = df.iloc[-1]
    prev_close = float(df["close"].iloc[-2]) if len(df) >= 2 else float(last["open"])
    close = float(last["close"])
    chg = close - prev_close
    chg_pct = (chg / prev_close * 100.0) if prev_close else 0.0
    chg_color = "#15803d" if chg >= 0 else "#b91c1c"
    chg_sign = "+" if chg >= 0 else ""

    as_of_str = (
        df.index[-1].strftime("%d-%b-%Y") if isinstance(df.index, pd.DatetimeIndex) else str(df.index[-1])
    )
    display_title = title or f"{symbol.upper()} — {timeframe_label} Chan Structure"
    header_ax.text(
        0.015,
        0.64,
        display_title,
        fontsize=12.5,
        fontweight="bold",
        color=_TEXT_DARK,
        va="center",
        ha="left",
    )
    header_ax.text(
        0.015,
        0.24,
        f"{as_of_str}   •   Trailing {len(df)} {timeframe_label.lower()} bars",
        fontsize=8.2,
        color=_TEXT_MUTED,
        va="center",
        ha="left",
    )

    header_ax.text(
        0.985,
        0.66,
        f"{close:,.2f}",
        fontsize=13.5,
        fontweight="bold",
        color=_TEXT_DARK,
        va="center",
        ha="right",
    )
    ohlv_text = (
        f"O: {float(last['open']):,.2f}   H: {float(last['high']):,.2f}   "
        f"L: {float(last['low']):,.2f}   V: {_fmt_vol(float(last['volume']))}   "
    )
    chg_text = f"{chg_sign}{chg:,.2f} ({chg_sign}{chg_pct:.2f}%)"
    header_ax.text(
        0.845,
        0.24,
        ohlv_text,
        fontsize=8.0,
        color=_TEXT_MUTED,
        va="center",
        ha="right",
    )
    header_ax.text(
        0.985,
        0.24,
        chg_text,
        fontsize=8.3,
        fontweight="bold",
        color=chg_color,
        va="center",
        ha="right",
    )


def _draw_volume_profile(
    ax: plt.Axes,
    df: pd.DataFrame,
    vp: VolumeProfileResult | None,
) -> None:
    """Draw left-anchored horizontal Volume-by-Price bars behind candlesticks."""
    profile = vp if (vp is not None and vp.bins) else compute_volume_profile(df, n_bins=24)
    if profile is None or not profile.bins:
        return

    max_bin_vol = max((b.total_volume for b in profile.bins), default=0.0)
    if max_bin_vol <= 0:
        return

    max_bar_len = max(1.0, len(df) * 0.34)
    for b in profile.bins:
        height = (b.price_high - b.price_low) * 0.90
        if height <= 0:
            continue
        up_w = (b.up_volume / max_bin_vol) * max_bar_len
        dn_w = (b.down_volume / max_bin_vol) * max_bar_len
        if up_w > 0:
            ax.barh(
                b.price_mid,
                up_w,
                height=height,
                left=-0.5,
                color=_VBP_UP_COLOR,
                alpha=0.52,
                edgecolor="#ffffff",
                linewidth=0.35,
                zorder=1.0,
            )
        if dn_w > 0:
            ax.barh(
                b.price_mid,
                dn_w,
                height=height,
                left=-0.5 + up_w,
                color=_VBP_DOWN_COLOR,
                alpha=0.52,
                edgecolor="#ffffff",
                linewidth=0.35,
                zorder=1.0,
            )


def _draw_volume_overlay(ax_vol: plt.Axes, df: pd.DataFrame) -> None:
    """Draw bottom-overlaid translucent volume bars + EMA(20, Volume)."""
    n = len(df)
    x = np.arange(n)
    opens = df["open"].to_numpy(dtype=float)
    closes = df["close"].to_numpy(dtype=float)
    vols = df["volume"].to_numpy(dtype=float)
    max_vol = float(np.nanmax(vols)) if len(vols) else 0.0
    if not np.isfinite(max_vol) or max_vol <= 0:
        ax_vol.set_yticks([])
        return

    colors = [_VOL_UP_COLOR if c >= o else _VOL_DOWN_COLOR for o, c in zip(opens, closes)]
    ax_vol.bar(x, vols, width=0.72, color=colors, alpha=0.65, linewidth=0.0, zorder=0.5)

    vol_ema = pd.Series(vols).ewm(span=20, adjust=False, min_periods=1).mean().to_numpy(dtype=float)
    ax_vol.plot(x, vol_ema, color=_VOL_EMA_COLOR, linewidth=0.8, alpha=0.75, zorder=0.8)

    # Scale so volume sits cleanly in the bottom ~18% of the price panel
    ax_vol.set_ylim(0.0, max_vol * 5.5)
    ax_vol.set_yticks([])
    for spine in ax_vol.spines.values():
        spine.set_visible(False)
    ax_vol.patch.set_facecolor(_PANEL_BG)


def _draw_candles_and_mas(ax: plt.Axes, df: pd.DataFrame) -> None:
    """Draw hollow up-candles, solid crimson down-candles, and StockCharts-palette MAs."""
    n = len(df)
    x = np.arange(n)
    opens = df["open"].to_numpy(dtype=float)
    highs = df["high"].to_numpy(dtype=float)
    lows = df["low"].to_numpy(dtype=float)
    closes = df["close"].to_numpy(dtype=float)

    price_span = max(float(np.nanmax(highs) - np.nanmin(lows)), 1e-6)
    min_body = price_span * 0.0025
    body_w = 0.62 if n <= 180 else 0.56

    # Wicks
    up_mask = closes >= opens
    dn_mask = ~up_mask
    ax.vlines(x[up_mask], lows[up_mask], highs[up_mask], color=_UP_CANDLE_EDGE, linewidth=0.75, zorder=3.0)
    ax.vlines(x[dn_mask], lows[dn_mask], highs[dn_mask], color=_DOWN_CANDLE_COLOR, linewidth=0.75, zorder=3.0)

    # Bodies
    for i in range(n):
        o, c = opens[i], closes[i]
        lo_b = min(o, c)
        h_b = max(abs(c - o), min_body)
        if c >= o:
            ax.add_patch(
                Rectangle(
                    (i - body_w / 2.0, lo_b),
                    body_w,
                    h_b,
                    facecolor=_UP_CANDLE_FACE,
                    edgecolor=_UP_CANDLE_EDGE,
                    linewidth=0.75,
                    zorder=3.2,
                )
            )
        else:
            ax.add_patch(
                Rectangle(
                    (i - body_w / 2.0, lo_b),
                    body_w,
                    h_b,
                    facecolor=_DOWN_CANDLE_COLOR,
                    edgecolor=_DOWN_CANDLE_COLOR,
                    linewidth=0.65,
                    zorder=3.2,
                )
            )

    # Moving average overlays
    for col, label, color, lw in _MA_SPECS:
        if _has_signal(df, col):
            vals = pd.to_numeric(df[col], errors="coerce").to_numpy(dtype=float)
            ax.plot(x, vals, color=color, linewidth=lw, label=label, zorder=3.5)


def _format_signal_callout(sig: ChanSignal) -> str:
    mapping = {
        "buy_1": "1st Buy (Bottom Div)",
        "buy_2": "2nd Buy",
        "buy_3": "3rd Buy",
        "sell_1": "1st Sell (Top Div)",
        "sell_2": "2nd Sell",
        "sell_3": "3rd Sell",
        "zhongshu_expansion": "ZS Expansion",
    }
    return mapping.get(sig.signal_type, sig.label)


def _draw_chan_overlays(
    ax: plt.Axes,
    df: pd.DataFrame,
    chan: ChanTimeframeAnalysis,
    pivots: PivotLevels | None,
    timeframe_label: str,
    show_envelope: bool = True,
) -> None:
    """Draw Zhongshu boxes, Buy/Sell signal callouts, Key Watchpoint line, and latest move arrow."""
    n = len(df)
    if n == 0 or not isinstance(df.index, pd.DatetimeIndex):
        return
    max_gap_days = 21 if timeframe_label.lower() == "weekly" else 10
    y_min, y_max = ax.get_ylim()
    y_span = max(y_max - y_min, 1e-6)

    # Visible signals (latest up to 4) computed up front so Zhongshu titles can
    # avoid colliding with top-side Sell/Expansion callouts drawn later.
    visible_signals: list[tuple[int, ChanSignal]] = []
    for sig in chan.signals:
        pos = _locate_visible_index(df.index, sig.timestamp, max_gap_days=max_gap_days)
        if pos is not None:
            visible_signals.append((pos, sig))
    visible_signals = visible_signals[-4:]

    # 1. Zhongshu Box(es)
    zhongshus = list(chan.recent_zhongshus)
    if not zhongshus and chan.active_zhongshu is not None:
        zhongshus = [chan.active_zhongshu]

    win_start = df.index[0]
    win_end = df.index[-1]
    gap = pd.Timedelta(days=max_gap_days)

    # Track 2D data-coordinate bounding boxes of placed text labels so callouts,
    # Zhongshu titles, Key Watchpoint, and Latest Move never paint on top of each
    # other or over the top-left MA legend card.
    placed_labels: list[tuple[float, float, float, float]] = [
        (-1.0, y_min + y_span * 0.68, n * 0.22, y_max + y_span * 0.05)
    ]

    def _est_box(
        tx: float, ty: float, text: str, ha: str, va: str, pad_x: float = 1.2
    ) -> tuple[float, float, float, float]:
        # Approximate character width in bar units & box height in price units
        w = max(8.0, len(text) * (n / 135.0) * 1.15) + pad_x * 2
        h = y_span * 0.052
        if ha == "left":
            x_lo, x_hi = tx - pad_x, tx + w
        elif ha == "right":
            x_lo, x_hi = tx - w, tx + pad_x
        else:
            x_lo, x_hi = tx - w * 0.5, tx + w * 0.5
        if va == "bottom":
            y_lo, y_hi = ty, ty + h
        elif va == "top":
            y_lo, y_hi = ty - h, ty
        else:
            y_lo, y_hi = ty - h * 0.5, ty + h * 0.5
        return (x_lo, y_lo, x_hi, y_hi)

    def _collides(box: tuple[float, float, float, float]) -> bool:
        ax0, ay0, ax1, ay1 = box
        for bx0, by0, bx1, by1 in placed_labels:
            if ax0 < bx1 and ax1 > bx0 and ay0 < by1 and ay1 > by0:
                return True
        return False

    def _place_y(
        tx: float,
        ty: float,
        text: str,
        ha: str,
        va: str,
        prefer_up: bool,
    ) -> float:
        step = y_span * 0.058
        y_lo_lim = y_min + y_span * 0.025
        y_hi_lim = y_max - y_span * 0.025
        base = float(np.clip(ty, y_lo_lim, y_hi_lim))
        if not _collides(_est_box(tx, base, text, ha, va)):
            placed_labels.append(_est_box(tx, base, text, ha, va))
            return base
        # Search outward in preferred direction first, then opposite direction
        deltas = [
            (k * step if prefer_up else -k * step) for k in range(1, 7)
        ] + [
            (-k * step if prefer_up else k * step) for k in range(1, 7)
        ]
        for d in deltas:
            cand = base + d
            if cand < y_lo_lim or cand > y_hi_lim:
                continue
            box = _est_box(tx, cand, text, ha, va)
            if not _collides(box):
                placed_labels.append(box)
                return cand
        placed_labels.append(_est_box(tx, base, text, ha, va))
        return base

    for zs in zhongshus:
        zs_start = _parse_naive_ts(zs.start_timestamp)
        zs_end = _parse_naive_ts(zs.end_timestamp)
        if zs_start is None or zs_end is None:
            continue
        # Skip Zhongshus entirely outside visible window
        if zs_end < win_start - gap or zs_start > win_end + gap:
            continue
        x0 = 0 if zs_start < win_start else int(df.index.get_indexer([zs_start], method="nearest")[0])
        x1 = (n - 1) if zs_end > win_end else int(df.index.get_indexer([zs_end], method="nearest")[0])
        x0 = max(0, min(n - 1, x0))
        x1 = max(x0 + 1, min(n - 1, x1)) if n > 1 else x0
        height = zs.zg - zs.zd
        if height <= 0:
            continue

        has_env = bool(show_envelope and zs.gg > zs.dd and (zs.gg > zs.zg or zs.dd < zs.zd))

        # Outer [DD, GG] full trading range (primary visual zone)
        if has_env:
            ax.add_patch(
                Rectangle(
                    (x0 - 0.5, zs.dd),
                    (x1 - x0) + 1.0,
                    zs.gg - zs.dd,
                    facecolor="#93c5fd",
                    alpha=0.22,
                    edgecolor=_ZS_EDGE,
                    linestyle="--",
                    linewidth=1.5,
                    zorder=1.8,
                )
            )

        # Inner strict core [ZD, ZG] (subtler nested overlap band)
        ax.add_patch(
            Rectangle(
                (x0 - 0.5, zs.zd),
                (x1 - x0) + 1.0,
                height,
                facecolor="#bfdbfe",
                alpha=0.14,
                edgecolor="#60a5fa",
                linewidth=0.9,
                zorder=2.0,
            )
        )
        top_edge = zs.gg if has_env else zs.zg
        bottom_edge = zs.dd if has_env else zs.zd
        if x0 > n * 0.70:
            label_x = min(float(n - 1.5), float(x1))
            label_ha = "right"
        elif x0 < n * 0.22 and top_edge > y_min + y_span * 0.65:
            # Stay clear of the top-left MA legend card
            label_x = min(float(x1), max(float(x0), n * 0.23))
            label_ha = "left"
        else:
            label_x = x0 + max(0.8, (x1 - x0) * 0.03)
            label_ha = "left"

        top_signal_in_span = any(
            (sig.signal_type.startswith("sell_") or sig.signal_type == "zhongshu_expansion")
            and (x0 - 4) <= pos <= (x1 + 4)
            for pos, sig in visible_signals
        )
        if has_env:
            zs_label = (
                f"{timeframe_label} Range ~{zs.dd:,.0f}–{zs.gg:,.0f} "
                f"(Core {zs.zd:,.0f}–{zs.zg:,.0f})"
                + (" [L2]" if zs.upgraded else "")
            )
        else:
            zs_label = (
                f"{timeframe_label} Zhongshu (~{zs.zd:,.0f}–{zs.zg:,.0f})"
                + (" [L2]" if zs.upgraded else "")
            )

        if top_signal_in_span:
            if (bottom_edge - y_span * 0.06) > y_min:
                raw_y = bottom_edge - y_span * 0.015
                label_va = "top"
                prefer_up = False
            else:
                raw_y = zs.zd + y_span * 0.012
                label_va = "bottom"
                prefer_up = True
        elif (top_edge + y_span * 0.06) < y_max:
            raw_y = top_edge + y_span * 0.012
            label_va = "bottom"
            prefer_up = True
        else:
            raw_y = top_edge - y_span * 0.012
            label_va = "top"
            prefer_up = False

        label_y = _place_y(label_x, raw_y, zs_label, label_ha, label_va, prefer_up)
        ax.text(
            label_x,
            label_y,
            zs_label,
            fontsize=7.8,
            fontweight="bold",
            color="#1d4ed8",
            va=label_va,
            ha=label_ha,
            bbox=dict(boxstyle="round,pad=0.14", facecolor="#eff6ff", edgecolor="none", alpha=0.88),
            zorder=4.5,
        )

    # 2. Key Watchpoint dashed orange line across right ~25% of chart
    watchpoint = None
    if pivots is not None:
        if timeframe_label.lower() == "weekly":
            watchpoint = pivots.weekly_zd or pivots.breakdown_level or pivots.zhongshu_expansion_level
        else:
            watchpoint = pivots.breakdown_level or pivots.daily_zd or pivots.zhongshu_expansion_level
    if watchpoint is None and chan.active_zhongshu is not None:
        watchpoint = chan.active_zhongshu.zd

    if watchpoint is not None and (y_min - y_span * 0.05) <= watchpoint <= (y_max + y_span * 0.05):
        wp_x0 = max(0, int(n * 0.72))
        ax.plot(
            [wp_x0, n - 0.4],
            [watchpoint, watchpoint],
            color=_WATCHPOINT_COLOR,
            linestyle="--",
            linewidth=1.45,
            zorder=4.2,
        )
        wp_text = f"Key Watchpoint (~{watchpoint:,.2f})"
        prefer_below = watchpoint > y_min + y_span * 0.14
        raw_wp_y = watchpoint - y_span * 0.022 if prefer_below else watchpoint + y_span * 0.022
        va_align = "top" if prefer_below else "bottom"
        wp_text_y = _place_y(float(wp_x0), raw_wp_y, wp_text, "left", va_align, not prefer_below)
        ax.text(
            wp_x0,
            wp_text_y,
            wp_text,
            fontsize=7.8,
            fontweight="bold",
            color="#c2410c",
            va=va_align,
            ha="left",
            bbox=dict(boxstyle="round,pad=0.14", facecolor="#fff7ed", edgecolor="none", alpha=0.90),
            zorder=4.8,
        )

    # 3. Buy/Sell signal highlight circles & collision-free callouts (group same-bar signals)
    grouped_signals: list[tuple[int, list[ChanSignal]]] = []
    for pos, sig in visible_signals:
        if grouped_signals and abs(grouped_signals[-1][0] - pos) <= 1 and abs(grouped_signals[-1][1][0].price - sig.price) / max(sig.price, 1e-6) < 0.015:
            grouped_signals[-1][1].append(sig)
        else:
            grouped_signals.append((pos, [sig]))

    for pos, sigs_at_pos in grouped_signals:
        # Prioritize sell/buy over zhongshu_expansion for styling when combined
        primary = next(
            (s for s in sigs_at_pos if s.signal_type != "zhongshu_expansion"),
            sigs_at_pos[0],
        )
        is_sell = primary.signal_type.startswith("sell_")
        is_buy = primary.signal_type.startswith("buy_")
        color = "#b91c1c" if is_sell else ("#15803d" if is_buy else "#1d4ed8")
        face = "#ef4444" if is_sell else ("#22c55e" if is_buy else "#3b82f6")
        y_pt = float(np.clip(primary.price, y_min + y_span * 0.03, y_max - y_span * 0.03))

        # Deduplicated combined label when 2 signals share the same candle
        seen_labels: list[str] = []
        for s in sigs_at_pos:
            lbl = _format_signal_callout(s)
            if lbl not in seen_labels:
                seen_labels.append(lbl)
        callout_text = " · ".join(seen_labels)

        # Translucent highlight marker
        ax.scatter(
            [pos],
            [y_pt],
            s=340,
            facecolor=face,
            alpha=0.22,
            edgecolor=color,
            linewidth=1.35,
            zorder=4.6,
        )
        place_above = is_sell or primary.signal_type == "zhongshu_expansion"
        offset_y = y_span * 0.095
        raw_y = min(y_max - y_span * 0.04, y_pt + offset_y) if place_above else max(y_min + y_span * 0.04, y_pt - offset_y)
        va = "bottom" if place_above else "top"

        shift_x = -min(10.0, n * 0.06) if pos > n * 0.80 else (min(6.0, n * 0.03) if pos < n * 0.15 else 0.0)
        text_x = float(np.clip(pos + shift_x, 2.0, max(2.0, n - 4.0)))
        ha = "right" if pos > n * 0.80 else ("left" if pos < n * 0.15 else "center")
        text_y = _place_y(text_x, raw_y, callout_text, ha, va, place_above)

        ax.annotate(
            callout_text,
            xy=(pos, y_pt),
            xytext=(text_x, text_y),
            fontsize=8.0,
            fontweight="bold",
            color=color,
            ha=ha,
            va=va,
            bbox=dict(boxstyle="round,pad=0.18", facecolor="#ffffff", edgecolor=color, linewidth=0.6, alpha=0.90),
            arrowprops=dict(arrowstyle="->", color=color, lw=1.0, shrinkA=1, shrinkB=7),
            zorder=5.2,
        )

    # 4. Latest Move curved arrow: anchor to the live DevelopingStroke (falling
    # back to latest_stroke only when no live developing stroke exists).
    dev = chan.developing_stroke
    move_start_ts = dev.start_timestamp if dev is not None else (chan.latest_stroke.start_timestamp if chan.latest_stroke else None)
    move_start_price = dev.start_price if dev is not None else (chan.latest_stroke.start_price if chan.latest_stroke else None)
    if move_start_ts is not None and move_start_price is not None and n >= 8:
        sx = _locate_visible_index(df.index, move_start_ts, max_gap_days=max_gap_days)
        ex = n - 1
        if sx is not None and ex - sx >= 2:
            last_close = float(df["close"].iloc[-1])
            sy = float(np.clip(move_start_price, y_min + y_span * 0.05, y_max - y_span * 0.05))
            ey = float(np.clip(last_close, y_min + y_span * 0.05, y_max - y_span * 0.05))
            arrow_color = "#15803d" if ey >= sy else "#b91c1c"
            rad = 0.20 if ey >= sy else -0.20
            arrow = FancyArrowPatch(
                (sx, sy),
                (ex, ey),
                connectionstyle=f"arc3,rad={rad}",
                arrowstyle="-|>,head_length=6,head_width=3.5",
                color=arrow_color,
                linewidth=1.55,
                alpha=0.88,
                zorder=4.9,
            )
            ax.add_patch(arrow)
            move_text = f"Latest Move → {last_close:,.2f}"
            prefer_up = ey < sy
            raw_my = (
                min(y_max - y_span * 0.04, max(sy, ey) + y_span * 0.035)
                if prefer_up
                else max(y_min + y_span * 0.04, min(sy, ey) - y_span * 0.045)
            )
            label_x = float(np.clip((sx + ex) / 2.0, 6.0, max(6.0, n - 4.0)))
            label_ha = "right" if label_x > n * 0.80 else "center"
            label_va = "bottom" if prefer_up else "top"
            label_y = _place_y(label_x, raw_my, move_text, label_ha, label_va, prefer_up)
            ax.text(
                label_x,
                label_y,
                move_text,
                fontsize=7.7,
                fontweight="bold",
                color=arrow_color,
                ha=label_ha,
                va=label_va,
                bbox=dict(boxstyle="round,pad=0.14", facecolor="#ffffff", edgecolor="none", alpha=0.90),
                zorder=5.0,
            )


def _draw_legend_box(ax: plt.Axes, symbol: str, timeframe_label: str, df: pd.DataFrame) -> None:
    """Crisp stacked top-left color-coded legend card matching SharpCharts."""
    last = df.iloc[-1]
    rows: list[tuple[str, str]] = [
        (f"{symbol.upper()} ({timeframe_label})  {float(last['close']):,.2f}", _TEXT_DARK)
    ]
    for col, label, color, _ in _MA_SPECS:
        if _has_signal(df, col):
            val = pd.to_numeric(df[col], errors="coerce").iloc[-1]
            if pd.notna(val):
                rows.append((f"{label}  {float(val):,.2f}", color))
    rows.append((f"Volume  {_fmt_vol(float(last['volume']))}", _TEXT_MUTED))

    y = 0.965
    line_step = 0.044
    for text, color in rows:
        ax.text(
            0.008,
            y,
            text,
            transform=ax.transAxes,
            fontsize=7.5,
            fontweight="bold" if color == _TEXT_DARK else "normal",
            color=color,
            va="top",
            ha="left",
            bbox=dict(boxstyle="square,pad=0.14", facecolor="#ffffff", edgecolor="#cbd5e1", linewidth=0.45, alpha=0.90),
            zorder=6.0,
        )
        y -= line_step


def _draw_right_pill(ax: plt.Axes, y_val: float, text: str, bg_color: str, text_color: str = "#ffffff") -> None:
    """Draw a colored value pill tag anchored just outside the right Y-axis spine."""
    ax.text(
        1.006,
        y_val,
        text,
        transform=ax.get_yaxis_transform(),
        fontsize=7.0,
        fontweight="bold",
        color=text_color,
        va="center",
        ha="left",
        clip_on=False,
        bbox=dict(boxstyle="round,pad=0.22", facecolor=bg_color, edgecolor="none"),
        zorder=7.0,
    )


def _draw_right_axis_pills(ax: plt.Axes, df: pd.DataFrame) -> None:
    """Bold black Close pill (highest priority) + non-overlapping MA pills."""
    y_min, y_max = ax.get_ylim()
    y_span = max(y_max - y_min, 1e-6)
    min_gap = y_span * 0.048

    close = float(df["close"].iloc[-1])
    placed: list[float] = []
    if y_min <= close <= y_max:
        _draw_right_pill(ax, close, f"{close:,.2f}", "#0f172a")
        placed.append(close)

    for col, _, color, _ in _MA_SPECS:
        if not _has_signal(df, col):
            continue
        val_raw = pd.to_numeric(df[col], errors="coerce").iloc[-1]
        if pd.isna(val_raw):
            continue
        val = float(val_raw)
        if not (y_min <= val <= y_max):
            continue
        if any(abs(val - p) < min_gap for p in placed):
            continue
        _draw_right_pill(ax, val, f"{val:,.2f}", color)
        placed.append(val)


def _style_subpanel(ax: plt.Axes, badge_text: str, tick_positions: list[int]) -> None:
    """Apply consistent SharpCharts borders, faint grid, right Y-axis, and top-left badge."""
    ax.set_facecolor(_PANEL_BG)
    ax.yaxis.tick_right()
    ax.tick_params(axis="y", labelsize=7.0, colors=_TEXT_MUTED, length=2.5, pad=3)
    ax.tick_params(axis="x", which="both", bottom=False, labelbottom=False)
    for spine in ("top", "bottom", "left", "right"):
        ax.spines[spine].set_color(_BORDER_COLOR)
        ax.spines[spine].set_linewidth(0.8)
    ax.grid(axis="y", color=_GRID_COLOR, linestyle="-", linewidth=0.6, zorder=0)
    for tx in tick_positions:
        ax.axvline(tx, color=_GRID_COLOR, linestyle="-", linewidth=0.6, zorder=0)

    ax.text(
        0.008,
        0.88,
        badge_text,
        transform=ax.transAxes,
        fontsize=7.3,
        fontweight="bold",
        color=_TEXT_DARK,
        va="top",
        ha="left",
        bbox=dict(boxstyle="square,pad=0.14", facecolor="#ffffff", edgecolor="#cbd5e1", linewidth=0.45, alpha=0.90),
        zorder=5.0,
    )


def _draw_rsi_panel(ax: plt.Axes, df: pd.DataFrame, tick_positions: list[int]) -> None:
    x = np.arange(len(df))
    rsi = pd.to_numeric(df["rsi_14"], errors="coerce").to_numpy(dtype=float)
    last_val = rsi[~np.isnan(rsi)][-1]
    _style_subpanel(ax, f"RSI(14)  {last_val:.2f}", tick_positions)
    ax.axhline(70, color="#64748b", linestyle="--", linewidth=0.7, zorder=1)
    ax.axhline(50, color="#94a3b8", linestyle=":", linewidth=0.7, zorder=1)
    ax.axhline(30, color="#64748b", linestyle="--", linewidth=0.7, zorder=1)
    ax.plot(x, rsi, color="#334155", linewidth=0.95, zorder=2.5)
    ax.fill_between(x, 70, rsi, where=(rsi >= 70), color=_TEAL_FILL, alpha=0.65, interpolate=True, zorder=1.5)
    ax.fill_between(x, rsi, 30, where=(rsi <= 30), color=_TEAL_FILL, alpha=0.65, interpolate=True, zorder=1.5)
    ax.set_ylim(0, 100)
    ax.set_yticks([30, 50, 70])
    if np.isfinite(last_val):
        _draw_right_pill(ax, last_val, f"{last_val:.1f}", "#334155")


def _draw_cci_panel(ax: plt.Axes, df: pd.DataFrame, tick_positions: list[int]) -> None:
    x = np.arange(len(df))
    cci = pd.to_numeric(df["cci_20"], errors="coerce").to_numpy(dtype=float)
    last_val = cci[~np.isnan(cci)][-1]
    _style_subpanel(ax, f"CCI(20)  {last_val:.2f}", tick_positions)
    ax.axhline(100, color="#64748b", linestyle="--", linewidth=0.7, zorder=1)
    ax.axhline(0, color="#94a3b8", linestyle=":", linewidth=0.7, zorder=1)
    ax.axhline(-100, color="#64748b", linestyle="--", linewidth=0.7, zorder=1)
    ax.plot(x, cci, color="#334155", linewidth=0.9, zorder=2.5)
    ax.fill_between(x, 100, cci, where=(cci >= 100), color=_TEAL_FILL, alpha=0.65, interpolate=True, zorder=1.5)
    ax.fill_between(x, cci, -100, where=(cci <= -100), color=_TEAL_FILL, alpha=0.65, interpolate=True, zorder=1.5)
    finite = cci[np.isfinite(cci)]
    bound = max(220.0, float(np.max(np.abs(finite))) * 1.15) if finite.size else 250.0
    ax.set_ylim(-bound, bound)
    ax.set_yticks([-100, 0, 100])
    if np.isfinite(last_val):
        _draw_right_pill(ax, last_val, f"{last_val:.1f}", "#334155")


def _draw_pmo_panel(ax: plt.Axes, df: pd.DataFrame, tick_positions: list[int]) -> None:
    x = np.arange(len(df))
    pmo = pd.to_numeric(df["pmo"], errors="coerce").to_numpy(dtype=float)
    sig = pd.to_numeric(df["pmo_signal"], errors="coerce").to_numpy(dtype=float)
    last_pmo = pmo[~np.isnan(pmo)][-1]
    last_sig = sig[~np.isnan(sig)][-1] if np.any(~np.isnan(sig)) else float("nan")
    badge = f"PMO(35,20,10)  {last_pmo:.3f}" + (f"  |  Sig {last_sig:.3f}" if np.isfinite(last_sig) else "")
    _style_subpanel(ax, badge, tick_positions)
    ax.axhline(0, color="#64748b", linestyle="--", linewidth=0.75, zorder=1)
    ax.plot(x, pmo, color="#0f172a", linewidth=1.15, zorder=2.5)
    if np.any(np.isfinite(sig)):
        ax.plot(x, sig, color="#b91c1c", linewidth=0.95, zorder=2.4)
    if np.isfinite(last_pmo):
        _draw_right_pill(ax, last_pmo, f"{last_pmo:.2f}", "#0f172a")


def _draw_stoch_rsi_panel(ax: plt.Axes, df: pd.DataFrame, tick_positions: list[int]) -> None:
    x = np.arange(len(df))
    srsi = pd.to_numeric(df["stoch_rsi_14"], errors="coerce").to_numpy(dtype=float)
    last_val = srsi[~np.isnan(srsi)][-1]
    _style_subpanel(ax, f"StochRSI(14)  {last_val:.3f}", tick_positions)
    ax.axhline(0.8, color="#64748b", linestyle="--", linewidth=0.7, zorder=1)
    ax.axhline(0.5, color="#94a3b8", linestyle=":", linewidth=0.7, zorder=1)
    ax.axhline(0.2, color="#64748b", linestyle="--", linewidth=0.7, zorder=1)
    ax.plot(x, srsi, color="#334155", linewidth=0.9, zorder=2.5)
    ax.fill_between(x, 0.8, srsi, where=(srsi >= 0.8), color=_TEAL_FILL, alpha=0.65, interpolate=True, zorder=1.5)
    ax.fill_between(x, srsi, 0.2, where=(srsi <= 0.2), color=_TEAL_FILL, alpha=0.65, interpolate=True, zorder=1.5)
    ax.set_ylim(-0.08, 1.16)
    ax.set_yticks([0.2, 0.5, 0.8])
    if np.isfinite(last_val):
        _draw_right_pill(ax, last_val, f"{last_val:.2f}", "#334155")


def _draw_macd_panel(
    ax: plt.Axes,
    df: pd.DataFrame,
    chan: ChanTimeframeAnalysis,
    timeframe_label: str,
    tick_positions: list[int],
) -> None:
    x = np.arange(len(df))
    hist = pd.to_numeric(df["macd_hist"], errors="coerce").to_numpy(dtype=float)
    macd = pd.to_numeric(df["macd"], errors="coerce").to_numpy(dtype=float) if _has_signal(df, "macd") else None
    msig = (
        pd.to_numeric(df["macd_signal"], errors="coerce").to_numpy(dtype=float)
        if _has_signal(df, "macd_signal")
        else None
    )
    last_hist = hist[~np.isnan(hist)][-1]
    _style_subpanel(ax, f"MACD(12,26,9) Hist  {last_hist:.3f}", tick_positions)
    ax.axhline(0, color="#64748b", linestyle="-", linewidth=0.65, zorder=1)
    colors = [_TEAL_POS if (np.isfinite(v) and v >= 0) else _TEAL_NEG for v in hist]
    ax.bar(x, np.nan_to_num(hist, nan=0.0), width=0.72, color=colors, alpha=0.82, linewidth=0.0, zorder=2.0)

    if macd is not None and msig is not None:
        ax.plot(x, macd, color="#1e293b", linewidth=0.8, alpha=0.80, zorder=2.5)
        ax.plot(x, msig, color="#b91c1c", linewidth=0.75, alpha=0.80, zorder=2.4)

    # Expand Y limits slightly for clean divergence arrow headroom and keep ticks away from borders
    y_min, y_max = ax.get_ylim()
    y_pad = max(y_max - y_min, 1e-6) * 0.22
    ax.set_ylim(y_min - y_pad, y_max + y_pad)
    lo_lim, hi_lim = ax.get_ylim()
    ax.set_yticks([t for t in ax.get_yticks() if lo_lim + (hi_lim - lo_lim) * 0.09 <= t <= hi_lim - (hi_lim - lo_lim) * 0.14])

    # Draw MACD divergence peak-to-peak trendline arrow when visible
    if isinstance(df.index, pd.DatetimeIndex) and chan.divergences and chan.strokes:
        max_gap_days = 21 if timeframe_label.lower() == "weekly" else 10
        stroke_map = {s.index: s for s in chan.strokes}
        for div in reversed(chan.divergences):
            enter_s = stroke_map.get(div.entering_stroke_index)
            leave_s = stroke_map.get(div.leaving_stroke_index)
            if enter_s is None or leave_s is None:
                continue
            es0 = _locate_visible_index(df.index, enter_s.start_timestamp, max_gap_days=max_gap_days)
            es1 = _locate_visible_index(df.index, enter_s.end_timestamp, max_gap_days=max_gap_days)
            ls0 = _locate_visible_index(df.index, leave_s.start_timestamp, max_gap_days=max_gap_days)
            ls1 = _locate_visible_index(df.index, leave_s.end_timestamp, max_gap_days=max_gap_days)
            if None in (es0, es1, ls0, ls1):
                continue

            e_lo, e_hi = min(es0, es1), max(es0, es1)
            l_lo, l_hi = min(ls0, ls1), max(ls0, ls1)
            e_seg = np.nan_to_num(hist[e_lo : e_hi + 1], nan=0.0)
            l_seg = np.nan_to_num(hist[l_lo : l_hi + 1], nan=0.0)
            if e_seg.size == 0 or l_seg.size == 0:
                continue

            if div.kind == "top_divergence":
                ex = e_lo + int(np.argmax(e_seg))
                ey = float(e_seg.max())
                lx = l_lo + int(np.argmax(l_seg))
                ly = float(l_seg.max())
                div_color = "#b91c1c"
                lbl_va = "bottom"
                lbl_off = y_pad * 0.35
            else:
                ex = e_lo + int(np.argmin(e_seg))
                ey = float(e_seg.min())
                lx = l_lo + int(np.argmin(l_seg))
                ly = float(l_seg.min())
                div_color = "#15803d"
                lbl_va = "top"
                lbl_off = -y_pad * 0.35

            if lx <= ex:
                continue
            ax.annotate(
                "",
                xy=(lx, ly),
                xytext=(ex, ey),
                arrowprops=dict(arrowstyle="->", color=div_color, lw=1.6),
                zorder=4.5,
            )
            ax.text(
                (ex + lx) * 0.55,
                (ey + ly) * 0.5 + lbl_off,
                "MACD Divergence",
                fontsize=7.7,
                fontweight="bold",
                color=div_color,
                ha="center",
                va=lbl_va,
                bbox=dict(boxstyle="round,pad=0.14", facecolor="#ffffff", edgecolor="none", alpha=0.80),
                zorder=4.6,
            )
            break

    if np.isfinite(last_hist):
        _draw_right_pill(ax, last_hist, f"{last_hist:.2f}", _TEAL_POS if last_hist >= 0 else _TEAL_NEG)


def _format_date_axis(ax: plt.Axes, tick_positions: list[int], tick_labels: list[str]) -> None:
    ax.set_xticks(tick_positions)
    ax.set_xticklabels(tick_labels, fontsize=7.8, color=_TEXT_DARK)
    ax.tick_params(axis="x", which="both", bottom=True, labelbottom=True, length=3.0, color=_BORDER_COLOR, pad=3)


def generate_ticker_chart(
    symbol: str,
    daily_df: pd.DataFrame,
    daily_chan: ChanTimeframeAnalysis,
    daily_indicators: IndicatorSnapshot,
    output_path: Path | str,
    visible_bars: int = 160,
    pivots: PivotLevels | None = None,
    timeframe_label: str = "Daily",
    title: str | None = None,
    show_envelope: bool = True,
) -> Path:
    """Render a StockCharts SharpCharts-style annotated PNG chart for a ticker."""
    if daily_df is None or daily_df.empty:
        raise ValueError(f"No bars available for {symbol}; cannot render chart")

    df = _normalize_window(daily_df, visible_bars)
    for col in ("open", "high", "low", "close", "volume"):
        if col not in df.columns:
            raise ValueError(f"DataFrame for {symbol} lacks required column '{col}'")

    # Determine available lower indicator panels dynamically
    panels: list[str] = []
    if _has_signal(df, "rsi_14"):
        panels.append("rsi")
    if _has_signal(df, "cci_20"):
        panels.append("cci")
    if _has_signal(df, "pmo"):
        panels.append("pmo")
    if _has_signal(df, "stoch_rsi_14"):
        panels.append("stoch_rsi")
    if _has_signal(df, "macd_hist"):
        panels.append("macd")

    n_panels = 1 + len(panels)
    height_ratios = [5.4] + [1.08] * len(panels)
    fig_height = 6.2 if not panels else (5.0 + 1.15 * len(panels))
    fig = plt.figure(figsize=(15.5, fig_height), facecolor=_FIG_BG)
    gs = GridSpec(n_panels, 1, figure=fig, height_ratios=height_ratios, hspace=0.0)
    fig.subplots_adjust(left=0.02, right=0.922, top=0.925, bottom=0.048)

    _draw_header(fig, symbol, timeframe_label, title, df)

    tick_positions, tick_labels = (
        _month_ticks(df.index) if isinstance(df.index, pd.DatetimeIndex) else ([], [])
    )

    # Main price panel with background volume twin axis
    ax_price = fig.add_subplot(gs[0])
    ax_vol = ax_price.twinx()
    ax_vol.set_zorder(ax_price.get_zorder())
    ax_price.set_zorder(ax_vol.get_zorder() + 1)
    ax_price.patch.set_visible(False)

    _draw_volume_overlay(ax_vol, df)

    ax_price.set_xlim(-0.8, max(0.8, len(df) - 0.1))
    ax_vol.set_xlim(-0.8, max(0.8, len(df) - 0.1))

    # Set clean padded price limits before drawing overlays
    low_min = float(np.nanmin(df["low"].to_numpy(dtype=float)))
    high_max = float(np.nanmax(df["high"].to_numpy(dtype=float)))
    pad = max((high_max - low_min) * 0.08, 0.5)
    ax_price.set_ylim(low_min - pad * 1.25, high_max + pad * 1.45)

    # Grid & frame
    ax_price.yaxis.tick_right()
    ax_price.tick_params(axis="y", labelsize=7.6, colors=_TEXT_DARK, length=3.0, pad=3)
    ax_price.tick_params(axis="x", which="both", bottom=False, labelbottom=False)
    for spine in ("top", "bottom", "left", "right"):
        ax_price.spines[spine].set_color(_BORDER_COLOR)
        ax_price.spines[spine].set_linewidth(0.9)
    ax_price.grid(axis="y", color=_GRID_COLOR, linestyle="-", linewidth=0.65, zorder=0.2)
    for tx in tick_positions:
        ax_price.axvline(tx, color=_GRID_COLOR, linestyle="-", linewidth=0.65, zorder=0.2)

    _draw_volume_profile(ax_price, df, daily_indicators.volume_profile)
    _draw_candles_and_mas(ax_price, df)
    _draw_chan_overlays(ax_price, df, daily_chan, pivots, timeframe_label, show_envelope=show_envelope)
    _draw_legend_box(ax_price, symbol, timeframe_label, df)
    _draw_right_axis_pills(ax_price, df)

    bottom_ax = ax_price
    for idx_panel, name in enumerate(panels, start=1):
        sub_ax = fig.add_subplot(gs[idx_panel], sharex=ax_price)
        if name == "rsi":
            _draw_rsi_panel(sub_ax, df, tick_positions)
        elif name == "cci":
            _draw_cci_panel(sub_ax, df, tick_positions)
        elif name == "pmo":
            _draw_pmo_panel(sub_ax, df, tick_positions)
        elif name == "stoch_rsi":
            _draw_stoch_rsi_panel(sub_ax, df, tick_positions)
        elif name == "macd":
            _draw_macd_panel(sub_ax, df, daily_chan, timeframe_label, tick_positions)
        bottom_ax = sub_ax

    _format_date_axis(bottom_ax, tick_positions, tick_labels)

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=150, facecolor=_FIG_BG)
    plt.close(fig)
    return out
