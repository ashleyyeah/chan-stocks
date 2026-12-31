/**
 * Typed API client for the Chan-Stocks FastAPI backend.
 * Mirrors src/chan_stocks/models.py and src/chan_stocks/api/server.py.
 */

export function getApiBaseUrl(): string {
  // "same-origin": served behind a reverse proxy (Caddy in docker-compose)
  // that routes /api/* to the FastAPI backend, so relative URLs just work.
  if (process.env.NEXT_PUBLIC_API_URL === "same-origin") {
    return "";
  }
  if (process.env.NEXT_PUBLIC_API_URL) {
    return process.env.NEXT_PUBLIC_API_URL;
  }
  if (typeof window !== "undefined") {
    return `${window.location.protocol}//${window.location.hostname}:8000`;
  }
  return "http://127.0.0.1:8000";
}

export const API_BASE_URL: string = getApiBaseUrl();

export type Timeframe = "1Month" | "1Week" | "1Day" | "2Hour" | "1Hour";
export type AssetClass = "core_etf" | "individual_stock" | "cash_etf";

// ---------- OHLCV ----------

export interface OhlcvBar {
  /** "YYYY-MM-DD" for daily/weekly bars, unix seconds for hourly bars. */
  time: string | number;
  open: number | null;
  high: number | null;
  low: number | null;
  close: number | null;
  volume: number | null;
}

export interface OhlcvResponse {
  symbol: string;
  timeframe: Timeframe;
  has_live_bar: boolean;
  /** True when strictly-older bars exist (or may still be backfilled). */
  has_more?: boolean;
  bars: OhlcvBar[];
}

// ---------- Indicators ----------

export interface IndicatorPoint {
  time: string | number;
  ema_21: number | null;
  sma_50: number | null;
  sma_120: number | null;
  sma_200: number | null;
  rsi_14: number | null;
  cci_20: number | null;
  pmo: number | null;
  pmo_signal: number | null;
  pmo_diff: number | null;
  slow_stoch_k: number | null;
  slow_stoch_d: number | null;
  stoch_rsi_14: number | null;
  macd: number | null;
  macd_signal: number | null;
  macd_hist: number | null;
}

export interface VolumeProfileBin {
  price_low: number;
  price_high: number;
  price_mid: number;
  up_volume: number;
  down_volume: number;
  total_volume: number;
}

export interface VolumeProfileResult {
  poc: number;
  vah: number;
  val: number;
  total_volume: number;
  value_area_pct: number;
  bins: VolumeProfileBin[];
}

export interface IndicatorSnapshot {
  timestamp: string;
  close: number;
  ema_21: number | null;
  sma_50: number | null;
  sma_120: number | null;
  sma_200: number | null;
  pmo: number | null;
  pmo_signal: number | null;
  pmo_diff: number | null;
  macd: number | null;
  macd_signal: number | null;
  macd_hist: number | null;
  rsi_14: number | null;
  cci_20: number | null;
  slow_stoch_k: number | null;
  slow_stoch_d: number | null;
  stoch_rsi_14: number | null;
  volume_profile: VolumeProfileResult | null;
}

export interface IndicatorsResponse {
  symbol: string;
  timeframe: Timeframe;
  /** True when strictly-older indicator points exist (or may still be backfilled). */
  has_more?: boolean;
  snapshot: IndicatorSnapshot;
  series: IndicatorPoint[];
}

// ---------- Chan structure ----------

export type FractalKind = "top" | "bottom";

export interface Fractal {
  kind: FractalKind;
  merged_index: number;
  raw_index: number;
  timestamp: string;
  price: number;
  high: number;
  low: number;
}

export type StrokeDirection = "up" | "down";

export interface Stroke {
  index: number;
  direction: StrokeDirection;
  start_timestamp: string;
  end_timestamp: string;
  start_raw_index: number;
  end_raw_index: number;
  start_price: number;
  end_price: number;
  high: number;
  low: number;
  macd_area: number;
  macd_peak: number;
}

