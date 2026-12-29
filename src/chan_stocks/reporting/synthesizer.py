"""Deterministic Markdown Morning Report synthesis and optional LLM pass."""

from __future__ import annotations

import httpx

from chan_stocks.config import EnvSettings
from chan_stocks.models import MorningReportPayload, TickerAnalysis

_SYSTEM_PROMPT = (
    "You are a disciplined technical-analysis report writer for a Chan Theory "
    "morning briefing pipeline. You will receive a JSON payload containing "
    "pre-computed deterministic indicators, Chan structures, pivot levels and "
    "portfolio directives for each watchlist ticker. Produce a structured "
    "Markdown morning report with these exact sections, in order: "
    "'# Morning Report', a header line with generated_at/strategy_mode, "
    "'## Action Radar' (one table row per ticker with Symbol, Radar "
    "Status, Macro Regime, Latest Weekly/Daily Signal, Action Summary), and a "
    "'## Per-Ticker Breakdown' with Weekly Structure, Daily Structure, Interval "
    "Nesting (区间套), Key Pivot Levels, and Strategy Action & Account Routing "
    "subsections per ticker. Reproduce every number, price, level and status "
    "exactly as given in the JSON. NEVER invent numbers, signals, structures "
    "or tickers that are not present in the payload. Use plain Markdown only."
)


def _fmt(value: float | None, digits: int = 2) -> str:
    if value is None:
        return "n/a"
    return f"{value:,.{digits}f}"


def _pct_distance(close: float | None, level: float | None) -> str:
    if close is None or level is None or level == 0:
        return "n/a"
    pct = (close - level) / level * 100.0
    sign = "+" if pct >= 0 else ""
    return f"{sign}{pct:.1f}%"


def _signal_label(signal) -> str:
    if signal is None:
        return "None"
    return f"{signal.label} ({signal.signal_type} @ {signal.timestamp})"


def _radar_table(payload: MorningReportPayload) -> str:
    lines = [
        "## Action Radar",
        "",
        "| Symbol | Radar Status | Macro Regime | Latest Weekly/Daily Signal | Action Summary |",
        "| --- | --- | --- | --- | --- |",
    ]
    for ticker in payload.tickers:
        weekly_sig = _signal_label(ticker.weekly_chan.latest_signal)
        daily_sig = _signal_label(ticker.daily_chan.latest_signal)
        summary = ticker.directive.strategy_action.replace("|", "/")
        lines.append(
            f"| {ticker.symbol} | {ticker.directive.radar_status} | "
            f"{ticker.directive.macro_regime} | W: {weekly_sig} / D: {daily_sig} | {summary} |"
        )
    lines.append("")
    return "\n".join(lines)


def _weekly_structure(t: TickerAnalysis) -> str:
    ws = t.weekly_indicators
    zs = t.weekly_chan.active_zhongshu
    zs_text = (
        f"ZD {_fmt(zs.zd)} – ZG {_fmt(zs.zg)} [L{zs.level}, {zs.stroke_count} strokes]"
        + (" (upgraded)" if zs.upgraded else "")
        + f" ({zs.start_timestamp} → {zs.end_timestamp})"
        if zs
        else "None active"
    )
    macd_state = (
        f"MACD {_fmt(ws.macd, 3)} / signal {_fmt(ws.macd_signal, 3)} / hist {_fmt(ws.macd_hist, 3)}"
        if ws.macd is not None
        else "MACD n/a"
    )
    pmo_state = (
        f"PMO {_fmt(ws.pmo, 3)} / signal {_fmt(ws.pmo_signal, 3)}"
        if ws.pmo is not None
        else "PMO n/a"
    )
    lines = [
        "### Weekly Structure",
        "",
        f"- **Active Zhongshu:** {zs_text}",
        f"- **MACD:** {macd_state}",
        f"- **PMO:** {pmo_state}",
        f"- **Weekly Buy/Sell state:** latest signal: {_signal_label(t.weekly_chan.latest_signal)}",
        f"- **Trend state:** {t.weekly_chan.trend_state} (price vs. Zhongshu: {t.weekly_chan.price_vs_zhongshu})",
        "",
    ]
    return "\n".join(lines)


def _indicator_proximity_block(t: TickerAnalysis) -> str:
    di = t.daily_indicators
    close = di.close
    rows = [
        f"- **EMA(21):** {_fmt(di.ema_21)} ({_pct_distance(close, di.ema_21)})",
        f"- **SMA(50):** {_fmt(di.sma_50)} ({_pct_distance(close, di.sma_50)})",
        f"- **SMA(200):** {_fmt(di.sma_200)} ({_pct_distance(close, di.sma_200)})",
    ]
    vp = di.volume_profile
    if vp is not None:
        rows.append(
            f"- **POC:** {_fmt(vp.poc)} ({_pct_distance(close, vp.poc)}) — VAH {_fmt(vp.vah)} / VAL {_fmt(vp.val)}"
        )
    else:
        rows.append("- **POC:** n/a")
    return "\n".join(rows)


