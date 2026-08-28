import type { Metadata, Viewport } from "next";
import { Geist, Geist_Mono, Instrument_Serif, Inter } from "next/font/google";

import { AppChrome } from "@/components/AppChrome";
import { ChatRailSlotProvider } from "@/components/ChatRailSlot";
import { GenerationProvider } from "@/components/GenerationProvider";
import { JinxClientProvider } from "@/components/JinxClientProvider";
import { TooltipProvider } from "@/components/ui/tooltip";
import { buttonVariants } from "@/components/ui/button";
import { cn } from "@/lib/utils";

import "@xterm/xterm/css/xterm.css";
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

const instrumentSerif = Instrument_Serif({
  variable: "--font-instrument-serif",
  subsets: ["latin"],
  weight: "400",
});

export const metadata: Metadata = {
  title: "Jinx Local",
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
      className={`${geistSans.variable} ${geistMono.variable} ${interFont.variable} ${instrumentSerif.variable} h-full antialiased`}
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
          <JinxClientProvider>
            <GenerationProvider>
              <ChatRailSlotProvider>
                <AppChrome>{children}</AppChrome>
              </ChatRailSlotProvider>
            </GenerationProvider>
          </JinxClientProvider>
        </TooltipProvider>
      </body>
    </html>
  );
}