export interface DevelopingStroke {
  direction: StrokeDirection;
  start_timestamp: string;
  end_timestamp: string;
  start_raw_index: number;
  end_raw_index: number;
  start_price: number;
  end_price: number;
  bars_since_pivot: number;
  macd_area: number;
  macd_peak: number;
  developing_divergence: DivergenceKind | null;
  area_ratio: number | null;
  peak_ratio: number | null;
  reference_stroke_index: number | null;
}

export interface Zhongshu {
  index: number;
  start_timestamp: string;
  end_timestamp: string;
  start_stroke_index: number;
  end_stroke_index: number;
  /** Upper boundary (中枢上沿). */
  zg: number;
  /** Lower boundary (中枢下沿). */
  zd: number;
  /** Highest extreme inside the Zhongshu. */
  gg: number;
  /** Lowest extreme inside the Zhongshu. */
  dd: number;
  stroke_count: number;
  level: number;
  upgraded: boolean;
}

export type DivergenceKind = "top_divergence" | "bottom_divergence";

export interface DivergenceSignal {
  kind: DivergenceKind;
  timestamp: string;
  price: number;
  entering_stroke_index: number;
  leaving_stroke_index: number;
  entering_macd_area: number;
  leaving_macd_area: number;
  entering_macd_peak: number;
  leaving_macd_peak: number;
  area_ratio: number;
  peak_ratio: number;
}

export type ChanSignalType =
  | "buy_1"
  | "buy_2"
  | "buy_3"
  | "sell_1"
  | "sell_2"
  | "sell_3"
  | "zhongshu_expansion";

export interface ChanSignal {
  signal_type: ChanSignalType;
  label: string;
  timestamp: string;
  price: number;
  stroke_index: number;
  zhongshu_index: number | null;
  details: string;
}

export type TrendState = "uptrend" | "zhongshu_chop" | "downtrend";
export type PriceVsZhongshu = "above_zg" | "inside_zs" | "below_zd" | "no_zs";

export interface ChanTimeframeAnalysis {
  timeframe: Timeframe;
  merged_bar_count: number;
  fractal_count: number;
  stroke_count: number;
  latest_fractal: Fractal | null;
  latest_stroke: Stroke | null;
  active_zhongshu: Zhongshu | null;
  recent_zhongshus: Zhongshu[];
  divergences: DivergenceSignal[];
  signals: ChanSignal[];
  latest_signal: ChanSignal | null;
  trend_state: TrendState;
  price_vs_zhongshu: PriceVsZhongshu;
  strokes: Stroke[];
  developing_stroke?: DevelopingStroke | null;
}

export interface IntervalNestingResult {
  aligned: boolean;
  summary: string;
  weekly_context: string;
  daily_confirmation: string;
  near_weekly_key_smas: string[];
  strict_weekly_sell3_confirmed: boolean;
  hourly_confirmation?: string | null;
}

export interface PivotLevels {
  invalidation_level: number | null;
  zhongshu_expansion_level: number | null;
  breakdown_level: number | null;
  weekly_zg: number | null;
  weekly_zd: number | null;
  daily_zg: number | null;
  daily_zd: number | null;
  daily_poc: number | null;
}

export type RadarStatus = "Actionable Signal" | "Watchpoint Test" | "No Signal";

export type MacroRegime =
  | "weekly_uptrend"
  | "weekly_zhongshu_chop"
  | "weekly_downtrend";

export interface PortfolioDirective {
  radar_status: RadarStatus;
  macro_regime: MacroRegime;
  target_spy_pct: string;
  target_individual_pct: string;
  target_sgov_pct: string;
  account_routing: string;
  strategy_action: string;
  tax_guidance: string[];
  guardrail_notes: string[];
}

