# Project Specification: AI-Assisted Chart Analysis & Chan Theory Morning Report

## 1. Project Overview & Goals
Build a personal, AI-assisted technical analysis platform to replace manual StockCharts workflows for long-term/swing investing. The system combines **deterministic quantitative math** (StockCharts indicators + Chan Theory market structure) with **LLM synthesis** to enforce disciplined, tax-aware portfolio execution.

### Milestones
* **Phase 1 (MVP — Automated Morning Report):** A scheduled Python pipeline (runs ~6:00 AM PST on trading days) that fetches Weekly/Daily/Hourly OHLCV data for a watchlist (e.g., `SPY`, `MSFT`), computes all indicators and Chan Theory structures deterministically, applies Strategy A/B portfolio rules, and outputs a concise Morning Briefing (Markdown/Email/Slack) with optional annotated chart PNGs.
* **Phase 2 (Interactive UI & Trade-Day Live Mode):** A custom web UI (React/Next.js or Streamlit) using **TradingView Lightweight Charts v5** (native multi-pane) with live trade-day quotes, saved ChartLists, and an AI sidebar connected to the same backend/MCP server.

---

## 2. Data Layer & Granularity
* **Primary Timeframes:** Top-down **Weekly** (3–5+ years for 200W SMA context) $\rightarrow$ **Daily** (6 months–2 years for Chan strokes/Zhongshu) $\rightarrow$ **Hourly (`1Hour`)** (for trade-day timing).
* **Data Providers (Pluggable Adapter):**
  * **Default:** **Alpaca** (`1Day` and `1Hour` bars, 7+ years history; free IEX WebSocket for trade-day live quotes) or **Twelve Data** (`/time_series` for `1h`, `1day`, `1week`).
* **Local Caching & Sync:**
  * Store raw `1Day` and `1Hour` OHLCV bars in a local **SQLite** database (`market_data.db`).
  * **Resampling Rule:** Resample cached `1Day` bars to `1Week` locally (`pandas.resample('W-FRI')`) so Weekly and Daily charts are guaranteed to stay in sync.
  * **Trade-Day Live Bar:** On active trade days, fetch the current session's live quote/cumulative volume and append it *in memory* as the latest unfinished bar—never overwrite completed historical closes in SQLite.

---

## 3. Deterministic Technical Indicator Stack (StockCharts Parity)
All indicators must be computed deterministically in Python (using `pandas`, `stock-indicators`, or `pandas-ta`) before passing structured JSON to the LLM.

### Main Chart Overlays
* **Moving Averages:** `EMA(21)`, `SMA(50)`, `SMA(120)`, `SMA(200)`.
* **Volume by Price (Visible-Range Volume Profile):**
  * Calculated dynamically over the active chart window (e.g., 1-Year Daily or 3-Year Weekly).
  * Group price range into fixed horizontal bins (default: `12` to `50` rows), split by up-bar vs. down-bar volume.
  * Output the **Point of Control (POC)** (highest-volume price level) and the **70% Value Area** bounds (`VAH` / `VAL`).

### Lower Indicator Panels
1. **PMO(35, 20, 10) — Price Momentum Oscillator:**
   * *Note:* Pull at least 250+ extra historical bars prior to the display window so nested smoothing converges with StockCharts.
   * Formula:
     1. $\text{Change}_t = \frac{\text{Close}_t - \text{Close}_{t-1}}{\text{Close}_{t-1}} \times 100$
     2. $\text{Smooth}_t = \text{Smooth}_{t-1} + \frac{2}{35}(\text{Change}_t - \text{Smooth}_{t-1})$
     3. $\text{PMO}_t = \text{PMO}_{t-1} + \frac{2}{20}(10 \times \text{Smooth}_t - \text{PMO}_{t-1})$
     4. $\text{Signal}_t = \text{Signal}_{t-1} + \frac{2}{11}(\text{PMO}_t - \text{Signal}_{t-1})$
   * *(May use `stock-indicators` library `indicators.get_pmo(quotes, 35, 20, 10)`.)*
2. **MACD(12, 26, 9)** (standard EMA; also used for Chan Theory divergence area calculations).
3. **RSI(14)**
4. **CCI(20)**
5. **Slow Stochastic %K(14), %D(3)**
6. **Stoch RSI(14)**

---

## 4. Chan Theory Structure Engine (Deterministic)
**Critical Rule:** Never ask the LLM to visually eyeball raw candles to detect fractals or Zhongshus. Compute structures deterministically in Python (e.g., via `czsc` or a custom module) and pass the exact coordinates to the LLM.

### Required Computations (Per Timeframe: Weekly & Daily)
1. **K-Line Inclusion Merging (包含处理)** $\rightarrow$ **Top/Bottom Fractals (顶/底分型)** $\rightarrow$ **Strokes (笔)**.
2. **Zhongshu (中枢) Detection:** Identify active and recent consolidation centers with exact upper boundary (`ZG`) and lower boundary (`ZD`).
3. **Divergence (背驰) Detection:** Compare cumulative MACD histogram area (and peak height) of the entering stroke vs. the leaving stroke of a Zhongshu to flag **Top Divergence (顶背驰)** or **Bottom Divergence (底背驰)**.
4. **Buy/Sell Signal Classification:**
   * **Buy 1 (一买):** Downward divergence (left-side reversal).
   * **Buy 2 (二买):** Pullback holding a higher low after Buy 1 (right-side confirmation).
   * **Buy 3 (三买):** Breakout above `ZG` with pullback failing to re-enter `ZG`.
   * **Sell 1 (一卖):** Upward divergence (left-side warning; do not over-sell).
   * **Sell 2 (二卖):** Rebound forming a lower high after Sell 1 (right-side confirmation).
   * **Sell 3 (三卖):** Breakdown below `ZD` with rebound failing to re-enter `ZD` (structural breakdown).
   * **Zhongshu Expansion (中枢扩展):** Flag when a rebound reclaims `ZD` after a Sell 3 warning.
