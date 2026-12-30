"use client";

/**
 * Visual Daily Attention Digest — an Apple HIG-style briefing rendered on top
 * of a saved Morning Report's deterministic JSON payload:
 *
 *  - A summary strip (date · watchlist · attention/quiet badges).
 *  - One clean card per flagged ticker (Actionable Signal / Watchpoint Test
 *    radar, or a developing Weekly/Daily MACD divergence) with its annotated
 *    chart screenshot (Daily | Weekly segmented viewer), three crisp callout
 *    bullets (Trigger / Key Levels / Action), and an Open Chart link.
 *  - A compact "No Action Needed Today" table for every quiet ticker.
 *
 * All chrome uses theme CSS variables only — no hardcoded light-only hex.
 */

import { useState } from "react";
import Link from "next/link";
import {
  formatRadarBadge,
  reportChartUrl,
  type MorningReportPayload,
  type TickerAnalysis,
} from "@/lib/api";

const REGIME_LABEL: Record<string, string> = {
  weekly_uptrend: "Weekly Uptrend",
  weekly_zhongshu_chop: "Weekly Consolidation (盘整)",
  weekly_downtrend: "Weekly Downtrend",
};

const REGIME_BADGE_CLASS: Record<string, string> = {
  weekly_uptrend: "badge up",
  weekly_zhongshu_chop: "badge neutral",
  weekly_downtrend: "badge down",
};

function fmtPrice(v: number | null | undefined): string {
  return v == null || !Number.isFinite(v) ? "—" : v.toFixed(2);
}

/** True when a developing Weekly/Daily stroke carries a MACD divergence warning. */
function hasDevelopingDivergence(t: TickerAnalysis): boolean {
  const weekly = t.weekly_chan?.developing_stroke ?? null;
  const daily = t.daily_chan?.developing_stroke ?? null;
  return (
    (weekly?.developing_divergence ?? null) !== null ||
    (daily?.developing_divergence ?? null) !== null
  );
}

/** Tickers flagged for attention: radar signal OR developing divergence. */
function needsAttention(t: TickerAnalysis): boolean {
  return (
    t.directive.radar_status === "Actionable Signal" ||
    t.directive.radar_status === "Watchpoint Test" ||
    hasDevelopingDivergence(t)
  );
}

/** Generic cash-vehicle copy: SGOV is an example, not the only option. */
function generalizeCashCopy(text: string): string {
  return text.replace(/\bSGOV\b/g, "Cash / T-Bills (SGOV)");
}

/** Short human label for a developing-divergence warning, e.g. "Weekly top". */
function divergenceLabel(
  timeframe: string,
  kind: "top_divergence" | "bottom_divergence",
): string {
  const side = kind === "top_divergence" ? "Top" : "Bottom";
  return `${timeframe} ${side} MACD divergence developing`;
}

// ---------------------------------------------------------------- chart viewer

interface ChartOption {
  key: "daily" | "weekly";
  label: string;
  url: string;
  alt: string;
}

function AnnotatedChartViewer({ ticker }: { ticker: TickerAnalysis }) {
  const dailyUrl = reportChartUrl(ticker.chart_path);
  const weeklyUrl = reportChartUrl(ticker.weekly_chart_path);

  const options: ChartOption[] = [];
  if (weeklyUrl) {
    options.push({
      key: "weekly",
      label: "Weekly Annotated",
      url: weeklyUrl,
      alt: `${ticker.symbol} Weekly annotated Chan Theory chart`,
    });
  }
  if (dailyUrl) {
    options.push({
      key: "daily",
      label: "Daily Annotated",
      url: dailyUrl,
      alt: `${ticker.symbol} Daily annotated Chan Theory chart`,
    });
  }

  const [selectedKey, setSelectedKey] = useState<ChartOption["key"] | null>(null);

  if (options.length === 0) {
    return (
      <p className="muted" style={{ fontSize: 12.5, marginTop: 8 }}>
        No chart snapshot attached to this archived report — click Generate
        Digest above to render annotated charts.
      </p>
    );
  }

  // Default: Weekly first (matching Chan Theory top-down 1W -> 1D hierarchy).
  const active =
    options.find((o) => o.key === selectedKey) ??
    options.find((o) => o.key === "weekly") ??
    options[0];

  return (
    <div style={{ marginTop: 10 }}>
      {options.length > 1 && (
        <div
          className="seg-control"
          style={{ marginBottom: 8, alignSelf: "flex-start" }}
          role="tablist"
          aria-label={`${ticker.symbol} annotated chart timeframe`}
        >
          {options.map((opt) => (
            <button
              key={opt.key}
              type="button"
              role="tab"
              aria-selected={active.key === opt.key}
              className={active.key === opt.key ? "seg-btn active" : "seg-btn"}
              onClick={() => setSelectedKey(opt.key)}
            >
              {opt.label}
            </button>
          ))}
        </div>
      )}
      <a
        href={active.url}
        target="_blank"
        rel="noopener noreferrer"
        title="Open full-resolution chart in a new tab"
        style={{ display: "block", lineHeight: 0 }}
      >
        <img
          src={active.url}
          alt={active.alt}
          loading="lazy"
          style={{
            width: "100%",
            height: "auto",
            borderRadius: 8,
            borderWidth: 1,
            borderStyle: "solid",
            borderColor: "var(--line)",
            display: "block",
          }}
        />
      </a>
    </div>
  );
}

