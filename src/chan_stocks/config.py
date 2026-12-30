"""Configuration models and loaders for Chan-Stocks."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class WatchlistItem(BaseModel):
    symbol: str
    asset_class: Literal["core_etf", "individual_stock", "cash_etf"] = "individual_stock"


class DataConfig(BaseModel):
    db_path: Path = Path("data/market_data.db")
    daily_history_years: int = Field(default=8, ge=5)
    hourly_history_days: int = Field(default=60, ge=5)
    include_live_bar: bool = True


class IndicatorConfig(BaseModel):
    volume_profile_bins: int = Field(default=24, ge=12, le=50)
    daily_visible_bars: int = Field(default=252, ge=60)
    weekly_visible_bars: int = Field(default=156, ge=52)


class ChanConfig(BaseModel):
    overlap_tolerance_pct: float = Field(default=0.01, ge=0.0, le=0.05)
    merge_overlapping_zhongshus: bool = False
    show_envelope_on_chart: bool = True
    divergence_area_threshold: float = Field(default=0.95, ge=0.5, le=1.2)
    allow_reclaim_buy2: bool = False


class PortfolioConfig(BaseModel):
    strategy_mode: Literal["strategy_a", "strategy_b"] = "strategy_b"
    max_individual_stock_pct: int = Field(default=30, ge=0, le=100)
    strict_weekly_sell3_filter: bool = True


class ReportingConfig(BaseModel):
    output_dir: Path = Path("reports")
    generate_charts_for: Literal["alerts_only", "all", "none"] = "alerts_only"
    send_slack: bool = False
    send_email: bool = False


class AppConfig(BaseModel):
    watchlist: list[WatchlistItem] = Field(
        default_factory=lambda: [
            WatchlistItem(symbol="SPY", asset_class="core_etf"),
            WatchlistItem(symbol="MSFT", asset_class="individual_stock"),
        ]
    )
    data: DataConfig = Field(default_factory=DataConfig)
    indicators: IndicatorConfig = Field(default_factory=IndicatorConfig)
    chan: ChanConfig = Field(default_factory=ChanConfig)
    portfolio: PortfolioConfig = Field(default_factory=PortfolioConfig)
    reporting: ReportingConfig = Field(default_factory=ReportingConfig)


class EnvSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    data_provider: Literal["auto", "hybrid", "alpaca", "yfinance"] = "auto"
    alpaca_api_key: str = ""
    alpaca_secret_key: str = ""
    alpaca_data_base_url: str = "https://data.alpaca.markets"

    llm_provider: Literal["auto", "openai", "anthropic", "gemini", "template"] = "auto"
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4o-mini"
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-3-5-sonnet-latest"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"

    # --- Multi-user / PostgreSQL (Chunk 12) ---
    # SQLite for local dev & tests, e.g. postgresql+psycopg://user:pass@host:5432/chan_stocks in Docker/VPS
    database_url: str = "sqlite:///data/chan_app.db"
    # When False, the app runs in single-user local-dev mode with an implicit local admin user.
    # Set to true in production to require login for every request.
    auth_required: bool = False
    # Set true when serving behind HTTPS (Caddy) so session cookies get the Secure flag.
    session_cookie_secure: bool = False
    session_ttl_days: int = 30
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:8000/api/auth/google/callback"
    frontend_base_url: str = "http://localhost:3000"

    slack_webhook_url: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_to: str = ""


def load_app_config(path: Path | str | None = None) -> AppConfig:
    """Load YAML config if present, otherwise return defaults."""
    candidates: list[Path] = []
    if path is not None:
        candidates.append(Path(path))
    else:
        candidates.extend([Path("config.yaml"), Path("config.example.yaml")])

    for candidate in candidates:
        if candidate.exists():
            raw = yaml.safe_load(candidate.read_text(encoding="utf-8")) or {}
            return AppConfig.model_validate(raw)
    return AppConfig()


def load_env_settings() -> EnvSettings:
    """Load environment variables / .env settings."""
    return EnvSettings()
