"use client";

/**
 * Apple HIG sign-in card. Email + password against /api/auth/login (HttpOnly
 * session cookie), plus an optional "Continue with Google" full-page redirect
 * when the backend has OAuth configured. Reads ?error= via window.location in
 * a mount effect (never useSearchParams — keeps the page statically
 * prerenderable without a Suspense boundary).
 */

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import {
  fetchAuthMe,
  getGoogleOAuthStartUrl,
  loginWithPassword,
} from "@/lib/api";

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // OAuth availability is discovered client-side (server render must not depend
  // on it, and window.location.search is only read after mount).
  const [googleEnabled, setGoogleEnabled] = useState(false);
  const [queryError, setQueryError] = useState<string | null>(null);

  useEffect(() => {
    // Parse ?error= (e.g. backend redirected here with error=invite_required).
    const params = new URLSearchParams(window.location.search);
    const err = params.get("error");
    if (err) setQueryError(err);

    // Discover Google OAuth availability from /api/auth/me (client-side only).
    let cancelled = false;
    void fetchAuthMe()
      .then((me) => {
        if (!cancelled) setGoogleEnabled(me.google_oauth_enabled);
      })
      .catch(() => {
        /* backend unreachable: hide the Google button */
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
      await loginWithPassword(email, password);
      window.dispatchEvent(new Event("chan-auth-change"));
      router.push("/");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign-in failed.");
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
        Sign in
      </h1>
      <p className="muted" style={{ fontSize: 13, marginBottom: 18 }}>
        Chan Theory Lab account
      </p>

      {(queryError || error) && (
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
          {queryError === "invite_required"
            ? "An invite code is required to create an account. Ask an Admin for one, then register with it."
            : queryError === "invalid_credentials"
              ? "Invalid email or password."
              : error ?? "Something went wrong."}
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
            Password
          </span>
          <input
            className="input"
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </label>

        <button
          className="btn primary"
          type="submit"
          disabled={busy}
          style={{ width: "100%", marginTop: 4 }}
        >
          {busy ? "Signing in…" : "Sign In"}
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
            href={getGoogleOAuthStartUrl()}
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
        No account?{" "}
        <Link href="/register" style={{ color: "var(--accent)" }}>
          Create one
        </Link>
      </p>
    </div>
  );
}