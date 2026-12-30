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
  { key: "1Week", label: "W" },
  { key: "1Day", label: "D" },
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
  const [viewMode, setViewMode] = useState<ViewMode>("deep");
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

  // ---------- chartlist editor ----------
  const [editorOpen, setEditorOpen] = useState(false);
  const [editorName, setEditorName] = useState("");
  const [editorDescription, setEditorDescription] = useState("");
  const [editorSymbols, setEditorSymbols] = useState("");
  const [editorBusy, setEditorBusy] = useState(false);
  const [editorError, setEditorError] = useState<string | null>(null);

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
        const [ohlcv, indicators, analysis] = await Promise.all([
          fetchOhlcv(symbol, { timeframe, limit: 400, includeLive }),
          fetchIndicators(symbol, { timeframe, limit: 400 }),
          fetchChanStructure(symbol, { includeLive }),
        ]);
        if (cancelled) return;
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
        fetchIndicators(symbol, { timeframe, limit: 400, before: oldestTime }),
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
  const openEditor = () => {
    setEditorName(activeList?.name ?? "");
    setEditorDescription(activeList?.description ?? "");
    setEditorSymbols(symbols.join(", "));
    setEditorError(null);
    setEditorOpen(true);
  };

  const onSaveChartList = async () => {
    const name = editorName.trim();
    const parsed = editorSymbols
      .split(/[,;\s]+/)
      .map((s) => s.trim().toUpperCase())
      .filter(Boolean);
    if (!name) {
      setEditorError("ChartList name is required.");
      return;
    }
    setEditorBusy(true);
    setEditorError(null);
    try {
      await saveChartList({ name, description: editorDescription, symbols: parsed });
      setEditorOpen(false);
      await loadChartLists(name);
    } catch (err) {
      setEditorError(err instanceof Error ? err.message : "save failed");
    } finally {
      setEditorBusy(false);
    }
  };

  const onDeleteChartList = async () => {
    if (!activeListName) return;
    setEditorBusy(true);
    setEditorError(null);
    try {
      await deleteChartList(activeListName);
      setActiveListName(null);
      await loadChartLists();
      setEditorOpen(false);
    } catch (err) {
      setEditorError(err instanceof Error ? err.message : "delete failed");
    } finally {
      setEditorBusy(false);
    }
  };

  // ---------- derived chart props ----------
  const chanForChart = useMemo(() => {
    if (!deepData) return null;
    if (timeframe === "1Week") return deepData.analysis.weekly_chan;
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
      {/* ================= toolbar ================= */}
      <div className="card" style={{ padding: 12 }}>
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

          <button className="btn" onClick={openEditor}>
            {editorOpen ? "Close Editor" : "+ New / Edit ChartList"}
          </button>

          <span className="header-spacer" />

          {/* view mode toggle (Apple segmented control) */}
          <div className="seg-control">
            <button
              type="button"
              className={viewMode === "deep" ? "seg-btn active" : "seg-btn"}
              onClick={() => setViewMode("deep")}
            >
              Deep View
            </button>
            <button
              type="button"
              className={viewMode === "grid" ? "seg-btn active" : "seg-btn"}
              onClick={() => setViewMode("grid")}
            >
              CandleGlance Grid
            </button>
          </div>
        </div>

        {/* quick ticker pills */}
        {symbols.length > 0 && (
          <div className="row" style={{ marginTop: 10, gap: 6 }}>
            {symbols.map((sym) => (
              <button
                key={sym}
                className={sym === symbol && viewMode === "deep" ? "btn primary" : "btn"}
                style={{ padding: "3px 10px", fontSize: 12 }}
                onClick={() => {
                  setSymbol(sym);
                  setViewMode("deep");
                }}
              >
                {sym}
              </button>
            ))}
          </div>
        )}

        {/* deep-view controls */}
        {viewMode === "deep" && (
          <div className="row" style={{ marginTop: 10, gap: 10 }}>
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
        )}

        {/* inline chartlist editor */}
        {editorOpen && (
          <div
            style={{
              marginTop: 12,
              borderTop: "1px solid var(--line)",
              paddingTop: 12,
            }}
            className="stack"
          >
            <div className="row" style={{ gap: 8 }}>
              <input
                className="input"
                placeholder="ChartList name"
                value={editorName}
                onChange={(e) => setEditorName(e.target.value)}
                style={{ width: 200 }}
              />
              <input
                className="input"
                placeholder="Description (optional)"
                value={editorDescription}
                onChange={(e) => setEditorDescription(e.target.value)}
                style={{ flex: 1, minWidth: 180 }}
              />
            </div>
            <input
              className="input"
              placeholder="Symbols, comma separated (e.g. SPY, QQQ, AAPL)"
              value={editorSymbols}
              onChange={(e) => setEditorSymbols(e.target.value)}
            />
            <div className="row" style={{ gap: 8 }}>
              <button
                className="btn primary"
                onClick={onSaveChartList}
                disabled={editorBusy}
              >
                {editorBusy ? "Saving…" : "Save ChartList"}
              </button>
              {activeListName && (
                <button
                  className="btn"
                  onClick={onDeleteChartList}
                  disabled={editorBusy}
                >
                  Delete “{activeListName}”
                </button>
              )}
            </div>
            {editorError && (
              <p style={{ color: "var(--down)", fontSize: 12 }}>{editorError}</p>
            )}
          </div>
        )}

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
      ) : deepLoading && !deepData ? (
        <div className="card">
          <p className="muted">Loading {symbol}…</p>
        </div>
      ) : deepData ? (
        <div className="deep-layout">
          <div className="card" style={{ minWidth: 0, padding: "14px 16px" }}>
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
            />
          </div>
          <div style={{ minWidth: 0 }}>
            <AnalysisSidebar analysis={deepData.analysis} />
          </div>
        </div>
      ) : deepError ? (
        <div className="card">
          <p style={{ color: "var(--down)", fontSize: 13 }}>
            Failed to load data for {symbol}.
          </p>
          {offlineHint}
        </div>
      ) : null}
    </div>
  );
}