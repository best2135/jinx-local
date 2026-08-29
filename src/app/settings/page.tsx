import type { Metadata } from "next";
import { connection } from "next/server";
import { Suspense } from "react";

import { getAssistantSettings, getChatModels, getChatModelStatus, getImageLoras, getImageModels, getVideoModels, listCharacters } from "@/lib/api";
import { LOCAL_USER_ID } from "@/lib/current-user";

import { SettingsWorkspace } from "@/components/workspaces/SettingsWorkspace";

export const metadata: Metadata = {
  title: "Settings - Jinx AI",
};

export default async function SettingsPage() {
  await connection();

  const settingsPromise = getAssistantSettings();
  const imageModelsPromise = getImageModels();
  const imageLorasPromise = getImageLoras();
  const videoModelsPromise = getVideoModels();
  const chatModelsPromise = getChatModels();
  const charactersPromise = listCharacters(LOCAL_USER_ID, true);
  const chatStatusPromise = settingsPromise.then((settings) =>
    settings.chat_model ? getChatModelStatus(settings.chat_model) : { installed: false },
  );

  const [settingsResult, imageModelsResult, imageLorasResult, videoModelsResult, chatModelsResult, chatStatusResult, charactersResult] =
    await Promise.allSettled([
      settingsPromise,
      imageModelsPromise,
      imageLorasPromise,
      videoModelsPromise,
      chatModelsPromise,
      chatStatusPromise,
      charactersPromise,
  ]);

  const settingsAvailable = settingsResult.status === "fulfilled";
  const fallbackSettings = {
    name: "Jinx",
    tagline: "a local mind with a sharp edge.",
    system_prompt: "",
    hf_token: "",
    chat_model: "",
    image_model: "",
    video_model: "",
    internet_enabled: false,
    mcp_servers: [],
    tool_router_model: "qwen3.5:9b",
  };
  const remoteSettings = settingsResult.status === "fulfilled" ? settingsResult.value : null;
  const settings = {
    name: typeof remoteSettings?.name === "string" && remoteSettings.name.trim() ? remoteSettings.name : fallbackSettings.name,
    tagline:
      typeof remoteSettings?.tagline === "string" && remoteSettings.tagline.trim()
        ? remoteSettings.tagline
        : fallbackSettings.tagline,
    system_prompt: typeof remoteSettings?.system_prompt === "string" ? remoteSettings.system_prompt : fallbackSettings.system_prompt,
    hf_token: typeof remoteSettings?.hf_token === "string" ? remoteSettings.hf_token : fallbackSettings.hf_token,
    chat_model: typeof remoteSettings?.chat_model === "string" ? remoteSettings.chat_model : fallbackSettings.chat_model,
    image_model: typeof remoteSettings?.image_model === "string" ? remoteSettings.image_model : fallbackSettings.image_model,
    video_model: typeof remoteSettings?.video_model === "string" ? remoteSettings.video_model : fallbackSettings.video_model,
    internet_enabled: remoteSettings?.internet_enabled === true,
    mcp_servers: Array.isArray(remoteSettings?.mcp_servers)
      ? remoteSettings.mcp_servers.map((server) => ({
          name: server.name,
          url: server.url,
          enabled: server.enabled,
          ...(typeof server.credential_ref === "string" && server.credential_ref.trim()
            ? { credentialRef: server.credential_ref.trim() }
            : {}),
        }))
      : fallbackSettings.mcp_servers,
    tool_router_model:
      typeof remoteSettings?.tool_router_model === "string" && remoteSettings.tool_router_model
        ? remoteSettings.tool_router_model
        : fallbackSettings.tool_router_model,
  };
  const imageModels =
    imageModelsResult.status === "fulfilled" ? imageModelsResult.value.models : [];
  const videoModels =
    videoModelsResult.status === "fulfilled" ? videoModelsResult.value.models : [];
  const installedChatModels =
    chatModelsResult.status === "fulfilled" ? chatModelsResult.value.models.filter((m) => m.installed) : [];
  const chatModelInstalled =
    chatStatusResult.status === "fulfilled" ? chatStatusResult.value.installed : false;

  return (
    // SettingsClient reads ?download=<kind>:<key> via useSearchParams (the
    // deep link from /image and /video's "pick an uninstalled model" flow),
    // which Next requires to sit under a Suspense boundary.
    <Suspense
      fallback={
        <div className="app-page mx-auto w-full max-w-[1180px]">
          <p role="status" className="text-sm text-muted-foreground">
            loading settings…
          </p>
        </div>
      }
    >
      <SettingsWorkspace
        initialName={settings.name}
        initialTagline={settings.tagline}
        initialSystemPrompt={settings.system_prompt}
        initialHfToken={settings.hf_token}
        initialChatModel={settings.chat_model}
        initialImageModel={settings.image_model}
        initialVideoModel={settings.video_model}
        initialInternetEnabled={settings.internet_enabled}
        initialMcpServers={settings.mcp_servers}
        initialToolRouterModel={settings.tool_router_model}
        initialChatModelInstalled={chatModelInstalled}
        installedChatModels={installedChatModels}
        settingsAvailable={settingsAvailable}
        imageModels={imageModels}
        imageModelsAvailable={imageModelsResult.status === "fulfilled"}
        imageLoras={imageLorasResult.status === "fulfilled" ? imageLorasResult.value.loras : []}
        videoModels={videoModels}
        videoModelsAvailable={videoModelsResult.status === "fulfilled"}
        initialCharacters={charactersResult.status === "fulfilled" ? charactersResult.value.characters : []}
        initialDefaultCharacterId={charactersResult.status === "fulfilled" ? charactersResult.value.default_character_id : null}
        charactersAvailable={charactersResult.status === "fulfilled"}
      />
    </Suspense>
  );
}
