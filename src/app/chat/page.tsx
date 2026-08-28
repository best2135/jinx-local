import type { Metadata } from "next";
import { connection } from "next/server";

import { BackendError, getAssistantSettings, getChatModels, getImageModels, listCharacters } from "@/lib/api";
import type { CharacterInfo, ModelInfo } from "@/lib/api";
import { LOCAL_USER_ID } from "@/lib/current-user";

import { ChatWorkspace } from "@/components/workspaces/ChatWorkspace";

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
  let internetEnabledByDefault = false;
  let initialCharacters: CharacterInfo[] = [];
  let defaultCharacterId: string | null = null;

  const [modelsResult, settingsResult, imageModelsResult, charactersResult] = await Promise.allSettled([
    getChatModels(),
    getAssistantSettings(),
    getImageModels(),
    listCharacters(LOCAL_USER_ID),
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
    internetEnabledByDefault = settingsResult.value.internet_enabled === true;
  }
  if (charactersResult.status === "fulfilled") {
    initialCharacters = charactersResult.value.characters;
    defaultCharacterId = charactersResult.value.default_character_id;
  }

  return (
    <ChatWorkspace
      userName="you"
      assistantName={assistantName}
      initialModels={initialModels}
      defaultModel={defaultModel}
      modelsError={modelsError}
      initialImageModels={initialImageModels}
      defaultImageModel={defaultImageModel}
      imageModelsError={imageModelsError}
      internetEnabledByDefault={internetEnabledByDefault}
      initialCharacters={initialCharacters}
      defaultCharacterId={defaultCharacterId}
    />
  );
}
