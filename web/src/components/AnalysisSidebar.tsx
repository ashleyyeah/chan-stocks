"use client";

/**
 * Deterministic Chan Theory analysis sidebar for the active symbol, rendered
 * as ONE unified Apple grouped panel with four divided sections: Signal
 * Overview, Interval Nesting (区间套), a true-order Price Ladder, and the
 * Morning Report generator with Markdown preview. Long-term Portfolio & Tax
 * Playbook guidance lives on its own /playbook page.
 */

import { useEffect, useState } from "react";
import Link from "next/link";
import {
  formatRadarBadge,
  generateMorningReport,
  type ReportResponse,
  type TickerAnalysis,
  type TrendState,
} from "@/lib/api";
import MarkdownView from "./MarkdownView";

interface AnalysisSidebarProps {
  analysis: TickerAnalysis | null;
}

const REGIME_LABEL: Record<string, string> = {
  weekly_uptrend: "Weekly Uptrend",
  weekly_zhongshu_chop: "Weekly Consolidation (盘整)",
  weekly_downtrend: "Weekly Downtrend (Defensive)",
};

// Trend-state label + semantic color for the interval-nesting rows.
const TREND_META: Record<TrendState, { label: string; color: string }> = {
  uptrend: { label: "Uptrend", color: "var(--up)" },
  zhongshu_chop: { label: "Consolidation (盘整)", color: "var(--zs)" },
  downtrend: { label: "Downtrend", color: "var(--down)" },
};

function fmtPrice(v: number | null | undefined): string {
  return v == null || !Number.isFinite(v) ? "—" : v.toFixed(2);
}

function fmtTimestamp(iso: string | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
}

// ---------- Price ladder helpers ----------

interface LadderRow {
  id: string;
  label: string;
  price: number;
  color?: string;
  isLive?: boolean;
}

/** True when two prices are within 0.1% of each other (duplicate levels). */
function isNear(a: number, b: number): boolean {
  const ref = Math.max(Math.abs(a), Math.abs(b));
  return ref > 0 && Math.abs(a - b) / ref <= 0.001;
}

/** Signed percentage distance of `price` vs the live close (e.g. +2.4%). */
function fmtDistance(price: number, close: number): string {
  if (!Number.isFinite(close) || close <= 0 || !Number.isFinite(price)) {
    return "—";
  }
  const pct = ((price - close) / close) * 100;
  return `${pct >= 0 ? "+" : ""}${pct.toFixed(1)}%`;
}

