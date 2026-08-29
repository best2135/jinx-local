"use client";

/**
 * Shared diagnostics surface for the browser route and the desktop shell.
 * Runtime transport stays behind JinxClient; the host only decides where the
 * surface is mounted.
 */
export { DiagnosticsClient as DiagnosticsWorkspace } from "@/app/diagnostics/DiagnosticsClient";
