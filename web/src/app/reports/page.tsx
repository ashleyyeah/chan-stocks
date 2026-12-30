"use client";

/**
 * Morning Reports archive page: lists every saved <YYYY-MM-DD>_morning_report.md
 * from the backend output directory, renders the selected report's Markdown via
 * <MarkdownView/>, and offers an on-demand generator (Template fast path or
 * Local LLM / Auto) that immediately displays the freshly generated report.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import MarkdownView from "@/components/MarkdownView";
import {
  fetchReportContent,
  fetchReports,
  generateMorningReport,
  type SavedReportContent,
  type SavedReportMeta,
} from "@/lib/api";

type LlmMode = "template" | "auto";

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  return `${(bytes / 1024).toFixed(1)} KB`;
}

/** Extract the YYYY-MM-DD report filename from a generated report_path. */
function filenameFromReportPath(reportPath: string): string {
  const base = reportPath.split("/").pop() ?? "";
  return base;
}

export default function ReportsPage() {
  // ---------- archive list ----------
  const [reports, setReports] = useState<SavedReportMeta[]>([]);
  const [listLoading, setListLoading] = useState(true);
  const [listError, setListError] = useState<string | null>(null);

  // ---------- selection & content ----------
  const [activeFilename, setActiveFilename] = useState<string | null>(null);
  const [content, setContent] = useState<SavedReportContent | null>(null);
  const [contentLoading, setContentLoading] = useState(false);
  const [contentError, setContentError] = useState<string | null>(null);

  // ---------- generation ----------
  const [llmMode, setLlmMode] = useState<LlmMode>("template");
  const [generating, setGenerating] = useState(false);
  const [generateError, setGenerateError] = useState<string | null>(null);

  // ---------- copy confirmation ----------
  const [copied, setCopied] = useState(false);

  const loadReports = useCallback(async (): Promise<SavedReportMeta[]> => {
    setListLoading(true);
    setListError(null);
    try {
      const res = await fetchReports();
      setReports(res.reports);
      return res.reports;
    } catch (err) {
      setListError(err instanceof Error ? err.message : "failed to load reports");
      return [];
    } finally {
      setListLoading(false);
    }
  }, []);

  // Mount: load archive and auto-select the newest report.
  useEffect(() => {
    void (async () => {
      const list = await loadReports();
      setActiveFilename((prev) => {
        if (prev && list.some((r) => r.filename === prev)) return prev;
        return list[0]?.filename ?? null;
      });
    })();
  }, [loadReports]);

  // Fetch one report's content (used by the selection effect and Retry).
  const loadContent = useCallback(async (filename: string) => {
    setContentLoading(true);
    setContentError(null);
    setCopied(false);
    try {
      const res = await fetchReportContent(filename);
      setContent(res);
    } catch (err) {
      setContent(null);
      setContentError(
        err instanceof Error ? err.message : "failed to load report",
      );
    } finally {
      setContentLoading(false);
    }
  }, []);

  // Fetch content whenever the selection changes.
  useEffect(() => {
    if (!activeFilename) {
      setContent(null);
      return;
    }
    let cancelled = false;
    setContentLoading(true);
    setContentError(null);
    setCopied(false);
    void (async () => {
      try {
        const res = await fetchReportContent(activeFilename);
        if (cancelled) return;
        setContent(res);
      } catch (err) {
        if (!cancelled) {
          setContent(null);
          setContentError(
            err instanceof Error ? err.message : "failed to load report",
          );
        }
      } finally {
        if (!cancelled) setContentLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [activeFilename]);

  const activeMeta = useMemo(
    () => reports.find((r) => r.filename === activeFilename) ?? null,
    [reports, activeFilename],
  );

  // ---------- generate ----------
  const onGenerate = async () => {
    setGenerating(true);
    setGenerateError(null);
    try {
      const res = await generateMorningReport({
        sync: false,
        llm_provider: llmMode,
        generate_charts_for: "none",
      });
      const list = await loadReports();
      const filename = filenameFromReportPath(res.report_path);
      // Immediately display the freshly generated report (fall back to its
      // inline markdown if it is not yet in the refreshed archive listing).
      if (list.some((r) => r.filename === filename)) {
        setActiveFilename(filename);
      } else if (res.markdown) {
        // Fallback: show the inline markdown directly (do not touch the
        // selection, which would trigger the content effect and clear it).
        setContent({
          filename,
          date: filename.slice(0, 10),
          markdown: res.markdown,
        });
      }
    } catch (err) {
      setGenerateError(
        err instanceof Error ? err.message : "report generation failed",
      );
    } finally {
      setGenerating(false);
    }
  };

  // ---------- copy markdown ----------
  const onCopy = async () => {
    if (!content?.markdown) return;
    try {
      await navigator.clipboard.writeText(content.markdown);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      // Clipboard unavailable (e.g. non-secure context): ignore.
    }
  };

  return (
    <div className="stack" style={{ gap: 16 }}>
      {/* ================= control bar ================= */}
      <div className="card" style={{ padding: "12px 16px" }}>
        <div
          style={{
            display: "flex",
            alignItems: "center",
            gap: 12,
            flexWrap: "wrap",
          }}
        >
          <div style={{ minWidth: 0 }}>
            <h1 style={{ fontSize: 18, fontWeight: 700, letterSpacing: "-0.015em" }}>
              Morning Reports
            </h1>
            <p className="muted" style={{ fontSize: 12.5, marginTop: 2 }}>
              Deterministic Chan Theory &amp; optional Local LLM briefings
            </p>
          </div>

          <span className="header-spacer" />

          <select
            className="input"
            aria-label="Report generator mode"
            value={llmMode}
            onChange={(e) => setLlmMode(e.target.value as LlmMode)}
            disabled={generating}
          >
            <option value="template">Template (Fast)</option>
            <option value="auto">Local LLM / Auto</option>
          </select>

          <button
            className="btn primary"
            disabled={generating}
            onClick={() => void onGenerate()}
          >
            {generating ? "Generating…" : "Generate Report"}
          </button>
        </div>

        {generateError && (
          <p style={{ color: "var(--down)", fontSize: 13, marginTop: 10 }}>
            {generateError}
          </p>
        )}
      </div>

      {/* ================= 2-column archive layout ================= */}
      <div className="reports-grid">
        {/* ---- left: saved archive ---- */}
        <div className="card" style={{ padding: 0, overflow: "hidden" }}>
          <div className="panel-section">
            <div className="card-title" style={{ marginBottom: 0 }}>
              Saved Archive ({reports.length})
            </div>
          </div>

          {listLoading && (
            <div className="panel-section">
              <p className="muted" style={{ fontSize: 13 }}>Loading archive…</p>
            </div>
          )}

          {!listLoading && listError && (
            <div className="panel-section stack" style={{ gap: 8 }}>
              <p style={{ color: "var(--down)", fontSize: 13 }}>{listError}</p>
              <button
                className="btn"
                style={{ alignSelf: "flex-start" }}
                onClick={() => void loadReports()}
              >
                Retry
              </button>
            </div>
          )}

          {!listLoading && !listError && reports.length === 0 && (
            <div className="panel-section">
              <p className="muted" style={{ fontSize: 13 }}>
                No saved reports yet. Click{" "}
                <strong>Generate Report</strong> to produce today&apos;s
                briefing.
              </p>
            </div>
          )}

          {!listLoading && !listError && reports.length > 0 && (
            <div style={{ maxHeight: "70vh", overflowY: "auto" }}>
              {reports.map((r) => {
                const active = r.filename === activeFilename;
                return (
                  <button
                    key={r.filename}
                    type="button"
                    onClick={() => setActiveFilename(r.filename)}
                    style={{
                      display: "block",
                      width: "100%",
                      textAlign: "left",
                      background: active ? "var(--accent-soft)" : "transparent",
                      border: "none",
                      borderTop: "1px solid var(--line-soft)",
                      cursor: "pointer",
                      fontFamily: "inherit",
                      padding: "10px 16px",
                      color: "var(--fg)",
                    }}
                  >
                    <div className="mono" style={{ fontWeight: 700, fontSize: 13 }}>
                      {r.date}
                    </div>
                    <div
                      className="muted"
                      style={{ fontSize: 11.5, marginTop: 2 }}
                    >
                      {formatSize(r.size_bytes)}
                      {r.has_html ? " · HTML" : ""}
                      {r.has_json ? " · JSON" : ""}
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </div>

        {/* ---- right: report content ---- */}
        <div className="card" style={{ minWidth: 0 }}>
          <div
            style={{
              display: "flex",
              alignItems: "center",
              gap: 10,
              flexWrap: "wrap",
              paddingBottom: 12,
              marginBottom: 12,
              borderBottom: "1px solid var(--line-soft)",
            }}
          >
            <div style={{ minWidth: 0 }}>
              <span className="mono" style={{ fontWeight: 700, fontSize: 14 }}>
                {activeMeta?.date ?? content?.date ?? "Report"}
              </span>
              {(activeMeta?.filename ?? content?.filename) && (
                <span className="muted mono" style={{ fontSize: 11.5, marginLeft: 8 }}>
                  {activeMeta?.filename ?? content?.filename}
                </span>
              )}
            </div>

            <span className="header-spacer" />

            <button
              className="btn"
              disabled={!content?.markdown}
              onClick={() => void onCopy()}
            >
              {copied ? "Copied!" : "Copy Markdown"}
            </button>
          </div>

          {!activeFilename && !content && !listLoading && (
            <p className="muted" style={{ fontSize: 13 }}>
              Select a report from the archive, or generate a new one.
            </p>
          )}

          {contentLoading && <p className="muted">Loading report…</p>}

          {!contentLoading && contentError && (
            <div className="stack" style={{ gap: 8 }}>
              <p style={{ color: "var(--down)", fontSize: 13 }}>{contentError}</p>
              {activeFilename && (
                <button
                  className="btn"
                  style={{ alignSelf: "flex-start" }}
                  onClick={() => void loadContent(activeFilename)}
                >
                  Retry
                </button>
              )}
            </div>
          )}

          {!contentLoading && !contentError && content && (
            <MarkdownView markdown={content.markdown} />
          )}
        </div>
      </div>

      {/* responsive grid: collapse to a single column on narrow viewports */}
      <style>{`
        .reports-grid {
          display: grid;
          grid-template-columns: minmax(240px, 280px) minmax(0, 1fr);
          gap: 16px;
          align-items: start;
        }
        @media (max-width: 900px) {
          .reports-grid {
            grid-template-columns: minmax(0, 1fr);
          }
        }
      `}</style>
    </div>
  );
}