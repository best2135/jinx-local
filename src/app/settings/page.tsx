import type { Metadata } from "next";

import { getAssistantSettings } from "@/lib/api";

import { SettingsClient } from "./SettingsClient";

export const metadata: Metadata = {
  title: "Settings — Jinx AI",
};

export default async function SettingsPage() {
  const settings = await getAssistantSettings().catch(() => ({ name: "Jinx", system_prompt: "" }));

  return <SettingsClient initialName={settings.name} initialSystemPrompt={settings.system_prompt} />;
}
