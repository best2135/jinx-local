export type SettingsPreferenceSection =
  | "general"
  | "appearance"
  | "privacy"
  | "data"
  | "updates"
  | "about";

export type SettingsDestinationSection =
  | "models"
  | "characters"
  | "devices"
  | "diagnostics";

/**
 * Legacy ids remain accepted so links from older workspace surfaces continue
 * to open a useful section. They are normalized before being rendered.
 */
export type SettingsSection =
  | SettingsPreferenceSection
  | SettingsDestinationSection
  | "internet"
  | "system";

export type CanonicalSettingsSection = SettingsPreferenceSection | SettingsDestinationSection;
export type SettingsSectionGroup = "preferences" | "libraries" | "system";

export interface SettingsSectionDefinition {
  id: CanonicalSettingsSection;
  label: string;
  description: string;
  group: SettingsSectionGroup;
}

export const SETTINGS_SECTIONS: SettingsSectionDefinition[] = [
  {
    id: "general",
    label: "General",
    description: "Assistant identity and startup behavior",
    group: "preferences",
  },
  {
    id: "appearance",
    label: "Appearance",
    description: "Theme and presentation preferences",
    group: "preferences",
  },
  {
    id: "privacy",
    label: "Privacy & Internet Tools",
    description: "Network permissions and MCP connections",
    group: "preferences",
  },
  {
    id: "data",
    label: "Data & Backups",
    description: "Export, import, retention, and local data",
    group: "preferences",
  },
  {
    id: "updates",
    label: "Updates",
    description: "Release channel and restart status",
    group: "preferences",
  },
  {
    id: "about",
    label: "About & Licenses",
    description: "Version, acknowledgements, and source links",
    group: "preferences",
  },
  {
    id: "models",
    label: "Model Library",
    description: "Install and choose local models",
    group: "libraries",
  },
  {
    id: "characters",
    label: "Character Library",
    description: "Agents, memory, and lore",
    group: "libraries",
  },
  {
    id: "devices",
    label: "Connections",
    description: "Pairing and access",
    group: "libraries",
  },
  {
    id: "diagnostics",
    label: "Diagnostics",
    description: "Runtime health and repair",
    group: "system",
  },
];

export function normalizeSettingsSection(value: string | null | undefined): CanonicalSettingsSection | null {
  if (value === "assistant" || value === "general") return "general";
  if (value === "internet") return "privacy";
  if (value === "system") return "diagnostics";
  if (
    value === "appearance" ||
    value === "privacy" ||
    value === "data" ||
    value === "updates" ||
    value === "about" ||
    value === "models" ||
    value === "characters" ||
    value === "devices" ||
    value === "diagnostics"
  ) {
    return value;
  }
  return null;
}
