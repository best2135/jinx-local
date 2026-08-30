"use client";

import type { ReactNode } from "react";

export interface WorkspaceHeaderProps {
  mobileBrand?: ReactNode;
  mobileNavigation?: ReactNode;
  start?: ReactNode;
  end?: ReactNode;
}

/** Shared 48px workspace header geometry used by web and desktop shells. */
export function WorkspaceHeader({ mobileBrand, mobileNavigation, start, end }: WorkspaceHeaderProps) {
  return (
    <header className="shrink-0 bg-background">
      <div className="flex min-h-12 w-full items-center gap-3 px-4 sm:px-6">
        <div className="flex min-w-0 flex-1 items-center gap-3">
          {mobileBrand}
          {mobileNavigation}
          {start}
        </div>
        {end ? <div className="flex shrink-0 items-center gap-3">{end}</div> : null}
      </div>
    </header>
  );
}
