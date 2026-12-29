"use client";

/**
 * Deterministic Chan Theory & Portfolio synthesis sidebar for the active
 * symbol: Action Radar, allocations, Zhongshu summaries, interval nesting,
 * pivot levels, plus a Morning Report generator with Markdown preview.
 */

import { useState } from "react";
import {
  generateMorningReport,
  type ReportResponse,
  type TickerAnalysis,
  type Zhongshu,
} from "@/lib/api";

interface AnalysisSidebarProps {
  analysis: TickerAnalysis | null;
}

const RADAR_BADGE: Record<string, string> = {
  "Actionable Signal": "badge up",
  "Watchpoint Test": "badge",
  "No Signal": "badge neutral",
};

const REGIME_LABEL: Record<string, string> = {
  weekly_uptrend: "Weekly Uptrend",
  weekly_zhongshu_chop: "Weekly Consolidation (盘整)",
  weekly_downtrend: "Weekly Downtrend (Defensive)",
};

function fmtPrice(v: number | null | undefined): string {
  return v == null || !Number.isFinite(v) ? "—" : v.toFixed(2);
}

function ZhongshuRow({ label, zs }: { label: string; zs: Zhongshu | null }) {
  if (!zs) {
    return (
      <div className="row" style={{ fontSize: 12 }}>
        <strong>{label}:</strong>
        <span className="muted">no active range</span>
      </div>
    );
  }
  return (
    <div className="row" style={{ fontSize: 12, gap: 6 }}>
      <strong>{label}:</strong>
      <span className="mono">
        Support {zs.zd.toFixed(2)} – Resistance {zs.zg.toFixed(2)}
      </span>
      <span className="muted mono">ZD–ZG</span>
      <span className="muted mono">
        Outer {zs.dd.toFixed(2)}–{zs.gg.toFixed(2)}
      </span>
      <span className="badge neutral">
        {zs.level >= 2 ? "L2 (9-swing)" : "L1"}
      </span>
      <span className="muted">{zs.stroke_count} swings</span>
    </div>
  );
}

export default function AnalysisSidebar({ analysis }: AnalysisSidebarProps) {
  const [report, setReport] = useState<ReportResponse | null>(null);
  const [reportLoading, setReportLoading] = useState(false);
  const [reportError, setReportError] = useState<string | null>(null);
  const [reportOpen, setReportOpen] = useState(false);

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

  return (
    <div className="stack" style={{ gap: 12 }}>
      {/* ---- Action Radar & portfolio directive ---- */}
      <div className="card">
        <div className="card-title">Action Radar</div>
        <div className="row" style={{ marginBottom: 8 }}>
          <span className={RADAR_BADGE[directive.radar_status] ?? "badge neutral"}>
            {directive.radar_status}
          </span>
          <span className="badge neutral">
            {REGIME_LABEL[directive.macro_regime] ?? directive.macro_regime}
          </span>
        </div>

        <div style={{ fontSize: 12 }} className="stack">
          <div>
            <strong>Target Allocation:</strong>{" "}
            <span className="mono">
              SPY {directive.target_spy_pct} · Individual{" "}
              {directive.target_individual_pct} · SGOV {directive.target_sgov_pct}
            </span>
          </div>
          <div>
            <strong>Strategy Action:</strong> {directive.strategy_action}
          </div>
          <div>
            <strong>Account Routing:</strong> {directive.account_routing}
          </div>
        </div>

        {directive.tax_guidance.length > 0 && (
          <div style={{ marginTop: 8 }}>
            <div className="card-title" style={{ marginBottom: 4 }}>
              Tax Guidance
            </div>
            <ul style={{ fontSize: 12, paddingLeft: 18 }}>
              {directive.tax_guidance.map((tip, i) => (
                <li key={i}>{tip}</li>
              ))}
            </ul>
          </div>
        )}

        {directive.guardrail_notes.length > 0 && (
          <div style={{ marginTop: 4 }}>
            <div className="card-title" style={{ marginBottom: 4 }}>
              Guardrails
            </div>
            <ul style={{ fontSize: 12, paddingLeft: 18 }} className="muted">
              {directive.guardrail_notes.map((note, i) => (
                <li key={i}>{note}</li>
              ))}
            </ul>
          </div>
        )}
      </div>

      {/* ---- Consolidation range summaries ---- */}
      <div className="card">
        <div className="card-title">Consolidation Ranges (中枢)</div>
        <div className="stack" style={{ gap: 4 }}>
          <ZhongshuRow label="Weekly" zs={analysis.weekly_chan.active_zhongshu} />
          <ZhongshuRow label="Daily" zs={analysis.daily_chan.active_zhongshu} />
          {latestSignal ? (
            <div style={{ fontSize: 12 }}>
              <strong>Latest signal:</strong>{" "}
              <span className="badge">{latestSignal.label}</span>{" "}
              <span className="muted mono">
                @ {fmtPrice(latestSignal.price)} · {latestSignal.timestamp}
              </span>
            </div>
          ) : (
            <div style={{ fontSize: 12 }} className="muted">
              No recent signals.
            </div>
          )}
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
          <div style={{ marginTop: 10 }}>
            <button
              className="btn"
              onClick={() => setReportOpen((v) => !v)}
              style={{ fontSize: 12 }}
            >
              {reportOpen ? "▾ Hide report" : "▸ Show report"}
            </button>
            {reportOpen && (
              <pre
                className="mono"
                style={{
                  marginTop: 8,
                  fontSize: 11,
                  whiteSpace: "pre-wrap",
                  background: "#f8fafc",
                  border: "1px solid #e2e8f0",
                  borderRadius: 6,
                  padding: 10,
                  maxHeight: 420,
                  overflowY: "auto",
                }}
              >
                {report.markdown}
              </pre>
            )}
          </div>
        )}
      </div>
    </div>
  );
}