5. **Interval Nesting (区间套):** Cross-reference Weekly divergence/key SMAs (`50W`, `120W`, `200W`) with Daily Buy/Sell 1–3 signals.

---

## 5. Portfolio & Execution Rules (Dynamic Decision Matrix)
Encode these rules in a Python rules engine that evaluates the Chan Theory JSON and tags each ticker with actionable guidance.

### Three-Layer Filter
1. **Signal Layer (Weekly = Macro Cap, Daily = Tactical Timing):**
   * **Weekly Uptrend:** Max equity exposure (60%–70% SPY, up to 10%–30% individual stocks depending on age, 0%–10% SGOV).
   * **Weekly Zhongshu Chop:** 40%–60% SPY, 30%–50% SGOV; swing trade between `ZD` and `ZG`.
   * **Weekly Downtrend (Strict Weekly 3rd Sell):** Defensive mode (0%–20% SPY, 0% individual stocks, 80%–100% SGOV).
   * *Strict Weekly 3rd Sell Filter:* Require a confirmed break below Weekly `ZD` *plus* a failed Daily-level retest to filter out V-bottom whipsaws (e.g., 2018 Q4, 2020 COVID).
2. **Tax-Location Layer:**
   * **Non-Taxable (401k / Roth IRA):** Route all high-frequency **Daily** SPY/SGOV swings and individual stock trades here.
   * **Taxable Account:** Reserve for low-frequency **Weekly** moves only. When reducing risk, prioritize: (a) shifting tax-advantaged accounts first, (b) turning off DRIP and routing dividends/new cash to `SGOV`, (c) Specific ID (long-term high-cost lots) + Tax-Loss Harvesting, or (d) Collar hedges on large unrealized gains.
3. **Strategy Modes (Configurable User Profile):**
   * **Strategy A (Core + Tactical):** 70% core SPY untouched + 30% tactical SGOV/SPY in 401(k); continuous DCA.
   * **Strategy B (Pure Chan Capital Management):** Strict Weekly 3rd Sell exit to SGOV (pause equity DCA to stockpile cash for major bottoms); use Zhongshu swings to reduce cost basis.
   * **Age-55 Guardrail (Default Profile):** Cap individual stocks $\le 10\%$; lock 3–5 years of living expenses in SGOV/T-Notes permanently outside equity risk. Scale in conservatively: `0%` into Daily resistance $\rightarrow$ `15%–20%` (401k only) on Daily 2nd Buy $\rightarrow$ `+20%` (Roth + Taxable) on Weekly 1st Buy near 120W–200W SMA $\rightarrow$ `65%–70%` on Weekly 2nd Buy.

---

## 6. Phase 1 Output: Morning Report Format
The LLM receives the deterministic JSON for all watchlist tickers and generates a structured daily report:
* **Action Radar:** One-line summary tagging each ticker (`Actionable Signal`, `Watchpoint Test`, or `No Signal`).
* **Per-Ticker Breakdown:**
  * **Weekly Structure:** Current Zhongshu (`ZD`–`ZG`), MACD/PMO status, Weekly Buy/Sell state.
  * **Daily Structure:** Active Zhongshu, latest stroke/fractal, proximity to `21 EMA` / `50 SMA` / `200 SMA` / `POC`.
  * **Key Pivot Levels:** Exact prices for invalidation, Zhongshu expansion, or breakdown.
  * **Strategy Action & Account Routing:** Concrete directive based on the active profile (e.g., *"Hold 0% SPY / Park cash in SGOV"* or *"Trigger Daily 2nd Buy in 401(k) only"*).
* **Optional Visuals:** Generate `mplfinance` PNG charts (with Zhongshu boxes, `ZG`/`ZD` lines, and SMAs) only for tickers with active alerts.

---

## 7. Phase 2 Architecture: Custom UI & MCP Server
* **Backend:** Python **FastAPI** + local **MCP Server** exposing tools (`get_ohlcv`, `get_indicators`, `get_chan_structure`, `generate_morning_report`).
* **Frontend:** **Next.js (React)** + **TradingView Lightweight Charts v5** (native multi-pane support for main candles + 6 synchronized indicator sub-panes).
* **Custom Canvas Plugin:** Implement a Lightweight Charts **Pane Primitive** subscribed to `subscribeVisibleLogicalRangeChange` to render dynamic horizontal **Volume by Price** bars and the **POC** line.
* **Watchlists:** Store StockCharts-style "ChartLists" in SQLite; support both Single-Ticker Deep View (`W / D / 1H` tabs) and a multi-chart Grid View (CandleGlance style).