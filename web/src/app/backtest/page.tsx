"use client";

/**
 * Walk-Forward Backtest page: runs the zero-lookahead backtest engine against
 * any watchlist symbol (or a custom ticker) and compares all 6 portfolio-rule
 * variants — equity-curve comparison chart (Lightweight Charts, theme-synced)
 * plus a metrics table with best-Sharpe / lowest-drawdown highlights.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ColorType,
  LineSeries,
  LineStyle,
  createChart,
  type IChartApi,
  type ISeriesApi,
} from "lightweight-charts";
import {
  fetchBacktest,
  fetchChartLists,
  type BacktestReport,
  type ChartList,
} from "@/lib/api";

// ---------- variant palette (distinct per variant; brightened in Dark mode) ----------

const VARIANT_COLOR_LIGHT: Record<string, string> = {
  buy_and_hold: "#64748b",
  strategy_b_strict: "#15803d",
  strategy_b_unfiltered: "#d97706",
  strategy_b_zero_tol: "#0891b2",
  strategy_b_reclaim: "#db2777",
  strategy_b_high_conviction: "#2563eb",
  strategy_a_core_tactical: "#7c3aed",
  dca_stockpile_chan: "#0d9488",
};

const VARIANT_COLOR_DARK: Record<string, string> = {
  buy_and_hold: "#94a3b8",
  strategy_b_strict: "#30d158",
  strategy_b_unfiltered: "#f59e0b",
  strategy_b_zero_tol: "#22d3ee",
  strategy_b_reclaim: "#f472b6",
  strategy_b_high_conviction: "#60a5fa",
  strategy_a_core_tactical: "#a78bfa",
  dca_stockpile_chan: "#2dd4bf",
};

const FALLBACK_COLOR = "#64748b";

function variantColor(name: string, isDark: boolean): string {
  const map = isDark ? VARIANT_COLOR_DARK : VARIANT_COLOR_LIGHT;
  return map[name] ?? FALLBACK_COLOR;
}

// ---------- chart palette (matches MultiPaneChart's theme tokens) ----------

function chartPalette(isDark: boolean) {
  return isDark
    ? {
        bg: "#1c1c1e",
        text: "#98989d",
        grid: "rgba(255, 255, 255, 0.07)",
        border: "rgba(255, 255, 255, 0.12)",
      }
    : {
        bg: "#ffffff",
        text: "#6e6e73",
        grid: "rgba(0, 0, 0, 0.055)",
        border: "rgba(0, 0, 0, 0.10)",
      };
}

const STEP_OPTIONS: { key: number; label: string }[] = [
  { key: 5, label: "5d" },
  { key: 10, label: "10d" },
  { key: 20, label: "20d" },
];

const SGOV_OPTIONS: { key: number; label: string }[] = [
  { key: 0, label: "0%" },
  { key: 0.04, label: "4%" },
  { key: 0.05, label: "5%" },
];

type ContributionFreqKey = "weekly" | "biweekly" | "monthly";

type DcaParams = {
  initialCapital: number;
  contributionAmount: number;
  contributionFreq: ContributionFreqKey;
};

const FREQ_OPTIONS: { key: ContributionFreqKey; label: string }[] = [
  { key: "weekly", label: "Weekly" },
  { key: "biweekly", label: "Biweekly" },
  { key: "monthly", label: "Monthly" },
];

// Quick date-range presets for the dynamic backtest window (Day 0 selection).
const WINDOW_PRESETS: { key: string; label: string; years: number | null }[] = [
  { key: "1Y", label: "1Y", years: 1 },
  { key: "3Y", label: "3Y", years: 3 },
  { key: "5Y", label: "5Y", years: 5 },
  { key: "10Y", label: "10Y", years: 10 },
  { key: "Max", label: "Max", years: null },
];

function toIsoDateUtc(d: Date): string {
  const y = d.getUTCFullYear();
  const m = String(d.getUTCMonth() + 1).padStart(2, "0");
  const day = String(d.getUTCDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

/** ISO start date `years` before the reference (report.max_end_date, else today);
 *  `null` years means "Max" → no start bound (""). */
