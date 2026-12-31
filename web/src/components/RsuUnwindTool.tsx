"use client";

/**
 * 100% browser-local RSU tax-lot unwind tool (/playbook → RSU Unwind).
 *
 * STRICT PRIVACY: vest dates, share counts, and vest prices are entered by
 * hand, kept only in React state + localStorage ("chan-local-rsu-lots-v1"),
 * and NEVER sent to the backend or any LLM. The only network call is the
 * public `fetchChanStructure(ticker)` market-data fetch (price + Chan
 * structure) — it carries no personal data. All bucketing & tax-neutral
 * pairing math runs client-side in `analyzeRsuLots`.
 */

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type DragEvent,
} from "react";
import { fetchChanStructure, type TickerAnalysis } from "@/lib/api";
import { parseRsuLotsCsv } from "@/lib/csvParser";
import {
  analyzeRsuLots,
  loadPortfolioState,
  loadRsuLots,
  LOCAL_PORTFOLIO_CHANGE_EVENT,
  macroRegimeLabel,
  newRsuLotId,
  RSU_LOT_BUCKET_LABEL,
  saveRsuLots,
  todayIsoDate,
  type FederalBracket,
  type RsuLot,
  type RsuLotBucket,
  type StateTaxTier,
} from "@/lib/portfolioPlanner";

const BUCKET_BADGE: Record<RsuLotBucket, string> = {
  loss: "badge down",
  long_term_gain: "badge up",
  short_term_gain: "badge warn",
};

const TREND_META: Record<
  string,
  { label: string; className: string }
> = {
  uptrend: { label: "Uptrend", className: "badge up" },
  zhongshu_chop: { label: "Consolidation (盘整)", className: "badge neutral" },
  downtrend: { label: "Downtrend", className: "badge down" },
};

function fmtMoney(n: number): string {
  const sign = n < 0 ? "-" : "";
  return `${sign}$${Math.abs(Math.round(n)).toLocaleString("en-US")}`;
}

function fmtPrice(v: number | null | undefined): string {
  return v == null || !Number.isFinite(v) ? "—" : `$${v.toFixed(2)}`;
}

function parseNumInput(raw: string): number {
  if (raw.trim() === "") return 0;
  const n = Number(raw);
  return Number.isFinite(n) ? n : 0;
}

