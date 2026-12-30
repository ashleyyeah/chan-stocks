"use client";

/**
 * Top-bar navigation: flat hairline utility tabs (Charts / Playbook /
 * Backtest / Reports). All styling lives in globals.css (.nav-tabs /
 * .nav-tab / .nav-tab.active) — zero rounded pills, zero inline
 * border/borderColor mixing. The active route gets a 2px bottom solid
 * var(--fg) indicator on a var(--bg) background.
 */

import Link from "next/link";
import { usePathname } from "next/navigation";

const NAV_LINKS: { href: string; label: string }[] = [
  { href: "/", label: "Charts" },
  { href: "/playbook", label: "Playbook" },
  { href: "/backtest", label: "Backtest" },
  { href: "/reports", label: "Reports" },
];

function isActive(pathname: string, href: string): boolean {
  if (href === "/") return pathname === "/";
  return pathname === href || pathname.startsWith(`${href}/`);
}

export default function HeaderNav() {
  const pathname = usePathname();

  return (
    <nav className="nav-tabs" aria-label="Primary">
      {NAV_LINKS.map((link) => {
        const active = isActive(pathname, link.href);
        return (
          <Link
            key={link.href}
            href={link.href}
            className={active ? "nav-tab active" : "nav-tab"}
            aria-current={active ? "page" : undefined}
          >
            {link.label}
          </Link>
        );
      })}
    </nav>
  );
}