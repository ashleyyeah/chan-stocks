/**
 * 100% browser-local portfolio rebalance planning & RSU tax-lot unwind math.
 *
 * STRICT PRIVACY CONTRACT: this module NEVER touches the network and NEVER
 * sends any personal number (account weights, dollar balances, tax brackets,
 * RSU lots) to a backend or LLM. All state lives only in `localStorage` under
 * the two keys below; every calculation runs client-side in pure TypeScript.
 * The ONLY network calls made anywhere near this feature are the public
 * `fetchChanStructure("SPY")` and `fetchChanStructure(rsuSymbol)` market-data
 * fetches performed by the components, which carry no personal data.
 */

import type { MacroRegime, TickerAnalysis } from "@/lib/api";

// ---------- storage keys & core types ----------

export const PORTFOLIO_STORAGE_KEY = "chan-local-portfolio-v1";
export const RSU_LOTS_STORAGE_KEY = "chan-local-rsu-lots-v1";

/**
 * Fired on `window` whenever local portfolio/RSU data is replaced wholesale
 * (JSON import or encrypted-vault restore), so sibling tools like the RSU
 * Unwind table refresh without a page reload.
 */
export const LOCAL_PORTFOLIO_CHANGE_EVENT = "chan-local-portfolio-change";

export type InputMode = "percent" | "dollars";

/** US federal ordinary-income marginal brackets relevant to capital gains. */
export type FederalBracket = 12 | 22 | 24 | 32 | 35 | 37;

/** 0 = no state tax, 5 = moderate (~5%), 10 = high (~9–11%, e.g. CA/NY/NJ). */
export type StateTaxTier = 0 | 5 | 10;

export type StrategyMode = "strategy_a" | "strategy_b";

/** Unit the ledger amounts are entered in — typing `50` means `$50k` by default. */
export type UnitScale = "thousands" | "dollars";

/** One row of the Multi-Account Ledger (never leaves the device). */
export interface AccountEntry {
  id: string;
  name: string;
  taxType: AccountKey; // "roth" | "traditional" | "taxable"
  /** Broad ETFs / stocks, in the current unitScale. */
  equity: number;
  /** Cash / T-Bills / Money Market, in the current unitScale. */
  cash: number;
  /** Company single-stock RSUs, in the current unitScale. */
  rsu: number;
  /** e.g. an off-limits Emergency Fund — excluded from investable math. */
  excludeFromInvestable?: boolean;
}

/** One account's local-only inputs (never leaves the device). */
export interface AccountSlice {
  /** % of investable portfolio — used in "percent" mode. */
  sharePct: number;
  /** Local-only $ balance — used in "dollars" mode. */
  balance: number;
  /** 0..100 broad ETFs (IVV / VTI …). */
  equityPct: number;
  /** 0..100 money market / SGOV / T-Bills. */
  cashPct: number;
  /** 0..100 company single-stock RSUs (only nonzero on Taxable by default). */
  rsuPct: number;
}

export interface LocalPortfolioState {
  mode: InputMode;
  strategyMode: StrategyMode;
  /**
   * Continuous Core Equity Floor (0..100%): minimum equity exposure you keep
   * untouched even in a confirmed Weekly Downtrend. Replaces a rigid A/B
   * binary with a smooth spectrum (10% = Strategy B, 70% = Strategy A,
   * 100% = Stockpile Inflows Only / never sell).
   */
  coreFloorPct: number;
  federalBracket: FederalBracket;
  stateTaxTier: StateTaxTier;
  /** Optional company RSU ticker, e.g. "AAPL" (public data only). */
  rsuSymbol: string;
  singleStockCapPct: number;
  /** Ledger unit: thousands ($k, default) or exact dollars. */
  unitScale: UnitScale;
  /** When true the UI masks raw $ / $k figures and shows % only. */
  hideAmounts: boolean;
  /** Multi-Account Ledger — the primary input whenever it is non-empty. */
  accounts: AccountEntry[];
  roth: AccountSlice;
  traditional: AccountSlice;
  taxable: AccountSlice;
}

/** One vesting tranche of company RSUs, entered by hand — never uploaded. */
export interface RsuLot {
  id: string;
  /** "YYYY-MM-DD". */
  vestDate: string;
  shares: number;
  vestPrice: number;
}

// ---------- defaults ----------

export const DEFAULT_ACCOUNT_SLICE: AccountSlice = {
  sharePct: 0,
  balance: 0,
  equityPct: 0,
  cashPct: 0,
  rsuPct: 0,
};

let accountIdCounter = 0;

/** Collision-safe id for ledger rows (same style as RSU lot ids). */
export function newAccountId(): string {
  accountIdCounter += 1;
  return `acct-${Date.now().toString(36)}-${accountIdCounter}`;
}

/** Starter ledger in $k — comfortable rough amounts, fully editable. */
export function defaultAccountEntries(): AccountEntry[] {
  return [
    {
      id: newAccountId(),
      name: "Roth 401(k)",
      taxType: "roth",
      equity: 10,
      cash: 30,
      rsu: 0,
    },
    {
      id: newAccountId(),
      name: "Traditional 401(k)",
      taxType: "traditional",
      equity: 25,
      cash: 0,
      rsu: 0,
    },
    {
      id: newAccountId(),
      name: "Taxable Brokerage",
      taxType: "taxable",
      equity: 15,
      cash: 15,
      rsu: 0,
    },
    {
      id: newAccountId(),
      name: "Emergency T-Bills",
      taxType: "taxable",
      equity: 0,
      cash: 15,
      rsu: 0,
      excludeFromInvestable: true,
    },
  ];
}

// ---------- multi-account ledger roll-up ----------

export interface AccountRollup {
  /** Exact-dollar slices per tax bucket, ready to feed the plan math. */
  slices: Record<AccountKey, AccountSlice>;
  /** Sum of every excludeFromInvestable row (Emergency Fund), in dollars. */
  emergencyTotalDollars: number;
  /** Sum of all non-excluded rows, in dollars. */
  investableTotalDollars: number;
}

