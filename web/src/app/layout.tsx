import type { Metadata } from "next";
import HeaderNav from "@/components/HeaderNav";
import "./globals.css";

export const metadata: Metadata = {
  title: "Chan Theory Lab",
  description: "Chan Theory technical analysis dashboard",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body>
        <div className="app-shell">
          <header className="header-bar">
            <span className="header-title">Chan Theory Lab</span>
            <HeaderNav />
            <span className="header-spacer" />
          </header>
          <main className="main-content">{children}</main>
        </div>
      </body>
    </html>
  );
}