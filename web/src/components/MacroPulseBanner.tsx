"use client";

/**
 * Compact live SPY market-regime banner for `/`, mounted right below the top
 * workspace bar. Fetches the PUBLIC `fetchChanStructure("SPY")` once on mount
 * and renders one quiet Apple HIG row: regime badge, price, Weekly ZD/ZG
 * range, Watchpoint distance, and a subtle link to the /playbook planner.
 *
 * Fails silently (renders null) when the backend is offline so the dashboard
 * never gains error noise from this auxiliary strip. No personal data exists
 * anywhere in this component — SPY market data only.
 */

import { useEffect, useState } from "react";
import Link from "next/link";
import { fetchChanStructure, type TickerAnalysis } from "@/lib/api";

const REGIME_BADGE: Record<string, { label: string; className: string }> = {
  weekly_uptrend: { label: "Weekly Uptrend", className: "badge up" },
  weekly_zhongshu_chop: {
    label: "Weekly Consolidation (盘整)",
    className: "badge neutral",
  },
  weekly_downtrend: { label: "Weekly Downtrend", className: "badge down" },
};

function fmtPrice(v: number | null | undefined): string {
  return v == null || !Number.isFinite(v) ? "—" : `$${v.toFixed(2)}`;
}

/** Signed distance of `close` vs `level`, e.g. "+1.5% above Watchpoint". */
function fmtDistanceLabel(
  close: number,
  level: number,
  label: string,
): string | null {
  if (!Number.isFinite(level) || level <= 0 || !Number.isFinite(close)) {
    return null;
  }
  const pct = ((close - level) / level) * 100;
  const side = pct >= 0 ? "above" : "below";
  return `${pct >= 0 ? "+" : ""}${pct.toFixed(1)}% ${side} ${label}`;
}

export default function MacroPulseBanner() {
  const [analysis, setAnalysis] = useState<TickerAnalysis | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const res = await fetchChanStructure("SPY");
        if (!cancelled) setAnalysis(res);
      } catch {
        // Offline / backend down: fail silently, render nothing.
        if (!cancelled) setFailed(true);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  if (failed) return null;

  if (!analysis) {
    // Quiet placeholder while the public SPY fetch is in flight.
    return (
      <div
        className="card"
        style={{
          padding: "10px 14px",
          display: "flex",
          alignItems: "center",
          flexWrap: "wrap",
          gap: "8px 14px",
        }}
      >
        <span
          className="muted"
          style={{
            fontSize: 10.5,
            fontWeight: 600,
            textTransform: "uppercase",
            letterSpacing: "0.06em",
          }}
        >
          Macro Pulse
        </span>
        <span className="muted" style={{ fontSize: 12.5 }}>
          Loading SPY regime…
        </span>
      </div>
    );
  }

  const badge =
    REGIME_BADGE[analysis.directive.macro_regime] ?? {
      label: analysis.directive.macro_regime,
      className: "badge neutral",
    };
  const close = analysis.daily_indicators.close;
  const zd = analysis.pivots.weekly_zd;
  const zg = analysis.pivots.weekly_zg;

  // Watchpoint = breakdown level when distinct from Weekly ZD, else ZD itself.
  const watchLevel =
    analysis.pivots.breakdown_level != null && zd != null
      ? Math.abs(analysis.pivots.breakdown_level - zd) / Math.max(zd, 1) >
        0.001
        ? analysis.pivots.breakdown_level
        : zd
      : (analysis.pivots.breakdown_level ?? zd);
  const watchDistance =
    watchLevel != null && Number.isFinite(close)
      ? fmtDistanceLabel(close, watchLevel, "Watchpoint")
      : null;

  return (
    <div
      className="card"
      style={{
        padding: "10px 14px",
        display: "flex",
        alignItems: "center",
        flexWrap: "wrap",
        gap: "8px 14px",
      }}
    >
      <span
        className="muted"
        style={{
          fontSize: 10.5,
          fontWeight: 600,
          textTransform: "uppercase",
          letterSpacing: "0.06em",
          whiteSpace: "nowrap",
        }}
      >
        Macro Pulse
      </span>

      <span className="row" style={{ gap: 6, flexWrap: "nowrap" }}>
        <span className="mono" style={{ fontWeight: 700 }}>
          SPY
        </span>
        <span className="mono">{fmtPrice(close)}</span>
      </span>

      <span className={badge.className}>{badge.label}</span>

      <span
        className="mono muted"
        style={{ fontSize: 12, whiteSpace: "nowrap" }}
      >
        {`ZD ${fmtPrice(zd)} · ZG ${fmtPrice(zg)}`}
        {watchDistance ? ` · ${watchDistance}` : ""}
      </span>

      <Link
        href="/playbook"
        className="muted"
        style={{
          marginLeft: "auto",
          fontSize: 12.5,
          whiteSpace: "nowrap",
          color: "var(--fg-2)",
        }}
      >
        Portfolio Planner →
      </Link>
    </div>
  );
}