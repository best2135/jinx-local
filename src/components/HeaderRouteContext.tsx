"use client";

import { usePathname } from "next/navigation";

const ROUTE_LABELS: Record<string, string> = {
  "/": "Overview",
  "/chat": "Conversation",
  "/image": "Image studio",
  "/video": "Video studio",
  "/archive": "Archive",
  "/settings": "Settings",
};

export function HeaderRouteContext() {
  const pathname = usePathname();
  const root = pathname === "/" ? "/" : `/${pathname.split("/").filter(Boolean)[0] ?? ""}`;

  return <span className="app-header__route hidden md:block">{ROUTE_LABELS[root] ?? "Jinx"}</span>;
}
