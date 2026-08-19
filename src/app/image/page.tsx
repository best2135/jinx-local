import type { Metadata } from "next";
import { connection } from "next/server";

import { getImageModels } from "@/lib/api";

import { ImageClient } from "./ImageClient";

export const metadata: Metadata = {
  title: "Image generation - Jinx AI",
};

export default async function ImagePage() {
  await connection();

  const modelResult = await getImageModels()
    .then(({ models }) => ({ models, modelLoadError: null }))
    .catch(() => ({
      models: [],
      modelLoadError: "The local image model service could not be reached. Check the API service, then reload.",
    }));

  return (
    <div className="app-page mx-auto flex w-full max-w-[1400px] flex-1 flex-col px-4 py-6 sm:px-7 sm:py-7">
      <ImageClient models={modelResult.models} modelLoadError={modelResult.modelLoadError} />
    </div>
  );
}
