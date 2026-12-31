/**
 * TradingView Lightweight Charts v5 series primitive that draws Chan Theory
 * structure overlays on the main (Pane 0) candlestick chart:
 *
 *  - Zhongshu (中枢) boxes: a translucent core [ZD, ZG] box plus an optional
 *    dashed [DD, GG] envelope, with a compact `ZS <n>` label pill.
 *  - Chan strokes (笔): dashed segments connecting fractal extremes.
 *  - Buy/Sell signal badges (B1-B3 / S1-S3 / Exp) as dot + pill callouts.
 *
 * Time-to-X mapping is done via the bar logical indices and
 * `timeScale().logicalToCoordinate()`, so boxes/strokes/signals stay aligned
 * with candles for `1Week`, `1Day` and `1Hour` timeframes, including when
 * structures partially scroll off-screen (coordinates are clamped to the pane).
 */

import type {
  IPrimitivePaneRenderer,
  IPrimitivePaneView,
  ISeriesPrimitive,
  Logical,
  PrimitivePaneViewZOrder,
  SeriesAttachedParameter,
  Time,
} from "lightweight-charts";
import type {
  ChanSignal,
  ChanSignalType,
  ChanTimeframeAnalysis,
  OhlcvBar,
  Zhongshu,
} from "./api";

/** fancy-canvas target type, derived to avoid a direct transitive dep import. */
type CanvasRenderingTarget2D = NonNullable<
  Parameters<IPrimitivePaneRenderer["draw"]>[0]
>;

export interface ChanOverlayOptions {
  showBoxes: boolean;
  showStrokes: boolean;
  showSignals: boolean;
  isDark?: boolean;
}

const DEFAULT_OPTIONS: ChanOverlayOptions = {
  showBoxes: true,
  showStrokes: true,
  showSignals: true,
  isDark: false,
};

// ---------- palette ----------

const ZS_L1_FILL = "rgba(37, 99, 235, 0.08)";
const ZS_L2_FILL = "rgba(124, 58, 237, 0.09)";
const ZS_L1_BORDER = "rgba(59, 130, 246, 0.55)";
const ZS_L2_BORDER = "rgba(139, 92, 246, 0.55)";
const ZS_L1_PILL = "rgba(37, 99, 235, 0.9)";
const ZS_L2_PILL = "rgba(124, 58, 237, 0.9)";
const ENVELOPE_L1_STROKE = "rgba(59, 130, 246, 0.88)";
const ENVELOPE_L2_STROKE = "rgba(139, 92, 246, 0.88)";
const ENVELOPE_L1_FILL = "rgba(59, 130, 246, 0.14)";
const ENVELOPE_L2_FILL = "rgba(139, 92, 246, 0.15)";
const STROKE_COLOR_LIGHT = "rgba(71, 85, 105, 0.68)"; // slate on light surface
const STROKE_COLOR_DARK = "rgba(148, 163, 184, 0.72)"; // legible light slate on dark surface
const BUY_COLOR = "#15803d";
const SELL_COLOR = "#b91c1c";
const EXPANSION_COLOR = "#7c3aed";
/** Neutral amber for the unconfirmed Developing Stroke (未完成笔). */
const DEVELOPING_STROKE_COLOR = "#d97706";

const SIGNAL_COLORS: Record<ChanSignalType, string> = {
  buy_1: BUY_COLOR,
  buy_2: BUY_COLOR,
  buy_3: BUY_COLOR,
  sell_1: SELL_COLOR,
  sell_2: SELL_COLOR,
  sell_3: SELL_COLOR,
  zhongshu_expansion: EXPANSION_COLOR,
};

const SIGNAL_SHORT_LABELS: Record<ChanSignalType, string> = {
  buy_1: "B1",
  buy_2: "B2",
  buy_3: "B3",
  sell_1: "S1",
  sell_2: "S2",
  sell_3: "S3",
  zhongshu_expansion: "Exp",
};

/** Minimum on-screen width (CSS px) guaranteed for a visible structure. */
const MIN_VISIBLE_WIDTH_CSS_PX = 6;