export interface TickerAnalysis {
  symbol: string;
  asset_class: AssetClass;
  as_of: string;
  has_live_bar: boolean;
  weekly_indicators: IndicatorSnapshot;
  daily_indicators: IndicatorSnapshot;
  hourly_indicators: IndicatorSnapshot | null;
  monthly_chan?: ChanTimeframeAnalysis | null;
  weekly_chan: ChanTimeframeAnalysis;
  daily_chan: ChanTimeframeAnalysis;
  two_hour_chan?: ChanTimeframeAnalysis | null;
  hourly_chan?: ChanTimeframeAnalysis | null;
  interval_nesting: IntervalNestingResult;
  pivots: PivotLevels;
  directive: PortfolioDirective;
  chart_path: string | null;
  weekly_chart_path: string | null;
}

// ---------- radar badge formatting ----------

/**
 * Format the Action Radar badge for a ticker analysis, mirroring the exact
 * priority order of the backend rules engine (`portfolio/rules.py`):
 * defensive breakdowns (weekly downtrend / confirmed strict weekly sell-3)
 * take precedence, then weekly buy signals (with buy_1 only near deep weekly
 * SMAs), then daily buy signals, then plain sell signals, then bare buy_1.
 */
export function formatRadarBadge(
  analysis: TickerAnalysis,
): { label: string; className: string } {
  if (analysis.directive.radar_status === "Watchpoint Test") {
    return { label: "Watchpoint Test", className: "badge" };
  }
  if (analysis.directive.radar_status !== "Actionable Signal") {
    return { label: analysis.directive.radar_status, className: "badge neutral" };
  }

  const wSig = analysis.weekly_chan.latest_signal?.signal_type ?? null;
  const dSig = analysis.daily_chan.latest_signal?.signal_type ?? null;
  const nearDeepWeeklySma = analysis.interval_nesting.near_weekly_key_smas.some(
    (s) => s.startsWith("120W SMA") || s.startsWith("200W SMA"),
  );

  if (
    analysis.directive.macro_regime === "weekly_downtrend" ||
    analysis.interval_nesting.strict_weekly_sell3_confirmed
  ) {
    return { label: "Actionable Sell (Defensive)", className: "badge down" };
  }
  if (wSig === "buy_2" || wSig === "buy_3" || (wSig === "buy_1" && nearDeepWeeklySma)) {
    return { label: "Actionable Buy", className: "badge up" };
  }
  if (dSig === "buy_2" || dSig === "buy_3") {
    return { label: "Actionable Buy", className: "badge up" };
  }
  if (
    dSig === "sell_2" ||
    dSig === "sell_3" ||
    wSig === "sell_2" ||
    wSig === "sell_3"
  ) {
    return { label: "Actionable Sell", className: "badge down" };
  }
  if (wSig === "buy_1" || dSig === "buy_1") {
    return { label: "Actionable Buy", className: "badge up" };
  }
  return { label: "Actionable Signal", className: "badge" };
}

// ---------- Sync ----------

export interface SyncResponse {
  symbol: string;
  daily_bars: number;
  hourly_bars: number;
}

// ---------- Reports & chartlists ----------

export interface MorningReportPayload {
  generated_at?: string;
  /** Report session date ("YYYY-MM-DD") the pipeline ran for. */
  as_of?: string;
  strategy_mode?: string;
  tickers: TickerAnalysis[];
}

export interface ReportRequest {
  sync?: boolean;
  llm_provider?: string;
  generate_charts_for?: "alerts_only" | "all" | "none";
  /** Optional watchlist to analyze (defaults to the server's configured list). */
  chartlist_name?: string;
}

export interface ReportResponse {
  report_id?: string;
  provider_used: string;
  report_path: string;
  html_path: string;
  json_path: string;
  markdown: string;
  payload: MorningReportPayload;
}

export interface ChartList {
  name: string;
  description: string;
  symbols: string[];
  updated_at: string;
}

export interface ChartListsResponse {
  chartlists: ChartList[];
}

