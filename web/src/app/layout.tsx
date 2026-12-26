import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Chan-Stocks",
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
            <span className="header-title">Chan-Stocks</span>
            <span className="header-spacer" />
          </header>
          <main className="main-content">{children}</main>
        </div>
      </body>
    </html>
  );
}