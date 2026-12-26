/**
 * TradingView Lightweight Charts v5 series primitive that draws a
 * horizontal Volume-by-Price profile over the currently visible logical range,
 * including up/down volume split and a dashed POC (Point of Control) line.
 */

import type {
  IPrimitivePaneRenderer,
  IPrimitivePaneView,
  ISeriesPrimitive,
  PrimitivePaneViewZOrder,
  SeriesAttachedParameter,
  Time,
} from "lightweight-charts";
import type { OhlcvBar } from "./api";

/** fancy-canvas target type, derived to avoid a direct transitive dep import. */
type CanvasRenderingTarget2D = NonNullable<
  Parameters<IPrimitivePaneRenderer["draw"]>[0]
>;

const MAX_PANE_WIDTH_FRACTION = 0.32;
const POC_COLOR = "#7c3aed"; // purple
const UP_COLOR = "rgba(22, 163, 74, 0.45)"; // translucent green
const DOWN_COLOR = "rgba(225, 29, 72, 0.45)"; // translucent rose/pink

export interface VolumeProfileBinLayout {
  priceLow: number;
  priceHigh: number;
  priceMid: number;
  upVolume: number;
  downVolume: number;
  totalVolume: number;
}

interface ComputedLayout {
  bins: VolumeProfileBinLayout[];
  pocPrice: number | null;
}

/**
 * Draws one pane of the volume profile. Kept as a stable object so
 * `paneViews()` can return the same array reference when nothing changed.
 */
class VolumeProfilePaneView implements IPrimitivePaneView {
  private readonly _renderer: VolumeProfilePaneRenderer;

  constructor(primitive: VolumeProfilePrimitive) {
    this._renderer = new VolumeProfilePaneRenderer(primitive);
  }

  zOrder(): PrimitivePaneViewZOrder {
    return "bottom";
  }

  renderer(): IPrimitivePaneRenderer | null {
    return this._renderer;
  }
}

class VolumeProfilePaneRenderer implements IPrimitivePaneRenderer {
  constructor(private readonly _primitive: VolumeProfilePrimitive) {}

  draw(target: CanvasRenderingTarget2D): void {
    target.useBitmapCoordinateSpace((scope) => {
      this._primitive.renderToScope(
        scope.context,
        scope.bitmapSize.width,
        scope.bitmapSize.height,
        scope.verticalPixelRatio,
      );
    });
  }
}

/**
 * `ISeriesPrimitive` that overlays a visible-range Volume-by-Price profile.
 *
 * Usage:
 * ```ts
 * const vp = new VolumeProfilePrimitive();
 * vp.setData(bars);
 * series.attachPrimitive(vp);
 * chart.timeScale().subscribeVisibleLogicalRangeChange((range) => {
 *   if (range) vp.setVisibleRange(range.from, range.to);
 * });
 * ```
 */
export class VolumeProfilePrimitive implements ISeriesPrimitive<Time> {
  private _bars: OhlcvBar[] = [];
  private _binsCount: number;
  private _visibleRange: { from: number; to: number } | null = null;
  private _attachedParam: SeriesAttachedParameter<Time> | null = null;
  private _layout: ComputedLayout = { bins: [], pocPrice: null };

  private readonly _view: VolumeProfilePaneView;
  private readonly _paneViews: readonly IPrimitivePaneView[];

  constructor(binsCount: number = 24) {
    this._binsCount = Math.max(1, Math.floor(binsCount));
    this._view = new VolumeProfilePaneView(this);
    this._paneViews = [this._view];
  }

  // ---------- public API ----------

  setData(bars: OhlcvBar[]): void {
    this._bars = bars;
    this._recompute();
    this._attachedParam?.requestUpdate();
  }

  setVisibleRange(from: number, to: number): void {
    if (this._visibleRange && this._visibleRange.from === from && this._visibleRange.to === to) {
      return;
    }
    this._visibleRange = { from, to };
    this._recompute();
    this._attachedParam?.requestUpdate();
  }

  setBinsCount(binsCount: number): void {
    this._binsCount = Math.max(1, Math.floor(binsCount));
    this._recompute();
    this._attachedParam?.requestUpdate();
  }

  getComputedLayout(): ComputedLayout {
    return this._layout;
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
    // Nothing view-local to recompute; layout is refreshed in setVisibleRange.
  }

  paneViews(): readonly IPrimitivePaneView[] {
    return this._paneViews;
  }

  // ---------- computation ----------

