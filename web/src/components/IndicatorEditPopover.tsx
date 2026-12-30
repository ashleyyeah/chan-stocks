"use client";

/**
 * Compact Apple-styled inline editor popover for any individual chart
 * indicator (Pane 0 Moving Averages, PMO, MACD, RSI, CCI, Slow Stoch, StochRSI).
 *
 * - Visual toggles (MA visibility, oscillator shading mode) apply immediately.
 * - Numeric inputs (periods & threshold levels) apply on Enter / Apply so
 *   typing multi-digit numbers does not fire partial intermediate fetches.
 */

import { useEffect, useState } from "react";
import {
  DEFAULT_INDICATOR_SETTINGS,
  sanitizeIndicatorSettings,
  type IndicatorSettings,
  type ShadingMode,
} from "@/lib/indicatorSettings";

export type EditableIndicatorKey =
  | "ma"
  | "pmo"
  | "macd"
  | "rsi"
  | "cci"
  | "stoch"
  | "stochRsi";

interface IndicatorEditPopoverProps {
  target: EditableIndicatorKey;
  settings: IndicatorSettings;
  onChange: (next: IndicatorSettings) => void;
  onClose: () => void;
  /** Top offset in px relative to the chart container (undefined for Pane 0 MA row). */
  top?: number;
}

const TITLES: Record<EditableIndicatorKey, string> = {
  ma: "Moving Averages",
  pmo: "PMO Settings",
  macd: "MACD Settings",
  rsi: "RSI Settings",
  cci: "CCI Settings",
  stoch: "Slow Stochastic Settings",
  stochRsi: "StochRSI Settings",
};

const SHADING_OPTIONS: { value: ShadingMode; label: string }[] = [
  { value: "overbought_oversold", label: "OB / OS" },
  { value: "momentum", label: "Momentum" },
  { value: "off", label: "Off" },
];

