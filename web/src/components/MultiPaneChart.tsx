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
import IndicatorEditPopover, {
  type EditableIndicatorKey,
} from "@/components/IndicatorEditPopover";
import {
  DEFAULT_INDICATOR_SETTINGS,
  shadingColors,
  type IndicatorSettings,
} from "@/lib/indicatorSettings";
import {
  ChanOverlayPrimitive,
  type ChanOverlayOptions,
} from "@/lib/chanOverlayPrimitive";

// ---------- light/dark chart theming (hairline workspace) ----------

/**
 * Tracks the active hairline theme: reads `data-theme` off <html> and
 * follows "chan-theme-change" events dispatched by ThemeToggle so canvas
 * charts re-theme without a reload. Initial state is always false (light) so
 * server and first client renders agree; the mount effect syncs from the
 * pre-paint theme applied in layout.tsx.
 */
function useIsDarkTheme(): boolean {
  const [isDark, setIsDark] = useState<boolean>(false);

  useEffect(() => {
    const sync = () => {
      setIsDark(document.documentElement.dataset.theme === "dark");
    };
    sync();
    window.addEventListener("chan-theme-change", sync);
    return () => window.removeEventListener("chan-theme-change", sync);
  }, []);

  return isDark;
}

/** Chart chrome + candle colors for the active theme. */
interface ChartPalette {
  chartBg: string;
  chartText: string;
  grid: string;
  scaleBorder: string;
  candleUpFill: string;
  candleUpBorder: string;
  candleDown: string;
  pmo: string;
  oscillator: string;
}

function chartPalette(dark: boolean): ChartPalette {
  return dark
    ? {
        chartBg: "#0c0d0f",
        chartText: "#a0a6ae",
        grid: "#181b21",
        scaleBorder: "#272b33",
        candleUpFill: "#0c0d0f",
        candleUpBorder: "#e2e8f0",
        candleDown: "#f87171",
        pmo: "#eceef0",
        oscillator: "#cbd5e1",
      }
    : {
        chartBg: "#ffffff",
        chartText: "#334155",
        grid: "#f1f5f9",
        scaleBorder: "#d4d4d0",
        candleUpFill: "#ffffff",
        candleUpBorder: "#111111",
        candleDown: "#b91c1c",
        pmo: "#111111",
        oscillator: "#334155",
      };
}

/**
 * Auxiliary indicator line colors (MAs, PMO signal, MACD, Stoch %K/%D, MACD
 * histogram). Dark variants brighten the same hue families for legibility on
 * the dark hairline surface.
 */
interface IndicatorColors {
  ema21: string;
  sma50: string;
  sma120: string;
  sma200: string;
  pmoSignal: string;
  macd: string;
  macdSignal: string;
  macdHistPos: string;
  macdHistNeg: string;
  stochK: string;
  stochD: string;
}

function indicatorColors(dark: boolean): IndicatorColors {
  return dark
    ? {
        ema21: "#e879f9",
        sma50: "#60a5fa",
        sma120: "#4ade80",
        sma200: "#fbbf24",
        pmoSignal: "#f87171",
        macd: "#60a5fa",
        macdSignal: "#fbbf24",
        macdHistPos: "#2dd4bf",
        macdHistNeg: "#94a3b8",
        stochK: "#60a5fa",
        stochD: "#fbbf24",
      }
    : {
        ema21: "#c026d3",
        sma50: "#2563eb",
        sma120: "#15803d",
        sma200: "#d97706",
        pmoSignal: "#b91c1c",
        macd: "#2563eb",
        macdSignal: "#d97706",
        macdHistPos: "#0d9488",
        macdHistNeg: "#64748b",
        stochK: "#2563eb",
        stochD: "#d97706",
      };
}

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
  /** True when strictly-older bars exist (or may still be backfilled). */
  hasMoreHistory?: boolean;
  /** True while an older-history page is being fetched. */
  loadingMoreHistory?: boolean;
  /** Called when the user pans to the left edge and more history is available. */
  onLoadMoreHistory?: () => void;
  /** Editable per-indicator settings (periods, thresholds, shading, MA toggles). */
  indicatorSettings?: IndicatorSettings;
  /** Called whenever the user edits any indicator's parameters or style. */
  onChangeIndicatorSettings?: (next: IndicatorSettings) => void;
}

type NumericIndicatorKey = Exclude<keyof IndicatorPoint, "time">;

