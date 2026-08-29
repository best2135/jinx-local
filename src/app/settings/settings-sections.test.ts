import { describe, expect, it } from "vitest";

import { normalizeSettingsSection, SETTINGS_SECTIONS } from "./settings-sections";

describe("settings information architecture", () => {
  it("keeps durable preferences ahead of separate product destinations", () => {
    expect(SETTINGS_SECTIONS.filter((section) => section.group === "preferences").map((section) => section.id)).toEqual([
      "general",
      "appearance",
      "privacy",
      "data",
      "updates",
      "about",
    ]);
    expect(SETTINGS_SECTIONS.filter((section) => section.group === "libraries").map((section) => section.id)).toEqual([
      "models",
      "characters",
      "devices",
    ]);
  });

  it("normalizes links from the previous settings navigation", () => {
    expect(normalizeSettingsSection("assistant")).toBe("general");
    expect(normalizeSettingsSection("internet")).toBe("privacy");
    expect(normalizeSettingsSection("system")).toBe("diagnostics");
    expect(normalizeSettingsSection("not-a-section")).toBeNull();
  });
});