/**
 * Automatic roll-up of the Multi-Account Ledger into the three tax buckets:
 * multiplies every amount by 1000 ($k) or 1 (exact $), separates
 * `excludeFromInvestable` rows into `emergencyTotalDollars`, and sums the
 * rest by `taxType` into exact dollar balances + internal mixes + portfolio
 * share percentages. Zero manual summing needed anywhere in the UI.
 */
export function rollupAccountsToSlices(
  accounts: AccountEntry[],
  unitScale: UnitScale,
): AccountRollup {
  const factor = unitScale === "thousands" ? 1000 : 1;
  const buckets: Record<AccountKey, { equity: number; cash: number; rsu: number }> =
    {
      roth: { equity: 0, cash: 0, rsu: 0 },
      traditional: { equity: 0, cash: 0, rsu: 0 },
      taxable: { equity: 0, cash: 0, rsu: 0 },
    };
  let emergencyTotalDollars = 0;

  for (const entry of accounts) {
    const equity = Math.max(0, Number.isFinite(entry.equity) ? entry.equity : 0) * factor;
    const cash = Math.max(0, Number.isFinite(entry.cash) ? entry.cash : 0) * factor;
    const rsu = Math.max(0, Number.isFinite(entry.rsu) ? entry.rsu : 0) * factor;
    if (entry.excludeFromInvestable) {
      emergencyTotalDollars += equity + cash + rsu;
      continue;
    }
    const bucket =
      entry.taxType === "roth" || entry.taxType === "traditional"
        ? buckets[entry.taxType]
        : buckets.taxable;
    bucket.equity += equity;
    bucket.cash += cash;
    bucket.rsu += rsu;
  }

  const round2 = (x: number) => Math.round(x * 100) / 100;
  let investableTotalDollars = 0;
  const slices = {} as Record<AccountKey, AccountSlice>;
  for (const key of Object.keys(buckets) as AccountKey[]) {
    const b = buckets[key];
    const balance = round2(b.equity + b.cash + b.rsu);
    investableTotalDollars += balance;
    slices[key] = {
      sharePct: 0, // filled in below once the total is known
      balance,
      equityPct: b.equity,
      cashPct: b.cash,
      rsuPct: b.rsu,
    };
  }
  for (const key of Object.keys(slices) as AccountKey[]) {
    slices[key].sharePct =
      investableTotalDollars > 0
        ? round2((slices[key].balance / investableTotalDollars) * 100)
        : 0;
  }

  return {
    slices,
    emergencyTotalDollars: round2(emergencyTotalDollars),
    investableTotalDollars: round2(investableTotalDollars),
  };
}

export function defaultPortfolioState(): LocalPortfolioState {
  const accounts = defaultAccountEntries();
  // Legacy slices stay cleanly derived from the starter ledger so every
  // consumer (and the JSON export) sees one consistent picture.
  const rollup = rollupAccountsToSlices(accounts, "thousands");
  return {
    mode: "percent",
    strategyMode: "strategy_a",
    coreFloorPct: 70,
    federalBracket: 32,
    stateTaxTier: 10,
    rsuSymbol: "",
    singleStockCapPct: 15,
    unitScale: "thousands",
    hideAmounts: false,
    accounts,
    roth: rollup.slices.roth,
    traditional: rollup.slices.traditional,
    taxable: rollup.slices.taxable,
  };
}

// ---------- pure tax / regime helpers ----------

/** Long-term capital gains rate for a federal bracket (12% → 0%, 37% → 20%). */
export function ltcgRateForFederal(bracket: FederalBracket): 0 | 15 | 20 {
  if (bracket === 12) return 0;
  if (bracket === 37) return 20;
  return 15;
}

/**
 * RSU supplemental withholding gap: employers withhold a flat 22% federal on
 * vest income, so anyone above the 22% bracket under-withholds by the delta.
 */
export function rsuWithholdingGapPct(bracket: FederalBracket): number {
  return Math.max(0, bracket - 22);
}

export interface RegimeTargets {
  uptrend: number;
  consolidation: number;
  downtrend: number;
  postureLabel: string;
}

/**
 * Smoothly interpolate Uptrend / Consolidation / Downtrend equity targets from
 * a continuous Core Equity Floor (0..100%):
 *  - 10%  -> Up 70% / Consolidation 50% / Down 10%  (textbook Strategy B)
 *  - 40%  -> Up 85% / Consolidation 68% / Down 40%  (Balanced)
 *  - 70%  -> Up 100% / Consolidation 85% / Down 70% (textbook Strategy A)
 *  - 100% -> Up 100% / Consolidation 100% / Down 100% (Stockpile inflows only)
 */
export function regimeTargetsForCoreFloor(coreFloorPct: number): RegimeTargets {
  const floor = Math.round(Math.min(100, Math.max(0, coreFloorPct)));
  const downtrend = floor;
  const uptrend = Math.min(100, Math.round(70 + Math.max(0, floor - 10) * 0.5));
  const consolidation =
    floor <= 70
      ? Math.min(
          100,
          Math.max(downtrend, Math.round(50 + (floor - 10) * (35 / 60))),
        )
      : Math.min(100, Math.round(85 + (floor - 70) * 0.5));

  let postureLabel: string;
  if (floor <= 20) postureLabel = "Defensive · Pure Chan";
  else if (floor <= 55) postureLabel = "Balanced Core + Tactical";
  else if (floor <= 85) postureLabel = "Growth Core + Tactical";
  else postureLabel = "Full Compounding (Pause Inflows Only)";

  return { uptrend, consolidation, downtrend, postureLabel };
}

/** Live SPY target broad-equity % from the continuous Core Equity Floor. */
export function targetEquityPctForCoreFloor(
  coreFloorPct: number,
  macroRegime: MacroRegime,
): number {
  const t = regimeTargetsForCoreFloor(coreFloorPct);
  switch (macroRegime) {
    case "weekly_uptrend":
      return t.uptrend;
    case "weekly_zhongshu_chop":
      return t.consolidation;
    case "weekly_downtrend":
      return t.downtrend;
  }
}