// ---------- fetch helpers ----------

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${getApiBaseUrl()}${path}`, {
    ...init,
    // Always send the HttpOnly `chan_session` cookie for multi-user sessions.
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = (await res.json()) as { detail?: string };
      if (body.detail) detail = body.detail;
    } catch {
      // non-JSON error body; keep statusText
    }
    throw new Error(`API ${init?.method ?? "GET"} ${path} failed: ${detail}`);
  }
  return (await res.json()) as T;
}

export function fetchOhlcv(
  symbol: string,
  opts: {
    timeframe?: Timeframe;
    limit?: number;
    includeLive?: boolean;
    /** Return only bars strictly before this cursor ("YYYY-MM-DD" or unix seconds). */
    before?: string | number;
  } = {},
): Promise<OhlcvResponse> {
  const params = new URLSearchParams({
    timeframe: opts.timeframe ?? "1Day",
    limit: String(opts.limit ?? 252),
    include_live: String(opts.includeLive ?? false),
  });
  if (opts.before !== undefined) params.set("before", String(opts.before));
  return request<OhlcvResponse>(`/api/ohlcv/${encodeURIComponent(symbol)}?${params}`);
}

export function fetchIndicators(
  symbol: string,
  opts: {
    timeframe?: Timeframe;
    limit?: number;
    bins?: number;
    /** Return only indicator points strictly before this cursor. */
    before?: string | number;
    /** Optional per-indicator custom calculation periods. */
    indicatorParams?: Record<string, number | undefined>;
  } = {},
): Promise<IndicatorsResponse> {
  const params = new URLSearchParams({
    timeframe: opts.timeframe ?? "1Day",
    limit: String(opts.limit ?? 252),
    bins: String(opts.bins ?? 24),
  });
  if (opts.before !== undefined) params.set("before", String(opts.before));
  if (opts.indicatorParams) {
    for (const [k, v] of Object.entries(opts.indicatorParams)) {
      if (v !== undefined) params.set(k, String(v));
    }
  }
  return request<IndicatorsResponse>(
    `/api/indicators/${encodeURIComponent(symbol)}?${params}`,
  );
}

export function fetchChanStructure(
  symbol: string,
  opts: { assetClass?: AssetClass; includeLive?: boolean } = {},
): Promise<TickerAnalysis> {
  const params = new URLSearchParams({
    include_live: String(opts.includeLive ?? false),
  });
  if (opts.assetClass) params.set("asset_class", opts.assetClass);
  const qs = params.toString() ? `?${params}` : "";
  return request<TickerAnalysis>(`/api/chan/${encodeURIComponent(symbol)}${qs}`);
}

export function generateMorningReport(
  req: ReportRequest = {},
): Promise<ReportResponse> {
  return request<ReportResponse>("/api/report", {
    method: "POST",
    body: JSON.stringify({
      sync: req.sync ?? false,
      llm_provider: req.llm_provider ?? "template",
      generate_charts_for: req.generate_charts_for ?? "none",
      ...(req.chartlist_name ? { chartlist_name: req.chartlist_name } : {}),
    }),
  });
}

/**
 * Build the authenticated backend URL for an annotated chart PNG attached to
 * a saved report (`chart_path` / `weekly_chart_path`). Accepts absolute or
 * relative paths (both `/` and `\` separators); returns null when the value
 * is empty or not a `.png` snapshot.
 */
export function reportChartUrl(
  chartPath: string | null | undefined,
): string | null {
  if (!chartPath) return null;
  const segments = chartPath.split(/[/\\]/).filter((s) => s.length > 0);
  const basename = segments[segments.length - 1] ?? "";
  if (!basename.toLowerCase().endsWith(".png")) return null;
  return `${getApiBaseUrl()}/api/reports/charts/${encodeURIComponent(basename)}`;
}

/** Force an on-demand sync of a ticker into the backend's SQLite cache. */
export function syncSymbol(symbol: string): Promise<SyncResponse> {
  return request<SyncResponse>(
    `/api/sync/${encodeURIComponent(symbol.toUpperCase())}`,
    { method: "POST" },
  );
}

export function fetchChartLists(): Promise<ChartListsResponse> {
  return request<ChartListsResponse>("/api/chartlists");
}

export function saveChartList(list: {
  name: string;
  description?: string;
  symbols: string[];
}): Promise<ChartList> {
  return request<ChartList>("/api/chartlists", {
    method: "POST",
    body: JSON.stringify({
      name: list.name,
      description: list.description ?? "",
      symbols: list.symbols,
    }),
  });
}

export function deleteChartList(name: string): Promise<{ deleted: boolean }> {
  return request<{ deleted: boolean }>(
    `/api/chartlists/${encodeURIComponent(name)}`,
    { method: "DELETE" },
  );
}

// ---------- Backtest ----------

export interface BacktestVariant {
  name: string;
  description: string;
  strategy_mode: "strategy_a" | "strategy_b" | "buy_and_hold" | "dca_stockpile";
  strict_weekly_sell3_filter: boolean;
  overlap_tolerance_pct: number;
  allow_zhongshu_reclaim_buy2: boolean;
  uptrend_weight?: number | null;
  chop_weight?: number | null;
  downtrend_weight?: number | null;
}

export interface EquityPoint {
  date: string;
  close: number;
  equity: number;
  drawdown_pct: number;
  equity_weight: number;
  macro_regime: string;
  /** Cumulative capital contributed (initial deposit + paychecks) up to this date. */
  contributed?: number;
}

export interface BacktestVariantResult {
  variant: BacktestVariant;
  total_return_pct: number;
  cagr_pct: number;
  max_drawdown_pct: number;
  sharpe_ratio: number;
  calmar_ratio: number;
  time_in_market_pct: number;
  defensive_switches: number;
  whipsaw_exits: number;
  trades_count: number;
  /** Total capital contributed (initial deposit + paychecks); absent on legacy servers. */
  total_contributed?: number;
  ending_value?: number;
  net_profit?: number;
  /** Money-weighted annualized return (XIRR, %). */
  xirr_pct?: number;
  equity_curve: EquityPoint[];
}

export interface BacktestReport {
  symbol: string;
  start_date: string;
  end_date: string;
  bars_evaluated: number;
  step_days: number;
  sgov_annual_yield: number;
  results: BacktestVariantResult[];
  /** Earliest selectable Day 0 (first fully-warmed bar); null when unknown. */
  min_start_date?: string | null;
  /** Latest bar date available for the end-of-window picker. */
  max_end_date?: string | null;
  /** Initial capital used for this run ($). */
  initial_capital?: number;
  /** Paycheck contribution amount per period ($); 0 = lump sum. */
  contribution_amount?: number;
  /** Paycheck contribution frequency. */
  contribution_freq?: "none" | "weekly" | "biweekly" | "monthly";
}

export function fetchBacktest(
  symbol: string,
  opts: {
    step?: number;
    warmup?: number;
    sgovYield?: number;
    /** Initial capital in dollars (server default: 100000). */
    initialCapital?: number;
    /** Paycheck contribution amount in dollars per period (omit/0 = lump sum). */
    contributionAmount?: number;
    /** Paycheck contribution frequency. */
    contributionFreq?: "none" | "weekly" | "biweekly" | "monthly";
    /** Optional dynamic window start (Day 0), ISO "YYYY-MM-DD". */
    startDate?: string | null;
    /** Optional dynamic window end, ISO "YYYY-MM-DD" (empty = latest bar). */
    endDate?: string | null;
  } = {},
): Promise<BacktestReport> {
  const params = new URLSearchParams();
  if (opts.step != null) params.set("step", String(opts.step));
  if (opts.warmup != null) params.set("warmup", String(opts.warmup));
  if (opts.sgovYield != null) params.set("sgov_yield", String(opts.sgovYield));
  if (opts.initialCapital != null) params.set("initial_capital", String(opts.initialCapital));
  if (opts.contributionAmount != null)
    params.set("contribution_amount", String(opts.contributionAmount));
  if (opts.contributionFreq != null) params.set("contribution_freq", opts.contributionFreq);
  if (opts.startDate) params.set("start_date", opts.startDate);
  if (opts.endDate) params.set("end_date", opts.endDate);
  const qs = params.toString() ? `?${params}` : "";
  return request<BacktestReport>(`/api/backtest/${encodeURIComponent(symbol.toUpperCase())}${qs}`);
}

// ---------- Saved Report History ----------

export interface SavedReportMeta {
  filename: string;
  date: string;
  has_html: boolean;
  has_json: boolean;
  size_bytes: number;
  /** DB-backed reports expose the row id (== filename); disk legacy rows omit it. */
  id?: string;
  chartlist_name?: string;
  provider_used?: string;
}

// ---------- Auth (multi-user, HttpOnly cookie sessions) ----------

/** Event name broadcast on `window` after login/logout/register so the UI refreshes. */
export const AUTH_CHANGE_EVENT = "chan-auth-change";

export interface AuthUser {
  id: string;
  email: string;
  display_name: string;
  role: "admin" | "member" | string;
  has_password: boolean;
  has_google: boolean;
}

export interface AuthMeResponse {
  authenticated: boolean;
  auth_required: boolean;
  google_oauth_enabled: boolean;
  is_first_user: boolean;
  user: AuthUser | null;
}

export function fetchAuthMe(): Promise<AuthMeResponse> {
  return request<AuthMeResponse>("/api/auth/me");
}

export function loginWithPassword(
  email: string,
  password: string,
): Promise<{ user: AuthUser }> {
  return request<{ user: AuthUser }>("/api/auth/login", {
    method: "POST",
    body: JSON.stringify({ email, password }),
  });
}

export function registerWithPassword(body: {
  email: string;
  password: string;
  display_name?: string;
  invite_code?: string;
}): Promise<{ user: AuthUser }> {
  return request<{ user: AuthUser }>("/api/auth/register", {
    method: "POST",
    body: JSON.stringify({
      email: body.email,
      password: body.password,
      display_name: body.display_name ?? "",
      invite_code: body.invite_code ?? "",
    }),
  });
}

export function logout(): Promise<{ ok: boolean }> {
  return request<{ ok: boolean }>("/api/auth/logout", { method: "POST" });
}

/** Absolute URL of the backend's Google OAuth start endpoint (full-page redirect). */
export function getGoogleOAuthStartUrl(inviteCode?: string): string {
  const base = `${getApiBaseUrl()}/api/auth/google/start`;
  return inviteCode ? `${base}?invite_code=${encodeURIComponent(inviteCode)}` : base;
}

// ---------- Admin invite codes ----------

export interface InviteCodeItem {
  code: string;
  created_by_user_id: string | null;
  max_uses: number;
  uses_count: number;
  expires_at: string | null;
  created_at: string | null;
}

export function fetchInvites(): Promise<{ invites: InviteCodeItem[] }> {
  return request<{ invites: InviteCodeItem[] }>("/api/admin/invites");
}

export function createInvite(opts: {
  max_uses?: number;
  expires_in_days?: number | null;
} = {}): Promise<InviteCodeItem> {
  return request<InviteCodeItem>("/api/admin/invites", {
    method: "POST",
    body: JSON.stringify({
      max_uses: opts.max_uses ?? 1,
      expires_in_days: opts.expires_in_days === undefined ? 7 : opts.expires_in_days,
    }),
  });
}

// ---------- Per-user settings ----------

export interface UserSettingsData {
  strategy_mode: "strategy_a" | "strategy_b";
  max_individual_stock_pct: number;
  strict_weekly_sell3_filter: boolean;
  /** Stored as a fraction (0.00..0.05) but displayed/edited as a percentage (0..5). */
  overlap_tolerance_pct: number;
  divergence_area_threshold: number;
  allow_reclaim_buy2: boolean;
  theme: "light" | "dark";
  indicator_settings: Record<string, unknown>;
}

export function fetchUserSettings(): Promise<UserSettingsData> {
  return request<UserSettingsData>("/api/settings");
}

export function updateUserSettings(
  patch: Partial<UserSettingsData>,
): Promise<UserSettingsData> {
  return request<UserSettingsData>("/api/settings", {
    method: "PUT",
    body: JSON.stringify(patch),
  });
}

// ---------- Email subscriptions ----------

export interface EmailSubscriptionItem {
  id: string;
  chartlist_name: string;
  recipient_email: string;
  enabled: boolean;
  llm_mode: "template" | "auto";
  schedule_time: string;
  last_sent_at: string | null;
}

export function fetchSubscriptions(): Promise<{ subscriptions: EmailSubscriptionItem[] }> {
  return request<{ subscriptions: EmailSubscriptionItem[] }>("/api/subscriptions");
}

export function upsertSubscription(body: {
  recipient_email?: string;
  chartlist_name?: string;
  enabled?: boolean;
  llm_mode?: "template" | "auto";
  schedule_time?: string;
}): Promise<EmailSubscriptionItem> {
  return request<EmailSubscriptionItem>("/api/subscriptions", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function deleteSubscription(id: string): Promise<{ deleted: boolean }> {
  return request<{ deleted: boolean }>(
    `/api/subscriptions/${encodeURIComponent(id)}`,
    { method: "DELETE" },
  );
}

export interface SavedReportContent {
  filename: string;
  date: string;
  markdown: string;
  /** Watchlist the report was generated for (DB-backed reports only). */
  chartlist_name?: string;
  /** Full deterministic JSON snapshot powering the Visual Digest (may be null
   *  for older text-only reports). */
  payload?: MorningReportPayload | null;
}

export function fetchReports(): Promise<{ reports: SavedReportMeta[] }> {
  return request<{ reports: SavedReportMeta[] }>("/api/reports");
}

export function fetchReportContent(filename: string): Promise<SavedReportContent> {
  return request<SavedReportContent>(`/api/reports/${encodeURIComponent(filename)}`);
}

// ---------- Symbol search (ticker picker catalog) ----------

export interface SymbolOption {
  symbol: string;
  name: string;
  category: string;
  exchange?: string;
}

export function searchSymbols(
  q = "",
): Promise<{ symbols: SymbolOption[]; source?: "live" | "cached" }> {
  const qs = q.trim() ? `?q=${encodeURIComponent(q.trim())}` : "";
  return request<{ symbols: SymbolOption[]; source?: "live" | "cached" }>(
    `/api/symbols/search${qs}`,
  );
}
// ---------- Zero-knowledge encrypted vault (Chunk 21) ----------
// The server only ever stores/replays opaque base64 ciphertext produced in
// the browser (see @/lib/vaultCrypto). Nothing here carries plaintext.

export interface EncryptedVaultBlob {
  version: 1;
  kdf_iterations: number;
  salt_b64: string;
  iv_b64: string;
  ciphertext_b64: string;
}

export interface EncryptedVaultRecord extends EncryptedVaultBlob {
  updated_at: string;
}

export interface VaultGetResponse {
  exists: boolean;
  vault: EncryptedVaultRecord | null;
}

export function fetchEncryptedVault(): Promise<VaultGetResponse> {
  return request<VaultGetResponse>("/api/vault");
}

export function putEncryptedVault(
  blob: EncryptedVaultBlob,
): Promise<VaultGetResponse> {
  return request<VaultGetResponse>("/api/vault", {
    method: "PUT",
    body: JSON.stringify(blob),
  });
}

export function deleteEncryptedVault(): Promise<{ deleted: boolean }> {
  return request<{ deleted: boolean }>("/api/vault", { method: "DELETE" });
}
