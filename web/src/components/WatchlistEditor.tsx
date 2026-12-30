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

const CATEGORY_TABS = [
  "All",
  "Core ETFs",
  "Mega-Cap Tech",
  "Blue Chips",
  "Cached",
] as const;

const TICKER_RE = /^[A-Za-z][A-Za-z0-9.-]{0,9}$/;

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
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState<(typeof CATEGORY_TABS)[number]>("All");
  const [searching, setSearching] = useState(true);

  // Debounced search against the backend catalog (server-side filtering).
  useEffect(() => {
    let cancelled = false;
    setSearching(true);
    const timer = window.setTimeout(() => {
      searchSymbols(query)
        .then((res) => {
          if (!cancelled) setOptions(res.symbols);
        })
        .catch(() => {
          if (!cancelled) setOptions([]);
        })
        .finally(() => {
          if (!cancelled) setSearching(false);
        });
    }, 150);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [query]);

  const hasCachedOptions = useMemo(
    () => options.some((o) => o.category === "Cached"),
    [options],
  );

  const visibleOptions = useMemo(
    () =>
      category === "All"
        ? options
        : options.filter((o) => o.category === category),
    [options, category],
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
            placeholder="Search ticker or company (e.g. AAPL, Nvidia, ETF) — Enter to add"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={onSearchKeyDown}
          />

          <div className="seg-control">
            {CATEGORY_TABS.filter(
              (c) => c !== "Cached" || hasCachedOptions,
            ).map((c) => (
              <button
                key={c}
                type="button"
                className={category === c ? "seg-btn active" : "seg-btn"}
                onClick={() => setCategory(c)}
              >
                {c}
              </button>
            ))}
          </div>

          <div
            style={{
              maxHeight: 220,
              overflowY: "auto",
              border: "1px solid var(--line-soft)",
              borderRadius: 8,
              background: "var(--bg-sub)",
            }}
          >
            {visibleOptions.map((opt) => {
              const added = symbols.includes(opt.symbol);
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
                  <span className="mono" style={{ fontWeight: 700, minWidth: 56 }}>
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
                  <span
                    style={{
                      fontSize: 12,
                      fontWeight: 600,
                      color: added ? "var(--accent)" : "var(--fg-2)",
                      whiteSpace: "nowrap",
                    }}
                  >
                    {added ? "Added ✓" : "+ Add"}
                  </span>
                </button>
              );
            })}
            {visibleOptions.length === 0 && (
              <p className="muted" style={{ padding: "10px 12px", fontSize: 12, margin: 0 }}>
                {searching ? "Searching…" : "No matching tickers."}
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