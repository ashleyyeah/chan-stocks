"use client";

/**
 * Apple HIG registration card. Pre-fills the invite code from ?invite= (shared
 * Admin invite links land here) and shows a bootstrap hint while the first real
 * account is still unclaimed (is_first_user → becomes Admin, no invite needed).
 * Reads query params via window.location in a mount effect to stay statically
 * prerenderable.
 */

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import {
  fetchAuthMe,
  getGoogleOAuthStartUrl,
  registerWithPassword,
} from "@/lib/api";

export default function RegisterPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [inviteCode, setInviteCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [isFirstUser, setIsFirstUser] = useState(false);
  const [googleEnabled, setGoogleEnabled] = useState(false);

  useEffect(() => {
    // Pre-fill the invite code from shared invite links: /register?invite=CODE.
    const params = new URLSearchParams(window.location.search);
    const invite = params.get("invite");
    if (invite) setInviteCode(invite.trim());

    let cancelled = false;
    void fetchAuthMe()
      .then((me) => {
        if (cancelled) return;
        setIsFirstUser(me.is_first_user);
        setGoogleEnabled(me.google_oauth_enabled);
      })
      .catch(() => {
        /* backend unreachable: keep defaults */
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const onSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await registerWithPassword({
        email,
        password,
        display_name: displayName || undefined,
        invite_code: inviteCode || undefined,
      });
      window.dispatchEvent(new Event("chan-auth-change"));
      router.push("/");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Registration failed.");
      setBusy(false);
    }
  };

  return (
    <div
      className="card"
      style={{ maxWidth: 420, margin: "48px auto", padding: 24 }}
    >
      <h1
        style={{
          fontSize: 20,
          fontWeight: 700,
          letterSpacing: "-0.02em",
          marginBottom: 4,
        }}
      >
        Create account
      </h1>
      <p className="muted" style={{ fontSize: 13, marginBottom: 18 }}>
        Join Chan Theory Lab
      </p>

      {error && (
        <div
          role="alert"
          style={{
            background: "var(--down-bg)",
            color: "var(--down)",
            borderRadius: 8,
            padding: "10px 12px",
            fontSize: 13,
            marginBottom: 14,
          }}
        >
          {error}
        </div>
      )}

      <form onSubmit={onSubmit} className="stack" style={{ gap: 12 }}>
        <label className="stack" style={{ gap: 4 }}>
          <span className="card-title" style={{ marginBottom: 0 }}>
            Email
          </span>
          <input
            className="input"
            type="email"
            autoComplete="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
          />
        </label>

        <label className="stack" style={{ gap: 4 }}>
          <span className="card-title" style={{ marginBottom: 0 }}>
            Display Name (optional)
          </span>
          <input
            className="input"
            type="text"
            autoComplete="name"
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
          />
        </label>

        <label className="stack" style={{ gap: 4 }}>
          <span className="card-title" style={{ marginBottom: 0 }}>
            Password
          </span>
          <input
            className="input"
            type="password"
            autoComplete="new-password"
            required
            minLength={8}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </label>

        {!isFirstUser && (
          <label className="stack" style={{ gap: 4 }}>
            <span className="card-title" style={{ marginBottom: 0 }}>
              Invite Code
            </span>
            <input
              className="input mono"
              type="text"
              autoComplete="off"
              required
              value={inviteCode}
              onChange={(e) => setInviteCode(e.target.value)}
            />
          </label>
        )}

        {isFirstUser && (
          <p className="muted" style={{ fontSize: 12.5 }}>
            First account becomes Admin — no invite code required
          </p>
        )}

        <button
          className="btn primary"
          type="submit"
          disabled={busy}
          style={{ width: "100%", marginTop: 4 }}
        >
          {busy ? "Creating account…" : "Create Account"}
        </button>
      </form>

      {googleEnabled && (
        <>
          <div
            style={{
              display: "flex",
              alignItems: "center",
              gap: 10,
              margin: "16px 0",
              color: "var(--fg-2)",
              fontSize: 11.5,
            }}
          >
            <span
              style={{ flex: 1, height: 1, background: "var(--line-soft)" }}
              aria-hidden
            />
            or
            <span
              style={{ flex: 1, height: 1, background: "var(--line-soft)" }}
              aria-hidden
            />
          </div>
          <a
            href={getGoogleOAuthStartUrl(inviteCode || undefined)}
            className="btn"
            style={{
              display: "block",
              width: "100%",
              textAlign: "center",
              textDecoration: "none",
              boxSizing: "border-box",
            }}
          >
            Continue with Google
          </a>
        </>
      )}

      <p
        className="muted"
        style={{ fontSize: 13, marginTop: 18, textAlign: "center" }}
      >
        Already have an account?{" "}
        <Link href="/login" style={{ color: "var(--accent)" }}>
          Sign in
        </Link>
      </p>
    </div>
  );
}