/** Sorted {epochMs, barIndex} pairs used for binary-search time mapping. */
interface TimeIndexPair {
  t: number;
  idx: number;
}

/**
 * Draws the Chan overlays. Kept as a stable object so `paneViews()` can
 * return the same array reference when nothing changed.
 */
class ChanOverlayPaneView implements IPrimitivePaneView {
  private readonly _renderer: ChanOverlayPaneRenderer;

  constructor(primitive: ChanOverlayPrimitive) {
    this._renderer = new ChanOverlayPaneRenderer(primitive);
  }

  zOrder(): PrimitivePaneViewZOrder {
    return "normal";
  }

  renderer(): IPrimitivePaneRenderer | null {
    return this._renderer;
  }
}

class ChanOverlayPaneRenderer implements IPrimitivePaneRenderer {
  constructor(private readonly _primitive: ChanOverlayPrimitive) {}

  draw(target: CanvasRenderingTarget2D): void {
    target.useBitmapCoordinateSpace((scope) => {
      this._primitive.renderToScope(
        scope.context,
        scope.bitmapSize.width,
        scope.bitmapSize.height,
        scope.horizontalPixelRatio,
        scope.verticalPixelRatio,
      );
    });
  }
}

/**
 * `ISeriesPrimitive` that overlays Chan Theory Zhongshu boxes, strokes and
 * Buy/Sell signal badges on the candlestick pane.
 *
 * Usage:
 * ```ts
 * const chanOverlay = new ChanOverlayPrimitive();
 * candle.attachPrimitive(chanOverlay);
 * chanOverlay.setData(bars, chan);
 * // later, on option toggles:
 * chanOverlay.setOptions({ showSignals: false });
 * ```
 */
export class ChanOverlayPrimitive implements ISeriesPrimitive<Time> {
  private _bars: OhlcvBar[] = [];
  private _chan: ChanTimeframeAnalysis | null = null;
  private _options: ChanOverlayOptions = { ...DEFAULT_OPTIONS };
  private _timePairs: TimeIndexPair[] = [];
  private _attachedParam: SeriesAttachedParameter<Time> | null = null;

  private readonly _view: ChanOverlayPaneView;
  private readonly _paneViews: readonly IPrimitivePaneView[];

  constructor() {
    this._view = new ChanOverlayPaneView(this);
    this._paneViews = [this._view];
  }

  // ---------- public API ----------

  setData(bars: OhlcvBar[], chan: ChanTimeframeAnalysis | null): void {
    this._bars = bars;
    this._chan = chan;

    // Precompute sorted epoch-ms timestamps paired with their bar logical
    // index, so any structure timestamp can be binary-searched to a bar.
    const pairs: TimeIndexPair[] = [];
    for (let i = 0; i < bars.length; i++) {
      const b = bars[i];
      const t =
        typeof b.time === "number" ? b.time * 1000 : Date.parse(b.time);
      if (Number.isFinite(t)) pairs.push({ t, idx: i });
    }
    pairs.sort((a, b) => a.t - b.t);
    this._timePairs = pairs;

    this._attachedParam?.requestUpdate();
  }

  setOptions(options: Partial<ChanOverlayOptions>): void {
    this._options = { ...this._options, ...options };
    this._attachedParam?.requestUpdate();
  }

  getOptions(): Readonly<ChanOverlayOptions> {
    return this._options;
  }

  // ---------- ISeriesPrimitive lifecycle ----------

  attached(param: SeriesAttachedParameter<Time>): void {
    this._attachedParam = param;
    param.requestUpdate();
  }

  detached(): void {
    this._attachedParam = null;
  }

  updateAllViews(): void {
    // Geometry is computed fresh inside renderToScope on every chart repaint,
    // so pan/zoom redraws stay aligned without extra bookkeeping here.
  }

  paneViews(): readonly IPrimitivePaneView[] {
    return this._paneViews;
  }

  // ---------- time mapping helpers ----------