  /** Recompute horizontal Volume-by-Price bins strictly over the visible slice. */
  private _recompute(): void {
    const bars = this._bars;
    if (bars.length === 0 || !this._visibleRange) {
      this._layout = { bins: [], pocPrice: null };
      return;
    }

    const from = Math.max(0, Math.floor(this._visibleRange.from));
    const to = Math.min(bars.length - 1, Math.ceil(this._visibleRange.to));
    if (to < from) {
      this._layout = { bins: [], pocPrice: null };
      return;
    }

    let minPrice = Number.POSITIVE_INFINITY;
    let maxPrice = Number.NEGATIVE_INFINITY;
    for (let i = from; i <= to; i++) {
      const bar = bars[i];
      const low = bar.low;
      const high = bar.high;
      if (low != null && low < minPrice) minPrice = low;
      if (high != null && high > maxPrice) maxPrice = high;
    }
    if (!Number.isFinite(minPrice) || !Number.isFinite(maxPrice) || maxPrice <= minPrice) {
      this._layout = { bins: [], pocPrice: null };
      return;
    }

    const binSize = (maxPrice - minPrice) / this._binsCount;
    const bins: VolumeProfileBinLayout[] = Array.from(
      { length: this._binsCount },
      (_, idx) => ({
        priceLow: minPrice + idx * binSize,
        priceHigh: idx === this._binsCount - 1 ? maxPrice : minPrice + (idx + 1) * binSize,
        priceMid: minPrice + (idx + 0.5) * binSize,
        upVolume: 0,
        downVolume: 0,
        totalVolume: 0,
      }),
    );

    for (let i = from; i <= to; i++) {
      const bar = bars[i];
      const price = bar.close ?? bar.high ?? bar.low;
      const volume = bar.volume ?? 0;
      if (price == null || volume <= 0) continue;

      let idx = Math.floor((price - minPrice) / binSize);
      if (idx < 0) idx = 0;
      if (idx >= this._binsCount) idx = this._binsCount - 1;

      const open = bar.open;
      const close = bar.close;
      const isUp = open != null && close != null ? close >= open : true;
      const bin = bins[idx];
      if (isUp) {
        bin.upVolume += volume;
      } else {
        bin.downVolume += volume;
      }
      bin.totalVolume += volume;
    }

    let pocPrice: number | null = null;
    let bestTotal = -1;
    for (const bin of bins) {
      if (bin.totalVolume > bestTotal) {
        bestTotal = bin.totalVolume;
        pocPrice = bin.priceMid;
      }
    }

    this._layout = { bins, pocPrice };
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
    verticalPixelRatio: number,
  ): void {
    const param = this._attachedParam;
    const layout = this._layout;
    if (!param || layout.bins.length === 0 || layout.pocPrice == null) return;

    const series = param.series;
    const paneWidth = bitmapWidth * MAX_PANE_WIDTH_FRACTION;

    let maxTotal = 0;
    for (const bin of layout.bins) {
      if (bin.totalVolume > maxTotal) maxTotal = bin.totalVolume;
    }
    if (maxTotal <= 0) return;

    // Map a price to bitmap y via the attached series' price scale.
    const priceToY = (price: number): number | null => {
      const y = series.priceToCoordinate(price);
      return y == null ? null : y * verticalPixelRatio;
    };

    context.save();
    // Clip to the pane so partially visible bins do not bleed outside.
    context.beginPath();
    context.rect(0, 0, bitmapWidth, bitmapHeight);
    context.clip();

    // --- horizontal volume bars (up portion green, down portion rose) ---
    for (const bin of layout.bins) {
      const yTop = priceToY(bin.priceHigh);
      const yBottom = priceToY(bin.priceLow);
      if (yTop == null || yBottom == null) continue;

      const top = Math.min(yTop, yBottom);
      const bottom = Math.max(yTop, yBottom);
      const height = Math.max(1, bottom - top - 1); // 1px gap between bins

      const binWidth = (bin.totalVolume / maxTotal) * paneWidth;
      if (binWidth <= 0) continue;

      const upWidth = bin.totalVolume > 0 ? (bin.upVolume / bin.totalVolume) * binWidth : 0;
      const downWidth = binWidth - upWidth;

      context.fillStyle = UP_COLOR;
      context.fillRect(0, top, upWidth, height);
      if (downWidth > 0) {
        context.fillStyle = DOWN_COLOR;
        context.fillRect(upWidth, top, downWidth, height);
      }
    }

    // --- dashed purple POC line across the full pane ---
    const pocY = priceToY(layout.pocPrice);
    if (pocY != null) {
      context.strokeStyle = POC_COLOR;
      context.lineWidth = Math.max(1, verticalPixelRatio);
      context.setLineDash([6 * verticalPixelRatio, 4 * verticalPixelRatio]);
      context.beginPath();
      context.moveTo(0, pocY);
      context.lineTo(bitmapWidth, pocY);
      context.stroke();
      context.setLineDash([]);

      // --- crisp POC label at the right edge ---
      const fontSize = 10 * verticalPixelRatio;
      context.font = `600 ${fontSize}px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace`;
      const text = "POC";
      const padX = 4 * verticalPixelRatio;
      const padY = 2 * verticalPixelRatio;
      const textWidth = context.measureText(text).width;
      const labelWidth = textWidth + padX * 2;
      const labelHeight = fontSize + padY * 2;
      const labelX = bitmapWidth - labelWidth - 2 * verticalPixelRatio;
      const labelY = Math.min(
        Math.max(pocY - labelHeight / 2, 0),
        bitmapHeight - labelHeight,
      );

      context.fillStyle = "rgba(124, 58, 237, 0.9)";
      context.fillRect(labelX, labelY, labelWidth, labelHeight);
      context.fillStyle = "#ffffff";
      context.textBaseline = "top";
      context.fillText(text, labelX + padX, labelY + padY);
    }

    context.restore();
  }
}