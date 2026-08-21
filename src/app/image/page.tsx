import type { Metadata } from "next";
import { connection } from "next/server";

import { getAssistantSettings, getImageModels } from "@/lib/api";

import { ImageClient } from "./ImageClient";

export const metadata: Metadata = {
  title: "Image generation - Jinx AI",
};

export default async function ImagePage() {
  await connection();

  const [modelResult, settings] = await Promise.all([
    getImageModels()
      .then(({ models }) => ({ models, modelLoadError: null }))
      .catch(() => ({
        models: [],
        modelLoadError: "The local image model service could not be reached. Check the API service, then reload.",
      })),
    getAssistantSettings().catch(() => null),
  ]);

  return (
    <div className="app-page mx-auto flex w-full max-w-[1400px] flex-1 flex-col px-4 py-6 sm:px-7 sm:py-7">
      <ImageClient
        models={modelResult.models}
        modelLoadError={modelResult.modelLoadError}
        preferredModelKey={settings?.image_model ?? ""}
      />
    </div>
  );
}
