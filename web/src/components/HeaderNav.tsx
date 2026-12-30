"use client";

/**
 * Top-bar pill navigation: Charts (/) and the dedicated Portfolio & Tax
 * Playbook page (/playbook). Active route gets the accent pill; inactive
 * links stay muted.
 */

import type { CSSProperties } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";

const baseLinkStyle: CSSProperties = {
  borderRadius: 999,
  borderWidth: 1,
  borderStyle: "solid",
  borderColor: "transparent",
  padding: "5px 14px",
  fontSize: 13,
  fontWeight: 600,
  color: "var(--muted)",
  whiteSpace: "nowrap",
};

const activeLinkStyle: CSSProperties = {
  ...baseLinkStyle,
  background: "var(--accent)",
  borderColor: "var(--accent)",
  color: "#ffffff",
};

export default function HeaderNav() {
  const pathname = usePathname();

  return (
    <nav className="row" style={{ gap: 6 }} aria-label="Primary">
      <Link
        href="/"
        style={pathname === "/" ? activeLinkStyle : baseLinkStyle}
        aria-current={pathname === "/" ? "page" : undefined}
      >
        Charts
      </Link>
      <Link
        href="/playbook"
        style={
          pathname.startsWith("/playbook") ? activeLinkStyle : baseLinkStyle
        }
        aria-current={pathname.startsWith("/playbook") ? "page" : undefined}
      >
        Portfolio &amp; Tax Playbook
      </Link>
    </nav>
  );
}