import type { Metadata } from "next";
import { Suspense } from "react";

import { getAssistantSettings, getChatModelStatus, getImageModels, getVideoModels } from "@/lib/api";

import { SettingsClient } from "./SettingsClient";

export const metadata: Metadata = {
  title: "Settings - Jinx AI",
};

export default async function SettingsPage() {
  const settings = await getAssistantSettings().catch(() => ({
    name: "Jinx",
    system_prompt: "",
    hf_token: "",
    chat_model: "",
  }));
  const { models: imageModels } = await getImageModels().catch(() => ({ models: [] }));
  const { models: videoModels } = await getVideoModels().catch(() => ({ models: [] }));
  const chatModelInstalled = settings.chat_model
    ? await getChatModelStatus(settings.chat_model)
        .then((r) => r.installed)
        .catch(() => false)
    : false;

  return (
    // SettingsClient reads ?download=<kind>:<key> via useSearchParams (the
    // deep link from /image and /video's "pick an uninstalled model" flow),
    // which Next requires to sit under a Suspense boundary.
    <Suspense fallback={null}>
      <SettingsClient
        initialName={settings.name}
        initialSystemPrompt={settings.system_prompt}
        initialHfToken={settings.hf_token}
        initialChatModel={settings.chat_model}
        initialChatModelInstalled={chatModelInstalled}
        imageModels={imageModels}
        videoModels={videoModels}
      />
    </Suspense>
  );
}
