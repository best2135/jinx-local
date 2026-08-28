import type { Metadata } from "next";
import { connection } from "next/server";

import { getAssistantSettings, getImageLoras, getImageModels } from "@/lib/api";

import { ImageRouteClient } from "./ImageRouteClient";

export const metadata: Metadata = {
  title: "Image generation - Jinx AI",
};

export default async function ImagePage() {
  await connection();

  const [modelResult, loraResult, settings] = await Promise.all([
    getImageModels()
      .then(({ models }) => ({ models, modelLoadError: null }))
      .catch(() => ({
        models: [],
        modelLoadError: "The local image model service could not be reached. Check the API service, then reload.",
      })),
    getImageLoras().catch(() => ({ loras: [], max_stack_size: 4 })),
    getAssistantSettings().catch(() => null),
  ]);

  return (
    <div className="app-page mx-auto flex w-full max-w-[1400px] flex-1 flex-col">
      <ImageRouteClient
        models={modelResult.models}
        modelLoadError={modelResult.modelLoadError}
        preferredModelKey={settings?.image_model ?? ""}
        loraCatalog={loraResult.loras}
        maxLoraStackSize={loraResult.max_stack_size}
      />
    </div>
  );
}
