# Chan Theory Lab — Future Improvements & Roadmap

Tracked improvement ideas for `chan-theory-lab` (beyond completed Phase 1 + Phase 2).

## 1. Chan Theory Engine & Forward-Looking Signals
- **Developing / Live Setup Indicator:**
  - Draw a dotted unconfirmed stroke from the latest confirmed fractal to the current candle.
  - Show real-time distance (`%` and `$`) to active `ZG`, `ZD`, `POC`, and `Watchpoint`.
  - Flag **developing MACD divergence** (current unfinished swing making a new high/low on weaker MACD area/peak than the prior same-direction stroke) *before* the fractal locks in.
- **Multi-Timeframe Signal Alignment (`1Week` → `1Day` → `1Hour`):**
  - Surface `1Hour` Chan signals (`B1–B3` / `S1–S3`) in the sidebar when Daily price is near a key Weekly/Daily pivot (`ZG`, `ZD`, `POC`, `50W`/`120W`/`200W` SMA) for earlier interval-nesting entries.
- **Buy 1 / Buy 2 Sensitivity Tuning:**
  - Evaluate whether V-bottom or consolidation-bottom recoveries should optionally support configurable divergence thresholds or secondary `Buy 2` detection after structural `Zhongshu` reclaims.

## 2. Interactive Web UI & Charting
- **Crosshair Hover Values in Sub-Pane Overlays:**
  - Update Pane 0 and Panes 1–6 top-left overlay values dynamically as the crosshair moves across historical bars (falling back to latest values when not hovering).
- **Configurable Oscillator Shading & Colors:**
  - Allow toggling between overbought/oversold convention (red top / green bottom) and momentum convention (green top / red bottom), plus customizable RSI (`70/30` vs `80/20`) thresholds.
- **Morning Report UI Enhancements:**
  - Add a `Template / LLM` selector on the **Generate Morning Report** button in `AnalysisSidebar.tsx`.
  - Support saving/viewing past Morning Reports directly in the web UI.
- **Mobile Polish:**
  - Responsive touch-friendly chart height and compact toolbar layout for mobile browsers over Tailscale.

## 3. Market Data & Backtesting
- **Additional Paid / Budget Data Adapters (when needed):**
  - Add pluggable `TiingoDataProvider` (~$10/mo EOD + IEX) or `PolygonDataProvider` / `TwelveDataProvider` adapters behind `MarketDataProvider`.
  - Optional WebSocket live-tick streaming for active intraday `1Hour` / `5Min` tracking.
- **Historical Backtesting & Signal Audit:**
  - Replay `evaluate_portfolio_rules()` and `classify_chan_signals()` walk-forward on historical bars (no look-ahead) to measure win rate, drawdown, and whipsaw avoidance of the Strict Weekly 3rd Sell filter across major market regimes (2018 Q4, 2020 COVID, 2022 bear, 2023–2026 bull).

## 4. AI Synthesis & Local LLM Integration
- **Local `llama-server` OpenAI-Compatible Provider:**
  - Add configurable `OPENAI_BASE_URL` (e.g., pointing at local `llama-server`) in `EnvSettings` and `synthesizer.py` so LLM-written Morning Report narratives run locally for **$0**.
- **Scheduled Automated Morning Reports:**
  - Run `chan-stocks run` on a pre-market weekday cron with Slack/Email delivery for `Actionable Signal` and `Watchpoint Test` alerts.

## 5. Architecture & Performance
- **Keep Python as the core engine** while watchlist size is personal (5–100 tickers); only consider Rust (`PyO3`) or Numba hot-loop acceleration if scaling to multi-thousand-ticker historical parameter sweeps.
- **Optional Local Package / Folder Rename:**
  - Rename `/work/chan-stocks` and the `chan_stocks` Python package to `chan-theory-lab` / `chan_theory_lab` if full naming parity with the GitHub repo is desired.
