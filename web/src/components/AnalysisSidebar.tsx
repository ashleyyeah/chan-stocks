"use client";

/**
 * Deterministic Chan Theory analysis sidebar for the active symbol:
 * Signal Overview, Zhongshu consolidation ranges, interval nesting, pivot
 * levels, and a Morning Report generator with Markdown preview. Long-term
 * Portfolio & Tax Playbook guidance lives on its own /playbook page.
 */

import { useEffect, useState } from "react";
import Link from "next/link";
import {
  formatRadarBadge,
  generateMorningReport,
  type ReportResponse,
  type TickerAnalysis,
  type Zhongshu,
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

function fmtPrice(v: number | null | undefined): string {
  return v == null || !Number.isFinite(v) ? "—" : v.toFixed(2);
}

function fmtTimestamp(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
}

// Position-tag colors for the Consolidation Ranges rows (green above /
// blue in-range / red below), mirroring the chart price-line palette.
const RANGE_ABOVE_COLOR = "#15803d";
const RANGE_BELOW_COLOR = "#b91c1c";
const RANGE_INSIDE_COLOR = "#1d4ed8";
const RANGE_UNKNOWN_COLOR = "#64748b";

interface RangeRowProps {
  label: string;
  zs: Zhongshu | null;
  currentPrice: number | null;
}

/**
 * Clean, scannable text row for one active Zhongshu (中枢) range: a header
 * line (timeframe, level badge, swing count, colored %-position tag) plus a
 * Support/Resistance line. Visual range context lives on the main chart's
 * price lines instead of a horizontal sidebar gauge.
 */
function RangeRow({ label, zs, currentPrice }: RangeRowProps) {
  if (!zs) {
    return (
      <div style={{ fontSize: 12 }}>
        <strong>{label}</strong>{" "}
        <span className="muted">no active range</span>
      </div>
    );
  }

  const isL2 = zs.upgraded || zs.level >= 2;
  const price =
    typeof currentPrice === "number" && Number.isFinite(currentPrice)
      ? currentPrice
      : null;

  // Colored %-position tag relative to the [ZD, ZG] core range.
  let posText: string;
  let posColor: string;
  if (price == null) {
    posText = "—";
    posColor = RANGE_UNKNOWN_COLOR;
  } else if (price > zs.zg) {
    const pct = ((price - zs.zg) / Math.max(1e-9, zs.zg)) * 100;
    posText = `+${pct.toFixed(1)}% above resistance`;
    posColor = RANGE_ABOVE_COLOR;
  } else if (price < zs.zd) {
    const pct = ((zs.zd - price) / Math.max(1e-9, zs.zd)) * 100;
    posText = `-${pct.toFixed(1)}% below support`;
    posColor = RANGE_BELOW_COLOR;
  } else {
    const posPct = Math.round(
      ((price - zs.zd) / Math.max(1e-9, zs.zg - zs.zd)) * 100,
    );
    posText = `In range (${posPct}%)`;
    posColor = RANGE_INSIDE_COLOR;
  }

  const showOuter = zs.dd < zs.zd || zs.gg > zs.zg;

  return (
    <div className="stack" style={{ gap: 2 }}>
      <div
        className="row"
        style={{ gap: 6, fontSize: 12, justifyContent: "space-between" }}
      >
        <span className="row" style={{ gap: 6 }}>
          <strong>{label}</strong>
          <span className="badge neutral">
            {isL2 ? "L2 · 九段升级" : "L1"}
          </span>
          <span className="muted">{zs.stroke_count} swings (笔)</span>
        </span>
        <span
          style={{ color: posColor, fontWeight: 600, whiteSpace: "nowrap" }}
        >
          {posText}
        </span>
      </div>
      <div className="mono" style={{ fontSize: 12 }}>
        Support {fmtPrice(zs.zd)} – Resistance {fmtPrice(zs.zg)}{" "}
        <span className="muted">(ZD–ZG)</span>
        {showOuter && (
          <>
            {" "}
            <span className="muted">
              Outer {fmtPrice(zs.dd)}–{fmtPrice(zs.gg)} (DD–GG)
            </span>
          </>
        )}
      </div>
    </div>
  );
}

export default function AnalysisSidebar({ analysis }: AnalysisSidebarProps) {
  const [report, setReport] = useState<ReportResponse | null>(null);
  const [reportLoading, setReportLoading] = useState(false);
  const [reportError, setReportError] = useState<string | null>(null);
  const [reportOpen, setReportOpen] = useState(false);
  const [copied, setCopied] = useState(false);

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
        llm_provider: "template",
        generate_charts_for: "none",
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
  const latestSignal = analysis.daily_chan.latest_signal ?? null;
  const radarBadge = formatRadarBadge(analysis);

  return (
    <div className="stack" style={{ gap: 12 }}>
      {/* ---- Signal overview ---- */}
      <div className="card">
        <div className="card-title">Signal Overview</div>
        <div className="row" style={{ marginBottom: 8 }}>
          <span className={radarBadge.className}>{radarBadge.label}</span>
          <span className="badge neutral">
            {REGIME_LABEL[directive.macro_regime] ?? directive.macro_regime}
          </span>
        </div>

        {/* Concise strategy takeaway. */}
        <div style={{ fontSize: 12, marginTop: 6 }}>
          {directive.strategy_action}
        </div>

        {/* Latest Daily signal, surfaced right under the takeaway. */}
        {latestSignal ? (
          <div style={{ fontSize: 12, marginTop: 6 }}>
            <strong>Latest Daily signal:</strong>{" "}
            <span className="badge">{latestSignal.label}</span>{" "}
            <span className="muted mono">
              @ {fmtPrice(latestSignal.price)} · {latestSignal.timestamp}
            </span>
          </div>
        ) : (
          <div className="muted" style={{ fontSize: 12, marginTop: 6 }}>
            No recent daily signals.
          </div>
        )}

        {/* Developing divergence early-warning cues (背驰预警). */}
        {(
          [
            ["Weekly", analysis.weekly_chan.developing_stroke],
            ["Daily", analysis.daily_chan.developing_stroke],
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
                    MACD area ×{dev.area_ratio.toFixed(2)} ({dev.bars_since_pivot}{" "}
                    bars)
                  </span>
                )}
              </div>
            );
          })}

        <div style={{ marginTop: 10, fontSize: 12 }}>
          <Link href="/playbook" className="muted">
            Portfolio &amp; Tax Playbook →
          </Link>
        </div>
      </div>

      {/* ---- Consolidation range summaries ---- */}
      <div className="card">
        <div className="card-title">Consolidation Ranges (中枢)</div>
        <div className="stack" style={{ gap: 12 }}>
          <RangeRow
            label="Weekly"
            zs={analysis.weekly_chan.active_zhongshu}
            currentPrice={analysis.daily_indicators.close}
          />
          <RangeRow
            label="Daily"
            zs={analysis.daily_chan.active_zhongshu}
            currentPrice={analysis.daily_indicators.close}
          />
        </div>
      </div>

      {/* ---- Multi-timeframe alignment ---- */}
      <div className="card">
        <div className="card-title">Multi-Timeframe Alignment (区间套)</div>
        <div className="stack" style={{ fontSize: 12, gap: 4 }}>
          <div className="row">
            <span
              className={nesting.aligned ? "badge up" : "badge neutral"}
            >
              {nesting.aligned ? "Weekly + Daily Aligned" : "Mixed Timeframes"}
            </span>
            <span
              className={
                nesting.strict_weekly_sell3_confirmed ? "badge down" : "badge neutral"
              }
            >
              {nesting.strict_weekly_sell3_confirmed
                ? "Weekly Breakdown Confirmed"
                : "No Weekly Breakdown"}
            </span>
          </div>
          <div>{nesting.summary}</div>
          <div className="muted">Weekly: {nesting.weekly_context}</div>
          <div className="muted">Daily: {nesting.daily_confirmation}</div>
          {nesting.hourly_confirmation && (
            <div className="muted">1H: {nesting.hourly_confirmation}</div>
          )}
          {nesting.near_weekly_key_smas.length > 0 && (
            <div className="muted mono">
              Near weekly SMAs: {nesting.near_weekly_key_smas.join(", ")}
            </div>
          )}
        </div>
      </div>

      {/* ---- Key pivot levels ---- */}
      <div className="card">
        <div className="card-title">Key Pivot Levels</div>
        <table style={{ fontSize: 12, width: "100%", borderCollapse: "collapse" }}>
          <tbody>
            {(
              [
                ["Invalidation", "setup breaks below", pivots.invalidation_level],
                ["Range Re-entry", "back inside range", pivots.zhongshu_expansion_level],
                ["Watchpoint", "key support level", pivots.breakdown_level],
                ["Volume POC (Daily)", "highest-volume price", pivots.daily_poc],
              ] as const
            ).map(([label, hint, value]) => (
              <tr key={label}>
                <td style={{ padding: "2px 0" }}>
                  {label}
                  <div className="muted" style={{ fontSize: 11 }}>
                    {hint}
                  </div>
                </td>
                <td className="mono" style={{ textAlign: "right" }}>
                  {fmtPrice(value)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* ---- Morning report ---- */}
      <div className="card">
        <div className="card-title">Morning Report</div>
        <button
          className="btn primary"
          onClick={onGenerateReport}
          disabled={reportLoading}
        >
          {reportLoading ? "Generating…" : "Generate Morning Report"}
        </button>
        {reportError && (
          <p className="muted" style={{ marginTop: 8, fontSize: 12 }}>
            {reportError}
          </p>
        )}
        {report && (
          <div className="stack" style={{ marginTop: 10, gap: 6 }}>
            <button
              className="btn primary"
              onClick={() => setReportOpen(true)}
            >
              Open Report
            </button>
            <div className="muted" style={{ fontSize: 12 }}>
              {report.provider_used} · generated{" "}
              {fmtTimestamp(report.payload.generated_at)}
            </div>
          </div>
        )}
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
    </div>
  );
}