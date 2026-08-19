"use client";

import { usePathname } from "next/navigation";
import { ViewTransition } from "react";

import { AppRail } from "@/components/AppRail";
import { Header } from "@/components/Header";
import { LandingHeader } from "@/components/LandingHeader";

// "/" is the browser-facing marketing front door (see design.md's homepage
// rule) and deliberately does not sit inside the AppRail/Header workspace
// shell — every other route is the actual app. Keep this the only place that
// branches on that distinction.
export function AppChrome({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const isLanding = pathname === "/";

  const main = (
    <main id="main-content" tabIndex={-1} className="app-main flex min-h-0 flex-1 flex-col overflow-y-auto">
      <ViewTransition default="none" enter="fade-in" exit="fade-out">
        {children}
      </ViewTransition>
    </main>
  );

  if (isLanding) {
    return (
      <div className="app-frame flex min-h-0 flex-1 flex-col">
        <LandingHeader />
        {main}
      </div>
    );
  }

  return (
    <div className="app-frame flex min-h-0 flex-1">
      <AppRail />
      <div className="app-column flex min-w-0 flex-1 flex-col">
        <Header />
        {main}
      </div>
    </div>
  );
}
