/**
 * Per-indicator editable configuration (periods, threshold levels, visibility,
 * and shading mode) persisted in `localStorage`.
 *
 * - Period edits trigger a fast backend `/api/indicators/{symbol}` recompute
 *   on the full historical series so warm-up stays seamless across pan-left.
 * - Threshold, shading, and visibility edits apply immediately client-side.
 */

export type ShadingMode = "overbought_oversold" | "momentum" | "off";

export interface IndicatorSettings {
  ma: {
    emaPeriod: number;
    sma1Period: number;
    sma2Period: number;
    sma3Period: number;
    showEma: boolean;
    showSma1: boolean;
    showSma2: boolean;
    showSma3: boolean;
  };
  pmo: {
    roc: number;
    smooth: number;
    signal: number;
  };
  macd: {
    fast: number;
    slow: number;
    signal: number;
  };
  rsi: {
    period: number;
    upper: number;
    lower: number;
    shading: ShadingMode;
  };
  cci: {
    period: number;
    upper: number;
    lower: number;
    shading: ShadingMode;
  };
  stoch: {
    k: number;
    smooth: number;
    d: number;
    upper: number;
    lower: number;
    shading: ShadingMode;
  };
  stochRsi: {
    period: number;
    upper: number;
    lower: number;
    shading: ShadingMode;
  };
}

export const DEFAULT_INDICATOR_SETTINGS: IndicatorSettings = {
  ma: {
    emaPeriod: 21,
    sma1Period: 50,
    sma2Period: 120,
    sma3Period: 200,
    showEma: true,
    showSma1: true,
    showSma2: true,
    showSma3: true,
  },
  pmo: { roc: 35, smooth: 20, signal: 10 },
  macd: { fast: 12, slow: 26, signal: 9 },
  rsi: { period: 14, upper: 70, lower: 30, shading: "overbought_oversold" },
  cci: { period: 20, upper: 100, lower: -100, shading: "overbought_oversold" },
  stoch: {
    k: 14,
    smooth: 3,
    d: 3,
    upper: 80,
    lower: 20,
    shading: "overbought_oversold",
  },
  stochRsi: {
    period: 14,
    upper: 0.8,
    lower: 0.2,
    shading: "overbought_oversold",
  },
};

export const INDICATOR_SETTINGS_STORAGE_KEY = "chan-indicator-settings-v1";

function num(v: unknown, fallback: number, min: number, max: number): number {
  const n = typeof v === "number" ? v : Number(v);
  if (!Number.isFinite(n)) return fallback;
  return Math.max(min, Math.min(max, n));
}

function int(v: unknown, fallback: number, min = 2, max = 500): number {
  return Math.round(num(v, fallback, min, max));
}

function bool(v: unknown, fallback: boolean): boolean {
  return typeof v === "boolean" ? v : fallback;
}

function shadingMode(v: unknown, fallback: ShadingMode): ShadingMode {
  return v === "overbought_oversold" || v === "momentum" || v === "off"
    ? v
    : fallback;
}