export default function IndicatorEditPopover({
  target,
  settings,
  onChange,
  onClose,
  top,
}: IndicatorEditPopoverProps) {
  const [draft, setDraft] = useState<IndicatorSettings>(settings);

  // Sync draft when target or parent settings change (e.g. Reset or external load).
  useEffect(() => {
    setDraft(settings);
  }, [settings, target]);

  // Escape closes popover cleanly.
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose]);

  const commit = (nextRaw: IndicatorSettings) => {
    const clean = sanitizeIndicatorSettings(nextRaw);
    setDraft(clean);
    onChange(clean);
  };

  const resetCurrent = () => {
    const d = DEFAULT_INDICATOR_SETTINGS;
    const next: IndicatorSettings = {
      ...settings,
      [target]: d[target],
    };
    commit(next);
  };

  const onFormSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    commit(draft);
    onClose();
  };

  const numInputStyle: React.CSSProperties = {
    width: 72,
    padding: "4px 8px",
    fontSize: 12,
    fontVariantNumeric: "tabular-nums",
  };

  const labelStyle: React.CSSProperties = {
    display: "flex",
    flexDirection: "column",
    gap: 3,
    fontSize: 11,
    color: "var(--fg-2)",
  };

  const renderShadingControl = (
    value: ShadingMode,
    onPick: (mode: ShadingMode) => void,
  ) => (
    <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
      <span style={{ fontSize: 11, color: "var(--fg-2)" }}>Shading</span>
      <div className="seg-control">
        {SHADING_OPTIONS.map((opt) => (
          <button
            key={opt.value}
            type="button"
            className={value === opt.value ? "seg-btn active" : "seg-btn"}
            onClick={() => onPick(opt.value)}
          >
            {opt.label}
          </button>
        ))}
      </div>
    </div>
  );

  return (
    <form
      onSubmit={onFormSubmit}
      onClick={(e) => e.stopPropagation()}
      style={{
        position: top !== undefined ? "absolute" : "relative",
        top: top !== undefined ? top : undefined,
        left: top !== undefined ? 10 : undefined,
        zIndex: 25,
        width: "min(360px, calc(100% - 20px))",
        marginBottom: top === undefined ? 8 : 0,
        padding: "10px 12px",
        background: "var(--surface)",
        borderWidth: 1,
        borderStyle: "solid",
        borderColor: "var(--line)",
        borderRadius: 10,
        boxShadow: "0 8px 24px rgba(0, 0, 0, 0.14)",
        display: "flex",
        flexDirection: "column",
        gap: 10,
      }}
    >
      {/* Header */}
      <div
        className="row"
        style={{
          justifyContent: "space-between",
          alignItems: "center",
          gap: 8,
        }}
      >
        <strong style={{ fontSize: 12.5 }}>{TITLES[target]}</strong>
        <div className="row" style={{ gap: 6 }}>
          <button
            type="button"
            className="btn"
            style={{ padding: "2px 8px", fontSize: 11 }}
            onClick={resetCurrent}
          >
            Reset
          </button>
          <button
            type="button"
            className="btn"
            style={{ padding: "2px 7px", fontSize: 11 }}
            onClick={onClose}
            aria-label="Close indicator editor"
          >
            ×
          </button>
        </div>
      </div>

      {/* Body per indicator */}
      {target === "ma" && (
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(2, minmax(0, 1fr))",
            gap: "8px 12px",
          }}
        >
          {(
            [
              ["EMA", "emaPeriod", "showEma"],
              ["SMA 1", "sma1Period", "showSma1"],
              ["SMA 2", "sma2Period", "showSma2"],
              ["SMA 3", "sma3Period", "showSma3"],
            ] as const
          ).map(([label, periodKey, showKey]) => (
            <div
              key={periodKey}
              className="row"
              style={{ gap: 6, alignItems: "center" }}
            >
              <input
                type="checkbox"
                checked={draft.ma[showKey]}
                onChange={(e) => {
                  const next = {
                    ...draft,
                    ma: { ...draft.ma, [showKey]: e.target.checked },
                  };
                  commit(next);
                }}
              />
              <span style={{ fontSize: 11.5, minWidth: 40, color: "var(--fg-2)" }}>
                {label}
              </span>
              <input
                type="number"
                className="input mono"
                min={2}
                max={500}
                value={draft.ma[periodKey]}
                style={numInputStyle}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    ma: { ...draft.ma, [periodKey]: Number(e.target.value) },
                  })
                }
              />
            </div>
          ))}
        </div>
      )}

      {target === "pmo" && (
        <div className="row" style={{ gap: 10, flexWrap: "wrap" }}>
          <label style={labelStyle}>
            ROC Smooth
            <input
              type="number"
              className="input mono"
              min={2}
              max={500}
              value={draft.pmo.roc}
              style={numInputStyle}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  pmo: { ...draft.pmo, roc: Number(e.target.value) },
                })
              }
            />
          </label>
          <label style={labelStyle}>
            PMO Smooth
            <input
              type="number"
              className="input mono"
              min={2}
              max={500}
              value={draft.pmo.smooth}
              style={numInputStyle}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  pmo: { ...draft.pmo, smooth: Number(e.target.value) },
                })
              }
            />
          </label>
          <label style={labelStyle}>
            Signal
            <input
              type="number"
              className="input mono"
              min={1}
              max={200}
              value={draft.pmo.signal}
              style={numInputStyle}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  pmo: { ...draft.pmo, signal: Number(e.target.value) },
                })
              }
            />
          </label>
        </div>
      )}

      {target === "macd" && (
        <div className="row" style={{ gap: 10, flexWrap: "wrap" }}>
          <label style={labelStyle}>
            Fast
            <input
              type="number"
              className="input mono"
              min={2}
              max={500}
              value={draft.macd.fast}
              style={numInputStyle}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  macd: { ...draft.macd, fast: Number(e.target.value) },
                })
              }
            />
          </label>
          <label style={labelStyle}>
            Slow
            <input
              type="number"
              className="input mono"
              min={2}
              max={500}
              value={draft.macd.slow}
              style={numInputStyle}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  macd: { ...draft.macd, slow: Number(e.target.value) },
                })
              }
            />
          </label>
          <label style={labelStyle}>
            Signal
            <input
              type="number"
              className="input mono"
              min={1}
              max={200}
              value={draft.macd.signal}
              style={numInputStyle}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  macd: { ...draft.macd, signal: Number(e.target.value) },
                })
              }
            />
          </label>
        </div>
      )}

      {target === "rsi" && (
        <div className="stack" style={{ gap: 8 }}>
          <div className="row" style={{ gap: 10, flexWrap: "wrap" }}>
            <label style={labelStyle}>
              Period
              <input
                type="number"
                className="input mono"
                min={2}
                max={500}
                value={draft.rsi.period}
                style={numInputStyle}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    rsi: { ...draft.rsi, period: Number(e.target.value) },
                  })
                }
              />
            </label>
            <label style={labelStyle}>
              Upper
              <input
                type="number"
                className="input mono"
                min={50}
                max={99}
                value={draft.rsi.upper}
                style={numInputStyle}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    rsi: { ...draft.rsi, upper: Number(e.target.value) },
                  })
                }
              />
            </label>
            <label style={labelStyle}>
              Lower
              <input
                type="number"
                className="input mono"
                min={1}
                max={50}
                value={draft.rsi.lower}
                style={numInputStyle}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    rsi: { ...draft.rsi, lower: Number(e.target.value) },
                  })
                }
              />
            </label>
          </div>
          {renderShadingControl(draft.rsi.shading, (mode) =>
            commit({ ...draft, rsi: { ...draft.rsi, shading: mode } }),
          )}
        </div>
      )}

      {target === "cci" && (
        <div className="stack" style={{ gap: 8 }}>
          <div className="row" style={{ gap: 10, flexWrap: "wrap" }}>
            <label style={labelStyle}>
              Period
              <input
                type="number"
                className="input mono"
                min={2}
                max={500}
                value={draft.cci.period}
                style={numInputStyle}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    cci: { ...draft.cci, period: Number(e.target.value) },
                  })
                }
              />
            </label>
            <label style={labelStyle}>
              Upper
              <input
                type="number"
                className="input mono"
                min={10}
                max={500}
                step={10}
                value={draft.cci.upper}
                style={numInputStyle}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    cci: { ...draft.cci, upper: Number(e.target.value) },
                  })
                }
              />
            </label>
            <label style={labelStyle}>
              Lower
              <input
                type="number"
                className="input mono"
                min={-500}
                max={-10}
                step={10}
                value={draft.cci.lower}
                style={numInputStyle}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    cci: { ...draft.cci, lower: Number(e.target.value) },
                  })
                }
              />
            </label>
          </div>
          {renderShadingControl(draft.cci.shading, (mode) =>
            commit({ ...draft, cci: { ...draft.cci, shading: mode } }),
          )}
        </div>
      )}

      {target === "stoch" && (
        <div className="stack" style={{ gap: 8 }}>
          <div className="row" style={{ gap: 10, flexWrap: "wrap" }}>
            <label style={labelStyle}>
              %K Period
              <input
                type="number"
                className="input mono"
                min={2}
                max={500}
                value={draft.stoch.k}
                style={numInputStyle}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    stoch: { ...draft.stoch, k: Number(e.target.value) },
                  })
                }
              />
            </label>
            <label style={labelStyle}>
              Smooth %K
              <input
                type="number"
                className="input mono"
                min={1}
                max={100}
                value={draft.stoch.smooth}
                style={numInputStyle}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    stoch: { ...draft.stoch, smooth: Number(e.target.value) },
                  })
                }
              />
            </label>
            <label style={labelStyle}>
              %D Period
              <input
                type="number"
                className="input mono"
                min={1}
                max={100}
                value={draft.stoch.d}
                style={numInputStyle}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    stoch: { ...draft.stoch, d: Number(e.target.value) },
                  })
                }
              />
            </label>
          </div>
          <div className="row" style={{ gap: 10, flexWrap: "wrap" }}>
            <label style={labelStyle}>
              Upper
              <input
                type="number"
                className="input mono"
                min={50}
                max={99}
                value={draft.stoch.upper}
                style={numInputStyle}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    stoch: { ...draft.stoch, upper: Number(e.target.value) },
                  })
                }
              />
            </label>
            <label style={labelStyle}>
              Lower
              <input
                type="number"
                className="input mono"
                min={1}
                max={50}
                value={draft.stoch.lower}
                style={numInputStyle}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    stoch: { ...draft.stoch, lower: Number(e.target.value) },
                  })
                }
              />
            </label>
          </div>
          {renderShadingControl(draft.stoch.shading, (mode) =>
            commit({ ...draft, stoch: { ...draft.stoch, shading: mode } }),
          )}
        </div>
      )}

      {target === "stochRsi" && (
        <div className="stack" style={{ gap: 8 }}>
          <div className="row" style={{ gap: 10, flexWrap: "wrap" }}>
            <label style={labelStyle}>
              Period
              <input
                type="number"
                className="input mono"
                min={2}
                max={500}
                value={draft.stochRsi.period}
                style={numInputStyle}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    stochRsi: {
                      ...draft.stochRsi,
                      period: Number(e.target.value),
                    },
                  })
                }
              />
            </label>
            <label style={labelStyle}>
              Upper
              <input
                type="number"
                className="input mono"
                min={0.5}
                max={0.99}
                step={0.05}
                value={draft.stochRsi.upper}
                style={numInputStyle}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    stochRsi: {
                      ...draft.stochRsi,
                      upper: Number(e.target.value),
                    },
                  })
                }
              />
            </label>
            <label style={labelStyle}>
              Lower
              <input
                type="number"
                className="input mono"
                min={0.01}
                max={0.5}
                step={0.05}
                value={draft.stochRsi.lower}
                style={numInputStyle}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    stochRsi: {
                      ...draft.stochRsi,
                      lower: Number(e.target.value),
                    },
                  })
                }
              />
            </label>
          </div>
          {renderShadingControl(draft.stochRsi.shading, (mode) =>
            commit({
              ...draft,
              stochRsi: { ...draft.stochRsi, shading: mode },
            }),
          )}
        </div>
      )}

      {/* Footer */}
      <div className="row" style={{ justifyContent: "flex-end", gap: 6 }}>
        <button
          type="button"
          className="btn"
          style={{ padding: "4px 10px", fontSize: 12 }}
          onClick={onClose}
        >
          Cancel
        </button>
        <button
          type="submit"
          className="btn primary"
          style={{ padding: "4px 12px", fontSize: 12 }}
        >
          Apply
        </button>
      </div>
    </form>
  );
}
