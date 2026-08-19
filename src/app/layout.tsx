import type { Metadata, Viewport } from "next";
import { Geist, Geist_Mono, Inter } from "next/font/google";
import { ViewTransition } from "react";

import { AppRail } from "@/components/AppRail";
import { Header } from "@/components/Header";
import { ChatRailSlotProvider } from "@/components/ChatRailSlot";
import { GenerationProvider } from "@/components/GenerationProvider";
import { TooltipProvider } from "@/components/ui/tooltip";
import { buttonVariants } from "@/components/ui/button";
import { cn } from "@/lib/utils";

import "./globals.css";

const geistSans = Geist({
  variable: "--font-geist-sans",
  subsets: ["latin"],
});

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

// Chat-reply-only font — everything else in the app stays on Geist Sans per
// design.md's single-family rule. See globals.css's --font-reply token.
const interFont = Inter({
  variable: "--font-inter",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: "Jinx AI",
  description:
    "Jinx AI: chat, image generation, and video generation, running entirely on your own local hardware.",
  metadataBase: new URL("https://jinxai.app"),
};

export const viewport: Viewport = {
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#ffffff" },
    { media: "(prefers-color-scheme: dark)", color: "#2e2e2e" },
  ],
};

const THEME_INIT_SCRIPT = `
try {
  var stored = localStorage.getItem("theme");
  var theme = stored === "light" || stored === "dark"
    ? stored
    : (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  document.documentElement.setAttribute("data-theme", theme);
} catch (e) {}
`;

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html
      lang="en"
      data-theme="light"
      suppressHydrationWarning
      className={`${geistSans.variable} ${geistMono.variable} ${interFont.variable} h-full antialiased`}
    >
      <head>
        {/* Sets data-theme before paint so the manual toggle's choice doesn't flash
            the wrong theme on load — see ThemeToggle.tsx and globals.css's
            :root[data-theme] blocks. */}
        <script dangerouslySetInnerHTML={{ __html: THEME_INIT_SCRIPT }} />
      </head>
      <body className="app-shell flex h-dvh flex-col overflow-hidden bg-background text-foreground font-sans">
        <a
          href="#main-content"
          className={cn(buttonVariants(), "sr-only focus:not-sr-only focus:fixed focus:top-4 focus:left-4 focus:z-50")}
        >
          skip to content
        </a>
        <TooltipProvider>
          <GenerationProvider>
            <ChatRailSlotProvider>
              <div className="app-frame flex min-h-0 flex-1">
                <AppRail />
                <div className="app-column flex min-w-0 flex-1 flex-col">
                  <Header />
                  <main
                    id="main-content"
                    tabIndex={-1}
                    className="app-main flex min-h-0 flex-1 flex-col overflow-y-auto"
                  >
                    <ViewTransition default="none" enter="fade-in" exit="fade-out">
                      {children}
                    </ViewTransition>
                  </main>
                </div>
              </div>
            </ChatRailSlotProvider>
          </GenerationProvider>
        </TooltipProvider>
      </body>
    </html>
  );
}