function presetStartDate(years: number | null, refDate?: string | null): string {
  if (years == null) return "";
  const ref = refDate ? new Date(`${refDate}T00:00:00Z`) : new Date();
  const d = new Date(
    Date.UTC(ref.getUTCFullYear() - years, ref.getUTCMonth(), ref.getUTCDate()),
  );
  return toIsoDateUtc(d);
}

export default function BacktestPage() {
  // ---------- watchlist ----------
  const [chartLists, setChartLists] = useState<ChartList[]>([]);
  const [activeSymbol, setActiveSymbol] = useState<string>("SPY");
  const [customTicker, setCustomTicker] = useState("");

  // ---------- run parameters ----------
  const [stepDays, setStepDays] = useState<number>(5);
  const [sgovYield, setSgovYield] = useState<number>(0.04);

  // ---------- contribution mode (lump sum vs paycheck DCA) ----------
  const [mode, setMode] = useState<"lump" | "dca">("lump");
  const [startCapital, setStartCapital] = useState<string>("10000");
  const [contributionAmount, setContributionAmount] = useState<string>("1000");
  const [contributionFreq, setContributionFreq] = useState<ContributionFreqKey>("biweekly");

  // ---------- dynamic window (Day 0) ----------
  // Default "5Y" preset; `startDate` starts empty during SSR and is seeded on
  // mount so server (UTC) and client (local TZ) never produce a hydration diff.
  const [windowPreset, setWindowPreset] = useState<string>("5Y");
  const [startDate, setStartDate] = useState<string>("");
  const [endDate, setEndDate] = useState<string>("");

  // ---------- report state ----------
  const [report, setReport] = useState<BacktestReport | null>(null);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Track the latest run so stale responses are discarded.
  const runGenRef = useRef(0);
  // Remember which params the displayed report was produced with (for Retry).
  const lastParamsRef = useRef<{
    symbol: string;
    step: number;
    sgovYield: number;
    startDate: string;
    endDate: string;
    dca: DcaParams | null;
  }>({
    symbol: "SPY",
    step: 5,
    sgovYield: 0.04,
    startDate: "",
    endDate: "",
    dca: null,
  });

  // ---------- legend visibility ----------
  const [hiddenVariants, setHiddenVariants] = useState<Set<string>>(new Set());

  // ---------- theme sync ----------
  const [isDark, setIsDark] = useState(false);
  useEffect(() => {
    const sync = () =>
      setIsDark(document.documentElement.dataset.theme === "dark");
    sync();
    window.addEventListener("chan-theme-change", sync);
    return () => window.removeEventListener("chan-theme-change", sync);
  }, []);

  // ---------- load watchlist on mount; auto-run the default SPY backtest ----------
  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const res = await fetchChartLists();
        if (cancelled) return;
        setChartLists(res.chartlists);
      } catch {
        // Watchlist load failure is non-fatal: SPY still runs below.
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const runBacktest = useCallback(
    async (
      symbol: string,
      step: number,
      yieldPct: number,
      start?: string,
      end?: string,
      dca?: DcaParams,
    ) => {
      const trimmed = symbol.trim().toUpperCase();
      if (!trimmed) return;
      runGenRef.current += 1;
      const gen = runGenRef.current;
      lastParamsRef.current = {
        symbol: trimmed,
        step,
        sgovYield: yieldPct,
        startDate: start ?? "",
        endDate: end ?? "",
        dca: dca ?? null,
      };
      setRunning(true);
      setError(null);
      try {
        const res = await fetchBacktest(trimmed, {
          step,
          sgovYield: yieldPct,
          initialCapital: dca ? dca.initialCapital : undefined,
          contributionAmount: dca ? dca.contributionAmount : undefined,
          contributionFreq: dca ? dca.contributionFreq : undefined,
          startDate: start ?? "",
          endDate: end ?? "",
        });
        if (gen !== runGenRef.current) return; // stale; discard
        setReport(res);
        setActiveSymbol(trimmed);
      } catch (err) {
        if (gen !== runGenRef.current) return;
        setReport(null);
        setError(err instanceof Error ? err.message : "backtest failed");
      } finally {
        if (gen === runGenRef.current) setRunning(false);
      }
    },
    [],
  );

  /** Build the DCA params from current state (or explicit overrides for
   *  handlers that change the mode/frequency and re-run immediately). */
  const dcaParams = useCallback(
    (overrides?: { mode?: "lump" | "dca"; contributionFreq?: ContributionFreqKey }) => {
      const m = overrides?.mode ?? mode;
      if (m !== "dca") return undefined;
      return {
        initialCapital: Math.max(0, Number(startCapital) || 0),
        contributionAmount: Math.max(0, Number(contributionAmount) || 0),
        contributionFreq: overrides?.contributionFreq ?? contributionFreq,
      } satisfies DcaParams;
    },
    [mode, startCapital, contributionAmount, contributionFreq],
  );

  // Initial mount: seed the 5Y start date client-side (hydration-safe) and
  // auto-run SPY with the default parameters.
  const bootedRef = useRef(false);
  useEffect(() => {
    if (bootedRef.current) return;
    bootedRef.current = true;
    const initialStart = presetStartDate(5);
    setStartDate(initialStart);
    void runBacktest("SPY", 5, 0.04, initialStart, "");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runBacktest]);

  // ---------- watchlist symbols (active list) ----------
  const activeList = useMemo(() => chartLists[0] ?? null, [chartLists]);
  const watchSymbols = useMemo(() => {
    const syms = activeList?.symbols ?? [];
    return syms.length > 0 ? syms : ["SPY"];
  }, [activeList]);

  // ---------- chart ----------
  const chartContainerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  // Both series per variant so legend toggles and theme switches can update
  // the equity line AND its drawdown line together without a chart rebuild.
  const seriesMapRef = useRef<
    Map<string, { equity: ISeriesApi<"Line">; drawdown: ISeriesApi<"Line"> }>
  >(new Map());
  // Mirrors of `isDark` / `hiddenVariants` for the chart-creation effect, which
  // deliberately only depends on `report` (theme/visibility are applied live to
  // stored series by the effect below).
  const isDarkRef = useRef(isDark);
  isDarkRef.current = isDark;
  const hiddenRef = useRef(hiddenVariants);
  hiddenRef.current = hiddenVariants;

  // Build the synchronized 2-pane chart (equity + underwater drawdown) whenever
  // new report data arrives.
  useEffect(() => {
    const el = chartContainerRef.current;
    if (!el || !report) return;

    const pal = chartPalette(isDarkRef.current);
    const chart = createChart(el, {
      width: el.clientWidth || 800,
      height: 480,
      layout: {
        background: { type: ColorType.Solid, color: pal.bg },
        textColor: pal.text,
        fontSize: 11,
      },
      grid: {
        vertLines: { color: pal.grid },
        horzLines: { color: pal.grid },
      },
      rightPriceScale: {
        borderColor: pal.border,
        scaleMargins: { top: 0.08, bottom: 0.08 },
      },
      timeScale: {
        borderColor: pal.border,
        rightOffset: 4,
      },
      // NOTE: no global `localization.priceFormatter` here — it would override
      // the per-series custom "%" formatter on the drawdown pane. Pane 0 keeps
      // the default right-scale formatting for portfolio dollars.
    });
    chartRef.current = chart;

    const map = new Map<
      string,
      { equity: ISeriesApi<"Line">; drawdown: ISeriesApi<"Line"> }
    >();
    let firstDrawdown: ISeriesApi<"Line"> | null = null;

    for (const result of report.results) {
      const color = variantColor(result.variant.name, isDarkRef.current);

      // Pane 0: equity curve ($).
      const equity = chart.addSeries(
        LineSeries,
        {
          color,
          lineWidth: 2,
          priceLineVisible: false,
          lastValueVisible: true,
          title: result.variant.name,
          visible: !hiddenRef.current.has(result.variant.name),
        },
        0,
      );
      equity.setData(
        result.equity_curve.map((pt) => ({
          time: pt.date as `${number}-${number}-${number}`,
          value: pt.equity,
        })),
      );

      // Pane 1: underwater drawdown (%), plotted negative so it hangs cleanly
      // downwards from the 0% baseline.
      const drawdown = chart.addSeries(
        LineSeries,
        {
          color,
          lineWidth: 1,
          priceLineVisible: false,
          lastValueVisible: true,
          title: result.variant.name,
          priceFormat: {
            type: "custom",
            formatter: (v: number) => `${v.toFixed(1)}%`,
            minMove: 0.1,
          },
          visible: !hiddenRef.current.has(result.variant.name),
        },
        1,
      );
      drawdown.setData(
        result.equity_curve.map((pt) => ({
          time: pt.date as `${number}-${number}-${number}`,
          value: -Math.abs(pt.drawdown_pct),
        })),
      );

      map.set(result.variant.name, { equity, drawdown });
      if (!firstDrawdown) firstDrawdown = drawdown;
    }
    seriesMapRef.current = map;

    // Subtle dashed 0% reference line on the drawdown pane.
    firstDrawdown?.createPriceLine({
      price: 0,
      color: "#94a3b8",
      lineWidth: 1,
      lineStyle: LineStyle.Dashed,
      title: "0%",
    });

    // Paycheck DCA mode: subtle dashed cost-basis baseline on the equity pane
    // so every strategy's portfolio value can be compared against the total
    // capital contributed (initial deposit + paychecks) at each date.
    if ((report.contribution_amount ?? 0) > 0 && report.results.length > 0) {
      const contributed = chart.addSeries(
        LineSeries,
        {
          color: isDarkRef.current ? "#8e8e93" : "#a1a1a6",
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          priceLineVisible: false,
          lastValueVisible: false,
          title: "Total Contributed",
        },
        0,
      );
      contributed.setData(
        report.results[0].equity_curve.map((pt) => ({
          time: pt.date as `${number}-${number}-${number}`,
          value: pt.contributed ?? 0,
        })),
      );
    }

    // Pane 0 (equity) gets most of the vertical space; pane 1 (drawdown) a strip.
    const panes = chart.panes();
    panes[0]?.setStretchFactor(2.4);
    panes[1]?.setStretchFactor(1.0);

    const onResize = () => {
      if (chartContainerRef.current) {
        chart.applyOptions({ width: chartContainerRef.current.clientWidth });
      }
    };
    window.addEventListener("resize", onResize);

    return () => {
      window.removeEventListener("resize", onResize);
      chart.remove();
      chartRef.current = null;
      seriesMapRef.current = new Map();
    };
  }, [report]);

  // Legend toggles hide/show BOTH the equity and drawdown line of a variant;
  // theme switches re-color BOTH lines live — no chart recreation.
  useEffect(() => {
    if (!report) return;
    for (const r of report.results) {
      const pair = seriesMapRef.current.get(r.variant.name);
      if (!pair) continue;
      const visible = !hiddenVariants.has(r.variant.name);
      const color = variantColor(r.variant.name, isDark);
      pair.equity.applyOptions({ visible, color });
      pair.drawdown.applyOptions({ visible, color });
    }
  }, [report, hiddenVariants, isDark]);

  // ---------- derived display state ----------
  const dcaActive =
    (report?.contribution_amount ?? 0) > 0 &&
    (report?.contribution_freq ?? "none") !== "none";

  // ---------- derived table highlights ----------
  const { bestSharpeName, bestMaxDdName } = useMemo(() => {
    if (!report) return { bestSharpeName: null, bestMaxDdName: null };
    let bestSharpe: string | null = null;
    let bestSharpeVal = -Infinity;
    let bestMaxDd: string | null = null;
    let bestMaxDdVal = Infinity;
    for (const r of report.results) {
      if (r.sharpe_ratio > bestSharpeVal) {
        bestSharpeVal = r.sharpe_ratio;
        bestSharpe = r.variant.name;
      }
      // max_drawdown_pct is a positive percentage; lowest wins.
      if (r.max_drawdown_pct < bestMaxDdVal) {
        bestMaxDdVal = r.max_drawdown_pct;
        bestMaxDd = r.variant.name;
      }
    }
    return { bestSharpeName: bestSharpe, bestMaxDdName: bestMaxDd };
  }, [report]);

  const toggleVariant = (name: string) => {
    setHiddenVariants((prev) => {
      const next = new Set(prev);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return next;
    });
  };

  return (
    <div className="stack" style={{ gap: 16 }}>
      {/* ================= control bar ================= */}
      <div className="card" style={{ padding: "12px 16px" }}>
        <div className="row" style={{ gap: 10 }}>
          {/* watchlist symbol buttons */}
          <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
            {watchSymbols.map((sym) => (
              <button
                key={sym}
                type="button"
                className={sym === activeSymbol ? "btn primary" : "btn"}
                style={{ padding: "4px 10px", fontSize: 12.5 }}
                onClick={() => {
                  setActiveSymbol(sym);
                  setCustomTicker("");
                  void runBacktest(sym, stepDays, sgovYield, startDate, endDate, dcaParams());
                }}
              >
                {sym}
              </button>
            ))}
          </div>

          {/* custom ticker input */}
          <input
            className="input mono"
            style={{ width: 110, textTransform: "uppercase" }}
            placeholder="Ticker…"
            aria-label="Custom ticker symbol"
            value={customTicker}
            onChange={(e) => setCustomTicker(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                void runBacktest(customTicker, stepDays, sgovYield, startDate, endDate, dcaParams());
              }
            }}
          />

          <span className="header-spacer" />

          {/* walk-forward step */}
          <label className="muted" style={{ fontSize: 12 }}>
            Step
          </label>
          <div className="seg-control">
            {STEP_OPTIONS.map((opt) => (
              <button
                key={opt.key}
                type="button"
                className={stepDays === opt.key ? "seg-btn active" : "seg-btn"}
                onClick={() => setStepDays(opt.key)}
              >
                {opt.label}
              </button>
            ))}
          </div>

          {/* Cash / T-Bills yield (T-Bills, money market, or SGOV-like ETF) */}
          <label className="muted" style={{ fontSize: 12 }}>
            Cash Yield
          </label>
          <div className="seg-control">
            {SGOV_OPTIONS.map((opt) => (
              <button
                key={opt.key}
                type="button"
                className={sgovYield === opt.key ? "seg-btn active" : "seg-btn"}
                onClick={() => setSgovYield(opt.key)}
              >
                {opt.label}
              </button>
            ))}
          </div>

          <button
            className="btn primary"
            disabled={running}
            onClick={() =>
              void runBacktest(
                customTicker.trim() ? customTicker : activeSymbol,
                stepDays,
                sgovYield,
                startDate,
                endDate,
                dcaParams(),
              )
            }
          >
            {running ? "Running…" : "Run Backtest"}
          </button>
        </div>

        {/* ---------- Contribution mode: Lump Sum vs Paycheck DCA ---------- */}
        <div
          className="row"
          style={{
            borderTop: "1px solid var(--line-soft)",
            paddingTop: 10,
            marginTop: 10,
            gap: 10,
            flexWrap: "wrap",
          }}
        >
          <label className="muted" style={{ fontSize: 12 }}>
            Mode
          </label>
          <div className="seg-control">
            <button
              type="button"
              className={mode === "lump" ? "seg-btn active" : "seg-btn"}
              onClick={() => {
                if (mode === "lump") return;
                setMode("lump");
                void runBacktest(
                  customTicker.trim() ? customTicker : activeSymbol,
                  stepDays,
                  sgovYield,
                  startDate,
                  endDate,
                  undefined,
                );
              }}
            >
              Lump Sum ($100k)
            </button>
            <button
              type="button"
              className={mode === "dca" ? "seg-btn active" : "seg-btn"}
              onClick={() => {
                if (mode === "dca") return;
                setMode("dca");
                void runBacktest(
                  customTicker.trim() ? customTicker : activeSymbol,
                  stepDays,
                  sgovYield,
                  startDate,
                  endDate,
                  dcaParams({ mode: "dca" }),
                );
              }}
            >
              Paycheck DCA
            </button>
          </div>

          {mode === "dca" && (
            <>
              <label className="muted" style={{ fontSize: 12 }}>
                Start $
              </label>
              <input
                type="number"
                className="input mono"
                style={{ width: 92 }}
                aria-label="Starting capital in dollars"
                value={startCapital}
                min={0}
                step={500}
                onChange={(e) => setStartCapital(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    void runBacktest(
                      customTicker.trim() ? customTicker : activeSymbol,
                      stepDays,
                      sgovYield,
                      startDate,
                      endDate,
                      dcaParams(),
                    );
                  }
                }}
              />

              <label className="muted" style={{ fontSize: 12 }}>
                Add $
              </label>
              <input
                type="number"
                className="input mono"
                style={{ width: 92 }}
                aria-label="Paycheck contribution amount in dollars per period"
                value={contributionAmount}
                min={0}
                step={100}
                onChange={(e) => setContributionAmount(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    void runBacktest(
                      customTicker.trim() ? customTicker : activeSymbol,
                      stepDays,
                      sgovYield,
                      startDate,
                      endDate,
                      dcaParams(),
                    );
                  }
                }}
              />

              <div className="seg-control">
                {FREQ_OPTIONS.map((opt) => (
                  <button
                    key={opt.key}
                    type="button"
                    className={contributionFreq === opt.key ? "seg-btn active" : "seg-btn"}
                    onClick={() => {
                      setContributionFreq(opt.key);
                      void runBacktest(
                        customTicker.trim() ? customTicker : activeSymbol,
                        stepDays,
                        sgovYield,
                        startDate,
                        endDate,
                        dcaParams({ contributionFreq: opt.key }),
                      );
                    }}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </>
          )}
        </div>

        {/* ---------- Date Range / Day 0 window controls ---------- */}
        <div
          className="row"
          style={{
            borderTop: "1px solid var(--line-soft)",
            paddingTop: 10,
            marginTop: 10,
            gap: 10,
            flexWrap: "wrap",
          }}
        >
          <label className="muted" style={{ fontSize: 12 }}>
            Window
          </label>
          <div className="seg-control">
            {WINDOW_PRESETS.map((opt) => (
              <button
                key={opt.key}
                type="button"
                className={windowPreset === opt.key ? "seg-btn active" : "seg-btn"}
                onClick={() => {
                  const start = presetStartDate(opt.years, report?.max_end_date);
                  setWindowPreset(opt.key);
                  setStartDate(start);
                  setEndDate("");
                  void runBacktest(
                    customTicker.trim() ? customTicker : activeSymbol,
                    stepDays,
                    sgovYield,
                    start,
                    "",
                    dcaParams(),
                  );
                }}
              >
                {opt.label}
              </button>
            ))}
          </div>

          <label className="muted" style={{ fontSize: 12 }}>
            From
          </label>
          <input
            type="date"
            className="input mono"
            aria-label="Window start date (Day 0)"
            value={startDate}
            min={report?.min_start_date ?? undefined}
            max={endDate || report?.max_end_date || undefined}
            onChange={(e) => {
              setStartDate(e.target.value);
              setWindowPreset("custom");
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                void runBacktest(
                  customTicker.trim() ? customTicker : activeSymbol,
                  stepDays,
                  sgovYield,
                  startDate,
                  endDate,
                  dcaParams(),
                );
              }
            }}
          />

          <label className="muted" style={{ fontSize: 12 }}>
            To
          </label>
          <input
            type="date"
            className="input mono"
            aria-label="Window end date (empty = latest bar)"
            value={endDate}
            min={startDate || report?.min_start_date || undefined}
            max={report?.max_end_date ?? undefined}
            onChange={(e) => {
              setEndDate(e.target.value);
              setWindowPreset("custom");
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                void runBacktest(
                  customTicker.trim() ? customTicker : activeSymbol,
                  stepDays,
                  sgovYield,
                  startDate,
                  endDate,
                  dcaParams(),
                );
              }
            }}
          />
        </div>
      </div>

      {/* ================= equity curve chart ================= */}
      <div className="card">
        <div className="card-title">Equity Curve &amp; Underwater Drawdown (%)</div>
        <p className="muted" style={{ fontSize: 12, marginBottom: 10 }}>
          Top: portfolio value ({dcaActive
            ? `$${(report?.initial_capital ?? 100000).toLocaleString("en-US")} start + $${(report?.contribution_amount ?? 0).toLocaleString("en-US")} ${(report?.contribution_freq ?? "").toLowerCase()} paychecks`
            : "$100k start"}) · Bottom: peak-to-trough drawdown (%)
        </p>

        {/* clickable legend toggles */}
        {report && (
          <div className="row" style={{ gap: 6, flexWrap: "wrap", marginBottom: 10 }}>
            {report.results.map((r) => {
              const hidden = hiddenVariants.has(r.variant.name);
              return (
                <button
                  key={r.variant.name}
                  type="button"
                  className="btn"
                  style={{
                    padding: "3px 10px",
                    fontSize: 12,
                    opacity: hidden ? 0.45 : 1,
                    textDecoration: hidden ? "line-through" : "none",
                  }}
                  aria-pressed={!hidden}
                  title={r.variant.description}
                  onClick={() => toggleVariant(r.variant.name)}
                >
                  <span
                    aria-hidden
                    style={{
                      display: "inline-block",
                      width: 10,
                      height: 10,
                      borderRadius: 3,
                      marginRight: 6,
                      verticalAlign: -1,
                      background: variantColor(r.variant.name, isDark),
                    }}
                  />
                  {r.variant.name}
                </button>
              );
            })}
          </div>
        )}

        {running && !report && (
          <p className="muted" style={{ padding: "40px 0", textAlign: "center" }}>
            Running walk-forward backtest…
          </p>
        )}

        {!running && error && (
          <div className="stack" style={{ gap: 8, padding: "24px 0" }}>
            <p style={{ color: "var(--down)", fontSize: 13 }}>{error}</p>
            <button
              className="btn"
              style={{ alignSelf: "flex-start" }}
              onClick={() => {
                const lp = lastParamsRef.current;
                void runBacktest(
                  lp.symbol,
                  lp.step,
                  lp.sgovYield,
                  lp.startDate,
                  lp.endDate,
                  lp.dca ?? undefined,
                );
              }}
            >
              Retry
            </button>
          </div>
        )}

        {report && (
          <div ref={chartContainerRef} style={{ height: 480, minWidth: 0 }} />
        )}
      </div>

      {/* ================= variant comparison table ================= */}
      {report && (
        <div className="card">
          <div
            className="card-title"
            style={{ marginBottom: 12, textTransform: "none", letterSpacing: 0 }}
          >
            <span className="mono" style={{ fontWeight: 700, fontSize: 14 }}>
              {report.symbol}
            </span>{" "}
            <span className="muted" style={{ fontSize: 12.5 }}>
              ({report.start_date} → {report.end_date}) ·{" "}
              {report.bars_evaluated} evaluation points · Cash / T-Bills{" "}
              {(report.sgov_annual_yield * 100).toFixed(1)}%
            </span>{" "}
            {dcaActive && (
              <span className="badge up">
                Total Contributed: $
                {(report.results[0]?.total_contributed ??
                  report.initial_capital ??
                  0
                ).toLocaleString("en-US", { maximumFractionDigits: 0 })}
              </span>
            )}
          </div>

          <div className="md-report-table-wrap" style={{ margin: 0 }}>
            <table className="md-report-table">
              <thead>
                <tr>
                  <th>Variant</th>
                  <th>Return</th>
                  <th>CAGR</th>
                  <th>XIRR</th>
                  <th>MaxDD</th>
                  <th>Sharpe</th>
                  <th>Calmar</th>
                  <th>Ending ($)</th>
                  <th>Time in Mkt</th>
                  <th>Def Exits</th>
                  <th>Whipsaws</th>
                </tr>
              </thead>
              <tbody>
                {report.results.map((r) => (
                  <tr key={r.variant.name}>
                    <td
                      title={
                        dcaActive && r.variant.name === "buy_and_hold"
                          ? `${r.variant.description} (Passive DCA)`
                          : r.variant.description
                      }
                    >
                      <span
                        aria-hidden
                        style={{
                          display: "inline-block",
                          width: 8,
                          height: 8,
                          borderRadius: 2,
                          marginRight: 7,
                          verticalAlign: 0,
                          background: variantColor(r.variant.name, isDark),
                        }}
                      />
                      <span className="mono" style={{ fontSize: 12 }}>
                        {dcaActive && r.variant.name === "buy_and_hold"
                          ? "buy_and_hold (Passive DCA)"
                          : r.variant.name}
                      </span>
                    </td>
                    <td
                      className="mono"
                      style={{
                        color:
                          r.total_return_pct >= 0 ? "var(--up)" : "var(--down)",
                        fontWeight: 600,
                      }}
                    >
                      {r.total_return_pct.toFixed(1)}%
                    </td>
                    <td className="mono">{r.cagr_pct.toFixed(2)}%</td>
                    <td
                      className="mono"
                      style={
                        r.xirr_pct == null
                          ? undefined
                          : { color: r.xirr_pct >= 0 ? "var(--up)" : "var(--down)" }
                      }
                    >
                      {r.xirr_pct != null
                        ? `${r.xirr_pct >= 0 ? "+" : ""}${r.xirr_pct.toFixed(2)}%`
                        : "—"}
                    </td>
                    <td
                      className="mono"
                      style={
                        r.variant.name === bestMaxDdName
                          ? { color: "var(--up)", fontWeight: 700 }
                          : undefined
                      }
                    >
                      {r.max_drawdown_pct.toFixed(1)}%
                    </td>
                    <td
                      className="mono"
                      style={
                        r.variant.name === bestSharpeName
                          ? { color: "var(--up)", fontWeight: 700 }
                          : undefined
                      }
                    >
                      {r.sharpe_ratio.toFixed(2)}
                    </td>
                    <td className="mono">{r.calmar_ratio.toFixed(2)}</td>
                    <td className="mono">
                      {r.ending_value != null
                        ? `$${r.ending_value.toLocaleString("en-US", { maximumFractionDigits: 0 })}`
                        : "—"}
                    </td>
                    <td className="mono">{r.time_in_market_pct.toFixed(1)}%</td>
                    <td className="mono">{r.defensive_switches}</td>
                    <td className="mono">{r.whipsaw_exits}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <p className="muted" style={{ fontSize: 11.5, marginTop: 10 }}>
            Highest Sharpe and lowest Max Drawdown highlighted in green. Zero
            lookahead: each evaluation point only uses data available at that
            bar; cash parked in T-Bills / money market funds (e.g., SGOV)
            accrues the configured Cash Yield.
            {dcaActive &&
              " In paycheck DCA mode, CAGR is time-weighted (deposit-free NAV) while XIRR is the money-weighted return on all contributed capital."}
          </p>
        </div>
      )}
    </div>
  );
}