interface ChartRefs {
  chart: IChartApi;
  candle: ISeriesApi<"Candlestick">;
  volume: ISeriesApi<"Histogram">;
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
  rsiUpperLine: IPriceLine;
  rsiLowerLine: IPriceLine;
  cci: ISeriesApi<"Line">;
  cciUpperLine: IPriceLine;
  cciLowerLine: IPriceLine;
  stochK: ISeriesApi<"Line">;
  stochD: ISeriesApi<"Line">;
  stochUpperLine: IPriceLine;
  stochLowerLine: IPriceLine;
  stochRsi: ISeriesApi<"Line">;
  stochRsiUpperLine: IPriceLine;
  stochRsiLowerLine: IPriceLine;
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

function fmtVolume(v: number | null): string {
  if (v == null || !Number.isFinite(v)) return "—";
  const abs = Math.abs(v);
  if (abs >= 1e9) return `${(v / 1e9).toFixed(2)}B`;
  if (abs >= 1e6) return `${(v / 1e6).toFixed(2)}M`;
  if (abs >= 1e3) return `${(v / 1e3).toFixed(1)}K`;
  return String(Math.round(v));
}

function volumeBarColors(dark: boolean): { up: string; down: string } {
  return dark
    ? { up: "rgba(48, 209, 88, 0.34)", down: "rgba(255, 69, 58, 0.34)" }
    : { up: "rgba(22, 163, 74, 0.30)", down: "rgba(220, 38, 38, 0.30)" };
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

// Compact StockCharts-style badge for the per-pane overlay labels; theme-aware
// via CSS variables so it flips with the hairline workspace.
const PANE_OVERLAY_STYLE: CSSProperties = {
  position: "absolute",
  left: 8,
  zIndex: 2,
  pointerEvents: "none",
  display: "inline-flex",
  alignItems: "center",
  gap: 8,
  padding: "2px 7px",
  borderRadius: 5,
  background: "var(--surface)",
  color: "var(--fg)",
  fontSize: 10.5,
  lineHeight: 1.25,
  whiteSpace: "nowrap",
  fontVariantNumeric: "tabular-nums",
};

const MA_LINE_OPTS = { priceLineVisible: false, lastValueVisible: false } as const;

type ChanToggleKey = "showBoxes" | "showStrokes" | "showSignals";

// Compact Chan-overlay toggle buttons in the header legend strip.
const CHAN_TOGGLE_LABELS: Record<ChanToggleKey, string> = {
  showBoxes: "Boxes",
  showStrokes: "Strokes",
  showSignals: "Signals",
};

// Refined Apple-style rounded toggle button (7px corners, longhand border props only).
function toggleStyle(active: boolean): CSSProperties {
  return {
    borderWidth: 1,
    borderStyle: "solid",
    borderColor: active ? "var(--accent)" : "var(--line)",
    background: active ? "var(--accent-soft)" : "var(--surface)",
    color: active ? "var(--accent)" : "var(--fg-2)",
    borderRadius: 7,
    padding: "3px 10px",
    fontSize: 11.5,
    fontWeight: active ? 600 : 500,
    lineHeight: 1.35,
    cursor: "pointer",
    fontFamily: "inherit",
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
    id: "dd-gg",
    kind: "box",
    style: {
      background: "rgba(59, 130, 246, 0.14)",
      border: "1.75px dashed rgba(59, 130, 246, 0.88)",
    },
    label: (
      <>
        <strong>DD–GG</strong> Full trading range (波动区间)
      </>
    ),
  },
  {
    id: "zd-zg",
    kind: "box",
    style: {
      background: "rgba(37, 99, 235, 0.08)",
      border: "1px solid rgba(59, 130, 246, 0.55)",
    },
    label: (
      <>
        <strong>ZD–ZG</strong> Core overlap seam (中枢核心)
      </>
    ),
  },
  {
    id: "l2",
    kind: "box",
    style: {
      background: "rgba(139, 92, 246, 0.15)",
      border: "1.75px dashed rgba(139, 92, 246, 0.88)",
    },
    label: (
      <>
        <strong>[L2]</strong> Larger 9-swing range (九段升级)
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
  hasMoreHistory = false,
  loadingMoreHistory = false,
  onLoadMoreHistory,
  indicatorSettings = DEFAULT_INDICATOR_SETTINGS,
  onChangeIndicatorSettings,
}: MultiPaneChartProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const refsRef = useRef<ChartRefs | null>(null);
  const priceLinesRef = useRef<IPriceLine[]>([]);
  // Light/dark theme state for the canvas chart; appliedThemeRef tracks which
  // palette the chart was last drawn with so we never re-apply (or flash).
  const isDark = useIsDarkTheme();
  const appliedThemeRef = useRef<boolean | null>(null);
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

  // Mirrors of the infinite-scroll props so the chart's (mount-once)
  // subscribeVisibleLogicalRangeChange callback always sees fresh values
  // without recreating the chart.
  const hasMoreRef = useRef(hasMoreHistory);
  const loadingMoreRef = useRef(loadingMoreHistory);
  const onLoadMoreRef = useRef(onLoadMoreHistory);
  useEffect(() => {
    hasMoreRef.current = hasMoreHistory;
    loadingMoreRef.current = loadingMoreHistory;
    onLoadMoreRef.current = onLoadMoreHistory;
  }, [hasMoreHistory, loadingMoreHistory, onLoadMoreHistory]);

  // Prepend-viewport bookkeeping: remember the last data key, candle count, and
  // first bar time so a prepend can shift the visible logical range instead of
  // snapping the camera (zero-jump infinite scroll).
  const prevKeyRef = useRef<string | null>(null);
  const prevLenRef = useRef(0);
  const prevFirstTimeRef = useRef<Time | null>(null);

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

    // Create with the palette matching the pre-paint theme already on <html>
    // so Dark mode never paints a white chart on first frame.
    const initialDark = document.documentElement.dataset.theme === "dark";
    appliedThemeRef.current = initialDark;
    const pal = chartPalette(initialDark);
    const ind = indicatorColors(initialDark);

    const chart = createChart(el, {
      width: el.clientWidth || 800,
      height,
      layout: {
        background: { type: ColorType.Solid, color: pal.chartBg },
        textColor: pal.chartText,
        fontSize: 11,
      },
      grid: {
        vertLines: { color: pal.grid },
        horzLines: { color: pal.grid },
      },
      rightPriceScale: {
        borderColor: pal.scaleBorder,
        scaleMargins: { top: 0.08, bottom: 0.08 },
      },
      timeScale: {
        borderColor: pal.scaleBorder,
        timeVisible: timeframe === "1Hour" || timeframe === "2Hour",
        rightOffset: 8,
        barSpacing: 8,
      },
      crosshair: {
        vertLine: { color: "#94a3b8", width: 1, style: LineStyle.Dashed },
        horzLine: { color: "#94a3b8", width: 1, style: LineStyle.Dashed },
      },
      handleScale: { axisPressedMouseMove: { time: true, price: false } },
    });

    // --- Pane 0: candles + volume histogram + moving averages ---
    const candle = chart.addSeries(
      CandlestickSeries,
      {
        upColor: pal.candleUpFill,
        borderUpColor: pal.candleUpBorder,
        wickUpColor: pal.candleUpBorder,
        downColor: pal.candleDown,
        borderDownColor: pal.candleDown,
        wickDownColor: pal.candleDown,
        borderVisible: true,
        priceLineVisible: false,
      },
      0,
    );
    chart.priceScale("right", 0).applyOptions({
      scaleMargins: { top: 0.08, bottom: 0.22 },
    });

    const volume = chart.addSeries(
      HistogramSeries,
      {
        priceFormat: { type: "volume" },
        priceScaleId: "volume",
        priceLineVisible: false,
        lastValueVisible: false,
      },
      0,
    );
    chart.priceScale("volume", 0).applyOptions({
      scaleMargins: { top: 0.82, bottom: 0 },
    });

    const ema21 = chart.addSeries(
      LineSeries,
      { color: ind.ema21, lineWidth: 1, ...MA_LINE_OPTS },
      0,
    );
    const sma50 = chart.addSeries(
      LineSeries,
      { color: ind.sma50, lineWidth: 1, ...MA_LINE_OPTS },
      0,
    );
    const sma120 = chart.addSeries(
      LineSeries,
      { color: ind.sma120, lineWidth: 1, ...MA_LINE_OPTS },
      0,
    );
    const sma200 = chart.addSeries(
      LineSeries,
      { color: ind.sma200, lineWidth: 1, ...MA_LINE_OPTS },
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
      { color: pal.pmo, lineWidth: 1, ...MA_LINE_OPTS },
      1,
    );
    const pmoSignal = chart.addSeries(
      LineSeries,
      { color: ind.pmoSignal, lineWidth: 1, ...MA_LINE_OPTS },
      1,
    );

    // --- Pane 2: MACD(12,26,9) ---
    const macdHist = chart.addSeries(
      HistogramSeries,
      {
        color: ind.macdHistPos, // default; per-bar sign override set with data
        priceLineVisible: false,
        lastValueVisible: false,
      },
      2,
    );
    const macd = chart.addSeries(
      LineSeries,
      { color: ind.macd, lineWidth: 1, ...MA_LINE_OPTS },
      2,
    );
    const macdSignal = chart.addSeries(
      LineSeries,
      { color: ind.macdSignal, lineWidth: 1, ...MA_LINE_OPTS },
      2,
    );

    // --- Pane 3: RSI(14) with 30/70 references ---
    const rsi = chart.addSeries(
      LineSeries,
      { color: pal.oscillator, lineWidth: 1, ...MA_LINE_OPTS },
      3,
    );
    const rsiUpperLine = rsi.createPriceLine({
      price: 70,
      color: "#94a3b8",
      lineWidth: 1,
      lineStyle: LineStyle.Dashed,
      title: "70",
    });
    const rsiLowerLine = rsi.createPriceLine({
      price: 30,
      color: "#94a3b8",
      lineWidth: 1,
      lineStyle: LineStyle.Dashed,
      title: "30",
    });

    // --- Pane 4: CCI(20) with -100/+100 references ---
    const cci = chart.addSeries(
      LineSeries,
      { color: pal.oscillator, lineWidth: 1, ...MA_LINE_OPTS },
      4,
    );
    const cciUpperLine = cci.createPriceLine({
      price: 100,
      color: "#94a3b8",
      lineWidth: 1,
      lineStyle: LineStyle.Dashed,
      title: "+100",
    });
    const cciLowerLine = cci.createPriceLine({
      price: -100,
      color: "#94a3b8",
      lineWidth: 1,
      lineStyle: LineStyle.Dashed,
      title: "-100",
    });

    // --- Pane 5: Slow Stochastic(14,3) ---
    const stochK = chart.addSeries(
      LineSeries,
      { color: ind.stochK, lineWidth: 1, ...MA_LINE_OPTS },
      5,
    );
    const stochD = chart.addSeries(
      LineSeries,
      { color: ind.stochD, lineWidth: 1, ...MA_LINE_OPTS },
      5,
    );
    const stochUpperLine = stochK.createPriceLine({
      price: 80,
      color: "#94a3b8",
      lineWidth: 1,
      lineStyle: LineStyle.Dashed,
      title: "80",
    });
    const stochLowerLine = stochK.createPriceLine({
      price: 20,
      color: "#94a3b8",
      lineWidth: 1,
      lineStyle: LineStyle.Dashed,
      title: "20",
    });

    // --- Pane 6: StochRSI(14) with 0.2/0.8 references ---
    const stochRsi = chart.addSeries(
      LineSeries,
      { color: pal.oscillator, lineWidth: 1, ...MA_LINE_OPTS },
      6,
    );
    const stochRsiUpperLine = stochRsi.createPriceLine({
      price: 0.8,
      color: "#94a3b8",
      lineWidth: 1,
      lineStyle: LineStyle.Dashed,
      title: "0.8",
    });
    const stochRsiLowerLine = stochRsi.createPriceLine({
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

    // Keep the volume profile synced with the visible logical range, and start
    // an older-history fetch when the user pans toward the oldest loaded bar.
    chart.timeScale().subscribeVisibleLogicalRangeChange((range) => {
      if (range) vp.setVisibleRange(range.from, range.to);
      if (
        range &&
        range.from < 25 &&
        hasMoreRef.current &&
        !loadingMoreRef.current
      ) {
        onLoadMoreRef.current?.();
      }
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
      volume,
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
      rsiUpperLine,
      rsiLowerLine,
      cci,
      cciUpperLine,
      cciLowerLine,
      stochK,
      stochD,
      stochUpperLine,
      stochLowerLine,
      stochRsi,
      stochRsiUpperLine,
      stochRsiLowerLine,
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

  // ---------- light/dark theme application ----------
  useEffect(() => {
    const refs = refsRef.current;
    if (!refs || appliedThemeRef.current === isDark) return;
    appliedThemeRef.current = isDark;

    const pal = chartPalette(isDark);
    const ind = indicatorColors(isDark);

    refs.chart.applyOptions({
      layout: {
        background: { type: ColorType.Solid, color: pal.chartBg },
        textColor: pal.chartText,
      },
      grid: {
        vertLines: { color: pal.grid },
        horzLines: { color: pal.grid },
      },
      rightPriceScale: { borderColor: pal.scaleBorder },
      timeScale: { borderColor: pal.scaleBorder },
    });

    refs.candle.applyOptions({
      upColor: pal.candleUpFill,
      borderUpColor: pal.candleUpBorder,
      wickUpColor: pal.candleUpBorder,
      downColor: pal.candleDown,
      borderDownColor: pal.candleDown,
      wickDownColor: pal.candleDown,
    });

    refs.ema21.applyOptions({ color: ind.ema21 });
    refs.sma50.applyOptions({ color: ind.sma50 });
    refs.sma120.applyOptions({ color: ind.sma120 });
    refs.sma200.applyOptions({ color: ind.sma200 });
    refs.pmo.applyOptions({ color: pal.pmo });
    refs.pmoSignal.applyOptions({ color: ind.pmoSignal });
    refs.macd.applyOptions({ color: ind.macd });
    refs.macdSignal.applyOptions({ color: ind.macdSignal });
    refs.rsi.applyOptions({ color: pal.oscillator });
    refs.cci.applyOptions({ color: pal.oscillator });
    refs.stochK.applyOptions({ color: ind.stochK });
    refs.stochD.applyOptions({ color: ind.stochD });
    refs.stochRsi.applyOptions({ color: pal.oscillator });
  }, [isDark]);

  // ---------- mobile-responsive effective height ----------
  // On narrow viewports (<700px) cap the chart at 760px so the whole stack
  // stays usable on phones; otherwise honor the requested height.
  const [effectiveHeight, setEffectiveHeight] = useState(height);

  useEffect(() => {
    const compute = () => {
      const next = window.innerWidth < 700 ? Math.min(height, 760) : height;
      setEffectiveHeight((prev) => (prev === next ? prev : next));
    };
    compute();
    window.addEventListener("resize", compute);
    return () => window.removeEventListener("resize", compute);
  }, [height]);

  // Apply the effective height to the chart and recompute pane overlay tops.
  useEffect(() => {
    refsRef.current?.chart.applyOptions({ height: effectiveHeight });
    const rafId = requestAnimationFrame(() => syncPaneTops());
    return () => cancelAnimationFrame(rafId);
  }, [effectiveHeight, syncPaneTops]);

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
    const volColors = volumeBarColors(
      document.documentElement.dataset.theme === "dark",
    );
    const volumeData: { time: Time; value: number; color: string }[] = [];
    for (const b of bars) {
      if (
        b.open == null ||
        b.high == null ||
        b.low == null ||
        b.close == null
      ) {
        continue;
      }
      const t = toChartTime(b.time);
      candleData.push({
        time: t,
        open: b.open,
        high: b.high,
        low: b.low,
        close: b.close,
      });
      if (b.volume != null && Number.isFinite(b.volume)) {
        volumeData.push({
          time: t,
          value: b.volume,
          color: b.close >= b.open ? volColors.up : volColors.down,
        });
      }
    }

    // Detect a prepend (older bars added on the left for the same symbol/timeframe)
    // so the viewport can be shifted by the number of added bars — zero camera jump.
    const key = `${symbol}:${timeframe}`;
    const prevKey = prevKeyRef.current;
    const prevCandleLen = prevLenRef.current;
    const prevFirstTime = prevFirstTimeRef.current;
    const sameKey = prevKey === key;
    const isPrepend =
      sameKey &&
      candleData.length > prevCandleLen &&
      prevCandleLen > 0 &&
      candleData[0]?.time !== prevFirstTime;

    const prevRange = isPrepend
      ? refs.chart.timeScale().getVisibleLogicalRange()
      : null;

    refs.candle.setData(candleData);
    refs.volume.setData(volumeData);
    refs.vp.setData(bars.filter((b) => b.volume != null && b.volume > 0));

    if (isPrepend && prevRange) {
      // Prepend: shift the visible window right by the number of added bars so
      // the same historical bars stay on screen.
      const added = candleData.length - prevCandleLen;
      refs.chart
        .timeScale()
        .setVisibleLogicalRange({
          from: prevRange.from + added,
          to: prevRange.to + added,
        });
      const range = refs.chart.timeScale().getVisibleLogicalRange();
      if (range) {
        refs.vp.setVisibleRange(range.from, range.to);
      }
    } else {
      // Fresh load (new symbol/timeframe or refresh): frame a readable recent
      // window while keeping all 400+ loaded bars in memory for instant scroll-left.
      const defaultBarsByTf: Record<Timeframe, number> = {
        "1Month": 120, // ~10 years
        "1Week": 156,  // ~3 years
        "1Day": 180,   // ~8.5 months
        "2Hour": 160,  // ~2 months
        "1Hour": 160,  // ~1 month
      };
      const windowBars = defaultBarsByTf[timeframe] ?? 180;
      if (candleData.length > windowBars) {
        refs.chart.timeScale().setVisibleLogicalRange({
          from: candleData.length - windowBars,
          to: candleData.length + 5,
        });
      } else {
        refs.chart.timeScale().fitContent();
      }
      const range = refs.chart.timeScale().getVisibleLogicalRange();
      if (range) {
        refs.vp.setVisibleRange(range.from, range.to);
      }
    }

    prevKeyRef.current = key;
    prevLenRef.current = candleData.length;
    prevFirstTimeRef.current =
      candleData.length > 0 ? candleData[0].time : null;
  }, [bars, symbol, timeframe]);

  // Re-color volume bars on Light/Dark theme switch without touching viewport zoom.
  useEffect(() => {
    const refs = refsRef.current;
    if (!refs || bars.length === 0) return;
    const volColors = volumeBarColors(isDark);
    const volumeData: { time: Time; value: number; color: string }[] = [];
    for (const b of bars) {
      if (
        b.open == null ||
        b.close == null ||
        b.volume == null ||
        !Number.isFinite(b.volume)
      ) {
        continue;
      }
      volumeData.push({
        time: toChartTime(b.time),
        value: b.volume,
        color: b.close >= b.open ? volColors.up : volColors.down,
      });
    }
    refs.volume.setData(volumeData);
  }, [isDark, bars]);

  // ---------- Chan overlay data ----------
  useEffect(() => {
    refsRef.current?.chanOverlay.setData(bars, chan);
  }, [bars, chan]);

  // ---------- Chan overlay & volume toggles ----------
  const [showLegend, setShowLegend] = useState(true);
  const [showVolume, setShowVolume] = useState(true);
  // Weekly Zhongshu (周中枢) reference lines drawn on the Daily chart.
  const [showWeeklyBox, setShowWeeklyBox] = useState(true);
  const [chanToggles, setChanToggles] = useState<
    Pick<ChanOverlayOptions, "showBoxes" | "showStrokes" | "showSignals">
  >({
    showBoxes: true,
    showStrokes: true,
    showSignals: true,
  });

  const toggleChanOverlay = useCallback(
    (key: "showBoxes" | "showStrokes" | "showSignals") => {
      setChanToggles((prev) => ({ ...prev, [key]: !prev[key] }));
    },
    [],
  );

  useEffect(() => {
    refsRef.current?.chanOverlay.setOptions({ ...chanToggles, isDark });
  }, [chanToggles, isDark]);

  useEffect(() => {
    const refs = refsRef.current;
    if (!refs) return;
    refs.volume.applyOptions({ visible: showVolume });
    refs.chart.priceScale("right", 0).applyOptions({
      scaleMargins: { top: 0.08, bottom: showVolume ? 0.22 : 0.08 },
    });
  }, [showVolume]);

  // ---------- per-indicator visual settings (MA visibility, thresholds, shading) ----------
  const [editingIndicator, setEditingIndicator] =
    useState<EditableIndicatorKey | null>(null);

  useEffect(() => {
    const refs = refsRef.current;
    if (!refs) return;
    const s = indicatorSettings;

    // Pane 0 moving average line visibility
    refs.ema21.applyOptions({ visible: s.ma.showEma });
    refs.sma50.applyOptions({ visible: s.ma.showSma1 });
    refs.sma120.applyOptions({ visible: s.ma.showSma2 });
    refs.sma200.applyOptions({ visible: s.ma.showSma3 });

    // RSI
    const rsiColors = shadingColors(s.rsi.shading);
    refs.rsiFill.setOptions({
      upper: s.rsi.upper,
      lower: s.rsi.lower,
      ...rsiColors,
    });
    refs.rsiUpperLine.applyOptions({
      price: s.rsi.upper,
      title: String(s.rsi.upper),
    });
    refs.rsiLowerLine.applyOptions({
      price: s.rsi.lower,
      title: String(s.rsi.lower),
    });

    // CCI
    const cciColors = shadingColors(s.cci.shading);
    refs.cciFill.setOptions({
      upper: s.cci.upper,
      lower: s.cci.lower,
      ...cciColors,
    });
    refs.cciUpperLine.applyOptions({
      price: s.cci.upper,
      title: s.cci.upper > 0 ? `+${s.cci.upper}` : String(s.cci.upper),
    });
    refs.cciLowerLine.applyOptions({
      price: s.cci.lower,
      title: String(s.cci.lower),
    });

    // Slow Stochastic
    const stochColors = shadingColors(s.stoch.shading);
    refs.stochFill.setOptions({
      upper: s.stoch.upper,
      lower: s.stoch.lower,
      ...stochColors,
    });
    refs.stochUpperLine.applyOptions({
      price: s.stoch.upper,
      title: String(s.stoch.upper),
    });
    refs.stochLowerLine.applyOptions({
      price: s.stoch.lower,
      title: String(s.stoch.lower),
    });

    // StochRSI
    const stochRsiColors = shadingColors(s.stochRsi.shading);
    refs.stochRsiFill.setOptions({
      upper: s.stochRsi.upper,
      lower: s.stochRsi.lower,
      ...stochRsiColors,
    });
    refs.stochRsiUpperLine.applyOptions({
      price: s.stochRsi.upper,
      title: String(s.stochRsi.upper),
    });
    refs.stochRsiLowerLine.applyOptions({
      price: s.stochRsi.lower,
      title: String(s.stochRsi.lower),
    });
  }, [indicatorSettings]);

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

    const ind = indicatorColors(isDark);
    const histData: { time: Time; value: number; color: string }[] = [];
    for (const p of series) {
      const v = p.macd_hist;
      if (v == null || !Number.isFinite(v)) continue;
      histData.push({
        time: toChartTime(p.time),
        value: v,
        color: v >= 0 ? ind.macdHistPos : ind.macdHistNeg,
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
  }, [series, isDark]);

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
    const watchpoint = pivots?.breakdown_level ?? null;
    // Deduplicate Watchpoint when it lands on the exact same price as ZD.
    const watchMatchesZd =
      zs != null &&
      watchpoint != null &&
      zs.zd > 0 &&
      Math.abs(watchpoint - zs.zd) / zs.zd < 0.001;

    // Keep the right axis uncluttered: show ZG, ZD (merged with Watchpoint when
    // identical), and Watchpoint only when distinct. Outer GG/DD already appear
    // via the dashed envelope box and the sidebar Price Ladder.
    if (zs) {
      add(
        zs.zg,
        "#2563eb",
        LineStyle.Dashed,
        `ZG${fmtDist(zs.zg, lastClose)}`,
      );
      add(
        zs.zd,
        watchMatchesZd ? "#ea580c" : "#2563eb",
        LineStyle.Dashed,
        `${watchMatchesZd ? "ZD·Watch" : "ZD"}${fmtDist(zs.zd, lastClose)}`,
      );
    }

    if (watchpoint != null && !watchMatchesZd) {
      add(
        watchpoint,
        "#ea580c",
        LineStyle.Dashed,
        `Watch${fmtDist(watchpoint, lastClose)}`,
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
        `W·ZG${fmtDist(wzs.zg, lastClose)}`,
        2,
      );
      add(
        wzs.zd,
        "#6366f1",
        LineStyle.LargeDashed,
        `W·ZD${fmtDist(wzs.zd, lastClose)}`,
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
      isHovering: hoveredTime != null,
      dateLabel: bar != null ? formatHoverTime(bar.time) : "—",
      open: fmt(bar?.open ?? null),
      high: fmt(bar?.high ?? null),
      low: fmt(bar?.low ?? null),
      close: fmt(bar?.close ?? null),
      volume: fmtVolume(bar?.volume ?? null),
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

    const pal = chartPalette(isDark);
    const indLabels = indicatorColors(isDark);
    const macdHistNum = pickVal("macd_hist");
    const s = indicatorSettings;
    return [
      {
        key: "pmo" as EditableIndicatorKey,
        title: `PMO(${s.pmo.roc},${s.pmo.smooth},${s.pmo.signal})`,
        values: [
          { color: pal.pmo, text: fmt(pickVal("pmo")) },
          {
            color: indLabels.pmoSignal,
            text: `Signal ${fmt(pickVal("pmo_signal"))}`,
          },
        ],
      },
      {
        key: "macd" as EditableIndicatorKey,
        title: `MACD(${s.macd.fast},${s.macd.slow},${s.macd.signal})`,
        values: [
          { color: indLabels.macd, text: fmt(pickVal("macd")) },
          {
            color: indLabels.macdSignal,
            text: `Signal ${fmt(pickVal("macd_signal"))}`,
          },
          {
            color:
              macdHistNum != null && macdHistNum >= 0
                ? indLabels.macdHistPos
                : indLabels.macdHistNeg,
            text: `Hist ${fmt(macdHistNum)}`,
          },
        ],
      },
      {
        key: "rsi" as EditableIndicatorKey,
        title: `RSI(${s.rsi.period})`,
        values: [{ color: pal.oscillator, text: fmt(pickVal("rsi_14")) }],
      },
      {
        key: "cci" as EditableIndicatorKey,
        title: `CCI(${s.cci.period})`,
        values: [{ color: pal.oscillator, text: fmt(pickVal("cci_20")) }],
      },
      {
        key: "stoch" as EditableIndicatorKey,
        title: `Slow Stoch(${s.stoch.k},${s.stoch.smooth},${s.stoch.d})`,
        values: [
          {
            color: indLabels.stochK,
            text: `%K ${fmt(pickVal("slow_stoch_k"))}`,
          },
          {
            color: indLabels.stochD,
            text: `%D ${fmt(pickVal("slow_stoch_d"))}`,
          },
        ],
      },
      {
        key: "stochRsi" as EditableIndicatorKey,
        title: `StochRSI(${s.stochRsi.period})`,
        values: [
          { color: pal.oscillator, text: fmt(pickVal("stoch_rsi_14")) },
        ],
      },
    ];
  }, [series, hoveredTime, seriesByTime, isDark, indicatorSettings]);

  const ind = indicatorColors(isDark);

  const tfLabel =
    timeframe === "1Month"
      ? "M"
      : timeframe === "1Week"
        ? "W"
        : timeframe === "1Day"
          ? "D"
          : timeframe === "2Hour"
            ? "2H"
            : "1H";

  return (
    <div>
      {/* Dedicated 2-row header so crosshair hover readouts never wrap or shift overlay toggles */}
      <div className="stack" style={{ gap: 6, padding: "2px 2px 8px" }}>
        {/* Row 1: Static ticker identity + overlay toggles */}
        <div
          className="row"
          style={{
            justifyContent: "space-between",
            alignItems: "center",
            gap: 8,
            flexWrap: "wrap",
          }}
        >
          <div className="row" style={{ gap: 8, alignItems: "center" }}>
            <strong style={{ fontSize: 14 }}>{symbol}</strong>
            <span className="badge neutral">{tfLabel}</span>
            {loadingMoreHistory && (
              <span className="muted" style={{ fontSize: 11 }}>
                Loading earlier…
              </span>
            )}
          </div>
          <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
            {(Object.keys(CHAN_TOGGLE_LABELS) as ChanToggleKey[]).map(
              (key) => (
                <button
                  key={key}
                  type="button"
                  aria-pressed={chanToggles[key]}
                  onClick={() => toggleChanOverlay(key)}
                  style={toggleStyle(chanToggles[key])}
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
                style={toggleStyle(showWeeklyBox)}
              >
                Weekly Box
              </button>
            )}
            <button
              type="button"
              aria-pressed={showVolume}
              onClick={() => setShowVolume((v) => !v)}
              style={toggleStyle(showVolume)}
            >
              Vol
            </button>
            <button
              type="button"
              aria-pressed={showLegend}
              onClick={() => setShowLegend((v) => !v)}
              style={toggleStyle(showLegend)}
            >
              Legend
            </button>
          </div>
        </div>

        {/* Row 2: Fixed-format tabular OHLC + clickable MA readout */}
        <div
          className="row mono"
          style={{
            fontSize: 11.5,
            gap: "4px 10px",
            flexWrap: "wrap",
            alignItems: "center",
            minHeight: 22,
            fontVariantNumeric: "tabular-nums",
          }}
        >
          <span
            className="badge neutral mono"
            style={{
              fontVariantNumeric: "tabular-nums",
              fontWeight: legend.isHovering ? 600 : 500,
            }}
          >
            {legend.dateLabel} · O {legend.open} H {legend.high} L {legend.low}{" "}
            C {legend.close} · V {legend.volume}
          </span>
          {(
            [
              {
                label: `EMA${indicatorSettings.ma.emaPeriod}`,
                val: legend.ema21,
                color: ind.ema21,
                visible: indicatorSettings.ma.showEma,
              },
              {
                label: `SMA${indicatorSettings.ma.sma1Period}`,
                val: legend.sma50,
                color: ind.sma50,
                visible: indicatorSettings.ma.showSma1,
              },
              {
                label: `SMA${indicatorSettings.ma.sma2Period}`,
                val: legend.sma120,
                color: ind.sma120,
                visible: indicatorSettings.ma.showSma2,
              },
              {
                label: `SMA${indicatorSettings.ma.sma3Period}`,
                val: legend.sma200,
                color: ind.sma200,
                visible: indicatorSettings.ma.showSma3,
              },
            ] as const
          ).map((maItem) => (
            <button
              key={maItem.label}
              type="button"
              onClick={() =>
                onChangeIndicatorSettings &&
                setEditingIndicator((cur) => (cur === "ma" ? null : "ma"))
              }
              title={
                onChangeIndicatorSettings
                  ? "Click to edit Moving Averages"
                  : undefined
              }
              style={{
                background: "transparent",
                border: "none",
                padding: "1px 3px",
                borderRadius: 4,
                fontFamily: "inherit",
                fontSize: "inherit",
                fontVariantNumeric: "tabular-nums",
                color: maItem.color,
                opacity: maItem.visible ? 1 : 0.4,
                textDecoration: maItem.visible ? "none" : "line-through",
                cursor: onChangeIndicatorSettings ? "pointer" : "default",
              }}
            >
              {maItem.label} {maItem.val}
            </button>
          ))}
        </div>
      </div>
      {editingIndicator === "ma" && onChangeIndicatorSettings && (
        <IndicatorEditPopover
          target="ma"
          settings={indicatorSettings}
          onChange={onChangeIndicatorSettings}
          onClose={() => setEditingIndicator(null)}
        />
      )}
      <div
        style={{ position: "relative" }}
        onClick={() => {
          if (editingIndicator && editingIndicator !== "ma") {
            setEditingIndicator(null);
          }
        }}
      >
        <div
          ref={containerRef}
          style={{
            width: "100%",
            height: effectiveHeight,
            border: "1px solid var(--line)",
            borderRadius: 10,
            overflow: "hidden",
          }}
        />
        {paneLabels.map((pane, i) => {
          const isEditingThis = editingIndicator === pane.key;
          const paneTop = (paneTops[i] ?? 0) + 3;
          return (
            <div
              key={pane.key}
              style={{ ...PANE_OVERLAY_STYLE, top: paneTop }}
            >
              {onChangeIndicatorSettings ? (
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    setEditingIndicator((cur) =>
                      cur === pane.key ? null : pane.key,
                    );
                  }}
                  title={`Edit ${pane.title}`}
                  style={{
                    pointerEvents: "auto",
                    background: isEditingThis
                      ? "var(--accent-soft)"
                      : "transparent",
                    borderWidth: 1,
                    borderStyle: "solid",
                    borderColor: isEditingThis
                      ? "var(--accent)"
                      : "transparent",
                    borderRadius: 4,
                    padding: "0 4px",
                    margin: "-1px 0 -1px -4px",
                    fontFamily: "inherit",
                    fontSize: "inherit",
                    fontWeight: 700,
                    color: isEditingThis ? "var(--accent)" : "inherit",
                    cursor: "pointer",
                    display: "inline-flex",
                    alignItems: "center",
                    gap: 4,
                  }}
                >
                  <span>{pane.title}</span>
                  <span style={{ opacity: 0.55, fontSize: 10 }}>⚙</span>
                </button>
              ) : (
                <strong>{pane.title}</strong>
              )}
              {pane.values.map((v, j) => (
                <span key={j} className="mono" style={{ color: v.color }}>
                  {v.text}
                </span>
              ))}
            </div>
          );
        })}
        {editingIndicator &&
          editingIndicator !== "ma" &&
          onChangeIndicatorSettings && (() => {
            const paneIdx = paneLabels.findIndex(
              (p) => p.key === editingIndicator,
            );
            const anchorTop = (paneTops[paneIdx] ?? 0) + 24;
            const clampedTop = Math.max(
              8,
              Math.min(anchorTop, Math.max(8, effectiveHeight - 230)),
            );
            return (
              <IndicatorEditPopover
                target={editingIndicator}
                settings={indicatorSettings}
                onChange={onChangeIndicatorSettings}
                onClose={() => setEditingIndicator(null)}
                top={clampedTop}
              />
            );
          })()}
      </div>
      {showLegend && (
        <div
          style={{
            marginTop: 10,
            padding: "12px 14px",
            background: "var(--bg-sub)",
            border: "1px solid var(--line)",
            borderRadius: 10,
            fontSize: 11.5,
            lineHeight: 1.45,
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))",
            gap: "12px 18px",
            alignItems: "start",
          }}
        >
          {/* Column 1: Buy Signals */}
          <div className="stack" style={{ gap: 5 }}>
            <div
              style={{
                fontSize: 10.5,
                fontWeight: 600,
                textTransform: "uppercase",
                letterSpacing: "0.04em",
                color: "var(--fg-2)",
              }}
            >
              Buy Signals
            </div>
            {CHAN_LEGEND_SIGNALS.slice(0, 3).map((item) => (
              <div
                key={item.pill}
                style={{ display: "flex", alignItems: "center", gap: 7 }}
              >
                <span
                  style={{
                    background: item.color,
                    color: "#ffffff",
                    fontWeight: 700,
                    padding: "1px 5px",
                    borderRadius: 4,
                    fontSize: 10,
                    lineHeight: 1.4,
                    minWidth: 26,
                    textAlign: "center",
                    flexShrink: 0,
                  }}
                >
                  {item.pill}
                </span>
                <span>{item.label}</span>
              </div>
            ))}
          </div>

          {/* Column 2: Sell & Expansion */}
          <div className="stack" style={{ gap: 5 }}>
            <div
              style={{
                fontSize: 10.5,
                fontWeight: 600,
                textTransform: "uppercase",
                letterSpacing: "0.04em",
                color: "var(--fg-2)",
              }}
            >
              Sell &amp; Expansion
            </div>
            {CHAN_LEGEND_SIGNALS.slice(3).map((item) => (
              <div
                key={item.pill}
                style={{ display: "flex", alignItems: "center", gap: 7 }}
              >
                <span
                  style={{
                    background: item.color,
                    color: "#ffffff",
                    fontWeight: 700,
                    padding: "1px 5px",
                    borderRadius: 4,
                    fontSize: 10,
                    lineHeight: 1.4,
                    minWidth: 26,
                    textAlign: "center",
                    flexShrink: 0,
                  }}
                >
                  {item.pill}
                </span>
                <span>{item.label}</span>
              </div>
            ))}
          </div>

          {/* Column 3: Consolidation Ranges (中枢) */}
          <div className="stack" style={{ gap: 5 }}>
            <div
              style={{
                fontSize: 10.5,
                fontWeight: 600,
                textTransform: "uppercase",
                letterSpacing: "0.04em",
                color: "var(--fg-2)",
              }}
            >
              Ranges (中枢)
            </div>
            {CHAN_LEGEND_OVERLAYS.slice(0, 3).map((item) => (
              <div
                key={item.id}
                style={{ display: "flex", alignItems: "center", gap: 7 }}
              >
                <span
                  style={{
                    width: 14,
                    height: 11,
                    borderRadius: 2,
                    flexShrink: 0,
                    ...item.style,
                  }}
                />
                <span>{item.label}</span>
              </div>
            ))}
          </div>

          {/* Column 4: Strokes & Reference Levels */}
          <div className="stack" style={{ gap: 5 }}>
            <div
              style={{
                fontSize: 10.5,
                fontWeight: 600,
                textTransform: "uppercase",
                letterSpacing: "0.04em",
                color: "var(--fg-2)",
              }}
            >
              Strokes &amp; Levels
            </div>
            {CHAN_LEGEND_OVERLAYS.slice(3).map((item) => (
              <div
                key={item.id}
                style={{ display: "flex", alignItems: "center", gap: 7 }}
              >
                <span style={{ width: 16, flexShrink: 0, ...item.style }} />
                <span>{item.label}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}