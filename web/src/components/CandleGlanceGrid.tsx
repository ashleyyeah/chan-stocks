"use client";

/**
 * StockCharts CandleGlance-style responsive multi-ticker grid with a
 * Weekly (W) / Daily (D) timeframe toggle (Weekly by default). Each card
 * fetches OHLCV for the selected timeframe plus the Chan summary in
 * parallel, renders a compact Lightweight Charts v5 mini-chart (candles +
 * EMA21/SMA50 + active Zhongshu ZD/ZG lines) and jumps into the Deep View
 * on click.
 */

import { useEffect, useRef, useState } from "react";
import {
  CandlestickSeries,
  ColorType,
  createChart,
  LineSeries,
  LineStyle,
  type IChartApi,
  type ISeriesApi,
  type Time,
} from "lightweight-charts";
import {
  fetchChanStructure,
  fetchOhlcv,
  formatRadarBadge,
  type OhlcvBar,
  type TickerAnalysis,
  type TrendState,
} from "@/lib/api";

interface CandleGlanceGridProps {
  symbols: string[];
  onSelectSymbol: (symbol: string) => void;
}

// ---------- client-side MA helpers (mini cards skip the indicators API) ----

function ema(values: number[], period: number): (number | null)[] {
  const out: (number | null)[] = new Array(values.length).fill(null);
  if (values.length < period) return out;
  const k = 2 / (period + 1);
  let seed = 0;
  for (let i = 0; i < period; i++) seed += values[i];
  let prev = seed / period;
  out[period - 1] = prev;
  for (let i = period; i < values.length; i++) {
    prev = values[i] * k + prev * (1 - k);
    out[i] = prev;
  }
  return out;
}

function sma(values: number[], period: number): (number | null)[] {
  const out: (number | null)[] = new Array(values.length).fill(null);
  if (values.length < period) return out;
  let sum = 0;
  for (let i = 0; i < period; i++) sum += values[i];
  out[period - 1] = sum / period;
  for (let i = period; i < values.length; i++) {
    sum += values[i] - values[i - period];
    out[i] = sum / period;
  }
  return out;
}

function toChartTime(value: string | number): Time {
  return value as unknown as Time;
}

// ---------- light/dark theme (hairline workspace) ----------

/**
 * Tracks the active hairline theme: reads `data-theme` off <html> and follows
 * "chan-theme-change" events dispatched by ThemeToggle so the mini-chart
 * canvases re-theme without a reload. Initial state is always false (light)
 * so server and first client renders agree; the mount effect syncs from the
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

/** Mini-chart canvas + candle colors for the active theme. */
interface GlancePalette {
  bg: string;
  text: string;
  grid: string;
  scaleBorder: string;
  upFill: string;
  upBorder: string;
  down: string;
}

function glancePalette(dark: boolean): GlancePalette {
  return dark
    ? {
        bg: "#1c1c1e",
        text: "#98989d",
        grid: "rgba(255, 255, 255, 0.06)",
        scaleBorder: "rgba(255, 255, 255, 0.12)",
        upFill: "#1c1c1e",
        upBorder: "#e5e5ea",
        down: "#ff453a",
      }
    : {
        bg: "#ffffff",
        text: "#525252",
        grid: "#e7e7e3",
        scaleBorder: "#d4d4d0",
        upFill: "#ffffff",
        upBorder: "#111111",
        down: "#b91c1c",
      };
}

// ---------- badges ----------

const TREND_LABEL: Record<TrendState, string> = {
  uptrend: "Uptrend",
  zhongshu_chop: "Consolidation (盘整)",
  downtrend: "Downtrend",
};

const TREND_CLASS: Record<TrendState, string> = {
  uptrend: "badge up",
  zhongshu_chop: "badge neutral",
  downtrend: "badge down",
};

// ---------- mini chart card ----------

type GridTimeframe = "1Week" | "1Day";