export default function AnalysisSidebar({ analysis }: AnalysisSidebarProps) {
  const [report, setReport] = useState<ReportResponse | null>(null);
  const [reportLoading, setReportLoading] = useState(false);
  const [reportError, setReportError] = useState<string | null>(null);
  const [reportOpen, setReportOpen] = useState(false);
  const [copied, setCopied] = useState(false);
  const [llmMode, setLlmMode] = useState<"template" | "auto">("template");

  // Close the report modal on Escape.
  useEffect(() => {
    if (!reportOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setReportOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [reportOpen]);

  const onGenerateReport = async () => {
    setReportLoading(true);
    setReportError(null);
    try {
      const res = await generateMorningReport({
        sync: false,
        llm_provider: llmMode,
        // Render annotated charts only for tickers with an actionable radar
        // status or a developing divergence — keeps the fast path quick.
        generate_charts_for: "alerts_only",
      });
      setReport(res);
      setReportOpen(true);
    } catch (err) {
      setReportError(err instanceof Error ? err.message : "report failed");
    } finally {
      setReportLoading(false);
    }
  };

  if (!analysis) {
    return (
      <div className="card">
        <div className="card-title">Analysis</div>
        <p className="muted">No analysis loaded for this symbol yet.</p>
      </div>
    );
  }

  const directive = analysis.directive;
  const nesting = analysis.interval_nesting;
  const pivots = analysis.pivots;
  const radarBadge = formatRadarBadge(analysis);
  const close = analysis.daily_indicators.close;
  const weeklyZs = analysis.weekly_chan.active_zhongshu;
  const dailyZs = analysis.daily_chan.active_zhongshu;
  const weeklySignal = analysis.weekly_chan.latest_signal;
  const dailySignal = analysis.daily_chan.latest_signal;
  const weeklyDev = analysis.weekly_chan.developing_stroke ?? null;
  const dailyDev = analysis.daily_chan.developing_stroke ?? null;
  const hourlyChan = analysis.hourly_chan ?? null;

  // ---------- True-order price ladder ----------
  // Candidates in priority order; nearby duplicates (within 0.1%, including
  // vs the live close) are skipped so the ladder stays crisp. Weekly SMAs
  // only appear within 12% of close. Sorted strictly descending by price.
  const ladderCandidates: LadderRow[] = [];
  const pushCandidate = (
    row: Omit<LadderRow, "price"> & { price: number | null },
  ) => {
    if (row && row.price != null && Number.isFinite(row.price)) {
      ladderCandidates.push(row as LadderRow);
    }
  };

  // 1W Outer GG / DD — shown when distinct from weekly ZG / ZD by > 0.1%.
  if (weeklyZs && (pivots.weekly_zg == null || !isNear(weeklyZs.gg, pivots.weekly_zg))) {
    pushCandidate({ id: "1w-gg", label: "1W Outer GG", price: weeklyZs.gg });
  }
  if (weeklyZs && (pivots.weekly_zd == null || !isNear(weeklyZs.dd, pivots.weekly_zd))) {
    pushCandidate({ id: "1w-dd", label: "1W Outer DD", price: weeklyZs.dd });
  }
  pushCandidate({
    id: "1w-zg",
    label: "1W ZG (周中枢上沿)",
    price: pivots.weekly_zg,
    color: "var(--zs)",
  });
  pushCandidate({
    id: "1d-zg",
    label: "1D ZG (日中枢上沿)",
    price: pivots.daily_zg,
  });
  // Weekly ZD + watchpoint merge when they coincide (within 0.1%).
  if (
    pivots.weekly_zd != null &&
    pivots.breakdown_level != null &&
    isNear(pivots.weekly_zd, pivots.breakdown_level)
  ) {
    pushCandidate({
      id: "1w-zd-watch",
      label: "1W ZD · Watchpoint",
      price: pivots.weekly_zd,
      color: "var(--down)",
    });
  } else {
    pushCandidate({
      id: "1w-zd",
      label: "1W ZD (周中枢下沿)",
      price: pivots.weekly_zd,
      color: "var(--zs)",
    });
    pushCandidate({
      id: "watchpoint",
      label: "Watchpoint",
      price: pivots.breakdown_level,
      color: "var(--dev)",
    });
  }
  // Weekly SMAs within 12% of close only.
  const weeklyInd = analysis.weekly_indicators;
  const smaCandidates: [string, number | null][] = [
    ["50W SMA", weeklyInd.sma_50],
    ["120W SMA", weeklyInd.sma_120],
    ["200W SMA", weeklyInd.sma_200],
  ];
  for (const [label, value] of smaCandidates) {
    if (
      value != null &&
      Number.isFinite(close) &&
      close > 0 &&
      Math.abs(value - close) / close <= 0.12
    ) {
      pushCandidate({ id: label, label, price: value });
    }
  }
  pushCandidate({
    id: "1d-zd",
    label: "1D ZD (日中枢下沿)",
    price: pivots.daily_zd,
  });
  // Invalidation only when not within 0.1% of the daily ZD.
  if (
    pivots.invalidation_level != null &&
    !(pivots.daily_zd != null && isNear(pivots.invalidation_level, pivots.daily_zd))
  ) {
    pushCandidate({
      id: "invalidation",
      label: "Invalidation",
      price: pivots.invalidation_level,
    });
  }
  pushCandidate({
    id: "1d-poc",
    label: "1D Volume POC",
    price: pivots.daily_poc,
    color: "var(--poc)",
  });

  const ladderRows: LadderRow[] = [
    { id: "live", label: `${analysis.symbol} Close`, price: close, isLive: true },
  ];
  for (const candidate of ladderCandidates) {
    if (ladderRows.some((row) => isNear(row.price, candidate.price))) continue;
    ladderRows.push(candidate);
  }
  ladderRows.sort((a, b) => b.price - a.price);

  return (
    <>
      {/* ---- One unified Apple grouped panel ---- */}
      <div className="card" style={{ padding: 0, overflow: "hidden" }}>
        {/* ===== Section 1: Signal Overview ===== */}
        <div className="panel-section">
          <div className="card-title">Signal Overview</div>
          <div className="row" style={{ gap: 6 }}>
            <span className={radarBadge.className}>{radarBadge.label}</span>
            <span className="badge neutral">
              {REGIME_LABEL[directive.macro_regime] ?? directive.macro_regime}
            </span>
          </div>
          <div style={{ fontSize: 12.5, lineHeight: 1.45, marginTop: 8 }}>
            {directive.strategy_action}
          </div>

          {/* Developing divergence early-warning cues (背驰预警). */}
          {(
            [
              ["Weekly", weeklyDev],
              ["Daily", dailyDev],
            ] as const
          )
            .filter(([, dev]) => dev?.developing_divergence)
            .map(([tfLabel, dev]) => {
              if (!dev?.developing_divergence) return null;
              const isTop = dev.developing_divergence === "top_divergence";
              return (
                <div
                  key={tfLabel}
                  className="row"
                  style={{ gap: 6, fontSize: 12, marginTop: 6, flexWrap: "wrap" }}
                >
                  <span className={isTop ? "badge down" : "badge up"}>
                    {tfLabel} {isTop ? "Top" : "Bottom"} Divergence Forming (
                    {isTop ? "顶背驰预警" : "底背驰预警"})
                  </span>
                  {dev.area_ratio != null && (
                    <span className="muted mono">
                      MACD area ×{dev.area_ratio.toFixed(2)} (
                      {dev.bars_since_pivot} bars)
                    </span>
                  )}
                </div>
              );
            })}

          <div style={{ marginTop: 10 }}>
            <Link href="/playbook" style={{ fontSize: 12 }}>
              Portfolio &amp; Tax Playbook →
            </Link>
          </div>
        </div>

        {/* ===== Section 2: Interval Nesting (区间套) ===== */}
        <div className="panel-section">
          <div className="card-title">Interval Nesting (区间套)</div>

          {/* 1W macro level */}
          <div className="nest-row">
            <div className="row" style={{ gap: 6 }}>
              <strong>1W 周 · Macro</strong>
              <span
                style={{
                  color: TREND_META[analysis.weekly_chan.trend_state].color,
                  fontWeight: 600,
                }}
              >
                {TREND_META[analysis.weekly_chan.trend_state].label}
              </span>
            </div>
            {weeklyZs ? (
              <div className="row mono" style={{ gap: 6, fontSize: 12, marginTop: 3 }}>
                <span>
                  ZD {fmtPrice(weeklyZs.zd)} – ZG {fmtPrice(weeklyZs.zg)}
                </span>
                {(weeklyZs.upgraded || weeklyZs.level >= 2) && (
                  <span className="badge neutral">L2 · 九段升级</span>
                )}
              </div>
            ) : (
              <div className="muted" style={{ fontSize: 12, marginTop: 3 }}>
                No active weekly Zhongshu
              </div>
            )}
            {weeklySignal && (
              <div style={{ fontSize: 12, marginTop: 3 }}>
                <span className="badge">{weeklySignal.label}</span>{" "}
                <span className="muted mono">@ {fmtPrice(weeklySignal.price)}</span>
              </div>
            )}
            {nesting.near_weekly_key_smas.length > 0 && (
              <div className="muted mono" style={{ fontSize: 12, marginTop: 3 }}>
                Near {nesting.near_weekly_key_smas.join(", ")}
              </div>
            )}
            {weeklyDev && (
              <div className="mono" style={{ fontSize: 12, marginTop: 3, color: "var(--dev)" }}>
                Live {weeklyDev.direction === "up" ? "↑" : "↓"}{" "}
                {weeklyDev.bars_since_pivot}w
              </div>
            )}
          </div>

          {/* 1D structure level */}
          <div className="nest-row nest-l2">
            <div className="row" style={{ gap: 6 }}>
              <strong>1D 日 · Structure</strong>
              <span
                style={{
                  color: TREND_META[analysis.daily_chan.trend_state].color,
                  fontWeight: 600,
                }}
              >
                {TREND_META[analysis.daily_chan.trend_state].label}
              </span>
            </div>
            {dailyZs ? (
              <div className="mono" style={{ fontSize: 12, marginTop: 3 }}>
                ZD {fmtPrice(dailyZs.zd)} – ZG {fmtPrice(dailyZs.zg)}
              </div>
            ) : (
              <div className="muted" style={{ fontSize: 12, marginTop: 3 }}>
                No active daily Zhongshu
              </div>
            )}
            {dailySignal && (
              <div style={{ fontSize: 12, marginTop: 3 }}>
                <span className="badge">{dailySignal.label}</span>{" "}
                <span className="muted mono">@ {fmtPrice(dailySignal.price)}</span>
              </div>
            )}
            {dailyDev && (
              <div className="mono" style={{ fontSize: 12, marginTop: 3, color: "var(--dev)" }}>
                Live {dailyDev.direction === "up" ? "↑" : "↓"}{" "}
                {dailyDev.bars_since_pivot}d
              </div>
            )}
          </div>

          {/* 1H timing level (only when hourly data or confirmation exists) */}
          {(hourlyChan || nesting.hourly_confirmation) && (
            <div className="nest-row nest-l3">
              <div className="row" style={{ gap: 6 }}>
                <strong>1H 时 · Timing</strong>
                {hourlyChan && (
                  <span
                    style={{
                      color: TREND_META[hourlyChan.trend_state].color,
                      fontWeight: 600,
                    }}
                  >
                    {TREND_META[hourlyChan.trend_state].label}
                  </span>
                )}
              </div>
              {hourlyChan?.latest_signal ? (
                <div style={{ fontSize: 12, marginTop: 3 }}>
                  <span className="badge">{hourlyChan.latest_signal.label}</span>{" "}
                  <span className="muted mono">
                    @ {fmtPrice(hourlyChan.latest_signal.price)}
                  </span>
                </div>
              ) : (
                nesting.hourly_confirmation && (
                  <div className="muted" style={{ fontSize: 12, marginTop: 3 }}>
                    {nesting.hourly_confirmation}
                  </div>
                )
              )}
            </div>
          )}

          {/* Compact nesting summary */}
          <div className="row" style={{ gap: 6, marginTop: 8 }}>
            <span style={{ fontSize: 12, color: "var(--fg-2)" }}>
              {nesting.summary}
            </span>
            {nesting.strict_weekly_sell3_confirmed && (
              <span className="badge down">Weekly Sell-3 Confirmed</span>
            )}
          </div>
        </div>

        {/* ===== Section 3: True-Order Price Ladder ===== */}
        <div className="panel-section">
          <div className="card-title">Price Ladder</div>
          <table className="price-ladder">
            <tbody>
              {ladderRows.map((row) => (
                <tr key={row.id} className={row.isLive ? "live-row" : undefined}>
                  <td
                    style={
                      row.isLive ? undefined : { color: row.color ?? "var(--fg-2)" }
                    }
                  >
                    {row.isLive ? `→ ${row.label}` : row.label}
                  </td>
                  <td className="mono" style={{ textAlign: "right" }}>
                    {fmtPrice(row.price)}
                  </td>
                  <td
                    className="mono"
                    style={{ textAlign: "right", width: 52 }}
                  >
                    {row.isLive ? "NOW" : fmtDistance(row.price, close)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {/* ===== Section 4: Morning Report ===== */}
        <div className="panel-section">
          <div className="card-title">Morning Report</div>
          <div className="row" style={{ gap: 8 }}>
            <select
              className="input"
              aria-label="Report generator mode"
              value={llmMode}
              onChange={(e) =>
                setLlmMode(e.target.value === "auto" ? "auto" : "template")
              }
            >
              <option value="template">Template (Fast)</option>
              <option value="auto">Local LLM / Auto</option>
            </select>
            <button
              className="btn primary"
              onClick={onGenerateReport}
              disabled={reportLoading}
            >
              Generate
            </button>
          </div>
          {reportError && (
            <p className="muted" style={{ marginTop: 8, fontSize: 12 }}>
              {reportError}
            </p>
          )}
          {report && !reportOpen && (
            <div className="stack" style={{ marginTop: 10, gap: 6 }}>
              <button className="btn primary" onClick={() => setReportOpen(true)}>
                Open Report
              </button>
              <div className="muted" style={{ fontSize: 12 }}>
                {report.provider_used} · generated{" "}
                {fmtTimestamp(report.payload.generated_at)}
              </div>
            </div>
          )}
          <div style={{ marginTop: 10 }}>
            <Link href="/reports" style={{ fontSize: 12 }}>
              Browse Report Archive →
            </Link>
          </div>
        </div>
      </div>

      {/* ---- Morning Report modal ---- */}
      {reportOpen && report && (
        <div
          className="report-modal-backdrop"
          role="presentation"
          onClick={() => setReportOpen(false)}
        >
          <div
            className="report-modal"
            role="dialog"
            aria-modal="true"
            aria-label="Morning Report"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="report-modal-header">
              <span className="report-modal-title">Morning Report</span>
              <span className="report-modal-meta">
                <span className="badge neutral">{report.provider_used}</span>
                <span>
                  generated {fmtTimestamp(report.payload.generated_at)}
                </span>
              </span>
              <button
                className="btn"
                style={{ fontSize: 12 }}
                onClick={async () => {
                  try {
                    await navigator.clipboard.writeText(report.markdown);
                  } catch {
                    const ta = document.createElement("textarea");
                    ta.value = report.markdown;
                    ta.style.position = "fixed";
                    ta.style.opacity = "0";
                    document.body.appendChild(ta);
                    ta.select();
                    try {
                      document.execCommand("copy");
                    } catch {
                      /* clipboard unavailable */
                    }
                    document.body.removeChild(ta);
                  }
                  setCopied(true);
                  window.setTimeout(() => setCopied(false), 1600);
                }}
              >
                {copied ? "Copied!" : "Copy Markdown"}
              </button>
              <button
                className="btn report-modal-close"
                aria-label="Close"
                style={{ fontSize: 12 }}
                onClick={() => setReportOpen(false)}
              >
                ✕ Close
              </button>
            </div>
            <div className="report-modal-body">
              <MarkdownView markdown={report.markdown} />
            </div>
          </div>
        </div>
      )}
    </>
  );
}