def _oscillator_summary(t: TickerAnalysis) -> str:
    di = t.daily_indicators
    parts: list[str] = []
    if di.rsi_14 is not None:
        parts.append(f"RSI(14) {_fmt(di.rsi_14, 1)}")
    if di.cci_20 is not None:
        parts.append(f"CCI(20) {_fmt(di.cci_20, 1)}")
    if di.slow_stoch_k is not None:
        parts.append(f"Slow Stoch %K {_fmt(di.slow_stoch_k, 1)} / %D {_fmt(di.slow_stoch_d, 1)}")
    if di.stoch_rsi_14 is not None:
        parts.append(f"StochRSI(14) {_fmt(di.stoch_rsi_14, 1)}")
    return " · ".join(parts) if parts else "No oscillator data"


def _daily_structure(t: TickerAnalysis) -> str:
    dc = t.daily_chan
    zs = dc.active_zhongshu
    zs_text = (
        f"ZD {_fmt(zs.zd)} – ZG {_fmt(zs.zg)} [L{zs.level}, {zs.stroke_count} strokes]"
        + (" (upgraded)" if zs.upgraded else "")
        if zs
        else "None active"
    )
    stroke = dc.latest_stroke
    stroke_text = (
        f"{stroke.direction} stroke #{stroke.index} ({stroke.start_timestamp} → {stroke.end_timestamp}, "
        f"{_fmt(stroke.start_price)} → {_fmt(stroke.end_price)})"
        if stroke
        else "None"
    )
    fractal = dc.latest_fractal
    fractal_text = (
        f"{fractal.kind} fractal @ {_fmt(fractal.price)} ({fractal.timestamp})" if fractal else "None"
    )
    lines = [
        "### Daily Structure",
        "",
        f"- **Active Zhongshu:** {zs_text}",
        f"- **Latest stroke:** {stroke_text}",
        f"- **Latest fractal:** {fractal_text}",
        f"- **Trend state:** {dc.trend_state} (price vs. Zhongshu: {dc.price_vs_zhongshu})",
        "- **Proximity (close " + _fmt(t.daily_indicators.close) + "):**",
    ]
    lines.extend(f"  {row}" for row in _indicator_proximity_block(t).splitlines())
    lines.append(f"- **Oscillators:** {_oscillator_summary(t)}")
    lines.append("")
    return "\n".join(lines)


def _interval_nesting(t: TickerAnalysis) -> str:
    nesting = t.interval_nesting
    strict = "Confirmed" if nesting.strict_weekly_sell3_confirmed else "Not confirmed"
    lines = [
        "### Interval Nesting (区间套)",
        "",
        f"- **Summary:** {nesting.summary} (aligned: {'yes' if nesting.aligned else 'no'})",
        f"- **Weekly context:** {nesting.weekly_context}",
        f"- **Daily confirmation:** {nesting.daily_confirmation}",
        *(
            [f"- **Hourly confirmation:** {nesting.hourly_confirmation}"]
            if nesting.hourly_confirmation
            else []
        ),
        f"- **Strict Weekly 3rd Sell:** {strict}",
        "",
    ]
    if nesting.near_weekly_key_smas:
        lines.insert(3, f"- **Near weekly key SMAs:** {', '.join(nesting.near_weekly_key_smas)}")
        lines.insert(4, "")
    return "\n".join(lines)


def _pivot_levels(t: TickerAnalysis) -> str:
    p = t.pivots
    lines = [
        "### Key Pivot Levels",
        "",
        f"- **Invalidation:** {_fmt(p.invalidation_level)}",
        f"- **Zhongshu Expansion:** {_fmt(p.zhongshu_expansion_level)}",
        f"- **Breakdown:** {_fmt(p.breakdown_level)}",
        f"- **Weekly ZG / ZD:** {_fmt(p.weekly_zg)} / {_fmt(p.weekly_zd)}",
        f"- **Daily ZG / ZD:** {_fmt(p.daily_zg)} / {_fmt(p.daily_zd)}",
        f"- **Daily POC:** {_fmt(p.daily_poc)}",
        "",
    ]
    return "\n".join(lines)


def _strategy_action(t: TickerAnalysis) -> str:
    d = t.directive
    lines = [
        "### Strategy Action & Account Routing",
        "",
        f"- **Directive:** {d.strategy_action}",
        f"- **Target allocation:** SPY {d.target_spy_pct} / Individual {d.target_individual_pct} / SGOV {d.target_sgov_pct}",
        f"- **Account routing:** {d.account_routing}",
    ]
    if d.tax_guidance:
        lines.append("- **Tax guidance:**")
        lines.extend(f"  - {item}" for item in d.tax_guidance)
    if d.guardrail_notes:
        lines.append("- **Guardrail notes:**")
        lines.extend(f"  - {item}" for item in d.guardrail_notes)
    lines.append("")
    return "\n".join(lines)


