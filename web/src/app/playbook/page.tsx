"use client";

/**
 * Dedicated Portfolio & Tax Playbook page with three top-level tabs:
 *  1. Personal Planner (default) — 100% browser-local rebalance planner
 *     (`<PortfolioPlanner/>`); no personal number ever leaves the device.
 *  2. RSU Unwind — browser-local RSU tax-lot bucketing & tax-neutral pairing
 *     (`<RsuUnwindTool/>`).
 *  3. Watchlist & Rules Reference — the original playbook content, intact:
 *     a. Live Watchlist Allocation & Account Routing (per-symbol table fed by
 *        the backend rules engine: regime, radar badge, target allocation,
 *        account routing, action).
 *     b. Three-Layer Filter & Regime Caps.
 *     c. Strategy Modes (parameter-driven, no age guardrails).
 *     d. Tax-Location Routing & Defensive Waterfall.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import PortfolioPlanner from "@/components/PortfolioPlanner";
import RsuUnwindTool from "@/components/RsuUnwindTool";
import {
  fetchChanStructure,
  fetchChartLists,
  formatRadarBadge,
  type ChartList,
  type TickerAnalysis,
} from "@/lib/api";

type PlaybookTab = "planner" | "rsu" | "reference";

const REGIME_LABEL: Record<string, string> = {
  weekly_uptrend: "Weekly Uptrend",
  weekly_zhongshu_chop: "Weekly Consolidation (盘整)",
  weekly_downtrend: "Weekly Downtrend (Defensive)",
};

const REGIME_BADGE_CLASS: Record<string, string> = {
  weekly_uptrend: "badge up",
  weekly_zhongshu_chop: "badge neutral",
  weekly_downtrend: "badge down",
};

type RowState =
  | { status: "loading" }
  | { status: "error"; message: string }
  | { status: "ready"; analysis: TickerAnalysis };

export default function PlaybookPage() {
  // ---------- top-level tab (Personal Planner is the default) ----------
  const [tab, setTab] = useState<PlaybookTab>("planner");

  // ---------- chartlists ----------
  const [chartLists, setChartLists] = useState<ChartList[]>([]);
  const [activeListName, setActiveListName] = useState<string | null>(null);
  const [listsLoading, setListsLoading] = useState(true);
  const [listsError, setListsError] = useState<string | null>(null);

  // ---------- per-symbol Chan analyses ----------
  const [rows, setRows] = useState<Record<string, RowState>>({});

  const loadChartLists = useCallback(async () => {
    setListsLoading(true);
    setListsError(null);
    try {
      const res = await fetchChartLists();
      setChartLists(res.chartlists);
      setActiveListName((prev) =>
        prev && res.chartlists.some((l) => l.name === prev)
          ? prev
          : (res.chartlists[0]?.name ?? null),
      );
    } catch (err) {
      setListsError(
        err instanceof Error ? err.message : "failed to load chartlists",
      );
    } finally {
      setListsLoading(false);
    }
  }, []);

  // Load chartlists on mount; default to the first list.
  useEffect(() => {
    void loadChartLists();
  }, [loadChartLists]);

  const activeList = useMemo(
    () => chartLists.find((l) => l.name === activeListName) ?? null,
    [chartLists, activeListName],
  );

  // Fetch Chan structure for every symbol of the active list in parallel.
  useEffect(() => {
    if (!activeList || activeList.symbols.length === 0) {
      setRows({});
      return;
    }
    let cancelled = false;
    setRows(
      Object.fromEntries(
        activeList.symbols.map((sym) => [sym, { status: "loading" } as const]),
      ),
    );
    (async () => {
      const results = await Promise.allSettled(
        activeList.symbols.map((sym) => fetchChanStructure(sym)),
      );
      if (cancelled) return;
      const next: Record<string, RowState> = {};
      activeList.symbols.forEach((sym, i) => {
        const r = results[i];
        next[sym] =
          r.status === "fulfilled"
            ? { status: "ready", analysis: r.value }
            : {
                status: "error",
                message:
                  r.reason instanceof Error
                    ? r.reason.message
                    : String(r.reason),
              };
      });
      setRows(next);
    })();
    return () => {
      cancelled = true;
    };
  }, [activeList]);

  const activeSymbols = activeList?.symbols ?? [];

  return (
    <div className="stack" style={{ gap: 16 }}>
      {/* ---- Page header ---- */}
      <div>
        <h1 style={{ fontSize: 22, fontWeight: 700 }}>
          Portfolio &amp; Tax Playbook
        </h1>
        <p className="muted" style={{ marginTop: 4 }}>
          Long-term allocation, regime caps, strategy modes, and tax-location
          routing. Live per-symbol directives come from the Chan Theory rules
          engine.
        </p>
      </div>

      {/* ---- Top-level tab switch (Apple segmented control) ---- */}
      <div className="seg-control" style={{ alignSelf: "flex-start" }}>
        <button
          type="button"
          className={tab === "planner" ? "seg-btn active" : "seg-btn"}
          onClick={() => setTab("planner")}
        >
          Personal Planner
        </button>
        <button
          type="button"
          className={tab === "rsu" ? "seg-btn active" : "seg-btn"}
          onClick={() => setTab("rsu")}
        >
          RSU Unwind
        </button>
        <button
          type="button"
          className={tab === "reference" ? "seg-btn active" : "seg-btn"}
          onClick={() => setTab("reference")}
        >
          Watchlist &amp; Rules Reference
        </button>
      </div>

      {tab === "planner" && <PortfolioPlanner />}
      {tab === "rsu" && <RsuUnwindTool />}

      {tab === "reference" && (
        <>
      {/* ---- Section 1: Live Watchlist Allocation & Account Routing ---- */}
      <div className="card">
        <div className="card-title">
          Live Watchlist Allocation &amp; Account Routing
        </div>

        <div className="row" style={{ marginBottom: 12 }}>
          <label className="muted" style={{ fontSize: 13 }} htmlFor="playbook-list">
            ChartList
          </label>
          <select
            id="playbook-list"
            className="input"
            value={activeListName ?? ""}
            disabled={listsLoading || chartLists.length === 0}
            onChange={(e) => setActiveListName(e.target.value || null)}
          >
            {chartLists.length === 0 && (
              <option value="">— no chartlists —</option>
            )}
            {chartLists.map((list) => (
              <option key={list.name} value={list.name}>
                {list.name} ({list.symbols.length})
              </option>
            ))}
          </select>
          {activeList?.description && (
            <span className="muted" style={{ fontSize: 12 }}>
              {activeList.description}
            </span>
          )}
        </div>

        {listsLoading && <p className="muted">Loading chartlists…</p>}

        {!listsLoading && listsError && (
          <div className="stack" style={{ gap: 8 }}>
            <p style={{ color: "var(--down)", fontSize: 13 }}>{listsError}</p>
            <button
              className="btn"
              style={{ alignSelf: "flex-start" }}
              onClick={() => void loadChartLists()}
            >
              Retry
            </button>
          </div>
        )}

        {!listsLoading && !listsError && chartLists.length === 0 && (
          <p className="muted">
            No chartlists found. Create one on the Charts page to see live
            allocations here.
          </p>
        )}

        {!listsLoading && !listsError && activeSymbols.length === 0 && (
          <p className="muted">This chartlist has no symbols yet.</p>
        )}

        {activeSymbols.length > 0 && (
          <div className="md-report-table-wrap" style={{ margin: 0 }}>
            <table className="md-report-table">
              <thead>
                <tr>
                  <th>Symbol</th>
                  <th>Weekly Regime</th>
                  <th>Signal</th>
                  <th>Target Allocation</th>
                  <th>Account Routing</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {activeSymbols.map((sym) => {
                  const row = rows[sym];
                  if (!row || row.status === "loading") {
                    return (
                      <tr key={sym}>
                        <td>
                          <Link
                            href={`/?symbol=${encodeURIComponent(sym)}`}
                            className="mono"
                            style={{ fontWeight: 600 }}
                          >
                            {sym}
                          </Link>
                        </td>
                        <td colSpan={5} className="muted">
                          Loading analysis…
                        </td>
                      </tr>
                    );
                  }
                  if (row.status === "error") {
                    return (
                      <tr key={sym}>
                        <td>
                          <Link
                            href={`/?symbol=${encodeURIComponent(sym)}`}
                            className="mono"
                            style={{ fontWeight: 600 }}
                          >
                            {sym}
                          </Link>
                        </td>
                        <td colSpan={5} style={{ color: "var(--down)" }}>
                          {row.message}
                        </td>
                      </tr>
                    );
                  }
                  const a = row.analysis;
                  const badge = formatRadarBadge(a);
                  const d = a.directive;
                  return (
                    <tr key={sym}>
                      <td>
                        <Link
                          href={`/?symbol=${encodeURIComponent(sym)}`}
                          className="mono"
                          style={{ fontWeight: 600 }}
                        >
                          {sym}
                        </Link>
                      </td>
                      <td>
                        <span
                          className={
                            REGIME_BADGE_CLASS[d.macro_regime] ?? "badge neutral"
                          }
                        >
                          {REGIME_LABEL[d.macro_regime] ?? d.macro_regime}
                        </span>
                      </td>
                      <td>
                        <span className={badge.className}>{badge.label}</span>
                      </td>
                      <td className="mono" style={{ whiteSpace: "nowrap" }}>
                        Core {d.target_spy_pct} · Ind {d.target_individual_pct}{" "}
                        · Cash {d.target_sgov_pct}
                      </td>
                      <td>{d.account_routing}</td>
                      <td style={{ fontSize: 12.5 }}>{d.strategy_action}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* ---- Sections 2 & 3 ---- */}
      <div className="grid cols-2">
        {/* Section 2: Three-Layer Filter & Regime Caps */}
        <div className="card">
          <div className="card-title">Three-Layer Filter &amp; Regime Caps</div>
          <div className="stack" style={{ gap: 14, fontSize: 13 }}>
            <div>
              <div className="row" style={{ gap: 6 }}>
                <span className="badge up">Weekly Uptrend</span>
                <span className="muted" style={{ fontSize: 12 }}>
                  price above ZG (中枢上沿)
                </span>
              </div>
              <div className="mono" style={{ marginTop: 6 }}>
                Core Index (SPY/VOO/VTI) 60%–70% · Individual up to profile
                cap · Cash / T-Bills 0%–10%
              </div>
            </div>

            <div>
              <div className="row" style={{ gap: 6 }}>
                <span className="badge neutral">Weekly Consolidation (盘整)</span>
                <span className="muted" style={{ fontSize: 12 }}>
                  price inside ZD–ZG
                </span>
              </div>
              <div className="mono" style={{ marginTop: 6 }}>
                Core Index (SPY/VOO/VTI) 40%–60% · Individual 0%–10% · Cash /
                T-Bills 30%–50%
              </div>
              <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
                Buy dips near support (ZD); trim rallies near resistance (ZG).
              </div>
            </div>

            <div>
              <div className="row" style={{ gap: 6 }}>
                <span className="badge down">Weekly Downtrend (Defensive)</span>
                <span className="muted" style={{ fontSize: 12 }}>
                  Strict Weekly 3rd Sell (三卖) confirmed: break below Weekly ZD
                  + failed Daily bounce
                </span>
              </div>
              <div className="mono" style={{ marginTop: 6 }}>
                Core Index (SPY/VOO/VTI) 0%–20% · Individual 0% · Cash / T-Bills
                80%–100%
              </div>
              <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
                Cash / T-Bills-heavy stance filters V-bottom whipsaws.
              </div>
            </div>
          </div>
        </div>

        {/* Section 3: Strategy Modes */}
        <div className="card">
          <div className="card-title">Strategy Modes (Parameter-Driven, No Age Guardrails)</div>
          <div className="stack" style={{ gap: 14, fontSize: 13 }}>
            <div>
              <strong>Strategy A — Core + Tactical</strong>
              <ul style={{ paddingLeft: 18, marginTop: 6 }}>
                <li>
                  70% Core Index (<span className="mono">SPY/VOO/VTI</span>)
                  stays untouched.
                </li>
                <li>
                  30% tactical sleeve of Core Index / Cash–T-Bills traded in
                  the 401(k) / Roth.
                </li>
                <li>Continuous DCA; no market-timing of the core.</li>
              </ul>
            </div>
            <div>
              <strong>Strategy B — Pure Chan Capital Management</strong>
              <ul style={{ paddingLeft: 18, marginTop: 6 }}>
                <li>
                  Full adherence to the Strict Weekly 3rd Sell exit into Cash /
                  T-Bills (T-Bills/MM/<span className="mono">SGOV</span>).
                </li>
                <li>
                  Pause equity DCA to stockpile cash for major bottoms.
                </li>
                <li>
                  Use consolidation (盘整) swings to reduce cost basis.
                </li>
              </ul>
            </div>
          </div>
        </div>
      </div>

      {/* ---- Section 4: Tax-Location Routing & Defensive Waterfall ---- */}
      <div className="card">
        <div className="card-title">
          Tax-Location Routing &amp; Defensive Waterfall
        </div>
        <div className="grid cols-2">
          <div className="stack" style={{ gap: 10, fontSize: 13 }}>
            <div>
              <strong>Non-Taxable (401(k) / Roth IRA)</strong>
              <p className="muted" style={{ marginTop: 4 }}>
                Route all high-frequency <strong>Daily</strong> Core Index /
                Cash–T-Bills swings and all individual stock trades here.
              </p>
            </div>
            <div>
              <strong>Taxable Account</strong>
              <p className="muted" style={{ marginTop: 4 }}>
                Reserve for low-frequency <strong>Weekly</strong> moves only.
              </p>
            </div>
          </div>
          <div>
            <strong>4-Step Defensive Waterfall (when reducing risk)</strong>
            <ol style={{ paddingLeft: 20, marginTop: 6, fontSize: 13 }}>
              <li>
                Shift tax-advantaged accounts (401(k) / Roth IRA) to Cash /
                T-Bills first.
              </li>
              <li>
                Turn off DRIP in Taxable and route dividends + new cash to Cash
                / T-Bills.
              </li>
              <li>
                If trimming Taxable, use Specific ID (long-term high-cost lots)
                + Tax-Loss Harvesting.
              </li>
              <li>
                Consider Collar hedges on large low-basis unrealized gains
                instead of realizing capital gains tax.
              </li>
            </ol>
          </div>
        </div>
      </div>
        </>
      )}
    </div>
  );
}