/** Live SPY target broad-equity % per legacy strategy mode + weekly macro regime. */
export function targetEquityPctForRegime(
  strategyMode: StrategyMode,
  macroRegime: MacroRegime,
): number {
  return targetEquityPctForCoreFloor(
    strategyMode === "strategy_a" ? 70 : 10,
    macroRegime,
  );
}

export const MACRO_REGIME_LABEL: Record<MacroRegime, string> = {
  weekly_uptrend: "Weekly Uptrend",
  weekly_zhongshu_chop: "Weekly Consolidation (盘整)",
  weekly_downtrend: "Weekly Downtrend",
};

export function macroRegimeLabel(regime: MacroRegime): string {
  return MACRO_REGIME_LABEL[regime] ?? regime;
}

// ---------- plan output types ----------

export type PlanTone = "up" | "neutral" | "dev" | "down" | "accent";

export interface PlanNote {
  id: string;
  tone: PlanTone;
  title: string;
  body: string;
}

/** One concrete deployment tranche anchored to live SPY Chan levels. */
export interface PlanTranche {
  id: string;
  label: string;
  /** Account equity % before this tranche. */
  fromPct: number;
  /** Account equity % after this tranche. */
  toPct: number;
  trigger: string;
  /** $ to deploy (dollars mode only; null in percent mode). */
  dollars: number | null;
}

export type AccountKey = "roth" | "traditional" | "taxable";

export interface AccountPlan {
  key: AccountKey;
  label: string;
  /** Normalized weight of this account in the whole portfolio (0..100). */
  weightPct: number;
  /** Dollar balance in dollars mode, else null. */
  balance: number | null;
  /** Normalized internal mix (equity + cash + rsu = 100). */
  equityPct: number;
  cashPct: number;
  rsuPct: number;
  /** Dollar amounts per bucket (dollars mode only, else null). */
  equityDollars: number | null;
  cashDollars: number | null;
  rsuDollars: number | null;
  tranches: PlanTranche[];
  notes: PlanNote[];
}

export interface ChecklistItem {
  id: string;
  tone: PlanTone;
  label: string;
  detail: string;
}

export interface PortfolioPlan {
  /** Regime actually used (from live SPY, or neutral chop default offline). */
  regime: MacroRegime;
  regimeFromLiveSpy: boolean;
  spyClose: number | null;
  spyWeeklyZd: number | null;
  spyWeeklyZg: number | null;
  spyDailyPoc: number | null;
  weeklySell3Confirmed: boolean;
  rsuSymbol: string;
  rsuRegime: MacroRegime | null;
  rsuClose: number | null;
  rsuWeeklyZg: number | null;
  /** Weighted whole-portfolio mix (0..100 each). */
  totalEquityPct: number;
  totalCashPct: number;
  totalRsuPct: number;
  /** Sum of balances in dollars mode, else 0. */
  totalBalance: number;
  targetEquityPct: number;
  /** Target minus (broad equities + RSU single-stock) risk exposure. */
  equityGapPct: number;
  /** Target minus broad-ETF-only exposure (RSUs excluded). */
  etfOnlyGapPct: number;
  /** Raw (pre-normalization) sum of the three account shares. */
  weightsSum: number;
  weightsNeedNormalize: boolean;
  /** Sum of every excludeFromInvestable ledger row (Emergency Fund), $0 without a ledger. */
  emergencyReserveDollars: number;
  /** Unit scale the ledger amounts are entered in. */
  unitScale: UnitScale;
  accounts: AccountPlan[];
  checklist: ChecklistItem[];
}

// ---------- normalization helpers ----------

function clampNum(v: unknown, min: number, max: number, fallback: number): number {
  const n = typeof v === "number" && Number.isFinite(v) ? v : fallback;
  return Math.min(max, Math.max(min, n));
}

function normalizeMix(slice: AccountSlice): {
  equityPct: number;
  cashPct: number;
  rsuPct: number;
} {
  const e = Math.max(0, slice.equityPct);
  const c = Math.max(0, slice.cashPct);
  const r = Math.max(0, slice.rsuPct);
  const sum = e + c + r;
  if (sum <= 0) {
    // Nothing entered for this account: assume fully invested, never crash.
    return { equityPct: 100, cashPct: 0, rsuPct: 0 };
  }
  return {
    equityPct: (e / sum) * 100,
    cashPct: (c / sum) * 100,
    rsuPct: (r / sum) * 100,
  };
}

function accountWeight(
  state: LocalPortfolioState,
  slice: AccountSlice,
): number {
  return state.mode === "percent"
    ? Math.max(0, slice.sharePct)
    : Math.max(0, slice.balance);
}

// ---------- main plan computation ----------

const ACCOUNT_LABELS: Record<AccountKey, string> = {
  roth: "Roth 401(k) / IRA",
  traditional: "Traditional 401(k)",
  taxable: "Taxable Brokerage",
};

function fmtMoney(n: number): string {
  return `$${Math.round(n).toLocaleString("en-US")}`;
}

function fmtPct(n: number, digits = 1): string {
  return `${n.toFixed(digits)}%`;
}

function fmtPrice(v: number | null | undefined): string {
  return v == null || !Number.isFinite(v) ? "—" : `$${v.toFixed(2)}`;
}

/**
 * Compute the full rebalance plan. `spyAnalysis` / `rsuAnalysis` are the
 * PUBLIC market-data fetch results (TickerAnalysis); no personal state is
 * read from them — they only contribute regime, close, and Chan levels.
 */
