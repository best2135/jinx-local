import type { Metadata } from "next";
import { connection } from "next/server";

import { BackendError, getAssistantSettings, getChatModels, getImageModels } from "@/lib/api";
import type { ModelInfo } from "@/lib/api";

import { ChatClient } from "./ChatClient";

export const metadata: Metadata = {
  title: "Chat - Jinx AI",
};

export default async function ChatPage() {
  await connection();

  let initialModels: ModelInfo[] = [];
  let defaultModel = "";
  let modelsError: string | null = null;
  let initialImageModels: ModelInfo[] = [];
  let defaultImageModel = "";
  let imageModelsError: string | null = null;
  let assistantName = "Jinx";
  let assistantTagline = "a local mind with a sharp edge.";
  let internetEnabledByDefault = false;

  const [modelsResult, settingsResult, imageModelsResult] = await Promise.allSettled([
    getChatModels(),
    getAssistantSettings(),
    getImageModels(),
  ]);
  if (modelsResult.status === "fulfilled") {
    initialModels = modelsResult.value.models;
    defaultModel = modelsResult.value.default_model;
  } else {
    const error = modelsResult.reason;
    modelsError = error instanceof BackendError ? error.message : "couldn\u2019t load installed chat models";
  }
  if (imageModelsResult.status === "fulfilled") {
    initialImageModels = imageModelsResult.value.models;
    defaultImageModel = initialImageModels.find((model) => model.installed)?.key ?? "";
  } else {
    const error = imageModelsResult.reason;
    imageModelsError = error instanceof BackendError ? error.message : "couldn\u2019t load installed image models";
  }
  if (settingsResult.status === "fulfilled") {
    if (typeof settingsResult.value.name === "string" && settingsResult.value.name.trim()) {
      assistantName = settingsResult.value.name;
    }
    if (typeof settingsResult.value.tagline === "string" && settingsResult.value.tagline.trim()) {
      assistantTagline = settingsResult.value.tagline;
    }
    internetEnabledByDefault = settingsResult.value.internet_enabled === true;
  }

  return (
    <ChatClient
      userName="you"
      assistantName={assistantName}
      assistantTagline={assistantTagline}
      initialModels={initialModels}
      defaultModel={defaultModel}
      modelsError={modelsError}
      initialImageModels={initialImageModels}
      defaultImageModel={defaultImageModel}
      imageModelsError={imageModelsError}
      internetEnabledByDefault={internetEnabledByDefault}
    />
  );
}
