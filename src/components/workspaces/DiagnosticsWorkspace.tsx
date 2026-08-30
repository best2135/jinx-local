"use client";

import { DiagnosticsClient } from "@/app/diagnostics/DiagnosticsClient";

/**
 * Shared diagnostics surface for the browser route and the desktop shell.
 * Runtime transport stays behind JinxClient; the host only decides where the
 * surface is mounted.
 */
export interface DiagnosticsWorkspaceProps {
  /** Native desktop save boundary; omitted for the browser/self-hosted route. */
  nativeSaveSupportBundle?: () => Promise<boolean>;
}

export function DiagnosticsWorkspace({ nativeSaveSupportBundle }: DiagnosticsWorkspaceProps) {
  return <DiagnosticsClient nativeSaveSupportBundle={nativeSaveSupportBundle} />;
}