// ---------------------------------------------------------------- callout bullets

function CalloutBullets({ ticker }: { ticker: TickerAnalysis }) {
  const nesting = ticker.interval_nesting;

  // 1) Trigger — interval-nesting summary + developing divergence warnings.
  const triggerParts: string[] = [];
  if (nesting.summary) triggerParts.push(nesting.summary);
  const weeklyDev = ticker.weekly_chan?.developing_stroke ?? null;
  const dailyDev = ticker.daily_chan?.developing_stroke ?? null;
  if (weeklyDev?.developing_divergence) {
    triggerParts.push(divergenceLabel("Weekly", weeklyDev.developing_divergence));
  }
  if (dailyDev?.developing_divergence) {
    triggerParts.push(divergenceLabel("Daily", dailyDev.developing_divergence));
  }
  if (nesting.hourly_confirmation) {
    triggerParts.push(nesting.hourly_confirmation);
  }
  const trigger =
    triggerParts.length > 0 ? triggerParts.join(" · ") : "No active multi-timeframe trigger.";

  // 2) Key levels — monospace tabular strip, nulls skipped cleanly.
  const pivots = ticker.pivots;
  const levelRows: [string, string][] = [];
  if (pivots.breakdown_level != null) {
    levelRows.push(["Watchpoint", fmtPrice(pivots.breakdown_level)]);
  }
  if (pivots.weekly_zd != null && pivots.weekly_zg != null) {
    levelRows.push(["Weekly ZD–ZG", `${fmtPrice(pivots.weekly_zd)} – ${fmtPrice(pivots.weekly_zg)}`]);
  }
  if (pivots.daily_zd != null && pivots.daily_zg != null) {
    levelRows.push(["Daily ZD–ZG", `${fmtPrice(pivots.daily_zd)} – ${fmtPrice(pivots.daily_zg)}`]);
  }
  if (pivots.daily_poc != null) {
    levelRows.push(["POC", fmtPrice(pivots.daily_poc)]);
  }

  // 3) Action — rules-engine directive with generic cash-vehicle copy.
  const action = generalizeCashCopy(ticker.directive.strategy_action);

  return (
    <div className="stack" style={{ gap: 6, marginTop: 12 }}>
      <div className="row" style={{ gap: 8, alignItems: "baseline" }}>
        <span
          className="muted"
          style={{ fontSize: 11, fontWeight: 700, letterSpacing: "0.04em", textTransform: "uppercase", flexShrink: 0 }}
        >
          Trigger
        </span>
        <span style={{ fontSize: 12.5 }}>{trigger}</span>
      </div>

      {levelRows.length > 0 && (
        <div className="row" style={{ gap: 8, alignItems: "baseline" }}>
          <span
            className="muted"
            style={{ fontSize: 11, fontWeight: 700, letterSpacing: "0.04em", textTransform: "uppercase", flexShrink: 0 }}
          >
            Key Levels
          </span>
          <span
            className="mono"
            style={{
              fontSize: 12,
              display: "flex",
              gap: 14,
              flexWrap: "wrap",
              fontVariantNumeric: "tabular-nums",
            }}
          >
            {levelRows.map(([label, value]) => (
              <span key={label} style={{ whiteSpace: "nowrap" }}>
                <span className="muted">{label} </span>
                {value}
              </span>
            ))}
          </span>
        </div>
      )}

      <div className="row" style={{ gap: 8, alignItems: "baseline" }}>
        <span
          className="muted"
          style={{ fontSize: 11, fontWeight: 700, letterSpacing: "0.04em", textTransform: "uppercase", flexShrink: 0 }}
        >
          Action
        </span>
        <span style={{ fontSize: 12.5 }}>{action}</span>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- attention card

function AttentionCard({ ticker }: { ticker: TickerAnalysis }) {
  const badge = formatRadarBadge(ticker);
  const regimeKey = ticker.directive.macro_regime;
  const close = ticker.daily_indicators?.close ?? null;

  return (
    <div className="card" style={{ padding: 16 }}>
      {/* Header row */}
      <div className="row" style={{ gap: 8, flexWrap: "wrap", alignItems: "center" }}>
        <span className="mono" style={{ fontWeight: 700, fontSize: 15 }}>
          {ticker.symbol}
        </span>
        <span className="mono" style={{ fontSize: 13, fontVariantNumeric: "tabular-nums" }}>
          ${fmtPrice(close)}
        </span>
        <span className={badge.className}>{badge.label}</span>
        <span className={REGIME_BADGE_CLASS[regimeKey] ?? "badge neutral"}>
          {REGIME_LABEL[regimeKey] ?? regimeKey}
        </span>
        <span className="header-spacer" />
        <Link
          href={`/?symbol=${encodeURIComponent(ticker.symbol)}`}
          style={{ fontSize: 12.5, fontWeight: 600, whiteSpace: "nowrap" }}
        >
          Open Chart →
        </Link>
      </div>

      <AnnotatedChartViewer ticker={ticker} />
      <CalloutBullets ticker={ticker} />
    </div>
  );
}

// ---------------------------------------------------------------- main component

interface VisualReportDigestProps {
  payload: MorningReportPayload;
  dateLabel?: string;
  chartlistName?: string;
}

export default function VisualReportDigest({
  payload,
  dateLabel,
  chartlistName,
}: VisualReportDigestProps) {
  const tickers = payload.tickers ?? [];
  const attentionTickers = tickers.filter(needsAttention);
  const quietTickers = tickers.filter((t) => !needsAttention(t));

  return (
    <div className="stack" style={{ gap: 14 }}>
      {/* ---- Top summary strip ---- */}
      <div
        className="row"
        style={{ gap: 10, flexWrap: "wrap", alignItems: "center" }}
      >
        {dateLabel && (
          <span className="mono" style={{ fontWeight: 700, fontSize: 14 }}>
            {dateLabel}
          </span>
        )}
        {chartlistName && (
          <span className="muted" style={{ fontSize: 12.5 }}>
            {chartlistName}
          </span>
        )}
        <span className="header-spacer" />
        {attentionTickers.length > 0 ? (
          <span className="badge warn">
            {attentionTickers.length} Requiring Attention
          </span>
        ) : (
          <span className="badge up">All Clear — No Action Needed Today</span>
        )}
        <span className="badge neutral">{quietTickers.length} Quiet</span>
      </div>

      {/* ---- Attention ticker cards ---- */}
      {attentionTickers.map((t) => (
        <AttentionCard key={t.symbol} ticker={t} />
      ))}

      {/* ---- Quiet tickers ---- */}
      {quietTickers.length > 0 && (
        <div className="card">
          <div className="card-title">
            No Action Needed Today ({quietTickers.length})
          </div>
          <div className="md-report-table-wrap" style={{ margin: 0 }}>
            <table className="md-report-table">
              <thead>
                <tr>
                  <th>Symbol</th>
                  <th>Close</th>
                  <th>Weekly Regime</th>
                  <th>Weekly Range (ZD–ZG)</th>
                  <th>Link</th>
                </tr>
              </thead>
              <tbody>
                {quietTickers.map((t) => {
                  const zd = t.pivots?.weekly_zd ?? null;
                  const zg = t.pivots?.weekly_zg ?? null;
                  const range =
                    zd != null && zg != null
                      ? `${fmtPrice(zd)} – ${fmtPrice(zg)}`
                      : "—";
                  return (
                    <tr key={t.symbol}>
                      <td className="mono" style={{ fontWeight: 600 }}>
                        {t.symbol}
                      </td>
                      <td className="mono" style={{ fontVariantNumeric: "tabular-nums" }}>
                        ${fmtPrice(t.daily_indicators?.close)}
                      </td>
                      <td>
                        <span
                          className={
                            REGIME_BADGE_CLASS[t.directive.macro_regime] ??
                            "badge neutral"
                          }
                        >
                          {REGIME_LABEL[t.directive.macro_regime] ??
                            t.directive.macro_regime}
                        </span>
                      </td>
                      <td className="mono" style={{ whiteSpace: "nowrap" }}>
                        {range}
                      </td>
                      <td>
                        <Link
                          href={`/?symbol=${encodeURIComponent(t.symbol)}`}
                          style={{ fontSize: 12.5, fontWeight: 600 }}
                        >
                          Open →
                        </Link>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}