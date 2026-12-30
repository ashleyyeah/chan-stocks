"use client";

/**
 * Watchlist (ChartList) editor with a searchable, clickable ticker picker
 * backed by `GET /api/symbols/search`. Replaces the old raw comma-separated
 * symbols text input.
 */

import { useEffect, useMemo, useState } from "react";
import { searchSymbols, type SymbolOption } from "@/lib/api";

interface WatchlistEditorProps {
  initialName: string;
  initialDescription: string;
  initialSymbols: string[];
  canDelete: boolean;
  onSave: (data: {
    name: string;
    description: string;
    symbols: string[];
  }) => Promise<void>;
  onDelete?: () => Promise<void>;
  onClose: () => void;
}

const TICKER_RE = /^[A-Za-z][A-Za-z0-9.=^-]{0,11}$/;

export default function WatchlistEditor({
  initialName,
  initialDescription,
  initialSymbols,
  canDelete,
  onSave,
  onDelete,
  onClose,
}: WatchlistEditorProps) {
  const [name, setName] = useState(initialName);
  const [description, setDescription] = useState(initialDescription);
  const [symbols, setSymbols] = useState<string[]>(initialSymbols);
  const [isCreatingNew, setIsCreatingNew] = useState(!initialName);
  const [confirmingDelete, setConfirmingDelete] = useState(false);

  // ---------- ticker search / browse ----------
  const [options, setOptions] = useState<SymbolOption[]>([]);
  const [source, setSource] = useState<"live" | "cached">("cached");
  const [query, setQuery] = useState("");
  const [typeFilter, setTypeFilter] = useState<string>("All");
  const [searching, setSearching] = useState(true);

  // Debounced live online search against Yahoo Finance via /api/symbols/search.
  useEffect(() => {
    let cancelled = false;
    setSearching(true);
    const trimmed = query.trim();
    const delayMs = trimmed ? 250 : 0;
    const timer = window.setTimeout(() => {
      searchSymbols(trimmed)
        .then((res) => {
          if (!cancelled) {
            setOptions(res.symbols);
            setSource(res.source ?? (trimmed ? "live" : "cached"));
            setTypeFilter("All");
          }
        })
        .catch(() => {
          if (!cancelled) {
            setOptions([]);
            setSource("cached");
          }
        })
        .finally(() => {
          if (!cancelled) setSearching(false);
        });
    }, delayMs);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [query]);

  // Show dynamic asset-type tabs (e.g. All | Equity | ETF | Index) when live
  // search returns more than one distinct instrument type.
  const availableTypes = useMemo(() => {
    const types = Array.from(
      new Set(
        options
          .map((o) => o.category)
          .filter((c) => c && c !== "Custom" && c !== "Cached"),
      ),
    );
    return types.length > 1 ? ["All", ...types] : [];
  }, [options]);

  const visibleOptions = useMemo(
    () =>
      typeFilter === "All"
        ? options
        : options.filter((o) => o.category === typeFilter || o.category === "Custom"),
    [options, typeFilter],
  );

  // ---------- selection ----------
  const toggleSymbol = (sym: string) => {
    setSymbols((prev) =>
      prev.includes(sym) ? prev.filter((s) => s !== sym) : [...prev, sym],
    );
  };

  const removeSymbol = (sym: string) => {
    setSymbols((prev) => prev.filter((s) => s !== sym));
  };

  const onSearchKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key !== "Enter") return;
    e.preventDefault();
    // Add the first non-selected search result, else the typed ticker.
    const firstResult = options.find((o) => !symbols.includes(o.symbol));
    if (firstResult) {
      toggleSymbol(firstResult.symbol);
      return;
    }
    const typed = query.trim().toUpperCase();
    if (TICKER_RE.test(typed)) toggleSymbol(typed);
  };

  const startNewList = () => {
    setIsCreatingNew(true);
    setConfirmingDelete(false);
    setName("");
    setDescription("");
    setSymbols([]);
    setError(null);
  };

  // ---------- save / delete ----------
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSave = async () => {
    const trimmedName = name.trim();
    if (!trimmedName) {
      setError("Watchlist name is required.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await onSave({
        name: trimmedName,
        description: description.trim(),
        symbols,
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "save failed");
    } finally {
      setBusy(false);
    }
  };

  const handleDelete = async () => {
    if (!onDelete) return;
    setBusy(true);
    setError(null);
    try {
      await onDelete();
    } catch (err) {
      setError(err instanceof Error ? err.message : "delete failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="card" style={{ padding: 14 }}>
      <div className="stack" style={{ gap: 12 }}>
        {/* ---------- name / description / new list ---------- */}
        <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
          <input
            className="input"
            placeholder="Watchlist name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            style={{ width: 200 }}
          />
          <input
            className="input"
            placeholder="Description (optional)"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            style={{ flex: 1, minWidth: 180 }}
          />
          <button type="button" className="btn" onClick={startNewList}>
            New List
          </button>
        </div>

        {/* ---------- selected tickers strip ---------- */}
        <div>
          <p
            className="muted"
            style={{ fontSize: 11.5, margin: "0 0 6px", textTransform: "uppercase", letterSpacing: 0.4 }}
          >
            Selected Tickers ({symbols.length})
          </p>
          {symbols.length === 0 ? (
            <p className="muted" style={{ fontSize: 12.5, margin: 0 }}>
              No tickers selected yet
            </p>
          ) : (
            <div className="row" style={{ flexWrap: "wrap", gap: 6 }}>
              {symbols.map((sym) => (
                <button
                  key={sym}
                  type="button"
                  className="btn mono"
                  style={{ padding: "3px 10px", fontSize: 12 }}
                  title={`Remove ${sym}`}
                  onClick={() => removeSymbol(sym)}
                >
                  {sym} ×
                </button>
              ))}
            </div>
          )}
        </div>

        {/* ---------- search & browse ---------- */}
        <div className="stack" style={{ gap: 8 }}>
          <input
            className="input"
            placeholder="Search any stock, ETF, or index online (e.g. NVDA, Vanguard, Shopify) — Enter to add"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={onSearchKeyDown}
          />

          <div
            className="row"
            style={{
              justifyContent: "space-between",
              alignItems: "center",
              flexWrap: "wrap",
              gap: 8,
            }}
          >
            <span className="muted" style={{ fontSize: 11.5 }}>
              {searching
                ? query.trim()
                  ? "Searching Yahoo Finance…"
                  : "Loading cached tickers…"
                : query.trim()
                  ? source === "live"
                    ? `Live results (${visibleOptions.length})`
                    : "Offline fallback (cached tickers)"
                  : options.length > 0
                    ? "Cached in database — type above to search all stocks & ETFs online"
                    : "Type a ticker or company name to search live online"}
            </span>

            {availableTypes.length > 0 && (
              <div className="seg-control">
                {availableTypes.map((t) => (
                  <button
                    key={t}
                    type="button"
                    className={typeFilter === t ? "seg-btn active" : "seg-btn"}
                    onClick={() => setTypeFilter(t)}
                  >
                    {t}
                  </button>
                ))}
              </div>
            )}
          </div>

          <div
            style={{
              maxHeight: 240,
              overflowY: "auto",
              borderWidth: 1,
              borderStyle: "solid",
              borderColor: "var(--line-soft)",
              borderRadius: 8,
              background: "var(--bg-sub)",
            }}
          >
            {visibleOptions.map((opt) => {
              const added = symbols.includes(opt.symbol);
              const meta = [opt.exchange, opt.category].filter(Boolean).join(" · ");
              return (
                <button
                  key={opt.symbol}
                  type="button"
                  onClick={() => toggleSymbol(opt.symbol)}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: 10,
                    width: "100%",
                    padding: "7px 12px",
                    background: added ? "var(--accent-soft)" : "transparent",
                    border: "none",
                    cursor: "pointer",
                    textAlign: "left",
                    color: "var(--fg)",
                    fontFamily: "inherit",
                    fontSize: 13,
                  }}
                >
                  <span className="mono" style={{ fontWeight: 700, minWidth: 64 }}>
                    {opt.symbol}
                  </span>
                  <span
                    className="muted"
                    style={{
                      flex: 1,
                      fontSize: 12,
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      whiteSpace: "nowrap",
                    }}
                  >
                    {opt.name}
                  </span>
                  {meta && (
                    <span
                      className="muted"
                      style={{
                        fontSize: 11,
                        whiteSpace: "nowrap",
                      }}
                    >
                      {meta}
                    </span>
                  )}
                  <span
                    style={{
                      fontSize: 12,
                      fontWeight: 600,
                      color: added ? "var(--accent)" : "var(--fg-2)",
                      whiteSpace: "nowrap",
                      minWidth: 54,
                      textAlign: "right",
                    }}
                  >
                    {added ? "Added ✓" : "+ Add"}
                  </span>
                </button>
              );
            })}
            {visibleOptions.length === 0 && (
              <p className="muted" style={{ padding: "10px 12px", fontSize: 12, margin: 0 }}>
                {searching
                  ? query.trim()
                    ? "Searching Yahoo Finance…"
                    : "Loading…"
                  : query.trim()
                    ? "No matching tickers found."
                    : "Type a ticker or company name above to search live online."}
              </p>
            )}
          </div>
        </div>

        {/* ---------- footer ---------- */}
        <div
          className="row"
          style={{ gap: 8, flexWrap: "wrap", alignItems: "center" }}
        >
          <button
            type="button"
            className="btn primary"
            onClick={() => void handleSave()}
            disabled={busy}
          >
            {busy ? "Saving…" : "Save Watchlist"}
          </button>
          <button
            type="button"
            className="btn"
            onClick={onClose}
            disabled={busy}
          >
            Cancel
          </button>
          {error && (
            <span style={{ color: "var(--down)", fontSize: 12 }}>{error}</span>
          )}
          {canDelete && onDelete && !isCreatingNew && (
            <div
              className="row"
              style={{ marginLeft: "auto", gap: 6, alignItems: "center" }}
            >
              {confirmingDelete ? (
                <>
                  <span style={{ fontSize: 12, color: "var(--down)", fontWeight: 500 }}>
                    Delete &ldquo;{initialName}&rdquo;?
                  </span>
                  <button
                    type="button"
                    className="btn"
                    style={{
                      color: "var(--down)",
                      background: "var(--down-bg)",
                      borderColor: "var(--down)",
                      fontWeight: 600,
                    }}
                    onClick={() => void handleDelete()}
                    disabled={busy}
                  >
                    {busy ? "Deleting…" : "Confirm Delete"}
                  </button>
                  <button
                    type="button"
                    className="btn"
                    onClick={() => setConfirmingDelete(false)}
                    disabled={busy}
                  >
                    Keep
                  </button>
                </>
              ) : (
                <button
                  type="button"
                  className="btn"
                  style={{
                    color: "var(--down)",
                    background: "var(--down-bg)",
                  }}
                  onClick={() => setConfirmingDelete(true)}
                  disabled={busy}
                >
                  Delete Watchlist
                </button>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}