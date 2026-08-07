import type { Metadata } from "next";

import { getImageModels } from "@/lib/api";

import { ImageClient } from "./ImageClient";

export const metadata: Metadata = {
  title: "Image generation - Jinx AI",
};

export default async function ImagePage() {
  const modelResult = await getImageModels()
    .then(({ models }) => ({ models, modelLoadError: null }))
    .catch(() => ({
      models: [],
      modelLoadError: "The local image model service could not be reached. Check the API service, then reload.",
    }));

  return (
    <div className="studio-page studio-route--image mx-auto flex w-full max-w-[1400px] flex-col gap-6 px-4 py-7 sm:px-7 sm:py-8">
      <ImageClient models={modelResult.models} modelLoadError={modelResult.modelLoadError} />
    </div>
  );
}
