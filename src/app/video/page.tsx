import type { Metadata } from "next";
import { connection } from "next/server";

import { getAssistantSettings, getVideoModels } from "@/lib/api";

import { VideoClient } from "./VideoClient";

export const metadata: Metadata = {
  title: "Video generation - Jinx AI",
};

export default async function VideoPage() {
  await connection();

  const [modelResult, settings] = await Promise.all([
    getVideoModels()
      .then(({ models }) => ({ models, modelLoadError: null }))
      .catch(() => ({
        models: [],
        modelLoadError: "The local video model service could not be reached. Check the API service, then reload.",
      })),
    getAssistantSettings().catch(() => null),
  ]);

  return (
    <div className="app-page mx-auto flex w-full max-w-[1400px] flex-1 flex-col px-4 py-6 sm:px-7 sm:py-7">
      <VideoClient
        models={modelResult.models}
        modelLoadError={modelResult.modelLoadError}
        preferredModelKey={settings?.video_model ?? ""}
      />
    </div>
  );
}
