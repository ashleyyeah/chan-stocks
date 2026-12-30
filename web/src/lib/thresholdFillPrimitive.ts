/**
 * TradingView Lightweight Charts v5 series primitive that shades
 * StockCharts-style overbought (value above `upper`) and oversold
 * (value below `lower`) extremes of an oscillator indicator pane.
 *
 * The fill polygons are clipped with canvas clip rects at the exact
 * threshold coordinates (`y <= upperY` for overbought, `y >= lowerY` for
 * oversold), which yields mathematically exact threshold-crossing
 * intersections with no jaggedness — no manual line/level intersection math.
 */

import type {
  IPrimitivePaneRenderer,
  IPrimitivePaneView,
  ISeriesPrimitive,
  PrimitivePaneViewZOrder,
  SeriesAttachedParameter,
  Time,
} from "lightweight-charts";

/** fancy-canvas target type, derived to avoid a direct transitive dep import. */
type CanvasRenderingTarget2D = NonNullable<
  Parameters<IPrimitivePaneRenderer["draw"]>[0]
>;

const DEFAULT_UPPER_COLOR = "rgba(220, 38, 38, 0.22)"; // StockCharts overbought red
const DEFAULT_LOWER_COLOR = "rgba(22, 163, 74, 0.22)"; // StockCharts oversold green

export interface ThresholdFillPoint {
  time: Time;
  value: number;
}

export interface ThresholdFillOptions {
  /** Overbought threshold (shade region above this value). */
  upper: number;
  /** Oversold threshold (shade region below this value). */
  lower: number;
  /** Fill color for the overbought region. Default translucent red. */
  upperColor?: string;
  /** Fill color for the oversold region. Default translucent green. */
  lowerColor?: string;
}

/**
 * Draws the threshold fills. Kept as a stable object so `paneViews()` can
 * return the same array reference when nothing changed (required by
 * Lightweight Charts).
 */
class ThresholdFillPaneView implements IPrimitivePaneView {
  private readonly _renderer: ThresholdFillPaneRenderer;

  constructor(primitive: ThresholdFillPrimitive) {
    this._renderer = new ThresholdFillPaneRenderer(primitive);
  }

  zOrder(): PrimitivePaneViewZOrder {
    // Draw beneath the indicator line so the line stays crisp on top.
    return "bottom";
  }

  renderer(): IPrimitivePaneRenderer | null {
    return this._renderer;
  }
}

class ThresholdFillPaneRenderer implements IPrimitivePaneRenderer {
  constructor(private readonly _primitive: ThresholdFillPrimitive) {}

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
 * `ISeriesPrimitive` that shades the overbought/oversold extremes of the
 * attached oscillator series between its data line and the pane edges.
 *
 * Usage:
 * ```ts
 * const fill = new ThresholdFillPrimitive({ upper: 70, lower: 30 });
 * rsi.attachPrimitive(fill);
 * fill.setData(lineData); // { time, value }[] in chronological order
 * ```
 */
export class ThresholdFillPrimitive implements ISeriesPrimitive<Time> {
  private _points: ThresholdFillPoint[] = [];
  private readonly _options: Required<ThresholdFillOptions>;
  private _attachedParam: SeriesAttachedParameter<Time> | null = null;

  private readonly _view: ThresholdFillPaneView;
  private readonly _paneViews: readonly IPrimitivePaneView[];

  constructor(options: ThresholdFillOptions) {
    this._options = {
      upper: options.upper,
      lower: options.lower,
      upperColor: options.upperColor ?? DEFAULT_UPPER_COLOR,
      lowerColor: options.lowerColor ?? DEFAULT_LOWER_COLOR,
    };
    this._view = new ThresholdFillPaneView(this);
    this._paneViews = [this._view];
  }

  // ---------- public API ----------

  /** Replace the data points (must be chronological by time). */
  setData(points: ThresholdFillPoint[]): void {
    this._points = points;
    this._attachedParam?.requestUpdate();
  }

