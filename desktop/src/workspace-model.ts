import type { ModelCatalogEntry } from "../../src/lib/jinx-client/types";
import type { JinxModelInfo } from "../../src/lib/jinx-client/types";

export type DesktopSettingsSection = "general" | "characters" | "internet" | "models" | "devices" | "system";
export type DesktopWorkspace = "chat" | "studio" | "archive" | "models" | "backup" | "downloads" | "settings" | "diagnostics";

export function catalogEntryToModel(entry: ModelCatalogEntry): JinxModelInfo {
  const catalogLicense = entry.license?.identifier ?? null;
  const license: JinxModelInfo["license"] = catalogLicense
    ? entry.license?.acceptance_required || entry.acquisition.mode === "gated-user-authorized"
      ? "gated-hf"
      : "open"
    : null;
  return {
    key: entry.key,
    label: entry.label,
    hint: [entry.version, entry.provenance.notes].filter(Boolean).join(" · ") || null,
    type: entry.kind,
    installed: entry.installed,
    size_gb: entry.storage.download_size_bytes == null ? null : entry.storage.download_size_bytes / 1024 ** 3,
    license,
    license_note: catalogLicense,
    source_url: entry.source?.url ?? entry.license?.url ?? null,
    downloadable: entry.action === "download" && entry.downloadable,
    capabilities: entry.capabilities,
    negative_prompt_supported: false,
    default_negative_prompt: null,
  };
}

export function parseNavigation(path: string): { view: DesktopWorkspace; section?: DesktopSettingsSection } {
  const url = new URL(path, "http://jinx.desktop");
  if (url.pathname === "/image" || url.pathname === "/studio") return { view: "studio" };
  if (url.pathname === "/archive") return { view: "archive" };
  if (url.pathname === "/models" || url.pathname === "/model-library") return { view: "models" };
  if (url.pathname === "/backup") return { view: "backup" };
  if (url.pathname === "/downloads") return { view: "downloads" };
  if (url.pathname === "/diagnostics") return { view: "diagnostics" };
  if (url.pathname === "/settings") {
    const raw = url.searchParams.get("section");
    if (raw === "models") return { view: "models" };
    const allowed: DesktopSettingsSection[] = ["general", "characters", "internet", "models", "devices", "system"];
    return { view: "settings", section: allowed.includes(raw as DesktopSettingsSection) ? (raw as DesktopSettingsSection) : "general" };
  }
  return { view: "chat" };
}
