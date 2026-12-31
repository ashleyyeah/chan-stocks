"use client";

/**
 * 100% browser-local portfolio rebalance planner (/playbook → Personal Planner).
 *
 * STRICT PRIVACY: every personal number (account weights, $ balances, tax
 * brackets, RSU tickers/cap) lives only in React state + localStorage and is
 * NEVER sent to the backend or any LLM. The only network calls are the public
 * market-data fetches `fetchChanStructure("SPY")` and
 * `fetchChanStructure(rsuSymbol)` — they carry no personal data. All math runs
 * client-side via `computePortfolioPlan` in `@/lib/portfolioPlanner`.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { fetchChanStructure, type TickerAnalysis } from "@/lib/api";
import {
  clearPortfolioState,
  clearRsuLots,
  computePortfolioPlan,
  defaultPortfolioState,
  loadPortfolioState,
  loadRsuLots,
  macroRegimeLabel,
  regimeTargetsForCoreFloor,
  savePortfolioState,
  type AccountKey,
  type AccountSlice,
  type FederalBracket,
  type InputMode,
  type LocalPortfolioState,
  type PlanNote,
  type PlanTone,
  type StateTaxTier,
} from "@/lib/portfolioPlanner";

const CORE_FLOOR_PRESETS: { floor: number; label: string }[] = [
  { floor: 10, label: "Pure Chan (10%)" },
  { floor: 40, label: "Balanced (40%)" },
  { floor: 70, label: "Core + Tactical (70%)" },
  { floor: 100, label: "Never Sell (100%)" },
];

const FEDERAL_BRACKETS: FederalBracket[] = [12, 22, 24, 32, 35, 37];
const STATE_TIERS: { tier: StateTaxTier; label: string }[] = [
  { tier: 0, label: "0% None" },
  { tier: 5, label: "~5% Med" },
  { tier: 10, label: "~10% High" },
];

const TONE_COLOR: Record<PlanTone, string> = {
  up: "var(--up)",
  neutral: "var(--fg-2)",
  dev: "var(--dev)",
  down: "var(--down)",
  accent: "var(--accent)",
};

function fmtMoney(n: number): string {
  return `$${Math.round(n).toLocaleString("en-US")}`;
}

function fmtPrice(v: number | null | undefined): string {
  return v == null || !Number.isFinite(v) ? "—" : `$${v.toFixed(2)}`;
}

function parseNumInput(raw: string): number {
  if (raw.trim() === "") return 0;
  const n = Number(raw);
  return Number.isFinite(n) ? n : 0;
}

/** Small labeled numeric field used across the account input cards. */
function NumField({
  label,
  value,
  onChange,
  prefix,
  suffix,
}: {
  label: string;
  value: number;
  onChange: (n: number) => void;
  prefix?: string;
  suffix?: string;
}) {
  return (
    <label className="stack" style={{ gap: 4 }}>
      <span className="muted" style={{ fontSize: 11.5, fontWeight: 600 }}>
        {label}
      </span>
      <span className="row" style={{ gap: 4, flexWrap: "nowrap" }}>
        {prefix && (
          <span className="muted mono" style={{ fontSize: 12 }}>
            {prefix}
          </span>
        )}
        <input
          className="input mono"
          type="number"
          inputMode="decimal"
          style={{ width: "100%", minWidth: 0, fontSize: 13 }}
          value={Number.isFinite(value) ? value : 0}
          onChange={(e) => onChange(parseNumInput(e.target.value))}
        />
        {suffix && (
          <span className="muted mono" style={{ fontSize: 12 }}>
            {suffix}
          </span>
        )}
      </span>
    </label>
  );
}

/** One account note row: colored dot + bold title + muted body. */
function NoteRow({ note }: { note: PlanNote }) {
  return (
    <div className="row" style={{ gap: 8, alignItems: "flex-start" }}>
      <span
        aria-hidden
        style={{
          width: 8,
          height: 8,
          borderRadius: 4,
          background: TONE_COLOR[note.tone],
          marginTop: 5,
          flexShrink: 0,
        }}
      />
      <div style={{ minWidth: 0 }}>
        <div style={{ fontSize: 12.5, fontWeight: 600 }}>{note.title}</div>
        <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>
          {note.body}
        </div>
      </div>
    </div>
  );
}