export function sanitizeIndicatorSettings(raw: unknown): IndicatorSettings {
  const d = DEFAULT_INDICATOR_SETTINGS;
  if (!raw || typeof raw !== "object") return d;
  const obj = raw as Record<string, Record<string, unknown> | undefined>;
  return {
    ma: {
      emaPeriod: int(obj.ma?.emaPeriod, d.ma.emaPeriod),
      sma1Period: int(obj.ma?.sma1Period, d.ma.sma1Period),
      sma2Period: int(obj.ma?.sma2Period, d.ma.sma2Period),
      sma3Period: int(obj.ma?.sma3Period, d.ma.sma3Period),
      showEma: bool(obj.ma?.showEma, d.ma.showEma),
      showSma1: bool(obj.ma?.showSma1, d.ma.showSma1),
      showSma2: bool(obj.ma?.showSma2, d.ma.showSma2),
      showSma3: bool(obj.ma?.showSma3, d.ma.showSma3),
    },
    pmo: {
      roc: int(obj.pmo?.roc, d.pmo.roc),
      smooth: int(obj.pmo?.smooth, d.pmo.smooth),
      signal: int(obj.pmo?.signal, d.pmo.signal, 1, 200),
    },
    macd: {
      fast: int(obj.macd?.fast, d.macd.fast),
      slow: int(obj.macd?.slow, d.macd.slow),
      signal: int(obj.macd?.signal, d.macd.signal, 1, 200),
    },
    rsi: {
      period: int(obj.rsi?.period, d.rsi.period),
      upper: num(obj.rsi?.upper, d.rsi.upper, 50, 99),
      lower: num(obj.rsi?.lower, d.rsi.lower, 1, 50),
      shading: shadingMode(obj.rsi?.shading, d.rsi.shading),
    },
    cci: {
      period: int(obj.cci?.period, d.cci.period),
      upper: num(obj.cci?.upper, d.cci.upper, 10, 500),
      lower: num(obj.cci?.lower, d.cci.lower, -500, -10),
      shading: shadingMode(obj.cci?.shading, d.cci.shading),
    },
    stoch: {
      k: int(obj.stoch?.k, d.stoch.k),
      smooth: int(obj.stoch?.smooth, d.stoch.smooth, 1, 100),
      d: int(obj.stoch?.d, d.stoch.d, 1, 100),
      upper: num(obj.stoch?.upper, d.stoch.upper, 50, 99),
      lower: num(obj.stoch?.lower, d.stoch.lower, 1, 50),
      shading: shadingMode(obj.stoch?.shading, d.stoch.shading),
    },
    stochRsi: {
      period: int(obj.stochRsi?.period, d.stochRsi.period),
      upper: num(obj.stochRsi?.upper, d.stochRsi.upper, 0.5, 0.99),
      lower: num(obj.stochRsi?.lower, d.stochRsi.lower, 0.01, 0.5),
      shading: shadingMode(obj.stochRsi?.shading, d.stochRsi.shading),
    },
  };
}

export function loadIndicatorSettings(): IndicatorSettings {
  try {
    const raw = window.localStorage.getItem(INDICATOR_SETTINGS_STORAGE_KEY);
    if (!raw) return DEFAULT_INDICATOR_SETTINGS;
    return sanitizeIndicatorSettings(JSON.parse(raw));
  } catch {
    return DEFAULT_INDICATOR_SETTINGS;
  }
}

export function saveIndicatorSettings(settings: IndicatorSettings): void {
  try {
    window.localStorage.setItem(
      INDICATOR_SETTINGS_STORAGE_KEY,
      JSON.stringify(settings),
    );
  } catch {
    // ignore quota / private-mode errors
  }
}

/** Query-parameter bag for `/api/indicators/{symbol}` (only period inputs). */
export interface IndicatorQueryParams {
  ema_period?: number;
  sma1_period?: number;
  sma2_period?: number;
  sma3_period?: number;
  pmo_roc?: number;
  pmo_smooth?: number;
  pmo_signal?: number;
  macd_fast?: number;
  macd_slow?: number;
  macd_signal?: number;
  rsi_period?: number;
  cci_period?: number;
  stoch_k?: number;
  stoch_smooth?: number;
  stoch_d?: number;
  stoch_rsi_period?: number;
}

export function toIndicatorQueryParams(
  s: IndicatorSettings,
): IndicatorQueryParams {
  return {
    ema_period: s.ma.emaPeriod,
    sma1_period: s.ma.sma1Period,
    sma2_period: s.ma.sma2Period,
    sma3_period: s.ma.sma3Period,
    pmo_roc: s.pmo.roc,
    pmo_smooth: s.pmo.smooth,
    pmo_signal: s.pmo.signal,
    macd_fast: s.macd.fast,
    macd_slow: s.macd.slow,
    macd_signal: s.macd.signal,
    rsi_period: s.rsi.period,
    cci_period: s.cci.period,
    stoch_k: s.stoch.k,
    stoch_smooth: s.stoch.smooth,
    stoch_d: s.stoch.d,
    stoch_rsi_period: s.stochRsi.period,
  };
}

/** Stable serialization of period-only fields so visual-only edits don't refetch. */
export function indicatorPeriodKey(s: IndicatorSettings): string {
  return JSON.stringify(toIndicatorQueryParams(s));
}

export function shadingColors(mode: ShadingMode): {
  upperColor: string;
  lowerColor: string;
} {
  if (mode === "off") {
    return { upperColor: "rgba(0,0,0,0)", lowerColor: "rgba(0,0,0,0)" };
  }
  if (mode === "momentum") {
    return {
      upperColor: "rgba(22, 163, 74, 0.22)",
      lowerColor: "rgba(220, 38, 38, 0.22)",
    };
  }
  return {
    upperColor: "rgba(220, 38, 38, 0.22)",
    lowerColor: "rgba(22, 163, 74, 0.22)",
  };
}
