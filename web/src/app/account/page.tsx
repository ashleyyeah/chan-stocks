"use client";

/**
 * Account & Settings hub (Apple HIG grouped cards):
 *  1. Account & Session — identity, role, linked sign-ins, Sign Out.
 *  2. Personal Portfolio & Chan Theory Rules — per-user strategy preferences
 *     (GET/PUT /api/settings). Overlap tolerance is stored as a fraction
 *     (0.00..0.05) but edited as a percentage (0..5).
 *  3. Invite Codes — Admin-only; generate codes and copy shareable register
 *     links (/register?invite=CODE).
 */

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import {
  createInvite,
  fetchAuthMe,
  fetchInvites,
  fetchUserSettings,
  logout,
  updateUserSettings,
  type AuthMeResponse,
  type InviteCodeItem,
} from "@/lib/api";

// ---------- shared small pieces ----------

function FieldLabel({ children }: { children: React.ReactNode }) {
  return (
    <span className="card-title" style={{ marginBottom: 0 }}>
      {children}
    </span>
  );
}

export default function AccountPage() {
  const router = useRouter();

  // ---------- session ----------
  const [me, setMe] = useState<AuthMeResponse | null>(null);
  const [meLoading, setMeLoading] = useState(true);
  const [signingOut, setSigningOut] = useState(false);

  // ---------- settings ----------
  const [settingsLoaded, setSettingsLoaded] = useState(false);
  const [settingsLoading, setSettingsLoading] = useState(true);
  const [settingsError, setSettingsError] = useState<string | null>(null);
  const [savingSettings, setSavingSettings] = useState(false);
  const [savedFlash, setSavedFlash] = useState(false);
  // Editable mirrors (percent-scaled where displayed differently than stored).
  const [strategyMode, setStrategyMode] = useState<"strategy_a" | "strategy_b">("strategy_a");
  const [maxPct, setMaxPct] = useState("10");
  const [strictSell3, setStrictSell3] = useState(true);
  const [overlapPctDisplay, setOverlapPctDisplay] = useState("1.0");
  const [divThreshold, setDivThreshold] = useState("0.85");
  const [allowReclaim, setAllowReclaim] = useState(false);

  // ---------- invites (admin only) ----------
  const [invites, setInvites] = useState<InviteCodeItem[] | null>(null);
  const [invitesError, setInvitesError] = useState<string | null>(null);
  const [inviteMaxUses, setInviteMaxUses] = useState("1");
  const [inviteExpiresDays, setInviteExpiresDays] = useState("7");
  const [creatingInvite, setCreatingInvite] = useState(false);
  const [copiedCode, setCopiedCode] = useState<string | null>(null);

  const loadSession = useCallback(async () => {
    setMeLoading(true);
    try {
      setMe(await fetchAuthMe());
    } catch {
      setMe(null);
    } finally {
      setMeLoading(false);
    }
  }, []);

  const loadSettings = useCallback(async () => {
    setSettingsLoading(true);
    setSettingsError(null);
    try {
      const s = await fetchUserSettings();
      setSettingsLoaded(true);
      setStrategyMode(s.strategy_mode);
      setMaxPct(String(s.max_individual_stock_pct));
      setStrictSell3(s.strict_weekly_sell3_filter);
      setOverlapPctDisplay((s.overlap_tolerance_pct * 100).toFixed(2).replace(/\.?0+$/, "") || "0");
      setDivThreshold(String(s.divergence_area_threshold));
      setAllowReclaim(s.allow_reclaim_buy2);
    } catch (err) {
      setSettingsError(err instanceof Error ? err.message : "failed to load settings");
    } finally {
      setSettingsLoading(false);
    }
  }, []);

  const loadInvites = useCallback(async () => {
    setInvitesError(null);
    try {
      const res = await fetchInvites();
      setInvites(res.invites);
    } catch (err) {
      setInvites([]);
      setInvitesError(err instanceof Error ? err.message : "failed to load invites");
    }
  }, []);

  useEffect(() => {
    void loadSession();
    void loadSettings();
  }, [loadSession, loadSettings]);

  // Admin-only card: fetch invites once we know the role.
  useEffect(() => {
    if (me?.authenticated && me.user?.role === "admin") {
      void loadInvites();
    }
  }, [me, loadInvites]);

  const onSignOut = async () => {
    setSigningOut(true);
    try {
      await logout();
    } catch {
      // Cookie may already be gone; still clear local state below.
    }
    window.dispatchEvent(new Event("chan-auth-change"));
    if (me?.auth_required) {
      router.push("/login");
    } else {
      setMe(null);
      setSigningOut(false);
      void loadSession();
    }
  };

  const onSaveSettings = async () => {
    setSavingSettings(true);
    setSettingsError(null);
    setSavedFlash(false);
    try {
      const maxPctNum = Math.min(100, Math.max(0, Number(maxPct)));
      const overlapNum = Math.min(5, Math.max(0, Number(overlapPctDisplay)));
      const divNum = Math.min(1.2, Math.max(0.5, Number(divThreshold)));
      await updateUserSettings({
        strategy_mode: strategyMode,
        max_individual_stock_pct: Number.isFinite(maxPctNum) ? maxPctNum : 10,
        strict_weekly_sell3_filter: strictSell3,
        overlap_tolerance_pct: Number.isFinite(overlapNum) ? overlapNum / 100 : 0.01,
        divergence_area_threshold: Number.isFinite(divNum) ? divNum : 0.85,
        allow_reclaim_buy2: allowReclaim,
      });
      setSavedFlash(true);
      window.setTimeout(() => setSavedFlash(false), 2500);
    } catch (err) {
      setSettingsError(err instanceof Error ? err.message : "failed to save settings");
    } finally {
      setSavingSettings(false);
    }
  };

  const onCreateInvite = async () => {
    setCreatingInvite(true);
    setInvitesError(null);
    try {
      await createInvite({
        max_uses: Math.max(1, Number(inviteMaxUses) || 1),
        expires_in_days: inviteExpiresDays.trim() === "" ? null : Math.max(1, Number(inviteExpiresDays) || 7),
      });
      await loadInvites();
    } catch (err) {
      setInvitesError(err instanceof Error ? err.message : "failed to create invite");
    } finally {
      setCreatingInvite(false);
    }
  };

  const onCopyInvite = async (code: string) => {
    try {
      await navigator.clipboard.writeText(
        `${window.location.origin}/register?invite=${code}`,
      );
      setCopiedCode(code);
      window.setTimeout(() => setCopiedCode((c) => (c === code ? null : c)), 2000);
    } catch {
      // Clipboard unavailable: ignore.
    }
  };

  const isAdmin = me?.user?.role === "admin";

  return (
    <div className="stack" style={{ maxWidth: 860, margin: "0 auto", gap: 16 }}>
      {/* ================= Card 1 — Account & Session ================= */}
      <div className="card">
        <div className="card-title">Account &amp; Session</div>

        {meLoading && <p className="muted" style={{ fontSize: 13 }}>Loading…</p>}

        {!meLoading && !me?.authenticated && (
          <p className="muted" style={{ fontSize: 13 }}>
            Not signed in.{" "}
            <a href="/login" style={{ color: "var(--accent)" }}>Sign in</a> to manage
            your account.
          </p>
        )}

        {!meLoading && me?.authenticated && me.user && (
          <div className="stack" style={{ gap: 12 }}>
            <div className="row" style={{ gap: 10 }}>
              <div>
                <div style={{ fontWeight: 700, fontSize: 16 }}>
                  {me.user.display_name || me.user.email.split("@")[0]}
                </div>
                <div className="muted mono" style={{ fontSize: 12.5 }}>
                  {me.user.email}
                </div>
              </div>
              <span className="header-spacer" />
              {isAdmin ? (
                <span className="badge up">Admin</span>
              ) : (
                <span className="badge neutral">Member</span>
              )}
            </div>

            <div className="row" style={{ gap: 8 }}>
              {me.user.has_password && <span className="badge">Email &amp; Password</span>}
              {me.user.has_google && <span className="badge">Google</span>}
            </div>

            <div>
              <button
                className="btn"
                disabled={signingOut}
                onClick={() => void onSignOut()}
              >
                {signingOut ? "Signing out…" : "Sign Out"}
              </button>
            </div>
          </div>
        )}
      </div>

      {/* ================= Card 2 — Portfolio & Chan Theory Rules ================= */}
      <div className="card">
        <div className="card-title">Personal Portfolio &amp; Chan Theory Rules</div>

        {settingsLoading && <p className="muted" style={{ fontSize: 13 }}>Loading settings…</p>}

        {!settingsLoading && settingsError && (
          <p style={{ color: "var(--down)", fontSize: 13, marginBottom: 10 }}>
            {settingsError}
          </p>
        )}

        {!settingsLoading && (
          <div className="stack" style={{ gap: 16 }}>
            {/* Strategy Mode */}
            <div className="stack" style={{ gap: 6 }}>
              <FieldLabel>Strategy Mode</FieldLabel>
              <div className="seg-control">
                <button
                  type="button"
                  className={`seg-btn${strategyMode === "strategy_a" ? " active" : ""}`}
                  onClick={() => setStrategyMode("strategy_a")}
                >
                  Strategy A · Core + Tactical
                </button>
                <button
                  type="button"
                  className={`seg-btn${strategyMode === "strategy_b" ? " active" : ""}`}
                  onClick={() => setStrategyMode("strategy_b")}
                >
                  Strategy B · Pure Chan
                </button>
              </div>
            </div>

            {/* Max individual stock % */}
            <label className="stack" style={{ gap: 4, maxWidth: 260 }}>
              <FieldLabel>Max Individual Stock %</FieldLabel>
              <input
                className="input"
                type="number"
                min={0}
                max={100}
                step={1}
                value={maxPct}
                onChange={(e) => setMaxPct(e.target.value)}
              />
            </label>

            {/* Strict weekly 3rd sell filter */}
            <label className="row" style={{ gap: 8, cursor: "pointer" }}>
              <input
                type="checkbox"
                checked={strictSell3}
                onChange={(e) => setStrictSell3(e.target.checked)}
              />
              <span style={{ fontSize: 13 }}>Strict Weekly 3rd Sell Filter</span>
            </label>

            {/* Zhongshu overlap tolerance (percent display, fraction storage) */}
            <label className="stack" style={{ gap: 4, maxWidth: 260 }}>
              <FieldLabel>Zhongshu Overlap Tolerance %</FieldLabel>
              <input
                className="input"
                type="number"
                min={0}
                max={5}
                step={0.25}
                value={overlapPctDisplay}
                onChange={(e) => setOverlapPctDisplay(e.target.value)}
              />
              <span className="muted" style={{ fontSize: 11.5 }}>
                Stored as {Number(overlapPctDisplay || 0) <= 5 ? (Number(overlapPctDisplay || 0) / 100).toFixed(4) : "—"} (0.00 – 0.05)
              </span>
            </label>

            {/* Divergence area threshold */}
            <label className="stack" style={{ gap: 4, maxWidth: 260 }}>
              <FieldLabel>Divergence Area Threshold</FieldLabel>
              <input
                className="input"
                type="number"
                min={0.5}
                max={1.2}
                step={0.05}
                value={divThreshold}
                onChange={(e) => setDivThreshold(e.target.value)}
              />
              <span className="muted" style={{ fontSize: 11.5 }}>
                Range 0.50 – 1.20
              </span>
            </label>

            {/* Allow reclaim buy2 */}
            <label className="row" style={{ gap: 8, cursor: "pointer" }}>
              <input
                type="checkbox"
                checked={allowReclaim}
                onChange={(e) => setAllowReclaim(e.target.checked)}
              />
              <span style={{ fontSize: 13 }}>Allow V-Bottom / ZD Reclaim Buy 2</span>
            </label>

            <div className="row" style={{ gap: 10 }}>
              <button
                className="btn primary"
                disabled={savingSettings}
                onClick={() => void onSaveSettings()}
              >
                {savingSettings ? "Saving…" : "Save Settings"}
              </button>
              {savedFlash && (
                <span style={{ color: "var(--up)", fontSize: 13, fontWeight: 600 }}>
                  Saved ✓
                </span>
              )}
            </div>
          </div>
        )}
      </div>

      {/* ================= Card 3 — Invite Codes (admin only) ================= */}
      {isAdmin && (
        <div className="card" style={{ padding: 0, overflow: "hidden" }}>
          <div className="panel-section">
            <div className="card-title" style={{ marginBottom: 10 }}>
              Invite Codes
            </div>

            <div className="row" style={{ gap: 10 }}>
              <label className="stack" style={{ gap: 4 }}>
                <FieldLabel>Max Uses</FieldLabel>
                <input
                  className="input"
                  type="number"
                  min={1}
                  step={1}
                  value={inviteMaxUses}
                  onChange={(e) => setInviteMaxUses(e.target.value)}
                  style={{ width: 90 }}
                />
              </label>
              <label className="stack" style={{ gap: 4 }}>
                <FieldLabel>Expires in Days</FieldLabel>
                <input
                  className="input"
                  type="number"
                  min={1}
                  step={1}
                  value={inviteExpiresDays}
                  onChange={(e) => setInviteExpiresDays(e.target.value)}
                  style={{ width: 120 }}
                />
              </label>
              <button
                className="btn primary"
                disabled={creatingInvite}
                onClick={() => void onCreateInvite()}
                style={{ alignSelf: "flex-end" }}
              >
                {creatingInvite ? "Creating…" : "Create Invite"}
              </button>
            </div>

            {invitesError && (
              <p style={{ color: "var(--down)", fontSize: 13, marginTop: 10 }}>
                {invitesError}
              </p>
            )}
          </div>

          <div className="panel-section">
            {invites === null && (
              <p className="muted" style={{ fontSize: 13 }}>Loading invites…</p>
            )}
            {invites !== null && invites.length === 0 && !invitesError && (
              <p className="muted" style={{ fontSize: 13 }}>
                No invite codes yet. Generate one above to invite teammates.
              </p>
            )}
            {invites !== null && invites.length > 0 && (
              <div style={{ overflowX: "auto" }}>
                <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 13 }}>
                  <thead>
                    <tr className="muted" style={{ textAlign: "left", fontSize: 11.5 }}>
                      <th style={{ padding: "6px 8px", fontWeight: 600 }}>Code</th>
                      <th style={{ padding: "6px 8px", fontWeight: 600 }}>Usage</th>
                      <th style={{ padding: "6px 8px", fontWeight: 600 }}>Expires</th>
                      <th style={{ padding: "6px 8px", fontWeight: 600 }} />
                    </tr>
                  </thead>
                  <tbody>
                    {invites.map((inv) => (
                      <tr
                        key={inv.code}
                        style={{ borderTop: "1px solid var(--line-soft)" }}
                      >
                        <td className="mono" style={{ padding: "8px", fontWeight: 600 }}>
                          {inv.code}
                        </td>
                        <td style={{ padding: "8px" }}>
                          {inv.uses_count} / {inv.max_uses}
                        </td>
                        <td className="muted" style={{ padding: "8px" }}>
                          {inv.expires_at ? inv.expires_at.slice(0, 10) : "Never"}
                        </td>
                        <td style={{ padding: "8px", textAlign: "right" }}>
                          <button
                            className="btn"
                            onClick={() => void onCopyInvite(inv.code)}
                          >
                            {copiedCode === inv.code ? "Copied!" : "Copy Invite Link"}
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}