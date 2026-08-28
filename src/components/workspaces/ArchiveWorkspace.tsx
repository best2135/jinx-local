"use client";

/**
 * Stable Archive workspace entry for the browser route and the future desktop
 * React entry. Navigation is injected by the host, while archive transport
 * stays behind the shared JinxClient interface.
 */
export { ArchiveClient as ArchiveWorkspace } from "@/app/archive/ArchiveClient";
export type { ArchiveClientProps as ArchiveWorkspaceProps } from "@/app/archive/ArchiveClient";