  /**
   * Update thresholds and/or fill colors in place. Omitted keys keep their
   * current values; any change requests a repaint of the attached pane.
   */
  setOptions(partial: Partial<ThresholdFillOptions>): void {
    if (partial.upper !== undefined) this._options.upper = partial.upper;
    if (partial.lower !== undefined) this._options.lower = partial.lower;
    if (partial.upperColor !== undefined)
      this._options.upperColor = partial.upperColor;
    if (partial.lowerColor !== undefined)
      this._options.lowerColor = partial.lowerColor;
    this._attachedParam?.requestUpdate();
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
    // Geometry is computed fresh in renderToScope on every paint.
  }

  paneViews(): readonly IPrimitivePaneView[] {
    return this._paneViews;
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
    const points = this._points;
    if (!param || points.length === 0) return;

    const { chart, series } = param;
    const timeScale = chart.timeScale();
    const { upper, lower, upperColor, lowerColor } = this._options;

    // Threshold bitmap Y coordinates. `priceToCoordinate` returns null when
    // the level lies off the (auto-scaled) visible range of the pane.
    const upperY = series.priceToCoordinate(upper);
    const lowerY = series.priceToCoordinate(lower);

    // Map points to bitmap coordinates, keeping only finite ones. Then trim
    // to the horizontal viewport with 1-bar padding on each side (the first
    // off-screen point before the range and the last after it) so polygons
    // entering/leaving the viewport still fill cleanly to the edges.
    const mapped: { x: number; y: number }[] = [];
    for (const p of points) {
      const xRaw = timeScale.timeToCoordinate(p.time);
      const yRaw = series.priceToCoordinate(p.value);
      if (xRaw == null || yRaw == null) continue;
      mapped.push({
        x: xRaw * horizontalPixelRatio,
        y: yRaw * verticalPixelRatio,
      });
    }
    if (mapped.length === 0) return;

    let firstVisible = -1;
    for (let i = 0; i < mapped.length; i++) {
      if (mapped[i].x >= 0 && mapped[i].x <= bitmapWidth) {
        firstVisible = i;
        break;
      }
    }
    if (firstVisible === -1) return; // entirely off-screen horizontally

    let lastVisible = firstVisible;
    for (let i = mapped.length - 1; i >= 0; i--) {
      if (mapped[i].x >= 0 && mapped[i].x <= bitmapWidth) {
        lastVisible = i;
        break;
      }
    }

    // 1-bar horizontal padding: keep the point immediately before the first
    // visible one and the point immediately after the last visible one.
    const from = Math.max(0, firstVisible - 1);
    const to = Math.min(mapped.length - 1, lastVisible + 1);
    const visible = mapped.slice(from, to + 1);
    if (visible.length < 2) return;

    const firstX = visible[0].x;
    const lastX = visible[visible.length - 1].x;

    // --- overbought region: value > upper ---
    // Each region gets its own save/restore so the two clip rects never
    // intersect (stacked clips would confine the lower fill to the band).
    if (upperY != null) {
      const upperBitmapY = upperY * verticalPixelRatio;
      const clipHeight = Math.min(bitmapHeight, Math.max(0, upperBitmapY));
      if (clipHeight > 0) {
        context.save();
        context.beginPath();
        context.rect(0, 0, bitmapWidth, clipHeight);
        context.clip();

        context.beginPath();
        context.moveTo(firstX, upperBitmapY);
        for (const pt of visible) {
          context.lineTo(pt.x, pt.y);
        }
        context.lineTo(lastX, upperBitmapY);
        context.closePath();
        context.fillStyle = upperColor;
        context.fill();
        context.restore();
      }
    }

    // --- oversold region: value < lower ---
    if (lowerY != null) {
      const lowerBitmapY = lowerY * verticalPixelRatio;
      const clipTop = Math.max(0, Math.min(bitmapHeight, lowerBitmapY));
      const clipHeight = bitmapHeight - clipTop;
      if (clipHeight > 0) {
        context.save();
        context.beginPath();
        context.rect(0, clipTop, bitmapWidth, clipHeight);
        context.clip();

        context.beginPath();
        context.moveTo(firstX, lowerBitmapY);
        for (const pt of visible) {
          context.lineTo(pt.x, pt.y);
        }
        context.lineTo(lastX, lowerBitmapY);
        context.closePath();
        context.fillStyle = lowerColor;
        context.fill();
        context.restore();
      }
    }
  }
}