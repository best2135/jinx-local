"use client";

import { useRouter } from "next/navigation";

import { ArchiveWorkspace } from "@/components/workspaces/ArchiveWorkspace";

export function ArchiveRouteClient() {
  const router = useRouter();
  return <ArchiveWorkspace onNavigate={(path) => router.push(path)} />;
}
