"use client";

/**
 * Multi-pane TradingView Lightweight Charts v5 chart for a single symbol:
 *  - Pane 0: candles (StockCharts hollow/solid style) + EMA/SMA overlays +
 *    VolumeProfilePrimitive + Zhongshu / Watchpoint / Weekly-Zhongshu
 *    (周中枢) reference price lines.
 *  - Panes 1-6: synchronized indicator sub-panes (PMO, MACD, RSI, CCI,
 *    Slow Stochastic, StochRSI) created via the native v5 `paneIndex` API.
 */

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
} from "react";
import {
  CandlestickSeries,
  ColorType,
  createChart,
  HistogramSeries,
  LineSeries,
  LineStyle,
  type IChartApi,
  type IPriceLine,
  type ISeriesApi,
  type LineWidth,
  type Time,
} from "lightweight-charts";
import type {
  ChanTimeframeAnalysis,
  IndicatorPoint,
  OhlcvBar,
  PivotLevels,
  Timeframe,
} from "@/lib/api";
import { VolumeProfilePrimitive } from "@/lib/volumeProfilePrimitive";
import { ThresholdFillPrimitive } from "@/lib/thresholdFillPrimitive";
import {
  ChanOverlayPrimitive,
  type ChanOverlayOptions,
} from "@/lib/chanOverlayPrimitive";

interface MultiPaneChartProps {
  symbol: string;
  timeframe: Timeframe;
  bars: OhlcvBar[];
  series: IndicatorPoint[];
  chan: ChanTimeframeAnalysis | null;
  /** Weekly analysis, used for the optional Weekly Zhongshu box on Daily. */
  weeklyChan?: ChanTimeframeAnalysis | null;
  pivots: PivotLevels | null;
  height?: number;
}

type NumericIndicatorKey = Exclude<keyof IndicatorPoint, "time">;

interface ChartRefs {
  chart: IChartApi;
  candle: ISeriesApi<"Candlestick">;
  ema21: ISeriesApi<"Line">;
  sma50: ISeriesApi<"Line">;
  sma120: ISeriesApi<"Line">;
  sma200: ISeriesApi<"Line">;
  pmo: ISeriesApi<"Line">;
  pmoSignal: ISeriesApi<"Line">;
  macdHist: ISeriesApi<"Histogram">;
  macd: ISeriesApi<"Line">;
  macdSignal: ISeriesApi<"Line">;
  rsi: ISeriesApi<"Line">;
  cci: ISeriesApi<"Line">;
  stochK: ISeriesApi<"Line">;
  stochD: ISeriesApi<"Line">;
  stochRsi: ISeriesApi<"Line">;
  vp: VolumeProfilePrimitive;
  chanOverlay: ChanOverlayPrimitive;
  rsiFill: ThresholdFillPrimitive;
  cciFill: ThresholdFillPrimitive;
  stochFill: ThresholdFillPrimitive;
  stochRsiFill: ThresholdFillPrimitive;
}

function toChartTime(value: string | number): Time {
  return value as unknown as Time;
}

function extractLineData(
  points: IndicatorPoint[],
  key: NumericIndicatorKey,
): { time: Time; value: number }[] {
  const out: { time: Time; value: number }[] = [];
  for (const p of points) {
    const v = p[key];
    if (v == null || !Number.isFinite(v)) continue;
    out.push({ time: toChartTime(p.time), value: v });
  }
  return out;
}

function lastOf(
  points: IndicatorPoint[],
  key: NumericIndicatorKey,
): number | null {
  for (let i = points.length - 1; i >= 0; i--) {
    const v = points[i][key];
    if (v != null && Number.isFinite(v)) return v;
  }
  return null;
}

function fmt(v: number | null, digits = 2): string {
  return v == null ? "—" : v.toFixed(digits);
}

/**
 * Normalize a chart crosshair `Time` into the plain `string | number` key
 * used by bars/series ("YYYY-MM-DD" or unix seconds), or null when the time
 * cannot be mapped back to a data point.
 */
function normalizeChartTime(t: Time | undefined): string | number | null {
  if (typeof t === "string" || typeof t === "number") {
    return t;
  }
  if (t && typeof t === "object" && "year" in t && "month" in t && "day" in t) {
    return `${t.year}-${String(t.month).padStart(2, "0")}-${String(t.day).padStart(2, "0")}`;
  }
  return null;
}

