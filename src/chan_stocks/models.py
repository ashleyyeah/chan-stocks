"""Core typed data models shared across the Chan-Stocks pipeline."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


Timeframe = Literal["1Month", "1Week", "1Day", "2Hour", "1Hour"]
AssetClass = Literal["core_etf", "individual_stock", "cash_etf"]


class VolumeProfileBin(BaseModel):
    price_low: float
    price_high: float
    price_mid: float
    up_volume: float
    down_volume: float
    total_volume: float


class VolumeProfileResult(BaseModel):
    poc: float
    vah: float
    val: float
    total_volume: float
    value_area_pct: float = 0.70
    bins: list[VolumeProfileBin] = Field(default_factory=list)


class IndicatorSnapshot(BaseModel):
    timestamp: str
    close: float
    ema_21: float | None = None
    sma_50: float | None = None
    sma_120: float | None = None
    sma_200: float | None = None
    pmo: float | None = None
    pmo_signal: float | None = None
    pmo_diff: float | None = None
    macd: float | None = None
    macd_signal: float | None = None
    macd_hist: float | None = None
    rsi_14: float | None = None
    cci_20: float | None = None
    slow_stoch_k: float | None = None
    slow_stoch_d: float | None = None
    stoch_rsi_14: float | None = None
    volume_profile: VolumeProfileResult | None = None


class Fractal(BaseModel):
    kind: Literal["top", "bottom"]
    merged_index: int
    raw_index: int
    timestamp: str
    price: float
    high: float
    low: float


class Stroke(BaseModel):
    index: int
    direction: Literal["up", "down"]
    start_timestamp: str
    end_timestamp: str
    start_raw_index: int
    end_raw_index: int
    start_price: float
    end_price: float
    high: float
    low: float
    macd_area: float = 0.0
    macd_peak: float = 0.0


class DevelopingStroke(BaseModel):
    direction: Literal["up", "down"]
    start_timestamp: str
    end_timestamp: str
    start_raw_index: int
    end_raw_index: int
    start_price: float
    end_price: float
    bars_since_pivot: int
    macd_area: float = 0.0
    macd_peak: float = 0.0
    developing_divergence: Literal["top_divergence", "bottom_divergence"] | None = None
    area_ratio: float | None = None
    peak_ratio: float | None = None
    reference_stroke_index: int | None = None


class Zhongshu(BaseModel):
    index: int
    start_timestamp: str
    end_timestamp: str
    start_stroke_index: int
    end_stroke_index: int
    zg: float  # Upper boundary (中枢上沿)
    zd: float  # Lower boundary (中枢下沿)
    gg: float  # Highest extreme inside Zhongshu
    dd: float  # Lowest extreme inside Zhongshu
    stroke_count: int
    level: int = 1
    upgraded: bool = False


class DivergenceSignal(BaseModel):
    kind: Literal["top_divergence", "bottom_divergence"]
    timestamp: str
    price: float
    entering_stroke_index: int
    leaving_stroke_index: int
    entering_macd_area: float
    leaving_macd_area: float
    entering_macd_peak: float
    leaving_macd_peak: float
    area_ratio: float
    peak_ratio: float


ChanSignalType = Literal[
    "buy_1",
    "buy_2",
    "buy_3",
    "sell_1",
    "sell_2",
    "sell_3",
    "zhongshu_expansion",
]


class ChanSignal(BaseModel):
    signal_type: ChanSignalType
    label: str
    timestamp: str
    price: float
    stroke_index: int
    zhongshu_index: int | None = None
    details: str


class ChanTimeframeAnalysis(BaseModel):
    timeframe: Timeframe
    merged_bar_count: int
    fractal_count: int
    stroke_count: int
    latest_fractal: Fractal | None = None
    latest_stroke: Stroke | None = None
    active_zhongshu: Zhongshu | None = None
    recent_zhongshus: list[Zhongshu] = Field(default_factory=list)
    divergences: list[DivergenceSignal] = Field(default_factory=list)
    signals: list[ChanSignal] = Field(default_factory=list)
    latest_signal: ChanSignal | None = None
    trend_state: Literal["uptrend", "zhongshu_chop", "downtrend"] = "zhongshu_chop"
    price_vs_zhongshu: Literal["above_zg", "inside_zs", "below_zd", "no_zs"] = "no_zs"
    strokes: list[Stroke] = Field(default_factory=list)
    developing_stroke: DevelopingStroke | None = None


class IntervalNestingResult(BaseModel):
    aligned: bool
    summary: str
    weekly_context: str
    daily_confirmation: str
    near_weekly_key_smas: list[str] = Field(default_factory=list)
    strict_weekly_sell3_confirmed: bool = False
    hourly_confirmation: str | None = None


class PivotLevels(BaseModel):
    invalidation_level: float | None = None
    zhongshu_expansion_level: float | None = None
    breakdown_level: float | None = None
    weekly_zg: float | None = None
    weekly_zd: float | None = None
    daily_zg: float | None = None
    daily_zd: float | None = None
    daily_poc: float | None = None


RadarStatus = Literal["Actionable Signal", "Watchpoint Test", "No Signal"]


class PortfolioDirective(BaseModel):
    radar_status: RadarStatus
    macro_regime: Literal["weekly_uptrend", "weekly_zhongshu_chop", "weekly_downtrend"]
    target_spy_pct: str
    target_individual_pct: str
    target_sgov_pct: str
    account_routing: str
    strategy_action: str
    tax_guidance: list[str] = Field(default_factory=list)
    guardrail_notes: list[str] = Field(default_factory=list)


class TickerAnalysis(BaseModel):
    symbol: str
    asset_class: AssetClass
    as_of: str
    has_live_bar: bool = False
    weekly_indicators: IndicatorSnapshot
    daily_indicators: IndicatorSnapshot
    hourly_indicators: IndicatorSnapshot | None = None
    monthly_chan: ChanTimeframeAnalysis | None = None
    weekly_chan: ChanTimeframeAnalysis
    daily_chan: ChanTimeframeAnalysis
    two_hour_chan: ChanTimeframeAnalysis | None = None
    hourly_chan: ChanTimeframeAnalysis | None = None
    interval_nesting: IntervalNestingResult
    pivots: PivotLevels
    directive: PortfolioDirective
    chart_path: str | None = None
    weekly_chart_path: str | None = None


class MorningReportPayload(BaseModel):
    generated_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    as_of: str = ""  # report session date ("YYYY-MM-DD") the pipeline ran for
    strategy_mode: str
    tickers: list[TickerAnalysis] = Field(default_factory=list)
