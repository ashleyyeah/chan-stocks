"use client";

/**
 * Main dashboard: ChartList toolbar, view-mode toggle (Single-Ticker Deep
 * View vs CandleGlance Grid), timeframe/live-bar controls, and the responsive
 * chart + analysis split.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import AnalysisSidebar from "@/components/AnalysisSidebar";
import CandleGlanceGrid from "@/components/CandleGlanceGrid";
import MultiPaneChart from "@/components/MultiPaneChart";
import WatchlistEditor from "@/components/WatchlistEditor";
import {
  DEFAULT_INDICATOR_SETTINGS,
  indicatorPeriodKey,
  loadIndicatorSettings,
  saveIndicatorSettings,
  toIndicatorQueryParams,
  type IndicatorSettings,
} from "@/lib/indicatorSettings";
import {
  deleteChartList,
  fetchChanStructure,
  fetchChartLists,
  fetchIndicators,
  fetchOhlcv,
  saveChartList,
  syncSymbol,
  type ChartList,
  type IndicatorsResponse,
  type OhlcvResponse,
  type TickerAnalysis,
  type Timeframe,
} from "@/lib/api";

type ViewMode = "deep" | "grid";

const TIMEFRAME_TABS: { key: Timeframe; label: string }[] = [
  { key: "1Month", label: "M" },
  { key: "1Week", label: "W" },
  { key: "1Day", label: "D" },
  { key: "2Hour", label: "2H" },
  { key: "1Hour", label: "1H" },
];

interface DeepData {
  ohlcv: OhlcvResponse;
  indicators: IndicatorsResponse;
  analysis: TickerAnalysis;
}

export default function HomePage() {
  // ---------- chartlists ----------
  const [chartLists, setChartLists] = useState<ChartList[]>([]);
  const [listsLoading, setListsLoading] = useState(true);
  const [listsError, setListsError] = useState<string | null>(null);
  const [activeListName, setActiveListName] = useState<string | null>(null);

  // ---------- view / selection state ----------
  // CandleGlance Grid is the default; `/?symbol=XYZ` deep links switch to
  // Deep View on mount (see requestedSymbolRef below).
  const [viewMode, setViewMode] = useState<ViewMode>("grid");
  const [symbol, setSymbol] = useState<string | null>(null);
  const [timeframe, setTimeframe] = useState<Timeframe>("1Week");
  const [includeLive, setIncludeLive] = useState(false);
  const [refreshNonce, setRefreshNonce] = useState(0);

  // ---------- deep-view data ----------
  const [deepData, setDeepData] = useState<DeepData | null>(null);
  const [deepLoading, setDeepLoading] = useState(false);
  const [deepError, setDeepError] = useState<string | null>(null);
  const [syncing, setSyncing] = useState(false);

  // ---------- infinite pan-left history loading ----------
  const [hasMoreHistory, setHasMoreHistory] = useState(false);
  const [loadingMoreHistory, setLoadingMoreHistory] = useState(false);
  const loadingMoreRef = useRef(false);
  // Incremented whenever the symbol/timeframe/refresh changes so in-flight
  // older-history responses from a stale selection are discarded.
  const loadGenRef = useRef(0);

  // ---------- editable per-indicator settings ----------
  const [indicatorSettings, setIndicatorSettings] = useState<IndicatorSettings>(
    DEFAULT_INDICATOR_SETTINGS,
  );
  const indicatorSettingsRef = useRef<IndicatorSettings>(
    DEFAULT_INDICATOR_SETTINGS,
  );
  const [indHydrated, setIndHydrated] = useState(false);

  useEffect(() => {
    const loaded = loadIndicatorSettings();
    indicatorSettingsRef.current = loaded;
    setIndicatorSettings(loaded);
    setIndHydrated(true);
  }, []);

  const onChangeIndicatorSettings = useCallback((next: IndicatorSettings) => {
    indicatorSettingsRef.current = next;
    setIndicatorSettings(next);
    saveIndicatorSettings(next);
  }, []);

  const periodKey = useMemo(
    () => indicatorPeriodKey(indicatorSettings),
    [indicatorSettings],
  );

  // ---------- chartlist editor ----------
  const [editorOpen, setEditorOpen] = useState(false);

  const loadChartLists = useCallback(async (selectName?: string) => {
    setListsLoading(true);
    setListsError(null);
    try {
      const res = await fetchChartLists();
      setChartLists(res.chartlists);
      setActiveListName((prev) => {
        if (selectName) return selectName;
        if (prev && res.chartlists.some((l) => l.name === prev)) return prev;
        return res.chartlists[0]?.name ?? null;
      });
    } catch (err) {
      setListsError(err instanceof Error ? err.message : "failed to load chartlists");
    } finally {
      setListsLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadChartLists();
  }, [loadChartLists]);

  const activeList = useMemo(
    () => chartLists.find((l) => l.name === activeListName) ?? null,
    [chartLists, activeListName],
  );
  const symbols = activeList?.symbols ?? [];

  // Deep-link support: `/?symbol=SPY` (e.g. from the /playbook watchlist).
  // Read on mount via window.location.search (not useSearchParams) so static
  // prerender does not require a Suspense boundary.
  const requestedSymbolRef = useRef<string | null>(null);
  useEffect(() => {
    const requested = new URLSearchParams(window.location.search)
      .get("symbol")
      ?.trim()
      .toUpperCase();
    if (requested) requestedSymbolRef.current = requested;
  }, []);

  // Keep the selected symbol inside the active list, honoring a pending
  // ?symbol= deep-link (selected even when the ticker is not in the list and
  // fetched on demand by /api/chan/{symbol}).
  useEffect(() => {
    const requested = requestedSymbolRef.current;
    if (requested) {
      setSymbol(requested);
      setViewMode("deep");
      // Keep the deep-link selection until the chartlists have arrived, so a
      // late-loading list does not immediately override it.
      if (symbols.length > 0) requestedSymbolRef.current = null;
      return;
    }
    if (symbols.length === 0) {
      setSymbol(null);
      return;
    }
    setSymbol((prev) => (prev && symbols.includes(prev) ? prev : symbols[0]));
  }, [symbols]);

  // ---------- deep-view fetch ----------
  useEffect(() => {
    if (viewMode !== "deep" || !symbol) {
      setDeepData(null);
      return;
    }
    let cancelled = false;
    setDeepLoading(true);
    setDeepError(null);
    loadGenRef.current += 1; // discard any in-flight older-history loads
    setLoadingMoreHistory(false);

    const load = async () => {
      try {
        const fetchedKey = indicatorPeriodKey(indicatorSettingsRef.current);
        const [ohlcv, indicators, analysis] = await Promise.all([
          fetchOhlcv(symbol, { timeframe, limit: 400, includeLive }),
          fetchIndicators(symbol, {
            timeframe,
            limit: 400,
            indicatorParams: toIndicatorQueryParams(
              indicatorSettingsRef.current,
            ) as Record<string, number | undefined>,
          }),
          fetchChanStructure(symbol, { includeLive }),
        ]);
        if (cancelled) return;
        loadedPeriodKeyRef.current = fetchedKey;
        setDeepData({ ohlcv, indicators, analysis });
        setHasMoreHistory(Boolean(ohlcv.has_more));
        setLoadingMoreHistory(false);
      } catch (err) {
        if (!cancelled) {
          setDeepData(null);
          setDeepError(err instanceof Error ? err.message : "fetch failed");
        }
      } finally {
        if (!cancelled) setDeepLoading(false);
      }
    };
    void load();
    return () => {
      cancelled = true;
    };
  }, [symbol, timeframe, includeLive, refreshNonce, viewMode]);

  // Recompute only indicator series when the user edits an indicator period
  // (visual-only edits like thresholds/shading/MA toggles skip this effect).
  const loadedPeriodKeyRef = useRef<string | null>(null);
  useEffect(() => {
    if (!indHydrated || viewMode !== "deep" || !symbol || !deepData) return;
    if (loadedPeriodKeyRef.current === periodKey) return;
    loadedPeriodKeyRef.current = periodKey;

    let cancelled = false;
    const barCount = Math.max(400, deepData.ohlcv.bars.length);
    fetchIndicators(symbol, {
      timeframe,
      limit: barCount,
      indicatorParams: toIndicatorQueryParams(
        indicatorSettingsRef.current,
      ) as Record<string, number | undefined>,
    })
      .then((indicators) => {
        if (cancelled) return;
        setDeepData((prev) => (prev ? { ...prev, indicators } : prev));
      })
      .catch((err) => {
        console.warn("Failed to recompute indicators:", err);
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [periodKey, indHydrated, deepData !== null]);

  // ---------- infinite pan-left history loading ----------
  const loadMoreHistory = useCallback(async () => {
    if (!symbol || !deepData || loadingMoreRef.current || !hasMoreHistory) return;
    const oldestTime = deepData.ohlcv.bars[0]?.time;
    if (oldestTime == null) return;

    const gen = loadGenRef.current;
    loadingMoreRef.current = true;
    setLoadingMoreHistory(true);
    try {
      const [olderOhlcv, olderInd] = await Promise.all([
        fetchOhlcv(symbol, { timeframe, limit: 400, before: oldestTime }),
        fetchIndicators(symbol, {
          timeframe,
          limit: 400,
          before: oldestTime,
          indicatorParams: toIndicatorQueryParams(
            indicatorSettingsRef.current,
          ) as Record<string, number | undefined>,
        }),
      ]);
      if (gen !== loadGenRef.current) return; // stale selection; discard
      if (olderOhlcv.bars.length === 0) {
        setHasMoreHistory(false);
        return;
      }
      setDeepData((prev) => {
        if (!prev) return prev;
        // Deduplicate by time key so zero duplicate timestamps are ever passed
        // to Lightweight Charts.
        const existingTimes = new Set(prev.ohlcv.bars.map((b) => b.time));
        const newBars = olderOhlcv.bars.filter((b) => !existingTimes.has(b.time));
        const existingIndTimes = new Set(prev.indicators.series.map((p) => p.time));
        const newSeries = olderInd.series.filter((p) => !existingIndTimes.has(p.time));
        return {
          ...prev,
          ohlcv: {
            ...prev.ohlcv,
            has_more: olderOhlcv.has_more,
            bars: [...newBars, ...prev.ohlcv.bars],
          },
          indicators: {
            ...prev.indicators,
            has_more: olderInd.has_more,
            series: [...newSeries, ...prev.indicators.series],
          },
        };
      });
      setHasMoreHistory(Boolean(olderOhlcv.has_more));
    } catch {
      // Older-history fetch failures are non-fatal; leave the chart as-is.
      console.warn(`Older-history load failed for ${symbol} (${timeframe}).`);
    } finally {
      loadingMoreRef.current = false;
      setLoadingMoreHistory(false);
    }
  }, [symbol, deepData, timeframe, hasMoreHistory]);

  // ---------- refresh (force backend sync, then reload) ----------
  const onRefresh = async () => {
    if (!symbol) return;
    setSyncing(true);
    try {
      await syncSymbol(symbol);
    } catch (err) {
      // Keep the reload going even if the forced sync failed; surface the error.
      console.error(`Sync failed for ${symbol}:`, err);
      setDeepError(err instanceof Error ? err.message : "sync failed");
    } finally {
      setRefreshNonce((n) => n + 1);
      setSyncing(false);
    }
  };

  // ---------- chartlist editor actions ----------
  // Failures propagate to <WatchlistEditor/>, which renders them inline.
  const onSaveChartList = async (data: {
    name: string;
    description: string;
    symbols: string[];
  }) => {
    await saveChartList({
      name: data.name,
      description: data.description,
      symbols: data.symbols,
    });
    setEditorOpen(false);
    await loadChartLists(data.name);
  };

  const onDeleteChartList = async () => {
    if (!activeListName) return;
    await deleteChartList(activeListName);
    setActiveListName(null);
    await loadChartLists();
    setEditorOpen(false);
  };

  // ---------- derived chart props ----------
  const chanForChart = useMemo(() => {
    if (!deepData) return null;
    if (timeframe === "1Month") return deepData.analysis.monthly_chan ?? null;
    if (timeframe === "1Week") return deepData.analysis.weekly_chan;
    if (timeframe === "2Hour") return deepData.analysis.two_hour_chan ?? null;
    if (timeframe === "1Hour") return deepData.analysis.hourly_chan ?? null;
    return deepData.analysis.daily_chan;
  }, [deepData, timeframe]);

  const offlineHint = (
    <p className="muted" style={{ fontSize: 12, marginTop: 6 }}>
      Is the FastAPI backend running? Start it with{" "}
      <code className="mono">uv run chan-stocks serve</code>.
    </p>
  );

  return (
    <div className="stack" style={{ gap: 16 }}>
      {/* ================= top workspace bar ================= */}
      <div className="card" style={{ padding: "10px 14px" }}>
        <div className="row" style={{ gap: 10 }}>
          <select
            className="input"
            value={activeListName ?? ""}
            onChange={(e) => {
              setActiveListName(e.target.value || null);
              setEditorOpen(false);
            }}
            disabled={listsLoading}
          >
            {chartLists.length === 0 && <option value="">— no chartlists —</option>}
            {chartLists.map((l) => (
              <option key={l.name} value={l.name}>
                {l.name} ({l.symbols.length})
              </option>
            ))}
          </select>

          <button
            className="btn"
            onClick={() => setEditorOpen((open) => !open)}
          >
            Edit Watchlist
          </button>

          <span className="header-spacer" />

          {/* view mode toggle (Apple segmented control) */}
          <div className="seg-control">
            <button
              type="button"
              className={viewMode === "grid" ? "seg-btn active" : "seg-btn"}
              onClick={() => setViewMode("grid")}
            >
              CandleGlance Grid
            </button>
            <button
              type="button"
              className={viewMode === "deep" ? "seg-btn active" : "seg-btn"}
              onClick={() => setViewMode("deep")}
            >
              Deep View
            </button>
          </div>
        </div>

        {(listsError || deepError) && (
          <div
            style={{
              marginTop: 10,
              background: "var(--down-bg)",
              border: "1px solid var(--down)",
              borderRadius: 6,
              padding: "8px 12px",
              fontSize: 13,
            }}
          >
            <strong style={{ color: "var(--down)" }}>Backend unreachable.</strong>{" "}
            {listsError ?? deepError}
            {offlineHint}
          </div>
        )}
      </div>

      {/* ================= watchlist editor ================= */}
      {editorOpen && (
        <WatchlistEditor
          key={activeListName ?? "new"}
          initialName={activeList?.name ?? ""}
          initialDescription={activeList?.description ?? ""}
          initialSymbols={symbols}
          canDelete={Boolean(activeListName)}
          onSave={onSaveChartList}
          onDelete={activeListName ? onDeleteChartList : undefined}
          onClose={() => setEditorOpen(false)}
        />
      )}

      {/* ================= main layout ================= */}
      {viewMode === "grid" ? (
        <CandleGlanceGrid
          symbols={symbols}
          onSelectSymbol={(sym) => {
            setSymbol(sym);
            setViewMode("deep");
          }}
        />
      ) : !symbol ? (
        <div className="card">
          <p className="muted">
            {listsLoading
              ? "Loading chartlists…"
              : "No symbols available. Create a ChartList to get started."}
          </p>
        </div>
      ) : (
        <div className="deep-layout">
          <div className="card" style={{ minWidth: 0, padding: "14px 16px" }}>
            {/* Deep View chart control bar: ticker switcher + timeframe/live/refresh.
                Stays visible while loading or on error so the chart is never stuck. */}
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                flexWrap: "wrap",
                gap: 10,
                paddingBottom: 12,
                marginBottom: 12,
                borderBottom: "1px solid var(--line-soft)",
              }}
            >
              <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
                {symbols.map((sym) => (
                  <button
                    key={sym}
                    type="button"
                    className={sym === symbol ? "btn primary" : "btn"}
                    style={{ padding: "4px 10px", fontSize: 12.5 }}
                    onClick={() => setSymbol(sym)}
                  >
                    {sym}
                  </button>
                ))}
              </div>
              <div className="row" style={{ gap: 10 }}>
                <div className="seg-control">
                  {TIMEFRAME_TABS.map((tf) => (
                    <button
                      key={tf.key}
                      type="button"
                      className={
                        timeframe === tf.key ? "seg-btn active" : "seg-btn"
                      }
                      onClick={() => setTimeframe(tf.key)}
                    >
                      {tf.label}
                    </button>
                  ))}
                </div>
                <label className="row" style={{ fontSize: 12, gap: 6 }}>
                  <input
                    type="checkbox"
                    checked={includeLive}
                    onChange={(e) => setIncludeLive(e.target.checked)}
                  />
                  Live Bar
                </label>
                <button
                  className="btn"
                  onClick={() => void onRefresh()}
                  disabled={deepLoading || syncing}
                >
                  {syncing ? "Syncing…" : deepLoading ? "Refreshing…" : "Refresh"}
                </button>
              </div>
            </div>

            {deepLoading && !deepData ? (
              <p className="muted">Loading {symbol}…</p>
            ) : deepData ? (
              <MultiPaneChart
                symbol={symbol}
                timeframe={timeframe}
                bars={deepData.ohlcv.bars}
                series={deepData.indicators.series}
                chan={chanForChart}
                weeklyChan={deepData.analysis.weekly_chan}
                pivots={deepData.analysis.pivots}
                height={640}
                hasMoreHistory={hasMoreHistory}
                loadingMoreHistory={loadingMoreHistory}
                onLoadMoreHistory={loadMoreHistory}
                indicatorSettings={indicatorSettings}
                onChangeIndicatorSettings={onChangeIndicatorSettings}
              />
            ) : deepError ? (
              <div>
                <p style={{ color: "var(--down)", fontSize: 13 }}>
                  Failed to load data for {symbol}.
                </p>
                {offlineHint}
              </div>
            ) : null}
          </div>
          <div style={{ minWidth: 0 }}>
            {deepData ? <AnalysisSidebar analysis={deepData.analysis} /> : null}
          </div>
        </div>
      )}
    </div>
  );
}