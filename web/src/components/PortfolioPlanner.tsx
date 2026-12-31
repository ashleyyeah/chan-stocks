"use client";

/**
 * 100% browser-local portfolio rebalance planner (/playbook → Personal Planner).
 *
 * STRICT PRIVACY: every personal number (account ledger, $ balances, tax
 * brackets, RSU tickers/cap) lives only in React state + localStorage and is
 * NEVER sent to the backend or any LLM. Brokerage Positions CSVs are parsed
 * strictly in-browser (`parsePositionsCsv`) and never uploaded either. The
 * only network calls are the public market-data fetches `fetchChanStructure("SPY")`
 * and `fetchChanStructure(rsuSymbol)` — they carry no personal data. All math
 * runs client-side via `computePortfolioPlan` in `@/lib/portfolioPlanner`.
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
import {
  deleteEncryptedVault,
  fetchChanStructure,
  fetchEncryptedVault,
  putEncryptedVault,
  type TickerAnalysis,
} from "@/lib/api";
import { parsePositionsCsv } from "@/lib/csvParser";
import {
  clearPortfolioState,
  clearRsuLots,
  computePortfolioPlan,
  defaultPortfolioState,
  loadPortfolioState,
  loadRsuLots,
  LOCAL_PORTFOLIO_CHANGE_EVENT,
  macroRegimeLabel,
  newAccountId,
  regimeTargetsForCoreFloor,
  rollupAccountsToSlices,
  sanitizePortfolioState,
  sanitizeRsuLots,
  savePortfolioState,
  saveRsuLots,
  type AccountEntry,
  type AccountKey,
  type FederalBracket,
  type LocalPortfolioState,
  type PlanNote,
  type PlanTone,
  type StateTaxTier,
  type UnitScale,
} from "@/lib/portfolioPlanner";
import {
  decryptVaultJson,
  encryptVaultJson,
  isWebCryptoAvailable,
} from "@/lib/vaultCrypto";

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

const roundClean = (x: number): number => Math.round(x * 100) / 100;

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

interface ImportMessage {
  tone: "ok" | "err";
  text: string;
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

  // Automatic ledger roll-up for the footer summary strip (no manual summing).
  const ledgerRollup = useMemo(
    () =>
      state.accounts.length > 0
        ? rollupAccountsToSlices(state.accounts, state.unitScale)
        : null,
    [state.accounts, state.unitScale],
  );

  // ---------- state updaters ----------
  const patchState = useCallback((patch: Partial<LocalPortfolioState>) => {
    setState((prev) => ({ ...prev, ...patch }));
  }, []);

  /** Ledger edits keep the legacy roth/traditional/taxable slices in sync. */
  const syncLedger = useCallback(
    (prev: LocalPortfolioState, accounts: AccountEntry[]): LocalPortfolioState => {
      const rollup = rollupAccountsToSlices(accounts, prev.unitScale);
      return {
        ...prev,
        accounts,
        roth: rollup.slices.roth,
        traditional: rollup.slices.traditional,
        taxable: rollup.slices.taxable,
      };
    },
    [],
  );

  const addAccount = useCallback(() => {
    setState((prev) =>
      syncLedger(prev, [
        ...prev.accounts,
        {
          id: newAccountId(),
          name: "New Account",
          taxType: "taxable",
          equity: 0,
          cash: 0,
          rsu: 0,
        },
      ]),
    );
  }, [syncLedger]);

  const updateAccount = useCallback(
    (id: string, patch: Partial<AccountEntry>) => {
      setState((prev) =>
        syncLedger(
          prev,
          prev.accounts.map((a) => (a.id === id ? { ...a, ...patch } : a)),
        ),
      );
    },
    [syncLedger],
  );

  const removeAccount = useCallback(
    (id: string) => {
      setState((prev) =>
        syncLedger(
          prev,
          prev.accounts.filter((a) => a.id !== id),
        ),
      );
    },
    [syncLedger],
  );

  /** Unit toggle converts values in place (×1000 / ÷1000, rounded cleanly). */
  const onUnitScaleChange = useCallback(
    (next: UnitScale) => {
      setState((prev) => {
        if (prev.unitScale === next) return prev;
        const factor = next === "dollars" ? 1000 : 1 / 1000;
        const accounts = prev.accounts.map((a) => ({
          ...a,
          equity: roundClean(a.equity * factor),
          cash: roundClean(a.cash * factor),
          rsu: roundClean(a.rsu * factor),
        }));
        return syncLedger({ ...prev, unitScale: next }, accounts);
      });
    },
    [syncLedger],
  );

  // ---------- brokerage Positions CSV import (100% in-browser) ----------
  const [importMsg, setImportMsg] = useState<ImportMessage | null>(null);
  const [dragActive, setDragActive] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const applyPositionsCsv = useCallback(
    async (file: File) => {
      setImportMsg(null);
      let result;
      try {
        // The CSV text is read and parsed strictly here in the browser —
        // it is never sent anywhere, uploaded, or fetched from a backend.
        const text = await file.text();
        result = parsePositionsCsv(text, state.rsuSymbol);
      } catch {
        setImportMsg({
          tone: "err",
          text: "Couldn't read that file — please try again.",
        });
        return;
      }
      if (result.accounts.length === 0) {
        setImportMsg({
          tone: "err",
          text: result.warning ?? "No positions were found in that CSV.",
        });
        return;
      }
      setState((prev) => {
        // CSV values are raw dollars — convert into the current ledger unit.
        const factor = prev.unitScale === "thousands" ? 1 / 1000 : 1;
        const accounts: AccountEntry[] = result.accounts.map((a) => ({
          id: newAccountId(),
          name: a.name,
          taxType: a.taxType,
          equity: roundClean(a.equity * factor),
          cash: roundClean(a.cash * factor),
          rsu: roundClean(a.rsu * factor),
        }));
        return syncLedger(prev, accounts);
      });
      setImportMsg({
        tone: "ok",
        text: `Imported ${result.accounts.length} account${
          result.accounts.length === 1 ? "" : "s"
        } from ${file.name} — parsed locally in your browser, nothing uploaded.`,
      });
    },
    [state.rsuSymbol, syncLedger],
  );

  const onFileInputChange = useCallback(
    (e: ChangeEvent<HTMLInputElement>) => {
      const file = e.target.files?.[0];
      if (file) void applyPositionsCsv(file);
      e.target.value = ""; // allow re-importing the same file later
    },
    [applyPositionsCsv],
  );

  const onCardDragOver = useCallback((e: DragEvent<HTMLDivElement>) => {
    e.preventDefault(); // required so the drop event fires
    setDragActive(true);
  }, []);

  const onCardDragLeave = useCallback((e: DragEvent<HTMLDivElement>) => {
    const next = e.relatedTarget;
    if (
      next instanceof Node &&
      e.currentTarget.contains(next)
    ) {
      return; // still inside the card (moving over a child element)
    }
    setDragActive(false);
  }, []);

  const onCardDrop = useCallback(
    (e: DragEvent<HTMLDivElement>) => {
      e.preventDefault();
      setDragActive(false);
      const file = e.dataTransfer.files?.[0];
      if (file) void applyPositionsCsv(file);
    },
    [applyPositionsCsv],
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
    setImportMsg(null);
    setConfirmClear(false);
    // RsuUnwindTool re-reads localStorage when its tab remounts.
  }, []);

  // ---------- local JSON import (100% in-browser, nothing uploaded) ----------
  const jsonInputRef = useRef<HTMLInputElement>(null);

  const applyImportedJson = useCallback(async (file: File) => {
    setImportMsg(null);
    let parsed: unknown;
    try {
      parsed = JSON.parse(await file.text());
    } catch {
      setImportMsg({
        tone: "err",
        text: "That file isn't valid JSON — please try again.",
      });
      return;
    }
    const root =
      parsed != null && typeof parsed === "object"
        ? (parsed as Record<string, unknown>)
        : {};
    // Accept the Export JSON shape ({ portfolio, rsu_lots }) or a bare planner state.
    const portfolioSource = root.portfolio ?? root.portfolioState ?? parsed;
    const lotsSource = root.rsuLots ?? root.rsu_lots;
    const nextState = sanitizePortfolioState(portfolioSource);
    savePortfolioState(nextState);
    setState(nextState);
    let lotCount: number | null = null;
    if (Array.isArray(lotsSource)) {
      const lots = sanitizeRsuLots(lotsSource);
      saveRsuLots(lots);
      lotCount = lots.length;
    }
    window.dispatchEvent(new Event(LOCAL_PORTFOLIO_CHANGE_EVENT));
    setImportMsg({
      tone: "ok",
      text:
        lotCount == null
          ? `Imported ${file.name} — planner state restored locally.`
          : `Imported ${file.name} — planner & ${lotCount} RSU lot${
              lotCount === 1 ? "" : "s"
            } restored locally.`,
    });
  }, []);

  const onJsonFileInputChange = useCallback(
    (e: ChangeEvent<HTMLInputElement>) => {
      const file = e.target.files?.[0];
      if (file) void applyImportedJson(file);
      e.target.value = ""; // allow re-importing the same file later
    },
    [applyImportedJson],
  );

  // ---------- zero-knowledge encrypted vault sync (Chunk 21) ----------
  const [vaultOpen, setVaultOpen] = useState(false);
  const [vaultExists, setVaultExists] = useState(false);
  const [vaultUpdatedAt, setVaultUpdatedAt] = useState<string | null>(null);
  // The passphrase lives ONLY in React state — never localStorage/sessionStorage,
  // and it is cleared whenever the drawer locks or closes.
  const [vaultPassphrase, setVaultPassphrase] = useState("");
  const [vaultBusy, setVaultBusy] = useState(false);
  const [vaultMsg, setVaultMsg] = useState<ImportMessage | null>(null);
  const [confirmVaultDelete, setConfirmVaultDelete] = useState(false);

  // Quietly cue "cloud backup exists" on mount; fail silently when offline,
  // unauthenticated, or the backend is unreachable.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const res = await fetchEncryptedVault();
        if (cancelled) return;
        setVaultExists(res.exists);
        setVaultUpdatedAt(res.vault?.updated_at ?? null);
      } catch {
        // No vault cue — stay silent.
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const closeVaultDrawer = useCallback(() => {
    setVaultOpen(false);
    setVaultPassphrase(""); // Lock: drop the passphrase from React state.
    setVaultMsg(null);
    setConfirmVaultDelete(false);
  }, []);

  const onVaultEncryptSave = useCallback(async () => {
    setVaultBusy(true);
    setVaultMsg(null);
    try {
      // Encryption happens entirely here in the browser before any network call.
      const blob = await encryptVaultJson(
        {
          exportedAt: new Date().toISOString(),
          portfolio: state,
          rsuLots: loadRsuLots(),
        },
        vaultPassphrase,
      );
      const res = await putEncryptedVault(blob);
      setVaultExists(res.exists);
      setVaultUpdatedAt(res.vault?.updated_at ?? null);
      setVaultPassphrase("");
      setVaultMsg({
        tone: "ok",
        text: "Vault encrypted in your browser and saved — the server only holds ciphertext.",
      });
    } catch (err) {
      setVaultMsg({
        tone: "err",
        text: err instanceof Error ? err.message : "Vault save failed.",
      });
    } finally {
      setVaultBusy(false);
    }
  }, [state, vaultPassphrase]);

  const onVaultUnlockRestore = useCallback(async () => {
    setVaultBusy(true);
    setVaultMsg(null);
    try {
      const res = await fetchEncryptedVault();
      if (!res.exists || !res.vault) {
        throw new Error("No encrypted vault found on the server.");
      }
      const payload = await decryptVaultJson<{
        portfolio?: unknown;
        rsuLots?: unknown;
      }>(res.vault, vaultPassphrase);
      let applied = false;
      if (payload.portfolio != null) {
        const nextState = sanitizePortfolioState(payload.portfolio);
        savePortfolioState(nextState);
        setState(nextState);
        applied = true;
      }
      if (Array.isArray(payload.rsuLots)) {
        const lots = sanitizeRsuLots(payload.rsuLots);
        saveRsuLots(lots);
        applied = true;
      }
      setVaultExists(true);
      setVaultUpdatedAt(res.vault.updated_at);
      setVaultPassphrase("");
      if (applied) {
        window.dispatchEvent(new Event(LOCAL_PORTFOLIO_CHANGE_EVENT));
      }
      setVaultMsg({
        tone: "ok",
        text: applied
          ? "Vault unlocked — planner & RSU lots restored locally."
          : "Vault unlocked, but it contained no planner data.",
      });
    } catch (err) {
      setVaultMsg({
        tone: "err",
        text: err instanceof Error ? err.message : "Vault restore failed.",
      });
    } finally {
      setVaultBusy(false);
    }
  }, [vaultPassphrase]);

  const onVaultDelete = useCallback(async () => {
    setVaultBusy(true);
    setVaultMsg(null);
    try {
      await deleteEncryptedVault();
      setVaultExists(false);
      setVaultUpdatedAt(null);
      setConfirmVaultDelete(false);
      setVaultPassphrase("");
      setVaultMsg({
        tone: "ok",
        text: "Encrypted backup deleted from the server.",
      });
    } catch (err) {
      setVaultMsg({
        tone: "err",
        text: err instanceof Error ? err.message : "Vault delete failed.",
      });
    } finally {
      setVaultBusy(false);
    }
  }, []);

  // ---------- render ----------
  const equityWidth = Math.max(0, Math.min(100, plan.totalEquityPct));
  const cashWidth = Math.max(0, Math.min(100 - equityWidth, plan.totalCashPct));
  const rsuWidth = Math.max(0, 100 - equityWidth - cashWidth);
  // Raw $ figures are shown only when the Hide Amounts mask is off; the
  // ledger always carries dollars, so it counts as "dollars visible" context.
  const dollarsVisible =
    !state.hideAmounts && (state.mode === "dollars" || state.accounts.length > 0);
  const unitSuffix = state.unitScale === "thousands" ? "k" : "$";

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
            {acct.weightPct.toFixed(1)}% wt
            {dollarsVisible && acct.balance != null
              ? ` · ${fmtMoney(acct.balance)}`
              : ""}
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
                    {dollarsVisible && t.dollars != null ? ` · ${fmtMoney(t.dollars)}` : ""}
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

  return (
    <div className="stack" style={{ gap: 16 }}>
      {/* ================= utility bar ================= */}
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
              className={state.unitScale === "thousands" ? "seg-btn active" : "seg-btn"}
              onClick={() => onUnitScaleChange("thousands")}
            >
              $k (Thousands)
            </button>
            <button
              type="button"
              className={state.unitScale === "dollars" ? "seg-btn active" : "seg-btn"}
              onClick={() => onUnitScaleChange("dollars")}
            >
              Exact $
            </button>
          </div>

          <button
            type="button"
            className={state.hideAmounts ? "btn primary" : "btn"}
            aria-pressed={state.hideAmounts}
            title="Mask raw $ / $k figures everywhere and show percentages only"
            onClick={() => patchState({ hideAmounts: !state.hideAmounts })}
          >
            Hide Amounts
          </button>

          <span className="header-spacer" />

          <input
            ref={jsonInputRef}
            type="file"
            accept=".json,application/json"
            style={{ display: "none" }}
            onChange={onJsonFileInputChange}
            aria-label="Import local JSON export"
          />
          <button className="btn" onClick={() => jsonInputRef.current?.click()}>
            Import JSON
          </button>
          <button className="btn" onClick={onExportJson}>
            Export JSON
          </button>
          <button
            className="btn"
            aria-expanded={vaultOpen}
            title={
              vaultExists
                ? "Encrypted cloud backup exists — open vault sync"
                : "Optional encrypted cloud backup (zero-knowledge)"
            }
            onClick={() => {
              setVaultMsg(null);
              setConfirmVaultDelete(false);
              setVaultOpen((v) => !v);
            }}
          >
            <span className="row" style={{ gap: 6, flexWrap: "nowrap" }}>
              Sync Vault
              {vaultExists && (
                <>
                  <span
                    aria-hidden
                    style={{
                      width: 7,
                      height: 7,
                      borderRadius: 4,
                      background: "var(--up)",
                      display: "inline-block",
                    }}
                  />
                  <span className="muted" style={{ fontSize: 11 }}>
                    Synced
                  </span>
                </>
              )}
            </span>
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

      {/* ============ encrypted vault drawer (Chunk 21, zero-knowledge) ============ */}
      {vaultOpen && (
        <div className="card" style={{ padding: "12px 14px" }}>
          <div
            className="row"
            style={{ gap: 8, justifyContent: "space-between", flexWrap: "wrap" }}
          >
            <span style={{ fontSize: 13.5, fontWeight: 700 }}>
              Encrypted Vault Sync
            </span>
            {vaultExists && (
              <span className="badge neutral mono" style={{ fontSize: 11 }}>
                Cloud backup{vaultUpdatedAt ? ` · ${vaultUpdatedAt.slice(0, 10)}` : ""}
              </span>
            )}
          </div>
          <p className="muted" style={{ fontSize: 12, margin: "6px 0 10px" }}>
            Optional encrypted backup — encrypted in your browser with your
            passphrase before saving.
          </p>
          {!isWebCryptoAvailable() && (
            <p style={{ color: "var(--down)", fontSize: 12.5, marginBottom: 10 }}>
              This browser has no Web Crypto support — vault sync is unavailable
              here.
            </p>
          )}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void onVaultEncryptSave();
            }}
            className="stack"
            style={{ gap: 10 }}
          >
            <input
              className="input"
              type="password"
              name="vault-passphrase"
              autoComplete="current-password"
              placeholder="Passphrase (min 8 chars)"
              value={vaultPassphrase}
              onChange={(e) => setVaultPassphrase(e.target.value)}
              style={{ maxWidth: 320 }}
              aria-label="Vault passphrase"
            />
            <div
              className="row"
              style={{ gap: 8, flexWrap: "wrap", alignItems: "center" }}
            >
              <button
                className="btn primary"
                type="submit"
                disabled={vaultBusy || !isWebCryptoAvailable()}
              >
                {vaultBusy ? "Working…" : "Encrypt & Save"}
              </button>
              {vaultExists && (
                <button
                  className="btn"
                  type="button"
                  disabled={vaultBusy}
                  onClick={() => void onVaultUnlockRestore()}
                >
                  Unlock &amp; Restore
                </button>
              )}
              {vaultExists &&
                (confirmVaultDelete ? (
                  <span className="row" style={{ gap: 6, flexWrap: "nowrap" }}>
                    <span className="muted" style={{ fontSize: 12 }}>
                      Delete the cloud backup?
                    </span>
                    <button
                      className="btn"
                      type="button"
                      style={{ color: "var(--down)", whiteSpace: "nowrap" }}
                      disabled={vaultBusy}
                      onClick={() => void onVaultDelete()}
                    >
                      Yes, delete
                    </button>
                    <button
                      className="btn"
                      type="button"
                      onClick={() => setConfirmVaultDelete(false)}
                    >
                      Cancel
                    </button>
                  </span>
                ) : (
                  <button
                    className="btn"
                    type="button"
                    disabled={vaultBusy}
                    onClick={() => setConfirmVaultDelete(true)}
                  >
                    Delete Backup
                  </button>
                ))}
              <span className="header-spacer" />
              <button className="btn" type="button" onClick={closeVaultDrawer}>
                Close / Lock
              </button>
            </div>
            {vaultMsg && (
              <span
                role="status"
                style={{
                  fontSize: 12.5,
                  color:
                    vaultMsg.tone === "err" ? "var(--down)" : "var(--accent)",
                }}
              >
                {vaultMsg.text}
              </span>
            )}
          </form>
        </div>
      )}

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

      {/* ================= multi-account ledger ================= */}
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
        <div
          className="row"
          style={{ gap: 8, justifyContent: "space-between", marginBottom: 4 }}
        >
          <div className="card-title" style={{ marginBottom: 0 }}>
            Your Accounts
          </div>
          <div className="row" style={{ gap: 8 }}>
            <input
              ref={fileInputRef}
              type="file"
              accept=".csv,text/csv"
              style={{ display: "none" }}
              onChange={onFileInputChange}
              aria-label="Import brokerage Positions CSV"
            />
            <button
              className="btn"
              onClick={() => fileInputRef.current?.click()}
            >
              Import Positions CSV
            </button>
            <button className="btn primary" onClick={addAccount}>
              + Add Account
            </button>
          </div>
        </div>

        <p className="muted" style={{ fontSize: 12, marginBottom: 10 }}>
          Enter rough amounts in {state.unitScale === "thousands" ? "$k" : "exact $"} (or drop a
          Fidelity / Schwab / Vanguard / E*TRADE Positions CSV) — percentages and totals
          calculate automatically.
        </p>

        {importMsg && (
          <div
            role="status"
            style={{
              fontSize: 12.5,
              marginBottom: 10,
              color: importMsg.tone === "err" ? "var(--down)" : "var(--accent)",
            }}
          >
            {importMsg.text}
          </div>
        )}

        {state.accounts.length === 0 ? (
          <p className="muted" style={{ fontSize: 13 }}>
            No accounts yet — click <strong>+ Add Account</strong> or drop a
            brokerage Positions CSV onto this card. Everything stays on this
            device.
          </p>
        ) : (
          <div style={{ overflowX: "auto" }}>
            <table className="md-report-table" style={{ margin: 0 }}>
              <thead>
                <tr>
                  <th>Account Name</th>
                  <th>Tax Type</th>
                  <th>Equities</th>
                  <th>Cash / T-Bills</th>
                  <th>RSUs</th>
                  <th>Emergency</th>
                  <th aria-label="Remove" />
                </tr>
              </thead>
              <tbody>
                {state.accounts.map((acct) => (
                  <tr key={acct.id}>
                    <td>
                      <input
                        className="input"
                        style={{ fontSize: 12.5, padding: "4px 8px", minWidth: 150 }}
                        placeholder="Account name"
                        value={acct.name}
                        onChange={(e) =>
                          updateAccount(acct.id, { name: e.target.value })
                        }
                      />
                    </td>
                    <td>
                      <select
                        className="input"
                        style={{ fontSize: 12.5, padding: "4px 8px" }}
                        value={acct.taxType}
                        onChange={(e) =>
                          updateAccount(acct.id, {
                            taxType: e.target.value as AccountKey,
                          })
                        }
                      >
                        <option value="roth">Roth</option>
                        <option value="traditional">Traditional</option>
                        <option value="taxable">Taxable</option>
                      </select>
                    </td>
                    <td>
                      <span className="row" style={{ gap: 4, flexWrap: "nowrap" }}>
                        <input
                          className="input mono"
                          type="number"
                          inputMode="decimal"
                          min={0}
                          style={{ fontSize: 12.5, padding: "4px 8px", width: 90 }}
                          value={acct.equity}
                          onChange={(e) =>
                            updateAccount(acct.id, {
                              equity: parseNumInput(e.target.value),
                            })
                          }
                        />
                        <span className="muted mono" style={{ fontSize: 11.5 }}>
                          {unitSuffix}
                        </span>
                      </span>
                    </td>
                    <td>
                      <span className="row" style={{ gap: 4, flexWrap: "nowrap" }}>
                        <input
                          className="input mono"
                          type="number"
                          inputMode="decimal"
                          min={0}
                          style={{ fontSize: 12.5, padding: "4px 8px", width: 90 }}
                          value={acct.cash}
                          onChange={(e) =>
                            updateAccount(acct.id, {
                              cash: parseNumInput(e.target.value),
                            })
                          }
                        />
                        <span className="muted mono" style={{ fontSize: 11.5 }}>
                          {unitSuffix}
                        </span>
                      </span>
                    </td>
                    <td>
                      <span className="row" style={{ gap: 4, flexWrap: "nowrap" }}>
                        <input
                          className="input mono"
                          type="number"
                          inputMode="decimal"
                          min={0}
                          style={{ fontSize: 12.5, padding: "4px 8px", width: 90 }}
                          value={acct.rsu}
                          onChange={(e) =>
                            updateAccount(acct.id, {
                              rsu: parseNumInput(e.target.value),
                            })
                          }
                        />
                        <span className="muted mono" style={{ fontSize: 11.5 }}>
                          {unitSuffix}
                        </span>
                      </span>
                    </td>
                    <td>
                      <input
                        type="checkbox"
                        title="Exclude from investing allocation math"
                        aria-label={`Exclude ${acct.name || "account"} from investing allocation math`}
                        checked={acct.excludeFromInvestable === true}
                        onChange={(e) =>
                          updateAccount(acct.id, {
                            excludeFromInvestable: e.target.checked,
                          })
                        }
                      />
                    </td>
                    <td>
                      <button
                        className="btn"
                        style={{ padding: "2px 9px", fontSize: 13 }}
                        onClick={() => removeAccount(acct.id)}
                        aria-label={`Remove ${acct.name || "account"}`}
                      >
                        ×
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {ledgerRollup && (
          <div
            className="row mono muted"
            style={{
              gap: 14,
              marginTop: 12,
              paddingTop: 10,
              borderTop: "1px solid var(--line-soft)",
              fontSize: 12,
              flexWrap: "wrap",
            }}
          >
            {!state.hideAmounts && (
              <span>
                Investable Total{" "}
                <strong style={{ color: "var(--fg)" }}>
                  {fmtMoney(ledgerRollup.investableTotalDollars)}
                </strong>
              </span>
            )}
            <span>
              Roth {ledgerRollup.slices.roth.sharePct.toFixed(0)}% · Traditional{" "}
              {ledgerRollup.slices.traditional.sharePct.toFixed(0)}% · Taxable{" "}
              {ledgerRollup.slices.taxable.sharePct.toFixed(0)}%
            </span>
            {!state.hideAmounts && ledgerRollup.emergencyTotalDollars > 0 && (
              <span>
                Emergency Reserve{" "}
                <strong style={{ color: "var(--fg)" }}>
                  {fmtMoney(ledgerRollup.emergencyTotalDollars)}
                </strong>
              </span>
            )}
          </div>
        )}
      </div>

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
            {dollarsVisible && plan.totalBalance > 0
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
