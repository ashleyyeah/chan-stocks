"""Portfolio & Execution Rules Engine (Three-Layer Filter + Strategy A/B)."""

from __future__ import annotations

from chan_stocks.config import PortfolioConfig
from chan_stocks.models import (
    AssetClass,
    ChanTimeframeAnalysis,
    IndicatorSnapshot,
    IntervalNestingResult,
    PivotLevels,
    PortfolioDirective,
    RadarStatus,
)


def compute_pivot_levels(
    weekly_chan: ChanTimeframeAnalysis,
    daily_chan: ChanTimeframeAnalysis,
    daily_indicators: IndicatorSnapshot,
) -> PivotLevels:
    """Derive exact invalidation, Zhongshu expansion, and breakdown pivot levels."""
    w_zs = weekly_chan.active_zhongshu
    d_zs = daily_chan.active_zhongshu
    daily_poc = daily_indicators.volume_profile.poc if daily_indicators.volume_profile else None

    weekly_zg = w_zs.zg if w_zs else None
    weekly_zd = w_zs.zd if w_zs else None
    daily_zg = d_zs.zg if d_zs else None
    daily_zd = d_zs.zd if d_zs else None

    # Breakdown level: prefer Weekly ZD if above it, else Daily ZD, else 200D SMA
    close = daily_indicators.close
    breakdown = None
    if weekly_zd is not None and close >= weekly_zd:
        breakdown = weekly_zd
    elif daily_zd is not None:
        breakdown = daily_zd
    elif daily_indicators.sma_200 is not None:
        breakdown = daily_indicators.sma_200

    # Zhongshu expansion level: ZD to reclaim if below ZD, else ZG breakout level
    expansion = None
    if w_zs is not None and close < w_zs.zd:
        expansion = w_zs.zd
    elif d_zs is not None and close < d_zs.zd:
        expansion = d_zs.zd
    elif d_zs is not None:
        expansion = d_zs.zg
    elif w_zs is not None:
        expansion = w_zs.zg

    # Invalidation level: opposite extreme of the latest Daily stroke or active Zhongshu
    invalidation = None
    if daily_chan.latest_stroke is not None:
        invalidation = daily_chan.latest_stroke.start_price
    elif d_zs is not None:
        invalidation = d_zs.dd if close >= d_zs.zd else d_zs.gg

    return PivotLevels(
        invalidation_level=round(invalidation, 2) if invalidation is not None else None,
        zhongshu_expansion_level=round(expansion, 2) if expansion is not None else None,
        breakdown_level=round(breakdown, 2) if breakdown is not None else None,
        weekly_zg=round(weekly_zg, 2) if weekly_zg is not None else None,
        weekly_zd=round(weekly_zd, 2) if weekly_zd is not None else None,
        daily_zg=round(daily_zg, 2) if daily_zg is not None else None,
        daily_zd=round(daily_zd, 2) if daily_zd is not None else None,
        daily_poc=round(daily_poc, 2) if daily_poc is not None else None,
    )


def _fmt_level(value: float | None) -> str:
    """Format a pivot level for user-facing text (plain English friendly)."""
    return f"{value:.2f}" if value is not None else "the nearby level"


def _is_near(price: float, level: float | None, pct: float = 0.02) -> bool:
    if level is None or level <= 0:
        return False
    return abs(price - level) / level <= pct


