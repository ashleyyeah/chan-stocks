import type { Metadata } from "next";
import AccountMenu from "@/components/AccountMenu";
import HeaderNav from "@/components/HeaderNav";
import ThemeToggle from "@/components/ThemeToggle";
import "./globals.css";

export const metadata: Metadata = {
  title: "Chan Theory Lab",
  description: "Chan Theory technical analysis dashboard",
};

/**
 * Pre-paint theme bootstrap: sets data-theme on <html> before first paint so
 * Dark mode never flashes white on reload. Mirrors ThemeToggle's resolution
 * order (localStorage "chan-theme" -> prefers-color-scheme).
 */
const themeInitScript = `(function(){try{var t=localStorage.getItem("chan-theme");if(t!=="light"&&t!=="dark"){t=window.matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light";}document.documentElement.dataset.theme=t;}catch(e){}})();`;

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: themeInitScript }} />
      </head>
      <body>
        <div className="app-shell">
          <header className="header-bar">
            <span className="header-title">Chan Theory Lab</span>
            <HeaderNav />
            <span className="header-spacer" />
            <div className="header-actions">
              <AccountMenu />
              <ThemeToggle />
            </div>
          </header>
          <main className="main-content">{children}</main>
        </div>
      </body>
    </html>
  );
}