function GlanceCard({
  symbol,
  timeframe,
  onSelectSymbol,
}: {
  symbol: string;
  timeframe: GridTimeframe;
  onSelectSymbol: (symbol: string) => void;
}) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  // Tracks which palette the mini-chart was last drawn with so theme
  // application is idempotent and never flashes the wrong surface.
  const appliedThemeRef = useRef<boolean | null>(null);
  const isDark = useIsDarkTheme();
  const [bars, setBars] = useState<OhlcvBar[] | null>(null);
  const [analysis, setAnalysis] = useState<TickerAnalysis | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Data fetch: OHLCV for the selected timeframe + Chan summary in parallel.
  useEffect(() => {
    let cancelled = false;
    setBars(null);
    setAnalysis(null);
    setError(null);

    const load = async () => {
      try {
        const [ohlcvRes, chanRes] = await Promise.all([
          fetchOhlcv(symbol, {
            timeframe,
            limit: timeframe === "1Week" ? 156 : 120,
          }),
          fetchChanStructure(symbol),
        ]);
        if (cancelled) return;
        setBars(ohlcvRes.bars);
        setAnalysis(chanRes);
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "fetch failed");
        }
      }
    };
    void load();
    return () => {
      cancelled = true;
    };
  }, [symbol, timeframe]);

  // Mini chart: candles + EMA21/SMA50 + Zhongshu ZD/ZG price lines.
  useEffect(() => {
    const el = containerRef.current;
    if (!el || !bars) return;

    // Create with the palette matching the pre-paint theme already on <html>
    // so Dark mode never paints a white mini-chart on first frame.
    const initialDark = document.documentElement.dataset.theme === "dark";
    appliedThemeRef.current = initialDark;
    const t = glancePalette(initialDark);

    const chart = createChart(el, {
      width: el.clientWidth || 260,
      height: 150,
      layout: {
        background: { type: ColorType.Solid, color: t.bg },
        textColor: t.text,
        fontSize: 9,
      },
      grid: {
        vertLines: { visible: false },
        horzLines: { color: t.grid },
      },
      rightPriceScale: { borderColor: t.scaleBorder },
      timeScale: {
        borderColor: t.scaleBorder,
        fixLeftEdge: true,
        fixRightEdge: true,
      },
      handleScroll: false,
      handleScale: false,
    });
    chartRef.current = chart;

    const candle = chart.addSeries(CandlestickSeries, {
      upColor: t.upFill,
      borderUpColor: t.upBorder,
      wickUpColor: t.upBorder,
      downColor: t.down,
      borderDownColor: t.down,
      wickDownColor: t.down,
      priceLineVisible: false,
      lastValueVisible: false,
    });
    candleRef.current = candle;

    const candleData = bars.flatMap((b) =>
      b.open == null || b.high == null || b.low == null || b.close == null
        ? []
        : [
            {
              time: toChartTime(b.time),
              open: b.open,
              high: b.high,
              low: b.low,
              close: b.close,
            },
          ],
    );
    candle.setData(candleData);

    // Client-side EMA21 / SMA50 over closes.
    const closes = bars
      .map((b) => b.close)
      .filter((v): v is number => v != null && Number.isFinite(v));
    const emaVals = ema(closes, 21);
    const smaVals = sma(closes, 50);

    let closeIdx = 0;
    const emaLine: { time: Time; value: number }[] = [];
    const smaLine: { time: Time; value: number }[] = [];
    for (const b of bars) {
      if (b.close == null || !Number.isFinite(b.close)) continue;
      const t = toChartTime(b.time);
      const e = emaVals[closeIdx];
      const s = smaVals[closeIdx];
      if (e != null) emaLine.push({ time: t, value: e });
      if (s != null) smaLine.push({ time: t, value: s });
      closeIdx++;
    }

    chart.addSeries(LineSeries, {
      color: "#c026d3",
      lineWidth: 1,
      priceLineVisible: false,
      lastValueVisible: false,
    }).setData(emaLine);
    chart.addSeries(LineSeries, {
      color: "#2563eb",
      lineWidth: 1,
      priceLineVisible: false,
      lastValueVisible: false,
    }).setData(smaLine);

    // Active Zhongshu boundaries for the selected timeframe.
    // For expanded [L2] boxes, show the full outer [DD, GG] range in purple
    // so the mini-card reflects the real trading envelope rather than a narrow
    // inner overlap strip.
    const zs =
      (timeframe === "1Week"
        ? analysis?.weekly_chan
        : analysis?.daily_chan)?.active_zhongshu ?? null;
    if (zs) {
      const isL2 = zs.upgraded || zs.level >= 2;
      const lines = isL2
        ? ([
            [zs.gg, "GG", "#7c3aed"],
            [zs.dd, "DD", "#7c3aed"],
          ] as const)
        : ([
            [zs.zg, "ZG", "#2563eb"],
            [zs.zd, "ZD", "#2563eb"],
          ] as const);
      for (const [price, title, color] of lines) {
        candle.createPriceLine({
          price,
          color,
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: false,
          title,
        });
      }
    }

    chart.timeScale().fitContent();

    const observer = new ResizeObserver((entries) => {
      const w = entries[0]?.contentRect.width;
      if (w && chartRef.current) {
        chartRef.current.applyOptions({ width: Math.max(160, Math.floor(w)) });
      }
    });
    observer.observe(el);

    return () => {
      observer.disconnect();
      chartRef.current = null;
      candleRef.current = null;
      chart.remove();
    };
  }, [bars, analysis, timeframe]);

  // ---------- light/dark theme application ----------
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart || appliedThemeRef.current === isDark) return;
    appliedThemeRef.current = isDark;

    const t = glancePalette(isDark);
    chart.applyOptions({
      layout: {
        background: { type: ColorType.Solid, color: t.bg },
        textColor: t.text,
      },
      grid: { vertLines: { visible: false }, horzLines: { color: t.grid } },
      rightPriceScale: { borderColor: t.scaleBorder },
      timeScale: { borderColor: t.scaleBorder },
    });
    candleRef.current?.applyOptions({
      upColor: t.upFill,
      borderUpColor: t.upBorder,
      wickUpColor: t.upBorder,
      downColor: t.down,
      borderDownColor: t.down,
      wickDownColor: t.down,
    });
  }, [isDark]);

  const latestClose =
    bars && bars.length > 0 ? bars[bars.length - 1]?.close ?? null : null;
  const radarBadge = analysis ? formatRadarBadge(analysis) : null;
  const activeChan =
    timeframe === "1Week" ? analysis?.weekly_chan : analysis?.daily_chan;
  const trend = activeChan?.trend_state;
  const zs = activeChan?.active_zhongshu ?? null;

  return (
    <div
      className="card"
      style={{ cursor: "pointer", padding: 10 }}
      onClick={() => onSelectSymbol(symbol)}
      role="button"
      tabIndex={0}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") onSelectSymbol(symbol);
      }}
    >
      <div className="row" style={{ justifyContent: "space-between", marginBottom: 6 }}>
        <strong style={{ fontSize: 13 }}>{symbol}</strong>
        {latestClose != null ? (
          <span className="mono" style={{ fontSize: 12 }}>
            {latestClose.toFixed(2)}
          </span>
        ) : null}
      </div>

      <div ref={containerRef} style={{ width: "100%", height: 150 }} />

      <div className="row" style={{ marginTop: 6, gap: 6 }}>
        {error ? (
          <span className="muted" style={{ fontSize: 11 }}>
            {error}
          </span>
        ) : !bars ? (
          <span className="muted" style={{ fontSize: 11 }}>
            Loading…
          </span>
        ) : (
          <>
            {radarBadge ? (
              <span className={radarBadge.className}>{radarBadge.label}</span>
            ) : null}
            {trend ? (
              <span className={TREND_CLASS[trend]}>{TREND_LABEL[trend]}</span>
            ) : null}
            {zs ? (
              <span className="muted mono" style={{ fontSize: 10 }}>
                {zs.upgraded || zs.level >= 2
                  ? `Range ${zs.dd.toFixed(1)} – ${zs.gg.toFixed(1)} [L2]`
                  : `ZD ${zs.zd.toFixed(1)} – ZG ${zs.zg.toFixed(1)}`}
              </span>
            ) : null}
          </>
        )}
      </div>
    </div>
  );
}