export function computePortfolioPlan(
  state: LocalPortfolioState,
  spyAnalysis: TickerAnalysis | null,
  rsuAnalysis: TickerAnalysis | null,
): PortfolioPlan {
  const regime: MacroRegime =
    spyAnalysis?.directive.macro_regime ?? "weekly_zhongshu_chop";
  const regimeFromLiveSpy = spyAnalysis != null;
  const weeklySell3Confirmed = Boolean(
    spyAnalysis?.interval_nesting.strict_weekly_sell3_confirmed,
  );
  const confirmedWeeklyDowntrend =
    regime === "weekly_downtrend" || weeklySell3Confirmed;

  const effectiveCoreFloor =
    typeof state.coreFloorPct === "number" && Number.isFinite(state.coreFloorPct)
      ? state.coreFloorPct
      : state.strategyMode === "strategy_b"
        ? 10
        : 70;
  const targetEquityPct = targetEquityPctForCoreFloor(effectiveCoreFloor, regime);

  // ----- account weights & internal mixes (all normalized, never crash) -----
  // The Multi-Account Ledger rolls up automatically into the three tax
  // buckets whenever it is non-empty; legacy percent/dollar slices remain the
  // fallback for states saved before the ledger existed.
  const rollup =
    state.accounts.length > 0
      ? rollupAccountsToSlices(state.accounts, state.unitScale)
      : null;
  const slices: Record<AccountKey, AccountSlice> = rollup
    ? rollup.slices
    : {
        roth: state.roth,
        traditional: state.traditional,
        taxable: state.taxable,
      };
  // The ledger always carries real dollar balances, so it behaves like dollars
  // mode regardless of the legacy `mode` field.
  const dollarsMode = state.mode === "dollars" || rollup != null;
  const keys: AccountKey[] = ["roth", "traditional", "taxable"];
  const rawWeights = rollup
    ? keys.map((k) => rollup.slices[k].balance)
    : keys.map((k) => accountWeight(state, slices[k]));
  const weightsSum = rawWeights.reduce((a, b) => a + b, 0);
  const weightBase = weightsSum > 0 ? weightsSum : null;

  const totalBalance = dollarsMode
    ? keys.reduce((sum, k) => sum + Math.max(0, slices[k].balance), 0)
    : 0;

  let totalEquityPct = 0;
  let totalCashPct = 0;
  let totalRsuPct = 0;

  const accounts: AccountPlan[] = keys.map((key, i) => {
    const slice = slices[key];
    const weight =
      weightBase != null ? (rawWeights[i] / weightBase) * 100 : 100 / 3;
    const mix = normalizeMix(slice);
    totalEquityPct += (weight / 100) * mix.equityPct;
    totalCashPct += (weight / 100) * mix.cashPct;
    totalRsuPct += (weight / 100) * mix.rsuPct;

    const dollars = dollarsMode ? Math.max(0, slice.balance) : null;
    return {
      key,
      label: ACCOUNT_LABELS[key],
      weightPct: weight,
      balance: dollars,
      equityPct: mix.equityPct,
      cashPct: mix.cashPct,
      rsuPct: mix.rsuPct,
      equityDollars: dollars != null ? (dollars * mix.equityPct) / 100 : null,
      cashDollars: dollars != null ? (dollars * mix.cashPct) / 100 : null,
      rsuDollars: dollars != null ? (dollars * mix.rsuPct) / 100 : null,
      tranches: [],
      notes: [],
    };
  });

  const roth = accounts[0];
  const traditional = accounts[1];
  const taxable = accounts[2];

  // ----- SPY / RSU live anchors -----
  const spyClose = spyAnalysis?.daily_indicators.close ?? null;
  const spyWeeklyZd = spyAnalysis?.pivots.weekly_zd ?? null;
  const spyWeeklyZg = spyAnalysis?.pivots.weekly_zg ?? null;
  const spyDailyPoc = spyAnalysis?.pivots.daily_poc ?? null;
  const rsuRegime: MacroRegime | null =
    rsuAnalysis?.directive.macro_regime ?? null;
  const rsuClose = rsuAnalysis?.daily_indicators.close ?? null;
  const rsuWeeklyZg = rsuAnalysis?.pivots.weekly_zg ?? null;

  // ----- Roth: deploy excess cash into broad equities (IVV), tax-free -----
  {
    const deployable = roth.cashPct; // normalized % of the account
    const ceiling = 100 - roth.rsuPct; // RSU sleeve is never deployed here
    const room = ceiling - roth.equityPct;

    if (confirmedWeeklyDowntrend) {
      roth.notes.push({
        id: "roth-hold",
        tone: "down",
        title: "Pause deployment — Weekly Downtrend confirmed",
        body:
          "SPY is in a confirmed Weekly Downtrend" +
          (weeklySell3Confirmed ? " (strict Weekly 三卖 below ZD)" : "") +
          ". Park new cash in the Roth money market fund — growth stays tax-free — and re-arm only after price reclaimes Weekly ZD" +
          (spyWeeklyZd != null ? ` (${fmtPrice(spyWeeklyZd)})` : "") +
          " or a Weekly buy signal prints.",
      });
    } else if (deployable > 20 && room > 0.5) {
      // Split the deployable cash into 3 concrete tranches (40% / 40% / rest),
      // anchored to live SPY Weekly ZD hold / ZG breakout levels.
      const targetA = roth.equityPct + room * 0.4;
      const targetB = roth.equityPct + room * 0.8;
      const targetC = ceiling;
      const mkDollars = (pp: number) =>
        roth.balance != null ? (roth.balance * pp) / 100 : null;

      roth.tranches.push(
        {
          id: "roth-a",
          label: "Tranche A · Immediate weekly DCA",
          fromPct: roth.equityPct,
          toPct: targetA,
          trigger:
            "Start this week" +
            (spyDailyPoc != null
              ? ` — ladder buys around Daily POC ${fmtPrice(spyDailyPoc)}`
              : ""),
          dollars: mkDollars(targetA - roth.equityPct),
        },
        {
          id: "roth-b",
          label: "Tranche B · ZD hold / ZG breakout",
          fromPct: targetA,
          toPct: targetB,
          trigger:
            `On SPY Weekly ZD hold (close > ${fmtPrice(spyWeeklyZd)})` +
            ` or Weekly ZG breakout (close > ${fmtPrice(spyWeeklyZg)})`,
          dollars: mkDollars(targetB - targetA),
        },
        {
          id: "roth-c",
          label: "Tranche C · Final completion",
          fromPct: targetB,
          toPct: targetC,
          trigger:
            "After Tranche B confirms, or at the next monthly review — finish deploying into IVV",
          dollars: mkDollars(targetC - targetB),
        },
      );
      roth.notes.push({
        id: "roth-deploy",
        tone: "up",
        title: `Deploy ${fmtPct(deployable, 0)} cash into IVV — tax-free`,
        body:
          "Roth cash earns nothing while compounding tax-free: move it into broad equities (IVV) in 3 tranches. Every dollar of growth and every dividend stays permanently tax-exempt.",
      });
    } else {
      roth.notes.push({
        id: "roth-healthy",
        tone: "up",
        title: "Cash buffer healthy — keep DCA-ing",
        body: `Cash is only ${fmtPct(roth.cashPct, 0)} of the account. Continue weekly DCA into IVV and let the Roth compound untouched.`,
      });
    }
    roth.notes.push({
      id: "roth-drip",
      tone: "accent",
      title: "DRIP ON",
      body: "Automatic dividend reinvestment is free inside the Roth — turn it on for IVV.",
    });
  }

  // ----- Traditional 401(k): #1 tax-free rotation buffer -----
  {
    if (confirmedWeeklyDowntrend) {
      traditional.notes.push({
        id: "trad-buffer",
        tone: "dev",
        title: "#1 tax-free rotation buffer — Weekly 三卖 confirmed",
        body:
          "SPY confirmed a Weekly 3rd Sell (三卖) below Weekly ZD" +
          (spyWeeklyZd != null ? ` (${fmtPrice(spyWeeklyZd)})` : "") +
          ". Rotate contributions and the tactical sleeve into SGOV here first: moving money between retirement accounts is never a taxable event, so this is the cleanest place to absorb risk-off.",
      });
    } else {
      traditional.notes.push({
        id: "trad-dca",
        tone: "up",
        title: "Keep pre-tax DCA into IVV",
        body:
          `No Weekly 三卖 confirmation — continue automatic contributions into broad equities (IVV). Target for this regime is ${fmtPct(targetEquityPct, 0)} equity.`,
      });
    }
    traditional.notes.push({
      id: "trad-swings",
      tone: "neutral",
      title: "Home for high-frequency Daily swings",
      body: "Route all Daily SPY/SGOV tactical trades here — zero capital-gains drag inside the 401(k).",
    });
    traditional.notes.push({
      id: "trad-drip",
      tone: "accent",
      title: "DRIP ON",
      body: "Dividends reinvest into IVV automatically; no tax event inside the traditional account.",
    });
  }

  // ----- Taxable: VTI pair, DRIP OFF, dry powder, RSU flags -----
  {
    taxable.notes.push({
      id: "tax-vti",
      tone: "neutral",
      title: "Use VTI for broad exposure (wash-sale-safe pair)",
      body: "VTI ≈ IVV (~99% correlated) but is not “substantially identical” to the IRS: harvest VTI losses here while IVV DCA keeps running in the 401(k)/Roth.",
    });
    taxable.notes.push({
      id: "tax-drip",
      tone: "accent",
      title: "DRIP OFF",
      body: "Turn dividend reinvestment off; sweep dividends into SGOV/T-Bills and avoid tiny auto-lots that complicate Specific-ID harvesting.",
    });

    if (state.stateTaxTier > 0) {
      taxable.notes.push({
        id: "tax-tbills",
        tone: "up",
        title: `T-Bill/SGOV dry powder — ~${state.stateTaxTier}% state-tax advantage`,
        body: `T-Bill & SGOV interest is exempt from state income tax. At the ~${state.stateTaxTier}% tier, every $10,000 parked here saves ≈${fmtMoney(
          (10000 * state.stateTaxTier) / 100,
        )}/yr in state tax vs a taxable HYSA — and stays ready for Weekly-ZD dip buys.`,
      });
    } else {
      taxable.notes.push({
        id: "tax-tbills",
        tone: "neutral",
        title: "Keep T-Bill/SGOV dry powder",
        body: "Hold the cash sleeve in SGOV/T-Bills so dip buys at Weekly ZD never wait on a settlement.",
      });
    }

    if (totalRsuPct > state.singleStockCapPct) {
      taxable.notes.push({
        id: "tax-rsu-cap",
        tone: "dev",
        title: `RSU concentration ${fmtPct(totalRsuPct, 1)} > ${fmtPct(
          state.singleStockCapPct,
          0,
        )} cap`,
        body: "Single-stock RSUs exceed the cap. Wind them down via the RSU Unwind tab: pair underwater lots with highest-cost long-term gain lots to exit at $0 net capital-gains tax.",
      });
    }
    if (rsuRegime === "weekly_downtrend" && state.rsuSymbol.trim() !== "") {
      taxable.notes.push({
        id: "tax-rsu-trend",
        tone: "down",
        title: `${state.rsuSymbol.trim().toUpperCase()} is in Weekly Downtrend`,
        body:
          "Accelerate the RSU wind-down: sell systematically into Weekly bounces toward ZG" +
          (rsuWeeklyZg != null ? ` (${fmtPrice(rsuWeeklyZg)})` : "") +
          ", or collar large low-basis positions instead of realizing gains.",
      });
    }
  }

  // ----- Tax & account-hygiene checklist -----
  const ltcg = ltcgRateForFederal(state.federalBracket);
  const withGap = rsuWithholdingGapPct(state.federalBracket);
  const checklist: ChecklistItem[] = [
    {
      id: "chk-ltcg",
      tone: ltcg === 0 ? "up" : "neutral",
      label: `Long-term capital gains: ${ltcg}% federal`,
      detail:
        ltcg === 0
          ? "At the 12% bracket your long-term gains are taxed 0% — LT lots are nearly free to harvest."
          : `Federal bracket ${state.federalBracket}% → long-term gains taxed ${ltcg}%. Prefer holding >1 year before selling Taxable lots.`,
    },
    {
      id: "chk-withhold",
      tone: withGap > 0 ? "dev" : "neutral",
      label:
        withGap > 0
          ? `RSU withholding gap: +${withGap}pp under-withheld`
          : "RSU withholding OK at this bracket",
      detail:
        withGap > 0
          ? `Employers withhold a flat 22% supplemental rate; at ${state.federalBracket}% you owe ~${withGap}pp more per vest. Fund quarterly estimates or raise W-4 step-2 so no surprise bill lands in April.`
          : "Flat 22% supplemental withholding covers your marginal rate — no extra estimated payments needed for RSU vests.",
    },
    {
      id: "chk-state",
      tone: state.stateTaxTier > 0 ? "up" : "neutral",
      label:
        state.stateTaxTier > 0
          ? `State-tax sweep: T-Bills/SGOV save ~${state.stateTaxTier}% on interest`
          : "No state tax on interest — HYSA vs T-Bills is a yield choice",
      detail:
        state.stateTaxTier > 0
          ? `At the ~${state.stateTaxTier}% tier, each $10,000 of cash parked in T-Bills/SGOV avoids ≈${fmtMoney(
              (10000 * state.stateTaxTier) / 100,
            )}/yr of state tax vs a taxable HYSA.`
          : "No state income tax here: compare raw yields between HYSA and SGOV/T-Bills.",
    },
    {
      id: "chk-drip",
      tone: "accent",
      label: "DRIP: ON in Roth & Traditional · OFF in Taxable",
      detail:
        "Retirement accounts reinvest dividends free of drag; the Taxable account sweeps dividends to SGOV so Specific-ID lot selection stays clean.",
    },
    {
      id: "chk-wash",
      tone: "neutral",
      label: "Wash-sale pairing: IVV (401k/Roth) + VTI (Taxable)",
      detail:
        "Harvest VTI losses in the Taxable account while IVV DCA continues in retirement accounts — correlated but not substantially identical, so the position is never washed.",
    },
  ];

  return {
    regime,
    regimeFromLiveSpy,
    spyClose,
    spyWeeklyZd,
    spyWeeklyZg,
    spyDailyPoc,
    weeklySell3Confirmed,
    rsuSymbol: state.rsuSymbol.trim().toUpperCase(),
    rsuRegime,
    rsuClose,
    rsuWeeklyZg,
    totalEquityPct,
    totalCashPct,
    totalRsuPct,
    totalBalance,
    targetEquityPct,
    equityGapPct: targetEquityPct - (totalEquityPct + totalRsuPct),
    etfOnlyGapPct: targetEquityPct - totalEquityPct,
    weightsSum,
    weightsNeedNormalize:
      !dollarsMode && Math.abs(weightsSum - 100) > 0.5,
    emergencyReserveDollars: rollup ? rollup.emergencyTotalDollars : 0,
    unitScale: state.unitScale,
    accounts,
    checklist,
  };
}

