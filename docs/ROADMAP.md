# Chan Theory Lab — Future Improvements & Roadmap

Tracked improvement ideas for `chan-theory-lab` (beyond completed Phase 1 + Phase 2).

## 1. Chan Theory Engine & Forward-Looking Signals
- [x] **Developing / Live Setup Indicator:** *(shipped)*
  - Draw a dotted unconfirmed stroke from the latest confirmed fractal to the current candle.
  - Show real-time distance (`%` and `$`) to active `ZG`, `ZD`, `POC`, and `Watchpoint`.
  - Flag **developing MACD divergence** (current unfinished swing making a new high/low on weaker MACD area/peak than the prior same-direction stroke) *before* the fractal locks in.
- [x] **Multi-Timeframe Signal Alignment (`1Week` → `1Day` → `1Hour`):** *(shipped)*
  - Surface `1Hour` Chan signals (`B1–B3` / `S1–S3`) in the sidebar when Daily price is near a key Weekly/Daily pivot (`ZG`, `ZD`, `POC`, `50W`/`120W`/`200W` SMA) for earlier interval-nesting entries.
- [x] **Buy 1 / Buy 2 Sensitivity Tuning:** *(shipped)*
  - Evaluate whether V-bottom or consolidation-bottom recoveries should optionally support configurable divergence thresholds or secondary `Buy 2` detection after structural `Zhongshu` reclaims.
  - Shipped: `chan.divergence_area_threshold` (entering-vs-leaving Zhongshu divergence sensitivity, default 0.95) and `chan.allow_reclaim_buy2` (V-bottom / ZD-reclaim secondary Buy 2), wired through the pipeline and a new `strategy_b_reclaim` backtest variant.

## 2. Interactive Web UI & Charting
- [x] **Crosshair Hover Values in Sub-Pane Overlays:** *(shipped)*
  - Update Pane 0 and Panes 1–6 top-left overlay values dynamically as the crosshair moves across historical bars (falling back to latest values when not hovering).
- [x] **Configurable Oscillator Shading & Colors:** *(shipped)*
  - Allow toggling between overbought/oversold convention (red top / green bottom) and momentum convention (green top / red bottom), plus customizable RSI (`70/30` vs `80/20`) thresholds.
- [x] **Morning Report UI Enhancements:** *(shipped)*
  - Add a `Template / LLM` selector on the **Generate Morning Report** button in `AnalysisSidebar.tsx`.
  - Support saving/viewing past Morning Reports directly in the web UI.
- [x] **Mobile Polish:** *(shipped)*
  - Responsive touch-friendly chart height and compact toolbar layout for mobile browsers over Tailscale.

## 3. Market Data & Backtesting
- [ ] **Additional Paid / Budget Data Adapters (when needed):**
  - Add pluggable `TiingoDataProvider` (~$10/mo EOD + IEX) or `PolygonDataProvider` / `TwelveDataProvider` adapters behind `MarketDataProvider`.
  - Optional WebSocket live-tick streaming for active intraday `1Hour` / `5Min` tracking.
- [x] **Historical Walk-Forward Backtester:** *(shipped)*
  - Zero-lookahead walk-forward replay of `evaluate_portfolio_rules()` on cached historical bars (`chan-stocks backtest`, `/api/backtest/{symbol}`, MCP `run_backtest`), comparing buy-and-hold against Strategy A/B variants with the Strict Weekly 3rd Sell filter, measuring return, CAGR, drawdown, Sharpe/Calmar, time in market, and whipsaw exits.

## 4. AI Synthesis & Local LLM Integration
- [x] **Local `llama-server` OpenAI-Compatible Provider:** *(shipped)*
  - Configurable `OPENAI_BASE_URL` (e.g., pointing at local `llama-server`) in `EnvSettings` and `synthesizer.py` so LLM-written Morning Report narratives run locally for **$0**.
- [x] **Multipart HTML Email & Report History API:** *(shipped)*
  - SMTP delivery sends the Morning Briefing as a multipart message (Markdown + self-contained HTML alternative) via `send_email_report()`; `/api/reports` and `/api/reports/{filename}` list and serve saved report history.
- [ ] **Scheduled Automated Morning Reports:**
  - Run `chan-stocks run` on a pre-market weekday cron with Slack/Email delivery for `Actionable Signal` and `Watchpoint Test` alerts.

## 5. Architecture & Performance
- [ ] **Keep Python as the core engine** while watchlist size is personal (5–100 tickers); only consider Rust (`PyO3`) or Numba hot-loop acceleration if scaling to multi-thousand-ticker historical parameter sweeps.
- [ ] **Optional Local Package / Folder Rename:**
  - Rename `/work/chan-stocks` and the `chan_stocks` Python package to `chan-theory-lab` / `chan_theory_lab` if full naming parity with the GitHub repo is desired.
