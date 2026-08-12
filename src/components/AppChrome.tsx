"use client";

import { usePathname } from "next/navigation";
import { ViewTransition } from "react";

import { AppRail } from "@/components/AppRail";
import { Header } from "@/components/Header";
import { LandingHeader } from "@/components/LandingHeader";

export function AppChrome({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const isLanding = pathname === "/";

  if (isLanding) {
    return (
      <div className="landing-shell flex min-h-0 flex-1 flex-col">
        <LandingHeader />
        <main id="main-content" tabIndex={-1} className="landing-main min-h-0 flex-1 overflow-y-auto">
          <ViewTransition default="none" enter="fade-in" exit="fade-out">
            {children}
          </ViewTransition>
        </main>
      </div>
    );
  }

  return (
    <div className="app-frame flex min-h-0 flex-1">
      <AppRail />
      <div className="app-column flex min-w-0 flex-1 flex-col">
        <Header />
        <main id="main-content" tabIndex={-1} className="app-main flex min-h-0 flex-1 flex-col overflow-y-auto">
          <ViewTransition default="none" enter="fade-in" exit="fade-out">
            {children}
          </ViewTransition>
        </main>
      </div>
    </div>
  );
}
