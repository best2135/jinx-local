"use client";

/**
 * Shared Settings workspace entry for the self-hosted route and the future
 * desktop shell. SettingsClient owns the presentation; its capability checks
 * come from the injected JinxClient rather than from route assumptions.
 */
export { SettingsClient as SettingsWorkspace } from "@/app/settings/SettingsClient";
export type { SettingsClientProps as SettingsWorkspaceProps } from "@/app/settings/SettingsClient";
