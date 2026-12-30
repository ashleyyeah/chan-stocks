"use client";

/**
 * Header-bar account entry point. Fetches `/api/auth/me` on mount and whenever
 * a "chan-auth-change" event fires (login / register / logout dispatch it), so
 * the label always reflects the live session cookie. When the backend requires
 * auth and the visitor has no session, unauthenticated visitors are redirected
 * to /login — except while they are already on /login or /register.
 */

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { fetchAuthMe, type AuthMeResponse } from "@/lib/api";

export default function AccountMenu() {
  const router = useRouter();
  const pathname = usePathname();
  // null = still loading: render nothing to avoid hydration/layout shift.
  const [me, setMe] = useState<AuthMeResponse | null>(null);

  const refresh = useCallback(async () => {
    try {
      const res = await fetchAuthMe();
      setMe(res);
      return res;
    } catch {
      // Backend unreachable: leave the previous state (or null) untouched.
      return null;
    }
  }, []);

  useEffect(() => {
    void refresh();
    const onChange = () => void refresh();
    window.addEventListener("chan-auth-change", onChange);
    return () => window.removeEventListener("chan-auth-change", onChange);
  }, [refresh]);

  // Gate protected pages client-side (the backend still enforces 401s).
  useEffect(() => {
    if (
      me &&
      me.auth_required &&
      !me.authenticated &&
      pathname !== "/login" &&
      pathname !== "/register"
    ) {
      router.replace("/login");
    }
  }, [me, pathname, router]);

  // While loading (or if /api/auth/me failed): render nothing.
  if (!me) return null;

  if (me.authenticated && me.user) {
    const isImplicitLocal = me.user.email === "local@chan-stocks.local";
    const label = isImplicitLocal
      ? "Account"
      : me.user.display_name || me.user.email.split("@")[0];
    return (
      <Link href="/account" className="topbar-action" title={me.user.email}>
        {label}
      </Link>
    );
  }

  if (!me.authenticated) {
    return (
      <Link href="/login" className="topbar-action">
        Sign in
      </Link>
    );
  }

  return null;
}