def _ticker_section(t: TickerAnalysis) -> str:
    live_note = ""
    if not t.has_live_bar:
        live_note = "_Note: live intraday bar not yet available; using last completed bar._\n\n"
    chart_note = ""
    chart_lines: list[str] = []
    if t.chart_path:
        chart_lines.append(f"![{t.symbol} daily chart]({t.chart_path})\n\nDaily chart file: `{t.chart_path}`")
    if t.weekly_chart_path:
        chart_lines.append(f"![{t.symbol} weekly chart]({t.weekly_chart_path})\n\nWeekly chart file: `{t.weekly_chart_path}`")
    if chart_lines:
        chart_note = "\n\n".join(chart_lines) + "\n\n"
    parts = [
        f"## {t.symbol} ({t.asset_class})",
        "",
        f"As of: {t.as_of}",
        "",
        live_note,
        _weekly_structure(t),
        _daily_structure(t),
        _interval_nesting(t),
        _pivot_levels(t),
        _strategy_action(t),
        chart_note,
    ]
    return "\n".join(p for p in parts if p)


def render_template_report(payload: MorningReportPayload) -> str:
    """Deterministic Markdown Morning Report per SPEC Section 6."""
    parts = [
        "# Morning Report",
        "",
        f"- **Generated at:** {payload.generated_at}",
        f"- **Strategy mode:** {payload.strategy_mode}",
        "",
        _radar_table(payload),
        "## Per-Ticker Breakdown",
        "",
    ]
    for ticker in payload.tickers:
        parts.append(_ticker_section(ticker))
    return "\n".join(parts).rstrip() + "\n"


# --- LLM providers ------------------------------------------------------------


_DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"


def _resolve_auto_provider(env: EnvSettings) -> str:
    if env.openai_api_key or env.openai_base_url.strip().rstrip("/") != _DEFAULT_OPENAI_BASE_URL:
        return "openai"
    if env.anthropic_api_key:
        return "anthropic"
    if env.gemini_api_key:
        return "gemini"
    return "template"


def _call_openai(payload_json: str, env: EnvSettings) -> str:
    url = f"{env.openai_base_url.strip().rstrip('/')}/chat/completions"
    headers: dict[str, str] = {}
    if env.openai_api_key:
        headers["Authorization"] = f"Bearer {env.openai_api_key}"
    with httpx.Client(timeout=120.0) as client:
        resp = client.post(
            url,
            headers=headers,
            json={
                "model": env.openai_model,
                "messages": [
                    {"role": "system", "content": _SYSTEM_PROMPT},
                    {"role": "user", "content": payload_json},
                ],
                "temperature": 0.2,
            },
        )
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"]


def _call_anthropic(payload_json: str, env: EnvSettings) -> str:
    with httpx.Client(timeout=60.0) as client:
        resp = client.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": env.anthropic_api_key,
                "anthropic-version": "2023-06-01",
            },
            json={
                "model": env.anthropic_model,
                "max_tokens": 8192,
                "system": _SYSTEM_PROMPT,
                "messages": [{"role": "user", "content": payload_json}],
            },
        )
        resp.raise_for_status()
        blocks = resp.json().get("content", [])
        return "".join(b.get("text", "") for b in blocks if b.get("type") == "text")


def _call_gemini(payload_json: str, env: EnvSettings) -> str:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{env.gemini_model}:generateContent"
    with httpx.Client(timeout=60.0) as client:
        resp = client.post(
            url,
            params={"key": env.gemini_api_key},
            json={
                "systemInstruction": {"parts": [{"text": _SYSTEM_PROMPT}]},
                "contents": [{"role": "user", "parts": [{"text": payload_json}]}],
            },
        )
        resp.raise_for_status()
        candidates = resp.json().get("candidates", [])
        parts = candidates[0]["content"]["parts"] if candidates else []
        return "".join(p.get("text", "") for p in parts)


_PROVIDERS = {
    "openai": _call_openai,
    "anthropic": _call_anthropic,
    "gemini": _call_gemini,
}


def synthesize_morning_report(payload: MorningReportPayload, env: EnvSettings) -> tuple[str, str]:
    """Render the Morning Report; returns (markdown_text, provider_used)."""
    provider = env.llm_provider
    if provider == "auto":
        provider = _resolve_auto_provider(env)

    if provider == "template":
        return render_template_report(payload), "template"

    caller = _PROVIDERS.get(provider)
    if caller is None:
        return render_template_report(payload), "template"

    payload_json = payload.model_dump_json(indent=2)
    try:
        markdown = caller(payload_json, env)
        if not markdown or not markdown.strip():
            raise ValueError("empty LLM response")
        return markdown, provider
    except Exception:
        return render_template_report(payload), f"template (fallback from {provider})"