export default function PortfolioPlanner() {
  // ---------- local-only state (never leaves the device) ----------
  const [state, setState] = useState<LocalPortfolioState>(
    defaultPortfolioState,
  );
  const [hydrated, setHydrated] = useState(false);

  useEffect(() => {
    setState(loadPortfolioState());
    setHydrated(true);
  }, []);

  useEffect(() => {
    if (hydrated) savePortfolioState(state);
  }, [state, hydrated]);

  // ---------- public market data (SPY + optional RSU ticker) ----------
  const [spyAnalysis, setSpyAnalysis] = useState<TickerAnalysis | null>(null);
  const [spyOffline, setSpyOffline] = useState(false);
  const [rsuAnalysis, setRsuAnalysis] = useState<TickerAnalysis | null>(null);
  const [rsuLoading, setRsuLoading] = useState(false);
  const [rsuError, setRsuError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const res = await fetchChanStructure("SPY");
        if (!cancelled) setSpyAnalysis(res);
      } catch {
        // Backend offline: plan falls back to a neutral regime, no error noise.
        if (!cancelled) setSpyOffline(true);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const fetchRsu = useCallback(async (sym: string) => {
    const clean = sym.trim().toUpperCase();
    if (!clean) {
      setRsuAnalysis(null);
      setRsuError(null);
      return;
    }
    setRsuLoading(true);
    setRsuError(null);
    try {
      const res = await fetchChanStructure(clean);
      setRsuAnalysis(res);
    } catch (err) {
      setRsuAnalysis(null);
      setRsuError(
        err instanceof Error ? err.message : "Failed to load RSU structure",
      );
    } finally {
      setRsuLoading(false);
    }
  }, []);

  // Auto-load the persisted RSU ticker once after hydration.
  const rsuAutoLoadedRef = useRef(false);
  useEffect(() => {
    if (!hydrated || rsuAutoLoadedRef.current) return;
    rsuAutoLoadedRef.current = true;
    if (state.rsuSymbol.trim()) void fetchRsu(state.rsuSymbol);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hydrated]);

  // ---------- live plan (pure client-side math) ----------
  const plan = useMemo(
    () => computePortfolioPlan(state, spyAnalysis, rsuAnalysis),
    [state, spyAnalysis, rsuAnalysis],
  );

  // ---------- state updaters ----------
  const patchState = useCallback((patch: Partial<LocalPortfolioState>) => {
    setState((prev) => ({ ...prev, ...patch }));
  }, []);

  const updateSlice = useCallback(
    (key: AccountKey, patch: Partial<AccountSlice>) => {
      setState((prev) => ({ ...prev, [key]: { ...prev[key], ...patch } }));
    },
    [],
  );

  // ---------- privacy-bar utilities ----------
  const [confirmClear, setConfirmClear] = useState(false);

  const onExportJson = useCallback(() => {
    const payload = {
      exported_at: new Date().toISOString(),
      note: "100% local export — this file never left your device.",
      portfolio: state,
      rsu_lots: loadRsuLots(),
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "chan-local-data-export.json";
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  }, [state]);

  const onClearLocalData = useCallback(() => {
    clearPortfolioState();
    clearRsuLots();
    setState(defaultPortfolioState());
    setRsuAnalysis(null);
    setRsuError(null);
    setConfirmClear(false);
    // RsuUnwindTool re-reads localStorage when its tab remounts.
  }, []);

  // ---------- account input card ----------
  const renderAccountCard = (
    key: AccountKey,
    title: string,
    showRsuField: boolean,
  ) => {
    const slice = state[key];
    const acct = plan.accounts.find((a) => a.key === key);
    const weightLabel =
      state.mode === "percent"
        ? `${(acct?.weightPct ?? 0).toFixed(1)}% of portfolio`
        : fmtMoney(acct?.balance ?? 0);
    return (
      <div className="card" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
        <div className="row" style={{ gap: 8, justifyContent: "space-between" }}>
          <span style={{ fontSize: 13.5, fontWeight: 700 }}>{title}</span>
          <span className="badge neutral mono" style={{ whiteSpace: "nowrap" }}>
            {weightLabel}
          </span>
        </div>

        {state.mode === "percent" ? (
          <NumField
            label="% of Portfolio"
            value={slice.sharePct}
            onChange={(n) => updateSlice(key, { sharePct: n })}
            suffix="%"
          />
        ) : (
          <NumField
            label="$ Balance (local only)"
            value={slice.balance}
            onChange={(n) => updateSlice(key, { balance: n })}
            prefix="$"
          />
        )}

        <div className="grid" style={{ gridTemplateColumns: "1fr 1fr", gap: 10 }}>
          <NumField
            label="% Broad ETFs"
            value={slice.equityPct}
            onChange={(n) => updateSlice(key, { equityPct: n })}
            suffix="%"
          />
          <NumField
            label="% Cash / T-Bills"
            value={slice.cashPct}
            onChange={(n) => updateSlice(key, { cashPct: n })}
            suffix="%"
          />
          {showRsuField && (
            <NumField
              label="% Company RSUs"
              value={slice.rsuPct}
              onChange={(n) => updateSlice(key, { rsuPct: n })}
              suffix="%"
            />
          )}
        </div>

        {acct && (
          <div
            className="mono muted"
            style={{ fontSize: 11.5, borderTop: "1px solid var(--line-soft)", paddingTop: 8 }}
          >
            {`Mix: ${acct.equityPct.toFixed(0)}% ETF · ${acct.cashPct.toFixed(0)}% cash · ${acct.rsuPct.toFixed(0)}% RSU`}
            {state.mode === "dollars" && acct.balance != null
              ? ` — ${fmtMoney((acct.balance * acct.equityPct) / 100)} ETF / ${fmtMoney(
                  (acct.balance * acct.cashPct) / 100,
                )} cash`
              : ""}
          </div>
        )}
      </div>
    );
  };

  // ---------- action card (live output) ----------
  const renderActionCard = (key: AccountKey) => {
    const acct = plan.accounts.find((a) => a.key === key);
    if (!acct) return null;
    const anchorLine =
      key === "roth"
        ? `SPY ZD ${fmtPrice(plan.spyWeeklyZd)} · ZG ${fmtPrice(plan.spyWeeklyZg)} · POC ${fmtPrice(plan.spyDailyPoc)}`
        : key === "traditional"
          ? `SPY ZD ${fmtPrice(plan.spyWeeklyZd)} · Weekly 三卖 ${plan.weeklySell3Confirmed ? "CONFIRMED" : "not confirmed"}`
          : plan.rsuSymbol
            ? `${plan.rsuSymbol} ${fmtPrice(plan.rsuClose)} · Weekly ZG ${fmtPrice(plan.rsuWeeklyZg)}`
            : "No RSU ticker loaded — add one above for single-stock anchors";
    return (
      <div className="card" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
        <div className="row" style={{ gap: 8, justifyContent: "space-between" }}>
          <span style={{ fontSize: 13.5, fontWeight: 700 }}>{acct.label}</span>
          <span className="badge neutral mono" style={{ whiteSpace: "nowrap" }}>
            {state.mode === "percent"
              ? `${acct.weightPct.toFixed(1)}% wt`
              : fmtMoney(acct.balance ?? 0)}
          </span>
        </div>

        <div
          className="mono muted"
          style={{ fontSize: 11, whiteSpace: "nowrap", overflowX: "auto" }}
        >
          {anchorLine}
        </div>

        {acct.tranches.length > 0 && (
          <div className="stack" style={{ gap: 8 }}>
            {acct.tranches.map((t) => (
              <div
                key={t.id}
                style={{
                  background: "var(--bg-sub)",
                  borderRadius: 8,
                  padding: "8px 10px",
                }}
              >
                <div className="row" style={{ gap: 6, justifyContent: "space-between" }}>
                  <span style={{ fontSize: 12.5, fontWeight: 600 }}>{t.label}</span>
                  <span className="mono" style={{ fontSize: 12, color: "var(--up)", whiteSpace: "nowrap" }}>
                    {t.fromPct.toFixed(0)}% → {t.toPct.toFixed(0)}%
                    {t.dollars != null ? ` · ${fmtMoney(t.dollars)}` : ""}
                  </span>
                </div>
                <div className="muted" style={{ fontSize: 11.5, marginTop: 3 }}>
                  {t.trigger}
                </div>
              </div>
            ))}
          </div>
        )}

        <div className="stack" style={{ gap: 9 }}>
          {acct.notes.map((n) => (
            <NoteRow key={n.id} note={n} />
          ))}
        </div>
      </div>
    );
  };

  // ---------- render ----------
  const equityWidth = Math.max(0, Math.min(100, plan.totalEquityPct));
  const cashWidth = Math.max(0, Math.min(100 - equityWidth, plan.totalCashPct));
  const rsuWidth = Math.max(0, 100 - equityWidth - cashWidth);

  return (
    <div className="stack" style={{ gap: 16 }}>
      {/* ================= privacy bar ================= */}
      <div className="card" style={{ padding: "10px 14px" }}>
        <div className="row" style={{ gap: 10 }}>
          <span
            className="muted"
            style={{ fontSize: 12, whiteSpace: "nowrap" }}
            title="Inputs stay in your browser's local storage and are never uploaded."
          >
            Saved locally
          </span>

          <div className="seg-control">
            <button
              type="button"
              className={state.mode === "percent" ? "seg-btn active" : "seg-btn"}
              onClick={() => patchState({ mode: "percent" as InputMode })}
            >
              % Only (No Dollars)
            </button>
            <button
              type="button"
              className={state.mode === "dollars" ? "seg-btn active" : "seg-btn"}
              onClick={() => patchState({ mode: "dollars" as InputMode })}
            >
              $ Local
            </button>
          </div>

          <span className="header-spacer" />

          <button className="btn" onClick={onExportJson}>
            Export JSON
          </button>
          {confirmClear ? (
            <span className="row" style={{ gap: 6, flexWrap: "nowrap" }}>
              <span className="muted" style={{ fontSize: 12 }}>
                Erase all local planner &amp; RSU data?
              </span>
              <button
                className="btn"
                style={{ color: "var(--down)", whiteSpace: "nowrap" }}
                onClick={onClearLocalData}
              >
                Yes, clear
              </button>
              <button className="btn" onClick={() => setConfirmClear(false)}>
                Cancel
              </button>
            </span>
          ) : (
            <button className="btn" onClick={() => setConfirmClear(true)}>
              Clear Local Data
            </button>
          )}
        </div>
      </div>

      {/* ================= controls ================= */}
      <div className="card">
        <div className="card-title">Plan Inputs</div>
        <div className="stack" style={{ gap: 12 }}>
          {/* Continuous Risk Posture / Core Equity Floor slider */}
          {(() => {
            const coreFloorPct =
              state.coreFloorPct ?? (state.strategyMode === "strategy_b" ? 10 : 70);
            const rt = regimeTargetsForCoreFloor(coreFloorPct);
            const targetTiles = [
              {
                label: "Weekly Uptrend",
                equity: rt.uptrend,
                active: plan.regime === "weekly_uptrend",
                tone: "var(--up)",
              },
              {
                label: "Consolidation (盘整)",
                equity: rt.consolidation,
                active: plan.regime === "weekly_zhongshu_chop",
                tone: "var(--fg)",
              },
              {
                label: "Weekly Downtrend",
                equity: rt.downtrend,
                active: plan.regime === "weekly_downtrend",
                tone: "var(--down)",
              },
            ];
            return (
              <div className="stack" style={{ gap: 10 }}>
                <div
                  className="row"
                  style={{ gap: 10, justifyContent: "space-between", flexWrap: "wrap" }}
                >
                  <span style={{ fontSize: 13, fontWeight: 600 }}>
                    Core Equity Floor{" "}
                    <span className="muted" style={{ fontWeight: 400, fontSize: 12 }}>
                      — minimum equities kept untouched in a confirmed Weekly Downtrend
                    </span>
                  </span>
                  <span className="badge neutral" style={{ fontSize: 11.5 }}>
                    {rt.postureLabel}
                  </span>
                </div>

                <div className="row" style={{ gap: 10, alignItems: "center" }}>
                  <span className="muted" style={{ fontSize: 11.5, whiteSpace: "nowrap" }}>
                    0% Defensive
                  </span>
                  <input
                    type="range"
                    min={0}
                    max={100}
                    step={5}
                    value={coreFloorPct}
                    aria-label="Core Equity Floor percentage"
                    onChange={(e) => {
                      const floor = Number(e.target.value);
                      patchState({
                        coreFloorPct: floor,
                        strategyMode: floor >= 50 ? "strategy_a" : "strategy_b",
                      });
                    }}
                    style={{ flex: 1, accentColor: "var(--accent)", cursor: "pointer" }}
                  />
                  <span className="muted" style={{ fontSize: 11.5, whiteSpace: "nowrap" }}>
                    100% Never Sell
                  </span>
                  <span
                    className="badge neutral mono"
                    style={{ fontSize: 12.5, fontWeight: 700, minWidth: 48, textAlign: "center" }}
                  >
                    {coreFloorPct}%
                  </span>
                </div>

                {/* 3 clear regime target callouts (active live regime highlighted) */}
                <div
                  style={{
                    display: "grid",
                    gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))",
                    gap: 8,
                  }}
                >
                  {targetTiles.map((tile) => (
                    <div
                      key={tile.label}
                      style={{
                        background: tile.active ? "var(--accent-soft)" : "var(--bg-sub)",
                        borderWidth: 1,
                        borderStyle: "solid",
                        borderColor: tile.active ? "var(--accent)" : "var(--line-soft)",
                        borderRadius: 8,
                        padding: "8px 10px",
                      }}
                    >
                      <div
                        className="row"
                        style={{ justifyContent: "space-between", gap: 6, fontSize: 11.5 }}
                      >
                        <span className="muted">{tile.label}</span>
                        {tile.active && (
                          <span
                            style={{
                              fontSize: 10,
                              fontWeight: 700,
                              color: "var(--accent)",
                              textTransform: "uppercase",
                              letterSpacing: "0.03em",
                            }}
                          >
                            Now
                          </span>
                        )}
                      </div>
                      <div
                        className="mono"
                        style={{ fontSize: 13.5, fontWeight: 700, color: tile.tone, marginTop: 2 }}
                      >
                        {tile.equity}% Equities
                      </div>
                      <div className="muted mono" style={{ fontSize: 11 }}>
                        {100 - tile.equity}% Cash / T-Bills
                      </div>
                    </div>
                  ))}
                </div>

                <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
                  {CORE_FLOOR_PRESETS.map((preset) => (
                    <button
                      key={preset.floor}
                      type="button"
                      className={
                        coreFloorPct === preset.floor ? "btn primary" : "btn"
                      }
                      style={{ padding: "3px 10px", fontSize: 11.5 }}
                      onClick={() =>
                        patchState({
                          coreFloorPct: preset.floor,
                          strategyMode:
                            preset.floor >= 50 ? "strategy_a" : "strategy_b",
                        })
                      }
                    >
                      {preset.label}
                    </button>
                  ))}
                </div>
              </div>
            );
          })()}

          <div className="row" style={{ gap: 10 }}>
            <span className="muted" style={{ fontSize: 12.5, minWidth: 170 }}>
              Federal Marginal Bracket
            </span>
            <div className="seg-control">
              {FEDERAL_BRACKETS.map((b) => (
                <button
                  key={b}
                  type="button"
                  className={state.federalBracket === b ? "seg-btn active" : "seg-btn"}
                  onClick={() => patchState({ federalBracket: b })}
                >
                  {b}%
                </button>
              ))}
            </div>
          </div>

          <div className="row" style={{ gap: 10 }}>
            <span className="muted" style={{ fontSize: 12.5, minWidth: 170 }}>
              State Tax
            </span>
            <div className="seg-control">
              {STATE_TIERS.map(({ tier, label }) => (
                <button
                  key={tier}
                  type="button"
                  className={state.stateTaxTier === tier ? "seg-btn active" : "seg-btn"}
                  onClick={() => patchState({ stateTaxTier: tier })}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          <div className="row" style={{ gap: 10 }}>
            <span className="muted" style={{ fontSize: 12.5, minWidth: 170 }}>
              Company RSU Ticker (optional)
            </span>
            <input
              className="input mono"
              style={{ width: 110, textTransform: "uppercase" }}
              placeholder="e.g. AAPL"
              value={state.rsuSymbol}
              onChange={(e) =>
                patchState({
                  rsuSymbol: e.target.value.toUpperCase().slice(0, 10),
                })
              }
            />
            <button
              className="btn"
              disabled={rsuLoading || state.rsuSymbol.trim() === ""}
              onClick={() => void fetchRsu(state.rsuSymbol)}
            >
              {rsuLoading ? "Loading…" : "Load"}
            </button>
            <span className="muted" style={{ fontSize: 12.5, minWidth: 170 }}>
              Single-Stock Cap
            </span>
            <span className="row" style={{ gap: 4, flexWrap: "nowrap" }}>
              <input
                className="input mono"
                type="number"
                style={{ width: 72, fontSize: 13 }}
                value={state.singleStockCapPct}
                onChange={(e) =>
                  patchState({ singleStockCapPct: parseNumInput(e.target.value) })
                }
              />
              <span className="muted mono" style={{ fontSize: 12 }}>
                %
              </span>
            </span>
            {rsuError && (
              <span style={{ color: "var(--down)", fontSize: 12 }}>{rsuError}</span>
            )}
            {rsuAnalysis && !rsuError && (
              <span className="muted" style={{ fontSize: 12 }}>
                {rsuAnalysis.symbol} loaded ·{" "}
                {macroRegimeLabel(rsuAnalysis.directive.macro_regime)}
              </span>
            )}
          </div>
        </div>
      </div>

      {/* ================= account inputs ================= */}
      <div className="grid cols-3">
        {renderAccountCard("roth", "Roth 401(k) / IRA", false)}
        {renderAccountCard("traditional", "Traditional 401(k)", false)}
        {renderAccountCard("taxable", "Taxable Brokerage", true)}
      </div>

      {plan.weightsNeedNormalize && (
        <p className="muted" style={{ fontSize: 12, marginTop: -8 }}>
          Account shares sum to {plan.weightsSum.toFixed(1)}% — weights are
          auto-normalized cleanly in the math below.
        </p>
      )}

      {/* ================= combined portfolio bar ================= */}
      <div className="card">
        <div className="row" style={{ gap: 10, justifyContent: "space-between", marginBottom: 10 }}>
          <div className="card-title" style={{ marginBottom: 0 }}>
            Combined Portfolio — Current Mix vs Live Target
          </div>
          <span className="muted" style={{ fontSize: 12 }}>
            {spyOffline || !plan.regimeFromLiveSpy
              ? "SPY offline — neutral regime assumed"
              : `Live SPY: ${macroRegimeLabel(plan.regime)} → ${
                  state.strategyMode === "strategy_a" ? "Strategy A" : "Strategy B"
                } target ${plan.targetEquityPct.toFixed(0)}% equity`}
          </span>
        </div>

        <div
          style={{
            position: "relative",
            height: 16,
            borderRadius: 8,
            overflow: "hidden",
            background: "var(--fill)",
            display: "flex",
          }}
        >
          <div style={{ width: `${equityWidth}%`, background: "var(--up)" }} />
          <div style={{ width: `${cashWidth}%`, background: "var(--accent)" }} />
          <div style={{ width: `${rsuWidth}%`, background: "var(--dev)" }} />
          {/* Live SPY target marker */}
          <div
            style={{
              position: "absolute",
              top: 0,
              bottom: 0,
              left: `${Math.max(0, Math.min(100, plan.targetEquityPct))}%`,
              width: 2,
              background: "var(--surface)",
            }}
          />
        </div>

        <div className="row" style={{ gap: 14, marginTop: 10, fontSize: 12 }}>
          <span className="row" style={{ gap: 5, flexWrap: "nowrap" }}>
            <span aria-hidden style={{ width: 9, height: 9, borderRadius: 3, background: "var(--up)" }} />
            <span>Equities {plan.totalEquityPct.toFixed(1)}%</span>
          </span>
          <span className="row" style={{ gap: 5, flexWrap: "nowrap" }}>
            <span aria-hidden style={{ width: 9, height: 9, borderRadius: 3, background: "var(--accent)" }} />
            <span>Cash / T-Bills {plan.totalCashPct.toFixed(1)}%</span>
          </span>
          <span className="row" style={{ gap: 5, flexWrap: "nowrap" }}>
            <span aria-hidden style={{ width: 9, height: 9, borderRadius: 3, background: "var(--dev)" }} />
            <span>Single-Stock RSU {plan.totalRsuPct.toFixed(1)}%</span>
          </span>
          <span className="header-spacer" />
          <span className="mono muted" style={{ whiteSpace: "nowrap" }}>
            {plan.equityGapPct >= 0 ? "+" : ""}
            {plan.equityGapPct.toFixed(1)} pp vs target
            {state.mode === "dollars" && plan.totalBalance > 0
              ? ` · ${fmtMoney(plan.totalBalance)} total`
              : ""}
          </span>
        </div>
      </div>

      {/* ================= per-account action cards ================= */}
      <div className="grid cols-3">
        {renderActionCard("roth")}
        {renderActionCard("traditional")}
        {renderActionCard("taxable")}
      </div>

      {/* ================= tax & hygiene checklist ================= */}
      <div className="card">
        <div className="card-title">Tax &amp; Account-Hygiene Checklist</div>
        <div className="stack" style={{ gap: 10 }}>
          {plan.checklist.map((item) => (
            <div className="row" key={item.id} style={{ gap: 8, alignItems: "flex-start" }}>
              <span
                aria-hidden
                style={{
                  width: 8,
                  height: 8,
                  borderRadius: 4,
                  background: TONE_COLOR[item.tone],
                  marginTop: 5,
                  flexShrink: 0,
                }}
              />
              <div style={{ minWidth: 0 }}>
                <div style={{ fontSize: 12.5, fontWeight: 600 }}>{item.label}</div>
                <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>
                  {item.detail}
                </div>
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}