export default function RsuUnwindTool() {
  // ---------- local-only lot state ----------
  const [lots, setLots] = useState<RsuLot[]>([]);
  const [hydrated, setHydrated] = useState(false);
  const [monthlyVests, setMonthlyVests] = useState(false);

  useEffect(() => {
    setLots(loadRsuLots());
    setHydrated(true);
  }, []);

  useEffect(() => {
    if (hydrated) saveRsuLots(lots);
  }, [lots, hydrated]);

  // ---------- tax inputs & default ticker inherited from the planner ----------
  const [taxInputs, setTaxInputs] = useState<{
    bracket: FederalBracket;
    tier: StateTaxTier;
  }>({ bracket: 32, tier: 10 });

  const [ticker, setTicker] = useState("");
  useEffect(() => {
    if (!hydrated) return;
    const planner = loadPortfolioState();
    setTaxInputs({
      bracket: planner.federalBracket,
      tier: planner.stateTaxTier,
    });
    const saved = planner.rsuSymbol.trim().toUpperCase();
    setTicker(saved);
    if (saved) void fetchStructure(saved);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hydrated]);

  // ---------- public market data ----------
  const [chanAnalysis, setChanAnalysis] = useState<TickerAnalysis | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const fetchStructure = useCallback(async (sym: string) => {
    const clean = sym.trim().toUpperCase();
    if (!clean) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetchChanStructure(clean);
      setChanAnalysis(res);
    } catch (err) {
      setChanAnalysis(null);
      setError(
        err instanceof Error ? err.message : "Failed to load market structure",
      );
    } finally {
      setLoading(false);
    }
  }, []);

  // Fetch is triggered by the hydration effect above when a planner ticker is set.

  // Refresh immediately when the planner restores a JSON export or an
  // encrypted vault, so the lot table updates without a page reload.
  useEffect(() => {
    const onChange = () => {
      setLots(loadRsuLots());
      const planner = loadPortfolioState();
      setTaxInputs({
        bracket: planner.federalBracket,
        tier: planner.stateTaxTier,
      });
      const saved = planner.rsuSymbol.trim().toUpperCase();
      setTicker(saved);
      if (saved) void fetchStructure(saved);
    };
    window.addEventListener(LOCAL_PORTFOLIO_CHANGE_EVENT, onChange);
    return () =>
      window.removeEventListener(LOCAL_PORTFOLIO_CHANGE_EVENT, onChange);
  }, [fetchStructure]);

  // ---------- pure client-side tax-lot analysis ----------
  const currentPrice = chanAnalysis?.daily_indicators.close ?? null;
  const result = useMemo(() => {
    if (currentPrice == null || !Number.isFinite(currentPrice)) return null;
    return analyzeRsuLots(
      lots,
      currentPrice,
      todayIsoDate(),
      taxInputs.bracket,
      taxInputs.tier,
      monthlyVests,
    );
  }, [lots, currentPrice, taxInputs, monthlyVests]);

  // ---------- lot editing ----------
  const updateLot = useCallback((id: string, patch: Partial<RsuLot>) => {
    setLots((prev) => prev.map((l) => (l.id === id ? { ...l, ...patch } : l)));
  }, []);

  const removeLot = useCallback((id: string) => {
    setLots((prev) => prev.filter((l) => l.id !== id));
  }, []);

  const addLot = useCallback(() => {
    setLots((prev) => [
      ...prev,
      { id: newRsuLotId(), vestDate: todayIsoDate(), shares: 0, vestPrice: 0 },
    ]);
  }, []);

  // ---------- tax-lot CSV import (100% in-browser, never uploaded) ----------
  const [importMsg, setImportMsg] = useState<{ tone: "ok" | "err"; text: string } | null>(null);
  const [dragActive, setDragActive] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const applyLotsCsv = useCallback(
    async (file: File) => {
      setImportMsg(null);
      let result;
      try {
        // The CSV is read + parsed strictly here in the browser; no byte of
        // it (and none of the resulting lots) is ever sent to a backend.
        const text = await file.text();
        result = parseRsuLotsCsv(text, ticker.trim() || undefined);
      } catch {
        setImportMsg({
          tone: "err",
          text: "Couldn't read that file — please try again.",
        });
        return;
      }
      if (result.lots.length === 0) {
        setImportMsg({
          tone: "err",
          text: result.warning ?? "No vest lots were found in that CSV.",
        });
        return;
      }
      const imported: RsuLot[] = result.lots.map((l) => ({
        id: newRsuLotId(),
        vestDate: l.vestDate,
        shares: l.shares,
        vestPrice: l.vestPrice,
      }));
      setLots((prev) => [...prev, ...imported]);
      setImportMsg({
        tone: "ok",
        text: `Imported ${imported.length} lot${imported.length === 1 ? "" : "s"} locally${
          result.skippedRows > 0
            ? ` · ${result.skippedRows} row${result.skippedRows === 1 ? "" : "s"} skipped`
            : ""
        } — parsed in your browser, nothing uploaded.`,
      });
    },
    [ticker],
  );

  const onFileInputChange = useCallback(
    (e: ChangeEvent<HTMLInputElement>) => {
      const file = e.target.files?.[0];
      if (file) void applyLotsCsv(file);
      e.target.value = ""; // allow re-importing the same file later
    },
    [applyLotsCsv],
  );

  const onCardDragOver = useCallback((e: DragEvent<HTMLDivElement>) => {
    e.preventDefault(); // required so the drop event fires
    setDragActive(true);
  }, []);

  const onCardDragLeave = useCallback((e: DragEvent<HTMLDivElement>) => {
    const next = e.relatedTarget;
    if (next instanceof Node && e.currentTarget.contains(next)) {
      return; // still inside the card (moving over a child element)
    }
    setDragActive(false);
  }, []);

  const onCardDrop = useCallback(
    (e: DragEvent<HTMLDivElement>) => {
      e.preventDefault();
      setDragActive(false);
      const file = e.dataTransfer.files?.[0];
      if (file) void applyLotsCsv(file);
    },
    [applyLotsCsv],
  );

  // ---------- derived pairing copy ----------
  const unpairedLoss = result
    ? Math.max(0, -result.totalLossDollars - result.pairing.pairedGainDollars)
    : 0;

  const weeklyTrend = chanAnalysis
    ? TREND_META[chanAnalysis.weekly_chan.trend_state]
    : undefined;
  const dailyTrend = chanAnalysis
    ? TREND_META[chanAnalysis.daily_chan.trend_state]
    : undefined;
  const hourlyTrend = chanAnalysis?.hourly_chan
    ? TREND_META[chanAnalysis.hourly_chan.trend_state]
    : undefined;

  return (
    <div className="stack" style={{ gap: 16 }}>
      {/* ================= privacy bar + ticker ================= */}
      <div className="card" style={{ padding: "10px 14px" }}>
        <div className="row" style={{ gap: 10 }}>
          <span
            className="muted"
            style={{ fontSize: 12, whiteSpace: "nowrap" }}
            title="Lots stay in your browser's local storage and are never uploaded."
          >
            Saved locally
          </span>

          <span className="header-spacer" />

          <input
            className="input mono"
            style={{ width: 110, textTransform: "uppercase" }}
            placeholder="e.g. AAPL"
            value={ticker}
            onChange={(e) => setTicker(e.target.value.toUpperCase().slice(0, 10))}
          />
          <button
            className="btn"
            disabled={loading || ticker.trim() === ""}
            onClick={() => void fetchStructure(ticker)}
          >
            {loading ? "Loading…" : "Load"}
          </button>
        </div>
      </div>

      {/* ================= live structure header ================= */}
      <div className="card">
        <div className="row" style={{ gap: 10, flexWrap: "wrap" }}>
          <span className="mono" style={{ fontSize: 15, fontWeight: 700 }}>
            {chanAnalysis?.symbol ?? (ticker.toUpperCase() || "—")}
          </span>
          <span className="mono" style={{ fontSize: 15 }}>
            {currentPrice != null ? fmtPrice(currentPrice) : "—"}
          </span>
          {weeklyTrend && (
            <span className="row" style={{ gap: 5, flexWrap: "nowrap" }}>
              <span className="muted" style={{ fontSize: 11.5 }}>1W</span>
              <span className={weeklyTrend.className}>{weeklyTrend.label}</span>
            </span>
          )}
          {dailyTrend && (
            <span className="row" style={{ gap: 5, flexWrap: "nowrap" }}>
              <span className="muted" style={{ fontSize: 11.5 }}>1D</span>
              <span className={dailyTrend.className}>{dailyTrend.label}</span>
            </span>
          )}
          {hourlyTrend && (
            <span className="row" style={{ gap: 5, flexWrap: "nowrap" }}>
              <span className="muted" style={{ fontSize: 11.5 }}>1H</span>
              <span className={hourlyTrend.className}>{hourlyTrend.label}</span>
            </span>
          )}
          {chanAnalysis && (
            <span className="badge neutral">
              {macroRegimeLabel(chanAnalysis.directive.macro_regime)}
            </span>
          )}
        </div>

        {chanAnalysis && (
          <div
            className="mono muted"
            style={{ fontSize: 12, marginTop: 8, whiteSpace: "nowrap", overflowX: "auto" }}
          >
            {`Daily ZD ${fmtPrice(chanAnalysis.pivots.daily_zd)} · Weekly ZD ${fmtPrice(
              chanAnalysis.pivots.weekly_zd,
            )} · Daily POC ${fmtPrice(chanAnalysis.pivots.daily_poc)} · Invalidation ${fmtPrice(
              chanAnalysis.pivots.invalidation_level,
            )}`}
          </div>
        )}

        {error && (
          <p style={{ color: "var(--down)", fontSize: 12.5, marginTop: 8 }}>
            {error} — lot bucketing needs a live price. Check the backend or retry.
          </p>
        )}
        {!chanAnalysis && !error && (
          <p className="muted" style={{ fontSize: 12.5, marginTop: 8 }}>
            Loading market structure…
          </p>
        )}
      </div>

      {/* ================= lot editor ================= */}
      <div
        className="card"
        style={
          dragActive
            ? { borderStyle: "dashed", borderColor: "var(--accent)" }
            : undefined
        }
        onDragOver={onCardDragOver}
        onDragLeave={onCardDragLeave}
        onDrop={onCardDrop}
      >
        <div className="row" style={{ gap: 10, justifyContent: "space-between", marginBottom: 10 }}>
          <div className="card-title" style={{ marginBottom: 0 }}>
            RSU Vest Lots (local only)
          </div>
          <div className="row" style={{ gap: 8 }}>
            <input
              ref={fileInputRef}
              type="file"
              accept=".csv,text/csv"
              style={{ display: "none" }}
              onChange={onFileInputChange}
              aria-label="Import RSU tax lots CSV"
            />
            <button
              className="btn"
              onClick={() => fileInputRef.current?.click()}
            >
              Import Tax Lots CSV
            </button>
            <button className="btn" onClick={addLot}>
              + Add Lot
            </button>
          </div>
        </div>

        {importMsg && (
          <p
            role="status"
            style={{
              fontSize: 12.5,
              marginBottom: 10,
              color: importMsg.tone === "err" ? "var(--down)" : "var(--accent)",
            }}
          >
            {importMsg.text}
          </p>
        )}

        {lots.length === 0 ? (
          <p className="muted" style={{ fontSize: 13 }}>
            No vests entered yet. Click <strong>+ Add Lot</strong> and fill in
            each vest date, share count, and vest price — everything stays on
            this device.
          </p>
        ) : (
          <div className="md-report-table-wrap" style={{ margin: 0 }}>
            <table className="md-report-table">
              <thead>
                <tr>
                  <th>Vest Date</th>
                  <th>Shares</th>
                  <th>Vest Price</th>
                  {result && (
                    <>
                      <th>Value</th>
                      <th>Gain / Loss</th>
                      <th>Held</th>
                      <th>Bucket</th>
                    </>
                  )}
                  <th aria-label="Remove" />
                </tr>
              </thead>
              <tbody>
                {lots.map((lot) => {
                  const analyzed = result?.lots.find((l) => l.id === lot.id);
                  return (
                    <tr key={lot.id}>
                      <td>
                        <input
                          className="input mono"
                          type="date"
                          style={{ fontSize: 12.5, padding: "4px 8px" }}
                          value={lot.vestDate}
                          onChange={(e) =>
                            updateLot(lot.id, { vestDate: e.target.value })
                          }
                        />
                      </td>
                      <td>
                        <input
                          className="input mono"
                          type="number"
                          min={0}
                          style={{ fontSize: 12.5, padding: "4px 8px", width: 90 }}
                          value={lot.shares}
                          onChange={(e) =>
                            updateLot(lot.id, {
                              shares: parseNumInput(e.target.value),
                            })
                          }
                        />
                      </td>
                      <td>
                        <input
                          className="input mono"
                          type="number"
                          min={0}
                          step="0.01"
                          style={{ fontSize: 12.5, padding: "4px 8px", width: 100 }}
                          value={lot.vestPrice}
                          onChange={(e) =>
                            updateLot(lot.id, {
                              vestPrice: parseNumInput(e.target.value),
                            })
                          }
                        />
                      </td>
                      {result && analyzed && (
                        <>
                          <td className="mono" style={{ whiteSpace: "nowrap" }}>
                            {fmtMoney(analyzed.currentValue)}
                          </td>
                          <td
                            className="mono"
                            style={{
                              whiteSpace: "nowrap",
                              color:
                                analyzed.gainLoss >= 0
                                  ? "var(--up)"
                                  : "var(--down)",
                            }}
                          >
                            {fmtMoney(analyzed.gainLoss)} (
                            {analyzed.gainLossPct >= 0 ? "+" : ""}
                            {analyzed.gainLossPct.toFixed(1)}%)
                          </td>
                          <td className="mono muted" style={{ whiteSpace: "nowrap" }}>
                            {analyzed.heldDays}d
                          </td>
                          <td>
                            <span className={BUCKET_BADGE[analyzed.bucket]}>
                              {RSU_LOT_BUCKET_LABEL[analyzed.bucket]}
                            </span>
                          </td>
                        </>
                      )}
                      <td>
                        <button
                          className="btn"
                          style={{ padding: "2px 9px", fontSize: 13 }}
                          onClick={() => removeLot(lot.id)}
                          aria-label={`Remove lot ${lot.vestDate}`}
                        >
                          ×
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}

        <label
          className="row"
          style={{ gap: 8, marginTop: 12, fontSize: 13, flexWrap: "nowrap" }}
        >
          <input
            type="checkbox"
            checked={monthlyVests}
            onChange={(e) => setMonthlyVests(e.target.checked)}
          />
          Monthly auto-sell vests enabled
        </label>
        {result && (
          <p className="muted" style={{ fontSize: 12, marginTop: 6 }}>
            {result.washSaleNote}
          </p>
        )}
      </div>

      {/* ================= summary cards ================= */}
      {!result ? (
        <div className="card">
          <p className="muted" style={{ fontSize: 13 }}>
            Load a ticker with a live price to bucket your lots into tax-loss,
            long-term, and short-term piles.
          </p>
        </div>
      ) : (
        <>
          <div className="grid cols-3">
            <div className="card">
              <div className="card-title">Underwater (Tax-Loss)</div>
              <div
                className="mono"
                style={{ fontSize: 20, fontWeight: 700, color: "var(--down)" }}
              >
                {fmtMoney(result.totalLossDollars)}
              </div>
              <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
                {result.lots.filter((l) => l.bucket === "loss").length} lot(s) ·{" "}
                {result.lots
                  .filter((l) => l.bucket === "loss")
                  .reduce((s, l) => s + l.shares, 0)
                  .toLocaleString("en-US")}{" "}
                shares harvestable
              </div>
            </div>
            <div className="card">
              <div className="card-title">Long-Term Gains (&gt;1 yr)</div>
              <div
                className="mono"
                style={{ fontSize: 20, fontWeight: 700, color: "var(--up)" }}
              >
                {fmtMoney(result.totalLtGainDollars)}
              </div>
              <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
                {result.lots.filter((l) => l.bucket === "long_term_gain").length}{" "}
                lot(s) · taxed at LTCG + state rates
              </div>
            </div>
            <div className="card">
              <div className="card-title">Short-Term Gains (≤1 yr)</div>
              <div
                className="mono"
                style={{ fontSize: 20, fontWeight: 700, color: "var(--dev)" }}
              >
                {fmtMoney(result.totalStGainDollars)}
              </div>
              <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
                {result.lots.filter((l) => l.bucket === "short_term_gain").length}{" "}
                lot(s) · ordinary-income rates — pair or hold &gt;1 yr first
              </div>
            </div>
          </div>

          {/* ================= tax-neutral pairing box ================= */}
          <div
            className="card"
            style={{ border: "1px solid var(--accent)" }}
          >
            <div className="card-title" style={{ color: "var(--accent)" }}>
              Tax-Neutral Pairing — exit at $0 net capital-gains tax
            </div>

            {result.pairing.pairedGainDollars > 0 ? (
              <>
                <div className="row" style={{ gap: 14, flexWrap: "wrap" }}>
                  <span className="mono" style={{ fontSize: 20, fontWeight: 700, color: "var(--up)" }}>
                    {fmtMoney(result.pairing.pairedGainDollars)}
                  </span>
                  <span className="muted" style={{ fontSize: 13 }}>
                    of long-term gains paired against{" "}
                    <strong style={{ color: "var(--fg)" }}>
                      {fmtMoney(result.pairing.pairedLossDollars)}
                    </strong>{" "}
                    of underwater losses —{" "}
                    <strong style={{ color: "var(--fg)" }}>
                      {result.pairing.pairedShares.toLocaleString("en-US", {
                        maximumFractionDigits: 1,
                      })}{" "}
                      shares
                    </strong>{" "}
                    ({result.pairing.pairedWholeLots} whole lot
                    {result.pairing.pairedWholeLots === 1 ? "" : "s"}
                    {result.pairing.hadPartialLot
                      ? " plus a fractional slice of the next-highest-cost lot"
                      : ""})
                    exit at <strong>$0 net tax</strong>.
                  </span>
                </div>
                <p className="muted" style={{ fontSize: 12, marginTop: 8 }}>
                  Pairing starts with the highest-cost-basis long-term lots
                  first, so your lowest-basis (highest-growth-potential) shares
                  stay untouched.
                </p>
              </>
            ) : result.totalLossDollars < 0 ? (
              <p className="muted" style={{ fontSize: 13 }}>
                You have {fmtMoney(-result.totalLossDollars)} of underwater
                losses but no long-term gain lots to pair them against yet.
                Hold for LT treatment or wait for recovery — harvesting losses
                now only carries forward.
              </p>
            ) : (
              <p className="muted" style={{ fontSize: 13 }}>
                No underwater lots and no pairing needed. Any remaining gains
                below are fully taxable as shown.
              </p>
            )}

            <div
              className="mono"
              style={{
                marginTop: 10,
                paddingTop: 10,
                borderTop: "1px solid var(--line-soft)",
                fontSize: 12.5,
              }}
            >
              {`Remaining taxable gains: ${fmtMoney(
                result.pairing.netTaxableGainDollars,
              )} × ${result.pairing.effectiveRatePct}% (LTCG ${
                result.pairing.effectiveRatePct - taxInputs.tier
              }% + state ~${taxInputs.tier}%) ≈ est. tax ${fmtMoney(
                result.pairing.estimatedTaxDollars,
              )}`}
            </div>

            {unpairedLoss > 0 && (
              <p className="muted" style={{ fontSize: 12, marginTop: 6 }}>
                {fmtMoney(unpairedLoss)} of losses remain unpaired — they carry
                forward to offset future gains (or this year&apos;s short-term
                gains first).
              </p>
            )}
          </div>
        </>
      )}

      <p className="muted" style={{ fontSize: 11.5 }}>
        Tax inputs inherited from Personal Planner ({taxInputs.bracket}% federal
        · ~{taxInputs.tier}% state). Estimates only — not tax advice; confirm
        lot pairing with your broker&apos;s Specific-ID records.
      </p>
    </div>
  );
}