// ---------- RSU tax-lot unwind ----------

export type RsuLotBucket = "loss" | "long_term_gain" | "short_term_gain";

export const RSU_LOT_BUCKET_LABEL: Record<RsuLotBucket, string> = {
  loss: "Underwater (tax-loss)",
  long_term_gain: "Long-term gain (>1 yr)",
  short_term_gain: "Short-term gain (≤1 yr)",
};

export interface RsuLotAnalysis {
  id: string;
  vestDate: string;
  shares: number;
  vestPrice: number;
  currentValue: number;
  /** Unrealized $ gain (positive) or loss (negative). */
  gainLoss: number;
  gainLossPct: number;
  heldDays: number;
  bucket: RsuLotBucket;
}

export interface RsuPairingResult {
  /** $ of long-term gains consumed to offset the underwater losses. */
  pairedGainDollars: number;
  /** Underwater $ fully offset by that pairing (equals pairedGainDollars when losses ≥ LT gains). */
  pairedLossDollars: number;
  /** Shares of LT gain lots consumed by the pairing (may be fractional on the last lot). */
  pairedShares: number;
  /** Whole LT lots fully consumed. */
  pairedWholeLots: number;
  /** True when the last (highest-cost) LT lot was only partially consumed. */
  hadPartialLot: boolean;
  /** Remaining taxable $ after pairing (LT leftovers + all ST gains). */
  netTaxableGainDollars: number;
  /** Estimated tax on the remaining gains at LTCG + state tier. */
  estimatedTaxDollars: number;
  /** Combined federal LTCG + state rate in percentage points. */
  effectiveRatePct: number;
}