/** Human-readable date label for a hovered bar/series time key. */
function formatHoverTime(t: string | number): string {
  if (typeof t === "string") return t;
  const d = new Date(t * 1000);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(
    d.getUTCDate(),
  )} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`;
}

/**
 * Signed % distance of a price level from the latest close for chart
 * price-line titles, e.g. " (+4.1%)" / " (-2.1%)"; empty when the close is
 * unavailable or non-positive.
 */
function fmtDist(level: number, close: number | null): string {
  if (
    !Number.isFinite(level) ||
    close == null ||
    !Number.isFinite(close) ||
    close <= 0
  ) {
    return "";
  }
  const pct = ((level - close) / close) * 100;
  const sign = pct >= 0 ? "+" : "-";
  return ` (${sign}${Math.abs(pct).toFixed(1)}%)`;
}

// Stretch factors of the seven chart panes (Pane 0 main + six indicator panes).
const PANE_STRETCH_FACTORS = [4.5, 1, 1, 1, 1, 1, 1] as const;

/**
 * Proportional fallback for the Pane 1-6 top offsets, used before the chart
 * layout settles (pane `getHeight()` still reports 0). Reserves ~28px for the
 * bottom time axis.
 */
function fallbackPaneTops(height: number): number[] {
  const total = Math.max(100, height - 28);
  const sum = PANE_STRETCH_FACTORS.reduce((acc, f) => acc + f, 0);
  const tops: number[] = [];
  let cumulative = 0;
  for (let i = 1; i <= 6; i++) {
    cumulative += (PANE_STRETCH_FACTORS[i - 1] / sum) * total;
    tops.push(cumulative);
  }
  return tops;
}

// Compact StockCharts-style badge for the per-pane overlay labels.
const PANE_OVERLAY_STYLE: CSSProperties = {
  position: "absolute",
  left: 6,
  zIndex: 2,
  pointerEvents: "none",
  display: "inline-flex",
  alignItems: "center",
  gap: 8,
  padding: "1px 6px",
  borderRadius: 3,
  background: "rgba(255, 255, 255, 0.85)",
  color: "#0f172a",
  fontSize: 10.5,
  lineHeight: 1.2,
  whiteSpace: "nowrap",
  fontVariantNumeric: "tabular-nums",
};

const MA_LINE_OPTS = { priceLineVisible: false, lastValueVisible: false } as const;

// Compact Chan-overlay toggle buttons in the header legend strip.
const CHAN_TOGGLE_LABELS: Record<keyof ChanOverlayOptions, string> = {
  showBoxes: "Boxes",
  showStrokes: "Strokes",
  showSignals: "Signals",
};

// Compact pill-toggle style shared by the overlay toggles, the Weekly Box
// toggle, and the Legend button in the header strip.
function togglePillStyle(active: boolean): CSSProperties {
  return {
    borderWidth: 1,
    borderStyle: "solid",
    borderColor: active ? "#2563eb" : "#cbd5e1",
    background: active ? "rgba(37, 99, 235, 0.1)" : "#f8fafc",
    color: active ? "#1d4ed8" : "#64748b",
    borderRadius: 999,
    padding: "1px 10px",
    fontSize: 11,
    fontWeight: 600,
    lineHeight: 1.4,
    cursor: "pointer",
  };
}

// Signal pills for the Chan Theory legend. Colors mirror the canvas overlay
// constants in chanOverlayPrimitive.ts (BUY_COLOR / SELL_COLOR /
// EXPANSION_COLOR).
const CHAN_LEGEND_SIGNALS: {
  pill: string;
  color: string;
  label: ReactNode;
}[] = [
  {
    pill: "B1",
    color: "#15803d",
    label: <>1st Buy (一买 · bottom divergence)</>,
  },
  {
    pill: "B2",
    color: "#15803d",
    label: <>2nd Buy (二买 · higher-low pullback)</>,
  },
  {
    pill: "B3",
    color: "#15803d",
    label: <>3rd Buy (三买 · pullback holds range top)</>,
  },
  {
    pill: "S1",
    color: "#b91c1c",
    label: <>1st Sell (一卖 · top divergence)</>,
  },
  {
    pill: "S2",
    color: "#b91c1c",
    label: <>2nd Sell (二卖 · lower-high bounce)</>,
  },
  {
    pill: "S3",
    color: "#b91c1c",
    label: <>3rd Sell (三卖 · bounce fails below range)</>,
  },
  {
    pill: "Exp",
    color: "#7c3aed",
    label: <>Range Expansion (中枢扩展 · re-entered range)</>,
  },
];

// Structural overlay swatches for the Chan Theory legend. Box styles mirror
// the Zhongshu box / envelope drawing in chanOverlayPrimitive.ts; line
// styles mirror the price-line colors (Watchpoint #ea580c) and overlay
// strokes.
const CHAN_LEGEND_OVERLAYS: {
  id: string;
  kind: "box" | "line";
  style: CSSProperties;
  label: ReactNode;
}[] = [
  {
    id: "zd-zg",
    kind: "box",
    style: {
      background: "rgba(37, 99, 235, 0.14)",
      border: "1.5px solid #2563eb",
    },
    label: (
      <>
        <strong>ZD–ZG</strong> Core range (中枢 · support–resistance)
      </>
    ),
  },
  {
    id: "l2",
    kind: "box",
    style: {
      background: "rgba(124, 58, 237, 0.16)",
      border: "1.5px solid #7c3aed",
    },
    label: (
      <>
        <strong>[L2]</strong> Larger 9-swing range (九段升级)
      </>
    ),
  },
  {
    id: "dd-gg",
    kind: "box",
    style: {
      background: "rgba(147, 197, 253, 0.08)",
      border: "1px dashed rgba(37, 99, 235, 0.65)",
    },
    label: (
      <>
        <strong>DD–GG</strong> Outer extremes (波动区间)
      </>
    ),
  },
  {
    id: "strokes",
    kind: "line",
    style: { borderTop: "1.5px dashed #475569" },
    label: (
      <>
        <strong>Strokes (笔)</strong> Confirmed price swings
      </>
    ),
  },
  {
    id: "developing-stroke",
    kind: "line",
    style: { borderTop: "1.5px dotted #d97706" },
    label: (
      <>
        <strong>Developing (未完成笔)</strong> Unconfirmed live swing
      </>
    ),
  },
  {
    id: "poc",
    kind: "line",
    style: { borderTop: "1.5px dashed #7c3aed" },
    label: (
      <>
        <strong>POC</strong> Highest-volume price
      </>
    ),
  },
  {
    id: "watchpoint",
    kind: "line",
    style: { borderTop: "1.5px dashed #ea580c" },
    label: (
      <>
        <strong>Watchpoint</strong> Key breakdown support
      </>
    ),
  },
];

export default function MultiPaneChart({
  symbol,
  timeframe,
  bars,
  series,
  chan,
  weeklyChan,
  pivots,
  height = 640,
}: MultiPaneChartProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const refsRef = useRef<ChartRefs | null>(null);
  const priceLinesRef = useRef<IPriceLine[]>([]);
  // Top offsets (px, relative to the chart container) of Panes 1-6, used to
  // position the StockCharts-style overlay labels.
  const [paneTops, setPaneTops] = useState<number[]>(() =>
    fallbackPaneTops(height),
  );
  // Time key ("YYYY-MM-DD" or unix seconds) of the bar under the crosshair,
  // or null when the cursor is off the chart. The ref mirrors the state so
  // the crosshair listener only re-renders when the time actually changes.
  const [hoveredTime, setHoveredTime] = useState<string | number | null>(null);
  const hoveredTimeRef = useRef<string | number | null>(null);

  // Reset the hover readout whenever the symbol or timeframe switches.
  useEffect(() => {
    hoveredTimeRef.current = null;
    setHoveredTime(null);
  }, [symbol, timeframe]);

  const syncPaneTops = useCallback(() => {
    const chart = refsRef.current?.chart;
    if (!chart) return;
    const panes = chart.panes();

    // The top of Pane i (1..6) is the sum of the heights of Panes 0..i-1,
    // plus one 1px pane separator per boundary above it.
    let usable = panes.length >= 7;
    const heights: number[] = [];
    for (let j = 0; j < 6 && usable; j++) {
      const h = panes[j]?.getHeight?.() ?? 0;
      if (!Number.isFinite(h) || h <= 0) usable = false;
      else heights.push(h);
    }

    let next: number[];
    if (usable) {
      next = [];
      let cumulative = 0;
      for (let j = 0; j < 6; j++) {
        cumulative += heights[j] + 1; // +1px separator above Pane j+1
        next.push(cumulative);
      }
    } else {
      next = fallbackPaneTops(height);
    }

    setPaneTops((prev) =>
      prev.length === next.length &&
      prev.every((v, idx) => Math.abs(v - next[idx]) < 0.5)
        ? prev
        : next,
    );
  }, [height]);

  // ---------- chart creation (mount once) ----------
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const chart = createChart(el, {
      width: el.clientWidth || 800,
      height,
      layout: {
        background: { type: ColorType.Solid, color: "#ffffff" },
        textColor: "#334155",
        fontSize: 11,
      },
      grid: {
        vertLines: { color: "#f1f5f9" },
        horzLines: { color: "#f1f5f9" },
      },
      rightPriceScale: {
        borderColor: "#cbd5e1",
        scaleMargins: { top: 0.08, bottom: 0.08 },
      },
      timeScale: {
        borderColor: "#cbd5e1",
        timeVisible: timeframe === "1Hour",
        rightOffset: 4,
        barSpacing: 8,
      },
      crosshair: {
        vertLine: { color: "#94a3b8", width: 1, style: LineStyle.Dashed },
        horzLine: { color: "#94a3b8", width: 1, style: LineStyle.Dashed },
      },
      handleScale: { axisPressedMouseMove: { time: true, price: false } },
    });

    // --- Pane 0: candles + moving averages ---
    const candle = chart.addSeries(
      CandlestickSeries,
      {
        upColor: "#ffffff",
        borderUpColor: "#111827",
        wickUpColor: "#111827",
        downColor: "#b91c1c",
        borderDownColor: "#b91c1c",
        wickDownColor: "#b91c1c",
        borderVisible: true,
        priceLineVisible: false,
      },
      0,
    );

    const ema21 = chart.addSeries(
      LineSeries,
      { color: "#c026d3", lineWidth: 1, ...MA_LINE_OPTS },
      0,
    );
    const sma50 = chart.addSeries(
      LineSeries,
      { color: "#2563eb", lineWidth: 1, ...MA_LINE_OPTS },
      0,
    );
    const sma120 = chart.addSeries(
      LineSeries,
      { color: "#15803d", lineWidth: 1, ...MA_LINE_OPTS },
      0,
    );
    const sma200 = chart.addSeries(
      LineSeries,
      { color: "#d97706", lineWidth: 1, ...MA_LINE_OPTS },
      0,
    );

    // Volume profile attached to the candlestick series.
    const vp = new VolumeProfilePrimitive(24);
    candle.attachPrimitive(vp);

    // Chan Theory overlay (Zhongshu boxes, strokes, B/S signals) on Pane 0.
    const chanOverlay = new ChanOverlayPrimitive();
    candle.attachPrimitive(chanOverlay);

    // --- Pane 1: PMO(35,20,10) ---
    const pmo = chart.addSeries(
      LineSeries,
      { color: "#0f172a", lineWidth: 1, ...MA_LINE_OPTS },
      1,
    );
    const pmoSignal = chart.addSeries(
      LineSeries,
      { color: "#b91c1c", lineWidth: 1, ...MA_LINE_OPTS },
      1,
    );

    // --- Pane 2: MACD(12,26,9) ---
    const macdHist = chart.addSeries(
      HistogramSeries,
      {
        color: "#0d9488", // teal default; per-bar slate override set with data
        priceLineVisible: false,
        lastValueVisible: false,
      },
      2,
    );
    const macd = chart.addSeries(
      LineSeries,
      { color: "#2563eb", lineWidth: 1, ...MA_LINE_OPTS },
      2,
    );
    const macdSignal = chart.addSeries(
      LineSeries,
      { color: "#d97706", lineWidth: 1, ...MA_LINE_OPTS },
      2,
    );

    // --- Pane 3: RSI(14) with 30/70 references ---
    const rsi = chart.addSeries(
      LineSeries,
      { color: "#334155", lineWidth: 1, ...MA_LINE_OPTS },
      3,
    );
    rsi.createPriceLine({
      price: 70,
      color: "#94a3b8",
      lineWidth: 1,
      lineStyle: LineStyle.Dashed,
      title: "70",
    });
    rsi.createPriceLine({
      price: 30,
      color: "#94a3b8",
      lineWidth: 1,
      lineStyle: LineStyle.Dashed,
      title: "30",
    });

    // --- Pane 4: CCI(20) with -100/+100 references ---
    const cci = chart.addSeries(
      LineSeries,
      { color: "#334155", lineWidth: 1, ...MA_LINE_OPTS },
      4,
    );
    cci.createPriceLine({
      price: 100,
      color: "#94a3b8",
      lineWidth: 1,
      lineStyle: LineStyle.Dashed,
      title: "+100",
    });
    cci.createPriceLine({
      price: -100,
      color: "#94a3b8",
      lineWidth: 1,
      lineStyle: LineStyle.Dashed,
      title: "-100",
    });

    // --- Pane 5: Slow Stochastic(14,3) ---
    const stochK = chart.addSeries(
      LineSeries,
      { color: "#2563eb", lineWidth: 1, ...MA_LINE_OPTS },
      5,
    );
    const stochD = chart.addSeries(
      LineSeries,
      { color: "#d97706", lineWidth: 1, ...MA_LINE_OPTS },
      5,
    );
    stochK.createPriceLine({
      price: 80,
      color: "#94a3b8",
      lineWidth: 1,
      lineStyle: LineStyle.Dashed,
      title: "80",
    });
    stochK.createPriceLine({
      price: 20,
      color: "#94a3b8",
      lineWidth: 1,
      lineStyle: LineStyle.Dashed,
      title: "20",
    });

    // --- Pane 6: StochRSI(14) with 0.2/0.8 references ---
    const stochRsi = chart.addSeries(
      LineSeries,
      { color: "#334155", lineWidth: 1, ...MA_LINE_OPTS },
      6,
    );
    stochRsi.createPriceLine({
      price: 0.8,
      color: "#94a3b8",
      lineWidth: 1,
      lineStyle: LineStyle.Dashed,
      title: "0.8",
    });
    stochRsi.createPriceLine({
      price: 0.2,
      color: "#94a3b8",
      lineWidth: 1,
      lineStyle: LineStyle.Dashed,
      title: "0.2",
    });

    // StockCharts-style overbought/oversold threshold fills on the
    // oscillator panes (RSI, CCI, Slow Stoch %K, StochRSI).
    const rsiFill = new ThresholdFillPrimitive({ upper: 70, lower: 30 });
    rsi.attachPrimitive(rsiFill);
    const cciFill = new ThresholdFillPrimitive({ upper: 100, lower: -100 });
    cci.attachPrimitive(cciFill);
    const stochFill = new ThresholdFillPrimitive({ upper: 80, lower: 20 });
    stochK.attachPrimitive(stochFill);
    const stochRsiFill = new ThresholdFillPrimitive({ upper: 0.8, lower: 0.2 });
    stochRsi.attachPrimitive(stochRsiFill);

    // Give the main pane most of the vertical space; sub-panes share the rest.
    const panes = chart.panes();
    panes[0]?.setStretchFactor(4.5);
    for (let i = 1; i < panes.length; i++) {
      panes[i]?.setStretchFactor(1);
    }

    // Keep the volume profile synced with the visible logical range.
    chart.timeScale().subscribeVisibleLogicalRangeChange((range) => {
      if (range) vp.setVisibleRange(range.from, range.to);
    });

    // Dynamic crosshair hover readouts: publish the hovered bar's time key so
    // the Pane 0 header strip and Panes 1-6 overlay labels follow the cursor.
    const onCrosshairMove = (param: { point?: { x: number; y: number }; time?: Time }) => {
      let next: string | number | null;
      if (
        !param.point ||
        param.point.x < 0 ||
        param.point.y < 0 ||
        param.time === undefined
      ) {
        next = null;
      } else {
        next = normalizeChartTime(param.time);
      }
      if (next !== hoveredTimeRef.current) {
        hoveredTimeRef.current = next;
        setHoveredTime(next);
      }
    };
    chart.subscribeCrosshairMove(onCrosshairMove);

    refsRef.current = {
      chart,
      candle,
      ema21,
      sma50,
      sma120,
      sma200,
      pmo,
      pmoSignal,
      macdHist,
      macd,
      macdSignal,
      rsi,
      cci,
      stochK,
      stochD,
      stochRsi,
      vp,
      chanOverlay,
      rsiFill,
      cciFill,
      stochFill,
      stochRsiFill,
    };

    const observer = new ResizeObserver((entries) => {
      const width = entries[0]?.contentRect.width;
      if (width && refsRef.current) {
        refsRef.current.chart.applyOptions({
          width: Math.max(200, Math.floor(width)),
        });
      }
      syncPaneTops();
    });
    observer.observe(el);

    // Measure pane tops once the first layout has settled.
    const rafId = requestAnimationFrame(() => syncPaneTops());

    return () => {
      cancelAnimationFrame(rafId);
      observer.disconnect();
      chart.unsubscribeCrosshairMove(onCrosshairMove);
      priceLinesRef.current = [];
      refsRef.current = null;
      chart.remove();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // ---------- height updates ----------
  useEffect(() => {
    refsRef.current?.chart.applyOptions({ height });
    const rafId = requestAnimationFrame(() => syncPaneTops());
    return () => cancelAnimationFrame(rafId);
  }, [height, syncPaneTops]);

  // ---------- candle + volume profile data ----------
  useEffect(() => {
    const refs = refsRef.current;
    if (!refs) return;

    const candleData: {
      time: Time;
      open: number;
      high: number;
      low: number;
      close: number;
    }[] = [];
    for (const b of bars) {
      if (
        b.open == null ||
        b.high == null ||
        b.low == null ||
        b.close == null
      ) {
        continue;
      }
      candleData.push({
        time: toChartTime(b.time),
        open: b.open,
        high: b.high,
        low: b.low,
        close: b.close,
      });
    }

    refs.candle.setData(candleData);
    refs.vp.setData(bars.filter((b) => b.volume != null && b.volume > 0));

    refs.chart.timeScale().fitContent();
    const range = refs.chart.timeScale().getVisibleLogicalRange();
    if (range) {
      refs.vp.setVisibleRange(range.from, range.to);
    }
  }, [bars]);

  // ---------- Chan overlay data ----------
  useEffect(() => {
    refsRef.current?.chanOverlay.setData(bars, chan);
  }, [bars, chan]);

  // ---------- Chan overlay option toggles ----------
  const [showLegend, setShowLegend] = useState(true);
  // Weekly Zhongshu (周中枢) reference lines drawn on the Daily chart.
  const [showWeeklyBox, setShowWeeklyBox] = useState(true);
  const [chanToggles, setChanToggles] = useState<ChanOverlayOptions>({
    showBoxes: true,
    showStrokes: true,
    showSignals: true,
  });

  const toggleChanOverlay = useCallback((key: keyof ChanOverlayOptions) => {
    setChanToggles((prev) => ({ ...prev, [key]: !prev[key] }));
  }, []);

  useEffect(() => {
    refsRef.current?.chanOverlay.setOptions(chanToggles);
  }, [chanToggles]);

  // ---------- indicator line data ----------
  useEffect(() => {
    const refs = refsRef.current;
    if (!refs) return;

    refs.ema21.setData(extractLineData(series, "ema_21"));
    refs.sma50.setData(extractLineData(series, "sma_50"));
    refs.sma120.setData(extractLineData(series, "sma_120"));
    refs.sma200.setData(extractLineData(series, "sma_200"));

    refs.pmo.setData(extractLineData(series, "pmo"));
    refs.pmoSignal.setData(extractLineData(series, "pmo_signal"));

    const histData: { time: Time; value: number; color: string }[] = [];
    for (const p of series) {
      const v = p.macd_hist;
      if (v == null || !Number.isFinite(v)) continue;
      histData.push({
        time: toChartTime(p.time),
        value: v,
        color: v >= 0 ? "#0d9488" : "#64748b",
      });
    }
    refs.macdHist.setData(histData);
    refs.macd.setData(extractLineData(series, "macd"));
    refs.macdSignal.setData(extractLineData(series, "macd_signal"));

    const rsiData = extractLineData(series, "rsi_14");
    refs.rsi.setData(rsiData);
    refs.rsiFill.setData(rsiData);

    const cciData = extractLineData(series, "cci_20");
    refs.cci.setData(cciData);
    refs.cciFill.setData(cciData);

    const stochKData = extractLineData(series, "slow_stoch_k");
    refs.stochK.setData(stochKData);
    refs.stochFill.setData(stochKData);
    refs.stochD.setData(extractLineData(series, "slow_stoch_d"));

    const stochRsiData = extractLineData(series, "stoch_rsi_14");
    refs.stochRsi.setData(stochRsiData);
    refs.stochRsiFill.setData(stochRsiData);
  }, [series]);

  // ---------- Zhongshu & Watchpoint price lines ----------
  useEffect(() => {
    const refs = refsRef.current;
    if (!refs) return;

    for (const line of priceLinesRef.current) {
      refs.candle.removePriceLine(line);
    }
    priceLinesRef.current = [];

    const add = (
      price: number,
      color: string,
      lineStyle: LineStyle,
      title: string,
      lineWidth: LineWidth = 1,
    ) => {
      if (!Number.isFinite(price)) return;
      priceLinesRef.current.push(
        refs.candle.createPriceLine({
          price,
          color,
          lineWidth,
          lineStyle,
          axisLabelVisible: true,
          title,
        }),
      );
    };

    const lastBar = bars.length > 0 ? bars[bars.length - 1] : null;
    const lastClose =
      lastBar != null && lastBar.close != null && Number.isFinite(lastBar.close)
        ? lastBar.close
        : null;

    const zs = chan?.active_zhongshu ?? null;
    if (zs) {
      add(
        zs.zg,
        "#2563eb",
        LineStyle.Dashed,
        `Resistance ZG${fmtDist(zs.zg, lastClose)}`,
      );
      add(
        zs.zd,
        "#2563eb",
        LineStyle.Dashed,
        `Support ZD${fmtDist(zs.zd, lastClose)}`,
      );
      if (Math.abs(zs.gg - zs.zg) > 1e-9) {
        add(
          zs.gg,
          "#93c5fd",
          LineStyle.Dotted,
          `Outer High GG${fmtDist(zs.gg, lastClose)}`,
        );
      }
      if (Math.abs(zs.dd - zs.zd) > 1e-9) {
        add(
          zs.dd,
          "#93c5fd",
          LineStyle.Dotted,
          `Outer Low DD${fmtDist(zs.dd, lastClose)}`,
        );
      }
    }

    if (pivots?.breakdown_level != null) {
      add(
        pivots.breakdown_level,
        "#ea580c",
        LineStyle.Dashed,
        `Watchpoint${fmtDist(pivots.breakdown_level, lastClose)}`,
      );
    }

    // Active Weekly Zhongshu (周中枢) reference lines on the Daily chart.
    const wzs =
      timeframe === "1Day" && showWeeklyBox
        ? weeklyChan?.active_zhongshu ?? null
        : null;
    if (wzs) {
      add(
        wzs.zg,
        "#6366f1",
        LineStyle.LargeDashed,
        `Weekly ZG (周中枢上沿)${fmtDist(wzs.zg, lastClose)}`,
        2,
      );
      add(
        wzs.zd,
        "#6366f1",
        LineStyle.LargeDashed,
        `Weekly ZD (周中枢下沿)${fmtDist(wzs.zd, lastClose)}`,
        2,
      );
    }
  }, [chan, pivots, weeklyChan, timeframe, bars, showWeeklyBox]);

  // ---------- hover lookup maps ----------
  const barByTime = useMemo(
    () => new Map(bars.map((b) => [b.time, b])),
    [bars],
  );
  const seriesByTime = useMemo(
    () => new Map(series.map((p) => [p.time, p])),
    [series],
  );

  // ---------- legend strip ----------
  const legend = useMemo(() => {
    const lastBar = bars.length > 0 ? bars[bars.length - 1] : null;
    const activeBar =
      hoveredTime != null ? barByTime.get(hoveredTime) ?? null : null;
    const activePoint =
      hoveredTime != null ? seriesByTime.get(hoveredTime) ?? null : null;

    // Hovered-bar value when the crosshair is over a bar, latest-bar value
    // otherwise.
    const pickVal = (key: NumericIndicatorKey): number | null => {
      if (hoveredTime != null) return activePoint?.[key] ?? null;
      return lastOf(series, key);
    };

    const bar = activeBar ?? lastBar;

    return {
      dateLabel: hoveredTime != null ? formatHoverTime(hoveredTime) : null,
      open: fmt(bar?.open ?? null),
      high: fmt(bar?.high ?? null),
      low: fmt(bar?.low ?? null),
      close: fmt(bar?.close ?? null),
      ema21: fmt(pickVal("ema_21")),
      sma50: fmt(pickVal("sma_50")),
      sma120: fmt(pickVal("sma_120")),
      sma200: fmt(pickVal("sma_200")),
    };
  }, [bars, series, hoveredTime, barByTime, seriesByTime]);

  // ---------- per-pane overlay labels (Panes 1-6) ----------
  const paneLabels = useMemo(() => {
    const activePoint =
      hoveredTime != null ? seriesByTime.get(hoveredTime) ?? null : null;
    const pickVal = (key: NumericIndicatorKey): number | null => {
      if (hoveredTime != null) return activePoint?.[key] ?? null;
      return lastOf(series, key);
    };

    const macdHistNum = pickVal("macd_hist");
    return [
      {
        title: "PMO(35,20,10)",
        values: [
          { color: "#0f172a", text: fmt(pickVal("pmo")) },
          {
            color: "#b91c1c",
            text: `Signal ${fmt(pickVal("pmo_signal"))}`,
          },
        ],
      },
      {
        title: "MACD(12,26,9)",
        values: [
          { color: "#2563eb", text: fmt(pickVal("macd")) },
          {
            color: "#d97706",
            text: `Signal ${fmt(pickVal("macd_signal"))}`,
          },
          {
            color:
              macdHistNum != null && macdHistNum >= 0
                ? "#0d9488"
                : "#64748b",
            text: `Hist ${fmt(macdHistNum)}`,
          },
        ],
      },
      {
        title: "RSI(14)",
        values: [{ color: "#334155", text: fmt(pickVal("rsi_14")) }],
      },
      {
        title: "CCI(20)",
        values: [{ color: "#334155", text: fmt(pickVal("cci_20")) }],
      },
      {
        title: "Slow Stoch(14,3)",
        values: [
          {
            color: "#2563eb",
            text: `%K ${fmt(pickVal("slow_stoch_k"))}`,
          },
          {
            color: "#d97706",
            text: `%D ${fmt(pickVal("slow_stoch_d"))}`,
          },
        ],
      },
      {
        title: "StochRSI(14)",
        values: [
          { color: "#334155", text: fmt(pickVal("stoch_rsi_14")) },
        ],
      },
    ];
  }, [series, hoveredTime, seriesByTime]);

  const tfLabel =
    timeframe === "1Week" ? "W" : timeframe === "1Day" ? "D" : "1H";

  return (
    <div>
      <div
        className="row"
        style={{
          fontSize: 12,
          gap: 12,
          padding: "4px 2px 8px",
          flexWrap: "wrap",
        }}
      >
        <strong style={{ fontSize: 14 }}>{symbol}</strong>
        <span className="badge neutral">{tfLabel}</span>
        {legend.dateLabel != null ? (
          <span
            className="badge neutral mono"
            style={{ fontVariantNumeric: "tabular-nums" }}
          >
            {legend.dateLabel} · O {legend.open} H {legend.high} L {legend.low}{" "}
            C {legend.close}
          </span>
        ) : (
          <span className="mono">Close {legend.close}</span>
        )}
        <span className="mono" style={{ color: "#c026d3" }}>
          EMA21 {legend.ema21}
        </span>
        <span className="mono" style={{ color: "#2563eb" }}>
          SMA50 {legend.sma50}
        </span>
        <span className="mono" style={{ color: "#15803d" }}>
          SMA120 {legend.sma120}
        </span>
        <span className="mono" style={{ color: "#d97706" }}>
          SMA200 {legend.sma200}
        </span>
        {(Object.keys(CHAN_TOGGLE_LABELS) as (keyof ChanOverlayOptions)[]).map(
          (key) => (
            <button
              key={key}
              type="button"
              aria-pressed={chanToggles[key]}
              onClick={() => toggleChanOverlay(key)}
              style={togglePillStyle(chanToggles[key])}
            >
              {CHAN_TOGGLE_LABELS[key]}
            </button>
          ),
        )}
        {timeframe === "1Day" && weeklyChan?.active_zhongshu && (
          <button
            type="button"
            aria-pressed={showWeeklyBox}
            onClick={() => setShowWeeklyBox((v) => !v)}
            style={togglePillStyle(showWeeklyBox)}
          >
            Weekly Box
          </button>
        )}
        <button
          type="button"
          aria-pressed={showLegend}
          onClick={() => setShowLegend((v) => !v)}
          style={togglePillStyle(showLegend)}
        >
          Legend
        </button>
      </div>
      <div style={{ position: "relative" }}>
        <div
          ref={containerRef}
          style={{ width: "100%", height, border: "1px solid #e2e8f0", borderRadius: 6 }}
        />
        {paneLabels.map((pane, i) => (
          <div
            key={pane.title}
            style={{ ...PANE_OVERLAY_STYLE, top: (paneTops[i] ?? 0) + 3 }}
          >
            <strong>{pane.title}</strong>
            {pane.values.map((v, j) => (
              <span key={j} className="mono" style={{ color: v.color }}>
                {v.text}
              </span>
            ))}
          </div>
        ))}
      </div>
      {showLegend && (
        <div
          style={{
            marginTop: 8,
            padding: "8px 10px",
            background: "#f8fafc",
            border: "1px solid #e2e8f0",
            borderRadius: 6,
            fontSize: 11,
            lineHeight: 1.4,
            display: "flex",
            flexDirection: "column",
            gap: 6,
          }}
        >
          <div style={{ display: "flex", flexWrap: "wrap", gap: "6px 12px" }}>
            {CHAN_LEGEND_SIGNALS.map((item) => (
              <span
                key={item.pill}
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 5,
                }}
              >
                <span
                  style={{
                    background: item.color,
                    color: "#ffffff",
                    fontWeight: 700,
                    padding: "1px 5px",
                    borderRadius: 3,
                    fontSize: 10,
                    lineHeight: 1.4,
                    whiteSpace: "nowrap",
                  }}
                >
                  {item.pill}
                </span>
                <span>{item.label}</span>
              </span>
            ))}
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: "6px 14px" }}>
            {CHAN_LEGEND_OVERLAYS.map((item) => (
              <span
                key={item.id}
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 5,
                }}
              >
                {item.kind === "box" ? (
                  <span
                    style={{
                      width: 12,
                      height: 10,
                      flexShrink: 0,
                      ...item.style,
                    }}
                  />
                ) : (
                  <span style={{ width: 14, flexShrink: 0, ...item.style }} />
                )}
                <span>{item.label}</span>
              </span>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}