// ---------- grid ----------

export default function CandleGlanceGrid({
  symbols,
  onSelectSymbol,
}: CandleGlanceGridProps) {
  const [gridTimeframe, setGridTimeframe] = useState<GridTimeframe>("1Week");

  if (symbols.length === 0) {
    return (
      <div className="card">
        <p className="muted">
          No symbols in the active ChartList. Add tickers via “+ New / Edit
          ChartList” above.
        </p>
      </div>
    );
  }

  return (
    <div className="stack" style={{ gap: 12 }}>
      {/* Compact Weekly / Daily timeframe toggle for the whole grid. */}
      <div
        className="row"
        style={{ justifyContent: "space-between", alignItems: "center", gap: 8 }}
      >
        <span className="muted" style={{ fontSize: 12 }}>
          Scanning {symbols.length} symbol{symbols.length === 1 ? "" : "s"}
        </span>
        <div className="row" style={{ gap: 4 }}>
          <button
            type="button"
            aria-pressed={gridTimeframe === "1Week"}
            className={gridTimeframe === "1Week" ? "btn primary" : "btn"}
            style={{ padding: "3px 12px", fontSize: 12 }}
            onClick={() => setGridTimeframe("1Week")}
          >
            W
          </button>
          <button
            type="button"
            aria-pressed={gridTimeframe === "1Day"}
            className={gridTimeframe === "1Day" ? "btn primary" : "btn"}
            style={{ padding: "3px 12px", fontSize: 12 }}
            onClick={() => setGridTimeframe("1Day")}
          >
            D
          </button>
        </div>
      </div>

      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fill, minmax(260px, 1fr))",
          gap: 12,
        }}
      >
        {symbols.map((sym) => (
          <GlanceCard
            key={sym}
            symbol={sym}
            timeframe={gridTimeframe}
            onSelectSymbol={onSelectSymbol}
          />
        ))}
      </div>
    </div>
  );
}