export interface RsuUnwindResult {
  lots: RsuLotAnalysis[];
  totalShares: number;
  totalCostBasis: number;
  totalValue: number;
  /** Negative $ — sum of all underwater lots. */
  totalLossDollars: number;
  totalLtGainDollars: number;
  totalStGainDollars: number;
  pairing: RsuPairingResult;
  monthlyVests: boolean;
  washSaleNote: string;
}

function parseIsoDate(s: string): Date | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s.trim());
  if (!m) return null;
  const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  return Number.isNaN(d.getTime()) ? null : d;
}

/** Whole days between two "YYYY-MM-DD" dates (asOf − vest), ≥ 0. */
export function heldDaysBetween(vestDate: string, asOfDate: string): number {
  const vest = parseIsoDate(vestDate);
  const asOf = parseIsoDate(asOfDate);
  if (!vest || !asOf) return 0;
  const ms = asOf.getTime() - vest.getTime();
  return ms <= 0 ? 0 : Math.floor(ms / 86_400_000);
}

/** Today's local date as "YYYY-MM-DD" (for the RSU tool's as-of anchor). */
export function todayIsoDate(): string {
  const d = new Date();
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

/**
 * Bucket every RSU lot and compute the tax-neutral pairing: underwater losses
 * are offset against LONG-TERM gain lots starting with the HIGHEST-cost basis
 * first, so the remaining (taxable) gains stay on the lowest-basis lots.
 */
export function analyzeRsuLots(
  lots: RsuLot[],
  currentPrice: number,
  asOfDate: string,
  federalBracket: FederalBracket,
  stateTaxTier: StateTaxTier,
  monthlyVests: boolean,
): RsuUnwindResult {
  const price = Number.isFinite(currentPrice) && currentPrice > 0 ? currentPrice : 0;

  const analyzed: RsuLotAnalysis[] = lots.map((lot) => {
    const shares = Math.max(0, lot.shares);
    const vestPrice = Math.max(0, lot.vestPrice);
    const currentValue = shares * price;
    const gainLoss = currentValue - shares * vestPrice;
    const heldDays = heldDaysBetween(lot.vestDate, asOfDate);
    let bucket: RsuLotBucket;
    if (price > 0 && currentPrice < vestPrice) {
      bucket = "loss";
    } else if (heldDays > 365) {
      bucket = "long_term_gain";
    } else {
      bucket = "short_term_gain";
    }
    return {
      id: lot.id,
      vestDate: lot.vestDate,
      shares,
      vestPrice,
      currentValue,
      gainLoss,
      gainLossPct:
        vestPrice > 0 ? ((price - vestPrice) / vestPrice) * 100 : 0,
      heldDays,
      bucket,
    };
  });

  const totalShares = analyzed.reduce((s, l) => s + l.shares, 0);
  const totalCostBasis = analyzed.reduce((s, l) => s + l.shares * l.vestPrice, 0);
  const totalValue = analyzed.reduce((s, l) => s + l.currentValue, 0);
  const totalLossDollars = analyzed
    .filter((l) => l.bucket === "loss")
    .reduce((s, l) => s + l.gainLoss, 0); // negative
  const totalLtGainDollars = analyzed
    .filter((l) => l.bucket === "long_term_gain")
    .reduce((s, l) => s + l.gainLoss, 0);
  const totalStGainDollars = analyzed
    .filter((l) => l.bucket === "short_term_gain")
    .reduce((s, l) => s + l.gainLoss, 0);

  // ----- tax-neutral pairing: highest-cost LT lots first -----
  const lossPool = Math.max(0, -totalLossDollars);
  const ltLots = analyzed
    .filter((l) => l.bucket === "long_term_gain" && l.gainLoss > 0)
    .sort((a, b) => b.vestPrice - a.vestPrice); // highest cost basis first

  let remainingLoss = lossPool;
  let pairedGainDollars = 0;
  let pairedShares = 0;
  let pairedWholeLots = 0;
  let hadPartialLot = false;
  for (const lot of ltLots) {
    if (remainingLoss <= 0) break;
    const take = Math.min(remainingLoss, lot.gainLoss);
    pairedGainDollars += take;
    remainingLoss -= take;
    if (take >= lot.gainLoss) {
      // Lot fully consumed by the pairing.
      pairedShares += lot.shares;
      pairedWholeLots += 1;
    } else {
      // Partial consumption of the last (highest-cost) lot.
      const fraction = lot.gainLoss > 0 ? take / lot.gainLoss : 0;
      pairedShares += lot.shares * fraction;
      hadPartialLot = true;
      break;
    }
  }

  const netTaxableGainDollars =
    Math.max(0, totalLtGainDollars - pairedGainDollars) + totalStGainDollars;
  const ltcg = ltcgRateForFederal(federalBracket);
  const effectiveRatePct = ltcg + stateTaxTier;
  const estimatedTaxDollars = (netTaxableGainDollars * effectiveRatePct) / 100;

  const washSaleNote = monthlyVests
    ? "Monthly auto-sell vests enabled: every new vest is fresh shares with a brand-new basis, so the 30-day wash-sale window keeps unlocking — you can re-harvest losses monthly without waiting between manual buys. Selling underwater lots and repurchasing inside 30 days still disallows the loss, so let the monthly vest flow (or the 31st day) do the re-entry."
    : "Wash-sale rule: if you buy the same RSU shares within 30 days before or after selling at a loss, the loss is disallowed. With manual vests, wait 31 days to re-enter — or enable monthly auto-sell vests so each new vest provides fresh, wash-safe share flow.";

  return {
    lots: analyzed,
    totalShares,
    totalCostBasis,
    totalValue,
    totalLossDollars,
    totalLtGainDollars,
    totalStGainDollars,
    pairing: {
      pairedGainDollars,
      pairedLossDollars: pairedGainDollars,
      pairedShares,
      pairedWholeLots,
      hadPartialLot,
      netTaxableGainDollars,
      estimatedTaxDollars,
      effectiveRatePct,
    },
    monthlyVests,
    washSaleNote,
  };
}

// ---------- SSR-safe localStorage persistence ----------

function isInputMode(v: unknown): v is InputMode {
  return v === "percent" || v === "dollars";
}

function isStrategyMode(v: unknown): v is StrategyMode {
  return v === "strategy_a" || v === "strategy_b";
}

function isUnitScale(v: unknown): v is UnitScale {
  return v === "thousands" || v === "dollars";
}

function sanitizeAccountEntry(raw: unknown): AccountEntry | null {
  if (raw == null || typeof raw !== "object") return null;
  const o = raw as Record<string, unknown>;
  const name =
    typeof o.name === "string" && o.name.trim() !== ""
      ? o.name.trim().slice(0, 60)
      : "";
  if (!name) return null;
  const taxType: AccountKey =
    o.taxType === "roth" || o.taxType === "traditional" || o.taxType === "taxable"
      ? o.taxType
      : "taxable";
  return {
    id: typeof o.id === "string" && o.id !== "" ? o.id : newAccountId(),
    name,
    taxType,
    equity: clampNum(o.equity, 0, 1e9, 0),
    cash: clampNum(o.cash, 0, 1e9, 0),
    rsu: clampNum(o.rsu, 0, 1e9, 0),
    excludeFromInvestable: o.excludeFromInvestable === true,
  };
}

/**
 * Backward-compatible migration: an old payload without an `accounts` array
 * gets a ledger synthesized from its legacy roth/traditional/taxable slices so
 * existing users lose nothing. Dollar-mode balances convert exactly to $k;
 * percent-mode shares map 1:1 onto $k, preserving the user's ratios.
 */
function synthesizeAccountsFromSlices(
  slices: Record<AccountKey, AccountSlice>,
  mode: InputMode,
): AccountEntry[] {
  const round2 = (x: number) => Math.round(x * 100) / 100;
  const entries: AccountEntry[] = [];
  for (const key of Object.keys(slices) as AccountKey[]) {
    const slice = slices[key];
    const totalK =
      mode === "dollars" && slice.balance > 0
        ? slice.balance / 1000
        : Math.max(0, slice.sharePct);
    if (totalK <= 0) continue;
    entries.push({
      id: newAccountId(),
      name: ACCOUNT_LABELS[key],
      taxType: key,
      equity: round2(totalK * (slice.equityPct / 100)),
      cash: round2(totalK * (slice.cashPct / 100)),
      rsu: round2(totalK * (slice.rsuPct / 100)),
    });
  }
  return entries;
}

const FEDERAL_BRACKETS: FederalBracket[] = [12, 22, 24, 32, 35, 37];
const STATE_TIERS: StateTaxTier[] = [0, 5, 10];

function sanitizeSlice(raw: unknown, fallback: AccountSlice): AccountSlice {
  if (raw == null || typeof raw !== "object") return { ...fallback };
  const o = raw as Record<string, unknown>;
  return {
    sharePct: clampNum(o.sharePct, 0, 100, fallback.sharePct),
    balance: clampNum(o.balance, 0, 1e12, fallback.balance),
    equityPct: clampNum(o.equityPct, 0, 100, fallback.equityPct),
    cashPct: clampNum(o.cashPct, 0, 100, fallback.cashPct),
    rsuPct: clampNum(o.rsuPct, 0, 100, fallback.rsuPct),
  };
}

export function sanitizePortfolioState(raw: unknown): LocalPortfolioState {
  const d = defaultPortfolioState();
  if (raw == null || typeof raw !== "object") return d;
  const o = raw as Record<string, unknown>;
  const bracket = FEDERAL_BRACKETS.includes(o.federalBracket as FederalBracket)
    ? (o.federalBracket as FederalBracket)
    : d.federalBracket;
  const tier = STATE_TIERS.includes(o.stateTaxTier as StateTaxTier)
    ? (o.stateTaxTier as StateTaxTier)
    : d.stateTaxTier;
  const resolvedStrategy = isStrategyMode(o.strategyMode)
    ? o.strategyMode
    : d.strategyMode;
  const fallbackFloor = resolvedStrategy === "strategy_b" ? 10 : 70;
  return {
    mode: isInputMode(o.mode) ? o.mode : d.mode,
    strategyMode: resolvedStrategy,
    coreFloorPct: clampNum(o.coreFloorPct, 0, 100, fallbackFloor),
    federalBracket: bracket,
    stateTaxTier: tier,
    rsuSymbol:
      typeof o.rsuSymbol === "string"
        ? o.rsuSymbol.trim().toUpperCase().slice(0, 10)
        : d.rsuSymbol,
    singleStockCapPct: clampNum(
      o.singleStockCapPct,
      1,
      100,
      d.singleStockCapPct,
    ),
    unitScale: isUnitScale(o.unitScale) ? o.unitScale : d.unitScale,
    hideAmounts: o.hideAmounts === true,
    accounts: Array.isArray(o.accounts)
      ? (o.accounts
          .map(sanitizeAccountEntry)
          .filter((a): a is AccountEntry => a != null))
      : (() => {
          // Legacy payload with no ledger: synthesize one from the old slices.
          const roth = sanitizeSlice(o.roth, d.roth);
          const traditional = sanitizeSlice(o.traditional, d.traditional);
          const taxable = sanitizeSlice(o.taxable, d.taxable);
          const migrated = synthesizeAccountsFromSlices(
            { roth, traditional, taxable },
            isInputMode(o.mode) ? o.mode : d.mode,
          );
          return migrated.length > 0 ? migrated : defaultAccountEntries();
        })(),
    roth: sanitizeSlice(o.roth, d.roth),
    traditional: sanitizeSlice(o.traditional, d.traditional),
    taxable: sanitizeSlice(o.taxable, d.taxable),
  };
}

export function loadPortfolioState(): LocalPortfolioState {
  if (typeof window === "undefined") return defaultPortfolioState();
  try {
    const raw = window.localStorage.getItem(PORTFOLIO_STORAGE_KEY);
    if (!raw) return defaultPortfolioState();
    return sanitizePortfolioState(JSON.parse(raw));
  } catch {
    return defaultPortfolioState();
  }
}

export function savePortfolioState(state: LocalPortfolioState): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(
      PORTFOLIO_STORAGE_KEY,
      JSON.stringify(state),
    );
  } catch {
    // ignore quota / private-mode errors
  }
}

