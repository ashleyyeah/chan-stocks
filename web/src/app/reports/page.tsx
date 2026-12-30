"use client";

/**
 * Morning Reports archive page: lists every saved <YYYY-MM-DD>_morning_report.md
 * from the backend output directory, renders the selected report's Markdown via
 * <MarkdownView/>, and offers an on-demand generator (Template fast path or
 * Local LLM / Auto) that immediately displays the freshly generated report.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import MarkdownView from "@/components/MarkdownView";
import VisualReportDigest from "@/components/VisualReportDigest";
import {
  deleteSubscription,
  fetchAuthMe,
  fetchChartLists,
  fetchReportContent,
  fetchReports,
  fetchSubscriptions,
  generateMorningReport,
  upsertSubscription,
  type EmailSubscriptionItem,
  type SavedReportContent,
  type SavedReportMeta,
} from "@/lib/api";

type LlmMode = "template" | "auto";
type ReportViewMode = "visual" | "markdown";

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  return `${(bytes / 1024).toFixed(1)} KB`;
}

/** Extract the YYYY-MM-DD report filename from a generated report_path. */
function filenameFromReportPath(reportPath: string): string {
  const base = reportPath.split("/").pop() ?? "";
  return base;
}

/** Placeholder local-dev account email — never used as a subscription recipient. */
const LOCAL_DEFAULT_USER_EMAIL = "local@chan-stocks.local";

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
  const [genWatchlist, setGenWatchlist] = useState("");
  const [generating, setGenerating] = useState(false);
  const [generateError, setGenerateError] = useState<string | null>(null);

  // ---------- viewer mode (Visual Digest vs raw Markdown) ----------
  const [viewMode, setViewMode] = useState<ReportViewMode>("markdown");

  // ---------- copy confirmation ----------
  const [copied, setCopied] = useState(false);

  // ---------- email subscriptions ----------
  const [chartlistNames, setChartlistNames] = useState<string[]>([]);
  const [subscriptions, setSubscriptions] = useState<EmailSubscriptionItem[]>([]);
  const [subLoading, setSubLoading] = useState(true);
  const [subError, setSubError] = useState<string | null>(null);
  const [subWatchlist, setSubWatchlist] = useState("");
  const [subEmail, setSubEmail] = useState("");
  const [subMode, setSubMode] = useState<LlmMode>("template");
  const [subTime, setSubTime] = useState("07:00");
  const [subSaving, setSubSaving] = useState(false);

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

  // Mount: load watchlists + subscriptions for the email subscription card.
  const loadSubscriptions = useCallback(async () => {
    setSubLoading(true);
    setSubError(null);
    try {
      const [listsRes, subsRes] = await Promise.all([
        fetchChartLists(),
        fetchSubscriptions(),
      ]);
      const names = listsRes.chartlists.map((c) => c.name);
      const defaultName =
        names.find((n) => n === "Default Watchlist") ?? names[0] ?? "";
      setChartlistNames(names);
      setSubscriptions(subsRes.subscriptions);
      setSubWatchlist((prev) => prev || defaultName);
      setGenWatchlist((prev) => prev || defaultName);
    } catch (err) {
      setSubError(
        err instanceof Error ? err.message : "failed to load subscriptions",
      );
    } finally {
      setSubLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadSubscriptions();
    // Default the recipient email to the signed-in user's real email.
    void fetchAuthMe()
      .then((me) => {
        if (me.user && me.user.email !== LOCAL_DEFAULT_USER_EMAIL) {
          setSubEmail((prev) => prev || me.user!.email);
        }
      })
      .catch(() => {
        /* auth optional locally: keep the email field empty */
      });
  }, [loadSubscriptions]);

  const onSubscribe = async () => {
    setSubSaving(true);
    setSubError(null);
    try {
      await upsertSubscription({
        recipient_email: subEmail.trim() || undefined,
        chartlist_name: subWatchlist || undefined,
        llm_mode: subMode,
        schedule_time: subTime || "07:00",
        enabled: true,
      });
      await loadSubscriptions();
    } catch (err) {
      setSubError(err instanceof Error ? err.message : "subscribe failed");
    } finally {
      setSubSaving(false);
    }
  };

  const onToggleSubscription = async (sub: EmailSubscriptionItem) => {
    try {
      await upsertSubscription({
        recipient_email: sub.recipient_email,
        chartlist_name: sub.chartlist_name,
        enabled: !sub.enabled,
        llm_mode: sub.llm_mode,
        schedule_time: sub.schedule_time,
      });
      await loadSubscriptions();
    } catch (err) {
      setSubError(err instanceof Error ? err.message : "update failed");
    }
  };

  const onDeleteSubscription = async (id: string) => {
    try {
      await deleteSubscription(id);
      await loadSubscriptions();
    } catch (err) {
      setSubError(err instanceof Error ? err.message : "delete failed");
    }
  };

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

  // Default the viewer to the Visual Digest whenever the active report carries
  // a JSON payload; old text-only reports fall back to Markdown.
  useEffect(() => {
    setViewMode(content?.payload ? "visual" : "markdown");
  }, [content]);

  // ---------- generate ----------
  const onGenerate = async () => {
    setGenerating(true);
    setGenerateError(null);
    try {
      const res = await generateMorningReport({
        sync: false,
        llm_provider: llmMode,
        generate_charts_for: "alerts_only",
        chartlist_name: genWatchlist || undefined,
      });
      const list = await loadReports();
      const filename =
        res.report_id || filenameFromReportPath(res.report_path);
      const dateStr =
        res.payload?.as_of?.slice(0, 10) ||
        filenameFromReportPath(res.report_path).slice(0, 10);
      // Immediately store the fresh payload + markdown so the Visual Digest
      // with its annotated PNG screenshots renders right away, even before
      // the archive selection effect (if any) refetches from the server.
      setContent({
        filename,
        date: dateStr,
        markdown: res.markdown,
        chartlist_name: genWatchlist || undefined,
        payload: res.payload ?? null,
      });
      if (list.some((r) => r.filename === filename)) {
        setActiveFilename(filename);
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
            aria-label="Watchlist to generate the report for"
            value={genWatchlist}
            onChange={(e) => setGenWatchlist(e.target.value)}
            disabled={generating}
          >
            <option value="">Default Watchlist</option>
            {chartlistNames.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>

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

      {/* ================= Morning Report Email Subscriptions ================= */}
      <div className="card">
        <div className="card-title">Morning Report Email Subscriptions</div>

        {!subLoading && (
          <div className="row" style={{ gap: 10, flexWrap: "wrap" }}>
            <label className="stack" style={{ gap: 4 }}>
              <span className="muted" style={{ fontSize: 11.5, fontWeight: 600 }}>
                Watchlist
              </span>
              <select
                className="input"
                value={subWatchlist}
                onChange={(e) => setSubWatchlist(e.target.value)}
              >
                {chartlistNames.length === 0 && <option value="">—</option>}
                {chartlistNames.map((name) => (
                  <option key={name} value={name}>
                    {name}
                  </option>
                ))}
              </select>
            </label>

            <label className="stack" style={{ gap: 4 }}>
              <span className="muted" style={{ fontSize: 11.5, fontWeight: 600 }}>
                Recipient Email
              </span>
              <input
                className="input"
                type="email"
                placeholder="you@example.com"
                value={subEmail}
                onChange={(e) => setSubEmail(e.target.value)}
                style={{ minWidth: 220 }}
              />
            </label>

            <label className="stack" style={{ gap: 4 }}>
              <span className="muted" style={{ fontSize: 11.5, fontWeight: 600 }}>
                Generator Mode
              </span>
              <select
                className="input"
                value={subMode}
                onChange={(e) => setSubMode(e.target.value as LlmMode)}
              >
                <option value="template">Template</option>
                <option value="auto">Local LLM / Auto</option>
              </select>
            </label>

            <label className="stack" style={{ gap: 4 }}>
              <span className="muted" style={{ fontSize: 11.5, fontWeight: 600 }}>
                Schedule Time (ET)
              </span>
              <input
                className="input"
                type="time"
                value={subTime}
                onChange={(e) => setSubTime(e.target.value)}
              />
            </label>

            <button
              className="btn primary"
              disabled={subSaving || !subWatchlist}
              onClick={() => void onSubscribe()}
              style={{ alignSelf: "flex-end" }}
            >
              {subSaving ? "Saving…" : "Subscribe"}
            </button>
          </div>
        )}

        {subError && (
          <p style={{ color: "var(--down)", fontSize: 13, marginTop: 10 }}>
            {subError}
          </p>
        )}

        {!subLoading && subscriptions.length === 0 && !subError && (
          <p className="muted" style={{ fontSize: 12.5, marginTop: 12 }}>
            No subscriptions yet. Reports are delivered on weekdays before the
            market opens; every email includes a 1-click unsubscribe link.
          </p>
        )}

        {!subLoading && subscriptions.length > 0 && (
          <div className="stack" style={{ gap: 0, marginTop: 12 }}>
            {subscriptions.map((sub) => (
              <div
                key={sub.id}
                className="row"
                style={{
                  gap: 10,
                  padding: "8px 0",
                  borderTop: "1px solid var(--line-soft)",
                }}
              >
                <span className="mono" style={{ fontSize: 12.5, fontWeight: 600 }}>
                  {sub.chartlist_name}
                </span>
                <span className="muted" style={{ fontSize: 12.5 }}>
                  {sub.recipient_email} · {sub.llm_mode} · {sub.schedule_time} ET
                </span>
                <span
                  className={`badge ${sub.enabled ? "up" : "neutral"}`}
                  title={
                    sub.last_sent_at
                      ? `Last sent: ${sub.last_sent_at.slice(0, 16).replace("T", " ")}`
                      : undefined
                  }
                >
                  {sub.enabled ? "Active" : "Paused"}
                </span>
                <span className="header-spacer" />
                <button
                  className="btn"
                  onClick={() => void onToggleSubscription(sub)}
                >
                  {sub.enabled ? "Pause" : "Resume"}
                </button>
                <button
                  className="btn"
                  onClick={() => void onDeleteSubscription(sub.id)}
                >
                  Delete
                </button>
              </div>
            ))}
            <p className="muted" style={{ fontSize: 11.5, marginTop: 8 }}>
              Deliveries run on weekdays pre-market (Eastern Time). Each email
              contains a 1-click unsubscribe link.
            </p>
          </div>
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

            <div className="seg-control" aria-label="Report viewer mode">
              <button
                type="button"
                className={viewMode === "visual" ? "seg-btn active" : "seg-btn"}
                disabled={!content?.payload}
                title={
                  content?.payload
                    ? undefined
                    : "No JSON payload attached to this report"
                }
                onClick={() => setViewMode("visual")}
              >
                Visual Digest
              </button>
              <button
                type="button"
                className={viewMode === "markdown" ? "seg-btn active" : "seg-btn"}
                onClick={() => setViewMode("markdown")}
              >
                Markdown
              </button>
            </div>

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

          {!contentLoading && !contentError && content && viewMode === "visual" && content.payload && (
            <VisualReportDigest
              payload={content.payload}
              dateLabel={content.date}
              chartlistName={activeMeta?.chartlist_name ?? content.chartlist_name}
            />
          )}

          {!contentLoading && !contentError && content && viewMode === "markdown" && (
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