  /**
   * Nearest bar logical index (0..bars.length-1) for an epoch-ms timestamp,
   * via binary search over the sorted bar timestamps.
   */
  private _nearestBarIndex(tMs: number): number | null {
    const pairs = this._timePairs;
    if (pairs.length === 0) return null;

    let lo = 0;
    let hi = pairs.length - 1;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (pairs[mid].t < tMs) lo = mid + 1;
      else hi = mid;
    }
    // `lo` is the first bar at/after tMs; prefer the nearer neighbour.
    if (lo > 0 && tMs - pairs[lo - 1].t < pairs[lo].t - tMs) {
      return pairs[lo - 1].idx;
    }
    return pairs[lo].idx;
  }

  // ---------- rendering ----------

  /**
   * Draw into the bitmap coordinate space. All geometry is computed here so
   * the pane view/renderer objects stay stable (required by Lightweight Charts).
   */
  renderToScope(
    context: CanvasRenderingContext2D,
    bitmapWidth: number,
    bitmapHeight: number,
    horizontalPixelRatio: number,
    verticalPixelRatio: number,
  ): void {
    const param = this._attachedParam;
    const chan = this._chan;
    if (!param || !chan) return;

    const timeScale = param.chart.timeScale();
    const series = param.series;
    const hpr = horizontalPixelRatio;
    const vpr = verticalPixelRatio;

    /** ISO timestamp -> bitmap x (nearest bar logical index -> coordinate). */
    const toX = (ts: string): number | null => {
      const tMs = Date.parse(ts);
      if (!Number.isFinite(tMs)) return null;
      const idx = this._nearestBarIndex(tMs);
      if (idx == null) return null;
      const coord = timeScale.logicalToCoordinate(idx as Logical);
      return coord == null ? null : coord * hpr;
    };

    /** Price -> bitmap y via the attached series' price scale. */
    const toY = (price: number): number | null => {
      if (!Number.isFinite(price)) return null;
      const y = series.priceToCoordinate(price);
      return y == null ? null : y * vpr;
    };

    context.save();
    // Clip to the pane so partially scrolled-off structures don't bleed out.
    context.beginPath();
    context.rect(0, 0, bitmapWidth, bitmapHeight);
    context.clip();

    // Shared placed-pill rects so signal pills never paint over ZS pills or each other.
    const placedPills: { x1: number; y1: number; x2: number; y2: number }[] = [];

    if (this._options.showBoxes) {
      this._drawZhongshus(
        context,
        chan,
        toX,
        toY,
        hpr,
        vpr,
        bitmapWidth,
        bitmapHeight,
        placedPills,
      );
    }
    if (this._options.showStrokes) {
      this._drawStrokes(context, chan, toX, toY, hpr, vpr, bitmapWidth);
    }
    if (this._options.showSignals) {
      this._drawSignals(
        context,
        chan,
        toX,
        toY,
        vpr,
        bitmapWidth,
        bitmapHeight,
        placedPills,
      );
    }

    context.restore();
  }

  // ---------- layer 1: Zhongshu boxes ----------

  private _collectZhongshus(chan: ChanTimeframeAnalysis): Zhongshu[] {
    const list = [...chan.recent_zhongshus];
    const active = chan.active_zhongshu;
    if (active && !list.some((z) => z.index === active.index)) {
      list.push(active);
    }
    return list;
  }

  private _drawZhongshus(
    context: CanvasRenderingContext2D,
    chan: ChanTimeframeAnalysis,
    toX: (ts: string) => number | null,
    toY: (price: number) => number | null,
    hpr: number,
    vpr: number,
    bitmapWidth: number,
    bitmapHeight: number,
    placedPills: { x1: number; y1: number; x2: number; y2: number }[],
  ): void {
    const minW = MIN_VISIBLE_WIDTH_CSS_PX * hpr;

    for (const zs of this._collectZhongshus(chan)) {
      const x1 = toX(zs.start_timestamp);
      const x2 = toX(zs.end_timestamp);
      if (x1 == null || x2 == null) continue;
      // Skip only when fully off-screen on either side.
      if (x2 < 0 || x1 > bitmapWidth) continue;

      const lo = Math.max(0, Math.min(x1, x2));
      const hi = Math.min(bitmapWidth, Math.max(x1, x2));
      // Guarantee a minimum visible width for close/clamped edges.
      let dx1 = lo;
      let dx2 = hi;
      if (dx2 - dx1 < minW) {
        dx2 = Math.min(bitmapWidth, dx1 + minW);
        if (dx2 - dx1 < minW) dx1 = Math.max(0, dx2 - minW);
      }
      const boxW = dx2 - dx1;
      if (boxW <= 0) continue;

      const isL2 = zs.upgraded || zs.level >= 2;

      // --- outer [DD, GG] range (primary visual zone) ---
      const yGg = toY(zs.gg);
      const yDd = toY(zs.dd);
      let outerTop: number | null = null;
      if ((zs.gg > zs.zg || zs.dd < zs.zd) && yGg != null && yDd != null) {
        const envTop = Math.min(yGg, yDd);
        const envBottom = Math.max(yGg, yDd);
        outerTop = envTop;
        context.fillStyle = isL2 ? ENVELOPE_L2_FILL : ENVELOPE_L1_FILL;
        context.fillRect(dx1, envTop, boxW, envBottom - envTop);
        context.strokeStyle = isL2 ? ENVELOPE_L2_STROKE : ENVELOPE_L1_STROKE;
        context.lineWidth = 1.75 * vpr;
        context.setLineDash([6 * hpr, 4 * hpr]);
        context.strokeRect(dx1, envTop, boxW, envBottom - envTop);
        context.setLineDash([]);
      }

      // --- inner [ZD, ZG] core overlap (subtler nested fulcrum inside [DD, GG]) ---
      const yZg = toY(zs.zg);
      const yZd = toY(zs.zd);
      if (yZg == null || yZd == null) continue;
      const coreTop = Math.min(yZg, yZd);
      const coreBottom = Math.max(yZg, yZd);

      context.fillStyle = isL2 ? ZS_L2_FILL : ZS_L1_FILL;
      context.fillRect(dx1, coreTop, boxW, coreBottom - coreTop);
      context.strokeStyle = isL2 ? ZS_L2_BORDER : ZS_L1_BORDER;
      context.lineWidth = 1 * vpr;
      context.strokeRect(dx1, coreTop, boxW, coreBottom - coreTop);

      // --- compact label pill anchored to the outer range top (fallback coreTop) ---
      const text = `ZS ${zs.index}${isL2 ? " [L2]" : ""}`;
      const fontSize = 10 * vpr;
      context.font = `600 ${fontSize}px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace`;
      const padX = 5 * vpr;
      const padY = 2 * vpr;
      const labelW = context.measureText(text).width + padX * 2;
      const labelH = fontSize + padY * 2;

      // Top-left when the left edge is on-screen, top-right otherwise.
      let labelX = x1 >= 0 ? dx1 + 3 * vpr : dx2 - labelW - 3 * vpr;
      labelX = Math.max(2 * vpr, Math.min(labelX, bitmapWidth - labelW - 2 * vpr));
      let labelY = (outerTop ?? coreTop) - labelH - 2 * vpr; // just above the range top
      if (labelY < 0) labelY = 0; // fall back to inside the box
      labelY = Math.max(0, Math.min(labelY, bitmapHeight - labelH));

      context.fillStyle = isL2 ? ZS_L2_PILL : ZS_L1_PILL;
      context.beginPath();
      context.roundRect(labelX, labelY, labelW, labelH, labelH / 2);
      context.fill();
      context.fillStyle = "#ffffff";
      context.textBaseline = "middle";
      context.fillText(text, labelX + padX, labelY + labelH / 2 + 0.5 * vpr);
      placedPills.push({
        x1: labelX,
        y1: labelY,
        x2: labelX + labelW,
        y2: labelY + labelH,
      });
    }
  }

  // ---------- layer 2: Chan strokes ----------

  private _drawStrokes(
    context: CanvasRenderingContext2D,
    chan: ChanTimeframeAnalysis,
    toX: (ts: string) => number | null,
    toY: (price: number) => number | null,
    hpr: number,
    vpr: number,
    bitmapWidth: number,
  ): void {
    context.strokeStyle = this._options.isDark
      ? STROKE_COLOR_DARK
      : STROKE_COLOR_LIGHT;
    context.lineWidth = 1.25 * vpr;
    context.setLineDash([3 * hpr, 2 * hpr]);

    for (const stroke of chan.strokes) {
      const x1 = toX(stroke.start_timestamp);
      const x2 = toX(stroke.end_timestamp);
      if (x1 == null || x2 == null) continue;
      if (Math.max(x1, x2) < 0 || Math.min(x1, x2) > bitmapWidth) continue;

      const y1 = toY(stroke.start_price);
      const y2 = toY(stroke.end_price);
      if (y1 == null || y2 == null) continue;

      context.beginPath();
      context.moveTo(x1, y1);
      context.lineTo(x2, y2);
      context.stroke();
    }

    // --- Developing Stroke (未完成笔): dotted live swing past the last pivot ---
    const dev = chan.developing_stroke;
    if (dev) {
      const dx1 = toX(dev.start_timestamp);
      const dx2 = toX(dev.end_timestamp);
      if (dx1 != null && dx2 != null) {
        const dy1 = toY(dev.start_price);
        const dy2 = toY(dev.end_price);
        if (dy1 != null && dy2 != null) {
          let devColor = DEVELOPING_STROKE_COLOR;
          if (dev.developing_divergence === "top_divergence") devColor = SELL_COLOR;
          else if (dev.developing_divergence === "bottom_divergence") devColor = BUY_COLOR;

          context.strokeStyle = devColor;
          context.lineWidth = 1.5 * vpr;
          context.setLineDash([2 * hpr, 3 * hpr]);
          context.beginPath();
          context.moveTo(dx1, dy1);
          context.lineTo(dx2, dy2);
          context.stroke();
          context.setLineDash([]);

          // Open hollow ring at the live end of the developing stroke.
          context.beginPath();
          context.arc(dx2, dy2, 3.5 * vpr, 0, Math.PI * 2);
          context.fillStyle = "#ffffff";
          context.fill();
          context.strokeStyle = devColor;
          context.lineWidth = 1.5 * vpr;
          context.stroke();
        }
      }
    }

    context.setLineDash([]);
  }

  // ---------- layer 3: Buy/Sell signal badges ----------

  private _drawSignals(
    context: CanvasRenderingContext2D,
    chan: ChanTimeframeAnalysis,
    toX: (ts: string) => number | null,
    toY: (price: number) => number | null,
    vpr: number,
    bitmapWidth: number,
    bitmapHeight: number,
    placedPills: { x1: number; y1: number; x2: number; y2: number }[],
  ): void {
    const fontSize = 9.5 * vpr;
    context.font = `700 ${fontSize}px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace`;

    const overlapsAny = (
      x1: number,
      y1: number,
      x2: number,
      y2: number,
      pad = 2 * vpr,
    ) =>
      placedPills.some(
        (r) =>
          x1 < r.x2 + pad &&
          x2 + pad > r.x1 &&
          y1 < r.y2 + pad &&
          y2 + pad > r.y1,
      );

    const resolvePillY = (
      labelX: number,
      preferredY: number,
      labelW: number,
      labelH: number,
      stackDown: boolean,
    ): number => {
      const minY = 4 * vpr;
      const maxY = Math.max(minY, bitmapHeight - labelH - 4 * vpr);
      let y = Math.max(minY, Math.min(preferredY, maxY));
      const step = labelH + 3 * vpr;
      for (let attempt = 0; attempt < 5; attempt++) {
        if (!overlapsAny(labelX, y, labelX + labelW, y + labelH)) return y;
        const cand = stackDown ? y + step : y - step;
        if (cand < minY || cand > maxY) break;
        y = cand;
      }
      // Fallback: try opposite vertical direction if edge-clamped
      let alt = Math.max(minY, Math.min(preferredY, maxY));
      for (let attempt = 0; attempt < 5; attempt++) {
        const cand = stackDown ? alt - step : alt + step;
        if (cand < minY || cand > maxY) break;
        alt = cand;
        if (!overlapsAny(labelX, alt, labelX + labelW, alt + labelH)) return alt;
      }
      return y;
    };

    // --- Developing divergence pill badge (背驰预警), if any ---
    const devStroke = chan.developing_stroke;
    const devDiv = devStroke?.developing_divergence ?? null;
    if (devStroke && devDiv) {
      const devX = toX(devStroke.end_timestamp);
      const devY = toY(devStroke.end_price);
      if (devX != null && devX >= 0 && devX <= bitmapWidth && devY != null) {
        const isTop = devDiv === "top_divergence";
        const text = isTop ? "Div↑?" : "Div↓?";
        const color = isTop ? SELL_COLOR : BUY_COLOR;

        const padX = 4 * vpr;
        const padY = 1.5 * vpr;
        const labelW = context.measureText(text).width + padX * 2;
        const labelH = fontSize + padY * 2;
        let labelX = devX - labelW / 2;
        labelX = Math.max(2 * vpr, Math.min(labelX, bitmapWidth - labelW - 2 * vpr));
        // Top divergence: badge above the price; bottom divergence: below.
        const preferredY = isTop ? devY - labelH - 6 * vpr : devY + 6 * vpr;
        const labelY = resolvePillY(labelX, preferredY, labelW, labelH, !isTop);

        context.fillStyle = color;
        context.beginPath();
        context.roundRect(labelX, labelY, labelW, labelH, labelH / 2);
        context.fill();
        context.fillStyle = "#ffffff";
        context.textBaseline = "middle";
        context.fillText(text, labelX + padX, labelY + labelH / 2 + 0.5 * vpr);
        placedPills.push({
          x1: labelX,
          y1: labelY,
          x2: labelX + labelW,
          y2: labelY + labelH,
        });
      }
    }

    for (const sig of chan.signals) {
      const x = toX(sig.timestamp);
      if (x == null || x < 0 || x > bitmapWidth) continue;
      const y = toY(sig.price);
      if (y == null) continue;

      const color = SIGNAL_COLORS[sig.signal_type] ?? EXPANSION_COLOR;
      const text = SIGNAL_SHORT_LABELS[sig.signal_type] ?? sig.label;

      // --- marker dot at the signal price ---
      context.beginPath();
      context.arc(x, y, 3 * vpr, 0, Math.PI * 2);
      context.fillStyle = color;
      context.fill();
      context.lineWidth = 1 * vpr;
      context.strokeStyle = "#ffffff";
      context.stroke();

      // --- compact pill label below buys, above sells ---
      const padX = 4 * vpr;
      const padY = 1.5 * vpr;
      const labelW = context.measureText(text).width + padX * 2;
      const labelH = fontSize + padY * 2;

      const isBuy = sig.signal_type === "buy_1" || sig.signal_type === "buy_2" || sig.signal_type === "buy_3";
      let labelX = x - labelW / 2;
      labelX = Math.max(2 * vpr, Math.min(labelX, bitmapWidth - labelW - 2 * vpr));
      const preferredY = isBuy ? y + 6 * vpr : y - labelH - 6 * vpr;
      const labelY = resolvePillY(labelX, preferredY, labelW, labelH, isBuy);

      context.fillStyle = color;
      context.beginPath();
      context.roundRect(labelX, labelY, labelW, labelH, labelH / 2);
      context.fill();
      context.fillStyle = "#ffffff";
      context.textBaseline = "middle";
      context.fillText(text, labelX + padX, labelY + labelH / 2 + 0.5 * vpr);
      placedPills.push({
        x1: labelX,
        y1: labelY,
        x2: labelX + labelW,
        y2: labelY + labelH,
      });
    }
  }
}