export function clearPortfolioState(): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.removeItem(PORTFOLIO_STORAGE_KEY);
  } catch {
    // ignore
  }
}

// ---------- RSU lots persistence (separate key) ----------

let rsuIdCounter = 0;

/** Collision-safe id for hand-entered RSU lots. */
export function newRsuLotId(): string {
  rsuIdCounter += 1;
  return `lot-${Date.now().toString(36)}-${rsuIdCounter}`;
}

function sanitizeRsuLot(raw: unknown): RsuLot | null {
  if (raw == null || typeof raw !== "object") return null;
  const o = raw as Record<string, unknown>;
  const vestDate = typeof o.vestDate === "string" ? o.vestDate.trim() : "";
  if (!parseIsoDate(vestDate)) return null;
  const shares = clampNum(o.shares, 0, 1e9, 0);
  const vestPrice = clampNum(o.vestPrice, 0, 1e7, 0);
  if (shares <= 0 || vestPrice <= 0) return null;
  return {
    id: typeof o.id === "string" && o.id ? o.id : newRsuLotId(),
    vestDate,
    shares,
    vestPrice,
  };
}

export function loadRsuLots(): RsuLot[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = window.localStorage.getItem(RSU_LOTS_STORAGE_KEY);
    if (!raw) return [];
    return sanitizeRsuLots(JSON.parse(raw));
  } catch {
    return [];
  }
}

/**
 * Sanitize an arbitrary unknown value (e.g. imported JSON or a decrypted
 * vault payload) into a list of valid RSU lots, dropping invalid entries.
 */
export function sanitizeRsuLots(raw: unknown): RsuLot[] {
  if (!Array.isArray(raw)) return [];
  return raw.map(sanitizeRsuLot).filter((l): l is RsuLot => l != null);
}

export function saveRsuLots(lots: RsuLot[]): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(RSU_LOTS_STORAGE_KEY, JSON.stringify(lots));
  } catch {
    // ignore quota / private-mode errors
  }
}

export function clearRsuLots(): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.removeItem(RSU_LOTS_STORAGE_KEY);
  } catch {
    // ignore
  }
}