def evaluate_portfolio_rules(
    symbol: str,
    asset_class: AssetClass,
    weekly_chan: ChanTimeframeAnalysis,
    daily_chan: ChanTimeframeAnalysis,
    weekly_indicators: IndicatorSnapshot,
    daily_indicators: IndicatorSnapshot,
    interval_nesting: IntervalNestingResult,
    pivots: PivotLevels,
    config: PortfolioConfig,
) -> PortfolioDirective:
    """Evaluate the Three-Layer Filter and generate concrete execution & account-routing guidance."""
    close = daily_indicators.close
    w_sig = weekly_chan.latest_signal.signal_type if weekly_chan.latest_signal else None
    d_sig = daily_chan.latest_signal.signal_type if daily_chan.latest_signal else None

    # --- Layer 1: Signal Layer (Weekly Macro Regime + Strict Weekly 3rd Sell Filter) ---
    if config.strict_weekly_sell3_filter:
        if interval_nesting.strict_weekly_sell3_confirmed:
            macro_regime = "weekly_downtrend"
        elif weekly_chan.trend_state == "uptrend":
            macro_regime = "weekly_uptrend"
        else:
            macro_regime = "weekly_zhongshu_chop"
    else:
        if weekly_chan.trend_state == "downtrend":
            macro_regime = "weekly_downtrend"
        elif weekly_chan.trend_state == "uptrend":
            macro_regime = "weekly_uptrend"
        else:
            macro_regime = "weekly_zhongshu_chop"

    max_single = config.max_individual_stock_pct

    if macro_regime == "weekly_uptrend":
        target_spy = "60%-70%"
        target_ind = f"0%-{max_single}%"
        target_sgov = "0%-10%"
    elif macro_regime == "weekly_zhongshu_chop":
        target_spy = "40%-60%"
        target_ind = f"0%-{min(max_single, 10)}%"
        target_sgov = "30%-50%"
    else:
        target_spy = "0%-20%"
        target_ind = "0%"
        target_sgov = "80%-100%"

    # --- Action Radar Classification ---
    radar_status: RadarStatus = "No Signal"
    if interval_nesting.strict_weekly_sell3_confirmed:
        radar_status = "Actionable Signal"
    elif w_sig in {"buy_1", "buy_2", "buy_3", "sell_2", "sell_3"} or d_sig in {"buy_2", "buy_3", "sell_2", "sell_3"}:
        radar_status = "Actionable Signal"
    elif (
        w_sig in {"sell_1", "zhongshu_expansion"}
        or d_sig in {"buy_1", "sell_1", "zhongshu_expansion"}
        or _is_near(close, pivots.weekly_zd, 0.025)
        or _is_near(close, pivots.weekly_zg, 0.025)
        or _is_near(close, pivots.daily_zd, 0.02)
        or _is_near(close, pivots.daily_zg, 0.02)
        or _is_near(close, daily_indicators.sma_200, 0.02)
        or bool(interval_nesting.near_weekly_key_smas)
    ):
        radar_status = "Watchpoint Test"

    # --- Layer 2 & 3: Strategy Mode + Tax-Location Routing ---
    tax_guidance: list[str] = []
    guardrail_notes: list[str] = [
        f"Individual stock allocation cap: <= {max_single}%."
    ]

    if macro_regime == "weekly_downtrend":
        if config.strategy_mode == "strategy_a":
            strategy_action = (
                f"Defensive mode (Strategy A): keep 70% core SPY untouched; "
                f"move the 30% tactical sleeve into SGOV (short-term Treasury ETF) and keep scheduled "
                f"contributions going into the core position only."
            )
            account_routing = (
                "Make defensive changes inside your 401(k) / Roth IRA first; "
                "leave the long-term taxable holdings alone."
            )
        else:
            if asset_class == "individual_stock":
                strategy_action = (
                    f"Weekly breakdown confirmed — exit {symbol} to 0% and hold the proceeds in SGOV "
                    f"(short-term Treasury ETF); pause stock purchases so cash builds up for a future "
                    f"1st/2nd Buy signal."
                )
            else:
                strategy_action = (
                    f"Weekly breakdown confirmed — switch to Defensive Mode (0%-20% SPY / 80%-100% SGOV); "
                    f"pause stock purchases and build up cash while waiting for a major bottom."
                )
            account_routing = (
                "Make the defensive move inside your 401(k) / Roth IRA first; "
                "follow the tax-order rules when selling in the taxable account."
            )

        tax_guidance = [
            "(a) Shift tax-advantaged accounts (401k / Roth IRA) to SGOV first.",
            "(b) Turn off DRIP in Taxable and route dividends + new cash to SGOV.",
            "(c) If trimming Taxable, use Specific ID (long-term high-cost lots) + Tax-Loss Harvesting.",
            "(d) Consider Collar hedges on large low-basis unrealized gains instead of realizing tax.",
        ]
    else:
        # Non-defensive regimes: determine tactical action from Daily & Weekly signals
        near_deep_weekly_sma = any(
            tag.startswith(("120W SMA", "200W SMA")) for tag in interval_nesting.near_weekly_key_smas
        )

        if asset_class == "individual_stock":
            account_routing = (
                "Trade individual stocks in a 401(k) / Roth IRA only — keep them out of the taxable account."
            )
        elif w_sig in {"buy_1", "buy_2", "buy_3"}:
            account_routing = (
                "Use your Roth IRA plus the taxable account — weekly signals are slow enough that "
                "taxable trades are acceptable here."
            )
        else:
            account_routing = (
                "Trade daily SPY/SGOV moves in your 401(k) / Roth IRA — keep short-term trades out of "
                "the taxable account."
            )

        if w_sig in {"buy_2", "buy_3"}:
            strategy_action = (
                f"Weekly {weekly_chan.latest_signal.label if weekly_chan.latest_signal else 'Buy'} confirmed — "
                f"raise stock exposure toward 65%-70% (keep any {symbol} position within your profile limits)."
            )
        elif w_sig == "buy_1" and near_deep_weekly_sma:
            strategy_action = (
                f"Weekly 1st Buy signal near {', '.join(interval_nesting.near_weekly_key_smas)} — "
                f"add a +20% tranche in Roth + taxable, following the conservative scale-in plan."
            )
        elif d_sig == "buy_2":
            strategy_action = (
                f"Daily 2nd Buy (higher-low pullback) triggered — deploy a 15%-20% tactical tranche in the "
                f"401(k) only; exit if price falls below {_fmt_level(pivots.invalidation_level)}."
            )
        elif d_sig == "buy_3":
            strategy_action = (
                f"Daily 3rd Buy (breakout pullback above {_fmt_level(pivots.daily_zg)}) — "
                f"hold or add tactical position in 401(k) while price stays above range resistance."
            )
        elif d_sig in {"sell_1", "sell_2", "sell_3"}:
            if d_sig == "sell_1":
                strategy_action = (
                    "Daily 1st Sell (momentum weakening at new high) — don't chase here; "
                    "wait for a confirmed 2nd/3rd Sell before trimming aggressively."
                )
            else:
                strategy_action = (
                    f"Daily {daily_chan.latest_signal.label if daily_chan.latest_signal else 'Sell'} — "
                    f"avoid new buys into resistance; trim tactical sleeve to SGOV in 401(k)/Roth."
                )
            tax_guidance.append("Keep short-term trims strictly inside 401(k) / Roth IRA to avoid Taxable churn.")
        elif weekly_chan.price_vs_zhongshu == "below_zd" and not interval_nesting.strict_weekly_sell3_confirmed:
            strategy_action = (
                f"Price slipped below weekly support ({_fmt_level(pivots.weekly_zd)}), but hasn't failed a "
                f"daily bounce yet — hold off on panic-selling (avoids V-bottom whipsaws) and watch the next "
                f"daily bounce closely."
            )
        elif macro_regime == "weekly_zhongshu_chop":
            zd = _fmt_level(pivots.weekly_zd)
            zg = _fmt_level(pivots.weekly_zg)
            strategy_action = (
                f"Weekly consolidation (盘整, {zd}–{zg}) — hold {target_spy} SPY / {target_sgov} SGOV; "
                f"buy dips near support ({zd}) and trim bounces near resistance ({zg}) in 401(k)."
            )
        else:
            strategy_action = (
                f"Weekly uptrend intact — hold {target_spy} SPY / {target_sgov} SGOV; "
                f"wait for a daily pullback (2nd or 3rd Buy) before adding."
            )

        if config.strategy_mode == "strategy_a":
            guardrail_notes.append(
                "Strategy A rule: keep 70% core SPY untouched; confine active trading to the 30% 401(k) sleeve."
            )
        else:
            guardrail_notes.append(
                "Strategy B rule: use range swings (buy dips near support, sell bounces near resistance) "
                "to lower your cost basis; always honor the strict weekly breakdown rule."
            )

    return PortfolioDirective(
        radar_status=radar_status,
        macro_regime=macro_regime,
        target_spy_pct=target_spy,
        target_individual_pct=target_ind,
        target_sgov_pct=target_sgov,
        account_routing=account_routing,
        strategy_action=strategy_action,
        tax_guidance=tax_guidance,
        guardrail_notes=guardrail_notes,
    )
