"use client";

/**
 * Standalone visual Price Range Gauge for a Chan Theory Zhongshu (中枢).
 * Renders a horizontal gauge with the outer [DD, GG] swing envelope, the
 * core [ZD, ZG] range (L1 blue / L2 purple), optional POC and watchpoint
 * ticks, and a current-price dot, plus a crisp colored position status tag.
 */

import type { Zhongshu } from "@/lib/api";

export interface PriceRangeGaugeProps {
  label: string;
  zs: Zhongshu | null;
  currentPrice: number | null;
  poc?: number | null;
  watchpoint?: number | null;
}

const GREEN = "#15803d";
const RED = "#b91c1c";
const BLUE = "#1d4ed8";
const PURPLE = "#7c3aed";
const ORANGE = "#ea580c";
const MUTED = "#64748b";

function fmt(v: number): string {
  return Number.isFinite(v) ? v.toFixed(2) : "—";
}

export default function PriceRangeGauge({
  label,
  zs,
  currentPrice,
  poc,
  watchpoint,
}: PriceRangeGaugeProps) {
  if (!zs) {
    return (
      <div className="row" style={{ fontSize: 12 }}>
        <strong>{label}:</strong> <span className="muted">no active range</span>
      </div>
    );
  }

  // --- normalize optional inputs to finite numbers or null ---
  const price =
    typeof currentPrice === "number" && Number.isFinite(currentPrice)
      ? currentPrice
      : null;
  const pocVal =
    typeof poc === "number" && Number.isFinite(poc) ? poc : null;
  const watchVal =
    typeof watchpoint === "number" && Number.isFinite(watchpoint)
      ? watchpoint
      : null;

  const isL2 = zs.upgraded || zs.level >= 2;

  // --- position status tag ---
  let posText: string;
  let posColor: string;
  if (price == null) {
    posText = "—";
    posColor = MUTED;
  } else if (price > zs.zg) {
    const pct = ((price - zs.zg) / Math.max(1e-9, zs.zg)) * 100;
    posText = `+${pct.toFixed(1)}% above resistance`;
    posColor = GREEN;
  } else if (price < zs.zd) {
    const pct = ((zs.zd - price) / Math.max(1e-9, zs.zd)) * 100;
    posText = `-${pct.toFixed(1)}% below support`;
    posColor = RED;
  } else {
    const posPct = Math.round(
      ((price - zs.zd) / Math.max(1e-9, zs.zg - zs.zd)) * 100
    );
    posText = `In range (${posPct}%)`;
    posColor = BLUE;
  }

  // --- gauge domain: all extremes + finite optional markers, padded 8% ---
  const candidates = [zs.dd, zs.zd, zs.zg, zs.gg, price, pocVal, watchVal].filter(
    (v): v is number => typeof v === "number" && Number.isFinite(v)
  );
  let minVal = Infinity;
  let maxVal = -Infinity;
  for (const v of candidates) {
    if (v < minVal) minVal = v;
    if (v > maxVal) maxVal = v;
  }
  if (!Number.isFinite(minVal) || !Number.isFinite(maxVal)) {
    minVal = 0;
    maxVal = 1;
  }
  const span = maxVal - minVal;
  const pad = span > 0 ? span * 0.08 : Math.max(1, Math.abs(maxVal) * 0.08);
  const domainMin = minVal - pad;
  const domainMax = maxVal + pad;
  const domainSpan = Math.max(1e-9, domainMax - domainMin);
  const toPct = (v: number) => ((v - domainMin) / domainSpan) * 100;

  // normalize in case bounds arrive inverted (defensive)
  const outerLo = Math.min(zs.dd, zs.gg);
  const outerHi = Math.max(zs.dd, zs.gg);
  const coreLo = Math.min(zs.zd, zs.zg);
  const coreHi = Math.max(zs.zd, zs.zg);
  const outerLeft = toPct(outerLo);
  const outerWidth = Math.max(0, toPct(outerHi) - outerLeft);
  const coreLeft = toPct(coreLo);
  const coreWidth = Math.max(0, toPct(coreHi) - coreLeft);

  const dotColor =
    price == null ? null : price > zs.zg ? GREEN : price < zs.zd ? RED : BLUE;
  const showOuter = zs.dd < zs.zd || zs.gg > zs.zg;

  return (
    <div>
      {/* ---- top status row ---- */}
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          gap: 6,
          fontSize: 12,
          marginBottom: 4,
        }}
      >
        <span className="row" style={{ gap: 6 }}>
          <strong>{label}</strong>
          <span className="badge neutral">{isL2 ? "L2 (9-swing)" : "L1"}</span>
          <span className="muted">{zs.stroke_count} swings</span>
        </span>
        <span style={{ color: posColor, fontWeight: 600, whiteSpace: "nowrap" }}>
          {posText}
        </span>
      </div>

      {/* ---- horizontal visual gauge ---- */}
      <div style={{ position: "relative", width: "100%", height: 26 }}>
        {/* base track */}
        <div
          style={{
            position: "absolute",
            left: 0,
            right: 0,
            top: "50%",
            height: 2,
            transform: "translateY(-50%)",
            background: "#e2e8f0",
          }}
        />
        {/* outer envelope [DD, GG] */}
        <div
          title={`Outer swings (DD–GG): ${fmt(zs.dd)} – ${fmt(zs.gg)}`}
          style={{
            position: "absolute",
            top: "50%",
            transform: "translateY(-50%)",
            left: `${outerLeft}%`,
            width: `${outerWidth}%`,
            height: 10,
            background: "rgba(147, 197, 253, 0.20)",
            border: "1px dashed rgba(37, 99, 235, 0.55)",
            borderRadius: 2,
          }}
        />
        {/* core range [ZD, ZG] */}
        <div
          title={`Core range (ZD–ZG): ${fmt(zs.zd)} – ${fmt(zs.zg)}`}
          style={{
            position: "absolute",
            top: "50%",
            transform: "translateY(-50%)",
            left: `${coreLeft}%`,
            width: `${coreWidth}%`,
            height: 14,
            background: isL2 ? "rgba(124, 58, 237, 0.22)" : "rgba(37, 99, 235, 0.22)",
            border: `1px solid ${isL2 ? PURPLE : "#2563eb"}`,
            borderRadius: 3,
          }}
        />
        {/* volume POC tick */}
        {pocVal != null && (
          <div
            title={`Volume POC: ${fmt(pocVal)}`}
            style={{
              position: "absolute",
              top: "50%",
              left: `${toPct(pocVal)}%`,
              transform: "translate(-50%, -50%)",
              width: 2,
              height: 18,
              background: PURPLE,
            }}
          />
        )}
        {/* watchpoint tick */}
        {watchVal != null && (
          <div
            title={`Watchpoint: ${fmt(watchVal)}`}
            style={{
              position: "absolute",
              top: "50%",
              left: `${toPct(watchVal)}%`,
              transform: "translate(-50%, -50%)",
              width: 2,
              height: 18,
              background: ORANGE,
            }}
          />
        )}
        {/* current price dot */}
        {price != null && dotColor != null && (
          <div
            title={`Current close: ${fmt(price)}`}
            style={{
              position: "absolute",
              top: "50%",
              left: `${toPct(price)}%`,
              transform: "translate(-50%, -50%)",
              width: 10,
              height: 10,
              borderRadius: "50%",
              background: dotColor,
              border: "2px solid #ffffff",
            }}
          />
        )}
      </div>

      {/* ---- bottom labels row ---- */}
      <div
        style={{
          fontSize: 11,
          display: "flex",
          justifyContent: "space-between",
          flexWrap: "wrap",
          gap: 6,
          marginTop: 2,
        }}
      >
        <span className="mono">Support {fmt(zs.zd)}</span>
        <span style={{ display: "inline-flex", gap: 6, flexWrap: "wrap" }}>
          <span className="mono">Resistance {fmt(zs.zg)}</span>
          {showOuter && (
            <span className="muted mono">
              Outer {fmt(zs.dd)}–{fmt(zs.gg)}
            </span>
          )}
        </span>
      </div>
    </div>
  );
}